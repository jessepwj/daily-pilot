package app.dailypilot.companion;

import android.content.Context;
import android.os.Process;
import android.os.SystemClock;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.File;
import java.io.FileOutputStream;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.Iterator;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * 提醒（mod_alerts，默认开）：只提醒「要本人处理」的事，走 Notifs.remind（渠道 glasscam_remind，配了静默时段才不发），通知 id 20–39。
 * 电量提醒（CamService）和电脑积压提醒（Cleanup）不在这里。
 *
 * 每 check_every_min（≥10）分钟才真检查一次：读 Report.build（只读小文件和系统状态，不联网、不开线程、不持锁），判断五类：
 *   20 glasses  拍照时段内眼镜没连上超过 disconnect_min 分钟（没开机、离得远、被 DZZ 占着都算）
 *   21 disk     手机剩余空间低于 min_free_gb
 *   22 crash    某模块 1 小时内出错次数 ≥ crash_per_hour
 *   23 red      自检里的红色问题持续 red_min 分钟以上（权限被收、被移出「无限制」、闹钟链断等；眼镜没连上/空间/Tailscale/积压各有自己的类，不重复）
 *   24 vpn      Tailscale 掉线超过 vpn_down_min 分钟
 * 每类 repeat_hours 小时内只发一次（状态存 files/alerts_state.json，重启不重复）；静默时段没发出去就不记「已发」，早上再发。
 * 参数 mod_alerts_cfg：{"disconnect_min":30,"min_free_gb":20,"crash_per_hour":3,"red_min":30,"vpn_down_min":30,"repeat_hours":6,"check_every_min":10}
 */
final class Alerts implements Mod {
    static final int ID_GLASSES = 20, ID_DISK = 21, ID_CRASH = 22, ID_RED = 23, ID_VPN = 24;
    private static final long MIN = 60_000L;

    /** 测试接缝：非 null 时用它代替真的发通知（返回是否发出）。正式运行里一直是 null。 */
    interface Sink { boolean send(int id, String title, String text); }
    static volatile Sink testSink;

    private Context app;
    private volatile boolean started;
    private long lastCheck, lastSentAt, checks;
    private String lastTitle = "", lastErr = "";
    private final JSONObject sent = new JSONObject();        // 类 → 上次发出时刻
    private final JSONObject redSince = new JSONObject();    // 红色问题 id → 第一次看到的时刻
    private final Map<String, List<long[]>> errHist = new HashMap<>();   // 模块 → [时刻, 累计出错数] 样本（只在内存）
    private boolean dirty;

    @Override public String name() { return "alerts"; }

    @Override public boolean defaultOn() { return true; }

    @Override public void start(Context ctx, Cfg cfg) {
        app = ctx.getApplicationContext() != null ? ctx.getApplicationContext() : ctx;
        started = true;
        lastCheck = 0;
        loadState();
    }

    @Override public void stop() { started = false; }

    @Override public long wantNext(long now) { return 0; }   // 不额外叫醒，跟着服务本来的节奏

    @Override public void tick(Context ctx, Cfg cfg, long now) {
        if (!started || app == null) return;
        JSONObject c = cfg.modCfg("alerts");
        long every = Math.max(10, c.optLong("check_every_min", 10)) * MIN;
        if (lastCheck != 0 && now >= lastCheck && now - lastCheck < every) return;
        lastCheck = now;
        checks++;
        JSONObject rep;
        try { rep = Report.build(app); }
        catch (Throwable t) { lastErr = "Report: " + t; return; }
        lastErr = "";
        long repeat = Math.max(1, c.optLong("repeat_hours", 24)) * 3_600_000L;   // 同一件事一天最多提醒一次
        try { checkGlasses(rep, c, now, repeat); } catch (Throwable t) { lastErr = "glasses: " + t; }
        try { checkDisk(rep, c, now, repeat); } catch (Throwable t) { lastErr = "disk: " + t; }
        try { checkCrash(rep, c, now, repeat); } catch (Throwable t) { lastErr = "crash: " + t; }
        try { checkRed(rep, c, now, repeat); } catch (Throwable t) { lastErr = "red: " + t; }
        try { checkVpn(rep, c, now, repeat); } catch (Throwable t) { lastErr = "vpn: " + t; }
        if (dirty) saveState();
    }

    @Override public JSONObject health() {
        JSONObject h = new JSONObject();
        try {
            h.put("last_check", lastCheck).put("checks", checks).put("last_sent_at", lastSentAt).put("last_title", lastTitle);
            h.put("last_sent", new JSONObject(sent.toString())).put("red_since", new JSONObject(redSince.toString()));
            if (!lastErr.isEmpty()) h.put("error", lastErr);
        } catch (Throwable ignored) { }
        return h;
    }

    // =====================================================================
    // 五类
    // =====================================================================

