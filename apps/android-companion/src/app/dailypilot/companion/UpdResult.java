package app.dailypilot.companion;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/** 系统安装接口回报自更新的结果（清单里 exported=false，只收系统发给自己的那条 PendingIntent）。处理见 Updater.onInstallStatus。 */
public class UpdResult extends BroadcastReceiver {
    @Override public void onReceive(Context c, Intent i) {
        if (i == null) return;
        Updater.onInstallStatus(c, i);
    }
}
