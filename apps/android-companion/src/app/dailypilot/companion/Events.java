package app.dailypilot.companion;

import android.Manifest;
import android.app.AppOpsManager;
import android.app.KeyguardManager;
import android.app.usage.UsageEvents;
import android.app.usage.UsageStatsManager;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.hardware.Sensor;
import android.hardware.SensorEvent;
import android.hardware.SensorEventListener;
import android.hardware.SensorManager;
import android.os.PowerManager;
import android.os.Process;
import android.os.SystemClock;

import org.json.JSONObject;

import java.util.HashMap;
import java.util.Map;
import java.util.concurrent.ScheduledFuture;
import java.util.concurrent.ScheduledThreadPoolExecutor;
import java.util.concurrent.ThreadFactory;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;

/**
 * 事件日志（E 模块之一）：亮屏/黑屏/解锁、前台应用切换、步数段。
 * 全部写 Timeline：screen on|off|unlock|state、app fg|bg、steps segment、device startup|shutdown、events gap。
 * 耗电：屏幕靠动态广播（系统本来就发）；前台应用靠 tick 里 queryEvents 按游标增量读；步数每次 tick 只注册一次性监听，拿到一个值立刻取消。
 * 参数 mod_events_cfg：{"screen":true,"fg":true,"steps":true,"steps_interval_sec":300,"gap_min":60,"backfill_h":12}。
 * 本类还给 CallLog、Loc 提供共用的单线程守护 Executor 和 JSON 小工具（三个都是 E 名下的文件）。
 */
final class Events implements Mod {
    // ---------- 三个事件模块共用 ----------

    private static ScheduledThreadPoolExecutor EXEC;

    /** 共用的单线程守护 Executor（回调、延时任务都放这里；任务必须很短）。 */
    static synchronized ScheduledThreadPoolExecutor exec() {
        if (EXEC == null) {
            ScheduledThreadPoolExecutor e = new ScheduledThreadPoolExecutor(1, new ThreadFactory() {
                @Override public Thread newThread(Runnable r) {
                    Thread t = new Thread(r, "gc-events");
                    t.setDaemon(true);
                    return t;
                }
            });
            e.setRemoveOnCancelPolicy(true);
            EXEC = e;
        }
        return EXEC;
    }

    /** 把一小段活丢进共用线程，异常记日志不外抛。 */
    static void post(final Context ctx, final String tag, final Runnable r) {
        exec().execute(new Runnable() {
            @Override public void run() {
                try { r.run(); } catch (Throwable t) { Store.log(ctx, tag + " 异常 " + t); }
            }
        });
    }

    /** jo("a",1,"b",2) → {"a":1,"b":2}；值为 null 的键不写。 */
    static JSONObject jo(Object... kv) {
        JSONObject o = new JSONObject();
        for (int i = 0; i + 1 < kv.length; i += 2) {
            try { o.put((String) kv[i], kv[i + 1]); } catch (Exception ignored) { }
        }
        return o;
    }

    // ---------- Events 本体 ----------

    private static final String PREFS = "gc_events";
    private static final long SWITCH_GAP_MS = 3000;     // 一个应用暂停后 3 秒内别的活动恢复，算切换；更久算中间有空档（黑屏等）
    private static final long PAUSE_SETTLE_MS = 6000;   // 暂停超过 6 秒还没有下一个恢复，就确认「没有前台应用」
    private static final long TICK_BUDGET_MS = 1200;    // 前台应用一次最多处理这么久，剩下的下一轮接着来

    private final Object lock = new Object();
    private Context app;
    private SharedPreferences sp;
    private PackageManager pkgMgr;
    private PowerManager power;
    private boolean started;

    // 屏幕
    private BroadcastReceiver rcv;
    private volatile int scrState = -1;      // -1 未知，0 黑屏，1 亮屏
    private volatile long scrEvtMs = 0;      // 最近一次收到屏幕广播的时刻
    private long recvStart = 0;              // 本次注册广播的时刻
    private long bfFrom = 0;                 // 注册前最后一条已记屏幕事件的时刻（回填屏幕事件的下限）
    private long scrCount = 0;

