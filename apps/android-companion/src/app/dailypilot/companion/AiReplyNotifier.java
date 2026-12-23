package app.dailypilot.companion;

import android.app.KeyguardManager;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.media.AudioManager;
import android.os.Build;
import android.os.PowerManager;
import android.os.VibrationEffect;
import android.os.Vibrator;
import android.os.VibratorManager;
import android.provider.Settings;

/**
 * AI 回复完成统一提醒器：
 * 1. 微信式短双振（尊重系统静音模式）；
 * 2. 高优先级公开系统通知（dp_ai_reply，锁屏直接显示消息前几个字，点击直达对应会话）；
 * 3. 亮屏未锁：顶部悬浮横幅卡片（32.5s 自动关闭、滑动关闭、点击直达）；
 * 4. 息屏 / 锁屏：短暂点亮屏幕并在锁屏上方弹出同款卡片（32.5s 自动收起自然熄屏）。
 */
final class AiReplyNotifier {
    static final String CH_AI_REPLY = "dp_ai_reply";
    static final String CH_AI_REPLY_QUIET = "dp_ai_reply_quiet";
    private static final int NID = 7600;

    private AiReplyNotifier() { }

    /** One notice per conversation of one computer: two computers may have one of the same name in the same app. */
    private static String tagFor(String hostId, String tool, String sessionId) {
        return (hostId == null ? "" : hostId.trim()) + "|" + (tool == null ? "" : tool.trim().toLowerCase()) + ":" + (sessionId == null ? "" : sessionId.trim());
    }

    private static void ensureChannel(NotificationManager nm) {
        NotificationChannel ch = nm.getNotificationChannel(CH_AI_REPLY);
        if (ch == null) {
            ch = new NotificationChannel(CH_AI_REPLY, "AI 回复提醒", NotificationManager.IMPORTANCE_HIGH);
            ch.setDescription("手机发出的 AI 消息回复完成、出错或需要确认时弹出提醒");
            ch.setLockscreenVisibility(Notification.VISIBILITY_PUBLIC);
            ch.enableVibration(false); // 由本类统一发一次微信式短双振，避免双重震动
            ch.enableLights(true);
            nm.createNotificationChannel(ch);
        }
        NotificationChannel quiet = nm.getNotificationChannel(CH_AI_REPLY_QUIET);
        if (quiet == null) {
            quiet = new NotificationChannel(CH_AI_REPLY_QUIET, "AI 回复记录（静默）", NotificationManager.IMPORTANCE_LOW);
            quiet.setDescription("顶部悬浮横幅已展示时，仅在通知栏静默保留记录，不重复弹出系统抬头横幅");
            quiet.setLockscreenVisibility(Notification.VISIBILITY_PUBLIC);
            quiet.setSound(null, null);
            quiet.enableVibration(false);
            nm.createNotificationChannel(quiet);
        }
    }

    static Intent buildOpenIntent(Context ctx, String hostId, String tool, String sessionId, String title) {
        Intent in = new Intent(ctx, MainActivity.class);
        in.setFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        in.putExtra("tab", "pc");
        in.putExtra("ai_host_id", hostId == null ? "" : hostId);
        in.putExtra("ai_tool", tool == null ? "" : tool);
        in.putExtra("ai_session_id", sessionId == null ? "" : sessionId);
        in.putExtra("ai_title", title == null ? "" : title);
        return in;
    }

    static void cancelForSession(Context ctx, String hostId, String tool, String sessionId) {
        try {
            NotificationManager nm = ctx.getSystemService(NotificationManager.class);
            if (nm != null) nm.cancel(tagFor(hostId, tool, sessionId), NID);
        } catch (Throwable ignored) { }
    }

    /** 系统开着「勿扰」：不震、不点亮屏幕、不盖住锁屏，只在通知栏留一条，由系统按他的设置处理。手机正拿在手里用，横幅照弹。 */
    static boolean hushed(Context ctx) {
        try {
            NotificationManager nm = ctx.getSystemService(NotificationManager.class);
            int f = nm == null ? NotificationManager.INTERRUPTION_FILTER_UNKNOWN : nm.getCurrentInterruptionFilter();
            return f != NotificationManager.INTERRUPTION_FILTER_UNKNOWN && f != NotificationManager.INTERRUPTION_FILTER_ALL;
        } catch (Throwable t) { return false; }
    }

    static void vibrateWeChat(Context ctx) {
        try {
            AudioManager am = (AudioManager) ctx.getSystemService(Context.AUDIO_SERVICE);
            if (am != null && am.getRingerMode() == AudioManager.RINGER_MODE_SILENT) return;
            long[] pattern = { 0L, 110L, 80L, 170L };
            int[] amps = { 0, 210, 0, 240 };
            Vibrator vib = null;
            if (Build.VERSION.SDK_INT >= 31) {
                VibratorManager vm = (VibratorManager) ctx.getSystemService(Context.VIBRATOR_MANAGER_SERVICE);
                if (vm != null) vib = vm.getDefaultVibrator();
            } else {
                vib = (Vibrator) ctx.getSystemService(Context.VIBRATOR_SERVICE);
            }
            if (vib != null && vib.hasVibrator()) {
                if (vib.hasAmplitudeControl()) {
                    vib.vibrate(VibrationEffect.createWaveform(pattern, amps, -1));
                } else {
                    vib.vibrate(VibrationEffect.createWaveform(pattern, -1));
                }
            }
        } catch (Throwable t) {
            Store.log(ctx, "AiReplyNotifier vibrate 失败: " + t.getMessage());
        }
    }

