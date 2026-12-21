package app.dailypilot.companion;

import android.app.AlarmManager;
import android.app.AppOpsManager;
import android.app.NotificationManager;
import android.app.job.JobScheduler;
import android.content.ComponentName;
import android.content.Context;
import android.content.pm.PackageManager;
import android.os.PowerManager;
import android.os.Process;
import android.provider.Settings;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.File;
import java.util.ArrayList;
import java.util.Iterator;
import java.util.List;

/**
 * 自检（MODULES2.md G）：逐项检查并给出一句人话的问题与修法。
 * 问题 = {id, level(red|yellow), module, text, fix_app, fix_adb[, hint]}：
 *   fix_app  App 自己能修的（Fix.run 的 id：restart_service|reschedule_alarm|rebind_notif|restart_modules）
 *   fix_adb  Mac 经 `adb shell` 一条命令能修的（权限、appops、白名单）
 *   hint     给 AI 看的补充做法（比如 app.py reset 某个键），没有就省略
 * Report.build 的 problems/light 就来自 evaluate()，所以首页、selftest、Alerts 看到的是同一份。
 * App 内查不了的（MIUI 自启动等）写进 unchecked，不乱报。
 */
final class SelfTest {
    private SelfTest() { }

    static final String PKG = Report.PKG;
    static final long MIN = Report.MIN, HOUR = Report.HOUR;

    static final class Res {
        final JSONArray problems = new JSONArray(), checks = new JSONArray(), unchecked = new JSONArray();
        int red, yellow;

        String light() { return red > 0 ? "red" : yellow > 0 ? "yellow" : "green"; }

        String reason() {
            String first = null;
            try {
                for (int i = 0; i < problems.length(); i++) {
                    JSONObject p = problems.getJSONObject(i);
                    if ("red".equals(p.optString("level"))) return p.optString("text");
                    if (first == null) first = p.optString("text");
                }
            } catch (Throwable ignored) { }
            return first != null ? first : "正常";
        }

        /** 红的在前，同级保持检查顺序。 */
        JSONArray sortedProblems() {
            JSONArray out = new JSONArray();
            try {
                for (int pass = 0; pass < 2; pass++) {
                    String want = pass == 0 ? "red" : "yellow";
                    for (int i = 0; i < problems.length(); i++) {
                        JSONObject p = problems.getJSONObject(i);
                        if (want.equals(p.optString("level"))) out.put(p);
                    }
                }
            } catch (Throwable ignored) { }
            return out;
        }

        void ok(String id, String text) { checks.put(Report.jo("id", id, "ok", true, "text", text)); }

        void bad(String id, String level, String module, String text, String fixApp, String fixAdb, String hint) {
            JSONObject p = Report.jo("id", id, "level", level, "module", module, "text", text, "fix_app", fixApp, "fix_adb", fixAdb);
            if (hint != null) Report.add(p, "hint", hint);
            problems.put(p);
            if ("red".equals(level)) red++; else yellow++;
            checks.put(Report.jo("id", id, "ok", false, "text", text));
        }

        void unchecked(String id, String text) { unchecked.put(Report.jo("id", id, "text", text)); }
    }

    // =====================================================================
    // 对外
    // =====================================================================

    /** 完整自检。返回 {ok(是否一个问题都没有), light, light_reason, red, yellow, problems, checks, unchecked, t, iso}。 */
    static JSONObject run(Context ctx) {
        try {
            Report.Built b = Report.compute(ctx);
            Res r = evaluate(b);
            return result(b.d.now, r);
        } catch (Throwable t) {
            Store.log(ctx, "SelfTest.run 失败 " + t);
            long now = System.currentTimeMillis();
            return Report.jo("ok", false, "light", "yellow", "light_reason", "自检本身出错：" + t, "red", 0, "yellow", 1,
                    "problems", new JSONArray(), "checks", new JSONArray(), "unchecked", new JSONArray(), "t", now, "iso", Store.iso(now),
                    "error", String.valueOf(t));
        }
    }

    static JSONObject result(long now, Res r) {
        return Report.jo("ok", r.red + r.yellow == 0, "light", r.light(), "light_reason", r.reason(), "red", r.red, "yellow", r.yellow,
                "problems", r.sortedProblems(), "checks", r.checks, "unchecked", r.unchecked, "t", now, "iso", Store.iso(now));
    }

    // =====================================================================
    // 检查
    // =====================================================================

