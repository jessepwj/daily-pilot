package app.dailypilot.companion;

import android.app.AppOpsManager;
import android.app.usage.UsageEvents;
import android.app.usage.UsageStatsManager;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.net.wifi.WifiInfo;
import android.net.wifi.WifiManager;
import android.os.BatteryManager;
import android.os.Process;
import android.os.StatFs;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.File;
import java.io.RandomAccessFile;
import java.text.SimpleDateFormat;
import java.util.Calendar;
import java.util.Date;
import java.util.Iterator;
import java.util.Locale;

/**
 * 状态报告（MODULES2.md「报告对象 Report」）：首页、Ctl status/report、Alerts、SelfTest 都读它。
 * 只读文件和系统状态，不联网、不开线程、不持锁，目标 <300ms。键都在，缺数据给 null。
 *
 * 约定：时间一律 epoch 毫秒（long），缺数据 null；*_s 是秒。
 * 数据源：SharedPreferences "gc"（CamService 实时写：电量、拍照、传输、待传）、status.json（连接状态等，最长 5 分钟旧）、
 * health.json（各模块自己的 health）、health/notif.json、cleanup 模块 health、mac_seen.json（Mac 的 app_pull 写）。
 *
 * 结构：compute() 取一次数并生成各节（Built）；build() = compute + SelfTest.evaluate（问题清单与灯色）；
 * SelfTest.run() 复用同一份 Built，所以问题只有一个来源。
 */
final class Report {
    static final String PKG = "app.dailypilot.companion";
    static final String P_DZZ = "com.xyq.DZZ";
    static final long MIN = 60_000L, HOUR = 3_600_000L, DAY = 86_400_000L;

    /** 模块显示名（transfer 是显示用，没有开关）。 */
    static final String[][] LABELS = {
            {"glasses", "眼镜拍照"}, {"care", "看护"}, {"events", "事件"}, {"calllog", "通话"}, {"loc", "定位"},
            {"cleanup", "清理"}, {"notif", "通知"}, {"alerts", "提醒"}, {"morning", "早上提醒"}, {"rec", "全天录音"}, {"power", "耗电记录"}, {"transfer", "传输"}};

    private Report() { }

    // =====================================================================
    // 取数快照
    // =====================================================================

    static final class D {
        Context ctx;
        long now;
        File root;
        SharedPreferences sp;
        JSONObject cfg = new JSONObject();
        boolean cfgExists, cfgBad;
        JSONObject st, hl, nh, seen;          // status / health / health/notif / mac_seen（缺或坏为 null）
        JSONObject mods = new JSONObject();   // health.json 的 mods
        // 配置派生
        boolean enabled = true, atHomeStop = true, noGlasses = false, glassesLowPriority = false;
        int winStart = 420, winEnd = 1320, batteryFloor = 25;
        String place = ""; int intervalSec;   // 拍照策略现在的结论（status.json 的 place / interval_sec）
        long pauseUntil;
        // 状态派生
        long statusAt;                        // status.json 里最近一轮开始时刻（0=没有）
        boolean connected;
        String block;                         // 现在为什么不拍：disabled|paused|night|home；null = 在拍照时段内
        String mode;                          // disabled|paused|night|home|low_battery|moving|still|null
        boolean allowed;                      // block == null
        boolean statusFresh;                  // status.json 不超过 15 分钟
        long lastContact;                     // 最近一次和眼镜有过交互（读到电量/拍照/传输）
        long disconnectedSince;               // 拍照时段内没连上的起点（0=不适用）

        boolean modOn(String name) {
            if (name.equals("glasses")) return enabled;
            return cfg.optBoolean("mod_" + name, !name.equals("rec"));   // 模块缺省都是开，只有全天录音缺省关（Rec.defaultOn）
        }

        JSONObject modCfg(String name) {
            JSONObject o = cfg.optJSONObject("mod_" + name + "_cfg");
            return o == null ? new JSONObject() : o;
        }

        JSONObject careApp(String app) {
            JSONObject care = mods.optJSONObject("care");
            JSONObject apps = care == null ? null : care.optJSONObject("apps");
            return apps == null ? null : apps.optJSONObject(app);
        }
    }

    static D load(Context ctx) {
        D d = new D();
        Context app = ctx.getApplicationContext();
        d.ctx = app != null ? app : ctx;
        d.now = System.currentTimeMillis();
        d.root = Store.root(d.ctx);
        d.sp = d.ctx.getSharedPreferences("gc", Context.MODE_PRIVATE);

        File cf = ConfigWatch.cfgFile(d.ctx);
        d.cfgExists = cf.exists();
        if (d.cfgExists) {
            JSONObject c = ConfigWatch.readObj(cf);
            if (c == null) {   // 可能正好撞上 CamService 原地改写一次性开关：等一下再读一次
                try { Thread.sleep(80); } catch (InterruptedException ignored) { }
                c = ConfigWatch.readObj(cf);
            }
            if (c == null) d.cfgBad = true; else d.cfg = c;
        }
        d.st = ConfigWatch.readObj(new File(d.root, "status.json"));
        d.hl = ConfigWatch.readObj(new File(d.root, "health.json"));
        if (d.hl != null) {
            JSONObject m = d.hl.optJSONObject("mods");
            if (m != null) d.mods = m;
        }
        d.nh = ConfigWatch.readObj(new File(new File(d.root, "health"), "notif.json"));
        d.seen = ConfigWatch.readObj(new File(d.root, "mac_seen.json"));
        derive(d);
        return d;
    }

