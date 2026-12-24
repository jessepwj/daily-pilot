package app.dailypilot.companion;

import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.util.Base64;
import android.view.Surface;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.File;
import java.net.Inet4Address;
import java.net.InetAddress;
import java.net.NetworkInterface;
import java.security.MessageDigest;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Enumeration;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicInteger;

import ren.onekb.openuu.NativeCallbackListener;
import ren.onekb.openuu.OpenUUNativeBridge;

/**
 * Daily Pilot 原生远控电脑引擎（基于 OpenUU v0.12.3 MIT 原生 Rust 核心）。
 *
 * 特点：
 * 1. 局域网 UDP QUIC → Tailscale UDP QUIC → 9 位设备码/P2P 三级智能直连；
 * 2. 原生 MediaCodec H.264/HEVC 60fps 硬件解码 + AudioTrack 48kHz 立体声；
 * 3. 支持单软件窗口切换 + Snug 手机竖屏自适应重排 + 一键切整屏桌面（0x7FFFFF00）；
 * 4. 完整支持中文系统输入法成句直通、粘滞修饰键与双向剪贴板防回环同步。
 */
final class PcRemoteEngine implements NativeCallbackListener {
    static final String FULL_DESKTOP_BUNDLE_ID = "__openuu_full_desktop__";
    static final int FULL_DESKTOP_WINDOW_ID = PcWindowPick.FULL_DESKTOP;
    static final int DEFAULT_PORT = 39481;

    static final int MOUSE_MOVE = 0;
    static final int MOUSE_DOWN = 1;
    static final int MOUSE_UP = 2;
    static final int MOUSE_DRAG = 3;
    static final int BUTTON_LEFT = 0;
    static final int BUTTON_RIGHT = 1;

    static final int MOD_SHIFT = 1;
    static final int MOD_CONTROL = 2;
    static final int MOD_OPTION = 4;
    static final int MOD_COMMAND = 8;

    static final int ACTION_LAUNCH = 0;
    static final int ACTION_NEW_WINDOW = 1;
    static final int ACTION_CLOSE_WINDOW = 2;
    static final int ACTION_QUIT_APP = 3;
    static final int ACTION_FORCE_QUIT_APP = 4;

    static final int KEY_RETURN = 36;
    static final int KEY_TAB = 48;
    static final int KEY_SPACE = 49;
    static final int KEY_DELETE = 51;
    static final int KEY_ESCAPE = 53;
    static final int KEY_LEFT = 123;
    static final int KEY_RIGHT = 124;
    static final int KEY_DOWN = 125;
    static final int KEY_UP = 126;
    static final int KEY_A = 0;
    static final int KEY_C = 8;
    static final int KEY_V = 9;
    static final int KEY_W = 13;
    static final int KEY_X = 7;
    static final int KEY_Z = 6;
    static final int KEY_F = 3;
    static final int KEY_R = 15;
    static final int KEY_T = 17;
    static final int KEY_Q = 12;

    static final int STATE_IDLE = 0;
    static final int STATE_CONNECTING = 1;
    static final int STATE_CONNECTED = 2;
    static final int STATE_ERROR = 3;
    /** It was connected and the line broke off by itself. */
    static final int STATE_LOST = 4;

    static final class AppWindowBrief {
        final int windowId;
        final String title;
        final boolean minimized;
        final boolean fullscreen;

        AppWindowBrief(int windowId, String title, boolean minimized, boolean fullscreen) {
            this.windowId = windowId;
            this.title = title;
            this.minimized = minimized;
            this.fullscreen = fullscreen;
        }
    }

    static final class RemoteApp {
        final String bundleId;
        final String name;
        final String englishName;
        final int pid;
        final int windowCount;
        final boolean installedOnly;
        final boolean cannotQuit;
        final int mruRank;
        final String iconPngB64;
        final List<AppWindowBrief> windows;

        RemoteApp(String bundleId, String name, String englishName, int pid, int windowCount,
                  boolean installedOnly, boolean cannotQuit, int mruRank, String iconPngB64,
                  List<AppWindowBrief> windows) {
            this.bundleId = bundleId;
            this.name = name;
            this.englishName = englishName;
            this.pid = pid;
            this.windowCount = windowCount;
            this.installedOnly = installedOnly;
            this.cannotQuit = cannotQuit;
            this.mruRank = mruRank;
            this.iconPngB64 = iconPngB64;
            this.windows = windows;
        }
    }

    static final class WindowItem {
        final int windowId;
        final int parentWindowId;
        final int kind; // 0=normal app window, 1=desktop/other, 2=popover/menu
        final float relX;
        final float relY;
        final float width;
        final float height;
        final String title;
        final String iconPngB64;

        WindowItem(int windowId, int parentWindowId, int kind, float relX, float relY,
                   float width, float height, String title, String iconPngB64) {
            this.windowId = windowId;
            this.parentWindowId = parentWindowId;
            this.kind = kind;
            this.relX = relX;
            this.relY = relY;
            this.width = width;
            this.height = height;
            this.title = title;
            this.iconPngB64 = iconPngB64;
        }
    }

    static final class PeerItem {
        final String deviceId;
        final String deviceName;
        final String os;
        final List<String> addresses;
        final int port;
        final String deviceCode;

        PeerItem(String deviceId, String deviceName, String os, List<String> addresses, int port, String deviceCode) {
            this.deviceId = deviceId;
            this.deviceName = deviceName;
            this.os = os;
            this.addresses = addresses;
            this.port = port;
            this.deviceCode = deviceCode;
        }
    }

    interface Listener {
        void onStateChanged(int state, String message, boolean authRejected);
        void onLinkChanged(String linkMode, String linkLabel, int rttMs, String peerOs);
        void onAppsUpdated(List<RemoteApp> apps);
        void onWindowsUpdated(List<WindowItem> normalWindows, int selectedWindowId);
        void onTelemetry(String codec, int fps, double mbps, int nominalW, int nominalH, int actualW, int actualH, long decodedFrames);
        void onFirstFrame(int nominalW, int nominalH, int actualW, int actualH);
        void onWindowClosed();
        void onNotice(String text);
        void onModifiersChanged(int mods);
    }

    private final Context app;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final ExecutorService bg = Executors.newSingleThreadExecutor();
    private final PcVideoDecoder videoDecoder;
    private final PcAudioPlayer audioPlayer;
    private final ClipboardManager clipboard;
    private final Listener listener;

    private volatile long handle;
    private volatile int state = STATE_IDLE;
    private volatile String hostId = "";
    private volatile String hostName = "";
    private volatile String hostOs = "macos";
    private volatile String linkMode = "";
    private volatile String linkTransport = "";
    private volatile int linkRttMs;
    private volatile int selectedWindowId;
    private volatile int stickyModifiers;
    private volatile boolean snugEnabled = true;
    private volatile boolean audioEnabled = true;
    private volatile boolean muteHostAudio = false;
    private volatile boolean clipboardSync = true;
    private volatile String qualityPreset = "auto";
    private volatile String densityPreset = "auto";
    private volatile int tailscaleMode = 1;
    private volatile float canvasWidthDp = 390f;
    private volatile float canvasHeightDp = 760f;
    private volatile float canvasDensity = 3f;
    private volatile boolean isTablet;
    private volatile int frameNomW;
    private volatile int frameNomH;
    private volatile long decodedFrames;
    /** The whole desktop has been asked for and has not come yet. Over as soon as it is there: choosing it once more
     *  starts the picture anew, and the computer answers every choice with its list of windows. A flag that stayed set
     *  made the two go round 170 times a second: one picture a second, 470 KB/s on a screen where nothing moved. */
    private volatile boolean pendingFullDesktop;
    /** An app that was not running has been asked for; its window is shown when it opens. */
    private volatile boolean awaitingAppWindow;
    /** A screen where nothing moves sends one picture and no more: lost on the way, it would be waited for in vain. */
    private int asked;
    private final Runnable askForPicture = new Runnable() {
        @Override public void run() {
            long h = handle;
            int w = selectedWindowId;
            if (h == 0L || w == 0 || state != STATE_CONNECTED || decodedFrames > 0L || ++asked > 10) return;
            try { OpenUUNativeBridge.nativeRequestKeyframe(h, w); } catch (Throwable ignored) { }
            main.postDelayed(this, 2000L);
        }
    };
    private final Runnable askFullDesktopAgain = () -> {
        if (pendingFullDesktop && state == STATE_CONNECTED) openFullDesktop();
    };
    private volatile String pendingBundleId;
    private volatile int pendingWindowId;
    private volatile boolean autoSelectOnFirstWindow;
    private volatile String lastClipHash = "";
    private volatile String lastViewportKey = "";
    private volatile String lastQualityKey = "";

