/*
 * stagezerod - puesto de mando del arranque para Android 4.2.2 (Samsung SM-T110)
 *
 * init lanza /system/etc/install-recovery.sh (servicio flash_recovery) a la vez
 * que Zygote. Ahi colgamos "stagezerod --boot". Si no esta armado, sale en el
 * acto. Si esta armado: detiene Zygote y SurfaceFlinger, pinta el log en el
 * framebuffer, pregunta por USB si hay un PC y, si no contesta nadie, suelta el
 * arranque. Un proceso guardian aparte garantiza que siempre se suelte.
 */
#define _GNU_SOURCE
#include <ctype.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/fb.h>
#include <linux/futex.h>
#include <netinet/in.h>
#include <poll.h>
#include <signal.h>
#include <stdarg.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/klog.h>
#include <sys/mman.h>
#include <sys/mount.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <sys/un.h>
#include <sys/wait.h>
#include <sys/xattr.h>
#include <time.h>
#include <unistd.h>
#include "font8x16.h"

#define VERSION   "1.0"
#define PROTO     1
#define BASE      "/data/local/stagezero"
#define F_BIN     BASE "/stagezerod"
#define SYS_BIN   "/system/bin/stagezerod"   /* el kernel de Samsung prohibe fork/exec a un root que viva en /data */
#define F_ARMED   BASE "/armado"
#define F_STRIKES BASE "/fallos"
#define F_CONFIG  BASE "/config"
#define F_LOG     BASE "/ultimo.log"
#define F_ORIG    BASE "/install-recovery.orig"
#define F_CREATED BASE "/gancho_creado"
#define MEM       "/dev/stagezero"
#define MEMF      MEM "/f"
#define F_STATE   MEM "/estado"
#define F_HOOKLOG MEM "/hooks.log"
#define F_STOP    MEM "/apagar"
#ifndef USB_STATE
#define USB_STATE "/sys/class/android_usb/android0/state"
#endif
#define SOCK_NAME "stagezero"
#define TCP_PORT  7317
#define MARK_A    "# >>> StageZero >>>"
#define MARK_B    "# <<< StageZero <<<"
#define MAX_STRIKES 2

/* ------------------------------------------------------------ utilidades */

static int64_t now_ms(void)
{
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (int64_t)t.tv_sec * 1000 + t.tv_nsec / 1000000;
}

static void msleep(int ms) { poll(NULL, 0, ms); }

static int read_file(const char *path, char *buf, size_t cap)
{
    int fd = open(path, O_RDONLY | O_CLOEXEC);
    if (fd < 0) return -1;
    size_t n = 0;
    while (n < cap - 1) {
        ssize_t r = read(fd, buf + n, cap - 1 - n);
        if (r < 0 && errno == EINTR) continue;
        if (r <= 0) break;
        n += r;
    }
    close(fd);
    buf[n] = 0;
    return (int)n;
}

static void rtrim(char *s)
{
    size_t n = strlen(s);
    while (n && isspace((unsigned char)s[n - 1])) s[--n] = 0;
}

static int write_all(int fd, const void *p, size_t n)
{
    const char *c = p;
    while (n) {
        ssize_t w = write(fd, c, n);
        if (w < 0) {
            if (errno == EINTR) continue;
            if (errno == EAGAIN) {
                struct pollfd pf = { fd, POLLOUT, 0 };
                if (poll(&pf, 1, 10000) <= 0) return -1;
                continue;
            }
            return -1;
        }
        c += w;
        n -= w;
    }
    return 0;
}

/* Escribe por fichero temporal + rename, para que nunca quede a medias. */
static int save_file(const char *path, const void *data, size_t n, mode_t mode)
{
    char tmp[300];
    snprintf(tmp, sizeof tmp, "%s.sztmp", path);
    int fd = open(tmp, O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, mode);
    if (fd < 0) return -1;
    if (write_all(fd, data, n) || fsync(fd)) {
        int e = errno;
        close(fd);
        unlink(tmp);
        errno = e;
        return -1;
    }
    fchmod(fd, mode);
    close(fd);
    if (rename(tmp, path)) {
        int e = errno;
        unlink(tmp);
        errno = e;
        return -1;
    }
    return 0;
}

static void sync_base(void)
{
    int fd = open(BASE, O_RDONLY | O_CLOEXEC);
    if (fd >= 0) { fsync(fd); close(fd); }
}

static uint32_t crc32_up(uint32_t crc, const uint8_t *p, size_t n)
{
    static uint32_t t[256];
    if (!t[1])
        for (uint32_t i = 0; i < 256; i++) {
            uint32_t c = i;
            for (int k = 0; k < 8; k++) c = c & 1 ? 0xEDB88320u ^ (c >> 1) : c >> 1;
            t[i] = c;
        }
    crc = ~crc;
    while (n--) crc = t[(crc ^ *p++) & 255] ^ (crc >> 8);
    return ~crc;
}

/* ------------------------------------------------- propiedades de Android 4.2 */

#define PROP_NAME_MAX  32
#define PROP_VALUE_MAX 92
#define PA_MAGIC   0x504f5250u
#define PA_VERSION 0x45434f76u

struct prop_area {
    uint32_t count, serial, magic, version, reserved[4], toc[1];
};
struct prop_info {
    char name[PROP_NAME_MAX];
    volatile uint32_t serial;
    char value[PROP_VALUE_MAX];
};

static struct prop_area *pa;
static size_t pa_size;

static int pa_try(const char *link)
{
    struct stat st;
    int fd = open(link, O_RDWR | O_CLOEXEC);
    int prot = PROT_READ | PROT_WRITE;
    if (fd < 0) { fd = open(link, O_RDONLY | O_CLOEXEC); prot = PROT_READ; }
    if (fd < 0) return -1;
    if (fstat(fd, &st) || st.st_size < 1024) { close(fd); return -1; }
    void *m = mmap(NULL, st.st_size, prot, MAP_SHARED, fd, 0);
    close(fd);
    if (m == MAP_FAILED) return -1;
    struct prop_area *a = m;
    if (a->magic != PA_MAGIC || a->version != PA_VERSION) {
        munmap(m, st.st_size);
        return -1;
    }
    pa = a;
    pa_size = st.st_size;
    return 0;
}

static int prop_open(void)
{
    char p[64], l[128];
    const char *ws = getenv("ANDROID_PROPERTY_WORKSPACE");
    if (pa) return 0;
    if (ws) {
        snprintf(p, sizeof p, "/proc/self/fd/%d", atoi(ws));
        if (!pa_try(p)) return 0;
    }
    for (int i = 0; i < 64; i++) {
        snprintf(p, sizeof p, "/proc/1/fd/%d", i);
        ssize_t n = readlink(p, l, sizeof l - 1);
        if (n <= 0) continue;
        l[n] = 0;
        if (strstr(l, "__properties__") && !pa_try(p)) return 0;
    }
    return -1;
}

static struct prop_info *prop_find(const char *name)
{
    if (prop_open()) return NULL;
    size_t len = strlen(name);
    for (uint32_t i = 0; i < pa->count; i++) {
        uint32_t e = pa->toc[i], off = e & 0xffffff;
        if ((e >> 24) != len || off + sizeof(struct prop_info) > pa_size) continue;
        struct prop_info *pi = (struct prop_info *)((char *)pa + off);
        if (!memcmp(pi->name, name, len)) return pi;
    }
    return NULL;
}

static int prop_get(const char *name, char *out)
{
    struct prop_info *pi = prop_find(name);
    out[0] = 0;
    if (!pi) return -1;
    for (int i = 0; i < 100; i++) {
        uint32_t s = pi->serial;
        if (s & 1) { msleep(1); continue; }
        __sync_synchronize();
        memcpy(out, pi->value, PROP_VALUE_MAX);
        out[PROP_VALUE_MAX - 1] = 0;
        __sync_synchronize();
        if (s == pi->serial) break;
    }
    return (int)strlen(out);
}

static int prop_is(const char *name, const char *want)
{
    char v[PROP_VALUE_MAX];
    prop_get(name, v);
    return !strcmp(v, want);
}

/* Camino normal: pedirselo a init. */
static int prop_service(const char *name, const char *value)
{
    struct { uint32_t cmd; char name[PROP_NAME_MAX], value[PROP_VALUE_MAX]; } m;
    struct sockaddr_un a = { .sun_family = AF_UNIX };
    int fd = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
    if (fd < 0) return -1;
    strcpy(a.sun_path, "/dev/socket/property_service");
    if (connect(fd, (void *)&a, sizeof a)) { close(fd); return -1; }
    memset(&m, 0, sizeof m);
    m.cmd = 1;
    snprintf(m.name, sizeof m.name, "%s", name);
    snprintf(m.value, sizeof m.value, "%s", value);
    int r = write_all(fd, &m, sizeof m);
    struct pollfd p = { fd, POLLIN, 0 };
    if (!r) poll(&p, 1, 250);
    close(fd);
    return r;
}

