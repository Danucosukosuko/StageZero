"""Fabrica los .apk del tema a partir de los originales: orig/*.apk -> sal/*.apk"""
import sys, io, re, struct, zipfile, zlib, os
sys.dont_write_bytecode = True; _aqui = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, next(p for p in (os.path.join(_aqui, "..", "..", "pc"), os.path.join(_aqui, "repo", "pc")) if os.path.exists(os.path.join(p, "stagezero.py"))))
import numpy as np, warnings; warnings.filterwarnings("ignore")
from PIL import Image, ImageDraw
import stagezero as sz
u16, u32 = sz._u16, sz._u32
TONO = 33.                                                    # ambar
def tinte(rgb, modo=0):
    """rgb float 0..1 (...,3) -> ambar con la misma luz. modo: 0 solo azules, 1 +verdes, 2 agresivo (casi todo)."""
    mx, mn = rgb.max(-1), rgb.min(-1); d = mx-mn; S = d/np.maximum(mx, 1e-6); r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]; dd = np.maximum(d, 1e-6)
    h = np.where(mx == r, (g-b)/dd % 6, np.where(mx == g, (b-r)/dd+2, (r-g)/dd+4))*60
    lo, hi = ((158, 268), (75, 268), (16, 346))[modo]
    k = np.clip((h-lo)/8, 0, 1)*np.clip((hi-h)/8, 0, 1)*(S > .06)
    t = TONO/60; c = np.stack([np.full_like(mx, 1.), np.full_like(mx, t), np.zeros_like(mx)], -1)   # tono puro
    S2 = np.clip(S*1.05, 0, 1)[..., None]; n = mx[..., None]*(1-S2+S2*c)
    return rgb*(1-k[..., None])+n*k[..., None], k
def color(v):
    a = np.array([[(v >> 16 & 255), (v >> 8 & 255), (v & 255)]], np.float32)/255; n, k = tinte(a)
    if k[0] < .01: return v
    q = np.round(n[0]*255).astype(int); return v & 0xff000000 | int(q[0]) << 16 | int(q[1]) << 8 | int(q[2])
def trozos(b):
    o = 8
    while o < len(b):
        n = struct.unpack_from(">I", b, o)[0]; yield b[o+4:o+8], b[o:o+12+n]; o += 12+n
def png(b, f):
    """Transforma los pixeles de un PNG conservando los trozos de nine-patch compilado (npTc...)."""
    im = Image.open(io.BytesIO(b)).convert("RGBA"); a = np.asarray(im).astype(np.float32); n = f(a)
    if n is None: return None
    s = io.BytesIO(); Image.fromarray(np.clip(np.round(n), 0, 255).astype(np.uint8), "RGBA").save(s, "PNG", compress_level=7)
    np9 = b"".join(c for t, c in trozos(b) if t[:2] == b"np"); out = [s.getvalue()[:8]]
    for t, c in trozos(s.getvalue()):
        if t == b"IDAT" and np9: out.append(np9); np9 = b""
        out.append(c)
    return b"".join(out)
VERDES = re.compile(r"batter|btn_check|btn_radio|switch|stat_sys|quick_panel|toggle|seekbar|progress")
NO = re.compile(r"flag|emo|wallpaper|ic_maps|airmove|country|/help_|gesture_|gallery")
DENS = re.compile(r"res/drawable(?!.*-(?:hdpi|xhdpi|xxhdpi|ldpi|sw3\d\ddp|sw4\d\ddp|sw800dp))[^/]*/")
def recolor(n, modo=0):
    if VERDES.search(n): modo = max(modo, 1)
    def f(a):
        r, k = tinte(a[..., :3]/255, modo); viv = (k > .05) & (a[..., 3] > 8)
        if viv.sum() < 3: return None
        return np.dstack([r*255, a[..., 3]])
    return f