    private final ArrayDeque<String[]> connectQueue = new ArrayDeque<>(); // {kind, target, port, pin}
    private final AtomicInteger connectEpoch = new AtomicInteger(0);
    private final AtomicInteger candidateSeq = new AtomicInteger(0);
    private volatile String way = "";           // the kind of the attempt under way
    private volatile boolean known;             // the computer has an address to try besides its code, or has let us in before
    private volatile boolean unsure;            // its code was looked up, and not found or not with this password
    private volatile int refused;               // how often, since it last let us in or the person asked for another try
    private volatile boolean direct;            // it has an address to try besides its code
    private String askedFor = "";
    private volatile Runnable connectTimeoutTask;

    private final List<RemoteApp> remoteApps = Collections.synchronizedList(new ArrayList<>());
    private final List<WindowItem> allWindows = Collections.synchronizedList(new ArrayList<>());
    private final List<WindowItem> normalWindows = Collections.synchronizedList(new ArrayList<>());
    private final List<WindowItem> activePopovers = Collections.synchronizedList(new ArrayList<>());
    private final Set<Integer> knownNormalIds = Collections.synchronizedSet(new HashSet<>());
    private final ArrayDeque<Integer> windowHistory = new ArrayDeque<>();
    private boolean hadPriorTopology;
    private final Map<String, Bitmap> iconCache = Collections.synchronizedMap(new HashMap<>());
    private int dragTargetWindowId;
    private float dragTargetRelX;
    private float dragTargetRelY;

    PcRemoteEngine(Context ctx, Listener listener) {
        this.app = ctx.getApplicationContext();
        this.listener = listener;
        this.clipboard = (ClipboardManager) app.getSystemService(Context.CLIPBOARD_SERVICE);
        loadPrefs();
        this.videoDecoder = new PcVideoDecoder(new PcVideoDecoder.Listener() {
            @Override public void onRequestKeyframe() {
                long h = handle;
                int w = selectedWindowId;
                if (h != 0L && w != 0 && OpenUUNativeBridge.isLoaded()) {
                    try { OpenUUNativeBridge.nativeRequestKeyframe(h, w); } catch (Throwable ignored) { }
                }
            }

            @Override public void onFirstFrame(int width, int height, int actualWidth, int actualHeight) {
                frameNomW = width;
                frameNomH = height;
                main.post(() -> {
                    if (PcRemoteEngine.this.listener != null) {
                        PcRemoteEngine.this.listener.onFirstFrame(width, height, actualWidth, actualHeight);
                    }
                });
            }

            @Override public void onTelemetry(String codec, int fps, double mbps, int nomW, int nomH, int actW, int actH, long frames) {
                frameNomW = nomW;
                frameNomH = nomH;
                decodedFrames = frames;
                main.post(() -> {
                    if (PcRemoteEngine.this.listener != null) {
                        PcRemoteEngine.this.listener.onTelemetry(codec, fps, mbps, nomW, nomH, actW, actH, frames);
                    }
                });
            }
        });
        this.audioPlayer = new PcAudioPlayer();
        this.audioPlayer.setMuted(!audioEnabled);
    }

    private void loadPrefs() {
        JSONObject p = PcHosts.prefs(app);
        snugEnabled = !"preserve".equals(p.optString("layout_mode", "snug"));
        audioEnabled = p.optBoolean("audio_enabled", true);
        muteHostAudio = p.optBoolean("mute_host_audio", false);
        clipboardSync = p.optBoolean("clipboard_sync", true);
        qualityPreset = p.optString("quality", "auto");
        densityPreset = p.optString("density_preset", "auto");
        tailscaleMode = p.optInt("tailscale_mode", 1);
    }

    boolean ensureInitialized() {
        if (!OpenUUNativeBridge.ensureLoaded()) {
            emitState(STATE_ERROR, "当前设备不支持原生远控引擎（" + OpenUUNativeBridge.loadError() + "）", false);
            return false;
        }
        if (handle != 0L) return true;
        synchronized (this) {
            if (handle != 0L) return true;
            try {
                int tlsRc = PcTabView.initNativeContextOnce(app);
                Store.log(app, "OpenUU initNativeContextOnce rc=" + tlsRc);
                OpenUUNativeBridge.nativeSetTailscaleMode(tailscaleMode);
                String devName = "DailyPilot-" + (Build.MODEL == null ? "Android" : Build.MODEL);
                long h = OpenUUNativeBridge.nativeCreateRuntime(devName, this);
                if (h == 0L) {
                    emitState(STATE_ERROR, "远控引擎初始化失败", false);
                    return false;
                }
                handle = h;
                OpenUUNativeBridge.nativeStartDiscovery(h);
                return true;
            } catch (Throwable t) {
                Store.log(app, "OpenUU init error: " + t);
                emitState(STATE_ERROR, "远控引擎初始化异常：" + t.getMessage(), false);
                return false;
            }
        }
    }

    /** 仅用于局域网发现的轻量静态工具（给 PcTabView 用，不干扰正在运行的会话）。 */
    static List<PeerItem> parsePeersJson(String json) {
        ArrayList<PeerItem> out = new ArrayList<>();
        if (json == null || json.trim().isEmpty()) return out;
        try {
            JSONArray arr = new JSONArray(json);
            for (int i = 0; i < arr.length(); i++) {
                JSONObject o = arr.optJSONObject(i);
                if (o == null) continue;
                ArrayList<String> addrs = new ArrayList<>();
                JSONArray aa = o.optJSONArray("addresses");
                if (aa != null) {
                    for (int j = 0; j < aa.length(); j++) {
                        String a = aa.optString(j, "").trim();
                        if (!a.isEmpty()) addrs.add(a);
                    }
                }
                out.add(new PeerItem(
                        o.optString("device_id", ""),
                        o.optString("device_name", "电脑"),
                        o.optString("os", "macos"),
                        addrs,
                        o.optInt("port", DEFAULT_PORT),
                        o.optString("device_code", "")
                ));
            }
        } catch (Throwable ignored) { }
        return out;
    }

    static List<String> localIpv4Addresses() {
        ArrayList<String> out = new ArrayList<>();
        try {
            Enumeration<NetworkInterface> ifaces = NetworkInterface.getNetworkInterfaces();
            while (ifaces != null && ifaces.hasMoreElements()) {
                NetworkInterface nif = ifaces.nextElement();
                if (!nif.isUp() || nif.isLoopback()) continue;
                Enumeration<InetAddress> addrs = nif.getInetAddresses();
                while (addrs.hasMoreElements()) {
                    InetAddress addr = addrs.nextElement();
                    if (addr instanceof Inet4Address && !addr.isLoopbackAddress() && !addr.isLinkLocalAddress()) {
                        out.add(addr.getHostAddress());
                    }
                }
            }
        } catch (Throwable ignored) { }
        return out;
    }

