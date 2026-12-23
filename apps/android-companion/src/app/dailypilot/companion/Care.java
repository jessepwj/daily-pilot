package app.dailypilot.companion;

import android.Manifest;
import android.app.AppOpsManager;
import android.app.job.JobInfo;
import android.app.job.JobScheduler;
import android.app.usage.UsageEvents;
import android.app.usage.UsageStatsManager;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.SharedPreferences;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageManager;
import android.location.Location;
import android.location.LocationManager;
import android.media.AudioManager;
import android.net.ConnectivityManager;
import android.net.LinkAddress;
import android.net.LinkProperties;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.net.NetworkInfo;
import android.os.BatteryManager;
import android.os.Build;
import android.os.Process;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.File;
import java.io.RandomAccessFile;
import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.Inet4Address;
import java.net.InetAddress;
import java.net.NetworkInterface;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Calendar;
import java.util.Collections;
import java.util.Date;
import java.util.Enumeration;
import java.util.HashMap;
import java.util.Iterator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.concurrent.atomic.AtomicBoolean;

/**
 * 模块 C「看护」（见 MODULES.md C）：缺省只盯 Tailscale 在不在，掉了自己重连；可选（mod_care_cfg.watch 里写 gpslogger / recorder）
 * 盯 GPSLogger、小米录音机，GPSLogger 掉了尝试用它的 TASKER_COMMAND 广播拉起，拉不起来的写进 health 的 needs_mac 交给电脑；
 * 配了 mod_care_cfg.heartbeat_host 才定时向电脑发 UDP 心跳。
 *
 * 「在不在」的判断依据（应用内部能用的手段，非 shell；无 root、读不了别人的 Android/data）：
 *  1) UsageStats 的 FOREGROUND_SERVICE_START/STOP 事件（需 PACKAGE_USAGE_STATS，主会话 appops 开）。
 *     强停、被杀、用户关掉都会留 STOP；每轮只查上次游标之后的增量，首次回溯 8 天（长跑的服务靠那条很早的 START）。
 *  2) PackageManager 的 FLAG_STOPPED（被强制停止，且之后没被拉起）。
 *  3) 常驻通知旁证：读 :notif 进程写的 notif/日期.jsonl 里该包最后一条常驻通知是 post 还是 remove（仅 1 不可用/无记录时才用）。
 *  4) Tailscale 专用：设备上是否有 100.64/10 的 tailnet 地址（NetworkInterface，不受分流排除影响）、
 *     ConnectivityManager 里有没有 VPN 网络（GlassCam 被 Tailscale 分流排除时系统可能不给看，所以只当正面证据）。
 *  拿不准一律写「不明」，不瞎报「掉了」。
 *
 * 另外盯 App 自己的全天录音（Rec，mod_rec 开着才管）：该录而 down_ms>3 分钟 → 自愈（Rec.command start，5 分钟最多一次，时间轴 care/rec_selfheal）；
 * down_ms>10 分钟 → health.rec_red=true + 提醒通知（Notifs.remind id=12，静默时段由 Notifs 处理，红着时最多每小时再提醒一次）；恢复后清掉。
 */
final class Care implements Mod {
    static final String P_GPS = "com.mendhak.gpslogger";
    static final String P_REC = "com.android.soundrecorder";
    static final String P_TS = "com.tailscale.ipn";
    static final int JOB_ID = 7101;
    static final String OK = "ok", UNK = "不明", DOWN = "掉了";
    private static final long DAY = 86_400_000L;
    private static final String[] ALL_APPS = {"tailscale"};   // GPSLogger 10-15 18:20 起退役（App 定位已替代），要看护它就在 mod_care_cfg.watch 里写上

    // ---- 配置（config.json 的 mod_care_cfg；缺省值写在这里）----
    private int hbSec = 300, hbPort = 9;
    private String hbHost = "";   // 心跳目标（电脑的 Tailscale 或局域网地址）；空 = 不发心跳
    private boolean tsReconnect = true, gpsRestart = true, useNotif = true;
    private int reconnectGapSec = 300, gpsGapSec = 300, gpsMaxTries = 3, graceSec = 90, needAfterSec = 120;
    private int quietStartMin = -1, quietEndMin = -1;   // 静默时段（分钟数）；-1 = 没设，不做静默
    private final ArrayList<String> watch = new ArrayList<>();

    // ---- 运行状态 ----
    private Context app;
    private SharedPreferences sp;
    private final Object lock = new Object();
    private final LinkedHashMap<String, AppSt> apps = new LinkedHashMap<>();
    private final ArrayList<String> needsMac = new ArrayList<>();
    private final HashMap<String, String> subErr = new HashMap<>();
    private long lastTickMs;

    // 前台服务事件跟踪（worker 线程写，tick 线程读，lock 保护）
    private final HashMap<String, HashMap<String, Long>> fgsAlive = new HashMap<>();   // pkg → {类名 → START 时刻}
    private final HashMap<String, Long> fgsLastTs = new HashMap<>();
    private final HashMap<String, Boolean> fgsLastOn = new HashMap<>();
    private final HashMap<String, String> fgsLastCls = new HashMap<>();
    private final HashMap<String, Long> tlLogged = new HashMap<>();                    // pkg|类名 → 已写进时间轴的最后事件时刻
    private long fgsCursor;
    private boolean usageGranted, usageReady;
    private int usageEvents;
    private long usageCostMs, usageAt;
    private String usageErr = "";
    private final AtomicBoolean usageBusy = new AtomicBoolean(false);

    // Tailscale 重连、GPSLogger 拉起
    private int tsAttempts, gpsAttempts;
    private long tsLastTry, gpsLastTry, tsDownLoggedAt;

    // 心跳（静态：CareJob 也会发）
    private static final AtomicBoolean HB_BUSY = new AtomicBoolean(false);
    private static volatile long hbLastTry, hbLastOk, hbSent, hbFail, hbSkip;
    private static volatile String hbVia = "", hbWhy = "", hbLocal = "";

    // 全天录音盯防（tick 线程写，health 线程读）
    static final int REC_NOTIF_ID = 12;
    private volatile boolean recRed;
    private volatile String recState = "";
    private volatile long recDownMs, recHealAt, recRemindAt, recHeals;
    private volatile long recLongPauseNoted;

    // JobScheduler
    private long jobCheckedAt;
    private boolean jobScheduled;
    private static volatile long jobKicks, jobLastKick;

    @Override public String name() { return "care"; }
    @Override public boolean defaultOn() { return true; }

    // =====================================================================
    // 生命周期
    // =====================================================================

    @Override public void start(Context ctx, Cfg cfg) {
        app = ctx.getApplicationContext();
        sp = app.getSharedPreferences("care", Context.MODE_PRIVATE);
        readCfg(cfg.modCfg("care"));
        loadState();
        try { ensureJob(); } catch (Throwable t) { subErr.put("job", String.valueOf(t)); }
    }

    @Override public void stop() {
        // ModHost.stopAll 在服务被停（onDestroy）时也会调 stop；这时 mod_care 仍是开的，JobScheduler 兜底必须留着
        // 才能把服务重新拉起来。只有开关真的关了才取消。
        try {
            if (app != null && !Cfg.load(app).modOn("care", true)) {
                ((JobScheduler) app.getSystemService(Context.JOB_SCHEDULER_SERVICE)).cancel(JOB_ID);
                jobScheduled = false;
            }
        } catch (Throwable ignored) { }
    }

