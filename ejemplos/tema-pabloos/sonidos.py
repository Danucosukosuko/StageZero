"""Familia de sonidos del tema: sintetizador calido en La menor."""
import numpy as np, subprocess, wave, os
SR = 44100; os.makedirs("sal/snd", exist_ok=True); os.makedirs("tmp", exist_ok=True)
def hz(m): return 440*2**((m-69)/12)
def t(s): return np.arange(int(s*SR))/SR
def lp(x, fc):
    fc = np.broadcast_to(fc, x.shape); a = 1-np.exp(-2*np.pi*fc/SR); y = np.zeros_like(x)
    for _ in range(2):
        v = 0.; o = np.empty_like(x)
        for i in range(len(x)): v += a[i]*(x[i]-v); o[i] = v
        x = o
    return x
def sierra(f, n, des=.006):
    k = np.arange(n)/SR; return sum(2*((f*(1+d)*k+p) % 1)-1 for d, p in ((-des, .1), (0, .45), (des, .8)))/3
def campana(f, s, d=5., br=1.):
    k = t(s); return (np.sin(2*np.pi*f*k)+br*.45*np.sin(2*np.pi*2.01*f*k)*np.exp(-k*d)+br*.22*np.sin(2*np.pi*3.98*f*k)*np.exp(-k*d*2.2))*np.exp(-k*d)*np.minimum(1, k/.002)
def pon(b, x, en): i = int(en*SR); n = min(len(x), len(b)-i); b[i:i+n] += x[:n]
def eco(x, tm=.17, g=.33, rep=4):
    y = np.stack([x, x], 1)
    for r in range(1, rep+1):
        d = int(tm*r*SR)
        if d < len(x): y[d:, r % 2] += x[:-d]*g**r*1.3; y[d:, 1-r % 2] += x[:-d]*g**r*.5
    return y
def sala(y, s=1.4, g=.22):
    r = np.random.default_rng(3); k = t(s); h = r.standard_normal((len(k), 2))*np.exp(-k*4.6/s)[:, None]; n = len(y)+len(k); F = np.fft.rfft
    w = np.fft.irfft(F(y, n, axis=0)*F(h, n, axis=0), n, axis=0)[:len(y)]; return y+g*w/np.abs(w).max()*np.abs(y).max()
def guarda(nom, y, pico, fin=.04):
    if y.ndim == 1: y = np.stack([y, y], 1)
    n = int(fin*SR); y = y.copy(); y[-n:] *= np.linspace(1, 0, n)[:, None]**2; y = np.tanh(y/np.abs(y).max()*1.1); y = y/np.abs(y).max()*pico
    w = wave.open(f"tmp/{nom}.wav", "wb"); w.setnchannels(2); w.setsampwidth(2); w.setframerate(SR); w.writeframes((y*32767).astype("<i2").tobytes()); w.close()
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", f"tmp/{nom}.wav", "-c:a", "libvorbis", "-q:a", "5", "-map_metadata", "-1", "-fflags", "+bitexact", f"sal/snd/{nom}.ogg"], check=True)
    print(nom, round(len(y)/SR, 2), "s", os.path.getsize(f"sal/snd/{nom}.ogg"))
def encendido():
    D = 5.4; n = int(D*SR); k = t(D); b = np.zeros(n)
    for m, g in ((33, .9), (45, .7), (52, .5), (57, .5), (60, .42), (64, .42)):  b += g*sierra(hz(m), n)
    fc = np.interp(k, (0, 1.2, 3.0, 3.5, D), (90, 340, 2600, 1900, 320)); b = lp(b, fc)*np.interp(k, (0, .5, 2.9, 3.4, D-.1, D), (0, .35, .8, 1, .12, 0))
    arp = np.zeros(n)
    for i, m in enumerate((57, 64, 69, 72, 76, 72, 69, 64, 57, 64, 69, 72, 76, 81, 84, 88)): pon(arp, campana(hz(m), 1.1, 6)*(.10+.020*i), .55+i*.16)
    for m, g in ((69, .7), (76, .55), (81, .5), (88, .28)): pon(arp, campana(hz(m), 2.2, 2.3)*g, 3.15)     # sale el sol
    gol = np.sin(2*np.pi*np.cumsum(55+70*np.exp(-k*16))/SR)*np.exp(-k*3.2); pon(b, gol[:int(2*SR)]*1.1, 3.15)
    return sala(eco(arp*.75, .24, .42)+b[:, None]*.62, 2., .26)
