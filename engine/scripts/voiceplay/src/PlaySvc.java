package app.voiceplay;
import android.app.*;
import android.content.Intent;
import android.media.*;
import android.os.IBinder;
/** 无界面播放一个音频文件：am start-foreground-service -n app.voiceplay/.PlaySvc --es f /sdcard/Download/x.m4a
 *  前台服务不抢焦点、不挡触摸，微信长按录音时不会被打断；播完自己停。 */
public class PlaySvc extends Service {
    public IBinder onBind(Intent i) { return null; }
    public int onStartCommand(Intent in, int flags, int id) {
        NotificationChannel ch = new NotificationChannel("vp", "vp", NotificationManager.IMPORTANCE_LOW);
        ((NotificationManager) getSystemService(NOTIFICATION_SERVICE)).createNotificationChannel(ch);
        Notification n = new Notification.Builder(this, "vp").setSmallIcon(android.R.drawable.ic_media_play).setContentTitle("voiceplay").build();
        startForeground(1, n, android.content.pm.ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK);
        try {
            final MediaPlayer mp = new MediaPlayer();
            mp.setAudioAttributes(new AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA).setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build());
            mp.setDataSource(in.getStringExtra("f"));
            mp.setVolume(1f, 1f);
            mp.setOnCompletionListener(new MediaPlayer.OnCompletionListener() {
                public void onCompletion(MediaPlayer m) { m.release(); stopSelf(); }
            });
            mp.prepare();
            mp.start();
        } catch (Exception e) { android.util.Log.e("voiceplay", "fail", e); stopSelf(); }
        return START_NOT_STICKY;
    }
}
