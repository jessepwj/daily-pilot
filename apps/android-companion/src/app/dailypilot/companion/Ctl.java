package app.dailypilot.companion;

import android.app.job.JobInfo;
import android.app.job.JobScheduler;
import android.content.ContentProvider;
import android.content.ContentValues;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.pm.PackageInfo;
import android.database.Cursor;
import android.net.Uri;
import android.os.BatteryManager;
import android.os.Binder;
import android.os.Build;
import android.os.Bundle;
import android.os.Process;
import android.os.StatFs;
import android.os.SystemClock;
import android.util.Base64;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.File;
import java.io.FileInputStream;
import java.io.InputStreamReader;
import java.io.RandomAccessFile;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Calendar;
import java.util.Collections;
import java.util.Comparator;
import java.util.HashSet;
import java.util.List;
import java.util.Set;

/**
 * adb 命令接口（不开端口）：
 *   adb shell content call --uri content://app.dailypilot.companion.ctl --method <名> [--arg <字符串>]
 * 返回 Bundle：b64 = UTF-8 JSON 的 base64（NO_WRAP），ok = boolean。只允许 shell(2000)、root(0)、本应用调用。
 * 方法：status report health selftest fix version files restart confirm sync_time read_battery pause config_reset find_glasses
 *       get_config set_config module shoot_now sync_now glass export_log timeline rec install_update update_status ping help（全部见 METHODS）
 * set_config 的 arg 可以直接是 JSON 对象，也可以写成 "b64:<base64 的 JSON>"（避开 shell 引号和中文）。
 * rec 的 arg：{"cmd":"status|start|stop|pause|resume","minutes":N}（JSON 或 b64:），也可以简写成 "stop 30"、"pause:10"、"start"、"status"。
 */
public class Ctl extends ContentProvider {
    /** 模块名（mod_<名>）。眼镜拍照本身的开关是 enabled，别名 glasses。 */
    static final String[] MODS = {"care", "events", "calllog", "loc", "cleanup", "notif", "alerts", "morning", "rec", "power"};

    /** 支持的方法（help / version 返回）。 */
    static final String[] METHODS = {"ping", "status", "report", "health", "selftest", "fix", "version", "files", "restart", "confirm", "sync_time", "read_battery",
            "pause", "config_reset", "adv_probe", "glass_vol", "glass_speak", "find_glasses", "get_config", "set_config", "module", "shoot_now", "sync_now", "glass", "export_log", "timeline", "rec", "power", "tl_check", "install_update", "update_status", "morning", "pc_pair", "pc_list", "help"};

    private static final int MAX_JSON = 300_000;   // 回包 JSON 上限（Binder 事务总共约 1MB，base64 后再大 1/3）

    @Override public boolean onCreate() { return true; }

    @Override public Bundle call(String method, String arg, Bundle extras) {
        JSONObject r;
        try {
            int uid = Binder.getCallingUid();
            if (uid != 2000 && uid != 0 && uid != Process.myUid()) {
                r = err("forbidden");
            } else {
                Context c = getContext();
                if (c == null) r = err("no context");
                else r = dispatch(c, method == null ? "" : method, arg);
            }
        } catch (IllegalStateException | IllegalArgumentException e) {
            r = err(e.getMessage() != null ? e.getMessage() : e.toString());
        } catch (Throwable t) {
            r = err(t.toString());
        }
        return pack(r);
    }

    @Override public Cursor query(Uri u, String[] p, String s, String[] a, String o) { return null; }
    @Override public String getType(Uri u) { return null; }
    @Override public Uri insert(Uri u, ContentValues v) { return null; }
    @Override public int delete(Uri u, String s, String[] a) { return 0; }
    @Override public int update(Uri u, ContentValues v, String s, String[] a) { return 0; }

    // ---------- 打包 ----------

    private static Bundle pack(JSONObject r) {
        Bundle b = new Bundle();
        try {
            String json = r.toString();
            byte[] raw = json.getBytes("UTF-8");
            if (raw.length > MAX_JSON) {
                r = err("回包太大 " + raw.length + " 字节，请减少行数");
                raw = r.toString().getBytes("UTF-8");
            }
            b.putString("b64", Base64.encodeToString(raw, Base64.NO_WRAP));
            b.putBoolean("ok", r.optBoolean("ok", false));
        } catch (Throwable t) {
            b.putBoolean("ok", false);
        }
        return b;
    }

    private static JSONObject ok() {
        JSONObject o = new JSONObject();
        try { o.put("ok", true); } catch (JSONException ignored) { }
        return o;
    }

    private static JSONObject err(String msg) {
        JSONObject o = new JSONObject();
        try { o.put("ok", false).put("error", msg); } catch (JSONException ignored) { }
        return o;
    }

    // ---------- 分发 ----------