    // 前台应用
    private String usageState = "未检查";
    private long fgCount = 0, bgCount = 0, usageLastCostMs = 0;
    private String lastFgPkg = "";
    private final Map<String, String> labels = new HashMap<>();

    // 步数
    private final AtomicBoolean stepBusy = new AtomicBoolean(false);
    private long stepReqMs = 0;
    private SensorEventListener stepListener;
    private SensorManager sensorMgr;
    private ScheduledFuture<?> stepTimer;
    private String stepState = "未读";
    private long stepSegments = 0;

    @Override public String name() { return "events"; }

    @Override public boolean defaultOn() { return true; }

    @Override public void start(Context ctx, Cfg cfg) {
        synchronized (lock) {
            app = ctx.getApplicationContext();
            sp = app.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
            pkgMgr = app.getPackageManager();
            power = (PowerManager) app.getSystemService(Context.POWER_SERVICE);
            sensorMgr = (SensorManager) app.getSystemService(Context.SENSOR_SERVICE);
            started = true;
        }
        exec();
        ensureReceiver(cfg.modCfg("events").optBoolean("screen", true));
    }

    @Override public void stop() {
        synchronized (lock) {
            started = false;
            removeReceiver();
            cancelStepRead("已停止");
        }
    }

    @Override public long wantNext(long now) { return 0; }

    @Override public void tick(Context ctx, Cfg cfg, long now) {
        if (!started) return;
        JSONObject c = cfg.modCfg("events");
        long t0 = System.currentTimeMillis();
        // 空档：上次 tick 距今太久，说明期间服务可能没在跑，屏幕/步数可能有缺口，留个记号
        long prev = sp.getLong("last_tick", 0);
        long gapMs = Math.max(5, c.optLong("gap_min", 60)) * 60_000L;
        if (prev > 0 && now - prev > gapMs) {
            Timeline.addAt(app, now, "events", "gap", jo("from_ts", prev, "to_ts", now, "sec", (now - prev) / 1000));
        }
        sp.edit().putLong("last_tick", now).apply();

        ensureReceiver(c.optBoolean("screen", true));
        checkScreen(now);
        if (c.optBoolean("fg", true)) {
            try { pollUsage(now, t0 + TICK_BUDGET_MS, Math.max(1, c.optLong("backfill_h", 12)) * 3600_000L); }
            catch (Throwable t) { usageState = "出错: " + t; Store.log(app, "events 前台应用查询异常 " + t); }
            usageLastCostMs = System.currentTimeMillis() - t0;
        }
        if (c.optBoolean("steps", true)) {
            try { readSteps(now, Math.max(60, c.optLong("steps_interval_sec", 300)) * 1000L); }
            catch (Throwable t) { stepState = "出错: " + t; Store.log(app, "events 步数异常 " + t); }
        }
    }

    @Override public JSONObject health() {
        JSONObject h = new JSONObject();
        synchronized (lock) {
            try {
                if (sp == null) return h;
                h.put("screen_receiver", rcv != null);
                h.put("screen", scrState == 1 ? "on" : scrState == 0 ? "off" : "unknown");
                h.put("screen_events", scrCount);
                h.put("usage_access", usageState);
                h.put("usage_cursor", sp.getLong("usage_cursor", 0));
                h.put("fg_now", sp.getString("fg_pkg", ""));
                h.put("fg_last", lastFgPkg);
                h.put("fg_events", fgCount);
                h.put("bg_events", bgCount);
                h.put("usage_cost_ms", usageLastCostMs);
                h.put("steps_state", stepState);
                h.put("steps_segments", stepSegments);
                h.put("steps_last_read", sp.getLong("step_ts", 0));
                h.put("steps_today", Store.day(System.currentTimeMillis()).equals(sp.getString("steps_day", "")) ? sp.getLong("steps_today", 0) : 0);
            } catch (Exception ignored) { }
        }
        return h;
    }

    // ---------- ① 屏幕 ----------