S = {"PowerOn": lambda: (encendido(), .72, .3)}
def dos(a, b, s, d, sep): x = np.zeros(int(s*SR)); pon(x, campana(hz(a), s, d), 0); pon(x, campana(hz(b), s, d)*.9, sep); return sala(eco(x, .09, .25, 3), .5, .14)
S["Unlock"] = lambda: (dos(69, 76, .5, 9, .075), .5, .1); S["Lock"] = lambda: (dos(76, 69, .5, 9, .075), .5, .1)
def toque(f=1150, s=.07): k = t(s); return (np.sin(2*np.pi*np.cumsum(f*(1-.35*k/s))/SR)+.3*np.sin(2*np.pi*2.7*f*k)*np.exp(-k*160))*np.exp(-k*75)*np.minimum(1, k/.0008)
for nom in ("TW_Touch", "S_HW_Touch", "Effect_Tick"): S[nom] = lambda nom=nom: (toque({"TW_Touch": 1150, "S_HW_Touch": 860, "Effect_Tick": 1380}[nom]), .42, .01)
S["TW_Volume_control"] = lambda: (campana(hz(81), .14, 30), .45, .03)
def cargador():
    x = np.zeros(int(.9*SR))
    for i, m in enumerate((57, 64, 69, 76)): pon(x, campana(hz(m), .8, 6.5)*(.6+.13*i), i*.07)
    return sala(eco(x, .12, .3, 3), .7, .18)
S["Charger_Connection"] = lambda: (cargador(), .6, .12)
S["LowBattery"] = lambda: (sala(eco(sum((lambda x, m, e: (pon(x, campana(hz(m), .7, 5), e), x)[1])(np.zeros(int(1.2*SR)), m, e) for m, e in ((72, 0), (69, .2), (64, .4))), .14, .3, 3), .7, .16), .6, .15)
# --- interfaz ampliada: teclado, selección, acoplar, mensajes, cámara --------
def tecla(f, s=.05): k = t(s); return (np.sin(2*np.pi*np.cumsum(f*(1-.45*k/s))/SR)+.25*np.sin(2*np.pi*3.1*f*k)*np.exp(-k*200))*np.exp(-k*95)*np.minimum(1, k/.0005)
for nom, f in (("KeypressStandard", 980), ("KeypressReturn", 760), ("KeypressDelete", 640), ("KeypressSpacebar", 1120), ("S_SIP_Backspace", 620), ("TW_SIP", 1040)):
    S[nom] = lambda f=f: (tecla(f), .34, .008)
S["Highlight"] = lambda: (campana(hz(88), .1, 34), .4, .02)
S["HoverPointer"] = lambda: (campana(hz(84), .08, 40), .3, .02)
def escala(ms, s=.55):
    x = np.zeros(int(s*SR))
    for i, m in enumerate(ms): pon(x, campana(hz(m), .45, 7)*(.55+.1*i), i*.055)
    return sala(eco(x, .1, .28, 3), .55, .14)
S["Dock"] = lambda: (escala((57, 64, 69, 76)), .55, .1); S["Undock"] = lambda: (escala((76, 69, 64, 57)), .55, .1)
S["New_chat"] = lambda: (dos(81, 88, .4, 12, .06), .45, .08); S["Sent_chat"] = lambda: (dos(76, 83, .38, 12, .05), .45, .08)
S["VideoRecord"] = lambda: (dos(69, 69, .32, 10, .12), .5, .06)
def clic():
    k = t(.04); r = np.random.default_rng(1).standard_normal(len(k)); return (r*np.exp(-k*260)+.5*np.sin(2*np.pi*2200*k)*np.exp(-k*180))*np.minimum(1, k/.0003)
for nom in ("Shutter", "camera_click", "Camera_click_short"): S[nom] = lambda: (clic(), .5, .005)

if __name__ == "__main__":
    for nom, f in S.items(): guarda(nom, *f())
