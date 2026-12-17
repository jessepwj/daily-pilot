package app.dailypilot.companion;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Context;
import android.content.DialogInterface;
import android.content.Intent;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.location.Location;
import android.location.LocationManager;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;

import app.dailypilot.companion.MainActivity.Ui;

import org.json.JSONArray;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ExecutorService;

/**
 * 设置页的「简要」模式（给普通人用）：每项一张小卡片，标题 + 一行说明 + 互斥选项，点一下立刻生效。
 * 「详细」模式（完整参数表）仍在 SettingsActivity 里，这里只管简要页的界面和「选项 ⇄ 配置键值」的映射。
 *
 * 分两层：
 *   Model  纯函数：一张表「行 → 标题/说明/选项/推荐下标/每个选项对应哪几个键值」，加上
 *          read（配置 → 当前选中的下标，-1 = 自定义）、assign/resetItems（下标 → 要写的补丁）、Patch.build（补丁合并进最新配置）。
 *          read 和 assign 用同一张表，所以互为逆运算；不依赖界面，Mac 上可以直接测。
 *   界面   循环渲染 Model.ITEMS；构建一次，之后只就地更新选中状态（滚动位置不会丢）。
 * 所有读写配置都在 SettingsActivity 传进来的后台单线程里做，写入走 ConfigWatch.patchConfig(..., "ui", ...)，改动自动进时间轴。
 * 模块参数（mod_xxx_cfg 里的子键）只改要改的那一个子键，其余子键原样保留；对象被删光才删整个键。
 */
final class SimpleSettings {
    /** 最近定位点超过这么久就当没有（和 home_loc_fresh_sec 的缺省 1200 秒一致）。 */
    private static final long FIX_FRESH_MS = 20 * 60_000L;
    private static final int MATCH = ViewGroup.LayoutParams.MATCH_PARENT, WRAP = ViewGroup.LayoutParams.WRAP_CONTENT;

    // =====================================================================
    // Model：映射表与判定（纯函数）
    // =====================================================================
    static final class Model {
        static final class Item {
            final String id, group, title, desc;
            final String[] labels;      // 选项文字
            final String[] details;     // 选项下面的小字；null = 选项很短，用横排胶囊
            final Object[][] sets;      // sets[i] = {路径, 值, 路径, 值, …}：选第 i 项就写这些；路径 "a.b" = 对象 a 里的子键 b
            final int rec;              // 推荐下标；-1 = 这一项不给推荐（由本人自己选）
            final boolean inReset;      // 「恢复推荐设置」会不会动它
            int confirmIdx = -1;        // 选到这个下标前要先弹确认框
            String confirmTitle, confirmMsg, confirmYes;

            Item(String id, String group, String title, String desc, String[] labels, String[] details, Object[][] sets, int rec, boolean inReset) {
                this.id = id;
                this.group = group;
                this.title = title;
                this.desc = desc;
                this.labels = labels;
                this.details = details;
                this.sets = sets;
                this.rec = rec;
                this.inReset = inReset;
            }
        }

        /** 路径 → 缺省值（config 里没有这个键时代码实际用的值；和 Cfg 以及各模块的缺省一致）。没登记 = 没有固定缺省。 */
        static final Map<String, Object> DEF = new HashMap<>();
        static final List<Item> ITEMS = new ArrayList<>();

        static final String G_PHOTO = "眼镜拍照", G_REC = "全天录音", G_OTHER = "其他记录", G_SPACE = "手机空间";