    private void readCfg(JSONObject c) {
        hbSec = Math.max(60, c.optInt("heartbeat_sec", 300));
        hbHost = c.optString("heartbeat_host", "").trim();
        hbPort = c.optInt("heartbeat_port", 9);
        tsReconnect = c.optBoolean("tailscale_reconnect", true);
        gpsRestart = c.optBoolean("gps_restart", true);
        useNotif = c.optBoolean("notif_evidence", true);
        reconnectGapSec = Math.max(60, c.optInt("tailscale_reconnect_gap_sec", 300));
        gpsGapSec = Math.max(60, c.optInt("gps_restart_gap_sec", 300));
        gpsMaxTries = Math.max(1, c.optInt("gps_restart_max", 3));
        graceSec = Math.max(0, c.optInt("grace_sec", 90));
        needAfterSec = Math.max(0, c.optInt("need_mac_after_sec", 120));
        quietStartMin = hm(c.optString("quiet_start", ""), -1);
        quietEndMin = hm(c.optString("quiet_end", ""), -1);
        watch.clear();
        JSONArray w = c.optJSONArray("watch");
        if (w != null) for (int i = 0; i < w.length(); i++) { String s = w.optString(i); if (!s.isEmpty() && !watch.contains(s)) watch.add(s); }
        if (w == null || watch.isEmpty()) Collections.addAll(watch, ALL_APPS);
    }

    private static int hm(String s, int def) {
        try { String[] p = s.split(":"); return Integer.parseInt(p[0].trim()) * 60 + Integer.parseInt(p[1].trim()); } catch (Exception e) { return def; }
    }

    // =====================================================================
    // 每轮
    // =====================================================================

    @Override public void tick(Context ctx, Cfg cfg, long now) {
        if (app == null) { app = ctx.getApplicationContext(); sp = app.getSharedPreferences("care", Context.MODE_PRIVATE); loadState(); }
        readCfg(cfg.modCfg("care"));
        lastTickMs = now;
        try { if (now - jobCheckedAt > 600_000L) { jobCheckedAt = now; ensureJob(); } } catch (Throwable t) { subErr.put("job", String.valueOf(t)); }

        // ① 前台服务事件：worker 线程里查，最多等 0.7 秒，没查完就用上一轮的结果（下一轮有）
        try { boolean gr = isUsageGranted(app); synchronized (lock) { usageGranted = gr; } } catch (Throwable ignored) { }
        try { refreshUsageBounded(now); subErr.remove("usage"); } catch (Throwable t) { subErr.put("usage", String.valueOf(t)); }

        // ② 逐个应用判断
        LinkedHashMap<String, AppSt> cur = new LinkedHashMap<>();
        for (String n : watch) {
            AppSt a;
            try {
                if (n.equals("gpslogger")) a = evalSvc(n, P_GPS, now);
                else if (n.equals("recorder")) a = evalSvc(n, P_REC, now);
                else if (n.equals("tailscale")) a = evalTailscale(now);
                else continue;
                subErr.remove("eval_" + n);
            } catch (Throwable t) {
                subErr.put("eval_" + n, String.valueOf(t));
                a = new AppSt();
                a.status = UNK; a.basis = "判断过程出错: " + t; a.checked = now;
            }
            settle(n, a, now);
            cur.put(n, a);
        }
        synchronized (lock) { apps.clear(); apps.putAll(cur); }

        // ③④ 动作与 needs_mac
        try { act(now); subErr.remove("act"); } catch (Throwable t) { subErr.put("act", String.valueOf(t)); }

        // ④b 全天录音盯防
        try { watchRec(cfg, now); subErr.remove("rec"); } catch (Throwable t) { subErr.put("rec", String.valueOf(t)); }

        // ⑤ 心跳
        try { maybeHeartbeat(now); subErr.remove("hb"); } catch (Throwable t) { subErr.put("hb", String.valueOf(t)); }

        // ⑥ 远程控制自愈（Android 11+：5555 丢失且连着 Wi-Fi 时自动打开无线调试，等电脑接手）
        try { RemoteCtl.autoRestoreAsync(app, now); } catch (Throwable ignored) { }
        saveState();
    }

    @Override public long wantNext(long now) {
        long w = 0;
        try {
            // 心跳只有真能进隧道时才值得叫醒；进不了隧道就不为它多醒（白天眼镜本来就 2–5 分钟醒一次）
            if (hbLastTry == 0) w = now + 60_000L;
            else if (hbVia.equals("sent")) w = hbLastTry + hbSec * 1000L;
            synchronized (lock) {
                AppSt ts = apps.get("tailscale");
                if (tsReconnect && ts != null && DOWN.equals(ts.status)) {
                    long t = Math.max(tsLastTry + reconnectGapSec * 1000L, now + 30_000L);
                    if (w == 0 || t < w) w = t;
                }
                AppSt g = apps.get("gpslogger");
                if (gpsRestart && g != null && DOWN.equals(g.status) && gpsAttempts < gpsMaxTries) {
                    long t = Math.max(gpsLastTry + gpsGapSec * 1000L, now + 30_000L);
                    if (w == 0 || t < w) w = t;
                }
            }
        } catch (Throwable ignored) { }
        return w;
    }

    // =====================================================================
    // 判断：GPSLogger / 录音机（前台服务型）
    // =====================================================================

    /** 一个被看护应用的当前判断。 */
    static final class AppSt {
        String status = UNK, basis = "";
        long lastOk, downSince, checked;
        JSONObject sig = new JSONObject();
    }

    /** 判断一个前台服务型应用所需的全部输入（采集和决定分开，决定部分是纯函数，电脑上可以单测）。 */
    static final class SvcIn {
        boolean installed = true, stopped;
        String fs = "na";                 // alive | dead | none | na
        long evTs, startTs;               // 该包最近一次前台服务事件时刻 / 在运行服务最早的 START 时刻
        String cls = "";
        boolean useNotif = true;
        String notifWhy;                  // 通知监听不可信的原因；null = 可信
        long[] nt;                        // 通知旁证 {时刻, 1=发出/0=移除}；null = 没有记录
        String usageWhy = "UsageStats 不可用";
    }

    private AppSt evalSvc(String name, String pkg, long now) throws Exception {
        PackageManager pm = app.getPackageManager();
        ApplicationInfo ai = null;
        try { ai = pm.getApplicationInfo(pkg, 0); } catch (PackageManager.NameNotFoundException ignored) { }
        SvcIn in = new SvcIn();
        in.installed = ai != null;
        in.stopped = ai != null && (ai.flags & ApplicationInfo.FLAG_STOPPED) != 0;
        in.fs = fgsState(pkg);
        in.evTs = fgsTs(pkg);
        in.startTs = fgsStart(pkg);
        in.cls = fgsCls(pkg);
        in.useNotif = useNotif;
        in.usageWhy = usageUnavailableWhy();
        if (in.installed && !in.stopped && !in.fs.equals("alive")) {
            // 前台服务事件没给出「在运行」时才去翻通知旁证（省一次读盘）
            in.notifWhy = useNotif ? notifWhy(now) : "通知旁证已关闭";
            in.nt = useNotif ? notifLast(pkg, now) : null;
        }
        AppSt a = decideSvc(in, now);
        a.checked = now;
        if (a.status.equals(OK)) {
            if (name.equals("recorder")) addRecorderInfo(a, now);
            if (name.equals("gpslogger")) addGpsInfo(a, now);
        }
        try { if (name.equals("recorder")) a.sig.put("quiet_window", inQuiet(now)); } catch (Exception ignored) { }
        return a;
    }

