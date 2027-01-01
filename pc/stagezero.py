#!/usr/bin/env python3
"""
StageZero, lado del PC. Solo necesita Python 3.8+ y adb.

  python stagezero.py                      espera a la tablet y abre la consola
  python stagezero.py mis_hooks.py         espera, aplica tus hooks y suelta el arranque
  python stagezero.py -r mis_hooks.py      igual, pero reinicia la tablet por ti
  python stagezero.py --nuevo mis_hooks.py crea un fichero de hooks de ejemplo
  python stagezero.py --textos APP [algo]  lista los textos de una app (paquete o ruta .apk)
  python stagezero.py --estado             hooks encendidos ahora mismo
  python stagezero.py --quitar N|todos     apaga un hook, o todos
  python stagezero.py --vivo               consola con Android ya arrancado

Todo lo que se aplica vive en memoria: al reiniciar la tablet, desaparece.
"""
import argparse
import difflib
import json
import os
import re
import runpy
import shlex
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
import traceback
import zipfile
import zlib

VERSION = "1.0"
LLAVE = os.path.join(os.path.expanduser("~"), ".stagezero.json")
SERVICIOS = ("localabstract:stagezero", "tcp:7317")
FRAMEWORK = "/system/framework/framework-res.apk"


class ErrorTablet(Exception):
    """La tablet ha dicho que no, o el parche no se puede aplicar."""


class Desconectada(Exception):
    """Se ha cortado la conexion."""


# ---------------------------------------------------------------- adb

def buscar_adb():
    exe = "adb.exe" if os.name == "nt" else "adb"
    casa = os.path.expanduser("~")
    aqui = os.path.dirname(os.path.abspath(__file__))
    sitios = [os.path.join(aqui, exe), os.path.join(aqui, "platform-tools", exe)]
    for v in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        if os.environ.get(v):
            sitios.append(os.path.join(os.environ[v], "platform-tools", exe))
    sitios += [os.path.join(os.environ.get("LOCALAPPDATA", casa), "Android", "Sdk", "platform-tools", exe),
               os.path.join(casa, "Android", "Sdk", "platform-tools", exe),
               os.path.join(casa, "Library", "Android", "sdk", "platform-tools", exe)]
    encontrado = shutil.which("adb") or next((s for s in sitios if os.path.isfile(s)), None)
    if not encontrado:
        sys.exit("No encuentro adb. Instala «platform-tools» de Android, o deja adb junto a este fichero.")
    return encontrado


