package app.dailypilot.companion;

import android.app.Notification;
import android.content.ComponentName;
import android.content.pm.PackageManager;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.service.notification.NotificationListenerService;
import android.service.notification.StatusBarNotification;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.Iterator;
import java.util.Map;
import java.util.Set;

/**
 * 通知监听（独立进程 :notif，见 MODULES.md B）。
 * 每条通知的发出/移除记一行到 files/notif/YYYYMMDD.jsonl，同时往时间轴写不含正文的精简版。
 * 另有 ev=active 的「在栏快照」：监听器连上时、之后约每小时（距上次超 55 分钟，在已有的 5 分钟健康心跳或任何通知事件里顺带检查，
 * 不新开唤醒）把通知栏里现存的通知全量写一遍。常驻通知（含配在 always_pkgs 里的关键包，如车机 App 的「已连接」）和关键包每次快照都写；普通通知同 key 同内容 6 小时内只写一次。
 * 组摘要（GROUP_SUMMARY）照记，行里带 group_summary:true（只进 jsonl，不进时间轴）。
 * 隐私：微信、企业微信（含分身）来新消息时只多记两样——谁发来的（title 的第一行）和消息的第一行（text，最多 80 字），行里带 preview:true；
 * 其余内容（展开的长文本、子标题）不读，移除和快照照旧只记 ts/ev/pkg/key/cat/count。mod_notif_cfg.chat_preview 关掉，或把包名写进 private_pkgs，就连这两样也不记。
 * 这样只有手机、电脑上没有读微信聊天记录的人，整理一天时也知道谁找过自己。
 * 耗电：不持锁、不开线程；行和时间轴事件先攒着，满 20 行或 2 秒后一次写盘；getActiveNotifications 只在连上时、约每 55 分钟快照和每 30 分钟校准时调用。
 * 日志里只写计数和异常类名，绝不写通知内容。
 */
public class Notif extends NotificationListenerService {
    private static final String REC_PKG = "com.android.soundrecorder";
    private static final long CFG_TTL_MS = 30_000;
    private static final long FLUSH_MS = 2_000;
    private static final int FLUSH_LINES = 20;
    private static final long HEALTH_MS = 300_000;
    private static final long RESYNC_MS = 1_800_000;
    private static final long SNAP_MS = 3_300_000;           // 在栏快照间隔：距上次超 55 分钟
    private static final long SNAP_DEDUP_MS = 21_600_000;    // 快照里普通通知同 key 同内容的重复写入间隔：6 小时
    private static final long SUMMARY_DEDUP_MS = 600_000;    // 组摘要同 key 同内容的重复记录间隔：10 分钟
    /** 每次快照都要写、重新发出（when 变了）也要记的关键包（config 的 mod_notif_cfg.always_pkgs，缺省为空）：比如车机 App 的「已连接」常驻通知可当作「在车上」的证据。 */
    private volatile Set<String> alwaysPkgs = new HashSet<>();
    private static final int TEXT_MAX = 1000;
    private static final int WHO_MAX = 60;       // 聊天通知里「谁发来的」最多记几个字
    private static final int PREVIEW_MAX = 80;   // 聊天通知只留消息的第一行，最多这么多字

    private final Handler h = new Handler(Looper.getMainLooper());

    // ---- 配置缓存（本进程自己读 files/config.json）----
    private boolean cfgLoaded;
    private long cfgAt;
    private boolean on = true;
    private long dedupMs = 3_000;       // 同 pkg+title+text 去重窗口
    private long ongoingMs = 60_000;    // 常驻通知内容变化最多每这么久记一条
    private long recSampleMs = 30_000;  // 录音机同一状态下计时变化的采样间隔
    private int bigMax = 300;
    private Set<String> privPkgs = new HashSet<>();
    private Set<String> skipPkgs = new HashSet<>();
    private boolean chatPreview = false;             // 微信、企业微信的新消息记「谁」和第一行（mod_notif_cfg.chat_preview，缺省开；关了只记条数）。读到配置之前按关算：读不了配置时宁可少记
    private Set<String> userPriv = new HashSet<>();  // 用户自己写进 private_pkgs 的包：一律只记条数

    {
        privPkgs.add("com.tencent.mm");
        privPkgs.add("com.tencent.wework");
    }

