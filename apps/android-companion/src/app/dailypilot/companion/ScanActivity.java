package app.dailypilot.companion;

import android.Manifest;
import android.annotation.SuppressLint;
import android.app.Activity;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.res.Configuration;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.ImageFormat;
import android.graphics.Paint;
import android.graphics.Path;
import android.graphics.RectF;
import android.hardware.camera2.CameraCaptureSession;
import android.hardware.camera2.CameraCharacteristics;
import android.hardware.camera2.CameraDevice;
import android.hardware.camera2.CameraManager;
import android.hardware.camera2.CameraMetadata;
import android.hardware.camera2.CaptureRequest;
import android.hardware.camera2.params.StreamConfigurationMap;
import android.media.Image;
import android.media.ImageReader;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.Looper;
import android.provider.Settings;
import android.util.Size;
import android.view.Gravity;
import android.view.HapticFeedbackConstants;
import android.view.SurfaceHolder;
import android.view.SurfaceView;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowManager;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;

import app.dailypilot.companion.MainActivity.Ui;

import java.io.InputStream;
import java.nio.ByteBuffer;
import java.util.Arrays;

/**
 * Point the phone at the code on the computer's screen. Gives back {@code link}, or {@code paste} when the user would
 * rather type it in. The camera is asked for here and nowhere else, and is on only while this page is in front.
 */
public class ScanActivity extends Activity {
    static final String LINK = "link", PASTE = "paste";
    private static final int ASK_CAMERA = 1, PICK_PICTURE = 2;
    private static final int WHITE = 0xFFFFFFFF, SOFT = 0xCCFFFFFF;

    private final Handler main = new Handler(Looper.getMainLooper());
    private Ui ui;
    private FrameLayout stage;
    private SurfaceView view;
    private Frame frame;
    private TextView told;
    private LinearLayout panel;
    private OrientationGuard orientation;
    private String cameraId;
    private Size size;          // of the frames, as the sensor lies in the phone
    private int sensorTurn;
    private boolean resumed, asking, ready, done, failed;

    // The camera is opened, used and closed on its own thread. `want` and `surface` say how it should be; `settle` makes it so.
    private HandlerThread thread;
    private Handler bg;
    private volatile boolean want, ending;
    private volatile int surface;   // counts up when the surface goes away: what was opened for an earlier one is useless
    private boolean opening;
    private int openedFor;
    private CameraDevice camera;
    private ImageReader reader;
    private byte[] luma = new byte[0];
    private int turn;

    @Override protected void onCreate(Bundle b) {
        super.onCreate(b);
        ui = new Ui(this);
        orientation = OrientationGuard.attach(this);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        thread = new HandlerThread("dp-scan");
        thread.start();
        bg = new Handler(thread.getLooper());
        setContentView(build());
        ui.bars(Color.BLACK, Color.BLACK);
        if (!allowed()) {
            asking = true;
            requestPermissions(new String[]{Manifest.permission.CAMERA}, ASK_CAMERA);
        }
    }

    @Override protected void onResume() {
        super.onResume();
        orientation.onResume();
        resumed = true;
        failed = false;
        refresh();
    }

    @Override protected void onPause() {
        super.onPause();
        resumed = false;
        update();
    }

    @Override protected void onDestroy() {
        super.onDestroy();
        orientation.detach();
        done = true;
        main.removeCallbacksAndMessages(null);
        update();
        ending = true;
        bg.post(() -> { if (!opening) thread.quit(); });   // one that is just opening is closed first, when it has
    }

    @Override public void onConfigurationChanged(Configuration c) {
        super.onConfigurationChanged(c);
        stage.post(this::place);
    }

    @Override public void onRequestPermissionsResult(int code, String[] what, int[] got) {
        super.onRequestPermissionsResult(code, what, got);
        asking = false;
        if (resumed) refresh();
    }

    private boolean allowed() { return checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED; }

