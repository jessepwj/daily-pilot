package pl.fastdev;

// Adapted from Handsets (MIT) Screenshot.java: UiAutomation, secure-window probe and streaming hooks removed.

import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.PixelFormat;
import android.graphics.Point;
import android.hardware.display.DisplayManager;
import android.hardware.display.VirtualDisplay;
import android.media.Image;
import android.media.ImageReader;
import android.os.Handler;
import android.os.HandlerThread;
import android.view.Display;

import java.io.ByteArrayOutputStream;
import java.nio.charset.StandardCharsets;

/**
 * Fast screenshot via a VirtualDisplay that mirrors the default display into
 * an ImageReader at the output resolution. Caller-controlled args:
 *   size    — long-edge in pixels (default 768)
 *   quality — JPEG quality 1..100 (default 80, ignored for PNG)
 *   format  — "jpeg" (default), "webp", or "png"
 *   max=1   — shortcut for native resolution
 *
 * Mirror is recreated on size change (~50 ms one-time cost). Encode-only
 * changes (quality, format) are free.
 */
public final class Screenshot {

    private static final int JPEG_DEFAULT_Q = 80;
    private static final boolean DEBUG = System.getenv("PLFD_DEBUG") != null;

    private static final int MAX_CACHED_MIRRORS = 4;

    private final Point sourceSize;     // (0,0) if lookup failed
    private final DisplayManager displayManager;   // null if framework init failed
    private final boolean mirrorAvailable;

    // Insertion-ordered cache keyed by long-edge resolution.
    // First call for a size pays ~50 ms; subsequent calls are warm.
    private final java.util.LinkedHashMap<Integer, Mirror> mirrors =
            new java.util.LinkedHashMap<Integer, Mirror>(8, 0.75f, true) {
                @Override
                protected boolean removeEldestEntry(java.util.Map.Entry<Integer, Mirror> e) {
                    if (size() > MAX_CACHED_MIRRORS) {
                        try { e.getValue().close(); } catch (Throwable ignored) {}
                        return true;
                    }
                    return false;
                }
            };

    /** Package-private: H264Streamer reuses these to build its own
     *  MediaCodec-backed VirtualDisplay without re-running framework init. */
    DisplayManager displayManager() { return displayManager; }
    Point sourceSize() { return sourceSize; }

    public Screenshot() {
        this.sourceSize = lookupSourceSize();
        DisplayManager dm = null;
        try {
            dm = initDisplayManager();
        } catch (Throwable t) {
            System.err.println("screenshot: DisplayManager init failed: " + t);
        }
        this.displayManager = dm;

        boolean ok = dm != null;
        this.mirrorAvailable = ok;
    }

    /** Close every cached mirror so nothing keeps compositing while no one is asking for pictures. */
    public void releaseMirrors() {
        synchronized (mirrors) {
            for (Mirror m : mirrors.values()) {
                try { m.close(); } catch (Throwable ignored) {}
            }
            mirrors.clear();
        }
    }

    public static final class Result {
        public byte[] data;
        public long seq;
    }

    /** Capture plus the frame number that picture came from (so the caller can later ask "has anything changed since?"). */
    public Result capture2(CaptureArgs args) {
        Result r = new Result();
        int longEdge = resolveLongEdge(args);
        try {
            Mirror m = mirror(longEdge);
            r.data = m.encodeLatest(args.format, clampQuality(args.quality));
            r.seq = m.lastEncodedSeq;
        } catch (Throwable t) {
            r.data = ("ERR:" + t.getClass().getSimpleName() + ":" + t.getMessage()).getBytes(StandardCharsets.UTF_8);
            r.seq = -1;
        }
        return r;
    }

    private Mirror mirror(int longEdge) throws Exception {
        synchronized (mirrors) {
            Mirror m = mirrors.get(longEdge);
            if (m == null) {
                m = Mirror.create(displayManager, sourceSize, longEdge);
                mirrors.put(longEdge, m);
            }
            return m;
        }
    }

    /** Frame counter of the native-size mirror, or -1 if none is running. */
    public long seqNative() {
        synchronized (mirrors) {
            Mirror m = mirrors.get(Math.max(sourceSize.x, sourceSize.y));
            return m == null ? -1 : m.frames;
        }
    }