    /** 由原始数据算出配置派生值、现在为什么不拍、最近一次和眼镜有过交互。纯函数（只读 d），测试可以不带 Context 直接调。 */
    static void derive(D d) {
        JSONObject c = d.cfg;
        d.noGlasses = c.optString("mac", "").trim().isEmpty();   // 没配眼镜地址 = 不使用眼镜
        d.enabled = c.optBoolean("enabled", true) && !d.noGlasses;
        d.glassesLowPriority = c.optBoolean("glasses_low_priority", false);
        d.atHomeStop = c.optBoolean("at_home_stop", true);
        d.winStart = hm(c.optString("window_start", "07:00"), 420);
        d.winEnd = hm(c.optString("window_end", "22:00"), 1320);
        d.batteryFloor = c.optInt("battery_floor", 25);
        d.pauseUntil = c.optLong("pause_until_ms", 0);

        if (d.st != null) {
            d.statusAt = isoMs(d.st.optString("now_iso", ""));
            d.connected = d.st.optBoolean("connected", false);
        }
        d.statusFresh = d.statusAt > 0 && d.now - d.statusAt < 15 * MIN;

        // 现在为什么不拍：和 CamService.blockReason 同一优先级（在家要定位，取 status.json 的判断）
        if (!d.enabled) d.block = "disabled";
        else if (d.pauseUntil > d.now) d.block = "paused";
        else if (!inWindow(d, d.now)) d.block = "night";
        else if (d.atHomeStop && d.st != null && "home".equals(d.st.optString("reason", ""))) d.block = "home";
        d.allowed = d.block == null;
        if (d.block != null) d.mode = d.block;
        else if (d.st == null) d.mode = null;
        else {
            int batt = battery(d);
            if (batt >= 0 && batt < d.batteryFloor && !charging(d)) d.mode = "low_battery";
            else d.mode = d.st.optBoolean("moving", false) ? "moving" : "still";
            d.place = d.st.optString("place", "");
            d.intervalSec = d.st.optInt("interval_sec", 0);
        }
        long contact = Math.max(d.sp.getLong("battAt", 0), Math.max(d.sp.getLong("lastShot", 0), d.sp.getLong("lastTransfer", 0)));
        d.lastContact = d.connected ? Math.max(contact, d.statusAt) : contact;
    }

    static int battery(D d) {
        int b = d.sp.contains("batt") ? d.sp.getInt("batt", -1) : (d.st == null ? -1 : d.st.optInt("battery", -1));
        return b >= 0 && b <= 100 ? b : -1;
    }

    static boolean charging(D d) {
        return d.sp.contains("battCh") ? d.sp.getInt("battCh", 0) != 0 : (d.st != null && d.st.optInt("charging", 0) != 0);
    }

    // =====================================================================
    // 对外
    // =====================================================================

    static final class Built {
        D d;
        JSONObject glasses = new JSONObject(), phone = new JSONObject(), records = new JSONObject(), sync = new JSONObject(), power = new JSONObject();
        JSONObject rec = new JSONObject();   // Rec.status 全量（SelfTest 的录音检查和 records.rec 共用，只取一次）
        JSONArray modules = new JSONArray();
    }

    static JSONObject build(Context ctx) {
        long t0 = System.currentTimeMillis();
        JSONObject r = new JSONObject();
        try {
            Built b = compute(ctx);
            SelfTest.Res res = SelfTest.evaluate(b);
            r = assemble(b, res);
            r.put("cost_ms", System.currentTimeMillis() - t0);
        } catch (Throwable t) {
            long now = System.currentTimeMillis();
            try {
                r = jo("t", now, "iso", Store.iso(now), "version", null, "light", "yellow", "light_reason", "状态报告生成失败：" + t,
                        "problems", new JSONArray(), "glasses", new JSONObject(), "phone", new JSONObject(), "records", new JSONObject(),
                        "sync", new JSONObject(), "modules", new JSONArray(), "power", new JSONObject(), "error", String.valueOf(t));
            } catch (Throwable ignored) { }
            Store.log(ctx, "Report.build 失败 " + t);
        }
        return r;
    }

    static JSONObject assemble(Built b, SelfTest.Res res) throws JSONException {
        long now = b.d.now;
        JSONObject r = new JSONObject();
        add(r, "t", now, "iso", Store.iso(now), "version", version(b.d.ctx));
        r.put("light", res.light()).put("light_reason", res.reason());
        r.put("problems", res.sortedProblems());
        r.put("glasses", b.glasses).put("phone", b.phone).put("records", b.records).put("sync", b.sync);
        r.put("modules", b.modules).put("power", b.power);
        return r;
    }

    /** 取一次数并生成各节；每节单独 try/catch，一节出错不影响其他节（那一节退回「键都在、值都是 null」）。 */
    static Built compute(Context ctx) {
        Built b = new Built();
        b.d = load(ctx);
        D d = b.d;
        b.glasses = nulls(GLASSES_KEYS);
        b.phone = nulls(PHONE_KEYS);
        b.records = emptyRecords();
        b.sync = nulls(SYNC_KEYS);
        b.power = jo("wakes_today", null, "work_ms_today", null, "per_module", new JSONArray());
        try { b.glasses = glassesSection(d); } catch (Throwable t) { Store.log(d.ctx, "Report.glasses 失败 " + t); }
        try { b.phone = phoneSection(d); } catch (Throwable t) { Store.log(d.ctx, "Report.phone 失败 " + t); }
        try { b.rec = Rec.status(d.ctx); } catch (Throwable t) { Store.log(d.ctx, "Report.rec 失败 " + t); }
        try { b.records = recordsSection(d); } catch (Throwable t) { Store.log(d.ctx, "Report.records 失败 " + t); }
        try { b.records.put("rec", recBrief(b.rec)); } catch (Throwable t) { Store.log(d.ctx, "Report.records.rec 失败 " + t); }
        try { b.sync = syncSection(d); } catch (Throwable t) { Store.log(d.ctx, "Report.sync 失败 " + t); }
        try { b.modules = modulesSection(d, b); } catch (Throwable t) { Store.log(d.ctx, "Report.modules 失败 " + t); }
        try { b.power = powerSection(d); } catch (Throwable t) { Store.log(d.ctx, "Report.power 失败 " + t); }
        return b;
    }

