package app.dailypilot.companion;

import java.awt.Color;
import java.awt.Graphics2D;
import java.awt.RenderingHints;
import java.awt.geom.AffineTransform;
import java.awt.image.BufferedImage;
import java.awt.image.ConvolveOp;
import java.awt.image.Kernel;
import java.nio.file.Files;
import java.nio.file.Paths;
import java.util.List;
import java.util.Random;

/** The code the computer draws, read by what the App reads with: as the camera would see it, and as a picture. */
public final class QrReadTest {
    static final int W = 1280, H = 720;
    static List<String> code;
    static String text;

    public static void main(String[] a) throws Exception {
        code = Files.readAllLines(Paths.get(a[0]));
        text = code.remove(0);
        frame("straight", 12, 0, 20, 235, 0, 0);
        frame("small, 4 px a square", 4, 0, 20, 235, 0, 0);
        frame("tilted", 9, 17, 20, 235, 0, 0);
        frame("on its head", 9, 180, 20, 235, 0, 0);
        frame("dim", 9, 5, 40, 95, 6, 0);
        frame("washed out", 9, 5, 150, 215, 6, 0);
        frame("out of focus", 9, 5, 20, 235, 8, 4);
        frame("from the side", 10, 0, 20, 235, 5, 1, 0.22);
        frame("inverted, as in a terminal", 9, 0, 235, 20, 0, 0);
        photo("screenshot in a chat", 1080, 2340, 9, 0, false);
        photo("photo of the screen", 3000, 2250, 24, 7, true);
        BufferedImage none = new BufferedImage(W, H, BufferedImage.TYPE_INT_RGB);
        noise(none, 90);
        check("nothing there, nothing read", QrRead.photo(rgb(none), W, H) == null);
    }

    static void check(String what, boolean ok) { System.out.println((ok ? "ok " : "FAIL ") + what); }

    static BufferedImage draw(int w, int h, int px, double turn, int dark, int light) {
        BufferedImage im = new BufferedImage(w, h, BufferedImage.TYPE_INT_RGB);
        Graphics2D g = im.createGraphics();
        g.setRenderingHint(RenderingHints.KEY_ANTIALIASING, RenderingHints.VALUE_ANTIALIAS_ON);
        g.setColor(new Color((dark + light) / 2, (dark + light) / 2, (dark + light) / 2));
        g.fillRect(0, 0, w, h);
        int n = code.size(), all = (n + 6) * px;
        AffineTransform t = AffineTransform.getTranslateInstance(w / 2.0, h / 2.0);
        t.rotate(Math.toRadians(turn));
        t.translate(-all / 2.0, -all / 2.0);
        g.setTransform(t);
        g.setColor(new Color(light, light, light));
        g.fillRect(0, 0, all, all);
        g.setColor(new Color(dark, dark, dark));
        g.setRenderingHint(RenderingHints.KEY_ANTIALIASING, turn % 90 == 0 ? RenderingHints.VALUE_ANTIALIAS_OFF : RenderingHints.VALUE_ANTIALIAS_ON);
        for (int y = 0; y < n; y++) for (int x = 0; x < n; x++) if (code.get(y).charAt(x) == '1') g.fillRect((x + 3) * px, (y + 3) * px, px, px);
        g.dispose();
        return im;
    }

    static BufferedImage blur(BufferedImage im, int r) {
        int k = 2 * r + 1;
        float[] f = new float[k * k];
        java.util.Arrays.fill(f, 1f / f.length);
        return new ConvolveOp(new Kernel(k, k, f), ConvolveOp.EDGE_NO_OP, null).filter(im, null);
    }

    static void noise(BufferedImage im, int by) {
        Random r = new Random(7);
        for (int y = 0; y < im.getHeight(); y++) for (int x = 0; x < im.getWidth(); x++) {
            int v = Math.max(0, Math.min(255, (im.getRGB(x, y) & 0xff) + (int) (r.nextGaussian() * by)));
            im.setRGB(x, y, v << 16 | v << 8 | v);
        }
    }

    /** Looked at from the side: the far edge is shorter than the near one. */
    static BufferedImage lean(BufferedImage im, double by) {
        int w = im.getWidth(), h = im.getHeight();
        BufferedImage out = new BufferedImage(w, h, BufferedImage.TYPE_INT_RGB);
        for (int y = 0; y < h; y++) for (int x = 0; x < w; x++) {
            double u = (x - w / 2.0) / (w / 2.0), v = (y - h / 2.0) / (h / 2.0), z = 1 + by * u;
            int sx = (int) (w / 2.0 + u / z * w / 2.0), sy = (int) (h / 2.0 + v / z * h / 2.0);
            out.setRGB(x, y, sx >= 0 && sx < w && sy >= 0 && sy < h ? im.getRGB(sx, sy) : 0x808080);
        }
        return out;
    }

    static int[] rgb(BufferedImage im) { return im.getRGB(0, 0, im.getWidth(), im.getHeight(), null, 0, im.getWidth()); }

    static void frame(String what, int px, double turn, int dark, int light, int noise, int blur) { frame(what, px, turn, dark, light, noise, blur, 0); }

    static void frame(String what, int px, double turn, int dark, int light, int noise, int blur, double lean) {
        BufferedImage im = draw(W, H, px, turn, dark, light);
        if (lean > 0) im = lean(im, lean);
        if (blur > 0) im = blur(im, blur);
        if (noise > 0) noise(im, noise);
        int stride = W + 64;   // a camera's rows are longer than the picture, and the last one is not
        byte[] y = new byte[stride * (H - 1) + W];
        for (int r = 0; r < H; r++) for (int c = 0; c < W; c++) y[r * stride + c] = (byte) (im.getRGB(c, r) & 0xff);
        int turns = 0;
        while (turns < 10 && !text.equals(QrRead.frame(y, stride, W, H, turns))) turns++;
        check(what + " (frame " + (turns + 1) + ")", turns < 10);
    }

    static void photo(String what, int w, int h, int px, double turn, boolean screen) {
        BufferedImage im = draw(w, h, px, turn, 20, 235);
        if (screen) {
            for (int y = 0; y < h; y++) for (int x = 0; x < w; x++) {   // stripes, light falling off to one side, grain
                double k = (0.62 + 0.38 * x / w) * (0.86 + 0.14 * Math.sin(x * 0.9 + y * 0.35));
                int v = (int) ((im.getRGB(x, y) & 0xff) * k);
                im.setRGB(x, y, v << 16 | v << 8 | v);
            }
            im = blur(im, 2);
            noise(im, 14);
        }
        check(what, text.equals(QrRead.photo(rgb(im), w, h)));
    }
}
