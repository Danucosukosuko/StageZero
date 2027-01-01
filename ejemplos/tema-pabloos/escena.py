"""Escena «Gredos neon»: cielo, sol, sierra real y rejilla. Sirve para la animacion y los fondos."""
import numpy as np, cv2, os
from PIL import Image, ImageDraw, ImageFont
W, H, HZ = 1024, 600, 398            # lienzo de la tablet y altura del horizonte
SX, SY, SR = 668, 262, 128           # sol
AMB = np.array([255, 176, 64], np.float32); ROJ = np.array([255, 70, 28], np.float32)
if not os.path.exists("perfil.npy"):
    import perfil; np.save("perfil.npy", perfil.perfil(0, -6000, -60, 40)[0])
_a = np.load("perfil.npy"); _a = (_a - _a.min()) / (_a.max() - _a.min())
CRESTA = HZ - 22 - _a * 150          # y de la cresta en cada columna
_r = np.random.default_rng(7)
EST = [(int(_r.integers(8, W-8)), int(_r.integers(-205, 250)), float(_r.uniform(.25, 1)), float(_r.uniform(0, 6.28))) for _ in range(190)]
def suave(x, a, b): t = np.clip((x-a)/(b-a), 0, 1); return t*t*(3-2*t)
def fuente(t, peso=b"Bold", ancho=100):
    f = ImageFont.truetype(r"C:\Windows\Fonts\bahnschrift.ttf", t)
    try: f.set_variation_by_axes([700 if peso == b"Bold" else 350, ancho])
    except Exception: pass
    return f
def brillo(capa, s, k): return cv2.GaussianBlur(capa, (0, 0), s) * k

def escena(fase=0., sube=1., rej=1., traza=1., cielo=1., pulso=None, alto=H, estrellas=True):
    """fase 0..1: bucle perfecto. sube: salida del sol. traza: cuanto se ha dibujado la cresta."""
    oy = (alto - H) // 2; hz = HZ + oy
    Y, X = np.mgrid[0:alto, 0:W].astype(np.float32); y = Y - oy
    im = np.zeros((alto, W, 3), np.float32)
    # cielo
    t = np.clip((y + 212) / (HZ + 212), 0, 1)
    for c, v in enumerate(((5, 9, 20, 60, 128), (7, 9, 13, 24, 46), (13, 17, 24, 30, 24))):
        im[..., c] = np.interp(t, (0, .45, .68, .88, 1), v)
    halo = np.exp(-(((X-SX)/300)**2 + ((y-SY-40)/190)**2))[..., None]
    im += halo * np.array([92, 34, 8], np.float32) * sube
    if estrellas:
        for ex, ey, b, f in EST:
            if 0 <= ey+oy < alto and ey < CRESTA[ex]-6 and (ex-SX)**2+(ey-SY)**2 > (SR+14)**2:
                k = b * (.72 + .28*np.sin(2*np.pi*fase + f)) * (1 - suave(ey, 120, 260)*.8)
                im[ey+oy, ex] += 200*k
                if b > .86: im[ey+oy, ex-1:ex+2] += 50*k; im[ey+oy-1:ey+oy+2, ex] += 50*k
    im *= cielo
    # sol con franjas que bajan
    cy = SY + (1-sube)*260
    d = np.hypot(X-SX, y-cy); disco = np.clip(SR - d + .5, 0, 1)
    v = (y-(cy-SR))/(2*SR); p = 23.; g = (y-cy-p*fase) % p
    hueco = 1.5 + 11*np.clip((y-cy+78)/(SR+40), 0, 1)
    fr = np.where(y > cy-78, np.clip(g-hueco+.5, 0, 1), 1.)
    col = np.stack([np.interp(v, (0, .5, 1), c) for c in ((255, 255, 232), (206, 128, 52), (122, 46, 34))], -1)
    sol = col * (disco*fr)[..., None]
    im = im*(1-(disco*fr)[..., None]) + sol*.93 + brillo(sol, 26, .36)*np.array([1,.8,.7],np.float32)
    # sierra
    cr = CRESTA[None, :] ; m = np.clip(y - cr + .5, 0, 1)[..., None]
    prof = np.clip((y-cr)/120, 0, 1)[..., None]
    im = im*(1-m) + m*(np.array([13, 11, 16])*(1-prof) + np.array([34, 16, 12])*prof)*cielo
    lin = np.zeros((alto, W), np.float32); n = int(traza*(W-1))
    if n > 1:
        pts = np.stack([np.arange(n+1), CRESTA[:n+1]+oy], 1); cv2.polylines(lin, [np.round(pts*16).astype(np.int32)], False, 1., 2, cv2.LINE_AA, 4)
        # crestas interiores, tenues, para dar volumen
    L = np.clip(lin, 0, 1)
    im += (L[..., None]*AMB*.95 + brillo(L, 5, 2.2)[..., None]*AMB*.5 + brillo(L, 16, 3.4)[..., None]*ROJ*.32)
    px = None
    if traza < 1: px = n
    elif pulso is not None: px = int(pulso*(W+160))-80
    if px is not None and -80 <= px < W+80:
        q = int(np.clip(px, 0, W-1)); dd = (X-px)**2 + (y-CRESTA[q])**2
        im += (np.exp(-dd/18)*255)[..., None] + np.exp(-dd/420)[..., None]*AMB*.9
    # suelo: rejilla en perspectiva
    s = np.clip(y-HZ, 0, None); sue = y >= HZ
    z = np.where(sue, 150./np.maximum(s, .6), 0)
    base = np.stack([12+26*np.exp(-s/40), 8+8*np.exp(-s/40), 14+2*np.exp(-s/40)], -1)*cielo
    im = np.where(sue[..., None], base, im)
    if rej > 0:
        u = (X-512)*z/78.; fu = np.abs(u-np.round(u))/np.maximum(z/78., 1e-4)
        w = z*2.6+fase; fw = np.abs(w-np.round(w)); dz = np.maximum(z*2.6/np.maximum(s, .6), 1e-4); fw = fw/dz; av = np.clip((78/np.maximum(z, .1)-3)/9, 0, 1); ah = np.clip((.30-dz)/.16, 0, 1)
        gr = np.maximum(np.exp(-(fu/1.0)**2)*av, np.exp(-(fw/1.0)**2)*ah) + .30*np.maximum(np.exp(-(fu/4)**2)*av, np.exp(-(fw/3)**2)*ah)
        k = (suave(s, 0, 26)*.25+.75)*np.clip(1.15-s/360, .35, 1)
        mez = np.clip(s/170, 0, 1)[..., None]; cg = ROJ*(1-mez)+AMB*mez
        im += np.where(sue, gr*k*rej*suave(rej*900-np.abs(X-512), 0, 90), 0)[..., None]*cg*.72
        ref = np.exp(-((X-SX)/(70+s*.7))**2)*np.exp(-s/110)*sue*sube
        im += ref[..., None]*np.array([120, 46, 12])*rej
    hl = np.exp(-((y-HZ)/1.3)**2)+.35*np.exp(-((y-HZ)/7)**2)
    im += (hl*suave(rej*900-np.abs(X-512), 0, 90) if rej < 1 else hl)[..., None]*np.array([255, 120, 44])*.8*min(1, rej*3)
    return im