    static JSONObject dispatch(Context c, String method, String arg) throws Exception {
        long now = System.currentTimeMillis();
        switch (method) {
            case "ping": return ok().put("t", now);
            case "status": return status(c, now);
            case "health": return health(c, now);
            case "get_config": return getConfig(c);
            case "set_config": return setConfig(c, arg);
            case "module": return module(c, arg);
            case "power": return power(c, arg);
            case "shoot_now": case "shoot": return oneShot(c, "shoot_now");
            case "sync_now": case "sync": return oneShot(c, "transfer_now");
            case "glass": return glass(c, arg);
            case "export_log": case "log": return exportLog(c, arg);
            case "timeline": return timeline(c, arg, now);
            case "rec": return rec(c, arg);
            case "report": return ok().put("report", Report.build(c));
            case "selftest": return selftest(c);
            case "tl_check": return tlCheck(c, arg);
            case "install_update": return Updater.install(c, arg);     // 电脑把新版 apk 推到 files/update/ 后叫 App 装自己（核对见 Updater）
            case "update_status": return Updater.status(c);
            case "pc_pair": {
                if (arg == null || arg.trim().isEmpty()) return err("pc_pair 需要 JSON 参数");
                String t = arg.trim();
                if (t.startsWith("b64:")) t = new String(Base64.decode(t.substring(4), Base64.DEFAULT), "UTF-8");
                return PcHosts.upsertFromPair(c, new JSONObject(t));
            }
            case "pc_list": return ok().put("hosts", PcHosts.listForUi(c)).put("prefs", PcHosts.prefs(c));
            case "fix": return fix(c, arg);
            case "version": return version(c, now);
            case "files": return files(c, arg);
            case "restart": return Fix.run(c, "restart_service", "adb");
            case "confirm": return confirm(c, arg);
            case "sync_time": return glassSimple(c, "sync_time", "校时");
            case "read_battery": return glassSimple(c, "read_battery", "读电量");
            case "pause": return pause(c, arg, now);
            case "morning": return Morning.fireNow(c);      // 把「早上的提醒」现在就发一次：演示、排查为什么没提醒
            case "ai_notify_test": {
                JSONObject j = (arg == null || arg.trim().isEmpty()) ? new JSONObject() : new JSONObject(arg);
                String tool = j.optString("tool", "antigravity");
                String sid = j.optString("session_id", "test-session");
                String title = j.optString("title", "测试提醒");
                String preview = j.optString("preview", "消息已回复完成，点开即可查看详情。");
                String kind = j.optString("kind", "done");
                boolean sent = AiReplyNotifier.notifyReply(c, j.optString("host_id", ""), tool, sid, title, preview, kind);
                return ok().put("sent", sent).put("tool", tool).put("kind", kind);
            }
            case "config_reset": return configReset(c, arg);
            case "glass_vol": {
                String a = arg == null ? "get" : arg.trim();
                String cmd = a.isEmpty() || a.equals("get") ? "get_volume" : "set_volume:" + a;
                if (!cmd.equals("get_volume") && !cmd.matches("set_volume:-?\\d{1,2},-?\\d{1,2},-?\\d{1,2}")) throw new IllegalArgumentException("arg 写 get 或 音乐,电话,系统（当前值，-1 不改），例如 0,0,0");
                ConfigWatch.patchConfig(c, new JSONObject().put("glass_cmd", cmd), "adb", null);
                wake(c);
                return ok().put("queued", cmd).put("note", "结果在手机时间轴 glasses/volume（app.py timeline 日期 20 --text）");
            }
            case "glass_speak": {
                String a = arg == null ? "" : arg.trim();
                if (!a.equals("on") && !a.equals("off")) throw new IllegalArgumentException("arg 写 on 或 off");
                ConfigWatch.patchConfig(c, new JSONObject().put("glass_cmd", "speak:" + a), "adb", null);
                wake(c);
                return ok().put("queued", "speak:" + a);
            }
            case "adv_probe": {
                Cfg cc = Cfg.load(c);
                return ok().put("result", AdvWatch.probe(c, cc.mac, arg == null || arg.trim().isEmpty() ? 600 : Integer.parseInt(arg.trim())));
            }
            case "find_glasses": return err("眼镜协议里没发现响铃/亮灯指令，暂不支持");
            case "help": {
                JSONArray a = new JSONArray();
                for (String m : METHODS) a.put(m);
                return ok().put("methods", a);
            }
            default: return err("unknown method: " + method);
        }
    }

    // ---------- status ----------

    private static JSONObject status(Context c, long now) throws Exception {
        File root = Store.root(c);
        JSONObject st = ConfigWatch.readObj(new File(root, "status.json"));
        JSONObject cfg = ConfigWatch.readConfig(c);
        JSONObject r = ok().put("t", now).put("iso", Store.iso(now));
        r.put("status", st == null ? JSONObject.NULL : st);
        String sum = ConfigWatch.readText(new File(root, "summary.txt"));
        r.put("summary", sum == null ? JSONObject.NULL : sum);
        JSONObject hl = ConfigWatch.readObj(new File(root, "health.json"));
        r.put("health", hl == null ? JSONObject.NULL : hl);
        r.put("pending", c.getSharedPreferences("gc", Context.MODE_PRIVATE).getInt("pending", 0));
        r.put("config", cfg == null ? err("config.json 解析失败") : cfgSummary(cfg, now));
        JSONObject bat = new JSONObject();
        if (st != null) bat.put("glasses", new JSONObject().put("level", st.opt("battery")).put("charging", st.optInt("charging", 0) != 0));
        bat.put("phone", phoneBattery(c));
        r.put("battery", bat);
        r.put("report", Report.build(c));
        r.put("rec", Report.recBrief(Rec.status(c)));
        return r;
    }

    private static JSONObject cfgSummary(JSONObject cfg, long now) throws Exception {
        JSONObject s = new JSONObject();
        for (String k : new String[]{"enabled", "window_start", "window_end", "ivl_scale", "ivl_fixed_sec", "transfer_sec", "transfer_min",
                "battery_floor", "at_home_stop", "pause_until_ms"}) {
            if (cfg.has(k)) s.put(k, cfg.get(k));
        }
        long pause = cfg.optLong("pause_until_ms", 0);
        if (pause > now) s.put("pause_remaining_min", (pause - now + 59_999) / 60_000);
        s.put("modules", modules(cfg));
        return s;
    }

    /** 各开关的当前生效值（config 里没写就是模块自己的缺省）。 */
    static JSONObject modules(JSONObject cfg) throws JSONException {
        JSONObject m = new JSONObject();
        m.put("glasses", cfg.optBoolean("enabled", false));
        for (String n : MODS) m.put(n, cfg.optBoolean("mod_" + n, modDefault(n)));
        return m;
    }

    static boolean modDefault(String name) {
        try {
            switch (name) {
                case "care": return new Care().defaultOn();
                case "events": return new Events().defaultOn();
                case "calllog": return new CallLog().defaultOn();
                case "loc": return new Loc().defaultOn();
                case "cleanup": return new Cleanup().defaultOn();
                case "alerts": return new Alerts().defaultOn();
                case "morning": return new Morning().defaultOn();
                case "rec": return new Rec().defaultOn();   // 全天录音缺省关
                case "power": return true;
                default: return true;   // notif 缺省开
            }
        } catch (Throwable t) { return true; }
    }