/* Camino de memoria: reescribe el valor en el area compartida, sin pasar por
 * init. Es lo que permite cambiar ro.* y tocar persist.* sin guardarlo. */
static int prop_patch(struct prop_info *pi, const char *value)
{
    size_t len = strlen(value);
    if (len >= PROP_VALUE_MAX) return -1;
    uint32_t s = pi->serial;
    pi->serial = s | 1;
    __sync_synchronize();
    memset(pi->value, 0, PROP_VALUE_MAX);
    memcpy(pi->value, value, len);
    __sync_synchronize();
    pi->serial = ((uint32_t)len << 24) | ((((s | 1) + 1)) & 0xffffff);
    syscall(SYS_futex, &pi->serial, FUTEX_WAKE, 0x7fffffff, NULL, NULL, 0);
    __sync_fetch_and_add(&pa->serial, 1);
    syscall(SYS_futex, &pa->serial, FUTEX_WAKE, 0x7fffffff, NULL, NULL, 0);
    return 0;
}

static const char *prop_set(const char *name, const char *value)
{
    if (!*name || strlen(name) >= PROP_NAME_MAX) return "nombre vacio o de mas de 31 caracteres";
    if (strlen(value) >= PROP_VALUE_MAX) return "valor de mas de 91 caracteres";
    if (!strncmp(name, "ctl.", 4)) return "ctl.* no se toca desde SET; para seguir usa BOOT";
    int ro = !strncmp(name, "ro.", 3), per = !strncmp(name, "persist.", 8);
    struct prop_info *pi = prop_find(name);
    if (!pa) return "no encuentro el area de propiedades";
    if (pi && (ro || per)) {
        if (prop_patch(pi, value)) return "no he podido escribir";
    } else if (per) {
        return "esa persist.* no existe y crearla la guardaria en disco";
    } else if (prop_service(name, value)) {
        return "init no ha aceptado el cambio";
    }
    char v[PROP_VALUE_MAX];
    for (int i = 0; i < 20; i++) {
        prop_get(name, v);
        if (!strcmp(v, value)) return NULL;
        msleep(25);
    }
    return "escrito, pero al releerlo no coincide";
}

static int svc_wait(const char *svc, const char *state, int ms)
{
    char k[PROP_NAME_MAX];
    snprintf(k, sizeof k, "init.svc.%s", svc);
    int64_t end = now_ms() + ms;
    for (;;) {
        if (prop_is(k, state)) return 0;
        if (now_ms() >= end) return -1;
        msleep(20);
    }
}

/* ------------------------------------------------------------ configuracion */

static struct { int ask_s, idle_s, max_s, screen, rot; } cfg = { 10, 60, 600, 1, -1 };

static int clampi(int v, int a, int b) { return v < a ? a : v > b ? b : v; }

static void cfg_apply(const char *k, int v)
{
    if (!strcmp(k, "pregunta")) cfg.ask_s = clampi(v, 3, 60);
    else if (!strcmp(k, "inactivo")) cfg.idle_s = clampi(v, 10, 300);
    else if (!strcmp(k, "maximo")) cfg.max_s = clampi(v, 30, 1800);
    else if (!strcmp(k, "pantalla")) cfg.screen = !!v;
    else if (!strcmp(k, "giro")) cfg.rot = v < 0 ? -1 : (v / 90 % 4) * 90;
}

static void cfg_load(void)
{
    char b[512], *save, *l;
    if (read_file(F_CONFIG, b, sizeof b) <= 0) return;
    for (l = strtok_r(b, "\n", &save); l; l = strtok_r(NULL, "\n", &save)) {
        char *eq = strchr(l, '=');
        if (eq) { *eq = 0; cfg_apply(l, atoi(eq + 1)); }
    }
}

static int cfg_save(void)
{
    char b[256];
    int n = snprintf(b, sizeof b, "pregunta=%d\ninactivo=%d\nmaximo=%d\npantalla=%d\ngiro=%d\n",
                     cfg.ask_s, cfg.idle_s, cfg.max_s, cfg.screen, cfg.rot);
    return save_file(F_CONFIG, b, n, 0600);
}

/* --------------------------------------------------- registro en pantalla */

#define LINES 160
#define COLS  200
static char ring[LINES][COLS];
static uint32_t ringc[LINES];
static int ring_n;
static int logfd = -1;

#define C_BG    0x0b0f14
#define C_KERN  0x7f8c99
#define C_CAT   0xa9b7c4
#define C_WARN  0xe8b04a
#define C_ERR   0xf0716a
#define C_SZ    0x5fd38d
#define C_TEXT  0xe6edf3
#define C_BAR   0x16202b

static void ring_add(uint32_t color, const char *s)
{
    int i = ring_n++ % LINES;
    snprintf(ring[i], COLS, "%s", s);
    ringc[i] = color;
}

static void slog(const char *fmt, ...)
{
    char b[COLS], o[COLS + 32];
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(b, sizeof b, fmt, ap);
    va_end(ap);
    ring_add(C_SZ, b);
    int64_t t = now_ms();
    int n = snprintf(o, sizeof o, "[%4d.%03d] %s\n", (int)(t / 1000), (int)(t % 1000), b);
    if (logfd >= 0) write_all(logfd, o, n);
}

/* Reconoce por donde iba buscando el final de la lectura anterior: asi da igual
 * que el kernel ponga la hora en cada linea o no. */
static void dmesg_poll(void)
{
    static char *buf, mark[160];
    static int mlen;
    const int cap = 512 * 1024;
    if (!buf && !(buf = malloc(cap))) return;
    int n = klogctl(3, buf, cap - 1);
    if (n <= 0) return;
    buf[n] = 0;
    char *l = buf;
    int found = 0;
    for (int i = n - mlen; mlen && i >= 0 && !found; i--)
        if (!memcmp(buf + i, mark, mlen)) { l = buf + i + mlen; found = 1; }
    int total = 0;
    for (char *p = l; *p; p++) total += *p == '\n';
    for (int skip = total - (LINES - 20); skip > 0; skip--) l = strchr(l, '\n') + 1;
    mlen = n < (int)sizeof mark ? n : (int)sizeof mark;
    memcpy(mark, buf + n - mlen, mlen);
    for (char *e; *l; l = e) {
        e = strchr(l, '\n');
        if (e) *e++ = 0; else e = l + strlen(l);
        int lev = 6;
        if (l[0] == '<') { lev = atoi(l + 1) & 7; char *g = strchr(l, '>'); if (g) l = g + 1; }
        if (*l) ring_add(lev <= 3 ? C_ERR : lev == 4 ? C_WARN : C_KERN, l);
    }
}

static int catfd[2] = { -1, -1 };

static void logcat_poll(void)
{
    struct { uint16_t len, hdr; int32_t pid, tid, sec, nsec; char msg[4100]; } e;
    for (int i = 0; i < 2; i++) {
        if (catfd[i] < 0) continue;
        for (int k = 0; k < 60; k++) {
            ssize_t r = read(catfd[i], &e, sizeof e - 1);
            if (r <= 20) break;
            ((char *)&e)[r] = 0;
            const char *tag = e.msg + 1, *txt = tag + strlen(tag) + 1;
            if (txt >= (char *)&e + r) continue;
            char o[COLS];
            int pr = clampi(e.msg[0], 0, 8);
            snprintf(o, sizeof o, "%c/%s: %s", "??VDIWEFS"[pr], tag, txt);
            for (char *q = o; *q; q++) if (*q == '\n') *q = ' ';
            ring_add(pr >= 6 ? C_ERR : pr == 5 ? C_WARN : C_CAT, o);
        }
    }
}

/* ------------------------------------------------------------- pantalla */

static struct {
    int fd, W, H, rot, scale;
    struct fb_var_screeninfo v;
    struct fb_fix_screeninfo f;
    uint8_t *mem;
    uint32_t *cv;
} fb = { .fd = -1 };

static void fb_open(void)
{
    if (!cfg.screen) return;
    fb.fd = open("/dev/graphics/fb0", O_RDWR | O_CLOEXEC);
    if (fb.fd < 0) fb.fd = open("/dev/fb0", O_RDWR | O_CLOEXEC);
    if (fb.fd < 0) return;
    if (ioctl(fb.fd, FBIOGET_VSCREENINFO, &fb.v) || ioctl(fb.fd, FBIOGET_FSCREENINFO, &fb.f) ||
        (fb.v.bits_per_pixel != 16 && fb.v.bits_per_pixel != 32)) goto bad;
    fb.mem = mmap(NULL, fb.f.smem_len, PROT_READ | PROT_WRITE, MAP_SHARED, fb.fd, 0);
    if (fb.mem == MAP_FAILED) { fb.mem = NULL; goto bad; }
    fb.rot = cfg.rot;
    if (fb.rot < 0) {
        char v[PROP_VALUE_MAX];
        prop_get("ro.sf.hwrotation", v);
        fb.rot = (atoi(v) / 90 % 4) * 90;
    }
    int side = fb.rot == 90 || fb.rot == 270;
    fb.W = side ? fb.v.yres : fb.v.xres;
    fb.H = side ? fb.v.xres : fb.v.yres;
    fb.scale = (fb.W < fb.H ? fb.W : fb.H) >= 1000 ? 2 : 1;
    fb.cv = malloc((size_t)fb.W * fb.H * 4);
    if (!fb.cv) goto bad;
    ioctl(fb.fd, FBIOBLANK, FB_BLANK_UNBLANK);
    return;
bad:
    close(fb.fd);
    fb.fd = -1;
}

