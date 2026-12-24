package app.dailypilot.companion;

import android.app.Activity;
import android.content.Context;
import android.content.pm.ActivityInfo;
import android.content.res.Configuration;
import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Paint;
import android.graphics.RectF;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.net.ConnectivityManager;
import android.net.Network;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.text.Editable;
import android.text.InputType;
import android.text.TextUtils;
import android.text.TextWatcher;
import android.util.DisplayMetrics;
import android.view.Gravity;
import android.view.KeyEvent;
import android.view.MotionEvent;
import android.view.ScaleGestureDetector;
import android.view.SurfaceHolder;
import android.view.SurfaceView;
import android.view.VelocityTracker;
import android.view.View;
import android.view.ViewConfiguration;
import android.view.ViewGroup;
import android.view.WindowManager;
import android.view.inputmethod.BaseInputConnection;
import android.view.inputmethod.EditorInfo;
import android.view.inputmethod.InputConnection;
import android.view.inputmethod.InputConnectionWrapper;
import android.view.inputmethod.InputMethodManager;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.HorizontalScrollView;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.OverScroller;
import android.widget.ProgressBar;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONObject;

import java.util.ArrayList;
import java.util.List;
import java.util.Locale;

/**
 * 原生全屏远控工作台：
 * - MediaCodec 硬件解码到 SurfaceView（1.0x–5.0x 捏合缩放、双模式切换、Snug 自适应重排）
 * - 三档触控：Snug 单指惯性滚动 / 虚拟触控板（带绘制光标）/ 直接触控
 * - 顶部 44dp 浮栏：返回、当前应用胶囊（点击开抽屉 / 横滑切窗）、单窗/整屏切换、链路遥测
 * - 底部 48dp 拇指 Dock：手势、适配、键盘、右键、更多（不含语音输入按钮，直接使用手机系统输入法）
 * - 隐藏 1px 输入框直通中文输入法成句 + 快捷修饰键栏（⌘/⌃/⌥/⇧ + Mac/Windows 常用组合键）
 */
public class PcRemoteActivity extends Activity implements PcRemoteEngine.Listener {
    static volatile boolean isActive = false;

    private static final String MODE_SNUG = "snug";
    private static final String MODE_TRACKPAD = "trackpad";
    private static final String MODE_DIRECT = "direct";

    private final Handler main = new Handler(Looper.getMainLooper());
    private PcRemoteEngine engine;
    private JSONObject targetHost;
    private boolean startFullDesktop;
    private String initialBundleId = "";
    private int initialWindowId = 0;

    private String touchMode = MODE_SNUG;
    private boolean chromeVisible = true;
    private boolean drawerOpen = false;
    private boolean drawerAllTab = false;
    private boolean moreOpen = false;
    private boolean imeBarVisible = false;
    private boolean fullScreenOverlay = true;
    private String drawerQuery = "";
    private String lastLinkLabel = "";
    private int lastRttMs;
    private int lastFps;
    private int lastRenderedWindowId = 0;
    private String lastCodec = "";

    private FrameLayout root;
    private FrameLayout canvasHost;
    private FrameLayout dockOuter;
    private SurfaceView surfaceView;
    private OverlayView overlayView;
    private RemoteImeEditText imeInput;
    private TextView composingPill;

    private LinearLayout topBar;
    private TextView appCapsuleTitle;
    private ImageView appCapsuleIcon;
    private TextView appCapsuleCount;
    private TextView toggleDesktopBtn;
    private TextView telemetryPill;

    private LinearLayout bottomDock;
    private TextView btnMode;
    private TextView btnSnug;
    private TextView btnRestoreChrome;

    private HorizontalScrollView shortcutScroll;
    private LinearLayout shortcutRow;
    private final List<TextView> modBtns = new ArrayList<>();
    private String barFor = "";

    private FrameLayout statusOverlay;
    private ProgressBar statusSpinner;
    private TextView statusText;
    private TextView statusSub;
    private LinearLayout statusBtns;
    private TextView retryBtn;

    private FrameLayout drawerMask;
    private LinearLayout drawerList;
    private EditText drawerSearch;
    private TextView tabRunning;
    private TextView tabAll;

    private FrameLayout moreMask;
    private LinearLayout moreList;

    private ConnectivityManager connMgr;
    private ConnectivityManager.NetworkCallback netCb;

    // 视图映射与手势状态
    private int videoW = 960;
    private int videoH = 600;
    private float zoomScale = 1f;
    private float panX = 0f;
    private float panY = 0f;
    private final RectF fitRect = new RectF();
    private float cursorNx = 0.5f;
    private float cursorNy = 0.5f;
    private float rippleX = -1f;
    private float rippleY = -1f;
    private long rippleTimeMs = 0L;

    private ScaleGestureDetector scaleDetector;
    private VelocityTracker velocityTracker;
    private OverScroller flingScroller;
    private int touchSlop;
    private boolean isPinching;
    private boolean isDragging;
    private boolean isScrolling;
    private boolean isLongPressing;
    private boolean isThreeFingerGesture;
    private boolean hadMultiTouch;
    private int maxPointerCount;
    private float downX, downY, lastX, lastY;
    private float tpLastX, tpLastY;
    private long downTimeMs;
    private long lastTapTimeMs;
    private float lastTapX, lastTapY;
    private Runnable longPressTask;
    private Runnable scrollMomentumTask;

    private float density = 3f;
    private OrientationGuard orientationGuard;