    private static boolean sameLan24(String ip, List<String> localIps) {
        if (ip == null || !ip.contains(".")) return false;
        String[] p = ip.split("\\.");
        if (p.length != 4) return false;
        String prefix = p[0] + "." + p[1] + "." + p[2] + ".";
        for (String lip : localIps) {
            if (lip != null && lip.startsWith(prefix)) return true;
        }
        return false;
    }

    void setPresetWindowId(int windowId) {
        pendingWindowId = windowId > 0 ? windowId : 0;
    }

    /** The person asks for another try, and may have changed something. */
    void askAfresh() { refused = 0; }

    /** Its code is the only way to the computer, and has been looked up often enough: no use in going on by ourselves. */
    boolean spent() { return !direct && refused >= PcRefused.LOOKUPS; }

    /** 三级智能连接：局域网 QUIC 直连 → Tailscale QUIC 直连 → 9 位设备码/P2P 兜底。 */
    void connectHost(JSONObject host, boolean startFullDesktop, String initialBundleId) {
        if (host == null) {
            emitState(STATE_ERROR, "未找到电脑配置", false);
            return;
        }
        if (!ensureInitialized()) return;

        hostId = host.optString("id", "");
        hostName = host.optString("name", "电脑");
        hostOs = host.optString("os", "macos").toLowerCase(Locale.US);
        pendingFullDesktop = startFullDesktop;
        awaitingAppWindow = false;
        pendingBundleId = initialBundleId;
        autoSelectOnFirstWindow = !startFullDesktop && (initialBundleId == null || initialBundleId.isEmpty());

        int port = host.optInt("port", DEFAULT_PORT);
        String pin = host.optString("pin", "");
        String tsIp = host.optString("tailscale_ip", "").trim();
        String deviceCode = host.optString("device_code", "").replaceAll("[^0-9]", "");
        String rawTarget = host.optString("target", "").trim();
        JSONArray lanArr = host.optJSONArray("lan_ips");

        String ask = hostId + '\n' + pin;
        boolean same = ask.equals(askedFor);
        askedFor = ask;
        if (!same) refused = 0;

        List<String> localIps = localIpv4Addresses();
        synchronized (connectQueue) {
            connectQueue.clear();
            if (tailscaleMode != 2 && lanArr != null) {
                // 优先同 /24 子网局域网 IP
                for (int i = 0; i < lanArr.length(); i++) {
                    String ip = lanArr.optString(i, "").trim();
                    if (!ip.isEmpty() && sameLan24(ip, localIps)) {
                        connectQueue.add(new String[]{"lan", ip, String.valueOf(port), pin});
                    }
                }
            }
            if (!tsIp.isEmpty()) {
                connectQueue.add(new String[]{"tailscale", tsIp, String.valueOf(port), pin});
            }
            if (tailscaleMode != 2 && lanArr != null) {
                // 其他私网 IP（多网段/路由 VPN）
                for (int i = 0; i < lanArr.length(); i++) {
                    String ip = lanArr.optString(i, "").trim();
                    if (!ip.isEmpty() && !sameLan24(ip, localIps)) {
                        connectQueue.add(new String[]{"lan_other", ip, String.valueOf(port), pin});
                    }
                }
            }
            direct = !connectQueue.isEmpty();
            boolean lookUp = !direct || refused < PcRefused.LOOKUPS;
            if (lookUp && tailscaleMode != 2 && deviceCode.length() == 9) {
                connectQueue.add(new String[]{"code", deviceCode, String.valueOf(port), pin});
            }
            if (lookUp && !rawTarget.isEmpty()) {
                connectQueue.add(new String[]{"smart", rawTarget, String.valueOf(port), pin});
            }
        }
        if (connectQueue.isEmpty()) {
            emitState(STATE_ERROR, "该电脑缺少可用地址或设备码", false);
            return;
        }
        known = direct || (same && known);
        unsure = refused > 0;
        int epoch = connectEpoch.incrementAndGet();
        tryNextCandidate(epoch);
    }

    private void tryNextCandidate(final int epoch) {
        if (epoch != connectEpoch.get()) return;
        final String[] cand;
        synchronized (connectQueue) {
            cand = connectQueue.pollFirst();
        }
        if (cand == null) {
            cancelConnectTimeout();
            emitState(STATE_ERROR, "没连上「" + hostName + "」：" + (unsure ? "电脑可能关了、睡了，也可能是设备码或密码变过" : "看看电脑是不是关了、睡了，再看看手机的网络"), false);
            return;
        }
        String kind = cand[0];
        way = kind;
        String addr = cand[1];
        int port = Integer.parseInt(cand[2]);
        String pin = cand[3];

        String label;
        if ("lan".equals(kind)) label = "局域网直连 " + addr + "…";
        else if ("tailscale".equals(kind)) label = "Tailscale 直连 " + addr + "…";
        else if ("code".equals(kind)) label = "设备码连接 " + addr + "…";
        else label = "正在连接 " + addr + "…";
        emitState(STATE_CONNECTING, label, false);

        cancelConnectTimeout();
        long timeoutMs = "lan_other".equals(kind) ? 1500L
                : (("lan".equals(kind) || "tailscale".equals(kind)) ? 3200L : 9000L);
        final int candId = candidateSeq.incrementAndGet();
        final Runnable timeout = () -> {
            if (epoch == connectEpoch.get() && candId == candidateSeq.get() && state == STATE_CONNECTING) {
                Store.log(app, "OpenUU candidate timeout kind=" + kind + " addr=" + addr);
                try { if (handle != 0L) OpenUUNativeBridge.nativeDisconnect(handle); } catch (Throwable ignored) { }
                tryNextCandidate(epoch);
            }
        };
        connectTimeoutTask = timeout;
        main.postDelayed(timeout, timeoutMs);

        bg.execute(() -> {
            if (epoch != connectEpoch.get() || candId != candidateSeq.get()) return;
            long h = handle;
            if (h == 0L) return;
            try {
                int rc;
                if ("code".equals(kind) || "smart".equals(kind)) {
                    rc = OpenUUNativeBridge.nativeConnectSmart(h, addr, port, pin);
                } else {
                    rc = OpenUUNativeBridge.nativeConnectClient(h, addr, port, pin);
                }
                Store.log(app, "OpenUU connect kind=" + kind + " addr=" + addr + " rc=" + rc);
                if (rc != 0) {
                    main.post(() -> {
                        if (epoch == connectEpoch.get() && candId == candidateSeq.get() && state == STATE_CONNECTING) {
                            cancelConnectTimeout();
                            tryNextCandidate(epoch);
                        }
                    });
                }
            } catch (Throwable t) {
                Store.log(app, "OpenUU connect exception: " + t.getMessage());
                main.post(() -> {
                    if (epoch == connectEpoch.get() && candId == candidateSeq.get() && state == STATE_CONNECTING) {
                        cancelConnectTimeout();
                        tryNextCandidate(epoch);
                    }
                });
            }
        });
    }

    private void cancelConnectTimeout() {
        Runnable r = connectTimeoutTask;
        connectTimeoutTask = null;
        if (r != null) main.removeCallbacks(r);
    }

    void attachSurface(Surface s) {
        videoDecoder.attachSurface(s);
    }

    void updateCanvasSize(float widthDp, float heightDp, float density, boolean tablet) {
        if (widthDp <= 10f || heightDp <= 10f) return;
        this.canvasWidthDp = widthDp;
        this.canvasHeightDp = heightDp;
        this.canvasDensity = density > 0f ? density : 3f;
        this.isTablet = tablet;
        if (state == STATE_CONNECTED && selectedWindowId != 0 && selectedWindowId != FULL_DESKTOP_WINDOW_ID) {
            syncMobileViewport(false, selectedWindowId);
        }
    }