    /** Block until the screen changed after frame {@code seq0} and then stayed still for idleMs.
     *  Returns "stable|nochange|timeout elapsedMs frames". */
    public String waitIdle(long seq0, long firstMs, long idleMs, long timeoutMs) throws Exception {
        Mirror m;
        synchronized (mirrors) {
            m = mirrors.get(Math.max(sourceSize.x, sourceSize.y));
        }
        if (m == null) return "nomirror 0 -1";
        long t0 = System.nanoTime();
        while (true) {
            long el = (System.nanoTime() - t0) / 1000000L;
            long f = m.frames;
            if (f > seq0) {
                if ((System.nanoTime() - m.lastFrameNs) / 1000000L >= idleMs) return "stable " + el + " " + f;
            } else if (el >= firstMs) {
                return "nochange " + el + " " + f;
            }
            if (el >= timeoutMs) return "timeout " + el + " " + f;
            Thread.sleep(6);
        }
    }

    /** Create the mirror for this size ahead of the first capture request. */
    public void warm(CaptureArgs args) throws Exception {
        mirrorCapture(resolveLongEdge(args), clampQuality(args.quality), args.format);
    }

    private static DisplayManager initDisplayManager() throws Exception {
        if (android.os.Looper.getMainLooper() == null) {
            android.os.Looper.prepareMainLooper();
        }
        Class<?> atCls = Class.forName("android.app.ActivityThread");
        Object atInst = atCls.getMethod("systemMain").invoke(null);
        Context sysCtx = (Context) atCls.getMethod("getSystemContext").invoke(atInst);
        // Android 14+ rejects createVirtualDisplay when the Context's
        // op-package name doesn't map to the calling UID. The system
        // Context's package is "android" but we run as shell UID (2000),
        // so the check fails with:
        //   SecurityException: packageName must match the calling uid
        // Three-tier strategy:
        //  1. createPackageContext("com.android.shell", 0) — usually
        //     returns a context whose getOpPackageName() is the shell
        //     package, which matches shell UID.
        //  2. If that didn't change getOpPackageName(), wrap the result
        //     to force the override (DisplayManagerGlobal reads
        //     context.getOpPackageName() to populate the system request).
        //  3. If createPackageContext threw, wrap the system context.
        Context base = sysCtx;
        String chosen;
        try {
            base = sysCtx.createPackageContext("com.android.shell", 0);
            chosen = "com.android.shell (pkg-ctx)";
        } catch (Throwable t) {
            System.err.println("screenshot: createPackageContext(com.android.shell) failed: " + t);
            chosen = "com.android.shell (wrapped sysCtx)";
        }
        if (!"com.android.shell".equals(base.getOpPackageName())) {
            final Context inner = base;
            base = new android.content.ContextWrapper(inner) {
                @Override public String getPackageName()   { return "com.android.shell"; }
                @Override public String getOpPackageName() { return "com.android.shell"; }
            };
            chosen += " + wrapper";
        }
        System.err.println("screenshot: display ctx = " + chosen
                + ", op=" + base.getOpPackageName());
        return (DisplayManager) base.getSystemService(Context.DISPLAY_SERVICE);
    }

    public byte[] capture(CaptureArgs args) {
        int longEdge = resolveLongEdge(args);
        int quality = clampQuality(args.quality);
        boolean png = isPng(args.format);

        byte[] result;
        if (mirrorAvailable) {
            try {
                result = mirrorCapture(longEdge, quality, args.format);
            } catch (Throwable t) {
                System.err.println("screenshot: mirror.capture failed, falling back: " + t);
                result = fallbackCapture(longEdge, quality, args.format);
            }
        } else {
            result = fallbackCapture(longEdge, quality, args.format);
        }

        return result;
    }

    private byte[] mirrorCapture(int longEdge, int quality, String format) throws Exception {
        Mirror m;
        long t0 = System.nanoTime();
        boolean created = false;
        synchronized (mirrors) {
            m = mirrors.get(longEdge);
            if (m == null) {
                m = Mirror.create(displayManager, sourceSize, longEdge);
                mirrors.put(longEdge, m);
                created = true;
            }
        }
        long t1 = System.nanoTime();
        byte[] b = m.encodeLatest(format, quality);
        if (DEBUG) System.err.println("shot edge=" + longEdge + " create=" + (created ? (t1 - t0) / 1000000 : 0) + "ms encode=" + (System.nanoTime() - t1) / 1000000 + "ms bytes=" + b.length);
        return b;
    }

    private byte[] fallbackCapture(int longEdge, int quality, String format) {
        return "ERR:no-mirror".getBytes(StandardCharsets.UTF_8);
    }

    private static byte[] encode(Bitmap bmp, String format, int quality) {
        ByteArrayOutputStream baos = new ByteArrayOutputStream(64 * 1024);
        Bitmap.CompressFormat cf = compressFormat(format);
        bmp.compress(cf, cf == Bitmap.CompressFormat.PNG ? 100 : quality, baos);
        return baos.toByteArray();
    }