    // ---- 状态 ----
    private static final class Og {
        long at; int fh; int sh; long when;
        Og(long at, int fh, int sh, long when) { this.at = at; this.fh = fh; this.sh = sh; this.when = when; }
    }
    private final HashMap<String, Og> ongoing = new HashMap<>();      // 常驻通知 key → 上次记录的状态
    private final HashMap<String, Og> lastRec = new HashMap<>();      // 非常驻通知 key → 上次写进 jsonl 的状态（快照去重、组摘要去重）
    private final HashMap<String, Long> recent = new HashMap<>();     // 去重签名 → 上次记录时刻（elapsedRealtime）
    private final HashMap<String, String> counted = new HashMap<>();  // 当前非常驻、非组摘要通知 key → pkg（用来数条数）
    private final HashMap<String, String> labels = new HashMap<>();   // pkg → 应用名

    // ---- 攒批 ----
    private final ArrayList<String> pendDay = new ArrayList<>();
    private final ArrayList<String> pendLine = new ArrayList<>();
    private final ArrayList<Object[]> pendTl = new ArrayList<>();
    private boolean flushArmed;

    // ---- 健康 ----
    private final long since = System.currentTimeMillis();
    private boolean connected;
    private long posted, removed, logged, skipped, errors, lastEventTs;
    private String lastErr = "";
    private long lastHealthAt = -1_000_000, lastSyncAt, lastRebindAt = -1_000_000;
    private long lastSnapAt, lastSnapTs, snapRows;
    private boolean snapped;

    private final Runnable flushRun = new Runnable() { @Override public void run() { flush(); } };
    private final Runnable healthRun = new Runnable() {
        @Override public void run() {
            try {
                if (connected) maybeScan();
                writeHealth();
            } catch (Throwable t) { fail(t); }
            if (connected) h.postDelayed(this, HEALTH_MS);
        }
    };

    // =====================================================================
    // 回调
    // =====================================================================

    @Override
    public void onListenerConnected() {
        try {
            connected = true;
            scan(SystemClock.elapsedRealtime(), true);
            Store.log(this, "notif connected, active=" + counted.size());
            if (enabled()) {
                JSONObject d = new JSONObject().put("state", "connected").put("active", counted.size());
                Timeline.add(this, "notif", "listener", d);
            }
            writeHealth();
            h.removeCallbacks(healthRun);
            h.postDelayed(healthRun, HEALTH_MS);
        } catch (Throwable t) { fail(t); }
    }

    @Override
    public void onListenerDisconnected() {
        try {
            connected = false;
            flush();
            Store.log(this, "notif disconnected");
            if (enabled()) Timeline.add(this, "notif", "listener", new JSONObject().put("state", "disconnected"));
            writeHealth();
            h.removeCallbacks(healthRun);
            long m = SystemClock.elapsedRealtime();
            if (m - lastRebindAt > 5_000) {   // 防止被用户关掉授权后空转
                lastRebindAt = m;
                NotificationListenerService.requestRebind(new ComponentName(this, Notif.class));
            }
        } catch (Throwable t) { fail(t); }
    }

    @Override
    public void onNotificationPosted(StatusBarNotification sbn, RankingMap rankingMap) {
        try { maybeScan(); } catch (Throwable t) { fail(t); }
        try { handlePost(sbn); } catch (Throwable t) { fail(t); }
    }

    @Override
    public void onNotificationRemoved(StatusBarNotification sbn, RankingMap rankingMap, int reason) {
        try { maybeScan(); } catch (Throwable t) { fail(t); }
        try { handleRemove(sbn, reason); } catch (Throwable t) { fail(t); }
    }

    @Override
    public void onDestroy() {
        try {
            connected = false;
            flush();
            writeHealth();
            h.removeCallbacks(healthRun);
        } catch (Throwable ignored) { }
        super.onDestroy();
    }

    // =====================================================================
    // 发出
    // =====================================================================