    /** 纯函数：输入 → ok / 不明 / 掉了 + 依据。拿不准一律「不明」。 */
    static AppSt decideSvc(SvcIn in, long now) throws Exception {
        AppSt a = new AppSt();
        a.checked = now;
        a.sig.put("fgs", in.fs).put("stopped", in.stopped);
        String cls = shortCls(in.cls);
        if (!in.installed) {
            a.status = UNK; a.basis = "PackageManager 查不到该包（未安装或对本应用不可见）";
        } else if (in.stopped) {
            a.status = DOWN; a.basis = "应用处于强制停止状态（PackageManager FLAG_STOPPED），之后没被拉起";
        } else if (in.fs.equals("alive")) {
            a.status = OK;
            a.basis = "前台服务 " + cls + " 自 " + hmd(in.startTs) + " 起在运行（UsageStats 前台服务事件）";
        } else if (in.fs.equals("dead")) {
            a.downSince = in.evTs;
            boolean listenerOk = in.notifWhy == null;
            a.sig.put("notif", in.nt == null ? (listenerOk ? "无记录" : "不可用") : (in.nt[1] == 1 ? "ongoing" : "gone"));
            if (in.nt != null && in.nt[1] == 1 && in.nt[0] > in.evTs + 5000 && listenerOk) {
                a.status = UNK; a.basis = "前台服务事件显示 " + cls + " 于 " + hmd(in.evTs) + " 停止，但之后又见到它的常驻通知（" + hmd(in.nt[0]) + "），两者矛盾";
            } else {
                a.status = DOWN; a.basis = "前台服务 " + cls + " 于 " + hmd(in.evTs) + " 停止（UsageStats 前台服务事件），之后没有新的启动";
            }
        } else {
            // 前台服务事件用不了（没授权、还在初始化）或 8 天内没有该包的事件：看通知旁证
            boolean listenerOk = in.useNotif && in.notifWhy == null;
            String base = in.fs.equals("na") ? in.usageWhy : "UsageStats 8 天内没有该包的前台服务事件";
            long[] nt = listenerOk ? in.nt : null;
            if (nt != null && nt[1] == 1) {
                a.status = OK; a.basis = base + "；通知旁证：常驻通知最后一次是发出（" + hmd(nt[0]) + "），之后没被移除";
                a.sig.put("notif", "ongoing");
            } else if (nt != null) {
                a.status = DOWN; a.basis = base + "；通知旁证：常驻通知于 " + hmd(nt[0]) + " 被移除，之后没有新的";
                a.sig.put("notif", "gone");
                a.downSince = nt[0];
            } else {
                a.status = UNK; a.basis = base + "；通知旁证" + (listenerOk ? "也没有该包常驻通知的记录" : "不可用（" + (in.notifWhy == null ? "已关闭" : in.notifWhy) + "）");
            }
        }
        return a;
    }

    private void addRecorderInfo(AppSt a, long now) {
        try {
            AudioManager am = (AudioManager) app.getSystemService(Context.AUDIO_SERVICE);
            int n = am.getActiveRecordingConfigurations().size();
            a.sig.put("rec_sessions", n);
            if (n == 0) a.sig.put("note", "服务在，但系统里没有录音会话（可能被通话或其他应用打断）；电脑的恢复脚本负责");
        } catch (Throwable ignored) { }
    }

    private void addGpsInfo(AppSt a, long now) {
        try {
            LocationManager lm = (LocationManager) app.getSystemService(Context.LOCATION_SERVICE);
            @SuppressWarnings("MissingPermission") Location l = lm.getLastKnownLocation(LocationManager.GPS_PROVIDER);
            if (l != null) a.sig.put("gps_fix_age_s", Math.max(0, (now - l.getTime()) / 1000));
            a.sig.put("note", "只能确认服务在；看不到 GPSLogger 的 CSV（他人 Android/data 读不了），出点情况由电脑的 phone_health 查");
        } catch (Throwable ignored) { }
    }

    private String usageUnavailableWhy() {
        synchronized (lock) {
            if (!usageGranted) return "未授权 PACKAGE_USAGE_STATS（需 adb shell appops set app.dailypilot.companion GET_USAGE_STATS allow）";
            if (!usageReady) return "UsageStats 事件还在初始化" + (usageErr.isEmpty() ? "" : "（" + usageErr + "）");
        }
        return "UsageStats 不可用";
    }

    // =====================================================================
    // 判断：Tailscale
    // =====================================================================

    /** Tailscale 判断的输入。iface/vpn 是 {present|absent|na, 描述}。 */
    static final class TsIn {
        boolean installed = true, stopped, net = true;
        String fs = "na";
        long evTs;
        String[] iface = {"na", ""}, vpn = {"na", ""};
    }

    private AppSt evalTailscale(long now) throws Exception {
        ApplicationInfo ai = null;
        try { ai = app.getPackageManager().getApplicationInfo(P_TS, 0); } catch (PackageManager.NameNotFoundException ignored) { }
        TsIn in = new TsIn();
        in.installed = ai != null;
        in.stopped = ai != null && (ai.flags & ApplicationInfo.FLAG_STOPPED) != 0;
        in.fs = fgsState(P_TS);
        in.evTs = fgsTs(P_TS);
        in.iface = tailnetIface();
        in.vpn = vpnNetwork();
        in.net = hasUnderlyingInternet();
        AppSt a = decideTailscale(in);
        a.checked = now;
        return a;
    }

    /** 纯函数。有 tailnet 地址或 Tailscale 的 VPN 网络 = ok；其余只在有硬证据（强停/前台服务停了/接口列表正常却没有 tailnet 地址）时才判「掉了」。 */
    static AppSt decideTailscale(TsIn in) throws Exception {
        AppSt a = new AppSt();
        a.sig.put("iface", in.iface[0]).put("vpn_net", in.vpn[0]).put("fgs", in.fs).put("underlying_net", in.net);
        if (in.iface[0].equals("present")) {
            a.status = OK; a.basis = "设备上有 tailnet 地址：" + in.iface[1] + "（NetworkInterface）";
        } else if (in.vpn[0].equals("present")) {
            a.status = OK; a.basis = "存在 Tailscale 的 VPN 网络：" + in.vpn[1] + "（ConnectivityManager）";
        } else if (!in.installed) {
            a.status = UNK; a.basis = "PackageManager 查不到 Tailscale（未安装或对本应用不可见）";
        } else if (in.stopped) {
            a.status = DOWN; a.basis = "Tailscale 处于强制停止状态（FLAG_STOPPED），且设备上没有 tailnet 地址";
        } else if (in.fs.equals("dead")) {
            a.status = DOWN; a.basis = "Tailscale VPN 服务（IPNService）于 " + hmd(in.evTs) + " 停止（UsageStats），设备上没有 tailnet 地址";
            a.downSince = in.evTs;
        } else if (in.iface[0].equals("absent") && !in.fs.equals("alive")) {
            a.status = DOWN; a.basis = "设备上没有 tailnet 地址（" + in.iface[1] + "），ConnectivityManager 也看不到 Tailscale 的 VPN 网络"
                    + (in.fs.equals("na") ? "" : "，UsageStats 8 天内无其前台服务事件");
        } else if (in.iface[0].equals("absent")) {
            a.status = UNK; a.basis = "Tailscale 的 VPN 服务在运行，但设备上暂时没有 tailnet 地址（可能正在重连）";
        } else {
            a.status = UNK; a.basis = "读不出网络接口（" + in.iface[1] + "）；ConnectivityManager 没看到 VPN 网络（本应用被 Tailscale 分流排除时系统可能不显示）；不能据此判定掉线";
        }
        if (a.status.equals(DOWN) && !in.net) {
            a.status = UNK; a.basis = "手机当前没有可用网络，Tailscale 无从连起（" + a.basis + "）";
            a.downSince = 0;
        }
        return a;
    }