    private static JSONObject phoneBattery(Context c) throws JSONException {
        JSONObject o = new JSONObject();
        Intent i = c.registerReceiver(null, new IntentFilter(Intent.ACTION_BATTERY_CHANGED));
        if (i != null) {
            int lv = i.getIntExtra(BatteryManager.EXTRA_LEVEL, -1), sc = i.getIntExtra(BatteryManager.EXTRA_SCALE, 100);
            o.put("level", sc > 0 ? lv * 100 / sc : lv)
                    .put("charging", i.getIntExtra(BatteryManager.EXTRA_PLUGGED, 0) != 0)
                    .put("temp_c", i.getIntExtra(BatteryManager.EXTRA_TEMPERATURE, 0) / 10.0);
        }
        return o;
    }

    // ---------- health ----------

    private static JSONObject health(Context c, long now) throws Exception {
        File root = Store.root(c);
        JSONObject r = ok().put("t", now);
        JSONObject hl = ConfigWatch.readObj(new File(root, "health.json"));
        r.put("health", hl == null ? JSONObject.NULL : hl);

        JSONObject st = ConfigWatch.readObj(new File(root, "status.json"));
        JSONObject sv = new JSONObject();
        if (st != null) {
            sv.put("last_wake_iso", st.opt("now_iso")).put("next_wake_iso", st.opt("next_wake"))
                    .put("reason", st.opt("reason")).put("connected", st.opt("connected"));
            long age = ageSec(now, st.optString("now_iso", null));
            if (age >= 0) sv.put("last_wake_age_s", age);
        }
        long sched = c.getSharedPreferences("gc", Context.MODE_PRIVATE).getLong("schedAt", 0);
        if (sched > 0) sv.put("sched_at", sched).put("sched_in_s", (sched - now) / 1000);
        sv.put("process_uptime_s", (SystemClock.elapsedRealtime() - Process.getStartElapsedRealtime()) / 1000);
        r.put("service", sv);

        JSONObject late = new JSONObject();
        int[] today = lateCount(c, Store.day(now), late, "today");
        int[] yest = lateCount(c, Store.day(now - 86_400_000L), late, "yesterday");
        late.put("today", today[0]).put("yesterday", yest[0]);
        late.put("max_late_s_today", today[1]);
        r.put("alarm_late", late);

        try {
            StatFs fs = new StatFs(root.getPath());
            r.put("disk", new JSONObject().put("free_gb", Math.round(fs.getAvailableBytes() / 1e8) / 10.0)
                    .put("total_gb", Math.round(fs.getTotalBytes() / 1e8) / 10.0).put("free_bytes", fs.getAvailableBytes()));
        } catch (Throwable t) { r.put("disk", err(t.toString())); }

        JSONObject job = new JSONObject();
        JSONArray jobs = new JSONArray();
        try {
            JobScheduler js = c.getSystemService(JobScheduler.class);
            if (js != null) {
                for (JobInfo ji : js.getAllPendingJobs()) {
                    JSONObject o = new JSONObject().put("id", ji.getId()).put("service", ji.getService().getShortClassName())
                            .put("persisted", ji.isPersisted());
                    if (ji.isPeriodic()) o.put("period_min", ji.getIntervalMillis() / 60_000);
                    jobs.put(o);
                    if (ji.getService().getClassName().endsWith(".CareJob")) job.put("care_job", true);
                }
            }
        } catch (Throwable t) { job.put("error", t.toString()); }
        if (!job.has("care_job")) job.put("care_job", false);
        job.put("jobs", jobs);
        r.put("job", job);
        return r;
    }

    private static long ageSec(long now, String iso) {
        if (iso == null) return -1;
        try {
            java.util.Date d = new java.text.SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss.SSSXXX", java.util.Locale.US).parse(iso);
            return d == null ? -1 : (now - d.getTime()) / 1000;
        } catch (Throwable t) { return -1; }
    }

    /** 数 events/日期.jsonl 里 ev=late 的条数；返回 {条数, 最大迟到秒数}。 */
    private static int[] lateCount(Context c, String day, JSONObject out, String tag) {
        int n = 0, max = 0;
        File f = new File(new File(Store.root(c), "events"), day + ".jsonl");
        if (!f.exists()) return new int[]{0, 0};
        try (BufferedReader br = new BufferedReader(new InputStreamReader(new FileInputStream(f), "UTF-8"))) {
            String line;
            while ((line = br.readLine()) != null) {
                if (!line.contains("\"late\"")) continue;
                try {
                    JSONObject o = new JSONObject(line);
                    if (!"late".equals(o.optString("ev"))) continue;
                    n++;
                    max = Math.max(max, o.optInt("late_s", 0));
                    if (tag.equals("today")) out.put("last_iso", o.optString("iso", ""));
                } catch (Throwable ignored) { }
            }
        } catch (Throwable ignored) { }
        return new int[]{n, max};
    }

    // ---------- 配置 ----------

    private static JSONObject getConfig(Context c) throws Exception {
        boolean exists = ConfigWatch.cfgFile(c).exists();
        JSONObject cfg = ConfigWatch.readConfig(c);
        if (cfg == null) return err("config.json 解析失败");
        return ok().put("exists", exists).put("config", cfg);
    }