    private void handlePost(StatusBarNotification sbn) throws JSONException {
        posted++;
        if (sbn == null) { skipped++; return; }
        String pkg = sbn.getPackageName();
        Notification n = sbn.getNotification();
        if (pkg == null || n == null || pkg.equals(getPackageName())) { skipped++; return; }

        boolean summary = (n.flags & Notification.FLAG_GROUP_SUMMARY) != 0;
        boolean og = isOngoing(sbn, n);
        String key = sbn.getKey();
        track(key, pkg, og || summary);   // 计数在过滤之前，保证 count 准确
        if (!enabled() || skipPkgs.contains(pkg)) { skipped++; return; }

        long mono = SystemClock.elapsedRealtime();
        long now = System.currentTimeMillis();
        boolean priv = privPkgs.contains(pkg);
        if (summary && priv) { skipped++; return; }   // 隐私包的组摘要没有可记的内容，子通知已经有计数行
        boolean rec = REC_PKG.equals(pkg);
        boolean always = alwaysPkgs.contains(pkg);

        Og prev = og ? ongoing.get(key) : null;
        if (prev != null) {
            // 已见过的常驻通知更新：先不读内容就能挡掉的先挡（隐私包没有文本；系统常驻只记首次，之后靠快照）
            if (priv || (isSystemLike(pkg) && !rec)) { skipped++; return; }
        }

        String title = null, text = null, sub = null;
        int fh = 0, sh = 0;
        // 聊天应用的新消息：只多读「谁发来的」和第一行；组摘要、常驻通知（语音通话中之类）不读
        String who = null, line = null;
        if (priv && !summary && !og && chatPreview && isChat(pkg) && !userPriv.contains(pkg)) {
            who = cap(firstLine(csRaw(n.extras, Notification.EXTRA_TITLE)), WHO_MAX);
            line = cap(firstLine(csRaw(n.extras, Notification.EXTRA_TEXT)), PREVIEW_MAX);
        }
        if (!priv) {
            Bundle ex = n.extras;
            title = cs(ex, Notification.EXTRA_TITLE, TEXT_MAX);
            text = cs(ex, Notification.EXTRA_TEXT, TEXT_MAX);
            sub = cs(ex, Notification.EXTRA_SUB_TEXT, TEXT_MAX);
            String full = nz(title) + "\u0001" + nz(text) + "\u0001" + nz(sub);
            fh = full.hashCode();
            sh = strip(full).hashCode();
            // 组摘要里什么文字都没有（系统自动分组的空摘要）：没有可记的内容
            if (summary && nz(title).isEmpty() && nz(text).isEmpty() && nz(sub).isEmpty()) { skipped++; return; }
        }

        boolean sample = false;   // 录音机同状态下的计时采样：只写 notif 行，不写时间轴
        if (prev != null) {
            if (rec) {
                if (sh != prev.sh) { /* 状态变了（开始/暂停/恢复），立即记 */ }
                else if (fh != prev.fh && mono - prev.at >= recSampleMs) sample = true;
                else { skipped++; return; }
            } else if (fh == prev.fh) {
                // 文本没变：普通常驻通知不记（快照每小时补一行）；always_pkgs 里的关键包重新发出（when 变了）照记，当作「还在」的证据
                if (!(always && n.when != prev.when && mono - prev.at >= ongoingMs)) { skipped++; return; }
            } else if (mono - prev.at < (sh == prev.sh ? ongoingMs : dedupMs)) {
                // 只有数字在走（计时/坐标/进度）：每 ongoingMs 最多一条；文字状态变了：立即记，只防 dedupMs（3 秒）内抖动刷屏
                skipped++; return;
            }
        } else if (!og) {
            if (summary) {
                // 组摘要每来一条子通知就重发一次，内容一样的 10 分钟内只记一次
                Og w = lastRec.get(key);
                if (w != null && w.fh == fh && mono - w.at < SUMMARY_DEDUP_MS) { skipped++; return; }
            } else {
                // 普通通知：3 秒内重复只记一次。隐私包没有文本，用 key+通知时间代替。
                // 记了开头一行的聊天通知把文字也算进去：同一条通知 3 秒内换了内容（连着来了两句）是两条，不能当重复丢掉
                String dk = priv ? key + "#" + n.when + (line == null ? "" : "#" + (nz(who) + "\u0001" + line).hashCode())
                        : pkg + "#" + (nz(title) + "\u0001" + nz(text)).hashCode();
                Long last = recent.get(dk);
                if (last != null && mono - last < dedupMs) { skipped++; return; }
                recent.put(dk, mono);
                if (recent.size() > 128) pruneRecent(mono);
            }
        }

        JSONObject row = new JSONObject();
        JSONObject tl = new JSONObject();
        row.put("ts", now).put("ev", "post").put("pkg", pkg);
        tl.put("pkg", pkg).put("app", app(pkg));
        int user = (android.os.Build.VERSION.SDK_INT >= 29 ? sbn.getUid() : 0) / 100000;
        if (user != 0) { row.put("user", user); tl.put("user", user); }
        row.put("key", key);
        ps(row, "cat", n.category);
        ps(tl, "cat", n.category);
        if (priv) {
            row.put("private", true);
            if ((who != null && !who.isEmpty()) || (line != null && !line.isEmpty())) {
                row.put("preview", true);
                ps(row, "title", who);
                ps(row, "text", line);
            }
        } else {
            row.put("app", app(pkg)).put("id", sbn.getId());
            ps(row, "tag", sbn.getTag());
            row.put("ongoing", og);
            ps(row, "title", title);
            ps(row, "text", text);
            ps(row, "sub", sub);
            String big = cap(csRaw(n.extras, Notification.EXTRA_BIG_TEXT), bigMax);
            if (big != null && !big.equals(text)) ps(row, "big", big);
            ps(row, "group", n.getGroup());
        }
        if (summary) row.put("group_summary", true);
        if (og) {
            tl.put("ongoing", true);
        } else {
            int c = countOf(pkg);
            row.put("count", c);
            tl.put("count", c);
        }
        if (rec && !sample) tl.put("st", cap(strip(nz(title) + " " + nz(text) + " " + nz(sub)).trim(), 60));

        if (og) {
            if (ongoing.size() > 300) ongoing.clear();
            ongoing.put(key, new Og(mono, fh, sh, n.when));
        } else if (!priv) {
            putRec(key, new Og(mono, fh, sh, n.when));
        }
        emit(now, row, "post", (sample || summary) ? null : tl);   // 组摘要和录音采样只进 jsonl，不进时间轴
    }

