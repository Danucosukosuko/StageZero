# Tema «PabloOS / Gredos neon»

Un reskin **profundo** de la SM-T110 con StageZero: la tablet deja de parecer TouchWiz
y pasa a ser «PabloOS». **Todo en memoria** — un reinicio normal (sin el PC) la deja como
estaba. Hay **dos versiones equivalentes**:

- **`pabloosv2.py`** — el hook en Python (lo orquesta `pon_tema.py`).
- **`pabloosv2.s0`** — el mismo tema como script `.s0` (sin Python), que enlaza los mismos
  assets ya construidos.

## Qué cambia

- **Animación de arranque** propia: atardecer *synthwave* con la silueta **real** de la
  sierra de Gredos (desde Candeleda) y el texto «PabloOS». La pinta un reproductor en C
  (`pabloanim`) directo en el framebuffer, porque la tablet usa `.qmg` de Samsung y no el
  `bootanimation.zip` de AOSP.
- **Recoloreado a ámbar de 14 APKs**: `framework-res`, `twframework-res`, `SystemUI`,
  `SecLauncher3`, `SecSettings`, `SecContacts`, la calculadora, «Mis archivos», el
  navegador, la cámara, el calendario, música, vídeos y el teclado Samsung. En las apps el
  recolor es **agresivo** (todo el color pasa a ámbar, no solo los azules), así no queda
  rastro de TouchWiz; en `framework`/`twframework` es suave (respeta el fondo).
- **Iconos de app propios**: una teja ámbar con el atardecer de Gredos y un símbolo blanco
  (engranaje, persona, carpeta, calculadora, globo, cámara, calendario, nota, cine…),
  dibujados al vuelo y puestos en el tamaño de cada densidad.
- **Iconos de batería** redibujados como un sol que se llena.
- **Tipografía de todo el sistema**: se tapa la familia Roboto (`Roboto-Regular/Bold/Italic/
  BoldItalic.ttf`, y `DroidSans.ttf` que es un enlace a Roboto-Regular) con las `.ttf` que
  pongas en `fuentes/`. El ejemplo usa **Segoe UI** (no se incluye; cópiala tú).
- **Identidad**: 17 propiedades `ro.*` (modelo «PabloOS Gredos», marca, fabricante,
  `fingerprint`, «PabloOS 2027.1 Almanzor»…).
- **Nombres de apps** en el lanzador y **glosario de textos** del sistema
  («Ajustes»→«Centro de mando», «Batería»→«Gasolina», «Almacenamiento»→«Depósito»…).
- **Sonidos** sintetizados (encendido, bloqueo, toque, teclado, cámara, mensajes… 25 en total).
- **Ajuste de kernel** reversible (`swappiness`) y **hooks vivos** (`al_arrancar`,
  `al_abrir`, `cada`).

> Necesita el demonio de StageZero instalado **en `/system`** (es lo normal desde el *fix*
> de `sec_restrict_fork`): si no, el kernel de Samsung no deja que `stagezerod` ejecute los
> hooks ni ponga la hora.

## Qué necesitas

- Python 3 con `numpy`, `opencv-python`, `pillow`; `ffmpeg` en el PATH. Y `adb`.
- **Los `.apk` de tu propia tablet** (no se incluyen: son de Samsung). Sácalos a `orig/`:

  ```
  for a in framework-res twframework-res; do adb pull /system/framework/$a.apk orig/; done
  for a in SystemUI SecLauncher3 SecSettings SecContacts SecTabletCalculator2 \
           SecTabletMyFiles SecBrowser SamsungCamera SecCalendar_Tablet \
           SecTabletMusicPlayer_S1 SecVideoList2 SamsungIME; do
      adb pull /system/app/$a.apk orig/; done
  ```

- Tus fuentes en `fuentes/` con estos nombres: `Regular.ttf`, `Bold.ttf`, `Italic.ttf`,
  `BoldItalic.ttf`. (En Windows: copia `segoeui.ttf`, `segoeuib.ttf`, `segoeuii.ttf`,
  `segoeuiz.ttf` de `C:\Windows\Fonts`.) Si faltan, el tema deja la fuente original.

## Montarlo

```
python tema.py          # orig/*.apk  -> sal/*.apk  (recolor + iconos)
python sonidos.py       # -> sal/snd/*.ogg
python anima.py         # -> sal/pabloos.szv  y  sal/pabloos_giro.szv (girado 180)

# reproductor de la animacion (ARMv7) con zig:
python -m ziglang cc -target arm-linux-musleabi -mcpu=cortex_a9 -marm -O2 \
    -ffreestanding -fno-builtin -fno-stack-protector -nostdlib -static -s \
    -o sal/pabloanim pabloanim.c
```

## Aplicarlo

```
python pon_tema.py                         # version .py, de principio a fin
# o la version .s0:
python ../../pc/stagezero.py -r pabloosv2.s0
```

`pon_tema.py` repasa el md5 de los originales, reinicia con StageZero y aplica. El tema vive
en memoria; reinicia sin el PC para quitarlo.

## Piezas

| Archivo | Qué hace |
|---|---|
| `escena.py` | Dibuja la escena (cielo, sol, sierra, rejilla). `perfil.npy` = perfil real de Gredos. |
| `anima.py` | Convierte la escena en `pabloos.szv` (+ la variante girada). |
| `pabloanim.c` | Reproductor del `.szv` en `/dev/graphics/fb0`. *Freestanding*, sin libc ni libgcc. |
| `tema.py` | Recolorea los `.apk`, redibuja la batería y pone los iconos de app de PabloOS. |
| `sonidos.py` | Sintetiza los 25 sonidos del tema. |
| `pabloosv2.py` | El hook `.py` de StageZero que lo aplica todo. |
| `pabloosv2.s0` | La misma aplicación como script `.s0` (usa `subir` para la animación). |
| `pon_tema.py` | Orquesta la version `.py` de principio a fin. |

## Avisos

- **El fondo del escritorio** no cambia al tapar `default_wallpaper`: Android usa el que ya
  tiene cacheado en `/data`. **El de la pantalla de bloqueo sí** (se ve el atardecer de Gredos).
- **Recolor agresivo**: en las apps, TODO el color pasa a ámbar (también iconos que no eran
  azules). Es a propósito, para que no parezca Samsung; baja apps de la lista `AGRESIVO` de
  `tema.py` si prefieres conservar algún color.
- **La fuente**: si una `.ttf` no cubre algún glifo podría verse raro; al reiniciar vuelve la
  original. Pon `FUENTE = False` en `pabloosv2.py` (o quita las líneas `archivo .../Roboto*`
  del `.s0`) para dejar Roboto.
- **RAM**: son ~15 ficheros grandes montados en un tmpfs de 300 MB. En la SM-T110 entra con
  holgura; en equipos con menos memoria, quita apps de `APKS`.
- **No toca la densidad** (tumba TouchWiz). Específico de la SM-T110 (Android 4.2.2); otras
  ROM/densidades pueden necesitar ajustes.
