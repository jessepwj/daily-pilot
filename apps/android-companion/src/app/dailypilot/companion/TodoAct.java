package app.dailypilot.companion;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

import org.json.JSONObject;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashSet;
import java.util.List;
import java.util.Set;

/**
 * 早上提醒通知上的「都办完了」按钮（清单里 exported=false，只收自己发出去的那条 PendingIntent）。
 * 点一下：对通知里列出的、现在还在「看着已经办完了」里的事记一次 done（src 写 notif），然后把通知换成一句确认，几秒后自己消失。
 * 记下的点击留在 files/todo/marks.jsonl 里，电脑下次来取时应用；手机上的「我的」页、小组件马上按点过的样子显示。
 */
public class TodoAct extends BroadcastReceiver {
    static final String ACT_DONE_ALL = "app.dailypilot.companion.TODO_DONE_ALL";

    @Override public void onReceive(Context c, Intent i) {
        if (i == null || !ACT_DONE_ALL.equals(i.getAction())) return;
        final Context app = c.getApplicationContext() != null ? c.getApplicationContext() : c;
        final String[] ids = i.getStringArrayExtra("ids");
        final PendingResult pr = goAsync();        // 等文件锁、写盘、重画小组件，都不放在主线程上
        new Thread(new Runnable() { @Override public void run() {
            try { handle(app, ids); } finally { pr.finish(); }
        } }, "todo-act").start();
    }

    private static void handle(Context app, String[] ids) {
        try {
            List<String> list = new ArrayList<>(ids == null ? new ArrayList<String>() : Arrays.asList(ids));
            int asked = list.size();
            // 通知可能是几个小时前发的：这期间在 App 里点过「还没」、或电脑已经把它收了，就不能再替用户点一次 done。只对现在还在「看着已经办完了」里的写
            JSONObject todo = Todos.load(app);
            if (todo != null) {
                Set<String> still = new HashSet<>();
                for (JSONObject m : Todos.view(app, todo).maybe) still.add(Todos.str(m, "id"));
                list.retainAll(still);
            }
            List<String> marks = list.isEmpty() ? null : Todos.markAll(app, list, "done", "notif");
            Todos.afterMark(app);
            confirm(app, marks == null ? 0 : marks.size(), asked > 0 && list.isEmpty());
        } catch (Throwable t) {
            Store.log(app, "通知上的「都办完了」没处理好 " + t);
        }
    }

    /** 把早上的提醒换成一句确认：记下了几件、还剩几件要做。没记下来也要说，不让用户以为点成了。 */
    private static void confirm(Context app, int n, boolean handled) {
        NotificationManager nm = app.getSystemService(NotificationManager.class);
        if (nm == null) return;
        if (nm.getNotificationChannel(Morning.CH) == null) nm.createNotificationChannel(new NotificationChannel(Morning.CH, "待办提醒", NotificationManager.IMPORTANCE_DEFAULT));
        int left = Todos.openCount(app);
        String title, text;
        if (n > 0) {
            title = n == 1 ? "记下了：办完了" : "记下了：" + n + " 件都办完了";
            text = "电脑同步后，会从单子上拿掉。" + (left > 0 ? "还有 " + left + " 件事要做，点开看。" : "单子上没有别的要做的事了。");
        } else if (handled) {
            title = "这几件已经处理过了";
            text = "不用再点了。" + (left > 0 ? "还有 " + left + " 件事要做，点开看。" : "");
        } else {
            title = "没记上，请打开 Daily Pilot 再点一下";
            text = "在「我的」页能看到这几件事，逐条点「办完了」。";
        }
        PendingIntent open = Morning.openIntent(app);
        Notification.Builder b = new Notification.Builder(app, Morning.CH).setContentTitle(title).setContentText(text)
                .setStyle(new Notification.BigTextStyle().bigText(text)).setSmallIcon(Notifs.statIcon(app))
                .setVisibility(Notification.VISIBILITY_PRIVATE).setAutoCancel(true).setContentIntent(open)
                .setOnlyAlertOnce(true).setTimeoutAfter(8000).setShowWhen(true).setWhen(System.currentTimeMillis());
        nm.notify(Morning.ID, b.build());
    }
}
