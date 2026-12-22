package app.dailypilot.companion;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.DialogInterface;
import android.content.Intent;
import android.graphics.Typeface;
import android.os.Bundle;
import android.provider.Settings;
import android.text.Editable;
import android.text.InputType;
import android.text.TextWatcher;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowManager;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import app.dailypilot.companion.MainActivity.Ui;

import org.json.JSONArray;
import org.json.JSONObject;
import org.json.JSONTokener;

import java.math.BigDecimal;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Date;
import java.util.HashSet;
import java.util.Iterator;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * 设置页（纯代码界面，跟随系统深浅色）。每个分组一张可折叠的卡片，标题行带「N 项」和「X 项非默认」徽标；
 * 每个模块开关紧跟它的 mod_*_cfg 参数。每项：左边中文名 + 说明，右边开关或输入框，下面一行小字写键名和默认值；
 * 与默认不同的行左侧有橙色竖条，并出现「恢复默认」（= 把该键从 config.json 删掉，立刻生效）。
 * 「保存」只写改过的行，并且合并进磁盘上最新的 config.json，不会把别处刚改的值（adb 改的、一次性开关被服务清掉的）盖回旧值。
 * 所有写入都走 ConfigWatch.patchConfig(..., "ui", ...)，改动自动进时间轴（who=ui）。读写文件都在后台线程。
 * 模块参数（mod_xxx_cfg 里的子键）在界面里用「mod_xxx_cfg.子键」当行键，保存时合并回整个对象；对象被删光就删掉整个键。
 */
public class SettingsActivity extends Activity {
    private static final class Row {
        String key;         // 顶层键，或 "mod_x_cfg.子键"
        String parent, sub; // 子参数时非空
        Defaults.Item item; // 没有默认值表的键为 null
        Object orig;        // config 里的原值；null = config 里没有这个键（界面显示默认值）
        char type;          // b 开关  i 整数  d 小数  s 字符串  j JSON
        View view;          // PillSwitch 或 EditText
        View wrap, stripe;
        TextView mark, extra, reset;
        GroupUi group;
        boolean diff, removed;
        String[] opts, optLabels;   // 选择项（点一下弹单选列表）；当前值存在 view 的 tag 里
    }

    private static final class GroupUi {
        String name;
        LinearLayout card, body;
        TextView count, badge;
        Ui.Chevron chev;
        final List<Row> rows = new ArrayList<>();
    }

    private final List<Row> rows = new ArrayList<>();
    private final List<GroupUi> groups = new ArrayList<>();
    private final Set<String> expanded = new HashSet<>(Collections.singletonList(Defaults.G_GLASS));
    private boolean expandedInit;
    private Ui ui;
    private LinearLayout box;
    private ExecutorService ex;
    private boolean canSave;
    private ScrollView scroller;
    private String focusGroup;   // 从首页「去设置里打开」进来时要展开并滚到的分组

    // ---- 简要 / 详细 两种模式（简要页的界面和映射都在 SimpleSettings 里）----
    private static final String PREFS_UI = "gc_ui", KEY_MODE = "settings_mode";   // 值 "simple"（缺省）或 "detail"
    private SimpleSettings simple;
    private boolean simpleMode = true;
    private SimpleSettings.Seg modeSeg;
    private TextView modeHint, subtitle;
    private View bottomBar;
    private boolean resumedOnce;
    private OrientationGuard orientationGuard;

    @Override protected void onCreate(Bundle b) {
        setTheme(Ui.isDark(this) ? android.R.style.Theme_DeviceDefault_NoActionBar : android.R.style.Theme_DeviceDefault_Light_NoActionBar);
        super.onCreate(b);
        orientationGuard = OrientationGuard.attach(this);
        ui = new Ui(this);
        ex = Executors.newSingleThreadExecutor();
        try {
            focusGroup = getIntent().getStringExtra("open_group");
            if (focusGroup != null) expanded.add(focusGroup);
        } catch (Throwable ignored) { }
        try { simpleMode = !"detail".equals(getSharedPreferences(PREFS_UI, MODE_PRIVATE).getString(KEY_MODE, "simple")); } catch (Throwable ignored) { }
        if (focusGroup != null) simpleMode = false;   // 首页点「去设置里打开」是要去详细页的某个分组，这一次不改已记住的模式
        getWindow().setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE | WindowManager.LayoutParams.SOFT_INPUT_STATE_HIDDEN);

        LinearLayout root = ui.vbox();
        root.setBackgroundColor(ui.bg);

