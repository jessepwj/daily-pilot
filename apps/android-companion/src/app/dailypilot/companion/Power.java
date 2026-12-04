package app.dailypilot.companion;

import android.app.ActivityManager;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.SharedPreferences;
import android.net.TrafficStats;
import android.os.BatteryManager;
import android.os.PowerManager;
import android.os.SystemClock;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.File;
import java.io.FileOutputStream;
import java.io.FileReader;
import java.util.HashMap;
import java.util.HashSet;
import java.util.Iterator;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * 耗电记录（mod_power，默认开；App 耗电自己能记，就加个记录功能）。
 *
 * 每个整点（实际是整点后第一次醒来）写一行到 files/power/YYYYMMDD.jsonl，同时往时间轴写一条 power/hour：
 *  - 手机总电量（准）：电量起止、这段时间掉了多少 %（优先用电池计量的 charge counter 做到约 0.03%，对不上整数电量就退回整数），
 *    按亮屏 / 灭屏 / 充电拆开；还有平均电流（只在 App 醒着时取样，偏高）、醒着比例、温度。
 *  - App 自己（估算，误差可能一倍）：系统给普通应用看不到自己的分项电量，所以这里记「用了多久」——录音、GPS、蓝牙扫描、眼镜连接、
 *    热点传输、唤醒、各线程 CPU 秒、流量——再乘 mod_power_cfg 里的典型电流（ma_*）。系统自己的 batterystats 估算在有的小米机型上
 *    被 Wi-Fi 项污染成了天文数字（wifi: 2.27e9），所以不用。拆成 录音 / 定位 / 眼镜 / 其他 四块。
 * 用量来自 Pw（各处打点）、/proc/self/task（线程 CPU）、:notif 进程的 /proc/pid/stat。读不到的项留 0 并在 q 里标出。
 */
final class Power implements Mod {
    static volatile Power inst;

    private static final long GAP_MS = 25 * 60_000L;   // 超过这么久没推进，这段时间的掉电算「中断期间」，不分亮灭屏
    private static final String SRC = "power";

    private Context app;
    private SharedPreferences sp;
    private volatile boolean started;
    private BroadcastReceiver rx;
    private long ticks, rows, errors;
    private String lastErr = "";
    private long lastRowAt;

    // ---- 当前这一行（持久化在 sp "cur"）----
    private long hStart, lastMs;
    private int lastLvl = -1, lvl0 = -1;
    private double lastCnt = -1, cnt0 = -1;
    private boolean screenOn, plugged;
    private long onMs, offMs, plugMs, scrMs, gapMs;
    private double dropOnCnt, dropOffCnt, chgCnt, dropGapCnt;
    private int dropOnLvl, dropOffLvl, chgLvl, dropGapLvl;
    private double maOnSum, maOffSum;
    private int maOnN, maOffN;
    private int tempMax = -1000, mvLast;
    private long up0, el0;
    private Map<String, Long> snap = new HashMap<>();   // 本行起点的 Pw 累计 + 流量

    // ---- CPU 采样（内存）----
    private final Map<Integer, Long> tidLast = new HashMap<>();
    private final Map<Integer, Long> notifLast = new HashMap<>();
    private int notifPid;
    private long notifPidAt;
    private long msPerJiffy = 10;

    Power() { inst = this; }

    @Override public String name() { return SRC; }

    @Override public boolean defaultOn() { return true; }

    @Override public synchronized void start(Context ctx, Cfg cfg) {
        app = ctx.getApplicationContext() != null ? ctx.getApplicationContext() : ctx;
        sp = app.getSharedPreferences("power", Context.MODE_PRIVATE);
        Pw.load(app);
        try { sampleNet(); } catch (Throwable ignored) { }
        try {
            long tck = android.system.Os.sysconf(android.system.OsConstants._SC_CLK_TCK);
            if (tck > 0) msPerJiffy = Math.max(1, 1000 / tck);
        } catch (Throwable ignored) { }
        loadCur();
        long now = System.currentTimeMillis();
        screenOn = interactive();
        plugged = isPlugged();
        if (hStart == 0 || now < hStart || lastMs == 0) newRow(now);
        advance(now);
        if (rx == null) {
            rx = new BroadcastReceiver() {
                @Override public void onReceive(Context c, Intent i) {
                    try { onEvent(i); } catch (Throwable t) { errors++; lastErr = String.valueOf(t); }
                }
            };
            IntentFilter f = new IntentFilter();
            f.addAction(Intent.ACTION_BATTERY_CHANGED);
            f.addAction(Intent.ACTION_SCREEN_ON);
            f.addAction(Intent.ACTION_SCREEN_OFF);
            f.addAction(Intent.ACTION_POWER_CONNECTED);
            f.addAction(Intent.ACTION_POWER_DISCONNECTED);
            try { app.registerReceiver(rx, f); } catch (Throwable t) { Store.log(app, "power 注册广播失败 " + t); rx = null; }
        }
        started = true;
    }