        static {
            DEF.put("enabled", true);
            DEF.put("window_start", "07:00");
            DEF.put("window_end", "22:00");
            DEF.put("ivl_scale", 1.0);
            DEF.put("at_home_stop", true);
            DEF.put("transfer_sec", 7200);
            DEF.put("mod_rec", false);   // 注意：全天录音模块缺省是关（Rec.defaultOn），其余模块缺省都是开
            DEF.put("mod_rec_cfg.night_enabled", false);   // 夜里不录缺省关；选「是」时连起止时间一起写（mod_rec_cfg.night_from / night_to 缺省为空）
            DEF.put("mod_rec_cfg.bitrate_kbps", 32);
            DEF.put("mod_loc", true);
            DEF.put("mod_notif", true);
            DEF.put("mod_notif_cfg.chat_preview", true);
            DEF.put("mod_calllog", true);
            DEF.put("mod_events", true);
            DEF.put("mod_alerts", true);
            DEF.put("mod_morning", true);   // 没登记的话，新装的手机上这一项会显示成「自定义」、开和关都不亮
            DEF.put("mod_care", true);
            DEF.put("mod_cleanup_cfg.dry_run", true);
            // mod_cleanup_cfg.dirs 没有固定缺省（代码里是一长串目录）：不登记，读不到就当「不是只有录音」

            // ---------- 眼镜拍照（1–6；第 5 项是「设为家」按钮，不在表里）----------
            onOff("photo_on", G_PHOTO, "自动拍照", "眼镜自动拍照的总开关。关了就完全不拍。", "enabled");
            ITEMS.add(new Item("photo_time", G_PHOTO, "拍照时间", "只在这个时间段里拍，其余时间不拍。",
                    new String[]{"白天", "早晚长一点", "全天"},
                    new String[]{"7点到22点", "6点到23点", "不限时间"},
                    new Object[][]{
                            {"window_start", "07:00", "window_end", "22:00"},
                            {"window_start", "06:00", "window_end", "23:00"},
                            {"window_start", "00:00", "window_end", "23:59"}}, 0, true));
            ITEMS.add(new Item("photo_freq", G_PHOTO, "多久拍一张", "程序按你在哪、动不动、周围有没有人在说话自己调：公司约15分钟，户外约2到5分钟，不会比1.5分钟更密。这里整体调快慢。",
                    new String[]{"省电", "标准", "密集"},
                    new String[]{"整体慢六成（户外约3到8分钟）", "标准（公司15分钟，户外最多5分钟）", "整体快四分之一，更费电"},
                    new Object[][]{
                            {"ivl_scale", 1.6},
                            {"ivl_scale", 1.0},
                            {"ivl_scale", 0.75}}, 1, true));
            ITEMS.add(new Item("at_home", G_PHOTO, "在家时", "选「不拍」：在家时眼镜不拍照，离开家后自动恢复。",
                    new String[]{"不拍", "也拍"}, null,
                    new Object[][]{{"at_home_stop", true}, {"at_home_stop", false}}, 0, true));
            ITEMS.add(new Item("transfer", G_PHOTO, "照片传到电脑", "隔多久把眼镜里的照片传到电脑一次。",
                    new String[]{"每小时", "每2小时", "每4小时"}, null,
                    new Object[][]{{"transfer_sec", 3600}, {"transfer_sec", 7200}, {"transfer_sec", 14400}}, 1, true));

            // ---------- 全天录音（7–9）----------
            // 录音要本人明确选开，所以「恢复推荐设置」不动它（inReset=false）
            ITEMS.add(new Item("rec_on", G_REC, "全天录音", "用手机麦克风一直录音，存成小文件。打电话时自动暂停，结束后接着录。",
                    new String[]{"开", "关"}, null, new Object[][]{{"mod_rec", true}, {"mod_rec", false}}, 0, false));
            ITEMS.add(new Item("rec_night", G_REC, "夜里（23点到7点）在家时不录", "选「是」：夜里在家就不录，不在家照常录；要先设好家的位置或家里 Wi-Fi，否则不起作用（用电脑命令装机时默认设成到点一律不录，不看在不在家）。选「否」：夜里也一直录。",
                    new String[]{"是", "否，一直录"}, null,
                    new Object[][]{{"mod_rec_cfg.night_enabled", true, "mod_rec_cfg.night_from", "23:00", "mod_rec_cfg.night_to", "07:00"}, {"mod_rec_cfg.night_enabled", false}}, 1, true));
            ITEMS.add(new Item("rec_quality", G_REC, "录音清晰度", "越清晰，录音占的手机空间越大。下一段录音开始生效。",
                    new String[]{"省空间", "标准", "清晰"},
                    new String[]{"约每小时10MB", "约每小时14MB", "约每小时21MB"},
                    new Object[][]{{"mod_rec_cfg.bitrate_kbps", 24}, {"mod_rec_cfg.bitrate_kbps", 32}, {"mod_rec_cfg.bitrate_kbps", 48}}, 1, true));

            // ---------- 其他记录（10–14）----------
            onOff("loc", G_OTHER, "记录位置", "定时记下你去过哪里。", "mod_loc");
            onOff("notif", G_OTHER, "记录通知", "记下手机收到的通知，整理一天时用得上。", "mod_notif");
            ITEMS.add(new Item("chat_preview", G_OTHER, "微信消息记到哪一步", "选「谁和开头一行」：微信每来一条新消息，记下是谁发的、这条消息开头的一行（最多 80 个字），这样才知道今天谁找过你、大概什么事。选「只记条数」：只知道来了几条。",
                    new String[]{"谁和开头一行", "只记条数"}, null,
                    new Object[][]{{"mod_notif_cfg.chat_preview", true}, {"mod_notif_cfg.chat_preview", false}}, -1, false));   // 记不记消息里的话由本人自己选：不标推荐，「恢复推荐设置」也不动它
            ITEMS.add(new Item("events", G_OTHER, "记录通话、亮屏和步数", "记下通话的起止时间（不记号码）、什么时候亮屏用手机、走了多少步。",
                    new String[]{"开", "关"}, null,
                    new Object[][]{{"mod_calllog", true, "mod_events", true}, {"mod_calllog", false, "mod_events", false}}, 0, true));
            onOff("alerts", G_OTHER, "出问题时提醒我", "长时间没录音、手机空间不足、模块反复出错时，会发通知提醒你。", "mod_alerts");
            onOff("morning", G_OTHER, "早上提醒没办完的事", "还有答应过别人、没办完的事时，每天早上八点半左右发一条通知提醒你。没有就不打扰。", "mod_morning");
            onOff("care", G_OTHER, "自动重连 Tailscale", "掉线时自动重连，电脑才能一直连上手机。没用 Tailscale 可以不管它。", "mod_care");

            // ---------- 手机空间（15）----------
            // 清什么、留多久由电脑端定（装好时电脑会同步过来并打开）；这里只管「真清」还是「先不清」这一个开关
            Item cl = new Item("cleanup", G_SPACE, "自动清理电脑已存好的内容",
                    "开：电脑上已经完整存好的录音和记录，过一段时间会自动从手机上清掉，手机不会被占满。先不删：全都留在手机上。",
                    new String[]{"开", "先不删"}, null,
                    new Object[][]{{"mod_cleanup_cfg.dry_run", false}, {"mod_cleanup_cfg.dry_run", true}},
                    0, false);   // 推荐「开」（电脑确认存好才清）；删除开关必须本人明确选，所以「恢复推荐设置」不动它
            cl.confirmIdx = 0;
            cl.confirmTitle = "开启自动清理？";
            cl.confirmMsg = "只会清掉电脑上已经完整存好（大小和校验都对得上）的内容，电脑上那一份不受影响；手机上清掉的不能恢复。确定开启？";
            cl.confirmYes = "确定开启";
            ITEMS.add(cl);
        }

