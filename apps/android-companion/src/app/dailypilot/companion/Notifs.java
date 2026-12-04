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

    /** 发一条提醒；id 相同会覆盖上一条。返回是否真的发了（静默时段且不 urgent 返回 false，调用方不要标记已发）。 */
    static boolean remind(Context c, int id, String title, String text, boolean urgent) {
        try {
            long now = System.currentTimeMillis();
            if (!urgent && quietNow(c, now)) return false;
            ensure(c);
            PendingIntent open = PendingIntent.getActivity(c, 3, new Intent(c, MainActivity.class), PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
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