    static final String[] GLASSES_KEYS = {"enabled", "link_state", "link_text", "connected", "battery", "charging", "battery_at", "battery_age_s", "battery_text", "rssi",
            "firmware", "mode", "mode_text", "last_shot", "shots_today", "pending", "last_transfer", "next_wake", "wearing", "recording", "paused_until", "disconnected_s",
            "status_age_s", "dzz_foreground", "xfer_fails", "connect_fails"};
    static final String[] PHONE_KEYS = {"battery", "charging", "free_gb", "free_low", "network", "tailscale", "tailscale_down_s", "home", "home_basis"};
    static final String[] SYNC_KEYS = {"last_pull_ms", "last_confirm_ms", "backlog_files", "backlog_mb", "oldest_days", "delete_date", "unconfirmed_days", "dry_run"};

    static JSONObject nulls(String... keys) {
        JSONObject o = new JSONObject();
        for (String k : keys) add(o, k, null);
        return o;
    }

    static JSONObject emptyRecords() {
        return jo("recorder", nulls("state", "evidence"), "location", nulls("last_ts", "acc", "age_s", "gpslogger"), "notif", nulls("alive", "today", "last_ts"),
                "rec", nulls(REC_KEYS));
    }

    /** records.rec 的键：Rec.status 的精简版（RECORDING.md §3），键都在，缺数据是 null。 */
    static final String[] REC_KEYS = {"enabled", "state", "state_reason", "should_record", "down_ms", "today_rec_ms", "today_pause_count", "today_segments",
            "source", "svc_alive", "file", "seg_start_ms", "silenced", "pause_reason"};

    /** Rec.status 全量 → 精简版（只取 REC_KEYS，缺的给 null）。 */
    static JSONObject recBrief(JSONObject full) {
        JSONObject o = new JSONObject();
        for (String k : REC_KEYS) add(o, k, full == null || !full.has(k) || full.isNull(k) ? null : full.opt(k));
        return o;
    }

    // =====================================================================
    // 眼镜
    // =====================================================================

    static JSONObject glassesSection(D d) throws JSONException {
        long now = d.now;
        SharedPreferences sp = d.sp;
        JSONObject st = d.st;
        int batt = battery(d);
        boolean chg = charging(d);
        long battAt = sp.getLong("battAt", 0);
        long lastShot = sp.getLong("lastShot", 0), lastXfer = sp.getLong("lastTransfer", 0);
        long sched = sp.getLong("schedAt", 0);
        if (sched <= 0 && st != null) sched = isoMs(st.optString("next_wake", ""));
        String rec = sp.getLong("recUntil", 0) > now ? sp.getString("recKind", "") : "";
        if (rec.isEmpty() && st != null && !st.isNull("recording") && st.has("recording")) rec = st.optString("recording", "");

        // 连接状态
        String linkState = "unknown";
        if (st != null) linkState = st.optString("link_state", d.connected ? "connected" : "unknown");
        if (d.connected) linkState = "connected";
        Boolean dzz = null;
        if (d.allowed && !d.connected && d.st != null) dzz = dzzRecent(d.ctx, now);
        String linkText = linkText(d, linkState, dzz);

        // 拍照时段内没连上多久
        Object disconnectedS = null;
        if (d.allowed && d.st != null && !d.connected && d.enabled) {
            long since = Math.max(d.lastContact, okSince(d));
            if (since <= 0) since = windowStartBefore(d, now);
            d.disconnectedSince = since;
            disconnectedS = Math.max(0, (now - since) / 1000);
        }

        String batteryText = null;
        if (batt >= 0) {
            String at = battAt > 0 ? "，" + hm(battAt) : "";
            batteryText = d.connected ? batt + "%" + (battAt > 0 ? at + " 读取" : "") : "上次读到 " + batt + "%" + at;
        }

        int rssi = st == null ? 0 : st.optInt("rssi", 0);
        String fw = sp.getString("fw", "");
        if (fw.isEmpty() && st != null) fw = st.optString("fw", "");
        JSONObject g = jo(
                "enabled", d.enabled,
                "low_priority", d.glassesLowPriority,
                "link_state", st == null ? null : linkState,
                "link_text", st == null ? "还没有状态（服务可能没跑过）" : linkText,
                "connected", st == null ? null : (Object) d.connected,
                "battery", batt >= 0 ? (Object) batt : null,
                "charging", batt >= 0 ? (Object) chg : null,
                "battery_at", ts(battAt),
                "battery_age_s", battAt > 0 ? (Object) Math.max(0, (now - battAt) / 1000) : null,
                "battery_text", batteryText,
                "rssi", rssi != 0 ? (Object) rssi : null,
                "firmware", fw.isEmpty() ? null : fw,
                "mode", d.mode,
                "mode_text", modeText(d, rec),
                "last_shot", ts(lastShot),
                "shots_today", sp.getInt("shots_" + Store.day(now), 0),
                "pending", sp.getInt("pending", 0),
                "last_transfer", ts(lastXfer),
                "next_wake", ts(sched),
                "wearing", null,
                "recording", rec.isEmpty() ? null : rec,
                "paused_until", d.pauseUntil > now ? (Object) d.pauseUntil : null,
                "disconnected_s", disconnectedS,
                "status_age_s", d.statusAt > 0 ? (Object) Math.max(0, (now - d.statusAt) / 1000) : null,
                "dzz_foreground", dzz,
                "xfer_fails", st == null ? null : (Object) st.optInt("xfer_fails", 0),
                "connect_fails", st == null ? null : (Object) st.optInt("connect_fails", 0));
        return g;
    }

