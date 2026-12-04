package app.dailypilot.companion;

import android.content.Context;
import android.net.ConnectivityManager;
import android.net.NetworkCapabilities;
import android.os.Build;
import android.provider.Settings;

import java.net.InetSocketAddress;
import java.net.Socket;
import java.util.concurrent.atomic.AtomicBoolean;

/**
 * 电脑远程控制手机靠 adb 的 5555 端口；手机重启或没电关机后这个端口会丢（系统规定，App 自己打不开）。
 * 这里做两件事（Android 11 / API 30+ 支持无线调试自动恢复）：
 * 1) 后台看护（Care.tick）发现 5555 丢了且连着 Wi-Fi 时，自动打开「无线调试」，由电脑端 daily-pilot 接手
 *    （扫到无线调试端口 → adb tcpip 5555 → 再把无线调试关掉）；
 * 2) 首页状态页也保留红卡片与按钮，作为状态展示与手动立即重试入口。
 * 需要 WRITE_SECURE_SETTINGS（首次安装时由电脑经 adb pm grant 自动授予）。
 */
final class RemoteCtl {
    private static final AtomicBoolean AUTO_BUSY = new AtomicBoolean(false);
    private static volatile long lastAutoTryMs = 0L;
    private static volatile long autoCooldownMs = 5 * 60_000L;
    private static volatile long lastErrLogMs = 0L;

    private RemoteCtl() { }

    /** 5555 是否在监听（本机回环能连上就是在）。后台线程调用。 */
    static boolean tcpOk() {
        Socket s = new Socket();
        try {
            s.connect(new InetSocketAddress("127.0.0.1", 5555), 800);
            return true;
        } catch (Throwable t) {
            return false;
        } finally {
            try { s.close(); } catch (Throwable ignored) { }
        }
    }

    static boolean wifiOn(Context ctx) {
        try {
            ConnectivityManager cm = (ConnectivityManager) ctx.getSystemService(Context.CONNECTIVITY_SERVICE);
            NetworkCapabilities nc = cm.getNetworkCapabilities(cm.getActiveNetwork());
            return nc != null && nc.hasTransport(NetworkCapabilities.TRANSPORT_WIFI);
        } catch (Throwable t) {
            return false;
        }
    }

    static boolean debugOn(Context ctx) {
        if (Build.VERSION.SDK_INT < 30) return false;
        try { return Settings.Global.getInt(ctx.getContentResolver(), "adb_wifi_enabled", 0) == 1; } catch (Throwable t) { return false; }
    }

    /** 点「恢复远程控制」：打开无线调试。返回给界面显示的一句话。后台线程调用。 */
    static String restore(Context ctx) {
        if (Build.VERSION.SDK_INT < 30) return "当前为 Android 10 及以下系统，重启后需插一次 USB 线恢复无线控制";
        if (!wifiOn(ctx)) return "没连 Wi-Fi：无线调试只能在 Wi-Fi 下开，先连上 Wi-Fi 再点";
        try {
            Settings.Global.putInt(ctx.getContentResolver(), "adb_wifi_enabled", 1);
        } catch (SecurityException e) {
            Store.log(ctx, "远程控制恢复失败：没有修改安全设置权限");
            return "没有权限：请在电脑插线运行一次 daily-pilot phone grant 授予 WRITE_SECURE_SETTINGS";
        } catch (Throwable t) {
            Store.log(ctx, "远程控制恢复失败 " + t);
            return "打开无线调试失败：" + t.getClass().getSimpleName();
        }
        try { Thread.sleep(2500); } catch (InterruptedException ignored) { }
        if (debugOn(ctx)) {
            Store.log(ctx, "远程控制：已打开无线调试，等电脑接手");
            return "已打开无线调试，电脑很快会自动接手恢复，好了这里会自己消失";
        }
        return "系统在等你确认：请点弹出的「要允许通过此网络进行无线调试吗」→ 确定（勾「始终允许」）";
    }

    /**
     * 后台自动检查并恢复：在 Care.tick() 里调用，不阻塞主循环。
     * Android < 11、或 5555 在监听、或已开无线调试、或没连 Wi-Fi、或处于冷却期时直接跳过。
     */
    static void autoRestoreAsync(Context ctx, long now) {
        if (Build.VERSION.SDK_INT < 30) return;
        if (now - lastAutoTryMs < autoCooldownMs) return;
        if (!AUTO_BUSY.compareAndSet(false, true)) return;
        final Context app = ctx.getApplicationContext();
        Thread t = new Thread(new Runnable() {
            @Override public void run() {
                try {
                    autoRestoreSync(app);
                } catch (Throwable ignored) {
                } finally {
                    AUTO_BUSY.set(false);
                }
            }
        }, "dp-remote-restore");
        t.setDaemon(true);
        t.start();
    }

    private static void autoRestoreSync(Context ctx) {
        long now = System.currentTimeMillis();
        if (now - lastAutoTryMs < autoCooldownMs) return;
        if (tcpOk()) {
            autoCooldownMs = 5 * 60_000L;
            return;
        }
        if (debugOn(ctx)) {
            autoCooldownMs = 5 * 60_000L;
            return;
        }
        if (!wifiOn(ctx)) return;

        lastAutoTryMs = now;
        try {
            Settings.Global.putInt(ctx.getContentResolver(), "adb_wifi_enabled", 1);
        } catch (SecurityException e) {
            autoCooldownMs = 30 * 60_000L;
            if (now - lastErrLogMs > 60 * 60_000L) {
                lastErrLogMs = now;
                Store.log(ctx, "远程控制自动恢复失败：没有修改安全设置权限");
            }
            return;
        } catch (Throwable t) {
            autoCooldownMs = 15 * 60_000L;
            if (now - lastErrLogMs > 60 * 60_000L) {
                lastErrLogMs = now;
                Store.log(ctx, "远程控制自动恢复失败 " + t);
            }
            return;
        }
        try { Thread.sleep(2500); } catch (InterruptedException ignored) { }
        if (debugOn(ctx)) {
            autoCooldownMs = 5 * 60_000L;
            Store.log(ctx, "远程控制：检测到 5555 断开，已自动打开无线调试，等电脑接手");
        } else {
            autoCooldownMs = 15 * 60_000L;
            if (now - lastErrLogMs > 30 * 60_000L) {
                lastErrLogMs = now;
                Store.log(ctx, "远程控制：已尝试自动打开无线调试，等待系统确认（新 Wi-Fi 需点一次始终允许）");
            }
        }
    }
}
