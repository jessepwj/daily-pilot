package app.dailypilot.companion;

import android.app.Activity;
import android.graphics.Typeface;
import android.graphics.drawable.ColorDrawable;
import android.os.Bundle;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.BaseAdapter;
import android.widget.HorizontalScrollView;
import android.widget.LinearLayout;
import android.widget.ListView;
import android.widget.TextView;
import android.widget.Toast;

import app.dailypilot.companion.MainActivity.Ui;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.File;
import java.io.FileOutputStream;
import java.io.RandomAccessFile;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Calendar;
import java.util.Collections;
import java.util.Comparator;
import java.util.Date;
import java.util.Iterator;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicBoolean;

/**
 * 日志页：合并今天（今天少于 300 条时加上昨天）的 timeline jsonl 尾部，和 glasscam.log 里含「异常/失败/超时/错误/被拒/没扫到」的行，
 * 按时间倒序，一行一条：时间（等宽灰）｜来源色块｜摘要。顶部横向筛选胶囊；右上角「刷新」「导出」，
 * 导出把当前筛选结果写到 files/export/log-日期-时分.txt。出错的行整行淡红底。最多显示 400 行。读文件都在后台线程。
 * 隐私：不展示标题、正文、号码这类字段；通知只显示应用名和条数。跟随系统深浅色（用 MainActivity.Ui）。
 */
public class LogActivity extends Activity {
    private static final int MAX_SHOW = 400;
    private static final int MAX_KEEP = 4000;
    private static final String[] CATS = {"全部", "眼镜", "通知", "通话", "定位", "屏幕与应用", "看护", "清理", "配置", "出错"};
    private static final String[] ERR_WORDS = {"异常", "失败", "超时", "错误", "被拒", "没扫到", "exception", "fail", "error"};

    private static final class Entry {
        long ts;
        String label, cat, text;
        boolean err;
    }

    private static final class Holder {
        TextView time, day, tag, text;
    }

    private final List<Entry> all = new ArrayList<>();      // 只在主线程读写
    private final List<Entry> shown = new ArrayList<>();
    private final List<TextView> chips = new ArrayList<>();
    private final AtomicBoolean loading = new AtomicBoolean(false);
    private String filter = CATS[0];
    private Ui ui;
    private ExecutorService ex;
    private TextView info;
    private ListView list;
    private BaseAdapter adapter;
    private boolean loaded;