    // =====================================================================
    // 移除
    // =====================================================================

    private void handleRemove(StatusBarNotification sbn, int reason) throws JSONException {
        removed++;
        if (sbn == null) { skipped++; return; }
        String pkg = sbn.getPackageName();
        Notification n = sbn.getNotification();
        if (pkg == null || pkg.equals(getPackageName())) { skipped++; return; }

        String key = sbn.getKey();
        counted.remove(key);
        ongoing.remove(key);
        lastRec.remove(key);
        boolean summary = n != null && (n.flags & Notification.FLAG_GROUP_SUMMARY) != 0;
        if (!enabled() || skipPkgs.contains(pkg)) { skipped++; return; }

        boolean og = n != null && isOngoing(sbn, n);
        boolean rec = REC_PKG.equals(pkg);
        if (og && isSystemLike(pkg) && !rec) { skipped++; return; }   // 系统常驻通知只记 post 一次

        long now = System.currentTimeMillis();
        boolean priv = privPkgs.contains(pkg);
        if (summary && priv) { skipped++; return; }
        JSONObject row = new JSONObject();
        JSONObject tl = new JSONObject();
        row.put("ts", now).put("ev", "remove").put("pkg", pkg);
        tl.put("pkg", pkg).put("app", app(pkg));
        int user = (android.os.Build.VERSION.SDK_INT >= 29 ? sbn.getUid() : 0) / 100000;
        if (user != 0) { row.put("user", user); tl.put("user", user); }
        row.put("key", key);
        if (n != null) { ps(row, "cat", n.category); ps(tl, "cat", n.category); }
        if (priv) {
            row.put("private", true);
        } else {
            row.put("app", app(pkg)).put("id", sbn.getId());
            ps(row, "tag", sbn.getTag());
            row.put("ongoing", og);
            if (n != null) {
                Bundle ex = n.extras;
                String text = cs(ex, Notification.EXTRA_TEXT, TEXT_MAX);
                ps(row, "title", cs(ex, Notification.EXTRA_TITLE, TEXT_MAX));
                ps(row, "text", text);
                ps(row, "sub", cs(ex, Notification.EXTRA_SUB_TEXT, TEXT_MAX));
                String big = cap(csRaw(ex, Notification.EXTRA_BIG_TEXT), bigMax);
                if (big != null && !big.equals(text)) ps(row, "big", big);
                ps(row, "group", n.getGroup());
            }
        }
        if (summary) row.put("group_summary", true);
        row.put("reason", reason).put("reason_name", reasonName(reason));
        tl.put("reason", reason).put("reason_name", reasonName(reason));
        if (og) {
            tl.put("ongoing", true);
        } else {
            int c = countOf(pkg);
            row.put("count", c);
            tl.put("count", c);
        }
        emit(now, row, "remove", summary ? null : tl);
    }