def xml(b):
    """Colores escritos a mano dentro de layouts, selectores y formas."""
    if len(b) < 16 or u16(b, 0) != 3: return None
    x = bytearray(b); o = 8; c = 0
    while o+8 <= len(x):
        t, hs, tam = struct.unpack_from("<HHI", x, o)
        if tam < 8: break
        if t == 0x102:
            ini, paso, n = struct.unpack_from("<HHH", x, o+24)
            for i in range(n):
                p = o+16+ini+paso*i
                if 0x1c <= x[p+15] <= 0x1f:
                    v = u32(x, p+16); w = color(v)
                    if w != v: struct.pack_into("<I", x, p+16, w); c += 1
        o += tam
    return bytes(x) if c else None
def tabla(r):
    """Colores de resources.arsc, tambien los que van dentro de estilos."""
    b = r.b; o = r.cola; c = 0
    def val(q):
        nonlocal c
        if 0x1c <= b[q+3] <= 0x1f:
            v = u32(b, q+4); w = color(v)
            if w != v: struct.pack_into("<I", b, q+4, w); c += 1
    while o < len(b):
        tipo, hs, tam = struct.unpack_from("<HHI", b, o)
        if tipo == 0x200:
            p = o+hs
            while p < o+tam:
                t, h, n = struct.unpack_from("<HHI", b, p)
                if t == 0x201:
                    cu, ini = u32(b, p+12), u32(b, p+16)
                    for i in range(cu):
                        e = u32(b, p+h+4*i)
                        if e == 0xffffffff: continue
                        e += p+ini
                        if u16(b, e+2) & 1:
                            for j in range(u32(b, e+12)): val(e+u16(b, e)+12*j+4)
                        else: val(e+u16(b, e))
                p += n
        o += tam
    return c