    void notifyNetworkChange() {
        long h = handle;
        if (h != 0L && OpenUUNativeBridge.isLoaded()) {
            try { OpenUUNativeBridge.nativeNotifyNetworkChange(h); } catch (Throwable ignored) { }
        }
    }

    void requestAppList() {
        long h = handle;
        if (h != 0L && state == STATE_CONNECTED) {
            try { OpenUUNativeBridge.nativeRequestAppListEx(h, true); } catch (Throwable ignored) { }
        }
    }

    void openFullDesktop() {
        openRemoteApp(FULL_DESKTOP_BUNDLE_ID, "整屏桌面", FULL_DESKTOP_WINDOW_ID, null);
    }

    void openRemoteApp(String bundleId, String appName, int windowId, String iconPngB64) {
        long h = handle;
        if (h == 0L || state != STATE_CONNECTED) return;
        boolean isFull = FULL_DESKTOP_BUNDLE_ID.equals(bundleId) || windowId == FULL_DESKTOP_WINDOW_ID;
        pendingFullDesktop = isFull;
        awaitingAppWindow = !isFull && windowId == 0;
        if (!isFull && !hostId.isEmpty()) {
            PcHosts.recordRecentApp(app, hostId, bundleId, appName, iconPngB64);
        }
        syncStreamQuality(true);
        if (isFull) {
            boolean hasFull = false;
            synchronized (normalWindows) {
                for (WindowItem w : normalWindows) {
                    if (w.windowId == FULL_DESKTOP_WINDOW_ID) {
                        hasFull = true;
                        break;
                    }
                }
            }
            if (hasFull) {
                selectWindow(FULL_DESKTOP_WINDOW_ID);
            } else {
                int prev = selectedWindowId;
                if (prev != 0 && prev != FULL_DESKTOP_WINDOW_ID) {
                    windowHistory.remove(prev);
                    windowHistory.addLast(prev);
                }
                selectedWindowId = FULL_DESKTOP_WINDOW_ID;
                if (prev != FULL_DESKTOP_WINDOW_ID) startPictureAnew();
                lastViewportKey = "disabled:w=" + FULL_DESKTOP_WINDOW_ID;
                try {
                    OpenUUNativeBridge.nativeSendMobileViewport(
                            h, false, 0f, 0f, canvasDensity, 0,
                            isTablet ? "tablet" : "phone",
                            FULL_DESKTOP_WINDOW_ID, 0, false, 0,
                            0, false, true, 15, false
                    );
                } catch (Throwable ignored) { }
            }
            try { OpenUUNativeBridge.nativeStartRemoteSession(h, FULL_DESKTOP_BUNDLE_ID, 0); } catch (Throwable ignored) { }
            return;
        }
        if (windowId != 0) {
            selectWindow(windowId);
        } else {
            syncMobileViewport(true, 0);
        }
        try { OpenUUNativeBridge.nativeStartRemoteSession(h, bundleId, windowId); } catch (Throwable ignored) { }
        String what = appName == null || appName.isEmpty() ? bundleId : appName;
        if (what != null && !what.isEmpty()) postNotice("正在打开 " + what);
    }

    void selectWindow(int windowId) {
        if (windowId == 0) return;
        pendingFullDesktop = false;
        awaitingAppWindow = false;
        int prev = selectedWindowId;
        if (prev != 0 && prev != windowId) {
            windowHistory.remove(prev);
            windowHistory.addLast(prev);
        }
        selectedWindowId = windowId;
        startPictureAnew();
        emitWindows();
        syncMobileViewport(true, windowId);
        videoDecoder.requestIfWaiting();
    }

    private void startPictureAnew() {
        dragTargetWindowId = 0;
        decodedFrames = 0L;
        frameNomW = 0;
        frameNomH = 0;
        videoDecoder.resetStream();
        asked = 0;
        main.removeCallbacks(askForPicture);
        main.postDelayed(askForPicture, 2000L);
    }

    void cycleWindow(int step) {
        List<WindowItem> list;
        synchronized (normalWindows) {
            list = new ArrayList<>(normalWindows);
        }
        if (list.size() <= 1) return;
        int idx = 0;
        for (int i = 0; i < list.size(); i++) {
            if (list.get(i).windowId == selectedWindowId) {
                idx = i;
                break;
            }
        }
        int next = (idx + step + list.size()) % list.size();
        WindowItem target = list.get(next);
        selectWindow(target.windowId);
        String title = target.windowId == FULL_DESKTOP_WINDOW_ID ? "整屏桌面"
                : (target.title.isEmpty() ? ("窗口 #" + target.windowId) : target.title);
        postNotice("切换到：" + title);
    }

    void toggleFullDesktop() {
        if (selectedWindowId == FULL_DESKTOP_WINDOW_ID) {
            // 切回上一个普通应用窗口
            List<WindowItem> normals;
            synchronized (normalWindows) {
                normals = new ArrayList<>(normalWindows);
            }
            Integer back = null;
            for (WindowItem w : normals) {
                if (w.windowId != FULL_DESKTOP_WINDOW_ID) {
                    if (Integer.valueOf(w.windowId).equals(windowHistory.peekLast())) {
                        back = w.windowId;
                        break;
                    } else if (back == null) {
                        back = w.windowId;
                    }
                }
            }
            if (back != null) {
                selectWindow(back);
                postNotice("已切回单软件窗口");
            } else {
                requestAppList();
                postNotice("请选择要打开的软件");
            }
        } else {
            openFullDesktop();
            postNotice("已切换为整屏桌面");
        }
    }

    void sendAppAction(int action, String bundleId, int pid, int windowId) {
        long h = handle;
        if (h == 0L || state != STATE_CONNECTED) return;
        try {
            OpenUUNativeBridge.nativeSendAppAction(h, action, bundleId, pid, windowId);
            if (action == ACTION_CLOSE_WINDOW && windowId != 0) {
                OpenUUNativeBridge.nativeStopRemoteSession(h, windowId);
            }
            main.postDelayed(this::requestAppList, 350L);
        } catch (Throwable ignored) { }
    }

    void setSnugEnabled(boolean enabled) {
        this.snugEnabled = enabled;
        JSONObject patch = new JSONObject();
        try { patch.put("layout_mode", enabled ? "snug" : "preserve"); } catch (Throwable ignored) { }
        PcHosts.updatePrefs(app, patch);
        syncMobileViewport(true, selectedWindowId);
        postNotice(enabled ? "窗口会改成适合手机看的宽度" : "窗口保持电脑上原来的大小");
    }

    void forceRestoreAllHostWindows() {
        long h = handle;
        if (h == 0L || state != STATE_CONNECTED || "android".equals(hostOs)) return;
        lastViewportKey = "disabled:w=" + selectedWindowId;
        try {
            OpenUUNativeBridge.nativeSendMobileViewport(
                    h, false, 0f, 0f, canvasDensity, 0,
                    isTablet ? "tablet" : "phone",
                    selectedWindowId, 0, false, 0,
                    0, false, true, 0, true
            );
            postNotice("已请求还原电脑端全部窗口尺寸");
        } catch (Throwable ignored) { }
    }

