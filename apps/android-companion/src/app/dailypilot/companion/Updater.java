package app.dailypilot.companion;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.content.pm.InstallSourceInfo;
import android.content.pm.PackageInfo;
import android.content.pm.PackageInstaller;
import android.content.pm.PackageManager;
import android.content.pm.Signature;
import android.content.pm.SigningInfo;
import android.os.Build;

import org.json.JSONObject;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.security.MessageDigest;
import java.util.Set;
import java.util.TreeSet;

/**
 * 自更新：电脑把新版 apk 推到 files/update/，经 Ctl 的 install_update 叫 App 用系统安装接口（PackageInstaller）装自己。
 *
 * 入口只有 Ctl（只认 adb shell、root、本应用自己），没有对外开放的广播：别的 App 触发不了。
 * 装之前的核对（任何一条不过就拒绝、记原因、什么都不装）：
 *   1. 文件必须直接在自己的 files/update/ 目录里（目录由 App 自己建，电脑只往里 push 文件），名字不能带路径，不能是指到别处的链接；
 *   2. 先复制一份到自己的私有目录再核对再安装（核对完到安装之间，外部目录里的文件再被改也没用）；
 *   3. apk 的包名是自己，versionCode 比现在装的高，签名证书和现在装的一致。
 * 系统在安装时本来还会再核对一次签名和版本（签名不同、版本更低的更新装不上），这里是提前拒绝并说清原因。
 *
 * 安装结果由系统回调 UpdResult（要用户确认时发通知「Daily Pilot新版已准备好，点一下安装」）；装成功时自己的进程会被系统结束，
 * 新进程起来后由 Boot（MY_PACKAGE_REPLACED）调 afterReplaced 补记「已装好」。状态都写在 files/update.json，电脑用 Ctl update_status 或 adb 读。
 * state：rejected（核对没过）/ installing（已交给系统）/ pending_user（系统要人点确认，通知已发）/ failed（系统装失败）/ installed（装好了）。
 */
final class Updater {
    static final String DIR = "update";
    static final String CH_UPDATE = "glasscam_update";
    static final int NOTIF_ID = 31;
    static final long MAX_BYTES = 150L * 1024 * 1024;

    private Updater() { }

    static String actionResult(Context c) { return c.getPackageName() + ".UPDATE_RESULT"; }

    // ---------- 状态文件 ----------

    private static File stateFile(Context c) { return new File(Store.root(c), "update.json"); }

    static synchronized JSONObject readState(Context c) {
        try { return ConfigWatch.readObj(stateFile(c)); } catch (Throwable t) { return null; }
    }

    // ---------- 免确认策略：有的系统（比如小米 HyperOS）直接拒绝「不点确认」的安装，记住以后就不再请求 ----------

    private static File policyFile(Context c) { return new File(Store.root(c), "update_policy.json"); }

    /** 这台手机是否可以请求「免确认安装」（缺省可以；系统拒绝过一次就记成不可以）。 */
    static boolean silentAllowed(Context c) {
        try {
            JSONObject o = ConfigWatch.readObj(policyFile(c));
            if (o == null || o.optBoolean("silent", true)) return true;
            return System.currentTimeMillis() - o.optLong("t", 0) > 30L * 24 * 3600_000;     // 系统升级、厂商改了策略：30 天后再试一次
        } catch (Throwable t) { return true; }
    }

    private static void forbidSilent(Context c, String why) {
        try {
            File tmp = new File(Store.root(c), "update_policy.json.tmp");
            try (FileOutputStream w = new FileOutputStream(tmp)) { w.write(new JSONObject().put("silent", false).put("why", why).put("t", System.currentTimeMillis()).toString(1).getBytes("UTF-8")); }
            tmp.renameTo(policyFile(c));
            Store.log(c, "更新：系统拒绝免确认安装（" + why + "），以后改成请主人点一下确认");
        } catch (Throwable t) { Store.log(c, "更新策略写入失败 " + t); }
    }

