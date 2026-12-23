package app.dailypilot.companion;

import android.content.Context;
import android.graphics.Color;
import android.graphics.PixelFormat;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import android.text.TextUtils;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.MotionEvent;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowManager;
import android.view.animation.AccelerateInterpolator;
import android.view.animation.DecelerateInterpolator;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;

/**
 * 微信风格顶部悬浮消息卡片（同时复用于亮屏悬浮窗 & 息屏/锁屏顶部弹框）：
 * - 展示 AI 专属色标、会话标题、状态标签、消息前几十个字预览；
 * - 6.5 秒自动关闭（底边细进度条倒计时，手指按住暂停）；
 * - 支持上滑 / 左滑 / 右滑跟手滑出关闭，以及右侧「×」按钮手动关闭；
 * - 轻点卡片直达 Daily Pilot「电脑」页对应 AI 与该会话。
 */
final class AiReplyBanner {
    static final long AUTO_DISMISS_MS = 32500L;

    static final class Payload {
        final String hostId; // 哪台电脑
        final String tool;
        final String sessionId;
        final String title;
        final String preview;
        final String kind; // done | waiting_user | error

        Payload(String hostId, String tool, String sessionId, String title, String preview, String kind) {
            this.hostId = hostId == null ? "" : hostId;
            this.tool = tool == null ? "" : tool.trim().toLowerCase();
            this.sessionId = sessionId == null ? "" : sessionId;
            this.title = title == null ? "" : title.trim();
            this.preview = preview == null ? "" : preview.trim();
            this.kind = (kind == null || kind.isEmpty()) ? "done" : kind;
        }
    }

    interface CardController {
        View view();
        void dismissAnimated(float toX, float toY);
        void cancelTimers();
    }

    private static final Handler MAIN = new Handler(Looper.getMainLooper());
    private static View activeOverlayView;
    private static CardController activeOverlayCtrl;

    private AiReplyBanner() { }

    /** The four by heart; what the others are called is told by the page when it starts waiting for one of them. */
    static String toolLabel(Context ctx, String tool) {
        if ("claude".equals(tool)) return "Claude";
        if ("antigravity".equals(tool)) return "Antigravity";
        if ("codex".equals(tool)) return "Codex";
        if ("gemini".equals(tool)) return "Gemini";
        return ctx.getSharedPreferences("ai_names", Context.MODE_PRIVATE).getString(tool, "电脑 AI");
    }

    /** 「Claude · 标题」；配了不止一台电脑时前面加上是哪台。 */
    static String heading(Context ctx, Payload p) {
        String pc = PcHosts.nameIfMany(ctx, p.hostId);
        return (pc.isEmpty() ? "" : pc + " · ") + toolLabel(ctx, p.tool) + (p.title.isEmpty() ? "" : " · " + p.title);
    }

    static void nameTool(Context ctx, String tool, String label) {
        String t = tool == null ? "" : tool.trim().toLowerCase(), l = label == null ? "" : label.trim();
        if (t.isEmpty() || l.isEmpty() || l.equals(toolLabel(ctx, t))) return;
        ctx.getSharedPreferences("ai_names", Context.MODE_PRIVATE).edit().putString(t, l.length() > 24 ? l.substring(0, 24) : l).apply();
    }

    static int toolColor(String tool) {
        if ("claude".equals(tool)) return 0xFFD97757;
        if ("antigravity".equals(tool)) return 0xFF2563EB;
        if ("codex".equals(tool)) return 0xFF10A37F;
        if ("gemini".equals(tool)) return 0xFF4285F4;
        return 0xFF2563EB;
    }

    private static String toolGlyph(Context ctx, String tool) {
        if ("claude".equals(tool)) return "C";
        if ("antigravity".equals(tool)) return "反";
        if ("codex".equals(tool)) return "X";
        if ("gemini".equals(tool)) return "✦";
        String l = toolLabel(ctx, tool);
        return "电脑 AI".equals(l) ? "AI" : l.substring(0, l.offsetByCodePoints(0, 1)).toUpperCase();
    }

