package app.dailypilot.companion;

import android.app.AlarmManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.location.Location;
import android.location.LocationManager;
import android.media.MediaCodec;
import android.media.MediaExtractor;
import android.media.MediaFormat;
import android.media.MediaMuxer;
import android.net.wifi.WifiInfo;
import android.net.wifi.WifiManager;
import android.os.Handler;
import android.os.Looper;
import android.os.Process;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.FileReader;
import java.io.FileWriter;
import java.nio.ByteBuffer;
import java.util.Calendar;

/**
 * 全天录音模块（接口约定见 RECORDING.md）。本类管：开关、该不该录的判断（夜间在家规则 + 人工保持）、启动路径
 * （悬浮窗 + 延迟 + startForegroundService，绕过 Android 14 后台不能开麦的限制）、自愈闹钟、残留 .aac 转 m4a、状态读写。
 * 真正的采集编码在 RecService。
 */
final class Rec implements Mod {
    static final String SUB = "rec";
    static final String ACTION_WATCH = "app.dailypilot.companion.REC_WATCH";
    static final long BEAT_FRESH_MS = 40_000;
    static final long STALL_MS = 60_000;   // 服务对象在、循环超过这么久没动 = 卡死（10-27 卡了约 17 分钟）
    static final long WATCH_MS = 3 * 60_000L;
    static final int WAKE_NOTIF_ID = 91;
    static void noteStartError(String e) { lastStartError = e; }

    private static volatile long startingSince = 0;
    private static volatile String lastStartError = "";
    private static volatile boolean overlayOk = false;
    private static volatile View_ overlay = null;
    private static volatile long downSince = 0;
    private static volatile long lastSweepMs = 0;
    private static Context appCtx;

    /** 悬浮窗引用包装（避免在类加载时就依赖 View）。 */
    private static final class View_ { android.view.View v; }

    @Override public String name() { return "rec"; }

    @Override public boolean defaultOn() { return false; }

    @Override public void start(Context ctx, Cfg cfg) {
        appCtx = ctx.getApplicationContext() != null ? ctx.getApplicationContext() : ctx;
        // 进程刚起来（装机、被杀后重启）：清掉上个进程遗留的退避，2 秒后就查一次。以前等 20 秒，且亮屏退避会拖到 200 秒（10-16 复盘，装机后自愈慢占了 8 次共 11.6 分钟）
        lastWakeMs = 0; wakeFails = 0; startingSince = 0; permWaitSince = 0;
        armWatch(appCtx, 2_000);
        registerScreen(appCtx);
        sweepAsync(appCtx);
        // 进程刚被杀时上一段 .aac 的修改时间离现在不到 15 秒会被跳过，20 秒后再扫一次，免得残留的整段要等 10 分钟才转 m4a
        new Handler(Looper.getMainLooper()).postDelayed(new Runnable() {
            @Override public void run() { sweepAsync(appCtx); }
        }, 20_000);
    }

    private static android.content.BroadcastReceiver screenRx;

    /** 亮屏 / 解锁时检查一次：服务不在就趁屏幕亮着拉起（灭屏时悬浮窗路径不管用）。 */
    private static synchronized void registerScreen(Context c) {
        if (screenRx != null) return;
        try {
            screenRx = new android.content.BroadcastReceiver() {
                @Override public void onReceive(Context ctx, Intent i) {
                    String a = i == null ? "" : String.valueOf(i.getAction());
                    watch(ctx, a.endsWith("USER_PRESENT") ? "user_present" : "screen_on");
                }
            };
            android.content.IntentFilter f = new android.content.IntentFilter(Intent.ACTION_SCREEN_ON);
            f.addAction(Intent.ACTION_USER_PRESENT);
            if (android.os.Build.VERSION.SDK_INT >= 33) c.registerReceiver(screenRx, f, Context.RECEIVER_EXPORTED);
            else c.registerReceiver(screenRx, f);
        } catch (Throwable t) { screenRx = null; Store.log(c, "rec 注册亮屏监听失败 " + t); }
    }

    private static synchronized void unregisterScreen(Context c) {
        try { if (screenRx != null) c.unregisterReceiver(screenRx); } catch (Throwable ignored) { }
        screenRx = null;
    }

    @Override public void stop() {
        Context c = appCtx;
        if (c == null) return;
        // restartAll（Fix restart_modules、自检自动修复、deploy.sh）和 CamService.onDestroy 的 stopAll 都会调到这里，那时 mod_rec 还是开的：
        // 录音服务是独立的前台服务，不跟着停（停了至少断 20 秒），闹钟和亮屏监听也留着让它自愈；只有开关真关了才停。
        boolean stillOn;
        try { stillOn = Cfg.load(c).modOn("rec", false); } catch (Throwable t) { stillOn = false; }
        if (stillOn) return;
        unregisterScreen(c);
        try { ((AlarmManager) c.getSystemService(Context.ALARM_SERVICE)).cancel(watchIntent(c)); } catch (Throwable ignored) { }
        RecService s = RecService.inst;
        if (s != null) s.requestStop("disabled");
    }

    @Override public void tick(Context ctx, Cfg cfg, long now) {
        appCtx = ctx.getApplicationContext() != null ? ctx.getApplicationContext() : ctx;
        watch(appCtx, "tick");
        if (now - lastSweepMs > 10 * 60_000L) sweepAsync(appCtx);
    }

    @Override public long wantNext(long now) {
        return downSince > 0 ? now + 45_000 : 0;
    }