    // =====================================================================
    // 写盘（攒批）
    // =====================================================================

    private void emit(long ts, JSONObject row, String tlKind, JSONObject tlData) {
        pendDay.add(Store.day(ts));
        pendLine.add(row.toString());
        if (tlData != null) pendTl.add(new Object[]{ts, tlKind, tlData});
        logged++;
        lastEventTs = ts;
        if (pendLine.size() >= FLUSH_LINES) {
            flush();
        } else if (!flushArmed) {
            flushArmed = true;
            h.postDelayed(flushRun, FLUSH_MS);
        }
    }

    /** 每次 flush 重新打开文件追加（别的进程清理删文件后不会写进已删除的句柄），同一天的行一次 write。 */
    private void flush() {
        flushArmed = false;
        h.removeCallbacks(flushRun);
        if (!pendLine.isEmpty()) {
            try {
                File dir = Store.dir(this, "notif");
                int i = 0, n = pendLine.size();
                while (i < n) {
                    String day = pendDay.get(i);
                    StringBuilder sb = new StringBuilder();
                    int j = i;
                    while (j < n && pendDay.get(j).equals(day)) { sb.append(pendLine.get(j)).append('\n'); j++; }
                    try (FileOutputStream w = new FileOutputStream(new File(dir, day + ".jsonl"), true)) {
                        w.write(sb.toString().getBytes("UTF-8"));
                    }
                    i = j;
                }
            } catch (Throwable t) { fail(t); }
            pendDay.clear();
            pendLine.clear();
        }
        if (!pendTl.isEmpty()) {
            for (Object[] e : pendTl) Timeline.addAt(this, (Long) e[0], "notif", (String) e[1], (JSONObject) e[2]);
            pendTl.clear();
        }
        long m = SystemClock.elapsedRealtime();
        if (m - lastHealthAt >= 60_000) writeHealth();
    }

    private void writeHealth() {
        try {
            lastHealthAt = SystemClock.elapsedRealtime();
            JSONObject o = new JSONObject();
            o.put("ts", System.currentTimeMillis()).put("connected", connected).put("enabled", on)
                    .put("posted", posted).put("removed", removed).put("logged", logged).put("skipped", skipped)
                    .put("last_event_ts", lastEventTs).put("errors", errors).put("since", since).put("cpu_ms", android.os.Process.getElapsedCpuTime())
                    .put("last_snap_ts", lastSnapTs).put("snap_rows", snapRows);
            if (!lastErr.isEmpty()) o.put("last_error", lastErr);
            File dir = Store.dir(this, "health");
            File tmp = new File(dir, "notif.json.tmp");
            try (FileOutputStream w = new FileOutputStream(tmp)) { w.write(o.toString().getBytes("UTF-8")); }
            tmp.renameTo(new File(dir, "notif.json"));
        } catch (Throwable ignored) { }
    }

    // =====================================================================
    // 配置
    // =====================================================================

    private boolean enabled() {
        long m = SystemClock.elapsedRealtime();
        if (!cfgLoaded || m - cfgAt >= CFG_TTL_MS) loadCfg(m);
        return on;
    }

    /** 读 files/config.json：mod_notif（缺省 true）和可选的 mod_notif_cfg。读失败（比如别处正在写）沿用上次的值。 */
    private void loadCfg(long m) {
        cfgAt = m;
        cfgLoaded = true;
        try {
            File f = new File(Store.root(this), "config.json");
            if (!f.exists()) { chatPreview = !Migrate.countOnlyForNow(this); userPriv = new HashSet<>(); return; }   // 还没有配置文件：全是缺省值
            byte[] b = new byte[(int) f.length()];
            int got = 0;
            try (FileInputStream in = new FileInputStream(f)) {
                int r;
                while (got < b.length && (r = in.read(b, got, b.length - got)) > 0) got += r;
            }
            JSONObject o = new JSONObject(new String(b, 0, got, "UTF-8"));
            JSONObject c = o.optJSONObject("mod_notif_cfg");
            if (c == null) c = new JSONObject();
            Set<String> priv = new HashSet<>();
            priv.add("com.tencent.mm");
            priv.add("com.tencent.wework");
            addAll(priv, c.optJSONArray("private_pkgs"));
            Set<String> mine = new HashSet<>();
            addAll(mine, c.optJSONArray("private_pkgs"));
            Set<String> skip = new HashSet<>();
            addAll(skip, c.optJSONArray("skip_pkgs"));
            Set<String> always = new HashSet<>();
            addAll(always, c.optJSONArray("always_pkgs"));
            alwaysPkgs = always;
            on = o.optBoolean("mod_notif", true);
            dedupMs = c.optLong("dedup_ms", 3_000);
            ongoingMs = c.optLong("ongoing_ms", 60_000);
            recSampleMs = c.optLong("rec_sample_ms", 30_000);
            bigMax = c.optInt("big_max", 300);
            privPkgs = priv;
            skipPkgs = skip;
            // 没写明时缺省开；例外是老用户刚升级、主进程还没来得及把「只记条数」写进配置的那一小段（见 Migrate）
            chatPreview = flag(c.opt("chat_preview"), true) && !(!c.has("chat_preview") && Migrate.countOnlyForNow(this));
            userPriv = mine;
        } catch (Throwable ignored) { }
    }