    static Res evaluate(Report.Built b) {
        Res r = new Res();
        Report.D d = b.d;
        step(r, "permissions", d, b, 0);
        step(r, "system", d, b, 1);
        step(r, "alarm", d, b, 2);
        step(r, "modules", d, b, 3);
        step(r, "glasses", d, b, 4);
        step(r, "phone", d, b, 5);
        step(r, "config", d, b, 6);
        step(r, "sync", d, b, 7);
        step(r, "rec", d, b, 8);
        addUnchecked(r);
        return r;
    }

    private static void step(Res r, String name, Report.D d, Report.Built b, int which) {
        try {
            switch (which) {
                case 0: permissions(d, r); break;
                case 1: system(d, r); break;
                case 2: alarmChain(d, r); break;
                case 3: modules(d, r); break;
                case 4: glasses(d, b, r); break;
                case 5: phone(d, b, r); break;
                case 6: config(d, r); break;
                case 7: sync(d, b, r); break;
                default: rec(d, b, r);
            }
        } catch (Throwable t) {
            Store.log(d.ctx, "SelfTest " + name + " 检查出错 " + t);
            r.checks.put(Report.jo("id", "selftest_" + name, "ok", false, "text", "这一组检查本身出错了：" + t));
        }
    }

    // ---- 运行时权限 ----

    // {权限, 简称, 模块, 级别, 缺了会怎样}
    private static final String[][] PERMS = {
            {"android.permission.BLUETOOTH_SCAN", "蓝牙扫描", "glasses", "red", "连不上眼镜，拍不了照"},
            {"android.permission.BLUETOOTH_CONNECT", "蓝牙连接", "glasses", "red", "连不上眼镜，拍不了照"},
            {"android.permission.NEARBY_WIFI_DEVICES", "附近设备", "glasses", "red", "眼镜的照片传不到手机"},
            {"android.permission.ACCESS_FINE_LOCATION", "定位", "loc", "yellow", "在家判断和定位记录会失灵"},
            {"android.permission.ACCESS_BACKGROUND_LOCATION", "后台定位", "loc", "yellow", "锁屏后拿不到定位"},
            {"android.permission.POST_NOTIFICATIONS", "通知", "alerts", "yellow", "提醒发不出来"},
            {"android.permission.ACTIVITY_RECOGNITION", "身体活动", "events", "yellow", "步数和走动判断失灵，拍照频率会不准"},
            {"android.permission.READ_PHONE_STATE", "电话状态", "calllog", "yellow", "通话记录失灵"},
    };

    private static void permissions(Report.D d, Res r) {
        Context c = d.ctx;
        for (String[] p : PERMS) {
            String perm = p[0], shortName = perm.substring(perm.lastIndexOf('.') + 1);
            String id = "perm_" + shortName.toLowerCase(java.util.Locale.US);
            if ("glasses".equals(p[2]) && !d.enabled) { r.ok(id, "没有使用眼镜，不需要" + p[1] + "权限"); continue; }
            if (android.os.Build.VERSION.SDK_INT < 33 && (perm.endsWith("POST_NOTIFICATIONS") || perm.endsWith("NEARBY_WIFI_DEVICES"))) { r.ok(id, "当前安卓版本无需单独授予" + p[1] + "权限"); continue; }
            if (android.os.Build.VERSION.SDK_INT < 31 && (perm.endsWith("BLUETOOTH_SCAN") || perm.endsWith("BLUETOOTH_CONNECT"))) { r.ok(id, "当前安卓版本无需单独授予" + p[1] + "权限"); continue; }
            if (android.os.Build.VERSION.SDK_INT < 29 && (perm.endsWith("ACCESS_BACKGROUND_LOCATION") || perm.endsWith("ACTIVITY_RECOGNITION"))) { r.ok(id, "当前安卓版本无需单独授予" + p[1] + "权限"); continue; }
            if (p[0].endsWith("READ_PHONE_STATE") && !d.modOn("calllog")) { r.ok(id, "通话模块已关，不需要电话状态权限"); continue; }
            if ((p[0].endsWith("FINE_LOCATION") || p[0].endsWith("BACKGROUND_LOCATION")) && !d.modOn("loc") && !d.atHomeStop) {
                r.ok(id, "定位模块和在家停拍都没开，不需要" + p[1] + "权限"); continue;
            }
            if (c.checkSelfPermission(perm) == PackageManager.PERMISSION_GRANTED) { r.ok(id, p[1] + "权限已授权"); continue; }
            r.bad(id, p[3], p[2], p[1] + "权限被收了或没授权：" + p[4], null, "pm grant " + PKG + " " + perm, null);
        }
        // 权限给了但系统层面把本应用的通知整个关了
        try {
            NotificationManager nm = (NotificationManager) c.getSystemService(Context.NOTIFICATION_SERVICE);
            boolean granted = c.checkSelfPermission("android.permission.POST_NOTIFICATIONS") == PackageManager.PERMISSION_GRANTED;
            if (granted && !nm.areNotificationsEnabled()) {
                r.bad("notif_disabled", "yellow", "alerts", "本应用的通知在系统设置里被关了：提醒和常驻状态通知都看不到", null, null,
                        "需要在手机设置 → 应用 → Daily Pilot → 通知 里打开（App 内和 adb 都不方便改）");
            } else if (granted) r.ok("notif_enabled", "应用通知开着");
        } catch (Throwable ignored) { }
    }