    @Override public JSONObject health() {
        try {
            JSONObject s = status(appCtx);
            JSONObject o = new JSONObject();
            for (String k : new String[]{"state", "state_reason", "should_record", "svc_alive", "down_ms", "today_rec_ms", "today_pause_count", "silenced", "source"}) if (s.has(k)) o.put(k, s.get(k));
            long d = s.optLong("down_ms", 0);
            o.put("rec_red", s.optBoolean("should_record") && d > 600_000);
            return o;
        } catch (Throwable t) { return new JSONObject(); }
    }

    // ---------- 自愈：闹钟链 + 启动 ----------

    private static PendingIntent watchIntent(Context c) {
        return PendingIntent.getBroadcast(c, 31, new Intent(c, RecWatch.class).setAction(ACTION_WATCH), PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
    }

    static void armWatch(Context c, long afterMs) {
        try {
            AlarmManager am = (AlarmManager) c.getSystemService(Context.ALARM_SERVICE);
            am.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, System.currentTimeMillis() + afterMs, watchIntent(c));
        } catch (Throwable t) { Store.log(c, "rec 闹钟设置失败 " + t); }
    }

    /** 闹钟 / CamService tick 都走这里：开着、该录、服务不在 → 拉起；永远重新挂下一次闹钟。 */
    static void watch(Context c, String from) {
        try {
            Cfg cfg = Cfg.load(c);
            if (!cfg.modOn("rec", false)) return;
            armWatch(c, WATCH_MS);
            long now = System.currentTimeMillis();
            String[] why = new String[1];
            boolean want = shouldRecord(c, cfg, now, why);
            JSONObject st = readState(c);
            // 循环卡死：服务对象还在，但主循环超过 STALL_MS 没动。只看对象在不在，会一直以为它在跑（10-27 就这样卡了约 17 分钟）。
            // 杀本进程，靠闹钟把服务重拉（和 am crash 实测过的自愈一样，约 10 秒）。
            RecService svc = RecService.inst;
            long still = android.os.SystemClock.uptimeMillis() - RecService.loopBeatMs;   // 手机睡着的时间不算
            if (svc != null && still > STALL_MS) {
                Store.log(c, "rec 主循环 " + still / 1000 + " 秒没动，杀进程自愈");
                Process.killProcess(Process.myPid());
                return;
            }
            // 服务对象就在本进程里 = 在跑（新进程里 inst 一定是 null，不会被上一个进程留下的旧心跳骗到）
            // 待机的时候叫它马上看一眼该不该录：手机睡着时它自己的计时不走，早上到点靠这里叫醒
            if (svc != null) { downSince = 0; wakeFails = 0; wakeUnseen = 0; svc.wakeUp(); return; }
            if (!want) { downSince = 0; return; }
            if (downSince == 0) {
                long beat = st == null ? 0 : st.optLong("last_beat_ms", 0);
                downSince = beat > 0 && now - beat < 6 * 3600_000L ? beat : now;
            }
            if (now - startingSince < 25_000 && !"user_present".equals(from)) return;
            String ps = st == null ? "" : st.optString("state", "");
            String reason = st != null && st.optBoolean("service_running", false) ? "self_heal"
                    : ("night".equals(ps) ? "resume_after_night" : ("error".equals(ps) || "down".equals(ps) ? "self_heal" : "schedule"));
            requestStart(c, reason + "/" + from);
        } catch (Throwable t) { Store.log(c, "rec watch 异常 " + t); }
    }

    /**
     * 后台开麦：Android 14 要求应用「处在可见状态」才能起麦克风类前台服务。做法（探针验证，见 NOTES 17:30–17:41）：
     * 先在主线程加一个 1×1 不可触摸的悬浮窗（需要 SYSTEM_ALERT_WINDOW appop allow），等约 1 秒，再 startForegroundService，
     * 服务里 startForeground(microphone) 就被允许了。启动成功后悬浮窗移除（keep_overlay=true 才留着）。
     */
    static boolean noMic(Context c) {
        return c.checkSelfPermission(android.Manifest.permission.RECORD_AUDIO) != android.content.pm.PackageManager.PERMISSION_GRANTED;
    }