    /** 写状态（整份覆盖），顺手写日志和时间线。 */
    static synchronized void writeState(Context c, JSONObject o) {
        try {
            long now = System.currentTimeMillis();
            o.put("t", now).put("iso", Store.iso(now));
            File tmp = new File(Store.root(c), "update.json.tmp");
            try (FileOutputStream w = new FileOutputStream(tmp)) { w.write(o.toString(1).getBytes("UTF-8")); }
            tmp.renameTo(stateFile(c));
            Store.log(c, "更新 " + o.optString("state") + " " + o.optString("from_name") + "→" + o.optString("to_name")
                    + (o.optString("reason").isEmpty() ? "" : " 原因：" + o.optString("reason")));
            Timeline.add(c, "app", "update", new JSONObject(o.toString()));
        } catch (Throwable t) {
            Store.log(c, "更新状态写入失败 " + t);
        }
    }

    private static long verCode(PackageInfo pi) {
        return android.os.Build.VERSION.SDK_INT >= 28 ? pi.getLongVersionCode() : pi.versionCode;
    }

    private static Set<String> signersOf(PackageInfo pi) {
        if (android.os.Build.VERSION.SDK_INT >= 28) return signers(pi.signingInfo);
        Set<String> out = new java.util.HashSet<>();
        if (pi != null && pi.signatures != null) {
            for (android.content.pm.Signature s : pi.signatures) {
                try {
                    byte[] h = java.security.MessageDigest.getInstance("SHA-256").digest(s.toByteArray());
                    StringBuilder sb = new StringBuilder();
                    for (byte b : h) sb.append(String.format("%02x", b & 0xff));
                    out.add(sb.toString());
                } catch (Throwable ignored) { }
            }
        }
        return out;
    }

    private static JSONObject base(Context c, PackageInfo own, PackageInfo neu, String file) throws Exception {
        JSONObject o = new JSONObject().put("from_code", verCode(own)).put("from_name", String.valueOf(own.versionName));
        if (neu != null) o.put("to_code", verCode(neu)).put("to_name", String.valueOf(neu.versionName));
        if (file != null) o.put("file", file);
        return o;
    }

    // ---------- 入口：Ctl install_update ----------

    /** arg = update/ 目录下的文件名（只要名字，不能带路径）；空 = 目录里最新的 .apk。返回给电脑的 JSON：ok、state、reason、from_*、to_*。 */
    static JSONObject install(Context c, String arg) throws Exception { return install(c, arg, silentAllowed(c)); }