    @Override public synchronized void stop() {
        started = false;
        if (rx != null) { try { app.unregisterReceiver(rx); } catch (Throwable ignored) { } rx = null; }
        try { saveCur(); Pw.save(app); } catch (Throwable ignored) { }
    }

    @Override public long wantNext(long now) {
        if (!started || hStart == 0) return 0;
        return nextBoundary(hStart) + 2000;
    }

    @Override public synchronized void tick(Context ctx, Cfg cfg, long now) {
        if (!started || app == null) return;
        ticks++;
        try { sampleCpu(); } catch (Throwable t) { errors++; lastErr = "cpu: " + t; }
        try { sampleNet(); } catch (Throwable ignored) { }
        advance(now);
        if (now >= nextBoundary(hStart) || now - hStart > 70 * 60_000L) {
            try { closeRow(now, cfg); } catch (Throwable t) { errors++; lastErr = "row: " + t; Store.log(app, "power 写行失败 " + t); newRow(now); }
        }
        Pw.save(app);
        saveCur();
    }

    @Override public synchronized JSONObject health() {
        JSONObject h = new JSONObject();
        try {
            h.put("rows", rows).put("last_row_at", lastRowAt).put("ticks", ticks).put("errors_inner", errors);
            h.put("row_start", hStart).put("level", lastLvl).put("fine", lastCnt > 0);
            if (!lastErr.isEmpty()) h.put("error", lastErr);
        } catch (Throwable ignored) { }
        return h;
    }

    // =====================================================================
    // 手机电量推进
    // =====================================================================

    private void onEvent(Intent i) {
        long now = System.currentTimeMillis();
        String a = i.getAction();
        synchronized (this) {
            if (!started) return;
            advance(now);   // 先按旧状态结算到现在
            if (Intent.ACTION_SCREEN_ON.equals(a)) screenOn = true;
            else if (Intent.ACTION_SCREEN_OFF.equals(a)) screenOn = false;
            else if (Intent.ACTION_POWER_CONNECTED.equals(a)) plugged = true;
            else if (Intent.ACTION_POWER_DISCONNECTED.equals(a)) plugged = false;
            else if (Intent.ACTION_BATTERY_CHANGED.equals(a)) {
                plugged = i.getIntExtra(BatteryManager.EXTRA_PLUGGED, 0) != 0;
                int t = i.getIntExtra(BatteryManager.EXTRA_TEMPERATURE, -1000);
                if (t > tempMax) tempMax = t;
                int mv = i.getIntExtra(BatteryManager.EXTRA_VOLTAGE, 0);
                if (mv > 0) mvLast = mv;
            }
        }
    }

    private synchronized void advance(long now) {
        int lvl = level();
        double cnt = counter();
        if (lastMs == 0 || now < lastMs) { lastMs = now; lastLvl = lvl; lastCnt = cnt; if (lvl0 < 0) { lvl0 = lvl; cnt0 = cnt; } return; }
        long dt = now - lastMs;
        double dCnt = (cnt > 0 && lastCnt > 0) ? lastCnt - cnt : 0;     // 正 = 掉电
        int dLvl = (lvl >= 0 && lastLvl >= 0) ? lastLvl - lvl : 0;
        if (dt > GAP_MS) {
            gapMs += dt;
            if (!plugged) { dropGapCnt += Math.max(0, dCnt); dropGapLvl += Math.max(0, dLvl); }
        } else {
            if (screenOn) scrMs += dt;
            if (plugged) { plugMs += dt; chgCnt += Math.max(0, -dCnt); chgLvl += Math.max(0, -dLvl); }
            else if (screenOn) { onMs += dt; dropOnCnt += Math.max(0, dCnt); dropOnLvl += Math.max(0, dLvl); }
            else { offMs += dt; dropOffCnt += Math.max(0, dCnt); dropOffLvl += Math.max(0, dLvl); }
        }
        if (!plugged) {
            double ma = currentMa();
            if (ma > 0) { if (screenOn) { maOnSum += ma; maOnN++; } else { maOffSum += ma; maOffN++; } }
        }
        lastMs = now; lastLvl = lvl; lastCnt = cnt;
    }