    static String linkText(D d, String linkState, Boolean dzz) {
        if (d.connected) return "已连接";
        if (d.block != null) return "未连接（" + modeText(d, "") + "，正常）";
        if (Boolean.TRUE.equals(dzz)) return "被 DZZ 占用（DZZ 最近 10 分钟在前台）";
        switch (linkState) {
            case "no_scan": return "扫描中没找到（没开机、太远或被别的 App 占着）";
            case "bt_off": return "蓝牙没开";
            case "gatt_timeout": return "连接超时";
            case "no_service": return "连上后没找到眼镜服务";
            default: return d.glassesLowPriority ? "没连着（戴上或开机后，它会自己来找手机）" : "没连上（原因不明）";
        }
    }

    static String modeText(D d, String rec) {
        if ("video".equals(rec)) return "录像中";
        if ("audio".equals(rec)) return "录音中";
        String m = d.mode;
        if (m == null) return "—";
        switch (m) {
            case "disabled": return d.noGlasses ? "未配置眼镜（不用眼镜可忽略）" : "拍照已关闭";
            case "paused": return "手动暂停到 " + pauseText(d.pauseUntil, d.now);
            case "night": return "夜间停拍";
            case "home": return "在家停拍";
            case "low_battery": return "电量低停拍";
            case "moving": case "still": {
                String at = d.place == null || d.place.isEmpty() ? "" : d.place + "，";
                if (d.intervalSec <= 0) return at + "自动拍照已关";
                return at + (m.equals("moving") ? "走动，" : "") + "约每 " + minText(d.intervalSec) + "拍一张";
            }
            default: return m;
        }
    }

    private static String minText(int sec) {
        if (sec <= 0) return "—";
        if (sec % 60 == 0) return (sec / 60) + " 分钟";
        return sec + " 秒";
    }

    private static String pauseText(long until, long now) {
        Calendar a = Calendar.getInstance(), b = Calendar.getInstance();
        a.setTimeInMillis(now);
        b.setTimeInMillis(until);
        if (a.get(Calendar.DAY_OF_YEAR) == b.get(Calendar.DAY_OF_YEAR) && a.get(Calendar.YEAR) == b.get(Calendar.YEAR)) return hm(until);
        a.add(Calendar.DAY_OF_YEAR, 1);
        if (a.get(Calendar.DAY_OF_YEAR) == b.get(Calendar.DAY_OF_YEAR) && a.get(Calendar.YEAR) == b.get(Calendar.YEAR)) return "明天 " + hm(until);
        return new SimpleDateFormat("MM-dd HH:mm", Locale.US).format(new Date(until));
    }

    // ---- 拍照时段内「状态变成可拍」的时刻（读 events 里 CamService 记的 state 行，按文件长度缓存）----
    private static String okCacheKey = "";
    private static long okCacheVal;

    static synchronized long okSince(D d) {
        try {
            for (int back = 0; back < 2; back++) {
                File f = new File(new File(d.root, "events"), Store.day(d.now - back * DAY) + ".jsonl");
                if (!f.exists() || f.length() == 0) continue;
                String key = f.getPath() + "|" + f.length() + "|" + f.lastModified();
                if (key.equals(okCacheKey)) return okCacheVal;
                long val = 0;
                boolean found = false;
                String[] lines = tail(f, 96 * 1024);
                for (int i = lines.length - 1; i >= 0 && !found; i--) {
                    String ln = lines[i];
                    if (!ln.contains("\"ev\":\"state\"")) continue;
                    try {
                        JSONObject o = new JSONObject(ln);
                        if (!"state".equals(o.optString("ev"))) continue;
                        found = true;
                        if ("ok".equals(o.optString("reason"))) val = o.optLong("t", 0);
                    } catch (Throwable ignored) { }
                }
                if (found || back == 1) { okCacheKey = key; okCacheVal = val; return val; }
            }
        } catch (Throwable ignored) { }
        return 0;
    }

    /** 最近一次拍照窗口开始的时刻（找不到别的起点时的兜底）。 */
    static long windowStartBefore(D d, long now) {
        Calendar c = Calendar.getInstance();
        c.setTimeInMillis(now);
        c.set(Calendar.HOUR_OF_DAY, d.winStart / 60);
        c.set(Calendar.MINUTE, d.winStart % 60);
        c.set(Calendar.SECOND, 0);
        c.set(Calendar.MILLISECOND, 0);
        long t = c.getTimeInMillis();
        if (t > now) t -= DAY;
        return t;
    }

    static boolean inWindow(D d, long t) {
        Calendar c = Calendar.getInstance();
        c.setTimeInMillis(t);
        int m = c.get(Calendar.HOUR_OF_DAY) * 60 + c.get(Calendar.MINUTE);
        return d.winStart <= d.winEnd ? (m >= d.winStart && m < d.winEnd) : (m >= d.winStart || m < d.winEnd);
    }

    // ---- DZZ 是否最近 10 分钟在前台（UsageStats，缓存 30 秒；没授权返回 null）----
    private static long dzzCheckedAt;
    private static Boolean dzzVal;