    private static boolean isPng(String format) {
        return "png".equalsIgnoreCase(format);
    }

    private static Bitmap.CompressFormat compressFormat(String format) {
        if (isPng(format)) return Bitmap.CompressFormat.PNG;
        if ("webp".equalsIgnoreCase(format)) {
            try {
                return Bitmap.CompressFormat.valueOf("WEBP_LOSSY");
            } catch (IllegalArgumentException ignored) {
                return Bitmap.CompressFormat.valueOf("WEBP");
            }
        }
        return Bitmap.CompressFormat.JPEG;
    }

    private int resolveLongEdge(CaptureArgs args) {
        if (args.max) return Math.max(sourceSize.x, sourceSize.y);
        int v = args.longEdge > 0 ? args.longEdge : 768;
        if (sourceSize.x > 0) {
            int srcLong = Math.max(sourceSize.x, sourceSize.y);
            if (v > srcLong) v = srcLong;
        }
        return v;
    }

    private static int clampQuality(int q) {
        if (q <= 0) return JPEG_DEFAULT_Q;
        if (q > 100) return 100;
        return q;
    }

    private static Point lookupSourceSize() {
        try {
            Class<?> dmg = Class.forName("android.hardware.display.DisplayManagerGlobal");
            Object inst = dmg.getMethod("getInstance").invoke(null);
            Display d = (Display) dmg.getMethod("getRealDisplay", int.class)
                    .invoke(inst, Display.DEFAULT_DISPLAY);
            Point p = new Point();
            d.getRealSize(p);
            return p;
        } catch (Throwable t) {
            return new Point(0, 0);
        }
    }

    // ---- value object ----

    public static final class CaptureArgs {
        public int longEdge = 0;        // 0 means "default" (768)
        public int quality = JPEG_DEFAULT_Q;
        public String format = "jpeg";
        public boolean max = false;
        public int fps = 0;             // 0 = uncapped (stream command only)
        public int bitrateKbps = 0;     // 0 = default (6000 for stream_h264)
        public int tile = 0;            // 0 = default (128 for stream_tilejpeg)
        public int gopSec = 0;          // 0 = default (1 for stream_h264)
        public boolean secureCheck = false;
    }

    // ---- mirror pipeline ----

    /**
     * One VirtualDisplay mirroring the screen into an ImageReader. Frames arrive at ~30 fps even on a still page
     * (status-bar traffic indicator etc.), so frames are NOT copied; the listener only hashes a sparse grid of pixels
     * and keeps the newest frame that differs from the previous one (an Image held, no memcpy). {@code frames} therefore
     * counts real picture changes, which lets callers ask "did the picture change since X" and "has it been still for N ms".
     * The pixels are copied to a Bitmap only when a screenshot is requested.
     */
    static final class Mirror {
        final ImageReader reader;
        final VirtualDisplay vd;
        final HandlerThread listenerThread;
        final int outW, outH;
        final Object lock = new Object();
        volatile long frames = 0;          // number of picture changes seen
        volatile long lastFrameNs = 0;     // when the picture last changed
        long lastEncodedSeq;
        private Image held;                // newest changed frame
        private long heldSeq = 0;
        private long lastSig = 0;
        private Bitmap scratch;
        private int scratchRowPix;

        private Mirror(ImageReader reader, VirtualDisplay vd, HandlerThread listenerThread, int outW, int outH) {
            this.reader = reader;
            this.vd = vd;
            this.listenerThread = listenerThread;
            this.outW = outW;
            this.outH = outH;
        }