    /** 开关值：true/false 之外，0/1 和 "false"/"off"/"0" 这类写法也认；认不出来才用缺省。 */
    private static boolean flag(Object v, boolean def) {
        if (v instanceof Boolean) return (Boolean) v;
        if (v instanceof Number) return ((Number) v).doubleValue() != 0;
        if (v instanceof String) {
            String s = ((String) v).trim().toLowerCase();
            if (s.equals("false") || s.equals("off") || s.equals("0") || s.equals("no")) return false;
            if (s.equals("true") || s.equals("on") || s.equals("1") || s.equals("yes")) return true;
        }
        return def;
    }

    private static void addAll(Set<String> s, JSONArray a) {
        if (a == null) return;
        for (int i = 0; i < a.length(); i++) {
            String v = a.optString(i, "");
            if (!v.isEmpty()) s.add(v);
        }
    }

    // =====================================================================
    // 工具
    // =====================================================================

    /** 维护「当前非常驻通知」集合，用来数每个包的条数，不用每次都去问系统。 */
    private void track(String key, String pkg, boolean excluded) {
        if (key == null) return;
        if (excluded) counted.remove(key);
        else counted.put(key, pkg);
    }

    private int countOf(String pkg) {
        int c = 0;
        for (String p : counted.values()) if (pkg.equals(p)) c++;
        return c;
    }

    /** 到点了就扫一次通知栏：距上次快照超 55 分钟写快照，否则距上次校准超 30 分钟做校准。挂在 5 分钟健康心跳和每个通知事件上，不另开唤醒。 */
    private void maybeScan() {
        if (!connected) return;
        long m = SystemClock.elapsedRealtime();
        if (!snapped || m - lastSnapAt >= SNAP_MS) scan(m, true);
        else if (m - lastSyncAt >= RESYNC_MS) scan(m, false);
    }

    /**
     * 用系统当前通知列表重建 counted，并核对常驻通知。
     * snap=true（连上时、约每小时）：把在栏的通知全量写成 ev=active 行（规则见 snapOne）。
     * snap=false（每 30 分钟校准）：只补写「从没记过」或「文字状态变了」的常驻通知和从没记过的普通通知——
     * 不再像以前那样悄悄登记进 ongoing 却不写行，那正是关键包的「已连接」整天没记录的原因。
     */
    private void scan(long mono, boolean snap) {
        lastSyncAt = mono;
        if (snap) { lastSnapAt = mono; snapped = true; }
        try {
            StatusBarNotification[] a = getActiveNotifications();
            if (a == null) return;
            counted.clear();
            ArrayList<StatusBarNotification> list = new ArrayList<>(a.length);
            for (StatusBarNotification s : a) {
                try {
                    Notification x = s.getNotification();
                    String pkg = s.getPackageName();
                    if (x == null || pkg == null || pkg.equals(getPackageName())) continue;
                    boolean summary = (x.flags & Notification.FLAG_GROUP_SUMMARY) != 0;
                    track(s.getKey(), pkg, isOngoing(s, x) || summary);
                    list.add(s);
                } catch (Throwable ignored) { }
            }
            if (!enabled()) return;
            long now = System.currentTimeMillis();
            Set<String> privDone = new HashSet<>();
            int rows = 0;
            for (StatusBarNotification s : list) {
                try { if (snapOne(s, mono, now, snap, privDone)) rows++; } catch (Throwable t) { fail(t); }
            }
            if (snap) { lastSnapTs = now; snapRows += rows; }
        } catch (Throwable t) { fail(t); }
    }

