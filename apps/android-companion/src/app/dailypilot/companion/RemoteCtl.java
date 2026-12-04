package app.dailypilot.companion;

import android.content.Context;
import android.net.ConnectivityManager;
import android.net.NetworkCapabilities;
import android.provider.Settings;

import java.net.InetSocketAddress;
import java.net.Socket;

/**
 * 电脑远程控制手机靠 adb 的 5555 端口；手机重启或没电关机后这个端口会丢（系统规定，App 自己打不开）。
 * 这里只做两件事：看 5555 还在不在，丢了就让本人点按钮打开「无线调试」，剩下的由 Mac 的 scripts/adb_restore.py 接手
 * （扫到无线调试端口 → adb tcpip 5555 → 再把无线调试关掉）。
 * 需要 WRITE_SECURE_SETTINGS（只能用 adb 授一次：pm grant，deploy.sh 已带）；无线调试要连着 Wi-Fi 才能开，开机后第一次在这个网络上
 * 系统会弹「要允许通过此网络进行无线调试吗」，勾「始终允许」后以后不再弹。
 */
final class RemoteCtl {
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
        try { return Settings.Global.getInt(ctx.getContentResolver(), "adb_wifi_enabled", 0) == 1; } catch (Throwable t) { return false; }
    }

    /** 点「恢复远程控制」：打开无线调试。返回给界面显示的一句话。后台线程调用。 */
    static String restore(Context ctx) {
        if (!wifiOn(ctx)) return "没连 Wi-Fi：无线调试只能在 Wi-Fi 下开，先连上家里的 Wi-Fi 再点";
        try {
            Settings.Global.putInt(ctx.getContentResolver(), "adb_wifi_enabled", 1);
        } catch (SecurityException e) {
            Store.log(ctx, "远程控制恢复失败：没有修改安全设置权限");
            return "没有权限：要在电脑上用 USB 授一次（deploy.sh 里的 WRITE_SECURE_SETTINGS）";
        } catch (Throwable t) {
            Store.log(ctx, "远程控制恢复失败 " + t);
            return "打开无线调试失败：" + t.getClass().getSimpleName();
        }
        // 开关写进去后系统可能立刻弹「允许通过此网络调试」，等一下看是否真的开了
        try { Thread.sleep(2500); } catch (InterruptedException ignored) { }
        if (debugOn(ctx)) {
            Store.log(ctx, "远程控制：已打开无线调试，等电脑接手");
            return "已打开无线调试，电脑会在 3 分钟内接手，好了这里会自己消失";
        }
        return "系统在等你确认：请点弹出的「要允许通过此网络进行无线调试吗」→ 确定（勾「始终允许」）";
    }
}