        static Mirror create(DisplayManager dm, Point sourceSize, int targetLongEdge) throws Exception {
            int srcW = sourceSize.x, srcH = sourceSize.y;
            if (srcW <= 0 || srcH <= 0) {
                Display d = dm.getDisplay(Display.DEFAULT_DISPLAY);
                Point p = new Point();
                d.getRealSize(p);
                srcW = p.x; srcH = p.y;
            }
            int longEdge = Math.max(srcW, srcH);
            float scale = (float) targetLongEdge / longEdge;
            if (scale > 1f) scale = 1f;
            int outW = Math.max(1, Math.round(srcW * scale));
            int outH = Math.max(1, Math.round(srcH * scale));

            ImageReader reader = ImageReader.newInstance(outW, outH, PixelFormat.RGBA_8888, 3);
            int flags;
            try {
                flags = DisplayManager.class.getDeclaredField("VIRTUAL_DISPLAY_FLAG_AUTO_MIRROR").getInt(null);
            } catch (Throwable t) {
                flags = 16;
            }
            HandlerThread ht = new HandlerThread("pl-mirror-" + outW);
            ht.start();
            Handler handler = new Handler(ht.getLooper());
            final Mirror[] holder = new Mirror[1];
            reader.setOnImageAvailableListener(new ImageReader.OnImageAvailableListener() {
                @Override public void onImageAvailable(ImageReader r) {
                    Mirror mr = holder[0];
                    if (mr == null) return;
                    Image img;
                    try { img = r.acquireLatestImage(); } catch (Throwable t) { return; }
                    if (img == null) return;
                    mr.onFrame(img);
                }
            }, handler);
            VirtualDisplay vd = dm.createVirtualDisplay("pl-mirror-" + outW + "x" + outH, outW, outH, 320, reader.getSurface(), flags);
            if (vd == null) {
                reader.close();
                ht.quitSafely();
                throw new RuntimeException("createVirtualDisplay returned null");
            }
            Mirror m = new Mirror(reader, vd, ht, outW, outH);
            holder[0] = m;
            long deadline = System.nanoTime() + 1_500_000_000L;
            while (System.nanoTime() < deadline) {
                synchronized (m.lock) {
                    if (m.held != null) return m;
                }
                Thread.sleep(15);
            }
            return m;
        }

        /** Hash of a sparse pixel grid (skipping the status bar and the gesture bar), low 3 bits of each channel dropped. */
        private static long signature(Image img) {
            Image.Plane p = img.getPlanes()[0];
            java.nio.ByteBuffer b = p.getBuffer();
            int stride = p.getRowStride(), ps = p.getPixelStride();
            int w = img.getWidth(), h = img.getHeight();
            int y0 = h * 6 / 100, y1 = h * 97 / 100;
            long hash = 1469598103934665603L;
            int limit = b.limit() - 4;
            for (int y = y0; y < y1; y += 16) {
                for (int x = 0; x < w; x += 12) {
                    int idx = y * stride + x * ps;
                    if (idx > limit) continue;
                    int v = (b.getInt(idx) >> 3) & 0x1f1f1f1f;
                    hash = (hash ^ v) * 1099511628211L;
                }
            }
            return hash;
        }

        private void onFrame(Image img) {
            boolean keep = false;
            try {
                long sig = signature(img);
                synchronized (lock) {
                    if (held != null && sig == lastSig) return;       // same picture: ignore (finally closes img)
                    if (held != null) { try { held.close(); } catch (Throwable ignored) {} }
                    held = img;
                    keep = true;
                    lastSig = sig;
                    lastFrameNs = System.nanoTime();
                    heldSeq = ++frames;
                }
            } catch (Throwable ignored) {
            } finally {
                if (!keep) { try { img.close(); } catch (Throwable ignored) {} }
            }
        }

        byte[] encodeLatest(String format, int quality) {
            synchronized (lock) {
                if (held == null) throw new IllegalStateException("no frame yet");
                lastEncodedSeq = heldSeq;
                Image.Plane p = held.getPlanes()[0];
                int rowPix = p.getRowStride() / Math.max(1, p.getPixelStride());
                int h = held.getHeight();
                if (scratch == null || scratchRowPix != rowPix || scratch.getHeight() != h) {
                    if (scratch != null) scratch.recycle();
                    scratch = Bitmap.createBitmap(rowPix, h, Bitmap.Config.ARGB_8888);
                    scratchRowPix = rowPix;
                }
                p.getBuffer().rewind();
                scratch.copyPixelsFromBuffer(p.getBuffer());
                Bitmap toEncode = scratch;
                boolean recycle = false;
                if (rowPix != outW) {
                    toEncode = Bitmap.createBitmap(scratch, 0, 0, outW, outH);
                    recycle = true;
                }
                try {
                    ByteArrayOutputStream baos = new ByteArrayOutputStream(64 * 1024);
                    Bitmap.CompressFormat cf = compressFormat(format);
                    toEncode.compress(cf, cf == Bitmap.CompressFormat.PNG ? 100 : quality, baos);
                    return baos.toByteArray();
                } finally {
                    if (recycle) toEncode.recycle();
                }
            }
        }

        void close() {
            try { reader.setOnImageAvailableListener(null, null); } catch (Throwable ignored) {}
            try { vd.release(); } catch (Throwable ignored) {}
            synchronized (lock) {
                if (held != null) { try { held.close(); } catch (Throwable ignored) {} held = null; }
                if (scratch != null) { scratch.recycle(); scratch = null; }
            }
            try { reader.close(); } catch (Throwable ignored) {}
            try { listenerThread.quitSafely(); } catch (Throwable ignored) {}
        }
    }
}