    @SuppressWarnings("deprecation")
    private static void wakeScreenBriefly(Context ctx) {
        try {
            PowerManager pm = (PowerManager) ctx.getSystemService(Context.POWER_SERVICE);
            if (pm == null || pm.isInteractive()) return;
            PowerManager.WakeLock wl = pm.newWakeLock(
                    PowerManager.SCREEN_BRIGHT_WAKE_LOCK | PowerManager.ACQUIRE_CAUSES_WAKEUP,
                    "dailypilot:ai_reply_wake");
            wl.setReferenceCounted(false);
            wl.acquire(10000L);
        } catch (Throwable t) {
            Store.log(ctx, "AiReplyNotifier wakeScreen 失败: " + t.getMessage());
        }
    }

    static boolean notifyReply(Context ctx, String hostId, String tool, String sessionId, String title, String preview, String kind) {
        Context app = ctx.getApplicationContext();
        AiReplyBanner.Payload p = new AiReplyBanner.Payload(hostId, tool, sessionId, title, preview, kind);
        String nTitle = AiReplyBanner.heading(app, p);
        String nPrefix = "waiting_user".equals(p.kind) ? "[待确认] " : "error".equals(p.kind) ? "[出错] " : "silent".equals(p.kind) ? "[没写回复] " : "";
        String nBody = nPrefix + (p.preview.isEmpty() ? "会话已结束，点击查看回复" : p.preview);
        String tag = tagFor(p.hostId, p.tool, p.sessionId);
        int code = tag.hashCode();  // what a tap opens is told apart by this number only

        boolean interactive = true;
        boolean locked = false;
        try {
            PowerManager pm = (PowerManager) app.getSystemService(Context.POWER_SERVICE);
            if (pm != null) interactive = pm.isInteractive();
            KeyguardManager km = (KeyguardManager) app.getSystemService(Context.KEYGUARD_SERVICE);
            if (km != null) locked = km.isKeyguardLocked();
        } catch (Throwable ignored) { }

        boolean hushed = hushed(app);
        if (!hushed) vibrateWeChat(app);

        Intent openIntent = buildOpenIntent(app, p.hostId, p.tool, p.sessionId, p.title);
        PendingIntent openPi = PendingIntent.getActivity(app, code, openIntent,
                PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);

        Intent popupIntent = new Intent(app, AiLockPopupActivity.class);
        popupIntent.setFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        popupIntent.putExtra("ai_host_id", p.hostId);
        popupIntent.putExtra("ai_tool", p.tool);
        popupIntent.putExtra("ai_session_id", p.sessionId);
        popupIntent.putExtra("ai_title", p.title);
        popupIntent.putExtra("ai_preview", p.preview);
        popupIntent.putExtra("ai_kind", p.kind);
        PendingIntent fullPi = PendingIntent.getActivity(app, code, popupIntent,
                PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);

        boolean popupOk = false;
        if ((!interactive || locked) && hushed) {
            Store.log(app, "AiReplyNotifier 勿扰，只留通知");
        } else if (!interactive || locked) {
            wakeScreenBriefly(app);
            try {
                if (Build.VERSION.SDK_INT < 29 || Settings.canDrawOverlays(app)) {   // 没这个权限，系统从后台拦下来也不说一声：走下面的醒目通知
                    app.startActivity(popupIntent);
                    popupOk = true;
                }
            } catch (Throwable t) {
                Store.log(app, "AiReplyNotifier startActivity 锁屏弹框回退全屏通知: " + t.getMessage());
            }
        } else {
            popupOk = AiReplyBanner.showOverlay(app, p, () -> {
                cancelForSession(app, p.hostId, p.tool, p.sessionId);
                try { app.startActivity(openIntent); } catch (Throwable ignored) { }
            });
        }

        try {
            NotificationManager nm = app.getSystemService(NotificationManager.class);
            if (nm != null) {
                ensureChannel(nm);
                // When our own banner/lock popup already displayed, keep shade history silently
                // so HyperOS does not show a second heads-up banner or launch a duplicate popup.
                String channelId = popupOk ? CH_AI_REPLY_QUIET : CH_AI_REPLY;
                Notification.Builder b = new Notification.Builder(app, channelId)
                        .setSmallIcon(Notifs.statIcon(app))
                        .setContentTitle(nTitle)
                        .setContentText(nBody)
                        .setStyle(new Notification.BigTextStyle().bigText(nBody))
                        .setCategory(Notification.CATEGORY_MESSAGE)
                        .setVisibility(Notification.VISIBILITY_PUBLIC)
                        .setAutoCancel(true)
                        .setContentIntent(openPi)
                        .setColor(AiReplyBanner.toolColor(p.tool))
                        .setShowWhen(true)
                        .setWhen(System.currentTimeMillis());
                if ((!interactive || locked) && !popupOk && !hushed) {
                    b.setFullScreenIntent(fullPi, true);
                }
                nm.notify(tag, NID, b.build());
            }
        } catch (Throwable t) {
            Store.log(app, "AiReplyNotifier 通知失败: " + t.getMessage());
        }

        Store.log(app, "AiReplyNotifier sent tool=" + p.tool + " kind=" + p.kind
                + " interactive=" + interactive + " locked=" + locked + " popup=" + popupOk);
        return true;
    }
}