    static void requestStart(final Context c, final String why) {
        // 装机后 HyperOS 几秒内会收走运行时权限，deploy.sh 重新授权之前开麦必被拒（SecurityException），而且这次失败会占掉亮屏退避、
        // 把运行记录改成 error（10-16 复盘：6 次各多等约 1 分钟，2 次灭屏装机各多等约 3 分钟）。没授权就 3 秒后再看，最多等 90 秒；
        // 90 秒后还没有，就是用户不给：亮多少次屏也录不了，停下来等（Care 会发一条提醒）；每次巡检看一眼，给了就接着录。
        try {
            if (noMic(c)) {
                long t0 = System.currentTimeMillis();
                if (permWaitSince == 0) permWaitSince = t0;
                if (t0 - permWaitSince < 90_000L) {
                    if (t0 - permWaitSince < 4_000L) Store.log(c, "rec 录音权限还没授予，3 秒后再试 why=" + why);
                    armWatch(c, 3_000);
                    return;
                }
                if (!"没有麦克风权限".equals(lastStartError)) Store.log(c, "rec 没有麦克风权限，停下等授权 why=" + why);
                lastStartError = "没有麦克风权限";
                return;
            }
            permWaitSince = 0;
        } catch (Throwable ignored) { }
        startingSince = System.currentTimeMillis();
        long pre = 0;
        try {
            // 灭屏或锁屏时悬浮窗不算「可见」，Android 不给开麦（实测 18:40）。改走一个透明 Activity：
            // 先直接启动（有 SAW 时后台可启动），不行就发全屏通知让系统拉起；Activity 里启动录音服务。
            android.os.PowerManager pm = (android.os.PowerManager) c.getSystemService(Context.POWER_SERVICE);
            android.app.KeyguardManager km = (android.app.KeyguardManager) c.getSystemService(Context.KEYGUARD_SERVICE);
            boolean needWake = !pm.isInteractive() || (km != null && km.isKeyguardLocked());
            if (needWake && Cfg.load(c).modCfg("rec").optBoolean("wake_screen", true)) {
                if (System.currentTimeMillis() - lastWakeMs > Math.min(15 * 60_000L, 100_000L << Math.min(wakeFails, 4))) {
                    lastWakeMs = System.currentTimeMillis();   // 退避：100 秒、200 秒…最长 15 分钟，起不来时不会一直亮屏打扰；起来了清零
                    wakeFails++;
                    screenWoken = true;
                    wakeViaActivity(c, why);
                    Store.log(c, "rec 灭屏/锁屏，走亮屏 Activity 路径 why=" + why);
                } else {
                    startingSince = 0;   // 退避中：灭屏/锁屏时悬浮窗一定被拒，别往下白试；等退避到期，或人解锁（user_present 走悬浮窗路径）
                }
                return;
            }
            screenWoken = false;
        } catch (Throwable t) { Store.log(c, "rec 亮屏路径失败 " + t); }
        final long preDelay = pre;
        new Handler(Looper.getMainLooper()).postDelayed(new Runnable() {
            @Override public void run() {
                try {
                    boolean ok = false;
                    try {
                        if (android.provider.Settings.canDrawOverlays(c)) {
                            removeOverlay(c);
                            android.view.WindowManager wm = (android.view.WindowManager) c.getSystemService(Context.WINDOW_SERVICE);
                            android.view.View v = new android.view.View(c);
                            android.view.WindowManager.LayoutParams lp = new android.view.WindowManager.LayoutParams(1, 1,
                                    android.view.WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
                                    android.view.WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE | android.view.WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE,
                                    android.graphics.PixelFormat.TRANSLUCENT);
                            wm.addView(v, lp);
                            View_ w = new View_(); w.v = v; overlay = w;
                            ok = true;
                        }
                    } catch (Throwable t) { lastStartError = "overlay: " + t; Store.log(c, "rec 悬浮窗失败 " + t); }
                    overlayOk = ok;
                    new Handler(Looper.getMainLooper()).postDelayed(new Runnable() {
                        @Override public void run() {
                            try {
                                c.startForegroundService(new Intent(c, RecService.class).putExtra("why", why));
                                Store.log(c, "rec 请求启动服务 why=" + why + " overlay=" + overlayOk);
                            } catch (Throwable t) {
                                lastStartError = "startFgs: " + t;
                                Store.log(c, "rec startForegroundService 失败 " + t);
                                Timeline.add(c, "rec", "rec_error", Report.jo("stage", "start_service", "error", String.valueOf(t)));
                                removeOverlay(c);
                            }
                        }
                    }, ok ? 1000 : 0);
                } catch (Throwable t) { lastStartError = "start: " + t; }
            }
        }, preDelay);
    }

    private static volatile boolean screenWoken = false;
    private static volatile long lastWakeMs = 0;
    private static volatile int wakeFails = 0;
    private static volatile int wakeUnseen = 0;     // 亮屏页连着几次没露面
    private static volatile long permWaitSince = 0;

    /** 透明 Activity 路径：先直接 startActivity；同时发一条全屏通知兜底（系统在锁屏/灭屏时会把它的 fullScreenIntent 拉起）。 */
    static void wakeViaActivity(final Context c, final String why) {
        final long t0 = System.currentTimeMillis();
        final Intent ai = new Intent(c, RecWakeActivity.class).putExtra("why", why).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_NO_ANIMATION);
        try {
            android.app.NotificationManager nm = (android.app.NotificationManager) c.getSystemService(Context.NOTIFICATION_SERVICE);
            if (nm.getNotificationChannel("glasscam_recwake") == null)
                nm.createNotificationChannel(new android.app.NotificationChannel("glasscam_recwake", "录音自愈（亮屏）", android.app.NotificationManager.IMPORTANCE_HIGH));
            PendingIntent pi = PendingIntent.getActivity(c, 41, ai, PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
            android.app.Notification n = new android.app.Notification.Builder(c, "glasscam_recwake").setSmallIcon(Notifs.statIcon(c))
                    .setContentTitle("正在恢复录音").setContentText("录音服务被系统停掉了，正在重新启动").setCategory(android.app.Notification.CATEGORY_ALARM)
                    .setFullScreenIntent(pi, true).setAutoCancel(true).setTimeoutAfter(30_000).build();
            nm.notify(WAKE_NOTIF_ID, n);
        } catch (Throwable t) { Store.log(c, "rec 全屏通知失败 " + t); }
        try { c.startActivity(ai); } catch (Throwable t) { Store.log(c, "rec 直接启动亮屏 Activity 失败（改靠全屏通知）" + t); }
        // 亮屏页没露面：刚装完新版的几秒里，系统会先收走「后台弹出页面」的权限，随后才补回来（12-23 因此多停了一分多钟）。
        // 这不算起不来，隔几秒再试，最多连试 5 次；还不行就照常退避。
        new Handler(Looper.getMainLooper()).postDelayed(new Runnable() {
            @Override public void run() {
                if (RecService.inst != null || RecWakeActivity.shownMs >= t0 || wakeUnseen >= 5) return;
                wakeUnseen++;
                wakeFails = Math.max(0, wakeFails - 1);
                lastWakeMs = 0;
                startingSince = 0;
                Store.log(c, "rec 亮屏页没露面，几秒后再试（第 " + wakeUnseen + " 次）");
                armWatch(c, 4_000);
            }
        }, 6_000);
    }

