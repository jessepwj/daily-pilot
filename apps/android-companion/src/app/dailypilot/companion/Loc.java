package app.dailypilot.companion;

import android.Manifest;
import android.content.Context;
import android.content.pm.PackageManager;
import android.hardware.Sensor;
import android.hardware.SensorEvent;
import android.hardware.SensorEventListener;
import android.hardware.SensorManager;
import android.hardware.TriggerEvent;
import android.hardware.TriggerEventListener;
import android.location.Location;
import android.location.LocationListener;
import android.location.LocationManager;
import android.location.LocationRequest;
import android.net.wifi.WifiInfo;
import android.net.wifi.WifiManager;
import android.os.CancellationSignal;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.PowerManager;
import android.os.SystemClock;

import org.json.JSONObject;

import java.util.ArrayList;
import java.util.concurrent.ScheduledFuture;
import java.util.concurrent.TimeUnit;

/**
 * 定位点（E 模块之三），和 GPSLogger 并跑。写 Timeline（source=loc）：
 * - fix {lat,lon,acc,speed,bearing,provider,mode,fix_age_ms,ms}：自己取的点（ms=取点耗时；移动加密期间的点没有 ms）
 * - passive {同上}：别的应用（GPSLogger 等）取到的点，每 passive_sec 秒最多一条（移动加密期间不记，自己在连续取）
 * - miss {provider,reason,ms}：取点失败（timeout|null|error|no_permission|location_off|no_provider）
 * - mode {mode:"move"|"still",why,...}：进出移动加密的那一刻各一条（why 写原因；转静止时带 dur_s、fixes、max_m、false_alarm、backoff_s）
 * 字段 mode="move"|"still"：这个点是在移动加密期间取的还是平时低频取的。
 *
 * 两档节奏：
 * - 静止（平时）：每 still_interval_sec 秒用 getCurrentLocation 取一次，不持续开 GPS；取点期间自己拿 PARTIAL_WAKE_LOCK，最长 timeout_sec+3 秒。
 *   时间节奏靠 wantNext 告诉 CamService；CamService 本身最短 30 秒才醒一次。
 *   久坐不动（idle_after_min 分钟没走动）再拉长到 idle_interval_sec。
 * - 移动：判定在动就订阅 requestLocationUpdates（GPS_PROVIDER + NETWORK_PROVIDER，minTime=move_interval_sec，minDistance=0），
 *   GPS 优先：有 GPS 点就只记 GPS，GPS 两个间隔没出点才记 NETWORK 点补上；两个提供者合起来大约每 move_interval_sec 秒一个点。
 *   回调在 Events.exec() 里，只做一次内存判断加一次追加写，不拿唤醒锁。移动期间不再主动 getCurrentLocation（除非 still_interval_sec 内一个点都没有）。
 *   只在移动期间订阅，转静止（或没权限、没定位、10 分钟一个点都没来）立刻取消订阅。
 *
 * 怎么进入移动（任一，订阅前都不开 GPS）：
 *   1) 步数簇：本模块自己挂一个 TYPE_STEP_DETECTOR 监听（和 CamService 的并存，事件不唤醒 CPU），记事件真实时刻，
 *      最近 60 秒 ≥ move_steps 步（弱证据）；≥ 4 倍（强证据）。tick 里同样检查最近 90 秒的步数簇。
 *   2) 显著运动传感器 TYPE_SIGNIFICANT_MOTION（硬件一次性触发，会唤醒 CPU，几乎不耗电）：手机在静止档时挂着，触发后进入并再挂（弱证据）。
 *      手机没有这个传感器就只剩 1)、3)。
 *   3) 位置：任何一个点（自己取的或被动收到的）速度 ≥ 2 m/s（强证据），或和上一个点（15 分钟内）的位移 > max(move_m, 两点精度和)（弱证据）。
 *   弱证据受「退避」限制：进入后发现是虚惊（持续不足 15 分钟且离起点不到 100 米，比如在家里走几步），5、10、20、30 分钟内不再因弱证据进入；强证据不受限。
 * 怎么转静止（持续检查：每个连续点回调里 + tick 里；移动期间 wantNext 要求最迟每 2 分钟 tick 一次）：
 *   至少订阅了 still_after_sec 秒，且这么久里 ① 没有步数 ② 没有 ≥ 0.5 m/s 的速度 ③ 位移（窗口内各点到最新点）不超过精度（至少 25 米）。
 *   窗口里不足 2 个点（没数据）不当作静止，要再等一个窗口。
 *   另有两个放弃条件（算虚惊、退避）：订阅 10 分钟一个新点都没来（no_fix，室内搜不到或没后台定位权限）；订阅满 10 分钟仍没离开起点 100 米（no_progress，家里来回走）。
 *
 * 参数 mod_loc_cfg（缺省值都在代码里，config 里没有也能跑）：
 *   move_interval_sec  30    移动时的取点间隔（秒），范围 10..600；0 = 关闭移动加密（回到只有低频取点）
 *   still_interval_sec 300   静止时的取点间隔（秒），最少 30；没写时沿用旧键 interval_sec，再没有就 300
 *   move_gps           true  移动时 GPS+NETWORK 都订；false 只订 NETWORK（省电，精度差）
 *   move_steps         15    最近 60 秒多少步算「在走」（至少 3）
 *   still_after_sec    180   持续多久没有步数、速度和位移，才转静止（至少 60）
 *   其余沿用：timeout_sec 20, idle_after_min 120, idle_interval_sec 900, passive_sec 60, move_m 150, quality "balanced"
 */
final class Loc implements Mod {
    private static final String[] ORDER = { LocationManager.FUSED_PROVIDER, LocationManager.GPS_PROVIDER, LocationManager.NETWORK_PROVIDER };

    private Context app;
    private LocationManager lm;
    private PowerManager.WakeLock wl;
    private volatile boolean started;
    private long startMs;
    private volatile JSONObject cfgNow = new JSONObject();
    private volatile long lastAttempt;

    // 一次取点
    private boolean busy;
    private long fixStartMs;
    private int token;
    private CancellationSignal sig;
    private ScheduledFuture<?> timer;
    private int curIdx;
    private int provIdx, missStreak, altOk;

