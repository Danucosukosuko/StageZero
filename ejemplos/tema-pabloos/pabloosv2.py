"""PabloOS «Gredos neon»: tema completo para la SM-T110 con StageZero. Todo en memoria.

    python pon_tema.py

Con el demonio instalado en /system ya puede ejecutar ordenes (t.shell, t.al_*).
Un reinicio sin PC devuelve la tablet a su estado normal (salvo la hora, que se queda puesta).
"""
import os, struct, time
from stagezero import hook

AQUI = os.path.dirname(os.path.abspath(__file__))
GIRO = True            # gira la animacion 180 grados; cambialo si la ves boca abajo
def ruta(*p): return os.path.join(AQUI, *p)
def lee(*p):
    with open(ruta(*p), "rb") as f: return f.read()

APKS = {"framework-res": "/system/framework/", "twframework-res": "/system/framework/", "SystemUI": "/system/app/",
        "SecLauncher3": "/system/app/", "SecSettings": "/system/app/",
        "SecContacts": "/system/app/", "SecTabletCalculator2": "/system/app/", "SecTabletMyFiles": "/system/app/",
        "SecBrowser": "/system/app/", "SamsungCamera": "/system/app/", "SecCalendar_Tablet": "/system/app/",
        "SecTabletMusicPlayer_S1": "/system/app/", "SecVideoList2": "/system/app/", "SamsungIME": "/system/app/"}

FUENTE = True          # cambia la tipografia de TODA la interfaz; ponlo a False si algo se ve raro
# La familia por defecto (sans-serif) usa estos 4 ficheros (DroidSans.ttf es un enlace a Roboto-Regular).
# Pon tus .ttf en la carpeta fuentes/ con estos nombres. El ejemplo usa Segoe UI (copiala de C:\Windows\Fonts).
FUENTES = {"/system/fonts/Roboto-Regular.ttf": "Regular.ttf", "/system/fonts/Roboto-Bold.ttf": "Bold.ttf",
           "/system/fonts/Roboto-Italic.ttf": "Italic.ttf", "/system/fonts/Roboto-BoldItalic.ttf": "BoldItalic.ttf"}

# Identidad del sistema (Ajustes > Acerca de, y todo lo que lea build.prop). Todo en memoria.
IDENTIDAD = {"ro.product.model": "PabloOS Gredos", "ro.product.brand": "PabloOS", "ro.product.manufacturer": "Sierra de Gredos",
             "ro.product.name": "gredos", "ro.product.device": "almanzor", "ro.product.board": "gredos",
             "ro.build.display.id": "PabloOS 2027.1 Almanzor", "ro.build.description": "PabloOS 2027.1 - Gredos neon",
             "ro.build.flavor": "gredos-user", "ro.build.type": "user", "ro.build.tags": "release-keys",
             "ro.build.user": "pablo", "ro.build.host": "almanzor", "ro.build.id": "PABLOOS2027",
             "ro.bootloader": "ALMANZOR", "ro.build.version.incremental": "20270101",
             "ro.build.fingerprint": "PabloOS/gredos/almanzor:2027.1/PABLOOS2027/20270101:user/release-keys"}

# El fondo de ESCRITORIO es el unico cambio que se queda tras reiniciar (Android lo cachea en
# /data, no hay forma limpia de ponerlo en memoria). Para quitarlo:  su -c 'rm /data/system/users/0/wallpaper'
FONDO = True


@hook(orden=0)
def hora(t):
    import time
    t.mensaje("PabloOS: poniendo el reloj en hora")
    t.shell("date -s " + time.strftime("%Y%m%d.%H%M%S"))       # se queda puesto tras reiniciar


@hook(orden=1)
def identidad(t):
    t.mensaje("PabloOS: reescribiendo la identidad")
    for clave, valor in IDENTIDAD.items():
        try:
            t.variable(clave, valor)
        except Exception as e:
            print("   ", clave, "no:", e)


@hook(orden=2)
def interfaz(t):
    """APK enteros ya parcheados. pon_tema.py ya ha comprobado el md5; aqui se repasa el tamano."""
    for a, d in APKS.items():
        t.mensaje("PabloOS: pintando " + a)
        destino = d + a + ".apk"
        if int(t.orden("STAT " + destino).split()[0]) != os.path.getsize(ruta("orig", a + ".apk")):
            print("    %s no es el original esperado; no lo toco" % a)
            continue
        t.archivo(destino, lee("sal", a + ".apk"))
        print("   ", a)


@hook(orden=3)
def sonidos(t):
    for f in sorted(os.listdir(ruta("sal", "snd"))):
        t.archivo("/system/media/audio/ui/" + f, lee("sal", "snd", f))


@hook(orden=4)
def animacion(t):
    """Tapa el programa bootanimation de Samsung con el nuestro, que pinta directo en pantalla."""
    t.mensaje("PabloOS: cargando la animacion")
    b = bytearray(lee("sal", "pabloos.szv"))
    v = struct.unpack_from("<I", b, 12)[0]
    struct.pack_into("<I", b, 12, (v | 1 << 31) if GIRO else (v & ~(1 << 31)))
    t.subir("pabloos.szv", bytes(b))
    t.archivo("/system/bin/bootanimation", lee("sal", "pabloanim"))


@hook(orden=5)
def fuentes(t):
    """Cambia la tipografia de todo el sistema tapando la familia Roboto. En memoria."""
    if not FUENTE:
        return
    t.mensaje("PabloOS: cambiando la tipografia")
    for destino, local in FUENTES.items():
        ttf = ruta("fuentes", local)
        if os.path.exists(ttf):
            t.archivo(destino, ttf)
            print("   ", os.path.basename(destino), "<-", local)
        else:
            print("    falta fuentes/%s - dejo la fuente original" % local)


@hook(orden=6)
def escritorio(t):
    """Fondo de escritorio (el de bloqueo ya va horneado en framework-res). Persiste en /data."""
    if not FONDO:
        return
    t.mensaje("PabloOS: fondo de escritorio")
    w = "/data/system/users/0/wallpaper"
    try:
        ruta = t.subir("fondo_escritorio.jpg", lee("sal", "fondo_escritorio.jpg"))
        t.shell("cp %s %s && chmod 644 %s; chown system.system %s 2>/dev/null; chown system:system %s 2>/dev/null; true" % (ruta, w, w, w, w))
    except Exception as e:
        print("    fondo de escritorio:", e)


@hook(orden=9)
def remate(t):
    t.al_arrancar("rm -f /dev/stagezero/f/pabloos.szv")        # devuelve 27 MB de RAM al terminar
    t.al_arrancar("setprop ctl.start powersnd")                # por si la animacion no lo lanzo
    t.al_arrancar('log -t PabloOS "Arranque completado: PabloOS 2027.1 Almanzor"')
    t.al_abrir("com.sec.android.app.camera", 'log -t PabloOS "modo Gredos: sonrie"')   # demo de hook por app
    t.cada(900, 'log -t PabloOS "PabloOS al mando: $(cut -d. -f1 /proc/uptime)s en pie"')  # demo de hook periodico