    private static JSONObject setConfig(Context c, String arg) throws Exception {
        if (arg == null || arg.trim().isEmpty()) return err("set_config 需要 JSON 对象作参数");
        String t = arg.trim();
        if (t.startsWith("b64:")) t = new String(Base64.decode(t.substring(4), Base64.DEFAULT), "UTF-8");
        JSONObject patch;
        try { patch = new JSONObject(t); }
        catch (JSONException e) { return err("参数不是合法 JSON 对象: " + e.getMessage()); }
        // 「mod_xxx_cfg.子键」这种写法：并进 mod_xxx_cfg 这个对象里（只改这一个子键，其余保留）；值写 null = 删这个子键。
        // 不这样做的话它会被当成一个叫 "mod_xxx_cfg.子键" 的顶层键写进 config.json，既不生效、reset 也删不掉（10-15 20:2x 实测踩过）。
        java.util.List<String> dotted = new ArrayList<>();
        for (java.util.Iterator<String> it = patch.keys(); it.hasNext(); ) { String k = it.next(); if (k.indexOf('.') > 0) dotted.add(k); }
        if (!dotted.isEmpty()) {
            JSONObject cfg = readCfgOrThrow(c);
            for (String k : dotted) {
                if (!k.matches("[A-Za-z0-9_]{1,64}\\.[A-Za-z0-9_]{1,64}")) return err("键名不合法：" + k);
                int dot = k.indexOf('.');
                String o = k.substring(0, dot), sub = k.substring(dot + 1);
                JSONObject parent = patch.optJSONObject(o);
                if (parent == null) { JSONObject orig = cfg.optJSONObject(o); parent = orig == null ? new JSONObject() : new JSONObject(orig.toString()); }
                Object v = patch.get(k);
                if (v == JSONObject.NULL) parent.remove(sub); else parent.put(sub, v);
                patch.remove(k);
                patch.put(o, parent.length() == 0 ? JSONObject.NULL : parent);
            }
        }
        List<String> changed = new ArrayList<>();
        JSONObject merged = ConfigWatch.patchConfig(c, patch, "adb", changed);
        if (!changed.isEmpty()) Store.log(c, "Ctl set_config(adb) 改了 " + changed);
        if (changed.contains("bridge_token") || changed.contains("bridge_port")) PcBridge.sync(c);
        return ok().put("changed", new JSONArray(changed)).put("config", merged);
    }

    /** power [天数]：耗电记录汇总（今天、最近几天、今天逐小时、当前这一小时、估算系数）。原始行在 files/power/YYYYMMDD.jsonl，时间轴里有 power/hour。 */
    private static JSONObject power(Context c, String arg) throws Exception {
        int days = 7;
        try { if (arg != null && !arg.trim().isEmpty()) days = Math.max(1, Math.min(30, Integer.parseInt(arg.trim()))); } catch (Throwable ignored) { }
        return ok().put("power", Power.summary(c, days));
    }

    private static JSONObject module(Context c, String arg) throws Exception {
        if (arg == null || arg.trim().isEmpty()) return ok().put("modules", modules(readCfgOrThrow(c)));
        String[] p = arg.trim().split("[:=\\s]+", 2);
        if (p.length < 2) return err("module 参数形如 care:on 或 notif:off");
        String name = p[0].toLowerCase(java.util.Locale.US);
        if (name.startsWith("mod_")) name = name.substring(4);
        String key;
        if (name.equals("glasses") || name.equals("enabled") || name.equals("photo")) {
            name = "glasses";
            key = "enabled";
        } else {
            boolean known = false;
            for (String m : MODS) if (m.equals(name)) known = true;
            if (!known) return err("未知模块 " + p[0] + "，可用: glasses " + String.join(" ", MODS));
            key = "mod_" + name;
        }
        String s = p[1].trim().toLowerCase(java.util.Locale.US);
        boolean on;
        if (s.equals("on") || s.equals("true") || s.equals("1") || s.equals("yes")) on = true;
        else if (s.equals("off") || s.equals("false") || s.equals("0") || s.equals("no")) on = false;
        else return err("状态要写 on 或 off，收到 " + p[1]);
        List<String> changed = new ArrayList<>();
        JSONObject merged = ConfigWatch.patchConfig(c, new JSONObject().put(key, on), "adb", changed);
        if (!changed.isEmpty()) Store.log(c, "Ctl module(adb) " + key + "=" + on);
        if (!changed.isEmpty() && name.equals("rec")) wake(c);   // 录音开关要马上生效（ModHost 在下一轮 tick 里启停 Rec），不等服务自己醒
        return ok().put("key", key).put("value", on).put("changed", !changed.isEmpty()).put("modules", modules(merged));
    }

    private static JSONObject readCfgOrThrow(Context c) {
        JSONObject cfg = ConfigWatch.readConfig(c);
        if (cfg == null) throw new IllegalStateException("config.json 解析失败");
        return cfg;
    }

    /** 眼镜原有功能：arg = video_start|video_stop|audio_start|audio_stop。对应开关 glass_video / glass_audio 是关的就拒绝（默认全关）。 */
    private static JSONObject glass(Context c, String arg) throws Exception {
        String cmd = arg == null ? "" : arg.trim();
        if (!cmd.matches("(video|audio)_(start|stop)")) throw new IllegalArgumentException("arg 要写 video_start|video_stop|audio_start|audio_stop");
        String sw = cmd.startsWith("video") ? "glass_video" : "glass_audio";
        JSONObject cfg = readCfgOrThrow(c);
        if (!cfg.optBoolean(sw, false)) throw new IllegalStateException("开关 " + sw + " 是关的（默认全关）。先 set_config {\"" + sw + "\":true} 再下指令，用完建议关回去");
        ConfigWatch.patchConfig(c, new JSONObject().put("glass_cmd", cmd), "adb", null);
        wake(c);
        return ok().put("queued", cmd).put("note", "眼镜没连上时会先连；录制期间不拍照；结束后下一次传输把文件拿下来");
    }

    private static JSONObject oneShot(Context c, String key) throws Exception {
        JSONObject st = ConfigWatch.readObj(new File(Store.root(c), "status.json"));
        ConfigWatch.patchConfig(c, new JSONObject().put(key, true), "adb", null);
        wake(c);
        JSONObject r = ok().put("queued", key);
        if (st != null) {
            String reason = st.optString("reason", "ok");
            r.put("reason", reason).put("connected", st.optBoolean("connected"));
            if (!reason.equals("ok")) {
                String why;
                switch (reason) {
                    case "night": why = "夜间停拍"; break;
                    case "home": why = "在家停拍"; break;
                    case "paused": why = "已暂停"; break;
                    case "disabled": why = "眼镜拍照已关闭(enabled=false)"; break;
                    default: why = reason;
                }
                r.put("warn", "现在是「" + why + "」，" + key + " 会保留到下次允许拍照时才执行");
            }
        }
        return r;
    }

    /** 叫醒服务做一轮（Tick 广播）。配置已经写好了，叫醒失败不该让整个调用报错，只记日志。 */
    private static boolean wake(Context c) {
        try { c.sendBroadcast(new Intent(c, Tick.class)); return true; }
        catch (Throwable t) { Store.log(c, "Ctl 叫醒服务失败 " + t); return false; }
    }

