package app.dailypilot.companion;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.graphics.Bitmap;
import android.graphics.drawable.Icon;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.File;
import java.io.FileOutputStream;
import java.util.ArrayList;
import java.util.Calendar;
import java.util.Collections;
import java.util.Comparator;
import java.util.List;

/**
 * 早上的提醒（mod_morning，默认开）：还有答应过、没办完的事时，每天早上发一条通知。
 * 先列「看着已经办完了」的（通知上有「都办完了」按钮，点一下记下来，电脑同步后从单子上拿掉），再列还要做的（期限近的在前，期限一样新记的在前）；
 * 不列在等别人的和交给 AI 的；标题的件数只数还要做的。
 *
 * 这张单子是电脑整理时记下、送到手机的：新版是 story/todos.json（完整的单子，加上手机上点过、电脑还没应用的点击，见 Todos）；
 * 老电脑端只送 story/latest.json 的 todos，那就照老样子把记得最早的几件列出来。手机不联网、不判断哪件做完了。
 *
 * 规则：
 *   - 时间：mod_morning_cfg.at（HH:MM，缺省 08:30）之后的三个小时里，服务哪一轮醒来先碰上就发；过了这段就算了，不在下午补。
 *     到点之前会请服务在那一刻醒一次（wantNext），不用等它本来的节奏碰巧赶上。
 *   - 一天只发一次（状态存 files/morning_state.json，重启不重复）。
 *   - 单子是空的、还是示例内容、或者电脑已经四天以上没送过新内容（单子多半不准了），都不发。
 *   - 配了静默时段（mod_alerts_cfg.quiet_start / quiet_end）就等静默结束再发；整个时段都被静默盖住也不会丢，
 *     静默一结束就补上（最晚到下午三点）。
 *   - 手机上把通知或者「待办提醒」这一类关掉了：不算发过，原因写进 health 的 last_skip；电脑端 `phone ctl morning` 当场试发一次，也会把原因说出来。
 * 通知走单独的渠道「待办提醒」（dp_todo），想关可以只关它；点开到「我的」页，那里有完整的单子。
 * 锁屏上：系统设成「隐藏敏感内容」时只显示还有几件，不显示是哪几件。
 */
final class Morning implements Mod {
    static final int ID = 7402;
    static final String CH = "dp_todo";
    private static final int WINDOW_MIN = 180;
    private static final long STALE_MS = 4L * 24 * 3600_000L;
    private static final int SHOW = 4;                         // 还要做的，通知里最多列几件
    private static final int SHOW_MAYBE = 6;                   // 看着已经办完了的，通知里最多列几件（超过就不加「都办完了」按钮）

    private static final int LATEST_MIN = 15 * 60;            // 被静默挡住的，最晚补到下午三点

    private Context app;
    private volatile boolean started;
    private volatile int atMin = 8 * 60 + 30;
    private volatile String lastDay = "";
    private long lastSentAt;
    private int lastCount;
    private String lastSkip = "";
    private String heldDay = "";                               // 这一天的提醒被静默时段挡住过：静默一结束就补

    @Override public String name() { return "morning"; }

    @Override public boolean defaultOn() { return true; }

    @Override public void start(Context ctx, Cfg cfg) {
        app = ctx.getApplicationContext() != null ? ctx.getApplicationContext() : ctx;
        started = true;
        try { int at = hm(cfg.modCfg("morning").optString("at", "08:30")); if (at >= 0) atMin = at; } catch (Throwable ignored) { }
        try {
            JSONObject o = ConfigWatch.readObj(stateFile(app));
            if (o != null) { lastDay = o.optString("day", ""); lastSentAt = o.optLong("sent_at", 0); lastCount = o.optInt("count", 0); }
        } catch (Throwable ignored) { }
    }

    @Override public void stop() { started = false; }

