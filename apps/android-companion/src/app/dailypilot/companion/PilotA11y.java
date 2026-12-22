package app.dailypilot.companion;

import android.accessibilityservice.AccessibilityService;
import android.accessibilityservice.GestureDescription;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.Path;
import android.graphics.Rect;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.PowerManager;
import android.util.Base64;
import android.util.DisplayMetrics;
import android.view.Display;
import android.view.WindowManager;
import android.view.accessibility.AccessibilityEvent;
import android.view.accessibility.AccessibilityNodeInfo;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicReference;

/**
 * 轻量免 ADB 无障碍操控服务（Android 8.0+ API 26–36 全兼容）。
 * 当无线 ADB 5555 因华为/荣耀拔线或老安卓重启断开时，通过本服务继续提供读界面树、点击、滑动、输入、按键与（Android 11+）截屏。
 */
public class PilotA11y extends AccessibilityService {
    static volatile PilotA11y inst;
    private static final Handler MAIN = new Handler(Looper.getMainLooper());

    @Override protected void onServiceConnected() {
        super.onServiceConnected();
        inst = this;
        cache(this, false);
        Store.log(this, "PilotA11y 无障碍服务已连接");
    }

    /**
     * 系统给读屏结果留的缓存只在读的那一下打开。开着它，系统就要手机上所有 App 把每次滚动、每次内容变化都报过来
     * （哪怕配置里没订阅），别的 App 滑起来会变卡，而我们只在电脑要看屏幕时才读。
     */
    private static void cache(PilotA11y svc, boolean on) {
        if (Build.VERSION.SDK_INT < 33 || svc == null) return;
        try { svc.setCacheEnabled(on); } catch (Throwable ignored) { }
    }

    @Override public void onAccessibilityEvent(AccessibilityEvent event) { }

    @Override public void onInterrupt() { }

    @Override public boolean onUnbind(android.content.Intent intent) {
        if (inst == this) inst = null;
        return super.onUnbind(intent);
    }

    @Override public void onDestroy() {
        if (inst == this) inst = null;
        super.onDestroy();
    }

    static boolean isReady() { return inst != null; }

    /** 读取当前屏幕 UI 树 + 亮屏状态 + 屏幕分辨率；Android 11+ 可选附带 JPEG 截屏（base64）。 */
    static JSONObject look(Context ctx, boolean wantScreenshot) throws Exception {
        PilotA11y svc = inst;
        if (svc == null) {
            return new JSONObject().put("ok", false).put("code", "ERR_A11Y_DISABLED")
                    .put("error", "Daily Pilot 无障碍服务未开启（可在手机设置 → 无障碍 → 已安装服务 → 开启 Daily Pilot，或插线运行一次 daily-pilot phone setup 自动开启）");
        }
        JSONArray nodes = new JSONArray();
        cache(svc, true);
        try {
            AccessibilityNodeInfo root = svc.getRootInActiveWindow();
            if (root != null) {
                collectNodes(root, nodes, 0);
                try { root.recycle(); } catch (Throwable ignored) { }
            }
        } catch (Throwable t) {
            Store.log(ctx, "PilotA11y look 异常 " + t);
        } finally {
            cache(svc, false);
        }

        boolean screenOn = true;
        try {
            PowerManager pm = (PowerManager) ctx.getSystemService(Context.POWER_SERVICE);
            if (pm != null) screenOn = pm.isInteractive();
        } catch (Throwable ignored) { }

        int w = 0, h = 0;
        try {
            WindowManager wm = (WindowManager) ctx.getSystemService(Context.WINDOW_SERVICE);
            if (wm != null) {
                DisplayMetrics dm = new DisplayMetrics();
                @SuppressWarnings("deprecation") Display d = wm.getDefaultDisplay();
                if (d != null) { d.getRealMetrics(dm); w = dm.widthPixels; h = dm.heightPixels; }
            }
        } catch (Throwable ignored) { }

        JSONObject out = new JSONObject()
                .put("ok", true)
                .put("transport", "companion_bridge")
                .put("screen_on", screenOn)
                .put("width", w)
                .put("height", h)
                .put("ui_nodes", nodes);

        if (wantScreenshot && Build.VERSION.SDK_INT >= 30) {
            String b64 = ShotApi30.captureJpegBase64(svc);
            if (b64 != null && !b64.isEmpty()) out.put("screenshot_jpeg_b64", b64);
        }
        return out;
    }