        private static void onOff(String id, String group, String title, String desc, String key) {
            ITEMS.add(new Item(id, group, title, desc, new String[]{"开", "关"}, null, new Object[][]{{key, true}, {key, false}}, 0, true));
        }

        /** 选项的完整说法，例如「白天（7点到22点）」。 */
        static String fullLabel(Item it, int i) {
            String d = it.details == null ? null : it.details[i];
            return d == null || d.isEmpty() ? it.labels[i] : it.labels[i] + "（" + d + "）";
        }

        // ---------- 读：配置 → 当前选中的下标 ----------

        /** 配置里某个路径的当前值；没有（或是 JSON null）就用缺省值（可能为 null）。 */
        static Object cur(JSONObject cfg, String path) {
            int d = path.indexOf('.');
            Object v;
            if (d < 0) {
                v = cfg.opt(path);
            } else {
                JSONObject po = cfg.optJSONObject(path.substring(0, d));
                v = po == null ? null : po.opt(path.substring(d + 1));
            }
            if (v == null || v == JSONObject.NULL) return DEF.get(path);
            return v;
        }

        /** 当前选中第几项；和所有选项都对不上返回 -1（界面显示「自定义」）。 */
        static int read(Item it, JSONObject cfg) {
            for (int i = 0; i < it.sets.length; i++) {
                boolean all = true;
                for (int k = 0; k + 1 < it.sets[i].length; k += 2) {
                    if (!same(cur(cfg, (String) it.sets[i][k]), it.sets[i][k + 1])) { all = false; break; }
                }
                if (all) return i;
            }
            return -1;
        }

        static boolean same(Object a, Object b) {
            if (a == null || b == null) return a == b;
            if (a instanceof String && b instanceof String) {
                int x = minutes((String) a), y = minutes((String) b);
                if (x >= 0 && y >= 0) return x == y;   // 「7:00」和「07:00」是同一个时刻
                return a.equals(b);
            }
            return ConfigWatch.canon(norm(a)).equals(ConfigWatch.canon(norm(b)));   // 数字 1 和 1.0 视为相同
        }

        private static Object norm(Object v) { return v instanceof String[] ? arr((String[]) v) : v; }

        private static JSONArray arr(String[] a) { return new JSONArray(Arrays.asList(a)); }

        /** "H:MM" / "HH:MM" → 当天第几分钟；不是时间返回 -1。 */
        static int minutes(String s) {
            if (s == null) return -1;
            String t = s.trim();
            int c = t.indexOf(':');
            if (c < 1 || c > 2 || t.length() - c != 3) return -1;
            try {
                int h = Integer.parseInt(t.substring(0, c)), m = Integer.parseInt(t.substring(c + 1));
                if (h < 0 || h > 23 || m < 0 || m > 59) return -1;
                return h * 60 + m;
            } catch (NumberFormatException e) { return -1; }
        }

        // ---------- 写：下标 → 补丁 ----------

        /** 补丁：顶层键 → 值（JSONObject.NULL = 删键）；子键按父对象分组，build 时合并进最新的父对象。 */
        static final class Patch {
            final LinkedHashMap<String, Object> top = new LinkedHashMap<>();
            final LinkedHashMap<String, LinkedHashMap<String, Object>> subs = new LinkedHashMap<>();

            boolean isEmpty() { return top.isEmpty() && subs.isEmpty(); }

            void set(String path, Object v) {
                Object val = v instanceof String[] ? arr((String[]) v) : v;
                int d = path.indexOf('.');
                if (d < 0) {
                    top.put(path, val);
                } else {
                    String parent = path.substring(0, d);
                    LinkedHashMap<String, Object> m = subs.get(parent);
                    if (m == null) { m = new LinkedHashMap<>(); subs.put(parent, m); }
                    m.put(path.substring(d + 1), val);
                }
            }

            /**
             * 变成 ConfigWatch.patchConfig 要的补丁（它只做顶层浅合并，值为 JSONObject.NULL 表示删键）。
             * 子键：先拷贝磁盘上最新的父对象，只改这几个子键，再整个写回，所以其余子键（wake_screen 等）都保留。
             */
            JSONObject build(JSONObject fresh) throws Exception {
                JSONObject p = new JSONObject();
                for (Map.Entry<String, Object> e : top.entrySet()) p.put(e.getKey(), e.getValue());
                for (Map.Entry<String, LinkedHashMap<String, Object>> e : subs.entrySet()) {
                    String parent = e.getKey();
                    JSONObject po = fresh.optJSONObject(parent);
                    if (po == null && fresh.has(parent) && !fresh.isNull(parent)) {
                        throw new IllegalStateException("有一项设置的格式不对，请先到「详细」里处理");
                    }
                    JSONObject n = po == null ? new JSONObject() : new JSONObject(po.toString());
                    for (Map.Entry<String, Object> s : e.getValue().entrySet()) {
                        if (s.getValue() == JSONObject.NULL) n.remove(s.getKey()); else n.put(s.getKey(), s.getValue());
                    }
                    if (po == null && n.length() == 0) continue;   // 本来就没有这个对象，也没东西要写
                    p.put(parent, n.length() == 0 ? JSONObject.NULL : n);
                }
                return p;
            }
        }