        // 固定顶栏
        LinearLayout head = ui.hbox();
        head.setGravity(Gravity.CENTER_VERTICAL);
        head.setPadding(ui.dp(4), ui.dp(6), ui.dp(16), ui.dp(6));
        head.addView(ui.backButton(new View.OnClickListener() {
            @Override public void onClick(View v) { finish(); }
        }));
        LinearLayout titles = ui.vbox();
        titles.setPadding(ui.dp(4), 0, 0, 0);
        titles.addView(ui.tv("设置", 24, ui.text, Ui.W_BOLD));
        subtitle = ui.tv("橙色竖条 = 和默认值不同", 13, ui.sub, Ui.W_REG);
        titles.addView(subtitle);
        head.addView(titles, ui.lpw(1f));
        root.addView(head, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        // 固定的模式切换：简要 | 详细，下面一行小字说明当前模式
        LinearLayout modeBar = ui.vbox();
        modeBar.setPadding(ui.dp(16), ui.dp(2), ui.dp(16), ui.dp(8));
        modeSeg = new SimpleSettings.Seg(ui, new String[]{"简要", "详细"}, simpleMode ? 0 : 1, new SimpleSettings.IntClick() {
            @Override public void on(int i) { setMode(i == 0); }
        });
        modeBar.addView(modeSeg.view, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        modeHint = ui.tv("", 13, ui.sub, Ui.W_REG);
        modeHint.setPadding(ui.dp(4), ui.dp(6), 0, 0);
        modeBar.addView(modeHint);
        root.addView(modeBar, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        ScrollView sv = new ScrollView(this);
        scroller = sv;
        sv.setFillViewport(false);
        sv.setVerticalScrollBarEnabled(false);
        box = ui.vbox();
        box.setPadding(ui.dp(16), ui.dp(4), ui.dp(16), ui.dp(24));
        sv.addView(box, new ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        root.addView(sv, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));

        // 固定底栏：恢复（次要）+ 保存（主色）
        LinearLayout wrap = ui.vbox();
        wrap.setBackgroundColor(ui.surface);
        wrap.addView(ui.hline());
        LinearLayout bar = ui.hbox();
        bar.setPadding(ui.dp(12), ui.dp(10), ui.dp(12), ui.dp(10));
        bar.addView(ui.button("恢复", Ui.B_OUTLINE, new View.OnClickListener() {
            @Override public void onClick(View v) { load("已重新读取，没保存的修改已丢弃"); }
        }), ui.lp(0, ui.dp(52), 4, 0, 4, 0, 1f));
        bar.addView(ui.button("保存", Ui.B_PRIMARY, new View.OnClickListener() {
            @Override public void onClick(View v) { save(); }
        }), ui.lp(0, ui.dp(52), 4, 0, 4, 0, 2f));
        wrap.addView(bar);
        root.addView(wrap, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        bottomBar = wrap;
        setContentView(root);
        ui.bars(ui.bg, ui.surface);

        simple = new SimpleSettings(this, ui, ex, box);
        simple.setActive(simpleMode);
        applyModeUi();

        TextView loading = ui.tv("读取中…", 16, ui.sub, Ui.W_REG);
        loading.setPadding(0, ui.dp(16), 0, 0);
        box.addView(loading);
        load(null);
    }

    @Override protected void onDestroy() {
        super.onDestroy();
        if (orientationGuard != null) { orientationGuard.detach(); orientationGuard = null; }
        if (ex != null) ex.shutdown();
    }

    /** 简要页回到前台时重读一次（比如「设为家」按钮要看最近有没有新的定位）；第一次进来 onCreate 已经读过。详细页不动，免得丢掉没保存的修改。 */
    @Override protected void onResume() {
        super.onResume();
        if (orientationGuard != null) orientationGuard.onResume();
        if (resumedOnce && simpleMode && simple != null) simple.load(null);
        resumedOnce = true;
    }

    // ---------- 简要 / 详细 切换 ----------

    private void applyModeUi() {
        if (modeSeg != null) modeSeg.select(simpleMode ? 0 : 1);
        if (modeHint != null) modeHint.setText(simpleMode
                ? "常用设置，点一下选项就生效。想改更细的，点上面的『详细』。"
                : "这是完整参数表，给 AI 和细调用。日常用『简要』就够。");
        if (subtitle != null) subtitle.setVisibility(simpleMode ? View.GONE : View.VISIBLE);
        if (bottomBar != null) bottomBar.setVisibility(simpleMode ? View.GONE : View.VISIBLE);   // 简要页点选项就生效，不需要「保存」
    }

    private void setMode(boolean toSimple) {
        if (toSimple == simpleMode) return;
        simpleMode = toSimple;
        try { getSharedPreferences(PREFS_UI, MODE_PRIVATE).edit().putString(KEY_MODE, toSimple ? "simple" : "detail").apply(); } catch (Throwable ignored) { }
        applyModeUi();
        simple.setActive(toSimple);
        box.removeAllViews();   // 两种模式共用这个容器：先清空，各自读完再建
        rows.clear();
        groups.clear();
        TextView loading = ui.tv("读取中…", 16, ui.sub, Ui.W_REG);
        loading.setPadding(0, ui.dp(16), 0, 0);
        box.addView(loading);
        if (scroller != null) scroller.scrollTo(0, 0);
        load(null);
    }

    // ---------- 读取与构建界面 ----------

    /** 后台读 config.json，回主线程重建界面。toastMsg 非空就提示一句。 */
    private void load(final String toastMsg) {
        if (simpleMode) { simple.load(toastMsg); return; }
        try {
            ex.execute(new Runnable() {
                @Override public void run() {
                    JSONObject c = null;
                    try { c = ConfigWatch.readConfig(SettingsActivity.this); } catch (Throwable ignored) { }
                    final JSONObject cfg = c;
                    runOnUiThread(new Runnable() {
                        @Override public void run() {
                            if (isFinishing() || isDestroyed() || simpleMode) return;   // 读的时候用户切到了简要：别把详细页盖上去
                            try { build(cfg); } catch (Throwable t) { showError("界面生成失败：" + t); }
                            if (toastMsg != null) toast(toastMsg);
                        }
                    });
                }
            });
        } catch (Throwable t) {
            showError("读取失败：" + t);
        }
    }

    private void showError(String s) {
        box.removeAllViews();
        rows.clear();
        groups.clear();
        canSave = false;
        TextView e = ui.tv(s, 16, ui.bad, Ui.W_REG);
        e.setPadding(0, ui.dp(12), 0, ui.dp(12));
        box.addView(e);
    }

    private void build(JSONObject cfg) {
        box.removeAllViews();
        rows.clear();
        groups.clear();

        if (cfg == null) {
            canSave = false;
            LinearLayout c = ui.card();
            c.addView(ui.tv("config.json 解析失败", 16, ui.bad, Ui.W_BOLD));
            TextView t = ui.tv("可能格式坏了或正在被写入，现在不能保存。点「恢复」重试，或让电脑端修好文件。", 14, ui.text, Ui.W_REG);
            t.setPadding(0, ui.dp(6), 0, 0);
            c.addView(t);
            box.addView(c, ui.lp(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT, 0, 8, 0, 0));
            return;
        }
        canSave = true;

        TextView hint = ui.tv("服务每轮醒来（约 2–10 分钟）重读一次配置，改动下一轮生效。", 13, ui.sub, Ui.W_REG);
        hint.setPadding(ui.dp(4), ui.dp(2), 0, ui.dp(10));
        box.addView(hint);

        Set<String> used = new HashSet<>();
        for (String g : Defaults.groups()) {
            GroupUi gu = newGroup(g);
            String parent = null;
            for (Defaults.Item it : Defaults.inGroup(g)) {
                int dot = it.key.indexOf('.');
                if (dot < 0) {
                    used.add(it.key);
                    addRow(gu, it, it.key, null, null, cfg.opt(it.key));
                } else {
                    parent = it.key.substring(0, dot);
                    String sub = it.key.substring(dot + 1);
                    used.add(parent);
                    JSONObject po = cfg.optJSONObject(parent);
                    addRow(gu, it, it.key, parent, sub, po == null ? null : po.opt(sub));
                }
            }
            if (parent != null) {   // 参数对象里 Defaults 没登记的子键也列出来，免得看不见
                JSONObject po = cfg.optJSONObject(parent);
                if (po != null) {
                    for (Iterator<String> itk = po.keys(); itk.hasNext(); ) {
                        String sub = itk.next();
                        String full = parent + "." + sub;
                        if (Defaults.find(full) == null) addRow(gu, null, full, parent, sub, po.opt(sub));
                    }
                }
            }
            if (g.equals(Defaults.G_OLD)) addBluetoothHelp(gu);
        }

        // 没归类的顶层键
        GroupUi other = newGroup(Defaults.G_OTHER);
        for (Iterator<String> itk = cfg.keys(); itk.hasNext(); ) {
            String k = itk.next();
            if (used.contains(k) || Defaults.find(k) != null) continue;
            addRow(other, null, k, null, null, cfg.opt(k));
        }
        if (other.rows.isEmpty()) {
            groups.remove(other);
            box.removeView(other.card);
        }

        TextView all = ui.button("全部恢复默认", Ui.B_DANGER, new View.OnClickListener() {
            @Override public void onClick(View v) { confirmResetAll(); }
        });
        box.addView(all, ui.lp(ViewGroup.LayoutParams.MATCH_PARENT, ui.dp(52), 0, 8, 0, 8));

        for (Row r : rows) refresh(r);
        if (!expandedInit) {   // 第一次进来：只展开眼镜拍照和有非默认值的组
            expandedInit = true;
            for (GroupUi gu : groups) if (diffCount(gu) > 0) expanded.add(gu.name);
        }
        for (GroupUi gu : groups) applyOpen(gu);
        if (focusGroup != null) {   // 第一次建好界面后滚到指定分组（只做一次）
            final String fg = focusGroup;
            focusGroup = null;
            for (final GroupUi gu : groups) {
                if (!gu.name.equals(fg)) continue;
                box.post(new Runnable() {
                    @Override public void run() { if (scroller != null) scroller.scrollTo(0, Math.max(0, gu.card.getTop() - ui.dp(8))); }
                });
            }
        }
    }

    private GroupUi newGroup(String name) {
        final GroupUi gu = new GroupUi();
        gu.name = name;
        gu.card = ui.card();
        gu.card.setPadding(0, 0, 0, 0);
        gu.card.setClipToOutline(true);

        LinearLayout head = ui.hbox();
        head.setGravity(Gravity.CENTER_VERTICAL);
        head.setMinimumHeight(ui.dp(56));
        head.setPadding(ui.dp(16), 0, ui.dp(12), 0);
        head.setClickable(true);
        head.setBackground(ui.press(0, ui.surface2, 0, 0, 0));
        // 「看护 care」：中文名 16sp 粗，英文模块名 13sp 次要灰
        int sp = name.indexOf(' ');
        head.addView(ui.tv(sp > 0 ? name.substring(0, sp) : name, 16, ui.text, Ui.W_BOLD));
        if (sp > 0) head.addView(ui.tv(name.substring(sp + 1), 13, ui.sub, Ui.W_REG), ui.lp(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT, 6, 0, 0, 0));
        gu.count = ui.tv("", 13, ui.sub, Ui.W_REG);
        head.addView(gu.count, ui.lp(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT, 8, 0, 0, 0));
        gu.badge = ui.pill("", ui.orange, ui.orangeSoft);
        gu.badge.setTextSize(13);
        gu.badge.setPadding(ui.dp(8), ui.dp(2), ui.dp(8), ui.dp(2));
        gu.badge.setVisibility(View.GONE);
        head.addView(gu.badge, ui.lp(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT, 8, 0, 0, 0));
        head.addView(new View(this), ui.lpw(1f));
        gu.chev = new Ui.Chevron(this, Ui.DOWN, ui.sub);
        head.addView(gu.chev, new LinearLayout.LayoutParams(ui.dp(24), ui.dp(24)));
        head.setOnClickListener(new View.OnClickListener() {
            @Override public void onClick(View v) {
                if (expanded.contains(gu.name)) expanded.remove(gu.name); else expanded.add(gu.name);
                applyOpen(gu);
            }
        });
        gu.card.addView(head, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        gu.body = ui.vbox();
        gu.card.addView(gu.body, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        box.addView(gu.card, ui.lp(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT, 0, 0, 0, 12));
        groups.add(gu);
        return gu;
    }

    private void applyOpen(GroupUi gu) {
        boolean open = expanded.contains(gu.name);
        gu.body.setVisibility(open ? View.VISIBLE : View.GONE);
        gu.chev.setDir(open ? Ui.UP : Ui.DOWN);
    }

    private static int diffCount(GroupUi gu) {
        int n = 0;
        for (Row r : gu.rows) if (!r.removed && r.diff) n++;
        return n;
    }

    private void updateHeader(GroupUi gu) {
        int n = 0;
        for (Row r : gu.rows) if (!r.removed) n++;
        int diff = diffCount(gu);
        gu.count.setText(n + " 项");
        if (diff > 0) {
            gu.badge.setText(diff + " 项非默认");
            gu.badge.setVisibility(View.VISIBLE);
        } else {
            gu.badge.setVisibility(View.GONE);
        }
    }

    private void addBluetoothHelp(GroupUi gu) {
        LinearLayout w = ui.vbox();
        w.setPadding(ui.dp(16), ui.dp(12), ui.dp(16), ui.dp(14));
        TextView bt = ui.tv("耳机、收音（通话和媒体声音走眼镜）是手机系统蓝牙层面的设置，App 改不了。眼镜这两项现在是关的；要用时点下面按钮到系统蓝牙设置，眼镜 → 设备设置里打开「通话」「媒体音频」，用完再关。也可以让 AI 用控制手机去改。录像、录音的指令：电脑上 app.py glass video_start 等。", 13, ui.sub, Ui.W_REG);
        bt.setLineSpacing(0, 1.1f);
        w.addView(bt);
        TextView btn = ui.button("打开系统蓝牙设置", Ui.B_OUTLINE, new View.OnClickListener() {
            @Override public void onClick(View v) {
                try { startActivity(new Intent(Settings.ACTION_BLUETOOTH_SETTINGS)); } catch (Throwable e) { toast("打不开蓝牙设置：" + e); }
            }
        });
        w.addView(btn, ui.lp(ViewGroup.LayoutParams.MATCH_PARENT, ui.dp(48), 0, 10, 0, 0));
        gu.body.addView(ui.hline());
        gu.body.addView(w);
    }

    private void addRow(GroupUi gu, Defaults.Item it, String key, String parent, String sub, Object origRaw) {
        final Row r = new Row();
        r.key = key;
        r.parent = parent;
        r.sub = sub;
        r.item = it;
        r.group = gu;
        r.orig = (origRaw == JSONObject.NULL && it != null) ? null : origRaw;
        r.type = typeFor(it, r.orig);
        if (r.type == 's' && it != null && it.options != null && it.options.length > 0) {
            r.opts = it.options;
            r.optLabels = it.optionLabels != null && it.optionLabels.length == it.options.length ? it.optionLabels : it.options;
        }
        Object shownVal = r.orig != null ? r.orig : (it != null ? it.def : null);

        LinearLayout wrap = ui.hbox();
        r.wrap = wrap;
        r.stripe = new View(this);
        wrap.addView(r.stripe, new LinearLayout.LayoutParams(ui.dp(3), ViewGroup.LayoutParams.MATCH_PARENT));
        LinearLayout c = ui.vbox();
        c.setPadding(ui.dp(13), ui.dp(12), ui.dp(16), ui.dp(4));
        wrap.addView(c, ui.lpw(1f));

        LinearLayout top = ui.hbox();
        top.setGravity(Gravity.CENTER_VERTICAL);
        LinearLayout names = ui.vbox();
        TextView label = ui.tv(it != null ? it.label : key, 16, ui.text, Ui.W_BOLD);
        label.setLineSpacing(0, 1.05f);
        names.addView(label);
        if (it != null && it.desc != null && !it.desc.isEmpty()) {
            TextView d = ui.tv(it.desc, 13, ui.sub, Ui.W_REG);
            d.setPadding(0, ui.dp(2), 0, 0);
            names.addView(d);
        }
        if (key.equals("pause_until_ms")) {
            r.extra = ui.tv("", 13, ui.sub, Ui.W_MED);
            r.extra.setPadding(0, ui.dp(2), 0, 0);
            names.addView(r.extra);
        }
        top.addView(names, ui.lpw(1f));

        if (r.type == 'b') {
            Ui.PillSwitch sw = new Ui.PillSwitch(this, ui);
            sw.setChecked(shownVal instanceof Boolean && (Boolean) shownVal);
            sw.setOnChange(new Ui.PillSwitch.OnChange() {
                @Override public void changed(boolean on) { refresh(r); }
            });
            r.view = sw;
            top.addView(sw, ui.lp(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT, 8, 0, -4, 0));
            c.addView(top);
        } else {
            EditText et = new EditText(this);
            ui.styleEdit(et);
            String shown;
            boolean compact = false;
            if (r.opts != null) {   // 选择项：看起来是输入框，点一下弹单选列表，不弹键盘
                et.setInputType(InputType.TYPE_NULL);
                et.setFocusable(false);
                et.setFocusableInTouchMode(false);
                et.setCursorVisible(false);
                et.setSingleLine(true);
                et.setGravity(Gravity.END | Gravity.CENTER_VERTICAL);
                et.setClickable(true);
                et.setOnClickListener(new View.OnClickListener() {
                    @Override public void onClick(View v) { chooseDialog(r); }
                });
                r.view = et;
                setChoice(r, shownVal == null ? "" : String.valueOf(shownVal));
                et.addTextChangedListener(new TextWatcher() {
                    @Override public void beforeTextChanged(CharSequence s, int a, int b, int c) { }
                    @Override public void onTextChanged(CharSequence s, int a, int b, int c) { }
                    @Override public void afterTextChanged(Editable s) { refresh(r); }
                });
                top.addView(et, ui.lp(ui.dp(190), ViewGroup.LayoutParams.WRAP_CONTENT, 12, 0, 0, 0));
                c.addView(top);
            } else {
            switch (r.type) {
                case 'i':
                    shown = shownVal == null ? "" : fmtNum(shownVal);
                    et.setInputType(InputType.TYPE_CLASS_NUMBER | InputType.TYPE_NUMBER_FLAG_SIGNED);
                    compact = true;
                    break;
                case 'd':
                    shown = shownVal == null ? "" : fmtNum(shownVal);
                    et.setInputType(InputType.TYPE_CLASS_NUMBER | InputType.TYPE_NUMBER_FLAG_SIGNED | InputType.TYPE_NUMBER_FLAG_DECIMAL);
                    compact = shown.length() <= 8;
                    break;
                case 's':
                    shown = shownVal == null ? "" : String.valueOf(shownVal);
                    et.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
                    compact = shown.length() <= 10 && (it == null || !(it.def instanceof String) || ((String) it.def).length() <= 10);
                    break;
                default:
                    shown = shownVal == null || shownVal == JSONObject.NULL ? "null" : pretty(shownVal);
                    et.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_MULTI_LINE | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
                    et.setTypeface(Typeface.MONOSPACE);
                    et.setTextSize(14);
                    et.setMinLines(2);
                    et.setGravity(Gravity.TOP | Gravity.START);
                    break;
            }
            if (r.type != 'j') {
                et.setSingleLine(true);
                if (compact) et.setGravity(Gravity.END | Gravity.CENTER_VERTICAL);
            }
            et.setText(shown);
            et.addTextChangedListener(new TextWatcher() {
                @Override public void beforeTextChanged(CharSequence s, int a, int b, int c) { }
                @Override public void onTextChanged(CharSequence s, int a, int b, int c) { }
                @Override public void afterTextChanged(Editable s) { refresh(r); }
            });
            r.view = et;
            if (compact) {
                int w = r.type == 's' ? 150 : 120;
                top.addView(et, ui.lp(ui.dp(w), ViewGroup.LayoutParams.WRAP_CONTENT, 12, 0, 0, 0));
                c.addView(top);
            } else {
                c.addView(top);
                c.addView(et, ui.lp(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT, 0, 8, 0, 0));
            }
            }
        }

        // 小字：键名 + 默认值；右边「恢复默认」只在和默认不同时出现
        LinearLayout info = ui.hbox();
        info.setGravity(Gravity.CENTER_VERTICAL);
        r.mark = ui.tv("", 12, ui.sub, Ui.W_REG);
        r.mark.setPadding(0, ui.dp(6), 0, ui.dp(8));
        info.addView(r.mark, ui.lpw(1f));
        r.reset = ui.textButton(it != null ? "恢复默认" : "删除该键", it != null ? ui.orange : ui.bad, new View.OnClickListener() {
            @Override public void onClick(View v) { resetRow(r); }
        });
        r.reset.setTextSize(13);
        r.reset.setMinWidth(0);
        r.reset.setPadding(ui.dp(10), 0, 0, 0);
        info.addView(r.reset);
        c.addView(info);

        gu.body.addView(ui.hline());
        gu.body.addView(wrap, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        gu.rows.add(r);
        rows.add(r);
    }

    /** 行的类型：按默认值表；config 里的实际值类型对不上时按实际值来，免得显示不出来或存错类型。 */
    private static char typeFor(Defaults.Item it, Object orig) {
        char t = it != null ? it.type : inferType(orig);
        if (orig != null && orig != JSONObject.NULL && it != null) {
            boolean ok;
            switch (t) {
                case 'b': ok = orig instanceof Boolean; break;
                case 'i': case 'd': ok = orig instanceof Number; break;
                case 's': ok = orig instanceof String; break;
                default: ok = true;
            }
            if (!ok) t = inferType(orig);
        }
        if (t == 'i' && orig instanceof Double) {
            double d = (Double) orig;
            if (d != Math.rint(d)) t = 'd';
        }
        return t;
    }

    private static char inferType(Object v) {
        if (v instanceof Boolean) return 'b';
        if (v instanceof Integer || v instanceof Long) return 'i';
        if (v instanceof Number) return 'd';
        if (v instanceof String) return 's';
        return 'j';
    }

    // ---------- 行状态 ----------

    /** 界面上这一行当前的值；格式不对抛异常。 */
    private Object current(Row r) throws Exception {
        if (r.type == 'b') return ((Ui.PillSwitch) r.view).isChecked();
        if (r.opts != null) {
            Object tag = r.view.getTag();
            return tag instanceof String ? (String) tag : "";
        }
        Object v = parse(r.type, ((EditText) r.view).getText().toString());
        if (r.item != null && r.item.regex != null && v instanceof String && !((String) v).matches(r.item.regex)) throw new Exception("格式不对");
        return v;
    }

    /** 选择项：给这一行设值。tag 里存真正的值，输入框里显示中文名（没登记的值原样显示）。 */
    private void setChoice(Row r, String value) {
        String label = value;
        for (int i = 0; i < r.opts.length; i++) if (r.opts[i].equals(value)) label = r.optLabels[i];
        r.view.setTag(value);
        ((EditText) r.view).setText(label + "  ▾");
    }

    private void chooseDialog(final Row r) {
        Object tag = r.view.getTag();
        int checked = -1;
        for (int i = 0; i < r.opts.length; i++) if (r.opts[i].equals(tag)) checked = i;
        String[] show = new String[r.opts.length];
        for (int i = 0; i < show.length; i++) show[i] = r.optLabels[i] + (r.optLabels[i].equals(r.opts[i]) ? "" : "\n" + r.opts[i]);
        new AlertDialog.Builder(this)
                .setTitle(r.item != null ? r.item.label : r.key)
                .setSingleChoiceItems(show, checked, new DialogInterface.OnClickListener() {
                    @Override public void onClick(DialogInterface d, int which) {
                        setChoice(r, r.opts[which]);
                        d.dismiss();
                    }
                })
                .setNegativeButton("取消", null)
                .show();
    }

    /** 刷新「橙色竖条 / 默认值小字 / 恢复默认按钮」。 */
    private void refresh(Row r) {
        if (r.removed) return;
        Object cur = null;
        boolean bad = false;
        try { cur = current(r); } catch (Exception e) { bad = true; }
        boolean diff = false;
        if (!bad && r.item != null && r.item.def != null) {
            try { diff = !ConfigWatch.canon(cur).equals(ConfigWatch.canon(r.item.def)); } catch (Throwable ignored) { }
        }
        r.diff = diff;
        StringBuilder sb = new StringBuilder(r.key);
        if (r.type == 'j') sb.append("（JSON）");
        if (r.item != null) sb.append(" · 默认 ").append(r.opts != null ? choiceText(r, r.item.def) : defText(r.item));
        else sb.append(" · 不在默认值表里");
        if (bad) sb.append(" · 格式不对");
        r.mark.setText(sb.toString());
        r.mark.setTextColor(bad ? ui.bad : diff ? ui.orange : ui.sub);
        r.stripe.setBackgroundColor(bad ? ui.bad : diff ? ui.orangeFill : 0);
        r.reset.setVisibility(r.item == null || diff ? View.VISIBLE : View.GONE);
        if (r.extra != null) {
            String s = "";
            if (!bad && cur instanceof Number) {
                long v = ((Number) cur).longValue();
                s = v <= System.currentTimeMillis() ? "现在没有暂停" : "暂停到 " + new SimpleDateFormat("MM-dd HH:mm", Locale.US).format(new Date(v));
            }
            r.extra.setText(s);
            r.extra.setVisibility(s.isEmpty() ? View.GONE : View.VISIBLE);
        }
        updateHeader(r.group);
    }

    private static String choiceText(Row r, Object def) {
        for (int i = 0; i < r.opts.length; i++) if (r.opts[i].equals(def)) return r.optLabels[i];
        return String.valueOf(def);
    }

    private static String defText(Defaults.Item it) {
        Object d = it.def;
        if (d instanceof Boolean) return (Boolean) d ? "开" : "关";
        if (d instanceof String) return ((String) d).isEmpty() ? "空" : (String) d;
        if (d instanceof Number) return fmtNum(d);
        String s = d == null ? "无" : d.toString();
        return s.length() > 60 ? s.substring(0, 60) + "…" : s;
    }

    private static String fmtNum(Object v) {
        if (v instanceof Integer || v instanceof Long) return v.toString();
        if (v instanceof Number) {
            double d = ((Number) v).doubleValue();
            if (d == Math.rint(d) && Math.abs(d) < 1e15) return String.valueOf((long) d);
            try { return new BigDecimal(Double.toString(d)).toPlainString(); } catch (Exception e) { return Double.toString(d); }
        }
        return String.valueOf(v);
    }

    private static String pretty(Object v) {
        try {
            if (v instanceof JSONObject) return ((JSONObject) v).toString(2);
            if (v instanceof JSONArray) return v.toString();
        } catch (Exception ignored) { }
        return String.valueOf(v);
    }

    /** 按行类型解析输入；格式不对抛异常。 */
    private static Object parse(char type, String s) throws Exception {
        String t = s.trim();
        switch (type) {
            case 's': return s;
            case 'i': {
                try { return Long.parseLong(t); }
                catch (NumberFormatException e) { return checkNum(Double.parseDouble(t)); }   // 允许把整数改成小数
            }
            case 'd': {
                double d = checkNum(Double.parseDouble(t));
                if (d == Math.rint(d) && t.indexOf('.') < 0 && t.indexOf('e') < 0 && t.indexOf('E') < 0 && Math.abs(d) < 9e15) return (long) d;
                return d;
            }
            default: {
                JSONTokener tk = new JSONTokener(t);
                Object v = tk.nextValue();
                if (tk.nextClean() != 0) throw new Exception("多余内容");
                return v == null ? JSONObject.NULL : v;
            }
        }
    }

    private static double checkNum(double d) throws Exception {
        if (Double.isNaN(d) || Double.isInfinite(d)) throw new Exception("不是有效数字");
        return d;
    }

    // ---------- 保存 ----------

    private void save() {
        if (!canSave) { toast("config.json 现在读不了，不能保存。点「恢复」重试"); return; }
        final JSONObject top = new JSONObject();
        final Map<String, JSONObject> subs = new LinkedHashMap<>();
        int bad = 0;
        try {
            for (Row r : rows) {
                if (r.removed) continue;
                Object cur;
                try {
                    cur = current(r);
                } catch (Exception e) {
                    bad++;
                    if (r.view instanceof EditText) ((EditText) r.view).setError(r.type == 'j' ? "JSON 格式不对" : "格式不对");
                    continue;
                }
                Object eff = r.orig != null ? r.orig : (r.item != null ? r.item.def : null);
                if (eff != null && ConfigWatch.canon(cur).equals(ConfigWatch.canon(eff))) continue;   // 没改
                if (eff == null && r.orig == null && cur instanceof String && ((String) cur).isEmpty()) continue;
                if (r.parent == null) {
                    top.put(r.key, cur);
                } else {
                    JSONObject m = subs.get(r.parent);
                    if (m == null) { m = new JSONObject(); subs.put(r.parent, m); }
                    m.put(r.sub, cur);
                }
            }
        } catch (Exception e) {
            toast("保存失败：" + e);
            return;
        }
        if (bad > 0) { toast("有 " + bad + " 项格式不对（已标红），没有保存"); return; }
        if (top.length() == 0 && subs.isEmpty()) { toast("没有改动"); return; }
        ex.execute(new Runnable() {
            @Override public void run() {
                String err = null;
                List<String> changed = new ArrayList<>();
                try {
                    JSONObject patch = new JSONObject(top.toString());
                    if (!subs.isEmpty()) {
                        JSONObject fresh = ConfigWatch.readConfig(SettingsActivity.this);
                        if (fresh == null) throw new IllegalStateException("config.json 解析失败，没有改动（先修好文件）");
                        for (Map.Entry<String, JSONObject> e : subs.entrySet()) {
                            JSONObject po = fresh.optJSONObject(e.getKey());
                            JSONObject n = po == null ? new JSONObject() : new JSONObject(po.toString());
                            JSONObject ch = e.getValue();
                            for (Iterator<String> it = ch.keys(); it.hasNext(); ) {
                                String sk = it.next();
                                Object v = ch.get(sk);
                                if (v == JSONObject.NULL) n.remove(sk); else n.put(sk, v);
                            }
                            patch.put(e.getKey(), n.length() == 0 ? JSONObject.NULL : n);
                        }
                    }
                    ConfigWatch.patchConfig(SettingsActivity.this, patch, "ui", changed);
                    Store.log(SettingsActivity.this, "设置页(ui)改了 " + changed);
                } catch (Throwable t) {
                    err = msg(t);
                }
                final String fe = err;
                final List<String> fc = changed;
                runOnUiThread(new Runnable() {
                    @Override public void run() {
                        if (isFinishing() || isDestroyed()) return;
                        if (fe != null) { toast("保存失败：" + fe); return; }
                        load("已保存 " + fc.size() + " 项：" + join(fc) + "\n下一轮生效");
                    }
                });
            }
        });
    }

    // ---------- 恢复默认 ----------

    private void resetRow(final Row r) {
        final String key = r.key, parent = r.parent, sub = r.sub;
        ex.execute(new Runnable() {
            @Override public void run() {
                String err = null;
                boolean did = false;
                try {
                    JSONObject patch = new JSONObject();
                    if (parent == null) {
                        patch.put(key, JSONObject.NULL);
                    } else {
                        JSONObject fresh = ConfigWatch.readConfig(SettingsActivity.this);
                        if (fresh == null) throw new IllegalStateException("config.json 解析失败，没有改动（先修好文件）");
                        JSONObject po = fresh.optJSONObject(parent);
                        if (po != null && po.has(sub)) {
                            JSONObject n = new JSONObject(po.toString());
                            n.remove(sub);
                            patch.put(parent, n.length() == 0 ? JSONObject.NULL : n);
                        }
                    }
                    if (patch.length() > 0) {
                        List<String> changed = new ArrayList<>();
                        ConfigWatch.patchConfig(SettingsActivity.this, patch, "ui", changed);
                        did = !changed.isEmpty();
                        if (did) Store.log(SettingsActivity.this, "设置页(ui)恢复默认 " + key);
                    }
                } catch (Throwable t) {
                    err = msg(t);
                }
                final String fe = err;
                final boolean fd = did;
                runOnUiThread(new Runnable() {
                    @Override public void run() {
                        if (isFinishing() || isDestroyed()) return;
                        if (fe != null) { toast("恢复失败：" + fe); return; }
                        applyDefault(r);
                        toast(fd ? "已恢复默认：" + key : "config 里本来就没有这一项");
                    }
                });
            }
        });
    }

    /** 恢复默认后就地更新这一行（不重建界面，别的行没保存的修改不会丢）。 */
    private void applyDefault(Row r) {
        r.orig = null;
        if (r.item == null) {   // 没有默认值的键：删掉就是没了
            r.removed = true;
            r.wrap.setVisibility(View.GONE);
            updateHeader(r.group);
            return;
        }
        Object d = r.item.def;
        if (r.view instanceof Ui.PillSwitch) {
            ((Ui.PillSwitch) r.view).setChecked(d instanceof Boolean && (Boolean) d);
        } else if (r.opts != null) {
            setChoice(r, d == null ? "" : String.valueOf(d));
        } else {
            String shown;
            if (r.type == 'i' || r.type == 'd') shown = fmtNum(d);
            else if (r.type == 's') shown = d == null ? "" : String.valueOf(d);
            else shown = d == null ? "null" : pretty(d);
            ((EditText) r.view).setText(shown);
            ((EditText) r.view).setError(null);
        }
        refresh(r);
    }

    private void confirmResetAll() {
        if (!canSave) { toast("config.json 现在读不了，不能操作"); return; }
        Set<String> keys = new LinkedHashSet<>();
        for (Row r : rows) {
            if (r.removed || r.item == null || r.orig == null) continue;
            keys.add(r.parent != null ? r.parent : r.key);
        }
        if (keys.isEmpty()) { toast("config 里没有可恢复的项，现在全是默认"); return; }
        StringBuilder sb = new StringBuilder("config.json 里这 " + keys.size() + " 个键会被删掉，回到默认值：\n\n");
        int n = 0;
        for (String k : keys) {
            if (n++ >= 14) { sb.append("…\n"); break; }
            sb.append(k).append('\n');
        }
        sb.append("\n包括模块开关、家里的 Wi-Fi 和位置等。没归类的键不动。没保存的修改也会丢。「聊天通知记谁和第一行」保持你现在选的，不会被改。");
        new AlertDialog.Builder(this)
                .setTitle("全部恢复默认？")
                .setMessage(sb.toString())
                .setNegativeButton("取消", null)
                .setPositiveButton("确定恢复", new DialogInterface.OnClickListener() {
                    @Override public void onClick(DialogInterface d, int w) { resetAll(); }
                }).show();
    }

    private void resetAll() {
        ex.execute(new Runnable() {
            @Override public void run() {
                String err = null;
                List<String> changed = new ArrayList<>();
                try {
                    JSONObject fresh = ConfigWatch.readConfig(SettingsActivity.this);
                    if (fresh == null) throw new IllegalStateException("config.json 解析失败，没有改动（先修好文件）");
                    JSONObject patch = new JSONObject();
                    Set<String> cfgParents = new HashSet<>();
                    for (Defaults.Item it : Defaults.all()) {
                        int dot = it.key.indexOf('.');
                        if (dot >= 0) cfgParents.add(it.key.substring(0, dot));
                    }
                    for (Iterator<String> it = fresh.keys(); it.hasNext(); ) {
                        String k = it.next();
                        if (Defaults.find(k) != null || cfgParents.contains(k)) patch.put(k, JSONObject.NULL);
                    }
                    Migrate.keepChatChoice(fresh, patch);   // 聊天通知记不记内容是本人选的：整批恢复不动它
                    if (patch.length() > 0) ConfigWatch.patchConfig(SettingsActivity.this, patch, "ui", changed);
                    Store.log(SettingsActivity.this, "设置页(ui)全部恢复默认 " + changed);
                } catch (Throwable t) {
                    err = msg(t);
                }
                final String fe = err;
                final int n = changed.size();
                runOnUiThread(new Runnable() {
                    @Override public void run() {
                        if (isFinishing() || isDestroyed()) return;
                        if (fe != null) { toast("恢复失败：" + fe); return; }
                        load("已恢复默认，共 " + n + " 个键");
                    }
                });
            }
        });
    }

    // ---------- 小工具 ----------

    private void toast(String s) { Toast.makeText(this, s, Toast.LENGTH_LONG).show(); }

    private static String msg(Throwable t) { return t.getMessage() != null ? t.getMessage() : t.toString(); }

    private static String join(List<String> l) {
        StringBuilder sb = new StringBuilder();
        for (String s : l) { if (sb.length() > 0) sb.append("、"); sb.append(s); }
        return sb.toString();
    }
}