    private static void collectNodes(AccessibilityNodeInfo node, JSONArray out, int depth) {
        if (node == null || depth > 28 || out.length() >= 400) return;
        try {
            String text = node.getText() == null ? "" : node.getText().toString().trim();
            String desc = node.getContentDescription() == null ? "" : node.getContentDescription().toString().trim();
            boolean clickable = node.isClickable();
            boolean editable = node.isEditable();
            if (!text.isEmpty() || !desc.isEmpty() || clickable || editable) {
                Rect r = new Rect();
                node.getBoundsInScreen(r);
                if (r.width() > 0 && r.height() > 0) {
                    JSONObject o = new JSONObject();
                    o.put("text", text);
                    o.put("desc", desc);
                    o.put("cls", node.getClassName() == null ? "" : node.getClassName().toString());
                    o.put("clickable", clickable);
                    o.put("editable", editable);
                    o.put("bounds", new JSONArray().put(r.left).put(r.top).put(r.right).put(r.bottom));
                    o.put("cx", (r.left + r.right) / 2);
                    o.put("cy", (r.top + r.bottom) / 2);
                    out.put(o);
                }
            }
            int cnt = node.getChildCount();
            for (int i = 0; i < cnt; i++) {
                AccessibilityNodeInfo ch = node.getChild(i);
                if (ch != null) {
                    collectNodes(ch, out, depth + 1);
                    try { ch.recycle(); } catch (Throwable ignored) { }
                }
            }
        } catch (Throwable ignored) { }
    }

    static JSONObject tap(int x, int y) throws Exception {
        PilotA11y svc = inst;
        if (svc == null) return errA11y();
        boolean ok = dispatchLine(svc, x, y, x, y, 60);
        return new JSONObject().put("ok", ok).put("transport", "companion_bridge").put("x", x).put("y", y);
    }

    static JSONObject longPress(int x, int y, int ms) throws Exception {
        PilotA11y svc = inst;
        if (svc == null) return errA11y();
        int dur = Math.max(400, Math.min(5000, ms));
        boolean ok = dispatchLine(svc, x, y, x, y, dur);
        return new JSONObject().put("ok", ok).put("transport", "companion_bridge").put("action", "long_press").put("x", x).put("y", y).put("ms", dur);
    }

    static JSONObject tapText(String target) throws Exception {
        PilotA11y svc = inst;
        if (svc == null) return errA11y();
        if (target == null || target.trim().isEmpty()) return new JSONObject().put("ok", false).put("error", "target text is empty");
        AccessibilityNodeInfo root = svc.getRootInActiveWindow();
        if (root == null) { cache(svc, false); return new JSONObject().put("ok", false).put("error", "无法获取当前界面窗口（可能已锁屏）"); }
        try {
            List<AccessibilityNodeInfo> matches = new ArrayList<>();
            findTextNodes(root, target.trim().toLowerCase(java.util.Locale.ROOT), matches, 0);
            if (matches.isEmpty()) {
                return new JSONObject().put("ok", false).put("error", "当前界面未找到包含「" + target + "」的控件");
            }
            AccessibilityNodeInfo best = matches.get(0);
            Rect r = new Rect();
            best.getBoundsInScreen(r);
            int cx = (r.left + r.right) / 2, cy = (r.top + r.bottom) / 2;
            boolean ok = dispatchLine(svc, cx, cy, cx, cy, 60);
            for (AccessibilityNodeInfo m : matches) { try { m.recycle(); } catch (Throwable ignored) { } }
            return new JSONObject().put("ok", ok).put("transport", "companion_bridge").put("matched_text", target).put("x", cx).put("y", cy);
        } finally {
            try { root.recycle(); } catch (Throwable ignored) { }
            cache(svc, false);
        }
    }

    private static void findTextNodes(AccessibilityNodeInfo node, String low, List<AccessibilityNodeInfo> out, int depth) {
        if (node == null || depth > 28 || out.size() >= 10) return;
        try {
            String t = node.getText() == null ? "" : node.getText().toString().toLowerCase(java.util.Locale.ROOT);
            String d = node.getContentDescription() == null ? "" : node.getContentDescription().toString().toLowerCase(java.util.Locale.ROOT);
            if ((!t.isEmpty() && t.contains(low)) || (!d.isEmpty() && d.contains(low))) {
                Rect r = new Rect();
                node.getBoundsInScreen(r);
                if (r.width() > 0 && r.height() > 0) {
                    out.add(AccessibilityNodeInfo.obtain(node));
                }
            }
            int cnt = node.getChildCount();
            for (int i = 0; i < cnt; i++) {
                AccessibilityNodeInfo ch = node.getChild(i);
                if (ch != null) {
                    findTextNodes(ch, low, out, depth + 1);
                    try { ch.recycle(); } catch (Throwable ignored) { }
                }
            }
        } catch (Throwable ignored) { }
    }

