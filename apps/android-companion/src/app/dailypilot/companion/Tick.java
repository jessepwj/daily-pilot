package app.dailypilot.companion;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/** 闹钟到点：叫醒服务做一轮。 */
public class Tick extends BroadcastReceiver {
    @Override public void onReceive(Context c, Intent i) {
        c.startForegroundService(new Intent(c, CamService.class).setAction("tick"));
    }
}
