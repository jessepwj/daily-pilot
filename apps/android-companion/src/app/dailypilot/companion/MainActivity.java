package app.dailypilot.companion;

import android.Manifest;
import android.app.Activity;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.res.Configuration;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.Path;
import android.graphics.Rect;
import android.graphics.RectF;
import android.graphics.Typeface;
import android.graphics.drawable.ColorDrawable;
import android.graphics.drawable.Drawable;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.StateListDrawable;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.text.SpannableStringBuilder;
import android.text.Spanned;
import android.text.TextUtils;
import android.text.style.RelativeSizeSpan;
import android.view.Gravity;
import android.view.MotionEvent;
import android.view.View;
import android.view.ViewGroup;
import android.view.Window;
import android.view.WindowInsetsController;
import android.view.WindowManager;
import android.widget.FrameLayout;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONObject;

import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Calendar;
import java.util.Date;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * 首页「Daily Pilot」：一屏看全状态。数据来自 Report.build(ctx)（G 写的诊断报告）和 config.json，
 * 后台线程取、主线程刷；页面可见时每 5 秒刷新一次，离开页面（onPause）就停。
 * 视觉：纯代码、跟随系统深浅色、统一调色板（见嵌套类 Ui，设置页和日志页也用它）。
 * 所有字段缺失一律不显示（整块都没数据才写「暂无数据」），每一块单独 try/catch，一块坏了不影响别的块，也不会崩。
 * 布局：固定顶栏（标题 + 设置/日志）→ 可滚动内容（横幅、问题、眼镜、录音、手机、别的记录、同步、模块）→ 固定底栏（暂停 1 小时/今天先不记/恢复）。
 * 「录音」卡片读 Rec.status(ctx)（全天录音模块，和 Report 一起在后台线程取），按钮调 Rec.command(ctx, "pause"/"resume", …)。
 */
public class MainActivity extends Activity {
    private static final String DASH = "—";
    private static final long REFRESH_MS = 5000;
    private static final String[] PERMS = {
            Manifest.permission.BLUETOOTH_CONNECT, Manifest.permission.BLUETOOTH_SCAN,
            Manifest.permission.ACCESS_FINE_LOCATION, Manifest.permission.ACTIVITY_RECOGNITION,
            Manifest.permission.POST_NOTIFICATIONS, Manifest.permission.NEARBY_WIFI_DEVICES,
            Manifest.permission.READ_PHONE_STATE};
    /** 报告里没有模块列表时，首页自己列这些，开关照样能用。{名, 中文名} */
    private static final String[][] FALLBACK_MODS = {
            {"glasses", "眼镜拍照"}, {"care", "看护"}, {"events", "事件"}, {"calllog", "通话"},
            {"loc", "定位"}, {"rec", "全天录音"}, {"cleanup", "清理"}, {"notif", "通知"}, {"alerts", "提醒"}, {"power", "耗电记录"}};

    private final Handler h = new Handler(Looper.getMainLooper());
    private ExecutorService ex;    // 取报告（可能慢一点）
    private ExecutorService act;   // 点按钮、改开关，不排在取报告后面
    private Ui ui;
    private LinearLayout content, statusPane;
    private TextView subtitle, bPause1, bToday, bResume;
    private TimelineView tl;
    private StoryView story;
    final RecallExport recallExport = new RecallExport(this);