    // ---- 系统层面：精确闹钟、后台运行、电池优化、使用情况访问、通知使用权 ----

    private static void system(Report.D d, Res r) {
        Context c = d.ctx;
        // 精确闹钟
        try {
            AlarmManager am = (AlarmManager) c.getSystemService(Context.ALARM_SERVICE);
            if (android.os.Build.VERSION.SDK_INT < 31 || am.canScheduleExactAlarms()) r.ok("exact_alarm", "精确闹钟权限已开");
            else r.bad("exact_alarm", "yellow", "app", "没有「精确闹钟」权限：服务会被系统拖到很晚才醒，录音自愈和定时任务会延迟", null,
                    "appops set " + PKG + " SCHEDULE_EXACT_ALARM allow", null);
        } catch (Throwable t) { r.ok("exact_alarm", "精确闹钟查询失败（" + t.getClass().getSimpleName() + "），跳过"); }

        // 后台运行不受限（HyperOS「无限制」对应的 RUN_ANY_IN_BACKGROUND）
        try {
            AppOpsManager ao = (AppOpsManager) c.getSystemService(Context.APP_OPS_SERVICE);
            int mode = android.os.Build.VERSION.SDK_INT >= 29
                    ? ao.unsafeCheckOpNoThrow("android:run_any_in_background", Process.myUid(), PKG)
                    : ao.checkOpNoThrow("android:run_any_in_background", Process.myUid(), PKG);
            if (mode == AppOpsManager.MODE_ALLOWED) r.ok("bg_run_any", "后台运行不受限");
            else r.bad("bg_run_any", "red", "app", "后台运行被限制了（省电策略不是「无限制」）：服务容易被系统杀掉，录音和定位会断", null,
                    "cmd appops set " + PKG + " RUN_ANY_IN_BACKGROUND allow", null);
        } catch (Throwable t) {
            r.unchecked("bg_run_any", "后台运行许可（RUN_ANY_IN_BACKGROUND）这个系统没让本应用查询：" + t.getClass().getSimpleName());
        }

        // 电池优化白名单
        try {
            PowerManager pm = (PowerManager) c.getSystemService(Context.POWER_SERVICE);
            if (pm.isIgnoringBatteryOptimizations(PKG)) r.ok("battery_opt", "已在电池优化白名单");
            else r.bad("battery_opt", "red", "app", "被移出了电池优化白名单：休眠时闹钟会被拖延，录音自愈和定位会变慢", null,
                    "dumpsys deviceidle whitelist +" + PKG, null);
        } catch (Throwable ignored) { }

        // 使用情况访问
        if (d.modOn("events") || d.modOn("care")) {
            if (Report.usageGranted(c)) r.ok("usage_stats", "使用情况访问已授权");
            else r.bad("usage_stats", "yellow", "events", "「使用情况访问」没授权：前台应用记录和看护判断（Tailscale 是否在跑）会缺依据", null,
                    "appops set " + PKG + " GET_USAGE_STATS allow", null);
        } else r.ok("usage_stats", "事件和看护模块都关着，不需要使用情况访问");

        // 通知监听
        if (d.modOn("notif")) {
            boolean granted = listenerGranted(c);
            if (!granted) {
                r.bad("notif_listener", "yellow", "notif", "通知记录没有授权（系统「通知使用权」没开）：手机收到的通知不会被记录", null,
                        "cmd notification allow_listener " + PKG + "/" + PKG + ".Notif", null);
            } else {
                JSONObject nh = d.nh;
                if (nh == null) r.bad("notif_connect", "yellow", "notif", "通知监听已授权，但还没连上（没有它的健康记录）", "rebind_notif", null, null);
                else if (!nh.optBoolean("connected", false)) r.bad("notif_connect", "yellow", "notif", "通知监听已授权，但连接断开了", "rebind_notif", null, null);
                else if (d.now - nh.optLong("ts", 0) > 20 * MIN) {
                    r.bad("notif_connect", "yellow", "notif", "通知监听 " + Report.durText((d.now - nh.optLong("ts", 0)) / 1000) + "没有动静，进程可能卡住了", "rebind_notif", null, null);
                } else r.ok("notif_connect", "通知监听已授权并连着");
            }
        } else r.ok("notif_listener", "通知记录模块已关");
    }