    /** silent=true：请求系统不弹确认（系统认才免确认；不认会发通知，有的系统直接拒绝，见 onInstallStatus）；false：普通方式，系统要主人点确认时发通知。 */
    static synchronized JSONObject install(Context c, String arg, boolean silent) throws Exception {
        PackageManager pm = c.getPackageManager();
        int sigFlags = android.os.Build.VERSION.SDK_INT >= 28 ? PackageManager.GET_SIGNING_CERTIFICATES : PackageManager.GET_SIGNATURES;
        PackageInfo own = pm.getPackageInfo(c.getPackageName(), sigFlags);
        File dir = Store.dir(c, DIR);
        String name = arg == null ? "" : arg.trim();

        // 1. 文件必须直接在 update/ 里
        File src = null;
        String bad = null;
        if (name.isEmpty()) {
            File[] fs = dir.listFiles();
            if (fs != null) for (File f : fs) if (f.isFile() && f.getName().endsWith(".apk") && (src == null || f.lastModified() > src.lastModified())) src = f;
            if (src == null) bad = "update/ 目录里没有 .apk 文件";
        } else if (name.contains("/") || name.contains("\\") || name.startsWith(".") || !name.endsWith(".apk")) {
            bad = "文件名只能是 update/ 下的 xxx.apk，不能带路径：" + name;
        } else {
            src = new File(dir, name);
        }
        if (bad == null) {
            File canonDir = dir.getCanonicalFile();
            File canon = src.getCanonicalFile();
            if (!src.isFile()) bad = "找不到 update/" + src.getName();
            else if (!canonDir.equals(canon.getParentFile()) || !canon.getName().equals(src.getName())) bad = "文件不在自己的 update/ 目录里（或是指到别处的链接）";
            else if (canon.length() <= 0 || canon.length() > MAX_BYTES) bad = "文件大小不对：" + canon.length() + " 字节";
            else src = canon;
        }
        if (bad != null) return reject(c, base(c, own, null, name), bad);

        // 2. 复制到私有目录，之后只用这一份
        File priv = new File(c.getFilesDir(), "update");
        priv.mkdirs();
        File copy = new File(priv, "pending.apk");
        copyFile(src, copy);

        // 3. 核对包名、版本、签名（getPackageArchiveInfo 会校验 apk 自带的签名）
        PackageInfo neu = pm.getPackageArchiveInfo(copy.getAbsolutePath(), sigFlags);
        if (neu == null) return reject(c, base(c, own, null, src.getName()), "不是能解析的 apk（可能没推完整，或签名校验没过）", src, copy);
        JSONObject st = base(c, own, neu, src.getName());
        if (!c.getPackageName().equals(neu.packageName)) return reject(c, st, "包名不对：" + neu.packageName, src, copy);
        if (verCode(neu) <= verCode(own))
            return reject(c, st, "版本不比现在高（现在 " + own.versionName + "/" + verCode(own) + "，文件 " + neu.versionName + "/" + verCode(neu) + "）", src, copy);
        Set<String> mine = signersOf(own), theirs = signersOf(neu);
        if (mine.isEmpty() || theirs.isEmpty() || !mine.equals(theirs)) return reject(c, st, "签名和现在装的不一致，不装", src, copy);

        // 4. 交给系统安装接口
        PackageInstaller inst = pm.getPackageInstaller();
        for (PackageInstaller.SessionInfo si : inst.getMySessions()) {      // 上一次没完成的（用户没点确认）先作废，免得堆着
            try { inst.abandonSession(si.getSessionId()); } catch (Throwable ignored) { }
        }
        cancelNotification(c);
        PackageInstaller.SessionParams sp = new PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL);
        sp.setAppPackageName(c.getPackageName());
        sp.setSize(copy.length());
        boolean askSilent = silent && android.os.Build.VERSION.SDK_INT >= 31;
        if (askSilent) sp.setRequireUserAction(PackageInstaller.SessionParams.USER_ACTION_NOT_REQUIRED);   // 系统认才不弹确认；不认就走 UpdResult 发通知
        int id = inst.createSession(sp);
        PackageInstaller.Session s = inst.openSession(id);
        try {
            try (InputStream in = new FileInputStream(copy); OutputStream out = s.openWrite("base.apk", 0, copy.length())) {
                byte[] buf = new byte[64 * 1024];
                int n;
                while ((n = in.read(buf)) > 0) out.write(buf, 0, n);
                s.fsync(out);
            }
            Intent it = new Intent(c, UpdResult.class).setAction(actionResult(c));
            int piFlags = (android.os.Build.VERSION.SDK_INT >= 31 ? PendingIntent.FLAG_MUTABLE : 0) | PendingIntent.FLAG_UPDATE_CURRENT;
            PendingIntent pi = PendingIntent.getBroadcast(c, id, it, piFlags);   // 系统要往里塞结果，所以可变
            st.put("state", "installing").put("session", id).put("silent_asked", askSilent);
            writeState(c, st);
            s.commit(pi.getIntentSender());
        } catch (Throwable t) {
            try { s.abandon(); } catch (Throwable ignored) { }
            JSONObject f = st.put("state", "failed").put("reason", "交给系统安装失败：" + t);
            writeState(c, f);
            cleanFiles(c, src, copy);
            return new JSONObject(f.toString()).put("ok", false).put("error", f.optString("reason"));
        } finally {
            s.close();
        }
        cleanFiles(c, src, copy);     // 系统那边已有自己的一份了
        return new JSONObject(st.toString()).put("ok", true).put("note", "已交给系统安装；结果看 update_status（要点确认时会发通知）");
    }

    private static JSONObject reject(Context c, JSONObject st, String why, File... clean) throws Exception {
        st.put("state", "rejected").put("reason", why);
        writeState(c, st);
        cleanFiles(c, clean);
        return new JSONObject(st.toString()).put("ok", false).put("error", why);
    }

    private static void cleanFiles(Context c, File... fs) {
        for (File f : fs) if (f != null) try { f.delete(); } catch (Throwable ignored) { }
        try { new File(c.getFilesDir(), "update/pending.apk").delete(); } catch (Throwable ignored) { }
    }

    private static void copyFile(File from, File to) throws Exception {
        try (InputStream in = new FileInputStream(from); OutputStream out = new FileOutputStream(to)) {
            byte[] buf = new byte[64 * 1024];
            long total = 0;
            int n;
            while ((n = in.read(buf)) > 0) {
                total += n;
                if (total > MAX_BYTES) throw new IllegalStateException("文件超过 " + MAX_BYTES + " 字节");
                out.write(buf, 0, n);
            }
        }
    }

    /** 当前签名证书的 SHA-256 集合（不含轮换历史；多签名者就是多个）。 */
    static Set<String> signers(SigningInfo si) {
        Set<String> out = new TreeSet<>();
        if (android.os.Build.VERSION.SDK_INT < 28 || si == null) return out;
        try {
            Signature[] sg = si.getApkContentsSigners();
            if (sg == null) return out;
            for (Signature g : sg) {
                byte[] d = MessageDigest.getInstance("SHA-256").digest(g.toByteArray());
                StringBuilder b = new StringBuilder();
                for (byte x : d) b.append(String.format("%02x", x));
                out.add(b.toString());
            }
        } catch (Throwable ignored) { }
        return out;
    }

    // ---------- 系统回调（UpdResult 调）----------

    static void onInstallStatus(Context c, Intent i) {
        int status = i.getIntExtra(PackageInstaller.EXTRA_STATUS, -999);
        String msg = i.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE);
        try {
            JSONObject st = readState(c);
            if (st == null) st = new JSONObject();
            int sid = i.getIntExtra(PackageInstaller.EXTRA_SESSION_ID, -1);
            if (sid != -1 && st.has("session") && st.optInt("session", sid) != sid) {      // 旧会话（被新的顶掉、被作废）迟到的回报：不是当前这次的，不能改当前状态
                Store.log(c, "更新：忽略旧会话 " + sid + " 的回报（当前 " + st.optInt("session") + "）状态 " + status);
                return;
            }
            switch (status) {
                case PackageInstaller.STATUS_PENDING_USER_ACTION: {
                    @SuppressWarnings("deprecation")
                    Intent confirm = i.getParcelableExtra(Intent.EXTRA_INTENT);
                    st.put("state", "pending_user").put("reason", "系统要主人点一下确认").put("status", status);
                    writeState(c, st);
                    if (confirm != null) notifyPending(c, confirm, st.optString("to_name"));
                    break;
                }
                case PackageInstaller.STATUS_SUCCESS:
                    cancelNotification(c);
                    st.put("state", "installed").put("status", status).remove("reason");
                    writeState(c, st);
                    break;
                default:
                    cancelNotification(c);
                    boolean wasWaitingForTap = "pending_user".equals(st.optString("state"));          // 确认框已经摆给主人看过，之后的失败是他点了取消，不是系统拒绝
                    boolean refusedSilent = status == PackageInstaller.STATUS_FAILURE_ABORTED && st.optBoolean("silent_asked") && "installing".equals(st.optString("state"));
                    st.put("state", "failed").put("status", status).put("reason", "系统安装失败（" + status + "）：" + (msg == null ? "" : msg));
                    if (wasWaitingForTap) st.put("declined", true);
                    if (refusedSilent) forbidSilent(c, msg == null ? "ABORTED" : msg);                  // 请求免确认、还没摆确认框就被系统直接拒绝：记住，下次不再请求
                    writeState(c, st);
                    break;
            }
        } catch (Throwable t) {
            Store.log(c, "更新结果处理失败 " + t);
        }
    }

    private static void notifyPending(Context c, Intent confirm, String toName) {
        try {
            NotificationManager nm = c.getSystemService(NotificationManager.class);
            if (nm.getNotificationChannel(CH_UPDATE) == null) nm.createNotificationChannel(new NotificationChannel(CH_UPDATE, "Daily Pilot更新", NotificationManager.IMPORTANCE_HIGH));
            confirm.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            PendingIntent go = PendingIntent.getActivity(c, 7, confirm, PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
            String text = "点一下，系统会问是否更新" + (toName == null || toName.isEmpty() ? "" : "到 " + toName) + "，选「更新」就行。";
            Notification n = new Notification.Builder(c, CH_UPDATE).setContentTitle("Daily Pilot新版已准备好，点一下安装").setContentText(text)
                    .setStyle(new Notification.BigTextStyle().bigText(text)).setSmallIcon(Notifs.statIcon(c))
                    .setAutoCancel(true).setContentIntent(go).setCategory(Notification.CATEGORY_STATUS).build();
            nm.notify(NOTIF_ID, n);
        } catch (Throwable t) {
            Store.log(c, "更新通知发送失败 " + t);
        }
    }

    static void cancelNotification(Context c) {
        try { c.getSystemService(NotificationManager.class).cancel(NOTIF_ID); } catch (Throwable ignored) { }
    }

    // ---------- 新版起来之后（Boot 调）----------

    /** 覆盖安装后新进程第一次起来：之前是我们自己交给系统装的，装好了就记下来、撤通知、清残留。 */
    static void afterReplaced(Context c) {
        try {
            PackageInfo own = c.getPackageManager().getPackageInfo(c.getPackageName(), 0);
            JSONObject st = readState(c);
            String s = st == null ? "" : st.optString("state");
            if (("installing".equals(s) || "pending_user".equals(s)) && verCode(own) >= st.optLong("to_code", Long.MAX_VALUE)) {
                st.put("state", "installed").remove("reason");
                st.put("installed_code", verCode(own)).put("installed_name", String.valueOf(own.versionName));
                writeState(c, st);
            }
            cancelNotification(c);
            File[] fs = Store.dir(c, DIR).listFiles();       // 推过来的 apk 用完不留（目录顺手建好，等下一次推）
            if (fs != null) for (File f : fs) if (f.isFile() && f.getName().endsWith(".apk")) f.delete();
            cleanFiles(c);
        } catch (Throwable t) {
            Store.log(c, "更新收尾失败 " + t);
        }
    }

    // ---------- Ctl update_status ----------

    static JSONObject status(Context c) throws Exception {
        PackageManager pm = c.getPackageManager();
        PackageInfo own = pm.getPackageInfo(c.getPackageName(), 0);
        Store.dir(c, DIR);     // 目录要由 App 自己建：adb shell 建的目录属于 shell、没有「其他人」权限，App 进不去、读不到推来的 apk
        JSONObject r = new JSONObject().put("ok", true).put("installed_code", verCode(own)).put("installed_name", String.valueOf(own.versionName));
        r.put("can_request_installs", pm.canRequestPackageInstalls());
        try {
            if (android.os.Build.VERSION.SDK_INT >= 30) {
                InstallSourceInfo is = pm.getInstallSourceInfo(c.getPackageName());
                r.put("installer", is.getInstallingPackageName() == null ? JSONObject.NULL : is.getInstallingPackageName());
                r.put("initiating", is.getInitiatingPackageName() == null ? JSONObject.NULL : is.getInitiatingPackageName());
            }
        } catch (Throwable t) { r.put("installer_error", t.toString()); }
        r.put("sdk", Build.VERSION.SDK_INT);
        JSONObject st = readState(c);
        r.put("update", st == null ? JSONObject.NULL : st);
        r.put("silent_allowed", silentAllowed(c));
        r.put("selfupdate", SelfUpdate.readState(c));           // 手机自己查新版的状态：上次检查、最新版本、结果、失败次数、下次时间
        return r;
    }
}
