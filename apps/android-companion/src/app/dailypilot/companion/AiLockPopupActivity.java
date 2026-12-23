package app.dailypilot.companion;

import android.app.Activity;
import android.app.KeyguardManager;
import android.content.Intent;
import android.os.Build;
import android.os.Bundle;
import android.view.Gravity;
import android.view.ViewGroup;
import android.view.Window;
import android.view.WindowManager;
import android.widget.FrameLayout;

/**
 * 息屏 / 锁屏顶部消息卡片 Activity：
 * 像微信一样点亮屏幕并在锁屏上方展示 6.5 秒卡片（含消息前几个字、可滑动关闭、点击请求解锁直达会话）。
 * 绝不绕过系统锁屏，超时自动 finishAndRemoveTask() 让屏幕按系统超时自然熄灭。
 */
public class AiLockPopupActivity extends Activity {
    private FrameLayout host;
    private AiReplyBanner.CardController activeCtrl;
    private boolean waitingUnlock = false;

    @Override protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        applyLockFlags();
        host = new FrameLayout(this);
        host.setPadding(0, AiReplyBanner.statusBarHeight(this), 0, 0);
        setContentView(host, new ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        renderFromIntent(getIntent());
    }

    @Override protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        applyLockFlags();
        renderFromIntent(intent);
    }

    private void applyLockFlags() {
        try {
            if (Build.VERSION.SDK_INT >= 27) {
                setShowWhenLocked(true);
                setTurnScreenOn(true);
            } else {
                Window w = getWindow();
                if (w != null) {
                    w.addFlags(WindowManager.LayoutParams.FLAG_SHOW_WHEN_LOCKED
                            | WindowManager.LayoutParams.FLAG_TURN_SCREEN_ON);
                }
            }
            Window w = getWindow();
            if (w != null) {
                w.setGravity(Gravity.TOP | Gravity.FILL_HORIZONTAL);
                w.setLayout(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
                w.addFlags(WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL
                        | WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
            }
        } catch (Throwable ignored) { }
    }

    private void renderFromIntent(Intent in) {
        if (in == null || host == null) {
            finishAndRemoveTask();
            return;
        }
        final String hostId = in.getStringExtra("ai_host_id");
        final String tool = in.getStringExtra("ai_tool");
        final String sid = in.getStringExtra("ai_session_id");
        final String title = in.getStringExtra("ai_title");
        final String preview = in.getStringExtra("ai_preview");
        final String kind = in.getStringExtra("ai_kind");

        if (activeCtrl != null) {
            activeCtrl.cancelTimers();
            activeCtrl = null;
        }
        host.removeAllViews();

        AiReplyBanner.Payload p = new AiReplyBanner.Payload(hostId, tool, sid, title, preview, kind);
        activeCtrl = AiReplyBanner.buildCard(this, p, () -> openTargetSession(p), () -> {
            if (!waitingUnlock && !isFinishing()) finishAndRemoveTask();
        });
        host.addView(activeCtrl.view(), new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT,
                Gravity.TOP));
    }

    private void openTargetSession(AiReplyBanner.Payload p) {
        try {
            Intent open = AiReplyNotifier.buildOpenIntent(this, p.hostId, p.tool, p.sessionId, p.title);
            KeyguardManager km = (KeyguardManager) getSystemService(KEYGUARD_SERVICE);
            if (km != null && km.isKeyguardLocked()) {
                waitingUnlock = true;
                km.requestDismissKeyguard(this, new KeyguardManager.KeyguardDismissCallback() {
                    @Override public void onDismissSucceeded() {
                        waitingUnlock = false;
                        try { startActivity(open); } catch (Throwable ignored) { }
                        finishAndRemoveTask();
                    }
                    @Override public void onDismissCancelled() {
                        waitingUnlock = false;
                        finishAndRemoveTask();
                    }
                    @Override public void onDismissError() {
                        waitingUnlock = false;
                        finishAndRemoveTask();
                    }
                });
                return;
            }
            startActivity(open);
        } catch (Throwable ignored) { }
        finishAndRemoveTask();
    }

    @Override protected void onDestroy() {
        if (activeCtrl != null) {
            activeCtrl.cancelTimers();
            activeCtrl = null;
        }
        super.onDestroy();
    }
}