    // ---------- 诊断与修复 ----------

    /** selftest：SelfTest.run 的 ok 表示「一个问题都没有」，会和 Ctl 的 ok（调用成功）混，所以这里 ok 恒为 true，healthy 才是自检结论。 */
    private static JSONObject selftest(Context c) throws Exception {
        JSONObject st = SelfTest.run(c);
        boolean healthy = st.optBoolean("ok", false);
        st.put("healthy", healthy).put("ok", true);
        return st;
    }

    /** fix：arg 空 = 按自检问题里的 fix_app 去重后全跑；arg = restart_service|reschedule_alarm|rebind_notif|restart_modules 单项。 */
    private static JSONObject fix(Context c, String arg) throws Exception {
        String id = arg == null ? "" : arg.trim();
        if (id.isEmpty()) return Fix.runAll(c, "adb");
        return Fix.run(c, id, "adb");
    }

    /** 时间线连通自检：以 App 自己的身份取一次电脑上的「最新一天」，看走的是本机中转还是直连、通不通（Mac 侧 scripts/tl_relay.py status 之外的另一半）。 */
    private static JSONObject tlCheck(Context c, String arg) throws Exception {
        JSONObject o;
        try {
            o = Tl.get(c, "/api/app/latest");
            JSONObject r = ok().put("base", Tl.base(c)).put("latest", o);
            if (arg != null && arg.trim().equals("etag")) {   // arg=etag：同一页取两次，第二次带第一次的 ETag，看是不是 304（不写缓存）
                String day = o.optString("day", "");
                String path = day.isEmpty() ? "/index.html" : "/" + day + ".html";
                long t0 = SystemClock.elapsedRealtime();
                Tl.Page p1 = Tl.getPage(c, path, null);
                long t1 = SystemClock.elapsedRealtime();
                Tl.Page p2 = Tl.getPage(c, path, p1.etag);
                long t2 = SystemClock.elapsedRealtime();
                r.put("etag_test", new JSONObject().put("path", path).put("first_chars", p1.text == null ? -1 : p1.text.length()).put("first_ms", t1 - t0)
                        .put("etag", p1.etag == null ? JSONObject.NULL : p1.etag)
                        .put("gzip_etag", p1.etag != null && p1.etag.endsWith("-gzip\""))
                        .put("second_304", p2.text == null).put("second_ms", t2 - t1));
            }
            return r;
        } catch (Tl.Err e) {
            String b;
            try { b = Tl.base(c); } catch (Throwable t) { b = "?"; }
            return err(e.kind + "：" + e.getMessage()).put("base", b);
        }
    }

    private static JSONObject version(Context c, long now) throws Exception {
        PackageInfo pi = c.getPackageManager().getPackageInfo(c.getPackageName(), 0);
        long vc = android.os.Build.VERSION.SDK_INT >= 28 ? pi.getLongVersionCode() : pi.versionCode;
        JSONObject r = ok().put("package", c.getPackageName()).put("versionName", pi.versionName).put("versionCode", vc);
        r.put("installed_at", Store.iso(pi.firstInstallTime)).put("updated_at", Store.iso(pi.lastUpdateTime));
        long built = 0;
        try (java.util.zip.ZipFile z = new java.util.zip.ZipFile(c.getApplicationInfo().sourceDir)) {
            java.util.zip.ZipEntry e = z.getEntry("classes.dex");
            if (e != null) built = e.getTime();
        } catch (Throwable ignored) { }
        r.put("build_time", built > 0 ? Store.iso(built) : JSONObject.NULL);
        r.put("device", Build.MANUFACTURER + " " + Build.MODEL).put("android", Build.VERSION.RELEASE).put("sdk", Build.VERSION.SDK_INT);
        r.put("process_uptime_s", (SystemClock.elapsedRealtime() - Process.getStartElapsedRealtime()) / 1000);
        JSONArray ms = new JSONArray();
        for (String m : METHODS) ms.put(m);
        r.put("methods", ms);
        JSONArray mods = new JSONArray();
        mods.put("glasses");
        for (String m : MODS) mods.put(m);
        r.put("modules", mods);
        JSONArray keys = new JSONArray();
        Set<String> seen = new HashSet<>();
        try {
            for (Defaults.Item it : Defaults.all()) {
                seen.add(it.key);
                int dot = it.key.indexOf('.');
                if (dot > 0) seen.add(it.key.substring(0, dot));   // mod_x_cfg.子键 → 整个 mod_x_cfg 对象也算已登记
                JSONObject o = new JSONObject().put("key", it.key).put("group", it.group == null ? JSONObject.NULL : it.group)
                        .put("label", it.label == null ? JSONObject.NULL : it.label).put("default", it.def == null ? JSONObject.NULL : it.def)
                        .put("type", String.valueOf(it.type));
                keys.put(o);
            }
        } catch (Throwable t) { r.put("config_keys_error", t.toString()); }
        r.put("config_keys", keys);
        JSONObject cfg = ConfigWatch.readConfig(c);
        JSONArray extra = new JSONArray();
        if (cfg != null) {
            List<String> ks = new ArrayList<>();
            for (java.util.Iterator<String> it = cfg.keys(); it.hasNext(); ) ks.add(it.next());
            Collections.sort(ks);
            for (String k : ks) if (!seen.contains(k)) extra.put(k);
        }
        r.put("config_keys_not_in_defaults", extra);
        return r;
    }

    private static final int FILES_MAX = 300;