    static synchronized Boolean dzzRecent(Context c, long now) {
        if (dzzCheckedAt != 0 && now - dzzCheckedAt < 30_000L && now >= dzzCheckedAt) return dzzVal;
        dzzCheckedAt = now;
        dzzVal = null;
        try {
            if (!usageGranted(c)) return null;
            UsageStatsManager usm = (UsageStatsManager) c.getSystemService(Context.USAGE_STATS_SERVICE);
            UsageEvents ev = usm.queryEvents(now - 90 * MIN, now);
            UsageEvents.Event e = new UsageEvents.Event();
            int lastType = 0;
            long lastTs = 0;
            while (ev.hasNextEvent()) {
                ev.getNextEvent(e);
                if (!P_DZZ.equals(e.getPackageName())) continue;
                int t = e.getEventType();
                if (t == UsageEvents.Event.MOVE_TO_FOREGROUND || t == UsageEvents.Event.MOVE_TO_BACKGROUND) { lastType = t; lastTs = e.getTimeStamp(); }
            }
            boolean recent = lastType == UsageEvents.Event.MOVE_TO_FOREGROUND || (lastType == UsageEvents.Event.MOVE_TO_BACKGROUND && now - lastTs <= 10 * MIN);
            dzzVal = recent;
        } catch (Throwable ignored) { }
        return dzzVal;
    }

    static boolean usageGranted(Context c) {
        try {
            AppOpsManager ao = (AppOpsManager) c.getSystemService(Context.APP_OPS_SERVICE);
            int mode = android.os.Build.VERSION.SDK_INT >= 29
                    ? ao.unsafeCheckOpNoThrow(AppOpsManager.OPSTR_GET_USAGE_STATS, Process.myUid(), c.getPackageName())
                    : ao.checkOpNoThrow(AppOpsManager.OPSTR_GET_USAGE_STATS, Process.myUid(), c.getPackageName());
            if (mode == AppOpsManager.MODE_DEFAULT) return c.checkSelfPermission("android.permission.PACKAGE_USAGE_STATS") == PackageManager.PERMISSION_GRANTED;
            return mode == AppOpsManager.MODE_ALLOWED;
        } catch (Throwable t) { return false; }
    }

    // =====================================================================
    // 手机
    // =====================================================================

    static JSONObject phoneSection(D d) throws JSONException {
        Integer lv = null;
        boolean chg = false;
        try {
            Intent i = d.ctx.registerReceiver(null, new IntentFilter(Intent.ACTION_BATTERY_CHANGED));
            if (i != null) {
                int l = i.getIntExtra(BatteryManager.EXTRA_LEVEL, -1), sc = i.getIntExtra(BatteryManager.EXTRA_SCALE, 100);
                lv = sc > 0 ? l * 100 / sc : l;
                chg = i.getIntExtra(BatteryManager.EXTRA_PLUGGED, 0) != 0;
            }
        } catch (Throwable ignored) { }
        Double free = freeGb(d.root);
        JSONObject ts = d.careApp("tailscale");
        Boolean tsUp = null;
        Object tsDownS = null;
        if (ts != null) {
            String s = ts.optString("status", "");
            if (Care.OK.equals(s)) tsUp = true;
            else if (Care.DOWN.equals(s)) {
                tsUp = false;
                long since = ts.optLong("down_since", 0);
                if (since > 0) tsDownS = Math.max(0, (d.now - since) / 1000);
            }
        }
        JSONObject p = jo(
                "battery", lv,
                "charging", lv == null ? null : (Object) chg,
                "free_gb", free,
                "free_low", free == null ? null : (Object) (free < minFreeGb(d)),
                "network", network(d),
                "tailscale", tsUp,
                "tailscale_down_s", tsDownS,
                "home", d.st == null || !d.st.has("home") ? null : (Object) d.st.optBoolean("home"),
                "home_basis", d.st == null || !d.st.has("home_basis") ? null : d.st.optString("home_basis"));
        return p;
    }

    static double minFreeGb(D d) {
        double v = d.modCfg("cleanup").optDouble("min_free_gb", 20);
        return Double.isNaN(v) || v < 0 ? 20 : v;
    }

    static Double freeGb(File root) {
        try { return Math.round(new StatFs(root.getPath()).getAvailableBytes() / 1.073741824e8) / 10.0; }
        catch (Throwable t) { return null; }
    }