    /** 今天还没发、也还没到点：请服务在到点那一刻醒一次。进了时段以后跟着服务本来的节奏（几分钟一轮）就够了。 */
    @Override public long wantNext(long now) {
        if (!started || Store.day(now).equals(lastDay)) return 0;
        Calendar cal = Calendar.getInstance();
        cal.setTimeInMillis(now);
        if (cal.get(Calendar.HOUR_OF_DAY) * 60 + cal.get(Calendar.MINUTE) >= atMin) return 0;
        cal.set(Calendar.HOUR_OF_DAY, atMin / 60);
        cal.set(Calendar.MINUTE, atMin % 60);
        cal.set(Calendar.SECOND, 5);
        cal.set(Calendar.MILLISECOND, 0);
        return cal.getTimeInMillis();
    }

    @Override public void tick(Context ctx, Cfg cfg, long now) {
        if (!started || app == null) return;
        String day = Store.day(now);
        if (day.equals(lastDay)) return;                      // 今天已经提醒过
        int at = hm(cfg.modCfg("morning").optString("at", "08:30"));
        if (at < 0) at = 8 * 60 + 30;
        atMin = at;
        Calendar cal = Calendar.getInstance();
        cal.setTimeInMillis(now);
        int m = cal.get(Calendar.HOUR_OF_DAY) * 60 + cal.get(Calendar.MINUTE);
        boolean inWindow = m >= at && m < at + WINDOW_MIN;
        boolean catchUp = day.equals(heldDay) && m >= at && m < Math.max(at + WINDOW_MIN, LATEST_MIN);   // 被静默挡过：静默结束就补
        if (!inWindow && !catchUp) return;
        if (Notifs.quietNow(app, now)) { lastSkip = "静默时段里，等静默结束再提醒"; heldDay = day; return; }
        JSONObject r = send(app, now, false);
        lastSkip = r.optString("skipped", "");
        if (r.optBoolean("sent", false)) {
            lastDay = day;
            lastSentAt = now;
            lastCount = r.optInt("count", 0);
            save();
        }
    }

    @Override public JSONObject health() {
        JSONObject h = new JSONObject();
        try {
            h.put("last_day", lastDay).put("last_sent_at", lastSentAt).put("last_count", lastCount);
            if (!lastSkip.isEmpty()) h.put("last_skip", lastSkip);
        } catch (Throwable ignored) { }
        return h;
    }

    /** 现在就发一次（电脑端 `phone ctl morning` 用：装好以后可以当场演示，也用来排查「为什么没提醒」）。不看时间、不记「今天发过」。 */
    static JSONObject fireNow(Context c) {
        Context app = c.getApplicationContext() != null ? c.getApplicationContext() : c;
        return send(app, System.currentTimeMillis(), true);
    }

    /** 一条要发的提醒：标题、折叠时的一行、展开后的全文、锁屏上看到的版本，以及「都办完了」按钮要对哪几件事写 done（没有就不加按钮）。 */
    private static final class Msg {
        String title = "", line = "", big = "", lockTitle = "", lockText = "解锁后看是哪几件";
        int count;                               // 标题里的件数：只数还要做的
        int maybe;                               // 看着已经办完了的件数
        List<String> doneIds = new ArrayList<>();
    }

