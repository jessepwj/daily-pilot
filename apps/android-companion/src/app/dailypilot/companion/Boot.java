package app.dailypilot.companion;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

import org.json.JSONArray;
import org.json.JSONObject;

/**
 * 开机或覆盖安装后自己拉起服务；另起一个后台线程 3 秒后跑一次自检（SelfTest），结果摘要写 glasscam.log 一行和 Timeline app/selftest。
 * 刚开机时服务的第一轮还没跑完，闹钟链、通知监听这类会暂时报问题，所以有问题时 30 秒后再复查一次，以复查为准（两次都记）。
 */
public class Boot extends BroadcastReceiver {
    @Override public void onReceive(Context c, Intent i) {
        final Context app = c.getApplicationContext() != null ? c.getApplicationContext() : c;
        final String act = i == null ? null : i.getAction();
        if (act != null && !Intent.ACTION_BOOT_COMPLETED.equals(act) && !Intent.ACTION_MY_PACKAGE_REPLACED.equals(act)) {
            return;
        }
        final String why = Intent.ACTION_MY_PACKAGE_REPLACED.equals(act) ? "update" : "boot";
        try { c.startForegroundService(new Intent(c, CamService.class).setAction("boot")); }
        catch (Exception e) { Store.log(c, "开机拉起失败 " + e); }
        Migrate.run(app);                                          // 升级后只做一次的调整（见 Migrate）
        if (why.equals("update")) { Updater.afterReplaced(app); SelfUpdate.afterReplaced(app); }     // 自己装自己的新版之后：记「已装好」、撤通知、清推过来的 apk；自更新记一笔
        // 前台服务刚起，进程不会被回收；线程是守护线程，不阻止进程退出
        Thread t = new Thread(new Runnable() {
            @Override public void run() {
                try {
                    Thread.sleep(3000);
                    JSONObject r = selftest(app, why);
                    if (r != null && r.optInt("red", 0) + r.optInt("yellow", 0) > 0) {
                        Thread.sleep(30_000);
                        selftest(app, why + "+30s");
                    }
                } catch (Throwable e) {
                    Store.log(app, "开机自检失败 " + e);
                }
            }
        }, "gc-boot-selftest");
        t.setDaemon(true);
        t.start();
    }

    private static JSONObject selftest(Context app, String when) {
        JSONObject r = SelfTest.run(app);
        try {
            JSONArray pr = r.optJSONArray("problems");
            JSONArray ids = new JSONArray();
            StringBuilder sb = new StringBuilder();
            int n = pr == null ? 0 : pr.length();
            for (int k = 0; k < n; k++) {
                JSONObject p = pr.optJSONObject(k);
                if (p == null) continue;
                ids.put(p.optString("id"));
                if (sb.length() > 0) sb.append(',');
                sb.append(p.optString("id"));
            }
            int red = r.optInt("red", 0), yellow = r.optInt("yellow", 0);
            Store.log(app, "自检(" + when + ") 灯=" + r.optString("light") + " 红" + red + " 黄" + yellow + (sb.length() > 0 ? " [" + sb + "]" : ""));
            Timeline.add(app, "app", "selftest", Report.jo("when", when, "light", r.optString("light"), "red", red, "yellow", yellow, "problems", ids,
                    "reason", r.optString("light_reason")));
        } catch (Throwable e) {
            Store.log(app, "自检摘要写入失败 " + e);
        }
        return r;
    }
}
