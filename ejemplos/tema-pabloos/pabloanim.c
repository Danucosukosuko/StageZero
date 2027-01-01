/* pabloanim: sustituto de /system/bin/bootanimation para StageZero (SM-T110, Android 4.2.2).
 * Sin libc: llamadas al sistema directas. Lee un .szv (tramos RGB565) y lo pinta en fb0 hasta
 * que Android pide parar (service.bootanim.exit=1), termina de arrancar o pasan 150 s. */
typedef unsigned char u8; typedef unsigned short u16; typedef unsigned int u32; typedef int s32;
#ifndef PELI
#define PELI "/dev/stagezero/f/pabloos.szv"
#endif
static long sc(long n, long a, long b, long c, long d, long e, long f)
{
    register long r7 __asm__("r7") = n, r0 __asm__("r0") = a, r1 __asm__("r1") = b, r2 __asm__("r2") = c;
    register long r3 __asm__("r3") = d, r4 __asm__("r4") = e, r5 __asm__("r5") = f;
    __asm__ volatile("svc 0" : "+r"(r0) : "r"(r7), "r"(r1), "r"(r2), "r"(r3), "r"(r4), "r"(r5) : "memory", "cc");
    return r0;
}
#define malo(p) ((unsigned long)(p) > 0xfffff000ul)
static int abre(const char *p, int f) { return sc(5, (long)p, f, 0, 0, 0, 0); }
static void *mapa(u32 n, int prot, int fl, int fd) { return (void *)sc(192, 0, n, prot, fl, fd, 0); }
static void fin(int c) { for (;;) sc(1, c, 0, 0, 0, 0, 0); }
static u32 ms(void) { s32 t[2]; sc(263, 1, (long)t, 0, 0, 0, 0); return (u32)t[0]*1000u + (u32)t[1]/1000000u; }
static void duerme(int m) { s32 t[2] = { m/1000, (m%1000)*1000000 }; sc(162, (long)t, 0, 0, 0, 0, 0); }
void *memcpy(void *d, const void *s, u32 n) { u32 *a = d; const u32 *b = s; for (n /= 4; n; n--) *a++ = *b++; return d; }
void *memset(void *d, int c, u32 n) { u8 *a = d; while (n--) *a++ = c; return d; }
/* division entera sin libgcc: compila -nostdlib con cualquier toolchain (zig, ndk, arm-none-eabi) */
unsigned __aeabi_uidiv(unsigned a, unsigned b) { unsigned q = 0, s = 1; if (!b) return 0; while (b < a && b < 0x80000000u) { b <<= 1; s <<= 1; } while (s) { if (a >= b) { a -= b; q |= s; } b >>= 1; s >>= 1; } return q; }
unsigned long long __aeabi_uidivmod(unsigned a, unsigned b) { unsigned q = __aeabi_uidiv(a, b); return ((unsigned long long)(a - q * b) << 32) | q; }
int raise(int s) { (void)s; fin(9); return 0; }            /* la pide libgcc por la division */
static int igual(const char *a, const char *b) { while (*a && *a == *b) a++, b++; return *a == *b; }

/* propiedades de Android 4.2: fd heredado de init en ANDROID_PROPERTY_WORKSPACE=fd,tam */
static const u8 *pa; static u32 pan;
static void props(char **env)
{
    static const char k[] = "ANDROID_PROPERTY_WORKSPACE=";
    for (; *env; env++) {
        const char *e = *env; u32 i = 0; int fd = 0; u32 n = 0;
        while (k[i] && e[i] == k[i]) i++;
        if (k[i]) continue;
        for (; e[i] >= '0' && e[i] <= '9'; i++) fd = fd*10 + e[i]-'0';
        if (e[i] == ',') for (i++; e[i] >= '0' && e[i] <= '9'; i++) n = n*10 + e[i]-'0';
        void *m = mapa(n, 1, 1, fd);
        if (n >= 1024 && !malo(m) && ((u32 *)m)[2] == 0x504f5250u && ((u32 *)m)[3] == 0x45434f76u) { pa = m; pan = n; }
        return;
    }
}
static int es_uno(const char *nom)
{
    if (!pa) return 0;
    u32 c = *(volatile u32 *)pa;
    for (u32 i = 0; i < c; i++) {
        u32 o = ((const u32 *)pa)[8+i] & 0xffffff;
        if (o+128 > pan) continue;
        if (igual((const char *)pa+o, nom)) return pa[o+36] == '1' && !pa[o+37];
    }
    return 0;
}
/* setprop de toda la vida: un mensaje al socket de init. Corremos como system, que puede usar sys.* y ctl.* */
static void pon_prop(const char *n, const char *v)
{
    static u32 m[32]; static struct { u16 fam; char p[108]; } a = { 1, "/dev/socket/property_service" };
    for (u32 i = 0; i < 32; i++) m[i] = 0;
    m[0] = 1; char *o = (char *)(m+1);
    for (u32 i = 0; n[i] && i < 31; i++) o[i] = n[i];
    for (u32 i = 0; v[i] && i < 91; i++) o[32+i] = v[i];
    int s = sc(281, 1, 1, 0, 0, 0, 0); if (s < 0) return;
    if (!sc(283, s, (long)&a, sizeof a, 0, 0, 0)) { sc(4, s, (long)m, 128, 0, 0, 0); s32 pf[2] = { s, 1 }; sc(168, (long)pf, 1, 250, 0, 0, 0); }
    sc(6, s, 0, 0, 0, 0, 0);
}
static void parte(u32 n, u32 t) { char b[40]; u32 k = 0, v[2] = { n, t };
    for (int q = 0; q < 2; q++) { char d[12]; int i = 0; do d[i++] = '0'+v[q]%10; while (v[q] /= 10); while (i) b[k++] = d[--i]; b[k++] = q ? 0 : ','; }
    pon_prop("sys.pabloos.anim", b); }