    static void removeOverlay(final Context c) {
        final View_ w = overlay;
        if (w == null) return;
        overlay = null;
        new Handler(Looper.getMainLooper()).post(new Runnable() {
            @Override public void run() {
                try { ((android.view.WindowManager) c.getSystemService(Context.WINDOW_SERVICE)).removeView(w.v); } catch (Throwable ignored) { }
            }
        });
    }

    static String lastStartError() { return lastStartError; }

    // ---------- 该不该录 ----------

    static boolean shouldRecord(Context c, Cfg cfg, long now, String[] whyOut) {
        String why;
        boolean r = true;
        if (!cfg.modOn("rec", false)) { r = false; why = "off"; }
        else {
            JSONObject ctl = readCtl(c, now);
            String hold = ctl == null ? "" : ctl.optString("hold", "");
            if ("stop".equals(hold)) { r = false; why = "manual_stop"; }
            else if ("force".equals(hold)) { why = "manual_force"; }
            else {
                JSONObject rc = cfg.modCfg("rec");
                if (rc.optBoolean("night_enabled", false) && inNight(rc, now)) {
                    if (!rc.optBoolean("night_home_only", true)) { r = false; why = "night"; }
                    else {
                        String[] basis = new String[1];
                        if (isHome(c, cfg, now, basis)) { r = false; why = "night_home"; }
                        else why = "night_away(" + basis[0] + ")";
                    }
                } else why = "schedule";
                if ("pause".equals(hold) && r) why = "manual_pause";
            }
        }
        if (whyOut != null && whyOut.length > 0) whyOut[0] = why;
        return r;
    }

    static boolean inNight(JSONObject rc, long now) {
        int from = hm(rc.optString("night_from", "")), to = hm(rc.optString("night_to", ""));   // 没配起止时间 = 没有夜间时段
        Calendar cal = Calendar.getInstance();
        cal.setTimeInMillis(now);
        int m = cal.get(Calendar.HOUR_OF_DAY) * 60 + cal.get(Calendar.MINUTE);
        return from <= to ? (m >= from && m < to) : (m >= from || m < to);
    }

    private static int hm(String s) {
        try { String[] p = s.split(":"); return Integer.parseInt(p[0].trim()) * 60 + Integer.parseInt(p[1].trim()); } catch (Exception e) { return 0; }
    }

    /** 和 CamService.atHome 同一规则：新鲜定位（≤20 分钟）优先看半径，没有新鲜定位才看是否连着家里 Wi-Fi。 */
    static boolean isHome(Context c, Cfg cfg, long now, String[] basisOut) {
        Location best = null;
        try {
            LocationManager lm = (LocationManager) c.getSystemService(Context.LOCATION_SERVICE);
            for (String p : new String[]{LocationManager.PASSIVE_PROVIDER, LocationManager.GPS_PROVIDER, LocationManager.NETWORK_PROVIDER}) {
                Location l = lm.getLastKnownLocation(p);
                if (l != null && (best == null || l.getTime() > best.getTime())) best = l;
            }
        } catch (Throwable ignored) { }
        if (cfg.homeLocSet() && best != null && now - best.getTime() < cfg.homeLocFreshSec * 1000L) {   // 没设家的位置就不按位置判断
            float[] d = new float[1];
            Location.distanceBetween(best.getLatitude(), best.getLongitude(), cfg.homeLat, cfg.homeLon, d);
            if (basisOut != null) basisOut[0] = "loc:" + Math.round(d[0]) + "m";
            return d[0] <= cfg.homeRadius;
        }
        String ssid = null;
        try {
            WifiInfo wi = ((WifiManager) c.getApplicationContext().getSystemService(Context.WIFI_SERVICE)).getConnectionInfo();
            String s = wi == null ? null : wi.getSSID();
            if (s != null && !s.contains("unknown ssid")) ssid = s.startsWith("\"") && s.endsWith("\"") && s.length() >= 2 ? s.substring(1, s.length() - 1) : s;
        } catch (Throwable ignored) { }
        if (ssid != null && cfg.homeSsids.contains(ssid)) { if (basisOut != null) basisOut[0] = "wifi"; return true; }
        if (basisOut != null) basisOut[0] = best == null ? "none" : "stale_loc";
        return false;
    }

    // ---------- 状态 / 人工保持 ----------

    static File recDir(Context c) { return Store.dir(c, SUB); }

    static File dayDir(Context c, long t) {
        File d = new File(recDir(c), Store.day(t));
        d.mkdirs();
        return d;
    }

    static JSONObject readState(Context c) {
        return ModHost.readJson(new File(recDir(c), "state.json"));
    }

    static boolean alive(JSONObject st, long now) {
        return st != null && st.optBoolean("service_running", false) && now - st.optLong("last_beat_ms", 0) < BEAT_FRESH_MS;
    }

    /** ctl.json：只返回仍有效的保持（到期的返回 null）。 */
    static JSONObject readCtl(Context c, long now) {
        JSONObject o = ModHost.readJson(new File(recDir(c), "ctl.json"));
        if (o == null) return null;
        String h = o.optString("hold", "");
        if (h.isEmpty()) return null;
        long until = o.optLong("until_ms", 0);
        if (until > 0 && now > until) return null;
        return o;
    }

