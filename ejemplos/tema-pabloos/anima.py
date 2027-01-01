"""Genera pablos.szv: cabecera + fotogramas delta RGB565. Intro (sin repetir) + bucle."""
import struct, sys, numpy as np
from concurrent.futures import ProcessPoolExecutor
from escena import *
FPS, NI, NL = 20, 76, 40
def cuadro(i):
    if i < NI:
        t = i/(NI-1)
        im = escena(fase=(i-NI)%NL/NL, cielo=float(suave(t, .0, .40)), traza=float(suave(t, .10, .78)), sube=float(suave(t, .25, .97)), rej=float(suave(t, .0, .55)))
        im = con_rotulo(im, float(np.clip((t-.52)/.44, 0, 1)))
    else:
        f = (i-NI)/NL; im = con_rotulo(escena(fase=f, pulso=f), 1)
    return a565(im)
def delta(a, b):
    """Tramos cambiados: u32 desde, u32 cuantos, u16[] pixeles. Une huecos cortos."""
    c = np.flatnonzero(a.ravel() != b.ravel()); out = []; B = b.ravel()
    if not len(c): return b"", 0
    cor = np.flatnonzero(np.diff(c) > 6); ini = np.r_[c[0], c[cor+1]]; fin = np.r_[c[cor], c[-1]]+1
    for p, q in zip(ini.tolist(), fin.tolist()):
        d = B[p:q].tobytes(); out.append(struct.pack("<II", p, q-p)+d+b"\0"*(-len(d) % 4))
    return b"".join(out), len(ini)
if __name__ == "__main__":
    with ProcessPoolExecutor(8) as ex: F = list(ex.map(cuadro, range(NI+NL), chunksize=4))
    # intro con perdida imperceptible: un pixel solo se toca si se aparta del objetivo mas de ~3 %
    vis = np.zeros_like(F[0]); G = []
    for i, f in enumerate(F):
        if i < NI-1:
            d = np.abs(de565(f).astype(np.int16)-de565(vis)).max(-1); vis = np.where(d > 9, f, vis)
        else: vis = f
        G.append(vis)
    F = G; np.save("tmp/F.npy", np.stack(F))
    negro = np.zeros_like(F[0]); sec = [(negro, F[0])] + list(zip(F, F[1:])) + [(F[-1], F[NI])]   # el ultimo cierra el bucle
    ds = [delta(a, b) for a, b in sec]; cab = struct.pack("<4s6I", b"SZV1", W, H, FPS, NI, NL, len(ds)); off = len(cab)+8*len(ds); idx = b""
    for d, n in ds: idx += struct.pack("<II", off, n); off += len(d)
    szv = bytearray(cab+idx+b"".join(d for d, _ in ds)); open("sal/pabloos.szv", "wb").write(szv)
    g = bytearray(szv); struct.pack_into("<I", g, 12, struct.unpack_from("<I", g, 12)[0] | 1 << 31); open("sal/pabloos_giro.szv", "wb").write(g)   # girado 180 (para paneles invertidos como la SM-T110)
    print("MB", round(off/1e6, 1), "intro", round(sum(len(d) for d, _ in ds[:NI])/1e6, 1), "bucle", round(sum(len(d) for d, _ in ds[NI:])/1e6, 1))
    Image.fromarray(np.vstack([np.hstack([de565(F[i])[::2, ::2] for i in r]) for r in ((6, 18, 30), (42, 54, 66), (80, 95, 110))])).save("sal/hoja_anim.png")
    import subprocess; p = subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "1024x600", "-r", str(FPS), "-i", "-", "-pix_fmt", "yuv420p", "-crf", "16", "sal/anim.mp4"], stdin=subprocess.PIPE)
    for f in F+F[NI:]*2: p.stdin.write(de565(f).tobytes())
    p.stdin.close(); p.wait()
