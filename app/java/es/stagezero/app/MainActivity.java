package es.stagezero.app;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.DialogInterface;
import android.os.Bundle;
import android.provider.Settings;
import android.view.View;
import android.widget.Button;
import android.widget.CheckBox;
import android.widget.SeekBar;
import android.widget.TextView;
import android.widget.Toast;

import java.util.HashMap;
import java.util.Map;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/** Todo el trabajo lo hace stagezerod; esta pantalla solo le da ordenes y ensena lo que contesta. */
public class MainActivity extends Activity {
    private static final String INSTALADO = "/data/local/stagezero/stagezerod";
    private static final int ESPERA_MIN = 3;
    private static final int[] GIROS = {-1, 0, 90, 180, 270};

    private final ExecutorService hilo = Executors.newSingleThreadExecutor();
    private final Map<String, String> est = new HashMap<String, String>();
    private boolean pintando;

    private TextView estado, detalle, aviso, hooks, esperaTxt, log;
    private Button principal, giro, apagar;
    private CheckBox siempre, pantalla;
    private SeekBar espera;
    private View instalado;

    @Override
    protected void onCreate(Bundle b) {
        super.onCreate(b);
        setContentView(R.layout.main);
        estado = (TextView) findViewById(R.id.estado);
        detalle = (TextView) findViewById(R.id.detalle);
        aviso = (TextView) findViewById(R.id.aviso);
        hooks = (TextView) findViewById(R.id.hooks);
        esperaTxt = (TextView) findViewById(R.id.espera_txt);
        log = (TextView) findViewById(R.id.log);
        principal = (Button) findViewById(R.id.principal);
        giro = (Button) findViewById(R.id.giro);
        apagar = (Button) findViewById(R.id.apagar);
        siempre = (CheckBox) findViewById(R.id.siempre);
        pantalla = (CheckBox) findViewById(R.id.pantalla);
        espera = (SeekBar) findViewById(R.id.espera);
        instalado = findViewById(R.id.instalado);

        principal.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                if (!listo()) orden(incluido() + " --install");
                else if (armado()) orden(INSTALADO + " --disarm");
                else orden(INSTALADO + " --arm " + (siempre.isChecked() ? "siempre" : "una"));
            }
        });
        siempre.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                if (armado()) orden(INSTALADO + " --arm " + (siempre.isChecked() ? "siempre" : "una"));
            }
        });
        pantalla.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                orden(INSTALADO + " --config pantalla=" + (pantalla.isChecked() ? 1 : 0));
            }
        });
        giro.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                int g = num("giro", -1), i = 0;
                while (i < GIROS.length - 1 && GIROS[i] != g) i++;
                orden(INSTALADO + " --config giro=" + GIROS[(i + 1) % GIROS.length]);
            }
        });
        espera.setOnSeekBarChangeListener(new SeekBar.OnSeekBarChangeListener() {
            @Override
            public void onProgressChanged(SeekBar s, int v, boolean usuario) {
                textoEspera(v + ESPERA_MIN);
            }

            @Override
            public void onStartTrackingTouch(SeekBar s) {}

            @Override
            public void onStopTrackingTouch(SeekBar s) {
                orden(INSTALADO + " --config pregunta=" + (s.getProgress() + ESPERA_MIN));
            }
        });
        apagar.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                orden(INSTALADO + " --stop");
            }
        });
        findViewById(R.id.reinstalar).setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                orden(incluido() + " --install");
            }
        });
        findViewById(R.id.reiniciar).setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                confirma(armado() ? "La tablet se reiniciará y preguntará por USB si hay un PC."
                        : "La tablet se reiniciará con normalidad: StageZero no está armado.",
                        "Reiniciar", "sync; reboot");
            }
        });
        findViewById(R.id.desinstalar).setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                confirma("Se quita el gancho del arranque y se borran el demonio y sus ajustes. "
                        + "La app se queda; puedes volver a instalarlo cuando quieras.",
                        "Quitar", incluido() + " --uninstall");
            }
        });
    }

    @Override
    protected void onResume() {
        super.onResume();
        orden(null);
    }

    @Override
    protected void onDestroy() {
        hilo.shutdown();
        super.onDestroy();
    }

    /** El demonio viaja en el APK como si fuera una biblioteca nativa. */
    private String incluido() {
        return getApplicationInfo().nativeLibraryDir + "/libstagezerod.so";
    }

    private boolean listo() {
        return "1".equals(est.get("instalado")) && "1".equals(est.get("gancho"));
    }

    private boolean armado() {
        String a = est.get("armado");
        return a != null && !a.equals("no");
    }

    private int num(String k, int def) {
        try {
            return Integer.parseInt(est.get(k));
        } catch (NumberFormatException e) {
            return def;
        }
    }

    private void confirma(String texto, String si, final String cmd) {
        new AlertDialog.Builder(this).setMessage(texto).setNegativeButton("Cancelar", null)
                .setPositiveButton(si, new DialogInterface.OnClickListener() {
                    @Override
                    public void onClick(DialogInterface d, int w) {
                        orden(cmd);
                    }
                }).show();
    }

    /** Ejecuta cmd (si hay) y despues vuelve a leer el estado, todo como root. */
    private void orden(final String cmd) {
        if (pintando || hilo.isShutdown()) return;
        principal.setEnabled(false);
        hilo.execute(new Runnable() {
            @Override
            public void run() {
                final Root.Salida r = cmd == null ? null : Root.run(cmd);
                final Root.Salida s = Root.run(incluido() + " --status");
                runOnUiThread(new Runnable() {
                    @Override
                    public void run() {
                        if (isFinishing()) return;
                        if (r != null && r.codigo != 0) {
                            String t = r.texto.replaceFirst("(?s).*error=", "").trim();
                            new AlertDialog.Builder(MainActivity.this).setTitle("No se ha podido")
                                    .setMessage(t.length() == 0 ? "La orden ha fallado (" + r.codigo + ")" : t)
                                    .setPositiveButton("Vale", null).show();
                        } else if (cmd != null && cmd.endsWith("--install")) {
                            Toast.makeText(MainActivity.this, "Scripts instalados", Toast.LENGTH_SHORT).show();
                        }
                        lee(s.texto);
                    }
                });
            }
        });
    }

    private void lee(String t) {
        est.clear();
        String cuerpo = t, h = "", l = "";
        int i = cuerpo.indexOf("--log--\n");
        if (i >= 0) {
            l = cuerpo.substring(i + 8);
            cuerpo = cuerpo.substring(0, i);
        }
        i = cuerpo.indexOf("--hooks--\n");
        if (i >= 0) {
            h = cuerpo.substring(i + 10);
            cuerpo = cuerpo.substring(0, i);
        }
        for (String x : cuerpo.split("\n")) {
            int e = x.indexOf('=');
            if (e > 0) est.put(x.substring(0, e), x.substring(e + 1).trim());
        }
        pinta(h, l.trim());
    }

    private void pinta(String h, String l) {
        pintando = true;
        boolean root = "1".equals(est.get("root"));
        principal.setEnabled(root);
        instalado.setVisibility(root && listo() ? View.VISIBLE : View.GONE);
        aviso.setVisibility(View.GONE);
        estado.setTextColor(getResources().getColor(root && armado() ? R.color.ambar : R.color.texto));
        if (!root) {
            estado.setText("Sin acceso root");
            detalle.setText("Da permiso a StageZero en SuperSU y vuelve a abrir la app.");
        } else if (!listo()) {
            estado.setText("Sin instalar");
            detalle.setText("Copia el demonio a /data y añade tres líneas a install-recovery.sh. "
                    + "No toca el kernel ni la partición de arranque.");
            principal.setText("Instalar los scripts");
        } else {
            boolean todas = "siempre".equals(est.get("armado"));
            siempre.setChecked(armado() ? todas : siempre.isChecked());
            estado.setText(!armado() ? "Desarmada" : todas ? "Armada siempre" : "Armada para el próximo arranque");
            detalle.setText(!armado() ? "La tablet arranca como si StageZero no existiera."
                    : "Al encender se detendrá y preguntará por USB. Si nadie contesta, sigue sola.");
            principal.setText(armado() ? "Desarmar" : "Armar");
            boolean adb = Settings.Global.getInt(getContentResolver(), Settings.Global.ADB_ENABLED, 0) == 1;
            if (!adb) {
                aviso.setText("La depuración USB está apagada: el PC no podrá entrar. "
                        + "Actívala en Ajustes > Opciones de desarrollador.");
                aviso.setVisibility(View.VISIBLE);
            }
            espera.setProgress(num("pregunta", 10) - ESPERA_MIN);
            textoEspera(num("pregunta", 10));
            pantalla.setChecked(num("pantalla", 1) == 1);
            int g = num("giro", -1);
            giro.setText("Giro del log: " + (g < 0 ? "automático" : g + "°"));
            pintaHooks(h);
            log.setText(l.length() == 0 ? "Todavía no ha habido ninguno." : l);
        }
        pintando = false;
    }

    private void pintaHooks(String h) {
        StringBuilder o = new StringBuilder();
        for (String x : h.split("\n")) {
            String[] c = x.split("\t");
            if (c.length < 5) continue;
            if (o.length() > 0) o.append('\n');
            o.append(c[1]).append("  ").append(c[2]);
            if (!c[1].equals("parche")) o.append("  →  ").append(c[3]);
            o.append("  (").append(c[4]).append(')');
        }
        apagar.setVisibility(o.length() > 0 ? View.VISIBLE : View.GONE);
        hooks.setText(o.length() == 0 ? "Ninguno. Se ponen desde el PC con stagezero.py." : o);
    }

    private void textoEspera(int s) {
        esperaTxt.setText("Si el PC no contesta en " + s + " segundos, sigue arrancando");
    }
}
