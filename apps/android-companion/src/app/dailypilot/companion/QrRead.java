package app.dailypilot.companion;

import com.google.zxing.Binarizer;
import com.google.zxing.BinaryBitmap;
import com.google.zxing.DecodeHintType;
import com.google.zxing.LuminanceSource;
import com.google.zxing.PlanarYUVLuminanceSource;
import com.google.zxing.ReaderException;
import com.google.zxing.common.GlobalHistogramBinarizer;
import com.google.zxing.common.HybridBinarizer;
import com.google.zxing.qrcode.QRCodeReader;

import java.util.Collections;
import java.util.Map;

/** Finds the QR code in what the camera sees, or in a picture. Null: there is none to read. Plain Java, so the tests can run it. */
final class QrRead {
    private static final Map<DecodeHintType, Object> HARD = Collections.singletonMap(DecodeHintType.TRY_HARDER, (Object) Boolean.TRUE);

    private QrRead() { }

    /** One frame, brightness only. The next one is looked at another way: there is always a next one. */
    static String frame(byte[] y, int stride, int w, int h, int turn) {
        if (turn % 5 == 1) return look(half(y, stride, w, h), w / 2, w / 2, h / 2, 1);   // the grain of a dark picture, and the stripes of a screen, go away
        return look(y, stride, w, h, turn % 5);
    }

    /** A picture gets every way there is, at its own size and smaller. */
    static String photo(int[] rgb, int w, int h) {
        byte[] y = new byte[w * h];
        for (int i = 0; i < y.length; i++) {
            int c = rgb[i];
            y[i] = (byte) (((c >> 16 & 0xff) * 306 + (c >> 8 & 0xff) * 601 + (c & 0xff) * 117) >> 10);
        }
        while (true) {
            for (int way = 1; way < 4; way++) {
                String got = look(y, w, w, h, way);
                if (got != null) return got;
            }
            if (Math.min(w, h) < 240) return null;
            y = half(y, w, w, h);
            w /= 2;
            h /= 2;
        }
    }

    private static String look(byte[] y, int stride, int w, int h, int way) {
        LuminanceSource s = new PlanarYUVLuminanceSource(y, stride, h, 0, 0, w, h, false);
        switch (way) {
            case 1: return read(new HybridBinarizer(s), true);
            case 2: return read(new HybridBinarizer(s.invert()), false);   // light on dark, as a terminal may show it
            case 3: return read(new GlobalHistogramBinarizer(s), true);
            default: return read(new HybridBinarizer(s), false);
        }
    }

    private static byte[] half(byte[] y, int stride, int w, int h) {
        int nw = w / 2, nh = h / 2;
        byte[] out = new byte[nw * nh];
        for (int r = 0; r < nh; r++) for (int c = 0, at = r * 2 * stride; c < nw; c++, at += 2) {
            out[r * nw + c] = (byte) (((y[at] & 0xff) + (y[at + 1] & 0xff) + (y[at + stride] & 0xff) + (y[at + stride + 1] & 0xff)) / 4);
        }
        return out;
    }

    private static String read(Binarizer b, boolean hard) {
        try {
            return new QRCodeReader().decode(new BinaryBitmap(b), hard ? HARD : null).getText();
        } catch (ReaderException e) {
            return null;
        } catch (RuntimeException e) {
            return null;   // it now and then trips over something that only looks like a code
        }
    }
}