    static void writeCtl(Context c, JSONObject o) {
        try {
            File tmp = new File(recDir(c), "ctl.json.tmp");
            try (FileOutputStream w = new FileOutputStream(tmp)) { w.write(o.toString(1).getBytes("UTF-8")); }
            tmp.renameTo(new File(recDir(c), "ctl.json"));
        } catch (Throwable t) { Store.log(c, "rec ctl 写失败 " + t); }
    }

    static JSONObject status(Context c) {
        JSONObject o = new JSONObject();
        try {
            if (c == null) c = appCtx;
            long now = System.currentTimeMillis();
            Cfg cfg = Cfg.load(c);
            boolean enabled = cfg.modOn("rec", false);
            String[] why = new String[1];
            boolean should = shouldRecord(c, cfg, now, why);
            JSONObject st = readState(c);
            boolean alive = alive(st, now);
            JSONObject rc = cfg.modCfg("rec");
            o.put("enabled", enabled).put("should_record", should).put("should_why", why[0]).put("svc_alive", alive);
            long beat = st == null ? 0 : st.optLong("last_beat_ms", 0);
            o.put("last_beat_ms", beat);
            String state, reason;
            JSONObject ctl = readCtl(c, now);
            if (!enabled) { state = "off"; reason = "录音模块未开启"; }
            else if (alive) {
                state = st.optString("state", "recording");
                reason = st.optString("state_reason", "");
            } else if (ctl != null && "stop".equals(ctl.optString("hold"))) { state = "stopped"; reason = "人工停止中"; }
            else if (!should && why[0].startsWith("night")) { state = "night"; reason = "夜里按规则不录（" + rc.optString("night_from", "") + "–" + rc.optString("night_to", "") + "）"; }
            else if (should) {
                if (now - startingSince < 25_000) { state = "starting"; reason = "正在启动"; }
                else { state = "down"; reason = "该录但录音服务不在" + (lastStartError.isEmpty() ? "" : "：" + lastStartError); }
            } else { state = "stopped"; reason = why[0]; }
            o.put("state", state).put("state_reason", reason);
            long since = st == null ? 0 : st.optLong("since_ms", 0);
            long down = 0;
            if (enabled && should && !alive) {
                long ds = downSince;
                if (ds == 0) ds = beat > 0 && now - beat < 6 * 3600_000L ? beat : now;
                down = Math.max(0, now - ds);
            }
            o.put("down_ms", down);
            if (st != null) {
                for (String k : new String[]{"since_ms", "file", "seg_start_ms", "offset_ms", "silenced", "pause_reason", "pause_since_ms", "by", "max_drift_ms", "last_event"})
                    if (st.has(k)) o.put(k, st.get(k));
                if (alive) { o.put("source", st.optString("source", rc.optString("source", "voice_recognition"))); o.put("bitrate_kbps", st.optInt("bitrate_kbps", rc.optInt("bitrate_kbps", 32))); o.put("rate", st.optInt("rate", rc.optInt("sample_rate", 16000))); }
            }
            if (!o.has("source")) { o.put("source", rc.optString("source", "voice_recognition")).put("bitrate_kbps", rc.optInt("bitrate_kbps", 32)).put("rate", rc.optInt("sample_rate", 16000)); }
            o.put("silenced", alive && st != null && st.optBoolean("silenced", false));
            // 今天统计
            JSONObject stats = todayStats(c, now);
            long cur = alive && "recording".equals(state) ? st.optLong("offset_ms", 0) : 0;
            o.put("today_rec_ms", stats.optLong("rec_ms", 0) + cur).put("today_segments", stats.optInt("segments", 0)).put("today_bytes", stats.optLong("bytes", 0))
                    .put("today_pause_count", stats.optInt("pauses", 0)).put("today_pauses", stats.optJSONObject("by") == null ? new JSONObject() : stats.optJSONObject("by"));
            o.put("overlay_ok", overlayOk).put("last_start_error", lastStartError);
            o.put("since_ms", since);
        } catch (Throwable t) {
            try { o.put("error", String.valueOf(t)); } catch (Throwable ignored) { }
        }
        return o;
    }

    /** 今天的段数 / 时长 / 字节 / 暂停次数：rec/YYYYMMDD/segments.jsonl 求和 + stats.json 的暂停计数。 */
    static JSONObject todayStats(Context c, long now) {
        JSONObject r = new JSONObject();
        try {
            long ms = 0, bytes = 0; int n = 0;
            File seg = new File(dayDir(c, now), "segments.jsonl");
            if (seg.exists()) {
                try (BufferedReader br = new BufferedReader(new FileReader(seg))) {
                    String line;
                    while ((line = br.readLine()) != null) {
                        try { JSONObject j = new JSONObject(line); ms += j.optLong("dur_ms", 0); bytes += j.optLong("bytes", 0); n++; } catch (Throwable ignored) { }
                    }
                }
            }
            r.put("rec_ms", ms).put("bytes", bytes).put("segments", n);
            JSONObject s = ModHost.readJson(new File(dayDir(c, now), "stats.json"));
            int p = 0; JSONObject by = new JSONObject();
            if (s != null) {
                JSONObject b = s.optJSONObject("by");
                if (b != null) { by = b; for (java.util.Iterator<String> it = b.keys(); it.hasNext(); ) p += b.optInt(it.next(), 0); }
            }
            r.put("pauses", p).put("by", by);
        } catch (Throwable ignored) { }
        return r;
    }