    void syncMobileViewport(boolean force, int targetWin) {
        long h = handle;
        if (h == 0L || state != STATE_CONNECTED || "android".equals(hostOs)) return;
        boolean isFull = (targetWin == FULL_DESKTOP_WINDOW_ID);
        boolean shouldEnable = snugEnabled && !isFull;
        String devKind = isTablet ? "tablet" : "phone";
        if (!shouldEnable) {
            String key = "disabled:w=" + targetWin;
            if (!force && key.equals(lastViewportKey)) return;
            lastViewportKey = key;
            try {
                OpenUUNativeBridge.nativeSendMobileViewport(
                        h, false, 0f, 0f, canvasDensity, 0, devKind,
                        targetWin, 0, false, 0,
                        0, false, true, 15, false
                );
            } catch (Throwable ignored) { }
            return;
        }
        int preferredW = estimatePreferredLogicalWidth();
        String key = "en:" + (int) canvasWidthDp + "x" + (int) canvasHeightDp + ":p=" + preferredW + ":w=" + targetWin;
        if (!force && key.equals(lastViewportKey)) return;
        lastViewportKey = key;
        try {
            OpenUUNativeBridge.nativeSendMobileViewport(
                    h, true, canvasWidthDp, canvasHeightDp, canvasDensity, preferredW, devKind,
                    targetWin, 0, false, 0,
                    0, false, true, 15, false
            );
        } catch (Throwable ignored) { }
    }

    private int estimatePreferredLogicalWidth() {
        boolean land = canvasWidthDp > canvasHeightDp;
        double base;
        if (isTablet) {
            base = Math.max(640.0, canvasWidthDp / 1.24);
        } else if (land) {
            base = Math.max(760.0, 430.0 / Math.max(0.36, canvasHeightDp / Math.max(canvasWidthDp, 1f)));
        } else {
            base = 430.0;
        }
        double pct = "sharp".equals(densityPreset) ? 120.0 : ("wide".equals(densityPreset) ? 85.0 : 100.0);
        return Math.max(300, (int) ((base * 100.0) / pct));
    }

    void setQualityPreset(String preset) {
        this.qualityPreset = preset == null ? "auto" : preset;
        JSONObject patch = new JSONObject();
        try { patch.put("quality", this.qualityPreset); } catch (Throwable ignored) { }
        PcHosts.updatePrefs(app, patch);
        syncStreamQuality(true);
    }

    void syncStreamQuality(boolean force) {
        long h = handle;
        if (h == 0L || state != STATE_CONNECTED) return;
        int mode = 0, edge = 0, fps = 0, kbps = 0;
        boolean hevc = true;
        if ("high".equals(qualityPreset)) { mode = 1; edge = 2560; fps = 60; kbps = 8500; hevc = false; }
        else if ("locked".equals(qualityPreset)) { mode = 5; edge = 2560; fps = 60; kbps = 8500; hevc = false; }
        else if ("balanced".equals(qualityPreset)) { mode = 2; edge = 1920; fps = 45; kbps = 3400; hevc = true; }
        else if ("smooth".equals(qualityPreset)) { mode = 3; edge = 1280; fps = 30; kbps = 1600; hevc = true; }
        else {
            // AUTO 按真实 RTT 优先分档（防止 5G 中继被误认成 LAN/TS 直连后打爆拥塞队列）
            if (linkRttMs >= 450) {
                mode = 0; edge = 960; fps = 12; kbps = 600; hevc = true;
            } else if (linkRttMs >= 180) {
                mode = 0; edge = 1280; fps = 20; kbps = 1200; hevc = true;
            } else if (linkRttMs >= 80 || "tailscale_relay".equals(linkMode) || "wan_p2p".equals(linkMode) || "wan_relay".equals(linkMode) || "relay".equals(linkMode)) {
                mode = 0; edge = 1600; fps = 30; kbps = 2400; hevc = true;
            } else if ("lan".equals(linkMode) || "tailscale_direct".equals(linkMode)) {
                mode = 0; edge = 2560; fps = 60; kbps = 8000; hevc = true;
            } else {
                mode = 0; edge = 1600; fps = 30; kbps = 2600; hevc = true;
            }
        }
        String qKey = mode + ":" + edge + ":" + fps + ":" + kbps + ":" + hevc;
        if (!force && qKey.equals(lastQualityKey)) return;
        lastQualityKey = qKey;
        try {
            OpenUUNativeBridge.nativeSendStreamQuality(h, mode, edge, fps, kbps, hevc, false);
        } catch (Throwable ignored) { }
    }

    void setAudioEnabled(boolean enabled) {
        this.audioEnabled = enabled;
        audioPlayer.setMuted(!enabled);
        JSONObject patch = new JSONObject();
        try { patch.put("audio_enabled", enabled); } catch (Throwable ignored) { }
        PcHosts.updatePrefs(app, patch);
        long h = handle;
        if (h != 0L && state == STATE_CONNECTED) {
            try { OpenUUNativeBridge.nativeSendAudioControl(h, enabled, muteHostAudio); } catch (Throwable ignored) { }
        }
    }

    void setClipboardSync(boolean enabled) {
        this.clipboardSync = enabled;
        JSONObject patch = new JSONObject();
        try { patch.put("clipboard_sync", enabled); } catch (Throwable ignored) { }
        PcHosts.updatePrefs(app, patch);
    }

    void pushLocalClipboardToHost() {
        long h = handle;
        if (h == 0L || state != STATE_CONNECTED || clipboard == null) return;
        try {
            ClipData clip = clipboard.getPrimaryClip();
            if (clip == null || clip.getItemCount() <= 0) return;
            CharSequence cs = clip.getItemAt(0).coerceToText(app);
            String text = cs == null ? "" : cs.toString();
            if (text.isEmpty()) return;
            String hash = sha256Hex(text);
            lastClipHash = hash;
            OpenUUNativeBridge.nativeSendClipboardText(h, hash, text);
            postNotice("已发送剪贴板（" + text.length() + " 字）");
        } catch (Throwable ignored) { }
    }

    float[] currentLogicalSize() {
        int winId = selectedWindowId;
        if (winId != 0 && decodedFrames > 0L && frameNomW > 0 && frameNomH > 0) {
            // OpenUU VideoFrame header carries nominal 2x Retina dimensions
            return new float[]{frameNomW / 2f, frameNomH / 2f};
        }
        synchronized (normalWindows) {
            for (WindowItem w : normalWindows) {
                if (w.windowId == winId && w.width > 0f && w.height > 0f) {
                    return new float[]{w.width, w.height};
                }
            }
        }
        return new float[]{frameNomW > 0 ? frameNomW / 2f : 960f, frameNomH > 0 ? frameNomH / 2f : 600f};
    }

    void sendMouseNormalized(float nx, float ny, int eventType, int button, int clickCount) {
        long h = handle;
        if (h == 0L || state != STATE_CONNECTED) return;
        float[] sz = currentLogicalSize();
        float rawPx = nx * sz[0];
        float rawPy = ny * sz[1];
        float px = Math.max(0f, Math.min(1f, nx)) * sz[0];
        float py = Math.max(0f, Math.min(1f, ny)) * sz[1];
        int mods = stickyModifiers;

        if (dragTargetWindowId != 0) {
            int tid = dragTargetWindowId;
            float lx = (tid != selectedWindowId) ? (rawPx - dragTargetRelX) : px;
            float ly = (tid != selectedWindowId) ? (rawPy - dragTargetRelY) : py;
            if (eventType == MOUSE_UP) {
                dragTargetWindowId = 0;
                dragTargetRelX = 0f;
                dragTargetRelY = 0f;
            }
            try { OpenUUNativeBridge.nativeSendMouseEvent(h, tid, lx, ly, eventType, button, clickCount, mods); } catch (Throwable ignored) { }
            return;
        }

        WindowItem pop = hitTestPopover(rawPx, rawPy);
        if (pop != null) {
            float lx = rawPx - pop.relX;
            float ly = rawPy - pop.relY;
            if (eventType == MOUSE_DOWN) {
                dragTargetWindowId = pop.windowId;
                dragTargetRelX = pop.relX;
                dragTargetRelY = pop.relY;
            }
            try { OpenUUNativeBridge.nativeSendMouseEvent(h, pop.windowId, lx, ly, eventType, button, clickCount, mods); } catch (Throwable ignored) { }
            return;
        }

        int winId = selectedWindowId;
        if (winId == 0) return;
        if (eventType == MOUSE_DOWN) {
            dragTargetWindowId = winId;
            dragTargetRelX = 0f;
            dragTargetRelY = 0f;
        }
        try { OpenUUNativeBridge.nativeSendMouseEvent(h, winId, px, py, eventType, button, clickCount, mods); } catch (Throwable ignored) { }
    }