    /** 设备上有没有 tailnet 地址（100.64/10 或 fd7a:115c:a1e0::/48）。返回 {present|absent|na, 描述}。 */
    private static String[] tailnetIface() {
        try {
            Enumeration<NetworkInterface> en = NetworkInterface.getNetworkInterfaces();
            if (en == null) return new String[]{"na", "getNetworkInterfaces 返回 null"};
            int n = 0, real = 0;
            String found = null;
            while (en.hasMoreElements()) {
                NetworkInterface ni = en.nextElement();
                n++;
                for (Enumeration<InetAddress> ea = ni.getInetAddresses(); ea.hasMoreElements(); ) {
                    InetAddress ad = ea.nextElement();
                    if (!ad.isLoopbackAddress() && !ad.isLinkLocalAddress()) real++;
                    if (isTailnet(ad) && found == null) found = ni.getName() + " " + ad.getHostAddress();
                }
            }
            if (found != null) return new String[]{"present", found};
            // 列表里连一个正常地址（Wi-Fi/移动网）都没有：要么手机没网，要么系统没给我们看，都不能据此说「没有 tailnet」
            if (real == 0) return new String[]{"na", n == 0 ? "接口列表为空" : "接口列表里没有可用地址（共 " + n + " 个接口）"};
            return new String[]{"absent", "共 " + n + " 个接口、" + real + " 个可用地址，没有 tailnet 地址"};
        } catch (Throwable t) {
            return new String[]{"na", t.toString()};
        }
    }

    @SuppressWarnings("deprecation")
    private String[] vpnNetwork() {
        try {
            ConnectivityManager cm = (ConnectivityManager) app.getSystemService(Context.CONNECTIVITY_SERVICE);
            Network[] all = cm.getAllNetworks();
            int vpns = 0;
            for (Network n : all) {
                NetworkCapabilities nc = cm.getNetworkCapabilities(n);
                if (nc == null || !nc.hasTransport(NetworkCapabilities.TRANSPORT_VPN)) continue;
                vpns++;
                String extra = "";
                try { NetworkInfo ni = cm.getNetworkInfo(n); if (ni != null && ni.getExtraInfo() != null) extra = ni.getExtraInfo(); } catch (Throwable ignored) { }
                LinkProperties lp = cm.getLinkProperties(n);
                String tn = null;
                if (lp != null) for (LinkAddress la : lp.getLinkAddresses()) if (isTailnet(la.getAddress())) tn = lp.getInterfaceName() + " " + la.getAddress().getHostAddress();
                if (extra.contains(P_TS) || tn != null) return new String[]{"present", (tn != null ? tn : "VPN") + (extra.isEmpty() ? "" : " " + extra)};
            }
            return new String[]{"absent", vpns + " 个 VPN 网络，均不是 Tailscale"};
        } catch (Throwable t) {
            return new String[]{"na", t.toString()};
        }
    }