    // 被动收集
    private LocationListener passiveL;
    private long passiveSecReg = -1;
    private long lastPassiveRec;

    // 「在动」判断用的最近位置
    private double lastLat = Double.NaN, lastLon, lastAcc;
    private long lastMoveMs;
    private long ownTime;
    private double ownLat, ownLon;
    private volatile boolean idle;

    // 统计
    private int okN, missN, passiveN, okToday, costN;
    private String todayKey = "";
    private long costTotal, costMax, lastCost, lastFixTs, lastEnvMiss;
    private float lastFixAcc = -1;
    private String lastMissReason = "", lastProv = "", lastFixProv = "";

    // ---------- 移动加密 ----------
    private static final long MOVE_CHECK_MS = 120_000L;       // 移动期间最迟每 2 分钟 tick 一次，用来判断转静止
    private static final long NO_FIX_GIVEUP_MS = 600_000L;    // 订阅后这么久一个点都没来：放弃，退避
    private static final long MAX_BACKOFF_MS = 1_800_000L;    // 虚惊退避上限
    private static final long NO_PROGRESS_MS = 600_000L;      // 订阅满这么久还没离开起点 100 米（家里来回走、原地踏步）：放弃，退避
    private static final long FALSE_ALARM_MS = 900_000L;      // 持续不足 15 分钟且离起点 < 100 米算虚惊
    private static final double STILL_SPEED = 0.5;            // m/s，低于它算没在动
    private static final int HIST_N = 24;
    private static final int STEP_RING = 128;

    private volatile boolean moving;                          // 连续更新已订阅
    private MoveListener moveL;
    private boolean moveGpsReg, moveNetReg, moveRegGps;
    private boolean gpsAttemptOn;   // 单次取点用的是 GPS provider（耗电记录 Pw 计时中）
    private long moveRegSec;                                  // 订阅时用的间隔（配置变了要重订）
    private long moveSince;
    private String moveWhy = "";
    private long lastMovePointMs;                             // 最近收到任何连续点（不论写没写）
    private long lastMoveWriteMs, lastGpsWriteMs, lastGpsFixMs, lastMoveFixTs, enterRetryAt, lastLatT;
    private int moveSessFixes, moveFixesToday, moveFixesAll, moveEnterN, moveFalseN, moveStaleSkip, falseStreak;
    private String moveDay = "";
    private volatile long noEnterUntil;                       // 虚惊退避：这之前弱证据不进入移动
    private static volatile Loc inst;                         // 给 CamService 的车蓝牙事件用（onCarConnected）
    private double moveStartLat = Double.NaN, moveStartLon, moveMaxDist;
    private String lastMoveErr = "";
    private final ArrayList<double[]> hist = new ArrayList<>();   // {收到时刻, lat, lon, acc(-1 未知), speed(-1 无)}

    // 触发进入移动的传感器
    private SensorManager sm;
    private HandlerThread sht;
    private SensorEventListener stepL;
    private TriggerEventListener trigL;
    private Sensor sigS;
    private volatile boolean sigArmed, stepOk;
    private boolean motionWarned;
    private long lastSigMs;
    private final Object stepLock = new Object();
    private final long[] stepT = new long[STEP_RING];
    private int stepPos;
    private volatile long lastOwnStep;
    private volatile int stepNeed = 15;

    private final class MoveListener implements LocationListener {
        @Override public void onLocationChanged(Location loc) { onMoveLoc(this, loc); }
    }

    @Override public String name() { return "loc"; }

    @Override public boolean defaultOn() { return true; }

