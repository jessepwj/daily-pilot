package app.dailypilot.companion;

import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.pm.PackageInfo;
import android.media.AudioManager;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.os.BatteryManager;
import android.os.PowerManager;

import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.security.MessageDigest;
import java.util.Locale;
import java.util.concurrent.atomic.AtomicBoolean;

/**
 * 手机 App 自己检查、下载、校验并更新自己（强制，没有开关；电脑端的自动更新是另一半，两边都在，谁先到谁装）。
 *
 * 做法：ModHost 每轮醒来调 tick（必须秒回）；到点（默认每 12 小时）另起一个线程：
 *   1. 有网才查；GET GitHub 最新 Release 的 release-manifest.json（只认 github.com / *.githubusercontent.com 的 https，最多 5 跳重定向）；
 *   2. 清单里手机 App 的版本比自己高，才往下走；
 *   3. 等一个安静的时刻再下载安装：屏幕熄灭（锁屏）、不在通话、电量够或在充电；不是就 10 分钟后再看（这段时间不碰网络）；
 *   4. 下载安装包（只认本项目 Release 的下载地址，大小有上限），SHA-256 必须和清单一致；
 *   5. 交给 Updater.install：包名、版本号、签名证书三项核对（和现在装的签名不同就拒绝），再交给系统安装接口。
 * 系统肯不肯在不点确认的情况下装，是系统和厂商说了算：肯，就是无感更新；系统拒绝免确认（比如小米 HyperOS 报
 * INSTALL_FAILED_ABORTED: Permission denied），Updater 记下「这台手机不能免确认」，之后改成普通方式——发一条通知「Daily Pilot新版已准备好，
 * 点一下安装」；这种手机上先让电脑那边（ADB 直接装，锁屏也无感）有 24 小时的时间装，没装上再发通知。通知同一版 24 小时内不重复发，
 * 连着两轮没人点就改成 3 天一次。
 * 失败的处理：网络不通、GitHub 暂时 5xx/404 都算「暂时的」（30 分钟起逐步拉长到 6 小时，不算失败）；清单不合格、校验值不对、系统/Updater
 * 拒绝才算失败，按 1、3、6、12、24 小时递增等待。
 *
 * 发出去的只有普通的 HTTPS 下载请求（User-Agent「DailyPilot-App/版本」），不带任何个人数据、也不上传任何东西。
 * 状态写 files/selfupdate.json，电脑用 update_status 能读到（selfupdate 字段）。
 */
final class SelfUpdate {
    static final String MANIFEST_URL = "https://github.com/jessepwj/daily-pilot/releases/latest/download/release-manifest.json";
    static final String APK_URL_PREFIX = "https://github.com/jessepwj/daily-pilot/releases/download/";
    static final String APK_NAME = "selfupdate.apk";
    static final String STATE = "selfupdate.json";

    static final long CHECK_EVERY = 12L * 3600_000;
    static final long QUIET_RETRY = 10L * 60_000;
    static final long OFFLINE_RETRY = 30L * 60_000;
    static final long WAIT_TAP = 24L * 3600_000;
    static final long WAIT_TAP_LONG = 72L * 3600_000;
    static final long COMPUTER_GRACE = 24L * 3600_000;       // 这台手机不能免确认时，先让电脑的 ADB 有这么久去装
    static final long[] BACKOFF = { 3600_000L, 3L * 3600_000, 6L * 3600_000, 12L * 3600_000, 24L * 3600_000 };
    static final long[] NET_BACKOFF = { 30L * 60_000, 3600_000L, 2L * 3600_000, 4L * 3600_000, 6L * 3600_000 };
    static final int MIN_BATTERY = 20;
    static final long MANIFEST_MAX = 64 * 1024;
    static final long APK_MAX = 60L * 1024 * 1024;
    static final long MIN_FREE = 150L * 1024 * 1024;
    static final long NET_BUDGET_MS = 3 * 60_000L;

    private static final AtomicBoolean BUSY = new AtomicBoolean(false);
    private static volatile String ownNameCache = "";

