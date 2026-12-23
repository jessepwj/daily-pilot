package app.dailypilot.companion;

import android.app.Activity;
import android.app.NotificationManager;
import android.content.Intent;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;

/**
 * 录音自愈的「亮屏拉起」入口：灭屏 / 锁屏时 Android 不给后台开麦克风前台服务，只有应用处在可见状态才行。
 * 这个全透明的 Activity 由全屏通知（或 SAW 直接启动）拉起，设置了锁屏上方显示 + 点亮屏幕；onCreate 里立刻启动录音服务
 * （此时进程是 TOP，符合开麦条件），服务起来后自己关掉。屏幕几秒后按系统超时自动熄灭。
 */
public class RecWakeActivity extends Activity {
    static volatile long shownMs = 0;   // 上次露面的时刻，见 Rec.wakeViaActivity

    @Override protected void onCreate(Bundle b) {
        super.onCreate(b);
        shownMs = System.currentTimeMillis();
        try { setShowWhenLocked(true); setTurnScreenOn(true); } catch (Throwable ignored) { }
        try { ((NotificationManager) getSystemService(NOTIFICATION_SERVICE)).cancel(Rec.WAKE_NOTIF_ID); } catch (Throwable ignored) { }
        try {
            startForegroundService(new Intent(this, RecService.class).putExtra("why", getIntent() == null ? "wake" : String.valueOf(getIntent().getStringExtra("why"))));
            Store.log(this, "rec 亮屏 Activity 已请求启动服务");
        } catch (Throwable t) {
            Store.log(this, "rec 亮屏 Activity 启动服务失败 " + t);
            Rec.noteStartError("activity: " + t);
        }
        final Handler h = new Handler(Looper.getMainLooper());
        final long t0 = System.currentTimeMillis();
        h.postDelayed(new Runnable() {
            @Override public void run() {
                // 服务已经起来（或超过 8 秒）就收工
                if (RecService.inst != null || System.currentTimeMillis() - t0 > 8000) { finishAndRemoveTask(); return; }
                h.postDelayed(this, 300);
            }
        }, 1200);
    }
}