    // ---------- 命令 ----------

    static JSONObject command(Context c, String cmd, JSONObject args) {
        JSONObject out;
        try {
            if (c == null) c = appCtx;
            long now = System.currentTimeMillis();
            int minutes = args == null ? 0 : args.optInt("minutes", 0);
            String by = args == null ? "ctl" : args.optString("by", "ctl");
            Cfg cfg = Cfg.load(c);
            if (cmd == null) cmd = "status";
            switch (cmd) {
                case "start": {
                    if (!cfg.modOn("rec", false)) { out = status(c); out.put("ok", false).put("error", "mod_rec_off").put("hint", "先 module rec on"); return out; }
                    JSONObject ctl = new JSONObject();
                    String[] why = new String[1];
                    // 清掉保持；若夜间规则正拦着，加 force 保持（默认 2 小时）
                    writeCtl(c, new JSONObject().put("hold", "").put("set_at", now).put("by", by));
                    if (!shouldRecord(c, cfg, now, why) && !"off".equals(why[0])) {
                        int mm = minutes > 0 ? minutes : 120;
                        writeCtl(c, new JSONObject().put("hold", "force").put("until_ms", now + mm * 60_000L).put("set_at", now).put("by", by));
                    }
                    startingSince = 0; lastWakeMs = 0; wakeFails = 0; permWaitSince = 0;
                    if (RecService.inst == null) requestStart(c, "manual");
                    else RecService.inst.wakeUp();
                    break;
                }
                case "stop": {
                    int mm = minutes > 0 ? minutes : 60;
                    writeCtl(c, new JSONObject().put("hold", "stop").put("until_ms", now + mm * 60_000L).put("set_at", now).put("by", by));
                    if (RecService.inst != null) RecService.inst.wakeUp();
                    break;
                }
                case "pause": {
                    int mm = minutes > 0 ? minutes : 10;
                    writeCtl(c, new JSONObject().put("hold", "pause").put("until_ms", now + mm * 60_000L).put("set_at", now).put("by", by));
                    if (RecService.inst != null) RecService.inst.wakeUp();
                    break;
                }
                case "resume": {
                    writeCtl(c, new JSONObject().put("hold", "").put("set_at", now).put("by", by));
                    startingSince = 0;
                    if (RecService.inst == null) { if (cfg.modOn("rec", false)) requestStart(c, "manual"); }
                    else RecService.inst.wakeUp();
                    break;
                }
                case "sim": {
                    RecService sv = RecService.inst;
                    int secs = args == null ? 10 : args.optInt("seconds", 10);
                    if (sv == null) { out = status(c); out.put("ok", false).put("error", "录音服务没在运行"); return out; }
                    sv.simSilence(secs > 0 ? secs : 10, args == null ? "other" : args.optString("reason", "other"));
                    break;
                }
                case "ab": {
                    int secs = args == null ? 0 : args.optInt("seconds", 0);
                    RecService sv = RecService.inst;
                    boolean ok = sv != null && sv.startAb(secs > 0 ? secs : 300, args != null && args.optBoolean("seq", false));
                    out = status(c);
                    out.put("ok", ok).put("cmd", "ab");
                    if (!ok) out.put("error", sv == null ? "录音服务没在运行" : "A/B 测试已在进行");
                    return out;
                }
                case "status":
                    break;
                default:
                    out = status(c);
                    out.put("ok", false).put("error", "unknown_cmd:" + cmd);
                    return out;
            }
            try { Thread.sleep(cmd.equals("status") ? 0 : 400); } catch (InterruptedException ignored) { }
            out = status(c);
            out.put("ok", true).put("cmd", cmd);
        } catch (Throwable t) {
            out = new JSONObject();
            try { out.put("ok", false).put("error", String.valueOf(t)); } catch (Throwable ignored) { }
        }
        return out;
    }

    // ---------- 残留 .aac → m4a ----------

    private static final Object SWEEP_LOCK = new Object();
    private static final Object REMUX_LOCK = new Object();

    static void sweepAsync(final Context c) {
        lastSweepMs = System.currentTimeMillis();
        Thread t = new Thread(new Runnable() {
            @Override public void run() {
                // 串行：start() 两次、tick 每 10 分钟都会开清扫线程，10-16 08:09 同一个 .aac 被 3 个线程同时转过
                synchronized (SWEEP_LOCK) {
                    try { sweep(c); } catch (Throwable e) { Store.log(c, "rec 清扫异常 " + e); }
                }
            }
        }, "gc-rec-sweep");
        t.setDaemon(true);
        t.start();
    }

    static void sweep(Context c) {
        File[] days = recDir(c).listFiles();
        if (days == null) return;
        RecService s = RecService.inst;
        String active = s == null ? "" : s.currentName();
        for (File d : days) {
            if (!d.isDirectory()) continue;
            File[] fs = d.listFiles();
            if (fs == null) continue;
            for (File f : fs) {
                String n = f.getName();
                if (!n.endsWith(".aac") || n.equals(active)) continue;
                if (System.currentTimeMillis() - f.lastModified() < 15_000) continue;
                if (f.length() == 0) {   // 刚开一段就被打断，一个字节都没录进去：转不了，留着每次清扫都白试一遍
                    if (f.delete()) Store.log(c, "rec 删掉空的残留 " + n);
                    continue;
                }
                File m4a = new File(d, n.substring(0, n.length() - 4) + ".m4a");
                if (remuxAtomic(c, f, m4a)) { markM4a(c, parseStart(n), m4a.getName(), m4aDurMs(m4a), m4a.length()); Store.log(c, "rec 残留转换 " + n + " → m4a"); }
                else Store.log(c, "rec 残留转换失败 " + n);
            }
            try { reconcile(c, d, active); } catch (Throwable e) { Store.log(c, "rec 补登记异常 " + e); }
        }
    }