static void fb_close(void)
{
    if (fb.fd < 0) return;
    memset(fb.mem, 0, fb.f.smem_len);
    fb.v.yoffset = 0;
    ioctl(fb.fd, FBIOPAN_DISPLAY, &fb.v);
    munmap(fb.mem, fb.f.smem_len);
    free(fb.cv);
    close(fb.fd);
    fb.fd = -1;
}

static void rect(int x, int y, int w, int h, uint32_t c)
{
    for (int j = y; j < y + h && j < fb.H; j++)
        for (int i = x; i < x + w && i < fb.W; i++) fb.cv[j * fb.W + i] = c;
}

/* Devuelve la x final. Acepta UTF-8 y pinta hasta Latin-1. */
static int text(int x, int y, int sc, uint32_t fg, uint32_t bg, const char *s, int maxx)
{
    const uint8_t *p = (const uint8_t *)s;
    while (*p && x + 8 * sc <= maxx) {
        unsigned c = *p++;
        if (c >= 0xc0 && (*p & 0xc0) == 0x80) {
            c = c < 0xe0 ? (c & 31) << 6 | (*p++ & 63) : (p++, '?');
            while ((*p & 0xc0) == 0x80) p++;
        }
        if (c == '\t') c = ' ';
        if (c < 32 || c > 255 || (c > 126 && c < 160)) c = '?';
        const uint8_t *g = font8x16[c - 32];
        for (int j = 0; j < 16 * sc; j++) {
            if (y + j < 0 || y + j >= fb.H) continue;
            for (int i = 0; i < 8 * sc; i++) {
                int a = g[(j / sc) * 8 + i / sc];
                if (!a) continue;
                uint32_t o = 0;
                for (int sh = 0; sh < 24; sh += 8) {
                    int f = fg >> sh & 255, b = bg >> sh & 255;
                    o |= (uint32_t)(b + (f - b) * a / 255) << sh;
                }
                fb.cv[(y + j) * fb.W + x + i] = o;
            }
        }
        x += 8 * sc;
    }
    return x;
}

static void fb_flush(void)
{
    int bpp = fb.v.bits_per_pixel / 8, pr = fb.v.xres, pc = fb.v.yres;
    int pages = fb.v.yres_virtual / fb.v.yres;
    if (pages < 1) pages = 1;
    for (int y = 0; y < pc; y++) {
        uint8_t *row = fb.mem + (size_t)y * fb.f.line_length;
        if ((size_t)(y + 1) * fb.f.line_length > fb.f.smem_len) break;
        for (int x = 0; x < pr; x++) {
            int lx = x, ly = y;
            if (fb.rot == 90) { lx = y; ly = fb.H - 1 - x; }
            else if (fb.rot == 180) { lx = fb.W - 1 - x; ly = fb.H - 1 - y; }
            else if (fb.rot == 270) { lx = fb.W - 1 - y; ly = x; }
            uint32_t c = fb.cv[ly * fb.W + lx], o;
            o = (c >> 16 & 255) >> (8 - fb.v.red.length) << fb.v.red.offset |
                (c >> 8 & 255) >> (8 - fb.v.green.length) << fb.v.green.offset |
                (c & 255) >> (8 - fb.v.blue.length) << fb.v.blue.offset;
            if (bpp == 4) {
                if (fb.v.transp.length) o |= 255u >> (8 - fb.v.transp.length) << fb.v.transp.offset;
                ((uint32_t *)row)[x] = o;
            } else ((uint16_t *)row)[x] = o;
        }
    }
    size_t page = (size_t)fb.v.yres * fb.f.line_length;
    for (int i = 1; i < pages && page * (i + 1) <= fb.f.smem_len; i++) memcpy(fb.mem + page * i, fb.mem, page);
    fb.v.yoffset = 0;
    fb.v.activate = FB_ACTIVATE_NOW;
    ioctl(fb.fd, FBIOPAN_DISPLAY, &fb.v);
}

static char ui_state[160] = "Arranque detenido";
static char ui_say[160];

static void ui_draw(void)
{
    static int64_t last;
    if (fb.fd < 0 || now_ms() - last < 400) return;
    dmesg_poll();
    logcat_poll();
    int m = 12, lh = 18 * fb.scale, sc = fb.scale;
    for (int i = 0; i < fb.W * fb.H; i++) fb.cv[i] = C_BG;
    int top = 32 * sc + 2 * m;
    rect(0, 0, fb.W, top, C_BAR);
    int x = text(m, m, sc * 2, C_TEXT, C_BAR, "StageZero", fb.W - m);
    text(x + m, m + 14 * sc, sc, C_KERN, C_BAR, "Android est\xc3\xa1 en pausa", fb.W - m);
    rect(0, top, fb.W, 3, C_WARN);
    int y = top + m + 3;
    text(m, y, sc, C_WARN, C_BG, ui_state, fb.W - m);
    y += lh;
    if (*ui_say) { text(m, y, sc, C_TEXT, C_BG, ui_say, fb.W - m); y += lh; }
    y += m;
    int foot = fb.H - lh - m;
    int rows = (foot - m - y) / lh, n = ring_n < LINES ? ring_n : LINES;
    if (rows > n) rows = n;
    for (int i = 0; i < rows; i++) {
        int k = (ring_n - rows + i) % LINES;
        text(m, y + i * lh, sc, ringc[k], C_BG, ring[k], fb.W - m);
    }
    rect(0, foot - m / 2, fb.W, fb.H - foot + m / 2, C_BAR);
    text(m, foot + 2, sc, C_TEXT, C_BAR, "Volumen + o -: seguir arrancando ya", fb.W - m);
    fb_flush();
    last = now_ms();
}

/* ------------------------------------------------------- congelar y soltar */

static int frozen;

static void boot_resume(void)
{
    prop_service("ctl.start", "surfaceflinger");
    prop_service("ctl.start", "zygote");
}

static int boot_freeze(void)
{
    if (svc_wait("zygote", "running", 10000)) return -1;
    frozen = 1;
    prop_service("ctl.stop", "zygote");
    if (svc_wait("zygote", "stopped", 4000)) return -1;
    prop_service("ctl.stop", "bootanim");
    prop_service("ctl.stop", "surfaceflinger");
    svc_wait("surfaceflinger", "stopped", 3000);
    prop_service("ctl.stop", "bootanim");
    svc_wait("bootanim", "stopped", 1000);
    return 0;
}

static void oom_shield(void)
{
    int fd = open("/proc/self/oom_score_adj", O_WRONLY | O_CLOEXEC);
    if (fd < 0) return;
    write_all(fd, "-1000", 5);
    close(fd);
}

/* El guardian solo sabe hacer una cosa: que el arranque siga. Salta si el
 * demonio muere (se cierra la tuberia) o si se pasa del tope absoluto. */
static int guardian_start(int *wr)
{
    int p[2];
    if (pipe2(p, O_CLOEXEC)) return -1;
    pid_t parent = getpid(), pid = fork();
    if (pid < 0) { close(p[0]); close(p[1]); return -1; }
    if (pid) { close(p[0]); *wr = p[1]; return 0; }

    close(p[1]);
    setsid();
    int64_t end = now_ms() + (int64_t)(cfg.max_s + cfg.ask_s + 30) * 1000;
    char c = 0;
    for (;;) {
        int64_t left = end - now_ms();
        struct pollfd pf = { p[0], POLLIN, 0 };
        int r = left > 0 ? poll(&pf, 1, (int)left) : 0;
        if (r < 0 && errno == EINTR) continue;
        if (r > 0 && read(p[0], &c, 1) < 0 && errno == EINTR) continue;
        break;
    }
    if (c != 'R') {
        kill(parent, SIGKILL);
        int fd = open(F_LOG, O_WRONLY | O_APPEND | O_CLOEXEC);
        const char *m = "[guardian] el demonio no ha soltado el arranque; lo suelto yo\n";
        if (fd >= 0) { write_all(fd, m, strlen(m)); close(fd); }
        boot_resume();
        umount2(MEM, MNT_DETACH);
        rmdir(MEM);
    }
    for (int i = 0; i < 5; i++) {
        if (!svc_wait("zygote", "running", 2000) && !svc_wait("surfaceflinger", "running", 1000)) break;
        boot_resume();
    }
    _exit(0);
}

