package app.dailypilot.companion;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/** 录音自愈闹钟：每 3 分钟一次，开着、该录、服务不在 → 拉起；永远挂下一次。独立于眼镜拍照那条闹钟链。 */
public class RecWatch extends BroadcastReceiver {
    @Override public void onReceive(Context c, Intent i) {
        Rec.watch(c.getApplicationContext() != null ? c.getApplicationContext() : c, "alarm");
    }
}