    /**
     * 目录里有录音文件、segments.jsonl 却没有对应行的，补一行（进程被杀的那一段只有在「运行记录」还写着 recording 时才会被 recoverLost 登记；
     * 10-16 一天里 5 段因此没行：080000、093956、100627、113000、120000，音频本身没丢）。
     * m4a 用真实时长；还没转的 .aac 先记估算（approx），转完 markM4a 会改正。
     */
    static synchronized void reconcile(Context c, File day, String active) {
        File[] fs = day.listFiles();
        if (fs == null) return;
        java.util.Set<String> have = new java.util.HashSet<>();
        java.util.List<Object[]> unmarked = new java.util.ArrayList<>();   // 登记了但 m4a 标记还是 false 的行（转 m4a 时登记还没写好，或进程在转换中被杀）
        File seg = new File(day, "segments.jsonl");
        if (seg.exists()) {
            try (BufferedReader br = new BufferedReader(new FileReader(seg))) {
                String line;
                while ((line = br.readLine()) != null) {
                    try {
                        JSONObject j = new JSONObject(line);
                        have.add(j.optString("file", ""));
                        if (!j.optBoolean("m4a", false)) unmarked.add(new Object[]{j.optLong("start_ms"), j.optString("file", "")});
                    } catch (Throwable ignored) { }
                }
            } catch (Throwable ignored) { }
        }
        for (Object[] u : unmarked) {
            File m = new File(day, (String) u[1]);
            File a = new File(day, ((String) u[1]).replaceAll("\\.m4a$", ".aac"));
            if (m.exists() && !a.exists() && m.length() > 100) markM4a(c, (Long) u[0], m.getName(), m4aDurMs(m), m.length());
        }
        java.util.Arrays.sort(fs);
        for (File f : fs) {
            String n = f.getName();
            if (!n.startsWith("rec_") || !(n.endsWith(".m4a") || n.endsWith(".aac")) || n.equals(active)) continue;
            if (n.endsWith(".aac") && System.currentTimeMillis() - f.lastModified() < 15_000) continue;   // m4a 是转完才有的（行在关段时已写），不用等
            String m4aName = n.endsWith(".aac") ? n.substring(0, n.length() - 4) + ".m4a" : n;
            if (have.contains(m4aName)) continue;
            long start = parseStart(n);
            boolean isM4a = n.endsWith(".m4a");
            long dur = isM4a ? m4aDurMs(f) : 0;
            if (dur <= 0) dur = Math.max(0, f.lastModified() - start);
            try {
                appendSegment(c, start, Report.jo("file", m4aName, "start_ms", start, "end_ms", start + dur, "dur_ms", dur, "bytes", f.length(),
                        "source", "", "bitrate_kbps", 0, "rate", 0, "end_reason", "lost", "m4a", isM4a, "approx", !isM4a, "recovered", "sweep"));
                have.add(m4aName);
                Store.log(c, "rec 补登记缺失的段 " + n + " 时长约 " + (dur / 1000) + " 秒");
            } catch (Throwable t) { Store.log(c, "rec 补登记失败 " + n + " " + t); }
        }
    }

    /** 文件名 rec_YYYYMMDD_HHMMSS.xxx → 开始时刻毫秒（用来定位当天目录）。 */
    static long parseStart(String name) {
        try {
            java.util.Date d = new java.text.SimpleDateFormat("yyyyMMdd_HHmmss", java.util.Locale.US).parse(name.substring(4, 19));
            return d.getTime();
        } catch (Throwable t) { return System.currentTimeMillis(); }
    }

    /**
     * 转成 m4a 并删掉 .aac，全程只允许一个线程在转（关段后台线程、清扫线程都走这里）；先写 .m4a.part，成功才改名，所以别的线程、
     * 被杀的进程都不会看到写了一半的 m4a，也不会再有「后到的线程把先转好的完整 m4a 删掉」的事（10-16 复盘发现的竞态窗口）。
     * .aac 已经不在、m4a 已经有了 → 直接返回 true（别的线程做完了）。
     */
    static boolean remuxAtomic(Context c, File aac, File m4a) {
        synchronized (REMUX_LOCK) {
            if (!aac.exists()) return m4a.exists() && m4a.length() > 100;
            File part = new File(m4a.getParentFile(), m4a.getName() + ".part");
            try {
                if (part.exists()) part.delete();
                if (remux(c, aac, part) && part.renameTo(m4a)) { aac.delete(); return true; }
            } catch (Throwable t) { Store.log(c, "rec 原子转换异常 " + aac.getName() + " " + t); }
            part.delete();
            return false;
        }
    }