    private SelfUpdate() { }

    /** 不会好的错误（清单不合格、校验值不对、地址不对）：算失败；其余网络类错误都是暂时的。 */
    private static final class Permanent extends IOException {
        Permanent(String m) { super(m); }
    }

    // ---------- 入口 ----------

    /** ModHost 每轮醒来调：只看时间，到点另起线程，立刻返回。 */
    static void tick(final Context c, long now) {
        boolean acquired = false;
        try {
            if (BUSY.get()) return;
            long next = readState(c).optLong("next_at", 0);
            if (next - now > 80L * 3600_000) next = 0;                      // 时钟曾经走快过：不让它把检查永远往后推（最长的合法等待是 72 小时）
            if (now < next) return;
            if (!BUSY.compareAndSet(false, true)) return;
            acquired = true;
            final Context app = c.getApplicationContext() != null ? c.getApplicationContext() : c;
            Thread t = new Thread(new Runnable() {
                @Override public void run() {
                    try { attempt(app); }
                    catch (Throwable e) {
                        try {
                            Store.log(app, "自更新异常 " + e);
                            if (e instanceof Permanent) defer(app, "failed", String.valueOf(e.getMessage()), true, 0);
                            else deferNet(app, e.toString());
                        } catch (Throwable ignored) { }
                    } finally { BUSY.set(false); }
                }
            }, "gc-selfupdate");
            t.setDaemon(true);
            t.start();
            acquired = false;                                              // 线程接手，由它放开
        } catch (Throwable ignored) {
            if (acquired) BUSY.set(false);
        }
    }

    /** 覆盖安装后新进程起来（Boot 调）：版本到了目标就记「自更新完成」，失败计数清零，清掉没下完的残留。 */
    static void afterReplaced(Context c) {
        try {
            JSONObject st = readState(c);
            String target = st.optString("target");
            String own = ownName(c);
            if (!target.isEmpty() && cmp(own, target) >= 0) {
                Timeline.add(c, "app", "selfupdate", Report.jo("to", own, "from", st.optString("from")));
                Store.log(c, "自更新完成 " + st.optString("from") + "→" + own);
                clearRound(st);
                st.put("result", "installed").put("next_at", System.currentTimeMillis() + CHECK_EVERY);
                writeState(c, st);
            }
            cleanLeftovers(c);
        } catch (Throwable t) {
            Store.log(c, "自更新收尾失败 " + t);
        }
    }

    // ---------- 一轮 ----------