    /** The camera, or why there is none and what to do instead. */
    private void refresh() {
        if (!allowed()) {
            if (!asking) say("要用相机才能扫码", "在「权限」里允许相机，再回到这里。不想给也行：把电脑上的链接粘贴进来，一样能连。", "去设置", this::openSettings);
        } else if (size == null && !choose() || failed) {
            say("相机打不开", "可能别的软件正在用它。也可以把电脑上的链接粘贴进来，一样能连。", "再试一次", () -> { failed = false; refresh(); });
        } else {
            panel.setVisibility(View.GONE);
            frame.setVisibility(View.VISIBLE);
            told.setVisibility(View.VISIBLE);
            if (view.getVisibility() != View.VISIBLE) {
                view.getHolder().setFixedSize(size.getWidth(), size.getHeight());
                view.setVisibility(View.VISIBLE);
            }
            place();
        }
        update();
    }

    private void openSettings() {
        try { startActivity(new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:" + getPackageName()))); } catch (Throwable ignored) { }
    }

    // ---------- the camera

    private boolean choose() {
        try {
            CameraManager m = (CameraManager) getSystemService(CAMERA_SERVICE);
            for (String id : m.getCameraIdList()) {
                CameraCharacteristics c = m.getCameraCharacteristics(id);
                Integer facing = c.get(CameraCharacteristics.LENS_FACING);
                boolean back = facing != null && facing == CameraMetadata.LENS_FACING_BACK;
                if (cameraId != null && !back) continue;
                StreamConfigurationMap map = c.get(CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP);
                Size s = map == null ? null : best(map.getOutputSizes(ImageFormat.YUV_420_888), map.getOutputSizes(SurfaceHolder.class));
                if (s == null) continue;
                Integer turned = c.get(CameraCharacteristics.SENSOR_ORIENTATION);
                cameraId = id;
                size = s;
                sensorTurn = turned == null ? 90 : turned;
                if (back) break;
            }
        } catch (Throwable t) {
            Store.log(this, "scan: no camera, " + t.getClass().getSimpleName());
        }
        return size != null;
    }

    /** Near 1280×720: enough to read the code from arm's length, small enough to look at many a second. */
    private static Size best(Size[] read, Size[] shown) {
        Size best = null;
        long off = Long.MAX_VALUE;
        for (Size s : read == null ? new Size[0] : read) {
            if (shown == null || !Arrays.asList(shown).contains(s) || s.getWidth() > 1920 || s.getHeight() > 1440) continue;
            long d = Math.abs((long) s.getWidth() * s.getHeight() - 1280L * 720L);
            if (d < off) { off = d; best = s; }
        }
        return best;
    }

    private void update() {
        want = resumed && ready && !done && !failed && allowed();
        bg.post(this::settle);
    }

    @SuppressLint("MissingPermission")
    private void settle() {
        if (opening) return;   // it comes back here when that is over
        if (camera != null && (!want || openedFor != surface)) close();
        if (!want || camera != null) return;
        opening = true;
        openedFor = surface;
        try {
            ((CameraManager) getSystemService(CAMERA_SERVICE)).openCamera(cameraId, new CameraDevice.StateCallback() {
                @Override public void onOpened(CameraDevice c) {
                    opening = false;
                    camera = c;
                    if (want && openedFor == surface) start(); else settle();
                    if (ending) thread.quit();
                }
                @Override public void onDisconnected(CameraDevice c) { lost(c, "taken"); }
                @Override public void onError(CameraDevice c, int error) { lost(c, "error " + error); }
            }, bg);
        } catch (Throwable t) {
            lost(null, t.getClass().getSimpleName());
        }
    }

    private void start() {
        try {
            final CameraDevice of = camera;
            reader = ImageReader.newInstance(size.getWidth(), size.getHeight(), ImageFormat.YUV_420_888, 2);
            reader.setOnImageAvailableListener(this::look, bg);
            of.createCaptureSession(Arrays.asList(view.getHolder().getSurface(), reader.getSurface()), new CameraCaptureSession.StateCallback() {
                @Override public void onConfigured(CameraCaptureSession s) {
                    if (camera != of) return;
                    try {
                        CaptureRequest.Builder r = of.createCaptureRequest(CameraDevice.TEMPLATE_PREVIEW);
                        r.addTarget(view.getHolder().getSurface());
                        r.addTarget(reader.getSurface());
                        r.set(CaptureRequest.CONTROL_AF_MODE, CameraMetadata.CONTROL_AF_MODE_CONTINUOUS_PICTURE);
                        s.setRepeatingRequest(r.build(), null, bg);
                    } catch (Throwable t) {
                        lost(of, t.getClass().getSimpleName());
                    }
                }
                @Override public void onConfigureFailed(CameraCaptureSession s) { if (camera == of) lost(of, "not configured"); }
            }, bg);
        } catch (Throwable t) {
            lost(camera, t.getClass().getSimpleName());
        }
    }

    private void close() {
        CameraDevice c = camera;
        camera = null;
        try { if (c != null) c.close(); } catch (Throwable ignored) { }
        try { if (reader != null) reader.close(); } catch (Throwable ignored) { }
        reader = null;
    }

    private void lost(CameraDevice c, String why) {
        if (camera != null && c != null && c != camera) { c.close(); return; }   // an earlier one
        opening = false;
        if (camera == null) camera = c;
        close();
        Store.log(this, "scan: camera " + why);
        if (ending) { thread.quit(); return; }
        if (!want || openedFor != surface) { settle(); return; }   // it was on its way out anyway
        want = false;
        main.post(() -> { failed = true; if (resumed) refresh(); });
    }

    private void look(ImageReader from) {
        try (Image im = from.acquireLatestImage()) {
            if (im == null || !want) return;
            Image.Plane y = im.getPlanes()[0];
            ByteBuffer raw = y.getBuffer();
            if (luma.length < raw.remaining()) luma = new byte[raw.remaining()];
            raw.get(luma, 0, raw.remaining());
            String text = QrRead.frame(luma, y.getRowStride(), im.getWidth(), im.getHeight(), turn++);
            if (text != null) main.post(() -> found(text));
        } catch (Throwable t) {
            Store.log(this, "scan: frame " + t.getClass().getSimpleName());
        }
    }

    // ---------- what it read

    private void found(String text) {
        if (done || !resumed) return;
        if (PairLink.parse(text) == null) {
            tell("这不是连电脑用的二维码，请对准电脑上打开的那个", 3500);
            return;
        }
        done = true;
        update();
        stage.performHapticFeedback(HapticFeedbackConstants.VIRTUAL_KEY);
        setResult(RESULT_OK, new Intent().putExtra(LINK, text));
        finish();
    }

    private final Runnable usual = () -> told.setText("对准电脑屏幕上的二维码");

    private void tell(String s, long ms) {
        if (told.getVisibility() != View.VISIBLE && ms > 0) Toast.makeText(this, s, Toast.LENGTH_LONG).show();  // without a camera there is no line for it
        told.setText(s);
        main.removeCallbacks(usual);
        if (ms > 0) main.postDelayed(usual, ms);
    }

    private void pick() {
        try {
            Intent in = new Intent("android.provider.action.PICK_IMAGES").setType("image/*");
            if (Build.VERSION.SDK_INT < 33 || in.resolveActivity(getPackageManager()) == null) {
                in = Intent.createChooser(new Intent(Intent.ACTION_GET_CONTENT).addCategory(Intent.CATEGORY_OPENABLE).setType("image/*"), "选二维码图片");
            }
            startActivityForResult(in, PICK_PICTURE);
        } catch (Throwable t) {
            tell("打不开相册", 3500);
        }
    }

    @Override protected void onActivityResult(int code, int result, Intent data) {
        final Uri uri = code == PICK_PICTURE && result == RESULT_OK && data != null ? data.getData() : null;
        if (uri == null) return;
        tell("正在看这张图…", 0);
        new Thread(() -> {
            final String text = read(uri);
            main.post(() -> {
                if (text != null) found(text);
                else tell("这张图里没找到二维码，换一张试试", 5000);
            });
        }, "dp-scan-pic").start();
    }

    private String read(Uri uri) {
        try {
            BitmapFactory.Options o = new BitmapFactory.Options();
            o.inJustDecodeBounds = true;
            try (InputStream is = getContentResolver().openInputStream(uri)) { BitmapFactory.decodeStream(is, null, o); }
            int side = Math.max(o.outWidth, o.outHeight);
            if (side <= 0) return null;
            o = new BitmapFactory.Options();
            for (o.inSampleSize = 1; side / o.inSampleSize > 2600; ) o.inSampleSize *= 2;
            Bitmap b;
            try (InputStream is = getContentResolver().openInputStream(uri)) { b = BitmapFactory.decodeStream(is, null, o); }
            if (b == null) return null;
            int w = b.getWidth(), h = b.getHeight();
            int[] px = new int[w * h];
            b.getPixels(px, 0, w, 0, 0, w, h);
            b.recycle();
            return QrRead.photo(px, w, h);
        } catch (Throwable t) {
            Store.log(this, "scan: picture " + t.getClass().getSimpleName());
            return null;
        }
    }

    // ---------- the page

    private View build() {
        stage = new FrameLayout(this);
        stage.setBackgroundColor(Color.BLACK);
        view = new SurfaceView(this);
        view.setVisibility(View.GONE);
        view.getHolder().addCallback(new SurfaceHolder.Callback() {
            @Override public void surfaceCreated(SurfaceHolder h) { }
            @Override public void surfaceChanged(SurfaceHolder h, int format, int w, int hi) {
                ready = size != null && w == size.getWidth() && hi == size.getHeight();
                update();
            }
            @Override public void surfaceDestroyed(SurfaceHolder h) {
                ready = false;
                surface++;
                update();
            }
        });
        stage.addView(view, new FrameLayout.LayoutParams(1, 1, Gravity.CENTER));
        frame = new Frame(this, ui.dp(1), ui.accent);
        stage.addView(frame, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));

        told = ui.tv("对准电脑屏幕上的二维码", 16, WHITE, Ui.W_MED);
        told.setGravity(Gravity.CENTER);
        told.setPadding(ui.dp(28), 0, ui.dp(28), 0);
        told.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        stage.addView(told, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.TOP));

        panel = ui.vbox();
        panel.setGravity(Gravity.CENTER);
        panel.setPadding(ui.dp(32), ui.dp(56), ui.dp(32), ui.dp(64));
        panel.setBackgroundColor(Color.BLACK);
        panel.setVisibility(View.GONE);
        stage.addView(panel, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));