    /** 处理在栏的一条通知，写了行返回 true。 */
    private boolean snapOne(StatusBarNotification s, long mono, long now, boolean snap, Set<String> privDone) throws JSONException {
        Notification x = s.getNotification();
        String pkg = s.getPackageName();
        String key = s.getKey();
        if (skipPkgs.contains(pkg)) return false;
        boolean summary = (x.flags & Notification.FLAG_GROUP_SUMMARY) != 0;
        boolean og = isOngoing(s, x);

        if (privPkgs.contains(pkg)) {
            // 隐私包不读内容：每次快照只写一行 pkg+条数
            if (!snap || summary || !privDone.add(pkg)) return false;
            JSONObject row = new JSONObject();
            row.put("ts", now).put("ev", "active").put("pkg", pkg).put("private", true).put("count", countOf(pkg));
            emit(now, row, "active", null);
            return true;
        }

        Bundle ex = x.extras;
        String title = cs(ex, Notification.EXTRA_TITLE, TEXT_MAX);
        String text = cs(ex, Notification.EXTRA_TEXT, TEXT_MAX);
        String sub = cs(ex, Notification.EXTRA_SUB_TEXT, TEXT_MAX);
        if (summary && nz(title).isEmpty() && nz(text).isEmpty() && nz(sub).isEmpty()) return false;
        String full = nz(title) + "\u0001" + nz(text) + "\u0001" + nz(sub);
        int fh = full.hashCode(), sh = strip(full).hashCode();
        boolean always = alwaysPkgs.contains(pkg);

        boolean write;
        if (og) {
            Og prev = ongoing.get(key);
            write = snap || always || prev == null || prev.sh != sh;   // 常驻通知：每次快照都写
            if (write) {
                if (ongoing.size() > 300) ongoing.clear();
                ongoing.put(key, new Og(mono, fh, sh, x.when));
            }
        } else {
            Og w = lastRec.get(key);
            write = (snap && always) || w == null || w.fh != fh || mono - w.at >= SNAP_DEDUP_MS;   // 普通通知：同 key 同内容 6 小时内不重写
            if (write) putRec(key, new Og(mono, fh, sh, x.when));
        }
        if (!write) return false;

        JSONObject row = new JSONObject();
        row.put("ts", now).put("ev", "active").put("pkg", pkg).put("app", app(pkg)).put("ongoing", og);
        ps(row, "title", title);
        ps(row, "text", text);
        ps(row, "channel", x.getChannelId());
        row.put("flags", flagNames(x.flags));
        row.put("key", key).put("id", s.getId());
        ps(row, "tag", s.getTag());
        int user = (android.os.Build.VERSION.SDK_INT >= 29 ? s.getUid() : 0) / 100000;
        if (user != 0) row.put("user", user);
        ps(row, "cat", x.category);
        ps(row, "sub", sub);
        ps(row, "group", x.getGroup());
        if (summary) row.put("group_summary", true);
        if (x.when > 0) row.put("when", x.when);
        emit(now, row, "active", null);   // 快照只进 jsonl，不进时间轴
        return true;
    }

    private void putRec(String key, Og o) {
        if (key == null) return;
        if (lastRec.size() > 400) lastRec.clear();
        lastRec.put(key, o);
    }

    /** Notification.flags 转成名字数组（名字和老路 dumpsys 的写法一致）。 */
    private static JSONArray flagNames(int f) {
        JSONArray a = new JSONArray();
        if ((f & 0x1) != 0) a.put("SHOW_LIGHTS");
        if ((f & 0x2) != 0) a.put("ONGOING_EVENT");
        if ((f & 0x4) != 0) a.put("INSISTENT");
        if ((f & 0x8) != 0) a.put("ONLY_ALERT_ONCE");
        if ((f & 0x10) != 0) a.put("AUTO_CANCEL");
        if ((f & 0x20) != 0) a.put("NO_CLEAR");
        if ((f & 0x40) != 0) a.put("FOREGROUND_SERVICE");
        if ((f & 0x80) != 0) a.put("HIGH_PRIORITY");
        if ((f & 0x100) != 0) a.put("LOCAL_ONLY");
        if ((f & 0x200) != 0) a.put("GROUP_SUMMARY");
        if ((f & 0x400) != 0) a.put("AUTOGROUP_SUMMARY");
        if ((f & 0x800) != 0) a.put("CAN_COLORIZE");
        if ((f & 0x1000) != 0) a.put("BUBBLE");
        if ((f & 0x2000) != 0) a.put("NO_DISMISS");
        return a;
    }