    private void ensureReceiver(boolean want) {
        synchronized (lock) {
            if (want && rcv == null && app != null) {
                BroadcastReceiver r = new BroadcastReceiver() {
                    @Override public void onReceive(Context c, Intent i) {
                        final long ts = System.currentTimeMillis();
                        String a = i == null ? null : i.getAction();
                        final String kind = Intent.ACTION_SCREEN_ON.equals(a) ? "on"
                                : Intent.ACTION_SCREEN_OFF.equals(a) ? "off"
                                : Intent.ACTION_USER_PRESENT.equals(a) ? "unlock" : null;
                        if (kind == null) return;
                        if (kind.equals("on")) scrState = 1; else if (kind.equals("off")) scrState = 0;
                        scrEvtMs = ts;
                        post(app, "events 屏幕广播", new Runnable() {
                            @Override public void run() {
                                Timeline.addAt(app, ts, "screen", kind, new JSONObject());
                                scrCount++;
                                sp.edit().putLong("scr_last", ts).apply();
                            }
                        });
                    }
                };
                IntentFilter f = new IntentFilter();
                f.addAction(Intent.ACTION_SCREEN_ON);
                f.addAction(Intent.ACTION_SCREEN_OFF);
                f.addAction(Intent.ACTION_USER_PRESENT);
                app.registerReceiver(r, f);   // 只收系统广播，Android 14 不要求 EXPORTED 标志
                rcv = r;
                recvStart = System.currentTimeMillis();
                bfFrom = sp.getLong("scr_last", 0);
                boolean inter = power != null && power.isInteractive();
                scrState = inter ? 1 : 0;
                boolean locked = false;
                try { locked = ((KeyguardManager) app.getSystemService(Context.KEYGUARD_SERVICE)).isKeyguardLocked(); } catch (Throwable ignored) { }
                Timeline.add(app, "screen", "state", jo("interactive", inter, "locked", locked, "why", "start"));
            } else if (!want && rcv != null) {
                removeReceiver();
            }
        }
    }

    private void removeReceiver() {
        synchronized (lock) {
            if (rcv != null) {
                try { app.unregisterReceiver(rcv); } catch (Throwable ignored) { }
                rcv = null;
                recvStart = 0;
            }
        }
    }

    /** 兜底：广播漏了（进程被杀又起）就按当前真实状态补一条，标 inferred。 */
    private void checkScreen(long now) {
        if (rcv == null || power == null) return;
        boolean inter = power.isInteractive();
        int st = scrState;
        if (st >= 0 && (st == 1) != inter && now - scrEvtMs > 8000) {
            scrState = inter ? 1 : 0;
            Timeline.add(app, "screen", inter ? "on" : "off", jo("inferred", true));
            synchronized (lock) { scrCount++; }
        }
    }

    // ---------- ② 前台应用 ----------

    private boolean usageAllowed() {
        try {
            AppOpsManager ao = (AppOpsManager) app.getSystemService(Context.APP_OPS_SERVICE);
            int mode = android.os.Build.VERSION.SDK_INT >= 29
                    ? ao.unsafeCheckOpNoThrow(AppOpsManager.OPSTR_GET_USAGE_STATS, Process.myUid(), app.getPackageName())
                    : ao.checkOpNoThrow(AppOpsManager.OPSTR_GET_USAGE_STATS, Process.myUid(), app.getPackageName());
            if (mode == AppOpsManager.MODE_DEFAULT) {
                return app.checkSelfPermission(Manifest.permission.PACKAGE_USAGE_STATS) == PackageManager.PERMISSION_GRANTED;
            }
            return mode == AppOpsManager.MODE_ALLOWED;
        } catch (Throwable t) { return false; }
    }

    private String label(String pkg) {
        String l = labels.get(pkg);
        if (l != null) return l;
        try { l = String.valueOf(pkgMgr.getApplicationInfo(pkg, 0).loadLabel(pkgMgr)); } catch (Throwable t) { l = pkg; }
        if (labels.size() > 400) labels.clear();
        labels.put(pkg, l);
        return l;
    }

    private void emitApp(String kind, String pkg, long ts) {
        Timeline.addAt(app, ts, "app", kind, jo("pkg", pkg, "app", label(pkg)));
        if (kind.equals("fg")) { fgCount++; lastFgPkg = pkg; } else bgCount++;
    }