        /** 选第 idx 项：把它的键值都写进补丁。 */
        static void assign(Patch p, Item it, int idx) {
            Object[] kv = it.sets[idx];
            for (int k = 0; k + 1 < kv.length; k += 2) p.set((String) kv[k], kv[k + 1]);
        }

        /** 「恢复推荐设置」会改哪些项：当前不是推荐值（含自定义）、并且允许被恢复的。 */
        static List<Item> resetItems(JSONObject cfg) {
            List<Item> l = new ArrayList<>();
            for (Item it : ITEMS) if (it.inReset && read(it, cfg) != it.rec) l.add(it);
            return l;
        }

        /** 把这些项设回推荐：推荐值等于缺省值的就删键，否则（全天录音）显式写出推荐值。 */
        static Patch resetPatch(List<Item> items) {
            Patch p = new Patch();
            for (Item it : items) {
                Object[] kv = it.sets[it.rec];
                for (int k = 0; k + 1 < kv.length; k += 2) {
                    String path = (String) kv[k];
                    if (same(DEF.get(path), kv[k + 1])) p.set(path, JSONObject.NULL); else p.set(path, kv[k + 1]);
                }
            }
            return p;
        }
    }

    // =====================================================================
    // 小部件
    // =====================================================================

    interface IntClick { void on(int i); }

    /** 两段 / 多段切换（设置页顶部的「简要 | 详细」用它）。 */
    static final class Seg {
        final LinearLayout view;
        private final Ui ui;
        private final TextView[] tabs;

        Seg(Ui ui, String[] labels, int sel, final IntClick cb) {
            this.ui = ui;
            view = ui.hbox();
            view.setBackground(ui.shape(ui.surface2, ui.line, 1, 14));
            view.setPadding(ui.dp(3), ui.dp(3), ui.dp(3), ui.dp(3));
            tabs = new TextView[labels.length];
            for (int i = 0; i < labels.length; i++) {
                final int fi = i;
                TextView t = ui.tv(labels[i], 16, ui.text, Ui.W_MED);
                t.setGravity(Gravity.CENTER);
                t.setMinHeight(ui.dp(44));
                t.setClickable(true);
                t.setOnClickListener(new View.OnClickListener() {
                    @Override public void onClick(View v) { cb.on(fi); }
                });
                tabs[i] = t;
                view.addView(t, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
            }
            select(sel);
        }

        void select(int sel) {
            for (int i = 0; i < tabs.length; i++) {
                boolean on = i == sel;
                tabs[i].setBackground(on ? ui.shape(ui.primary, 0, 0, 11) : ui.press(0, Ui.alpha(ui.text, 0x14), 0, 0, 11));
                tabs[i].setTextColor(on ? ui.onPrimary : ui.text);
            }
        }
    }

    /** 单选圆点（竖排选项用）。 */
    private static final class Radio extends View {
        private final Paint p = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final int onColor, offColor;
        private final float d;
        private boolean sel;

        Radio(Context c, int onColor, int offColor) {
            super(c);
            this.onColor = onColor;
            this.offColor = offColor;
            d = c.getResources().getDisplayMetrics().density;
        }

        void set(boolean s) {
            sel = s;
            invalidate();
        }

        @Override protected void onDraw(Canvas cv) {
            float cx = getWidth() / 2f, cy = getHeight() / 2f, r = Math.min(getWidth(), getHeight()) / 2f - 1.5f * d;
            p.setStyle(Paint.Style.STROKE);
            p.setStrokeWidth(2f * d);
            p.setColor(sel ? onColor : offColor);
            cv.drawCircle(cx, cy, r, p);
            if (sel) {
                p.setStyle(Paint.Style.FILL);
                cv.drawCircle(cx, cy, r * 0.5f, p);
            }
        }
    }

    private static final class Spot {
        final double lat, lon;
        final long time;
        final float acc;   // 米；-1 = 不知道

        Spot(double lat, double lon, long time, float acc) {
            this.lat = lat;
            this.lon = lon;
            this.time = time;
            this.acc = acc;
        }
    }

    // =====================================================================
    // 界面
    // =====================================================================
    private final Activity act;
    private final Ui ui;
    private final ExecutorService ex;
    private final LinearLayout box;
    private boolean active;      // 现在是不是简要模式（详细模式下不能碰 box）
    private boolean built;
    private JSONObject lastCfg;  // 最近一次读到的配置（只在主线程用，给「恢复推荐设置」列清单）
    private final List<ItemView> views = new ArrayList<>();
    private HomeView home;

    SimpleSettings(Activity act, Ui ui, ExecutorService ex, LinearLayout box) {
        this.act = act;
        this.ui = ui;
        this.ex = ex;
        this.box = box;
    }

    /** 切到简要模式 = true；切走 = false（下次再进会重新建界面，因为 box 已经被详细页占用）。 */
    void setActive(boolean a) {
        active = a;
        if (!a) {
            built = false;
            views.clear();
            home = null;
            lastCfg = null;
        }
    }

    private boolean dead() { return act.isFinishing() || act.isDestroyed(); }