_B = np.array([[0,8,2,10],[12,4,14,6],[3,11,1,9],[15,7,13,5]], np.float32)/16-.47
def a565(im):
    h, w = im.shape[:2]; b = np.tile(_B, (h//4+1, w//4+1))[:h, :w]; im = np.clip(im, 0, 255)
    r = np.clip(np.floor(im[..., 0]/255*31+.5+b), 0, 31).astype(np.uint16); g = np.clip(np.floor(im[..., 1]/255*63+.5+b), 0, 63).astype(np.uint16); z = np.clip(np.floor(im[..., 2]/255*31+.5+b), 0, 31).astype(np.uint16)
    return r << 11 | g << 5 | z
def de565(p): return np.stack([(p >> 11)*255//31, (p >> 5 & 63)*255//63, (p & 31)*255//31], -1).astype(np.uint8)
def rotulo(t):
    """Capa RGBA del titulo en el tiempo t (0..1 de aparicion)."""
    c = Image.new("L", (W, H), 0); d = ImageDraw.Draw(c); f = fuente(86); x = 52
    for i, ch in enumerate("PabloOS"):
        k = float(suave(t*9-i, 0, 1.6)); d.text((x, 84+(1-k)*26), ch, font=f, fill=int(255*k)); x += d.textlength(ch, font=f)
    k = float(suave(t, .7, 1)); f2 = fuente(20, b"L", 100); xx = 56
    for ch in "ARRANCANDO CON STAGEZERO": d.text((xx, 184), ch, font=f2, fill=int(215*k)); xx += d.textlength(ch, font=f2)+2.1
    return np.asarray(c, np.float32)/255
def con_rotulo(im, t):
    if t <= 0: return im
    a = rotulo(t); Y = np.linspace(0, 1, H)[:, None]; g = np.clip((Y*H-88)/84, 0, 1)[..., None]
    col = np.array([255, 236, 190])*(1-g)+np.array([255, 158, 52])*g
    return im*(1-a[..., None]) + a[..., None]*col + brillo(a, 11, .55)[..., None]*ROJ*.8
if __name__ == "__main__":
    im = con_rotulo(escena(), 1); Image.fromarray(de565(a565(im))).save("sal/escena.png")
