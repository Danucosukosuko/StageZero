# StageZero

Detiene el arranque de una Samsung SM-T110 (Android 4.2.2, root) antes de que nazcan las apps, deja que tu PC entre por USB, aplica cambios en memoria y suelta el arranque.

| Carpeta | Qué es |
|---|---|
| `app/` | App Android: instala los scripts, arma, desarma y enseña el estado |
| `daemon/` | `stagezerod`, el demonio en C que detiene y suelta el arranque |
| `pc/stagezero.py` | Cliente de PC: consola, hooks y parcheador de textos |
| `compilar.sh` | Compila el demonio y el APK |
| `stagezero.jks` | Clave de firma (contraseña `stagezero`). No está en GitHub; si falta, `compilar.sh` crea una |

## Uso

1. Con la tablet encendida, activa la depuración USB, conéctala y acepta este PC marcando **«Permitir siempre»**. Durante el arranque ya no puede preguntártelo.
2. Instala `StageZero.apk`, da permiso en SuperSU y pulsa **Instalar los scripts** y luego **Armar**.
3. En el PC, con `adb` instalado:

```
python stagezero.py --nuevo mis_hooks.py     # crea un ejemplo para editar
python stagezero.py -r mis_hooks.py          # reinicia, aplica tus hooks y arranca
python stagezero.py -r                       # reinicia y abre la consola
```

En Windows puede ser `py` en vez de `python`.

## Hooks

```python
from stagezero import hook

@hook
def cambios(t):
    t.variable("ro.product.model", "Tablet de Pablo")     # propiedad, también ro.*
    t.mantener("debug.luz", "encendida")                  # la repone si algo la cambia
    t.etiqueta("com.android.settings", "Trastos")         # nombre de una app
    t.texto("framework", "Apagar", "A dormir")            # un texto, tal como se lee
    t.recurso("framework", "string/power_off", "A dormir", idioma="es")
    t.archivo("/system/media/audio/ui/Lock.ogg", "clic.ogg")  # tapa un fichero
    t.al_arrancar("orden")                                # al terminar de arrancar
    t.al_cambiar("sys.usb.state", "orden")                # $SZ_VALOR y $SZ_ANTES
    t.al_abrir("com.android.calculator2", "orden")        # al abrirse una app
    t.cada(60, "orden")                                   # cada tantos segundos
    print(t.shell("id"))                                  # shell de root
```

- Ver los textos de una app: `python stagezero.py --textos com.android.settings wifi`
- Ver los hooks encendidos: `--estado`. Apagarlos: `--quitar 3` o `--quitar todos` (o el botón de la app).
- Consola con Android ya arrancado: `--vivo`.

Los textos, las etiquetas y los ficheros solo se cambian con el arranque detenido. Las variables, también después. Estos hooks no interceptan métodos Java como Xposed.

## Red de seguridad

- Sin armar, el demonio sale en el acto.
- Si no hay PC al otro lado del cable, sigue a los 4 s. Si lo hay y no contesta, a los 10 s (de 3 a 30, en la app).
- Si el PC se va a mitad, sigue a los 5 s. Volumen + o − sigue en el acto.
- Un proceso guardián suelta el arranque si el demonio muere o se pasa del tope de 10 minutos.
- «Armar» sirve para un arranque. En «siempre», tras dos arranques seguidos sin terminar, se desarma.

## Qué se escribe en disco

- `/data/local/stagezero/`: el demonio, sus ajustes y el último log.
- Tres líneas en `/system/etc/install-recovery.sh`. Se respeta lo que ya hubiera.

«Quitar StageZero del arranque» borra ambas cosas. Hazlo antes de desinstalar la app. Los parches viven en memoria y se van al reiniciar; lo que escribas tú en disco con `t.shell` se queda.

## Compilar

Python 3 con `pip install ziglang`, un JDK 11 o más nuevo, y `ANDROID_HOME` con `build-tools;35.0.0` y `platforms;android-34`. Después: `./compilar.sh`
