package app.dailypilot.companion;

import android.app.PendingIntent;
import android.appwidget.AppWidgetManager;
import android.appwidget.AppWidgetProvider;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.PorterDuff;
import android.graphics.PorterDuffXfermode;
import android.graphics.Rect;
import android.graphics.RectF;
import android.widget.RemoteViews;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.File;

/**
 * 桌面小组件「今天的连环画」：左边是最新一篇里最要紧的那一幕，右边是标题、连着记了几天、还有几件事等着。点一下进连环画页。
 *
 * 内容全部来自电脑送来的 story/latest.json 和 story/assets 里的图，小组件自己不联网。
 * 什么时候重画：电脑刚送完连环画（PcBridge）；服务每轮醒来发现 latest.json 或待办单（todos.json、点击记录）变了（数据线直接推文件时没有别的信号）；
 * 系统每半小时兜底叫一次（updatePeriodMillis）。颜色跟着整个 App 的皮肤走（浅色纸面 / 全息深色）。
 */
public final class StoryWidget extends AppWidgetProvider {
    private static final int PIC = 360;          // 图片边长（像素）：桌面上够清楚，也远小于系统对小组件图片的上限
    private static volatile long applied = -1;   // 上次画的时候 latest.json 的修改时间

    @Override public void onUpdate(Context c, AppWidgetManager mgr, int[] ids) {
        try {
            if (ids == null || ids.length == 0) return;
            mgr.updateAppWidget(ids, build(c));
            applied = stamp(c);
        } catch (Throwable t) {
            Store.log(c, "桌面小组件更新失败 " + t);
        }
    }

    /** 现在就把桌面上的小组件重画一遍（没放小组件就什么都不做）。 */
    static void refresh(Context c) {
        try {
            Context app = c.getApplicationContext() != null ? c.getApplicationContext() : c;
            AppWidgetManager mgr = AppWidgetManager.getInstance(app);
            if (mgr == null) return;
            int[] ids = mgr.getAppWidgetIds(new ComponentName(app, StoryWidget.class));
            applied = stamp(app);
            if (ids == null || ids.length == 0) return;
            mgr.updateAppWidget(ids, build(app));
        } catch (Throwable t) {
            Store.log(c, "桌面小组件更新失败 " + t);
        }
    }

    /** 服务每轮醒来时顺手看一眼：连环画换了才重画，没变不花力气。 */
    static void refreshIfChanged(Context c) {
        try { if (stamp(c) != applied) refresh(c); } catch (Throwable ignored) { }
    }

    private static long stamp(Context c) {
        File f = new File(StoryView.dir(c), "latest.json");
        return (f.isFile() ? f.lastModified() : 0) * 31 + Todos.stamp(c);     // 连环画换了、待办单换了、用户点了一下，都要重画
    }

    private static int id(Context c, String name, String type) {
        return c.getResources().getIdentifier(name, type, c.getPackageName());
    }

    static RemoteViews build(Context c) {
        RemoteViews rv = new RemoteViews(c.getPackageName(), id(c, "widget_story", "layout"));
        int root = id(c, "w_root", "id"), pic = id(c, "w_pic", "id"), kicker = id(c, "w_kicker", "id"), title = id(c, "w_title", "id"), todo = id(c, "w_todo", "id");
        String skin = MeView.skinOf(c);
        boolean aurora = "aurora".equals(skin);
        boolean pop = "pop".equals(skin);
        rv.setInt(root, "setBackgroundResource", id(c, aurora ? "widget_bg_holo" : pop ? "widget_bg_pop" : "widget_bg_paper", "drawable"));
        rv.setInt(todo, "setBackgroundResource", id(c, aurora ? "widget_chip_holo" : pop ? "widget_chip_pop" : "widget_chip_paper", "drawable"));
        rv.setTextColor(kicker, aurora ? 0xFFA9B6D9 : pop ? 0xFF525252 : 0xFF5E6470);
        rv.setTextColor(title, aurora ? 0xFFFFFFFF : pop ? 0xFF111111 : 0xFF0F1115);
        rv.setTextColor(todo, aurora ? 0xFF64E8FF : pop ? 0xFF111111 : 0xFF1D4ED8);

        JSONObject info = StoryView.latestInfo(c);
        String day = StoryView.latestDay(c);
        Bitmap art = null;
        if (info == null || day == null) {
            rv.setTextViewText(kicker, "Daily Pilot");
            rv.setTextViewText(title, "第一篇还在路上");
            rv.setTextViewText(todo, "电脑整理完第一天就会出现在这里");
        } else {
            String t = info.optString("title", "").trim();
            JSONObject nums = info.optJSONObject("numbers");
            int streak = nums == null ? 0 : nums.optInt("streak", 0);
            String k = dayCn(day);
            if (info.optBoolean("demo", false)) k += " · 示例";
            else if (streak >= 2) k += " · 连着记了 " + streak + " 天";
            rv.setTextViewText(kicker, k);
            rv.setTextViewText(title, t.isEmpty() ? "新的一篇连环画画好了" : t);
            JSONArray todos = info.optJSONArray("todos");
            int open = Math.max(info.optInt("todos_open", 0), todos == null ? 0 : todos.length());
            int mine = Todos.openCount(c);       // 新版电脑端送了完整的待办单：只数还要自己做的，加上手机上点过、电脑还没应用的
            if (mine >= 0) open = mine;
            int done = nums == null ? 0 : nums.optInt("done", 0);
            // 「都办完了」只在真的勾掉过事的时候说：从没记过待办（或待办记在别处）时，这句话是假的
            rv.setTextViewText(todo, open > 0 ? "还有 " + open + " 件事等着" : done > 0 ? "答应的事都办完了" : "点开看看这一天");
            art = Notifs.storyPicture(c, info.optString("hero", ""), PIC);
            if (art == null) art = Notifs.storyPicture(c, info.optString("avatar", ""), PIC);
        }
        if (art != null) rv.setImageViewBitmap(pic, rounded(art));
        else rv.setImageViewResource(pic, id(c, "ic_launcher", "mipmap"));

        PendingIntent open = PendingIntent.getActivity(c, 6,
                new Intent(c, MainActivity.class).putExtra("tab", "story").addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP),
                PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
        rv.setOnClickPendingIntent(root, open);
        return rv;
    }

    /** 2026-12-05 → 12月5日。 */
    private static String dayCn(String day) {
        try { return Integer.parseInt(day.substring(5, 7)) + "月" + Integer.parseInt(day.substring(8, 10)) + "日"; }
        catch (Throwable t) { return day; }
    }

    /** 取正中的一块正方形，裁成圆角：小组件里的图片控件自己不会裁圆角。 */
    private static Bitmap rounded(Bitmap src) {
        Bitmap out = Bitmap.createBitmap(PIC, PIC, Bitmap.Config.ARGB_8888);
        Canvas cv = new Canvas(out);
        Paint p = new Paint(Paint.ANTI_ALIAS_FLAG | Paint.FILTER_BITMAP_FLAG);
        int w = src.getWidth(), h = src.getHeight(), side = Math.min(w, h);
        Rect from = new Rect((w - side) / 2, (h - side) / 2, (w - side) / 2 + side, (h - side) / 2 + side);
        RectF to = new RectF(0, 0, PIC, PIC);
        float r = PIC * 0.16f;
        cv.drawRoundRect(to, r, r, p);
        p.setXfermode(new PorterDuffXfermode(PorterDuff.Mode.SRC_IN));
        cv.drawBitmap(src, from, to, p);
        return out;
    }
}