    @Override protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        if (pcTab != null && pcTab.onActivityResult(requestCode, resultCode, data)) return;
        if (!recallExport.result(requestCode, resultCode, data)) super.onActivityResult(requestCode, resultCode, data);
    }
    private MeView me;                                  // 简洁模式的「我的」页（网页画的）
    private PcTabView pcTab;                            // 远控电脑标签页（网页卡片 + 原生远控工作台）
    /** 底部标签：连环画（首页）、时间线（只有配了电脑时间线地址的人才有）、电脑、状态/我的。 */
    private static final int T_STORY = 0, T_TL = 1, T_PC = 2, T_STATUS = 3, TABS = 4;
    private static int lastTab = T_STORY;               // 重建 Activity 后保持
    private static boolean tabInit;                     // 进程里第一次打开时才按内容挑默认页
    private int tab;
    private boolean simple = true;                      // 简洁模式（缺省）：状态页只留普通人要看的几样；专业模式 = 全部卡片和开关
    private boolean tlOn;                               // 时间线标签显不显示
    private final TextView[] tabLabel = new TextView[TABS];
    private final TabIcon[] tabIcon = new TabIcon[TABS];
    private final View[] tabBar = new View[TABS];
    private View tabBarView;                            // 整条底部标签栏；连环画页在放映时收起来，让小片占满整屏
    private boolean pcImeOpen = false;                  // 电脑页软键盘弹出时临时隐藏底部标签栏释放阅读空间
    private String shellSkin = "";                      // 外壳（标签栏、状态栏）现在穿的是哪套皮肤；口味换了要整页重建才跟得上
    private OrientationGuard orientationGuard;
    private int badgeColor;                              // 状态标签上的点：0 = 没有，黄 / 红 = 有要留意的
    // 下面这几个只在主线程读写
    private boolean resumed, fetching, again, force, recBusy;
    private volatile boolean remoteOk = true;            // 5555 还在不在（fetch 的后台线程里测）；丢了就在状态页顶上出「恢复远程控制」
    private volatile boolean remoteDebugOn = false;      // 无线调试是否已自动打开等待电脑接手
    private String remoteMsg = "";                       // 点过按钮后的提示，主线程读写
    private long lastTouchMs;
    private String lastSig = "";
    private final Set<String> open = new HashSet<>();   // 已展开的折叠区（重画页面时保持）
    private final Runnable loop = new Runnable() {
        @Override public void run() { fetch(); }
    };
    private static final long REST_MS = 5 * 60_000L;
    /**
     * 离开 App 满 5 分钟就把界面收掉：网页进程和画面约占 100 MB，录音、通知这些后台的事一样都不用它。
     * 再打开时回到原来的标签、对话和看到的那一屏。上面还开着别的页（远控、选图、设置）或有图没发出去就先不收；
     * 停在本页直接锁屏的也不收，不然解锁后看到的是桌面。
     */
    private final Runnable rest = new Runnable() {
        @Override public void run() {
            if (isFinishing() || isDestroyed()) return;
            if (!onTop() || (pcTab != null && pcTab.hasPicked()) || (lockedHere && locked())) { h.postDelayed(this, REST_MS); return; }
            if (story != null) story.keepPlace();
            if (tl != null) tl.keepPlace();
            finish();
        }
    };

    private boolean lockedHere;                          // 这次离开是因为在本页上锁了屏

    private boolean locked() {
        try {
            return !((android.os.PowerManager) getSystemService(POWER_SERVICE)).isInteractive()
                    || ((android.app.KeyguardManager) getSystemService(KEYGUARD_SERVICE)).isKeyguardLocked();
        } catch (Throwable e) { return false; }
    }

    /** 本任务最上面的一页是不是这一页。 */
    private boolean onTop() {
        try {
            for (android.app.ActivityManager.AppTask t : ((android.app.ActivityManager) getSystemService(ACTIVITY_SERVICE)).getAppTasks()) {
                android.app.ActivityManager.RecentTaskInfo i = t.getTaskInfo();
                if (i.topActivity != null && i.numActivities > 0 && !getComponentName().equals(i.topActivity)) return false;
            }
            return true;
        } catch (Throwable e) { return false; }
    }

    @Override protected void onCreate(Bundle b) {
        shellSkin = MeView.skinOf(getApplicationContext());
        setTheme("aurora".equals(shellSkin) ? android.R.style.Theme_DeviceDefault_NoActionBar : android.R.style.Theme_DeviceDefault_Light_NoActionBar);
        super.onCreate(b);
        orientationGuard = OrientationGuard.attach(this);
        Migrate.run(this);   // 升级后只做一次的调整：设置页要显示调整后的真实状态
        // 时间线页里有反馈输入框：键盘出来时让页面缩小，输入框不被挡住
        getWindow().setSoftInputMode(android.view.WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE);
        ui = new Ui(this);
        ex = Executors.newSingleThreadExecutor();
        act = Executors.newSingleThreadExecutor();

        try {
            JSONObject cm = ConfigWatch.readConfig(getApplicationContext());
            simple = cm == null || !"pro".equals(cm.optString("ui_mode", "simple"));
        } catch (Throwable ignored) { }
        try { tlOn = Tl.configured(this); } catch (Throwable ignored) { }

        try {
            List<String> need = new ArrayList<>();
            JSONObject c0 = ConfigWatch.readConfig(getApplicationContext());
            boolean glass = c0 != null && !c0.optString("mac", "").trim().isEmpty();   // 没配眼镜就不问蓝牙和附近设备（用不到）
            for (String p : PERMS) {
                if (!glass && (p.equals(Manifest.permission.BLUETOOTH_CONNECT) || p.equals(Manifest.permission.BLUETOOTH_SCAN) || p.equals(Manifest.permission.NEARBY_WIFI_DEVICES))) continue;
                if (android.os.Build.VERSION.SDK_INT < 33 && (p.equals(Manifest.permission.POST_NOTIFICATIONS) || p.equals(Manifest.permission.NEARBY_WIFI_DEVICES))) continue;
                if (android.os.Build.VERSION.SDK_INT < 31 && (p.equals(Manifest.permission.BLUETOOTH_CONNECT) || p.equals(Manifest.permission.BLUETOOTH_SCAN))) continue;
                if (android.os.Build.VERSION.SDK_INT < 29 && p.equals(Manifest.permission.ACTIVITY_RECOGNITION)) continue;
                if (checkSelfPermission(p) != PackageManager.PERMISSION_GRANTED) need.add(p);
            }
            if (!need.isEmpty()) requestPermissions(need.toArray(new String[0]), 1);
        } catch (Throwable ignored) { }
        try { startForegroundService(new Intent(this, CamService.class).setAction("ui")); } catch (Throwable ignored) { }

        // 三个页面：连环画（首页）、时间线（配了电脑地址才有）、状态（带暂停条）；底部是标签栏。
        LinearLayout root = ui.vbox();
        root.setBackgroundColor(ui.bg);
        FrameLayout body = new FrameLayout(this);

        statusPane = ui.vbox();
        statusPane.addView(buildHeader(), new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        ScrollView sv = new ScrollView(this);
        sv.setFillViewport(true);
        sv.setVerticalScrollBarEnabled(false);
        content = ui.vbox();
        content.setPadding(ui.dp(16), ui.dp(4), ui.dp(16), ui.dp(24));
        sv.addView(content, new ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        statusPane.addView(sv, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));
        statusPane.addView(buildBottomBar(), new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        tl = new TimelineView(this, ui);
        story = new StoryView(this, ui, !simple);
        pcTab = new PcTabView(this, ui);
        me = new MeView(this, ui, new MeView.Host() {
            @Override public void pause(int kind) { MainActivity.this.pause(kind); }
            @Override public void openSettings() { startActivity(new Intent(MainActivity.this, SettingsActivity.class)); }
            @Override public void openStory() { applyTab(T_STORY, true); }
            @Override public void openPage(String rel) { applyTab(T_STORY, true); story.open(rel); }
            @Override public void setMode(boolean pro) { MainActivity.this.setMode(pro); }
            @Override public void setSkin(String skin) { MainActivity.this.setSkin(skin); }
        });
        body.addView(story.view(), new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        body.addView(tl.view(), new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        body.addView(pcTab.view(), new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        body.addView(statusPane, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        body.addView(me.view(), new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        root.addView(body, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));
        tabBarView = buildTabBar();
        root.addView(tabBarView, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        story.setChrome(new StoryView.Chrome() {
            @Override public void immersive(boolean on) { syncTabBar(); }
        });
        pcTab.setChrome(new PcTabView.Chrome() {
            @Override public void barColor(int statusColor) {
                if (tab == T_PC && statusColor != 0) ui.bars(statusColor, ui.tabBg);
            }
        });
        root.getViewTreeObserver().addOnGlobalLayoutListener(new android.view.ViewTreeObserver.OnGlobalLayoutListener() {
            @Override public void onGlobalLayout() {
                try {
                    Rect r = new Rect();
                    root.getWindowVisibleDisplayFrame(r);
                    int fullH = root.getRootView().getHeight();
                    boolean imeNow = (fullH - r.bottom) > ui.dp(150);
                    if (imeNow != pcImeOpen) {
                        pcImeOpen = imeNow;
                        if (tab == T_PC) {
                            syncTabBar();
                            if (pcTab != null) pcTab.onImeChanged(imeNow);
                        }
                    }
                } catch (Throwable ignored) { }
            }
        });
        setContentView(root);
        ui.bars(ui.bg, ui.tabBg);
        try {
            Intent in = getIntent();
            // 页面重开（选图时被系统收掉、换外观、从「最近任务」回来）带的还是当初那条通知：那次已经去过了，这里回到离开时的那一页。
            // 新点的通知不走这里，系统接着会调 onNewIntent
            boolean back = in != null && (in.getFlags() & Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY) != 0;
            if (b != null || back && (tabInit || in.hasExtra("pair_link"))) in = null;
            String want = in == null ? null : in.getStringExtra("tab");
            if ("status".equals(want)) lastTab = T_STATUS;
            else if ("pc".equals(want)) {
                lastTab = T_PC;
                offerLink(in);
                if (in != null && in.hasExtra("ai_tool") && pcTab != null) {
                    pcTab.openSession(in.getStringExtra("ai_host_id"), in.getStringExtra("ai_tool"), in.getStringExtra("ai_session_id"), in.getStringExtra("ai_title"));
                }
            }
            else if ("timeline".equals(want) && tlOn) lastTab = T_TL;
            else if ("story".equals(want)) lastTab = T_STORY;
            else if (!tabInit && b != null) lastTab = Math.max(0, Math.min(TABS - 1, b.getInt("tab", T_STORY)));   // 离开时被系统收掉了：回到原来那一页
            else if (!tabInit) lastTab = (!StoryView.hasAny(this) && tlOn) ? T_TL : T_STORY;   // 有连环画就先看连环画；还没有、但配了时间线的人先看时间线
            tabInit = true;
        } catch (Throwable ignored) { }
        if (lastTab == T_TL && !tlOn) lastTab = T_STORY;
        applyTab(lastTab, false);
        if (b == null) askMic(getIntent());

        TextView t = ui.tv("读取中…", 16, ui.sub, Ui.W_REG);
        t.setPadding(ui.dp(4), ui.dp(24), 0, 0);
        content.addView(t);
    }

    /** 返回键：在连环画 / 时间线标签里先退回上一页；没得退再走系统默认（退到桌面）。 */
    @Override public void onBackPressed() {
        if (tab == T_STORY && story != null && story.back()) return;
        if (tab == T_TL && tl != null && tl.back()) return;
        if (tab == T_PC && pcTab != null && pcTab.back()) return;
        super.onBackPressed();
    }

    /** 从浏览器里点「打开 Daily Pilot」进来的（PairLinkActivity 转过来）。谁都能发这个 Intent，所以页面上一律先问一句再连。 */
    private void offerLink(Intent in) {
        if (in == null || !in.hasExtra("pair_link") || pcTab == null) return;
        pcTab.offerLink(in.getStringExtra("pair_link"), true);
        in.removeExtra("pair_link");
    }

    private static final int MIC_REQ = 21;

    /** 从「没有麦克风权限」那条提醒点进来的：直接要权限。 */
    private void askMic(Intent in) {
        if (in == null || !in.getBooleanExtra("ask_mic", false)) return;
        in.removeExtra("ask_mic");
        if (Rec.noMic(this)) requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO}, MIC_REQ);
    }

    @Override public void onRequestPermissionsResult(int code, String[] what, int[] got) {
        super.onRequestPermissionsResult(code, what, got);
        if (code != MIC_REQ || got.length == 0) return;   // 空的：被另一次询问挤掉了，没有问到
        if (!Rec.noMic(this)) { Rec.watch(getApplicationContext(), "mic_granted"); return; }
        if (shouldShowRequestPermissionRationale(Manifest.permission.RECORD_AUDIO)) return;   // 这次点了不允许：听他的
        try {   // 系统不再弹框了，只能去设置里开
            startActivity(new Intent(android.provider.Settings.ACTION_APPLICATION_DETAILS_SETTINGS, android.net.Uri.parse("package:" + getPackageName())));
            android.widget.Toast.makeText(this, "在「权限」里允许麦克风", android.widget.Toast.LENGTH_LONG).show();
        } catch (Throwable ignored) { }
    }

    @Override protected void onNewIntent(Intent in) {
        super.onNewIntent(in);
        setIntent(in);
        askMic(in);
        String want = in == null ? null : in.getStringExtra("tab");
        if ("status".equals(want)) applyTab(T_STATUS, true);
        else if ("pc".equals(want)) {
            offerLink(in);
            if (in != null && in.hasExtra("ai_tool") && pcTab != null) {
                pcTab.openSession(in.getStringExtra("ai_host_id"), in.getStringExtra("ai_tool"), in.getStringExtra("ai_session_id"), in.getStringExtra("ai_title"));
            }
            applyTab(T_PC, true);
        }
        else if ("timeline".equals(want) && tlOn) applyTab(T_TL, true);
        else if ("story".equals(want)) applyTab(T_STORY, true);
    }

    @Override protected void onResume() {
        super.onResume();
        if (orientationGuard != null) orientationGuard.onResume();
        resumed = true;
        h.removeCallbacks(loop);
        h.post(loop);
        if (tab == T_TL && tl != null) tl.onShow();
        if (tab == T_PC && pcTab != null) pcTab.onShow();
        if (tab == T_STORY && story != null) story.onShow();
        if (tab == T_STATUS && simple && me != null) me.onShow();
    }

    @Override protected void onPause() {
        super.onPause();
        resumed = false;
        h.removeCallbacks(loop);
        if (tl != null) tl.onHide();
        if (pcTab != null) pcTab.onHide();
        if (story != null) story.onHide();
        if (me != null) me.onHide();
    }

    @Override protected void onStart() {
        super.onStart();
        h.removeCallbacks(rest);
    }

    @Override protected void onSaveInstanceState(Bundle out) {
        super.onSaveInstanceState(out);
        out.putInt("tab", tab);
    }

    @Override protected void onStop() {
        super.onStop();
        lockedHere = locked();
        h.removeCallbacks(rest);
        h.postDelayed(rest, REST_MS);
    }

    @Override protected void onDestroy() {
        super.onDestroy();
        if (orientationGuard != null) { orientationGuard.detach(); orientationGuard = null; }
        resumed = false;
        h.removeCallbacks(loop);
        h.removeCallbacks(rest);
        if (tl != null) tl.destroy();
        if (pcTab != null) pcTab.destroy();
        if (story != null) story.destroy();
        if (me != null) me.destroy();
        if (ex != null) ex.shutdown();
        if (act != null) act.shutdown();
    }

    /** 记下最近一次手指碰屏的时间：手指在动的时候不重画页面，免得打断滚动和点按。 */
    @Override public boolean dispatchTouchEvent(MotionEvent ev) {
        lastTouchMs = System.currentTimeMillis();
        return super.dispatchTouchEvent(ev);
    }

    // ---------- 固定顶栏与底栏 ----------

    private View buildHeader() {
        LinearLayout head = ui.hbox();
        head.setGravity(Gravity.CENTER_VERTICAL);
        head.setBackgroundColor(ui.bg);
        head.setPadding(ui.dp(16), ui.dp(6), ui.dp(4), ui.dp(6));
        try {
            int id = getResources().getIdentifier("ic_launcher", "mipmap", getPackageName());
            if (id != 0) {
                ImageView iv = new ImageView(this);
                iv.setImageResource(id);
                iv.setScaleType(ImageView.ScaleType.FIT_CENTER);
                head.addView(iv, ui.lp(ui.dp(40), ui.dp(40), 0, 0, 12, 0));
            }
        } catch (Throwable ignored) { }
        LinearLayout titles = ui.vbox();
        titles.addView(ui.tv("Daily Pilot", 24, ui.text, Ui.W_BOLD));
        subtitle = ui.tv("", 13, ui.sub, Ui.W_REG);
        subtitle.setSingleLine(true);
        titles.addView(subtitle);
        head.addView(titles, ui.lpw(1f));
        head.addView(ui.textButton("设置", ui.accent, new View.OnClickListener() {
            @Override public void onClick(View v) { startActivity(new Intent(MainActivity.this, SettingsActivity.class)); }
        }));
        if (!simple) {
            head.addView(ui.textButton("日志", ui.accent, new View.OnClickListener() {
                @Override public void onClick(View v) { startActivity(new Intent(MainActivity.this, LogActivity.class)); }
            }));
        }
        return head;
    }

    private View buildBottomBar() {
        LinearLayout wrap = ui.vbox();
        wrap.setBackgroundColor(ui.surface);
        wrap.addView(ui.hline());
        LinearLayout bar = ui.hbox();
        bar.setPadding(ui.dp(12), ui.dp(10), ui.dp(12), ui.dp(10));
        bPause1 = ui.button("暂停 1 小时", Ui.B_OUTLINE, new View.OnClickListener() {
            @Override public void onClick(View v) { pause(1); }
        });
        bToday = ui.button("今天先不记", Ui.B_OUTLINE, new View.OnClickListener() {
            @Override public void onClick(View v) { pause(2); }
        });
        bResume = ui.button("恢复", Ui.B_GHOST, new View.OnClickListener() {
            @Override public void onClick(View v) { pause(0); }
        });
        for (TextView b : new TextView[]{bPause1, bToday, bResume}) {
            b.setTextSize(15);
            bar.addView(b, ui.lp(0, ui.dp(52), 4, 0, 4, 0, 1f));
        }
        wrap.addView(bar);
        return wrap;
    }

    // ---------- 底部标签栏：连环画 / 时间线 / 状态 ----------

    private View buildTabBar() {
        LinearLayout wrap = ui.vbox();
        wrap.setBackgroundColor(ui.tabBg);
        View line = new View(this);
        line.setBackgroundColor(ui.tabLine);
        line.setLayoutParams(new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, Math.max(1, ui.dp("pop".equals(ui.skin) ? 2f : 0.7f))));
        wrap.addView(line);
        LinearLayout bar = ui.hbox();
        String[] names = {"连环画", "时间线", "电脑", simple ? "我的" : "状态"};
        for (int i = 0; i < TABS; i++) {
            final int idx = i;
            LinearLayout t = ui.vbox();
            t.setGravity(Gravity.CENTER_HORIZONTAL);
            t.setPadding(0, ui.dp(7), 0, ui.dp(8));
            t.setClickable(true);
            t.setBackground(ui.press(0, ui.tabPress, 0, 0, 0));
            tabIcon[i] = new TabIcon(this, i == T_STORY ? 2 : i == T_TL ? 0 : i == T_PC ? 4 : simple ? 3 : 1, ui.skin);
            t.addView(tabIcon[i], new LinearLayout.LayoutParams(ui.dp(56), ui.dp(28)));
            tabLabel[i] = ui.tv(names[i], 11.5f, ui.tabInactive, Ui.W_MED);
            tabLabel[i].setGravity(Gravity.CENTER);
            tabLabel[i].setPadding(0, ui.dp(2), 0, 0);
            t.addView(tabLabel[i]);
            t.setOnClickListener(new View.OnClickListener() {
                @Override public void onClick(View v) { applyTab(idx, true); }
            });
            tabBar[i] = t;
            if (i == T_TL && !tlOn) t.setVisibility(View.GONE);   // 没配电脑时间线的人不出这个标签
            bar.addView(t, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        }
        wrap.addView(bar);
        return wrap;
    }

    /** 切换页面。时间线可见才去取它的数据；状态页可见才每 5 秒画一次。 */
    private void applyTab(int t, boolean fromUser) {
        tab = t;
        lastTab = t;
        story.view().setVisibility(t == T_STORY ? View.VISIBLE : View.GONE);
        tl.view().setVisibility(t == T_TL ? View.VISIBLE : View.GONE);
        pcTab.view().setVisibility(t == T_PC ? View.VISIBLE : View.GONE);
        statusPane.setVisibility(t == T_STATUS && !simple ? View.VISIBLE : View.GONE);   // 专业模式：原生的详细状态页
        me.view().setVisibility(t == T_STATUS && simple ? View.VISIBLE : View.GONE);     // 简洁模式：「我的」页
        if (t == T_STATUS && simple) me.onShow(); else me.onHide();
        for (int i = 0; i < TABS; i++) {
            boolean on = i == t;
            tabLabel[i].setTextColor(on ? ui.tabActive : ui.tabInactive);
            tabLabel[i].setTypeface(on ? Typeface.DEFAULT_BOLD : Ui.medium());
            tabIcon[i].setState(on, i == T_STATUS ? badgeColor : 0, on ? ui.tabActive : ui.tabInactive, ui.tabBg);
        }
        if (t == T_TL) { if (resumed) tl.onShow(); } else tl.onHide();
        if (t == T_PC) {
            if (resumed) pcTab.onShow();
            if (pcTab.statusBarColor() != 0) ui.bars(pcTab.statusBarColor(), ui.tabBg);
        } else {
            pcTab.onHide();
            ui.bars(ui.bg, ui.tabBg);
        }
        if (t == T_STORY) story.onShow(); else story.onHide();
        if (t == T_STATUS && fromUser) refreshNow();
        syncTabBar();
    }

    /** 正在放映或电脑页弹起输入法时收起底部标签栏，留出最大阅读与输入空间。 */
    private void syncTabBar() {
        if (tabBarView == null) return;
        boolean hide = (tab == T_STORY && story != null && story.immersive())
                || (tab == T_PC && pcImeOpen);
        tabBarView.setVisibility(hide ? View.GONE : View.VISIBLE);
    }

    /** 状态标签上的小点：黄 / 红灯时提醒，不用切过去才发现。 */
    private void updateBadge(JSONObject rep, String err) {
        String light = str(rep, "light");
        int c = err != null || "red".equals(light) ? ui.badFill : "yellow".equals(light) ? ui.warnFill : 0;
        if (c == badgeColor) return;
        badgeColor = c;
        tabIcon[T_STATUS].setState(tab == T_STATUS, c, tab == T_STATUS ? ui.tabActive : ui.tabInactive, ui.tabBg);
    }

    /** 标签图标：0 = 时间线、1 = 状态、2 = 连环画、3 = 我的；右上角可带一个提醒点。 */
    static final class TabIcon extends View {
        private final Paint p = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Path path = new Path();
        private final int kind;
        private final String skin;
        private boolean on;
        private int dot, color, bgc;

        TabIcon(Context c, int kind, String skin) {
            super(c);
            this.kind = kind;
            this.skin = skin == null ? "swiss" : skin;
        }

        void setState(boolean on, int dot, int color, int bgc) {
            this.on = on; this.dot = dot; this.color = color; this.bgc = bgc;
            invalidate();
        }

        @Override protected void onDraw(Canvas cv) {
            float d = getResources().getDisplayMetrics().density, W = getWidth(), H = getHeight();
            if (on) {
                p.setStyle(Paint.Style.FILL);
                if ("pop".equals(skin)) {
                    // 波普风：深黑底栏上顶部荧光黄指示条
                    p.setColor(color);
                    float bw = 22 * d, bh = 3 * d;
                    cv.drawRoundRect(new RectF((W - bw) / 2f, 0, (W + bw) / 2f, bh), bh / 2f, bh / 2f, p);
                } else {
                    // 精工 / 极光：柔和居中胶囊
                    p.setColor(Ui.alpha(color, "aurora".equals(skin) ? 0x2E : 0x1A));
                    float pw = 46 * d, ph = 26 * d;
                    cv.drawRoundRect(new RectF((W - pw) / 2f, (H - ph) / 2f, (W + pw) / 2f, (H + ph) / 2f), ph / 2f, ph / 2f, p);
                }
            }
            cv.save();
            float s = 21 * d;   // 图标本体 21dp，居中更精致
            cv.translate((W - s) / 2f, (H - s) / 2f + ("pop".equals(skin) ? 1.5f * d : 0));
            float w = s, h = s;
            p.setColor(color);
            p.setStrokeCap(Paint.Cap.ROUND);
            p.setStrokeJoin(Paint.Join.ROUND);
            if (kind == 0) {
                float ax = 5f * d;
                p.setStyle(Paint.Style.STROKE);
                p.setStrokeWidth(1.5f * d);
                cv.drawLine(ax, 2.5f * d, ax, h - 2.5f * d, p);
                float[] ys = {5f * d, h / 2f, h - 5f * d};
                for (int i = 0; i < 3; i++) {
                    p.setStyle(Paint.Style.FILL);
                    cv.drawCircle(ax, ys[i], (on && i == 0 ? 3.0f : 2.3f) * d, p);
                    p.setStyle(Paint.Style.STROKE);
                    p.setStrokeWidth((on ? 2.1f : 1.75f) * d);
                    cv.drawLine(ax + 5.2f * d, ys[i], w - (i == 1 ? 5.2f : 2.5f) * d, ys[i], p);
                }
            } else if (kind == 2) {   // 连环画：画框 + 太阳 + 山
                p.setStyle(Paint.Style.STROKE);
                p.setStrokeWidth((on ? 2.0f : 1.65f) * d);
                cv.drawRoundRect(new RectF(2f * d, 3.5f * d, w - 2f * d, h - 3.5f * d), 3 * d, 3 * d, p);
                p.setStyle(Paint.Style.FILL);
                cv.drawCircle(w - 7f * d, 8f * d, 1.6f * d, p);
                p.setStyle(Paint.Style.STROKE);
                path.reset();
                path.moveTo(4.8f * d, h - 6.2f * d);
                path.lineTo(8.8f * d, h - 11f * d);
                path.lineTo(11.8f * d, h - 8f * d);
                path.lineTo(13.6f * d, h - 9.8f * d);
                path.lineTo(16.2f * d, h - 6.2f * d);
                cv.drawPath(path, p);
            } else if (kind == 4) {   // 电脑：显示器 + 底座
                p.setStyle(Paint.Style.STROKE);
                p.setStrokeWidth((on ? 2.0f : 1.65f) * d);
                cv.drawRoundRect(new RectF(2f * d, 3.6f * d, w - 2f * d, h - 6.8f * d), 2.5f * d, 2.5f * d, p);
                cv.drawLine(w / 2f, h - 6.8f * d, w / 2f, h - 3.6f * d, p);
                cv.drawLine(w * 0.30f, h - 3.6f * d, w * 0.70f, h - 3.6f * d, p);
            } else if (kind == 3) {   // 我的：头 + 肩
                p.setStyle(Paint.Style.STROKE);
                p.setStrokeWidth((on ? 2.0f : 1.65f) * d);
                cv.drawCircle(w / 2f, 7.2f * d, 3.4f * d, p);
                path.reset();
                path.moveTo(4f * d, h - 3f * d);
                path.cubicTo(4f * d, h - 8.4f * d, w - 4f * d, h - 8.4f * d, w - 4f * d, h - 3f * d);
                cv.drawPath(path, p);
            } else {
                p.setStyle(Paint.Style.STROKE);
                p.setStrokeWidth((on ? 2.0f : 1.65f) * d);
                float r = Math.min(w, h) / 2f - 2.2f * d;
                cv.drawCircle(w / 2f, h / 2f, r, p);
                path.reset();
                float cy = h / 2f, x0 = w / 2f - r * 0.62f;
                path.moveTo(x0, cy);
                path.lineTo(x0 + r * 0.38f, cy);
                path.lineTo(x0 + r * 0.62f, cy - r * 0.55f);
                path.lineTo(x0 + r * 0.86f, cy + r * 0.55f);
                path.lineTo(x0 + r * 1.05f, cy);
                path.lineTo(x0 + r * 1.24f, cy);
                cv.drawPath(path, p);
            }
            cv.restore();
            if (dot != 0) {
                p.setStyle(Paint.Style.FILL);
                p.setColor(bgc);
                cv.drawCircle(W / 2f + 11 * d, 5.5f * d, 5.5f * d, p);
                p.setColor(dot);
                cv.drawCircle(W / 2f + 11 * d, 5.5f * d, 4f * d, p);
            }
        }
    }

    /** 已暂停时「恢复」高亮成主色，没暂停时是灰的。 */
    private void updateBar(boolean paused) {
        ui.styleButton(bResume, paused ? Ui.B_PRIMARY : Ui.B_GHOST);
    }

    // ---------- 取数据（后台）与刷新（主线程） ----------

    private void fetch() {
        if (!resumed || fetching) return;
        fetching = true;
        final Context app = getApplicationContext();
        try {
            ex.execute(new Runnable() {
                @Override public void run() {
                    JSONObject rep = null, cfg = null, rec = null;
                    String err = null;
                    try { rep = Report.build(app); } catch (Throwable t) { err = t.toString(); }
                    try { cfg = ConfigWatch.readConfig(app); } catch (Throwable ignored) { }
                    try { rec = Rec.status(app); } catch (Throwable ignored) { }   // 读文件，只能在这里（后台线程）读
                    remoteOk = RemoteCtl.tcpOk();
                    remoteDebugOn = !remoteOk && RemoteCtl.debugOn(app);
                    if (remoteOk) { try { app.getSharedPreferences("gc_ui", MODE_PRIVATE).edit().putBoolean("remote_seen", true).apply(); } catch (Throwable ignored) { } }
                    final JSONObject fr = rep == null ? new JSONObject() : rep, fc = cfg, frec = rec;
                    final String fe = err;
                    runOnUiThread(new Runnable() {
                        @Override public void run() { done(fr, fc, frec, fe); }
                    });
                }
            });
        } catch (Throwable t) {
            fetching = false;
        }
    }

    private void done(JSONObject rep, JSONObject cfg, JSONObject rec, String err) {
        fetching = false;
        if (isFinishing() || isDestroyed()) return;
        try {
            // 电脑那边换了口味（比如从可爱换成科幻）：页面内容已经换了，外壳也跟着换，不然会一半深一半浅
            if (resumed && !(tab == T_STORY && story != null && story.immersive())
                    && !MeView.skinOf(getApplicationContext()).equals(shellSkin)) { recreate(); return; }
        } catch (Throwable ignored) { }
        try { updateBadge(rep, err); } catch (Throwable ignored) { }
        if (tab == T_STATUS && !simple) {       // 简洁模式的「我的」是网页，自己取数自己画
            try {
                render(rep, cfg, rec, err);
            } catch (Throwable t) {
                Store.log(this, "首页渲染失败 " + t);
            }
        }
        if (!resumed) return;
        if (again) { again = false; fetch(); }
        else h.postDelayed(loop, tab == T_STATUS && !simple ? REFRESH_MS : 60_000L);   // 不在状态页时只为标签上的提醒点，一分钟看一次
    }

    /** 做完一个操作后马上刷新一次（正在取数就等它完了再取一次）。 */
    private void refreshNow() {
        lastSig = "";
        force = true;
        if (fetching) { again = true; return; }
        h.removeCallbacks(loop);
        fetch();
    }

    private void render(JSONObject rep, JSONObject cfg, JSONObject rec, String err) {
        long now = System.currentTimeMillis();
        String sig = signature(rep, cfg, rec, err, now);
        if (sig.equals(lastSig)) return;   // 没变就不重画，滚动位置和点按都不被打断
        if (!force && now - lastTouchMs < 2000) return;   // 手指刚碰过屏，等下一轮再画
        force = false;
        lastSig = sig;

        long t = rep.has("t") && !rep.isNull("t") ? rep.optLong("t", now) : now;
        String ver = str(rep, "version");
        if (ver == null) ver = appVersion();
        subtitle.setText(new SimpleDateFormat("HH:mm", Locale.US).format(new Date(t)) + " 更新" + (ver == null ? "" : " · v" + ver));

        long until = pausedUntil(rep, cfg);
        boolean paused = until > now;

        content.removeAllViews();
        try { buildBanner(rep, err, paused ? until : 0); } catch (Throwable x) { errCard("总状态", x); }
        try { buildRemote(); } catch (Throwable x) { errCard("远程控制", x); }
        try { buildProblems(rep, cfg == null); } catch (Throwable x) { errCard("问题", x); }
        if (simple) {   // 简洁模式：只留「好不好、在不在录、电脑来没来取」三样，别的收进专业模式
            try { buildSimpleRec(rec, cfg); } catch (Throwable x) { errCard("录音", x); }
            try { buildSimpleSync(rep, now); } catch (Throwable x) { errCard("和电脑的连接", x); }
            try { buildModeSwitch(); } catch (Throwable ignored) { }
            try { updateBar(paused); } catch (Throwable ignored) { }
            return;
        }
        boolean hasGlass = cfg == null || !cfg.optString("mac", "").trim().isEmpty();   // 没配眼镜地址就不画眼镜卡（读不到配置时照旧画）
        JSONObject gObj = obj(rep, "glasses");
        boolean glassLow = (cfg != null && cfg.optBoolean("glasses_low_priority", false)) || gObj.optBoolean("low_priority", false);
        boolean glassLinked = Boolean.TRUE.equals(flag(gObj, "connected"));
        if (hasGlass && (!glassLow || glassLinked)) {
            try { buildGlasses(rep, now); } catch (Throwable x) { errCard("眼镜", x); }
        }
        try { buildRec(rec, cfg, now); } catch (Throwable x) { errCard("录音", x); }
        try { buildPhone(rep); } catch (Throwable x) { errCard("手机", x); }
        try { buildPower(rep); } catch (Throwable x) { errCard("耗电", x); }
        try { buildRecords(rep, now); } catch (Throwable x) { errCard("别的记录", x); }
        try { buildSync(rep, now); } catch (Throwable x) { errCard("同步与积压", x); }
        if (hasGlass && glassLow && !glassLinked) {
            try { buildGlasses(rep, now); } catch (Throwable x) { errCard("眼镜", x); }
        }
        try { buildModules(rep, cfg); } catch (Throwable x) { errCard("模块", x); }
        try { buildModeSwitch(); } catch (Throwable ignored) { }
        try { updateBar(paused); } catch (Throwable ignored) { }
    }

    // ---------- 简洁模式的两张卡片，和「简洁 / 专业」切换 ----------

    private void buildSimpleRec(JSONObject rec, JSONObject cfg) {
        JSONObject r = rec == null ? new JSONObject() : rec;
        Boolean en = flag(r, "enabled");
        if (en == null && cfg != null) en = flag(cfg, "mod_rec");
        String state = en != null && !en ? "off" : str(r, "state");
        boolean off = state == null || "off".equals(state);
        LinearLayout c = section("录音");
        String txt;
        int col = ui.text;
        if (off) txt = "没有打开";
        else if ("recording".equals(state)) { txt = "正在录"; col = ui.ok; }
        else { String reason = str(r, "state_reason"); txt = reason != null ? reason : recStateText(state); }
        kv(c, "现在", txt, col, null);
        TextView d = ui.tv(off ? "想把说过的话、打过的电话也记进连环画，对电脑上的 AI 助手说一句「打开录音」。"
                : "不想录的时候，点下面的「暂停 1 小时」或「今天先不记」。", 13, ui.sub, Ui.W_REG);
        d.setLineSpacing(0, 1.2f);
        d.setPadding(0, ui.dp(2), 0, ui.dp(12));
        c.addView(d);
    }

    private void buildSimpleSync(JSONObject rep, long now) {
        JSONObject s = obj(rep, "sync");
        LinearLayout c = section("和电脑的连接");
        long pull = ms(s.opt("last_pull_ms"));
        if (pull > 0) {
            boolean late = now - pull > 24 * 3600_000L;
            kv(c, "电脑上次来取内容", ago(now - pull), late ? ui.warn : ui.ok,
                    late ? "超过一天没来取了。打开电脑、和手机连同一个 Wi-Fi 就会自动补上。" : null);
        } else {
            kv(c, "电脑上次来取内容", "还没有来过", ui.sub, "装好以后电脑会每半小时自动来取一次。");
        }
    }

    /** 状态页最底下的一行：在简洁和专业之间切换。写进 config.json 的 ui_mode，所以电脑端也能替用户设。 */
    private void buildModeSwitch() {
        final boolean toPro = simple;
        TextView b = ui.button(toPro ? "切换到专业模式（看全部细节和开关）" : "切换到简洁模式", Ui.B_GHOST, new View.OnClickListener() {
            @Override public void onClick(View v) { setMode(toPro); }
        });
        b.setTextSize(14);
        content.addView(b, ui.lp(ViewGroup.LayoutParams.MATCH_PARENT, ui.dp(48), 0, 12, 0, 0));
    }

    private void setMode(final boolean pro) {
        final Context app = getApplicationContext();
        try {
            act.execute(new Runnable() {
                @Override public void run() {
                    try { ConfigWatch.patchConfig(app, new JSONObject().put("ui_mode", pro ? "pro" : "simple"), "ui", null); } catch (Throwable ignored) { }
                    runOnUiThread(new Runnable() {
                        @Override public void run() {
                            if (isFinishing() || isDestroyed()) return;
                            lastTab = T_STATUS;
                            recreate();
                        }
                    });
                }
            });
        } catch (Throwable ignored) { }
    }

    /** 切换全局皮肤：swiss（瑞士精工）/ aurora（液态极光）/ pop（波普画报）。写进 config.json 并刷新小组件与外壳。 */
    private void setSkin(final String raw) {
        final String skin = "aurora".equals(raw) ? "aurora" : "pop".equals(raw) ? "pop" : "swiss";
        final Context app = getApplicationContext();
        try {
            act.execute(new Runnable() {
                @Override public void run() {
                    try { ConfigWatch.patchConfig(app, new JSONObject().put("ui_skin", skin), "ui", null); } catch (Throwable ignored) { }
                    try { StoryWidget.refresh(app); } catch (Throwable ignored) { }
                    runOnUiThread(new Runnable() {
                        @Override public void run() {
                            if (isFinishing() || isDestroyed()) return;
                            lastTab = tab;
                            recreate();
                        }
                    });
                }
            });
        } catch (Throwable ignored) { }
    }

    private String signature(JSONObject rep, JSONObject cfg, JSONObject rec, String err, long now) {
        String r;
        try {
            JSONObject c = new JSONObject(rep.toString());
            c.remove("t");
            c.remove("iso");
            r = c.toString();
        } catch (Throwable t) {
            r = rep.toString();
        }
        return r + "|" + (cfg == null ? "nocfg" : cfg.toString()) + "|" + recSig(rec) + "|" + err + "|" + remoteOk + remoteMsg + "|" + (now / 30000);   // 每 30 秒也重画一次，让「几分钟前」跟着走
    }

    private String appVersion() {
        try { return getPackageManager().getPackageInfo(getPackageName(), 0).versionName; } catch (Throwable t) { return null; }
    }

    /** 暂停到哪个时刻：config 里的 pause_until_ms 最准，读不到再看报告。 */
    static long pausedUntil(JSONObject rep, JSONObject cfg) {
        if (cfg != null) return cfg.optLong("pause_until_ms", 0);
        return ms(obj(rep, "glasses").opt("paused_until"));
    }

    // ---------- 各块 ----------

    private void buildBanner(JSONObject rep, String err, long pausedUntil) {
        String light = str(rep, "light");
        String reason = str(rep, "light_reason");
        int fill, fg, dot;
        String text;
        if ("green".equals(light)) {
            fill = ui.okBanner; fg = 0xFFFFFFFF; dot = 0xFFFFFFFF;
            text = reason == null || reason.equals("正常") ? "一切正常" : reason;
        } else if ("yellow".equals(light)) {
            fill = ui.warnFill; fg = 0xFF2B1D00; dot = 0xFF2B1D00;
            text = reason == null ? "需要留意" : reason;
        } else if ("red".equals(light)) {
            fill = ui.badBanner; fg = 0xFFFFFFFF; dot = 0xFFFFFFFF;
            text = reason == null ? "有问题要处理" : reason;
        } else {
            fill = ui.surface2; fg = ui.text; dot = ui.off;
            text = "暂时读不到状态";
        }
        if (err != null) { fill = ui.badBanner; fg = 0xFFFFFFFF; dot = 0xFFFFFFFF; text = "读取状态失败：" + clip(err, 80); }

        LinearLayout b = ui.hbox();
        b.setGravity(Gravity.CENTER_VERTICAL);
        b.setBackground(ui.shape(fill, 0, 0, 16));
        b.setPadding(ui.dp(18), ui.dp(16), ui.dp(18), ui.dp(16));
        b.addView(new Ui.Dot(this, dot), ui.lp(ui.dp(12), ui.dp(12), 0, 0, 14, 0));
        LinearLayout col = ui.vbox();
        TextView t1 = ui.tv(text, 19, fg, Ui.W_BOLD);
        t1.setLineSpacing(0, 1.1f);
        col.addView(t1);
        if (pausedUntil > 0) {
            TextView t2 = ui.tv("已暂停到 " + fmtTime(pausedUntil), 14, fg, Ui.W_MED);
            t2.setPadding(0, ui.dp(2), 0, 0);
            col.addView(t2);
        }
        b.addView(col, ui.lpw(1f));
        content.addView(b, cardLp());
    }

    /** 远程控制（电脑经 adb 5555 操作手机）断了：红卡片加「恢复远程控制」按钮；没断就不占地方。
     *  只在 5555 以前连通过（remote_seen）才报「断了」：新装、只用 USB 的人从来没开过无线调试，不该一装上就看到红色「连接失败」。 */
    private void buildRemote() {
        if (remoteOk) { remoteMsg = ""; return; }
        try { if (!getSharedPreferences("gc_ui", MODE_PRIVATE).getBoolean("remote_seen", false)) return; } catch (Throwable ignored) { }
        LinearLayout c = ui.card();
        c.setPadding(ui.dp(16), ui.dp(14), ui.dp(16), ui.dp(14));
        LinearLayout row = ui.hbox();
        row.addView(new Ui.Dot(this, ui.badFill), ui.lp(ui.dp(10), ui.dp(10), 0, 7, 12, 0));
        LinearLayout col = ui.vbox();
        col.addView(ui.tv("连接失败，无法远程控制", 17, ui.text, Ui.W_BOLD));
        String hint = remoteMsg;
        if (hint.isEmpty()) {
            hint = remoteDebugOn
                    ? "已在后台自动打开无线调试，电脑很快会接手恢复，好了这里会自己消失。"
                    : "手机重启或没电关机过，电脑连不上了。连着 Wi-Fi 时后台会自动尝试恢复，也可点下面按钮立即重试。";
        }
        TextView d = ui.tv(hint, 14, ui.sub, Ui.W_REG);
        d.setLineSpacing(0, 1.1f);
        d.setPadding(0, ui.dp(4), 0, 0);
        col.addView(d);
        row.addView(col, ui.lpw(1f));
        c.addView(row);
        c.addView(ui.button("恢复远程控制", Ui.B_PRIMARY, new View.OnClickListener() {
            @Override public void onClick(View v) {
                remoteMsg = "正在打开无线调试…";
                refreshNow();
                final Context app = getApplicationContext();
                ex.execute(new Runnable() {
                    @Override public void run() {
                        final String m = RemoteCtl.restore(app);
                        runOnUiThread(new Runnable() { @Override public void run() { remoteMsg = m; refreshNow(); } });
                    }
                });
            }
        }), ui.lp(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT, 0, 12, 0, 0));
        content.addView(c, cardLp());
    }

    private void buildProblems(JSONObject rep, boolean cfgBad) {
        JSONArray arr = rep.optJSONArray("problems");
        List<JSONObject> reds = new ArrayList<>(), others = new ArrayList<>();
        if (arr != null) {
            for (int i = 0; i < arr.length(); i++) {
                JSONObject p = arr.optJSONObject(i);
                if (p == null) continue;
                if ("red".equals(str(p, "level"))) reds.add(p); else others.add(p);
            }
        }
        reds.addAll(others);
        if (reds.isEmpty() && !cfgBad) return;   // 没问题就不占地方，横幅已经说了「一切正常」
        LinearLayout c = ui.card();
        c.setPadding(ui.dp(16), ui.dp(12), ui.dp(16), ui.dp(12));
        int n = reds.size() + (cfgBad ? 1 : 0);
        TextView title = ui.tv("需要处理 · " + n + " 项", 16, ui.text, Ui.W_BOLD);
        title.setPadding(0, 0, 0, ui.dp(6));
        c.addView(title);
        boolean anyFix = false;
        int shown = 0;
        if (cfgBad) {
            problemRow(c, "red", "config.json 读不了（格式可能坏了），设置和开关暂时不能用");
            shown++;
        }
        for (JSONObject p : reds) {
            if (shown >= 30) break;
            String text = str(p, "text");
            if (str(p, "fix_app") != null || str(p, "fix_adb") != null) anyFix = true;
            problemRow(c, str(p, "level"), text == null ? DASH : text);
            shown++;
        }
        if (anyFix) {
            TextView f = ui.tv("让 AI 修：app.py fix", 13, ui.sub, Ui.W_REG);
            f.setPadding(0, ui.dp(6), 0, 0);
            c.addView(f);
        }
        content.addView(c, cardLp());
    }

    private void problemRow(LinearLayout c, String level, String text) {
        boolean red = "red".equals(level);
        LinearLayout row = ui.hbox();
        row.setPadding(0, ui.dp(6), 0, ui.dp(6));
        row.addView(new Ui.Dot(this, red ? ui.badFill : ui.warnFill), ui.lp(ui.dp(10), ui.dp(10), 0, 7, 12, 0));
        TextView t = ui.tv(text, 16, ui.text, Ui.W_REG);
        t.setLineSpacing(0, 1.1f);
        row.addView(t, ui.lpw(1f));
        c.addView(row);
    }

    private void buildGlasses(JSONObject rep, long now) {
        JSONObject g = obj(rep, "glasses");
        Double bat = num(g, "battery");
        String linkState = str(g, "link_state");
        Boolean conn = flag(g, "connected");
        boolean linked = conn != null ? conn : "connected".equals(linkState);
        boolean lowPrio = Boolean.TRUE.equals(flag(g, "low_priority"));
        String modeText = str(g, "mode_text");
        String rec = str(g, "recording");
        String linkText = str(g, "link_text");
        boolean hasAny = bat != null || modeText != null || conn != null || linkState != null || rec != null;

        LinearLayout c = ui.card();
        c.setPadding(ui.dp(16), ui.dp(14), ui.dp(16), ui.dp(4));
        content.addView(c, cardLp());

        // 标题行：眼镜 ........ 已连接
        LinearLayout tr = ui.hbox();
        tr.setGravity(Gravity.CENTER_VERTICAL);
        tr.addView(ui.tv("眼镜", 16, ui.text, Ui.W_BOLD), ui.lpw(1f));
        if (conn != null || linkState != null) {
            String ps = linked ? "已连接" : "bt_off".equals(linkState) ? "蓝牙没开" : "未连接";
            tr.addView(linked ? ui.pill(ps, ui.ok, ui.okSoft)
                    : lowPrio ? ui.pill(ps, ui.sub, ui.surface2)
                    : ui.pill(ps, ui.warn, ui.warnSoft));
        }
        c.addView(tr);
        if (!hasAny) {
            TextView e = ui.tv("暂无数据", 15, ui.sub, Ui.W_REG);
            e.setPadding(0, ui.dp(10), 0, ui.dp(14));
            c.addView(e);
            return;
        }

        if (bat != null) {
            int level = (int) Math.round(bat);
            int numColor = !linked ? ui.sub : ui.text;
            int barColor = level > 40 ? ui.okFill : level >= 25 ? ui.warnFill : ui.badFill;
            Boolean chg = flag(g, "charging");

            LinearLayout nr = ui.hbox();
            nr.setGravity(Gravity.BOTTOM);
            SpannableStringBuilder sb = new SpannableStringBuilder(level + "%");
            sb.setSpan(new RelativeSizeSpan(0.42f), sb.length() - 1, sb.length(), Spanned.SPAN_EXCLUSIVE_EXCLUSIVE);
            TextView big = ui.tv(sb, 56, numColor, Ui.W_MED);
            big.setIncludeFontPadding(false);
            nr.addView(big);
            if (chg != null && chg) {
                LinearLayout cg = ui.hbox();
                cg.setGravity(Gravity.CENTER_VERTICAL);
                cg.addView(new Ui.Bolt(this, ui.ok), ui.lp(ui.dp(14), ui.dp(18), 0, 0, 2, 0));
                cg.addView(ui.tv("充电中", 14, ui.ok, Ui.W_MED));
                nr.addView(cg, ui.lp(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT, 12, 0, 0, 9));
            }
            LinearLayout.LayoutParams nlp = ui.lp(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT, 0, 10, 0, 0);
            c.addView(nr, nlp);

            c.addView(new Ui.Bar(this, level / 100f, barColor, ui.track), ui.lp(ViewGroup.LayoutParams.MATCH_PARENT, ui.dp(10), 0, 10, 0, 0));

            String bt = str(g, "battery_text");
            if (bt == null) {   // 报告没给文字时自己拼
                long at = ms(g.opt("battery_at"));
                String hm = at > 0 ? fmtTime(g.opt("battery_at")) : null;
                if (hm != null) bt = linked ? level + "%，" + hm + " 读取" : "上次读到 " + level + "%，" + hm;
            }
            if (bt != null) {
                TextView t = ui.tv(bt, 13, ui.sub, Ui.W_REG);
                t.setPadding(0, ui.dp(6), 0, 0);
                c.addView(t);
            }
        }

        // 状态胶囊：模式、录像/录音
        if (modeText != null || rec != null) {
            LinearLayout pr = ui.hbox();
            pr.setGravity(Gravity.CENTER_VERTICAL);
            if (modeText != null) {
                TextView mp = ui.pill(modeText, ui.text, ui.surface2);
                mp.setMaxWidth(ui.dp(230));
                mp.setSingleLine(true);
                mp.setEllipsize(TextUtils.TruncateAt.END);
                pr.addView(mp);
            }
            if (rec != null) {
                String rt = rec.equals("video") ? "正在录像" : rec.equals("audio") ? "正在录音" : "正在录制";
                pr.addView(ui.pill(rt, ui.warn, ui.warnSoft), ui.lp(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT, 8, 0, 0, 0));
            }
            c.addView(pr, ui.lp(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT, 0, 12, 0, 0));
        }
        if (!linked && linkText != null && (conn != null || linkState != null)) {
            TextView lt = ui.tv(linkText, 13, lowPrio ? ui.sub : ui.warn, Ui.W_REG);
            lt.setPadding(0, ui.dp(8), 0, 0);
            lt.setLineSpacing(0, 1.1f);
            c.addView(lt);
        }
        // 没连上又该连的时候：给一个「重新连接眼镜」按钮（本人 10-15 20:45：眼镜关机开机后没自动连上，我没有手动连接的方式）
        String gmode = str(g, "mode");
        boolean shouldLink = gmode != null && !"night".equals(gmode) && !"home".equals(gmode) && !"paused".equals(gmode) && !"disabled".equals(gmode);
        if (!linked && shouldLink && !"bt_off".equals(linkState)) {
            TextView rb = ui.button(lowPrio ? "手动连接眼镜" : "重新连接眼镜", lowPrio ? Ui.B_GHOST : Ui.B_PRIMARY, new View.OnClickListener() {
                @Override public void onClick(View v) {
                    kickGlasses(true);
                }
            });
            c.addView(rb, ui.lp(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT, 0, 12, 0, 0));
            if (!lowPrio && resumed && System.currentTimeMillis() - lastAutoKick > 60_000L) { lastAutoKick = System.currentTimeMillis(); kickGlasses(false); }   // 低权重模式下不在打开页面时自动触发重连
        }

        // 三个小指标
        Double shots = num(g, "shots_today");
        Double pend = num(g, "pending");
        long nw = ms(g.opt("next_wake"));
        if (shots != null || pend != null || nw > 0) {
            c.addView(ui.hline(), ui.lp(ViewGroup.LayoutParams.MATCH_PARENT, 1, 0, 14, 0, 0));
            LinearLayout mr = ui.hbox();
            if (shots != null) mr.addView(metric(Math.round(shots) + " 张", "今天拍摄", ui.text), ui.lpw(1f));
            if (pend != null) mr.addView(metric(Math.round(pend) + " 张", "待传", pend >= 100 ? ui.warn : ui.text), ui.lpw(1f));
            if (nw > 0) mr.addView(metric(fmtTime(g.opt("next_wake")), "下次检查", ui.text), ui.lpw(1f));
            mr.setPadding(0, ui.dp(12), 0, ui.dp(12));
            c.addView(mr);
        }

        // 更多：信号、固件、上次拍照、上次传输（空的不显示）
        LinearLayout more = ui.vbox();
        Double rssi = num(g, "rssi");
        if (rssi != null && rssi != 0) kv(more, "信号", Math.round(rssi) + " dBm", ui.text);
        kv(more, "固件", str(g, "firmware"), ui.text);
        long ls = ms(g.opt("last_shot"));
        if (ls > 0) kv(more, "上次拍照", fmtTime(g.opt("last_shot")) + " · " + ago(now - ls), ui.text);
        long lx = ms(g.opt("last_transfer"));
        if (lx > 0) kv(more, "上次传输", fmtTime(g.opt("last_transfer")) + " · " + ago(now - lx), ui.text);
        if (more.getChildCount() > 0) {
            c.addView(ui.hline(), ui.lp(ViewGroup.LayoutParams.MATCH_PARENT, 1, 0, 0, 0, 0));
            addFold(c, "glasses_more", "更多信息", more);
        }
    }

    private long lastAutoKick = 0;

    /** 叫醒服务马上去找眼镜、连上；toast=true 是本人点了按钮。 */
    private void kickGlasses(boolean toast) {
        try {
            startForegroundService(new Intent(this, CamService.class).setAction("tick"));
            if (toast) Toast.makeText(this, "正在找眼镜，约 10 秒。眼镜要先开机、戴在身边。", Toast.LENGTH_LONG).show();
        } catch (Throwable t) {
            if (toast) Toast.makeText(this, "没能叫醒服务：" + t.getMessage(), Toast.LENGTH_LONG).show();
        }
    }

    private View metric(String value, String label, int color) {
        LinearLayout m = ui.vbox();
        m.addView(ui.tv(value, 20, color, Ui.W_MED));
        TextView l = ui.tv(label, 13, ui.sub, Ui.W_REG);
        l.setPadding(0, ui.dp(2), 0, 0);
        m.addView(l);
        return m;
    }

    // ---------- 录音卡片（数据来自 Rec.status，见 RECORDING.md §3）----------

    /** 录音状态的签名：只取显示用到的字段，时长按分钟取整，心跳时刻这类每 10 秒变的不算，免得每轮都重画。 */
    private static String recSig(JSONObject r) {
        if (r == null) return "norec";
        try {
            JSONObject c = new JSONObject();
            for (String k : new String[]{"enabled", "state", "state_reason", "file", "source", "bitrate_kbps", "rate", "today_pause_count", "silenced", "seg_start_ms"}) {
                if (r.has(k)) c.put(k, r.get(k));
            }
            JSONObject tp = r.optJSONObject("today_pauses");
            if (tp != null) c.put("tp", tp);
            c.put("off_min", r.optLong("offset_ms", 0) / 60000).put("today_min", r.optLong("today_rec_ms", 0) / 60000).put("down_min", r.optLong("down_ms", 0) / 60000);
            return c.toString();
        } catch (Throwable t) {
            return "recsig:" + System.nanoTime();
        }
    }

    private static final String[][] REC_SOURCES = {
            {"voice_recognition", "语音识别"}, {"mic", "普通麦克风"}, {"camcorder", "摄像头方向麦克风"}, {"unprocessed", "未处理原始声音"}};

    private static String recStateText(String state) {
        if (state == null) return "读不到录音状态";
        switch (state) {
            case "recording": return "正在录音";
            case "paused": return "录音已暂停";
            case "night": return "夜间不录";
            case "stopped": return "录音已停止";
            case "down": return "该录但没在录";
            case "error": return "录音出错";
            case "starting": return "正在启动录音";
            case "off": return "录音模块未开启";
            default: return state;
        }
    }

    private void buildRec(JSONObject rec, JSONObject cfg, long now) {
        JSONObject r = rec == null ? new JSONObject() : rec;
        Boolean en = flag(r, "enabled");
        if (en == null && cfg != null) en = flag(cfg, "mod_rec");
        String state = en != null && !en ? "off" : str(r, "state");

        LinearLayout c = ui.card();
        c.setPadding(ui.dp(16), ui.dp(14), ui.dp(16), ui.dp(16));
        content.addView(c, cardLp());
        c.addView(ui.tv("录音", 16, ui.text, Ui.W_BOLD));

        // 状态灯 + 一行大字（用 state_reason；没有就用状态的默认说法）
        int dot = ui.off, fg = ui.text;
        if (state != null) {
            switch (state) {
                case "recording": dot = ui.okFill; break;
                case "paused": case "starting": dot = ui.warnFill; break;
                case "down": case "error": dot = ui.badFill; fg = ui.bad; break;
                default: break;   // night / stopped / off：灰
            }
        }
        String reason = "off".equals(state) ? "录音模块未开启" : str(r, "state_reason");
        if (reason == null) reason = recStateText(state);
        LinearLayout sr = ui.hbox();
        sr.setGravity(Gravity.CENTER_VERTICAL);
        sr.addView(new Ui.Dot(this, dot), ui.lp(ui.dp(14), ui.dp(14), 0, 0, 12, 0));
        TextView big = ui.tv(reason, 20, fg, Ui.W_BOLD);
        big.setLineSpacing(0, 1.1f);
        big.setMaxLines(3);
        big.setEllipsize(TextUtils.TruncateAt.END);
        sr.addView(big, ui.lpw(1f));
        c.addView(sr, ui.lp(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT, 0, 10, 0, 0));

        if ("off".equals(state)) {
            TextView d = ui.tv("全天自动录音，存成小文件。夜里在家自动停；来电和语音通话占用麦克风时自动暂停，结束后接着录。", 14, ui.sub, Ui.W_REG);
            d.setLineSpacing(0, 1.15f);
            d.setPadding(ui.dp(26), ui.dp(6), 0, 0);
            c.addView(d);
            c.addView(ui.hline(), ui.lp(ViewGroup.LayoutParams.MATCH_PARENT, 1, 0, 12, 0, 0));
            LinearLayout link = ui.hbox();
            link.setGravity(Gravity.CENTER_VERTICAL);
            link.setMinimumHeight(ui.dp(52));
            link.setClickable(true);
            link.setBackground(ui.press(0, ui.surface2, 0, 0, 8));
            link.addView(ui.tv("去设置里打开", 16, ui.accent, Ui.W_MED), ui.lpw(1f));
            link.addView(new Ui.Chevron(this, Ui.RIGHT, ui.accent), new LinearLayout.LayoutParams(ui.dp(24), ui.dp(24)));
            final boolean glassOn = cfg != null && !cfg.optString("mac", "").trim().isEmpty();
            link.setOnClickListener(new View.OnClickListener() {
                @Override public void onClick(View v) {
                    Intent it = new Intent(MainActivity.this, SettingsActivity.class);
                    if (glassOn) it.putExtra("open_group", Defaults.G_REC);   // 有眼镜：简要页最上面是眼镜拍照，直接去详细页的录音分组；没眼镜：简要页第一项就是全天录音
                    startActivity(it);
                }
            });
            c.addView(link, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
            return;
        }
        if (state == null) {   // 开着（或不确定）但读不到状态：不留空白
            TextView d = ui.tv("暂时读不到录音状态，几秒后会自动刷新。今天已录 " + DASH + "，暂停 " + DASH + " 次。", 14, ui.sub, Ui.W_REG);
            d.setPadding(ui.dp(26), ui.dp(6), 0, 0);
            c.addView(d);
            return;
        }

        // 停了多久（只有 down / error 才有）
        Double down = num(r, "down_ms");
        if (down != null && down >= 60_000 && ("down".equals(state) || "error".equals(state))) {
            TextView d = ui.tv("已经 " + durText(down) + "没录上", 14, ui.bad, Ui.W_MED);
            d.setPadding(ui.dp(26), ui.dp(4), 0, 0);
            c.addView(d);
        }

        // 今天：已录时长 + 暂停次数（两个大数）
        Double todayMs = num(r, "today_rec_ms");
        Double pauses = num(r, "today_pause_count");
        LinearLayout mr = ui.hbox();
        mr.addView(bigMetric(todayMs == null ? null : bigDur(todayMs), "今天已录"), ui.lpw(1.6f));
        mr.addView(bigMetric(pauses == null ? null : bigCount(Math.round(pauses)), "暂停"), ui.lpw(1f));
        c.addView(mr, ui.lp(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT, 0, 16, 0, 0));
        JSONObject tp = r.optJSONObject("today_pauses");
        if (tp != null && tp.length() > 0) {
            StringBuilder sb = new StringBuilder("电话 ").append(tp.optInt("call", 0)).append(" 次 · 语音通话 ").append(tp.optInt("voip", 0)).append(" 次 · 其他 ").append(tp.optInt("other", 0)).append(" 次");
            if (tp.optInt("manual", 0) > 0) sb.append(" · 手动 ").append(tp.optInt("manual", 0)).append(" 次");
            TextView t = ui.tv(sb.toString(), 13, ui.sub, Ui.W_REG);
            t.setPadding(0, ui.dp(6), 0, 0);
            c.addView(t);
        }

        // 当前段：从几点几分几秒起、已录多久；下面一行小字写音源和码率
        c.addView(ui.hline(), ui.lp(ViewGroup.LayoutParams.MATCH_PARENT, 1, 0, 12, 0, 0));
        LinearLayout seg = ui.vbox();
        String segText = null;
        if ("recording".equals(state)) {
            String start = segStart(str(r, "file"), ms(r.opt("seg_start_ms")), now);
            Double off = num(r, "offset_ms");
            segText = (start == null ? DASH : start + " 起") + " · 已录 " + (off == null ? DASH : durText(off));
        }
        kv(seg, "当前段", segText == null ? DASH : segText, ui.text);
        c.addView(seg, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        String src = str(r, "source");
        if (src != null) for (String[] f : REC_SOURCES) if (f[0].equals(src)) src = f[1];
        Double kbps = num(r, "bitrate_kbps");
        Double rate = num(r, "rate");
        TextView st = ui.tv("音源 " + (src == null ? DASH : src) + " · " + (kbps == null ? DASH : Math.round(kbps)) + " kbps" + (rate == null ? "" : " · " + fmtKhz(rate)), 13, ui.sub, Ui.W_REG);
        st.setPadding(0, ui.dp(2), 0, 0);
        c.addView(st);

        // 按钮：暂停 10 分钟 / 继续
        boolean needResume = "paused".equals(state) || "stopped".equals(state) || "down".equals(state) || "error".equals(state);
        LinearLayout br = ui.hbox();
        br.addView(ui.button("暂停 10 分钟", Ui.B_OUTLINE, new View.OnClickListener() {
            @Override public void onClick(View v) { recCommand("pause", 10); }
        }), ui.lp(0, ui.dp(52), 0, 0, 6, 0, 1f));
        br.addView(ui.button("继续", needResume ? Ui.B_PRIMARY : Ui.B_GHOST, new View.OnClickListener() {
            @Override public void onClick(View v) { recCommand("resume", 0); }
        }), ui.lp(0, ui.dp(52), 6, 0, 0, 0, 1f));
        c.addView(br, ui.lp(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT, 0, 14, 0, 0));
    }

    /** 大数字 + 下面一行小标签；value 为空显示「—」。 */
    private View bigMetric(CharSequence value, String label) {
        LinearLayout m = ui.vbox();
        TextView v = ui.tv(value == null ? DASH : value, 30, ui.text, Ui.W_MED);
        v.setIncludeFontPadding(false);
        m.addView(v);
        TextView l = ui.tv(label, 14, ui.sub, Ui.W_REG);
        l.setPadding(0, ui.dp(4), 0, 0);
        m.addView(l);
        return m;
    }

    /** 「5 小时 12 分」：数字大、单位小。 */
    private CharSequence bigDur(double ms) {
        long min = Math.max(0, (long) (ms / 60000.0));
        SpannableStringBuilder sb = new SpannableStringBuilder();
        if (min >= 60) {
            unitSpan(sb, String.valueOf(min / 60), " 小时 ");
            unitSpan(sb, String.valueOf(min % 60), " 分");
        } else {
            unitSpan(sb, String.valueOf(min), " 分钟");
        }
        return sb;
    }

    private CharSequence bigCount(long n) {
        SpannableStringBuilder sb = new SpannableStringBuilder();
        unitSpan(sb, String.valueOf(n), " 次");
        return sb;
    }

    private static void unitSpan(SpannableStringBuilder sb, String num, String unit) {
        sb.append(num);
        int a = sb.length();
        sb.append(unit);
        sb.setSpan(new RelativeSizeSpan(0.5f), a, sb.length(), Spanned.SPAN_EXCLUSIVE_EXCLUSIVE);
    }

    /** 「23 分钟」「1 小时 5 分」「不到 1 分钟」。 */
    private static String durText(double ms) {
        long min = (long) (ms / 60000.0);
        if (min < 1) return "不到 1 分钟";
        if (min < 60) return min + " 分钟";
        return (min / 60) + " 小时 " + (min % 60) + " 分";
    }

    private static String fmtKhz(double hz) {
        double k = hz / 1000.0;
        return (k == Math.rint(k) ? String.valueOf((long) k) : String.format(Locale.US, "%.1f", k)) + " kHz";
    }

    /** 当前段起点：优先从文件名读（rec_20261015_093012.m4a → 09:30:12），读不出来再用 seg_start_ms；不是今天的带上日期。 */
    private static String segStart(String file, long segStartMs, long now) {
        if (file != null) {
            String n = file;
            int sl = Math.max(n.lastIndexOf('/'), n.lastIndexOf('\\'));
            if (sl >= 0) n = n.substring(sl + 1);
            if (n.startsWith("rec_")) n = n.substring(4);
            int dt = n.lastIndexOf('.');
            if (dt > 0) n = n.substring(0, dt);
            java.util.regex.Matcher m = java.util.regex.Pattern.compile("(\\d{4})(\\d{2})(\\d{2})_(\\d{2})(\\d{2})(\\d{2})").matcher(n);
            if (m.matches()) {
                String day = m.group(1) + m.group(2) + m.group(3);
                boolean today = day.equals(new SimpleDateFormat("yyyyMMdd", Locale.US).format(new Date(now)));
                return (today ? "" : m.group(2) + "-" + m.group(3) + " ") + m.group(4) + ":" + m.group(5) + ":" + m.group(6);
            }
        }
        if (segStartMs > 0) return new SimpleDateFormat("HH:mm:ss", Locale.US).format(new Date(segStartMs));
        return null;
    }

    /** 录音按钮：cmd = pause / resume。命令在后台线程执行（Rec.command 会等 0.4 秒再回状态），做完提示并刷新。 */
    private void recCommand(final String cmd, final int minutes) {
        if (recBusy) return;
        recBusy = true;
        final Context app = getApplicationContext();
        try {
            act.execute(new Runnable() {
                @Override public void run() {
                    String msg;
                    try {
                        JSONObject args = new JSONObject().put("by", "ui");
                        if (minutes > 0) args.put("minutes", minutes);
                        JSONObject out = Rec.command(app, cmd, args);
                        if (!out.optBoolean("ok", false)) {
                            msg = "录音操作失败：" + out.optString("error", "未知原因");
                        } else if ("pause".equals(cmd)) {
                            msg = "录音已暂停 " + minutes + " 分钟，" + fmtTime(System.currentTimeMillis() + minutes * 60_000L) + " 自动继续";
                        } else {
                            String stt = out.optString("state", "");
                            if ("recording".equals(stt)) msg = "已继续录音";
                            else if ("starting".equals(stt)) msg = "正在重新启动录音";
                            else if ("night".equals(stt)) msg = "还在夜间时段，按规则不录";
                            else msg = "已发出继续指令：" + out.optString("state_reason", stt);
                        }
                    } catch (Throwable t) {
                        msg = "录音操作失败：" + (t.getMessage() != null ? t.getMessage() : t.toString());
                    }
                    final String fm = msg;
                    runOnUiThread(new Runnable() {
                        @Override public void run() {
                            recBusy = false;
                            if (isFinishing() || isDestroyed()) return;
                            toast(fm);
                            refreshNow();
                            if (me != null) me.refresh();
                        }
                    });
                }
            });
        } catch (Throwable t) {
            recBusy = false;
            toast("录音操作失败：" + t);
        }
    }

    private void buildPhone(JSONObject rep) {
        JSONObject p = obj(rep, "phone");
        LinearLayout c = section("手机");
        Double bat = num(p, "battery");
        Boolean chg = flag(p, "charging");
        if (bat != null) {
            long lv = Math.round(bat);
            boolean charging = chg != null && chg;
            kv(c, "电量", lv + "%" + (charging ? " · 充电中" : ""), charging ? ui.ok : lv < 10 ? ui.bad : lv < 20 ? ui.warn : ui.text);
        }
        Double free = num(p, "free_gb");
        Boolean low = flag(p, "free_low");
        if (free != null) kv(c, "剩余空间", String.format(Locale.US, "%.1f GB", free) + (low != null && low ? " · 偏低" : ""), low != null && low ? ui.bad : ui.text);
        kv(c, "网络", str(p, "network"), ui.text);
        Boolean ts = flag(p, "tailscale");
        if (ts != null) {
            Double down = num(p, "tailscale_down_s");
            kv(c, "Tailscale", ts ? "已连接" : down != null && down >= 60 ? "没连上 " + ago((long) (down * 1000)).replace("前", "") : "没连上", ts ? ui.ok : ui.bad);
        }
        Boolean home = flag(p, "home");
        if (home != null) kv(c, "位置", homeText(home, str(p, "home_basis")), ui.text);
        emptyNote(c);
    }

    // ---------- 耗电（Power 模块每小时记一行；手机总电量较准，App 自己的是估算）----------

    private static String pctText(double v) {
        return (v >= 10 ? String.format(Locale.US, "%.0f", v) : String.format(Locale.US, "%.1f", v)) + "%";
    }

    private static String secText(double sec) {
        long m = Math.round(sec / 60);
        if (m < 1) return sec >= 10 ? Math.round(sec) + " 秒" : "0";
        return m < 60 ? m + " 分钟" : (m / 60) + " 小时" + (m % 60 == 0 ? "" : " " + (m % 60) + " 分钟");
    }

    private void buildPower(JSONObject rep) {
        JSONObject pw = obj(obj(rep, "power"), "battery");
        LinearLayout c = section("耗电");
        if (!pw.optBoolean("ok", false)) { emptyNote(c); return; }
        JSONObject td = obj(pw, "today");
        double drop = td.optDouble("drop_pct", 0), off = td.optDouble("drop_off_pct", 0), on = td.optDouble("drop_on_pct", 0), chg = td.optDouble("chg_pct", 0);
        double appMah = td.optDouble("app_mah", 0), appPct = td.optDouble("app_pct", 0), offS = td.optDouble("off_s", 0);
        if (td.optInt("rows", 0) == 0 && drop == 0 && chg == 0) { kv(c, "今天", "刚开始记，整点后才有数", ui.sub); emptyNote(c); return; }
        kv(c, "今天手机掉电", pctText(drop) + (drop > 0 ? "（灭屏 " + pctText(off) + " · 亮屏 " + pctText(on) + "）" : ""), ui.text,
                chg >= 1 ? "另外充进去 " + pctText(chg) : null);
        if (offS >= 1200 && off > 0) {
            double perH = off / (offS / 3600.0);
            kv(c, "灭屏时每小时掉", String.format(Locale.US, "%.2f%%", perH), perH >= 2 ? ui.warn : ui.text, "灭屏 " + secText(offS) + " 里共掉 " + pctText(off));
        }
        if (appMah > 0) {
            double share = off > 0 ? appMah / (off * 51.0) : -1;
            kv(c, "本应用（估算）", "约 " + Math.round(appMah) + " mAh · " + pctText(appPct), ui.text,
                    share > 0 && share < 5 ? "约占灭屏掉电的 " + Math.round(Math.min(share, 1.0) * 100) + "%（粗略）" : null);
        }

        LinearLayout mod = ui.vbox();
        double recS = td.optDouble("rec_s", 0), gpsS = td.optDouble("gps_s", 0), connS = td.optDouble("conn_s", 0), xferS = td.optDouble("xfer_s", 0), scanS = td.optDouble("scan_s", 0);
        if (appMah > 0) {
            kv(mod, "全天录音", Math.round(td.optDouble("rec_mah", 0)) + " mAh", ui.text, "录了 " + secText(recS));
            kv(mod, "定位", td.optDouble("loc_mah", 0) < 0.5 ? "< 1 mAh" : Math.round(td.optDouble("loc_mah", 0)) + " mAh", ui.text, "GPS 开了 " + secText(gpsS));
            kv(mod, "眼镜", Math.round(td.optDouble("glasses_mah", 0)) + " mAh", ui.text,
                    "连着 " + secText(connS) + " · 扫描 " + secText(scanS) + " · 传输 " + secText(xferS) + " · 拍 " + Math.round(td.optDouble("shots", 0)) + " 张");
            kv(mod, "其他（通知、看护、界面…）", Math.round(td.optDouble("other_mah", 0)) + " mAh", ui.text, "CPU 共 " + secText(td.optDouble("cpu_total_s", 0)));
            addFold(c, "power_mod", "按模块（今天，估算）", mod);
        }

        JSONArray days = pw.optJSONArray("days");
        if (days != null && days.length() > 0) {
            LinearLayout dl = ui.vbox();
            for (int i = 0; i < days.length(); i++) {
                JSONObject d = days.optJSONObject(i);
                if (d == null) continue;
                String dk = d.optString("day", "");
                String label = dk.length() == 8 ? dk.substring(4, 6) + "-" + dk.substring(6) : dk;
                kv(dl, label, "掉 " + pctText(d.optDouble("drop_pct", 0)) + " · 灭屏 " + pctText(d.optDouble("drop_off_pct", 0)), ui.text,
                        "本应用约 " + Math.round(d.optDouble("app_mah", 0)) + " mAh（" + pctText(d.optDouble("app_pct", 0)) + "）" + (d.optInt("coarse_rows", 0) > 0 ? " · 部分小时电量只到整数" : ""));
            }
            addFold(c, "power_days", "最近几天", dl);
        }

        JSONArray hrs = pw.optJSONArray("hours");
        if (hrs != null && hrs.length() > 0) {
            LinearLayout hl = ui.vbox();
            SimpleDateFormat hf = new SimpleDateFormat("HH:mm", Locale.US);
            for (int i = hrs.length() - 1; i >= 0; i--) {
                JSONObject h2 = hrs.optJSONObject(i);
                if (h2 == null) continue;
                String t = hf.format(new Date(h2.optLong("ts", 0))) + (h2.optBoolean("partial", false) ? " 起（进行中）" : " 起");
                kv(hl, t, "掉 " + pctText(h2.optDouble("drop_pct", 0)) + (h2.optLong("plug_s", 0) > 600 ? " · 充电" : ""), ui.text,
                        "亮屏 " + secText(h2.optDouble("on_s", 0)) + " · 本应用约 " + String.format(Locale.US, "%.1f", h2.optDouble("app_mah", 0)) + " mAh");
            }
            addFold(c, "power_hours", "今天逐小时", hl);
        }
        TextView note = ui.tv("手机总电量来自电池计量，较准；本应用的 mAh 是估算（按录音、定位、蓝牙、传输用了多久乘典型电流），误差可能一倍。", 12, ui.sub, Ui.W_REG);
        note.setPadding(0, ui.dp(8), 0, ui.dp(10));
        c.addView(note);
    }

    private static String homeText(boolean home, String basis) {
        String bt = null;
        if (basis != null) {
            if (basis.startsWith("loc:")) bt = (home ? "距家 " : "离家 ") + basis.substring(4).replace("m", "") + " 米";
            else if (basis.equals("wifi")) bt = "连着家里 Wi-Fi";
            else if (basis.equals("stale_loc")) bt = "定位太旧";
            else if (basis.equals("none")) bt = "没有定位";
        }
        return (home ? "在家" : "不在家") + (bt == null ? "" : " · " + bt);
    }

    private void buildRecords(JSONObject rep, long now) {
        JSONObject r = obj(rep, "records");
        LinearLayout c = section("别的记录");

        JSONObject rc = obj(r, "recorder");
        String st = str(rc, "state");
        if (st != null) kv(c, "录音机", st, "录音中".equals(st) ? ui.ok : "不明".equals(st) ? ui.sub : ui.warn);

        JSONObject lc = obj(r, "location");
        long lts = ms(lc.opt("last_ts"));
        Double acc = num(lc, "acc");
        if (lts > 0) {
            kv(c, "最后定位", fmtTime(lc.opt("last_ts")) + " · " + ago(now - lts), now - lts > 30 * 60_000L ? ui.warn : ui.text,
                    acc == null ? null : "精度 " + Math.round(acc) + " 米");
        }
        String gl = str(lc, "gpslogger");
        if (gl != null && ("alive".equals(gl) || "dead".equals(gl))) {   // GPSLogger 退役后不再看护，不显示「不明」
            boolean alive = "alive".equals(gl);
            kv(c, "GPSLogger", alive ? "运行中" : "dead".equals(gl) ? "掉了" : "unknown".equals(gl) ? "不明" : gl,
                    alive ? ui.ok : "dead".equals(gl) ? ui.bad : ui.sub);
        }

        JSONObject nt = obj(r, "notif");
        Boolean alive = flag(nt, "alive");
        Double today = num(nt, "today");
        if (alive != null) {
            kv(c, "通知监听", (alive ? "正常" : "没连上") + (today == null ? "" : " · 今天 " + Math.round(today) + " 条"), alive ? ui.ok : ui.bad);
        } else if (today != null) {
            kv(c, "通知监听", "今天 " + Math.round(today) + " 条", ui.text);
        }
        emptyNote(c);
    }

    private void buildSync(JSONObject rep, long now) {
        JSONObject s = obj(rep, "sync");
        LinearLayout c = section("同步与积压");
        Double files = num(s, "backlog_files");
        Double mb = num(s, "backlog_mb");
        if (files != null || mb != null) {
            boolean none = (files == null || files == 0) && (mb == null || mb == 0);
            String bl = none ? "没有积压" : (files == null ? "" : Math.round(files) + " 个文件") + (files != null && mb != null ? " · " : "") + (mb == null ? "" : fmtMb(mb));
            kv(c, "积压", bl, none ? ui.ok : ui.text);
        }
        Double od = num(s, "oldest_days");
        boolean red = od != null && od >= 5;
        if (od != null) kv(c, "最久没确认", od < 1 ? "不到 1 天" : Math.round(od) + " 天", red ? ui.bad : od >= 2 ? ui.warn : ui.text);
        String dd = str(s, "delete_date");
        Double ud = num(s, "unconfirmed_days");
        if (dd != null) kv(c, "最早删除", dd, red ? ui.bad : ui.warn, ud == null ? null : "满 " + Math.round(ud) + " 天没被电脑确认就删");
        long pull = ms(s.opt("last_pull_ms"));
        if (pull > 0) kv(c, "电脑上次来拉", fmtTime(s.opt("last_pull_ms")) + " · " + ago(now - pull), now - pull > 24 * 3600_000L ? ui.warn : ui.text);
        long conf = ms(s.opt("last_confirm_ms"));
        if (conf > 0) kv(c, "电脑上次确认", fmtTime(s.opt("last_confirm_ms")) + " · " + ago(now - conf), ui.text);
        Boolean dry = flag(s, "dry_run");
        if (dry != null) kv(c, "清理方式", dry ? "试运行，不会真删" : "已开启真删", dry ? ui.text : ui.warn);
        emptyNote(c);
    }

    // ---------- 模块列表 ----------

    private void buildModules(JSONObject rep, JSONObject cfg) {
        LinearLayout c = section("模块");
        List<JSONObject> mods = new ArrayList<>();
        JSONArray arr = rep.optJSONArray("modules");
        if (arr != null) for (int i = 0; i < arr.length(); i++) { JSONObject m = arr.optJSONObject(i); if (m != null) mods.add(m); }
        if (mods.isEmpty()) {
            for (String[] f : FALLBACK_MODS) {
                try { mods.add(new JSONObject().put("name", f[0]).put("label", f[1])); } catch (Throwable ignored) { }
            }
        }
        if (cfg == null) {
            TextView n = ui.tv("config.json 现在读不了，开关暂时不能用", 13, ui.warn, Ui.W_REG);
            n.setPadding(0, 0, 0, ui.dp(8));
            c.addView(n);
        }
        for (int i = 0; i < mods.size(); i++) {
            try { moduleRow(c, mods.get(i), cfg); } catch (Throwable x) { c.addView(ui.tv("模块行显示失败：" + x, 13, ui.bad, Ui.W_REG)); }
        }
    }

    private void moduleRow(LinearLayout c, JSONObject m, JSONObject cfg) {
        String name = str(m, "name");
        if (name == null) return;
        if ((name.equals("glasses") || name.equals("transfer")) && cfg != null && cfg.optString("mac", "").trim().isEmpty()) return;   // 没配眼镜：眼镜相关的模块行不列
        String label = str(m, "label");
        if (label == null) {
            label = name;
            for (String[] f : FALLBACK_MODS) if (f[0].equals(name)) label = f[1];
        }
        final String cfgKey = name.equals("transfer") ? null : name.equals("glasses") ? "enabled" : "mod_" + name;
        Boolean on = null;
        if (cfgKey != null && cfg != null && cfg.opt(cfgKey) instanceof Boolean) on = (Boolean) cfg.opt(cfgKey);
        if (on == null) on = flag(m, "on");
        Boolean running = flag(m, "running");
        Double errs = num(m, "errors");
        boolean isOn = on == null || on;
        boolean hasErr = errs != null && errs > 0;

        if (Boolean.TRUE.equals(c.getTag())) c.addView(ui.hline());
        c.setTag(Boolean.TRUE);

        final LinearLayout row = ui.vbox();
        row.setPadding(0, ui.dp(8), 0, ui.dp(8));
        row.setClickable(true);
        row.setBackground(ui.press(0, ui.surface2, 0, 0, 8));

        int dot = !isOn ? ui.off : hasErr ? ui.badFill : (running != null && !running) ? ui.warnFill : running == null ? ui.off : ui.okFill;
        LinearLayout top = ui.hbox();
        top.setGravity(Gravity.CENTER_VERTICAL);
        top.addView(new Ui.Dot(this, dot), ui.lp(ui.dp(10), ui.dp(10), 0, 0, 12, 0));
        TextView nm = ui.tv(label, 16, ui.text, Ui.W_BOLD);
        nm.setSingleLine(true);
        nm.setEllipsize(TextUtils.TruncateAt.END);
        top.addView(nm, ui.lpw(1f));
        if (cfgKey != null && cfg != null) {
            final String fl = label;
            final Ui.PillSwitch sw = new Ui.PillSwitch(this, ui);
            sw.setChecked(isOn);
            sw.setOnChange(new Ui.PillSwitch.OnChange() {
                @Override public void changed(boolean now) {
                    sw.setEnabled(false);
                    toggleModule(cfgKey, fl, now);
                }
            });
            top.addView(sw);
        }
        row.addView(top, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ui.dp(48)));

        // 一句话摘要：只占一行
        String note = str(m, "note");
        String le = str(m, "last_error");
        SpannableStringBuilder sum = new SpannableStringBuilder();
        int sumColor = ui.sub;
        if (!isOn) {
            sum.append("已关闭");
        } else if (hasErr) {
            sum.append("出错 ").append(String.valueOf(Math.round(errs))).append(" 次");
            if (le != null) sum.append("：").append(clip(le, 60));
            sumColor = ui.bad;
        } else if (running != null && !running) {
            sum.append("没在运行");
            if (note != null) sum.append(" · ").append(note);
            sumColor = ui.warn;
        } else if (note != null) {
            sum.append(note);
        } else {
            long lr = ms(m.opt("last_run_ts"));
            sum.append(lr > 0 ? "上次运行 " + fmtTime(m.opt("last_run_ts")) : (cfg == null ? "" : "已开启"));
        }
        if (sum.length() > 0) {
            TextView st = ui.tv(sum, 13, sumColor, Ui.W_REG);
            st.setSingleLine(true);
            st.setEllipsize(TextUtils.TruncateAt.END);
            row.addView(st, ui.lp(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT, 22, 0, 0, 0));
        }

        // 点开：上次运行、出错数、今日耗时/次数、模块自己的说明
        final LinearLayout detail = ui.vbox();
        long lr = ms(m.opt("last_run_ts"));
        if (lr > 0) kv(detail, "上次运行", fmtTime(m.opt("last_run_ts")), ui.text);
        if (errs != null) kv(detail, "出错", Math.round(errs) + " 次", hasErr ? ui.bad : ui.text);
        Double tk = num(m, "today_ticks");
        Double tms = num(m, "today_tick_ms");
        if (tk != null || (tms != null && tms > 0)) {
            kv(detail, "今天", (tk == null ? "" : Math.round(tk) + " 次") + (tk != null && tms != null && tms > 0 ? " · " : "") + (tms != null && tms > 0 ? fmtMs(tms) : ""), ui.text);
        }
        if (note != null) kv(detail, "说明", note, ui.text);
        if (le != null && hasErr) kv(detail, "最近错误", clip(le, 160), ui.bad);
        detail.setPadding(ui.dp(22), 0, 0, 0);
        final String key = "mod_" + name;
        detail.setVisibility(open.contains(key) && detail.getChildCount() > 0 ? View.VISIBLE : View.GONE);
        row.addView(detail);
        if (detail.getChildCount() > 0) {
            row.setOnClickListener(new View.OnClickListener() {
                @Override public void onClick(View v) {
                    boolean o = detail.getVisibility() != View.VISIBLE;
                    detail.setVisibility(o ? View.VISIBLE : View.GONE);
                    if (o) open.add(key); else open.remove(key);
                }
            });
        }
        c.addView(row, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
    }

    // ---------- 操作（文件读写都在后台线程） ----------

    private void toggleModule(final String key, final String label, final boolean on) {
        final Context app = getApplicationContext();
        try {
            act.execute(new Runnable() {
                @Override public void run() {
                    String msg;
                    try {
                        ConfigWatch.patchConfig(app, new JSONObject().put(key, on), "ui", null);
                        msg = "「" + label + "」已" + (on ? "打开" : "关闭") + "，下一轮（几分钟内）生效";
                    } catch (Throwable t) {
                        msg = "改开关失败：" + (t.getMessage() != null ? t.getMessage() : t.toString());
                    }
                    final String fm = msg;
                    runOnUiThread(new Runnable() {
                        @Override public void run() {
                            if (isFinishing() || isDestroyed()) return;
                            toast(fm);
                            refreshNow();
                        }
                    });
                }
            });
        } catch (Throwable t) {
            refreshNow();
        }
    }

    /** kind: 1 暂停 1 小时，2 今天先不记（到明天 window_start），0 恢复。暂停同时管眼镜拍照（pause_until_ms）和全天录音（Rec 的 stop 保持，到点自己放开）。 */
    private void pause(final int kind) {
        final Context app = getApplicationContext();
        try {
            act.execute(new Runnable() {
                @Override public void run() {
                    String msg;
                    try {
                        long now = System.currentTimeMillis();
                        JSONObject cfg = ConfigWatch.readConfig(app);
                        if (cfg == null) throw new IllegalStateException("config.json 读不了，没有改动");
                        if (kind == 0 && cfg.optLong("pause_until_ms", 0) <= now) {
                            msg = "现在没有在暂停";
                        } else {
                            long until = kind == 1 ? now + 3600_000L : kind == 2 ? tomorrowAt(cfg.optString("window_start", "07:00"), now) : 0L;
                            ConfigWatch.patchConfig(app, new JSONObject().put("pause_until_ms", until), "ui", null);
                            // pause_until_ms 只有眼镜拍照认；录音要另外让它停（原来按钮对没有眼镜的人什么也没暂停）
                            JSONObject ra = new JSONObject().put("by", "ui");
                            if (kind == 0) Rec.command(app, "resume", ra);
                            else Rec.command(app, "stop", ra.put("minutes", (int) Math.max(1, (until - now + 59_999) / 60_000)));
                            app.sendBroadcast(new Intent(app, Tick.class));
                            msg = kind == 0 ? "已恢复" : "已暂停记录到 " + fmtTime(until);
                        }
                    } catch (Throwable t) {
                        msg = "操作失败：" + (t.getMessage() != null ? t.getMessage() : t.toString());
                    }
                    final String fm = msg;
                    runOnUiThread(new Runnable() {
                        @Override public void run() {
                            if (isFinishing() || isDestroyed()) return;
                            toast(fm);
                            refreshNow();
                        }
                    });
                }
            });
        } catch (Throwable t) {
            toast("操作失败：" + t);
        }
    }

    /** 明天的 hh:mm（解析不了就按 07:00）。 */
    private static long tomorrowAt(String hm, long now) {
        int hh = 7, mm = 0;
        try {
            String[] p = hm.split(":");
            hh = Integer.parseInt(p[0].trim());
            mm = Integer.parseInt(p[1].trim());
            if (hh < 0 || hh > 23 || mm < 0 || mm > 59) { hh = 7; mm = 0; }
        } catch (Throwable ignored) { hh = 7; mm = 0; }
        Calendar cal = Calendar.getInstance();
        cal.setTimeInMillis(now);
        cal.add(Calendar.DAY_OF_YEAR, 1);
        cal.set(Calendar.HOUR_OF_DAY, hh);
        cal.set(Calendar.MINUTE, mm);
        cal.set(Calendar.SECOND, 0);
        cal.set(Calendar.MILLISECOND, 0);
        return cal.getTimeInMillis();
    }

    // ---------- 页面积木 ----------

    private LinearLayout.LayoutParams cardLp() {
        return ui.lp(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT, 0, 0, 0, 12);
    }

    /** 带标题的卡片；里面的键值行之间自动画分隔线。 */
    private LinearLayout section(String title) {
        LinearLayout c = ui.card();
        c.setPadding(ui.dp(16), ui.dp(2), ui.dp(16), ui.dp(4));
        TextView t = ui.tv(title, 16, ui.text, Ui.W_BOLD);
        t.setPadding(0, ui.dp(12), 0, ui.dp(8));
        c.addView(t);
        c.setTag(Boolean.TRUE);
        content.addView(c, cardLp());
        return c;
    }

    /** 卡片里一行都没有时，写一句「暂无数据」。 */
    private void emptyNote(LinearLayout c) {
        if (c.getChildCount() > 1) return;
        TextView e = ui.tv("暂无数据", 15, ui.sub, Ui.W_REG);
        e.setPadding(0, ui.dp(2), 0, ui.dp(12));
        c.addView(e);
    }

    private void errCard(String name, Throwable x) {
        LinearLayout c = section(name);
        TextView t = ui.tv("这一块显示失败：" + x, 13, ui.bad, Ui.W_REG);
        t.setPadding(0, 0, 0, ui.dp(10));
        c.addView(t);
    }

    /** 键 左 / 值 右对齐；值为空就不画这一行。 */
    private void kv(LinearLayout p, String k, CharSequence v, int color) { kv(p, k, v, color, null); }

    private void kv(LinearLayout p, String k, CharSequence v, int color, CharSequence sub) {
        if (v == null || v.length() == 0) return;
        if (Boolean.TRUE.equals(p.getTag())) p.addView(ui.hline());
        p.setTag(Boolean.TRUE);
        LinearLayout row = ui.hbox();
        row.setGravity(Gravity.CENTER_VERTICAL);
        row.setMinimumHeight(ui.dp(48));
        row.setPadding(0, ui.dp(6), 0, ui.dp(6));
        LinearLayout left = ui.vbox();
        left.addView(ui.tv(k, 15, ui.sub, Ui.W_REG));
        if (sub != null) left.addView(ui.tv(sub, 13, ui.sub, Ui.W_REG));
        row.addView(left);
        TextView vt = ui.tv(v, 16, color, Ui.W_MED);
        vt.setGravity(Gravity.END);
        row.addView(vt, ui.lp(0, ViewGroup.LayoutParams.WRAP_CONTENT, 16, 0, 0, 0, 1f));
        p.addView(row, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
    }

    /** 折叠区：一行「更多信息 ▾」，点开显示 body，默认收起；展开状态在重画页面时保持。 */
    private void addFold(LinearLayout parent, final String key, String label, final LinearLayout body) {
        boolean isOpen = open.contains(key);
        LinearLayout row = ui.hbox();
        row.setGravity(Gravity.CENTER_VERTICAL);
        row.setMinimumHeight(ui.dp(48));
        row.setClickable(true);
        row.setBackground(ui.press(0, ui.surface2, 0, 0, 8));
        row.addView(ui.tv(label, 14, ui.accent, Ui.W_MED), ui.lpw(1f));
        final Ui.Chevron ch = new Ui.Chevron(this, isOpen ? Ui.UP : Ui.DOWN, ui.sub);
        row.addView(ch, new LinearLayout.LayoutParams(ui.dp(24), ui.dp(24)));
        body.setVisibility(isOpen ? View.VISIBLE : View.GONE);
        row.setOnClickListener(new View.OnClickListener() {
            @Override public void onClick(View v) {
                boolean o = body.getVisibility() != View.VISIBLE;
                body.setVisibility(o ? View.VISIBLE : View.GONE);
                ch.setDir(o ? Ui.UP : Ui.DOWN);
                if (o) open.add(key); else open.remove(key);
            }
        });
        parent.addView(row, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        parent.addView(body, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
    }

    private void toast(String s) { Toast.makeText(this, s, Toast.LENGTH_LONG).show(); }

    // ---------- 取值与格式化（字段缺了一律当没有） ----------

    private static JSONObject obj(JSONObject o, String k) {
        JSONObject r = o == null ? null : o.optJSONObject(k);
        return r == null ? new JSONObject() : r;
    }

    private static String str(JSONObject o, String k) {
        if (o == null || o.isNull(k)) return null;
        Object v = o.opt(k);
        if (v == null) return null;
        String s = String.valueOf(v);
        return s.isEmpty() ? null : s;
    }

    private static Double num(JSONObject o, String k) {
        if (o == null || o.isNull(k)) return null;
        Object v = o.opt(k);
        if (v instanceof Number) return ((Number) v).doubleValue();
        if (v instanceof String) {
            try { return Double.valueOf(((String) v).trim()); } catch (Exception ignored) { }
        }
        return null;
    }

    private static Boolean flag(JSONObject o, String k) {
        if (o == null || o.isNull(k)) return null;
        Object v = o.opt(k);
        if (v instanceof Boolean) return (Boolean) v;
        if (v instanceof Number) return ((Number) v).doubleValue() != 0;
        if (v instanceof String) {
            String s = ((String) v).trim();
            if (s.equalsIgnoreCase("true")) return Boolean.TRUE;
            if (s.equalsIgnoreCase("false")) return Boolean.FALSE;
        }
        return null;
    }

    private static String clip(String s, int n) {
        if (s == null) return "";
        s = s.replace('\n', ' ');
        return s.length() > n ? s.substring(0, n) + "…" : s;
    }

    /** 毫秒时间戳（Number）或 ISO 字符串转毫秒；没有返回 -1。 */
    private static long ms(Object v) {
        try {
            if (v instanceof Number) {
                double d = ((Number) v).doubleValue();
                if (d <= 0) return -1;
                if (d < 1e11) d *= 1000;   // 当成秒
                return (long) d;
            }
            if (v instanceof String) {
                String s = ((String) v).trim();
                if (s.isEmpty()) return -1;
                if (s.matches("\\d{9,}")) return ms(Double.valueOf(s));
                String[] fmts = {"yyyy-MM-dd'T'HH:mm:ss.SSSXXX", "yyyy-MM-dd'T'HH:mm:ssXXX"};
                for (String f : fmts) {
                    try { return new SimpleDateFormat(f, Locale.US).parse(s).getTime(); } catch (Exception ignored) { }
                }
                if (s.length() >= 19) return new SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss", Locale.US).parse(s.substring(0, 19)).getTime();
            }
        } catch (Throwable ignored) { }
        return -1;
    }

    /** 今天只显示 HH:mm，其他日子带日期；没有就是「—」。 */
    private static String fmtTime(Object v) {
        long t = ms(v);
        if (t <= 0) return DASH;
        Calendar a = Calendar.getInstance(), b = Calendar.getInstance();
        b.setTimeInMillis(t);
        boolean today = a.get(Calendar.YEAR) == b.get(Calendar.YEAR) && a.get(Calendar.DAY_OF_YEAR) == b.get(Calendar.DAY_OF_YEAR);
        return new SimpleDateFormat(today ? "HH:mm" : "MM-dd HH:mm", Locale.US).format(new Date(t));
    }

    private static String ago(long diffMs) {
        if (diffMs < 0) diffMs = 0;
        long s = diffMs / 1000;
        if (s < 60) return "刚刚";
        long m = s / 60;
        if (m < 60) return m + " 分钟前";
        long hh = m / 60;
        if (hh < 48) return hh + " 小时前";
        return (hh / 24) + " 天前";
    }

    private static String fmtMb(double mb) {
        if (mb >= 1024) return String.format(Locale.US, "%.1f GB", mb / 1024);
        if (mb >= 10) return String.format(Locale.US, "%.0f MB", mb);
        return String.format(Locale.US, "%.1f MB", mb);
    }

    private static String fmtMs(double ms) {
        if (ms < 1000) return Math.round(ms) + " 毫秒";
        double s = ms / 1000;
        if (s < 60) return String.format(Locale.US, "%.1f 秒", s);
        return String.format(Locale.US, "%.1f 分钟", s / 60);
    }

    // =====================================================================
    // Ui：统一设计语言（首页、设置页、日志页共用）。浅色/深色两套调色板，跟随系统。
    // 纯代码：圆角卡片、胶囊、药丸开关、进度条、圆点都是自绘；不用 XML 布局，不用 AppCompat；没有动画。
    // =====================================================================
    static final class Ui {
        static final int W_REG = 0, W_MED = 1, W_BOLD = 2;
        static final int B_PRIMARY = 0, B_OUTLINE = 1, B_DANGER = 2, B_GHOST = 3;
        static final int DOWN = 0, UP = 1, LEFT = 2, RIGHT = 3;
        private static Typeface MEDIUM;

        final Activity act;
        final float density;
        final String skin;
        final boolean dark;
        // 调色板（瑞士精工 / 液态极光 / 波普画报三套，构造时按 skinOf 选定）
        int bg, surface, surface2, line, line2, text, sub, primary, onPrimary, accent;
        int ok, okFill, okSoft, warn, warnFill, warnSoft, bad, badFill, badSoft, orange, orangeSoft, off, thumb;
        int divider, track, orangeFill, okBanner, badBanner;   // 卡片内分隔线、电量条轨道、橙色竖条、横幅底色
        int tabBg, tabActive, tabInactive, tabLine, tabPress;  // 底部标签栏配色（波普风使用深黑底栏 + 荧光黄激活）

        Ui(Activity a) {
            act = a;
            density = a.getResources().getDisplayMetrics().density;
            skin = MeView.skinOf(a.getApplicationContext());
            dark = "aurora".equals(skin);
            if ("aurora".equals(skin)) {
                bg = 0xFF0F0B21; surface = 0xFF1A1436; surface2 = 0xFF261E4A; line = 0xFF33295E; line2 = 0xFF4D3F85;
                text = 0xFFFFFFFF; sub = 0xFFA9B6D9; primary = 0xFFFF7EB6; onPrimary = 0xFF1A0816; accent = 0xFF64E8FF;
                ok = 0xFF5EF2B6; okFill = 0xFF10B981; okSoft = 0xFF112E2D;
                warn = 0xFFFFD166; warnFill = 0xFFF59E0B; warnSoft = 0xFF342718;
                bad = 0xFFFF8FA3; badFill = 0xFFF43F5E; badSoft = 0xFF3A1628;
                orange = 0xFFFFD166; orangeSoft = 0xFF342718; off = 0xFF433A6B; thumb = 0xFFFFFFFF;
                divider = 0xFF2B2252; track = 0xFF261E4A; orangeFill = 0xFFFFD166; okBanner = 0xFF0F8B6D; badBanner = 0xFFE11D48;
                tabBg = 0xFF15102E; tabActive = 0xFFFF7EB6; tabInactive = 0xFF8B97BD; tabLine = 0xFF2B2252; tabPress = 0xFF231B45;
            } else if ("pop".equals(skin)) {
                bg = 0xFFFAF7F0; surface = 0xFFFFFFFF; surface2 = 0xFFF0ECE1; line = 0xFF141414; line2 = 0xFF141414;
                text = 0xFF111111; sub = 0xFF525252; primary = 0xFF2447F9; onPrimary = 0xFFFFFFFF; accent = 0xFF2447F9;
                ok = 0xFF00875A; okFill = 0xFF00A86B; okSoft = 0xFFE5FF52;
                warn = 0xFFC2410C; warnFill = 0xFFFF4D29; warnSoft = 0xFFFFE5DC;
                bad = 0xFFD92D20; badFill = 0xFFFF3B30; badSoft = 0xFFFFE4E2;
                orange = 0xFFFF4D29; orangeSoft = 0xFFFFE5DC; off = 0xFF737373; thumb = 0xFFFFFFFF;
                divider = 0xFF141414; track = 0xFFE5E0D5; orangeFill = 0xFFFF4D29; okBanner = 0xFF141414; badBanner = 0xFFFF4D29;
                tabBg = 0xFF141414; tabActive = 0xFFE5FF52; tabInactive = 0xFFA3A3A3; tabLine = 0xFF141414; tabPress = 0xFF262626;
            } else {
                // 瑞士精工（主默认）：极净冷白底、细线卡、克莱因蓝主色与信号橙点缀
                bg = 0xFFFAFAFA; surface = 0xFFFFFFFF; surface2 = 0xFFF3F4F6; line = 0xFFE6E8EE; line2 = 0xFFCFD4DF;
                text = 0xFF0F1115; sub = 0xFF5E6470; primary = 0xFF1D4ED8; onPrimary = 0xFFFFFFFF; accent = 0xFF1D4ED8;
                ok = 0xFF15803D; okFill = 0xFF16A34A; okSoft = 0xFFDCFCE7;
                warn = 0xFFC2410C; warnFill = 0xFFEA580C; warnSoft = 0xFFFFEDD5;
                bad = 0xFFB91C1C; badFill = 0xFFDC2626; badSoft = 0xFFFEE2E2;
                orange = 0xFFEA580C; orangeSoft = 0xFFFFEDD5; off = 0xFF9CA3AF; thumb = 0xFFFFFFFF;
                divider = 0xFFE6E8EE; track = 0xFFE5E7EB; orangeFill = 0xFFEA580C; okBanner = 0xFF15803D; badBanner = 0xFFDC2626;
                tabBg = 0xFFFFFFFF; tabActive = 0xFF1D4ED8; tabInactive = 0xFF6B7280; tabLine = 0xFFE6E8EE; tabPress = 0xFFF3F4F6;
            }
        }

        static boolean isDark(Context c) {
            return (c.getResources().getConfiguration().uiMode & Configuration.UI_MODE_NIGHT_MASK) == Configuration.UI_MODE_NIGHT_YES;
        }

        private static boolean isLightColor(int c) {
            int r = (c >> 16) & 0xFF, g = (c >> 8) & 0xFF, b = c & 0xFF;
            return (r * 299 + g * 587 + b * 114) / 1000 >= 145;
        }

        int dp(float v) { return (int) (v * density + 0.5f); }

        static int alpha(int c, int a) { return (c & 0x00FFFFFF) | (a << 24); }

        static int shade(int c, float f) {
            int r = (int) (((c >> 16) & 0xFF) * f), g = (int) (((c >> 8) & 0xFF) * f), b = (int) ((c & 0xFF) * f);
            return 0xFF000000 | (r << 16) | (g << 8) | b;
        }

        static synchronized Typeface medium() {
            if (MEDIUM == null) {
                try { MEDIUM = Typeface.create("sans-serif-medium", Typeface.NORMAL); } catch (Throwable t) { MEDIUM = Typeface.DEFAULT_BOLD; }
            }
            return MEDIUM;
        }

        // ---------- 状态栏与导航栏 ----------

        void bars(int status, int nav) {
            try {
                Window w = act.getWindow();
                w.addFlags(WindowManager.LayoutParams.FLAG_DRAWS_SYSTEM_BAR_BACKGROUNDS);
                w.setStatusBarColor(status);
                w.setNavigationBarColor(nav);
                w.setBackgroundDrawable(new ColorDrawable(bg));
                if (android.os.Build.VERSION.SDK_INT >= 30) {
                    WindowInsetsController c = w.getInsetsController();
                    if (c != null) {
                        int m = WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS | WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS;
                        int flags = (isLightColor(status) ? WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS : 0)
                                | (isLightColor(nav) ? WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS : 0);
                        c.setSystemBarsAppearance(flags, m);
                    }
                }
            } catch (Throwable ignored) { }
        }

        // ---------- 形状与文字 ----------

        GradientDrawable shape(int fill, int stroke, float strokeDp, float radiusDp) {
            GradientDrawable g = new GradientDrawable();
            g.setColor(fill);
            g.setCornerRadius(dp(radiusDp));
            if (stroke != 0 && strokeDp > 0) g.setStroke(Math.max(1, dp(strokeDp)), stroke);
            return g;
        }

        /** 按下时换色的背景（没有动画）。 */
        Drawable press(int fill, int pressedFill, int stroke, float strokeDp, float radiusDp) {
            StateListDrawable sl = new StateListDrawable();
            sl.addState(new int[]{android.R.attr.state_pressed}, shape(pressedFill, stroke, strokeDp, radiusDp));
            sl.addState(new int[]{}, shape(fill, stroke, strokeDp, radiusDp));
            return sl;
        }

        TextView tv(CharSequence s, float sp, int color, int weight) {
            TextView t = new TextView(act);
            t.setText(s);
            t.setTextSize(sp);
            t.setTextColor(color);
            t.setTypeface(weight == W_BOLD ? Typeface.DEFAULT_BOLD : weight == W_MED ? medium() : Typeface.DEFAULT);
            return t;
        }

        LinearLayout vbox() {
            LinearLayout l = new LinearLayout(act);
            l.setOrientation(LinearLayout.VERTICAL);
            return l;
        }

        LinearLayout hbox() {
            LinearLayout l = new LinearLayout(act);
            l.setOrientation(LinearLayout.HORIZONTAL);
            return l;
        }

        /** 宽 w 高 h（像素或 MATCH/WRAP），外边距单位 dp。 */
        LinearLayout.LayoutParams lp(int w, int h, float l, float t, float r, float b) {
            LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(w, h);
            p.setMargins(dp(l), dp(t), dp(r), dp(b));
            return p;
        }

        LinearLayout.LayoutParams lp(int w, int h, float l, float t, float r, float b, float weight) {
            LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(w, h, weight);
            p.setMargins(dp(l), dp(t), dp(r), dp(b));
            return p;
        }

        LinearLayout.LayoutParams lp(int w, int h) { return new LinearLayout.LayoutParams(w, h); }

        /** 横向占满剩余宽度。 */
        LinearLayout.LayoutParams lpw(float weight) { return new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, weight); }

        View hline() {
            View v = new View(act);
            v.setBackgroundColor(divider);
            v.setLayoutParams(new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, Math.max(1, dp(0.5f))));
            return v;
        }

        LinearLayout card() {
            LinearLayout c = vbox();
            float strokeDp = "pop".equals(skin) ? 1.5f : 1f;
            float radDp = "aurora".equals(skin) ? 20f : "pop".equals(skin) ? 14f : 12f;
            c.setBackground(shape(surface, line, strokeDp, radDp));
            c.setPadding(dp(16), dp(12), dp(16), dp(12));
            return c;
        }

        TextView pill(CharSequence s, int fg, int fill) {
            TextView t = tv(s, 14, fg, W_MED);
            t.setBackground(shape(fill, 0, 0, 100));
            t.setPadding(dp(12), dp(5), dp(12), dp(5));
            t.setGravity(Gravity.CENTER);
            return t;
        }

        // ---------- 按钮 ----------

        void styleButton(TextView b, int kind) {
            int fill = 0, pressed, stroke = 0, color;
            switch (kind) {
                case B_PRIMARY: fill = primary; pressed = shade(primary, 0.85f); color = onPrimary; break;
                case B_DANGER: pressed = badSoft; stroke = bad; color = bad; break;
                case B_GHOST: pressed = surface2; stroke = line; color = sub; break;
                default: pressed = surface2; stroke = line2; color = text; break;
            }
            b.setBackground(press(fill, pressed, stroke, 1, 12));
            b.setTextColor(color);
        }

        /** 圆角整块按钮，高度由调用方的 LayoutParams 定（至少 48dp）。 */
        TextView button(String s, int kind, View.OnClickListener l) {
            TextView b = tv(s, 16, text, W_MED);
            b.setGravity(Gravity.CENTER);
            b.setMinHeight(dp(48));
            b.setPadding(dp(8), 0, dp(8), 0);
            b.setSingleLine(true);
            b.setClickable(true);
            b.setOnClickListener(l);
            styleButton(b, kind);
            return b;
        }

        /** 没有底色的文字按钮，触摸区 48dp 高。 */
        TextView textButton(String s, int color, View.OnClickListener l) {
            TextView t = tv(s, 15, color, W_MED);
            t.setGravity(Gravity.CENTER);
            t.setMinHeight(dp(48));
            t.setMinWidth(dp(56));
            t.setPadding(dp(12), 0, dp(12), 0);
            t.setSingleLine(true);
            t.setBackground(press(0, alpha(color, 0x26), 0, 0, 12));
            t.setClickable(true);
            t.setOnClickListener(l);
            return t;
        }

        /** 左上角返回按钮（48dp 触摸区，里面画一个向左的箭头）。 */
        View backButton(View.OnClickListener l) {
            LinearLayout b = hbox();
            b.setGravity(Gravity.CENTER);
            b.setMinimumWidth(dp(48));
            b.setMinimumHeight(dp(48));
            b.setBackground(press(0, alpha(text, 0x1F), 0, 0, 24));
            b.setClickable(true);
            b.setOnClickListener(l);
            b.addView(new Chevron(act, LEFT, text), new LinearLayout.LayoutParams(dp(24), dp(24)));
            return b;
        }

        /** 输入框：圆角描边，聚焦时描边变主色。 */
        void styleEdit(android.widget.EditText et) {
            et.setTextColor(text);
            et.setHintTextColor(sub);
            et.setTextSize(16);
            et.setTypeface(medium());
            et.setMinHeight(dp(48));
            et.setPadding(dp(12), dp(8), dp(12), dp(8));
            StateListDrawable sl = new StateListDrawable();
            sl.addState(new int[]{android.R.attr.state_focused}, shape(surface, accent, 2, 10));
            sl.addState(new int[]{}, shape(surface, line2, 1, 10));
            et.setBackground(sl);
        }

        // ---------- 自绘小部件 ----------

        /** 实心圆点。 */
        static final class Dot extends View {
            private final Paint p = new Paint(Paint.ANTI_ALIAS_FLAG);

            Dot(Context c, int color) {
                super(c);
                p.setColor(color);
            }

            @Override protected void onDraw(Canvas cv) {
                float r = Math.min(getWidth(), getHeight()) / 2f;
                cv.drawCircle(getWidth() / 2f, getHeight() / 2f, r, p);
            }
        }

        /** 电量进度条：浅色轨道 + 圆角填充。 */
        static final class Bar extends View {
            private final Paint p = new Paint(Paint.ANTI_ALIAS_FLAG);
            private final RectF rf = new RectF();
            private final float frac;
            private final int fill, track;

            Bar(Context c, float frac, int fill, int track) {
                super(c);
                this.frac = Math.max(0f, Math.min(1f, frac));
                this.fill = fill;
                this.track = track;
            }

            @Override protected void onDraw(Canvas cv) {
                float w = getWidth(), h = getHeight(), r = h / 2f;
                p.setColor(track);
                rf.set(0, 0, w, h);
                cv.drawRoundRect(rf, r, r, p);
                if (frac > 0) {
                    p.setColor(fill);
                    rf.set(0, 0, Math.max(h, w * frac), h);
                    cv.drawRoundRect(rf, r, r, p);
                }
            }
        }

        /** 闪电（充电）。 */
        static final class Bolt extends View {
            private final Paint p = new Paint(Paint.ANTI_ALIAS_FLAG);
            private final Path path = new Path();

            Bolt(Context c, int color) {
                super(c);
                p.setColor(color);
            }

            @Override protected void onDraw(Canvas cv) {
                float w = getWidth(), h = getHeight();
                path.reset();
                path.moveTo(w * 0.62f, 0);
                path.lineTo(w * 0.10f, h * 0.58f);
                path.lineTo(w * 0.46f, h * 0.58f);
                path.lineTo(w * 0.36f, h);
                path.lineTo(w * 0.92f, h * 0.38f);
                path.lineTo(w * 0.55f, h * 0.38f);
                path.close();
                cv.drawPath(path, p);
            }
        }

        /** 折叠箭头 / 返回箭头。 */
        static final class Chevron extends View {
            private final Paint p = new Paint(Paint.ANTI_ALIAS_FLAG);
            private final Path path = new Path();
            private int dir;

            Chevron(Context c, int dir, int color) {
                super(c);
                this.dir = dir;
                p.setColor(color);
                p.setStyle(Paint.Style.STROKE);
                p.setStrokeWidth(2f * c.getResources().getDisplayMetrics().density);
                p.setStrokeCap(Paint.Cap.ROUND);
                p.setStrokeJoin(Paint.Join.ROUND);
            }

            void setDir(int d) {
                dir = d;
                invalidate();
            }

            @Override protected void onDraw(Canvas cv) {
                float cx = getWidth() / 2f, cy = getHeight() / 2f, s = 5.5f * getResources().getDisplayMetrics().density;
                path.reset();
                switch (dir) {
                    case UP: path.moveTo(cx - s, cy + s / 2); path.lineTo(cx, cy - s / 2); path.lineTo(cx + s, cy + s / 2); break;
                    case LEFT: path.moveTo(cx + s / 2, cy - s); path.lineTo(cx - s / 2, cy); path.lineTo(cx + s / 2, cy + s); break;
                    case RIGHT: path.moveTo(cx - s / 2, cy - s); path.lineTo(cx + s / 2, cy); path.lineTo(cx - s / 2, cy + s); break;
                    default: path.moveTo(cx - s, cy - s / 2); path.lineTo(cx, cy + s / 2); path.lineTo(cx + s, cy - s / 2); break;
                }
                cv.drawPath(path, p);
            }
        }

        /** 药丸开关：开=主色，关=灰；整体 56×48dp，触摸区 ≥ 48dp。 */
        static final class PillSwitch extends View {
            interface OnChange { void changed(boolean on); }

            private final Ui ui;
            private final Paint p = new Paint(Paint.ANTI_ALIAS_FLAG);
            private final RectF rf = new RectF();
            private boolean on;
            private OnChange cb;

            PillSwitch(Context c, Ui ui) {
                super(c);
                this.ui = ui;
                setClickable(true);
                setFocusable(true);
            }

            void setChecked(boolean v) {
                on = v;
                invalidate();
            }

            boolean isChecked() { return on; }

            void setOnChange(OnChange c) { cb = c; }

            @Override public void setEnabled(boolean e) {
                super.setEnabled(e);
                setAlpha(e ? 1f : 0.5f);
            }

            @Override protected void onMeasure(int wSpec, int hSpec) {
                setMeasuredDimension(ui.dp(56), ui.dp(48));
            }

            @Override public boolean performClick() {
                on = !on;
                invalidate();
                if (cb != null) cb.changed(on);
                return super.performClick();
            }

            @Override protected void onDraw(Canvas cv) {
                float cx = getWidth() / 2f, cy = getHeight() / 2f, tw = ui.dp(46), th = ui.dp(28), r = th / 2f;
                rf.set(cx - tw / 2, cy - th / 2, cx + tw / 2, cy + th / 2);
                p.setColor(on ? ui.primary : ui.off);
                cv.drawRoundRect(rf, r, r, p);
                p.setColor(on && ui.dark ? 0xFFFFFFFF : ui.thumb);
                float tr = ui.dp(11);
                cv.drawCircle(on ? rf.right - r : rf.left + r, cy, tr, p);
            }
        }
    }
}