    private int level() {
        try {
            BatteryManager bm = (BatteryManager) app.getSystemService(Context.BATTERY_SERVICE);
            int v = bm.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY);
            if (v >= 0 && v <= 100) return v;
        } catch (Throwable ignored) { }
        return -1;
    }

    /** charge counter：有的机型（如小米）上单位不是 µAh（例如 dumpsys 显示 33% 时是 1106，约 33.5 / %），只当相对值用，和整数电量换算。 */
    private double counter() {
        try {
            BatteryManager bm = (BatteryManager) app.getSystemService(Context.BATTERY_SERVICE);
            long v = bm.getLongProperty(BatteryManager.BATTERY_PROPERTY_CHARGE_COUNTER);
            if (v > 0 && v != Long.MIN_VALUE) return v;
        } catch (Throwable ignored) { }
        return -1;
    }

    private double currentMa() {
        try {
            BatteryManager bm = (BatteryManager) app.getSystemService(Context.BATTERY_SERVICE);
            long v = bm.getLongProperty(BatteryManager.BATTERY_PROPERTY_CURRENT_NOW);
            if (v == Long.MIN_VALUE || v == 0) return -1;
            double ma = Math.abs(v) / 1000.0;
            return ma > 20000 ? -1 : ma;
        } catch (Throwable ignored) { }
        return -1;
    }

    private boolean interactive() {
        try { return ((PowerManager) app.getSystemService(Context.POWER_SERVICE)).isInteractive(); } catch (Throwable t) { return false; }
    }

    private boolean isPlugged() {
        try {
            Intent i = app.registerReceiver(null, new IntentFilter(Intent.ACTION_BATTERY_CHANGED));
            return i != null && i.getIntExtra(BatteryManager.EXTRA_PLUGGED, 0) != 0;
        } catch (Throwable t) { return false; }
    }

    // =====================================================================
    // CPU / 流量采样
    // =====================================================================

    private static long[] parseStat(String s) {
        try {
            int z = s.lastIndexOf(')');
            String[] f = s.substring(z + 2).split(" ");
            // 第 3 个字段 state 是 f[0]；utime 第 14 个 = f[11]，stime = f[12]
            return new long[]{Long.parseLong(f[11]) + Long.parseLong(f[12])};
        } catch (Throwable t) { return null; }
    }

    private static String readAll(String path) {
        try (BufferedReader br = new BufferedReader(new FileReader(path))) { return br.readLine(); }
        catch (Throwable t) { return null; }
    }

    private static String group(String comm, boolean main) {
        if (main) return "ui";
        if (comm.startsWith("gc-rec")) return "rec";
        if (comm.startsWith("gc-loc")) return "loc";
        if (comm.startsWith("gc-events")) return "events";
        if (comm.equals("glasscam")) return "glasses";
        if (comm.startsWith("Binder")) return "binder";
        if (comm.startsWith("pool-")) return "pool";
        if (comm.startsWith("Thread-")) return "worker";
        if (comm.startsWith("RenderThread") || comm.startsWith("hwuiTask")) return "ui";
        if (comm.startsWith("Jit") || comm.startsWith("HeapTask") || comm.startsWith("Finalizer") || comm.startsWith("Reference") || comm.startsWith("Signal")) return "runtime";
        return "other";
    }

    private long procLast = -1;

    private void sampleCpu() {
        int pid = android.os.Process.myPid();
        File[] tasks = new File("/proc/self/task").listFiles();
        if (tasks != null) {
            Set<Integer> alive = new HashSet<>();
            for (File t : tasks) {
                int tid;
                try { tid = Integer.parseInt(t.getName()); } catch (Throwable e) { continue; }
                String s = readAll(t.getPath() + "/stat");
                if (s == null) continue;
                long[] j = parseStat(s);
                if (j == null) continue;
                int a = s.indexOf('('), z = s.lastIndexOf(')');
                String comm = a >= 0 && z > a ? s.substring(a + 1, z) : "";
                alive.add(tid);
                Long last = tidLast.get(tid);
                long d = j[0] - (last == null ? 0 : last);
                tidLast.put(tid, j[0]);
                if (d > 0) Pw.addMs("cpu." + group(comm, tid == pid), d * msPerJiffy);
            }
            tidLast.keySet().retainAll(alive);
        }
        // 整个主进程（含已经结束的线程），用来算「其他」= 总 − 各线程之和
        // 注意不能放进 tidLast：上面 retainAll(alive) 会把它清掉，每次都会把进程累计 CPU 整个再加一遍（10-16 12:00 发现「其他」虚高到 3 核）
        String ps = readAll("/proc/self/stat");
        long[] pj = ps == null ? null : parseStat(ps);
        if (pj != null) {
            long d = pj[0] - (procLast < 0 ? 0 : procLast);
            procLast = pj[0];
            if (d > 0) Pw.addMs("cpu.proc", d * msPerJiffy);
        }
        // :notif 进程
        long now = System.currentTimeMillis();
        if (notifPid == 0 || now - notifPidAt > 5 * 60_000L) {
            notifPidAt = now;
            notifPid = 0;
            try {
                ActivityManager am = (ActivityManager) app.getSystemService(Context.ACTIVITY_SERVICE);
                List<ActivityManager.RunningAppProcessInfo> l = am.getRunningAppProcesses();
                if (l != null) for (ActivityManager.RunningAppProcessInfo p : l) if (p.processName != null && p.processName.endsWith(":notif")) notifPid = p.pid;
            } catch (Throwable ignored) { }
        }
        if (notifPid > 0) {
            String ns = readAll("/proc/" + notifPid + "/stat");
            long[] nj = ns == null ? null : parseStat(ns);
            if (nj == null) notifPid = 0;
            else {
                Long nl = notifLast.get(notifPid);
                long d = nj[0] - (nl == null ? 0 : nl);
                notifLast.put(notifPid, nj[0]);
                if (d > 0) Pw.addMs("cpu.notif", d * msPerJiffy);
            }
        }
    }

    private long netRx, netTx;

    private void sampleNet() {
        int uid = android.os.Process.myUid();
        long rx = TrafficStats.getUidRxBytes(uid), tx = TrafficStats.getUidTxBytes(uid);
        if (rx >= 0) netRx = rx;
        if (tx >= 0) netTx = tx;
    }

    // =====================================================================
    // 一行
    // =====================================================================

    private static long nextBoundary(long t) {
        java.util.Calendar c = java.util.Calendar.getInstance();
        c.setTimeInMillis(t);
        c.set(java.util.Calendar.MINUTE, 0);
        c.set(java.util.Calendar.SECOND, 0);
        c.set(java.util.Calendar.MILLISECOND, 0);
        c.add(java.util.Calendar.HOUR_OF_DAY, 1);
        return c.getTimeInMillis();
    }

    private void newRow(long now) {
        hStart = now; lastMs = now;
        lvl0 = level(); cnt0 = counter(); lastLvl = lvl0; lastCnt = cnt0;
        onMs = offMs = plugMs = scrMs = gapMs = 0;
        dropOnCnt = dropOffCnt = chgCnt = dropGapCnt = 0;
        dropOnLvl = dropOffLvl = chgLvl = dropGapLvl = 0;
        maOnSum = maOffSum = 0; maOnN = maOffN = 0;
        tempMax = -1000;
        up0 = SystemClock.uptimeMillis(); el0 = SystemClock.elapsedRealtime();
        snap = Pw.snapshot();
        snap.put("sys.rx", netRx); snap.put("sys.tx", netTx);
    }

    private long d(Map<String, Long> cur, String k) {
        Long c = cur.get(k), s = snap.get(k);
        long v = (c == null ? 0 : c) - (s == null ? 0 : s);
        return v < 0 ? (c == null ? 0 : c) : v;   // 计数被清零过（重装）就取当前值
    }

    private static double r1(double v) { return Math.round(v * 10) / 10.0; }

    private static double r2(double v) { return Math.round(v * 100) / 100.0; }

    private static double r3(double v) { return Math.round(v * 1000) / 1000.0; }

    /** 生成当前这一行（不改状态）。final=false 是首页看「这一小时到现在」用。 */
    private synchronized JSONObject makeRow(long now, Cfg cfg, boolean fin) throws Exception {
        JSONObject c = cfg == null ? new JSONObject() : cfg.modCfg(SRC);
        double capMah = c.optDouble("capacity_mah", 5000);
        double maRec = c.optDouble("ma_rec", 50), maGps = c.optDouble("ma_gps", 65), maScan = c.optDouble("ma_scan", 12),
                maConn = c.optDouble("ma_conn", 1.5), maXfer = c.optDouble("ma_xfer", 150), maCpu = c.optDouble("ma_cpu", 120),
                maAwake = c.optDouble("ma_awake", 25);
        Map<String, Long> cur = Pw.snapshot();
        cur.put("sys.rx", netRx); cur.put("sys.tx", netTx);
        long durMs = Math.max(1, now - hStart);

        // --- 手机 ---
        int lvl1 = lastLvl;
        double lvlNet = (lvl0 >= 0 && lvl1 >= 0) ? lvl0 - lvl1 : 0;
        double upp = (lastCnt > 0 && lvl1 >= 10) ? lastCnt / lvl1 : -1;   // 计数器单位 / 1%
        double cntDrop = dropOnCnt + dropOffCnt + dropGapCnt;
        int lvlDrop = dropOnLvl + dropOffLvl + dropGapLvl;
        boolean fine = upp > 0 && cntDrop >= 0 && Math.abs(cntDrop / upp - lvlDrop) <= 1.6 && (chgCnt <= 0 || Math.abs(chgCnt / upp - chgLvl) <= 1.6);
        double dropOn = fine ? dropOnCnt / upp : dropOnLvl, dropOff = fine ? dropOffCnt / upp : dropOffLvl, dropGap = fine ? dropGapCnt / upp : dropGapLvl;
        double chg = fine ? chgCnt / upp : chgLvl;
        double drop = dropOn + dropOff + dropGap;
        long upD = SystemClock.uptimeMillis() - up0, elD = Math.max(1, SystemClock.elapsedRealtime() - el0);
        JSONObject ph = new JSONObject();
        ph.put("lvl0", lvl0).put("lvl1", lvl1).put("drop_pct", r2(drop)).put("drop_on_pct", r2(dropOn)).put("drop_off_pct", r2(dropOff))
                .put("drop_gap_pct", r2(dropGap)).put("chg_pct", r2(chg))
                .put("on_s", onMs / 1000).put("off_s", offMs / 1000).put("plug_s", plugMs / 1000).put("scr_s", scrMs / 1000).put("gap_s", gapMs / 1000)
                .put("fine", fine).put("mah", r1(drop * capMah / 100))
                .put("awake_pct", r1(100.0 * Math.min(1, (double) upD / elD)))
                .put("temp_max_c", tempMax > -1000 ? tempMax / 10.0 : JSONObject.NULL).put("mv", mvLast > 0 ? mvLast : JSONObject.NULL);
        if (maOffN > 0) ph.put("ma_off", r1(maOffSum / maOffN)).put("ma_off_n", maOffN);
        if (maOnN > 0) ph.put("ma_on", r1(maOnSum / maOnN)).put("ma_on_n", maOnN);

        // --- App ---
        String[] grp = {"proc", "notif", "ui", "rec", "loc", "events", "glasses", "binder", "pool", "worker", "runtime", "other"};
        JSONObject cpu = new JSONObject();
        double cpuSum = 0;
        for (String g : grp) { double s = d(cur, "cpu." + g) / 1000.0; cpu.put(g, r1(s)); }
        double gThreads = 0;
        for (String g : grp) if (!g.equals("proc") && !g.equals("notif")) gThreads += d(cur, "cpu." + g) / 1000.0;
        double procS = d(cur, "cpu.proc") / 1000.0, notifS = d(cur, "cpu.notif") / 1000.0;
        double otherS = Math.max(0, procS - gThreads);   // 已结束线程的 CPU
        cpu.put("dead", r1(otherS));
        double recS = d(cur, "rec_ms") / 1000.0, gpsS = d(cur, "gps_ms") / 1000.0, scanS = d(cur, "scan_ms") / 1000.0, connS = d(cur, "conn_ms") / 1000.0,
                xferS = d(cur, "xfer_ms") / 1000.0, wakeS = d(cur, "wake_ms") / 1000.0;
        JSONObject appo = new JSONObject();
        appo.put("cpu_s", cpu).put("cpu_total_s", r1(procS + notifS)).put("rec_s", r1(recS)).put("gps_s", r1(gpsS)).put("scan_s", r1(scanS)).put("conn_s", r1(connS))
                .put("xfer_s", r1(xferS)).put("wake_s", r1(wakeS)).put("shots", d(cur, "shots")).put("xfer_kb", d(cur, "xfer_bytes") / 1024)
                .put("rx_kb", d(cur, "sys.rx") / 1024).put("tx_kb", d(cur, "sys.tx") / 1024);

        // --- 估算（mAh = 秒 × mA / 3600）---
        double eRec = (recS * maRec + (d(cur, "cpu.rec") + d(cur, "cpu.pool")) / 1000.0 * maCpu) / 3600;
        double eLoc = (gpsS * maGps + d(cur, "cpu.loc") / 1000.0 * maCpu) / 3600;
        double eGl = (scanS * maScan + connS * maConn + xferS * maXfer + (d(cur, "cpu.glasses") + d(cur, "cpu.binder")) / 1000.0 * maCpu) / 3600;
        double otherCpu = (d(cur, "cpu.events") + d(cur, "cpu.worker") + d(cur, "cpu.ui") + d(cur, "cpu.runtime") + d(cur, "cpu.other") + d(cur, "cpu.notif")) / 1000.0 + otherS;
        double eOth = (otherCpu * maCpu + wakeS * maAwake) / 3600;
        double eApp = eRec + eLoc + eGl + eOth;
        JSONObject est = new JSONObject();
        est.put("rec_mah", r2(eRec)).put("loc_mah", r2(eLoc)).put("glasses_mah", r2(eGl)).put("other_mah", r2(eOth)).put("app_mah", r2(eApp))
                .put("app_pct", r3(eApp / capMah * 100));
        double offMah = dropOff * capMah / 100;
        if (offMah > 0.5) est.put("share_of_off", r2(eApp / offMah));   // App 估算占灭屏掉电的比例（灭屏时间里 App 的用量可能不到全部，仅作参考）

        JSONArray q = new JSONArray();
        q.put(fine ? "phone:fine" : "phone:level_only");
        q.put("app:estimate");
        if (gapMs > 0) q.put("gap");
        if (mvLast <= 0) q.put("no_voltage");
        if (maOffN == 0 && maOnN == 0) q.put("no_current");

        JSONObject o = new JSONObject();
        o.put("v", 1).put("ts", hStart).put("end", now).put("dur_s", durMs / 1000).put("partial", !fin).put("phone", ph).put("app", appo).put("est", est).put("q", q);
        return o;
    }

    private void closeRow(long now, Cfg cfg) throws Exception {
        advance(now);
        JSONObject o = makeRow(now, cfg, true);
        File f = new File(Store.dir(app, SRC), Store.day(hStart) + ".jsonl");
        try (FileOutputStream w = new FileOutputStream(f, true)) { w.write((o.toString() + "\n").getBytes("UTF-8")); }
        JSONObject ph = o.getJSONObject("phone"), ap = o.getJSONObject("app"), es = o.getJSONObject("est");
        JSONObject td = new JSONObject();
        td.put("from", hStart).put("dur_s", o.optLong("dur_s")).put("lvl0", ph.opt("lvl0")).put("lvl1", ph.opt("lvl1")).put("drop_pct", ph.opt("drop_pct"))
                .put("drop_off_pct", ph.opt("drop_off_pct")).put("drop_on_pct", ph.opt("drop_on_pct")).put("on_min", ph.optLong("on_s") / 60)
                .put("plug_min", ph.optLong("plug_s") / 60).put("fine", ph.opt("fine")).put("app_mah", es.opt("app_mah")).put("app_pct", es.opt("app_pct"))
                .put("rec_mah", es.opt("rec_mah")).put("loc_mah", es.opt("loc_mah")).put("glasses_mah", es.opt("glasses_mah")).put("other_mah", es.opt("other_mah"))
                .put("rec_s", ap.opt("rec_s")).put("gps_s", ap.opt("gps_s")).put("cpu_s", ap.opt("cpu_total_s")).put("estimate", true);
        Timeline.addAt(app, now, SRC, "hour", td);
        rows++;
        lastRowAt = now;
        invalidate();
        newRow(now);
    }

    // =====================================================================
    // 持久化当前行
    // =====================================================================

    private void saveCur() {
        try {
            JSONObject o = new JSONObject();
            o.put("hStart", hStart).put("lastMs", lastMs).put("lastLvl", lastLvl).put("lvl0", lvl0).put("lastCnt", lastCnt).put("cnt0", cnt0)
                    .put("screenOn", screenOn).put("plugged", plugged).put("onMs", onMs).put("offMs", offMs).put("plugMs", plugMs).put("scrMs", scrMs).put("gapMs", gapMs)
                    .put("dropOnCnt", dropOnCnt).put("dropOffCnt", dropOffCnt).put("chgCnt", chgCnt).put("dropGapCnt", dropGapCnt)
                    .put("dropOnLvl", dropOnLvl).put("dropOffLvl", dropOffLvl).put("chgLvl", chgLvl).put("dropGapLvl", dropGapLvl)
                    .put("maOnSum", maOnSum).put("maOffSum", maOffSum).put("maOnN", maOnN).put("maOffN", maOffN).put("tempMax", tempMax).put("mvLast", mvLast)
                    .put("up0", up0).put("el0", el0).put("rows", rows).put("lastRowAt", lastRowAt);
            JSONObject s = new JSONObject();
            for (Map.Entry<String, Long> e : snap.entrySet()) s.put(e.getKey(), e.getValue());
            o.put("snap", s);
            sp.edit().putString("cur", o.toString()).apply();
        } catch (Throwable ignored) { }
    }

    private void loadCur() {
        try {
            String s = sp.getString("cur", "");
            if (s.isEmpty()) return;
            JSONObject o = new JSONObject(s);
            hStart = o.optLong("hStart"); lastMs = o.optLong("lastMs"); lastLvl = o.optInt("lastLvl", -1); lvl0 = o.optInt("lvl0", -1);
            lastCnt = o.optDouble("lastCnt", -1); cnt0 = o.optDouble("cnt0", -1);
            onMs = o.optLong("onMs"); offMs = o.optLong("offMs"); plugMs = o.optLong("plugMs"); scrMs = o.optLong("scrMs"); gapMs = o.optLong("gapMs");
            dropOnCnt = o.optDouble("dropOnCnt"); dropOffCnt = o.optDouble("dropOffCnt"); chgCnt = o.optDouble("chgCnt"); dropGapCnt = o.optDouble("dropGapCnt");
            dropOnLvl = o.optInt("dropOnLvl"); dropOffLvl = o.optInt("dropOffLvl"); chgLvl = o.optInt("chgLvl"); dropGapLvl = o.optInt("dropGapLvl");
            maOnSum = o.optDouble("maOnSum"); maOffSum = o.optDouble("maOffSum"); maOnN = o.optInt("maOnN"); maOffN = o.optInt("maOffN");
            tempMax = o.optInt("tempMax", -1000); mvLast = o.optInt("mvLast");
            up0 = o.optLong("up0"); el0 = o.optLong("el0"); rows = o.optLong("rows"); lastRowAt = o.optLong("lastRowAt");
            JSONObject sn = o.optJSONObject("snap");
            snap = new HashMap<>();
            if (sn != null) for (Iterator<String> it = sn.keys(); it.hasNext(); ) { String k = it.next(); snap.put(k, sn.optLong(k)); }
            // 手机重启过：开机以来的时钟（uptime/elapsed）比存的小，这一行的醒着比例不可信，从现在重新起算
            if (SystemClock.elapsedRealtime() < el0) { up0 = SystemClock.uptimeMillis(); el0 = SystemClock.elapsedRealtime(); }
        } catch (Throwable t) { hStart = 0; lastMs = 0; }
    }

    // =====================================================================
    // 汇总（首页、Report、Ctl power 用）
    // =====================================================================

    private static long sumAt; private static JSONObject sumVal;
    private static void invalidate() { sumAt = 0; }

    private static final String[] SUM_KEYS = {"drop_pct", "drop_on_pct", "drop_off_pct", "chg_pct", "mah", "on_s", "off_s", "plug_s", "gap_s"};

    /**
     * 今天和最近几天的汇总：{today:{…}, hour_now:{…}, days:[{day,…}], hours:[今天每小时], coef, notes}。
     * 读 power/*.jsonl，加上当前这一小时（partial）；20 秒缓存。后台线程调用（要读文件）。
     */
    static synchronized JSONObject summary(Context ctx, int days) {
        long now = System.currentTimeMillis();
        if (sumVal != null && now - sumAt < 20_000L && sumVal.optInt("days_n", 0) == days) return sumVal;
        JSONObject r = new JSONObject();
        try {
            Cfg cfg = Cfg.load(ctx);
            Power p = inst;
            JSONObject live = null;
            if (p != null && p.started) {
                try { synchronized (p) { p.advance(now); live = p.makeRow(now, cfg, false); } } catch (Throwable ignored) { }
            }
            JSONArray dayArr = new JSONArray();
            JSONArray hours = new JSONArray();
            JSONObject today = null;
            String todayKey = Store.day(now);
            for (int i = 0; i < days; i++) {
                String dk = Store.day(now - i * 86_400_000L);
                JSONObject agg = new JSONObject();
                agg.put("day", dk);
                List<JSONObject> rs = readRows(new File(new File(Store.root(ctx), SRC), dk + ".jsonl"));
                if (i == 0 && live != null) rs.add(live);
                for (JSONObject row : rs) {
                    add(agg, row);
                    if (i == 0) hours.put(hourBrief(row));
                }
                agg.put("rows", rs.size());
                if (i == 0) today = agg;
                if (rs.size() > 0) dayArr.put(agg);
            }
            r.put("ok", true).put("t", now).put("today", today == null ? new JSONObject() : today).put("days", dayArr).put("hours", hours);
            if (live != null) r.put("hour_now", live);
            r.put("days_n", days);
            JSONObject coef = new JSONObject();
            JSONObject cc = cfg.modCfg(SRC);
            String[][] dflt = {{"capacity_mah", "5000"}, {"ma_rec", "50"}, {"ma_gps", "65"}, {"ma_scan", "12"}, {"ma_conn", "1.5"}, {"ma_xfer", "150"}, {"ma_cpu", "120"}, {"ma_awake", "25"}};
            for (String[] kv : dflt) coef.put(kv[0], cc.optDouble(kv[0], Double.parseDouble(kv[1])));
            r.put("coef", coef);
            r.put("notes", "手机总电量来自电池计量（charge counter，约 0.03% 粒度，对不上整数电量时退回整数）；App 的 mAh 是估算：按录音/GPS/蓝牙/传输用了多久、线程 CPU 秒乘典型电流，误差可能一倍。");
        } catch (Throwable t) {
            try { r.put("ok", false).put("error", String.valueOf(t)); } catch (Throwable ignored) { }
        }
        sumVal = r; sumAt = now;
        return r;
    }

    private static JSONObject hourBrief(JSONObject row) {
        JSONObject b = new JSONObject();
        try {
            JSONObject ph = row.optJSONObject("phone"), es = row.optJSONObject("est");
            b.put("ts", row.optLong("ts")).put("dur_s", row.optLong("dur_s")).put("partial", row.optBoolean("partial", false));
            if (ph != null) b.put("drop_pct", ph.optDouble("drop_pct")).put("drop_off_pct", ph.optDouble("drop_off_pct")).put("on_s", ph.optLong("on_s")).put("plug_s", ph.optLong("plug_s"));
            if (es != null) b.put("app_mah", es.optDouble("app_mah")).put("app_pct", es.optDouble("app_pct"));
        } catch (Throwable ignored) { }
        return b;
    }

    private static final String[] APP_KEYS = {"rec_s", "gps_s", "scan_s", "conn_s", "xfer_s", "wake_s", "shots", "cpu_total_s"};
    private static final String[] EST_KEYS = {"rec_mah", "loc_mah", "glasses_mah", "other_mah", "app_mah", "app_pct"};

    private static void add(JSONObject agg, JSONObject row) throws Exception {
        JSONObject ph = row.optJSONObject("phone"), ap = row.optJSONObject("app"), es = row.optJSONObject("est");
        if (ph != null) for (String k : SUM_KEYS) agg.put(k, r3(agg.optDouble(k, 0) + ph.optDouble(k, 0)));
        if (ap != null) for (String k : APP_KEYS) agg.put(k, r3(agg.optDouble(k, 0) + ap.optDouble(k, 0)));
        if (es != null) for (String k : EST_KEYS) agg.put(k, r3(agg.optDouble(k, 0) + es.optDouble(k, 0)));
        if (ph != null && !ph.optBoolean("fine", false)) agg.put("coarse_rows", agg.optInt("coarse_rows", 0) + 1);
    }

    private static List<JSONObject> readRows(File f) {
        List<JSONObject> l = new java.util.ArrayList<>();
        try {
            if (!f.exists()) return l;
            try (BufferedReader br = new BufferedReader(new FileReader(f))) {
                String s;
                while ((s = br.readLine()) != null) {
                    s = s.trim();
                    if (s.isEmpty()) continue;
                    try { l.add(new JSONObject(s)); } catch (Throwable ignored) { }
                }
            }
        } catch (Throwable ignored) { }
        return l;
    }
}