    /** 后台读配置和最近定位，回主线程渲染。toastMsg 非空就提示一句。 */
    void load(final String toastMsg) {
        if (!active) return;
        final Context app = act.getApplicationContext();
        try {
            ex.execute(new Runnable() {
                @Override public void run() {
                    JSONObject c = null;
                    Spot sp = null;
                    try { c = readFresh(app); } catch (Throwable ignored) { }
                    try { sp = bestSpot(app); } catch (Throwable ignored) { }
                    final JSONObject fc = c;
                    final Spot fs = sp;
                    act.runOnUiThread(new Runnable() {
                        @Override public void run() {
                            if (dead() || !active) return;
                            try { render(fc, fs); } catch (Throwable t) { showError("界面生成失败：" + friendly(t)); }
                            if (toastMsg != null) toast(toastMsg, false);
                        }
                    });
                }
            });
        } catch (Throwable t) {
            if (!dead() && active) showError("读取失败：" + friendly(t));
        }
    }

    private void showError(String s) {
        box.removeAllViews();
        built = false;
        views.clear();
        home = null;
        lastCfg = null;
        LinearLayout c = ui.card();
        c.addView(ui.tv(s, 16, ui.bad, Ui.W_BOLD));
        TextView t = ui.tv("设置文件可能正在被写入，或者格式坏了，现在改不了。稍等一下再点「重试」。", 14, ui.text, Ui.W_REG);
        t.setPadding(0, ui.dp(6), 0, ui.dp(10));
        c.addView(t);
        c.addView(ui.button("重试", Ui.B_OUTLINE, new View.OnClickListener() {
            @Override public void onClick(View v) { load(null); }
        }), ui.lp(MATCH, ui.dp(48)));
        box.addView(c, ui.lp(MATCH, WRAP, 0, 8, 0, 0));
    }

    private void render(JSONObject cfg, Spot spot) {
        if (cfg == null) { showError("设置文件读不了"); return; }
        lastCfg = cfg;
        if (!built) build(cfg);
        for (ItemView v : views) v.show(Model.read(v.it, cfg));
        if (home != null) home.show(spot);
    }

    private void build(JSONObject cfg) {
        box.removeAllViews();
        views.clear();
        home = null;
        // 没配眼镜地址（mac 为空）= 不用眼镜：整组「眼镜拍照」不列，「家的位置」挪到全天录音后面（夜里在家不录要用它）
        final boolean glass = cfg != null && !cfg.optString("mac", "").trim().isEmpty();
        String lastGroup = null;
        for (Model.Item it : Model.ITEMS) {
            if (!glass && it.group.equals(Model.G_PHOTO)) continue;
            if (!it.group.equals(lastGroup)) {
                TextView h = ui.tv(it.group, 15, ui.sub, Ui.W_BOLD);
                h.setPadding(ui.dp(4), lastGroup == null ? ui.dp(2) : ui.dp(14), 0, ui.dp(6));
                box.addView(h);
                lastGroup = it.group;
            }
            ItemView v = new ItemView(it);
            views.add(v);
            box.addView(v.card, ui.lp(MATCH, WRAP, 0, 0, 0, 10));
            if (it.id.equals(glass ? "at_home" : "rec_quality")) {   // 第 5 项：设为家（按钮，不是选项），紧跟「在家时」；没眼镜时跟在全天录音那组后面
                home = new HomeView(glass);
                box.addView(home.card, ui.lp(MATCH, WRAP, 0, 0, 0, 10));
            }
        }
        TextView reset = ui.button("恢复推荐设置", Ui.B_OUTLINE, new View.OnClickListener() {
            @Override public void onClick(View v) { onReset(); }
        });
        box.addView(reset, ui.lp(MATCH, ui.dp(52), 0, 14, 0, 0));
        TextView note = ui.tv("「家的位置」「微信消息记到哪一步」和「自动清理电脑已存好的内容」不会被改。", 13, ui.sub, Ui.W_REG);
        note.setPadding(ui.dp(4), ui.dp(8), 0, ui.dp(8));
        box.addView(note);
        built = true;
    }

    /** 一个设置项的小卡片。构建一次，之后 show() 只更新选中状态。 */
    private final class ItemView {
        final Model.Item it;
        final LinearLayout card;
        final TextView badge;
        final View customRow;
        TextView[] pills;           // 选项短：横排胶囊
        LinearLayout[] rows;        // 选项带说明：竖排
        Radio[] radios;
        int shown = -2;