    private void checkGlasses(JSONObject rep, JSONObject c, long now, long repeat) {
        JSONObject g = rep.optJSONObject("glasses");
        if (g == null || g.optBoolean("low_priority", false) || g.isNull("disconnected_s")) return;
        long sec = g.optLong("disconnected_s", 0);
        long limit = Math.max(5, c.optLong("disconnect_min", 30)) * 60;
        if (sec < limit) return;
        String why = g.optString("link_text", "");
        boolean dzz = g.optBoolean("dzz_foreground", false);
        String text = "拍照时段内眼镜已经 " + Report.durText(sec) + "没连上" + (why.isEmpty() ? "" : "：" + why) + "。"
                + (dzz ? "DZZ 最近在前台，可能占着眼镜，退出 DZZ 试试。" : "可能没开机或离得远，请看一眼眼镜。");
        send("glasses", ID_GLASSES, "眼镜 " + Report.durText(sec) + "没连上", text, now, repeat);
    }

    private void checkDisk(JSONObject rep, JSONObject c, long now, long repeat) {
        JSONObject p = rep.optJSONObject("phone");
        if (p == null || p.isNull("free_gb")) return;
        double min = c.optDouble("min_free_gb", 3);   // 真的快满了才提醒（多数人的手机本来就剩不到 20GB）
        if (Double.isNaN(min) || min <= 0) min = 3;
        double free = p.optDouble("free_gb", 1e9);
        if (free >= min) return;
        JSONObject s = rep.optJSONObject("sync");
        String extra = s != null && !s.isNull("backlog_files") && s.optInt("backlog_files", 0) > 0
                ? "Daily Pilot 有 " + s.optInt("backlog_files") + " 份记录还等着电脑来取，取走以后会自动腾出空间。打开电脑、和手机连同一个 Wi-Fi 就行。"
                : "空间太少时今天的内容可能记不全。清理一下手机里不用的照片和视频就好。";
        send("disk", ID_DISK, "手机快没空间了，只剩 " + free + " GB", extra, now, repeat);
    }

    private void checkCrash(JSONObject rep, JSONObject c, long now, long repeat) {
        JSONArray mods = rep.optJSONArray("modules");
        if (mods == null) return;
        int limit = Math.max(1, c.optInt("crash_per_hour", 3));
        StringBuilder sb = new StringBuilder();
        int bad = 0;
        long procAge = procAgeMs();
        for (int i = 0; i < mods.length(); i++) {
            JSONObject m = mods.optJSONObject(i);
            if (m == null || m.isNull("errors") || m.isNull("running")) continue;
            String n = m.optString("name");
            if (n.equals("glasses") || n.equals("transfer") || n.equals("notif")) continue;   // 这三个的「errors」不是模块崩溃计数
            long errs = m.optLong("errors", 0);
            List<long[]> hist = errHist.get(n);
            if (hist == null) { hist = new ArrayList<>(); errHist.put(n, hist); }
            if (!hist.isEmpty() && errs < hist.get(hist.size() - 1)[1]) hist.clear();   // 进程重启，计数归零
            if (hist.isEmpty()) {
                // 没有历史：进程不到 1 小时，计数全发生在这一小时内；否则从现在起算
                hist.add(procAge < 60 * MIN ? new long[]{now - procAge, 0} : new long[]{now, errs});
            }
            hist.add(new long[]{now, errs});
            while (hist.size() > 2 && hist.get(1)[0] < now - 70 * MIN) hist.remove(0);
            long[] base = hist.get(0);
            for (long[] smp : hist) { if (smp[0] >= now - 60 * MIN) break; base = smp; }
            long delta = errs - base[1];
            if (delta >= limit) {
                bad++;
                if (sb.length() > 0) sb.append("\n");
                String le = m.isNull("last_error") ? "" : m.optString("last_error", "");
                sb.append("· ").append(m.optString("label", n)).append("模块 1 小时内出错 ").append(delta).append(" 次");
                if (!le.isEmpty()) sb.append("：").append(SelfTest.clip(le, 60));
            }
        }
        if (bad > 0) send("crash", ID_CRASH, "Daily Pilot 有点不对劲", sb + "\n对电脑上的 AI 助手说一句「检查一下 Daily Pilot」，它会帮你修好。", now, repeat);
    }

    /** 本进程已经跑了多久；取不到按「很久」算。 */
    private static long procAgeMs() {
        try { return SystemClock.elapsedRealtime() - Process.getStartElapsedRealtime(); }
        catch (Throwable t) { return Long.MAX_VALUE / 4; }
    }

    private static final Set<String> OWN_CLASS = new HashSet<>();
    static {
        // 这些问题有自己的提醒类或别处已有提醒，红色汇总里不再重复
        OWN_CLASS.add("glasses_down");
        OWN_CLASS.add("disk_low");
        OWN_CLASS.add("tailscale_down");
        OWN_CLASS.add("backlog");
        OWN_CLASS.add("glasses_low");
    }