/* ---------------------------------------------------------------- hooks */

enum { H_KPROP, H_KFILE, H_BIND, H_PROP, H_FILE, H_APP, H_EVERY, H_BOOT };
static const char *hname[] = { "mantener-prop", "mantener-fichero", "parche",
                               "al-cambiar-prop", "al-cambiar-fichero", "al-abrir-app",
                               "cada", "al-arrancar" };
#define MAX_HOOKS 64
struct hook {
    int on, id, type, count;
    pid_t pid;
    int64_t next;
    char a[256], b[1500], last[256];
};
static struct hook hooks[MAX_HOOKS];
static int hook_ids;
static int booted;

static int hooks_active(void)
{
    int n = 0;
    for (int i = 0; i < MAX_HOOKS; i++) n += hooks[i].on;
    return n;
}

static struct hook *hook_new(int type, const char *a, const char *b)
{
    if (strlen(a) >= sizeof hooks[0].a || strlen(b) >= sizeof hooks[0].b) return NULL;
    struct hook *h = NULL;
    if (type == H_KPROP || type == H_KFILE)
        for (int i = 0; i < MAX_HOOKS; i++)
            if (hooks[i].on && hooks[i].type == type && !strcmp(hooks[i].a, a)) {
                strcpy(hooks[i].b, b);
                return &hooks[i];
            }
    for (int i = 0; i < MAX_HOOKS && !h; i++) if (!hooks[i].on) h = &hooks[i];
    if (!h) return NULL;
    memset(h, 0, sizeof *h);
    h->on = 1;
    h->id = ++hook_ids;
    h->type = type;
    strcpy(h->a, a);
    strcpy(h->b, b);
    return h;
}

static int hooks_list(char *o, size_t cap)
{
    size_t n = 0;
    o[0] = 0;
    for (int i = 0; i < MAX_HOOKS; i++) {
        struct hook *h = &hooks[i];
        if (!h->on || n + 420 > cap) continue;
        n += snprintf(o + n, cap - n, "%d\t%s\t%s\t%.120s\t%d\n", h->id, hname[h->type], h->a, h->b, h->count);
    }
    return (int)n;
}

static void read_value(const char *path, char *out, size_t cap)
{
    if (read_file(path, out, cap) < 0) out[0] = 0;
    rtrim(out);
}

static const char *write_value(const char *path, const char *val)
{
    if (strncmp(path, "/proc/", 6) && strncmp(path, "/sys/", 5) && strncmp(path, "/dev/", 5))
        return "WRITE solo toca /proc, /sys y /dev; para ficheros usa PUT y BIND";
    if (strstr(path, "/../") || !strncmp(path, "/dev/block", 10)) return "ruta no permitida";
    int fd = open(path, O_WRONLY | O_CLOEXEC);
    if (fd < 0) return strerror(errno);
    int r = write_all(fd, val, strlen(val)), e = errno;
    close(fd);
    return r ? strerror(e) : NULL;
}

static pid_t spawn_sh(const char *cmd, int out, const char *name, const char *val, const char *old)
{
    pid_t p = fork();
    if (p) return p;
    setsid();
    signal(SIGPIPE, SIG_DFL);
    int nul = open("/dev/null", O_RDWR);
    dup2(nul, 0);
    dup2(out >= 0 ? out : nul, 1);
    dup2(out >= 0 ? out : nul, 2);
    if (nul > 2) close(nul);
    if (name) { setenv("SZ_NOMBRE", name, 1); setenv("SZ_VALOR", val, 1); setenv("SZ_ANTES", old, 1); }
    setenv("SZ_DIR", MEMF, 1);
    if (!getenv("PATH")) setenv("PATH", "/sbin:/vendor/bin:/system/sbin:/system/bin:/system/xbin", 1);
    execl("/system/bin/sh", "sh", "-c", cmd, (char *)NULL);
    _exit(127);
}

static void hook_fire(struct hook *h, const char *val, const char *old)
{
    if (h->pid) return;
    int fd = open(F_HOOKLOG, O_WRONLY | O_CREAT | O_APPEND | O_CLOEXEC, 0644);
    struct stat st;
    if (fd >= 0 && !fstat(fd, &st) && st.st_size > 512 * 1024) (void)!ftruncate(fd, 0);
    h->pid = spawn_sh(h->b, fd, h->a, val, old);
    if (h->pid < 0) h->pid = 0; else h->count++;
    if (fd >= 0) close(fd);
}

static int app_running(const char *pkg)
{
    DIR *d = opendir("/proc");
    struct dirent *e;
    int hit = 0;
    if (!d) return 0;
    while (!hit && (e = readdir(d))) {
        char p[300], c[128];
        if (!isdigit((unsigned char)e->d_name[0])) continue;
        snprintf(p, sizeof p, "/proc/%s/cmdline", e->d_name);
        if (read_file(p, c, sizeof c) > 0 && !strcmp(c, pkg)) hit = 1;
    }
    closedir(d);
    return hit;
}

static void hooks_tick(void)
{
    static int64_t next;
    int64_t t = now_ms();
    int st;
    pid_t p;
    while ((p = waitpid(-1, &st, WNOHANG)) > 0)
        for (int i = 0; i < MAX_HOOKS; i++) if (hooks[i].pid == p) hooks[i].pid = 0;
    if (t < next) return;
    next = t + 1000;
    for (int i = 0; i < MAX_HOOKS; i++) {
        struct hook *h = &hooks[i];
        char v[256];
        if (!h->on) continue;
        switch (h->type) {
        case H_KPROP:
            prop_get(h->a, v);
            if (strcmp(v, h->b) && !prop_set(h->a, h->b)) h->count++;
            break;
        case H_KFILE:
            read_value(h->a, v, sizeof v);
            if (strcmp(v, h->b) && !write_value(h->a, h->b)) h->count++;
            break;
        case H_PROP:
        case H_FILE:
            if (!booted) break;
            if (h->type == H_PROP) prop_get(h->a, v); else read_value(h->a, v, sizeof v);
            if (strcmp(v, h->last)) {
                char old[256];
                strcpy(old, h->last);
                strcpy(h->last, v);
                hook_fire(h, v, old);
            }
            break;
        case H_APP: {
            if (!booted) break;
            int r = app_running(h->a);
            if (r && h->last[0] != '1') hook_fire(h, "1", "0");
            strcpy(h->last, r ? "1" : "0");
            break;
        }
        case H_EVERY:
            if (booted && t >= h->next) {
                h->next = t + (int64_t)atoi(h->a) * 1000;
                hook_fire(h, h->a, "");
            }
            break;
        }
    }
}

static void hook_remove(struct hook *h)
{
    if (h->type == H_BIND) umount2(h->a, MNT_DETACH);
    else if (h->type == H_KPROP) prop_set(h->a, h->last);
    else if (h->type == H_KFILE) write_value(h->a, h->last);
    if (h->pid > 0) kill(-h->pid, SIGTERM);
    h->on = 0;
}

static void state_save(void)
{
    static char prev[24000];
    static char b[24000];
    int n = snprintf(b, sizeof b, "fase=%s\n", frozen ? "congelado" : booted ? "vivo" : "arrancando");
    hooks_list(b + n, sizeof b - n);
    if (strcmp(b, prev)) {
        strcpy(prev, b);
        save_file(F_STATE, b, strlen(b), 0600);
    }
}

/* ------------------------------------------------------------- protocolo */

static int lsock[2] = { -1, -1 };
static int cfd = -1, hello;
static char rb[8192];
static size_t rlen;
static char token[33];
static int64_t last_rx;
static int want_boot, want_quit;

static void net_open(void)
{
    struct sockaddr_un a = { .sun_family = AF_UNIX };
    strcpy(a.sun_path + 1, SOCK_NAME);
    int s = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC | SOCK_NONBLOCK, 0);
    if (s >= 0 && !bind(s, (void *)&a, offsetof(struct sockaddr_un, sun_path) + 1 + strlen(SOCK_NAME)) && !listen(s, 4))
        lsock[0] = s;
    else { slog("socket local: %s", strerror(errno)); if (s >= 0) close(s); }

    struct sockaddr_in i = { .sin_family = AF_INET, .sin_port = htons(TCP_PORT), .sin_addr.s_addr = htonl(INADDR_LOOPBACK) };
    int one = 1;
    s = socket(AF_INET, SOCK_STREAM | SOCK_CLOEXEC | SOCK_NONBLOCK, 0);
    if (s >= 0) setsockopt(s, SOL_SOCKET, SO_REUSEADDR, &one, sizeof one);
    if (s >= 0 && !bind(s, (void *)&i, sizeof i) && !listen(s, 4)) lsock[1] = s;
    else if (s >= 0) close(s);
}