    static String network(D d) {
        try {
            ConnectivityManager cm = (ConnectivityManager) d.ctx.getSystemService(Context.CONNECTIVITY_SERVICE);
            boolean wifi = false, cell = false;
            for (Network n : cm.getAllNetworks()) {
                NetworkCapabilities nc = cm.getNetworkCapabilities(n);
                if (nc == null || nc.hasTransport(NetworkCapabilities.TRANSPORT_VPN) || !nc.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)) continue;
                if (nc.hasTransport(NetworkCapabilities.TRANSPORT_WIFI)) wifi = true;
                else if (nc.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR)) cell = true;
            }
            if (wifi) {
                String s = null;
                try {
                    WifiManager wm = (WifiManager) d.ctx.getSystemService(Context.WIFI_SERVICE);
                    WifiInfo wi = wm.getConnectionInfo();
                    s = wi == null ? null : wi.getSSID();
                } catch (Throwable ignored) { }
                if (s == null || s.contains("unknown ssid")) s = d.st == null ? null : d.st.optString("ssid", null);
                if (s != null && s.length() >= 2 && s.startsWith("\"") && s.endsWith("\"")) s = s.substring(1, s.length() - 1);
                return s == null || s.isEmpty() || "null".equals(s) ? "Wi-Fi" : s;
            }
            return cell ? "移动数据" : "无网络";
        } catch (Throwable t) { return null; }
    }

    // =====================================================================
    // 别的记录
    // =====================================================================

    static JSONObject recordsSection(D d) throws JSONException {
        JSONObject r = new JSONObject();

        // 录音机
        String state = "不明", evidence = null;
        JSONObject rec = d.careApp("recorder");
        if (rec != null) {
            String s = rec.optString("status", "");
            evidence = rec.optString("basis", null);
            JSONObject sig = rec.optJSONObject("signals");
            int sessions = sig == null ? -1 : sig.optInt("rec_sessions", -1);
            if (Care.OK.equals(s)) {
                if (sessions == 0) { state = "没在录"; evidence = "录音机服务在，但系统里没有录音会话；" + (evidence == null ? "" : evidence); }
                else state = "录音中";
            } else if (Care.DOWN.equals(s)) state = "没在录";
        }
        if (rec != null) r.put("recorder", jo("state", state, "evidence", evidence));   // 小米录音机退出看护后不再输出（10-15 19:30）

        // 定位
        JSONObject loc = d.mods.optJSONObject("loc");
        long fixTs = loc == null ? 0 : loc.optLong("last_fix_ts", 0);
        double acc = loc == null ? -1 : loc.optDouble("last_fix_acc", -1);
        String gps = "retired";   // 没被看护 = 已退役
        JSONObject g = d.careApp("gpslogger");
        if (g != null) {
            String s = g.optString("status", "");
            gps = Care.OK.equals(s) ? "alive" : Care.DOWN.equals(s) ? "dead" : "unknown";
        }
        r.put("location", jo("last_ts", ts(fixTs), "acc", acc >= 0 ? (Object) Math.round(acc) : null,
                "age_s", fixTs > 0 ? (Object) Math.max(0, (d.now - fixTs) / 1000) : null, "gpslogger", gps));

        // 通知
        JSONObject nh = d.nh;
        Boolean alive = null;
        if (nh != null) alive = nh.optBoolean("connected", false) && d.now - nh.optLong("ts", 0) < 20 * MIN;
        long lastEv = nh == null ? 0 : nh.optLong("last_event_ts", 0);
        r.put("notif", jo("alive", alive, "today", d.modOn("notif") ? (Object) notifToday(d) : null, "last_ts", ts(lastEv)));
        return r;
    }

    // ---- 今天收到的通知条数：增量数 notif/今天.jsonl 里 "ev":"post" 的行 ----
    private static String nfDay = "";
    private static long nfOff, nfCount;

    static synchronized long notifToday(D d) {
        try {
            String day = Store.day(d.now);
            File f = new File(new File(d.root, "notif"), day + ".jsonl");
            if (!day.equals(nfDay)) { nfDay = day; nfOff = 0; nfCount = 0; }
            long len = f.length();
            if (len < nfOff) { nfOff = 0; nfCount = 0; }
            if (len > nfOff) {
                try (RandomAccessFile r = new RandomAccessFile(f, "r")) {
                    for (int round = 0; round < 8 && nfOff < len; round++) {
                        int want = (int) Math.min(len - nfOff, 1 << 20);
                        byte[] buf = new byte[want];
                        r.seek(nfOff);
                        r.readFully(buf);
                        int lastNl = -1;
                        for (int k = want - 1; k >= 0; k--) if (buf[k] == '\n') { lastNl = k; break; }
                        if (lastNl < 0) break;   // 一行没写完，下次再数
                        String s = new String(buf, 0, lastNl + 1, "UTF-8");
                        int from = 0, c = 0;
                        while ((from = s.indexOf("\"ev\":\"post\"", from)) >= 0) { c++; from += 10; }
                        nfOff += lastNl + 1;
                        nfCount += c;
                    }
                }
            }
        } catch (Throwable ignored) { }
        return nfCount;
    }

    // =====================================================================
    // 同步与积压
    // =====================================================================

    static JSONObject syncSection(D d) throws JSONException {
        JSONObject s = new JSONObject();
        JSONObject seen = d.seen;
        long pull = seen == null ? 0 : seen.optLong("pull_ms", 0);
        long conf = seen == null ? 0 : seen.optLong("confirm_ms", 0);
        if (conf <= 0) conf = new File(new File(d.root, "confirmed"), "files.txt").lastModified();
        JSONObject cl = d.mods.optJSONObject("cleanup");
        Object files = null, mb = null, oldest = null, del = null;
        if (cl != null && cl.has("unconfirmed_files")) {
            files = cl.optInt("unconfirmed_files", 0);
            mb = cl.optDouble("unconfirmed_mb", 0);
            int unconfDays = unconfirmedDays(d);
            if (!cl.isNull("oldest_unconfirmed_age_days") && cl.has("oldest_unconfirmed_age_days")) {
                long age = cl.optLong("oldest_unconfirmed_age_days", 0);
                oldest = age;
                long dueAt = cl.optLong("delete_at", 0);
                if (dueAt <= 0) {
                    // Cleanup 没给精确删除时刻：用「扫描时刻 - 年龄」估最早文件的起点，保守取早的一天
                    long scan = cl.optLong("last_scan", 0);
                    if (scan <= 0) scan = d.now;
                    dueAt = scan + (unconfDays - age - 1) * DAY;
                }
                del = new SimpleDateFormat("MM-dd", Locale.US).format(new Date(dueAt));
            }
        }
        add(s, "last_pull_ms", ts(pull), "last_confirm_ms", ts(conf),
                "backlog_files", files, "backlog_mb", mb, "oldest_days", oldest, "delete_date", del,
                "unconfirmed_days", unconfirmedDays(d),
                "dry_run", cl == null || !cl.has("dry_run") ? null : (Object) cl.optBoolean("dry_run", true));
        return s;
    }

    static int unconfirmedDays(D d) {
        int v = d.modCfg("cleanup").optInt("unconfirmed_days", 7);
        return v < 1 ? 7 : v;
    }

    // =====================================================================
    // 模块与耗电
    // =====================================================================

    static JSONArray modulesSection(D d, Built b) throws JSONException {
        JSONArray a = new JSONArray();
        JSONObject g = b.glasses;
        long now = d.now;

        // 眼镜拍照：每轮醒来跑一次，status.json 新就算在跑
        a.put(jo("name", "glasses", "label", label("glasses"), "on", d.enabled, "running", d.st == null ? null : (Object) d.statusFresh,
                "last_run_ts", ts(d.statusAt), "errors", null, "last_error", null,
                "today_ticks", d.sp.getInt("wk_" + Store.day(now), 0), "today_tick_ms", d.sp.getLong("wkms_" + Store.day(now), 0),
                "note", g.optString("mode_text", "")));

        String[] names = {"care", "events", "calllog", "loc", "cleanup", "rec"};
        for (String n : names) a.put(modRow(d, n, n.equals("rec") ? recNote(d, b.rec) : noteFor(d, n)));

        // 通知（独立进程，自己的健康文件）
        JSONObject nh = d.nh;
        boolean on = d.modOn("notif");
        String le = nh == null ? "" : nh.optString("last_error", "");
        a.put(jo("name", "notif", "label", label("notif"), "on", on, "running", nh == null ? null : (Object) (nh.optBoolean("connected", false) && now - nh.optLong("ts", 0) < 20 * MIN),
                "last_run_ts", ts(nh == null ? 0 : nh.optLong("last_event_ts", 0)), "errors", nh == null ? null : (Object) nh.optLong("errors", 0),
                "last_error", le.isEmpty() ? null : le, "today_ticks", on ? (Object) notifToday(d) : null, "today_tick_ms", null,
                "note", nh == null ? "通知监听没跑过" : (nh.optBoolean("connected", false) ? "已连接" : "没连上") + (on ? "，今天 " + notifToday(d) + " 条" : "（开关已关）")));

        a.put(modRow(d, "alerts", noteFor(d, "alerts")));
        a.put(modRow(d, "power", noteFor(d, "power")));

        // 传输（显示用）：热点耗时，没有开关
        String day = Store.day(now);
        long lt = d.sp.getLong("lastTransfer", 0);
        int fails = d.st == null ? 0 : d.st.optInt("xfer_fails", 0);
        a.put(jo("name", "transfer", "label", label("transfer"), "on", d.enabled, "running", null, "last_run_ts", ts(lt),
                "errors", d.st == null ? null : (Object) fails, "last_error", null, "today_ticks", null, "today_tick_ms", d.sp.getLong("xfms_" + day, 0),
                "note", "待传 " + d.sp.getInt("pending", 0) + " 张" + (lt > 0 ? "，上次 " + hm(lt) : "，还没传过")));
        return a;
    }

    private static JSONObject modRow(D d, String name, String note) throws JSONException {
        JSONObject h = d.mods.optJSONObject(name);
        boolean on = d.modOn(name);
        String le = h == null ? "" : h.optString("last_error", "");
        long lt = h == null ? 0 : h.optLong("last_tick", 0);
        return jo("name", name, "label", label(name), "on", on, "running", h == null ? null : (Object) h.optBoolean("running", false),
                "last_run_ts", ts(lt), "errors", h == null ? null : (Object) h.optLong("errors", 0), "last_error", le.isEmpty() ? null : le,
                "today_ticks", h == null ? null : (Object) h.optLong("today_ticks", 0), "today_tick_ms", h == null ? null : (Object) h.optLong("today_tick_ms", 0),
                "note", note);
    }

    private static String noteFor(D d, String name) {
        JSONObject h = d.mods.optJSONObject(name);
        if (h == null) return d.hl == null ? "还没有健康数据" : "";
        try {
            switch (name) {
                case "care": {
                    StringBuilder sb = new StringBuilder();
                    String[][] ks = {{"gpslogger", "GPSLogger"}, {"recorder", "录音机"}, {"tailscale", "Tailscale"}};
                    for (String[] k : ks) {
                        JSONObject a = d.careApp(k[0]);
                        if (a == null) continue;
                        if (sb.length() > 0) sb.append(" · ");
                        sb.append(k[1]).append(' ').append(a.optString("status", "?"));
                    }
                    return sb.toString();
                }
                case "events": {
                    String s = "前台应用权限：" + h.optString("usage_access", "?");
                    if (h.has("steps_today")) s += " · 今天 " + h.optLong("steps_today", 0) + " 步";
                    return s;
                }
                case "calllog": return "电话 " + Math.max(h.optInt("calls", 0), Timeline.countToday(d.ctx, "call", "phone_call")) + " 次，网络通话 " + Math.max(h.optInt("voip_calls", 0), Timeline.countToday(d.ctx, "call", "voip_call")) + " 次";
                case "loc": {
                    String s = "今天定位成功 " + Math.max(h.optInt("fix_ok_today", 0), Timeline.countToday(d.ctx, "loc", "fix")) + " 次，失败 " + Math.max(h.optInt("fix_miss", 0), Timeline.countToday(d.ctx, "loc", "miss")) + " 次";
                    if (h.optBoolean("idle", false)) s += "（静止，间隔拉长）";
                    return s;
                }
                case "cleanup": {
                    String s = h.optBoolean("dry_run", true) ? "试运行（不真删）" : "真删已开启";
                    if (h.has("unconfirmed_files")) s += " · 没确认 " + h.optInt("unconfirmed_files", 0) + " 个";
                    return s;
                }
                case "alerts": {
                    long last = h.optLong("last_sent_at", 0);
                    return last > 0 ? "上次提醒 " + hm(last) : "还没有发过提醒";
                }
                case "power": return "每小时一行；已写 " + h.optLong("rows", 0) + " 行" + (h.optBoolean("fine", false) ? "，电量按计数器细算" : "，电量只到整数 %");
                default: return "";
            }
        } catch (Throwable t) { return ""; }
    }

    /** 全天录音一行的说明：状态原因 + 今天已录多久 + 暂停次数。 */
    static String recNote(D d, JSONObject rec) {
        if (!d.modOn("rec")) return "未开启";
        if (rec == null || rec.length() == 0) return "";
        StringBuilder sb = new StringBuilder(rec.optString("state_reason", rec.optString("state", "")));
        long ms = rec.optLong("today_rec_ms", 0);
        if (ms > 0 || rec.optBoolean("svc_alive", false)) sb.append(" · 今天已录 ").append(durText(ms / 1000));
        int pc = rec.optInt("today_pause_count", 0);
        if (pc > 0) sb.append(" · 暂停 ").append(pc).append(" 次");
        return sb.toString();
    }

    static String label(String name) {
        for (String[] l : LABELS) if (l[0].equals(name)) return l[1];
        return name;
    }

    static JSONObject powerSection(D d) throws JSONException {
        String day = Store.day(d.now);
        JSONObject p = new JSONObject();
        p.put("wakes_today", d.sp.getInt("wk_" + day, d.st == null ? 0 : d.st.optInt("wakes_today", 0)));
        p.put("work_ms_today", d.sp.getLong("wkms_" + day, d.st == null ? 0 : d.st.optLong("work_ms_today", 0)));
        p.put("connect_ms_today", d.sp.getLong("conms_" + day, 0)).put("hotspot_ms_today", d.sp.getLong("xfms_" + day, 0));
        JSONArray pm = new JSONArray();
        for (Iterator<String> it = d.mods.keys(); it.hasNext(); ) {
            String n = it.next();
            JSONObject h = d.mods.optJSONObject(n);
            if (h == null) continue;
            pm.put(jo("name", n, "ticks", h.optLong("today_ticks", 0), "ms", h.optLong("today_tick_ms", 0)));
        }
        p.put("per_module", pm);
        try { p.put("battery", Power.summary(d.ctx, 7)); } catch (Throwable t) { p.put("battery", jo("ok", false, "error", String.valueOf(t))); }
        return p;
    }

    // =====================================================================
    // 小工具（SelfTest / Alerts / Ctl 也用）
    // =====================================================================

    private static String verName;

    static synchronized String version(Context c) {
        if (verName == null) {
            try { verName = c.getPackageManager().getPackageInfo(PKG, 0).versionName; }
            catch (Throwable t) { verName = null; }
        }
        return verName;
    }

    /** 键值对造 JSONObject；值为 null 写 JSON null（org.json 的 put(null) 会删键）。 */
    static JSONObject jo(Object... kv) { return add(new JSONObject(), kv); }

    /** 往已有对象里加键值对，null 写成 JSON null。 */
    static JSONObject add(JSONObject o, Object... kv) {
        for (int i = 0; i + 1 < kv.length; i += 2) {
            try { o.put((String) kv[i], kv[i + 1] == null ? JSONObject.NULL : kv[i + 1]); } catch (JSONException ignored) { }
        }
        return o;
    }

    /** 毫秒时间戳：0 或负数当没有，给 JSON null。 */
    static Object ts(long ms) { return ms > 0 ? (Object) ms : null; }

    static String hm(long ms) { return new SimpleDateFormat("HH:mm", Locale.US).format(new Date(ms)); }

    static long isoMs(String iso) {
        if (iso == null || iso.isEmpty() || "null".equals(iso)) return 0;
        try {
            Date t = new SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss.SSSXXX", Locale.US).parse(iso);
            return t == null ? 0 : t.getTime();
        } catch (Throwable e) { return 0; }
    }

    private static int hm(String s, int def) {
        try {
            String[] p = s.split(":");
            return Integer.parseInt(p[0].trim()) * 60 + Integer.parseInt(p[1].trim());
        } catch (Throwable e) { return def; }
    }

    /** 读文件尾部最多 max 字节，按行切（从中间切开的第一行丢掉）。 */
    static String[] tail(File f, int max) throws Exception {
        try (RandomAccessFile r = new RandomAccessFile(f, "r")) {
            long len = r.length();
            long start = Math.max(0, len - max);
            r.seek(start);
            byte[] b = new byte[(int) (len - start)];
            r.readFully(b);
            String[] ls = new String(b, "UTF-8").split("\n");
            if (start > 0 && ls.length > 0) ls[0] = "";
            return ls;
        }
    }

    /** 分钟数的人话：45 分钟、2 小时 10 分钟。 */
    static String durText(long sec) {
        long m = Math.max(0, sec) / 60;
        if (m < 60) return m + " 分钟";
        long h = m / 60;
        return h < 24 ? h + " 小时" + (m % 60 == 0 ? "" : " " + (m % 60) + " 分钟") : (h / 24) + " 天" + (h % 24 == 0 ? "" : " " + (h % 24) + " 小时");
    }
}