    private static void attempt(Context c) throws Exception {
        long now = System.currentTimeMillis();
        String own = ownName(c);
        if (own.isEmpty()) throw new IOException("读不到自己的版本号");
        JSONObject st = readState(c);

        // 1. 之前交出去的包，后来怎么样了
        String target = st.optString("target");
        if (!target.isEmpty()) {
            if (cmp(own, target) >= 0) { clearRound(st); writeState(c, st); }                     // 已经是新版（收尾广播漏了）
            else {
                JSONObject up = Updater.readState(c);
                String s = up == null ? "" : up.optString("state");
                long since = up == null ? Long.MAX_VALUE : now - up.optLong("t", 0);
                boolean ours = up != null && target.equals(up.optString("to_name"));
                if (ours && "installing".equals(s) && since >= 0 && since < 15 * 60_000L) { setNext(c, 5 * 60_000L); return; }
                if (ours && "pending_user".equals(s) && since >= 0 && since < tapWait(st)) {      // 通知已经发了，等主人点；不重复下载、不重复发
                    writeState(c, st.put("result", "waiting_tap"));
                    setNext(c, Math.max(QUIET_RETRY, tapWait(st) - since));
                    return;
                }
                if (ours && "pending_user".equals(s)) st.put("tap_rounds", st.optInt("tap_rounds", 0) + 1);   // 通知没人理，这一轮作废
                if (ours && "failed".equals(s)) {
                    st.remove("target"); st.remove("from");
                    if (up.optBoolean("declined")) {                                                    // 主人在确认框上点了取消：不是故障，隔一轮再问
                        st.put("tap_rounds", st.optInt("tap_rounds", 0) + 1).put("result", "declined");
                        writeState(c, st);
                        setNext(c, tapWait(st));
                        return;
                    }
                    if (up.optBoolean("silent_asked") && !Updater.silentAllowed(c)) {                   // 系统不让免确认（Updater 刚记下）：这次改用普通方式（发通知），不算失败
                        Store.log(c, "自更新：这台手机不能免确认安装（" + up.optString("reason") + "），改成发通知请主人点一下");
                    } else {                                                                            // 真失败：失败次数累加，按 1、3、6、12、24 小时退避
                        writeState(c, st);
                        defer(c, "failed", "系统安装失败：" + up.optString("reason"), true, 0);
                        return;
                    }
                }
                st.remove("target");
                writeState(c, st);
            }
        }

        // 2. 已知有新版、手机还在用：不去打扰网络，等安静的时刻
        st = readState(c);
        if ("waiting_quiet".equals(st.optString("result")) && cmp(st.optString("latest"), own) > 0 && !quiet(c)) { setNext(c, QUIET_RETRY); return; }
        if (!online(c)) { defer(c, "offline", "", false, OFFLINE_RETRY); return; }

        // 3. 看清单
        JSONObject m = new JSONObject(readText(get(MANIFEST_URL), MANIFEST_MAX));
        JSONObject comp = m.optJSONObject("components"), arts = m.optJSONObject("artifacts");
        String latest = comp == null ? "" : comp.optString("android_apk_version");
        JSONObject art = arts == null ? null : arts.optJSONObject("companion_apk");
        st = readState(c).put("last_check", now).put("latest", latest);
        if (latest.isEmpty() || art == null) { writeState(c, st); throw new Permanent("清单里没有手机 App 的版本或下载信息"); }
        if (cmp(latest, own) <= 0) {
            clearRound(st);
            st.put("fail", 0).put("net_fail", 0).remove("last_error");
            writeState(c, st);
            cleanLeftovers(c);
            defer(c, "current", "", false, CHECK_EVERY + (long) (Math.random() * 3600_000));
            return;
        }
        if (latest.equals(st.optString("rejected_version"))) {          // 这一版被拒绝过（版本号不比现在高等）：只查清单，不再下载
            defer(c, "rejected_before", "", false, CHECK_EVERY);
            return;
        }
        String url = art.optString("url"), sha = art.optString("sha256").toLowerCase(Locale.US);
        if (!urlOk(url) || !sha.matches("[0-9a-f]{64}") || !latest.equals(art.optString("version"))) throw new Permanent("清单里的下载地址或校验值不合格");
        if (!latest.equals(st.optString("seen_version"))) st.put("seen_version", latest).put("seen_at", now).put("tap_rounds", 0);

        JSONObject up2 = Updater.readState(c);                          // 电脑推来的包已经在等主人点确认：不重复下载、不重复响铃
        if (up2 != null && "pending_user".equals(up2.optString("state")) && latest.equals(up2.optString("to_name"))
                && now - up2.optLong("t", 0) >= 0 && now - up2.optLong("t", 0) < tapWait(st)) {
            writeState(c, st.put("result", "waiting_tap"));
            setNext(c, Math.max(QUIET_RETRY, tapWait(st) - (now - up2.optLong("t", 0))));
            return;
        }

        // 4. 这台手机不能免确认时，先给电脑的 ADB 一段时间（它锁屏也能无感装），再发通知
        boolean silent = Updater.silentAllowed(c);
        if (!silent && now - st.optLong("seen_at", now) < COMPUTER_GRACE) {
            writeState(c, st.put("result", "waiting_computer"));
            setNext(c, Math.min(6 * 3600_000L, COMPUTER_GRACE - (now - st.optLong("seen_at", now)) + 60_000L));
            return;
        }

        // 5. 等安静的时刻，下载，核对，交给 Updater
        if (!quiet(c)) { writeState(c, st.put("result", "waiting_quiet")); Store.log(c, "自更新：有新版 " + latest + "，等屏幕熄灭、不在通话、电量够再装"); setNext(c, QUIET_RETRY); return; }
        writeState(c, st);
        Store.log(c, "自更新：下载 " + own + "→" + latest);
        File apk = download(c, url, sha);
        if (!quiet(c)) {                                     // 下载的这一会儿，主人又拿起手机了：不打断，包留着（下次核对通过就直接用），等下一个安静的时刻
            writeState(c, readState(c).put("result", "waiting_quiet"));
            setNext(c, QUIET_RETRY);
            return;
        }
        writeState(c, readState(c).put("target", latest).put("from", own).put("result", "handed_over"));
        JSONObject r = Updater.install(c, apk.getName());
        if (!r.optBoolean("ok", false)) {
            JSONObject f = readState(c);
            f.remove("target");
            f.put("rejected_version", latest);
            writeState(c, f);
            defer(c, "rejected", r.optString("error", r.optString("reason")), true, 0);
            return;
        }
        setNext(c, 30 * 60_000L);                            // 装成功，进程会被系统结束；没成功（要点确认、系统拒绝）半小时后再核对
    }