    private void checkRed(JSONObject rep, JSONObject c, long now, long repeat) {
        JSONArray pr = rep.optJSONArray("problems");
        long limit = Math.max(1, c.optLong("red_min", 30)) * MIN;
        Set<String> cur = new HashSet<>();
        List<JSONObject> due = new ArrayList<>();
        if (pr != null) {
            for (int i = 0; i < pr.length(); i++) {
                JSONObject p = pr.optJSONObject(i);
                if (p == null || !"red".equals(p.optString("level"))) continue;
                String id = p.optString("id");
                if (OWN_CLASS.contains(id)) continue;
                cur.add(id);
                long since = redSince.optLong(id, 0);
                if (since <= 0 || since > now) {
                    try { redSince.put(id, now); dirty = true; } catch (Throwable ignored) { }
                    since = now;
                }
                if (now - since >= limit) {
                    long last = sent.optLong("red:" + id, 0);
                    if (last <= 0 || last > now || now - last >= repeat) due.add(p);
                }
            }
        }
        // 已经好了的清掉起点
        List<String> gone = new ArrayList<>();
        for (Iterator<String> it = redSince.keys(); it.hasNext(); ) { String k = it.next(); if (!cur.contains(k)) gone.add(k); }
        for (String k : gone) { redSince.remove(k); dirty = true; }
        if (due.isEmpty()) return;
        StringBuilder sb = new StringBuilder();
        for (JSONObject p : due) {
            if (sb.length() > 0) sb.append("\n");
            sb.append("· ").append(p.optString("text"));
        }
        String title = due.size() == 1 ? "Daily Pilot 需要你看一下" : "Daily Pilot 有 " + due.size() + " 件事需要处理";
        if (sendRaw(ID_RED, title, sb + "\n对电脑上的 AI 助手说一句「检查一下 Daily Pilot」，它会帮你修好。", now)) {
            for (JSONObject p : due) {
                try { sent.put("red:" + p.optString("id"), now); } catch (Throwable ignored) { }
            }
            dirty = true;
        }
    }

    private void checkVpn(JSONObject rep, JSONObject c, long now, long repeat) {
        JSONObject p = rep.optJSONObject("phone");
        if (p == null || p.isNull("tailscale_down_s")) return;
        long sec = p.optLong("tailscale_down_s", 0);
        long limit = Math.max(5, c.optLong("vpn_down_min", 30)) * 60;
        if (sec < limit) return;
        send("vpn", ID_VPN, "Tailscale 掉线 " + Report.durText(sec),
                "出门在外时电脑暂时连不上手机，回到家里的 Wi-Fi 就恢复了，这期间的内容手机先存着。想在外面也连得上，请在手机上打开 Tailscale。", now, repeat);
    }

    // =====================================================================
    // 发送与状态
    // =====================================================================

    /** 带冷却的发送；静默时段没发出去（Notifs 返回 false）就不记「已发」。 */
    private boolean send(String cat, int id, String title, String text, long now, long repeat) {
        long last = sent.optLong(cat, 0);
        if (last > 0 && last <= now && now - last < repeat) return false;
        if (!sendRaw(id, title, text, now)) return false;
        try { sent.put(cat, now); dirty = true; } catch (Throwable ignored) { }
        return true;
    }

    private boolean sendRaw(int id, String title, String text, long now) {
        Sink sk = testSink;
        boolean ok = sk != null ? sk.send(id, title, text) : Notifs.remind(app, id, title, text, false);
        if (ok) {
            lastSentAt = now;
            lastTitle = title;
            Store.log(app, "提醒 " + id + "：" + title);
        }
        return ok;
    }

    private File stateFile() { return new File(Store.root(app), "alerts_state.json"); }

    private void loadState() {
        try {
            JSONObject o = ConfigWatch.readObj(stateFile());
            if (o == null) return;
            JSONObject s = o.optJSONObject("sent"), r = o.optJSONObject("red_since");
            if (s != null) for (Iterator<String> it = s.keys(); it.hasNext(); ) { String k = it.next(); sent.put(k, s.optLong(k, 0)); }
            if (r != null) for (Iterator<String> it = r.keys(); it.hasNext(); ) { String k = it.next(); redSince.put(k, r.optLong(k, 0)); }
            lastSentAt = o.optLong("last_sent_at", 0);
        } catch (Throwable ignored) { }
    }

    private void saveState() {
        dirty = false;
        try {
            JSONObject o = new JSONObject().put("sent", sent).put("red_since", redSince).put("last_sent_at", lastSentAt);
            File f = stateFile(), tmp = new File(f.getPath() + ".tmp");
            try (FileOutputStream w = new FileOutputStream(tmp)) { w.write(o.toString(1).getBytes("UTF-8")); }
            if (!tmp.renameTo(f)) tmp.delete();
        } catch (Throwable t) { Store.log(app, "alerts_state 保存失败 " + t); }
    }
}