    @Override protected void onCreate(Bundle b) {
        setTheme(Ui.isDark(this) ? android.R.style.Theme_DeviceDefault_NoActionBar : android.R.style.Theme_DeviceDefault_Light_NoActionBar);
        super.onCreate(b);
        ui = new Ui(this);
        orientationGuard = OrientationGuard.attach(this);
        ex = Executors.newSingleThreadExecutor();

        LinearLayout root = ui.vbox();
        root.setBackgroundColor(ui.bg);

        // 顶栏：返回 + 标题 + 刷新 + 导出
        LinearLayout head = ui.hbox();
        head.setGravity(Gravity.CENTER_VERTICAL);
        head.setPadding(ui.dp(4), ui.dp(6), ui.dp(4), ui.dp(2));
        head.addView(ui.backButton(new View.OnClickListener() {
            @Override public void onClick(View v) { finish(); }
        }));
        TextView title = ui.tv("日志", 24, ui.text, Ui.W_BOLD);
        title.setPadding(ui.dp(4), 0, 0, 0);
        head.addView(title, ui.lpw(1f));
        head.addView(ui.textButton("刷新", ui.accent, new View.OnClickListener() {
            @Override public void onClick(View v) { reload(); }
        }));
        head.addView(ui.textButton("导出", ui.accent, new View.OnClickListener() {
            @Override public void onClick(View v) { export(); }
        }));
        root.addView(head, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        // 筛选胶囊（可横向滑动）：外层 52dp 高（点击区），里面的胶囊 36dp 高，上下各留 8dp；左右内边距 14dp，间距 8dp，最右边留 16dp 空白
        HorizontalScrollView hs = new HorizontalScrollView(this);
        hs.setHorizontalScrollBarEnabled(false);
        LinearLayout chipRow = ui.hbox();
        chipRow.setPadding(ui.dp(16), 0, ui.dp(16), 0);
        for (final String c : CATS) {
            LinearLayout cell = ui.hbox();
            cell.setGravity(Gravity.CENTER_VERTICAL);
            cell.setClickable(true);
            cell.setOnClickListener(new View.OnClickListener() {
                @Override public void onClick(View v) { setFilter(c); }
            });
            TextView t = ui.tv(c, 15, ui.text, Ui.W_MED);
            t.setGravity(Gravity.CENTER);
            t.setSingleLine(true);
            cell.addView(t, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ui.dp(36)));
            boolean last = c.equals(CATS[CATS.length - 1]);
            chipRow.addView(cell, ui.lp(ViewGroup.LayoutParams.WRAP_CONTENT, ui.dp(52), 0, 0, last ? 0 : 8, 0));
            chips.add(t);
        }
        hs.addView(chipRow);
        root.addView(hs, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        info = ui.tv("读取中…", 13, ui.sub, Ui.W_REG);
        info.setPadding(ui.dp(16), ui.dp(6), ui.dp(16), ui.dp(10));
        root.addView(info, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        root.addView(ui.hline());

        list = new ListView(this);
        list.setBackgroundColor(ui.surface);
        list.setDivider(new ColorDrawable(ui.divider));
        list.setDividerHeight(1);
        list.setCacheColorHint(0);
        list.setVerticalScrollBarEnabled(false);
        adapter = new BaseAdapter() {
            @Override public int getCount() { return shown.size(); }
            @Override public Object getItem(int i) { return shown.get(i); }
            @Override public long getItemId(int i) { return i; }
            @Override public boolean isEnabled(int i) { return false; }
            @Override public View getView(int i, View cv, ViewGroup parent) {
                Holder hd;
                if (cv == null) {
                    cv = newRow();
                    hd = (Holder) cv.getTag();
                } else {
                    hd = (Holder) cv.getTag();
                }
                bindRow(cv, hd, shown.get(i));
                return cv;
            }
        };
        list.setAdapter(adapter);
        root.addView(list, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));
        setContentView(root);
        ui.bars(ui.bg, ui.surface);
        paintChips();
    }

    private OrientationGuard orientationGuard;

    @Override protected void onResume() {
        super.onResume();
        if (orientationGuard != null) orientationGuard.onResume();
        reload();
    }

    @Override protected void onDestroy() {
        super.onDestroy();
        if (orientationGuard != null) { orientationGuard.detach(); orientationGuard = null; }
        if (ex != null) ex.shutdown();
    }

    // ---------- 筛选与显示 ----------

    private void setFilter(String f) {
        filter = f;
        paintChips();
        applyFilter();
    }

    /** 选中：主色整块圆角填充；没选中：浅底加细边（白底上也看得见）。内边距在背景之后设，免得被背景冲掉。 */
    private void paintChips() {
        for (int i = 0; i < chips.size(); i++) {
            TextView t = chips.get(i);
            boolean sel = CATS[i].equals(filter);
            boolean errChip = CATS[i].equals("出错");
            t.setBackground(sel ? ui.shape(ui.primary, 0, 0, 100) : ui.shape(ui.dark ? ui.surface2 : ui.surface, ui.line, 1, 100));
            t.setTextColor(sel ? ui.onPrimary : errChip ? ui.bad : ui.text);
            t.setPadding(ui.dp(14), 0, ui.dp(14), 0);
        }
    }

    private boolean match(Entry e) {
        if (filter.equals("全部")) return true;
        if (filter.equals("出错")) return e.err;
        return filter.equals(e.cat);
    }

    private List<Entry> filtered() {
        List<Entry> r = new ArrayList<>();
        for (Entry e : all) if (match(e)) r.add(e);
        return r;
    }

    private void applyFilter() {
        List<Entry> f = filtered();
        shown.clear();
        for (int i = 0; i < f.size() && i < MAX_SHOW; i++) shown.add(f.get(i));
        adapter.notifyDataSetChanged();
        list.setSelection(0);
        if (!loaded) info.setText("读取中…");
        else if (f.isEmpty()) info.setText("没有符合的记录");
        else info.setText("共 " + f.size() + " 条" + (f.size() > MAX_SHOW ? "，显示最近 " + MAX_SHOW + " 条" : ""));
    }

    /** 一行：时间（等宽灰）｜来源色块｜摘要。 */
    private View newRow() {
        LinearLayout row = ui.hbox();
        row.setPadding(ui.dp(16), ui.dp(11), ui.dp(16), ui.dp(11));
        Holder hd = new Holder();
        LinearLayout tc = ui.vbox();
        hd.time = ui.tv("", 12, ui.sub, Ui.W_REG);
        hd.time.setTypeface(Typeface.MONOSPACE);
        hd.time.setSingleLine(true);
        hd.day = ui.tv("", 11, ui.sub, Ui.W_REG);
        hd.day.setTypeface(Typeface.MONOSPACE);
        hd.day.setSingleLine(true);
        tc.addView(hd.time);
        tc.addView(hd.day);
        row.addView(tc, new LinearLayout.LayoutParams(ui.dp(60), ViewGroup.LayoutParams.WRAP_CONTENT));
        hd.tag = ui.tv("", 12, ui.text, Ui.W_MED);
        hd.tag.setGravity(Gravity.CENTER);
        hd.tag.setMinWidth(ui.dp(40));
        hd.tag.setSingleLine(true);
        hd.tag.setPadding(ui.dp(6), ui.dp(2), ui.dp(6), ui.dp(2));
        row.addView(hd.tag, ui.lp(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT, 4, 1, 10, 0));
        hd.text = ui.tv("", 15, ui.text, Ui.W_REG);
        hd.text.setLineSpacing(0, 1.15f);
        row.addView(hd.text, ui.lpw(1f));
        row.setTag(hd);
        return row;
    }

    private void bindRow(View row, Holder hd, Entry e) {
        row.setBackgroundColor(e.err ? ui.badSoft : 0);
        hd.time.setText(new SimpleDateFormat("HH:mm:ss", Locale.US).format(new Date(e.ts)));
        if (isToday(e.ts)) {
            hd.day.setVisibility(View.GONE);
        } else {
            hd.day.setText(new SimpleDateFormat("MM-dd", Locale.US).format(new Date(e.ts)));
            hd.day.setVisibility(View.VISIBLE);
        }
        int[] tc = tagColors(e.cat);
        hd.tag.setText(e.label);
        hd.tag.setTextColor(tc[0]);
        hd.tag.setBackground(ui.shape(tc[1], 0, 0, 6));
        hd.text.setText(e.text);
        hd.text.setTextColor(e.err ? ui.bad : ui.text);
    }

    private static boolean isToday(long ts) {
        Calendar a = Calendar.getInstance(), b = Calendar.getInstance();
        b.setTimeInMillis(ts);
        return a.get(Calendar.YEAR) == b.get(Calendar.YEAR) && a.get(Calendar.DAY_OF_YEAR) == b.get(Calendar.DAY_OF_YEAR);
    }

    /** 来源色块的 {文字色, 底色}，按类着色，深浅色各一套。 */
    private int[] tagColors(String cat) {
        boolean d = ui.dark;
        switch (cat) {
            case "眼镜": return d ? new int[]{0xFF7CCBD6, 0xFF1C3A41} : new int[]{0xFF0F6070, 0xFFDDEEF1};
            case "通知": return d ? new int[]{0xFF8DB8F0, 0xFF1D2D44} : new int[]{0xFF1A5FB4, 0xFFE1ECFA};
            case "通话": return d ? new int[]{0xFF6BD393, 0xFF1B3426} : new int[]{0xFF1E7A45, 0xFFE1F3E8};
            case "定位": return d ? new int[]{0xFFC9A0E6, 0xFF35254A} : new int[]{0xFF7B3FA0, 0xFFEFE4F6};
            case "屏幕与应用": return d ? new int[]{0xFFAEBDC8, 0xFF2A343B} : new int[]{0xFF4A5A66, 0xFFE8EDF1};
            case "看护": return d ? new int[]{0xFFF2B93B, 0xFF3F3217} : new int[]{0xFF9A5B00, 0xFFFBEBD0};
            case "清理": return d ? new int[]{0xFFE8A57F, 0xFF3C2A20} : new int[]{0xFF8A4B2A, 0xFFF5E6DC};
            case "配置": return d ? new int[]{0xFFA3AEF0, 0xFF272C50} : new int[]{0xFF3F4FA8, 0xFFE4E7F7};
            default: return d ? new int[]{0xFFA7B6BB, 0xFF263238} : new int[]{0xFF5A666B, 0xFFECEFF1};
        }
    }

    // ---------- 读取 ----------

    private void reload() {
        if (!loading.compareAndSet(false, true)) return;
        if (!loaded) info.setText("读取中…");
        try {
            ex.execute(new Runnable() {
                @Override public void run() {
                    List<Entry> r = null;
                    try { r = loadAll(); } catch (Throwable t) { Store.log(LogActivity.this, "日志页读取失败 " + t); }
                    final List<Entry> fr = r;
                    runOnUiThread(new Runnable() {
                        @Override public void run() {
                            loading.set(false);
                            if (isFinishing() || isDestroyed()) return;
                            if (fr == null) { info.setText("读取失败"); return; }
                            all.clear();
                            all.addAll(fr);
                            loaded = true;
                            applyFilter();
                        }
                    });
                }
            });
        } catch (Throwable t) {
            loading.set(false);
        }
    }

    private List<Entry> loadAll() {
        List<Entry> out = new ArrayList<>();
        File root = Store.root(this);
        File tl = new File(root, "timeline");
        long now = System.currentTimeMillis();
        Calendar cal = Calendar.getInstance();
        cal.setTimeInMillis(now);
        int todayN = readTimeline(new File(tl, Store.day(now) + ".jsonl"), out);
        cal.set(Calendar.HOUR_OF_DAY, 0);
        cal.set(Calendar.MINUTE, 0);
        cal.set(Calendar.SECOND, 0);
        cal.set(Calendar.MILLISECOND, 0);
        long since = cal.getTimeInMillis();   // 今天 0 点
        if (todayN < 300) {
            cal.add(Calendar.DAY_OF_YEAR, -1);
            since = cal.getTimeInMillis();
            readTimeline(new File(tl, Store.day(cal.getTimeInMillis()) + ".jsonl"), out);
        }
        readLog(new File(root, "glasscam.log"), since, now, out);
        Collections.sort(out, new Comparator<Entry>() {
            @Override public int compare(Entry a, Entry b) { return a.ts == b.ts ? 0 : (a.ts > b.ts ? -1 : 1); }
        });
        if (out.size() > MAX_KEEP) return new ArrayList<>(out.subList(0, MAX_KEEP));
        return out;
    }

    /** 读文件尾部的行（超过 maxBytes 只读最后这一段，丢掉开头被截断的半行）。 */
    private static List<String> tailLines(File f, long maxBytes, int maxLines) {
        List<String> lines = new ArrayList<>();
        if (!f.exists()) return lines;
        try (RandomAccessFile raf = new RandomAccessFile(f, "r")) {
            long len = raf.length();
            long start = Math.max(0, len - maxBytes);
            raf.seek(start);
            byte[] b = new byte[(int) (len - start)];
            raf.readFully(b);
            String s = new String(b, "UTF-8");
            int from = 0;
            if (start > 0) {
                int nl = s.indexOf('\n');
                from = nl < 0 ? s.length() : nl + 1;
            }
            int n = s.length();
            while (from < n) {
                int nl = s.indexOf('\n', from);
                if (nl < 0) nl = n;
                if (nl > from) lines.add(s.substring(from, nl));
                from = nl + 1;
            }
        } catch (Throwable ignored) { }
        if (lines.size() > maxLines) return new ArrayList<>(lines.subList(lines.size() - maxLines, lines.size()));
        return lines;
    }

    /** 返回读到的有效行数（用来判断今天是不是太少）。 */
    private int readTimeline(File f, List<Entry> out) {
        int n = 0;
        for (String line : tailLines(f, 3_000_000L, 8000)) {
            try {
                JSONObject o = new JSONObject(line);
                long ts = o.optLong("ts", 0);
                if (ts <= 0) continue;
                JSONObject d = o.optJSONObject("data");
                out.add(makeEntry(ts, o.optString("source", ""), o.optString("kind", ""), d == null ? new JSONObject() : d));
                n++;
            } catch (Throwable ignored) { }
        }
        return n;
    }

    private void readLog(File f, long since, long now, List<Entry> out) {
        int year = Calendar.getInstance().get(Calendar.YEAR);
        for (String line : tailLines(f, 2_000_000L, 20000)) {
            if (line.length() < 19) continue;
            if (line.indexOf(" <- ") >= 0 || line.indexOf(" -> ") >= 0) continue;   // 蓝牙收发十六进制噪声
            String low = line.toLowerCase(Locale.US);
            boolean hit = false;
            for (String w : ERR_WORDS) if (low.contains(w)) { hit = true; break; }
            if (!hit) continue;
            try {
                // 格式 "MM-dd HH:mm:ss.SSS 消息"，没有年份
                Date d = new SimpleDateFormat("yyyy MM-dd HH:mm:ss.SSS", Locale.US).parse(year + " " + line.substring(0, 18));
                long ts = d == null ? 0 : d.getTime();
                if (ts > now + 86_400_000L) {
                    Date d2 = new SimpleDateFormat("yyyy MM-dd HH:mm:ss.SSS", Locale.US).parse((year - 1) + " " + line.substring(0, 18));
                    ts = d2 == null ? 0 : d2.getTime();
                }
                if (ts < since || ts <= 0) continue;
                Entry e = new Entry();
                e.ts = ts;
                e.label = "日志";
                e.cat = "其他";
                e.err = true;
                e.text = clip(line.substring(18).trim(), 200);
                out.add(e);
            } catch (Throwable ignored) { }
        }
    }

    // ---------- 把一条时间轴记录变成一行 ----------

    private static Entry makeEntry(long ts, String source, String kind, JSONObject d) {
        Entry e = new Entry();
        e.ts = ts;
        String label, cat;
        switch (source) {
            case "glasses": label = "眼镜"; cat = "眼镜"; break;
            case "transfer": label = "传输"; cat = "眼镜"; break;
            case "notif": label = "通知"; cat = "通知"; break;
            case "call": label = "通话"; cat = "通话"; break;
            case "loc": label = "定位"; cat = "定位"; break;
            case "screen": label = "屏幕"; cat = "屏幕与应用"; break;
            case "steps": label = "步数"; cat = "屏幕与应用"; break;
            case "device": label = "设备"; cat = "屏幕与应用"; break;
            case "events": label = "记录"; cat = "屏幕与应用"; break;
            case "app":
                if (kind.equals("fg") || kind.equals("bg")) { label = "应用"; cat = "屏幕与应用"; }
                else { label = "本应用"; cat = "看护"; }
                break;
            case "care": label = "看护"; cat = "看护"; break;
            case "alerts": label = "提醒"; cat = "看护"; break;
            case "cleanup": label = "清理"; cat = "清理"; break;
            case "power": label = "耗电"; cat = "其他"; break;
            case "config": label = "配置"; cat = "配置"; break;
            default: label = source.isEmpty() ? "?" : source; cat = "其他"; break;
        }
        e.label = label;
        e.cat = cat;
        e.err = isErr(source, kind, d);
        String k = kindText(source, kind);
        String body = brief(source, kind, d);
        e.text = body.isEmpty() ? k : (k.isEmpty() ? body : k + "  " + body);
        return e;
    }

    private static boolean isErr(String source, String kind, JSONObject d) {
        String k = kind.toLowerCase(Locale.US);
        if (k.contains("fail") || (k.contains("miss") && !k.equals("phone_missed")) || k.contains("error") || k.contains("denied") || k.equals("cmd_bad")
                || k.equals("late") || k.contains("crash") || k.contains("exception") || k.contains("timeout")
                || k.equals("need_ui_restart") || k.equals("tailscale_reconnect") || k.equals("gps_restart") || k.equals("job_kick") || k.equals("gap")) return true;
        if (d != null) {
            if (!d.optBoolean("ok", true)) return true;
            if (source.equals("glasses") && kind.equals("shot") && !d.optBoolean("ack", true)) return true;   // 拍照没成功
            String er = d.optString("err", "");
            if (!er.isEmpty() && !er.equals("null")) return true;
            if (source.equals("care") && kind.equals("app_state") && "掉了".equals(d.optString("to"))) return true;
        }
        return false;
    }

    private static String kindText(String source, String kind) {
        switch (source) {
            case "glasses":
                switch (kind) {
                    case "shot": return "拍照";
                    case "connect": return "连接眼镜";
                    case "late": return "闹钟迟到";
                    case "sync_time": return "校时";
                    case "cmd_fail": return "指令失败";
                    case "cmd_denied": return "指令被拒";
                    case "cmd_bad": return "指令无效";
                    case "transfer": return "传输照片";
                    case "state": return "状态变化";
                    case "connect_fail": return "连接失败";
                    case "rec_end": return "录制结束";
                    case "video_start": return "开始录像";
                    case "video_stop": return "停止录像";
                    case "audio_start": return "开始录音";
                    case "audio_stop": return "停止录音";
                    default: return kind;
                }
            case "screen":
                switch (kind) {
                    case "on": return "亮屏";
                    case "off": return "黑屏";
                    case "unlock": return "解锁";
                    case "state": return "屏幕状态";
                    default: return kind;
                }
            case "app":
                switch (kind) {
                    case "fg": return "切到前台";
                    case "bg": return "退到后台";
                    case "fix": return "自动修复";
                    case "remind": return "发出提醒";
                    case "selftest": return "自检";
                    default: return kind;
                }
            case "call":
                switch (kind) {
                    case "phone": return "电话状态";
                    case "phone_call": return "电话通话";
                    case "phone_missed": return "未接来电";
                    case "audio_mode": return "音频模式";
                    case "voip_call": return "网络通话";
                    default: return kind;
                }
            case "loc":
                switch (kind) {
                    case "fix": return "定位点";
                    case "miss": return "取点失败";
                    case "passive": return "被动点";
                    default: return kind;
                }
            case "care":
                switch (kind) {
                    case "tailscale_up": return "Tailscale 恢复";
                    case "tailscale_reconnect": return "Tailscale 重连";
                    case "app_state": return "应用状态";
                    case "gps_restart": return "拉起 GPSLogger";
                    case "need_ui_restart": return "需电脑拉起";
                    case "job_kick": return "兜底任务叫醒";
                    case "fgs_start": return "前台服务启动";
                    case "fgs_stop": return "前台服务停止";
                    default: return kind;
                }
            case "cleanup":
                switch (kind) {
                    case "remind": return "清理提醒";
                    case "would_delete": return "将删除（试运行）";
                    case "deleted": return "已删除";
                    default: return kind;
                }
            case "config": return kind.equals("change") ? "配置改动" : kind;
            case "device": return kind.equals("startup") ? "开机" : kind.equals("shutdown") ? "关机" : kind;
            case "steps": return kind.equals("segment") ? "步数" : kind;
            case "events": return kind.equals("gap") ? "记录断档" : kind;
            case "notif":
                switch (kind) {
                    case "post": return "新通知";
                    case "remove": return "通知移除";
                    case "listener": return "通知监听";
                    default: return kind;
                }
            default: return kind;
        }
    }

    private static boolean hidden(String key) {
        switch (key) {
            case "title": case "text": case "big": case "sub": case "body": case "content": case "number": case "phone":
            case "contact": case "st": case "reply": case "key": case "tag": case "req_ms": case "ack_ms": case "t": case "iso":
                return true;
            default: return false;
        }
    }

    /** data 精简成一行。隐私字段不展示；通知只显示应用名和条数。 */
    private static String brief(String source, String kind, JSONObject d) {
        if (d == null) return "";
        StringBuilder sb = new StringBuilder();
        switch (source) {
            case "glasses":
                switch (kind) {
                    case "shot": {
                        if (d.has("battery") && d.optInt("battery", -1) >= 0) sb.append("眼镜电量 ").append(d.optInt("battery")).append("%");
                        sb.append(sb.length() > 0 ? "，" : "").append(d.optBoolean("moving", false) ? "走动中" : "静止");
                        if (d.optBoolean("forced", false)) sb.append("，手动触发");
                        if (!d.optBoolean("ack", true)) sb.append("，没拍成");
                        String skip = d.optString("skip", "");
                        if (!skip.isEmpty()) sb.append("（").append(skip.equals("glasses_low") ? "眼镜电量低" : skip.equals("glasses_busy") ? "眼镜忙" : skip).append("）");
                        return sb.toString();
                    }
                    case "transfer": {
                        sb.append(d.optBoolean("ok", false) ? "成功" : "失败");
                        sb.append("，").append(d.optInt("files")).append(" 张");
                        long by = d.optLong("bytes", 0);
                        if (by > 0) sb.append("，").append(String.format(Locale.US, "%.1f MB", by / 1048576.0));
                        long ms = d.optLong("ms", 0);
                        if (ms > 0) sb.append("，用时 ").append(ms / 1000).append(" 秒");
                        String er = d.optString("err", "");
                        if (!er.isEmpty() && !er.equals("null")) sb.append("，").append(er);
                        return clip(sb.toString(), 160);
                    }
                    case "state":
                        return clip(d.optString("reason", ""), 160);
                    case "late":
                        return "晚了 " + d.optInt("late_s") + " 秒";
                    case "connect": case "connect_fail":
                        return "用时 " + String.format(Locale.US, "%.1f", d.optLong("ms") / 1000.0) + " 秒";
                    default: break;
                }
                break;
            case "notif":
                if (kind.equals("listener")) {
                    String st = d.optString("state", "");
                    sb.append(st.equals("connected") ? "已连接" : st.equals("disconnected") ? "已断开" : st);
                    if (d.has("active")) sb.append("，当前 ").append(d.optInt("active")).append(" 条");
                } else {
                    String app = d.optString("app", "");
                    if (app.isEmpty()) app = d.optString("pkg", "?");
                    sb.append(app);
                    if (d.optBoolean("ongoing", false)) sb.append("（常驻）");
                    if (d.has("count")) sb.append("，共 ").append(d.optInt("count")).append(" 条");
                    String rn = d.optString("reason_name", "");
                    if (kind.equals("remove") && !rn.isEmpty()) sb.append("，").append(rn);
                }
                return clip(sb.toString(), 160);
            case "app":
                if (kind.equals("fg") || kind.equals("bg")) {
                    String app = d.optString("app", "");
                    return app.isEmpty() ? d.optString("pkg", "") : app;
                }
                if (kind.equals("remind")) return clip(d.optString("title", "") + "：" + d.optString("text", ""), 160);
                break;
            case "config":
                if (kind.equals("change")) {
                    return clip(d.optString("key", "?") + "：" + shortVal(d.opt("old")) + " → " + shortVal(d.opt("new")) + "（" + d.optString("who", "?") + "）", 160);
                }
                break;
            case "steps":
                if (kind.equals("segment")) return d.optLong("steps") + " 步";
                break;
            case "screen":
                if (d.length() == 0) return "";
                break;
            default: break;
        }
        boolean first = true;
        for (Iterator<String> it = d.keys(); it.hasNext(); ) {
            String k = it.next();
            if (hidden(k)) continue;
            Object v = d.opt(k);
            if (v == null || v == JSONObject.NULL) continue;
            if (!first) sb.append("  ");
            first = false;
            sb.append(k).append('=').append(valText(source, k, v));
            if (sb.length() > 160) break;
        }
        return clip(sb.toString(), 160);
    }

    private static String valText(String source, String k, Object v) {
        if (v instanceof Number && (k.endsWith("_ts") || k.equals("since")) && ((Number) v).longValue() > 1_000_000_000_000L) {
            return new SimpleDateFormat("HH:mm:ss", Locale.US).format(new Date(((Number) v).longValue()));
        }
        if (v instanceof Number && !(v instanceof Integer) && !(v instanceof Long)) {
            double dv = ((Number) v).doubleValue();
            if ((k.equals("lat") || k.equals("lon")) && source.equals("loc")) return String.format(Locale.US, "%.4f", dv);   // 定位只留到约 10 米
            if (dv == Math.rint(dv) && Math.abs(dv) < 1e15) return String.valueOf((long) dv);
            return String.format(Locale.US, "%.2f", dv);
        }
        if (v instanceof JSONArray || v instanceof JSONObject) return clip(v.toString(), 40);
        return clip(String.valueOf(v), 40);
    }

    private static String shortVal(Object v) {
        if (v == null || v == JSONObject.NULL) return "无";
        return clip(String.valueOf(v), 40);
    }

    private static String clip(String s, int n) {
        if (s == null) return "";
        s = s.replace('\n', ' ').replace('\r', ' ');
        return s.length() > n ? s.substring(0, n) + "…" : s;
    }

    // ---------- 导出 ----------

    private void export() {
        if (!loaded) { toast("还在读取，稍等"); return; }
        final List<Entry> f = filtered();
        final String flt = filter;
        if (f.isEmpty()) { toast("当前筛选没有记录可导出"); return; }
        try {
            ex.execute(new Runnable() {
                @Override public void run() {
                    String path = null, err = null;
                    try {
                        File dir = Store.dir(LogActivity.this, "export");
                        File out = new File(dir, "log-" + new SimpleDateFormat("yyyyMMdd-HHmm", Locale.US).format(new Date()) + ".txt");
                        SimpleDateFormat sf = new SimpleDateFormat("MM-dd HH:mm:ss", Locale.US);
                        StringBuilder sb = new StringBuilder();
                        sb.append("# Daily Pilot日志导出  筛选：").append(flt).append("  共 ").append(f.size()).append(" 条  导出于 ")
                                .append(new SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.US).format(new Date())).append('\n');
                        for (Entry e : f) {
                            sb.append(sf.format(new Date(e.ts))).append("  [").append(e.label).append(']').append(e.err ? "[出错]" : "").append("  ").append(e.text).append('\n');
                        }
                        try (FileOutputStream w = new FileOutputStream(out)) { w.write(sb.toString().getBytes("UTF-8")); }
                        path = out.getAbsolutePath();
                    } catch (Throwable t) {
                        err = t.getMessage() != null ? t.getMessage() : t.toString();
                    }
                    final String fp = path, fe = err;
                    runOnUiThread(new Runnable() {
                        @Override public void run() {
                            if (isFinishing() || isDestroyed()) return;
                            toast(fe != null ? "导出失败：" + fe : "已导出 " + f.size() + " 条：\n" + fp + "\n电脑上 adb pull 这个文件");
                        }
                    });
                }
            });
        } catch (Throwable t) {
            toast("导出失败：" + t);
        }
    }

    // ---------- 小工具 ----------

    private void toast(String s) { Toast.makeText(this, s, Toast.LENGTH_LONG).show(); }
}