        ItemView(Model.Item item) {
            it = item;
            card = ui.card();
            LinearLayout head = ui.hbox();
            head.setGravity(Gravity.CENTER_VERTICAL);
            head.addView(ui.tv(it.title, 16, ui.text, Ui.W_BOLD), ui.lpw(1f));
            badge = ui.tv(it.rec < 0 ? "" : "推荐选「" + it.labels[it.rec] + "」", 13, ui.sub, Ui.W_REG);   // 只是提示，不是报错：不用橙色、不写「非推荐」
            badge.setVisibility(View.GONE);
            head.addView(badge, ui.lp(WRAP, WRAP, 8, 0, 0, 0));
            card.addView(head);
            TextView d = ui.tv(it.desc, 14, ui.sub, Ui.W_REG);
            d.setLineSpacing(0, 1.1f);
            d.setPadding(0, ui.dp(3), 0, 0);
            card.addView(d);

            // 配置里的值和任何选项都对不上：一个不可点的选中胶囊「自定义」+ 小字
            LinearLayout cr = ui.hbox();
            cr.setGravity(Gravity.CENTER_VERTICAL);
            cr.addView(ui.pill("自定义", ui.orange, ui.orangeSoft));
            cr.addView(ui.tv("在详细设置里改过", 13, ui.sub, Ui.W_REG), ui.lp(WRAP, WRAP, 8, 0, 0, 0));
            cr.setVisibility(View.GONE);
            customRow = cr;
            card.addView(cr, ui.lp(WRAP, WRAP, 0, 10, 0, 0));

            int n = it.labels.length;
            if (it.details == null) {
                pills = new TextView[n];
                LinearLayout line = ui.hbox();
                for (int i = 0; i < n; i++) {
                    final int fi = i;
                    TextView p = ui.tv(it.labels[i], 15, ui.text, Ui.W_MED);
                    p.setGravity(Gravity.CENTER);
                    p.setMinHeight(ui.dp(48));
                    p.setMaxLines(2);
                    p.setPadding(ui.dp(4), ui.dp(6), ui.dp(4), ui.dp(6));
                    p.setClickable(true);
                    p.setOnClickListener(new View.OnClickListener() {
                        @Override public void onClick(View v) { pick(it, shown, fi); }
                    });
                    pills[i] = p;
                    line.addView(p, ui.lp(0, WRAP, i == 0 ? 0 : 3, 0, i == n - 1 ? 0 : 3, 0, 1f));
                }
                card.addView(line, ui.lp(MATCH, WRAP, 0, 10, 0, 0));
            } else {
                rows = new LinearLayout[n];
                radios = new Radio[n];
                for (int i = 0; i < n; i++) {
                    final int fi = i;
                    LinearLayout row = ui.hbox();
                    row.setGravity(Gravity.CENTER_VERTICAL);
                    row.setMinimumHeight(ui.dp(56));
                    row.setPadding(ui.dp(12), ui.dp(8), ui.dp(12), ui.dp(8));
                    row.setClickable(true);
                    row.setOnClickListener(new View.OnClickListener() {
                        @Override public void onClick(View v) { pick(it, shown, fi); }
                    });
                    Radio rd = new Radio(act, ui.primary, ui.line2);
                    row.addView(rd, new LinearLayout.LayoutParams(ui.dp(22), ui.dp(22)));
                    LinearLayout tx = ui.vbox();
                    tx.addView(ui.tv(it.labels[i], 16, ui.text, Ui.W_MED));
                    String dt = it.details[i];
                    if (dt != null && !dt.isEmpty()) tx.addView(ui.tv(dt, 14, ui.sub, Ui.W_REG));
                    row.addView(tx, ui.lp(0, WRAP, 12, 0, 0, 0, 1f));
                    rows[i] = row;
                    radios[i] = rd;
                    card.addView(row, ui.lp(MATCH, WRAP, 0, i == 0 ? 10 : 6, 0, 0));
                }
            }
        }

        void show(int idx) {
            shown = idx;
            customRow.setVisibility(idx < 0 ? View.VISIBLE : View.GONE);
            badge.setVisibility(it.rec >= 0 && idx != it.rec ? View.VISIBLE : View.GONE);   // 自定义也算和推荐不同
            for (int i = 0; i < it.labels.length; i++) {
                boolean sel = i == idx;
                if (pills != null) {
                    pills[i].setBackground(sel ? ui.shape(ui.primary, 0, 0, 12) : ui.press(ui.surface, ui.surface2, ui.line2, 1, 12));
                    pills[i].setTextColor(sel ? ui.onPrimary : ui.text);
                } else {
                    rows[i].setBackground(sel ? ui.press(Ui.alpha(ui.primary, 0x22), Ui.alpha(ui.primary, 0x38), ui.primary, 2, 12)
                            : ui.press(ui.surface, ui.surface2, ui.line2, 1, 12));
                    radios[i].set(sel);
                }
            }
        }
    }

    /** 第 5 项：「把现在位置设为家」按钮（不是选项）。 */
    private final class HomeView {
        final LinearLayout card;
        final TextView btn, status;

        HomeView(boolean glass) {
            card = ui.card();
            card.addView(ui.tv("家的位置", 16, ui.text, Ui.W_BOLD));
            TextView d = ui.tv(glass ? "在家时眼镜不拍照、夜里在家时不录音。" : "夜里在家时不录音，要先在家里点一下下面的按钮把这里记成家。", 14, ui.sub, Ui.W_REG);
            d.setPadding(0, ui.dp(3), 0, 0);
            card.addView(d);
            btn = ui.button("把现在位置设为家", Ui.B_OUTLINE, new View.OnClickListener() {
                @Override public void onClick(View v) { onSetHome(); }
            });
            card.addView(btn, ui.lp(MATCH, ui.dp(48), 0, 10, 0, 0));
            status = ui.tv("", 13, ui.sub, Ui.W_REG);
            status.setPadding(ui.dp(2), ui.dp(6), 0, 0);
            card.addView(status);
        }

        void show(Spot s) {
            boolean ok = s != null;
            btn.setEnabled(ok);
            btn.setAlpha(ok ? 1f : 0.5f);
            status.setText(ok ? "最近一次定位：" + ago(s.time) : "还没有最近的位置，过几分钟再试");
        }
    }

