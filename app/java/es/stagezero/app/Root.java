package es.stagezero.app;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;

/** Lanza una orden con su. Bloquea: llamar siempre fuera del hilo de la interfaz. */
final class Root {
    static final class Salida {
        final int codigo;
        final String texto;

        Salida(int codigo, String texto) {
            this.codigo = codigo;
            this.texto = texto;
        }
    }

    private Root() {}

    static Salida run(String orden) {
        Process p = null;
        try {
            p = new ProcessBuilder("su").redirectErrorStream(true).start();
            p.getOutputStream().write((orden + "\nexit $?\n").getBytes("UTF-8"));
            p.getOutputStream().close();
            InputStream in = p.getInputStream();
            ByteArrayOutputStream o = new ByteArrayOutputStream();
            byte[] b = new byte[8192];
            for (int n; (n = in.read(b)) > 0; ) o.write(b, 0, n);
            return new Salida(p.waitFor(), o.toString("UTF-8"));
        } catch (IOException e) {
            return new Salida(-1, "error=no hay su: " + e.getMessage());
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            return new Salida(-1, "error=interrumpido");
        } finally {
            if (p != null) p.destroy();
        }
    }
}