    static JSONObject swipe(int x1, int y1, int x2, int y2, int ms) throws Exception {
        PilotA11y svc = inst;
        if (svc == null) return errA11y();
        int dur = Math.max(80, Math.min(3000, ms));
        boolean ok = dispatchLine(svc, x1, y1, x2, y2, dur);
        return new JSONObject().put("ok", ok).put("transport", "companion_bridge");
    }

    static JSONObject typeText(Context ctx, String text) throws Exception {
        PilotA11y svc = inst;
        if (svc == null) return errA11y();
        final String want = text == null ? "" : text;
        Bundle args = new Bundle();
        args.putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, want);
        String error = "";
        // A web page only begins to tell about its text boxes when it is asked for the first time: give it a moment.
        for (long until = android.os.SystemClock.uptimeMillis() + 2500; ; Thread.sleep(200)) {
            boolean last = android.os.SystemClock.uptimeMillis() >= until, ok = false;
            AccessibilityNodeInfo root = svc.getRootInActiveWindow(), target = null;
            try {
                if (root != null) target = root.findFocus(AccessibilityNodeInfo.FOCUS_INPUT);
                if (root != null && (target == null || !target.isEditable())) {
                    AccessibilityNodeInfo box = findFirstEditable(root, 0);
                    if (box != null) target = box;
                }
                if (target != null) {
                    if (!target.isFocused()) target.performAction(AccessibilityNodeInfo.ACTION_CLICK);   // 没点进去的框，网页会说收下了、其实没收
                    String was = String.valueOf(target.getText());
                    ok = target.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, args);
                    if (!ok && last) ok = paste(ctx, target, want);
                    if (ok && !target.isPassword() && !was.equals(want)) {
                        Thread.sleep(120);
                        ok = !target.refresh() || !was.equals(String.valueOf(target.getText()));
                    }
                }
                error = root == null ? "无法获取当前界面窗口" : target == null ? "当前界面未找到可输入的焦点框，请先点击输入框" : "输入框没有收下文字";
            } finally {
                try { if (target != null) target.recycle(); } catch (Throwable ignored) { }
                try { if (root != null) root.recycle(); } catch (Throwable ignored) { }
                cache(svc, false);
            }
            if (ok) return new JSONObject().put("ok", true).put("transport", "companion_bridge").put("text", text);
            if (last) return new JSONObject().put("ok", false).put("error", error);
        }
    }

    private static boolean paste(Context ctx, AccessibilityNodeInfo target, final String text) throws InterruptedException {
        final CountDownLatch latch = new CountDownLatch(1);
        MAIN.post(() -> {
            try {
                ClipboardManager cm = (ClipboardManager) ctx.getSystemService(Context.CLIPBOARD_SERVICE);
                if (cm != null) cm.setPrimaryClip(ClipData.newPlainText("dp", text));
            } catch (Throwable ignored) { }
            latch.countDown();
        });
        latch.await(1500, TimeUnit.MILLISECONDS);
        return target.performAction(AccessibilityNodeInfo.ACTION_PASTE);
    }

    private static AccessibilityNodeInfo findFirstEditable(AccessibilityNodeInfo node, int depth) {
        if (node == null || depth > 24) return null;
        if (node.isEditable() && node.isVisibleToUser()) return AccessibilityNodeInfo.obtain(node);
        int cnt = node.getChildCount();
        for (int i = 0; i < cnt; i++) {
            AccessibilityNodeInfo ch = node.getChild(i);
            if (ch != null) {
                AccessibilityNodeInfo found = findFirstEditable(ch, depth + 1);
                try { ch.recycle(); } catch (Throwable ignored) { }
                if (found != null) return found;
            }
        }
        return null;
    }

    static JSONObject pressKey(String key) throws Exception {
        PilotA11y svc = inst;
        if (svc == null) return errA11y();
        String k = key == null ? "" : key.trim().toLowerCase(java.util.Locale.ROOT);
        if ("wakeup".equals(k) || "wake".equals(k)) {
            boolean woke = wakeScreen(svc);
            return new JSONObject().put("ok", woke).put("transport", "companion_bridge").put("key", "wakeup");
        }
        int action;
        switch (k) {
            case "home": action = GLOBAL_ACTION_HOME; break;
            case "back": action = GLOBAL_ACTION_BACK; break;
            case "recents": case "recent": action = GLOBAL_ACTION_RECENTS; break;
            case "notifications": case "notif": action = GLOBAL_ACTION_NOTIFICATIONS; break;
            case "power":
                if (Build.VERSION.SDK_INT >= 28) action = GLOBAL_ACTION_LOCK_SCREEN;
                else action = GLOBAL_ACTION_POWER_DIALOG;
                break;
            default:
                return new JSONObject().put("ok", false).put("error", "免 ADB 无障碍通道不支持按键：" + key + "（支持 wakeup/home/back/recents/notifications/power）");
        }
        boolean ok = svc.performGlobalAction(action);
        return new JSONObject().put("ok", ok).put("transport", "companion_bridge").put("key", k);
    }

    @SuppressWarnings("deprecation")
    private static boolean wakeScreen(Context ctx) {
        try {
            PowerManager pm = (PowerManager) ctx.getSystemService(Context.POWER_SERVICE);
            if (pm == null) return false;
            if (pm.isInteractive()) return true;
            PowerManager.WakeLock wl = pm.newWakeLock(
                    PowerManager.FULL_WAKE_LOCK | PowerManager.ACQUIRE_CAUSES_WAKEUP | PowerManager.ON_AFTER_RELEASE,
                    "dailypilot:wakeup");
            wl.acquire(3000);
            try { Thread.sleep(250); } catch (InterruptedException ignored) { }
            if (wl.isHeld()) wl.release();
            return true;
        } catch (Throwable t) {
            return false;
        }
    }

    private static boolean dispatchLine(final PilotA11y svc, int x1, int y1, int x2, int y2, int durationMs) {
        final CountDownLatch latch = new CountDownLatch(1);
        final AtomicBoolean result = new AtomicBoolean(false);
        MAIN.post(() -> {
            try {
                Path path = new Path();
                path.moveTo(x1, y1);
                if (x1 != x2 || y1 != y2) path.lineTo(x2, y2);
                GestureDescription gd = new GestureDescription.Builder()
                        .addStroke(new GestureDescription.StrokeDescription(path, 0, durationMs))
                        .build();
                boolean dispatched = svc.dispatchGesture(gd, new GestureResultCallback() {
                    @Override public void onCompleted(GestureDescription gestureDescription) {
                        result.set(true);
                        latch.countDown();
                    }
                    @Override public void onCancelled(GestureDescription gestureDescription) {
                        result.set(false);
                        latch.countDown();
                    }
                }, MAIN);
                if (!dispatched) latch.countDown();
            } catch (Throwable t) {
                latch.countDown();
            }
        });
        try { latch.await(Math.max(2000, durationMs + 1500), TimeUnit.MILLISECONDS); } catch (InterruptedException ignored) { }
        return result.get();
    }

    private static JSONObject errA11y() throws Exception {
        return new JSONObject().put("ok", false).put("code", "ERR_A11Y_DISABLED")
                .put("error", "Daily Pilot 无障碍服务未开启，请先在手机开启无障碍权限或插线运行一次 daily-pilot phone setup");
    }

    /** Android 11+ (API 30+) 免弹窗无障碍截屏（隔离在独立静态类，避免低版本类校验崩溃）。 */
    private static final class ShotApi30 {
        private static final java.util.concurrent.ExecutorService SHOT = Executors.newSingleThreadExecutor();

        static String captureJpegBase64(AccessibilityService svc) {
            if (Build.VERSION.SDK_INT < 30) return null;
            final CountDownLatch latch = new CountDownLatch(1);
            final AtomicReference<String> ref = new AtomicReference<>(null);
            try {
                svc.takeScreenshot(Display.DEFAULT_DISPLAY, SHOT,
                        new TakeScreenshotCallback() {
                            @Override public void onSuccess(ScreenshotResult res) {
                                if (Build.VERSION.SDK_INT < 30) { latch.countDown(); return; }
                                try {
                                    Bitmap hw = Bitmap.wrapHardwareBuffer(res.getHardwareBuffer(), res.getColorSpace());
                                    if (hw != null) {
                                        Bitmap soft = hw.copy(Bitmap.Config.ARGB_8888, false);
                                        hw.recycle();
                                        if (soft != null) {
                                            ByteArrayOutputStream bos = new ByteArrayOutputStream();
                                            soft.compress(Bitmap.CompressFormat.JPEG, 78, bos);
                                            soft.recycle();
                                            ref.set(Base64.encodeToString(bos.toByteArray(), Base64.NO_WRAP));
                                        }
                                    }
                                    try { res.getHardwareBuffer().close(); } catch (Throwable ignored) { }
                                } catch (Throwable ignored) { }
                                latch.countDown();
                            }
                            @Override public void onFailure(int errorCode) {
                                latch.countDown();
                            }
                        });
                latch.await(4000, TimeUnit.MILLISECONDS);
            } catch (Throwable ignored) { }
            return ref.get();
        }
    }
}