    private static long tapWait(JSONObject st) { return st.optInt("tap_rounds", 0) >= 2 ? WAIT_TAP_LONG : WAIT_TAP; }

    private static void clearRound(JSONObject st) throws Exception {
        st.remove("target"); st.remove("from"); st.remove("seen_version"); st.remove("seen_at");
        st.put("fail", 0).put("net_fail", 0).put("tap_rounds", 0).remove("rejected_version");
    }

    // ---------- 条件 ----------

    /** 安静的时刻：屏幕熄灭（含锁屏、息屏显示）、不在通话、电量够或在充电。 */
    static boolean quiet(Context c) {
        PowerManager pm = c.getSystemService(PowerManager.class);
        if (pm != null && pm.isInteractive()) return false;
        AudioManager am = c.getSystemService(AudioManager.class);
        if (am != null && am.getMode() != AudioManager.MODE_NORMAL) return false;
        Intent b = c.registerReceiver(null, new IntentFilter(Intent.ACTION_BATTERY_CHANGED));
        if (b != null && b.getIntExtra(BatteryManager.EXTRA_PLUGGED, 0) == 0) {
            int level = b.getIntExtra(BatteryManager.EXTRA_LEVEL, -1), scale = b.getIntExtra(BatteryManager.EXTRA_SCALE, 100);
            if (level >= 0 && scale > 0 && level * 100 / scale < MIN_BATTERY) return false;
        }
        return true;
    }

