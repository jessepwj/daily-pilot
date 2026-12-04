package app.dailypilot.companion;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.os.Build;
import android.os.PowerManager;
import android.os.StatFs;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.InputStreamReader;
import java.nio.file.Files;
import java.nio.file.LinkOption;
import java.security.MessageDigest;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Calendar;
import java.util.Collections;
import java.util.Comparator;
import java.util.Date;
import java.util.HashMap;
import java.util.HashSet;
import java.util.Iterator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.TreeSet;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * 清理（mod_cleanup）：手机上的记录文件被电脑确认完整收到后删掉，不留重叠；没确认的放满 N 天也删（兜底）；剩余空间太低是第二道。
 * 删除不可逆，所以：dry_run 默认 true（只记录会删什么）；只动 files/ 下 dirs 里列的目录，路径规范化加规范路径（canonical）双重检查，
 * 符号链接一律跳过；确认文件 confirmed/*.txt 每行「相对路径 TAB 大小 TAB sha256」，大小和 sha256 都对上才删；
 * 重活（枚举、算 sha256、删除）全在后台线程里，tick 只判断时间，最多每 30 分钟扫一次，每次最多校验 8MB。
 * 业务逻辑都在嵌套类 Engine（不依赖 Android），可以在电脑的 JVM 上单独测。
 *
 * 全天录音（rec/YYYYMMDD/rec_YYYYMMDD_HHMMSS.m4a）和照片、jsonl 走同一套协议（电脑确认 sha256 就删、放满 N 天兜底、空间不足第二道）。
 * rec/ 目录里只有 m4a 归清理管：.aac（录制中/转换前的流）、.part、segments.jsonl、stats.json、state.json、ctl.json 一律不碰，
 * 正在录的当前段（Rec.status 的 file）和还留着同名 .aac 的 m4a（转换中）也不碰。默认 dirs 带 rec（config 里写死了 dirs 就以写的为准，
 * 要清录音得自己加 "rec"）。录音文件大，校验预算单独给 REC_HASH_BUDGET。
 */
final class Cleanup implements Mod {
    static final String CHANNEL = "glasscam_alert";
    private static final int NID_REMIND = 2001, NID_WOULD = 2002, NID_DELETED = 2003;

    private final AtomicBoolean busy = new AtomicBoolean(false);
    private volatile boolean stopped = true;
    private volatile long lastScan = 0, lastCostMs = 0, scanEveryMs = 30 * 60_000L;
    private volatile boolean dryRun = true;
    private volatile JSONObject scanInfo = new JSONObject();
    private volatile String scanError = "";
    private volatile String notifStatus = "未发过";

    @Override public String name() { return "cleanup"; }

    @Override public boolean defaultOn() { return true; }

    @Override public void start(Context ctx, Cfg cfg) {
        stopped = false;
        lastScan = Engine.readLastScan(Store.root(ctx));
        try { Store.dir(ctx, "confirmed"); } catch (Throwable ignored) { }   // 确认文件目录由本应用建（Mac 往里写 files.txt）
        try {
            NotificationManager nm = ctx.getSystemService(NotificationManager.class);
            ensureChannel(nm);
        } catch (Throwable ignored) { }
    }

    @Override public void stop() { stopped = true; }

    @Override public long wantNext(long now) { return 0; }   // 不额外叫醒：跟着服务本来的醒来节奏走，省电

    /** tick 只做时间判断（几个毫秒）；真正的扫描和删除交给后台线程。 */
    @Override public void tick(Context ctx, Cfg cfg, long now) {
        Engine.Params p = Engine.Params.from(cfg.modCfg("cleanup"));
        dryRun = p.dryRun;
        scanEveryMs = p.scanMs;
        if (stopped || busy.get()) return;
        File trigger = new File(Store.root(ctx), "cleanup.now");   // Mac 想立刻扫一次（测试用）：adb 往 files/ 放一个空文件 cleanup.now
        boolean force = trigger.exists();
        long last = lastScan;
        if (last > now + 60_000L) last = 0;   // 时钟倒退
        if (!force && last != 0 && now - last < p.scanMs) return;
        if (!busy.compareAndSet(false, true)) return;
        if (force) trigger.delete();
        lastScan = now;   // 先记下，失败了也要隔一个间隔再试，不连环重试
        final Context app = ctx.getApplicationContext() != null ? ctx.getApplicationContext() : ctx;
        final Engine.Params fp = p;
        Thread t = new Thread(new Runnable() {
            @Override public void run() { runScan(app, fp); }
        }, "gc-cleanup");
        t.setDaemon(true);
        t.setPriority(Thread.MIN_PRIORITY);
        t.start();
    }