class Adb:
    """Habla con el servidor adb directamente: sin 'forward' y sin lanzar procesos en bucle."""

    def __init__(self, serie=None):
        self.exe = buscar_adb()
        self.serie = serie
        self.puerto = int(os.environ.get("ANDROID_ADB_SERVER_PORT", 5037))
        subprocess.run([self.exe, "start-server"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def run(self, *args, **kw):
        base = [self.exe] + (["-s", self.serie] if self.serie else [])
        return subprocess.run(base + list(args), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **kw)

    @staticmethod
    def _pide(s, texto):
        b = texto.encode()
        s.sendall(b"%04x" % len(b) + b)
        r = _exacto(s, 4)
        if r != b"OKAY":
            n = int(_exacto(s, 4), 16)
            raise ErrorTablet(_exacto(s, n).decode("utf-8", "replace"))

    def _servidor(self):
        return socket.create_connection(("127.0.0.1", self.puerto), timeout=5)

    def estado(self):
        with self._servidor() as s:
            self._pide(s, "host:devices")
            t = _exacto(s, int(_exacto(s, 4), 16)).decode()
        d = dict(l.split("\t")[:2] for l in t.splitlines() if "\t" in l)
        if self.serie:
            return d.get(self.serie, "")
        if len(d) > 1:
            sys.exit("Hay varios dispositivos conectados; elige uno con -s: " + ", ".join(d))
        return next(iter(d.values()), "")

    def abre(self, servicio):
        s = self._servidor()
        try:
            self._pide(s, "host:transport:" + self.serie if self.serie else "host:transport-any")
            self._pide(s, servicio)
            s.settimeout(60)
            return s
        except BaseException:
            s.close()
            raise


def _exacto(s, n):
    b = bytearray()
    while len(b) < n:
        c = s.recv(min(n - len(b), 1 << 16))
        if not c:
            raise Desconectada("conexion cerrada")
        b += c
    return bytes(b)


# ------------------------------------------------------- resources.arsc

def _u16(b, o):
    return struct.unpack_from("<H", b, o)[0]


def _u32(b, o):
    return struct.unpack_from("<I", b, o)[0]


class Cadenas:
    """Un ResStringPool. Deja intactas las cadenas que no se tocan."""

    def __init__(self, b, o):
        tipo, self.hs, self.tam = struct.unpack_from("<HHI", b, o)
        if tipo != 1:
            raise ErrorTablet("tabla de cadenas no reconocida")
        n, self.ns, self.flags, ini, est = struct.unpack_from("<5I", b, o + 8)
        self.utf8 = bool(self.flags & 0x100)
        off = struct.unpack_from("<%dI" % n, b, o + self.hs)
        self.estilos = list(struct.unpack_from("<%dI" % self.ns, b, o + self.hs + 4 * n))
        self.datos_estilo = bytes(b[o + est:o + self.tam]) if self.ns else b""
        self.crudas = [self._corta(b, o + ini + x) for x in off]

    def _corta(self, b, p):
        q = p
        if self.utf8:
            q += 2 if b[q] & 0x80 else 1
            n = b[q]
            q += 1
            if n & 0x80:
                n = (n & 0x7f) << 8 | b[q]
                q += 1
            return bytes(b[p:q + n + 1])
        n = _u16(b, q)
        q += 2
        if n & 0x8000:
            n = (n & 0x7fff) << 16 | _u16(b, q)
            q += 2
        return bytes(b[p:q + 2 * n + 2])

    def __len__(self):
        return len(self.crudas)

    def __getitem__(self, i):
        c = self.crudas[i]
        if self.utf8:
            q = 2 if c[0] & 0x80 else 1
            q += 2 if c[q] & 0x80 else 1
            return c[q:-1].decode("utf-8", "replace")
        return c[4 if _u16(c, 0) & 0x8000 else 2:-2].decode("utf-16-le", "replace")

    def _codifica(self, s):
        u = s.encode("utf-16-le")
        if self.utf8:
            d = s.encode("utf-8")
            if len(d) > 0x7fff:
                raise ErrorTablet("texto demasiado largo")
            largo = lambda n: bytes([n]) if n < 0x80 else bytes([0x80 | n >> 8, n & 255])
            return largo(len(u) // 2) + largo(len(d)) + d + b"\0"
        n = len(u) // 2
        if n > 0x7fff:
            raise ErrorTablet("texto demasiado largo")
        return struct.pack("<H", n) + u + b"\0\0"

    def cambia(self, i, s):
        self.crudas[i] = self._codifica(s)
        if i < self.ns:  # tenia negritas y demas: se queda en texto liso
            fin = b"\xff" * 12
            if not self.datos_estilo.endswith(fin):
                self.datos_estilo += fin
            self.estilos[i] = len(self.datos_estilo) - 12

    def nueva(self, s):
        self.crudas.append(self._codifica(s))
        return len(self.crudas) - 1

    def bytes(self):
        off, d = [], bytearray()
        for c in self.crudas:
            off.append(len(d))
            d += c
        d += b"\0" * (-len(d) % 4)
        ini = self.hs + 4 * (len(off) + self.ns)
        est = ini + len(d) if self.ns else 0
        cuerpo = struct.pack("<%dI" % (len(off) + self.ns), *off, *self.estilos) + bytes(d) + self.datos_estilo
        cab = struct.pack("<HHI5I", 1, self.hs, self.hs + len(cuerpo), len(off), self.ns,
                          self.flags & ~1, ini, est)
        return cab.ljust(self.hs, b"\0") + cuerpo


def _valor(v):
    """Valor de Python -> (tipo, dato) de un recurso. Los textos van aparte."""
    if isinstance(v, bool):
        return 0x12, 0xffffffff if v else 0
    if isinstance(v, int):
        return 0x10, v & 0xffffffff
    m = re.fullmatch(r"#([0-9a-fA-F]{6}|[0-9a-fA-F]{8})", v)
    if m:
        return 0x1c, int(m.group(1).rjust(8, "f"), 16)
    m = re.fullmatch(r"(\d{1,6})(px|dp|sp)", v)
    if m:
        return 0x05, int(m.group(1)) << 8 | {"px": 0, "dp": 1, "sp": 2}[m.group(2)]
    return None


class Recursos:
    """resources.arsc: cambiar textos, etiquetas y valores sin mover ningun identificador."""

    def __init__(self, b):
        if _u16(b, 0) != 2:
            raise ErrorTablet("resources.arsc no reconocido")
        self.b = bytearray(b)
        self.pool = Cadenas(b, _u16(b, 2))
        self.cola = _u16(b, 2) + self.pool.tam

    def entradas(self):
        """(id, 'tipo/nombre', idioma, desplazamiento del Res_value) de cada valor simple."""
        b, o = self.b, self.cola
        while o < len(b):
            tipo, hs, tam = struct.unpack_from("<HHI", b, o)
            if tipo == 0x200:
                pid = _u32(b, o + 8)
                tipos, claves = Cadenas(b, o + _u32(b, o + 268)), Cadenas(b, o + _u32(b, o + 276))
                p = o + hs
                while p < o + tam:
                    t, h, n = struct.unpack_from("<HHI", b, p)
                    if t == 0x201:
                        tid, cuenta, ini = b[p + 8], _u32(b, p + 12), _u32(b, p + 16)
                        idioma = bytes(b[p + 28:p + 30]).decode("latin-1").strip("\0")
                        for i in range(cuenta):
                            e = _u32(b, p + h + 4 * i)
                            if e == 0xffffffff:
                                continue
                            e += p + ini
                            if _u16(b, e + 2) & 1:
                                continue
                            nombre = "%s/%s" % (tipos[tid - 1], claves[_u32(b, e + 4)])
                            yield pid << 24 | tid << 16 | i, nombre, idioma, e + _u16(b, e)
                    p += n
            o += tam

    def texto(self, viejo, nuevo):
        n = 0
        for i in range(len(self.pool)):
            if self.pool[i] == viejo:
                self.pool.cambia(i, nuevo)
                n += 1
        if not n:
            todos = {self.pool[i] for i in range(len(self.pool))}
            cerca = difflib.get_close_matches(viejo, todos, 3, 0.6)
            raise ErrorTablet("no hay ningun texto «%s»%s" % (
                viejo, "; ¿querias decir " + " / ".join("«%s»" % c for c in cerca) + "?" if cerca else ""))
        return n

    def pon(self, cual, valor, idioma=None):
        """cual: 'string/app_name' o un identificador numerico."""
        dato, n = None, 0
        for rid, nombre, idi, o in list(self.entradas()):
            if cual not in (rid, nombre) or (idioma is not None and idi != idioma):
                continue
            if dato is None:
                dato = None if nombre.startswith("string/") and isinstance(valor, str) else _valor(valor)
                dato = dato or (3, self.pool.nueva(str(valor)))
            struct.pack_into("<HBBI", self.b, o, 8, 0, *dato)
            n += 1
        if not n:
            raise ErrorTablet("no hay ningun recurso %s" % (cual if isinstance(cual, str) else hex(cual)))
        return n

    def bytes(self):
        hs = _u16(self.b, 2)
        r = bytearray(self.b[:hs]) + self.pool.bytes() + self.b[self.cola:]
        struct.pack_into("<I", r, 4, len(r))
        return bytes(r)


def etiquetas_manifiesto(x):
    """Identificadores de recurso usados como nombre de la app y de sus iconos del lanzador."""
    pool = Cadenas(x, 8)
    o, ids, app, acts, pila = 8 + pool.tam, [], None, [], []
    while o < len(x):
        tipo, hs, tam = struct.unpack_from("<HHI", x, o)
        if tipo == 0x180:
            ids = struct.unpack_from("<%dI" % ((tam - hs) // 4), x, o + hs)
        elif tipo == 0x102:
            nombre = pool[_u32(x, o + 20)]
            ini, paso, n = struct.unpack_from("<HHH", x, o + 24)
            at = {}
            for i in range(n):
                p = o + 16 + ini + paso * i
                k = _u32(x, p + 4)
                if k < len(ids):
                    at[ids[k]] = (x[p + 15], _u32(x, p + 16))
            et = at.get(0x01010001)
            nom = at.get(0x01010003)
            if nombre == "application":
                app = et
            pila.append([nombre, et, False])
            if nombre == "category" and nom and nom[0] == 3 and pool[nom[1]] == "android.intent.category.LAUNCHER":
                for e in pila:
                    if e[0] in ("activity", "activity-alias"):
                        e[2] = True
        elif tipo == 0x103 and pila:
            nombre, et, lanz = pila.pop()
            if lanz and et:
                acts.append(et)
        o += tam
    return [e for e in [app] + acts if e]


# --------------------------------------------------------------- .apk

def leer_apk(b, *nombres):
    import io
    with zipfile.ZipFile(io.BytesIO(b)) as z:
        return [z.read(n) for n in nombres]


def rehacer_apk(b, nombre, contenido):
    """Cambia un fichero del .apk copiando los demas tal cual, alineados a 4 bytes."""
    import io
    z = zipfile.ZipFile(io.BytesIO(b))
    sal, central = bytearray(), bytearray()
    for i in z.infolist():
        o = i.header_offset
        ini = o + 30 + _u16(b, o + 26) + _u16(b, o + 28)
        datos, met, crc, tam = b[ini:ini + i.compress_size], i.compress_type, i.CRC, i.file_size
        if i.filename == nombre:
            datos, met, crc, tam = contenido, 0, zlib.crc32(contenido), len(contenido)
        n = b[o + 30:o + 30 + _u16(b, o + 26)]
        d = i.date_time
        hora = d[3] << 11 | d[4] << 5 | d[5] // 2
        fecha = (d[0] - 1980) << 9 | d[1] << 5 | d[2]
        flags = i.flag_bits & ~8
        pos = len(sal)
        relleno = -(pos + 30 + len(n)) % 4 if met == 0 else 0
        comun = struct.pack("<HHHHIII", flags, met, hora, fecha, crc, len(datos), tam)
        sal += b"PK\3\4" + struct.pack("<H", 20) + comun + struct.pack("<HH", len(n), relleno) + n + b"\0" * relleno
        sal += datos
        central += (b"PK\1\2" + struct.pack("<HH", 20, 20) + comun +
                    struct.pack("<HHHHHII", len(n), 0, 0, 0, i.internal_attr, i.external_attr, pos) + n)
    c = len(z.infolist())
    fin = b"PK\5\6" + struct.pack("<HHHHIIH", 0, 0, c, c, len(central), len(sal), 0)
    return bytes(sal + central + fin)


def parchear_apk(apk, cambios):
    """Aplica los cambios y comprueba el resultado antes de darlo por bueno."""
    import io
    arsc, manif = leer_apk(apk, "resources.arsc", "AndroidManifest.xml")
    r = Recursos(arsc)
    antes = [(a, n, i) for a, n, i, _ in r.entradas()]
    imagenes = []
    for clase, args in cambios:
        if clase == "texto":
            r.texto(*args)
        elif clase == "recurso":
            r.pon(*args)
        elif clase == "imagen":
            imagenes.append(args)  # (contiene, datos)
        else:
            refs = {v for t, v in etiquetas_manifiesto(manif) if t == 1 and v >> 24 != 1}
            if not refs:
                raise ErrorTablet("el nombre de esa app no sale de un recurso, no se puede cambiar")
            for v in refs:
                r.pon(v, args[0])
    nuevo = r.bytes()
    if [(a, n, i) for a, n, i, _ in Recursos(nuevo).entradas()] != antes:
        raise ErrorTablet("el parche ha descolocado los recursos; no lo uso")
    sal = rehacer_apk(apk, "resources.arsc", nuevo)
    for contiene, datos in imagenes:
        with zipfile.ZipFile(io.BytesIO(sal)) as z:
            dianas = [n for n in z.namelist()
                      if contiene in n and n.lower().endswith((".png", ".jpg", ".jpeg", ".webp"))]
        if not dianas:
            raise ErrorTablet("no hay ninguna imagen con «%s» en la app" % contiene)
        for n in dianas:
            sal = rehacer_apk(sal, n, datos)
    with zipfile.ZipFile(io.BytesIO(sal)) as z, zipfile.ZipFile(io.BytesIO(apk)) as v:
        if z.testzip() or z.namelist() != v.namelist() or z.read("resources.arsc") != nuevo:
            raise ErrorTablet("el .apk parcheado no ha pasado la comprobacion; no lo uso")
    return sal


# ------------------------------------------------------------- la tablet

class Tablet:
    """Lo que reciben tus hooks. Cada metodo es una orden corta por el cable."""

    def __init__(self, s, quien, llave=""):
        self.s = s
        self.lock = threading.RLock()
        self.pendiente = {}
        self.paquetes = None
        hola = self._linea().split(" ", 3)
        if hola[0] != "WHO":
            raise ErrorTablet("eso no es StageZero")
        if hola[1] != "1":
            raise ErrorTablet("la app de la tablet habla otra version del protocolo; actualiza las dos partes")
        self.fase, self.modelo = hola[2], hola[3] if len(hola) > 3 else "?"
        r = dict(l.split("=", 1) for l in self.orden("HELLO %s %s" % (quien, llave)).splitlines())
        self.llave = r["llave"]

    def _linea(self):
        b = bytearray()
        while not b.endswith(b"\n"):
            b += _exacto(self.s, 1)
        return b.decode("utf-8", "replace").rstrip("\n")

    def orden_bytes(self, linea, datos=b""):
        if "\n" in linea or "\r" in linea:
            raise ErrorTablet("una orden no puede llevar saltos de linea")
        with self.lock:
            try:
                self.s.sendall(linea.encode() + b"\n")
                if datos:
                    self.s.sendall(datos)
                est, n = self._linea().split(" ")
                r = _exacto(self.s, int(n))
            except (OSError, ValueError) as e:
                raise Desconectada(str(e))
        if est != "OK":
            raise ErrorTablet(r.decode("utf-8", "replace"))
        return r

    def orden(self, linea, datos=b""):
        """Manda una orden cruda del protocolo y devuelve el texto de la respuesta."""
        return self.orden_bytes(linea, datos).decode("utf-8", "replace")

    # --- variables
    def variable(self, nombre, valor):
        """Cambia una propiedad del sistema (tambien ro.*), solo en memoria."""
        self.orden("SET %s %s" % (nombre, valor))

    def mantener(self, nombre, valor):
        """Fija una propiedad o un fichero de /sys o /proc y lo repone si algo lo cambia."""
        self.orden("KEEP %s %s %s" % ("file" if nombre.startswith("/") else "prop", nombre, valor))

    def leer(self, nombre):
        """Valor de una propiedad, o contenido de un fichero de texto si empieza por /."""
        return self.orden(("READ " if nombre.startswith("/") else "GET ") + nombre).rstrip("\n")

    def escribir(self, ruta, valor):
        """Escribe una vez en /proc, /sys o /dev."""
        self.orden("WRITE %s %s" % (ruta, valor))

    # --- atajos para cambios profundos (todos en memoria, vuelven al reiniciar)
    def acerca_de(self, modelo=None, fabricante=None, android=None, compilacion=None):
        """Cambia lo que sale en Ajustes > Acerca del dispositivo (propiedades ro.*)."""
        for clave, valor in (("ro.product.model", modelo), ("ro.product.manufacturer", fabricante),
                             ("ro.build.version.release", android), ("ro.build.display.id", compilacion)):
            if valor is not None:
                self.variable(clave, valor)

    def densidad(self, ppp):
        """Cambia la densidad de pantalla: toda la interfaz se escala. 160 es lo normal; prueba 120 o 240."""
        puesto = False
        for k in ("qemu.sf.lcd_density", "ro.sf.lcd_density"):
            try:
                self.leer(k)
            except ErrorTablet:
                continue
            self.variable(k, str(int(ppp)))
            puesto = True
        if not puesto:
            self.variable("ro.sf.lcd_density", str(int(ppp)))

    def zona_horaria(self, tz):
        """Cambia la zona horaria, p. ej. 'Asia/Tokyo'. El reloj salta."""
        self.variable("persist.sys.timezone", tz)

    def bateria(self, pct):
        """Fija el nivel de batería mientras StageZero mande. En el emulador se ve; en la
        tablet real solo si el driver deja escribir el fichero."""
        pct = str(max(0, min(100, int(pct))))
        for p in ("/sys/class/power_supply/battery/capacity",
                  "/sys/class/power_supply/Battery/capacity",
                  "/sys/class/power_supply/bat/capacity"):
            try:
                self.leer(p)
            except ErrorTablet:
                continue
            self.mantener(p, pct)
            return p
        raise ErrorTablet("no encuentro el fichero de la batería en /sys")

    # --- textos, etiquetas y ficheros
    def _apk(self, app):
        if app == "framework":
            return FRAMEWORK
        if app.startswith("/"):
            return app
        if self.paquetes is None:
            self.paquetes = {}
            for m in re.finditer(r"<package\s[^>]*>", self.bajar("/data/system/packages.xml").decode("utf-8", "replace")):
                at = dict(re.findall(r'([\w-]+)="([^"]*)"', m.group(0)))
                self.paquetes[at.get("name")] = at.get("codePath")
        if not self.paquetes.get(app):
            raise ErrorTablet("no hay ninguna app %s" % app)
        return self.paquetes[app]

    def _apunta(self, app, cambio):
        self._solo_congelada("los textos y etiquetas")
        self.pendiente.setdefault(self._apk(app), []).append(cambio)

    def _solo_congelada(self, que):
        if self.fase != "congelado":
            raise ErrorTablet("%s solo se cambian con el arranque detenido" % que)

    def texto(self, app, viejo, nuevo=None):
        """texto(app, "Ajustes", "Trastos") o texto(app, {"viejo": "nuevo", ...})."""
        for v, n in (viejo.items() if isinstance(viejo, dict) else [(viejo, nuevo)]):
            self._apunta(app, ("texto", (v, n)))

    def recurso(self, app, nombre, valor, idioma=None):
        """recurso(app, "string/app_name", "Hola") — tambien bool/, integer/, color/ ("#RRGGBB") y dimen/ ("12dp")."""
        self._apunta(app, ("recurso", (nombre, valor, idioma)))

    def etiqueta(self, app, nuevo):
        """Cambia el nombre con el que sale la app en el lanzador."""
        self._apunta(app, ("etiqueta", (nuevo,)))

    def imagen(self, app, contiene, fichero):
        """Reemplaza dentro del .apk de una app cada imagen cuyo nombre contenga 'contiene'
        (p. ej. 'default_wallpaper') por 'fichero' (ruta local)."""
        with open(fichero, "rb") as f:
            self._apunta(app, ("imagen", (contiene, f.read())))

    def fondo(self, fichero):
        """Cambia el fondo de pantalla del sistema (default_wallpaper de framework-res)."""
        self.imagen("framework", "default_wallpaper", fichero)

    def animacion_arranque(self, fichero_zip):
        """Pone tu bootanimation.zip. Si el sistema ya tiene uno en /system/media, lo tapa en
        memoria; si no, lo deja en /data/local solo para este arranque (se borra al terminar)."""
        self._solo_congelada("la animacion de arranque")
        with open(fichero_zip, "rb") as f:
            datos = f.read()
        try:
            self.leer("/system/media/bootanimation.zip")
            self.archivo("/system/media/bootanimation.zip", datos)
            return "/system/media (en memoria)"
        except ErrorTablet:
            ruta = self.subir("bootanimation.zip", datos)
            self.shell("cp %s /data/local/bootanimation.zip && chmod 644 /data/local/bootanimation.zip" % ruta)
            self.al_arrancar("rm -f /data/local/bootanimation.zip")
            return "/data/local (solo este arranque)"

    def archivo(self, destino, contenido):
        """Tapa un fichero existente con otro (ruta del PC o bytes) hasta el proximo reinicio."""
        self._solo_congelada("los ficheros")
        if isinstance(contenido, str):
            with open(contenido, "rb") as f:
                contenido = f.read()
        nombre = re.sub(r"[^A-Za-z0-9._-]", "_", destino.strip("/"))[-70:].lstrip(".")
        self.subir(nombre, contenido)
        self.orden("BIND %s %s" % (nombre, destino))

    def aplicar(self):
        """Fabrica y monta los .apk parcheados. Se llama solo antes de arrancar."""
        fallos = []
        for ruta, cambios in self.pendiente.items():
            try:
                self.archivo(ruta, parchear_apk(self.bajar(ruta), cambios))
                print("  ✓ %s: %d cambio(s)" % (os.path.basename(ruta), len(cambios)))
            except (ErrorTablet, KeyError, struct.error, zipfile.BadZipFile) as e:
                fallos.append(ruta)
                print("  ✗ %s se queda como estaba: %s" % (os.path.basename(ruta), e))
        self.pendiente = {}
        return fallos

    def bajar(self, ruta):
        return self.orden_bytes("PULL " + ruta)

    def subir(self, nombre, datos):
        """Sube bytes a la memoria de la tablet y devuelve la ruta."""
        return self.orden("PUT %s %d %08x" % (nombre, len(datos), zlib.crc32(datos)), datos)

    # --- ordenes y hooks que siguen vivos
    def _comando(self, cmd):
        """Los comandos de varias lineas se suben como script."""
        cmd = cmd.strip()
        if "\n" not in cmd and len(cmd) < 1200:
            return cmd
        cmd = cmd.replace("\r\n", "\n")
        n = "hook_%08x.sh" % zlib.crc32(cmd.encode())
        return "sh " + self.subir(n, cmd.encode() + b"\n")

    def shell(self, cmd, comprobar=True):
        """Ejecuta como root y devuelve la salida. Ojo: lo que escriba en disco se queda."""
        cod, _, sal = self.orden("EXEC " + self._comando(cmd)).partition("\n")
        if comprobar and cod != "0":
            raise ErrorTablet("«%s» ha salido con %s: %s" % (cmd.strip()[:60], cod, sal.strip()[-200:]))
        return sal

    def al_arrancar(self, cmd):
        """Ejecuta cmd (root) cuando Android termine de arrancar. Si no acaba, sigue vivo."""
        self.orden("ON boot " + self._comando(cmd))

    def al_cambiar(self, nombre, cmd):
        """Ejecuta cmd cada vez que cambie una propiedad o un fichero. Recibe $SZ_VALOR y $SZ_ANTES."""
        self.orden("ON %s %s %s" % ("file" if nombre.startswith("/") else "prop", nombre, self._comando(cmd)))

    def al_abrir(self, paquete, cmd):
        """Ejecuta cmd cada vez que arranque el proceso de una app."""
        self.orden("ON app %s %s" % (paquete, self._comando(cmd)))

    def cada(self, segundos, cmd):
        """Ejecuta cmd cada tantos segundos."""
        self.orden("ON every %d %s" % (int(segundos), self._comando(cmd)))

    def hooks(self):
        return [l.split("\t") for l in self.orden("HOOKS").splitlines()]

    def mensaje(self, texto):
        """Una linea en la pantalla de la tablet."""
        self.orden("SAY " + texto)

    def arrancar(self):
        """BOOT: ya, sueltalo, que siga."""
        self.aplicar()
        self.orden("BOOT")


# ------------------------------------------------------------------ hooks

_HOOKS = []


def hook(f=None, *, orden=0):
    """Decorador: la funcion se ejecuta con el arranque detenido y recibe la tablet."""
    def pon(g):
        _HOOKS.append((orden, len(_HOOKS), g))
        return g
    return pon(f) if callable(f) else pon


EJEMPLO = '''"""Hooks de StageZero. Uso: python stagezero.py -r %s"""
from stagezero import hook


@hook
def variables(t):
    # Propiedades del sistema, incluidas las ro.* (se ve en Ajustes > Acerca de)
    t.variable("ro.product.model", "Tablet de Pablo")
    # mantener() ademas lo repone si algo lo cambia despues de arrancar
    t.mantener("debug.stagezero", "encendido")


@hook
def textos(t):
    # Nombre de una app en el lanzador
    t.etiqueta("com.android.settings", "Trastos")
    # Un texto concreto dentro de una app. Para ver los que hay:
    #   python stagezero.py --textos com.android.settings wifi
    # t.texto("com.android.settings", "Acerca del dispositivo", "Sobre esta reliquia")


@hook
def siguen_encendidos(t):
    # Una vez, al terminar de arrancar
    t.al_arrancar("log -t StageZero 'Android en marcha'")
    # Cada vez que cambie la bateria
    t.al_cambiar("/sys/class/power_supply/battery/capacity",
                 "log -t StageZero \\"bateria: $SZ_ANTES -> $SZ_VALOR\\"")
    # Cada vez que se abra una app
    t.al_abrir("com.android.settings", "log -t StageZero 'han abierto Ajustes'")
'''

EJEMPLO_S0 = '''# Script de StageZero (.s0). Uso: python stagezero.py -r %s
# Una orden por linea. Las lineas que empiezan por # son comentarios.
# Todo se aplica con el arranque detenido y vuelve al reiniciar.

# -- Propiedades del sistema, incluidas las ro.*
variable ro.product.model Tablet de Pablo
acerca modelo="Pablo DeLorean" fabricante="Industrias Candeleda" android=27.0

# -- Pantalla y reloj
densidad 200
zona Pacific/Auckland

# -- Textos y nombres de apps (con el arranque detenido)
etiqueta com.android.settings Centro de mando
texto com.android.settings "Acerca del dispositivo" "Tripas de la nave"
texto framework "Apagar" "Hibernar"

# -- Ficheros del sistema tapados en memoria (imagenes, fuentes, sonidos, binarios)
# archivo /system/fonts/Roboto-Regular.ttf mi_fuente.ttf
# sonido /system/media/audio/ui/Lock.ogg mi_sonido.ogg
# subir pabloos.szv mi_animacion.szv   # sube un fichero NUEVO a /dev/stagezero/f/ para que lo lea un hook

# -- Cosas que siguen vivas con Android ya arrancado
mantener debug.pablo 2027
al_abrir com.android.calculator2 sleep 1; input text 42
# cada 10 log -t StageZero sigo-aqui
# shell id
'''


# --------------------------------------------------- scripts .s0

def _una_linea_s0(t, linea, base="."):
    def loc(f):
        return f if os.path.isabs(f) else os.path.join(base, f)
    cmd, _, resto = linea.partition(" ")
    cmd, resto = cmd.lower(), resto.strip()
    if cmd == "variable":
        n, _, v = resto.partition(" ")
        t.variable(n, v.strip())
    elif cmd == "mantener":
        n, _, v = resto.partition(" ")
        t.mantener(n, v.strip())
    elif cmd == "escribir":
        n, _, v = resto.partition(" ")
        t.escribir(n, v.strip())
    elif cmd == "densidad":
        t.densidad(int(resto))
    elif cmd == "bateria":
        print("   batería:", t.bateria(int(resto)))
    elif cmd in ("zona", "zona_horaria"):
        t.zona_horaria(resto)
    elif cmd == "etiqueta":
        p, _, nuevo = resto.partition(" ")
        t.etiqueta(p, nuevo.strip())
    elif cmd == "mensaje":
        t.mensaje(resto)
    elif cmd == "acerca":
        kw = {}
        for par in shlex.split(resto):
            k, _, v = par.partition("=")
            if k not in ("modelo", "fabricante", "android", "compilacion"):
                raise ErrorTablet("acerca: clave desconocida «%s»" % k)
            kw[k] = v
        t.acerca_de(**kw)
    elif cmd == "texto":
        args = shlex.split(resto)
        if len(args) != 3:
            raise ErrorTablet('texto: uso  texto APP "viejo" "nuevo"')
        t.texto(*args)
    elif cmd == "recurso":
        args = shlex.split(resto)
        if len(args) < 3:
            raise ErrorTablet("recurso: uso  recurso APP nombre valor [idioma]")
        t.recurso(args[0], args[1], args[2], args[3] if len(args) > 3 else None)
    elif cmd in ("archivo", "sonido"):
        args = shlex.split(resto)
        if len(args) != 2:
            raise ErrorTablet("%s: uso  %s DESTINO fichero_local" % (cmd, cmd))
        t.archivo(args[0], loc(args[1]))
    elif cmd == "subir":
        args = shlex.split(resto)
        if len(args) != 2:
            raise ErrorTablet("subir: uso  subir NOMBRE fichero_local")
        with open(loc(args[1]), "rb") as f:
            print("   subido a", t.subir(args[0], f.read()))
    elif cmd == "fondo":
        args = shlex.split(resto)
        if len(args) != 1:
            raise ErrorTablet("fondo: uso  fondo imagen_local")
        t.fondo(loc(args[0]))
    elif cmd == "imagen":
        args = shlex.split(resto)
        if len(args) != 3:
            raise ErrorTablet("imagen: uso  imagen APP contiene imagen_local")
        t.imagen(args[0], args[1], loc(args[2]))
    elif cmd == "animacion":
        args = shlex.split(resto)
        if len(args) != 1:
            raise ErrorTablet("animacion: uso  animacion bootanimation.zip")
        print("   animación:", t.animacion_arranque(loc(args[0])))
    elif cmd == "shell":
        print(t.shell(resto, comprobar=False), end="")
    elif cmd == "al_arrancar":
        t.al_arrancar(resto)
    elif cmd == "al_cambiar":
        n, _, orden = resto.partition(" ")
        t.al_cambiar(n, orden.strip())
    elif cmd == "al_abrir":
        p, _, orden = resto.partition(" ")
        t.al_abrir(p, orden.strip())
    elif cmd == "cada":
        seg, _, orden = resto.partition(" ")
        t.cada(int(seg), orden.strip())
    elif cmd == "arrancar":
        pass  # el arranque se suelta solo al final
    else:
        raise ErrorTablet("orden desconocida: %s" % cmd)


def cargar_s0(ruta):
    """Convierte un fichero .s0 en un hook que ejecuta sus lineas una a una.
    Las rutas de ficheros del script se resuelven junto al propio .s0."""
    base = os.path.dirname(os.path.abspath(ruta))
    with open(ruta, encoding="utf-8") as f:
        lineas = f.read().splitlines()
    nombre = os.path.basename(ruta)

    @hook
    def _s0(t, _lineas=lineas, _n=nombre, _base=base):
        for n, cruda in enumerate(_lineas, 1):
            linea = cruda.strip()
            if not linea or linea.startswith("#"):
                continue
            try:
                _una_linea_s0(t, linea, _base)
                print("  ·", linea)
            except Desconectada:
                raise
            except Exception as e:
                print("  ✗ %s:%d  %s" % (_n, n, e))

    _s0.__name__ = nombre


# ------------------------------------------------------------- programa

def guarda_llave(t):
    try:
        with open(LLAVE, "w") as f:
            json.dump({"llave": t.llave}, f)
    except OSError:
        pass


def lee_llave():
    try:
        with open(LLAVE) as f:
            return json.load(f)["llave"]
    except (OSError, ValueError, KeyError):
        return ""


def quien():
    return re.sub(r"[^A-Za-z0-9._-]", "_", socket.gethostname())[:40] or "PC"


def espera(adb, fase, segundos=None):
    """Insiste hasta que la tablet pregunte quien hay."""
    fin = time.time() + segundos if segundos else None
    avisado = set()
    while fin is None or time.time() < fin:
        try:
            est = adb.estado()
            if est == "unauthorized" and est not in avisado:
                avisado.add(est)
                print("La tablet no reconoce este PC. Arrancala normal y acepta la depuracion USB marcando «siempre».")
            if est == "device":
                for sv in SERVICIOS:
                    try:
                        t = Tablet(adb.abre(sv), quien(), lee_llave())
                    except (ErrorTablet, Desconectada, OSError):
                        continue
                    if t.fase == fase:
                        return t
                    t.s.close()
        except (OSError, Desconectada, ErrorTablet):
            subprocess.run([adb.exe, "start-server"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(0.25)
    return None


AYUDA = """Ordenes (en crudo, como viajan por el cable):
  STATUS                       como estas
  GET prop | SET prop valor    leer / cambiar una propiedad
  PROPS                        todas las propiedades
  READ ruta | WRITE ruta valor leer un fichero / escribir en /proc, /sys o /dev
  KEEP prop|file nombre valor  fijar un valor y reponerlo si cambia
  ON boot orden                al terminar de arrancar
  ON prop|file|app|every X orden
  HOOKS | UNHOOK n|all         ver / apagar hooks
  SAY texto                    mensaje en la pantalla
  $ orden                      shell de root
  BOOT                         ya, sueltalo, que siga
  salir"""


def consola(t):
    parar = threading.Event()

    def latido():
        while not parar.wait(10):
            try:
                t.orden("PING")
            except (ErrorTablet, Desconectada):
                return
    threading.Thread(target=latido, daemon=True).start()
    print("Escribe AYUDA para ver las ordenes.")
    try:
        while True:
            try:
                l = input("stagezero> ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                l = "salir"
            if not l:
                continue
            if l.lower() in ("salir", "exit"):
                if t.fase == "congelado":
                    print("Suelto el arranque antes de irme.")
                    t.arrancar()
                return
            if l.lower() in ("ayuda", "help", "?"):
                print(AYUDA)
                continue
            try:
                if l.startswith("$"):
                    print(t.shell(l[1:].strip(), comprobar=False), end="")
                    continue
                p = l.split(" ", 1)
                if p[0].upper() in ("PUT", "PULL", "BIND", "HELLO"):
                    print("Eso, desde un fichero de hooks: t.subir, t.bajar, t.archivo.")
                    continue
                r = t.orden(" ".join([p[0].upper()] + p[1:]))
                print(r.rstrip("\n") or "OK")
                if p[0].upper() in ("BOOT", "QUIT"):
                    return
            except ErrorTablet as e:
                print("No:", e)
    except Desconectada:
        print("La tablet se ha desconectado. Si estaba detenida, sigue arrancando ella sola.")
    finally:
        parar.set()


def pinta_hooks(lista):
    if not lista:
        print("No hay hooks encendidos.")
    for n, tipo, obj, val, veces in lista:
        extra = "" if tipo == "parche" else " → " + val
        print("  %3s  %-19s %s%s  (%s)" % (n, tipo, obj, extra, veces))


def con_hooks(t):
    t.mensaje("Aplicando %d hook(s)..." % len(_HOOKS))
    mal = 0
    try:
        for _, _, f in sorted(_HOOKS, key=lambda h: h[:2]):
            try:
                f(t)
                print("  ✓", f.__name__)
            except Desconectada:
                raise
            except ErrorTablet as e:
                mal += 1
                print("  ✗ %s: %s" % (f.__name__, e))
            except Exception:
                mal += 1
                print("  ✗ %s:" % f.__name__)
                traceback.print_exc()
        if t.pendiente:
            print("Parcheando textos...")
            mal += len(t.aplicar())
        quedan = t.hooks()
        t.arrancar()
    except Desconectada:
        sys.exit("Se ha cortado la conexion. La tablet sigue arrancando ella sola.")
    print("BOOT. Android sigue arrancando.")
    return mal, quedan


def textos(adb, app, busca):
    ruta = FRAMEWORK if app == "framework" else app
    if not ruta.startswith("/"):
        sal = adb.run("shell", "pm path " + app).stdout.decode("utf-8", "replace")
        m = re.search(r"package:(\S+)", sal)
        if not m:
            sys.exit("No encuentro la app %s: %s" % (app, sal.strip()))
        ruta = m.group(1)
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        f = os.path.join(d, "a.apk")
        adb.run("pull", ruta, f)
        if not os.path.isfile(f):
            sys.exit("No he podido copiar " + ruta)
        with open(f, "rb") as h:
            r = Recursos(leer_apk(h.read(), "resources.arsc")[0])
    for _, nombre, idi, o in r.entradas():
        if nombre.startswith("string/") and r.b[o + 3] == 3:
            s = r.pool[_u32(r.b, o + 4)]
            if not busca or busca.lower() in s.lower() or busca.lower() in nombre.lower():
                print("%-2s  %-45s %s" % (idi or "--", nombre, s.replace("\n", "\\n")))


def main():
    for f in (sys.stdout, sys.stderr):
        if hasattr(f, "reconfigure"):
            f.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("hooks", nargs="*", help="ficheros .py (con @hook) o .s0 (una orden por linea)")
    p.add_argument("-r", "--reiniciar", action="store_true", help="reiniciar la tablet antes de esperar")
    p.add_argument("-s", "--serie", help="numero de serie, si hay varios dispositivos")
    p.add_argument("--nuevo", metavar="FICHERO")
    p.add_argument("--textos", nargs="+", metavar=("APP", "BUSCAR"))
    p.add_argument("--estado", action="store_true")
    p.add_argument("--quitar", metavar="N")
    p.add_argument("--vivo", action="store_true")
    a = p.parse_args()

    if a.nuevo:
        if os.path.exists(a.nuevo):
            sys.exit("%s ya existe; no lo piso." % a.nuevo)
        plantilla = EJEMPLO_S0 if a.nuevo.endswith(".s0") else EJEMPLO
        with open(a.nuevo, "w", encoding="utf-8") as f:
            f.write(plantilla % os.path.basename(a.nuevo))
        print("Creado %s. Editalo y lanza: python stagezero.py -r %s" % (a.nuevo, a.nuevo))
        return 0

    sys.modules["stagezero"] = sys.modules[__name__]
    for f in a.hooks:
        if f.endswith(".s0"):
            cargar_s0(f)
        else:
            runpy.run_path(f)
    if a.hooks and not _HOOKS:
        sys.exit("Ahi no hay nada que aplicar. En .py usa @hook; en .s0, una orden por linea.")

    adb = Adb(a.serie)
    if a.textos:
        textos(adb, a.textos[0], " ".join(a.textos[1:]))
        return 0
    if a.estado or a.quitar or a.vivo:
        t = espera(adb, "vivo", 4)
        if not t:
            print("No hay hooks encendidos (o este PC no es el que los puso).")
            return 1
        if a.quitar:
            t.orden("QUIT" if a.quitar in ("todos", "all") else "UNHOOK " + a.quitar)
            print("Hecho.")
        elif a.vivo:
            consola(t)
        else:
            pinta_hooks(t.hooks())
        return 0

    if a.reiniciar:
        print("Reiniciando la tablet...")
        adb.run("reboot")
    print("Esperando a que la tablet pregunte... (Ctrl+C para dejarlo)")
    t = espera(adb, "congelado")
    guarda_llave(t)
    print("Dentro: %s, arranque detenido." % t.modelo)
    if not _HOOKS:
        consola(t)
        return 0
    mal, quedan = con_hooks(t)
    if quedan:
        print("Espero a que termine de arrancar para ver que siguen encendidos...")
        fin = time.time() + 420
        while time.time() < fin:
            v = espera(adb, "vivo", 5)
            if v and "fase=vivo" in v.orden("STATUS"):
                pinta_hooks(v.hooks())
                return 1 if mal else 0
            if v:
                v.s.close()
            time.sleep(2)
        print("No ha contestado en 7 minutos; mira la tablet.")
        return 1
    return 1 if mal else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit("\nLo dejo. Si la tablet estaba detenida, sigue arrancando ella sola.")
    except BrokenPipeError:  # por ejemplo, con "| head"
        os._exit(0)