    static boolean listenerGranted(Context c) {
        try {
            NotificationManager nm = (NotificationManager) c.getSystemService(Context.NOTIFICATION_SERVICE);
            if (android.os.Build.VERSION.SDK_INT >= 27) return nm.isNotificationListenerAccessGranted(new ComponentName(c, Notif.class));
            String s0 = Settings.Secure.getString(c.getContentResolver(), "enabled_notification_listeners");
            return s0 != null && s0.contains(PKG);
        } catch (Throwable t) {
            try {
                String s = Settings.Secure.getString(c.getContentResolver(), "enabled_notification_listeners");
                return s != null && s.contains(PKG);
            } catch (Throwable e) { return false; }
        }
    }

    // ---- 闹钟链与兜底 ----

    private static void alarmChain(Report.D d, Res r) {
        long now = d.now;
        if (d.st == null) {
            r.bad("no_status", "red", "app", "服务还没有写过状态文件：后台服务可能从没跑起来", "restart_service", null, null);
            return;
        }
        long due = d.sp.getLong("schedAt", 0);
        if (due <= 0) due = Report.isoMs(d.st.optString("next_wake", ""));
        long late = due > 0 ? now - due : 0;
        if (due > 0 && late > 6 * MIN && d.statusAt < due) {
            boolean heavy = late > 20 * MIN;
            r.bad("alarm_chain", heavy ? "red" : "yellow", "app",
                    "后台服务 " + Report.durText(late / 1000) + "没醒来了（本该 " + Report.hm(due) + " 醒）：闹钟链可能断了",
                    heavy ? "restart_service" : "reschedule_alarm", null, null);
        } else r.ok("alarm_chain", "闹钟链正常（下次醒来 " + (due > 0 ? Report.hm(due) : "—") + "）");
        try {
            if (d.modOn("care")) {
                JobScheduler js = (JobScheduler) d.ctx.getSystemService(Context.JOB_SCHEDULER_SERVICE);
                if (js.getPendingJob(Care.JOB_ID) != null) r.ok("care_job", "JobScheduler 兜底在");
                else r.bad("care_job", "yellow", "care", "JobScheduler 兜底任务不在：服务被杀后没人帮着拉起来", "restart_modules", null, null);
            }
        } catch (Throwable ignored) { }
    }

    // ---- 各模块 health ----

    private static final String[] MOD_NAMES = {"care", "events", "calllog", "loc", "cleanup", "alerts", "morning", "rec", "power"};

    private static void modules(Report.D d, Res r) {
        long now = d.now;
        boolean hlFresh = d.hl != null && now - d.hl.optLong("updated", 0) < 25 * MIN;
        if (d.hl == null) r.ok("health_file", "还没有 health.json（服务刚装好，或还没跑完第一轮）");
        else if (!hlFresh) r.ok("health_file", "health.json " + Report.durText((now - d.hl.optLong("updated", 0)) / 1000) + "没更新，各模块的判断暂时跳过（看闹钟链那一项）");
        for (String n : MOD_NAMES) {
            String label = Report.label(n);
            if (!d.modOn(n)) { r.ok("mod_" + n, label + "模块已关闭"); continue; }
            JSONObject h = d.mods.optJSONObject(n);
            if (h == null || !hlFresh) continue;
            boolean bad = false;
            if (!h.optBoolean("running", false)) {
                r.bad("mod_" + n + "_stopped", "yellow", n, label + "模块开着，但没在运行", "restart_modules", null, null);
                bad = true;
            }
            long errAt = h.optLong("last_error_at", 0);
            if (errAt > 0 && now - errAt < 30 * MIN && h.optLong("errors", 0) > 0) {
                String le = h.optString("last_error", "");
                r.bad("mod_" + n + "_error", "yellow", n, label + "模块最近 " + Math.max(1, (now - errAt) / MIN) + " 分钟前出过错：" + clip(le, 70), "restart_modules", null, "日志里搜「模块 " + n + "」；app.py log 300");
                bad = true;
            }
            long lt = h.optLong("last_tick", 0);
            if (!bad && h.optBoolean("running", false) && lt > 0 && now - lt > 45 * MIN) {
                r.bad("mod_" + n + "_stale", "yellow", n, label + "模块 " + Report.durText((now - lt) / 1000) + "没运行了", "reschedule_alarm", null, null);
                bad = true;
            }
            if (n.equals("cleanup")) {
                String se = h.optString("scan_error", "");
                if (!se.isEmpty()) { r.bad("cleanup_scan", "yellow", "cleanup", "清理扫描出错：" + clip(se, 70), null, null, "app.py log 300 看详情"); bad = true; }
            }
            if (n.equals("loc") && h.has("location_on") && !h.optBoolean("location_on", true)) {
                r.bad("location_off", "yellow", "loc", "手机的定位总开关关了：定位记录和在家判断会失灵", null, null, "需要在手机里打开定位开关（本程序不改系统设置）");
                bad = true;
            }
            if (!bad) r.ok("mod_" + n, label + "模块正常");
        }
    }