struct var { u32 xres, yres, xv, yv, xo, yo, bpp, gray, rojo[3], verde[3], azul[3], tr[3], resto[20]; };
int principal(long *pila)
{
    char **arg = (char **)pila+1, **env = arg+pila[0]+1;
    int vueltas = pila[0] > 1 ? arg[1][0]-'0' : -1;              /* prueba: pabloanim N */
    static struct var v; static u32 fx[17];
    props(env);
    int fb = abre("/dev/graphics/fb0", 2), f = abre(pila[0] > 2 ? arg[2] : PELI, 0);
    if (fb < 0 || f < 0 || sc(54, fb, 0x4600, (long)&v, 0, 0, 0) || sc(54, fb, 0x4602, (long)fx, 0, 0, 0)) return 2;
    u32 smem = fx[5], paso = fx[11];                            /* fb_fix_screeninfo en 32 bits */
    u32 tam = sc(19, f, 0, 2, 0, 0, 0);                         /* lseek al final */
    const u8 *z = mapa(tam, 1, 2, f); const u32 *c = (const u32 *)z;
    if (tam < 1024 || malo(z) || c[0] != 0x31565a53u) return 3;
    u32 W = c[1], H = c[2], fps = c[3] & 255, giro = c[3] >> 31, ni = c[4], tot = c[6];
    if (v.xres != W || v.yres != H || v.bpp != 32 || paso < W*4) return 4;
    u8 *m = mapa(smem, 3, 1, fb); u32 *s = mapa(W*H*4, 3, 0x22, -1);
    if (malo(m) || malo(s)) return 5;
    u32 pag = smem/(paso*H); if (pag > v.yv/H) pag = v.yv/H;
    u32 ro = v.rojo[0], ve = v.verde[0], az = v.azul[0], al = v.tr[1] ? 0xffu << v.tr[0] : 0xff000000u;
    for (u32 j = 0; j < W*H; j++) s[j] = al;
    u32 t0 = ms(), sig = t0; u32 k = 0, n = 0;
    if (vueltas < 0) pon_prop("ctl.start", "powersnd");      /* el sonido de encendido, a la vez */
    for (;;) {
        if (vueltas < 0 && (es_uno("service.bootanim.exit") || es_uno("sys.boot_completed"))) break;
        if (ms()-t0 > 150000u) break;
        const u8 *p = z+c[7+2*k]; u32 y0 = H, y1 = 0;
        for (u32 i = c[8+2*k]; i; i--) {
            u32 d = ((const u32 *)p)[0], q = ((const u32 *)p)[1]; const u16 *x = (const u16 *)(p+8);
            if (d+q > W*H) return 6;
            u32 d0 = giro ? W*H-d-q : d, a = d0/W, b = (d0+q-1)/W; if (a < y0) y0 = a; if (b > y1) y1 = b;
            u32 *o = giro ? s+W*H-1-d : s+d; const int av = giro ? -1 : 1;
            for (u32 j = 0; j < q; j++) {
                u32 h = x[j], r = h >> 11, g = h >> 5 & 63, l = h & 31;
                o[(int)j*av] = (r << 3 | r >> 2) << ro | (g << 2 | g >> 4) << ve | (l << 3 | l >> 2) << az | al;
            }
            p += 8+((q*2+3) & ~3u);
        }
        sc(54, fb, 0x4600, (long)&v, 0, 0, 0);                   /* que pagina se ve ahora */
        u32 ver = v.yo/H; if (ver >= pag) ver = 0;
        int todo = n < 3 || n % 10 == 0;
        for (u32 g = 0; g < pag; g++) {
            int ent = todo && (g == ver || n % 20 == 0 || n < 3);
            u32 a = ent ? 0 : y0, b = ent ? H-1 : y1;
            for (u32 y = a; y <= b && y < H; y++) memcpy(m+(g*H+y)*paso, s+y*W, W*4);
        }
        n++; k++;
        if (k == tot) { k = ni+1; if (vueltas > 0 && !--vueltas) break; }
        sig += 1000/fps; s32 q = (s32)(sig-ms());
        if (q > 0) duerme(q); else if (q < -500) sig = ms();
    }
    if (vueltas < 0) parte(n, ms()-t0);                          /* fotogramas,milisegundos */
    return 0;
}
__attribute__((naked, used)) void _start(void) { __asm__("mov r0, sp\n bic sp, sp, #7\n bl principal\n bl salir\n"); }
__attribute__((used)) void salir(int c) { fin(c); }