        TextView back = ui.textButton("返回", WHITE, v -> finish());
        stage.addView(back, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ui.dp(52), Gravity.TOP | Gravity.LEFT));
        TextView title = ui.tv("扫一扫", 17, WHITE, Ui.W_BOLD);
        title.setGravity(Gravity.CENTER);
        stage.addView(title, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ui.dp(52), Gravity.TOP | Gravity.CENTER_HORIZONTAL));

        LinearLayout row = ui.hbox();
        row.setPadding(ui.dp(12), 0, ui.dp(12), ui.dp(10));
        row.addView(ui.textButton("从相册选图", WHITE, v -> pick()), ui.lpw(1f));
        row.addView(ui.textButton("改用粘贴链接", WHITE, v -> paste()), ui.lpw(1f));
        stage.addView(row, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.BOTTOM));
        stage.addOnLayoutChangeListener((v, l, t, r, bo, ol, ot, or, ob) -> { if (r - l != or - ol || bo - t != ob - ot) stage.post(this::place); });
        return stage;
    }

    private void paste() {
        setResult(RESULT_OK, new Intent().putExtra(PASTE, true));
        finish();
    }

    private void say(String title, String how, String button, final Runnable act) {
        view.setVisibility(View.GONE);
        frame.setVisibility(View.GONE);
        told.setVisibility(View.GONE);
        panel.removeAllViews();
        TextView t = ui.tv(title, 20, WHITE, Ui.W_BOLD);
        t.setGravity(Gravity.CENTER);
        panel.addView(t);
        TextView h = ui.tv(how, 15, SOFT, Ui.W_REG);
        h.setGravity(Gravity.CENTER);
        h.setLineSpacing(0, 1.3f);
        panel.addView(h, ui.lp(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT, 0, 10, 0, 22));
        panel.addView(ui.button(button, Ui.B_PRIMARY, v -> act.run()), new LinearLayout.LayoutParams(ui.dp(220), ui.dp(50)));
        panel.setVisibility(View.VISIBLE);
    }

    /** The picture fills the page without being stretched; what does not fit is outside of it. */
    private void place() {
        int w = stage.getWidth(), h = stage.getHeight();
        if (w <= 0 || h <= 0) return;
        if (size != null) {
            boolean lies = (sensorTurn - getWindowManager().getDefaultDisplay().getRotation() * 90) % 180 == 0;
            float pw = lies ? size.getWidth() : size.getHeight(), ph = lies ? size.getHeight() : size.getWidth();
            float k = Math.max(w / pw, h / ph);
            FrameLayout.LayoutParams p = (FrameLayout.LayoutParams) view.getLayoutParams();
            int nw = Math.round(pw * k), nh = Math.round(ph * k);
            if (p.width != nw || p.height != nh) {
                p.width = nw;
                p.height = nh;
                view.setLayoutParams(p);
            }
        }
        float side = Math.max(ui.dp(140), Math.min(Math.min(w * 0.72f, ui.dp(320)), h - ui.dp(210)));
        float top = Math.max(ui.dp(60), (h - side) * 0.42f);
        frame.set((w - side) / 2f, top, side);
        FrameLayout.LayoutParams p = (FrameLayout.LayoutParams) told.getLayoutParams();
        if (p.topMargin != (int) (top + side) + ui.dp(18)) {
            p.topMargin = (int) (top + side) + ui.dp(18);
            told.setLayoutParams(p);
        }
    }

    /** Dark all around, clear where the code goes. */
    private static final class Frame extends View {
        private final Paint p = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Path dark = new Path(), corners = new Path();
        private final int dp, color;

        Frame(Activity a, int dp, int color) {
            super(a);
            this.dp = dp;
            this.color = color;
        }

        void set(float x, float y, float side) {
            float r = 18 * dp, len = 26 * dp;
            RectF box = new RectF(x, y, x + side, y + side);
            dark.reset();
            dark.setFillType(Path.FillType.EVEN_ODD);
            dark.addRect(0, 0, getWidth(), getHeight(), Path.Direction.CW);
            dark.addRoundRect(box, r, r, Path.Direction.CW);
            corners.reset();
            for (int i = 0; i < 4; i++) {
                boolean right = i % 2 == 1, low = i > 1;
                float cx = right ? box.right : box.left, cy = low ? box.bottom : box.top, sx = right ? -1 : 1, sy = low ? -1 : 1;
                corners.moveTo(cx, cy + sy * (r + len));
                corners.lineTo(cx, cy + sy * r);
                corners.quadTo(cx, cy, cx + sx * r, cy);
                corners.lineTo(cx + sx * (r + len), cy);
            }
            invalidate();
        }

        @Override protected void onDraw(Canvas c) {
            p.setStyle(Paint.Style.FILL);
            p.setColor(0x99000000);
            c.drawPath(dark, p);
            p.setStyle(Paint.Style.STROKE);
            p.setStrokeCap(Paint.Cap.ROUND);
            p.setStrokeWidth(4 * dp);
            p.setColor(color == 0xFF1D4ED8 || color == 0xFF2447F9 ? 0xFF6EA8FF : color);   // the blue of a light page is too dark over a picture
            c.drawPath(corners, p);
        }
    }
}