    /** files：列 files/ 下某个子目录（空 = files/ 本身）的文件，最多 300 条；只能在 files/ 内。 */
    private static JSONObject files(Context c, String arg) throws Exception {
        File root = Store.root(c);
        String rel = arg == null ? "" : arg.trim();
        while (rel.startsWith("./")) rel = rel.substring(2);
        if (rel.startsWith("/") || rel.indexOf('\0') >= 0 || rel.indexOf('\\') >= 0) return err("子目录要写 files/ 里的相对路径，比如 timeline");
        for (String seg : rel.split("/")) if (seg.equals("..")) return err("路径里不能有 ..");
        File dir = rel.isEmpty() || rel.equals(".") ? root : new File(root, rel);
        String canonRoot = root.getCanonicalPath();
        String canon = dir.getCanonicalPath();
        if (!canon.equals(canonRoot) && !canon.startsWith(canonRoot + File.separator)) return err("只能看 files/ 里面的目录");
        if (!dir.exists()) return err("不存在：" + (rel.isEmpty() ? "." : rel));
        JSONObject r = ok().put("dir", rel.isEmpty() ? "." : rel);
        if (!dir.isDirectory()) {
            r.put("file", new JSONObject().put("name", dir.getName()).put("size", dir.length()).put("mtime", dir.lastModified()));
            return r;
        }
        File[] fs = dir.listFiles();
        if (fs == null) fs = new File[0];
        Arrays.sort(fs, new Comparator<File>() {
            @Override public int compare(File a, File b) { return a.getName().compareTo(b.getName()); }
        });
        int total = fs.length, from = Math.max(0, total - FILES_MAX);
        JSONArray a = new JSONArray();
        for (int i = from; i < total; i++) {
            File f = fs[i];
            JSONObject o = new JSONObject().put("name", f.getName()).put("size", f.isDirectory() ? JSONObject.NULL : (Object) f.length()).put("mtime", f.lastModified());
            if (f.isDirectory()) o.put("dir", true);
            a.put(o);
        }
        r.put("total", total).put("count", a.length()).put("entries", a);
        if (from > 0) r.put("truncated", true).put("skipped_oldest", from).put("note", "目录里超过 " + FILES_MAX + " 项，只列了按名字排最后的 " + FILES_MAX + " 项");
        return r;
    }

    private static final int CONFIRM_MAX_LINES = 3000;

    /** confirm：arg = "b64:" + base64(多行文本)，每行「相对路径<TAB>大小<TAB>sha256」；校验格式后追加到 confirmed/files.txt（已有的相同行不重复）。 */
    private static synchronized JSONObject confirm(Context c, String arg) throws Exception {
        if (arg == null || !arg.startsWith("b64:")) return err("confirm 参数要写成 b64:<base64 的多行文本>，每行：相对路径<TAB>大小<TAB>sha256（app.py confirm 会帮你包好）");
        byte[] raw;
        try { raw = Base64.decode(arg.substring(4), Base64.DEFAULT); }
        catch (IllegalArgumentException e) { return err("base64 解码失败：" + e.getMessage()); }
        if (raw.length > 900_000) return err("确认文本太大（" + raw.length + " 字节），请分批");
        String[] lines = new String(raw, "UTF-8").split("\r?\n");
        List<String> good = new ArrayList<>();
        List<String> bad = new ArrayList<>();
        for (int i = 0; i < lines.length; i++) {
            String ln = lines[i];
            if (ln.trim().isEmpty()) continue;
            String[] p = ln.split("\t", -1);
            String why = null;
            if (p.length != 3) why = "不是三列（相对路径<TAB>大小<TAB>sha256）";
            else if (!validRel(p[0])) why = "路径不合法（要相对路径，不能含 .. 或空段）";
            else if (!p[1].matches("\\d{1,15}")) why = "大小不是数字";
            else if (!p[2].matches("[0-9a-fA-F]{64}")) why = "sha256 不是 64 位十六进制";
            if (why != null) { if (bad.size() < 5) bad.add("第 " + (i + 1) + " 行" + why); continue; }
            good.add(p[0] + "\t" + p[1] + "\t" + p[2].toLowerCase(java.util.Locale.US));
            if (good.size() > CONFIRM_MAX_LINES) return err("一次最多 " + CONFIRM_MAX_LINES + " 行，请分批");
        }
        if (!bad.isEmpty()) return err("确认文本格式不对，没有写入：" + bad);
        if (good.isEmpty()) return err("没有有效行");
        File f = new File(Store.dir(c, "confirmed"), "files.txt");
        String cur = f.exists() ? ConfigWatch.readText(f) : "";
        if (cur == null) cur = "";
        Set<String> have = new HashSet<>(Arrays.asList(cur.split("\r?\n")));
        StringBuilder add = new StringBuilder();
        int added = 0, dup = 0;
        for (String g : good) {
            if (have.contains(g)) { dup++; continue; }
            have.add(g);
            add.append(g).append('\n');
            added++;
        }
        if (added > 0) {
            try (java.io.FileOutputStream w = new java.io.FileOutputStream(f, true)) {
                if (!cur.isEmpty() && !cur.endsWith("\n")) w.write('\n');
                w.write(add.toString().getBytes("UTF-8"));
            }
        }
        Store.log(c, "Ctl confirm 追加 " + added + " 行（重复 " + dup + "）");
        return ok().put("added", added).put("duplicate", dup).put("file", "confirmed/files.txt");
    }

    private static boolean validRel(String s) {
        if (s == null || s.isEmpty() || s.startsWith("/") || s.indexOf('\0') >= 0 || s.indexOf('\\') >= 0) return false;
        for (String seg : s.split("/", -1)) if (seg.isEmpty() || seg.equals(".") || seg.equals("..")) return false;
        return true;
    }

    /** sync_time / read_battery：写 glass_cmd 并叫醒服务，CamService.glassTick 会处理（眼镜没连上时先连）。 */
    private static JSONObject glassSimple(Context c, String cmd, String what) throws Exception {
        ConfigWatch.patchConfig(c, new JSONObject().put("glass_cmd", cmd), "adb", null);
        wake(c);
        return ok().put("queued", cmd).put("note", what + "已排队：服务马上醒来执行，眼镜没连上会先连；结果看 timeline 里 glasses/" + cmd + " 或 cmd_fail");
    }

