# Prompt para replicar StageZero

Copia todo lo que hay debajo de la línea.

---

Constrúyeme **StageZero**: una app Android, un demonio nativo y un cliente de PC que detienen el arranque de mi tablet, dejan que el PC entre por USB, aplican cambios en memoria y sueltan el arranque. Textos y mensajes en español. Entrega el código fuente completo, el APK firmado y el cliente `.py`, todo probado en un emulador ARM con Android 4.2.2 (imagen `system-images;android-17;default;armeabi-v7a`).

## Dispositivo

Samsung SM-T110 (goyawifi): Android 4.2.2, API 17, kernel 3.4.5, ARMv7 Cortex-A9 (Marvell PXA986), 1 GB de RAM, pantalla de 600×1024, root con SuperSU. Su `init.rc` original lanza `service flash_recovery /system/etc/install-recovery.sh` (`class main`, `oneshot`) a la vez que Zygote. `ro.adb.secure=1`.

## Principio que manda sobre todo lo demás

Tiene que ser imposible dejar la tablet tirada. Sin armar, StageZero es invisible. Armado y sin respuesta, el arranque sigue solo. No toques `boot.img` ni el kernel.

## 1. Demonio `stagezerod` (C, un solo fichero)

Ejecutable estático ARMv7 con musl (`python3 -m ziglang cc -target arm-linux-musleabi -mcpu=cortex_a9 -Os -static -s`), sin depender de la libc de la tablet. Vive en `/data/local/stagezero/` (modo 0700), con `armado`, `fallos`, `config` y `ultimo.log`. Escribe siempre con fichero temporal, `fsync` y `rename`.

**Opciones:** `--boot`, `--install`, `--uninstall`, `--arm una|siempre`, `--disarm`, `--stop`, `--config clave=valor`, `--status`. Responde `ok=…` o `error=…`; `--status` imprime `clave=valor` y después las secciones `--hooks--` y `--log--`.

**Instalar:** busca en los `/init*.rc` el servicio que ejecuta `install-recovery.sh` y que no esté `disabled`; si no existe, falla con un mensaje claro. Se copia a sí mismo, remonta `/system` en escritura, mete tras el shebang un bloque entre `# >>> StageZero >>>` y `# <<< StageZero <<<` con `[ -x BIN ] && BIN --boot &`, y vuelve a dejar `/system` en solo lectura. Conserva lo que ya hubiera en el script, y repetir la instalación no duplica nada. Desinstalar lo deja exactamente como estaba.

**Arranque (`--boot`):**
1. Si no está armado, sale en el acto. Si lo está, hace fork y sigue aparte.
2. El modo `una` se gasta antes de tocar nada. En modo `siempre`, si hay 2 arranques seguidos sin terminar, se desarma y se aparta. Suma un fallo antes de congelar y lo pone a 0 cuando `sys.boot_completed=1`.
3. No hace nada si Android ya arrancó, si `/data` está cifrada sin abrir o si no reconoce el área de propiedades.
4. Monta un tmpfs en `/dev/stagezero` (300 MB) y crea un proceso **guardián** unido por una tubería. Si el demonio muere o se pasa del tope, el guardián lo mata, reanuda el arranque y limpia. También comprueba que Zygote ha vuelto a estar en marcha.
5. Congela: espera a `init.svc.zygote=running`, luego `ctl.stop` de zygote, bootanim y surfaceflinger. Para soltar: `ctl.start` de surfaceflinger y zygote. Ambos procesos con `oom_score_adj=-1000`.
6. **La tablet pregunta por USB.** Si `/sys/class/android_usb/android0/state` sigue en `DISCONNECTED` a los 4 s, sigue arrancando. Si hay PC pero no contesta en `pregunta` segundos (10 por defecto), sigue también.
7. Sigue arrancando además si: el PC manda `BOOT`, se pulsa volumen + o − (`/dev/input/event*`, códigos 114 y 115), el PC se va y no vuelve en 5 s, calla 60 s, o se llega a 600 s en total.

**Pantalla mientras está detenida:** dibuja directamente en `/dev/graphics/fb0` (16 o 32 bpp, todas las páginas, giro automático con `ro.sf.hwrotation` o manual). Fondo `#0B0F14`, barra superior `#16202B` con «StageZero» al doble de tamaño y «Android está en pausa», línea ámbar `#E8B04A`, estado con cuenta atrás en ámbar, mensaje del PC en `#E6EDF3`, y debajo el log en vivo: kernel en gris (avisos en ámbar, errores en rojo `#F0716A`), logcat de `/dev/log/main` y `/dev/log/system`, y lo de StageZero en verde `#5FD38D`. Pie: «Volumen + o -: seguir arrancando ya». Fuente 8×16 con suavizado, Latin-1, generada desde DejaVu Sans Mono.

**Propiedades:** abre el área compartida de Android 4.2 con `ANDROID_PROPERTY_WORKSPACE` (`/proc/self/fd/N`) o, si falta, `/proc/1/fd`. Magia `0x504f5250`, versión `0x45434f76`. Las `ro.*` y `persist.*` que existan se reescriben en memoria respetando el número de serie y el futex; el resto va por `/dev/socket/property_service`. Una `persist.*` inexistente se rechaza, porque se guardaría en disco. `ctl.*` también se rechaza.

**Conexión:** socket abstracto `@stagezero` y, de reserva, TCP `127.0.0.1:7317`. Solo acepta uid 0 y 2000 (`SO_PEERCRED`, o `/proc/net/tcp` en TCP). Un cliente a la vez.