    void sendScrollNormalized(float nx, float ny, float dx, float dy, int scrollPhase, int momentumPhase, boolean continuous) {
        long h = handle;
        if (h == 0L || state != STATE_CONNECTED) return;
        float[] sz = currentLogicalSize();
        float rawPx = nx * sz[0];
        float rawPy = ny * sz[1];
        float px = Math.max(0f, Math.min(1f, nx)) * sz[0];
        float py = Math.max(0f, Math.min(1f, ny)) * sz[1];
        int mods = stickyModifiers;
        WindowItem pop = hitTestPopover(rawPx, rawPy);
        if (pop != null) {
            try {
                OpenUUNativeBridge.nativeSendScrollEventPhased(h, pop.windowId, rawPx - pop.relX, rawPy - pop.relY, dx, dy, continuous, mods, scrollPhase, momentumPhase);
            } catch (Throwable ignored) { }
            return;
        }
        int winId = selectedWindowId;
        if (winId == 0) return;
        try {
            OpenUUNativeBridge.nativeSendScrollEventPhased(h, winId, px, py, dx, dy, continuous, mods, scrollPhase, momentumPhase);
        } catch (Throwable ignored) { }
    }

    private WindowItem hitTestPopover(float rawPx, float rawPy) {
        synchronized (activePopovers) {
            for (int i = activePopovers.size() - 1; i >= 0; i--) {
                WindowItem p = activePopovers.get(i);
                if (p.width > 1f && p.height > 1f
                        && rawPx >= p.relX && rawPx <= p.relX + p.width
                        && rawPy >= p.relY && rawPy <= p.relY + p.height) {
                    return p;
                }
            }
        }
        return null;
    }

    void toggleStickyModifier(int bit) {
        stickyModifiers ^= bit;
        int m = stickyModifiers;
        main.post(() -> { if (listener != null) listener.onModifiersChanged(m); });
    }

    void clearStickyModifiers() {
        if (stickyModifiers == 0) return;
        stickyModifiers = 0;
        main.post(() -> { if (listener != null) listener.onModifiersChanged(0); });
    }

    void sendKeyTap(int keyCode, Integer explicitMods, boolean isRepeat) {
        long h = handle;
        int winId = selectedWindowId;
        if (h == 0L || winId == 0 || state != STATE_CONNECTED) return;
        int mods = explicitMods != null ? explicitMods : stickyModifiers;
        try {
            OpenUUNativeBridge.nativeSendKeyEvent(h, winId, keyCode, true, isRepeat, mods);
            OpenUUNativeBridge.nativeSendKeyEvent(h, winId, keyCode, false, false, mods);
        } catch (Throwable ignored) { }
        if (!isRepeat && explicitMods == null && stickyModifiers != 0) {
            clearStickyModifiers();
        }
    }

    void sendTextCommit(String text) {
        long h = handle;
        int winId = selectedWindowId;
        if (h == 0L || winId == 0 || text == null || text.isEmpty() || state != STATE_CONNECTED) return;
        try { OpenUUNativeBridge.nativeSendTextCommit(h, winId, text); } catch (Throwable ignored) { }
    }

    /** 直接处理来自手机系统输入法（含搜狗/百度/Gboard/小米的中文联想和自带语音上屏）的成句文本。 */
    void handleDirectImeInput(String rawText) {
        if (rawText == null || rawText.isEmpty()) return;
        int activeMods = stickyModifiers;
        if (activeMods != 0 && rawText.length() == 1) {
            int[] mapped = asciiToKeyAndShift(rawText.charAt(0));
            if (mapped != null) {
                sendKeyTap(mapped[0], activeMods | mapped[1], false);
                clearStickyModifiers();
                return;
            }
        }
        if (" ".equals(rawText)) {
            sendKeyTap(KEY_SPACE, null, false);
            return;
        }
        StringBuilder buf = new StringBuilder();
        for (int i = 0; i < rawText.length(); i++) {
            char ch = rawText.charAt(i);
            if (ch == '\r') {
                flushChunk(buf);
                if (i + 1 < rawText.length() && rawText.charAt(i + 1) == '\n') i++;
                sendKeyTap(KEY_RETURN, null, false);
            } else if (ch == '\n' || ch == '\u0003') {
                flushChunk(buf);
                sendKeyTap(KEY_RETURN, null, false);
            } else if (ch == '\t') {
                flushChunk(buf);
                sendKeyTap(KEY_TAB, null, false);
            } else if (ch == '\b' || ch == '\u007f') {
                flushChunk(buf);
                sendKeyTap(KEY_DELETE, null, false);
            } else {
                buf.append(ch);
            }
        }
        flushChunk(buf);
    }

    private void flushChunk(StringBuilder buf) {
        if (buf.length() > 0) {
            sendTextCommit(buf.toString());
            buf.setLength(0);
        }
    }

    private static int[] asciiToKeyAndShift(char ch) {
        if (ch >= 'A' && ch <= 'Z') {
            int[] lower = asciiToKeyAndShift((char) (ch + 32));
            return lower == null ? null : new int[]{lower[0], MOD_SHIFT};
        }
        switch (ch) {
            case 'a': return new int[]{0, 0};   case 's': return new int[]{1, 0};
            case 'd': return new int[]{2, 0};   case 'f': return new int[]{3, 0};
            case 'h': return new int[]{4, 0};   case 'g': return new int[]{5, 0};
            case 'z': return new int[]{6, 0};   case 'x': return new int[]{7, 0};
            case 'c': return new int[]{8, 0};   case 'v': return new int[]{9, 0};
            case 'b': return new int[]{11, 0};  case 'q': return new int[]{12, 0};
            case 'w': return new int[]{13, 0};  case 'e': return new int[]{14, 0};
            case 'r': return new int[]{15, 0};  case 'y': return new int[]{16, 0};
            case 't': return new int[]{17, 0};  case '1': return new int[]{18, 0};
            case '2': return new int[]{19, 0};  case '3': return new int[]{20, 0};
            case '4': return new int[]{21, 0};  case '6': return new int[]{22, 0};
            case '5': return new int[]{23, 0};  case '=': return new int[]{24, 0};
            case '9': return new int[]{25, 0};  case '7': return new int[]{26, 0};
            case '-': return new int[]{27, 0};  case '8': return new int[]{28, 0};
            case '0': return new int[]{29, 0};  case ']': return new int[]{30, 0};
            case 'o': return new int[]{31, 0};  case 'u': return new int[]{32, 0};
            case '[': return new int[]{33, 0};  case 'i': return new int[]{34, 0};
            case 'p': return new int[]{35, 0};  case 'l': return new int[]{37, 0};
            case 'j': return new int[]{38, 0};  case '\'': return new int[]{39, 0};
            case 'k': return new int[]{40, 0};  case ';': return new int[]{41, 0};
            case '\\': return new int[]{42, 0}; case ',': return new int[]{43, 0};
            case '/': return new int[]{44, 0};  case 'n': return new int[]{45, 0};
            case 'm': return new int[]{46, 0};  case '.': return new int[]{47, 0};
            case ' ': return new int[]{49, 0};  case '`': return new int[]{50, 0};
            default: return null;
        }
    }

