package app.dailypilot.companion;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;

import java.util.Calendar;

/** 提醒通知（要本人处理的事）。独立渠道 glasscam_remind（普通重要性，会响一下）；配了静默时段（mod_alerts_cfg.quiet_start / quiet_end）就在那段时间不发，最严重的（urgent）除外；缺省不静默。常驻状态通知不走这里。 */
final class Notifs {
    static final String CH_REMIND = "glasscam_remind";

    private static void ensure(Context c) {
        NotificationManager nm = c.getSystemService(NotificationManager.class);
        if (nm.getNotificationChannel(CH_REMIND) == null) nm.createNotificationChannel(new NotificationChannel(CH_REMIND, "Daily Pilot提醒", NotificationManager.IMPORTANCE_DEFAULT));
    }

    /** 通知小图标（res/drawable/ic_stat）；没有 R 类，按名字取，取不到退回系统图标。 */
    static int statIcon(Context c) {
        int id = c.getResources().getIdentifier("ic_stat", "drawable", c.getPackageName());
        return id != 0 ? id : android.R.drawable.ic_menu_camera;
    }

    /** 现在是不是静默时段：mod_alerts_cfg 的 quiet_start / quiet_end（HH:MM，可跨午夜）；没配或写错就不静默。 */
    static boolean quietNow(Context c, long now) {
        try {
            org.json.JSONObject ac = Cfg.load(c).modCfg("alerts");
            int from = hm(ac.optString("quiet_start", "")), to = hm(ac.optString("quiet_end", ""));
            if (from < 0 || to < 0 || from == to) return false;
            Calendar cal = Calendar.getInstance();
            cal.setTimeInMillis(now);
            int m = cal.get(Calendar.HOUR_OF_DAY) * 60 + cal.get(Calendar.MINUTE);
            return from < to ? (m >= from && m < to) : (m >= from || m < to);
        } catch (Throwable t) { return false; }
    }

    private static int hm(String s) {
        try { String[] p = s.split(":"); return Integer.parseInt(p[0].trim()) * 60 + Integer.parseInt(p[1].trim()); } catch (Exception e) { return -1; }
    }

    static final String CH_STORY = "dp_story";

    /** story/ 里的一张图（电脑端指给的：今天最要紧的那一幕、主角的头像），缩到大约 maxPx 以内。路径不对、文件不在、读不出来都返回 null。 */
    static android.graphics.Bitmap storyPicture(Context c, String rel, int maxPx) {
        try {
            if (rel == null || rel.isEmpty() || rel.contains("..") || !rel.startsWith("assets/")) return null;
            String low = rel.toLowerCase(java.util.Locale.US);
            if (!(low.endsWith(".webp") || low.endsWith(".png") || low.endsWith(".jpg"))) return null;
            java.io.File root = StoryView.dir(c), f = new java.io.File(root, rel);
            if (!f.isFile() || f.length() > 4L * 1024 * 1024) return null;
            if (!f.getCanonicalPath().startsWith(root.getCanonicalPath() + java.io.File.separator)) return null;
            android.graphics.BitmapFactory.Options o = new android.graphics.BitmapFactory.Options();
            o.inJustDecodeBounds = true;
            android.graphics.BitmapFactory.decodeFile(f.getPath(), o);
            if (o.outWidth <= 0 || o.outHeight <= 0) return null;
            int s = 1;
            while (Math.max(o.outWidth, o.outHeight) / s > maxPx * 2) s *= 2;
            o = new android.graphics.BitmapFactory.Options();
            o.inSampleSize = s;
            return android.graphics.BitmapFactory.decodeFile(f.getPath(), o);
        } catch (Throwable t) {
            return null;
        }
    }

    static boolean story(Context c, String title, String text) { return story(c, title, text, null); }

    /** 「今天的连环画画好了」：单独一个渠道（用户可以只关它），点开直接到连环画页；静默时段不响。pic 不为空时通知里带上今天最要紧的那一幕。 */
    static boolean story(Context c, String title, String text, android.graphics.Bitmap pic) {
        try {
            long now = System.currentTimeMillis();
            if (quietNow(c, now)) return false;
            NotificationManager nm = c.getSystemService(NotificationManager.class);
            if (nm.getNotificationChannel(CH_STORY) == null) nm.createNotificationChannel(new NotificationChannel(CH_STORY, "每日连环画", NotificationManager.IMPORTANCE_DEFAULT));
            PendingIntent open = PendingIntent.getActivity(c, 4, new Intent(c, MainActivity.class).putExtra("tab", "story").addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP),
                    PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
            // 锁屏上：系统设成「隐藏敏感内容」时只说画好了，不露今天的标题和画面
            Notification onLock = new Notification.Builder(c, CH_STORY).setContentTitle(title).setContentText("解锁后打开看看")
                    .setSmallIcon(statIcon(c)).setShowWhen(true).setWhen(now).build();
            Notification.Builder b = new Notification.Builder(c, CH_STORY).setContentTitle(title).setContentText(text)
                    .setVisibility(Notification.VISIBILITY_PRIVATE).setPublicVersion(onLock)
                    .setSmallIcon(statIcon(c)).setAutoCancel(true).setContentIntent(open).setShowWhen(true).setWhen(now);
            if (pic != null) b.setLargeIcon(pic).setStyle(new Notification.BigPictureStyle().bigPicture(pic).bigLargeIcon((android.graphics.Bitmap) null).setSummaryText(text));
            else b.setStyle(new Notification.BigTextStyle().bigText(text));
            nm.notify(7401, b.build());
            return true;
        } catch (Throwable t) {
            Store.log(c, "连环画通知失败 " + t);
            return false;
        }
    }

    /** 发一条提醒；id 相同会覆盖上一条。返回是否真的发了（静默时段且不 urgent 返回 false，调用方不要标记已发）。 */
    static boolean remind(Context c, int id, String title, String text, boolean urgent) {
        return remind(c, id, title, text, urgent, new Intent(c, MainActivity.class));
    }

    static boolean remind(Context c, int id, String title, String text, boolean urgent, Intent to) {
        try {
            long now = System.currentTimeMillis();
            if (!urgent && quietNow(c, now)) return false;
            ensure(c);
            PendingIntent open = PendingIntent.getActivity(c, 100 + id, to, PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
            Notification n = new Notification.Builder(c, CH_REMIND).setContentTitle(title).setContentText(text)
                    .setStyle(new Notification.BigTextStyle().bigText(text)).setSmallIcon(statIcon(c))
                    .setAutoCancel(true).setContentIntent(open).setShowWhen(true).setWhen(now).build();
            c.getSystemService(NotificationManager.class).notify(id, n);
            Timeline.add(c, "app", "remind", new org.json.JSONObject().put("id", id).put("title", title).put("text", text));
            return true;
        } catch (Throwable t) {
            Store.log(c, "提醒通知失败 " + t);
            return false;
        }
    }
}