/* Solo adbd: uid shell (2000) o root. */
static int peer_ok(int fd, int tcp)
{
    if (!tcp) {
        struct ucred u;
        socklen_t l = sizeof u;
        return !getsockopt(fd, SOL_SOCKET, SO_PEERCRED, &u, &l) && (u.uid == 0 || u.uid == 2000);
    }
    struct sockaddr_in a;
    socklen_t l = sizeof a;
    if (getpeername(fd, (void *)&a, &l)) return 0;
    FILE *f = fopen("/proc/net/tcp", "re");
    char line[256];
    int ok = 0;
    while (f && fgets(line, sizeof line, f)) {
        unsigned la, lp, ra, rp, st, uid;
        if (sscanf(line, " %*d: %x:%x %x:%x %x %*x:%*x %*x:%*x %*x %u", &la, &lp, &ra, &rp, &st, &uid) == 6 &&
            lp == ntohs(a.sin_port) && rp == TCP_PORT) { ok = uid == 0 || uid == 2000; break; }
    }
    if (f) fclose(f);
    return ok;
}

static void client_drop(void)
{
    if (cfd >= 0) close(cfd);
    cfd = -1;
    hello = 0;
    rlen = 0;
}

static void reply(int ok, const void *body, size_t n)
{
    char h[32];
    int k = snprintf(h, sizeof h, "%s %u\n", ok ? "OK" : "ERR", (unsigned)n);
    if (cfd < 0) return;
    if (write_all(cfd, h, k) || write_all(cfd, body, n)) client_drop();
}
static void ok(const char *s) { reply(1, s, strlen(s)); }
static void err(const char *s) { slog("  error: %s", s); reply(0, s, strlen(s)); }

static void client_accept(void)
{
    for (int i = 0; i < 2; i++) {
        if (lsock[i] < 0) continue;
        int fd = accept4(lsock[i], NULL, NULL, SOCK_CLOEXEC | SOCK_NONBLOCK);
        if (fd < 0) continue;
        if (cfd >= 0 || !peer_ok(fd, i)) { close(fd); continue; }
        cfd = fd;
        rlen = 0;
        hello = 0;
        last_rx = now_ms();
        /* Aqui es la tablet la que pregunta. */
        char v[PROP_VALUE_MAX], q[160];
        prop_get("ro.product.model", v);
        int n = snprintf(q, sizeof q, "WHO %d %s %s\n", PROTO, frozen ? "congelado" : "vivo", v);
        if (write_all(cfd, q, n)) client_drop();
    }
}

static int recv_exact(void *dst, size_t n)
{
    uint8_t *d = dst;
    size_t k = rlen < n ? rlen : n;
    memcpy(d, rb, k);
    memmove(rb, rb + k, rlen - k);
    rlen -= k;
    while (k < n) {
        struct pollfd p = { cfd, POLLIN, 0 };
        if (poll(&p, 1, 10000) <= 0) return -1;
        ssize_t r = read(cfd, d + k, n - k);
        if (r < 0 && (errno == EINTR || errno == EAGAIN)) continue;
        if (r <= 0) return -1;
        k += r;
        last_rx = now_ms();
        if (frozen) ui_draw();
    }
    return 0;
}

static int good_name(const char *s)
{
    if (!*s || *s == '.' || strlen(s) > 80) return 0;
    for (; *s; s++) if (!isalnum((unsigned char)*s) && !strchr("._-", *s)) return 0;
    return 1;
}

static void cmd_put(char *arg)
{
    char name[128];
    unsigned long size, crc;
    static uint8_t buf[65536];
    if (sscanf(arg, "%127s %lu %lx", name, &size, &crc) != 3 || !good_name(name) || size > 256ul << 20) {
        err("uso: PUT nombre bytes crc32");
        client_drop();
        return;
    }
    char path[256], tmp[256];
    snprintf(path, sizeof path, MEMF "/%s", name);
    snprintf(tmp, sizeof tmp, MEMF "/.%s.parte", name);
    int fd = open(tmp, O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, 0600), bad = fd < 0 ? errno : 0;
    uint32_t c = 0;
    for (unsigned long left = size; left;) {
        size_t n = left < sizeof buf ? left : sizeof buf;
        if (recv_exact(buf, n)) { if (fd >= 0) close(fd); unlink(tmp); client_drop(); return; }
        c = crc32_up(c, buf, n);
        if (!bad && write_all(fd, buf, n)) bad = errno;
        left -= n;
    }
    if (fd >= 0) close(fd);
    if (bad) { unlink(tmp); err(strerror(bad)); return; }
    if (c != (uint32_t)crc) { unlink(tmp); err("el CRC no coincide; no lo uso"); return; }
    chmod(tmp, 0755);
    rename(tmp, path);
    ok(path);
}

static void cmd_pull(const char *path)
{
    static uint8_t buf[65536];
    struct stat st;
    int fd = open(path, O_RDONLY | O_CLOEXEC);
    if (fd < 0) { err(strerror(errno)); return; }
    if (fstat(fd, &st) || !S_ISREG(st.st_mode)) { close(fd); err("no es un fichero normal"); return; }
    if (st.st_size == 0) { /* /proc y /sys dicen 0: se lee de una vez */
        int n = read_file(path, (char *)buf, sizeof buf);
        close(fd);
        reply(1, buf, n < 0 ? 0 : n);
        return;
    }
    char h[40];
    int k = snprintf(h, sizeof h, "OK %llu\n", (unsigned long long)st.st_size);
    if (write_all(cfd, h, k)) { close(fd); client_drop(); return; }
    for (off_t left = st.st_size; left > 0;) {
        ssize_t r = read(fd, buf, left < (off_t)sizeof buf ? (size_t)left : sizeof buf);
        if (r <= 0 || write_all(cfd, buf, r)) { client_drop(); break; }
        left -= r;
        last_rx = now_ms();
        if (frozen) ui_draw();
    }
    close(fd);
}

static void cmd_bind(char *arg)
{
    char *t = strchr(arg, ' '), src[256], xa[256];
    struct stat st, ns;
    if (!t) { err("uso: BIND nombre /ruta/destino"); return; }
    *t++ = 0;
    if (!good_name(arg) || *t != '/') { err("uso: BIND nombre /ruta/destino"); return; }
    snprintf(src, sizeof src, MEMF "/%s", arg);
    if (access(src, R_OK)) { err("primero sube el fichero con PUT"); return; }
    if (stat(t, &st) || !S_ISREG(st.st_mode)) { err("el destino no existe o no es un fichero"); return; }
    /* Misma pinta que el original: permisos, fecha y etiqueta SELinux. */
    chown(src, st.st_uid, st.st_gid);
    chmod(src, st.st_mode & 07777);
    struct timespec ts[2] = { { st.st_atime, 0 }, { st.st_mtime, 0 } };
    utimensat(AT_FDCWD, src, ts, 0);
    ssize_t n = getxattr(t, "security.selinux", xa, sizeof xa);
    if (n > 0) setxattr(src, "security.selinux", xa, n, 0);
    for (int i = 0; i < MAX_HOOKS; i++)
        if (hooks[i].on && hooks[i].type == H_BIND && !strcmp(hooks[i].a, t)) hook_remove(&hooks[i]);
    if (mount(src, t, NULL, MS_BIND, NULL)) { err(strerror(errno)); return; }
    if (stat(src, &st) || stat(t, &ns) || st.st_ino != ns.st_ino) {
        umount2(t, MNT_DETACH);
        err("el montaje no ha quedado bien; deshecho");
        return;
    }
    if (!hook_new(H_BIND, t, arg)) { umount2(t, MNT_DETACH); err("demasiados hooks"); return; }
    ok("");
}

static void cmd_exec(const char *cmd)
{
    enum { CAP = 1 << 20 };
    static char out[CAP + 64];
    int p[2], st = 0, tout = 0;
    if (pipe2(p, O_CLOEXEC)) { err(strerror(errno)); return; }
    pid_t pid = spawn_sh(cmd, p[1], NULL, NULL, NULL);
    close(p[1]);
    if (pid < 0) { close(p[0]); err("fork"); return; }
    fcntl(p[0], F_SETFL, O_NONBLOCK);
    int64_t end = now_ms() + 30000;
    size_t n = 0;
    int dead = 0;
    for (;;) {
        struct pollfd pf = { p[0], POLLIN, 0 };
        poll(&pf, 1, 50);
        ssize_t r = 0;
        while (n < CAP && (r = read(p[0], out + 32 + n, CAP - n)) > 0) n += r;
        if (n >= CAP) { char sink[4096]; while (read(p[0], sink, sizeof sink) > 0) ; }
        if (dead) break;
        if (waitpid(pid, &st, WNOHANG) == pid) { dead = 1; continue; }
        if (now_ms() > end) { tout = 1; kill(-pid, SIGKILL); waitpid(pid, &st, 0); break; }
        if (frozen) ui_draw();
    }
    close(p[0]);
    char h[32];
    int k = snprintf(h, sizeof h, "%d\n", tout ? 124 : WIFEXITED(st) ? WEXITSTATUS(st) : 128 + WTERMSIG(st));
    memcpy(out + 32 - k, h, k);
    last_rx = now_ms();
    reply(1, out + 32 - k, n + k);
}