    private static boolean isOngoing(StatusBarNotification s, Notification n) {
        return s.isOngoing() || (n.flags & (Notification.FLAG_ONGOING_EVENT | Notification.FLAG_FOREGROUND_SERVICE)) != 0;
    }

    private static boolean isSystemLike(String pkg) {
        return pkg.equals("android") || pkg.equals("com.android.systemui") || pkg.startsWith("com.miui.");
    }

    private String app(String pkg) {
        String s = labels.get(pkg);
        if (s != null) return s;
        s = pkg;
        try {
            PackageManager pm = getPackageManager();
            CharSequence l = pm.getApplicationLabel(pm.getApplicationInfo(pkg, 0));
            if (l != null && l.length() > 0) s = l.toString();
        } catch (Throwable ignored) { }
        if (labels.size() > 200) labels.clear();
        labels.put(pkg, s);
        return s;
    }

    private void pruneRecent(long mono) {
        Iterator<Map.Entry<String, Long>> it = recent.entrySet().iterator();
        while (it.hasNext()) {
            if (mono - it.next().getValue() >= dedupMs) it.remove();
        }
    }

    /** 只记异常类名，不记 message（message 可能夹带内容）。 */
    private void fail(Throwable t) {
        errors++;
        lastErr = t.getClass().getSimpleName();
        if (errors <= 20) Store.log(this, "notif err " + lastErr);
    }

    private static CharSequence csRaw(Bundle ex, String k) {
        if (ex == null) return null;
        try { return ex.getCharSequence(k); } catch (Throwable t) { return null; }
    }

    private static String cs(Bundle ex, String k, int max) { return cap(csRaw(ex, k), max); }

    /** 聊天应用：通知的标题是人名或群名、正文是消息。只对它们做「记谁和第一行」。 */
    private static boolean isChat(String pkg) { return "com.tencent.mm".equals(pkg) || "com.tencent.wework".equals(pkg); }

    /** 第一行（去掉首尾空白）；没有内容返回 null。 */
    private static CharSequence firstLine(CharSequence v) {
        if (v == null) return null;
        String s = v.toString().trim();
        int nl = s.indexOf('\n');
        if (nl >= 0) s = s.substring(0, nl).trim();
        return s.isEmpty() ? null : s;
    }

    private static String cap(CharSequence v, int max) {
        if (v == null) return null;
        String s = v.toString();
        if (s.length() > max) {
            int e = max;
            if (e > 0 && Character.isHighSurrogate(s.charAt(e - 1))) e--;
            s = s.substring(0, e);
        }
        return s;
    }

    private static void ps(JSONObject o, String k, String v) throws JSONException {
        if (v != null && !v.isEmpty()) o.put(k, v);
    }

    private static String nz(String s) { return s == null ? "" : s; }

    /** 去掉数字，用来区分「状态变化」和「只有计时/进度在走」。 */
    private static String strip(String s) {
        StringBuilder b = new StringBuilder(s.length());
        for (int i = 0; i < s.length(); i++) {
            char c = s.charAt(i);
            if (!Character.isDigit(c)) b.append(c);
        }
        return b.toString();
    }

    private static String reasonName(int r) {
        switch (r) {
            case 1: return "点击";
            case 2: return "划掉";
            case 3: return "全部清除";
            case 4: return "错误";
            case 5: return "应用变更";
            case 6: return "用户停止应用";
            case 7: return "应用被禁止通知";
            case 8: return "应用取消";
            case 9: return "应用取消全部";
            case 10: return "监听器取消";
            case 11: return "监听器取消全部";
            case 12: return "组摘要取消";
            case 13: return "分组优化";
            case 14: return "应用被挂起";
            case 15: return "工作资料关闭";
            case 16: return "取消自动分组";
            case 17: return "渠道被禁用";
            case 18: return "已延后";
            case 19: return "超时";
            case 20: return "渠道被删除";
            case 21: return "清除应用数据";
            default: return "未知";
        }
    }
}
