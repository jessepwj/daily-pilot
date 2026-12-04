package app.dailypilot.companion;

import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.service.notification.NotificationListenerService;

import org.json.JSONArray;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;

/**
 * 自修复（MODULES2.md G）：只做 App 自己能做的四件事，每次都写 Timeline app/fix。
 *   restart_service   stopService 再 startForegroundService(CamService,"fix")；失败退回发 Tick 广播
 *   reschedule_alarm  发 Tick 广播：服务当场醒一轮并重新定下一个闹钟（服务死了也会被拉起来）
 *   rebind_notif      请求系统重新绑定通知监听（:notif 进程）；系统通知使用权没授权时无效，要 Mac 执行 fix_adb
 *   restart_modules   ModHost.restartAll：所有模块 stop 再 start（重读配置、重新注册监听/任务）
 * 需要 adb 才能修的（权限、appops、白名单）在 SelfTest 的 fix_adb 里，由 Mac 的 app.py fix 去执行。
 */
final class Fix {
    private Fix() { }

    static final String[] IDS = {"restart_service", "reschedule_alarm", "rebind_notif", "restart_modules"};

    static JSONObject run(Context ctx, String id) { return run(ctx, id, "app"); }

    /** by：谁触发的（adb|app|boot），记进时间轴。返回 {ok, id, note}。 */
    static JSONObject run(Context ctx, String id, String by) {
        Context c = ctx.getApplicationContext() != null ? ctx.getApplicationContext() : ctx;
        boolean ok = false;
        String note;
        try {
            switch (id == null ? "" : id) {
                case "restart_service": {
                    boolean stopped = c.stopService(new Intent(c, CamService.class));
                    try {
                        c.startForegroundService(new Intent(c, CamService.class).setAction("fix"));
                        ok = true;
                        note = "已请求重启后台服务（" + (stopped ? "旧的已停" : "旧的本来就没在跑") + "），几秒内会重新跑一轮";
                    } catch (Throwable t) {
                        Store.log(c, "Fix restart_service 启动失败，退回 Tick：" + t);
                        c.sendBroadcast(new Intent(c, Tick.class));
                        ok = true;
                        note = "服务已停，直接启动被系统拒了（" + t.getClass().getSimpleName() + "），已改发 Tick 广播让它醒来";
                    }
                    break;
                }
                case "reschedule_alarm": {
                    c.sendBroadcast(new Intent(c, Tick.class));
                    ok = true;
                    note = "已发 Tick 广播：服务现在会醒一轮并重新定下一个闹钟";
                    break;
                }
                case "rebind_notif": {
                    if (!SelfTest.listenerGranted(c)) {
                        note = "通知监听没有系统授权，重绑没用；需要电脑执行：cmd notification allow_listener " + Report.PKG + "/" + Report.PKG + ".Notif";
                    } else {
                        NotificationListenerService.requestRebind(new ComponentName(c, Notif.class));
                        ok = true;
                        note = "已请求系统重新绑定通知监听，几秒后看 health/notif.json 的 connected";
                    }
                    break;
                }
                case "restart_modules": {
                    ModHost.restartAll(c);
                    ok = true;
                    note = "已重启全部模块（stop 再 start，重读配置）";
                    break;
                }
                default:
                    note = "不认识的修复项：" + id + "，可用：restart_service reschedule_alarm rebind_notif restart_modules";
            }
        } catch (Throwable t) {
            note = "修复出错：" + t;
        }
        try { Timeline.add(c, "app", "fix", Report.jo("id", id, "ok", ok, "note", note, "by", by)); } catch (Throwable ignored) { }
        Store.log(c, "自修复 " + id + " ok=" + ok + " " + note);
        return Report.jo("ok", ok, "id", id, "note", note);
    }

    /**
     * 按 SelfTest 的问题里的 fix_app 去重后依次执行。重启服务会连带重启模块和重排闹钟，所以出现 restart_service 时
     * 不再单独跑 restart_modules / reschedule_alarm。顺序：restart_modules → rebind_notif → reschedule_alarm → restart_service（最重的放最后）。
     * 返回 {ok, light_before, problems_before, ran:[{ok,id,note}], need_adb:[{id,cmd}], note}。
     */
    static JSONObject runAll(Context ctx) { return runAll(ctx, "app"); }

    static JSONObject runAll(Context ctx, String by) {
        JSONObject st = SelfTest.run(ctx);
        JSONArray problems = st.optJSONArray("problems");
        Set<String> want = new LinkedHashSet<>();
        JSONArray needAdb = new JSONArray();
        Set<String> seenCmd = new LinkedHashSet<>();
        int n = problems == null ? 0 : problems.length();
        for (int i = 0; i < n; i++) {
            JSONObject p = problems.optJSONObject(i);
            if (p == null) continue;
            String fa = p.isNull("fix_app") ? "" : p.optString("fix_app", "");
            if (!fa.isEmpty()) want.add(fa);
            String cmd = p.isNull("fix_adb") ? "" : p.optString("fix_adb", "");
            if (!cmd.isEmpty() && seenCmd.add(cmd)) needAdb.put(Report.jo("id", p.optString("id"), "cmd", cmd));
        }
        List<String> order = new ArrayList<>();
        if (want.contains("restart_service")) {
            if (want.contains("rebind_notif")) order.add("rebind_notif");
            order.add("restart_service");
        } else {
            for (String id : new String[]{"restart_modules", "rebind_notif", "reschedule_alarm"}) if (want.contains(id)) order.add(id);
        }
        JSONArray ran = new JSONArray();
        boolean allOk = true;
        for (String id : order) {
            JSONObject r = run(ctx, id, by);
            ran.put(r);
            if (!r.optBoolean("ok", false)) allOk = false;
        }
        String note;
        if (order.isEmpty()) note = needAdb.length() == 0 ? "没有 App 内能修的问题" : "没有 App 内能修的问题；有 " + needAdb.length() + " 项要电脑经 adb 执行（need_adb）";
        else note = "已执行 " + order.size() + " 项 App 内修复" + (needAdb.length() > 0 ? "；另有 " + needAdb.length() + " 项要电脑经 adb 执行（need_adb）" : "") + "。服务重新跑一轮后再 selftest 确认";
        return Report.jo("ok", allOk, "light_before", st.optString("light", ""), "problems_before", n, "ran", ran, "need_adb", needAdb, "note", note);
    }
}