    Bitmap getAppIcon(String bundleId) {
        return bundleId == null ? null : iconCache.get(bundleId);
    }

    String getHostOs() { return hostOs; }
    String getHostName() { return hostName; }
    int getState() { return state; }
    int getSelectedWindowId() { return selectedWindowId; }
    boolean isSnugEnabled() { return snugEnabled; }
    boolean isAudioEnabled() { return audioEnabled; }
    boolean isClipboardSync() { return clipboardSync; }
    String getQualityPreset() { return qualityPreset; }
    int getStickyModifiers() { return stickyModifiers; }
    String getLinkLabel() { return formatLinkLabel(linkMode, linkTransport); }
    int getLinkRttMs() { return linkRttMs; }

    List<RemoteApp> getRemoteApps() {
        synchronized (remoteApps) { return new ArrayList<>(remoteApps); }
    }

    List<WindowItem> getNormalWindows() {
        synchronized (normalWindows) { return new ArrayList<>(normalWindows); }
    }

    void disconnect() {
        connectEpoch.incrementAndGet();
        cancelConnectTimeout();
        long h = handle;
        if (h != 0L && state == STATE_CONNECTED && snugEnabled && !"android".equals(hostOs)) {
            try {
                OpenUUNativeBridge.nativeSendMobileViewport(
                        h, false, 0f, 0f, canvasDensity, 0,
                        isTablet ? "tablet" : "phone",
                        selectedWindowId, 0, false, 0,
                        0, false, true, 0, true
                );
            } catch (Throwable ignored) { }
        }
        if (h != 0L && OpenUUNativeBridge.isLoaded()) {
            try { OpenUUNativeBridge.nativeDisconnect(h); } catch (Throwable ignored) { }
        }
        resetSession();
        emitState(STATE_IDLE, "已断开", false);
    }

    void destroy() {
        connectEpoch.incrementAndGet();
        cancelConnectTimeout();
        long h = handle;
        handle = 0L;
        if (h != 0L && OpenUUNativeBridge.isLoaded()) {
            try { OpenUUNativeBridge.nativeDisconnect(h); } catch (Throwable ignored) { }
            try { OpenUUNativeBridge.nativeDestroyRuntime(h); } catch (Throwable ignored) { }
        }
        audioPlayer.release();
        videoDecoder.release();
        iconCache.clear();
        bg.shutdownNow();
    }

    private void resetSession() {
        main.removeCallbacks(askFullDesktopAgain);
        main.removeCallbacks(askForPicture);
        selectedWindowId = 0;
        dragTargetWindowId = 0;
        decodedFrames = 0L;
        frameNomW = 0;
        frameNomH = 0;
        hadPriorTopology = false;
        knownNormalIds.clear();
        allWindows.clear();
        normalWindows.clear();
        activePopovers.clear();
        lastQualityKey = "";
        audioPlayer.stop();
        videoDecoder.resetStream();
    }

    // ---------------- NativeCallbackListener ----------------

    @Override
    public void onControl(String json) {
        if (json == null || json.isEmpty()) return;
        try {
            JSONObject obj = new JSONObject(json);
            String type = obj.optString("type", "");
            if ("link_quality".equals(type)) {
                String peerOs = obj.optString("peer_os", "").trim().toLowerCase(Locale.US);
                if (!peerOs.isEmpty()) hostOs = peerOs;
                linkMode = obj.optString("link_mode", "lan");
                linkTransport = obj.optString("link_transport", "");
                linkRttMs = obj.optInt("rtt_ms", 0);
                String label = formatLinkLabel(linkMode, linkTransport);
                final String hid = hostId;
                final int rttSnap = linkRttMs;
                if (!hid.isEmpty()) {
                    try { bg.execute(() -> PcHosts.recordLastConnected(app, hid, label, rttSnap)); } catch (Throwable ignored) { }
                }
                if ("auto".equals(qualityPreset)) syncStreamQuality(false);
                main.post(() -> {
                    if (listener != null) listener.onLinkChanged(linkMode, label, linkRttMs, hostOs);
                });
            } else if ("list_apps_resp".equals(type)) {
                JSONArray arr = obj.optJSONArray("apps");
                List<RemoteApp> parsed = new ArrayList<>();
                if (arr != null) {
                    for (int i = 0; i < arr.length(); i++) {
                        JSONObject a = arr.optJSONObject(i);
                        if (a == null) continue;
                        List<AppWindowBrief> wins = new ArrayList<>();
                        JSONArray wa = a.optJSONArray("windows");
                        if (wa != null) {
                            for (int j = 0; j < wa.length(); j++) {
                                JSONObject wo = wa.optJSONObject(j);
                                if (wo == null) continue;
                                wins.add(new AppWindowBrief(
                                        (int) wo.optLong("window_id", 0L),
                                        wo.optString("title", ""),
                                        wo.optBoolean("is_minimized", false),
                                        wo.optBoolean("is_fullscreen", false)
                                ));
                            }
                        }
                        String bId = a.optString("bundle_id", "");
                        String iconB64 = a.optString("icon_png_b64", "");
                        parsed.add(new RemoteApp(
                                bId,
                                a.optString("name", bId),
                                a.optString("english_name", ""),
                                a.optInt("pid", 0),
                                a.optInt("window_count", wins.size()),
                                a.optBoolean("is_installed_only", false),
                                a.optBoolean("cannot_quit", false),
                                a.optInt("mru_rank", 0),
                                iconB64,
                                wins
                        ));
                    }
                }
                remoteApps.clear();
                remoteApps.addAll(parsed);
                decodeIconsAsync(parsed);
                // 若从「常用软件」点击启动，连上拉到列表后立即打开目标软件
                String targetBundle = pendingBundleId;
                int presetWin = pendingWindowId;
                if (targetBundle != null && !targetBundle.isEmpty()) {
                    pendingBundleId = null;
                    pendingWindowId = 0;
                    String tName = targetBundle;
                    int tWin = presetWin;
                    String tIcon = null;
                    for (RemoteApp a : parsed) {
                        if (targetBundle.equals(a.bundleId)) {
                            tName = a.name;
                            tIcon = a.iconPngB64;
                            if (tWin == 0 && !a.windows.isEmpty()) tWin = a.windows.get(0).windowId;
                            break;
                        }
                    }
                    final String fn = tName, fi = tIcon;
                    final int fw = tWin;
                    main.post(() -> openRemoteApp(targetBundle, fn, fw, fi));
                } else if (presetWin > 0) {
                    pendingWindowId = 0;
                    for (RemoteApp a : parsed) for (AppWindowBrief w : a.windows) {      // the computer shows nothing without the app's name
                        if (w.windowId == presetWin) main.post(() -> openRemoteApp(a.bundleId, a.name, presetWin, a.iconPngB64));
                    }
                } else if (pendingFullDesktop) {      // asked for when the line came up; once more only if nothing came of it
                    main.removeCallbacks(askFullDesktopAgain);
                    main.postDelayed(askFullDesktopAgain, 1500L);
                }
                main.post(() -> {      // after what was asked for is chosen: with nothing chosen the list of apps opens
                    if (listener != null) listener.onAppsUpdated(parsed);
                });
            } else if ("window_topology".equals(type)) {
                JSONArray arr = obj.optJSONArray("windows");
                List<WindowItem> all = new ArrayList<>();
                List<WindowItem> normals = new ArrayList<>();
                List<WindowItem> pops = new ArrayList<>();
                if (arr != null) {
                    for (int i = 0; i < arr.length(); i++) {
                        JSONObject wo = arr.optJSONObject(i);
                        if (wo == null) continue;
                        WindowItem item = new WindowItem(
                                (int) wo.optLong("window_id", 0L),
                                (int) wo.optLong("parent_window_id", 0L),
                                wo.optInt("kind", 0),
                                (float) wo.optDouble("rel_x", 0.0),
                                (float) wo.optDouble("rel_y", 0.0),
                                (float) wo.optDouble("width", 0.0),
                                (float) wo.optDouble("height", 0.0),
                                wo.optString("title", ""),
                                wo.optString("icon_png_b64", "")
                        );
                        all.add(item);
                        if (item.kind == 2) pops.add(item);
                        else normals.add(item);
                    }
                }
                final Set<Integer> before = hadPriorTopology ? new HashSet<>(knownNormalIds) : null;
                final int[] now = new int[normals.size()];
                knownNormalIds.clear();
                for (int i = 0; i < now.length; i++) knownNormalIds.add(now[i] = normals.get(i).windowId);
                if (now.length > 0) hadPriorTopology = true;
                final boolean full = knownNormalIds.contains(FULL_DESKTOP_WINDOW_ID);

                allWindows.clear();
                allWindows.addAll(all);
                normalWindows.clear();
                normalWindows.addAll(normals);
                activePopovers.clear();
                activePopovers.addAll(pops);

                main.post(() -> {
                    int go = PcWindowPick.next(selectedWindowId, now, before, pendingFullDesktop, awaitingAppWindow, autoSelectOnFirstWindow);
                    if (full) pendingFullDesktop = false;
                    if (go == 0) {
                        if (listener != null && PcWindowPick.closed(selectedWindowId, now, before)) listener.onWindowClosed();
                        emitWindows();
                    } else {
                        autoSelectOnFirstWindow = false;
                        selectWindow(go);
                    }
                });
            } else if ("clipboard_sync".equals(type) && clipboardSync && clipboard != null) {
                int kind = obj.optInt("clip_kind", 0);
                String hash = obj.optString("content_hash", "");
                if (kind == 0 && !hash.isEmpty() && !hash.equals(lastClipHash)) {
                    String text = obj.optString("text", "");
                    if (!text.isEmpty()) {
                        lastClipHash = hash;
                        main.post(() -> {
                            try {
                                clipboard.setPrimaryClip(ClipData.newPlainText("DailyPilotPC", text));
                            } catch (Throwable ignored) { }
                        });
                    }
                }
            }
        } catch (Throwable ignored) { }
    }