    private void runScan(Context app, Engine.Params p) {
        long t0 = System.currentTimeMillis();
        PowerManager.WakeLock wl = null;
        try {
            try {
                PowerManager pm = (PowerManager) app.getSystemService(Context.POWER_SERVICE);
                wl = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "glasscam:cleanup");
                wl.setReferenceCounted(false);
                wl.acquire(60_000L);   // 最长 60 秒，正常几百毫秒
            } catch (Throwable ignored) { }
            AndroidEnv env = new AndroidEnv(app);
            Engine eng = new Engine(Store.root(app), p, env);
            Engine.Result r = eng.scan();
            scanInfo = r.toJson();
            scanError = "";
            if (r.interesting()) Store.log(app, "清理扫描: " + r.summary());
        } catch (Throwable t) {
            scanError = String.valueOf(t);
            Store.log(app, "清理扫描异常 " + t);
        } finally {
            lastCostMs = System.currentTimeMillis() - t0;
            try { if (wl != null && wl.isHeld()) wl.release(); } catch (Throwable ignored) { }
            busy.set(false);
        }
    }

    @Override public JSONObject health() {
        JSONObject o = new JSONObject();
        try {
            o.put("dry_run", dryRun).put("last_scan", lastScan).put("scan_every_min", scanEveryMs / 60_000L)
                    .put("busy", busy.get()).put("scan_cost_ms", lastCostMs).put("notify", notifStatus).put("scan_error", scanError);
            JSONObject si = scanInfo;
            for (Iterator<String> it = si.keys(); it.hasNext(); ) { String k = it.next(); o.put(k, si.get(k)); }
        } catch (Throwable ignored) { }
        return o;
    }

    private static void ensureChannel(NotificationManager nm) {
        NotificationChannel ch = new NotificationChannel(CHANNEL, "眼镜与记录提醒", NotificationManager.IMPORTANCE_HIGH);
        ch.setDescription("手机上的记录或照片还没传到电脑、快要被清理时提醒；清理之后也通知一次");
        nm.createNotificationChannel(ch);
    }

    /** 把 Engine 需要的东西接到 Android：时间轴、日志、通知、剩余空间。 */
    private final class AndroidEnv implements Engine.Env {
        private final Context ctx;
        AndroidEnv(Context c) { ctx = c; }

        @Override public long now() { return System.currentTimeMillis(); }

        @Override public long freeBytes() {
            try { return new StatFs(Store.root(ctx).getPath()).getAvailableBytes(); } catch (Throwable e) { return Long.MAX_VALUE; }
        }

        @Override public void log(String s) { Store.log(ctx, "清理 " + s); }

        @Override public void timeline(String kind, JSONObject data) { Timeline.add(ctx, "cleanup", kind, data); }

        @Override public boolean aborted() { return stopped; }

        @Override public String recActiveName() {
            try { return Rec.status(ctx).optString("file", ""); } catch (Throwable t) { return ""; }
        }

        @Override public boolean notice(int id, String title, String text) {
            try {
                NotificationManager nm = ctx.getSystemService(NotificationManager.class);
                ensureChannel(nm);
                if (Build.VERSION.SDK_INT >= 33 && ctx.checkSelfPermission("android.permission.POST_NOTIFICATIONS") != PackageManager.PERMISSION_GRANTED) {
                    notifStatus = "没有通知权限"; return false;
                }
                if (!nm.areNotificationsEnabled()) { notifStatus = "应用通知被关"; return false; }
                NotificationChannel ch = nm.getNotificationChannel(CHANNEL);
                if (ch != null && ch.getImportance() == NotificationManager.IMPORTANCE_NONE) { notifStatus = "提醒渠道被关"; return false; }
                PendingIntent open = PendingIntent.getActivity(ctx, 3, new Intent(ctx, MainActivity.class),
                        PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
                int nl = text.indexOf('\n');
                Notification n = new Notification.Builder(ctx, CHANNEL).setContentTitle(title)
                        .setContentText(nl < 0 ? text : text.substring(0, nl))
                        .setStyle(new Notification.BigTextStyle().bigText(text))
                        .setSmallIcon(Notifs.statIcon(ctx)).setAutoCancel(true).setContentIntent(open)
                        .setShowWhen(true).setWhen(System.currentTimeMillis()).build();
                nm.notify(id, n);
                notifStatus = "ok";
                return true;
            } catch (Throwable e) {
                notifStatus = "发送失败: " + e;
                return false;
            }
        }
    }

    // =====================================================================================
    // Engine：不依赖 Android 的清理逻辑（文件枚举、确认核对、提醒节奏、安全删除）。
    // =====================================================================================
    static final class Engine {
        interface Env {
            long now();
            long freeBytes();
            void log(String s);
            void timeline(String kind, JSONObject data);
            /** 发本地通知；返回是否真的发出（没权限等返回 false）。 */
            boolean notice(int id, String title, String text);
            boolean aborted();
            /** 正在录的当前段文件名（只有文件名，如 rec_20261015_103000.m4a）；没在录返回空串。default：老的 Env 实现（电脑上的单测）不用改。 */
            default String recActiveName() { return ""; }
        }

        static final long DAY = 86_400_000L;
        static final long ACTIVE_MS = 10 * 60_000L;        // 10 分钟内改过的文件当作还在写，不删
        static final long HASH_BUDGET = 8L << 20;          // 每次扫描最多校验 8MB（单个大文件除外，那就只校验它一个）
        static final long REC_HASH_BUDGET = 64L << 20;     // 录音 m4a 单独算：每段约 7MB，8MB 一次只够核对一段，一天的积压消不掉
        static final int HASH_MAX_FILES = 50;
        static final int MAX_DEPTH = 4;
        static final int MAX_FILES = 20000;
        static final int PRESSURE_MAX_FILES = 100;         // 空间不足这一道，每次最多删这么多个
        static final long DRY_NOTIFY_GAP = 6 * 3600_000L;

        /** files/ 根下绝不能碰的名字（精确匹配第一段），再加下面几个前缀。 */
        private static final Set<String> PROTECTED = new HashSet<String>(Arrays.asList(
                "config.json", "config.last.json", "config.who", "status.json", "health.json", "health", "summary.txt",
                "confirmed", "glasscam.log", "cleanup_state.json", "cleanup.now", "done.txt", "media_config_last.txt"));
        private static final String[] PROTECTED_PREFIX = {"config.", "status.json", "health.json", "cleanup_state", "cleanup.now", "glasscam.log.tmp", "summary.txt"};

        private static final Pattern PHOTO_TS = Pattern.compile("^(20\\d{2})(\\d{2})(\\d{2})(\\d{2})(\\d{2})(\\d{2})(\\d{3})\\..+$");
        private static final Pattern DAY_JSONL = Pattern.compile("^(\\d{8})\\.jsonl$");
        private static final Pattern SHA = Pattern.compile("^[0-9a-fA-F]{64}$");
        /** 清理能碰的录音文件：rec/<日期>/rec_<日期>_<时分秒>.m4a，别的 rec/ 下的东西一概不碰。 */
        private static final Pattern REC_M4A = Pattern.compile("^rec/\\d{8}/rec_\\d{8}_\\d{6}\\.m4a$");

        /** 校验结论缓存（电脑的确认行 + 手机上大小、修改时间都没变 → 不重复算 sha256）。 */
        private static final Map<String, Boolean> VERDICT = Collections.synchronizedMap(new LinkedHashMap<String, Boolean>() {
            @Override protected boolean removeEldestEntry(Map.Entry<String, Boolean> e) { return size() > 3000; }
        });

        // ---------- 参数 ----------
        static final class Params {
            boolean dryRun = true;
            int unconfirmedDays = 7;
            int[] tiers = {2, 5, 6};
            double minFreeGb = 20;
            List<String> dirs = new ArrayList<String>(Arrays.asList("raw", "timeline", "notif", "events", "shots", "glasscam.log.1", "rec"));
            long scanMs = 30 * 60_000L;
            int quietStart = 0, quietEnd = 0;       // 这段时间（几点到几点）不发通知，攒到之后再发；两个相等 = 不静默（缺省）
            int pressureMinAgeDays = 2;             // 空间不足时也只删放了至少这么多天的（至少已经提醒过一次）

            static Params from(JSONObject o) {
                Params p = new Params();
                if (o == null) o = new JSONObject();
                p.dryRun = o.optBoolean("dry_run", true);   // 只有明确写 false 才会真删
                p.unconfirmedDays = clamp(o.optInt("unconfirmed_days", 7), 1, 365);
                double mf = o.optDouble("min_free_gb", 20);
                p.minFreeGb = (Double.isNaN(mf) || mf < 0) ? 20 : mf;
                if (o.has("dirs")) {
                    p.dirs = new ArrayList<String>();
                    JSONArray d = o.optJSONArray("dirs");
                    if (d != null) for (int i = 0; i < d.length(); i++) { String s = d.optString(i, ""); if (!s.isEmpty()) p.dirs.add(s); }
                }
                TreeSet<Integer> t = new TreeSet<Integer>();
                JSONArray rd = o.optJSONArray("remind_days");
                if (rd == null) { t.add(2); t.add(5); t.add(6); }
                else for (int i = 0; i < rd.length(); i++) { int x = rd.optInt(i, 0); if (x >= 1) t.add(x); }
                Iterator<Integer> it = t.iterator();
                while (it.hasNext()) if (it.next() >= p.unconfirmedDays) it.remove();
                if (p.unconfirmedDays - 1 >= 1) t.add(p.unconfirmedDays - 1);   // 删之前一天一定提醒
                p.tiers = new int[t.size()];
                int k = 0;
                for (int x : t) p.tiers[k++] = x;
                p.scanMs = Math.max(30, o.optInt("scan_interval_min", 30)) * 60_000L;   // 不许比 30 分钟更密
                p.quietStart = clamp(o.optInt("quiet_start_hour", 0), 0, 23);
                p.quietEnd = clamp(o.optInt("quiet_end_hour", 0), 0, 23);
                p.pressureMinAgeDays = clamp(o.optInt("pressure_min_age_days", p.tiers.length > 0 ? p.tiers[0] : 2), 1, p.unconfirmedDays);
                return p;
            }

            int lastTier() { return unconfirmedDays - 1; }
        }

        static int clamp(int v, int lo, int hi) { return v < lo ? lo : (v > hi ? hi : v); }

        // ---------- 数据 ----------
        static final class FileInfo {
            String rel; File file; long size, mtime, basis; boolean photo, rec, active;
        }

        static final class Conf {
            File src; String raw, rel, sha; long size;
        }

        static final class Del {
            FileInfo fi; String reason;
            Del(FileInfo f, String r) { fi = f; reason = r; }
        }

        static final class Result {
            int managedFiles, unconfFiles, pendingConfirm, mismatch, deferred, ignoredLines, staleLines, deleteFailed;
            int deleted, wouldDelete, hashedFiles, recFiles, recUnconfFiles;
            long recBytes, recUnconfBytes;
            long managedBytes, unconfBytes, deletedBytes, wouldDeleteBytes, hashedBytes, freeBytes, oldestUnconfBasis;
            boolean lowSpace, reminded;
            List<String> dirs = new ArrayList<String>(), rejected = new ArrayList<String>();

            JSONObject toJson() {
                JSONObject o = new JSONObject();
                try {
                    o.put("managed_files", managedFiles).put("managed_mb", mb(managedBytes))
                            .put("unconfirmed_files", unconfFiles).put("unconfirmed_mb", mb(unconfBytes))
                            .put("oldest_unconfirmed_age_days", oldestUnconfBasis == 0 ? JSONObject.NULL : (Object) Long.valueOf((System.currentTimeMillis() - oldestUnconfBasis) / DAY))
                            .put("pending_confirm", pendingConfirm).put("sha_mismatch", mismatch).put("sha_deferred", deferred)
                            .put("stale_lines", staleLines).put("ignored_lines", ignoredLines)
                            .put("deleted_last", deleted).put("deleted_last_mb", mb(deletedBytes))
                            .put("would_delete", wouldDelete).put("would_delete_mb", mb(wouldDeleteBytes)).put("delete_failed", deleteFailed)
                            .put("hashed_files", hashedFiles).put("hashed_mb", mb(hashedBytes))
                            .put("free_gb", freeBytes == Long.MAX_VALUE ? JSONObject.NULL : (Object) Double.valueOf(Math.round(freeBytes / 1.073741824e8) / 10.0))
                            .put("rec_files", recFiles).put("rec_mb", mb(recBytes))
                            .put("rec_unconfirmed_files", recUnconfFiles).put("rec_unconfirmed_mb", mb(recUnconfBytes))
                            .put("low_space", lowSpace).put("dirs", new JSONArray(dirs)).put("dirs_rejected", new JSONArray(rejected));
                } catch (Throwable ignored) { }
                return o;
            }

            boolean interesting() { return deleted + wouldDelete + deleteFailed > 0 || reminded || mismatch > 0 || lowSpace || !rejected.isEmpty(); }

            String summary() {
                return "管辖 " + managedFiles + " 个/" + mb(managedBytes) + "MB, 未确认 " + unconfFiles + " 个, 待核对 " + pendingConfirm
                        + ", 删 " + deleted + " 个/" + mb(deletedBytes) + "MB, 会删(试运行) " + wouldDelete + " 个, 校验不一致 " + mismatch + ", 失败 " + deleteFailed;
            }
        }

        static double mb(long b) { return Math.round(b / 104857.6) / 10.0; }

        // ---------- 状态 ----------
        private final File root;
        private final Params p;
        private final Env env;
        private File canonRoot;
        private JSONObject state = new JSONObject();
        private final List<String> entries = new ArrayList<String>();
        private final Map<String, FileInfo> info = new LinkedHashMap<String, FileInfo>();
        private final Set<String> handled = new HashSet<String>();
        private final Result r = new Result();
        private long now;
        private String recActive = "";   // 正在录的当前段文件名（扫描开始时取一次）

        Engine(File root, Params p, Env env) {
            this.root = root;
            this.p = p;
            this.env = env;
        }

        static long readLastScan(File root) {
            JSONObject s = readJson(new File(root, "cleanup_state.json"));
            return s == null ? 0 : s.optLong("last_scan", 0);
        }

        Result scan() throws Exception {
            now = env.now();
            try { recActive = env.recActiveName(); } catch (Throwable t) { recActive = ""; }
            if (recActive == null) recActive = "";
            canonRoot = root.getCanonicalFile();
            state = readJson(new File(root, "cleanup_state.json"));
            if (state == null) state = new JSONObject();
            flushPending();
            validateDirs();
            enumerate();
            List<Conf> confs = readConfs();
            List<Del> dels = new ArrayList<Del>();
            Set<String> pending = new HashSet<String>();
            Set<String> mismatch = new HashSet<String>();
            confirmPass(confs, dels, pending, mismatch);

            List<FileInfo> unconf = new ArrayList<FileInfo>();
            for (FileInfo fi : info.values()) {
                if (fi.active || handled.contains(fi.rel) || pending.contains(fi.rel)) continue;
                unconf.add(fi);
                r.unconfBytes += fi.size;
                if (fi.rec) { r.recUnconfFiles++; r.recUnconfBytes += fi.size; }
            }
            Collections.sort(unconf, new Comparator<FileInfo>() {
                @Override public int compare(FileInfo a, FileInfo b) { return a.basis < b.basis ? -1 : (a.basis > b.basis ? 1 : a.rel.compareTo(b.rel)); }
            });
            r.unconfFiles = unconf.size();
            r.pendingConfirm = pending.size();
            r.oldestUnconfBasis = unconf.isEmpty() ? 0 : unconf.get(0).basis;

            remind(unconf);
            expirePass(unconf, dels);
            pressurePass(unconf, dels);
            report(dels);
            state.put("last_scan", now).put("last_scan_iso", iso(now));
            writeJsonAtomic(new File(root, "cleanup_state.json"), state);
            return r;
        }

        // ---------- 路径安全 ----------
        static String normRel(String s) {
            if (s == null || s.isEmpty() || s.indexOf('\0') >= 0 || s.indexOf('\\') >= 0 || s.startsWith("/")) return null;
            StringBuilder sb = new StringBuilder();
            for (String seg : s.split("/")) {
                if (seg.isEmpty() || seg.equals(".")) continue;
                if (seg.equals("..")) return null;
                if (sb.length() > 0) sb.append('/');
                sb.append(seg);
            }
            return sb.length() == 0 ? null : sb.toString();
        }

        static boolean isProtected(String rel) {
            int i = rel.indexOf('/');
            String first = i < 0 ? rel : rel.substring(0, i);
            if (PROTECTED.contains(first)) return true;
            for (String pre : PROTECTED_PREFIX) if (rel.startsWith(pre)) return true;
            return false;
        }

        /** rec/ 下除了 rec/<日期>/rec_*.m4a 以外的东西（.aac、.part、segments.jsonl、stats.json、state.json、ctl.json、alive……）清理一概不碰。 */
        static boolean isRecKeep(String rel) {
            return (rel.equals("rec") || rel.startsWith("rec/")) && !REC_M4A.matcher(rel).matches();
        }

        /** 录音 m4a 现在不能动：是正在录的当前段，或同目录还留着同名 .aac（转换还没完成 / 没成功，m4a 可能是半截）。 */
        private boolean recBusy(String rel, File f) {
            if (!REC_M4A.matcher(rel).matches()) return false;
            if (!recActive.isEmpty() && f.getName().equals(recActive)) return true;
            String n = f.getName();
            return new File(f.getParentFile(), n.substring(0, n.length() - 4) + ".aac").exists();
        }

        private void validateDirs() {
            for (String s : p.dirs) {
                String n = normRel(s.trim());
                if (n == null || isProtected(n)) { r.rejected.add(s); continue; }
                if (!entries.contains(n)) entries.add(n);
            }
            r.dirs.addAll(entries);
        }

        boolean underManaged(String rel) {
            for (String e : entries) if (rel.equals(e) || rel.startsWith(e + "/")) return true;
            return false;
        }

        private String entryOf(String rel) {
            for (String e : entries) if (rel.equals(e) || rel.startsWith(e + "/")) return e;
            return null;
        }

        /** 真删之前的最后一道：管辖内、非保护、不是符号链接、规范路径仍在 files/ 里且和预期一致。 */
        boolean safeDelete(FileInfo fi) {
            try {
                String rel = fi.rel;
                if (normRel(rel) == null || !rel.equals(normRel(rel)) || !underManaged(rel) || isProtected(rel) || isRecKeep(rel)) return false;
                File f = new File(root, rel);
                if (recBusy(rel, f)) return false;
                if (Files.isSymbolicLink(f.toPath())) return false;
                if (!Files.isRegularFile(f.toPath(), LinkOption.NOFOLLOW_LINKS)) return false;
                File canon = f.getCanonicalFile();
                if (!canon.equals(new File(canonRoot, rel))) return false;   // 路径中间有符号链接
                if (!canon.getPath().startsWith(canonRoot.getPath() + File.separator)) return false;
                if (f.length() != fi.size || f.lastModified() != fi.mtime) return false;   // 枚举之后又变了
                if (!f.delete()) return false;
                // 目录空了就一起收掉（只收管辖目录里的子目录，管辖目录本身和 files/ 不动）
                String entry = entryOf(rel);
                File dir = f.getParentFile();
                String drel = rel.contains("/") ? rel.substring(0, rel.lastIndexOf('/')) : "";
                while (entry != null && drel.length() > entry.length() && dir != null) {
                    if (!dir.delete()) break;
                    dir = dir.getParentFile();
                    drel = drel.contains("/") ? drel.substring(0, drel.lastIndexOf('/')) : "";
                }
                return true;
            } catch (Throwable t) {
                env.log("删除失败 " + fi.rel + ": " + t);
                return false;
            }
        }

        // ---------- 枚举 ----------
        private void enumerate() {
            for (String e : entries) {
                File f = new File(root, e);
                try {
                    if (!Files.exists(f.toPath(), LinkOption.NOFOLLOW_LINKS)) continue;
                } catch (Throwable t) { continue; }
                walk(f, e, 0);
            }
            for (FileInfo fi : info.values()) {
                r.managedFiles++; r.managedBytes += fi.size;
                if (fi.rec) { r.recFiles++; r.recBytes += fi.size; }
            }
        }

        private void walk(File f, String rel, int depth) {
            if (info.size() >= MAX_FILES) return;
            try {
                if (Files.isSymbolicLink(f.toPath())) return;   // 符号链接一律不碰
                if (Files.isRegularFile(f.toPath(), LinkOption.NOFOLLOW_LINKS)) { add(f, rel); return; }
                if (Files.isDirectory(f.toPath(), LinkOption.NOFOLLOW_LINKS) && depth <= MAX_DEPTH) {
                    String[] names = f.list();
                    if (names == null) return;
                    Arrays.sort(names);
                    for (String n : names) walk(new File(f, n), rel + "/" + n, depth + 1);
                }
            } catch (Throwable ignored) { }
        }

        private void add(File f, String rel) {
            if (isProtected(rel) || isRecKeep(rel)) return;
            FileInfo fi = new FileInfo();
            fi.rel = rel; fi.file = f; fi.size = f.length(); fi.mtime = f.lastModified();
            fi.photo = rel.startsWith("raw/");
            fi.rec = REC_M4A.matcher(rel).matches();
            fi.basis = basisOf(f.getName(), fi.mtime);
            String today = day(now);
            Matcher m = DAY_JSONL.matcher(f.getName());
            boolean todayFile = m.matches() && m.group(1).compareTo(today) >= 0;   // 今天（或更晚）的每日文件还在追加
            fi.active = todayFile || fi.mtime > now - ACTIVE_MS || (fi.rec && recBusy(rel, f));
            info.put(rel, fi);
        }

        /** 天数的起点：眼镜照片用文件名里的拍摄时刻（2000 年开头是没校时的，退回修改时间），其他用修改时间。 */
        static long basisOf(String name, long mtime) {
            Matcher m = PHOTO_TS.matcher(name);
            if (m.matches() && !m.group(1).equals("2000")) {
                try {
                    Calendar c = Calendar.getInstance();
                    c.clear();
                    c.setLenient(false);
                    c.set(Integer.parseInt(m.group(1)), Integer.parseInt(m.group(2)) - 1, Integer.parseInt(m.group(3)),
                            Integer.parseInt(m.group(4)), Integer.parseInt(m.group(5)), Integer.parseInt(m.group(6)));
                    long t = c.getTimeInMillis() + Integer.parseInt(m.group(7));
                    return Math.min(t, mtime > 0 ? mtime : t);   // 不晚于修改时间
                } catch (Throwable ignored) { }
            }
            return mtime;
        }

        /** 兜底删除的最早时刻：起点加 N 天，且文件在手机上至少已放了 1 天（防止老照片刚传到手机就被删）。 */
        private long deleteAt(FileInfo fi) { return Math.max(fi.basis + p.unconfirmedDays * DAY, fi.mtime + DAY); }

        // ---------- 确认文件 ----------
        private List<Conf> readConfs() {
            List<Conf> out = new ArrayList<Conf>();
            File dir = new File(root, "confirmed");
            try {
                if (Files.isSymbolicLink(dir.toPath()) || !dir.isDirectory()) return out;
                String[] names = dir.list();
                if (names == null) return out;
                Arrays.sort(names);
                for (String n : names) {
                    if (!n.endsWith(".txt")) continue;   // *.tmp（电脑正在写）不读
                    File f = new File(dir, n);
                    if (Files.isSymbolicLink(f.toPath()) || !f.isFile() || f.length() > 8L << 20) continue;
                    BufferedReader br = new BufferedReader(new InputStreamReader(new FileInputStream(f), "UTF-8"));
                    try {
                        String line;
                        int count = 0;
                        while ((line = br.readLine()) != null && count++ < 100000) {
                            Conf c = parseConf(f, line);
                            if (c != null) out.add(c);
                        }
                    } finally { br.close(); }
                }
            } catch (Throwable t) { env.log("读确认文件失败 " + t); }
            return out;
        }

        static Conf parseConf(File src, String line) {
            String s = line.endsWith("\r") ? line.substring(0, line.length() - 1) : line;
            if (s.isEmpty() || s.startsWith("#")) return null;
            String[] parts = s.split("\t", -1);
            if (parts.length != 3) return null;
            String rel = normRel(parts[0]);
            if (rel == null || !SHA.matcher(parts[2].trim()).matches()) return null;
            long size;
            try { size = Long.parseLong(parts[1].trim()); } catch (NumberFormatException e) { return null; }
            if (size < 0) return null;
            Conf c = new Conf();
            c.src = src; c.raw = line; c.rel = rel; c.size = size; c.sha = parts[2].trim().toLowerCase(Locale.US);
            return c;
        }

        private void confirmPass(List<Conf> confs, List<Del> dels, Set<String> pending, Set<String> mismatch) {
            List<Conf> cand = new ArrayList<Conf>();
            List<Conf> done = new ArrayList<Conf>();   // 要从确认文件里移除的行
            for (Conf c : confs) {
                if (!underManaged(c.rel) || isProtected(c.rel) || isRecKeep(c.rel)) { r.ignoredLines++; continue; }
                FileInfo fi = info.get(c.rel);
                if (fi == null) {
                    if (!new File(root, c.rel).exists()) { done.add(c); r.staleLines++; }   // 文件早没了，这行作废
                    continue;
                }
                cand.add(c);
            }
            Collections.sort(cand, new Comparator<Conf>() {
                @Override public int compare(Conf a, Conf b) {
                    long x = info.get(a.rel).basis, y = info.get(b.rel).basis;
                    return x < y ? -1 : (x > y ? 1 : a.rel.compareTo(b.rel));
                }
            });
            long hashedBytes = 0, hashedRecBytes = 0;
            int hashedFiles = 0;
            for (Conf c : cand) {
                if (env.aborted()) break;
                FileInfo fi = info.get(c.rel);
                if (handled.contains(c.rel)) { if (!p.dryRun) done.add(c); continue; }   // 同一个文件在别的确认文件里重复出现
                if (fi.size != c.size) { mismatch.add(c.rel); r.mismatch++; continue; }       // 大小不对：手机上的文件和电脑确认的不是同一个
                if (fi.active) { pending.add(c.rel); continue; }
                pending.add(c.rel);   // 大小对得上，先当作「等核对」，不进入 7 天兜底的提醒和删除
                String key = canonRoot.getPath() + "|" + c.rel + "|" + fi.size + "|" + fi.mtime + "|" + c.sha;
                Boolean v = VERDICT.get(key);
                if (v == null) {
                    long used = fi.rec ? hashedRecBytes : hashedBytes, budget = fi.rec ? REC_HASH_BUDGET : HASH_BUDGET;   // 录音和别的各算各的预算
                    if (hashedFiles >= HASH_MAX_FILES || (used > 0 && used + fi.size > budget)) { r.deferred++; continue; }
                    String h = sha256(fi.file);
                    if (h == null) continue;
                    if (fi.rec) hashedRecBytes += fi.size; else hashedBytes += fi.size;
                    hashedFiles++;
                    if (fi.file.length() != fi.size || fi.file.lastModified() != fi.mtime) continue;   // 算的时候文件变了，下次再说
                    v = Boolean.valueOf(h.equals(c.sha));
                    VERDICT.put(key, v);
                }
                if (!v.booleanValue()) { pending.remove(c.rel); mismatch.add(c.rel); r.mismatch++; continue; }   // 校验值不一致：不删，也不算已确认
                if (p.dryRun) { dels.add(new Del(fi, "confirmed")); handled.add(c.rel); pending.remove(c.rel); continue; }
                if (safeDelete(fi)) { dels.add(new Del(fi, "confirmed")); handled.add(c.rel); pending.remove(c.rel); done.add(c); }
                else r.deleteFailed++;
            }
            r.hashedFiles = hashedFiles;
            r.hashedBytes = hashedBytes + hashedRecBytes;
            if (!p.dryRun && !done.isEmpty()) rewriteConfs(done);
        }

        /** 从确认文件里去掉已处理的行：重新读一遍当前内容再删（电脑可能刚改过），写临时文件再改名。 */
        private void rewriteConfs(List<Conf> done) {
            Map<File, Set<String>> bySrc = new HashMap<File, Set<String>>();
            for (Conf c : done) {
                Set<String> s = bySrc.get(c.src);
                if (s == null) { s = new HashSet<String>(); bySrc.put(c.src, s); }
                s.add(c.raw);
            }
            for (Map.Entry<File, Set<String>> e : bySrc.entrySet()) {
                try {
                    File f = e.getKey();
                    if (!f.isFile() || Files.isSymbolicLink(f.toPath())) continue;
                    StringBuilder keep = new StringBuilder();
                    boolean changed = false;
                    BufferedReader br = new BufferedReader(new InputStreamReader(new FileInputStream(f), "UTF-8"));
                    try {
                        String line;
                        while ((line = br.readLine()) != null) {
                            if (e.getValue().contains(line)) { changed = true; continue; }
                            keep.append(line).append('\n');
                        }
                    } finally { br.close(); }
                    if (!changed) continue;
                    File tmp = new File(f.getPath() + ".tmp");
                    FileOutputStream w = new FileOutputStream(tmp);
                    try { w.write(keep.toString().getBytes("UTF-8")); } finally { w.close(); }
                    if (!tmp.renameTo(f)) { tmp.delete(); env.log("确认文件改写失败 " + f.getName()); }
                } catch (Throwable t) { env.log("确认文件改写异常 " + t); }
            }
        }

        private String sha256(File f) {
            FileInputStream in = null;
            try {
                MessageDigest md = MessageDigest.getInstance("SHA-256");
                in = new FileInputStream(f);
                byte[] buf = new byte[64 * 1024];
                int n;
                while ((n = in.read(buf)) > 0) {
                    md.update(buf, 0, n);
                    if (env.aborted()) return null;
                }
                byte[] d = md.digest();
                StringBuilder sb = new StringBuilder();
                for (byte b : d) sb.append(String.format(Locale.US, "%02x", b & 0xff));
                return sb.toString();
            } catch (Throwable t) {
                return null;
            } finally {
                if (in != null) try { in.close(); } catch (Throwable ignored) { }
            }
        }

        // ---------- 提醒 ----------
        private void remind(List<FileInfo> unconf) throws Exception {
            JSONObject fired = state.optJSONObject("fired");
            if (fired == null) fired = new JSONObject();
            // 清掉太老的批次记录
            List<String> drop = new ArrayList<String>();
            for (Iterator<String> it = fired.keys(); it.hasNext(); ) {
                String k = it.next();
                if (k.compareTo(day(now - 60 * DAY)) < 0) drop.add(k);
            }
            for (String k : drop) fired.remove(k);
            state.put("fired", fired);
            if (unconf.isEmpty() || p.tiers.length == 0) return;
            FileInfo oldest = unconf.get(0);
            long ageDays = (now - oldest.basis) / DAY;
            String batch = day(oldest.basis);
            JSONArray done = fired.optJSONArray(batch);
            if (done == null) done = new JSONArray();
            int pick = -1;
            for (int t : p.tiers) {
                if (t > ageDays) break;
                boolean seen = false;
                for (int i = 0; i < done.length(); i++) if (done.optInt(i) == t) seen = true;
                if (!seen) pick = t;   // 取已到期且没发过的最高档（一口气错过几档只发最高的）
            }
            if (pick < 0) return;
            long dueAt = deleteAt(oldest);
            String title = pick >= p.lastTier()
                    ? "明天将删除手机上 " + unconf.size() + " 个记录文件"
                    : "手机上 " + unconf.size() + " 个记录文件 " + ageDays + " 天没传到电脑";
            String text = unconf.size() + " 个文件共 " + size(r.unconfBytes) + " 已 " + ageDays + " 天没被电脑确认，最早是 " + dayIso(oldest.basis)
                    + "；最早的将在 " + md(dueAt) + " 删除。请让电脑连上手机拉取。"
                    + (p.dryRun ? "（现在是试运行，不会真删）" : "");
            if (post(NID_REMIND, title, text)) {
                for (int t : p.tiers) {
                    if (t > pick) break;
                    boolean seen = false;
                    for (int i = 0; i < done.length(); i++) if (done.optInt(i) == t) seen = true;
                    if (!seen) done.put(t);
                }
                fired.put(batch, done);
                r.reminded = true;
                env.timeline("remind", jo("tier", pick, "age_days", ageDays, "files", unconf.size(), "mb", mb(r.unconfBytes),
                        "oldest", dayIso(oldest.basis), "delete_at", iso(dueAt), "dry_run", p.dryRun));
            }
        }

        // ---------- 兜底：放满 N 天 ----------
        private void expirePass(List<FileInfo> unconf, List<Del> dels) {
            for (FileInfo fi : unconf) {
                if (env.aborted()) return;
                if (now < deleteAt(fi)) continue;
                if (fi.size < 0) continue;
                applyDelete(fi, "expired", dels);
            }
        }

        // ---------- 第二道：剩余空间 ----------
        private void pressurePass(List<FileInfo> unconf, List<Del> dels) {
            long free = env.freeBytes();
            r.freeBytes = free;
            long minFree = (long) (p.minFreeGb * 1073741824.0);
            if (free >= minFree) return;
            r.lowSpace = true;
            long need = minFree - free;
            List<FileInfo> c = new ArrayList<FileInfo>();
            for (FileInfo fi : unconf) {
                if (handled.contains(fi.rel)) continue;
                if (now - fi.basis < p.pressureMinAgeDays * DAY) continue;   // 太新的不动
                if (now - fi.mtime < DAY) continue;
                c.add(fi);
            }
            Collections.sort(c, new Comparator<FileInfo>() {
                @Override public int compare(FileInfo a, FileInfo b) {
                    if (a.photo != b.photo) return a.photo ? -1 : 1;           // 先照片
                    String da = day(a.basis), db = day(b.basis);
                    int d = da.compareTo(db);
                    if (d != 0) return d;                                        // 再从最旧的天起
                    return a.size > b.size ? -1 : (a.size < b.size ? 1 : a.rel.compareTo(b.rel));   // 同一天先大的
                }
            });
            long freed = 0;
            int n = 0;
            for (FileInfo fi : c) {
                if (freed >= need || n >= PRESSURE_MAX_FILES || env.aborted()) break;
                if (applyDelete(fi, "low_space", dels)) { freed += fi.size; n++; }
            }
        }

        private boolean applyDelete(FileInfo fi, String reason, List<Del> dels) {
            if (handled.contains(fi.rel)) return false;
            long t = env.now();
            if (fi.active || fi.mtime > t - ACTIVE_MS) return false;
            if (p.dryRun) { dels.add(new Del(fi, reason)); handled.add(fi.rel); return true; }
            if (safeDelete(fi)) { dels.add(new Del(fi, reason)); handled.add(fi.rel); return true; }
            r.deleteFailed++;
            return false;
        }

        // ---------- 汇报 ----------
        private void report(List<Del> dels) throws Exception {
            if (dels.isEmpty()) {
                if (p.dryRun) state.put("dry_sig", "");
                return;
            }
            long bytes = 0, oldest = Long.MAX_VALUE;
            Map<String, Integer> reasons = new LinkedHashMap<String, Integer>();
            JSONArray sample = new JSONArray();
            List<String> rels = new ArrayList<String>();
            for (Del d : dels) {
                bytes += d.fi.size;
                oldest = Math.min(oldest, d.fi.basis);
                Integer k = reasons.get(d.reason);
                reasons.put(d.reason, k == null ? 1 : k + 1);
                rels.add(d.fi.rel);
            }
            Collections.sort(rels);
            for (int i = 0; i < rels.size() && i < 10; i++) sample.put(rels.get(i));
            JSONObject byReason = new JSONObject();
            for (Map.Entry<String, Integer> e : reasons.entrySet()) byReason.put(e.getKey(), e.getValue());
            JSONObject data = jo("dry_run", p.dryRun, "files", dels.size(), "bytes", bytes, "mb", mb(bytes),
                    "oldest", dayIso(oldest), "reasons", byReason, "sample", sample);
            String why = reasonText(reasons);
            if (p.dryRun) {
                r.wouldDelete = dels.size();
                r.wouldDeleteBytes = bytes;
                String sig = dels.size() + ":" + bytes + ":" + rels.hashCode();
                if (!sig.equals(state.optString("dry_sig", ""))) {   // 清单变了才记，别每 30 分钟刷一次
                    state.put("dry_sig", sig);
                    env.timeline("would_delete", data);
                    env.log("试运行：会删 " + dels.size() + " 个文件 " + size(bytes) + "（" + why + "），最早 " + dayIso(oldest));
                    if (now - state.optLong("dry_notified_at", 0) >= DRY_NOTIFY_GAP) {
                        if (post(NID_WOULD, "【试运行】会删除 " + dels.size() + " 个文件 " + size(bytes),
                                "最早 " + dayIso(oldest) + "；" + why + "。现在是试运行，没有真删。")) state.put("dry_notified_at", now);
                    }
                }
                return;
            }
            r.deleted = dels.size();
            r.deletedBytes = bytes;
            state.put("deleted_files_total", state.optLong("deleted_files_total", 0) + dels.size());
            state.put("deleted_bytes_total", state.optLong("deleted_bytes_total", 0) + bytes);
            env.timeline("deleted", data);
            env.log("已删除 " + dels.size() + " 个文件 " + size(bytes) + "（" + why + "），最早 " + dayIso(oldest));
            post(NID_DELETED, "已删除 " + dels.size() + " 个文件 " + size(bytes), "最早 " + dayIso(oldest) + "；" + why + "。");
        }

        private static String reasonText(Map<String, Integer> reasons) {
            StringBuilder sb = new StringBuilder();
            for (Map.Entry<String, Integer> e : reasons.entrySet()) {
                if (sb.length() > 0) sb.append("、");
                String k = e.getKey();
                sb.append(k.equals("confirmed") ? "电脑已确认 " : k.equals("expired") ? "放满期限没确认 " : "剩余空间不足 ").append(e.getValue()).append(" 个");
            }
            return sb.toString();
        }

        // ---------- 通知（夜里攒着）----------
        private boolean quiet(long t) {
            Calendar c = Calendar.getInstance();
            c.setTimeInMillis(t);
            int h = c.get(Calendar.HOUR_OF_DAY);
            if (p.quietStart == p.quietEnd) return false;
            return p.quietStart < p.quietEnd ? (h >= p.quietStart && h < p.quietEnd) : (h >= p.quietStart || h < p.quietEnd);
        }

        private boolean post(int id, String title, String text) {
            if (quiet(now)) {
                try {
                    JSONArray q = state.optJSONArray("pending_notices");
                    if (q == null) q = new JSONArray();
                    if (q.length() < 8) q.put(jo("id", id, "title", title, "text", text));
                    state.put("pending_notices", q);
                } catch (Throwable ignored) { }
                return true;
            }
            return env.notice(id, title, text);
        }

        private void flushPending() {
            try {
                JSONArray q = state.optJSONArray("pending_notices");
                if (q == null || q.length() == 0 || quiet(now)) return;
                for (int i = 0; i < q.length(); i++) {
                    JSONObject o = q.optJSONObject(i);
                    if (o != null) env.notice(o.optInt("id", NID_REMIND), o.optString("title"), o.optString("text"));
                }
                state.put("pending_notices", new JSONArray());
            } catch (Throwable ignored) { }
        }

        // ---------- 小工具 ----------
        static JSONObject jo(Object... kv) {
            JSONObject o = new JSONObject();
            try { for (int i = 0; i + 1 < kv.length; i += 2) o.put((String) kv[i], kv[i + 1]); } catch (Throwable ignored) { }
            return o;
        }

        static String day(long t) { return new SimpleDateFormat("yyyyMMdd", Locale.US).format(new Date(t)); }

        static String dayIso(long t) { return new SimpleDateFormat("yyyy-MM-dd", Locale.US).format(new Date(t)); }

        static String md(long t) { return new SimpleDateFormat("M月d日", Locale.CHINA).format(new Date(t)); }

        static String iso(long t) { return new SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ssXXX", Locale.US).format(new Date(t)); }

        static String size(long b) {
            if (b < 1024) return b + " B";
            if (b < 1024 * 1024) return String.format(Locale.US, "%.1f KB", b / 1024.0);
            if (b < 1024L * 1024 * 1024) return String.format(Locale.US, "%.1f MB", b / 1048576.0);
            return String.format(Locale.US, "%.2f GB", b / 1073741824.0);
        }

        static JSONObject readJson(File f) {
            try {
                if (!f.isFile() || f.length() > (4 << 20)) return null;
                byte[] b = new byte[(int) f.length()];
                FileInputStream in = new FileInputStream(f);
                try {
                    int off = 0, n;
                    while (off < b.length && (n = in.read(b, off, b.length - off)) > 0) off += n;
                } finally { in.close(); }
                return new JSONObject(new String(b, "UTF-8"));
            } catch (Throwable e) { return null; }
        }

        static void writeJsonAtomic(File f, JSONObject o) {
            try {
                File tmp = new File(f.getPath() + ".tmp");
                FileOutputStream w = new FileOutputStream(tmp);
                try { w.write(o.toString(1).getBytes("UTF-8")); } finally { w.close(); }
                if (!tmp.renameTo(f)) tmp.delete();
            } catch (Throwable ignored) { }
        }
    }
}