static void cmd_status(void)
{
    char o[1024], m[PROP_VALUE_MAX], a[PROP_VALUE_MAX], z[PROP_VALUE_MAX], u[64];
    prop_get("ro.product.model", m);
    prop_get("ro.build.version.release", a);
    prop_get("init.svc.zygote", z);
    if (read_file("/proc/uptime", u, sizeof u) < 0) u[0] = 0;
    strtok(u, " ");
    snprintf(o, sizeof o, "version=%s\nfase=%s\nmodelo=%s\nandroid=%s\nzygote=%s\nencendida=%ss\nhooks=%d\n",
             VERSION, frozen ? "congelado" : booted ? "vivo" : "arrancando", m, a, z, u, hooks_active());
    ok(o);
}

static void cmd_props(void)
{
    static char o[65536];
    size_t n = 0;
    for (uint32_t i = 0; !prop_open() && i < pa->count; i++) {
        uint32_t off = pa->toc[i] & 0xffffff;
        if (off + sizeof(struct prop_info) > pa_size) continue;
        struct prop_info *pi = (struct prop_info *)((char *)pa + off);
        if (n + 140 < sizeof o) n += snprintf(o + n, sizeof o - n, "%.31s=%.91s\n", pi->name, pi->value);
    }
    reply(1, o, n);
}

static void cmd_keep(char *arg)
{
    char *k = strtok(arg, " "), *n = strtok(NULL, " "), *v = strtok(NULL, "");
    if (!k || !n || (strcmp(k, "prop") && strcmp(k, "file"))) { err("uso: KEEP prop|file nombre valor"); return; }
    if (!v) v = "";
    char old[256];
    const char *e;
    int prop = *k == 'p';
    if (prop) prop_get(n, old); else read_value(n, old, sizeof old);
    if ((e = prop ? prop_set(n, v) : write_value(n, v))) { err(e); return; }
    struct hook *h = hook_new(prop ? H_KPROP : H_KFILE, n, v);
    if (!h) { err("demasiados hooks o texto muy largo"); return; }
    if (!h->last[0]) strcpy(h->last, old);
    ok("");
}

static void cmd_on(char *arg)
{
    char *k = strtok(arg, " "), *a = NULL, *c;
    int t = -1;
    if (k && !strcmp(k, "boot")) t = H_BOOT;
    else if (k && !strcmp(k, "prop")) t = H_PROP;
    else if (k && !strcmp(k, "file")) t = H_FILE;
    else if (k && !strcmp(k, "app")) t = H_APP;
    else if (k && !strcmp(k, "every")) t = H_EVERY;
    if (t >= 0 && t != H_BOOT) a = strtok(NULL, " ");
    c = strtok(NULL, "");
    if (t < 0 || !c || (t != H_BOOT && !a) || (t == H_EVERY && atoi(a) < 1)) {
        err("uso: ON boot orden | ON prop|file|app|every objetivo orden");
        return;
    }
    if (t == H_BOOT && booted) { err("Android ya ha arrancado"); return; }
    struct hook *h = hook_new(t, a ? a : "-", c);
    if (!h) { err("demasiados hooks o texto muy largo"); return; }
    if (t == H_PROP) prop_get(a, h->last);
    if (t == H_FILE) read_value(a, h->last, sizeof h->last);
    if (t == H_APP) strcpy(h->last, app_running(a) ? "1" : "0");
    char o[16];
    snprintf(o, sizeof o, "%d", h->id);
    ok(o);
}

static void command(char *l)
{
    static char big[65536];
    char *arg = strchr(l, ' ');
    if (arg) *arg++ = 0; else arg = l + strlen(l);
    const char *e;

    if (!strcmp(l, "PING")) { if (hello) ok(""); else err("primero HELLO"); return; }
    if (!strcmp(l, "HELLO")) {
        char who[64] = "", tok[64] = "";
        sscanf(arg, "%63s %63s", who, tok);
        if (!frozen && strcmp(tok, token)) { err("hace falta la llave de la sesion"); client_drop(); return; }
        hello = 1;
        slog("PC conectado: %s", *who ? who : "?");
        snprintf(ui_state, sizeof ui_state, "Arranque detenido. Al mando: %s", *who ? who : "PC");
        char o[128];
        snprintf(o, sizeof o, "version=%s\nllave=%s\nfase=%s\n", VERSION, token, frozen ? "congelado" : "vivo");
        ok(o);
        return;
    }
    if (!hello) { err("primero HELLO"); return; }
    if (strcmp(l, "SAY")) slog("> %s %.150s", l, arg);

    if (!strcmp(l, "BOOT")) {
        if (!frozen) { err("el arranque ya esta suelto"); return; }
        ok("");
        want_boot = 1;
    } else if (!strcmp(l, "STATUS")) cmd_status();
    else if (!strcmp(l, "GET")) {
        char v[PROP_VALUE_MAX];
        if (prop_get(arg, v) < 0) err("esa propiedad no existe"); else ok(v);
    } else if (!strcmp(l, "SET")) {
        char *v = strchr(arg, ' ');
        if (v) *v++ = 0; else v = "";
        if ((e = prop_set(arg, v))) err(e); else ok("");
    } else if (!strcmp(l, "PROPS")) cmd_props();
    else if (!strcmp(l, "READ")) {
        if (read_file(arg, big, sizeof big) < 0) err(strerror(errno)); else ok(big);
    } else if (!strcmp(l, "WRITE")) {
        char *v = strchr(arg, ' ');
        if (v) *v++ = 0; else v = "";
        if ((e = write_value(arg, v))) err(e); else ok("");
    } else if (!strcmp(l, "STAT")) {
        struct stat st;
        if (stat(arg, &st)) { err(strerror(errno)); return; }
        snprintf(big, 200, "%lld %lld %o %u %u", (long long)st.st_size, (long long)st.st_mtime,
                 st.st_mode, st.st_uid, st.st_gid);
        ok(big);
    } else if (!strcmp(l, "PULL")) cmd_pull(arg);
    else if (!strcmp(l, "PUT")) cmd_put(arg);
    else if (!strcmp(l, "BIND")) cmd_bind(arg);
    else if (!strcmp(l, "EXEC")) cmd_exec(arg);
    else if (!strcmp(l, "KEEP")) cmd_keep(arg);
    else if (!strcmp(l, "ON")) cmd_on(arg);
    else if (!strcmp(l, "SAY")) { snprintf(ui_say, sizeof ui_say, "%s", arg); ok(""); }
    else if (!strcmp(l, "HOOKS")) { hooks_list(big, sizeof big); ok(big); }
    else if (!strcmp(l, "UNHOOK")) {
        int id = atoi(arg), all = !strcmp(arg, "all"), n = 0;
        for (int i = 0; i < MAX_HOOKS; i++)
            if (hooks[i].on && (all || hooks[i].id == id)) { hook_remove(&hooks[i]); n++; }
        if (n) ok(""); else err("no hay ningun hook con ese numero");
    } else if (!strcmp(l, "QUIT")) {
        if (frozen) { err("con el arranque detenido, lo que toca es BOOT"); return; }
        ok("");
        want_quit = 1;
    } else err("orden desconocida");
}

/* Lee lo que haya y ejecuta las lineas completas. */
static void client_read(void)
{
    ssize_t r = read(cfd, rb + rlen, sizeof rb - 1 - rlen);
    if (r < 0 && (errno == EAGAIN || errno == EINTR)) return;
    if (r <= 0) { client_drop(); return; }
    rlen += r;
    last_rx = now_ms();
    while (cfd >= 0 && !want_boot && !want_quit) {
        static char line[sizeof rb];
        char *e = memchr(rb, '\n', rlen);
        if (!e) { if (rlen >= sizeof rb - 1) { err("linea demasiado larga"); client_drop(); } return; }
        size_t n = e - rb;
        memcpy(line, rb, n);
        line[n] = 0;
        rlen -= n + 1;
        memmove(rb, e + 1, rlen);
        rtrim(line);
        if (*line) command(line);
        last_rx = now_ms();
    }
}

/* ------------------------------------------------------------- el arranque */

static int inputs[16], ninputs;

static void inputs_open(void)
{
    for (int i = 0; i < 16; i++) {
        char p[40];
        snprintf(p, sizeof p, "/dev/input/event%d", i);
        int fd = open(p, O_RDONLY | O_NONBLOCK | O_CLOEXEC);
        if (fd >= 0) inputs[ninputs++] = fd;
    }
}