    /** 全天录音选了「开」而麦克风权限还没给：弹系统框问一次（adb 授过就不弹）。给不给都不影响这次开关本身，没给的话自检会报红并给出 adb 命令。 */
    private void askMic() {
        try {
            if (act.checkSelfPermission(android.Manifest.permission.RECORD_AUDIO) != android.content.pm.PackageManager.PERMISSION_GRANTED)
                act.requestPermissions(new String[]{android.Manifest.permission.RECORD_AUDIO}, 2);
        } catch (Throwable ignored) { }
    }

    // ---------- 点选项 ----------

    private void pick(final Model.Item it, int shown, final int idx) {
        if (!active || idx == shown) return;   // 点已选中的：什么都不做
        if (it.id.equals("rec_on") && idx == 0) askMic();   // 主人明确选「开」的这一刻才要麦克风权限（首次打开 App 时不问）
        if (idx == it.confirmIdx) {
            new AlertDialog.Builder(act)
                    .setTitle(it.confirmTitle)
                    .setMessage(it.confirmMsg)
                    .setNegativeButton("取消", null)
                    .setPositiveButton(it.confirmYes, new DialogInterface.OnClickListener() {
                        @Override public void onClick(DialogInterface d, int w) { apply(it, idx); }
                    }).show();
            return;
        }
        apply(it, idx);
    }

    /** 后台写配置，成功后叫醒服务、Toast「已保存」并刷新。 */
    private void apply(final Model.Item it, final int idx) {
        final Context app = act.getApplicationContext();
        for (ItemView v : views) if (v.it == it) v.show(idx);   // 先让选中状态跟手；写失败会在 done() 里重新读盘纠正
        try {
            ex.execute(new Runnable() {
                @Override public void run() {
                    String err = null;
                    try {
                        JSONObject fresh = readFresh(app);
                        if (fresh == null) throw new IllegalStateException("设置文件读不了，没有改动");
                        Model.Patch p = new Model.Patch();
                        Model.assign(p, it, idx);
                        List<String> changed = new ArrayList<>();
                        ConfigWatch.patchConfig(app, p.build(fresh), "ui", changed);
                        Store.log(app, "设置页(简要)「" + it.title + "」选了「" + Model.fullLabel(it, idx) + "」，改了 " + changed);
                        if (!changed.isEmpty()) wake(app);
                    } catch (Throwable t) {
                        err = friendly(t);
                    }
                    done(err, "已保存");
                }
            });
        } catch (Throwable t) {
            toast("没保存成功：" + friendly(t), true);
        }
    }

    // ---------- 恢复推荐设置 ----------

    private void onReset() {
        if (!active) return;
        if (lastCfg == null) { toast("设置文件现在读不了，稍后再试", true); return; }
        List<Model.Item> list = Model.resetItems(lastCfg);
        if (list.isEmpty()) { toast("已经全是推荐设置了", false); return; }
        StringBuilder sb = new StringBuilder("下面 " + list.size() + " 项会改回推荐：\n");
        for (Model.Item it : list) sb.append("\n• ").append(it.title).append(" → ").append(Model.fullLabel(it, it.rec));
        sb.append("\n\n「家的位置」「微信消息记到哪一步」和「自动清理电脑已存好的内容」不会被改。");
        new AlertDialog.Builder(act)
                .setTitle("恢复推荐设置？")
                .setMessage(sb.toString())
                .setNegativeButton("取消", null)
                .setPositiveButton("确定恢复", new DialogInterface.OnClickListener() {
                    @Override public void onClick(DialogInterface d, int w) { doReset(); }
                }).show();
    }

    private void doReset() {
        final Context app = act.getApplicationContext();
        try {
            ex.execute(new Runnable() {
                @Override public void run() {
                    String err = null;
                    try {
                        JSONObject fresh = readFresh(app);
                        if (fresh == null) throw new IllegalStateException("设置文件读不了，没有改动");
                        List<Model.Item> list = Model.resetItems(fresh);   // 按磁盘上最新的配置重算，不用对话框里那份
                        if (!list.isEmpty()) {
                            List<String> changed = new ArrayList<>();
                            ConfigWatch.patchConfig(app, Model.resetPatch(list).build(fresh), "ui", changed);
                            Store.log(app, "设置页(简要)恢复推荐设置 " + list.size() + " 项，改了 " + changed);
                            if (!changed.isEmpty()) wake(app);
                        }
                    } catch (Throwable t) {
                        err = friendly(t);
                    }
                    done(err, "已恢复推荐设置");
                }
            });
        } catch (Throwable t) {
            toast("没保存成功：" + friendly(t), true);
        }
    }

    // ---------- 把现在位置设为家 ----------

    private void onSetHome() {
        if (!active) return;
        final Context app = act.getApplicationContext();
        try {
            ex.execute(new Runnable() {
                @Override public void run() {
                    Spot s = null;
                    JSONObject cfg = null;
                    try { s = bestSpot(app); } catch (Throwable ignored) { }
                    try { cfg = readFresh(app); } catch (Throwable ignored) { }
                    float dist = -1f;
                    if (s != null && cfg != null) {
                        double oLat = cfg.optDouble("home_lat", 0), oLon = cfg.optDouble("home_lon", 0);   // 缺省同 Cfg；0,0 = 还没设过家
                        if (!Double.isNaN(oLat) && !Double.isNaN(oLon) && (oLat != 0 || oLon != 0)) {
                            float[] r = new float[1];
                            Location.distanceBetween(oLat, oLon, s.lat, s.lon, r);
                            dist = r[0];
                        }
                    }
                    final Spot fs = s;
                    final boolean cfgOk = cfg != null;
                    final float fd = dist;
                    act.runOnUiThread(new Runnable() {
                        @Override public void run() {
                            if (dead() || !active) return;
                            if (!cfgOk) { toast("设置文件现在读不了，没有改动", true); return; }
                            if (fs == null) {
                                toast("还没有最近的位置，过几分钟再试", true);
                                load(null);
                                return;
                            }
                            confirmHome(fs, fd);
                        }
                    });
                }
            });
        } catch (Throwable t) {
            toast("没保存成功：" + friendly(t), true);
        }
    }