    // ---- 眼镜 ----

    private static void glasses(Report.D d, Report.Built b, Res r) {
        JSONObject g = b.glasses;
        long now = d.now;
        if (!d.enabled) { r.ok("glasses_link", "眼镜拍照已关闭，不检查连接"); return; }
        if (d.st == null) return;
        if (!g.isNull("disconnected_s")) {
            if (d.glassesLowPriority) {
                r.ok("glasses_link", "眼镜未连接（低权重模式，戴上会自动重连）");
            } else {
                long s = g.optLong("disconnected_s", 0);
                String text = "眼镜已 " + Report.durText(s) + "没连上：" + g.optString("link_text", "原因不明");
                if (s >= 60 * 60) r.bad("glasses_down", "red", "glasses", text, "reschedule_alarm", null, "确认眼镜开机、在身边，点首页「重新连接眼镜」；还不行 app.py glasses kick 或 app.py restart");
                else if (s >= 10 * 60) r.bad("glasses_down", "yellow", "glasses", text, "reschedule_alarm", null, "确认眼镜开机、在身边，点首页「重新连接眼镜」");
                else r.ok("glasses_link", "眼镜暂时没连上，但才 " + Report.durText(s) + "，在正常波动内");
            }
        } else if (d.allowed) r.ok("glasses_link", "眼镜已连接");
        else r.ok("glasses_link", "现在" + g.optString("mode_text", "停拍") + "，眼镜不连是正常的");

        if ("low_battery".equals(d.mode)) {
            int batt = Report.battery(d);
            r.bad("glasses_low", "yellow", "glasses", "眼镜电量 " + batt + "%，低于 " + d.batteryFloor + "% 已停拍，请给眼镜充电", null, null, null);
        }

        int fails = g.optInt("xfer_fails", 0);
        int pending = g.optInt("pending", 0);
        long lastXfer = g.isNull("last_transfer") ? 0 : g.optLong("last_transfer", 0);
        if (fails >= 3) {
            r.bad("transfer_fail", "yellow", "glasses", "照片传输连续失败 " + fails + " 次，" + pending + " 张照片还在眼镜里", null, null, "app.py log 300 看传输错误；app.py sync 手动试一次");
        } else if (d.allowed && pending >= 20 && lastXfer > 0 && now - lastXfer > 6 * HOUR) {
            r.bad("transfer_stale", "yellow", "glasses", "有 " + pending + " 张照片 " + Report.durText((now - lastXfer) / 1000) + "没传出来", null, null, "app.py sync 手动传一次");
        } else r.ok("transfer", "照片传输正常（待传 " + pending + " 张）");
    }

    // ---- 手机与看护 ----

    private static void phone(Report.D d, Report.Built b, Res r) {
        JSONObject p = b.phone;
        long now = d.now;
        // 剩余空间
        if (!p.isNull("free_gb")) {
            double free = p.optDouble("free_gb", 0), min = Report.minFreeGb(d);
            if (free < min) {
                r.bad("disk_low", free < 5 ? "red" : "yellow", "cleanup", "手机剩余空间只有 " + free + " GB，低于 " + (int) min + " GB",
                        null, null, "让电脑跑 app_pull.py 确认文件、清理模块才能删；或手动清理手机");
            } else r.ok("disk", "手机剩余空间 " + free + " GB");
        }
        // 看护：Tailscale / GPSLogger / 录音机
        JSONObject care = d.mods.optJSONObject("care");
        if (!d.modOn("care") || care == null || !care.optBoolean("running", false)) return;
        careApp(d, r, "tailscale", "Tailscale", "tailscale_down", "掉线了（电脑暂时连不上手机）", 2 * HOUR, "看护每 5 分钟自动重连，仍不行需要在手机上打开 Tailscale");
        careApp(d, r, "gpslogger", "GPSLogger", "gpslogger_down", "掉了（轨迹没在记）", 30 * MIN, "看护会尝试拉起；拉不起来写进 needs_mac，由电脑的恢复脚本处理");
        JSONObject rec = d.careApp("recorder");
        if (rec != null) {
            JSONObject sig = rec.optJSONObject("signals");
            boolean quiet = sig != null && sig.optBoolean("quiet_window", false);
            if (Care.DOWN.equals(rec.optString("status")) && !quiet) {
                long since = rec.optLong("down_since", 0);
                r.bad("recorder_down", "yellow", "care", "录音机没在录音" + (since > 0 ? "（已 " + Report.durText((now - since) / 1000) + "）" : ""), null, null, "录音机只能点屏幕重启，由电脑的恢复脚本处理");
            } else r.ok("recorder", "录音机状态：" + rec.optString("status", "?"));
        }
    }

