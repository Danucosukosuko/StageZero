"""Pone el tema «Gredos neon»: comprueba, reinicia con StageZero, aplica y remata por ADB.

    python pon_tema.py
"""
import hashlib, os, shutil, subprocess, sys, time
AQUI = os.path.dirname(os.path.abspath(__file__))
os.environ["PATH"] += os.pathsep + os.path.join(os.path.expanduser("~"), "Downloads", "platform-tools")
ADB = shutil.which("adb") or sys.exit("No encuentro adb")
PC = next(p for p in (os.path.join(AQUI, "..", "..", "pc"), os.path.join(AQUI, "repo", "pc")) if os.path.exists(os.path.join(p, "stagezero.py")))
def sh(c, root=False):
    c = "su -c '%s'" % c if root else c
    return subprocess.run([ADB, "shell", c], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60).stdout.decode("utf-8", "replace").replace("\r", "")
APKS = {"framework-res": "/system/framework/", "twframework-res": "/system/framework/", "SystemUI": "/system/app/", "SecLauncher3": "/system/app/", "SecSettings": "/system/app/", "SecContacts": "/system/app/", "SecTabletCalculator2": "/system/app/", "SecTabletMyFiles": "/system/app/", "SecBrowser": "/system/app/", "SamsungCamera": "/system/app/", "SecCalendar_Tablet": "/system/app/", "SecTabletMusicPlayer_S1": "/system/app/", "SecVideoList2": "/system/app/", "SamsungIME": "/system/app/"}
def main():
    if "/dev/stagezero/f" in sh("mount") or "system_app_" in sh("ls /dev/stagezero/f"):
        print("(ya habia un tema puesto: no comparo los originales, que estan tapados)")
    else:
        for a, d in APKS.items():
            if sh("md5 %s%s.apk" % (d, a)).split()[0] != hashlib.md5(open(os.path.join(AQUI, "orig", a + ".apk"), "rb").read()).hexdigest():
                sys.exit("%s no es el original que se parcheo; no sigo." % a)
        print("Originales comprobados.")
    antes = set(sh("pm list packages").split())
    r = subprocess.run([sys.executable, "-B", os.path.join(PC, "stagezero.py"), "-r", os.path.join(AQUI, "pabloosv2.py")]).returncode
    subprocess.run([ADB, "wait-for-device"], timeout=120); time.sleep(6)
    # El hook al_arrancar ya borra el szv, y la hora se puso con el arranque detenido:
    # no hacen falta llamadas a su aqui (recien arrancado su tarda y colgaba el script).
    desp = set(sh("pm list packages").split())
    print("Animacion (fotogramas,ms):", sh("getprop sys.pabloos.anim").strip() or "no ha corrido", "| hora:", sh("date").strip(), "| apps: %d antes, %d ahora%s" % (len(antes), len(desp), "" if antes <= desp else "  FALTAN " + " ".join(antes-desp)))
    return r
if __name__ == "__main__": sys.exit(main())