    @SuppressWarnings("deprecation")
    private boolean hasUnderlyingInternet() {
        try {
            ConnectivityManager cm = (ConnectivityManager) app.getSystemService(Context.CONNECTIVITY_SERVICE);
            Network an = cm.getActiveNetwork();
            if (an != null) {
                NetworkCapabilities nc = cm.getNetworkCapabilities(an);
                if (nc != null && nc.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)) return true;
            }
            for (Network n : cm.getAllNetworks()) {
                NetworkCapabilities nc = cm.getNetworkCapabilities(n);
                if (nc != null && !nc.hasTransport(NetworkCapabilities.TRANSPORT_VPN) && nc.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)) return true;
            }
        } catch (Throwable ignored) { }
        return false;
    }

    private static boolean isTailnet(InetAddress a) {
        if (a == null) return false;
        byte[] b = a.getAddress();
        if (a instanceof Inet4Address) return b.length == 4 && (b[0] & 0xFF) == 100 && (b[1] & 0xC0) == 0x40;
        return b.length == 16 && (b[0] & 0xFF) == 0xfd && (b[1] & 0xFF) == 0x7a && (b[2] & 0xFF) == 0x11 && (b[3] & 0xFF) == 0x5c
                && (b[4] & 0xFF) == 0xa1 && (b[5] & 0xFF) == 0xe0;
    }

    // =====================================================================
    // 状态落定、动作
    // =====================================================================

    /** 记录状态变化（只记变化）、最近确认时间、掉线起点。 */
    private void settle(String n, AppSt a, long now) {
        String prev = sp.getString("st_" + n, "");
        long downSince = sp.getLong("down_" + n, 0);
        if (a.status.equals(OK)) {
            a.lastOk = now;
            if (downSince > 0 && n.equals("tailscale")) {
                Timeline.add(app, "care", "tailscale_up", jo("down_s", Math.max(0, (now - downSince) / 1000), "attempts", tsAttempts));
            }
            downSince = 0;
            if (n.equals("tailscale")) tsAttempts = 0;
            if (n.equals("gpslogger")) gpsAttempts = 0;
            sp.edit().remove("need_" + n).apply();
        } else {
            a.lastOk = sp.getLong("ok_" + n, 0);
            if (a.status.equals(DOWN) && downSince == 0) downSince = a.downSince > 0 ? a.downSince : now;
        }
        a.downSince = downSince;
        if (!prev.isEmpty() && !prev.equals(a.status)) {
            Timeline.add(app, "care", "app_state", jo("app", n, "from", prev, "to", a.status, "basis", a.basis));
        }
        SharedPreferences.Editor e = sp.edit().putString("st_" + n, a.status).putLong("down_" + n, downSince);
        if (a.status.equals(OK)) e.putLong("ok_" + n, now);
        e.apply();
    }

    private void act(long now) {
        ArrayList<String> need = new ArrayList<>();
        AppSt ts, g, r;
        synchronized (lock) { ts = apps.get("tailscale"); g = apps.get("gpslogger"); r = apps.get("recorder"); }

        // Tailscale 掉了：CONNECT_VPN，最多每 5 分钟一次（没网络时 evalTailscale 已判成「不明」，不会走到这里）
        if (ts != null && ts.status.equals(DOWN)) {
            if (tsReconnect && now - tsLastTry >= reconnectGapSec * 1000L - 5000L && now - ts.downSince >= Math.min(graceSec, 60) * 1000L) {
                tsLastTry = now;
                tsAttempts++;
                boolean sent = false;
                try {
                    Intent i = new Intent("com.tailscale.ipn.CONNECT_VPN").setComponent(new ComponentName(P_TS, "com.tailscale.ipn.IPNReceiver"));
                    app.sendBroadcast(i);
                    sent = true;
                } catch (Throwable t) { Store.log(app, "care: CONNECT_VPN 发送失败 " + t); }
                Timeline.add(app, "care", "tailscale_reconnect", jo("attempt", tsAttempts, "sent", sent, "down_s", Math.max(0, (now - ts.downSince) / 1000), "basis", ts.basis));
            }
            if (tsAttempts >= 3) need.add("tailscale");
        }

        // GPSLogger 掉了：发它的 TASKER_COMMAND immediatestart（与 Mac 的 phone_health 同一条）；拉不起来就交给 Mac
        if (g != null && g.status.equals(DOWN)) {
            boolean grace = now - g.downSince >= graceSec * 1000L;
            if (gpsRestart && grace && gpsAttempts < gpsMaxTries && now - gpsLastTry >= gpsGapSec * 1000L - 5000L) {
                gpsLastTry = now;
                gpsAttempts++;
                boolean sent = false;
                try {
                    Intent i = new Intent("com.mendhak.gpslogger.TASKER_COMMAND").setComponent(new ComponentName(P_GPS, "com.mendhak.gpslogger.TaskerReceiver"))
                            .putExtra("immediatestart", true);
                    app.sendBroadcast(i);
                    sent = true;
                } catch (Throwable t) { Store.log(app, "care: GPSLogger 拉起广播失败 " + t); }
                Timeline.add(app, "care", "gps_restart", jo("attempt", gpsAttempts, "sent", sent, "down_s", Math.max(0, (now - g.downSince) / 1000)));
            }
            if ((!gpsRestart || gpsAttempts >= gpsMaxTries) && now - g.downSince >= needAfterSec * 1000L) need.add("gpslogger");
        }

        // 录音机没有不点屏幕就能拉起的办法（只有 DIRECT_RECORD 这个 Activity），只记录，交给 Mac
        if (r != null && r.status.equals(DOWN) && now - r.downSince >= needAfterSec * 1000L) need.add("recorder");

        for (String n : need) {
            if (!sp.getBoolean("need_" + n, false)) {
                sp.edit().putBoolean("need_" + n, true).apply();
                AppSt a = n.equals("recorder") ? r : n.equals("gpslogger") ? g : ts;
                Timeline.add(app, "care", "need_ui_restart", jo("app", n, "since", a == null ? 0 : a.downSince, "basis", a == null ? "" : a.basis,
                        "quiet_window", inQuiet(now)));
            }
        }
        synchronized (lock) { needsMac.clear(); needsMac.addAll(need); }
    }

    // =====================================================================
    // 全天录音盯防（Rec 是 App 自己的模块；Rec 自带 3 分钟闹钟自愈，这里是第二道，并负责「修不回来」时叫人）
    // =====================================================================

    private void watchRec(Cfg cfg, long now) {
        if (!cfg.modOn("rec", false)) {   // 模块没开：什么都不盯，把残留的红清掉
            if (recRed || recRemindAt > 0) clearRecRed(now, 0);
            recState = "off"; recDownMs = 0;
            return;
        }
        JSONObject st = Rec.status(app);
        boolean should = st.optBoolean("should_record", false);
        long down = should ? st.optLong("down_ms", 0) : 0;
        String state = st.optString("state", "");
        String reason = st.optString("state_reason", "");
        recState = state;
        recDownMs = down;

        // 自愈：该录、停了超过 3 分钟 → 调一次 start；同一次中断 5 分钟内最多一次。没有麦克风权限时起多少次都没用，等人来给
        boolean noMic = should && Rec.noMic(app);
        if (should && !noMic && down > 180_000L && now - recHealAt >= 300_000L) {
            recHealAt = now;
            recHeals++;
            sp.edit().putLong("rec_heal_at", now).apply();
            Timeline.add(app, "care", "rec_selfheal", jo("down_s", down / 1000, "state", state, "reason", reason, "heals", recHeals));
            final Context c = app;
            Thread t = new Thread(new Runnable() {   // Rec.command(start) 里会睡 400ms，不占 tick 的 2 秒
                @Override public void run() { try { Rec.command(c, "start", null); } catch (Throwable e) { Store.log(c, "care: 录音自愈失败 " + e); } }
            }, "care-rec-heal");
            t.setDaemon(true);
            t.start();
        }

        // 让路（别的应用占着麦）超过 10 分钟：只记一笔，不抢麦、不变红、不发通知（长通话、长时间语音输入也会这样，属正常）。同一次让路只记一次。
        long pauseSince = st.optLong("pause_since_ms", 0);
        if ("paused".equals(state) && st.optBoolean("silenced", false) && pauseSince > 0 && now - pauseSince > 600_000L && pauseSince != recLongPauseNoted) {
            recLongPauseNoted = pauseSince;
            Timeline.add(app, "care", "rec_long_pause", jo("since_ms", pauseSince, "min", (now - pauseSince) / 60_000L, "reason", st.optString("pause_reason", ""), "by", st.optString("by", "")));
        }

        if (should && down > 600_000L) {
            if (!recRed) {
                recRed = true;
                Timeline.add(app, "care", "rec_red", jo("down_s", down / 1000, "state", state, "reason", reason));
            }
            // 通知：第一次尽快发（静默时段 remind 返回 false，不记已发，白天再补）；之后红着时每小时最多提醒一次。权限是人收走的，半天提一次
            if (now - recRemindAt >= (noMic ? 12 * 3_600_000L : 3_600_000L) || recRemindAt == 0) {
                String why = reason.isEmpty() ? "录音服务没在跑" : reason;
                if (noMic ? Notifs.remind(app, REC_NOTIF_ID, "录音停了：没有麦克风权限", "点这里允许使用麦克风，马上接着录。不想录了，在 App 里关掉全天录音，就不再提醒。", false,
                                new Intent(app, MainActivity.class).putExtra("ask_mic", true).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP))
                        : Notifs.remind(app, REC_NOTIF_ID, "录音停了", why + "，已超过 10 分钟没录上", false)) {
                    recRemindAt = now;
                    sp.edit().putLong("rec_remind_at", now).apply();
                }
            }
        } else if (recRed || recRemindAt > 0) {
            clearRecRed(now, down);
        }
    }

    /** 录音恢复（或模块关了）：清红、撤掉还挂着的「录音停了」通知。 */
    private void clearRecRed(long now, long down) {
        boolean wasRed = recRed;
        recRed = false;
        if (recRemindAt > 0) {
            try { ((android.app.NotificationManager) app.getSystemService(Context.NOTIFICATION_SERVICE)).cancel(REC_NOTIF_ID); } catch (Throwable ignored) { }
        }
        recRemindAt = 0;
        sp.edit().remove("rec_remind_at").apply();
        if (wasRed) Timeline.add(app, "care", "rec_recovered", jo("state", recState));
    }

    private boolean inQuiet(long now) {
        if (quietStartMin < 0 || quietEndMin < 0) return false;   // 没设静默时段
        Calendar c = Calendar.getInstance();
        c.setTimeInMillis(now);
        int m = c.get(Calendar.HOUR_OF_DAY) * 60 + c.get(Calendar.MINUTE);
        return quietStartMin <= quietEndMin ? (m >= quietStartMin && m < quietEndMin) : (m >= quietStartMin || m < quietEndMin);
    }

    // =====================================================================
    // 前台服务事件（UsageStats）
    // =====================================================================

    private static boolean isUsageGranted(Context c) {
        AppOpsManager ao = (AppOpsManager) c.getSystemService(Context.APP_OPS_SERVICE);
        int mode = android.os.Build.VERSION.SDK_INT >= 29
                ? ao.unsafeCheckOpNoThrow(AppOpsManager.OPSTR_GET_USAGE_STATS, Process.myUid(), c.getPackageName())
                : ao.checkOpNoThrow(AppOpsManager.OPSTR_GET_USAGE_STATS, Process.myUid(), c.getPackageName());
        if (mode == AppOpsManager.MODE_DEFAULT) return c.checkCallingOrSelfPermission(Manifest.permission.PACKAGE_USAGE_STATS) == PackageManager.PERMISSION_GRANTED;
        return mode == AppOpsManager.MODE_ALLOWED;
    }

    private void refreshUsageBounded(final long now) throws Exception {
        synchronized (lock) { if (!usageGranted) return; }   // 没授权就不起线程了，fgsState 会返回 na
        if (!usageBusy.compareAndSet(false, true)) return;   // 上一次还没查完（比如首次回溯 8 天）
        Thread t = new Thread(new Runnable() {
            @Override public void run() {
                long t0 = System.currentTimeMillis();
                try { refreshUsage(now); }
                catch (Throwable e) { synchronized (lock) { usageErr = e.toString(); } Store.log(app, "care: UsageStats 查询失败 " + e); }
                finally { synchronized (lock) { usageCostMs = System.currentTimeMillis() - t0; } usageBusy.set(false); }
            }
        }, "care-usage");
        t.setDaemon(true);
        t.start();
        t.join(700);
    }

    private void refreshUsage(long now) throws Exception {
        boolean g = isUsageGranted(app);
        synchronized (lock) { usageGranted = g; usageAt = now; }
        if (!g) return;
        UsageStatsManager usm = (UsageStatsManager) app.getSystemService(Context.USAGE_STATS_SERVICE);
        long cur;
        synchronized (lock) { cur = fgsCursor; }
        boolean first = cur == 0;
        long begin = first ? now - 8 * DAY : Math.max(now - 8 * DAY, cur - 120_000L);
        int n = 0;
        for (long t0 = begin; t0 < now; ) {
            long t1 = Math.min(now + 1000L, t0 + DAY);       // 按天分段，避免一次回溯 8 天的数据量过大
            UsageEvents ue = usm.queryEvents(t0, t1);
            if (ue == null) throw new IllegalStateException("queryEvents 返回 null");
            UsageEvents.Event e = new UsageEvents.Event();
            while (ue.hasNextEvent()) {
                ue.getNextEvent(e);
                n++;
                onEvent(e, !first);
            }
            t0 = t1;
        }
        synchronized (lock) { fgsCursor = now; usageReady = true; usageEvents = n; usageErr = ""; }
        saveFgs();
    }

    private void onEvent(UsageEvents.Event e, boolean writeTimeline) {
        applyFgs(e.getEventType(), e.getTimeStamp(), e.getPackageName(), e.getClassName(), writeTimeline);
    }

    /** 前台服务事件状态机（包私有，电脑上可单测）。 */
    void applyFgs(int t, long ts, String pkg, String clsName, boolean writeTimeline) {
        if (t == UsageEvents.Event.DEVICE_SHUTDOWN || t == UsageEvents.Event.DEVICE_STARTUP) {
            // 关机/开机之前启动的服务都已不在；开机后重新起的会有新的 START
            long cut = t == UsageEvents.Event.DEVICE_SHUTDOWN ? ts + 1 : ts;
            synchronized (lock) {
                for (HashMap<String, Long> m : fgsAlive.values()) {
                    for (Iterator<Map.Entry<String, Long>> it = m.entrySet().iterator(); it.hasNext(); ) if (it.next().getValue() < cut) it.remove();
                }
            }
            return;
        }
        if (t != UsageEvents.Event.FOREGROUND_SERVICE_START && t != UsageEvents.Event.FOREGROUND_SERVICE_STOP) return;
        if (!P_GPS.equals(pkg) && !P_REC.equals(pkg) && !P_TS.equals(pkg)) return;
        String cls = clsName == null ? "" : clsName;
        boolean on = t == UsageEvents.Event.FOREGROUND_SERVICE_START;
        boolean log;
        synchronized (lock) {
            HashMap<String, Long> m = fgsAlive.get(pkg);
            if (m == null) { m = new HashMap<>(); fgsAlive.put(pkg, m); }
            if (on) m.put(cls, ts); else m.remove(cls);
            Long prev = fgsLastTs.get(pkg);
            if (prev == null || ts >= prev) { fgsLastTs.put(pkg, ts); fgsLastOn.put(pkg, on); fgsLastCls.put(pkg, cls); }
            String k = pkg + "|" + cls;
            Long done = tlLogged.get(k);
            log = done == null || ts > done;
            if (log) tlLogged.put(k, ts);
        }
        if (log && writeTimeline) Timeline.addAt(app, ts, "care", on ? "fgs_start" : "fgs_stop", jo("pkg", pkg, "cls", cls));
    }

    /** alive=有在运行的前台服务；dead=最近一次事件是停止；none=8 天内没有该包事件；na=不可用（没授权/还在初始化）。 */
    String fgsState(String pkg) {
        synchronized (lock) {
            if (!usageGranted || !usageReady) return "na";
            HashMap<String, Long> m = fgsAlive.get(pkg);
            if (m != null && !m.isEmpty()) return "alive";
            return fgsLastTs.containsKey(pkg) ? "dead" : "none";
        }
    }

    private long fgsTs(String pkg) { synchronized (lock) { Long v = fgsLastTs.get(pkg); return v == null ? 0 : v; } }

    private boolean fgsOn(String pkg) { synchronized (lock) { Boolean v = fgsLastOn.get(pkg); return v != null && v; } }

    private String fgsCls(String pkg) { synchronized (lock) { String v = fgsLastCls.get(pkg); return v == null ? "" : v; } }

    private long fgsStart(String pkg) {
        synchronized (lock) {
            HashMap<String, Long> m = fgsAlive.get(pkg);
            long best = 0;
            if (m != null) for (Long v : m.values()) if (best == 0 || v < best) best = v;
            return best;
        }
    }

    static String shortCls(String c) {
        if (c == null || c.isEmpty()) return "(未知类)";
        int i = c.lastIndexOf('.');
        return i >= 0 ? c.substring(i + 1) : c;
    }

    private void saveFgs() {
        try {
            JSONObject o = new JSONObject();
            synchronized (lock) {
                JSONObject alive = new JSONObject();
                for (Map.Entry<String, HashMap<String, Long>> en : fgsAlive.entrySet()) {
                    JSONObject m = new JSONObject();
                    for (Map.Entry<String, Long> c : en.getValue().entrySet()) m.put(c.getKey(), c.getValue());
                    alive.put(en.getKey(), m);
                }
                JSONObject last = new JSONObject();
                for (Map.Entry<String, Long> en : fgsLastTs.entrySet()) {
                    last.put(en.getKey(), jo("ts", en.getValue(), "on", fgsLastOn.get(en.getKey()), "cls", fgsLastCls.get(en.getKey())));
                }
                JSONObject tl = new JSONObject();
                for (Map.Entry<String, Long> en : tlLogged.entrySet()) tl.put(en.getKey(), en.getValue());
                o.put("cursor", fgsCursor).put("alive", alive).put("last", last).put("tl", tl);
            }
            sp.edit().putString("fgs", o.toString()).apply();
        } catch (Throwable ignored) { }
    }

    private void loadState() {
        try {
            tsAttempts = sp.getInt("ts_attempts", 0);
            gpsAttempts = sp.getInt("gps_attempts", 0);
            tsLastTry = sp.getLong("ts_last", 0);
            gpsLastTry = sp.getLong("gps_last", 0);
            recHealAt = sp.getLong("rec_heal_at", 0);
            recRemindAt = sp.getLong("rec_remind_at", 0);
            String s = sp.getString("fgs", "");
            if (s.isEmpty()) return;
            JSONObject o = new JSONObject(s);
            synchronized (lock) {
                fgsCursor = o.optLong("cursor", 0);
                JSONObject alive = o.optJSONObject("alive");
                if (alive != null) for (Iterator<String> it = alive.keys(); it.hasNext(); ) {
                    String pkg = it.next();
                    JSONObject m = alive.getJSONObject(pkg);
                    HashMap<String, Long> mm = new HashMap<>();
                    for (Iterator<String> ic = m.keys(); ic.hasNext(); ) { String c = ic.next(); mm.put(c, m.getLong(c)); }
                    fgsAlive.put(pkg, mm);
                }
                JSONObject last = o.optJSONObject("last");
                if (last != null) for (Iterator<String> it = last.keys(); it.hasNext(); ) {
                    String pkg = it.next();
                    JSONObject m = last.getJSONObject(pkg);
                    fgsLastTs.put(pkg, m.optLong("ts")); fgsLastOn.put(pkg, m.optBoolean("on")); fgsLastCls.put(pkg, m.optString("cls"));
                }
                JSONObject tl = o.optJSONObject("tl");
                if (tl != null) for (Iterator<String> it = tl.keys(); it.hasNext(); ) { String k = it.next(); tlLogged.put(k, tl.getLong(k)); }
                if (fgsCursor > 0) usageReady = true;   // 有持久化的跟踪状态；是否仍有效由下一次增量查询确认，授权丢了会变回「不可用」
            }
        } catch (Throwable t) { Store.log(app, "care: 读取持久状态失败 " + t); }
    }

    private void saveState() {
        try { sp.edit().putInt("ts_attempts", tsAttempts).putInt("gps_attempts", gpsAttempts).putLong("ts_last", tsLastTry).putLong("gps_last", gpsLastTry).apply(); }
        catch (Throwable ignored) { }
    }

    // =====================================================================
    // 通知旁证（读 :notif 进程写的 notif/日期.jsonl）
    // =====================================================================

    /** 通知监听本身可信吗？可信返回 null，否则返回原因。 */
    private String notifWhy(long now) {
        JSONObject h = readJson(new File(new File(Store.root(app), "health"), "notif.json"));
        if (h == null) return "没有 health/notif.json（通知监听没跑过）";
        if (!h.optBoolean("connected", false)) return "通知监听未连接";
        if (!h.optBoolean("enabled", true)) return "mod_notif 关闭";
        if (now - h.optLong("ts", 0) > 20 * 60_000L) return "通知监听的健康文件已过期";
        return null;
    }

    /** 该包最近一条常驻通知事件：{时刻, 1=发出/0=移除}；近 3 天没有返回 null。只扫每天文件末尾 512KB。 */
    private long[] notifLast(String pkg, long now) {
        String needle = "\"pkg\":\"" + pkg + "\"";
        try {
            for (int d = 0; d < 3; d++) {
                File f = new File(new File(Store.root(app), "notif"), Store.day(now - d * DAY) + ".jsonl");
                if (!f.exists() || f.length() == 0) continue;
                String[] lines = tail(f, 512 * 1024);
                for (int i = lines.length - 1; i >= 0; i--) {
                    String ln = lines[i];
                    if (!ln.contains(needle)) continue;
                    JSONObject o;
                    try { o = new JSONObject(ln); } catch (Throwable e) { continue; }
                    if (!pkg.equals(o.optString("pkg")) || !o.optBoolean("ongoing", false)) continue;
                    String ev = o.optString("ev");
                    if (ev.equals("post")) return new long[]{o.optLong("ts"), 1};
                    if (ev.equals("remove")) return new long[]{o.optLong("ts"), 0};
                }
            }
        } catch (Throwable ignored) { }
        return null;
    }

    private static String[] tail(File f, int max) throws Exception {
        try (RandomAccessFile r = new RandomAccessFile(f, "r")) {
            long len = r.length();
            long start = Math.max(0, len - max);
            r.seek(start);
            byte[] b = new byte[(int) (len - start)];
            r.readFully(b);
            String s = new String(b, "UTF-8");
            String[] ls = s.split("\n");
            if (start > 0 && ls.length > 0) ls[0] = "";   // 从文件中间切的，第一行可能是半行
            return ls;
        }
    }

    // =====================================================================
    // JobScheduler 兜底
    // =====================================================================

    private void ensureJob() {
        JobScheduler js = (JobScheduler) app.getSystemService(Context.JOB_SCHEDULER_SERVICE);
        if (js.getPendingJob(JOB_ID) != null) { jobScheduled = true; return; }
        JobInfo ji = new JobInfo.Builder(JOB_ID, new ComponentName(app, CareJob.class))
                .setPeriodic(JobInfo.getMinPeriodMillis()).setPersisted(true).build();
        jobScheduled = js.schedule(ji) == JobScheduler.RESULT_SUCCESS;
        Store.log(app, "care: 调度 JobScheduler 兜底 " + (jobScheduled ? "成功" : "失败"));
    }

    /** CareJob 调用：status.json 的 next_wake 过期超过 6 分钟就拉起 CamService，并发一次心跳。 */
    static void jobWork(Context c) {
        long now = System.currentTimeMillis();
        try {
            File f = new File(Store.root(c), "status.json");
            long behind = Long.MIN_VALUE;
            JSONObject st = readJson(f);
            if (st != null) {
                String nw = st.optString("next_wake", "");
                try { behind = now - new SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss.SSSXXX", Locale.US).parse(nw).getTime(); }
                catch (Throwable e) { behind = f.exists() ? now - f.lastModified() - 20 * 60_000L : Long.MIN_VALUE; }
            } else if (!f.exists()) {
                behind = Long.MAX_VALUE / 2;   // 服务从没写过状态：当作没在跑
            }
            if (behind > 6 * 60_000L) {
                jobKicks++;
                jobLastKick = now;
                Timeline.add(c, "care", "job_kick", jo("behind_s", behind > Long.MAX_VALUE / 4 ? -1 : behind / 1000));
                try { c.startForegroundService(new Intent(c, CamService.class).setAction("care")); }
                catch (Throwable t) { Store.log(c, "care: JobScheduler 拉起 CamService 失败 " + t); }
            }
        } catch (Throwable t) { Store.log(c, "care: job 检查失败 " + t); }
        sendHeartbeat(c, null, "job", false);
    }

    // =====================================================================
    // 心跳
    // =====================================================================

    private void maybeHeartbeat(long now) {
        if (now - hbLastTry < hbSec * 1000L - 10_000L) return;
        final JSONObject sum = new JSONObject();
        synchronized (lock) { for (Map.Entry<String, AppSt> e : apps.entrySet()) { try { sum.put(e.getKey(), e.getValue().status); } catch (Exception ignored) { } } }
        final Context c = app;
        final String host = hbHost;
        final int port = hbPort;
        hbLastTry = now;
        Thread t = new Thread(new Runnable() {
            @Override public void run() { sendHeartbeat(c, sum, "tick", true, host, port); }
        }, "care-hb");
        t.setDaemon(true);
        t.start();
    }

    static void sendHeartbeat(Context c, JSONObject appsSummary, String why, boolean force) {
        JSONObject cfg = Cfg.load(c).modCfg("care");
        sendHeartbeat(c, appsSummary, why, force, cfg.optString("heartbeat_host", "").trim(), cfg.optInt("heartbeat_port", 9));
    }

    /**
     * 发一个 UDP 小包（JSON）到电脑的 Tailscale 地址（mod_care_cfg.heartbeat_host，没配就不发）。只在「这个包真会走进隧道」时才发：先对目标 connect 一个 UDP socket（不发包，
     * 只让内核选路），本地地址在 tailnet 范围内才发。GlassCam 被 Tailscale 分流排除时选到的是 Wi-Fi 地址，这时不发（否则包会漏到
     * 运营商网络的 100.64/10 内网里，也到不了 Mac），原因写进 health.heartbeat。网络异常全吞掉。
     */
    static void sendHeartbeat(Context c, JSONObject appsSummary, String why, boolean force, String host, int port) {
        if (host == null || host.isEmpty()) { hbVia = "off"; hbWhy = "没配心跳地址（mod_care_cfg.heartbeat_host），不发心跳"; return; }
        if (!HB_BUSY.compareAndSet(false, true)) return;
        try {
            long now = System.currentTimeMillis();
            if (!force && now - hbLastTry < 60_000L) { return; }
            hbLastTry = now;
            DatagramSocket s = new DatagramSocket();
            try {
                s.setSoTimeout(3000);
                InetAddress dst = InetAddress.getByName(host);
                try { s.connect(dst, port); }
                catch (Throwable ne) {   // 没网/无路由：不算失败，也不发（Android 的 DatagramSocket.connect 失败时抛的是 Error）
                    hbSkip++; hbVia = "skip_no_route"; hbWhy = "connect 失败（无网络或无路由）：" + ne; hbLocal = "";
                    return;
                }
                InetAddress local = s.getLocalAddress();
                hbLocal = local == null ? "" : String.valueOf(local.getHostAddress());
                if (!isTailnet(local)) {
                    hbSkip++;
                    hbVia = "skip_not_in_tunnel";
                    hbWhy = "到 " + host + " 的路由不走 Tailscale 隧道（本地地址 " + hbLocal + "）：Tailscale 没连上，或本应用被它分流排除";
                    return;
                }
                byte[] b = payload(c, appsSummary, why).toString().getBytes("UTF-8");
                s.send(new DatagramPacket(b, b.length));
                hbSent++;
                hbLastOk = System.currentTimeMillis();
                hbVia = "sent";
                hbWhy = "";
            } finally {
                s.close();
            }
        } catch (Throwable e) {
            hbFail++;
            hbVia = "error";
            hbWhy = e.toString();
        } finally {
            HB_BUSY.set(false);
        }
    }

    private static JSONObject payload(Context c, JSONObject appsSummary, String why) {
        long now = System.currentTimeMillis();
        JSONObject o = jo("app", "glasscam", "t", now, "iso", Store.iso(now), "dev", Build.MODEL, "why", why);
        try {
            Intent b = c.registerReceiver(null, new IntentFilter(Intent.ACTION_BATTERY_CHANGED));
            if (b != null) {
                int lv = b.getIntExtra(BatteryManager.EXTRA_LEVEL, -1), sc = b.getIntExtra(BatteryManager.EXTRA_SCALE, 100);
                int stt = b.getIntExtra(BatteryManager.EXTRA_STATUS, -1);
                o.put("bat", sc > 0 ? lv * 100 / sc : lv);
                o.put("chg", stt == BatteryManager.BATTERY_STATUS_CHARGING || stt == BatteryManager.BATTERY_STATUS_FULL);
            }
        } catch (Throwable ignored) { }
        try {
            JSONObject h = readJson(new File(Store.root(c), "health.json"));
            if (h != null) {
                JSONObject mods = h.optJSONObject("mods");
                JSONObject m = new JSONObject();
                if (mods != null) for (Iterator<String> it = mods.keys(); it.hasNext(); ) {
                    String k = it.next();
                    JSONObject mm = mods.optJSONObject(k);
                    if (mm == null) continue;
                    m.put(k, (mm.optBoolean("running") ? "run" : "off") + "/e" + mm.optLong("errors"));
                    if (appsSummary == null && k.equals("care")) {
                        JSONObject ap = mm.optJSONObject("apps");
                        if (ap != null) { appsSummary = new JSONObject(); for (Iterator<String> ia = ap.keys(); ia.hasNext(); ) { String an = ia.next(); appsSummary.put(an, ap.optJSONObject(an) == null ? "?" : ap.optJSONObject(an).optString("status")); } }
                    }
                }
                o.put("mods", m);
            }
            if (appsSummary != null) o.put("apps", appsSummary);
            JSONObject st = readJson(new File(Store.root(c), "status.json"));
            if (st != null) o.put("next_wake", st.optString("next_wake")).put("pending", st.optInt("pending")).put("glasses_bat", st.optInt("battery"));
        } catch (Throwable ignored) { }
        return o;
    }

    // =====================================================================
    // health
    // =====================================================================

    @Override public JSONObject health() {
        JSONObject o = new JSONObject();
        try {
            long now = System.currentTimeMillis();
            JSONObject ap = new JSONObject();
            JSONArray need = new JSONArray();
            synchronized (lock) {
                for (Map.Entry<String, AppSt> e : apps.entrySet()) {
                    AppSt a = e.getValue();
                    ap.put(e.getKey(), jo("status", a.status, "basis", a.basis, "last_ok", a.lastOk, "down_since", a.downSince,
                            "checked", a.checked, "signals", a.sig));
                }
                for (String n : needsMac) need.put(n);
                o.put("usage_stats", jo("granted", usageGranted, "ready", usageReady, "events", usageEvents, "cursor", fgsCursor,
                        "cost_ms", usageCostMs, "error", usageErr));
            }
            o.put("apps", ap).put("needs_mac", need);
            o.put("tailscale_reconnect", jo("attempts", tsAttempts, "last_try", tsLastTry, "enabled", tsReconnect));
            o.put("gps_restart", jo("attempts", gpsAttempts, "last_try", gpsLastTry, "enabled", gpsRestart, "max", gpsMaxTries));
            o.put("heartbeat", jo("host", hbHost, "port", hbPort, "interval_s", hbSec, "last_try", hbLastTry, "last_ok", hbLastOk, "sent", hbSent,
                    "skipped", hbSkip, "failed", hbFail, "via", hbVia, "why", hbWhy, "local_addr", hbLocal));
            o.put("job", jo("scheduled", jobScheduled, "kicks", jobKicks, "last_kick", jobLastKick));
            o.put("rec_red", recRed).put("rec_state", recState).put("rec_down_ms", recDownMs).put("rec_heals", recHeals);
            if (!subErr.isEmpty()) o.put("sub_errors", new JSONObject(subErr));
            o.put("watch", new JSONArray(watch));
        } catch (Throwable ignored) { }
        return o;
    }

    // =====================================================================
    // 小工具
    // =====================================================================

    private static JSONObject jo(Object... kv) {
        JSONObject o = new JSONObject();
        try { for (int i = 0; i + 1 < kv.length; i += 2) o.put((String) kv[i], kv[i + 1]); } catch (Exception ignored) { }
        return o;
    }

    static JSONObject readJson(File f) {
        try {
            if (!f.exists()) return null;
            byte[] b = new byte[(int) f.length()];
            try (java.io.FileInputStream in = new java.io.FileInputStream(f)) {
                int got = 0, r;
                while (got < b.length && (r = in.read(b, got, b.length - got)) > 0) got += r;
            }
            return new JSONObject(new String(b, "UTF-8"));
        } catch (Throwable e) { return null; }
    }

    static String hmd(long t) {
        return t <= 0 ? "?" : new SimpleDateFormat("MM-dd HH:mm", Locale.US).format(new Date(t));
    }
}