    private static void careApp(Report.D d, Res r, String app, String name, String id, String downText, long redAfter, String hint) {
        JSONObject a = d.careApp(app);
        if (a == null) return;
        String st = a.optString("status", "");
        if (Care.DOWN.equals(st)) {
            long since = a.optLong("down_since", 0);
            long dur = since > 0 ? d.now - since : 0;
            String text = name + downText + (since > 0 ? "，已 " + Report.durText(dur / 1000) : "");
            r.bad(id, dur >= redAfter ? "red" : "yellow", "care", text, null, null, hint);
        } else r.ok(id, name + "状态：" + st);
    }

    // ---- 全天录音（mod_rec 开着才查）----

    /**
     * 拉起录音的 adb 修法。本来约定用 `am broadcast -n .../.RecWatch -a ...REC_WATCH`，但 manifest 里 RecWatch 是 exported=false，
     * shell(uid 2000) 发给不导出的接收器会被系统拒绝（Permission Denial），所以改走 Ctl（exported，只放行 shell/root/本应用）的 rec start，
     * 效果一样：该录而服务不在 → requestStart。
     */
    static final String REC_FIX_ADB = "content call --uri content://" + PKG + ".ctl --method rec --arg start";

    private static void rec(Report.D d, Report.Built b, Res r) {
        if (!d.modOn("rec")) return;   // 关着的话 modules() 已经记了「模块已关闭」
        Context c = d.ctx;
        JSONObject s = b.rec == null ? new JSONObject() : b.rec;
        boolean alive = s.optBoolean("svc_alive", false);
        boolean should = s.optBoolean("should_record", false);
        String state = s.optString("state", "");
        String reason = s.optString("state_reason", "");
        long down = s.optLong("down_ms", 0);

        // 麦克风权限：没有它根本录不了
        if (c.checkSelfPermission("android.permission.RECORD_AUDIO") == PackageManager.PERMISSION_GRANTED) r.ok("perm_record_audio", "录音权限（麦克风）已授权");
        else r.bad("perm_record_audio", "red", "rec", "全天录音没有麦克风权限：录不了音", null, "pm grant " + PKG + " android.permission.RECORD_AUDIO", null);

        // 悬浮窗：后台自愈开麦要靠它（Android 14 不让后台直接开麦克风前台服务）
        boolean overlay = false;
        try { overlay = Settings.canDrawOverlays(c); } catch (Throwable ignored) { }
        if (overlay) r.ok("rec_overlay", "悬浮窗权限（SYSTEM_ALERT_WINDOW）已开");
        else r.bad("rec_overlay", alive ? "yellow" : "red", "rec", "全天录音缺「悬浮窗」权限：在后台被杀或重启后，录音自己拉不起来", null,
                "appops set " + PKG + " SYSTEM_ALERT_WINDOW allow", null);

        // 录音服务在不在、停了多久
        String hint = (reason.isEmpty() ? "" : reason) + (s.optString("last_start_error", "").isEmpty() ? "" : "；最近一次启动失败：" + s.optString("last_start_error"));
        boolean errorPosted = false;
        if ("error".equals(state)) {
            String dur = down > 60_000L ? "（已 " + Report.durText(down / 1000) + "没录上）" : "";
            r.bad("rec_error", "red", "rec", "录音出错：" + (reason.isEmpty() ? "原因不明" : reason) + dur, null, REC_FIX_ADB,
                    "app.py rec status 看详情；app.py timeline 里找 rec_error");
            errorPosted = true;
        }
        if (!errorPosted && should && down > 600_000L) {
            r.bad("rec_down", "red", "rec", "录音停了 " + Math.max(1, down / MIN) + " 分钟，修不回来", null, REC_FIX_ADB,
                    hint.isEmpty() ? null : hint);
        } else if (!errorPosted && should && down > 180_000L) {
            r.bad("rec_down", "yellow", "rec", "录音停了 " + Math.max(1, down / MIN) + " 分钟，正在自动拉起", null, REC_FIX_ADB,
                    hint.isEmpty() ? null : hint);
        } else if (!errorPosted) {
            if (alive && "recording".equals(state)) r.ok("rec_service", "录音中" + (reason.isEmpty() ? "" : "（" + reason + "）"));
            else r.ok("rec_service", "录音服务" + (should ? "该在录，刚中断 " + Report.durText(down / 1000) + "，还在自愈范围内" : "现在按规则不录：" + (reason.isEmpty() ? state : reason)));
        }

        // 残留的 .aac（正常只有正在录的那一段；转 m4a 没成功的会留下来）
        try {
            String active = s.optString("file", "");
            String activeAac = active.endsWith(".m4a") ? active.substring(0, active.length() - 4) + ".aac" : "";
            int n = 0;
            String sample = null;
            File[] days = Rec.recDir(c).listFiles();
            if (days != null) {
                java.util.Arrays.sort(days, new java.util.Comparator<File>() {
                    @Override public int compare(File x, File y) { return y.getName().compareTo(x.getName()); }
                });
                for (int i = 0, seen = 0; i < days.length && seen < 14; i++) {   // 只看最近 14 个日期目录，读盘量固定
                    if (!days[i].isDirectory()) continue;
                    seen++;
                    File[] fs = days[i].listFiles();
                    if (fs == null) continue;
                    for (File f : fs) {
                        String nm = f.getName();
                        if (!nm.endsWith(".aac") || nm.equals(activeAac)) continue;
                        if (d.now - f.lastModified() < 2 * MIN) continue;   // 刚关的段，转换还在进行
                        n++;
                        if (sample == null) sample = days[i].getName() + "/" + nm;
                    }
                }
            }
            if (n > 3) r.bad("rec_aac_left", "yellow", "rec", "有 " + n + " 个录音半成品（.aac）没转成 m4a，转换可能一直失败", null, null,
                    "录音服务每 10 分钟会自动转换；仍留着多半是文件损坏或转换报错，日志里搜「rec 残留转换失败」；例如 " + sample);
            else r.ok("rec_aac", "没有堆积的 .aac 半成品（" + n + " 个）");
        } catch (Throwable t) { r.ok("rec_aac", "检查 .aac 半成品时出错（" + t.getClass().getSimpleName() + "），跳过"); }
    }