    /** pause：arg = 分钟数（也可写 90m / 2h）| today（暂停到明天 window_start）| 0（恢复）；空 = 只看现状。 */
    private static JSONObject pause(Context c, String arg, long now) throws Exception {
        JSONObject cfg = readCfgOrThrow(c);
        String a = arg == null ? "" : arg.trim().toLowerCase(java.util.Locale.US);
        if (a.isEmpty()) return pauseInfo(cfg.optLong("pause_until_ms", 0), now, false);
        long until;
        if (a.equals("0") || a.equals("off") || a.equals("resume") || a.equals("恢复")) until = 0;
        else if (a.equals("today") || a.equals("今天")) {
            int sm = 420;
            try {
                String[] hm = cfg.optString("window_start", "07:00").split(":");
                sm = Integer.parseInt(hm[0].trim()) * 60 + Integer.parseInt(hm[1].trim());
            } catch (Throwable ignored) { }
            Calendar cal = Calendar.getInstance();
            cal.setTimeInMillis(now);
            cal.add(Calendar.DAY_OF_YEAR, 1);
            cal.set(Calendar.HOUR_OF_DAY, sm / 60);
            cal.set(Calendar.MINUTE, sm % 60);
            cal.set(Calendar.SECOND, 0);
            cal.set(Calendar.MILLISECOND, 0);
            until = cal.getTimeInMillis();
        } else {
            java.util.regex.Matcher m = java.util.regex.Pattern.compile("(\\d{1,5})\\s*([hm]?)").matcher(a);
            if (!m.matches()) return err("pause 参数要写 分钟数（60、90m、2h）、today 或 0，收到 " + arg);
            long n = Long.parseLong(m.group(1));
            long min = m.group(2).equals("h") ? n * 60 : n;
            if (min < 1 || min > 14_400) return err("暂停时长要在 1 分钟到 10 天之间");
            until = now + min * 60_000L;
        }
        ConfigWatch.patchConfig(c, new JSONObject().put("pause_until_ms", until), "adb", null);
        wake(c);
        return pauseInfo(until, now, true);
    }

    private static JSONObject pauseInfo(long until, long now, boolean changed) throws JSONException {
        JSONObject r = ok().put("changed", changed).put("pause_until_ms", until).put("paused", until > now);
        if (until > now) r.put("pause_until_iso", Store.iso(until)).put("remaining_min", (until - now + 59_999) / 60_000);
        return r;
    }

    /**
     * config_reset：arg = 一个或多个键名（空格或逗号分隔），从 config.json 删掉 = 恢复代码里的缺省值。
     * 子参数写成 mod_loc_cfg.interval_sec（带点）：只删对象里的这一项，对象空了就整个删掉。
     */
    private static JSONObject configReset(Context c, String arg) throws Exception {
        if (arg == null || arg.trim().isEmpty()) return err("config_reset 需要键名，比如 ivl_scale 或 mod_loc_cfg.interval_sec（多个用空格或逗号分隔）");
        JSONObject cfg = readCfgOrThrow(c);
        JSONObject patch = new JSONObject();
        java.util.Map<String, JSONObject> work = new java.util.LinkedHashMap<>();
        List<String> reset = new ArrayList<>(), missing = new ArrayList<>();
        for (String k : arg.trim().split("[\\s,]+")) {
            if (k.isEmpty()) continue;
            if (!k.matches("[A-Za-z0-9_]{1,64}(\\.[A-Za-z0-9_]{1,64})?")) return err("键名不合法：" + k);
            int dot = k.indexOf('.');
            if (dot < 0) {
                if (cfg.has(k)) reset.add(k); else missing.add(k);
                patch.put(k, JSONObject.NULL);
                work.remove(k);
            } else {
                String o = k.substring(0, dot), sub = k.substring(dot + 1);
                JSONObject cur = work.get(o);
                if (cur == null) {
                    JSONObject orig = cfg.optJSONObject(o);
                    cur = orig == null ? null : new JSONObject(orig.toString());
                }
                if (cur == null || !cur.has(sub)) { missing.add(k); continue; }
                cur.remove(sub);
                work.put(o, cur);
                reset.add(k);
            }
        }
        for (java.util.Map.Entry<String, JSONObject> e : work.entrySet()) {
            if (patch.has(e.getKey()) && patch.isNull(e.getKey())) continue;   // 整个对象已经要删了
            patch.put(e.getKey(), e.getValue().length() == 0 ? JSONObject.NULL : e.getValue());
        }
        // 整个 mod_notif_cfg 被恢复时，聊天通知记不记内容这一项留着；点名恢复它（mod_notif_cfg.chat_preview）的照常恢复
        if (reset.contains("mod_notif_cfg")) Migrate.keepChatChoice(cfg, patch);
        List<String> changed = new ArrayList<>();
        JSONObject merged = patch.length() == 0 ? cfg : ConfigWatch.patchConfig(c, patch, "adb", changed);
        if (!changed.isEmpty()) Store.log(c, "Ctl config_reset(adb) 恢复默认 " + reset);
        return ok().put("reset", new JSONArray(reset)).put("not_in_config", new JSONArray(missing)).put("changed_keys", new JSONArray(changed)).put("config", merged);
    }

    // ---------- 全天录音 ----------

    private static final Set<String> REC_CMDS = new HashSet<>(Arrays.asList("status", "start", "stop", "pause", "resume", "ab", "sim"));

