package app.dailypilot.companion;

import android.content.Context;
import android.content.pm.PackageInfo;
import android.os.Build;

import org.json.JSONObject;

import java.io.File;
import java.io.FileInputStream;

/**
 * 升级时只做一次的调整。做过就在内部目录留一个空文件当记号（两个进程都看得见，SharedPreferences 跨进程不可靠）。
 *
 * 1.5.0：聊天应用的通知开始能记「谁发来的、每条消息开头的一行」。新装的人缺省开，装之前会当面说明；从旧版本升上来的人，
 * 当初听到的是「微信只记条数、不记内容」，所以替他把开关明确写成关：升级前后记的东西一样，想开自己到设置里开。
 *
 * 写配置只在主进程做（通知监听在 :notif 进程，两边同时改写同一个文件会撞）。通知进程在主进程写完之前用
 * {@link #countOnlyForNow} 先按关算，不会抢在前面多记。
 */
final class Migrate {
    private static final String MARK = "migrated_chat_preview_1_5";
    private static volatile boolean done;

    private Migrate() { }

    /** 可以随便多调：做过之后只是读一个内存里的标记。不是主进程、或配置此刻读不了（正在被写）就什么都不做，下次再来。 */
    static void run(Context c) {
        if (done) return;
        synchronized (Migrate.class) {
            if (done) return;
            Context app = c.getApplicationContext() != null ? c.getApplicationContext() : c;
            try {
                if (!mainProcess(app)) return;
                File mark = new File(app.getFilesDir(), MARK);
                if (!mark.exists()) {
                    if (upgraded(app)) {
                        JSONObject cfg = ConfigWatch.readConfig(app);
                        if (cfg == null) return;
                        JSONObject nc = cfg.optJSONObject("mod_notif_cfg");
                        if (nc == null || !nc.has("chat_preview")) {         // 本人没选过：保持原来的做法
                            JSONObject next = nc == null ? new JSONObject() : new JSONObject(nc.toString());
                            next.put("chat_preview", false);
                            ConfigWatch.patchConfig(app, new JSONObject().put("mod_notif_cfg", next), "app", null);
                            Store.log(app, "升级：聊天通知保持只记条数（想记谁发的和每条开头一行，到设置里开）");
                        }
                    }
                    mark.createNewFile();
                }
                done = true;
            } catch (Throwable t) {
                Store.log(app, "升级调整没做成 " + t);
            }
        }
    }

    /** 通知进程用：配置里还没写明这个开关、而这又是一次还没调整完的升级 → 先只记条数。只读，不写任何东西。 */
    static boolean countOnlyForNow(Context c) {
        try {
            Context app = c.getApplicationContext() != null ? c.getApplicationContext() : c;
            return !new File(app.getFilesDir(), MARK).exists() && upgraded(app);
        } catch (Throwable t) {
            return true;      // 判断不了：宁可少记
        }
    }

    /** 被覆盖安装过（不是第一次装上就一直用到现在）。两个时刻差一分钟以内算同一次安装：有的系统新装时这两个值会差几毫秒。 */
    private static boolean upgraded(Context app) throws Exception {
        PackageInfo pi = app.getPackageManager().getPackageInfo(app.getPackageName(), 0);
        return Math.abs(pi.lastUpdateTime - pi.firstInstallTime) > 60_000L;
    }

    /**
     * 「全部恢复默认」这类整批操作不动「聊天通知记不记内容」：那是本人选的（或升级时替他保留的）。
     * patch 要把 mod_notif_cfg 整个删掉、而现在的配置里写明了 chat_preview 时，改成只留下这一项。
     * 点名恢复这一项（mod_notif_cfg.chat_preview）不走这里，照常恢复缺省。
     */
    static void keepChatChoice(JSONObject cur, JSONObject patch) {
        try {
            JSONObject nc = cur == null ? null : cur.optJSONObject("mod_notif_cfg");
            if (nc == null || !nc.has("chat_preview")) return;
            if (patch.has("mod_notif_cfg") && patch.isNull("mod_notif_cfg")) {
                patch.put("mod_notif_cfg", new JSONObject().put("chat_preview", nc.get("chat_preview")));
            }
        } catch (Throwable ignored) { }
    }

    private static boolean mainProcess(Context app) {
        try {
            String name;
            if (Build.VERSION.SDK_INT >= 28) {
                name = android.app.Application.getProcessName();
            } else {
                byte[] b = new byte[256];
                int n;
                try (FileInputStream in = new FileInputStream("/proc/self/cmdline")) { n = in.read(b); }
                int end = 0;
                while (end < n && b[end] != 0) end++;
                name = new String(b, 0, end, "UTF-8");
            }
            return app.getPackageName().equals(name);
        } catch (Throwable t) {
            return true;
        }
    }
}