    /**
     * 增量读 UsageEvents（游标存 prefs）。规则：
     * - ACTIVITY_RESUMED 的包名与当前前台不同 → 记 fg；同一应用内换页面不记。
     * - ACTIVITY_PAUSED 的是当前前台 → 先挂起；3 秒内有别的恢复算切换，更久（黑屏、锁屏）确认后记 bg，之后再恢复就再记 fg。
     * - DEVICE_STARTUP/SHUTDOWN 记 device 事件；屏幕事件只在广播漏掉的区间（进程没在跑）里用系统记录回填，标 src=usage。
     */
    private void pollUsage(long now, long budgetEnd, long maxBackMs) {
        if (!usageAllowed()) { usageState = "未授权"; return; }
        usageState = "已授权";
        UsageStatsManager usm = (UsageStatsManager) app.getSystemService(Context.USAGE_STATS_SERVICE);
        if (usm == null) { usageState = "无服务"; return; }
        long cursor = sp.getLong("usage_cursor", 0);
        if (cursor <= 0) { sp.edit().putLong("usage_cursor", now).apply(); return; }   // 第一次只定游标，不回填
        if (now - cursor > maxBackMs) cursor = now - maxBackMs;

        String cur = sp.getString("fg_pkg", "");
        String ppPkg = sp.getString("pp_pkg", "");
        long ppTs = sp.getLong("pp_ts", 0);
        UsageEvents ue = usm.queryEvents(cursor, now);
        UsageEvents.Event e = new UsageEvents.Event();
        long lastTs = 0;
        boolean timeUp = false;
        while (ue != null && ue.hasNextEvent()) {
            if (System.currentTimeMillis() > budgetEnd) { timeUp = true; break; }
            ue.getNextEvent(e);
            int type = e.getEventType();
            long ts = e.getTimeStamp();
            String pkg = e.getPackageName();
            lastTs = ts;
            if (pkg == null) pkg = "";
            switch (type) {
                case UsageEvents.Event.ACTIVITY_RESUMED:
                    if (ppTs > 0 && ts - ppTs > SWITCH_GAP_MS) { emitApp("bg", ppPkg, ppTs); cur = ""; }
                    ppPkg = ""; ppTs = 0;
                    if (!pkg.isEmpty() && !pkg.equals(cur)) { emitApp("fg", pkg, ts); cur = pkg; }
                    break;
                case UsageEvents.Event.ACTIVITY_PAUSED:
                    if (!pkg.isEmpty() && pkg.equals(cur)) { ppPkg = pkg; ppTs = ts; }
                    break;
                case UsageEvents.Event.DEVICE_SHUTDOWN:
                    Timeline.addAt(app, ts, "device", "shutdown", new JSONObject());
                    cur = ""; ppPkg = ""; ppTs = 0;
                    break;
                case UsageEvents.Event.DEVICE_STARTUP:
                    Timeline.addAt(app, ts, "device", "startup", new JSONObject());
                    cur = ""; ppPkg = ""; ppTs = 0;
                    break;
                case UsageEvents.Event.SCREEN_INTERACTIVE:
                case UsageEvents.Event.SCREEN_NON_INTERACTIVE:
                case UsageEvents.Event.KEYGUARD_HIDDEN:
                    if (recvStart > 0 && ts > bfFrom + 2000 && ts < recvStart - 1000) {
                        String k = type == UsageEvents.Event.SCREEN_INTERACTIVE ? "on"
                                : type == UsageEvents.Event.SCREEN_NON_INTERACTIVE ? "off" : "unlock";
                        Timeline.addAt(app, ts, "screen", k, jo("src", "usage"));
                        scrCount++;
                    }
                    break;
                default:
                    break;
            }
        }
        if (!timeUp && ppTs > 0 && now - ppTs > PAUSE_SETTLE_MS) {
            emitApp("bg", ppPkg, ppTs);
            cur = ""; ppPkg = ""; ppTs = 0;
        }
        // 游标：没读完（超时）就停在最后处理的事件之后；读完了就推到「现在往前 2 秒」，给延迟上报的事件留余地
        long newCursor = timeUp ? lastTs + 1 : Math.max(lastTs + 1, now - 2000);
        newCursor = Math.max(newCursor, cursor);
        sp.edit().putLong("usage_cursor", newCursor).putString("fg_pkg", cur)
                .putString("pp_pkg", ppPkg).putLong("pp_ts", ppTs).apply();
    }