    /**
     * rec：arg = {"cmd":"status|start|stop|pause|resume","minutes":N}（JSON 对象或 "b64:"+base64），也可简写 "stop 30" / "pause:10" / "start"；空 = status。
     * minutes 只对 stop（默认 60）、pause（默认 10）、start（夜间规则拦着时强制录的时长，默认 120）有意义，写 1h/90m 也行。
     * 返回 Rec.command 的 JSON（Rec.status 全量 + ok + cmd）；Rec 说不行（比如 mod_rec 没开）时 ok=false 带 error/hint，原样返回。
     */
    private static JSONObject rec(Context c, String arg) throws Exception {
        String t = arg == null ? "" : arg.trim();
        if (t.startsWith("b64:")) t = new String(Base64.decode(t.substring(4), Base64.DEFAULT), "UTF-8").trim();
        JSONObject args = new JSONObject();
        String cmd = "status";
        Object minutes = null;
        if (t.startsWith("{")) {
            try { args = new JSONObject(t); }
            catch (JSONException e) { return err("rec 参数不是合法 JSON 对象: " + e.getMessage()); }
            cmd = args.optString("cmd", "status");
            minutes = args.opt("minutes");
        } else if (!t.isEmpty()) {
            String[] p = t.split("[:=,\\s]+", 2);
            cmd = p[0];
            if (p.length > 1 && !p[1].trim().isEmpty()) minutes = p[1].trim();
        }
        cmd = cmd.trim().toLowerCase(java.util.Locale.US);
        if (!REC_CMDS.contains(cmd)) return err("rec 的 cmd 要写 status|start|stop|pause|resume|ab，收到 " + cmd);
        int min = 0;
        if (minutes != null && minutes != JSONObject.NULL) {
            if (minutes instanceof Number) min = ((Number) minutes).intValue();
            else {
                java.util.regex.Matcher m = java.util.regex.Pattern.compile("(\\d{1,5})\\s*([hm]?)").matcher(String.valueOf(minutes).trim().toLowerCase(java.util.Locale.US));
                if (!m.matches()) return err("minutes 要写分钟数（30、90m、2h），收到 " + minutes);
                long n = Long.parseLong(m.group(1));
                min = (int) Math.min(Integer.MAX_VALUE, m.group(2).equals("h") ? n * 60 : n);
            }
            if (min < 0 || min > 14_400) return err("minutes 要在 0（用默认）到 14400（10 天）之间");
        }
        JSONObject a = new JSONObject();
        if (min > 0) a.put("minutes", min);
        if (args.has("seconds")) a.put("seconds", args.optInt("seconds", 0));
        if (args.has("reason")) a.put("reason", args.optString("reason", "other"));
        if (args.has("seq")) a.put("seq", args.optBoolean("seq", false));   // ab（四音源同时采集的 A/B 诊断）用
        a.put("by", "adb");
        JSONObject r = Rec.command(c, cmd, a);
        if (!r.has("ok")) r.put("ok", false);
        if (!"status".equals(cmd) && r.optBoolean("ok", false)) Store.log(c, "Ctl rec(adb) " + cmd + (min > 0 ? " " + min + "分钟" : ""));
        return r;
    }

    // ---------- 日志与时间轴 ----------

    private static JSONObject exportLog(Context c, String arg) throws Exception {
        int n = parseInt(arg, 200, 1, 3000);
        File root = Store.root(c);
        List<String> lines = tail(new File(root, "glasscam.log"), n, 800_000, "<- 73");
        if (lines.size() < n) {
            List<String> older = tail(new File(root, "glasscam.log.1"), n - lines.size(), 800_000, "<- 73");
            older.addAll(lines);
            lines = older;
        }
        trimToBudget(lines, 220_000);
        JSONArray a = new JSONArray();
        for (String l : lines) a.put(l);
        return ok().put("count", lines.size()).put("lines", a);
    }

    private static JSONObject timeline(Context c, String arg, long now) throws Exception {
        String date = Store.day(now);
        int n = 50;
        if (arg != null && !arg.trim().isEmpty()) {
            String[] p = arg.trim().split(":", 2);
            String d0 = p[0].trim().replace("-", "");
            if (d0.matches("\\d{8}")) date = d0;
            else if (d0.matches("\\d{1,5}") && p.length == 1) n = parseInt(d0, 50, 1, 2000);
            else if (!d0.isEmpty()) return err("timeline 参数形如 20261015:100（日期:行数），收到 " + arg);
            if (p.length == 2 && !p[1].trim().isEmpty()) n = parseInt(p[1].trim(), 50, 1, 2000);
        }
        File f = new File(new File(Store.root(c), "timeline"), date + ".jsonl");
        JSONObject r = ok().put("date", date).put("exists", f.exists());
        if (f.exists()) r.put("file_bytes", f.length());
        List<String> lines = tail(f, n, 1_500_000, null);
        trimToBudget(lines, 220_000);
        JSONArray a = new JSONArray();
        for (String l : lines) {
            try { a.put(new JSONObject(l)); } catch (Throwable e) { a.put(l); }
        }
        return r.put("count", lines.size()).put("lines", a);
    }

    private static int parseInt(String s, int def, int lo, int hi) {
        int v = def;
        try { if (s != null && !s.trim().isEmpty()) v = Integer.parseInt(s.trim()); } catch (NumberFormatException ignored) { }
        return Math.max(lo, Math.min(hi, v));
    }

    /** 把总字节数（UTF-8，含引号逗号的余量）压到预算内，丢最旧的。 */
    private static void trimToBudget(List<String> lines, int budget) {
        long total = 0;
        for (String l : lines) total += utf8Len(l) + 8;
        while (total > budget && !lines.isEmpty()) total -= utf8Len(lines.remove(0)) + 8;
    }

    private static int utf8Len(String s) {
        int n = 0;
        for (int i = 0; i < s.length(); i++) {
            char ch = s.charAt(i);
            n += ch < 0x80 ? 1 : ch < 0x800 ? 2 : Character.isSurrogate(ch) ? 2 : 3;
        }
        return n;
    }

    /** 读文件尾部最多 maxBytes，去掉含 exclude 的行，返回最后 n 行。 */
    private static List<String> tail(File f, int n, int maxBytes, String exclude) {
        List<String> out = new ArrayList<>();
        if (!f.exists()) return out;
        try (RandomAccessFile r = new RandomAccessFile(f, "r")) {
            long len = r.length();
            long start = Math.max(0, len - maxBytes);
            byte[] buf = new byte[(int) (len - start)];
            r.seek(start);
            r.readFully(buf);
            int off = 0;
            if (start > 0) {   // 从文件中间开始读，第一行是半截，丢掉
                while (off < buf.length && buf[off] != '\n') off++;
                off++;
            }
            if (off >= buf.length) return out;
            String[] ls = new String(buf, off, buf.length - off, "UTF-8").split("\n");
            for (String l : ls) {
                if (l.endsWith("\r")) l = l.substring(0, l.length() - 1);
                if (l.isEmpty()) continue;
                if (exclude != null && l.contains(exclude)) continue;
                out.add(l);
            }
        } catch (Throwable ignored) { }
        if (out.size() > n) out = new ArrayList<>(out.subList(out.size() - n, out.size()));
        return out;
    }
}