**Protocolo:** la tablet saluda con `WHO 1 congelado|vivo MODELO`. El PC manda una línea por orden; la respuesta es `OK n` o `ERR n`, salto de línea y `n` bytes. Órdenes:
- `HELLO nombre [llave]`: devuelve una llave aleatoria; con Android ya arrancado, esa llave es obligatoria.
- `PING`, `STATUS`, `GET`, `SET`, `PROPS`, `READ`, `STAT`, `PULL`, `SAY`, `BOOT`.
- `WRITE ruta valor`: solo en `/proc`, `/sys` y `/dev`, nunca en `/dev/block`.
- `PUT nombre bytes crc32`: sube al tmpfs y comprueba el CRC.
- `BIND nombre destino`: monta encima (`MS_BIND`) copiando permisos, dueño, fecha y etiqueta SELinux.
- `EXEC orden`: shell de root, 30 s como mucho; la primera línea de la respuesta es el código de salida.
- `KEEP prop|file nombre valor`, `ON boot|prop|file|app|every … orden`, `HOOKS`, `UNHOOK n|all`, `QUIT`.

**Hooks que siguen vivos:** si queda alguno, el demonio continúa residente tras el arranque y revisa cada segundo. `KEEP` repone el valor si cambia; `ON` ejecuta la orden como root al arrancar, al cambiar una propiedad o fichero, al aparecer el proceso de una app o cada N segundos, con `$SZ_NOMBRE`, `$SZ_VALOR` y `$SZ_ANTES`. Al quitar un hook se restaura el valor original o se desmonta el parche. Si no queda ninguno, desmonta el tmpfs y termina sin dejar rastro.

## 2. Cliente `stagezero.py` (Python 3.8+, solo biblioteca estándar)

Habla con el servidor adb por su puerto 5037 (`host:transport-any` y luego `localabstract:stagezero` o `tcp:7317`), sin `adb forward`. Reintenta cada 0,25 s. Avisa si la tablet no reconoce el PC.

**Uso:** sin argumentos, consola; con ficheros `.py`, aplica los hooks y suelta el arranque. Opciones `-r` (reiniciar antes), `-s serie`, `--nuevo fichero`, `--textos app [buscar]`, `--estado`, `--quitar N|todos`, `--vivo`.

**Hooks:** decorador `@hook` u `@hook(orden=N)`; cada función recibe la tablet `t` con `variable`, `mantener`, `leer`, `escribir`, `texto`, `recurso`, `etiqueta`, `archivo`, `shell`, `al_arrancar`, `al_cambiar`, `al_abrir`, `cada`, `mensaje`, `hooks`, `arrancar`. Si un hook falla, lo dice, sigue con los demás y suelta el arranque igualmente.

**Textos y nombres de apps:** baja el `.apk`, modifica `resources.arsc` y lo monta encima. Reescribe el almacén global de cadenas (UTF-8 y UTF-16, con estilos), permite cambiar por texto exacto o por nombre de recurso (`string/`, `bool/`, `integer/`, `color/`, `dimen/`, con idioma opcional). `etiqueta` lee el manifiesto binario y cambia el nombre de la app y de sus iconos del lanzador; la ruta sale de `/data/system/packages.xml`. Copia las demás entradas del zip sin tocarlas, con alineación de 4 bytes. Antes de usarlo, comprueba que los recursos no se han descolocado y que el zip está sano; si algo falla, esa app se queda como estaba. Es esencial: un `.apk` de sistema roto haría que Android borrase sus datos.

## 3. App Android `es.stagezero.app`

Java sin dependencias, `minSdk` y `targetSdk` 17, tema Holo oscuro, una sola pantalla con desplazamiento. El demonio viaja como `lib/armeabi-v7a/libstagezerod.so`. Toda la lógica está en el demonio: la app ejecuta sus opciones con `su` en segundo plano y pinta el resultado.

De arriba abajo:
- Título grande con el estado: «Sin acceso root», «Sin instalar», «Desarmada», «Armada para el próximo arranque» o «Armada siempre» (armada, en ámbar), y una frase que lo explica.
- Aviso si la depuración USB está apagada.
- Botón principal ámbar: «Instalar los scripts», «Armar» o «Desarmar».
- «Reiniciar ahora», con confirmación.
- Casilla «Armar en todos los arranques, no solo en el próximo».
- «Hooks encendidos», con botón para apagarlos todos.
- «Ajustes del arranque»: espera de 3 a 30 s, mostrar el log, giro.
- «Último arranque armado», con el log en monoespaciada.
- «Reinstalar los scripts» y «Quitar StageZero del arranque», este en rojo y con confirmación.

Icono: cuadrado redondeado `#16202B`, aro ámbar y dos barras de pausa blancas.

## 4. Compilación

Un `compilar.sh` sin Gradle: zig para el demonio y `aapt2`, `javac`, `d8`, `zipalign` y `apksigner` (build-tools 35.0.0, plataforma 34) para el APK. Firma v1 obligatoria, porque Android 4.2.2 no entiende otra.

## 5. Pruebas obligatorias en el emulador

1. Sin armar, el arranque es normal.
2. Con PC: cambia `ro.product.model`, el nombre de Ajustes y un texto de `framework-res`, y se ven con Android arrancado.
3. Los hooks siguen vivos y reponen los valores; al quitarlos no queda proceso, montaje ni carpeta.
4. Cable sin PC, y PC que no contesta: sigue sola.
5. `kill -9` al demonio con el arranque detenido: el guardián lo suelta.
6. El PC se corta a media sesión: sigue a los 5 s.
7. Volumen: sigue en el acto.
8. Dos arranques seguidos interrumpidos en modo «siempre»: se desarma.
9. Instalar sobre un `install-recovery.sh` con contenido y desinstalar lo deja idéntico.
10. Tras un reinicio normal, todo vuelve a su estado original.