    @Override protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        orientationGuard = OrientationGuard.attach(this);
        isActive = true;
        density = getResources().getDisplayMetrics().density;
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        getWindow().setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE | WindowManager.LayoutParams.SOFT_INPUT_STATE_ALWAYS_HIDDEN);
        applyImmersive();

        String hostId = getIntent() == null ? "" : getIntent().getStringExtra("host_id");
        startFullDesktop = getIntent() != null && getIntent().getBooleanExtra("full_desktop", false);
        initialBundleId = getIntent() == null ? "" : getIntent().getStringExtra("bundle_id");
        initialWindowId = getIntent() == null ? 0 : getIntent().getIntExtra("window_id", 0);
        targetHost = PcHosts.getById(this, hostId);

        JSONObject prefs = PcHosts.prefs(this);
        String savedMode = prefs.optString("touch_mode", MODE_SNUG);
        if (MODE_TRACKPAD.equals(savedMode) || MODE_DIRECT.equals(savedMode)) touchMode = savedMode;

        touchSlop = ViewConfiguration.get(this).getScaledTouchSlop();
        flingScroller = new OverScroller(this);
        scaleDetector = new ScaleGestureDetector(this, new ScaleGestureDetector.SimpleOnScaleGestureListener() {
            @Override public boolean onScale(ScaleGestureDetector d) {
                float factor = d.getScaleFactor();
                float next = Math.max(1f, Math.min(5f, zoomScale * factor));
                float fx = d.getFocusX();
                float fy = d.getFocusY();
                float ratio = next / zoomScale;
                zoomScale = next;
                if (zoomScale <= 1.01f) {
                    zoomScale = 1f;
                    panX = 0f;
                    panY = 0f;
                } else {
                    float cx = canvasHost.getWidth() / 2f;
                    float cy = canvasHost.getHeight() / 2f;
                    panX = (panX - (fx - cx)) * ratio + (fx - cx);
                    panY = (panY - (fy - cy)) * ratio + (fy - cy);
                    clampPan();
                }
                layoutSurfaceAndOverlay();
                return true;
            }
        });

        engine = new PcRemoteEngine(this, this);
        buildUi();
        setContentView(root);
        registerNetworkCallback();

        if (targetHost == null) {
            showStatus(false, "未找到电脑配置", "请返回「电脑」页面重新添加或配对", true);
        } else {
            showStatus(true, "正在连接 " + targetHost.optString("name", "电脑") + "…", "正在尝试局域网 / Tailscale 直连", false);
            final Runnable go = new Runnable() {
                boolean gone;
                @Override public void run() {
                    if (gone || engine == null) return;
                    gone = true;
                    pushCanvasSize();
                    if (initialWindowId > 0) engine.setPresetWindowId(initialWindowId);
                    engine.connectHost(targetHost, startFullDesktop, initialBundleId);
                }
            };
            // Nobody is at the computer, so its display is mostly off, and an off display has no picture to send. Some
            // computers want to hear every now and then that somebody still looks.
            final String id = targetHost.optString("id", "");
            if (!targetHost.optString("hub_token", "").isEmpty()) {
                new Runnable() {
                    int again;
                    @Override public void run() {
                        new Thread(() -> {
                            JSONObject r = PcHubClient.requestJson(getApplicationContext(), id, "POST", "/hub/wake", "{}");
                            again = r.optInt("again_s", r.optBoolean("ok") ? 0 : 60);
                            main.post(() -> {
                                go.run();
                                if (again > 0 && engine != null) main.postDelayed(this, again * 1000L);
                            });
                        }, "pc-wake").start();
                    }
                }.run();
                main.postDelayed(go, 2500);
            } else canvasHost.post(go);
        }
    }

    @Override protected void onResume() {
        super.onResume();
        if (orientationGuard != null) orientationGuard.onResume();
        isActive = true;
        applyImmersive();
    }

    private static final long REST_MS = 2 * 60_000L;
    /** 离开满 2 分钟就断开：不看的时候画面和声音也一直在传，电脑一直在录屏。再点一次「实时控制」，几秒就连上。 */
    private final Runnable rest = new Runnable() {
        @Override public void run() { finish(); }
    };

    @Override protected void onStart() {
        super.onStart();
        main.removeCallbacks(rest);
        stopped = false;
        if (lostUnseen) lineLost();
    }

    @Override protected void onStop() {
        super.onStop();
        stopped = true;
        main.removeCallbacks(rest);
        main.postDelayed(rest, REST_MS);
    }

    @Override protected void onDestroy() {
        isActive = false;
        if (orientationGuard != null) { orientationGuard.detach(); orientationGuard = null; }
        main.removeCallbacksAndMessages(null);
        if (velocityTracker != null) {
            velocityTracker.recycle();
            velocityTracker = null;
        }
        unregisterNetworkCallback();
        if (engine != null) {
            engine.disconnect();
            engine.destroy();
            engine = null;
        }
        super.onDestroy();
    }

    @Override public void onConfigurationChanged(Configuration newConfig) {
        super.onConfigurationChanged(newConfig);
        applyImmersive();
        if (canvasHost != null) {
            canvasHost.post(() -> {
                clampPan();
                layoutSurfaceAndOverlay();
                pushCanvasSize();
            });
        }
    }

    /** What is typed on a keyboard of its own (Bluetooth, a tablet's cover) goes to the computer, also without the one on
     *  the screen. Left to the views, the space bar pressed the "back" button. */
    @Override public boolean dispatchKeyEvent(KeyEvent e) {
        int k = e.getKeyCode();
        if ((e.isPrintingKey() || k == KeyEvent.KEYCODE_SPACE || k == KeyEvent.KEYCODE_ENTER || k == KeyEvent.KEYCODE_DEL)
                && !drawerOpen && !moreOpen && !fullScreenOverlay && imeInput != null && !imeInput.isFocused()) {
            imeInput.resetToSentinel();
            imeInput.requestFocus();
        }
        return super.dispatchKeyEvent(e);
    }

    @Override public void onBackPressed() {
        if (moreOpen) { setMoreOpen(false); return; }
        if (drawerOpen) { setDrawerOpen(false); return; }
        if (imeBarVisible) { hideKeyboard(); return; }
        super.onBackPressed();
    }

    private void applyImmersive() {
        try {
            getWindow().setStatusBarColor(Color.BLACK);
            getWindow().setNavigationBarColor(Color.BLACK);
            if (Build.VERSION.SDK_INT >= 30) {
                getWindow().setDecorFitsSystemWindows(true);
            }
            int flags = View.SYSTEM_UI_FLAG_LAYOUT_STABLE | View.SYSTEM_UI_FLAG_LOW_PROFILE;
            getWindow().getDecorView().setSystemUiVisibility(flags);
        } catch (Throwable ignored) { }
    }

    private void registerNetworkCallback() {
        try {
            connMgr = (ConnectivityManager) getSystemService(Context.CONNECTIVITY_SERVICE);
            if (connMgr == null) return;
            netCb = new ConnectivityManager.NetworkCallback() {
                @Override public void onAvailable(Network network) {
                    if (engine != null) engine.notifyNetworkChange();
                }

                @Override public void onLost(Network network) {
                    if (engine != null) engine.notifyNetworkChange();
                }
            };
            connMgr.registerDefaultNetworkCallback(netCb);
        } catch (Throwable ignored) { }
    }

    private void unregisterNetworkCallback() {
        try {
            if (connMgr != null && netCb != null) connMgr.unregisterNetworkCallback(netCb);
        } catch (Throwable ignored) { }
        netCb = null;
    }

    // ---------------- UI 搭建 ----------------

    private void buildUi() {
        root = new FrameLayout(this);
        root.setBackgroundColor(Color.BLACK);

        // 1. 垂直无遮挡主列：topBar -> canvasHost (weight=1) -> composingPill -> shortcutScroll -> dockOuter
        LinearLayout mainCol = new LinearLayout(this);
        mainCol.setOrientation(LinearLayout.VERTICAL);
        mainCol.setBackgroundColor(Color.BLACK);

        // 2. 视频画布容器
        canvasHost = new FrameLayout(this);
        canvasHost.setBackgroundColor(0xFF0A0B0E);
        surfaceView = new SurfaceView(this);
        surfaceView.getHolder().addCallback(new SurfaceHolder.Callback() {
            @Override public void surfaceCreated(SurfaceHolder holder) {
                if (engine != null) engine.attachSurface(holder.getSurface());
            }

            @Override public void surfaceChanged(SurfaceHolder holder, int format, int width, int height) {
                if (engine != null) engine.attachSurface(holder.getSurface());
            }

            @Override public void surfaceDestroyed(SurfaceHolder holder) {
                if (engine != null) engine.attachSurface(null);
            }
        });
        canvasHost.addView(surfaceView, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));

        overlayView = new OverlayView(this);
        canvasHost.addView(overlayView, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));

        canvasHost.setOnTouchListener((v, ev) -> handleCanvasTouch(ev));
        canvasHost.addOnLayoutChangeListener((v, l, t, r, b, ol, ot, or, ob) -> {
            if (r - l != or - ol || b - t != ob - ot) {
                layoutSurfaceAndOverlay();
                pushCanvasSize();
            }
        });

        // 3. 隐藏 1px 输入法桥（无任何自建语音输入，完全交给手机系统输入法）
        imeInput = new RemoteImeEditText(this);
        FrameLayout.LayoutParams imeLp = new FrameLayout.LayoutParams(1, 1);
        imeLp.gravity = Gravity.BOTTOM | Gravity.START;

        // 4. 顶部 44dp 控制栏
        topBar = new LinearLayout(this);
        topBar.setOrientation(LinearLayout.HORIZONTAL);
        topBar.setGravity(Gravity.CENTER_VERTICAL);
        topBar.setBackgroundColor(0xFF0B0D12);
        topBar.setPadding(dp(10), dp(6), dp(10), dp(6));

        TextView backBtn = pillBtn("←", 0xFFFFFFFF, 0xCC181B22);
        backBtn.setPadding(dp(12), 0, dp(12), 0);
        backBtn.setOnClickListener(v -> finish());
        topBar.addView(backBtn, lp(ViewGroup.LayoutParams.WRAP_CONTENT, dp(36), 0, 0, 8, 0));

        // 中央当前应用胶囊（点击开抽屉 / 横滑切窗）
        LinearLayout capsule = new LinearLayout(this);
        capsule.setOrientation(LinearLayout.HORIZONTAL);
        capsule.setGravity(Gravity.CENTER_VERTICAL);
        capsule.setBackground(pillBg(0xD8181B22, 0x33FFFFFF, 18));
        capsule.setPadding(dp(8), 0, dp(10), 0);
        appCapsuleIcon = new ImageView(this);
        appCapsuleIcon.setScaleType(ImageView.ScaleType.FIT_CENTER);
        appCapsuleIcon.setVisibility(View.GONE);
        capsule.addView(appCapsuleIcon, lp(dp(20), dp(20), 0, 0, 6, 0));
        appCapsuleTitle = tv(targetHost == null ? "电脑" : targetHost.optString("name", "电脑"), 13, Color.WHITE, true);
        appCapsuleTitle.setSingleLine(true);
        appCapsuleTitle.setEllipsize(TextUtils.TruncateAt.END);
        capsule.addView(appCapsuleTitle, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        appCapsuleCount = tv("▾", 11, 0xFFBAC2D0, true);
        appCapsuleCount.setPadding(dp(6), 0, 0, 0);
        capsule.addView(appCapsuleCount);

        final float[] capDownX = {0f};
        final boolean[] capSwiped = {false};
        capsule.setOnTouchListener((v, ev) -> {
            if (ev.getActionMasked() == MotionEvent.ACTION_DOWN) {
                capDownX[0] = ev.getRawX();
                capSwiped[0] = false;
                return true;
            } else if (ev.getActionMasked() == MotionEvent.ACTION_MOVE) {
                float dx = ev.getRawX() - capDownX[0];
                if (!capSwiped[0] && Math.abs(dx) > dp(42)) {
                    capSwiped[0] = true;
                    if (engine != null) engine.cycleWindow(dx > 0 ? -1 : 1);
                }
                return true;
            } else if (ev.getActionMasked() == MotionEvent.ACTION_UP) {
                if (!capSwiped[0]) setDrawerOpen(true);
                return true;
            }
            return false;
        });
        LinearLayout.LayoutParams capLp = new LinearLayout.LayoutParams(0, dp(36), 1f);
        capLp.rightMargin = dp(8);
        topBar.addView(capsule, capLp);

        toggleDesktopBtn = pillBtn(startFullDesktop ? "单窗" : "整屏", 0xFFFFFFFF, 0xCC2563EB);
        toggleDesktopBtn.setPadding(dp(11), 0, dp(11), 0);
        toggleDesktopBtn.setOnClickListener(v -> {
            if (engine != null) engine.toggleFullDesktop();
        });
        topBar.addView(toggleDesktopBtn, lp(ViewGroup.LayoutParams.WRAP_CONTENT, dp(36), 0, 0, 6, 0));

        telemetryPill = tv("连接中", 10.5f, 0xFFD4DBE6, true);
        telemetryPill.setGravity(Gravity.CENTER);
        telemetryPill.setBackground(pillBg(0xC012151B, 0x22FFFFFF, 16));
        telemetryPill.setPadding(dp(8), 0, dp(8), 0);
        topBar.addView(telemetryPill, lp(ViewGroup.LayoutParams.WRAP_CONTENT, dp(30), 0, 0, 0, 0));

        // 5. 中文拼音组合预览条（仅输入法组词时显示）
        composingPill = tv("", 13f, Color.WHITE, false);
        composingPill.setSingleLine(true);
        composingPill.setEllipsize(TextUtils.TruncateAt.START);
        composingPill.setBackgroundColor(0xFF1E2633);
        composingPill.setPadding(dp(12), dp(6), dp(12), dp(6));
        composingPill.setVisibility(View.GONE);

        // 6. 底部快捷修饰键栏（软键盘弹起时显示，位于 Dock 上方）
        shortcutScroll = new HorizontalScrollView(this);
        shortcutScroll.setHorizontalScrollBarEnabled(false);
        shortcutScroll.setBackgroundColor(0xEE171A21);
        shortcutScroll.setVisibility(View.GONE);
        shortcutRow = new LinearLayout(this);
        shortcutRow.setOrientation(LinearLayout.HORIZONTAL);
        shortcutRow.setGravity(Gravity.CENTER_VERTICAL);
        shortcutRow.setPadding(dp(8), dp(6), dp(8), dp(6));
        shortcutScroll.addView(shortcutRow);
        rebuildShortcutBar();

        // 7. 底部 48dp 拇指 Dock（仅 5 按钮，不含语音输入）
        bottomDock = new LinearLayout(this);
        bottomDock.setOrientation(LinearLayout.HORIZONTAL);
        bottomDock.setGravity(Gravity.CENTER);
        bottomDock.setBackground(pillBg(0xE0161920, 0x2EFFFFFF, 24));
        bottomDock.setPadding(dp(6), dp(4), dp(6), dp(4));

        btnMode = dockBtn(modeLabel(), v -> cycleTouchMode());
        btnSnug = dockBtn(engine.isSnugEnabled() ? "适配" : "原寸", v -> {
            boolean next = !engine.isSnugEnabled();
            engine.setSnugEnabled(next);
            btnSnug.setText(next ? "适配" : "原寸");
        });
        TextView btnKb = dockBtn("键盘", v -> toggleKeyboard());
        TextView btnRight = dockBtn("右键", v -> sendRightClickAtCursor());
        TextView btnMore = dockBtn("更多", v -> setMoreOpen(true));

        for (TextView b : new TextView[]{btnMode, btnSnug, btnKb, btnRight, btnMore}) {
            bottomDock.addView(b, new LinearLayout.LayoutParams(0, dp(40), 1f));
        }

        dockOuter = new FrameLayout(this);
        dockOuter.setBackgroundColor(Color.BLACK);
        FrameLayout.LayoutParams dLp = new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(48));
        dLp.leftMargin = dp(10);
        dLp.rightMargin = dp(10);
        dLp.topMargin = dp(6);
        dLp.bottomMargin = dp(8);
        dockOuter.addView(bottomDock, dLp);

        mainCol.addView(topBar, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        mainCol.addView(canvasHost, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));
        mainCol.addView(composingPill, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        mainCol.addView(shortcutScroll, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(44)));
        mainCol.addView(dockOuter, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        root.addView(mainCol, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        root.addView(imeInput, imeLp);

        // 浮栏隐藏后的小恢复点
        btnRestoreChrome = pillBtn("浮栏", 0xEEFFFFFF, 0x99161920);
        btnRestoreChrome.setTextSize(11f);
        btnRestoreChrome.setPadding(dp(10), 0, dp(10), 0);
        btnRestoreChrome.setVisibility(View.GONE);
        btnRestoreChrome.setOnClickListener(v -> setChromeVisible(true));
        FrameLayout.LayoutParams restLp = new FrameLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, dp(28));
        restLp.gravity = Gravity.TOP | Gravity.END;
        restLp.topMargin = dp(10);
        restLp.rightMargin = dp(10);
        root.addView(btnRestoreChrome, restLp);

        // 6. 连接状态浮层
        buildStatusOverlay();
        root.addView(statusOverlay, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));

        // 7. 应用/窗口切换抽屉
        buildDrawer();
        root.addView(drawerMask, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));

        // 8. 更多面板
        buildMoreSheet();
        root.addView(moreMask, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
    }

    private void rebuildShortcutBar() {
        boolean isWin = engine != null && "windows".equals(engine.getHostOs());
        String bar = isWin ? "windows" : "macos";
        if (bar.equals(barFor)) return;     // asked for with every word about the line: a key that is made anew under the finger is not pressed
        barFor = bar;
        shortcutRow.removeAllViews();
        modBtns.clear();
        int primaryMod = isWin ? PcRemoteEngine.MOD_CONTROL : PcRemoteEngine.MOD_COMMAND;

        addModKey("Esc", () -> engine.sendKeyTap(PcRemoteEngine.KEY_ESCAPE, null, false));
        addModKey("Tab", () -> engine.sendKeyTap(PcRemoteEngine.KEY_TAB, null, false));
        if (isWin) {
            addStickyKey("Ctrl", PcRemoteEngine.MOD_CONTROL);
            addStickyKey("Alt", PcRemoteEngine.MOD_OPTION);
            addStickyKey("Shift", PcRemoteEngine.MOD_SHIFT);
        } else {
            addStickyKey("⌘", PcRemoteEngine.MOD_COMMAND);
            addStickyKey("⌃", PcRemoteEngine.MOD_CONTROL);
            addStickyKey("⌥", PcRemoteEngine.MOD_OPTION);
            addStickyKey("⇧", PcRemoteEngine.MOD_SHIFT);
        }
        addModKey("复制", () -> engine.sendKeyTap(PcRemoteEngine.KEY_C, primaryMod, false));
        addModKey("粘贴", () -> engine.sendKeyTap(PcRemoteEngine.KEY_V, primaryMod, false));
        addModKey("全选", () -> engine.sendKeyTap(PcRemoteEngine.KEY_A, primaryMod, false));
        addModKey("撤销", () -> engine.sendKeyTap(PcRemoteEngine.KEY_Z, primaryMod, false));
        addModKey("关窗", () -> engine.sendKeyTap(PcRemoteEngine.KEY_W, primaryMod, false));
        addModKey("刷新", () -> engine.sendKeyTap(PcRemoteEngine.KEY_R, primaryMod, false));
        addModKey("新建", () -> engine.sendKeyTap(PcRemoteEngine.KEY_T, primaryMod, false));
        addModKey("↵", () -> engine.sendKeyTap(PcRemoteEngine.KEY_RETURN, null, false));
        addModKey("⌫", () -> engine.sendKeyTap(PcRemoteEngine.KEY_DELETE, null, false));
        addModKey("←", () -> engine.sendKeyTap(PcRemoteEngine.KEY_LEFT, null, false));
        addModKey("↑", () -> engine.sendKeyTap(PcRemoteEngine.KEY_UP, null, false));
        addModKey("↓", () -> engine.sendKeyTap(PcRemoteEngine.KEY_DOWN, null, false));
        addModKey("→", () -> engine.sendKeyTap(PcRemoteEngine.KEY_RIGHT, null, false));
        addModKey("收起", this::hideKeyboard);
        updateModifierChips(engine == null ? 0 : engine.getStickyModifiers());
    }

    private void addModKey(String label, Runnable action) {
        TextView b = pillBtn(label, Color.WHITE, 0xFF2B303C);
        b.setTextSize(12f);
        b.setPadding(dp(11), 0, dp(11), 0);
        b.setOnClickListener(v -> action.run());
        shortcutRow.addView(b, lp(ViewGroup.LayoutParams.WRAP_CONTENT, dp(32), 0, 0, 6, 0));
    }

    private void addStickyKey(String label, final int bit) {
        TextView b = pillBtn(label, Color.WHITE, 0xFF2B303C);
        b.setTextSize(12f);
        b.setTag(bit);
        b.setPadding(dp(11), 0, dp(11), 0);
        b.setOnClickListener(v -> {
            if (engine != null) engine.toggleStickyModifier(bit);
        });
        modBtns.add(b);
        shortcutRow.addView(b, lp(ViewGroup.LayoutParams.WRAP_CONTENT, dp(32), 0, 0, 6, 0));
    }

    private void updateModifierChips(int mods) {
        for (TextView b : modBtns) {
            int bit = (Integer) b.getTag();
            boolean on = (mods & bit) != 0;
            b.setBackground(pillBg(on ? 0xFF2563EB : 0xFF2B303C, on ? 0xFF60A5FA : 0x22FFFFFF, 10));
        }
    }

    private void buildStatusOverlay() {
        statusOverlay = new FrameLayout(this);
        statusOverlay.setBackgroundColor(0xEE0B0D12);
        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setGravity(Gravity.CENTER_HORIZONTAL);
        card.setBackground(pillBg(0xFF171B24, 0x26FFFFFF, 20));
        card.setPadding(dp(24), dp(26), dp(24), dp(22));

        statusSpinner = new ProgressBar(this);
        card.addView(statusSpinner, lp(dp(36), dp(36), 0, 0, 0, 14));
        statusText = tv("正在连接…", 17, Color.WHITE, true);
        statusText.setGravity(Gravity.CENTER);
        card.addView(statusText);
        statusSub = tv("", 13, 0xFFB0B8C7, false);
        statusSub.setGravity(Gravity.CENTER);
        statusSub.setPadding(0, dp(8), 0, 0);
        card.addView(statusSub);

        statusBtns = new LinearLayout(this);
        statusBtns.setOrientation(LinearLayout.HORIZONTAL);
        statusBtns.setGravity(Gravity.CENTER);
        statusBtns.setPadding(0, dp(18), 0, 0);
        TextView back = pillBtn("返回", Color.WHITE, 0xFF2B313E);
        back.setPadding(dp(20), 0, dp(20), 0);
        back.setOnClickListener(v -> finish());
        retryBtn = pillBtn("重试", Color.WHITE, 0xFF2563EB);
        retryBtn.setPadding(dp(20), 0, dp(20), 0);
        retryBtn.setOnClickListener(v -> {
            if (targetHost != null && engine != null) {
                again = 0;
                triedTwice = false;
                engine.askAfresh();
                showStatus(true, "正在重连 " + targetHost.optString("name", "电脑") + "…", "正在尝试可用地址", false);
                pickUp.run();
            }
        });
        statusBtns.addView(back, lp(ViewGroup.LayoutParams.WRAP_CONTENT, dp(40), 0, 0, 10, 0));
        statusBtns.addView(retryBtn, lp(ViewGroup.LayoutParams.WRAP_CONTENT, dp(40), 0, 0, 0, 0));
        card.addView(statusBtns);

        FrameLayout.LayoutParams cLp = new FrameLayout.LayoutParams(dp(310), ViewGroup.LayoutParams.WRAP_CONTENT);
        cLp.gravity = Gravity.CENTER;
        statusOverlay.addView(card, cLp);
    }

    private void showStatus(boolean loading, String title, String sub, boolean showButtons) {
        fullScreenOverlay = true;
        if (velocityTracker != null) {
            velocityTracker.recycle();
            velocityTracker = null;
        }
        statusOverlay.setVisibility(View.VISIBLE);
        statusSpinner.setVisibility(loading ? View.VISIBLE : View.GONE);
        statusText.setText(title == null ? "" : title);
        statusSub.setText(sub == null ? "" : sub);
        statusSub.setVisibility(sub == null || sub.isEmpty() ? View.GONE : View.VISIBLE);
        statusBtns.setVisibility(View.VISIBLE);
        if (retryBtn != null) retryBtn.setVisibility(showButtons ? View.VISIBLE : View.GONE);
    }

    private void hideStatus() {
        fullScreenOverlay = false;
        statusOverlay.setVisibility(View.GONE);
    }

    private void buildDrawer() {
        drawerMask = new FrameLayout(this);
        drawerMask.setBackgroundColor(0x99000000);
        drawerMask.setVisibility(View.GONE);
        drawerMask.setOnClickListener(v -> setDrawerOpen(false));

        LinearLayout sheet = new LinearLayout(this);
        sheet.setOrientation(LinearLayout.VERTICAL);
        sheet.setBackground(pillBg(0xFF141820, 0x2EFFFFFF, 22));
        sheet.setPadding(dp(14), dp(14), dp(14), dp(14));
        sheet.setOnClickListener(v -> { /* consume */ });

        LinearLayout hd = new LinearLayout(this);
        hd.setOrientation(LinearLayout.HORIZONTAL);
        hd.setGravity(Gravity.CENTER_VERTICAL);
        hd.addView(tv("切换软件与窗口", 17, Color.WHITE, true), new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        TextView closeBtn = pillBtn("关闭", 0xFFD4DBE6, 0xFF252A35);
        closeBtn.setTextSize(12f);
        closeBtn.setPadding(dp(12), 0, dp(12), 0);
        closeBtn.setOnClickListener(v -> setDrawerOpen(false));
        hd.addView(closeBtn, lp(ViewGroup.LayoutParams.WRAP_CONTENT, dp(30), 0, 0, 0, 0));
        sheet.addView(hd);

        EditText search = new EditText(this);
        search.setHint("搜索软件或窗口标题…");
        search.setHintTextColor(0xFF7B8494);
        search.setTextColor(Color.WHITE);
        search.setTextSize(14f);
        search.setSingleLine(true);
        search.setBackground(pillBg(0xFF202530, 0x1FFFFFFF, 12));
        search.setPadding(dp(12), dp(8), dp(12), dp(8));
        search.addTextChangedListener(new TextWatcher() {
            @Override public void beforeTextChanged(CharSequence s, int start, int count, int after) { }
            @Override public void onTextChanged(CharSequence s, int start, int before, int count) {
                drawerQuery = s == null ? "" : s.toString().trim().toLowerCase(Locale.ROOT);
                renderDrawerList();
            }
            @Override public void afterTextChanged(Editable s) { }
        });
        drawerSearch = search;
        sheet.addView(search, lp(ViewGroup.LayoutParams.MATCH_PARENT, dp(40), 0, 10, 0, 10));

        // 整屏桌面突出入口
        LinearLayout deskCard = new LinearLayout(this);
        deskCard.setOrientation(LinearLayout.HORIZONTAL);
        deskCard.setGravity(Gravity.CENTER_VERTICAL);
        deskCard.setBackground(pillBg(0xFF1D4ED8, 0x3393C5FD, 14));
        deskCard.setPadding(dp(14), dp(11), dp(14), dp(11));
        deskCard.addView(tv("🖥  整屏桌面", 14.5f, Color.WHITE, true), new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        deskCard.addView(tv("切换完整屏幕 →", 12f, 0xFFE0ECFF, false));
        deskCard.setOnClickListener(v -> {
            setDrawerOpen(false);
            if (engine != null) engine.openFullDesktop();
        });
        sheet.addView(deskCard, lp(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT, 0, 0, 0, 10));

        // 双标签：正在运行 / 全部应用
        LinearLayout tabs = new LinearLayout(this);
        tabs.setOrientation(LinearLayout.HORIZONTAL);
        tabRunning = pillBtn("正在运行", Color.WHITE, 0xFF2563EB);
        tabAll = pillBtn("全部应用", 0xFFB0B8C7, 0xFF202530);
        tabRunning.setOnClickListener(v -> { drawerAllTab = false; updateDrawerTabs(); renderDrawerList(); });
        tabAll.setOnClickListener(v -> { drawerAllTab = true; updateDrawerTabs(); renderDrawerList(); });
        LinearLayout.LayoutParams t1 = new LinearLayout.LayoutParams(0, dp(34), 1f);
        t1.rightMargin = dp(6);
        tabs.addView(tabRunning, t1);
        tabs.addView(tabAll, new LinearLayout.LayoutParams(0, dp(34), 1f));
        sheet.addView(tabs, lp(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT, 0, 0, 0, 10));

        ScrollView sv = new ScrollView(this);
        drawerList = new LinearLayout(this);
        drawerList.setOrientation(LinearLayout.VERTICAL);
        sv.addView(drawerList);
        sheet.addView(sv, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));

        FrameLayout.LayoutParams sLp = new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, (int) (getResources().getDisplayMetrics().heightPixels * 0.72f));
        sLp.gravity = Gravity.BOTTOM;
        sLp.leftMargin = dp(8);
        sLp.rightMargin = dp(8);
        sLp.bottomMargin = dp(8);
        drawerMask.addView(sheet, sLp);
        // With the keyboard up, or sideways, there is less room: a sheet that keeps its height loses its top, and the search box with it.
        drawerMask.addOnLayoutChangeListener((v, l, t, r, b, ol, ot, or, ob) -> {
            int want = Math.min((int) (getResources().getDisplayMetrics().heightPixels * 0.72f), b - t - dp(16));
            if (want <= 0 || want == sLp.height) return;
            sLp.height = want;
            sheet.post(() -> sheet.setLayoutParams(sLp));
        });
    }

    private void updateDrawerTabs() {
        tabRunning.setBackground(pillBg(drawerAllTab ? 0xFF202530 : 0xFF2563EB, 0x22FFFFFF, 10));
        tabRunning.setTextColor(drawerAllTab ? 0xFFB0B8C7 : Color.WHITE);
        tabAll.setBackground(pillBg(drawerAllTab ? 0xFF2563EB : 0xFF202530, 0x22FFFFFF, 10));
        tabAll.setTextColor(drawerAllTab ? Color.WHITE : 0xFFB0B8C7);
    }

    private void setDrawerOpen(boolean open) {
        drawerOpen = open;
        drawerMask.setVisibility(open ? View.VISIBLE : View.GONE);
        if (open) {
            if (engine != null) engine.requestAppList();
            updateDrawerTabs();
            renderDrawerList();
        } else if (drawerSearch != null) {
            if (!imeBarVisible) {     // gone from sight it has already handed its focus on, and the keyboard would stay up for nobody
                InputMethodManager imm = (InputMethodManager) getSystemService(Context.INPUT_METHOD_SERVICE);
                if (imm != null) imm.hideSoftInputFromWindow(root.getWindowToken(), 0);
                imeInput.clearFocus();
            }
            if (!drawerQuery.isEmpty()) drawerSearch.setText("");
        }
    }

    private void renderDrawerList() {
        if (drawerList == null || engine == null) return;
        drawerList.removeAllViews();
        List<PcRemoteEngine.RemoteApp> apps = engine.getRemoteApps();
        int shown = 0;
        for (PcRemoteEngine.RemoteApp a : apps) {
            if (PcRemoteEngine.FULL_DESKTOP_BUNDLE_ID.equals(a.bundleId)) continue;
            boolean isRunning = !a.installedOnly && (a.windowCount > 0 || a.pid > 0);
            if (!drawerAllTab && !isRunning && drawerQuery.isEmpty()) continue;     // who types a name means that app, open or not
            if (!drawerQuery.isEmpty()) {
                String hay = (a.name + " " + a.englishName + " " + a.bundleId).toLowerCase(Locale.ROOT);
                boolean winHit = false;
                for (PcRemoteEngine.AppWindowBrief w : a.windows) {
                    if (w.title.toLowerCase(Locale.ROOT).contains(drawerQuery)) { winHit = true; break; }
                }
                if (!hay.contains(drawerQuery) && !winHit) continue;
            }
            shown++;
            LinearLayout row = new LinearLayout(this);
            row.setOrientation(LinearLayout.VERTICAL);
            row.setBackground(pillBg(0xFF1E232E, 0x1AFFFFFF, 14));
            row.setPadding(dp(12), dp(10), dp(12), dp(10));

            LinearLayout top = new LinearLayout(this);
            top.setOrientation(LinearLayout.HORIZONTAL);
            top.setGravity(Gravity.CENTER_VERTICAL);
            Bitmap bmp = engine.getAppIcon(a.bundleId);
            if (bmp != null) {
                ImageView iv = new ImageView(this);
                iv.setImageBitmap(bmp);
                top.addView(iv, lp(dp(30), dp(30), 0, 0, 10, 0));
            } else {
                TextView ic = pillBtn(a.name.isEmpty() ? "A" : a.name.substring(0, 1).toUpperCase(Locale.US), Color.WHITE, 0xFF334155);
                top.addView(ic, lp(dp(30), dp(30), 0, 0, 10, 0));
            }
            LinearLayout info = new LinearLayout(this);
            info.setOrientation(LinearLayout.VERTICAL);
            info.addView(tv(a.name, 14.5f, Color.WHITE, true));
            String sub = isRunning ? (a.windows.isEmpty() ? "运行中（无窗口）" : a.windows.size() + " 个窗口") : "没开着，点一下打开";
            info.addView(tv(sub, 11.5f, 0xFF9AA4B5, false));
            top.addView(info, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));

            if (isRunning && !a.cannotQuit && a.pid > 0) {
                TextView quit = pillBtn("结束", 0xFFFF8A9B, 0x33DC2626);
                quit.setTextSize(11.5f);
                quit.setPadding(dp(9), 0, dp(9), 0);
                quit.setOnClickListener(v -> {
                    engine.sendAppAction(PcRemoteEngine.ACTION_QUIT_APP, a.bundleId, a.pid, 0);
                    toast("已请求退出 " + a.name);
                });
                top.addView(quit, lp(ViewGroup.LayoutParams.WRAP_CONTENT, dp(28), 6, 0, 0, 0));
            }
            row.addView(top);
            row.setOnClickListener(v -> {
                int winId = a.windows.isEmpty() ? 0 : a.windows.get(0).windowId;
                setDrawerOpen(false);
                engine.openRemoteApp(a.bundleId, a.name, winId, a.iconPngB64);
            });

            if (!drawerAllTab && a.windows.size() > 0) {
                for (PcRemoteEngine.AppWindowBrief w : a.windows) {
                    LinearLayout wr = new LinearLayout(this);
                    wr.setOrientation(LinearLayout.HORIZONTAL);
                    wr.setGravity(Gravity.CENTER_VERTICAL);
                    wr.setBackground(pillBg(w.windowId == engine.getSelectedWindowId() ? 0x332563EB : 0xFF171B24, 0x1AFFFFFF, 10));
                    wr.setPadding(dp(10), dp(7), dp(8), dp(7));
                    TextView wt = tv(w.title.isEmpty() ? ("窗口 #" + w.windowId) : w.title, 12.5f, Color.WHITE, false);
                    wt.setSingleLine(true);
                    wt.setEllipsize(TextUtils.TruncateAt.END);
                    wr.addView(wt, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
                    TextView xBtn = pillBtn("✕", 0xFFB0B8C7, 0xFF282E3A);
                    xBtn.setTextSize(11f);
                    xBtn.setOnClickListener(v -> {
                        engine.sendAppAction(PcRemoteEngine.ACTION_CLOSE_WINDOW, a.bundleId, a.pid, w.windowId);
                        toast("已请求关闭窗口");
                    });
                    wr.addView(xBtn, lp(dp(26), dp(26), 6, 0, 0, 0));
                    wr.setOnClickListener(v -> {
                        setDrawerOpen(false);
                        engine.openRemoteApp(a.bundleId, a.name, w.windowId, a.iconPngB64);
                    });
                    row.addView(wr, lp(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT, 0, 7, 0, 0));
                }
            }
            drawerList.addView(row, lp(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT, 0, 0, 0, 8));
        }
        if (shown == 0) {
            TextView empty = tv(drawerQuery.isEmpty() ? "正在同步电脑软件列表…" : "没有匹配的软件或窗口", 13.5f, 0xFF8C96A8, false);
            empty.setGravity(Gravity.CENTER);
            empty.setPadding(0, dp(36), 0, dp(36));
            drawerList.addView(empty);
        }
    }

    private void buildMoreSheet() {
        moreMask = new FrameLayout(this);
        moreMask.setBackgroundColor(0x99000000);
        moreMask.setVisibility(View.GONE);
        moreMask.setOnClickListener(v -> setMoreOpen(false));

        LinearLayout sheet = new LinearLayout(this);
        sheet.setOrientation(LinearLayout.VERTICAL);
        sheet.setBackground(pillBg(0xFF141820, 0x2EFFFFFF, 22));
        sheet.setPadding(dp(16), dp(14), dp(16), dp(16));
        sheet.setOnClickListener(v -> { /* consume */ });
        sheet.addView(tv("远控设置与操作", 16.5f, Color.WHITE, true), lp(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT, 0, 0, 0, 12));

        moreList = new LinearLayout(this);
        moreList.setOrientation(LinearLayout.VERTICAL);
        ScrollView all = new ScrollView(this);      // sideways only half of it fits, and the way back to upright was in the other half
        all.addView(moreList);
        sheet.addView(all, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        FrameLayout.LayoutParams sLp = new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        sLp.gravity = Gravity.BOTTOM;
        sLp.leftMargin = dp(8);
        sLp.rightMargin = dp(8);
        sLp.bottomMargin = dp(8);
        moreMask.addView(sheet, sLp);
    }

    private void setMoreOpen(boolean open) {
        moreOpen = open;
        moreMask.setVisibility(open ? View.VISIBLE : View.GONE);
        if (open) renderMoreSheet();
    }

    private void renderMoreSheet() {
        moreList.removeAllViews();
        if (engine == null) return;
        boolean isLand = getResources().getConfiguration().orientation == Configuration.ORIENTATION_LANDSCAPE;
        addMoreAction(isLand ? "切换为竖屏" : "切换为横屏", () -> {
            int want = isLand
                    ? ActivityInfo.SCREEN_ORIENTATION_PORTRAIT
                    : ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE;
            if (orientationGuard != null) orientationGuard.setManual(want);
            else setRequestedOrientation(want);
            setMoreOpen(false);
        });
        moreList.addView(tv("画质预设", 12, 0xFF9AA4B5, true), lp(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT, 0, 0, 0, 6));
        LinearLayout qRow = new LinearLayout(this);
        qRow.setOrientation(LinearLayout.HORIZONTAL);
        String[][] qs = {{"auto", "自动"}, {"high", "超清"}, {"balanced", "均衡"}, {"smooth", "流畅"}, {"locked", "锁定"}};
        String curQ = engine.getQualityPreset();
        for (int i = 0; i < qs.length; i++) {
            final String qk = qs[i][0];
            boolean on = qk.equals(curQ);
            TextView b = pillBtn(qs[i][1], Color.WHITE, on ? 0xFF2563EB : 0xFF232936);
            b.setTextSize(12f);
            b.setOnClickListener(v -> { engine.setQualityPreset(qk); renderMoreSheet(); });
            LinearLayout.LayoutParams qlp = new LinearLayout.LayoutParams(0, dp(34), 1f);
            if (i < qs.length - 1) qlp.rightMargin = dp(5);
            qRow.addView(b, qlp);
        }
        moreList.addView(qRow, lp(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT, 0, 0, 0, 12));

        addMoreAction("声音同步：" + (engine.isAudioEnabled() ? "已开启" : "已静音"), () -> {
            engine.setAudioEnabled(!engine.isAudioEnabled());
            renderMoreSheet();
        });
        addMoreAction("剪贴板自动同步：" + (engine.isClipboardSync() ? "已开启" : "已关闭"), () -> {
            engine.setClipboardSync(!engine.isClipboardSync());
            renderMoreSheet();
        });
        addMoreAction("立即将手机剪贴板发到电脑", () -> {
            engine.pushLocalClipboardToHost();
            setMoreOpen(false);
        });
        addMoreAction("还原电脑端全部窗口尺寸", () -> {
            engine.forceRestoreAllHostWindows();
            setMoreOpen(false);
        });
        addMoreAction(chromeVisible ? "隐藏工具栏（三指横滑恢复）" : "显示工具栏", () -> {
            setChromeVisible(!chromeVisible);
            setMoreOpen(false);
        });
        addMoreAction("断开并退出", () -> {
            setMoreOpen(false);
            finish();
        }, 0x33DC2626, 0xFFFF9AA8);
    }

    private void addMoreAction(String label, Runnable action) {
        addMoreAction(label, action, 0xFF202530, Color.WHITE);
    }

    private void addMoreAction(String label, Runnable action, int bg, int fg) {
        TextView b = pillBtn(label, fg, bg);
        b.setGravity(Gravity.CENTER_VERTICAL | Gravity.START);
        b.setPadding(dp(14), 0, dp(14), 0);
        b.setTextSize(13.5f);
        b.setOnClickListener(v -> action.run());
        moreList.addView(b, lp(ViewGroup.LayoutParams.MATCH_PARENT, dp(42), 0, 0, 0, 7));
    }

    private void setChromeVisible(boolean show) {
        chromeVisible = show;
        topBar.setVisibility(show ? View.VISIBLE : View.GONE);
        dockOuter.setVisibility(show ? View.VISIBLE : View.GONE);
        btnRestoreChrome.setVisibility(show ? View.GONE : View.VISIBLE);
        if (canvasHost != null) {
            canvasHost.post(() -> {
                layoutSurfaceAndOverlay();
                pushCanvasSize();
            });
        }
    }

    // ---------------- 触控与映射 ----------------

    private String modeLabel() {
        if (MODE_TRACKPAD.equals(touchMode)) return "触控板";
        if (MODE_DIRECT.equals(touchMode)) return "按住拖";
        return "触屏";
    }

    private String modeHint() {
        if (MODE_TRACKPAD.equals(touchMode)) return "触控板：滑动是挪指针，轻点是左键，两指滑是滚动";
        if (MODE_DIRECT.equals(touchMode)) return "按住拖：手指按下就是按住鼠标，适合拖文件、选文字";
        return "触屏：点哪就点哪，滑动是滚动，长按是右键";
    }

    private void cycleTouchMode() {
        if (MODE_SNUG.equals(touchMode)) touchMode = MODE_TRACKPAD;
        else if (MODE_TRACKPAD.equals(touchMode)) touchMode = MODE_DIRECT;
        else touchMode = MODE_SNUG;
        btnMode.setText(modeLabel());
        JSONObject p = new JSONObject();
        try { p.put("touch_mode", touchMode); } catch (Throwable ignored) { }
        PcHosts.updatePrefs(this, p);
        overlayView.invalidate();
        toast(modeHint());
    }

    private void sendRightClickAtCursor() {
        if (engine == null) return;
        engine.sendMouseNormalized(cursorNx, cursorNy, PcRemoteEngine.MOUSE_DOWN, PcRemoteEngine.BUTTON_RIGHT, 1);
        engine.sendMouseNormalized(cursorNx, cursorNy, PcRemoteEngine.MOUSE_UP, PcRemoteEngine.BUTTON_RIGHT, 1);
        triggerRipple(cursorNx, cursorNy);
    }

    private void pushCanvasSize() {
        if (engine == null || canvasHost == null) return;
        int w = canvasHost.getWidth();
        int h = canvasHost.getHeight();
        if (w <= 0 || h <= 0) return;
        DisplayMetrics dm = getResources().getDisplayMetrics();
        boolean tablet = getResources().getConfiguration().smallestScreenWidthDp >= 600;
        engine.updateCanvasSize(w / dm.density, h / dm.density, dm.density, tablet);
    }

    private void layoutSurfaceAndOverlay() {
        int cw = canvasHost.getWidth();
        int ch = canvasHost.getHeight();
        if (cw <= 0 || ch <= 0) return;
        float vw = Math.max(1f, videoW);
        float vh = Math.max(1f, videoH);
        float scale = Math.min(cw / vw, ch / vh);
        float baseW = vw * scale;
        float baseH = vh * scale;
        float drawW = baseW * zoomScale;
        float drawH = baseH * zoomScale;
        float left = (cw - drawW) / 2f + panX;
        float top = (ch - drawH) / 2f + panY;
        fitRect.set(left, top, left + drawW, top + drawH);

        FrameLayout.LayoutParams lp = (FrameLayout.LayoutParams) surfaceView.getLayoutParams();
        lp.width = Math.max(1, Math.round(drawW));
        lp.height = Math.max(1, Math.round(drawH));
        lp.leftMargin = Math.round(left);
        lp.topMargin = Math.round(top);
        surfaceView.setLayoutParams(lp);
        overlayView.invalidate();
    }

    private void clampPan() {
        int cw = canvasHost.getWidth();
        int ch = canvasHost.getHeight();
        if (cw <= 0 || ch <= 0 || zoomScale <= 1f) {
            panX = 0f;
            panY = 0f;
            return;
        }
        float scale = Math.min(cw / Math.max(1f, videoW), ch / Math.max(1f, videoH));
        float drawW = videoW * scale * zoomScale;
        float drawH = videoH * scale * zoomScale;
        float maxX = Math.max(0f, (drawW - cw) / 2f);
        float maxY = Math.max(0f, (drawH - ch) / 2f);
        panX = Math.max(-maxX, Math.min(maxX, panX));
        panY = Math.max(-maxY, Math.min(maxY, panY));
    }

    private float[] toNorm(float sx, float sy) {
        if (fitRect.width() <= 1f || fitRect.height() <= 1f) return new float[]{0.5f, 0.5f};
        float nx = (sx - fitRect.left) / fitRect.width();
        float ny = (sy - fitRect.top) / fitRect.height();
        return new float[]{Math.max(0f, Math.min(1f, nx)), Math.max(0f, Math.min(1f, ny))};
    }

    private void triggerRipple(float nx, float ny) {
        rippleX = fitRect.left + nx * fitRect.width();
        rippleY = fitRect.top + ny * fitRect.height();
        rippleTimeMs = System.currentTimeMillis();
        overlayView.postInvalidateOnAnimation();
    }

    private void cancelLongPress() {
        if (longPressTask != null) {
            main.removeCallbacks(longPressTask);
            longPressTask = null;
        }
    }

    private void cancelMomentum() {
        if (scrollMomentumTask != null) {
            main.removeCallbacks(scrollMomentumTask);
            scrollMomentumTask = null;
        }
        flingScroller.forceFinished(true);
    }

    private boolean handleCanvasTouch(MotionEvent ev) {
        if (engine == null || fullScreenOverlay || drawerOpen || moreOpen) return false;
        scaleDetector.onTouchEvent(ev);
        if (scaleDetector.isInProgress()) {
            isPinching = true;
            cancelLongPress();
            return true;
        }

        if (velocityTracker == null) velocityTracker = VelocityTracker.obtain();
        velocityTracker.addMovement(ev);

        int action = ev.getActionMasked();
        int count = ev.getPointerCount();
        if (count > maxPointerCount) maxPointerCount = count;

        switch (action) {
            case MotionEvent.ACTION_DOWN: {
                cancelMomentum();
                downX = lastX = tpLastX = ev.getX();
                downY = lastY = tpLastY = ev.getY();
                downTimeMs = System.currentTimeMillis();
                maxPointerCount = 1;
                hadMultiTouch = false;
                isPinching = false;
                isDragging = false;
                isScrolling = false;
                isLongPressing = false;
                isThreeFingerGesture = false;

                if (MODE_DIRECT.equals(touchMode)) {
                    float[] n = toNorm(downX, downY);
                    cursorNx = n[0];
                    cursorNy = n[1];
                    engine.sendMouseNormalized(n[0], n[1], PcRemoteEngine.MOUSE_DOWN, PcRemoteEngine.BUTTON_LEFT, 1);
                    triggerRipple(n[0], n[1]);
                } else {
                    cancelLongPress();
                    longPressTask = () -> {
                        if (!hadMultiTouch && !isScrolling && !isDragging) {
                            isLongPressing = true;
                            if (MODE_SNUG.equals(touchMode)) {
                                float[] n = toNorm(downX, downY);
                                cursorNx = n[0];
                                cursorNy = n[1];
                            }
                            engine.sendMouseNormalized(cursorNx, cursorNy, PcRemoteEngine.MOUSE_DOWN, PcRemoteEngine.BUTTON_LEFT, 1);
                            triggerRipple(cursorNx, cursorNy);
                        }
                    };
                    main.postDelayed(longPressTask, 430L);
                }
                return true;
            }
            case MotionEvent.ACTION_POINTER_DOWN: {
                hadMultiTouch = true;
                cancelLongPress();
                if (count >= 3) isThreeFingerGesture = true;
                if (count >= 2) {
                    lastX = (ev.getX(0) + ev.getX(1)) / 2f;
                    lastY = (ev.getY(0) + ev.getY(1)) / 2f;
                }
                return true;
            }
            case MotionEvent.ACTION_MOVE: {
                if (isPinching) return true;
                if (count == 2 && !isThreeFingerGesture) {
                    float mx = (ev.getX(0) + ev.getX(1)) / 2f;
                    float my = (ev.getY(0) + ev.getY(1)) / 2f;
                    float dx = mx - lastX;
                    float dy = my - lastY;
                    lastX = mx;
                    lastY = my;
                    if (MODE_TRACKPAD.equals(touchMode)) {
                        engine.sendScrollNormalized(cursorNx, cursorNy, dx, dy, 2, 0, true);
                    } else if (zoomScale > 1.01f) {
                        panX += dx;
                        panY += dy;
                        clampPan();
                        layoutSurfaceAndOverlay();
                    }
                    return true;
                }
                if (count != 1 || hadMultiTouch) return true;

                float x = ev.getX();
                float y = ev.getY();
                float dx = x - lastX;
                float dy = y - lastY;
                float totalDist = (float) Math.hypot(x - downX, y - downY);
                lastX = x;
                lastY = y;

                if (MODE_DIRECT.equals(touchMode)) {
                    float[] n = toNorm(x, y);
                    cursorNx = n[0];
                    cursorNy = n[1];
                    engine.sendMouseNormalized(n[0], n[1], PcRemoteEngine.MOUSE_DRAG, PcRemoteEngine.BUTTON_LEFT, 1);
                    return true;
                }

                if (isLongPressing) {
                    // A finger that rests is never quite still. Taken for a drag at the first tremble, holding down did not bring up the menu.
                    if (!isDragging && totalDist <= touchSlop) return true;
                    if (MODE_SNUG.equals(touchMode)) {
                        float[] n = toNorm(x, y);
                        cursorNx = n[0];
                        cursorNy = n[1];
                    } else {
                        moveTrackpadCursor(x - tpLastX, y - tpLastY);
                        tpLastX = x;
                        tpLastY = y;
                    }
                    isDragging = true;
                    engine.sendMouseNormalized(cursorNx, cursorNy, PcRemoteEngine.MOUSE_DRAG, PcRemoteEngine.BUTTON_LEFT, 1);
                    overlayView.invalidate();
                    return true;
                }

                if (totalDist > touchSlop) {
                    cancelLongPress();
                    if (MODE_TRACKPAD.equals(touchMode)) {
                        moveTrackpadCursor(x - tpLastX, y - tpLastY);
                        tpLastX = x;
                        tpLastY = y;
                        isScrolling = true;
                        engine.sendMouseNormalized(cursorNx, cursorNy, PcRemoteEngine.MOUSE_MOVE, PcRemoteEngine.BUTTON_LEFT, 0);
                        overlayView.invalidate();
                    } else {
                        // Snug 模式：缩放时单指拖动优先平移画面，否则单指平滑滚动电脑窗口
                        if (zoomScale > 1.05f) {
                            panX += dx;
                            panY += dy;
                            clampPan();
                            layoutSurfaceAndOverlay();
                        } else {
                            int phase = isScrolling ? 2 : 1;
                            isScrolling = true;
                            float[] n = toNorm(downX, downY);
                            engine.sendScrollNormalized(n[0], n[1], dx / density, dy / density, phase, 0, true);
                        }
                    }
                }
                return true;
            }
            case MotionEvent.ACTION_UP:
            case MotionEvent.ACTION_CANCEL: {
                cancelLongPress();
                long dur = System.currentTimeMillis() - downTimeMs;
                if (MODE_DIRECT.equals(touchMode)) {
                    float[] n = toNorm(ev.getX(), ev.getY());
                    engine.sendMouseNormalized(n[0], n[1], PcRemoteEngine.MOUSE_UP, PcRemoteEngine.BUTTON_LEFT, 1);
                } else if (isLongPressing) {
                    engine.sendMouseNormalized(cursorNx, cursorNy, PcRemoteEngine.MOUSE_UP, PcRemoteEngine.BUTTON_LEFT, 1);
                    if (!isDragging) {
                        // 长按松手未移动 → 触发右键菜单
                        sendRightClickAtCursor();
                    }
                } else if (isThreeFingerGesture && dur < 450L) {
                    float dx = ev.getX() - downX;
                    if (Math.abs(dx) > dp(48)) setChromeVisible(!chromeVisible);
                    else toggleKeyboard();
                } else if (maxPointerCount == 2 && !isPinching && dur < 320L) {
                    sendRightClickAtCursor();
                } else if (!hadMultiTouch && !isScrolling && !isPinching && dur < 260L) {
                    float[] n = MODE_SNUG.equals(touchMode) ? toNorm(downX, downY) : new float[]{cursorNx, cursorNy};
                    cursorNx = n[0];
                    cursorNy = n[1];
                    boolean isDouble = (System.currentTimeMillis() - lastTapTimeMs < 300L)
                            && Math.hypot(downX - lastTapX, downY - lastTapY) < dp(36);
                    int clicks = isDouble ? 2 : 1;
                    lastTapTimeMs = System.currentTimeMillis();
                    lastTapX = downX;
                    lastTapY = downY;
                    engine.sendMouseNormalized(n[0], n[1], PcRemoteEngine.MOUSE_DOWN, PcRemoteEngine.BUTTON_LEFT, clicks);
                    engine.sendMouseNormalized(n[0], n[1], PcRemoteEngine.MOUSE_UP, PcRemoteEngine.BUTTON_LEFT, clicks);
                    triggerRipple(n[0], n[1]);
                } else if (isScrolling && MODE_SNUG.equals(touchMode) && zoomScale <= 1.05f && velocityTracker != null) {
                    velocityTracker.computeCurrentVelocity(1000, 4800f);
                    float vx = velocityTracker.getXVelocity();
                    float vy = velocityTracker.getYVelocity();
                    float[] n = toNorm(downX, downY);
                    if (Math.hypot(vx, vy) > 450f) {
                        startScrollFling(n[0], n[1], vx, vy);
                    } else {
                        engine.sendScrollNormalized(n[0], n[1], 0f, 0f, 4, 0, true);
                    }
                }
                if (velocityTracker != null) {
                    velocityTracker.recycle();
                    velocityTracker = null;
                }
                isPinching = false;
                return true;
            }
            default:
                return true;
        }
    }

    private void moveTrackpadCursor(float dx, float dy) {
        float w = Math.max(1f, fitRect.width());
        float h = Math.max(1f, fitRect.height());
        float gain = 1.45f;
        cursorNx = Math.max(0f, Math.min(1f, cursorNx + (dx * gain) / w));
        cursorNy = Math.max(0f, Math.min(1f, cursorNy + (dy * gain) / h));
        if (zoomScale > 1.05f) {
            float sx = fitRect.left + cursorNx * fitRect.width();
            float sy = fitRect.top + cursorNy * fitRect.height();
            float margin = dp(48);
            if (sx < margin) panX += (margin - sx);
            if (sx > canvasHost.getWidth() - margin) panX -= (sx - (canvasHost.getWidth() - margin));
            if (sy < margin) panY += (margin - sy);
            if (sy > canvasHost.getHeight() - margin) panY -= (sy - (canvasHost.getHeight() - margin));
            clampPan();
            layoutSurfaceAndOverlay();
        }
    }

    private void startScrollFling(final float nx, final float ny, float vx, float vy) {
        flingScroller.fling(0, 0, Math.round(vx), Math.round(vy), -10000, 10000, -10000, 10000);
        final int[] last = {0, 0};
        scrollMomentumTask = new Runnable() {
            @Override public void run() {
                if (engine == null || !flingScroller.computeScrollOffset()) {
                    if (engine != null) engine.sendScrollNormalized(nx, ny, 0f, 0f, 0, 4, true);
                    return;
                }
                int cx = flingScroller.getCurrX();
                int cy = flingScroller.getCurrY();
                float ddx = (cx - last[0]) / density;
                float ddy = (cy - last[1]) / density;
                last[0] = cx;
                last[1] = cy;
                engine.sendScrollNormalized(nx, ny, ddx, ddy, 0, 2, true);
                main.postDelayed(this, 16L);
            }
        };
        main.post(scrollMomentumTask);
    }

    // ---------------- 系统输入法桥 ----------------

    private void toggleKeyboard() {
        if (imeBarVisible) hideKeyboard();
        else showKeyboard();
    }

    private void showKeyboard() {
        imeBarVisible = true;
        shortcutScroll.setVisibility(View.VISIBLE);
        imeInput.resetToSentinel();
        imeInput.requestFocus();
        InputMethodManager imm = (InputMethodManager) getSystemService(Context.INPUT_METHOD_SERVICE);
        if (imm != null) imm.showSoftInput(imeInput, InputMethodManager.SHOW_IMPLICIT);
    }

    private void hideKeyboard() {
        imeBarVisible = false;
        shortcutScroll.setVisibility(View.GONE);
        if (composingPill != null) {
            composingPill.setText("");
            composingPill.setVisibility(View.GONE);
        }
        InputMethodManager imm = (InputMethodManager) getSystemService(Context.INPUT_METHOD_SERVICE);
        if (imm != null) imm.hideSoftInputFromWindow(imeInput.getWindowToken(), 0);
        imeInput.clearFocus();
    }

    private void updateComposingPreview(String preview) {
        if (composingPill == null) return;
        if (imeBarVisible && preview != null && !preview.isEmpty()) {
            composingPill.setText(preview);
            composingPill.setVisibility(View.VISIBLE);
        } else {
            composingPill.setText("");
            composingPill.setVisibility(View.GONE);
        }
    }

    private static final String IME_SENTINEL = "\u200B\u200B\u200B\u200B\u200B\u200B\u200B\u200B";

    private final class RemoteImeEditText extends EditText {
        private boolean internalMutation;

        RemoteImeEditText(Context c) {
            super(c);
            setAlpha(0f);
            setBackground(null);
            setCursorVisible(false);
            setPadding(0, 0, 0, 0);
            setTextSize(1f);
            setTextColor(Color.TRANSPARENT);
            setFocusable(true);
            setFocusableInTouchMode(true);
            setSingleLine(false);
            setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_MULTI_LINE);
            setImeOptions(EditorInfo.IME_FLAG_NO_FULLSCREEN | EditorInfo.IME_FLAG_NO_EXTRACT_UI | EditorInfo.IME_ACTION_NONE);
            resetToSentinel();
            addTextChangedListener(new TextWatcher() {
                @Override public void beforeTextChanged(CharSequence s, int start, int count, int after) { }
                @Override public void onTextChanged(CharSequence s, int start, int before, int count) { }
                @Override public void afterTextChanged(Editable s) {
                    if (internalMutation || s == null) return;
                    int cs = BaseInputConnection.getComposingSpanStart(s);
                    int ce = BaseInputConnection.getComposingSpanEnd(s);
                    if (cs >= 0 && ce > cs && ce <= s.length()) {
                        String preview = s.subSequence(cs, ce).toString().replace("\u200B", "");
                        updateComposingPreview(preview);
                        return;
                    }
                    updateComposingPreview("");
                    String raw = s.toString();
                    int sentinelCount = 0;
                    StringBuilder committed = new StringBuilder();
                    for (int i = 0; i < raw.length(); i++) {
                        char ch = raw.charAt(i);
                        if (ch == '\u200B') sentinelCount++;
                        else committed.append(ch);
                    }
                    if (committed.length() > 0) {
                        resetToSentinel();
                        if (engine != null) engine.handleDirectImeInput(committed.toString());
                    } else if (sentinelCount < IME_SENTINEL.length()) {
                        int deletes = Math.max(1, Math.min(8, IME_SENTINEL.length() - sentinelCount));
                        resetToSentinel();
                        if (engine != null) {
                            for (int i = 0; i < deletes; i++) {
                                engine.sendKeyTap(PcRemoteEngine.KEY_DELETE, null, i > 0 || deletes > 1);
                            }
                        }
                    } else if (!IME_SENTINEL.equals(raw)) {
                        resetToSentinel();
                    }
                }
            });
        }

        private boolean isComposingNow() {
            Editable s = getText();
            if (s == null) return false;
            int cs = BaseInputConnection.getComposingSpanStart(s);
            int ce = BaseInputConnection.getComposingSpanEnd(s);
            return cs >= 0 && ce > cs;
        }

        void resetToSentinel() {
            internalMutation = true;
            try {
                setText(IME_SENTINEL);
                setSelection(IME_SENTINEL.length());
            } finally {
                internalMutation = false;
            }
        }

        @Override protected void onSelectionChanged(int selStart, int selEnd) {
            super.onSelectionChanged(selStart, selEnd);
            if (internalMutation) return;
            Editable s = getText();
            if (s == null) return;
            if (!isComposingNow() && (selStart != s.length() || selEnd != s.length())) {
                internalMutation = true;
                try {
                    setSelection(s.length());
                } finally {
                    internalMutation = false;
                }
            }
        }

        @Override public InputConnection onCreateInputConnection(EditorInfo outAttrs) {
            InputConnection base = super.onCreateInputConnection(outAttrs);
            outAttrs.imeOptions |= EditorInfo.IME_FLAG_NO_EXTRACT_UI | EditorInfo.IME_ACTION_NONE;
            if (base == null) base = new BaseInputConnection(this, false);
            return new InputConnectionWrapper(base, true) {
                @Override public boolean sendKeyEvent(KeyEvent event) {
                    if (event != null && !isComposingNow() && event.getAction() == KeyEvent.ACTION_DOWN && engine != null) {
                        int code = event.getKeyCode();
                        boolean rep = event.getRepeatCount() > 0;
                        if (code == KeyEvent.KEYCODE_DEL) {
                            resetToSentinel();
                            engine.sendKeyTap(PcRemoteEngine.KEY_DELETE, null, rep);
                            return true;
                        } else if (code == KeyEvent.KEYCODE_ENTER) {
                            resetToSentinel();
                            engine.sendKeyTap(PcRemoteEngine.KEY_RETURN, null, rep);
                            return true;
                        }
                    }
                    return super.sendKeyEvent(event);
                }
            };
        }

        @Override public boolean onKeyPreIme(int keyCode, KeyEvent event) {
            if (keyCode == KeyEvent.KEYCODE_BACK && event.getAction() == KeyEvent.ACTION_UP && imeBarVisible) {     // a keyboard of its own has the focus without it
                hideKeyboard();
                return true;
            }
            return super.onKeyPreIme(keyCode, event);
        }
    }

    // ---------------- Overlay 绘制（触控板光标 + 点击波纹） ----------------

    private final class OverlayView extends View {
        private final Paint p = new Paint(Paint.ANTI_ALIAS_FLAG);

        OverlayView(Context c) {
            super(c);
        }

        @Override protected void onDraw(Canvas cv) {
            if (MODE_TRACKPAD.equals(touchMode) && !fullScreenOverlay) {
                float cx = fitRect.left + cursorNx * fitRect.width();
                float cy = fitRect.top + cursorNy * fitRect.height();
                p.setStyle(Paint.Style.FILL);
                p.setColor(0xFFFFFFFF);
                cv.drawCircle(cx, cy, dp(5.5f), p);
                p.setStyle(Paint.Style.STROKE);
                p.setStrokeWidth(dp(1.8f));
                p.setColor(0xDD1D4ED8);
                cv.drawCircle(cx, cy, dp(6.5f), p);
            }
            long age = System.currentTimeMillis() - rippleTimeMs;
            if (rippleX >= 0 && age >= 0 && age < 260L) {
                float frac = age / 260f;
                p.setStyle(Paint.Style.STROKE);
                p.setStrokeWidth(dp(2f));
                p.setColor(Color.argb(Math.round((1f - frac) * 200), 96, 165, 250));
                cv.drawCircle(rippleX, rippleY, dp(6f + frac * 18f), p);
                postInvalidateOnAnimation();
            }
        }
    }

    // ---------------- 断了自己接回来 ----------------

    /** Away from home the line goes through a relay, which falls silent for some seconds now and then, and the picture
     *  is gone with it. Nobody should have to press a button for that. Waits between the tries, in seconds. */
    private static final int[] AGAIN_S = {0, 1, 2, 3, 5, 8};
    private int again;                 // tries in a row since the last picture
    private long pictureAt;            // when the picture came; 0 once the line is gone
    private boolean triedTwice;        // a first try that fails may only have met such a silence
    private boolean stopped;
    private boolean lostUnseen;
    private String lastWhy = "";       // what the last try that failed said, for when the last one of them has
    private final Runnable pickUp = () -> {
        if (engine == null || targetHost == null || isFinishing()) return;
        int w = lastRenderedWindowId;
        boolean full = w == 0 ? startFullDesktop : w == PcRemoteEngine.FULL_DESKTOP_WINDOW_ID;
        if (!full) engine.setPresetWindowId(w != 0 ? w : initialWindowId);
        engine.connectHost(targetHost, full, w == 0 ? initialBundleId : "");
    };

    private void lineLost() {
        // The picture has to have lasted: another device that takes the computer over looks just like this, and the two would
        // throw each other out for ever.
        if (pictureAt > 0 && SystemClock.elapsedRealtime() - pictureAt > 15_000L) again = 0;
        pictureAt = 0;
        main.removeCallbacks(pickUp);
        lostUnseen = stopped;           // nobody is looking: pick it up when they come back
        main.removeCallbacks(still);
        lastFps = lastRttMs = 0;
        lastLinkLabel = "";
        if (telemetryPill != null) telemetryPill.setText("断开了");
        if (again >= AGAIN_S.length) {
            again = 0;
            showStatus(false, "断开了，没能接回来", lastWhy.startsWith("没连上") ? lastWhy : "看看手机的网络，或者电脑是不是关了、睡了", true);
            return;
        }
        showStatus(true, "网络断了一下，正在接回来…", again == 0 ? "" : "第 " + (again + 1) + " 次", false);
        if (!lostUnseen) main.postDelayed(pickUp, AGAIN_S[again++] * 1000L);
    }

    // ---------------- PcRemoteEngine.Listener ----------------

    @Override public void onStateChanged(int state, String message, boolean authRejected) {
        if (isFinishing() || isDestroyed()) return;
        if (state == PcRemoteEngine.STATE_CONNECTING) {
            if (again == 0) showStatus(true, message, "支持局域网 / Tailscale / 设备码自动择优", false);
        } else if (state == PcRemoteEngine.STATE_CONNECTED) {
            lastWhy = "";
            showStatus(true, "已连接，等待画面…", message, false);
            rebuildShortcutBar();
        } else if (state == PcRemoteEngine.STATE_LOST) {
            lineLost();
        } else if (state == PcRemoteEngine.STATE_ERROR) {
            lastWhy = message == null ? "" : message;
            if (again > 0 && !authRejected) {
                if (engine != null && engine.spent()) again = AGAIN_S.length;
                lineLost();
                return;
            }
            if (!triedTwice && !authRejected && targetHost != null) {
                triedTwice = true;
                showStatus(true, "没连上，再试一次…", "", false);
                main.postDelayed(pickUp, 400L);
                return;
            }
            showStatus(false, authRejected ? "访问密码验证失败" : "连接失败", message, true);
        } else if (state == PcRemoteEngine.STATE_IDLE) {
            showStatus(false, message == null ? "已断开" : message, "", true);
        }
    }

    @Override public void onLinkChanged(String linkMode, String linkLabel, int rttMs, String peerOs) {
        lastLinkLabel = linkLabel == null ? "" : linkLabel;
        lastRttMs = rttMs;
        updateTelemetryPill();
        rebuildShortcutBar();
    }

    @Override public void onAppsUpdated(List<PcRemoteEngine.RemoteApp> apps) {
        if (engine != null && engine.getState() == PcRemoteEngine.STATE_CONNECTED
                && engine.getSelectedWindowId() == 0 && fullScreenOverlay) {
            hideStatus();
            setDrawerOpen(true);
        }
        if (drawerOpen) renderDrawerList();
        updateHeaderCapsule();
    }

    @Override public void onWindowsUpdated(List<PcRemoteEngine.WindowItem> normalWindows, int selectedWindowId) {
        if (selectedWindowId != 0 && selectedWindowId != lastRenderedWindowId) {
            lastRenderedWindowId = selectedWindowId;
            zoomScale = 1f;
            panX = 0f;
            panY = 0f;
            layoutSurfaceAndOverlay();
        }
        updateHeaderCapsule();
        if (toggleDesktopBtn != null) {
            boolean isFull = selectedWindowId == PcRemoteEngine.FULL_DESKTOP_WINDOW_ID;
            toggleDesktopBtn.setText(isFull ? "单窗" : "整屏");
        }
        if (drawerOpen) renderDrawerList();
    }

    @Override public void onTelemetry(String codec, int fps, double mbps, int nominalW, int nominalH, int actualW, int actualH, long decodedFrames) {
        lastCodec = codec == null ? "" : codec;
        lastFps = fps;
        main.removeCallbacks(still);
        main.postDelayed(still, 2_500L);
        if (nominalW > 0 && nominalH > 0 && (nominalW != videoW || nominalH != videoH)) {
            videoW = nominalW;
            videoH = nominalH;
            layoutSurfaceAndOverlay();
        }
        updateTelemetryPill();
    }

    @Override public void onFirstFrame(int nominalW, int nominalH, int actualW, int actualH) {
        pictureAt = SystemClock.elapsedRealtime();
        if (nominalW > 0 && nominalH > 0) {
            videoW = nominalW;
            videoH = nominalH;
        }
        hideStatus();
        layoutSurfaceAndOverlay();
        updateTelemetryPill();
    }

    @Override public void onWindowClosed() {      // and there is no other: the last picture of it would stand there for ever
        toast("这个窗口在电脑上关掉了");
        setDrawerOpen(true);
    }

    @Override public void onNotice(String text) {
        toast(text);
    }

    @Override public void onModifiersChanged(int mods) {
        updateModifierChips(mods);
    }

    private void updateHeaderCapsule() {
        if (engine == null || appCapsuleTitle == null) return;
        int sel = engine.getSelectedWindowId();
        List<PcRemoteEngine.WindowItem> wins = engine.getNormalWindows();
        if (sel == PcRemoteEngine.FULL_DESKTOP_WINDOW_ID) {
            appCapsuleTitle.setText("整屏桌面");
            appCapsuleIcon.setVisibility(View.GONE);
        } else {
            String title = engine.getHostName().isEmpty() ? "电脑" : engine.getHostName();
            for (PcRemoteEngine.WindowItem w : wins) {
                if (w.windowId == sel && !w.title.isEmpty()) {
                    title = w.title;
                    break;
                }
            }
            appCapsuleTitle.setText(title);
            Bitmap bmp = null;
            for (PcRemoteEngine.RemoteApp a : engine.getRemoteApps()) {
                for (PcRemoteEngine.AppWindowBrief wb : a.windows) {
                    if (wb.windowId == sel) {
                        bmp = engine.getAppIcon(a.bundleId);
                        if (title.equals(engine.getHostName()) && !a.name.isEmpty()) appCapsuleTitle.setText(a.name);
                        break;
                    }
                }
                if (bmp != null) break;
            }
            if (bmp != null) {
                appCapsuleIcon.setImageBitmap(bmp);
                appCapsuleIcon.setVisibility(View.VISIBLE);
            } else {
                appCapsuleIcon.setVisibility(View.GONE);
            }
        }
        appCapsuleCount.setText(wins.size() > 1 ? wins.size() + " ▾" : "▾");
    }

    /** Told only with a picture: without this the last "43fps" stood over a picture that had stopped, up to the twelve
     *  seconds a silent line takes to be given up. */
    private final Runnable still = () -> { lastFps = 0; updateTelemetryPill(); };

    private void updateTelemetryPill() {
        if (telemetryPill == null) return;
        StringBuilder sb = new StringBuilder();
        if (!lastLinkLabel.isEmpty()) sb.append(lastLinkLabel);
        if (lastRttMs > 0) {
            if (sb.length() > 0) sb.append(" · ");
            sb.append(lastRttMs).append("ms");
        }
        if (lastFps > 0) {
            if (sb.length() > 0) sb.append(" · ");
            sb.append(lastFps).append("fps");
        }
        telemetryPill.setText(sb.length() > 0 ? sb.toString() : "直连");
    }

    // ---------------- 小工具 ----------------

    private int dp(float v) { return Math.round(v * density); }

    private TextView tv(String s, float sp, int color, boolean bold) {
        TextView t = new TextView(this);
        t.setText(s);
        t.setTextSize(sp);
        t.setTextColor(color);
        if (bold) t.setTypeface(Typeface.DEFAULT_BOLD);
        return t;
    }

    private TextView pillBtn(String s, int fg, int bg) {
        TextView t = tv(s, 13f, fg, true);
        t.setGravity(Gravity.CENTER);
        t.setBackground(pillBg(bg, 0x24FFFFFF, 16));
        return t;
    }

    private TextView dockBtn(String s, View.OnClickListener l) {
        TextView t = tv(s, 12.5f, Color.WHITE, true);
        t.setGravity(Gravity.CENTER);
        t.setOnClickListener(l);
        return t;
    }

    private GradientDrawable pillBg(int fill, int stroke, float rDp) {
        GradientDrawable d = new GradientDrawable();
        d.setColor(fill);
        d.setCornerRadius(dp(rDp));
        if (stroke != 0) d.setStroke(Math.max(1, dp(0.75f)), stroke);
        return d;
    }

    private LinearLayout.LayoutParams lp(int w, int h, float l, float t, float r, float b) {
        LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(w, h);
        p.setMargins(dp(l), dp(t), dp(r), dp(b));
        return p;
    }

    private void toast(String msg) {
        if (msg == null || msg.isEmpty()) return;
        Toast.makeText(this, msg, Toast.LENGTH_SHORT).show();
    }
}