    /** ADTS aac → m4a（不重新编码）。成功返回 true。 */
    static boolean remux(Context c, File aac, File m4a) {
        MediaExtractor ex = new MediaExtractor();
        MediaMuxer mx = null;
        try {
            if (aac.length() < 200) return false;
            ex.setDataSource(aac.getAbsolutePath());
            int track = -1; MediaFormat fmt = null;
            for (int i = 0; i < ex.getTrackCount(); i++) {
                MediaFormat f = ex.getTrackFormat(i);
                String mime = f.getString(MediaFormat.KEY_MIME);
                if (mime != null && mime.startsWith("audio/")) { track = i; fmt = f; break; }
            }
            if (track < 0) return false;
            ex.selectTrack(track);
            mx = new MediaMuxer(m4a.getAbsolutePath(), MediaMuxer.OutputFormat.MUXER_OUTPUT_MPEG_4);
            int dst = mx.addTrack(fmt);
            mx.start();
            ByteBuffer buf = ByteBuffer.allocate(64 * 1024);
            MediaCodec.BufferInfo bi = new MediaCodec.BufferInfo();
            int n = 0;
            while (true) {
                buf.clear();
                int sz = ex.readSampleData(buf, 0);
                if (sz < 0) break;
                bi.offset = 0; bi.size = sz; bi.presentationTimeUs = ex.getSampleTime(); bi.flags = 0;
                mx.writeSampleData(dst, buf, bi);
                n++;
                ex.advance();
            }
            mx.stop();
            mx.release();
            mx = null;
            return n > 0 && m4a.length() > 100;
        } catch (Throwable t) {
            Store.log(c, "rec remux 失败 " + aac.getName() + " " + t);
            return false;
        } finally {
            try { ex.release(); } catch (Throwable ignored) { }
            if (mx != null) { try { mx.release(); } catch (Throwable ignored) { } }
        }
    }

    /** 往 stats.json 记一次暂停（by 原因）。 */
    static synchronized void countPause(Context c, long t, String reason) {
        try {
            File f = new File(dayDir(c, t), "stats.json");
            JSONObject s = ModHost.readJson(f);
            if (s == null) s = new JSONObject();
            JSONObject by = s.optJSONObject("by");
            if (by == null) by = new JSONObject();
            by.put(reason, by.optInt(reason, 0) + 1);
            s.put("by", by);
            try (FileOutputStream w = new FileOutputStream(f)) { w.write(s.toString(1).getBytes("UTF-8")); }
        } catch (Throwable ignored) { }
    }


    /** 转成 m4a 之后把 segments.jsonl 里这一段的 m4a 标记改成 true（关段时写的是 false）。 */
    static void markM4a(Context c, long startMs, String name) { markM4a(c, startMs, name, 0, 0); }

    /** 读 m4a 的真实时长（毫秒），读不出来返回 0。 */
    static long m4aDurMs(File m4a) {
        android.media.MediaMetadataRetriever r = new android.media.MediaMetadataRetriever();
        try {
            r.setDataSource(m4a.getAbsolutePath());
            String d = r.extractMetadata(android.media.MediaMetadataRetriever.METADATA_KEY_DURATION);
            return d == null ? 0 : Long.parseLong(d);
        } catch (Throwable t) { return 0; } finally { try { r.release(); } catch (Throwable ignored) { } }
    }

    /** durMs>0 且这一段是被杀后补记的估算段（approx=true）：用 m4a 的真实时长改正 end_ms/dur_ms/bytes，去掉 approx。 */
    static synchronized void markM4a(Context c, long startMs, String name, long durMs, long bytes) {
        try {
            File f = new File(dayDir(c, startMs), "segments.jsonl");
            if (!f.exists()) return;
            StringBuilder sb = new StringBuilder();
            boolean hit = false;
            try (BufferedReader br = new BufferedReader(new FileReader(f))) {
                String line;
                while ((line = br.readLine()) != null) {
                    try {
                        JSONObject j = new JSONObject(line);
                        if (name.equals(j.optString("file")) && !j.optBoolean("m4a", false)) {
                            j.put("m4a", true);
                            if (durMs > 0 && j.optBoolean("approx", false)) {
                                j.put("end_ms", j.optLong("start_ms") + durMs); j.put("dur_ms", durMs); j.remove("approx");
                            }
                            if (bytes > 0) j.put("bytes", bytes);   // 关段时记的是 .aac 的字节数，转完以后改成 m4a 文件真实大小（10-16 登记的字节数和文件对不上）
                            line = j.toString(); hit = true;
                        }
                    } catch (Throwable ignored) { }
                    sb.append(line).append('\n');
                }
            }
            if (!hit) return;
            File tmp = new File(f.getParentFile(), "segments.jsonl.tmp");
            try (FileOutputStream w = new FileOutputStream(tmp)) { w.write(sb.toString().getBytes("UTF-8")); }
            tmp.renameTo(f);
        } catch (Throwable t) { Store.log(c, "segments.jsonl 更新失败 " + t); }
    }

    /** 加锁（和 markM4a 读全文再覆盖互斥，暂停密集时追加的行不会被覆盖丢掉）；同一个文件已有行就不再追加（recoverLost 和清扫补登记会各补一行，10-17 103000 就重复了，今日录音时长多算约 16 分钟）。 */
    static synchronized void appendSegment(Context c, long startMs, JSONObject o) {
        try {
            File f = new File(dayDir(c, startMs), "segments.jsonl");
            String base = baseName(o.optString("file", ""));
            if (!base.isEmpty() && f.exists()) {
                try (BufferedReader br = new BufferedReader(new FileReader(f))) {
                    String line;
                    while ((line = br.readLine()) != null) {
                        try { if (base.equals(baseName(new JSONObject(line).optString("file", "")))) return; } catch (Throwable ignored) { }
                    }
                }
            }
            try (FileWriter w = new FileWriter(f, true)) { w.write(o.toString() + "\n"); }
        } catch (Throwable t) { Store.log(c, "segments.jsonl 写失败 " + t); }
    }

    private static String baseName(String file) {
        return file.replaceAll("\\.(m4a|aac)$", "");
    }
}