    @Override public void start(Context ctx, Cfg cfg) {
        synchronized (this) {
            app = ctx.getApplicationContext();
            lm = (LocationManager) app.getSystemService(Context.LOCATION_SERVICE);
            PowerManager pm = (PowerManager) app.getSystemService(Context.POWER_SERVICE);
            wl = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "glasscam:loc");
            wl.setReferenceCounted(false);
            started = true;
            inst = this;
            startMs = System.currentTimeMillis();
            lastAttempt = 0;
            busy = false;
            cfgNow = cfg.modCfg("loc");
            stepNeed = Math.max(3, cfgNow.optInt("move_steps", 15));
            // 移动状态机从头来（restartAll 会 stop 再 start）
            moving = false;
            moveL = null;
            moveGpsReg = moveNetReg = false;
            Pw.offAll("gps_ms");
            gpsAttemptOn = false;
            noEnterUntil = 0;
            enterRetryAt = 0;
            falseStreak = 0;
            hist.clear();
            motionWarned = false;
        }
        Events.exec();
        ensurePassive(cfgNow);
        try { startMotion(); } catch (Throwable t) { Store.log(app, "loc 注册触发传感器异常 " + t); }
    }

    @Override public void stop() {
        synchronized (this) {
            started = false;
            if (inst == this) inst = null;
            if (busy) {
                busy = false;
                try { if (sig != null) sig.cancel(); } catch (Throwable ignored) { }
                endAttempt();
            }
            removePassive();
            try { leaveMove(System.currentTimeMillis(), "stop", 2); } catch (Throwable ignored) { }
            try { stopMotionLocked(); } catch (Throwable ignored) { }
        }
    }

    @Override public void tick(Context ctx, Cfg cfg, long now) {
        if (!started) return;
        JSONObject c = cfg.modCfg("loc");
        cfgNow = c;
        stepNeed = Math.max(3, c.optInt("move_steps", 15));
        ensurePassive(c);
        if (stepL == null) { try { startMotion(); } catch (Throwable t) { Store.log(app, "loc 补注册步数监听异常 " + t); } }   // 装机后权限晚几秒才回来，开头那次会失败，这里补上
        try { moveTick(now, c); } catch (Throwable t) { Store.log(app, "loc 移动判定异常 " + t); }
        long iv = intervalMs(now, c);
        if (moving && lastMoveWriteMs > 0 && now - lastMoveWriteMs < iv) return;   // 连续更新正在出点，不必再主动取
        if (lastAttempt != 0 && now < lastAttempt + iv - 5000) return;
        attempt(now, c);
    }

    @Override public long wantNext(long now) {
        long iv = intervalMs(now, cfgNow);
        long due = lastAttempt == 0 ? now + 30_000 : lastAttempt + iv;
        if (moving) {
            // 有连续点时不主动取；但最迟 2 分钟要 tick 一次，判断是不是该转静止
            long nextAttempt = Math.max(lastAttempt + iv, lastMoveWriteMs + iv);
            due = Math.min(nextAttempt, now + MOVE_CHECK_MS);
        }
        return Math.max(due, now + 30_000);
    }

    @Override public JSONObject health() {
        JSONObject h = new JSONObject();
        synchronized (this) {
            try {
                if (app == null) return h;
                long now = System.currentTimeMillis();
                h.put("perm_fine", app.checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION) == PackageManager.PERMISSION_GRANTED);
                h.put("perm_bg", app.checkSelfPermission(Manifest.permission.ACCESS_BACKGROUND_LOCATION) == PackageManager.PERMISSION_GRANTED);
                h.put("location_on", locEnabled());
                h.put("interval_now_sec", intervalMs(now, cfgNow) / 1000);
                h.put("idle", idle);
                h.put("next_due", lastAttempt == 0 ? 0 : lastAttempt + intervalMs(now, cfgNow));
                h.put("provider_pref", ORDER[Math.min(provIdx, ORDER.length - 1)]);
                h.put("provider_last", lastProv);
                h.put("fix_ok", okN);
                h.put("fix_ok_today", Store.day(now).equals(todayKey) ? okToday : 0);
                h.put("fix_miss", missN);
                h.put("last_miss", lastMissReason);
                h.put("last_fix_ts", lastFixTs);
                h.put("last_fix_acc", lastFixAcc);
                h.put("last_fix_provider", lastFixProv);
                h.put("last_cost_ms", lastCost);
                h.put("avg_cost_ms", costN == 0 ? 0 : costTotal / costN);
                h.put("max_cost_ms", costMax);
                h.put("cost_total_ms", costTotal);
                h.put("passive_registered", passiveL != null);
                h.put("passive_n", passiveN);
                h.put("busy", busy);
                // 移动加密
                h.put("mode", moving ? "move" : "still");
                h.put("last_move_fix_ts", lastMoveFixTs);
                h.put("move_fixes_today", moveDay.equals(Store.day(now)) ? moveFixesToday : 0);
                h.put("move_fixes_all", moveFixesAll);
                h.put("move_interval_sec", moving ? moveRegSec : moveSec(cfgNow));
                h.put("move_since", moving ? moveSince : 0);
                h.put("move_why", moveWhy);
                h.put("move_regs", (moveGpsReg ? "gps" : "") + (moveGpsReg && moveNetReg ? "+" : "") + (moveNetReg ? "net" : ""));
                h.put("move_enter_n", moveEnterN);
                h.put("move_false_n", moveFalseN);
                h.put("move_stale_skip", moveStaleSkip);
                h.put("move_no_enter_until", noEnterUntil);
                h.put("last_move_err", lastMoveErr);
                h.put("steps_sensor", stepOk);
                h.put("sig_motion", sigS != null);
                h.put("sig_armed", sigArmed);
                h.put("last_sig_ts", lastSigMs);
                h.put("last_step_ts", Math.max(lastOwnStep, ModHost.lastStepMs));
            } catch (Exception ignored) { }
        }
        return h;
    }

    // ---------- 节奏 ----------

    /** 静止档的取点间隔（毫秒）。still_interval_sec 优先，没写沿用旧键 interval_sec，缺省 300。 */
    private long intervalMs(long now, JSONObject c) {
        long stillSec = c.has("still_interval_sec") ? c.optLong("still_interval_sec", 300) : c.optLong("interval_sec", 300);
        long base = Math.max(30, stillSec) * 1000L;
        int idleMin = c.optInt("idle_after_min", 120);
        if (moving || idleMin <= 0) { idle = false; return base; }
        long idleIv = Math.max(base, c.optLong("idle_interval_sec", 900) * 1000L);
        long ref = Math.max(startMs, Math.max(Math.max(ModHost.lastStepMs, lastOwnStep), lastMoveMs));
        idle = now - ref >= idleMin * 60_000L;
        return idle ? idleIv : base;
    }

    /** 移动档的取点间隔（秒）；0 = 关闭移动加密。 */
    private static long moveSec(JSONObject c) {
        long s = c.optLong("move_interval_sec", 30);
        return s <= 0 ? 0 : Math.max(10, Math.min(600, s));
    }

    // ---------- 主动取点 ----------

    private boolean locEnabled() {
        if (lm == null) return false;
        if (android.os.Build.VERSION.SDK_INT >= 28) return lm.isLocationEnabled();
        return providerOn(LocationManager.GPS_PROVIDER) || providerOn(LocationManager.NETWORK_PROVIDER);
    }

    private void reqUpdatesCompat(String prov, long minTimeMs, float minDist, LocationListener l) {
        if (android.os.Build.VERSION.SDK_INT >= 30) {
            lm.requestLocationUpdates(prov, minTimeMs, minDist, Events.exec(), l);
        } else {
            lm.requestLocationUpdates(prov, minTimeMs, minDist, l, android.os.Looper.getMainLooper());
        }
    }

    private boolean hasLocPerm() {
        return app.checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION) == PackageManager.PERMISSION_GRANTED
                || app.checkSelfPermission(Manifest.permission.ACCESS_COARSE_LOCATION) == PackageManager.PERMISSION_GRANTED;
    }

    /** 从上次成功的提供者起，找第一个存在且已开启的；返回下标，没有返回 -1。 */
    private int pickProvider() {
        for (int k = 0; k < ORDER.length; k++) {
            int i = (provIdx + k) % ORDER.length;
            try {
                if (lm.getProvider(ORDER[i]) != null && lm.isProviderEnabled(ORDER[i])) return i;
            } catch (Throwable ignored) { }
        }
        return -1;
    }

    private void attempt(long now, JSONObject c) {
        synchronized (this) {
            int timeoutSec = (int) Math.max(3, Math.min(60, c.optLong("timeout_sec", 20)));
            if (busy) {
                if (now - fixStartMs <= (timeoutSec + 10) * 1000L) return;   // 上一次还在等
                busy = false;                                                 // 卡死兜底
                try { if (sig != null) sig.cancel(); } catch (Throwable ignored) { }
                endAttempt();
            }
            lastAttempt = now;   // 不论成败都往前推，避免失败时 30 秒一轮
            String err = null;
            int idx = -1;
            if (!hasLocPerm()) err = "no_permission";
            else if (!locEnabled()) err = "location_off";
            else {
                idx = pickProvider();
                if (idx < 0) err = "no_provider";
            }
            if (err != null) {
                lastMissReason = err;
                if (now - lastEnvMiss >= 3_600_000L) {   // 环境问题每小时最多记一条，避免刷屏
                    lastEnvMiss = now;
                    missN++;
                    Timeline.addAt(app, now, "loc", "miss", Events.jo("provider", JSONObject.NULL, "reason", err, "ms", 0));
                }
                return;
            }
            final String prov = ORDER[idx];
            curIdx = idx;
            lastProv = prov;
            busy = true;
            fixStartMs = now;
            final int tk = ++token;
            wl.acquire(timeoutSec * 1000L + 3000);
            final CancellationSignal cs = new CancellationSignal();
            sig = cs;
            try {
                if (android.os.Build.VERSION.SDK_INT >= 31) {
                    String q = c.optString("quality", "balanced");
                    int quality = "high".equals(q) ? LocationRequest.QUALITY_HIGH_ACCURACY
                            : "low".equals(q) ? LocationRequest.QUALITY_LOW_POWER : LocationRequest.QUALITY_BALANCED_POWER_ACCURACY;
                    LocationRequest req = new LocationRequest.Builder(0L).setQuality(quality)
                            .setDurationMillis(timeoutSec * 1000L).setMaxUpdates(1).build();
                    lm.getCurrentLocation(prov, req, cs, Events.exec(), loc -> onFix(tk, prov, loc));
                } else {
                    lm.requestSingleUpdate(prov, new LocationListener() {
                        @Override public void onLocationChanged(Location loc) { Events.exec().execute(() -> onFix(tk, prov, loc)); }
                        @Override public void onStatusChanged(String p, int st, android.os.Bundle ex) { }
                        @Override public void onProviderEnabled(String p) { }
                        @Override public void onProviderDisabled(String p) { }
                    }, android.os.Looper.getMainLooper());
                }
                if (LocationManager.GPS_PROVIDER.equals(prov) && !gpsAttemptOn) { gpsAttemptOn = true; Pw.on("gps_ms"); }
            } catch (Throwable t) {
                busy = false;
                endAttempt();
                missN++;
                lastMissReason = "error";
                adjustProvider(false);
                Timeline.addAt(app, now, "loc", "miss", Events.jo("provider", prov, "reason", "error", "ms", 0, "err", String.valueOf(t)));
                Store.log(app, "loc getCurrentLocation 异常 " + t);
                return;
            }
            timer = Events.exec().schedule(new Runnable() {
                @Override public void run() { onTimeout(tk); }
            }, timeoutSec * 1000L, TimeUnit.MILLISECONDS);
        }
    }

    /** 收尾：停定时器、放唤醒锁（持有 this 锁时调用）。 */
    private void endAttempt() {
        if (gpsAttemptOn) { gpsAttemptOn = false; Pw.off("gps_ms"); }
        if (timer != null) { timer.cancel(false); timer = null; }
        sig = null;
        try { if (wl != null && wl.isHeld()) wl.release(); } catch (Throwable ignored) { }
    }

    private void onFix(int tk, String prov, Location loc) {
        try {
            synchronized (this) {
                if (!busy || tk != token) return;
                long now = System.currentTimeMillis();
                long ms = now - fixStartMs;
                busy = false;
                endAttempt();
                lastCost = ms;
                costTotal += ms;
                costN++;
                if (ms > costMax) costMax = ms;
                if (loc == null) {
                    missN++;
                    lastMissReason = "null";
                    adjustProvider(false);
                    Timeline.addAt(app, now, "loc", "miss", Events.jo("provider", prov, "reason", "null", "ms", ms));
                    return;
                }
                okN++;
                String day = Store.day(now);
                if (!day.equals(todayKey)) { todayKey = day; okToday = 0; }
                okToday++;
                adjustProvider(true);
                ownTime = loc.getTime();
                ownLat = loc.getLatitude();
                ownLon = loc.getLongitude();
                noteMove(now, loc);
                lastFixTs = fixTs(now, loc);
                lastFixAcc = loc.hasAccuracy() ? loc.getAccuracy() : -1f;
                lastFixProv = String.valueOf(loc.getProvider());
                Timeline.addAt(app, lastFixTs, "loc", "fix", locData(now, loc, ms, moving ? "move" : "still"));
            }
        } catch (Throwable t) { Store.log(app, "loc 回调异常 " + t); }
    }

    private void onTimeout(int tk) {
        try {
            synchronized (this) {
                if (!busy || tk != token) return;
                long now = System.currentTimeMillis();
                long ms = now - fixStartMs;
                busy = false;
                try { if (sig != null) sig.cancel(); } catch (Throwable ignored) { }
                endAttempt();
                lastCost = ms;
                costTotal += ms;
                costN++;
                if (ms > costMax) costMax = ms;
                missN++;
                lastMissReason = "timeout";
                adjustProvider(false);
                Timeline.addAt(app, now, "loc", "miss", Events.jo("provider", ORDER[curIdx], "reason", "timeout", "ms", ms));
            }
        } catch (Throwable t) { Store.log(app, "loc 超时处理异常 " + t); }
    }

    /** 成功就沿用这个提供者（备用提供者连续成功 12 次后回头试首选）；连续两次取不到换下一个。 */
    private void adjustProvider(boolean ok) {
        if (ok) {
            missStreak = 0;
            provIdx = curIdx;
            if (curIdx != 0) { if (++altOk >= 12) { provIdx = 0; altOk = 0; } } else altOk = 0;
        } else if (++missStreak >= 2) {
            provIdx = (curIdx + 1) % ORDER.length;
            missStreak = 0;
            altOk = 0;
        }
    }

    // ---------- 被动收集 ----------

    private void ensurePassive(JSONObject c) {
        synchronized (this) {
            if (app == null || lm == null) return;
            long sec = c.optLong("passive_sec", 60);
            boolean perm = hasLocPerm();
            if (passiveL != null && (sec <= 0 || sec != passiveSecReg || !perm)) removePassive();
            if (passiveL == null && sec > 0 && perm) {
                LocationListener l = new LocationListener() {
                    @Override public void onLocationChanged(Location loc) { onPassive(loc); }
                };
                try {
                    reqUpdatesCompat(LocationManager.PASSIVE_PROVIDER, sec * 1000L, 0f, l);
                    passiveL = l;
                    passiveSecReg = sec;
                } catch (Throwable t) {
                    Store.log(app, "loc 注册被动监听失败 " + t);
                }
            }
        }
    }

    private void removePassive() {
        if (passiveL != null && lm != null) {
            try { lm.removeUpdates(passiveL); } catch (Throwable ignored) { }
        }
        passiveL = null;
        passiveSecReg = -1;
    }

    private void onPassive(Location loc) {
        try {
            synchronized (this) {
                if (!started || loc == null) return;
                long now = System.currentTimeMillis();
                if (now - lastPassiveRec < Math.max(1, passiveSecReg) * 1000L) return;
                if (busy) return;   // 自己正在取点，别把同一个点记两遍
                if (moving) return; // 移动加密期间自己在连续取点，不再另记别人的
                if (loc.getTime() == ownTime && Math.abs(loc.getLatitude() - ownLat) < 1e-6 && Math.abs(loc.getLongitude() - ownLon) < 1e-6) return;
                lastPassiveRec = now;
                passiveN++;
                noteMove(now, loc);
                Timeline.addAt(app, fixTs(now, loc), "loc", "passive", locData(now, loc, -1, "still"));
            }
        } catch (Throwable t) { Store.log(app, "loc 被动回调异常 " + t); }
    }

    // ---------- 工具 ----------

    /** 点的时刻：系统给的定位时间合理（不超过 5 分钟前、不在未来）就用它，否则用现在。 */
    private static long fixTs(long now, Location loc) {
        long age = now - loc.getTime();
        return (age >= -2000 && age <= 300_000) ? Math.min(loc.getTime(), now) : now;
    }

    private static double r(double v, double scale) { return Math.round(v * scale) / scale; }

    private static JSONObject locData(long now, Location loc, long ms, String mode) {
        return Events.jo("lat", r(loc.getLatitude(), 1e6), "lon", r(loc.getLongitude(), 1e6),
                "acc", loc.hasAccuracy() ? (Object) r(loc.getAccuracy(), 10) : JSONObject.NULL,
                "speed", loc.hasSpeed() ? (Object) r(loc.getSpeed(), 100) : JSONObject.NULL,
                "bearing", loc.hasBearing() ? (Object) r(loc.getBearing(), 10) : JSONObject.NULL,
                "provider", loc.getProvider(), "mode", mode, "fix_age_ms", now - loc.getTime(),
                "ms", ms >= 0 ? (Object) ms : null);
    }

    /** 用定位判断是不是在动（开车没有步数）：位移超过阈值或速度够大，就记下「最近在动」；没在移动加密时顺便当作进入移动的证据。 */
    private void noteMove(long now, Location loc) {
        double lat = loc.getLatitude(), lon = loc.getLongitude();
        double acc = loc.hasAccuracy() ? loc.getAccuracy() : 0;
        boolean strong = false, weak = false;
        if (loc.hasSpeed() && loc.getSpeed() >= 1.5f) {
            lastMoveMs = now;
            strong = loc.getSpeed() >= 2.0f && (!loc.hasAccuracy() || loc.getAccuracy() <= 100f);
        } else if (!Double.isNaN(lastLat)) {
            float[] d = new float[1];
            Location.distanceBetween(lastLat, lastLon, lat, lon, d);
            double thr = Math.max(cfgNow.optDouble("move_m", 150), lastAcc + acc);
            if (d[0] > thr) {
                lastMoveMs = now;
                weak = now - lastLatT <= 900_000L;   // 隔了很久的两个点之间的位移不说明现在在动
            }
        }
        lastLat = lat;
        lastLon = lon;
        lastAcc = acc;
        lastLatT = now;
        if (!moving) {
            if (strong) considerEnter(now, "speed", true);
            else if (weak) considerEnter(now, "displacement", false);
        }
    }

    // ---------- 移动加密：进出判定 ----------

    private boolean providerOn(String p) {
        try { return lm.getProvider(p) != null && lm.isProviderEnabled(p); } catch (Throwable t) { return false; }
    }

    /** tick 里调用：订阅着就看转静止、配置变化、权限；没订阅就看最近 90 秒的步数簇（及时入口是步数回调和显著运动传感器）。 */
    private void moveTick(long now, JSONObject c) {
        synchronized (this) {
            if (!started || app == null || lm == null) return;
            long mv = moveSec(c);
            if (mv <= 0) {   // 关闭移动加密
                leaveMove(now, "disabled", 2);
                stopMotionLocked();
                return;
            }
            startMotionLocked();   // 幂等；开机早期传感器没就绪时在这里补注册
            if (moving) {
                if (!hasLocPerm()) leaveMove(now, "no_permission", 2);
                else if (!locEnabled()) leaveMove(now, "location_off", 2);
                else if (mv != moveRegSec || (c.optBoolean("move_gps", true) && !indoors(now)) != moveRegGps) {   // 配置变了、或进出已知 Wi-Fi：重订，不算出入
                    removeMove();
                    if (!registerMove(c)) leaveMove(now, "reregister_failed", 2);
                } else checkLeave(now, c);
            } else {
                int need = stepNeed;
                int n = countStepsSince(now - 90_000L);
                boolean weak = n >= need || (!stepOk && now - ModHost.lastStepMs < 90_000L);   // 没有自己的步数监听时退回 CamService 的最近一步
                if (weak) considerEnter(now, "tick_steps:" + n, n >= need * 4);
            }
        }
    }

    /**
     * 手机连上本人车的蓝牙 = 要开车了：按强证据进入移动加密，不受虚惊退避限制。
     * 起因 2026-10-17：07:35 拿起手机被当虚惊、弱证据退避 20 分钟；07:47 上车（蓝牙已连）到 07:59 才进入密集取点，这 12 分钟的路线没取到点。
     */
    static void onCarConnected() {
        final Loc l = inst;
        if (l == null || l.app == null) return;
        final long now = System.currentTimeMillis();
        Events.post(l.app, "loc 车蓝牙进入移动", new Runnable() {
            @Override public void run() { l.considerEnter(now, "car_bt", true); }
        });
    }

    /** 有进入移动的证据时调用。strong=强证据（不受虚惊退避限制）。 */
    private void considerEnter(long now, String why, boolean strong) {
        synchronized (this) {
            if (!started || moving || app == null || lm == null) return;
            JSONObject c = cfgNow;
            if (moveSec(c) <= 0) return;
            if (!strong && now < noEnterUntil) return;
            if (now < enterRetryAt) return;
            enterMove(now, why, c);
        }
    }

    private void enterMove(long now, String why, JSONObject c) {
        if (!hasLocPerm()) { lastMoveErr = "no_permission"; enterRetryAt = now + 120_000L; return; }
        if (!locEnabled()) { lastMoveErr = "location_off"; enterRetryAt = now + 120_000L; return; }
        if (!registerMove(c)) { lastMoveErr = "no_provider"; enterRetryAt = now + 120_000L; return; }
        lastMoveErr = "";
        moving = true;
        moveSince = now;
        moveWhy = why;
        moveEnterN++;
        moveSessFixes = 0;
        moveStartLat = Double.NaN;
        moveMaxDist = 0;
        lastMovePointMs = 0;
        lastMoveWriteMs = 0;
        lastGpsWriteMs = 0;
        lastGpsFixMs = 0;
        hist.clear();
        cancelSigLocked();   // 已经在连续取点，不需要显著运动触发
        Timeline.addAt(app, now, "loc", "mode", Events.jo("mode", "move", "why", why, "gps", moveGpsReg, "net", moveNetReg, "interval_s", moveRegSec));
        Store.log(app, "loc 进入移动加密：" + why + "（" + (moveGpsReg ? "GPS" : "") + (moveGpsReg && moveNetReg ? "+" : "") + (moveNetReg ? "NETWORK" : "") + "，" + moveRegSec + "s）");
    }

    /**
     * 手机现在连着家或标记点（公司、医院）的 Wi-Fi = 人在楼里：GPS 在室内定不准（精度 30–240 米）还白耗电，移动取点只订 NETWORK（再叠加 insideKnownPlace）。
     * 起因 2026-10-17：08:05–09:05 人一直在公司 35 米以内，在楼里走动就触发移动取点，GPS 每 30 秒开一次，约 25 分钟白耗。
     * 离开这个 Wi-Fi 后 moveTick（最迟 2 分钟一次）会重订并补上 GPS。
     */
    private boolean onKnownWifi() {
        try {
            WifiManager wm = (WifiManager) app.getSystemService(Context.WIFI_SERVICE);
            WifiInfo wi = wm == null ? null : wm.getConnectionInfo();
            String s = wi == null ? null : wi.getSSID();
            if (s == null || s.contains("unknown ssid")) return false;
            if (s.startsWith("\"") && s.endsWith("\"") && s.length() >= 2) s = s.substring(1, s.length() - 1);
            Cfg cfg = Cfg.load(app);
            if (cfg.homeSsids != null && cfg.homeSsids.contains(s)) return true;
            for (ShotPolicy.Place p : cfg.places) if (p.ssids.contains(s)) return true;
        } catch (Throwable ignored) { }
        return false;
    }

    /** 最近 5 分钟内的最新移动点落在某个标记点的半径内（公司楼里走动、院子里）：人没走远，GPS 不值得开。持有 this 锁。 */
    private boolean insideKnownPlace(long now) {
        try {
            if (hist.isEmpty()) return false;
            double[] e = hist.get(hist.size() - 1);
            if (now - e[0] > 300_000L) return false;
            float[] d = new float[1];
            for (ShotPolicy.Place p : Cfg.load(app).places) {
                Location.distanceBetween(e[1], e[2], p.lat, p.lon, d);
                if (d[0] <= p.radius) return true;
            }
        } catch (Throwable ignored) { }
        return false;
    }

    /** 在楼里 / 家里 / 标记点范围内：连着已知 Wi-Fi，或最近一个点落在标记点半径内。 */
    private boolean indoors(long now) {
        return onKnownWifi() || insideKnownPlace(now);
    }

    /** 订阅连续更新（GPS 优先，move_gps=false 只订 NETWORK）。持有 this 锁。 */
    private boolean registerMove(JSONObject c) {
        long sec = moveSec(c);
        boolean wantGps = c.optBoolean("move_gps", true) && !indoors(System.currentTimeMillis());
        MoveListener l = new MoveListener();
        boolean g = false, n = false;
        if (wantGps && providerOn(LocationManager.GPS_PROVIDER)) {
            try {
                reqUpdatesCompat(LocationManager.GPS_PROVIDER, sec * 1000L, 0f, l);
                g = true;
                Pw.on("gps_ms");
            } catch (Throwable t) { Store.log(app, "loc 订阅 GPS 失败 " + t); }
        }
        if (providerOn(LocationManager.NETWORK_PROVIDER)) {
            try {
                reqUpdatesCompat(LocationManager.NETWORK_PROVIDER, sec * 1000L, 0f, l);
                n = true;
            } catch (Throwable t) { Store.log(app, "loc 订阅 NETWORK 失败 " + t); }
        }
        if (!g && !n) {
            try { lm.removeUpdates(l); } catch (Throwable ignored) { }
            return false;
        }
        moveL = l;
        moveGpsReg = g;
        moveNetReg = n;
        moveRegSec = sec;
        moveRegGps = wantGps;
        return true;
    }

    private void removeMove() {
        if (moveL != null && lm != null) {
            try { lm.removeUpdates(moveL); } catch (Throwable ignored) { }
        }
        if (moveGpsReg) Pw.off("gps_ms");
        moveL = null;
        moveGpsReg = false;
        moveNetReg = false;
    }

    /**
     * 判断是不是该转静止；是就转并返回 true。持有 this 锁。
     * 订阅满 still_after_sec，且这段时间里 没有步数、没有 ≥0.5m/s 的速度、各点到最新点的位移都不超过精度（至少 25 米）才转。
     * 窗口里不足 2 个点算没数据，再等一个窗口；订阅 10 分钟一个新点都没来（室内搜不到、没后台定位权限）也放弃并退避。
     */
    private boolean checkLeave(long now, JSONObject c) {
        if (!moving) return false;
        long stillMs = Math.max(60L, c.optLong("still_after_sec", 180)) * 1000L;
        long lastData = Math.max(moveSince, lastMovePointMs);
        if (now - lastData >= NO_FIX_GIVEUP_MS) { leaveMove(now, "no_fix", 1); return true; }
        if (now - moveSince >= NO_PROGRESS_MS && moveMaxDist < 100 && lastMovePointMs > 0) { leaveMove(now, "no_progress", 1); return true; }
        if (now - moveSince < stillMs) return false;
        if (Math.max(lastOwnStep, ModHost.lastStepMs) >= now - stillMs) return false;   // 窗口内有步数
        int n = 0;
        boolean fast = false, disp = false;
        double[] nw = hist.isEmpty() ? null : hist.get(hist.size() - 1);
        float[] d = new float[1];
        for (double[] e : hist) {
            if (e[0] < now - stillMs) continue;
            n++;
            if (e[4] >= STILL_SPEED && (e[3] < 0 || e[3] <= 100)) fast = true;
            if (nw != null && e != nw) {
                Location.distanceBetween(e[1], e[2], nw[1], nw[2], d);
                if (d[0] > Math.max(25.0, capAcc(e[3]) + capAcc(nw[3]))) disp = true;
            }
        }
        if (fast || disp) return false;
        if (n < 2 && now - lastData < 2 * stillMs) return false;
        leaveMove(now, "still", 0);
        return true;
    }

    private static double capAcc(double a) { return a < 0 ? 30 : Math.min(a, 150); }

    /** 转静止：取消订阅。kind 0=判定静止，1=没点或没进展（一定算虚惊，退避），2=管理性原因（关模块、没权限、关闭功能，不计虚惊）。持有 this 锁。 */
    private void leaveMove(long now, String why, int kind) {
        if (!moving) return;
        removeMove();
        moving = false;
        long dur = now - moveSince;
        boolean falseAlarm = false;
        long backoff = 0;
        if (kind != 2) {
            falseAlarm = kind == 1 || (moveMaxDist < 100 && dur < FALSE_ALARM_MS);
            if (falseAlarm) {
                moveFalseN++;
                falseStreak = Math.min(falseStreak + 1, 6);
                backoff = Math.min(MAX_BACKOFF_MS, (kind == 1 ? 600_000L : 300_000L) << (falseStreak - 1));
                noEnterUntil = now + backoff;
            } else {
                falseStreak = 0;
                noEnterUntil = 0;
            }
        }
        Timeline.addAt(app, now, "loc", "mode", Events.jo("mode", "still", "why", why, "dur_s", dur / 1000, "fixes", moveSessFixes,
                "max_m", Math.round(moveMaxDist), "false_alarm", falseAlarm, "backoff_s", backoff / 1000));
        Store.log(app, "loc 转静止：" + why + "，持续 " + dur / 1000 + "s，" + moveSessFixes + " 个点，离起点最远 " + Math.round(moveMaxDist) + "m" + (falseAlarm ? "（虚惊，退避 " + backoff / 1000 + "s）" : ""));
        armSigLocked();
    }

    // ---------- 移动加密：连续更新回调 ----------

    private void addHist(long now, Location loc) {
        hist.add(new double[]{now, loc.getLatitude(), loc.getLongitude(), loc.hasAccuracy() ? loc.getAccuracy() : -1, loc.hasSpeed() ? loc.getSpeed() : -1});
        while (hist.size() > HIST_N) hist.remove(0);
    }

    /** 连续更新回调（Events.exec 线程）：一次内存判断加最多一次追加写，别做别的。 */
    private void onMoveLoc(MoveListener l, Location loc) {
        try {
            synchronized (this) {
                if (!started || !moving || l != moveL || loc == null) return;
                long now = System.currentTimeMillis();
                // 刚订阅时系统可能先给一个缓存的旧点：太旧的不记、不当证据
                if (now - loc.getTime() > Math.max(90_000L, moveRegSec * 3000L)) { moveStaleSkip++; return; }
                lastMovePointMs = now;
                String prov = String.valueOf(loc.getProvider());
                boolean isGps = LocationManager.GPS_PROVIDER.equals(prov);
                addHist(now, loc);
                double lat = loc.getLatitude(), lon = loc.getLongitude();
                if (Double.isNaN(moveStartLat)) {
                    moveStartLat = lat;
                    moveStartLon = lon;
                } else {
                    float[] d = new float[1];
                    Location.distanceBetween(moveStartLat, moveStartLon, lat, lon, d);
                    if (d[0] > moveMaxDist) moveMaxDist = d[0];
                }
                noteMove(now, loc);
                if (isGps) lastGpsFixMs = now;
                // GPS 优先：GPS 每个间隔都记；NETWORK 只在 GPS 两个间隔没出点时补上
                long gap = moveRegSec * 800L;   // 间隔的 80%，容忍回调抖动
                boolean write = isGps ? now - lastGpsWriteMs >= gap
                        : (now - lastGpsFixMs >= 2 * moveRegSec * 1000L && now - lastMoveWriteMs >= gap);
                if (write) {
                    if (isGps) lastGpsWriteMs = now;
                    lastMoveWriteMs = now;
                    String day = Store.day(now);
                    if (!day.equals(moveDay)) { moveDay = day; moveFixesToday = 0; }
                    moveFixesToday++;
                    moveFixesAll++;
                    moveSessFixes++;
                    ownTime = loc.getTime();
                    ownLat = lat;
                    ownLon = lon;
                    long ts = fixTs(now, loc);
                    lastFixTs = ts;
                    lastMoveFixTs = ts;
                    lastFixAcc = loc.hasAccuracy() ? loc.getAccuracy() : -1f;
                    lastFixProv = prov;
                    Timeline.addAt(app, ts, "loc", "fix", locData(now, loc, -1, "move"));
                }
                checkLeave(now, cfgNow);
            }
        } catch (Throwable t) { Store.log(app, "loc 连续更新回调异常 " + t); }
    }

    // ---------- 移动加密：触发进入的传感器 ----------

    private void warnMotion(String msg) {
        if (motionWarned) return;
        motionWarned = true;
        Store.log(app, "loc " + msg);
    }

    private void startMotion() {
        synchronized (this) { startMotionLocked(); }
    }

    /** 挂步数监听和显著运动触发（幂等）。持有 this 锁。 */
    private void startMotionLocked() {
        if (!started || app == null) return;
        if (moveSec(cfgNow) <= 0) { stopMotionLocked(); return; }
        try {
            if (sm == null) sm = (SensorManager) app.getSystemService(Context.SENSOR_SERVICE);
            if (sm == null) return;
            if (stepL == null) {
                Sensor st = sm.getDefaultSensor(Sensor.TYPE_STEP_DETECTOR);
                if (st != null) {
                    if (sht == null) { sht = new HandlerThread("gc-loc-sensor"); sht.start(); }
                    SensorEventListener l = new SensorEventListener() {
                        @Override public void onSensorChanged(SensorEvent e) {
                            try { onStep(e.timestamp); } catch (Throwable ignored) { }
                        }
                        @Override public void onAccuracyChanged(Sensor s, int a) { }
                    };
                    if (sm.registerListener(l, st, SensorManager.SENSOR_DELAY_NORMAL, new Handler(sht.getLooper()))) {
                        stepL = l;
                        stepOk = true;
                    } else warnMotion("步数监听注册失败（可能没有身体活动权限），退回 CamService 的最近一步");
                }
            }
            if (trigL == null && sigS == null) {
                Sensor sg = sm.getDefaultSensor(Sensor.TYPE_SIGNIFICANT_MOTION);
                if (sg != null) {
                    sigS = sg;
                    trigL = new TriggerEventListener() {
                        @Override public void onTrigger(TriggerEvent ev) {
                            try { onSigMotion(); } catch (Throwable ignored) { }
                        }
                    };
                }
            }
            armSigLocked();
        } catch (Throwable t) { warnMotion("注册触发传感器异常 " + t); }
    }

    private void stopMotionLocked() {
        try { if (sm != null && stepL != null) sm.unregisterListener(stepL); } catch (Throwable ignored) { }
        stepL = null;
        stepOk = false;
        cancelSigLocked();
        trigL = null;
        sigS = null;
        if (sht != null) {
            try { sht.quitSafely(); } catch (Throwable ignored) { }
            sht = null;
        }
    }

    /** 挂上显著运动的一次性触发（只在静止档挂）。持有 this 锁。 */
    private void armSigLocked() {
        if (!started || moving || sm == null || sigS == null || trigL == null || sigArmed) return;
        try { sigArmed = sm.requestTriggerSensor(trigL, sigS); } catch (Throwable t) { sigArmed = false; warnMotion("挂显著运动触发失败 " + t); }
    }

    private void cancelSigLocked() {
        if (sm != null && sigS != null && trigL != null && sigArmed) {
            try { sm.cancelTriggerSensor(trigL, sigS); } catch (Throwable ignored) { }
        }
        sigArmed = false;
    }

    /** 显著运动触发（主线程回调，一次性已自动解除）：转到共用线程判断，不进入就 30 秒后重新挂上。 */
    private void onSigMotion() {
        final long now = System.currentTimeMillis();
        sigArmed = false;
        lastSigMs = now;
        if (app == null) return;
        Events.post(app, "loc 显著运动", new Runnable() {
            @Override public void run() {
                considerEnter(now, "sigmotion", false);
                if (!moving) {
                    Events.exec().schedule(new Runnable() {
                        @Override public void run() {
                            try { synchronized (Loc.this) { armSigLocked(); } } catch (Throwable ignored) { }
                        }
                    }, 30, TimeUnit.SECONDS);
                }
            }
        });
    }

    /** 一步（传感器线程）：只记事件真实时刻；静止档下步数够了才转到共用线程去订阅。 */
    private void onStep(long evNanos) {
        long now = System.currentTimeMillis();
        long t = now - (SystemClock.elapsedRealtimeNanos() - evNanos) / 1_000_000L;   // 批量送达时事件时刻比现在早
        if (t > now || t < now - 600_000L) t = now;
        int n = 0;
        synchronized (stepLock) {
            stepT[stepPos] = t;
            stepPos = (stepPos + 1) % STEP_RING;
            if (t > lastOwnStep) lastOwnStep = t;
            if (moving) return;
            long since = now - 60_000L;
            for (long x : stepT) if (x > 0 && x >= since) n++;
        }
        final int need = stepNeed;
        if (n < need || app == null) return;
        final boolean strong = n >= need * 4;
        if (!strong && now < noEnterUntil) return;
        final long tNow = now;
        final String why = "steps:" + n;
        Events.post(app, "loc 步数进入移动", new Runnable() {
            @Override public void run() { considerEnter(tNow, why, strong); }
        });
    }

    private int countStepsSince(long since) {
        int n = 0;
        synchronized (stepLock) {
            for (long x : stepT) if (x > 0 && x >= since) n++;
        }
        return n;
    }
}