static int volume_pressed(void)
{
    struct { uint32_t sec, usec; uint16_t type, code; int32_t value; } e;
    int hit = 0;
    for (int i = 0; i < ninputs; i++)
        while (read(inputs[i], &e, sizeof e) == (ssize_t)sizeof e)
            if (e.type == 1 && (e.code == 114 || e.code == 115) && e.value == 1) hit = 1;
    return hit;
}

/* 1 = hay algo al otro lado del cable, 0 = nada, -1 = no se puede saber */
static int usb_host(void)
{
    char s[32];
    if (read_file(USB_STATE, s, sizeof s) <= 0) return -1;
    return strncmp(s, "DISCONNECTED", 12) != 0;
}

static const char *session(void)
{
    int64_t t0 = now_ms(), ask_end = t0 + cfg.ask_s * 1000, hard = t0 + (int64_t)cfg.max_s * 1000;
    int64_t cable_end = t0 + 4000, lost = 0;
    int met = 0;

    slog("Pregunto por USB si hay un PC (%d s)", cfg.ask_s);
    for (;;) {
        struct pollfd p[3] = { { cfd, POLLIN, 0 }, { lsock[0], POLLIN, 0 }, { lsock[1], POLLIN, 0 } };
        poll(p, 3, 100);
        if (cfd < 0 || p[1].revents || p[2].revents) client_accept();
        if (cfd >= 0 && p[0].revents) client_read();
        int64_t t = now_ms();
        if (want_boot) return "BOOT del PC";
        if (volume_pressed()) return "tecla de volumen";
        if (t > hard) return "tope de tiempo";
        if (hello) { met = 1; lost = 0; }
        if (!met) {
            int left = (int)((ask_end - t + 999) / 1000);
            if (t > ask_end) return "el PC no ha contestado";
            if (t > cable_end && !usb_host()) return "no hay PC al otro lado del cable";
            snprintf(ui_state, sizeof ui_state, "\xc2\xbfHay un PC ah\xc3\xad? Pregunto por USB. Sigo sola en %d s", left);
        } else if (hello) {
            if (t - last_rx > cfg.idle_s * 1000) return "el PC se ha quedado callado";
            hooks_tick();
        } else {
            if (!lost) { lost = t; slog("PC desconectado; espero 5 s por si vuelve"); }
            snprintf(ui_state, sizeof ui_state, "Se ha ido el PC; sigo en %d s", (int)((lost + 5999 - t) / 1000));
            if (t - lost > 5000) return "el PC se ha ido";
        }
        ui_draw();
    }
}

static int strikes_read(void)
{
    char b[16];
    return read_file(F_STRIKES, b, sizeof b) > 0 ? atoi(b) : 0;
}

static void strikes_write(int n)
{
    char b[16];
    int k = snprintf(b, sizeof b, "%d\n", n);
    save_file(F_STRIKES, b, k, 0600);
    sync_base();
}

static int boot_main(void)
{
    char mode[16], v[PROP_VALUE_MAX];
    if (read_file(F_ARMED, mode, sizeof mode) <= 0) return 0; /* invisible */
    rtrim(mode);
    if (fork()) return 0;
    setsid();
    if (chdir("/")) return 0;
    signal(SIGPIPE, SIG_IGN);
    signal(SIGHUP, SIG_IGN);
    signal(SIGTERM, SIG_IGN);
    umask(022);

    int once = !strcmp(mode, "una"), strikes = strikes_read();
    if (once) unlink(F_ARMED); /* se gasta antes de tocar nada */
    logfd = open(F_LOG, O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, 0600);
    slog("StageZero %s, armado: %s", VERSION, once ? "solo este arranque" : "siempre");
    if (!once && strikes >= MAX_STRIKES) {
        unlink(F_ARMED);
        sync_base();
        slog("%d arranques seguidos sin terminar: me rindo y me desarmo", strikes);
        return 0;
    }
    if (prop_open()) { slog("no encuentro las propiedades de Android 4.2; no toco nada"); return 0; }
    prop_get("vold.decrypt", v);
    if (*v && strcmp(v, "trigger_restart_framework")) { slog("/data cifrada sin abrir; no toco nada"); return 0; }
    if (prop_is("sys.boot_completed", "1")) { slog("Android ya habia arrancado; no toco nada"); return 0; }

    cfg_load();
    strikes_write(strikes + 1);
    oom_shield();

    mkdir(MEM, 0755);
    if (mount("tmpfs", MEM, "tmpfs", MS_NOSUID | MS_NOATIME, "size=300m,mode=0755")) {
        slog("tmpfs: %s", strerror(errno));
        return 0;
    }
    mkdir(MEMF, 0755);
    uint8_t rnd[16] = { 0 };
    int fd = open("/dev/urandom", O_RDONLY | O_CLOEXEC);
    if (fd < 0 || read(fd, rnd, 16) != 16) { slog("sin /dev/urandom"); umount2(MEM, MNT_DETACH); return 0; }
    close(fd);
    for (int i = 0; i < 16; i++) sprintf(token + i * 2, "%02x", rnd[i]);

    int gp = -1;
    if (guardian_start(&gp)) { slog("sin guardian no congelo nada"); umount2(MEM, MNT_DETACH); return 0; }

    const char *why;
    if (boot_freeze()) why = "no he podido detener Zygote";
    else {
        slog("Zygote y SurfaceFlinger detenidos");
        fb_open();
        catfd[0] = open("/dev/log/main", O_RDONLY | O_NONBLOCK | O_CLOEXEC);
        catfd[1] = open("/dev/log/system", O_RDONLY | O_NONBLOCK | O_CLOEXEC);
        dmesg_poll();
        inputs_open();
        net_open();
        state_save();
        ui_draw();
        why = session();
    }
    slog("Sigue el arranque: %s", why);
    fb_close();
    for (int i = 0; i < ninputs; i++) close(inputs[i]);
    for (int i = 0; i < 2; i++) if (catfd[i] >= 0) close(catfd[i]);
    client_drop();
    want_boot = 0;
    boot_resume();
    frozen = 0;
    write_all(gp, "R", 1);
    close(gp);

    /* Android sigue. Esperamos a que termine para dar el arranque por bueno. */
    int64_t end = now_ms() + 10 * 60 * 1000;
    if (!hooks_active()) for (int i = 0; i < 2; i++) if (lsock[i] >= 0) { close(lsock[i]); lsock[i] = -1; }
    while (!prop_is("sys.boot_completed", "1") && now_ms() < end) { hooks_tick(); state_save(); msleep(500); }
    if (!prop_is("sys.boot_completed", "1")) slog("Android no ha terminado de arrancar en 10 min");
    else {
        slog("Android ha terminado de arrancar");
        strikes_write(0);
        booted = 1;
    }
    for (int i = 0; i < MAX_HOOKS && booted; i++)
        if (hooks[i].on && hooks[i].type == H_BOOT) hook_fire(&hooks[i], "1", "0");

    while (booted && !want_quit) {
        int stay = 0;
        for (int i = 0; i < MAX_HOOKS; i++) {
            if (hooks[i].on && hooks[i].type == H_BOOT && !hooks[i].pid) hooks[i].on = 0;
            stay |= hooks[i].on;
        }
        if (!stay && cfd < 0) break;
        struct pollfd p[3] = { { cfd, POLLIN, 0 }, { lsock[0], POLLIN, 0 }, { lsock[1], POLLIN, 0 } };
        poll(p, 3, 1000);
        if (p[1].revents || p[2].revents) client_accept();
        if (cfd >= 0 && p[0].revents) client_read();
        if (cfd >= 0 && now_ms() - last_rx > cfg.idle_s * 1000) client_drop();
        hooks_tick();
        state_save();
        if (!access(F_STOP, F_OK)) want_quit = 1; /* boton "apagar" de la app */
    }
    if (want_quit) for (int i = 0; i < MAX_HOOKS; i++) if (hooks[i].on) hook_remove(&hooks[i]);
    client_drop();
    slog("StageZero se retira");
    umount2(MEM, MNT_DETACH);
    rmdir(MEM);
    return 0;
}

/* ------------------------------------------------ instalar, armar, estado */

static char hook_path[128];

/* Busca en los .rc del ramdisk el servicio que ejecuta install-recovery.sh. */
static int hook_find(void)
{
    static char b[262144];
    DIR *d = opendir("/");
    struct dirent *e;
    while (d && !hook_path[0] && (e = readdir(d))) {
        size_t n = strlen(e->d_name);
        char p[300], *save, *l;
        if (strncmp(e->d_name, "init", 4) || n < 4 || strcmp(e->d_name + n - 3, ".rc")) continue;
        snprintf(p, sizeof p, "/%s", e->d_name);
        if (read_file(p, b, sizeof b) <= 0) continue;
        int in = 0;
        char cand[128] = "";
        for (l = strtok_r(b, "\n", &save);; l = strtok_r(NULL, "\n", &save)) {
            char svc[64], path[128];
            int sect = l && l[0] && !isspace((unsigned char)l[0]) && l[0] != '#';
            if (in && (!l || sect)) { strcpy(hook_path, cand); break; }
            if (!l) break;
            if (sect && sscanf(l, "service %63s %127s", svc, path) == 2 &&
                strstr(path, "/install-recovery.sh")) { strcpy(cand, path); in = 1; }
            else if (in && strstr(l, "disabled")) in = 0;
        }
    }
    if (d) closedir(d);
    return hook_path[0] ? 0 : -1;
}