    /** 发通知。返回 {sent, count} 或 {sent:false, skipped:"为什么没发"}。force=true 时示例内容和旧单子也照发（演示用）。 */
    private static JSONObject send(Context app, long now, boolean force) {
        JSONObject out = new JSONObject();
        try {
            out.put("ok", true).put("sent", false);
            JSONObject info = StoryView.latestInfo(app);
            JSONObject todo = Todos.load(app);       // 新版电脑端送的完整待办单（story/todos.json）；没有就用 latest.json 里老的那份
            if (info == null && todo == null) return out.put("skipped", "电脑还没送过连环画和待办");
            if (!force && info != null && info.optBoolean("demo", false)) return out.put("skipped", "手机上现在是示例内容");
            Msg m;
            if (todo != null) {
                long got = Todos.todosFile(app).lastModified();
                if (!force && (got <= 0 || now - got > STALE_MS)) return out.put("skipped", "电脑四天以上没送过新内容，这张单子可能不准了");
                m = fromTodos(app, now, todo);
            } else {
                long updated = info.optLong("updated", 0);
                if (!force && (updated <= 0 || now - updated > STALE_MS)) return out.put("skipped", "电脑四天以上没送过新内容，这张单子可能不准了");
                m = fromLegacy(now, info, updated);
            }
            if (m == null) return out.put("skipped", "没有没办完的事");

            NotificationManager nm = app.getSystemService(NotificationManager.class);
            if (nm.getNotificationChannel(CH) == null) nm.createNotificationChannel(new NotificationChannel(CH, "待办提醒", NotificationManager.IMPORTANCE_DEFAULT));
            // 通知被关掉了就发不出去：不算发过，把原因说清楚（`phone ctl morning` 试发时会原样说出来）
            if (!nm.areNotificationsEnabled()) return out.put("skipped", "手机上把 Daily Pilot 的通知关了，提醒发不出来");
            NotificationChannel ch = nm.getNotificationChannel(CH);
            if (ch != null && ch.getImportance() == NotificationManager.IMPORTANCE_NONE) return out.put("skipped", "手机上把「待办提醒」这一类通知关了");
            PendingIntent open = openIntent(app);
            // 锁屏上：系统设成「隐藏敏感内容」时显示这一版，只说还有几件，不说是哪几件
            Notification onLock = new Notification.Builder(app, CH).setContentTitle(m.lockTitle).setContentText(m.lockText)
                    .setSmallIcon(Notifs.statIcon(app)).setShowWhen(true).setWhen(now).build();
            Notification.Builder b = new Notification.Builder(app, CH).setContentTitle(m.title).setContentText(m.line)
                    .setStyle(new Notification.BigTextStyle().bigText(m.big)).setSmallIcon(Notifs.statIcon(app))
                    .setVisibility(Notification.VISIBILITY_PRIVATE).setPublicVersion(onLock)
                    .setAutoCancel(true).setContentIntent(open).setShowWhen(true).setWhen(now);
            if (!m.doneIds.isEmpty()) {              // 「都办完了」：对列在通知里的这几件写 done，点了就记下，不用打开 App
                Intent bi = new Intent(app, TodoAct.class).setAction(TodoAct.ACT_DONE_ALL).putExtra("ids", m.doneIds.toArray(new String[0]));
                PendingIntent pi = PendingIntent.getBroadcast(app, 8, bi, PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
                b.addAction(new Notification.Action.Builder(Icon.createWithResource(app, Notifs.statIcon(app)), m.doneIds.size() == 1 ? "办完了" : "都办完了", pi).build());
            }
            Bitmap face = Notifs.storyPicture(app, info == null ? "" : info.optString("avatar", ""), 256);   // 主角的小头像：一眼认得出是谁在提醒
            if (face != null) b.setLargeIcon(face);
            nm.notify(ID, b.build());
            Timeline.add(app, "app", "remind", new JSONObject().put("id", ID).put("title", m.title).put("text", m.line));
            return out.put("sent", true).put("count", m.count).put("maybe", m.maybe).put("title", m.title).put("text", m.big);
        } catch (Throwable t) {
            Store.log(app, "早上的提醒没发出去 " + t);
            try { out.put("skipped", "出错：" + t); } catch (Throwable ignored) { }
            return out;
        }
    }

    /** 点开通知：简洁模式到「我的」页，专业模式到连环画页。 */
    static PendingIntent openIntent(Context app) {
        boolean pro = false;
        try { JSONObject cm = ConfigWatch.readConfig(app); pro = cm != null && "pro".equals(cm.optString("ui_mode", "simple")); } catch (Throwable ignored) { }
        return PendingIntent.getActivity(app, 5,
                new Intent(app, MainActivity.class).putExtra("tab", pro ? "story" : "status").addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP),
                PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
    }

    /**
     * 新版单子：先列看着已经办完了的（通知上有「都办完了」），再列还要做的（期限近的在前，期限一样新记的在前）；
     * 不列在等别人的和交给 AI 的；标题的件数只数还要做的。手机上点过、电脑还没应用的点击已经算进去了。
     * 「都办完了」只在这些事都列在通知里的时候才加：它对列出来的每一件写 done，不能碰看不见的。
     */
    private static Msg fromTodos(Context app, long now, JSONObject todo) {
        Todos.View v = Todos.view(app, todo);
        int open = v.open.size(), maybe = v.maybe.size();
        if (open == 0 && maybe == 0) return null;
        Msg m = new Msg();
        m.count = open;
        m.maybe = maybe;
        StringBuilder big = new StringBuilder();
        if (maybe > 0) {
            big.append(maybe == 1 ? "看着已经办完了：" : "看着已经办完了的 " + maybe + " 件：");
            for (int i = 0; i < maybe && i < SHOW_MAYBE; i++) {
                JSONObject t = v.maybe.get(i);
                big.append("\n· ").append(Todos.str(t, "text").trim());
                if (t.optBoolean("money_or_promise", false)) big.append("（钱或答应过的事，打开 App 逐条点）");
            }
            if (maybe <= SHOW_MAYBE) {
                // 钱或答应过别人的事要用户逐条点，不跟着通知上的按钮一起记
                for (JSONObject t : v.maybe) if (!t.optBoolean("money_or_promise", false)) m.doneIds.add(Todos.str(t, "id"));
                int n = m.doneIds.size();
                if (n > 0) big.append(n == 1 ? (n == maybe ? "\n对的话，点下面的「办完了」。" : "\n另一件对的话，点下面的「办完了」。")
                                             : (n == maybe ? "\n对的话，点下面的「都办完了」。" : "\n其余 " + n + " 件对的话，点下面的「都办完了」。"));
            } else {
                big.append("\n另外还有 ").append(maybe - SHOW_MAYBE).append(" 件，点开逐条看。");
            }
        }
        if (open > 0) {
            if (maybe > 0) big.append("\n\n还要做：");       // 两样都有时分两段；只有还要做的就直接列
            for (int i = 0; i < open && i < SHOW; i++) {
                JSONObject t = v.open.get(i);
                if (big.length() > 0) big.append('\n');
                big.append("· ").append(Todos.str(t, "text").trim());
                String due = Todos.dueWord(Todos.str(t, "due"), now);
                int age = Todos.daysAgo(Todos.str(t, "day"), now);
                if (!due.isEmpty()) big.append("（").append(due).append("）");
                else if (age != Integer.MIN_VALUE && age >= 1) big.append(age == 1 ? "（昨天记的）" : "（" + age + " 天前记的）");
            }
            if (open > SHOW) big.append("\n另外还有 ").append(open - SHOW).append(" 件，点开看全部。");
        }
        m.big = big.toString();
        String hello = hello(now);
        String first = Todos.str(open > 0 ? v.open.get(0) : v.maybe.get(0), "text").trim();
        if (open > 0) {
            m.title = hello + "，还有 " + open + " 件事等着你";
            m.lockTitle = "还有 " + open + " 件事等着你";
            m.line = maybe > 0 ? maybe + " 件看着已经办完了，" + open + " 件还要做" : (open > 1 ? first + " 等 " + open + " 件" : first);
        } else {
            m.title = hello + "，有 " + maybe + " 件事看着已经办完了";
            m.lockTitle = "有 " + maybe + " 件事等你确认";
            m.line = maybe > 1 ? first + " 等 " + maybe + " 件" : first;
        }
        return m;
    }

    /** 老电脑端（没送 todos.json）：照老样子，记得最早的排前面。 */
    private static Msg fromLegacy(long now, JSONObject info, long updated) {
        JSONArray todos = info.optJSONArray("todos");
        List<JSONObject> list = new ArrayList<>();
        if (todos != null) for (int i = 0; i < todos.length(); i++) {
            JSONObject t = todos.optJSONObject(i);
            if (t != null && !t.optString("text", "").trim().isEmpty()) list.add(t);
        }
        if (list.isEmpty()) return null;
        // 单子记下之后又过了几天：按送来的那天算的「几天前」要往后挪
        final int drift = updated > 0 ? (int) Math.max(0, daysBetween(updated, now)) : 0;
        Collections.sort(list, new Comparator<JSONObject>() {   // 记得最早的排前面：最容易忘的就是它们
            @Override public int compare(JSONObject a, JSONObject b) { return b.optInt("age_days", 0) - a.optInt("age_days", 0); }
        });
        int total = Math.max(list.size(), info.optInt("todos_open", 0));
        StringBuilder big = new StringBuilder();
        for (int i = 0; i < list.size() && i < SHOW; i++) {
            JSONObject t = list.get(i);
            int age = t.optInt("age_days", 0) + drift;
            if (big.length() > 0) big.append('\n');
            big.append("· ").append(t.optString("text", "").trim());
            if (age >= 1) big.append(age == 1 ? "（昨天记的）" : "（" + age + " 天前记的）");
        }
        int more = total - Math.min(list.size(), SHOW);
        if (more > 0) big.append("\n另外还有 ").append(more).append(" 件，点开看全部。");
        Msg m = new Msg();
        m.count = total;
        m.big = big.toString();
        m.title = hello(now) + "，还有 " + total + " 件事等着你";             // 提醒时间可以改到别的钟点，问候跟着走
        m.lockTitle = "还有 " + total + " 件事等着你";
        String first = list.get(0).optString("text", "").trim();
        m.line = total > 1 ? first + " 等 " + total + " 件" : first;
        return m;
    }

    private static String hello(long now) {
        Calendar clock = Calendar.getInstance();
        clock.setTimeInMillis(now);
        int hour = clock.get(Calendar.HOUR_OF_DAY);
        return hour < 5 ? "夜深了" : hour < 11 ? "早上好" : hour < 13 ? "中午好" : hour < 18 ? "下午好" : "晚上好";
    }

    private static long daysBetween(long from, long to) {
        Calendar a = Calendar.getInstance(), b = Calendar.getInstance();
        a.setTimeInMillis(from);
        b.setTimeInMillis(to);
        for (Calendar c : new Calendar[]{a, b}) { c.set(Calendar.HOUR_OF_DAY, 12); c.set(Calendar.MINUTE, 0); c.set(Calendar.SECOND, 0); c.set(Calendar.MILLISECOND, 0); }
        return Math.round((b.getTimeInMillis() - a.getTimeInMillis()) / 86_400_000.0);
    }

    private static int hm(String s) {
        try {
            String[] p = s.split(":");
            int h = Integer.parseInt(p[0].trim()), m = Integer.parseInt(p[1].trim());
            return h >= 0 && h <= 23 && m >= 0 && m <= 59 ? h * 60 + m : -1;      // 写错了（比如 25:99）就当没写，用缺省的 08:30
        } catch (Exception e) { return -1; }
    }

    private static File stateFile(Context c) { return new File(Store.root(c), "morning_state.json"); }

    private void save() {
        try {
            JSONObject o = new JSONObject().put("day", lastDay).put("sent_at", lastSentAt).put("count", lastCount);
            File f = stateFile(app), tmp = new File(f.getPath() + ".tmp");
            try (FileOutputStream w = new FileOutputStream(tmp)) { w.write(o.toString().getBytes("UTF-8")); }
            if (!tmp.renameTo(f)) { f.delete(); tmp.renameTo(f); }
        } catch (Throwable ignored) { }
    }
}