    private void confirmHome(final Spot s, float dist) {
        StringBuilder sb = new StringBuilder("把现在这里设为家？");
        if (dist >= 0) sb.append("（离原来的家 ").append(dist < 1000 ? Math.round(dist) + " 米" : String.format(java.util.Locale.US, "%.1f 公里", dist / 1000f)).append("）");
        if (s.acc > 150) sb.append("\n\n注意：这次定位只准到约 ").append(Math.round(s.acc)).append(" 米，设出来的家可能不准。");
        new AlertDialog.Builder(act)
                .setTitle("设为家")
                .setMessage(sb.toString())
                .setNegativeButton("取消", null)
                .setPositiveButton("设为家", new DialogInterface.OnClickListener() {
                    @Override public void onClick(DialogInterface d, int w) { saveHome(s); }
                }).show();
    }

    private void saveHome(final Spot s) {
        final Context app = act.getApplicationContext();
        try {
            ex.execute(new Runnable() {
                @Override public void run() {
                    String err = null;
                    try {
                        JSONObject patch = new JSONObject().put("home_lat", round6(s.lat)).put("home_lon", round6(s.lon));
                        List<String> changed = new ArrayList<>();
                        ConfigWatch.patchConfig(app, patch, "ui", changed);
                        Store.log(app, "设置页(简要)把现在位置设为家 " + changed);
                        if (!changed.isEmpty()) wake(app);
                    } catch (Throwable t) {
                        err = friendly(t);
                    }
                    done(err, "已保存，现在这里就是家");
                }
            });
        } catch (Throwable t) {
            toast("没保存成功：" + friendly(t), true);
        }
    }

    // ---------- 小工具 ----------

    /** 写完回主线程：失败提示原因并刷新，成功提示 okMsg 并刷新。 */
    private void done(final String err, final String okMsg) {
        act.runOnUiThread(new Runnable() {
            @Override public void run() {
                if (dead() || !active) return;
                if (err != null) {
                    toast("没保存成功：" + err, true);
                    load(null);
                } else {
                    load(okMsg);
                }
            }
        });
    }

    /** 叫醒服务做一轮（和首页的暂停按钮、Ctl 一样发 Tick 广播），让开关马上生效。不碰 ModHost.restartAll（会打断录音）。 */
    private static void wake(Context app) {
        try { app.sendBroadcast(new Intent(app, Tick.class)); }
        catch (Throwable t) { Store.log(app, "简要设置叫醒服务失败 " + t); }
    }

    /** 最近的定位点（取系统缓存里最新的一个，和 CamService.bestLoc 同一套）；没有或超过 20 分钟返回 null。 */
    private static Spot bestSpot(Context c) {
        Location best = null;
        try {
            LocationManager lm = (LocationManager) c.getSystemService(Context.LOCATION_SERVICE);
            if (lm != null) {
                for (String p : new String[]{LocationManager.PASSIVE_PROVIDER, LocationManager.GPS_PROVIDER, LocationManager.NETWORK_PROVIDER, LocationManager.FUSED_PROVIDER}) {
                    try {
                        Location l = lm.getLastKnownLocation(p);
                        if (l != null && (best == null || l.getTime() > best.getTime())) best = l;
                    } catch (Throwable ignored) { }
                }
            }
        } catch (Throwable ignored) { }
        if (best == null || System.currentTimeMillis() - best.getTime() > FIX_FRESH_MS) return null;
        return new Spot(best.getLatitude(), best.getLongitude(), best.getTime(), best.hasAccuracy() ? best.getAccuracy() : -1f);
    }

    /** 读配置（后台线程用）：别处正在原地改写文件时可能读到半截，等一下再读，最多三次；还不行返回 null。 */
    private static JSONObject readFresh(Context app) {
        JSONObject c = ConfigWatch.readConfig(app);
        for (int i = 0; c == null && i < 2; i++) {
            try { Thread.sleep(150); } catch (InterruptedException ignored) { }
            c = ConfigWatch.readConfig(app);
        }
        return c;
    }

    private static double round6(double v) { return Math.round(v * 1e6) / 1e6; }

    private static String ago(long t) {
        long m = Math.max(0, System.currentTimeMillis() - t) / 60_000L;
        return m < 1 ? "刚刚" : m + " 分钟前";
    }

    private void toast(String s, boolean lng) { Toast.makeText(act, s, lng ? Toast.LENGTH_LONG : Toast.LENGTH_SHORT).show(); }

    /** 错误原因给普通人看：不出现文件名。 */
    private static String friendly(Throwable t) {
        String m = t.getMessage() != null ? t.getMessage() : t.toString();
        return m.replace("config.json", "设置文件");
    }
}
