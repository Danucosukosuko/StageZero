"""Demo potente de StageZero: cambios profundos y de broma, todos en memoria.
Se aplican con el arranque detenido y vuelven solos al reiniciar.

    python stagezero.py -r fiesta.py
"""
from stagezero import hook


@hook
def acerca_del_dispositivo(t):
    # Ajustes > Acerca del dispositivo, todo inventado
    t.acerca_de(modelo="Pablo DeLorean", fabricante="Industrias Candeleda",
                android="27.0", compilacion="FIESTA-2027")


@hook
def pantalla(t):
    t.densidad(200)                      # toda la interfaz, más grande
    t.zona_horaria("Pacific/Auckland")   # el reloj se va al futuro


# Nota: t.bateria(100) casi nunca funciona: el fichero de la batería es de solo
# lectura en el driver del kernel. Fijar el % de verdad necesita parchear el
# framework (services.odex) de tu ROM y taparlo con BIND; es un proyecto aparte.


@hook
def de_broma(t):
    t.etiqueta("com.android.settings", "Centro de mando")
    t.texto("com.android.settings", {"Acerca del dispositivo": "Tripas de la nave"})
    t.texto("framework", {"Apagar": "Hibernar", "Reiniciar": "Saltar al hiperespacio"})


@hook
def siguen_vivos(t):
    t.mantener("debug.pablo", "2027")
    t.al_abrir("com.android.calculator2", "sleep 1; input text 42")