def rehacer(b, cambios):
    """Como rehacer_apk de StageZero, pero con muchos ficheros en una pasada."""
    z = zipfile.ZipFile(io.BytesIO(b)); sal, cen = bytearray(), bytearray(); u = set()
    for i in z.infolist():
        o = i.header_offset; ini = o+30+u16(b, o+26)+u16(b, o+28); d, met, crc, tam = b[ini:ini+i.compress_size], i.compress_type, i.CRC, i.file_size
        if i.filename in cambios: u.add(i.filename); d = cambios[i.filename]; met, crc, tam = 0, zlib.crc32(d), len(d)
        if i.filename in cambios and i.compress_type == 8:
            co = zlib.compressobj(9, 8, -15); d = co.compress(d)+co.flush(); met = 8
        n = b[o+30:o+30+u16(b, o+26)]; t = i.date_time; pos = len(sal); rel = -(pos+30+len(n)) % 4 if met == 0 else 0
        com = struct.pack("<HHHHIII", i.flag_bits & ~8, met, t[3] << 11 | t[4] << 5 | t[5]//2, (t[0]-1980) << 9 | t[1] << 5 | t[2], crc, len(d), tam)
        sal += b"PK\3\4\x14\0"+com+struct.pack("<HH", len(n), rel)+n+b"\0"*rel; sal += d
        cen += b"PK\1\2\x14\0\x14\0"+com+struct.pack("<HHHHHII", len(n), 0, 0, 0, i.internal_attr, i.external_attr, pos)+n
    assert u == set(cambios), set(cambios)-u
    c = len(z.infolist()); return bytes(sal+cen+b"PK\5\6"+struct.pack("<HHHHIIH", 0, 0, c, c, len(cen), len(sal), 0))
def bateria(nivel, modo, w=21, h=24):
    """El nivel de bateria es un sol que se va llenando."""
    k = 12; im = Image.new("RGBA", (w*k, h*k)); d = ImageDraw.Draw(im); cx, cy, r = w*k/2, h*k/2, 8.6*k
    c = (255, 74, 48) if modo == "red" or nivel <= 10 else (255, 176, 64); d.ellipse((cx-r, cy-r, cx+r, cy+r), fill=(0, 0, 0, 90), outline=c+(255,), width=int(1.3*k))
    m = Image.new("L", im.size); dm = ImageDraw.Draw(m); q = r-2.2*k; dm.ellipse((cx-q, cy-q, cx+q, cy+q), fill=255); dm.rectangle((0, 0, w*k, cy+q-2*q*nivel/100), fill=0)
    for j in range(3): y = cy+q*(.12+.33*j); dm.rectangle((0, y, w*k, y+(.55+.3*j)*k), fill=0)
    im.paste(Image.new("RGBA", im.size, c+(255,)), (0, 0), m)
    if modo == "charge": d.polygon([(cx+x*k, cy+y*k) for x, y in ((1.8, -7), (-4, 1), (-.4, 1), (-1.8, 7), (4, -1.4), (.4, -1.4))], fill=(255, 255, 255, 255), outline=(40, 16, 6, 255), width=int(.7*k))
    if modo == "not_charge":
        for a in ((-1, -1, 1, 1), (-1, 1, 1, -1)): d.line([cx+3.6*k*a[0], cy+3.6*k*a[1], cx+3.6*k*a[2], cy+3.6*k*a[3]], fill=(40, 16, 6, 255), width=int(3.2*k)); d.line([cx+3.3*k*a[0], cy+3.3*k*a[1], cx+3.3*k*a[2], cy+3.3*k*a[3]], fill=(255, 255, 255, 255), width=int(1.7*k))
    return im.resize((w, h), Image.LANCZOS)
def enc(im, fmt, **k):
    s = io.BytesIO(); im.save(s, fmt, **k); return s.getvalue()
# ---- iconos propios de PabloOS (teja ambar con atardecer de Gredos + simbolo) ----
BL = (255, 255, 255, 255); HU = (40, 17, 7, 255)
def rr(d, box, rad, **kw):
    """Rectangulo redondeado relleno, compatible con cualquier Pillow."""
    x0, y0, x1, y1 = box; d.rectangle((x0+rad, y0, x1-rad, y1), **kw); d.rectangle((x0, y0+rad, x1, y1-rad), **kw)
    for cx, cy in ((x0+rad, y0+rad), (x1-rad, y0+rad), (x0+rad, y1-rad), (x1-rad, y1-rad)):
        d.ellipse((cx-rad, cy-rad, cx+rad, cy+rad), **kw)
def _simbolo(d, S, kind):
    c = S/2
    if kind == "gear":
        R, r = S*.30, S*.12
        for i in range(8):
            a = i*np.pi/4; d.line((c+r*np.cos(a), c+r*np.sin(a), c+R*np.cos(a), c+R*np.sin(a)), fill=BL, width=int(S*.11))
        d.ellipse((c-S*.22, c-S*.22, c+S*.22, c+S*.22), fill=BL); d.ellipse((c-S*.10, c-S*.10, c+S*.10, c+S*.10), fill=HU)
    elif kind == "person":
        d.ellipse((c-S*.15, S*.20, c+S*.15, S*.50), fill=BL); d.pieslice((c-S*.27, S*.52, c+S*.27, S*.98), 180, 360, fill=BL)
    elif kind == "folder":
        d.polygon([(S*.18, S*.34), (S*.42, S*.34), (S*.50, S*.42), (S*.82, S*.42), (S*.82, S*.72), (S*.18, S*.72)], fill=BL)
    elif kind == "calc":
        rr(d, (S*.28, S*.16, S*.72, S*.84), int(S*.06), fill=BL); d.rectangle((S*.34, S*.22, S*.66, S*.34), fill=HU)
        for i in range(3):
            for j in range(3): x = S*.35+j*S*.11; y = S*.42+i*S*.13; d.ellipse((x, y, x+S*.07, y+S*.07), fill=HU)
    elif kind == "globe":
        R = S*.30; d.ellipse((c-R, c-R, c+R, c+R), outline=BL, width=int(S*.05)); d.ellipse((c-R*.45, c-R, c+R*.45, c+R), outline=BL, width=int(S*.04))
        d.line((c-R, c, c+R, c), fill=BL, width=int(S*.04)); d.arc((c-R, c-R*.4, c+R, c+R*1.6), 180, 360, fill=BL, width=int(S*.035)); d.arc((c-R, c-R*1.6, c+R, c+R*.4), 0, 180, fill=BL, width=int(S*.035))
    elif kind == "camera":
        rr(d, (S*.16, S*.34, S*.84, S*.78), int(S*.06), fill=BL); d.rectangle((S*.32, S*.26, S*.50, S*.36), fill=BL)
        d.ellipse((c-S*.14, S*.44, c+S*.14, S*.72), fill=HU); d.ellipse((c-S*.085, S*.49, c+S*.085, S*.665), fill=BL)
    elif kind == "calendar":
        rr(d, (S*.18, S*.26, S*.82, S*.80), int(S*.05), fill=BL); d.rectangle((S*.18, S*.26, S*.82, S*.40), fill=(255, 150, 40, 255))
        for x in (S*.33, S*.61): d.rectangle((x, S*.17, x+S*.06, S*.31), fill=BL)
        for i in range(2):
            for j in range(3): x = S*.29+j*S*.17; y = S*.48+i*S*.14; d.ellipse((x, y, x+S*.08, y+S*.08), fill=HU)
    elif kind == "music":
        d.ellipse((S*.24, S*.60, S*.42, S*.75), fill=BL); d.ellipse((S*.58, S*.54, S*.76, S*.69), fill=BL)
        d.rectangle((S*.39, S*.26, S*.43, S*.68), fill=BL); d.rectangle((S*.73, S*.20, S*.77, S*.62), fill=BL); d.polygon([(S*.39, S*.26), (S*.77, S*.20), (S*.77, S*.33), (S*.39, S*.39)], fill=BL)
    elif kind == "film":
        rr(d, (S*.16, S*.30, S*.84, S*.70), int(S*.03), fill=BL)
        for i in range(5): x = S*.20+i*S*.14; d.rectangle((x, S*.32, x+S*.06, S*.38), fill=HU); d.rectangle((x, S*.62, x+S*.06, S*.68), fill=HU)
        d.rectangle((S*.16, S*.47, S*.84, S*.53), fill=HU)
    elif kind == "mountain":
        d.polygon([(S*.14, S*.74), (S*.40, S*.34), (S*.56, S*.56), (S*.70, S*.40), (S*.88, S*.74)], fill=BL)
def icono(size, kind):
    S = size*4; yy = np.linspace(0, 1, S)[:, None, None]
    grad = (np.array([58, 24, 10])*(1-yy)+np.array([130, 60, 20])*yy).astype(np.uint8)
    im = Image.fromarray(np.repeat(grad, S, axis=1), "RGB").convert("RGBA"); d = ImageDraw.Draw(im)
    d.ellipse((S*.12, S*.52, S*.88, S*1.08), fill=(255, 150, 45, 95))   # resplandor de sol
    _simbolo(d, S, kind)
    m = Image.new("L", (S, S), 0); rr(ImageDraw.Draw(m), (0, 0, S-1, S-1), int(S*.22), fill=255)
    out = Image.new("RGBA", (S, S), (0, 0, 0, 0)); out.paste(im, (0, 0), m)
    return out.resize((size, size), Image.LANCZOS)
def iconos_manifiesto(x):
    """Identificadores de recurso usados como icono de la app y de sus actividades del lanzador."""
    pool = sz.Cadenas(x, 8); o = 8+pool.tam; ids = []; out = []; pila = []
    while o < len(x):
        tipo, hs, tam = struct.unpack_from("<HHI", x, o)
        if tipo == 0x180:
            ids = struct.unpack_from("<%dI" % ((tam-hs)//4), x, o+hs)
        elif tipo == 0x102:
            nombre = pool[u32(x, o+20)]; ini, paso, n = struct.unpack_from("<HHH", x, o+24); at = {}
            for i in range(n):
                p = o+16+ini+paso*i; k = u32(x, p+4)
                if k < len(ids): at[ids[k]] = (x[p+15], u32(x, p+16))
            ic, nom = at.get(0x01010002), at.get(0x01010003)
            if nombre == "application" and ic: out.append(ic)
            pila.append([nombre, ic, False])
            if nombre == "category" and nom and nom[0] == 3 and pool[nom[1]] == "android.intent.category.LAUNCHER":
                for e in pila:
                    if e[0] in ("activity", "activity-alias"): e[2] = True
        elif tipo == 0x103 and pila:
            nombre, ic, lanz = pila.pop()
            if lanz and ic: out.append(ic)
        o += tam
    return [e[1] for e in out if e and e[0] == 1]
def fondos():
    import escena as E
    G = E.de565(E.a565(E.escena(fase=0, alto=1024))); blo = Image.fromarray(G)
    f = E.escena(fase=0, alto=1024); Y = np.linspace(0, 1, 1024)[:, None, None]; ini = Image.fromarray(E.de565(E.a565(f*(.42+.14*Y))))
    return blo, ini
TEXTOS = {
 "framework-res": {"string/lockscreen_unlock_guide_text": "Desliza para subir al Almanzor", "string/lockscreen_charged": "Depósito lleno", "string/lockscreen_low_battery": "Sin gasolina: conéctame", "string/global_action_power_off": "Apagar motores", "string/global_action_restart": "Salto al hiperespacio", "string/global_actions": "Puesto de mando", "string/power_dialog": "Puesto de mando", "string/power_off": "Apagar motores", "string/shutdown_progress": "Se pone el sol…", "string/shutdown_confirm": "PabloOS se va a dormir", "string/restart_confirm": "PabloOS va a saltar al hiperespacio", "string/description_target_unlock_tablet": "Desliza para subir al Almanzor."},
 "SystemUI": {"string/quick_settings_battery_charged_label": "Depósito lleno"}, "twframework-res": {}, "SecLauncher3": {}, "SecSettings": {},
 "SecContacts": {}, "SecTabletCalculator2": {}, "SecTabletMyFiles": {},
 "SecBrowser": {}, "SamsungCamera": {}, "SecCalendar_Tablet": {}, "SecTabletMusicPlayer_S1": {}, "SecVideoList2": {}, "SamsungIME": {}}
# Glosario «PabloOS»: reemplazo literal de textos que aparezcan tal cual en cualquier APK (los que no existan se saltan).
GLOSARIO = {"Ajustes": "Centro de mando", "Batería": "Gasolina", "Almacenamiento": "Depósito", "Pantalla": "Ventana al Gredos",
 "Sonido": "Eco del valle", "Brillo": "Luz del sol", "Fondos de pantalla": "Paisajes de Gredos", "Fondo de pantalla": "Paisaje de Gredos",
 "Fecha y hora": "Hora solar", "Cargando": "Repostando", "Cargado": "Depósito lleno", "Cargada": "Depósito lleno", "Aplicaciones": "Trastos",
 "Acerca del dispositivo": "Acerca de PabloOS", "Acerca del tablet": "Acerca de PabloOS", "Ubicación": "Posición en Gredos",
 "Apagar": "Apagar motores", "Reiniciar": "Salto al hiperespacio", "Modo avión": "Modo Gredos", "Desconocido": "En la sierra"}
# Nombre con el que sale cada app en el lanzador (se saca del android:label del manifiesto).
ETIQUETAS = {"SecSettings": "Centro de mando", "SecContacts": "Gente", "SecTabletCalculator2": "Cuentas", "SecTabletMyFiles": "Trastero",
             "SecBrowser": "Red", "SamsungCamera": "Cámara", "SecCalendar_Tablet": "Calendario", "SecTabletMusicPlayer_S1": "Música", "SecVideoList2": "Cine"}
# Icono propio del lanzador para cada app (teja PabloOS + simbolo blanco).
ICONOS = {"SecSettings": "gear", "SecContacts": "person", "SecTabletCalculator2": "calc", "SecTabletMyFiles": "folder",
          "SecBrowser": "globe", "SamsungCamera": "camera", "SecCalendar_Tablet": "calendar", "SecTabletMusicPlayer_S1": "music", "SecVideoList2": "film"}
# Apps con recolor AGRESIVO (todo el color a ambar, no solo los azules) para borrar el rastro de TouchWiz.
AGRESIVO = {"SystemUI", "SecLauncher3", "SecSettings", "SecContacts", "SecTabletCalculator2", "SecTabletMyFiles",
            "SecBrowser", "SamsungCamera", "SecCalendar_Tablet", "SecTabletMusicPlayer_S1", "SecVideoList2", "SamsungIME"}
def fabrica(apk):
    b = open(f"orig/{apk}.apk", "rb").read(); z = zipfile.ZipFile(io.BytesIO(b)); cam = {}; ni = nx = 0
    for i in z.infolist():
        n = i.filename
        if n.startswith("res/") and n.endswith(".xml"):
            x = xml(z.read(n))
            if x: cam[n] = x; nx += 1
        elif n.endswith(".png") and DENS.match(n) and not NO.search(n):
            m = re.search(r"tw_stat_sys_battery_(?:(charge|not_charge)_)?(\d+)(_red)?\.png", n)
            if m and "sw600dp" in n: cam[n] = enc(bateria(int(m[2]), "red" if m[3] else m[1]), "PNG"); continue
            try: p = png(z.read(n), recolor(n, 2 if apk in AGRESIVO else 0))
            except Exception as e: print("  salto", n, e); continue
            if p: cam[n] = p; ni += 1
    r = sz.Recursos(z.read("resources.arsc")); ant = [(a, n, i) for a, n, i, _ in r.entradas()]; nt = 0
    for k, v in TEXTOS[apk].items():
        try: nt += r.pon(k, v, "es")
        except sz.ErrorTablet as e: print("  texto", k, e)
    if apk == "framework-res": nt += r.pon("string/lockscreen_plugged_in", "Repostando: %d %%", "es")
    ng = 0
    for v, n in GLOSARIO.items():
        try: ng += r.texto(v, n)
        except sz.ErrorTablet: pass
    nt += ng
    if apk in ETIQUETAS:
        try:
            for tipo, val in sz.etiquetas_manifiesto(z.read("AndroidManifest.xml")):
                if tipo == 1:                                   # el label apunta a un recurso
                    try: nt += r.pon(val, ETIQUETAS[apk])
                    except sz.ErrorTablet: pass
        except Exception as e: print("  etiqueta", apk, e)
    nc = tabla(r); nue = r.bytes(); assert [(a, n, i) for a, n, i, _ in sz.Recursos(nue).entradas()] == ant; cam["resources.arsc"] = nue
    ni_ic = 0
    if apk in ICONOS:
        try:
            ids = set(iconos_manifiesto(z.read("AndroidManifest.xml"))); bb = r.b; znom = set(z.namelist()); fich = set()
            for rid, nom, idi, o in r.entradas():
                if rid in ids and bb[o+3] == 3:
                    fn = r.pool[u32(bb, o+4)]
                    if fn.endswith(".png") and fn in znom: fich.add(fn)
            for fn in fich:
                w, h = Image.open(io.BytesIO(z.read(fn))).size; cam[fn] = enc(icono(min(w, h), ICONOS[apk]), "PNG"); ni_ic += 1
        except Exception as e: print("  iconos", apk, e)
    if apk == "framework-res":
        blo, ini = fondos()
        for n in z.namelist():
            if not re.search(r"sw600dp.*default_wallpaper", n): continue
            im = Image.open(io.BytesIO(z.read(n))); f = blo if "keyguard" in n else ini; w, h = im.size; e = max(w, h)
            f = f.resize((e, e), Image.LANCZOS).crop(((e-w)//2, (e-h)//2, (e-w)//2+w, (e-h)//2+h)); cam[n] = enc(f, "PNG") if n.endswith("png") else enc(f, "JPEG", quality=94, subsampling=0)
    s = rehacer(b, cam); zs = zipfile.ZipFile(io.BytesIO(s)); assert zs.testzip() is None and zs.namelist() == z.namelist() and zs.read("resources.arsc") == nue
    open(f"sal/{apk}.apk", "wb").write(s); return f"{apk}: {ni} imagenes, {ni_ic} iconos, {nx} xml, {nc} colores de tabla, {nt} textos, {len(s)/1e6:.1f} MB (antes {len(b)/1e6:.1f})"
if __name__ == "__main__":
    from concurrent.futures import ProcessPoolExecutor
    with ProcessPoolExecutor(5) as ex:
        for t in ex.map(fabrica, sys.argv[1:] or list(TEXTOS)): print(t)