    @Override
    public void onVideo(int codec, int flags, int windowId, long timestampUs, int width, int height, byte[] data) {
        if (data == null || data.length == 0) return;
        int cur = selectedWindowId;
        if (cur == 0 && windowId != 0) {
            selectedWindowId = windowId;
            cur = windowId;
            final int fw = windowId;
            main.post(() -> {
                emitWindows();
                syncMobileViewport(true, fw);
            });
        }
        if (windowId == cur) {
            if (windowId == FULL_DESKTOP_WINDOW_ID) pendingFullDesktop = false;
            videoDecoder.submitFrame(codec, flags, timestampUs, width, height, data);
        }
    }

    @Override
    public void onAudio(int codec, int flags, int channels, int sampleRate, long timestampUs, byte[] data) {
        if (!audioEnabled) return;
        audioPlayer.submitFrame(codec, flags, channels, sampleRate, timestampUs, data);
    }

    @Override
    public void onStatus(String msg) {
        if (msg == null) return;
        Store.log(app, "OpenUU status: " + msg);
        main.post(() -> {
            if (msg.startsWith("connected to host:")) {
                known = true;
                refused = 0;
                connectEpoch.incrementAndGet();
                cancelConnectTimeout();
                String parsedName = msg.substring("connected to host:".length()).trim();
                int paren = parsedName.indexOf(" (");
                if (paren > 0) parsedName = parsedName.substring(0, paren).trim();
                if (!parsedName.isEmpty()) hostName = parsedName;
                emitState(STATE_CONNECTED, "已连接 " + hostName, false);
                if (handle != 0L) {
                    try { OpenUUNativeBridge.nativeSendAudioControl(handle, audioEnabled, muteHostAudio); } catch (Throwable ignored) { }
                }
                syncStreamQuality(true);
                requestAppList();
                if (pendingFullDesktop) {
                    openFullDesktop();
                }
            } else if (msg.startsWith("connect failed:")) {
                String raw = msg.substring("connect failed:".length()).trim();
                if (state != STATE_CONNECTING) return;
                if (PcRefused.either(raw) && PcRefused.lookup(way)) { refused++; unsure = true; }
                boolean authErr = PcRefused.password(raw, way, known);
                cancelConnectTimeout();
                boolean more;
                synchronized (connectQueue) { more = !connectQueue.isEmpty(); }
                if (!authErr && (more || PcRefused.either(raw) || PcRefused.unreached(raw))) {
                    tryNextCandidate(connectEpoch.get());
                    return;
                }
                resetSession();
                emitState(STATE_ERROR, raw, authErr);
            } else if (msg.contains("disconnected")) {
                if (state == STATE_CONNECTED) {
                    resetSession();
                    emitState(STATE_LOST, "连接已断开", false);
                }
            } else if (state == STATE_CONNECTING) {
                emitState(STATE_CONNECTING, msg, false);
            }
        });
    }

    @Override
    public void onProbeResult(String json) {
        // reserved for future device online probes
    }

    private void decodeIconsAsync(List<RemoteApp> apps) {
        new Thread(() -> {
            for (RemoteApp a : apps) {
                if (a.iconPngB64 == null || a.iconPngB64.isEmpty() || iconCache.containsKey(a.bundleId)) continue;
                try {
                    byte[] raw = Base64.decode(a.iconPngB64, Base64.DEFAULT);
                    Bitmap bmp = BitmapFactory.decodeByteArray(raw, 0, raw.length);
                    if (bmp != null) iconCache.put(a.bundleId, bmp);
                } catch (Throwable ignored) { }
            }
        }, "dp-pc-icons").start();
    }

    private void emitState(int newState, String msg, boolean authRejected) {
        this.state = newState;
        main.post(() -> {
            if (listener != null) listener.onStateChanged(newState, msg, authRejected);
        });
    }

    private void emitWindows() {
        List<WindowItem> list;
        synchronized (normalWindows) {
            list = new ArrayList<>(normalWindows);
        }
        int sel = selectedWindowId;
        main.post(() -> {
            if (listener != null) listener.onWindowsUpdated(list, sel);
        });
    }

    private void postNotice(String text) {
        main.post(() -> {
            if (listener != null) listener.onNotice(text);
        });
    }

    private static String formatLinkLabel(String mode, String transport) {
        if ("tailscale_direct".equals(mode)) return "TS 直连";
        if ("tailscale_relay".equals(mode)) return "TS 中继";
        if ("tailscale_system".equals(transport)) return "Tailscale";
        if ("lan".equals(mode)) return "局域网";
        if ("wan_p2p".equals(mode) || "p2p".equals(mode) || "ipv6".equals(mode)) return "P2P 直连";
        if ("wan_relay".equals(mode) || "relay".equals(mode)) return "中继";
        return "直连";
    }

    private static String sha256Hex(String s) {
        try {
            MessageDigest md = MessageDigest.getInstance("SHA-256");
            byte[] d = md.digest(s.getBytes("UTF-8"));
            StringBuilder sb = new StringBuilder(d.length * 2);
            for (byte b : d) sb.append(String.format(Locale.US, "%02x", b & 0xFF));
            return sb.toString();
        } catch (Throwable t) {
            return String.valueOf(s.hashCode());
        }
    }
}