    private static int dp(Context ctx, float v) {
        return Math.round(TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v, ctx.getResources().getDisplayMetrics()));
    }

    static int statusBarHeight(Context ctx) {
        try {
            int id = ctx.getResources().getIdentifier("status_bar_height", "dimen", "android");
            if (id > 0) return ctx.getResources().getDimensionPixelSize(id);
        } catch (Throwable ignored) { }
        return dp(ctx, 28);
    }

    private static boolean isDarkSkin(Context ctx) {
        try {
            return "aurora".equals(MeView.skinOf(ctx));
        } catch (Throwable ignored) {
            return false;
        }
    }

    static CardController buildCard(final Context ctx, final Payload p, final Runnable onOpen, final Runnable onDismissed) {
        final boolean dark = isDarkSkin(ctx);
        final int cardBg = dark ? 0xF51B2029 : 0xFAFFFFFF;
        final int ink = dark ? 0xFFF3F6FC : 0xFF14181F;
        final int sub = dark ? 0xFFB8C2D4 : 0xFF4E5969;
        final int stroke = dark ? 0x38FFFFFF : 0x1A000000;
        final int accent = toolColor(p.tool);

        final int statusBg;
        final int statusFg;
        final String statusTxt;
        if ("waiting_user".equals(p.kind) || "silent".equals(p.kind)) {
            statusBg = dark ? 0x33F59E0B : 0x1ED97706;
            statusFg = dark ? 0xFFFBBF24 : 0xFFB45309;
            statusTxt = "silent".equals(p.kind) ? "没写回复" : "待确认";
        } else if ("error".equals(p.kind)) {
            statusBg = dark ? 0x33EF4444 : 0x1ADC2626;
            statusFg = dark ? 0xFFF87171 : 0xFFB91C1C;
            statusTxt = "出错";
        } else {
            statusBg = dark ? 0x2E10B981 : 0x1A059669;
            statusFg = dark ? 0xFF34D399 : 0xFF047857;
            statusTxt = "已回复";
        }

        final FrameLayout wrap = new FrameLayout(ctx);
        wrap.setClipChildren(false);
        wrap.setClipToPadding(false);
        wrap.setPadding(dp(ctx, 12), dp(ctx, 6), dp(ctx, 12), dp(ctx, 10));

        final FrameLayout card = new FrameLayout(ctx);
        GradientDrawable bg = new GradientDrawable();
        bg.setColor(cardBg);
        bg.setCornerRadius(dp(ctx, 18));
        bg.setStroke(dp(ctx, 1), stroke);
        card.setBackground(bg);
        card.setElevation(dp(ctx, 10));
        card.setClipToOutline(true);

        LinearLayout row = new LinearLayout(ctx);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);
        row.setPadding(dp(ctx, 13), dp(ctx, 12), dp(ctx, 10), dp(ctx, 14));

        // Brand badge
        TextView badge = new TextView(ctx);
        badge.setText(toolGlyph(ctx, p.tool));
        badge.setTextColor(Color.WHITE);
        badge.setTextSize(TypedValue.COMPLEX_UNIT_SP, 15);
        badge.setTypeface(Typeface.DEFAULT_BOLD);
        badge.setGravity(Gravity.CENTER);
        GradientDrawable badgeBg = new GradientDrawable();
        badgeBg.setColor(accent);
        badgeBg.setCornerRadius(dp(ctx, 11));
        badge.setBackground(badgeBg);
        LinearLayout.LayoutParams blp = new LinearLayout.LayoutParams(dp(ctx, 38), dp(ctx, 38));
        blp.rightMargin = dp(ctx, 11);
        row.addView(badge, blp);

        // Text column
        LinearLayout col = new LinearLayout(ctx);
        col.setOrientation(LinearLayout.VERTICAL);
        LinearLayout.LayoutParams clp = new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
        row.addView(col, clp);

        LinearLayout head = new LinearLayout(ctx);
        head.setOrientation(LinearLayout.HORIZONTAL);
        head.setGravity(Gravity.CENTER_VERTICAL);

        TextView titleTv = new TextView(ctx);
        titleTv.setText(heading(ctx, p));
        titleTv.setTextColor(ink);
        titleTv.setTextSize(TypedValue.COMPLEX_UNIT_SP, 14);
        titleTv.setTypeface(Typeface.DEFAULT_BOLD);
        titleTv.setSingleLine(true);
        titleTv.setEllipsize(TextUtils.TruncateAt.END);
        head.addView(titleTv, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));

        TextView pill = new TextView(ctx);
        pill.setText(statusTxt);
        pill.setTextColor(statusFg);
        pill.setTextSize(TypedValue.COMPLEX_UNIT_SP, 10.5f);
        pill.setTypeface(Typeface.DEFAULT_BOLD);
        pill.setPadding(dp(ctx, 6), dp(ctx, 1.5f), dp(ctx, 6), dp(ctx, 1.5f));
        GradientDrawable pillBg = new GradientDrawable();
        pillBg.setColor(statusBg);
        pillBg.setCornerRadius(dp(ctx, 999));
        pill.setBackground(pillBg);
        LinearLayout.LayoutParams plp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        plp.leftMargin = dp(ctx, 6);
        head.addView(pill, plp);
        col.addView(head, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        TextView bodyTv = new TextView(ctx);
        bodyTv.setText(p.preview.isEmpty() ? "会话已结束，点击查看回复" : p.preview);
        bodyTv.setTextColor(sub);
        bodyTv.setTextSize(TypedValue.COMPLEX_UNIT_SP, 13);
        bodyTv.setMaxLines(2);
        bodyTv.setEllipsize(TextUtils.TruncateAt.END);
        bodyTv.setLineSpacing(dp(ctx, 1.5f), 1f);
        LinearLayout.LayoutParams mlp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        mlp.topMargin = dp(ctx, 3);
        col.addView(bodyTv, mlp);

        // Close button
        TextView closeBtn = new TextView(ctx);
        closeBtn.setText("×");
        closeBtn.setTextColor(sub);
        closeBtn.setTextSize(TypedValue.COMPLEX_UNIT_SP, 18);
        closeBtn.setGravity(Gravity.CENTER);
        closeBtn.setContentDescription("关闭通知");
        LinearLayout.LayoutParams xlp = new LinearLayout.LayoutParams(dp(ctx, 30), dp(ctx, 34));
        xlp.leftMargin = dp(ctx, 4);
        row.addView(closeBtn, xlp);

        card.addView(row, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        // Bottom countdown bar
        final View progressBar = new View(ctx);
        progressBar.setBackgroundColor(accent);
        progressBar.setAlpha(0.75f);
        progressBar.setPivotX(0f);
        FrameLayout.LayoutParams gLp = new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(ctx, 3), Gravity.BOTTOM);
        card.addView(progressBar, gLp);

        wrap.addView(card, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        final boolean[] dismissed = { false };
        final long[] remainMs = { AUTO_DISMISS_MS };
        final long[] startedAt = { System.currentTimeMillis() };
        final Runnable[] barStep = { null };       // 倒计时条一秒走一格：逐帧画的话，半分钟里屏幕一直在重画
        final Runnable[] autoHideRef = { null };

        final Runnable finishDismiss = () -> {
            if (dismissed[0]) return;
            dismissed[0] = true;
            MAIN.removeCallbacks(autoHideRef[0]);
            MAIN.removeCallbacks(barStep[0]);
            if (onDismissed != null) onDismissed.run();
        };

        final CardController ctrl = new CardController() {
            @Override public View view() { return wrap; }

            @Override public void dismissAnimated(float toX, float toY) {
                if (dismissed[0]) return;
                MAIN.removeCallbacks(autoHideRef[0]);
                MAIN.removeCallbacks(barStep[0]);
                card.animate()
                        .translationX(toX)
                        .translationY(toY)
                        .alpha(0f)
                        .setDuration(180L)
                        .setInterpolator(new AccelerateInterpolator())
                        .withEndAction(finishDismiss)
                        .start();
            }

            @Override public void cancelTimers() {
                MAIN.removeCallbacks(autoHideRef[0]);
                MAIN.removeCallbacks(barStep[0]);
                card.animate().cancel();
            }
        };

        autoHideRef[0] = () -> ctrl.dismissAnimated(0f, -dp(ctx, 130));

        final Runnable startCountdown = () -> {
            if (dismissed[0]) return;
            long ms = Math.max(400L, remainMs[0]);
            startedAt[0] = System.currentTimeMillis();
            MAIN.removeCallbacks(autoHideRef[0]);
            MAIN.postDelayed(autoHideRef[0], ms);
            MAIN.removeCallbacks(barStep[0]);
            barStep[0].run();
        };
        barStep[0] = () -> {
            long left = remainMs[0] - (System.currentTimeMillis() - startedAt[0]);
            progressBar.setScaleX(Math.max(0f, Math.min(1f, left / (float) AUTO_DISMISS_MS)));
            if (left > 0) MAIN.postDelayed(barStep[0], 1000L);
        };

        final Runnable pauseCountdown = () -> {
            long elapsed = Math.max(0L, System.currentTimeMillis() - startedAt[0]);
            remainMs[0] = Math.max(600L, remainMs[0] - elapsed);
            MAIN.removeCallbacks(autoHideRef[0]);
            MAIN.removeCallbacks(barStep[0]);
        };

        closeBtn.setOnClickListener(v -> ctrl.dismissAnimated(0f, -dp(ctx, 130)));

        // Drag / swipe (up, left, right) + tap-to-open + hold-to-pause
        final float tapSlop = dp(ctx, 12);
        final float upThresh = dp(ctx, 32);
        final float sideThresh = dp(ctx, 72);
        card.setOnTouchListener(new View.OnTouchListener() {
            float downX, downY;
            boolean dragging;

            @Override public boolean onTouch(View v, MotionEvent ev) {
                if (dismissed[0]) return false;
                switch (ev.getActionMasked()) {
                    case MotionEvent.ACTION_DOWN:
                        downX = ev.getRawX();
                        downY = ev.getRawY();
                        dragging = false;
                        pauseCountdown.run();
                        return true;
                    case MotionEvent.ACTION_MOVE: {
                        float dx = ev.getRawX() - downX;
                        float dy = ev.getRawY() - downY;
                        if (!dragging && (Math.abs(dx) > tapSlop || Math.abs(dy) > tapSlop)) {
                            dragging = true;
                        }
                        if (dragging) {
                            float clampedY = Math.min(dp(ctx, 18), dy);
                            card.setTranslationX(dx);
                            card.setTranslationY(clampedY);
                            float dist = Math.max(Math.abs(dx) / (sideThresh * 2.1f), Math.max(0f, -dy) / (upThresh * 2.6f));
                            card.setAlpha(Math.max(0.25f, 1f - dist));
                        }
                        return true;
                    }
                    case MotionEvent.ACTION_UP: {
                        float dx = ev.getRawX() - downX;
                        float dy = ev.getRawY() - downY;
                        if (!dragging && Math.abs(dx) <= tapSlop && Math.abs(dy) <= tapSlop) {
                            ctrl.dismissAnimated(0f, -dp(ctx, 110));
                            if (onOpen != null) onOpen.run();
                            return true;
                        }
                        if (dy < -upThresh) {
                            ctrl.dismissAnimated(dx * 0.4f, -dp(ctx, 160));
                            return true;
                        }
                        if (Math.abs(dx) > sideThresh) {
                            ctrl.dismissAnimated(dx > 0 ? dp(ctx, 360) : -dp(ctx, 360), 0f);
                            return true;
                        }
                        card.animate().translationX(0f).translationY(0f).alpha(1f).setDuration(150L).start();
                        startCountdown.run();
                        return true;
                    }
                    case MotionEvent.ACTION_CANCEL:
                        card.animate().translationX(0f).translationY(0f).alpha(1f).setDuration(150L).start();
                        startCountdown.run();
                        return true;
                    default:
                        return false;
                }
            }
        });

        // Slide-in entrance animation
        card.setTranslationY(-dp(ctx, 120));
        card.setAlpha(0.92f);
        card.animate()
                .translationY(0f)
                .alpha(1f)
                .setDuration(240L)
                .setInterpolator(new DecelerateInterpolator())
                .start();
        startCountdown.run();

        return ctrl;
    }

    static boolean showOverlay(final Context ctx, final Payload p, final Runnable onOpen) {
        final Context app = ctx.getApplicationContext();
        if (!Settings.canDrawOverlays(app)) return false;
        MAIN.post(() -> {
            final CardController[] holder = { null };
            try {
                dismissActiveOverlay();
                final WindowManager wm = (WindowManager) app.getSystemService(Context.WINDOW_SERVICE);
                if (wm == null) return;
                CardController ctrl = buildCard(app, p, onOpen, () -> {
                    View v = holder[0] == null ? null : holder[0].view();
                    if (v != null) {
                        try { wm.removeViewImmediate(v); } catch (Throwable ignored) { }
                    }
                    if (activeOverlayView == v) {
                        activeOverlayView = null;
                        activeOverlayCtrl = null;
                    }
                });
                holder[0] = ctrl;
                WindowManager.LayoutParams lp = new WindowManager.LayoutParams(
                        WindowManager.LayoutParams.MATCH_PARENT,
                        WindowManager.LayoutParams.WRAP_CONTENT,
                        WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
                        WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE
                                | WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL
                                | WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN,
                        PixelFormat.TRANSLUCENT);
                lp.gravity = Gravity.TOP | Gravity.FILL_HORIZONTAL;
                lp.y = statusBarHeight(app);
                wm.addView(ctrl.view(), lp);
                activeOverlayView = ctrl.view();
                activeOverlayCtrl = ctrl;
            } catch (Throwable t) {
                if (holder[0] != null) holder[0].cancelTimers();
                Store.log(app, "AiReplyBanner showOverlay 失败: " + t.getMessage());
            }
        });
        return true;
    }

    static void dismissActiveOverlay() {
        try {
            if (activeOverlayCtrl != null) {
                activeOverlayCtrl.cancelTimers();
                activeOverlayCtrl = null;
            }
            if (activeOverlayView != null) {
                WindowManager wm = (WindowManager) activeOverlayView.getContext().getSystemService(Context.WINDOW_SERVICE);
                if (wm != null) wm.removeViewImmediate(activeOverlayView);
                activeOverlayView = null;
            }
        } catch (Throwable ignored) {
            activeOverlayView = null;
            activeOverlayCtrl = null;
        }
    }
}
