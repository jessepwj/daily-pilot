package app.dailypilot.companion;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/** 闹钟到点：叫醒服务做一轮。 */
public class Tick extends BroadcastReceiver {
    @Override public void onReceive(Context c, Intent i) {
        try {
            c.startForegroundService(new Intent(c, CamService.class).setAction("tick"));
        } catch (Throwable e) {
            Store.log(c, "Tick 拉起服务失败 " + e);
        }
    }
}