    // ---------- ③ 步数段 ----------

    private void readSteps(long now, long intervalMs) {
        if (stepBusy.get()) {
            if (now - stepReqMs > 12_000) cancelStepRead("超时");
            return;
        }
        long last = sp.getLong("step_ts", 0);
        if (last > 0 && now - last < intervalMs - 30_000) return;
        if (android.os.Build.VERSION.SDK_INT >= 29 && app.checkSelfPermission(Manifest.permission.ACTIVITY_RECOGNITION) != PackageManager.PERMISSION_GRANTED) {
            stepState = "未授权 ACTIVITY_RECOGNITION";
            return;
        }
        Sensor s = sensorMgr == null ? null : sensorMgr.getDefaultSensor(Sensor.TYPE_STEP_COUNTER);
        if (s == null) { stepState = "无计步器"; return; }
        if (!stepBusy.compareAndSet(false, true)) return;
        stepReqMs = now;
        final AtomicBoolean got = new AtomicBoolean(false);
        final SensorManager sm = sensorMgr;
        SensorEventListener l = new SensorEventListener() {
            @Override public void onSensorChanged(SensorEvent ev) {
                if (!got.compareAndSet(false, true)) return;
                final long v = (long) ev.values[0];
                final long ts = System.currentTimeMillis();
                try { sm.unregisterListener(this); } catch (Throwable ignored) { }
                post(app, "events 步数回调", new Runnable() {
                    @Override public void run() {
                        onStepValue(v, ts);
                        synchronized (lock) {
                            stepBusy.set(false);
                            stepListener = null;
                            if (stepTimer != null) { stepTimer.cancel(false); stepTimer = null; }
                        }
                    }
                });
            }
            @Override public void onAccuracyChanged(Sensor sensor, int accuracy) { }
        };
        synchronized (lock) {
            // 先登记监听和超时，再注册传感器：回调线程要拿 lock 才能收尾，所以不会抢在登记之前
            stepListener = l;
            stepTimer = exec().schedule(new Runnable() {
                @Override public void run() { cancelStepRead("超时"); }
            }, 10_000, TimeUnit.MILLISECONDS);
            boolean ok;
            try { ok = sm.registerListener(l, s, SensorManager.SENSOR_DELAY_NORMAL); } catch (Throwable t) { ok = false; }
            if (!ok) {
                stepListener = null;
                stepTimer.cancel(false);
                stepTimer = null;
                stepBusy.set(false);
                stepState = "注册失败";
            }
        }
    }

    private void cancelStepRead(String why) {
        synchronized (lock) {
            if (stepListener != null && sensorMgr != null) {
                try { sensorMgr.unregisterListener(stepListener); } catch (Throwable ignored) { }
                stepListener = null;
                stepState = why;
            }
            if (stepTimer != null) { stepTimer.cancel(false); stepTimer = null; }
            stepBusy.set(false);
        }
    }

    /** 计步器是开机以来累计值：与上次读数比增量；值变小或开机时刻变了就是重启过，增量按「开机后全部」算。 */
    private void onStepValue(long v, long ts) {
        synchronized (lock) {
            long lv = sp.getLong("step_val", -1);
            long lts = sp.getLong("step_ts", 0);
            long lboot = sp.getLong("step_boot", 0);
            long boot = ts - SystemClock.elapsedRealtime();
            boolean reset = lv >= 0 && (v < lv || Math.abs(boot - lboot) > 120_000);
            if (lv >= 0 && lts > 0) {
                long delta = reset ? v : v - lv;
                long from = reset ? Math.max(lts, boot) : lts;
                if (delta > 0) {
                    Timeline.addAt(app, ts, "steps", "segment", jo("from_ts", from, "to_ts", ts, "steps", delta, "reset", reset ? Boolean.TRUE : null));
                    stepSegments++;
                    String day = Store.day(ts);
                    long today = day.equals(sp.getString("steps_day", "")) ? sp.getLong("steps_today", 0) : 0;
                    sp.edit().putString("steps_day", day).putLong("steps_today", today + delta).apply();
                }
            }
            sp.edit().putLong("step_val", v).putLong("step_ts", ts).putLong("step_boot", boot).apply();
            stepState = "正常";
        }
    }
}