    private static boolean online(Context c) {
        try {
            ConnectivityManager cm = c.getSystemService(ConnectivityManager.class);
            Network n = cm == null ? null : cm.getActiveNetwork();
            NetworkCapabilities nc = n == null ? null : cm.getNetworkCapabilities(n);
            return nc != null && nc.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET);     // 不要求 VALIDATED：国内常有系统连通性检查连不上、网其实是通的；真不通，请求自己会失败
        } catch (Throwable t) { return false; }
    }

    // ---------- 网络 ----------

    /** 只认 https 且主机是 github.com 或 *.githubusercontent.com，不带用户名、端口只能是 443。 */
    static void checkUrl(String u) throws IOException {
        URL x = new URL(u);
        String h = x.getHost().toLowerCase(Locale.US);
        boolean hostOk = h.equals("github.com") || h.endsWith(".githubusercontent.com");
        if (!"https".equals(x.getProtocol()) || !hostOk || (x.getPort() != -1 && x.getPort() != 443) || x.getUserInfo() != null) throw new Permanent("地址不在允许范围内：" + h);
    }

    /** 清单里的安装包地址：必须在本项目的 Release 下载路径下，且不带 ..、%、?、#、反斜杠。 */
    static boolean urlOk(String u) {
        if (u == null || !u.startsWith(APK_URL_PREFIX) || !u.endsWith(".apk")) return false;
        String rest = u.substring(APK_URL_PREFIX.length());
        return !rest.isEmpty() && !rest.contains("..") && !rest.contains("%") && !rest.contains("?") && !rest.contains("#") && !rest.contains("\\") && !rest.startsWith("/");
    }

    /** GET；重定向自己跟，最多 5 跳，每一跳都重新核对地址。5xx、404、403、408、429 都算暂时的错（走 deferNet）。 */
    private static HttpURLConnection get(String url) throws Exception {
        String cur = url;
        for (int i = 0; i < 6; i++) {
            checkUrl(cur);
            HttpURLConnection h = (HttpURLConnection) new URL(cur).openConnection();
            h.setInstanceFollowRedirects(false);
            h.setConnectTimeout(15_000);
            h.setReadTimeout(30_000);
            h.setRequestProperty("User-Agent", "DailyPilot-App/" + ownNameCache);
            int code = h.getResponseCode();
            if (code >= 300 && code < 400) {
                String loc = h.getHeaderField("Location");
                h.disconnect();
                if (loc == null || loc.isEmpty()) throw new Permanent("重定向没有地址");
                cur = new URL(new URL(cur), loc).toString();
                continue;
            }
            if (code != 200) { h.disconnect(); throw new IOException("HTTP " + code); }
            return h;
        }
        throw new Permanent("重定向太多");
    }

    private static String readText(HttpURLConnection h, long max) throws Exception {
        long deadline = System.currentTimeMillis() + NET_BUDGET_MS;
        try (InputStream in = h.getInputStream()) {
            ByteArrayOutputStream bo = new ByteArrayOutputStream();
            byte[] buf = new byte[8192];
            int n;
            while ((n = in.read(buf)) > 0) {
                bo.write(buf, 0, n);
                if (bo.size() > max) throw new Permanent("回应太大");
                if (System.currentTimeMillis() > deadline) throw new IOException("读清单太慢");
            }
            return bo.toString("UTF-8");
        } finally { h.disconnect(); }
    }

    /** 下载到 files/update/selfupdate.apk：边下边算 SHA-256，和清单一致才留下。上次下好、校验通过的包直接用。 */
    private static File download(Context c, String url, String sha256) throws Exception {
        File dir = Store.dir(c, Updater.DIR);
        File part = new File(dir, APK_NAME + ".part"), apk = new File(dir, APK_NAME);
        if (apk.isFile() && sha256.equals(sha256Of(apk))) return apk;
        part.delete(); apk.delete();
        if (dir.getUsableSpace() < MIN_FREE) throw new IOException("手机剩余空间不足");
        MessageDigest md = MessageDigest.getInstance("SHA-256");
        long deadline = System.currentTimeMillis() + NET_BUDGET_MS, total = 0;
        HttpURLConnection h = get(url);
        try (InputStream in = h.getInputStream(); FileOutputStream out = new FileOutputStream(part)) {
            byte[] buf = new byte[64 * 1024];
            int n;
            while ((n = in.read(buf)) > 0) {
                total += n;
                if (total > APK_MAX) throw new Permanent("安装包超过上限");
                if (System.currentTimeMillis() > deadline) throw new IOException("下载太慢，超过 3 分钟");
                md.update(buf, 0, n);
                out.write(buf, 0, n);
            }
        } catch (Throwable t) {
            part.delete();
            throw t;
        } finally { h.disconnect(); }
        if (total <= 0 || !hex(md.digest()).equals(sha256)) { part.delete(); throw new Permanent("安装包的 SHA-256 和清单不一致"); }
        if (!part.renameTo(apk)) { part.delete(); throw new IOException("改名失败"); }
        return apk;
    }

    private static String sha256Of(File f) {
        try (InputStream in = new FileInputStream(f)) {
            MessageDigest md = MessageDigest.getInstance("SHA-256");
            byte[] buf = new byte[64 * 1024];
            int n;
            while ((n = in.read(buf)) > 0) md.update(buf, 0, n);
            return hex(md.digest());
        } catch (Throwable t) { return ""; }
    }

    private static String hex(byte[] d) {
        StringBuilder sb = new StringBuilder();
        for (byte b : d) sb.append(String.format("%02x", b & 0xff));
        return sb.toString();
    }

    private static void cleanLeftovers(Context c) {
        try {
            File[] fs = Store.dir(c, Updater.DIR).listFiles();
            if (fs != null) for (File f : fs) if (f.isFile() && f.getName().startsWith(APK_NAME)) f.delete();
        } catch (Throwable ignored) { }
    }

    // ---------- 版本 ----------

    private static String ownName(Context c) {
        try {
            PackageInfo pi = c.getPackageManager().getPackageInfo(c.getPackageName(), 0);
            ownNameCache = pi.versionName == null ? "" : pi.versionName;
        } catch (Throwable t) { ownNameCache = ""; }
        return ownNameCache;
    }

    /** 点分数字比较（1.10.0 > 1.9.9）；非数字的尾巴丢掉；没有的段当 0。 */
    static int cmp(String a, String b) {
        String[] x = a.split("\\."), y = b.split("\\.");
        for (int i = 0; i < Math.max(x.length, y.length); i++) {
            long p = i < x.length ? num(x[i]) : 0, q = i < y.length ? num(y[i]) : 0;
            if (p != q) return p < q ? -1 : 1;
        }
        return 0;
    }

    private static long num(String s) {
        int e = 0;
        while (e < s.length() && Character.isDigit(s.charAt(e))) e++;
        try { return e == 0 ? 0 : Long.parseLong(s.substring(0, e)); } catch (Throwable t) { return 0; }
    }

    // ---------- 状态 ----------

    /** 记结果并定下次时间。failure=true：算失败，按 BACKOFF 递增；否则等 wait（0 = 正常检查间隔）。 */
    private static void defer(Context c, String result, String err, boolean failure, long wait) {
        JSONObject st = readState(c);
        try {
            st.put("result", result);
            if (failure) {
                int f = st.optInt("fail", 0) + 1;
                st.put("fail", f).put("last_error", err);
                wait = BACKOFF[Math.min(f, BACKOFF.length) - 1];
                Store.log(c, "自更新没成功（" + result + "）：" + err + "；" + (wait / 3600_000) + " 小时后再试");
            }
            st.put("next_at", System.currentTimeMillis() + (wait > 0 ? wait : CHECK_EVERY));
            writeState(c, st);
        } catch (Throwable ignored) { }
    }

    /** 暂时的错（网络不通、GitHub 暂时不可用）：不算失败，等待逐步拉长。 */
    private static void deferNet(Context c, String err) {
        JSONObject st = readState(c);
        try {
            int n = st.optInt("net_fail", 0) + 1;
            long wait = NET_BACKOFF[Math.min(n, NET_BACKOFF.length) - 1];
            st.put("net_fail", n).put("result", "net_error").put("last_error", err).put("next_at", System.currentTimeMillis() + wait);
            writeState(c, st);
        } catch (Throwable ignored) { }
    }

    private static void setNext(Context c, long wait) {
        try { writeState(c, readState(c).put("next_at", System.currentTimeMillis() + wait)); } catch (Throwable ignored) { }
    }

    private static File stateFile(Context c) { return new File(Store.root(c), STATE); }

    static synchronized JSONObject readState(Context c) {
        JSONObject o = ModHost.readJson(stateFile(c));
        return o == null ? new JSONObject() : o;
    }

    static synchronized void writeState(Context c, JSONObject o) {
        try {
            long now = System.currentTimeMillis();
            o.put("t", now).put("iso", Store.iso(now));
            File tmp = new File(Store.root(c), STATE + ".tmp");
            try (FileOutputStream w = new FileOutputStream(tmp)) { w.write(o.toString(1).getBytes("UTF-8")); }
            tmp.renameTo(stateFile(c));
        } catch (Throwable t) {
            Store.log(c, "自更新状态写入失败 " + t);
        }
    }
}