    // ---- 配置键类型 ----

    private static final String[] NUM_KEYS = {"ivl_scale", "ivl_fixed_sec", "ivl_work_sec", "ivl_work_move_sec", "ivl_known_sec", "ivl_out_sec", "ivl_out_move_sec", "ivl_out_talk_sec", "ivl_out_both_sec", "ivl_transit_sec", "ivl_unknown_sec", "ivl_unknown_move_sec", "ivl_min_sec", "batt_slow_pct", "batt_slow2_pct", "evt_cooldown_sec", "transfer_sec", "transfer_min", "battery_floor", "home_radius",
            "home_loc_fresh_sec", "wifi_timeout_sec", "transfer_defer_sec", "pause_until_ms", "home_lat", "home_lon", "glass_video_sec", "glass_audio_sec"};
    private static final String[] BOOL_KEYS = {"enabled", "at_home_stop", "force_moving", "transfer_now", "shoot_now", "glass_video", "glass_audio",
            "mod_care", "mod_events", "mod_calllog", "mod_loc", "mod_cleanup", "mod_notif", "mod_alerts", "mod_morning", "mod_rec", "mod_power"};
    private static final String[] STR_KEYS = {"mac", "window_start", "window_end", "glass_cmd"};

    private static void config(Report.D d, Res r) {
        if (d.cfgBad) {
            r.bad("config_unreadable", "red", "glasses", "config.json 解析失败（JSON 写坏了）：程序在用默认值，改的配置不生效", null, null,
                    "app.py get 看不到；需要重写文件：adb push 一份正确的 config.json 到 files/");
            return;
        }
        java.util.LinkedHashMap<String, String> bad = new java.util.LinkedHashMap<>();   // 键 → 应该是什么
        JSONObject c = d.cfg;
        for (String k : NUM_KEYS) typeCheck(c, k, 'n', bad);
        for (String k : BOOL_KEYS) typeCheck(c, k, 'b', bad);
        for (String k : STR_KEYS) typeCheck(c, k, 's', bad);
        for (String k : new String[]{"window_start", "window_end"}) {
            Object v = c.opt(k);
            if (v instanceof String && !((String) v).matches("\\d{1,2}:\\d{2}")) bad.put(k, "应为 HH:mm");
        }
        typeCheck(c, "home_ssids", 'a', bad);
        for (Iterator<String> it = c.keys(); it.hasNext(); ) {
            String k = it.next();
            if (k.startsWith("mod_") && k.endsWith("_cfg")) typeCheck(c, k, 'o', bad);
        }
        // 设置页的默认值表（含 mod_x_cfg.子键）里登记了类型的，也按它查
        try {
            for (Defaults.Item it : Defaults.all()) {
                if (it.key == null || bad.containsKey(it.key)) continue;
                if (it.type == 'b') typeCheck(c, it.key, 'b', bad);
                else if (it.type == 'i' || it.type == 'd') typeCheck(c, it.key, 'n', bad);
                else if (it.type == 's') typeCheck(c, it.key, 's', bad);
            }
        } catch (Throwable ignored) { }
        if (bad.isEmpty()) { r.ok("config_types", "配置键类型都对"); return; }
        StringBuilder sb = new StringBuilder();
        int i = 0;
        String first = null;
        for (java.util.Map.Entry<String, String> e : bad.entrySet()) {
            if (first == null) first = e.getKey();
            if (i++ >= 4) break;
            if (sb.length() > 0) sb.append("、");
            sb.append(e.getKey()).append("（").append(e.getValue()).append("）");
        }
        r.bad("config_types", "yellow", "glasses", "配置有 " + bad.size() + " 项类型不对，会被当成默认值：" + sb + (bad.size() > 4 ? " 等" : ""),
                null, null, "python3 scripts/app.py reset " + first + "（恢复默认）或 app.py set 改成正确类型");
    }