static int system_rw(int rw)
{
    static int was_rw = -1;
    if (was_rw < 0) {
        static char m[65536];
        was_rw = 0;
        if (read_file("/proc/mounts", m, sizeof m) > 0) {
            char *s = strstr(m, " /system ");
            if (s) { char t[32], o[256]; if (sscanf(s + 9, "%31s %255s", t, o) == 2) was_rw = !strncmp(o, "rw", 2); }
        }
    }
    if (was_rw) return 0;
    return mount("", "/system", NULL, MS_REMOUNT | MS_NOATIME | (rw ? 0 : MS_RDONLY), NULL);
}

/* Devuelve el script sin nuestro bloque (memoria nueva). */
static char *strip_block(const char *s)
{
    char *o = strdup(s), *a, *b;
    while (o && (a = strstr(o, MARK_A)) && (b = strstr(a, MARK_B))) {
        b += strlen(MARK_B);
        if (*b == '\n') b++;
        memmove(a, b, strlen(b) + 1);
    }
    return o;
}

static int hook_present(void)
{
    static char b[65536];
    return !hook_find() && read_file(hook_path, b, sizeof b) > 0 && strstr(b, MARK_A);
}

static int fail(const char *what)
{
    printf("error=%s: %s\n", what, strerror(errno));
    return 1;
}

static int do_install(void)
{
    static char cur[65536], out[70000];
    if (geteuid()) { puts("error=hace falta root"); return 1; }
    if (hook_find()) { puts("error=el init de esta tablet no lanza install-recovery.sh"); return 1; }

    mkdir("/data/local", 0751);
    mkdir(BASE, 0700);
    chmod(BASE, 0700);
    struct stat st;
    int fd = open("/proc/self/exe", O_RDONLY | O_CLOEXEC);
    if (fd < 0 || fstat(fd, &st)) return fail("leer demonio");
    char *self = mmap(NULL, st.st_size, PROT_READ, MAP_PRIVATE, fd, 0);
    if (self == MAP_FAILED || save_file(F_BIN, self, st.st_size, 0700)) return fail("copiar demonio");
    close(fd);
    cfg_load();
    if (cfg_save()) return fail("configuracion");

    int existed = read_file(hook_path, cur, sizeof cur) >= 0;
    if (!existed) cur[0] = 0;
    if (strlen(cur) > sizeof cur - 1024) { puts("error=install-recovery.sh es demasiado grande"); return 1; }
    char *clean = strip_block(cur);
    if (!strstr(cur, MARK_A)) { /* primera vez: guardar copia y recordar si existia */
        if (existed) { save_file(F_ORIG, cur, strlen(cur), 0600); unlink(F_CREATED); }
        else save_file(F_CREATED, "1\n", 2, 0600);
    }
    const char *rest = clean, *shebang = "#!/system/bin/sh\n";
    int sl = (int)strlen(shebang);
    if (clean[0] == '#' && clean[1] == '!') {
        char *e = strchr(clean, '\n');
        shebang = clean;
        sl = e ? (int)(e - clean) + 1 : (int)strlen(clean);
        rest = clean + sl;
    }
    int n = snprintf(out, sizeof out, "%.*s%s" MARK_A "\n[ -x " SYS_BIN " ] && " SYS_BIN " --boot &\n" MARK_B "\n%s",
                     sl, shebang, shebang[sl - 1] == '\n' ? "" : "\n", rest);
    /* El demonio tambien va a /system/bin: desde /data el kernel le prohibe lanzar procesos (sec_restrict_fork). */
    if (system_rw(1)) return fail("montar /system para escribir");
    int rbin = save_file(SYS_BIN, self, st.st_size, 0755), ebin = errno;
    if (!rbin) chown(SYS_BIN, 0, 0);
    int rhook = 0, ehook = 0;
    if (strcmp(out, cur)) { rhook = save_file(hook_path, out, n, 0755); ehook = errno; if (!rhook) chown(hook_path, 0, 0); }
    sync();
    system_rw(0);
    if (rbin) { errno = ebin; return fail("copiar el demonio a /system"); }
    if (rhook) { errno = ehook; return fail("escribir el gancho en /system"); }
    free(clean);
    sync_base();
    puts("ok=instalado");
    return 0;
}

static int do_uninstall(void)
{
    static char cur[65536];
    if (geteuid()) { puts("error=hace falta root"); return 1; }
    unlink(F_ARMED);
    if (hook_present() && read_file(hook_path, cur, sizeof cur) > 0) {
        char *clean = strip_block(cur);
        int ours = !access(F_CREATED, F_OK) && !strcmp(clean, "#!/system/bin/sh\n");
        if (system_rw(1)) return fail("montar /system para escribir");
        int r = ours ? unlink(hook_path) : save_file(hook_path, clean, strlen(clean), 0755), e = errno;
        sync();
        system_rw(0);
        errno = e;
        if (r) return fail("quitar el gancho de /system");
    }
    if (!access(SYS_BIN, F_OK) && !system_rw(1)) { unlink(SYS_BIN); sync(); system_rw(0); }
    const char *f[] = { F_BIN, F_STRIKES, F_CONFIG, F_LOG, F_ORIG, F_CREATED };
    for (size_t i = 0; i < sizeof f / sizeof *f; i++) unlink(f[i]);
    rmdir(BASE);
    puts("ok=desinstalado");
    return 0;
}

static int do_status(void)
{
    static char b[32768];
    char m[16] = "";
    if (read_file(F_ARMED, m, sizeof m) > 0) rtrim(m);
    cfg_load();
    printf("version=%s\nroot=%d\ninstalado=%d\ngancho=%d\ngancho_ruta=%s\narmado=%s\nfallos=%d\n", VERSION, !geteuid(),
           !access(F_BIN, X_OK), hook_present(), hook_path, *m ? m : "no", strikes_read());
    printf("pregunta=%d\ninactivo=%d\nmaximo=%d\npantalla=%d\ngiro=%d\n", cfg.ask_s, cfg.idle_s, cfg.max_s, cfg.screen, cfg.rot);
    if (read_file(F_STATE, b, sizeof b) > 0) printf("--hooks--\n%s", b);
    if (read_file(F_LOG, b, sizeof b) > 0) printf("--log--\n%s", b);
    return 0;
}

static int do_arm(const char *mode)
{
    if (strcmp(mode, "una") && strcmp(mode, "siempre")) { puts("error=modo: una | siempre"); return 1; }
    if (access(F_BIN, X_OK) || !hook_present()) { puts("error=primero hay que instalar"); return 1; }
    strikes_write(0);
    if (save_file(F_ARMED, mode, strlen(mode), 0600)) return fail("armar");
    sync_base();
    printf("ok=armado %s\n", mode);
    return 0;
}

int main(int argc, char **argv)
{
    const char *a = argc > 1 ? argv[1] : "";
    if (!strcmp(a, "--boot")) return boot_main();
    if (!strcmp(a, "--install")) return do_install();
    if (!strcmp(a, "--uninstall")) return do_uninstall();
    if (!strcmp(a, "--status")) return do_status();
    if (!strcmp(a, "--arm")) return do_arm(argc > 2 ? argv[2] : "una");
    if (!strcmp(a, "--disarm")) { unlink(F_ARMED); strikes_write(0); puts("ok=desarmado"); return 0; }
    if (!strcmp(a, "--stop")) {
        if (access(F_STATE, F_OK)) { puts("ok=no habia hooks"); return 0; }
        if (save_file(F_STOP, "1", 1, 0600)) return fail("apagar hooks");
        for (int i = 0; i < 50; i++) { if (access(F_STATE, F_OK)) { puts("ok=hooks apagados"); return 0; } msleep(100); }
        puts("error=los hooks no han contestado; reinicia la tablet para apagarlos");
        return 1;
    }
    if (!strcmp(a, "--config")) {
        cfg_load();
        for (int i = 2; i < argc; i++) {
            char *eq = strchr(argv[i], '=');
            if (eq) { *eq = 0; cfg_apply(argv[i], atoi(eq + 1)); }
        }
        if (cfg_save()) return fail("configuracion");
        puts("ok=guardado");
        return 0;
    }
    puts("stagezerod " VERSION "\n--install --uninstall --arm una|siempre --disarm --stop --config clave=valor --status");
    return 2;
}