    /** 取配置值，键可以写成 mod_x_cfg.子键。 */
    static Object cfgLookup(JSONObject c, String key) {
        int dot = key.indexOf('.');
        if (dot < 0) return c.opt(key);
        JSONObject o = c.optJSONObject(key.substring(0, dot));
        return o == null ? null : o.opt(key.substring(dot + 1));
    }

    /** kind: n 数字 b 布尔 s 字符串 a 数组 o 对象。值缺失或 null 不算错。 */
    private static void typeCheck(JSONObject c, String key, char kind, java.util.Map<String, String> bad) {
        Object v = cfgLookup(c, key);
        if (v == null || v == JSONObject.NULL) return;
        boolean okType;
        String need;
        switch (kind) {
            case 'n': okType = v instanceof Number; need = "应为数字"; break;
            case 'b': okType = v instanceof Boolean; need = "应为 true/false"; break;
            case 's': okType = v instanceof String; need = "应为文字"; break;
            case 'a': okType = v instanceof JSONArray; need = "应为数组"; break;
            default: okType = v instanceof JSONObject; need = "应为对象";
        }
        if (!okType && !bad.containsKey(key)) bad.put(key, need);
    }

    // ---- 同步积压 ----

    private static void sync(Report.D d, Report.Built b, Res r) {
        JSONObject s = b.sync;
        if (s.isNull("oldest_days")) { r.ok("backlog", "没有积压的未确认文件"); return; }
        long age = s.optLong("oldest_days", 0);
        int days = s.optInt("unconfirmed_days", 7);
        if (age >= 5) {
            String del = s.isNull("delete_date") ? "" : "，" + s.optString("delete_date") + " 起会被清理";
            String dry = s.optBoolean("dry_run", true) ? "（现在是试运行，不会真删）" : "";
            r.bad("backlog", age >= days - 1 ? "red" : "yellow", "cleanup",
                    "手机上有 " + s.optInt("backlog_files", 0) + " 个文件（" + s.optDouble("backlog_mb", 0) + " MB）已 " + age + " 天没被电脑确认" + del + dry,
                    null, null, "在电脑上跑 python3 scripts/app_pull.py（Tailscale 要通）");
        } else r.ok("backlog", "最早的未确认文件 " + age + " 天，还没到提醒线");
    }

    private static void addUnchecked(Res r) {
        r.unchecked("miui_autostart", "HyperOS「自启动」开关（安全中心 → 应用管理 → 权限）App 内查不了；被关会导致开机后不自动拉起，需要在手机里看，或让 AI 用界面控制去查（别乱报）");
        r.unchecked("battery_saver_ui", "HyperOS 电池页里「无限制」这个界面选项App 查不到，只查了系统层的后台运行许可和电池优化白名单（上面已查）");
        r.unchecked("tailscale_split", "本应用是否在 Tailscale 分流排除列表里，App 内查不了");
        r.unchecked("glasses_hw", "眼镜本身开没开机、有没有戴着，App 查不到，只能从蓝牙扫描结果推断");
    }

    static String clip(String s, int n) {
        if (s == null) return "";
        s = s.replace('\n', ' ');
        return s.length() <= n ? s : s.substring(0, n) + "…";
    }
}
