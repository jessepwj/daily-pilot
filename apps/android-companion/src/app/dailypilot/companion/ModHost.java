package app.dailypilot.companion;

import android.content.Context;

import org.json.JSONObject;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.util.LinkedHashMap;
import java.util.Map;

/** 模块宿主：按开关启停、逐个 try/catch 调用、汇总 health.json。单个模块异常只记日志，不影响眼镜拍照。 */
final class ModHost {
    /** 眼镜步数传感器最近一次响应时间（CamService 写），供模块判断「是否在动」。 */
    static volatile long lastStepMs = 0;

    private static final Mod[] ALL = { new Care(), new Events(), new CallLog(), new Loc(), new Cleanup(), new Alerts(), new Morning(), new Rec(), new Power() };

    private static final class St {
        boolean running;
        long ticks, errors, lastTickMs, lastCostMs, lastErrAt, todayTicks, todayCostMs;
        String dayKey = "";
        String lastErr = "";
    }

    private static final Map<String, St> ST = new LinkedHashMap<>();

    static synchronized void tick(Context ctx, Cfg cfg, long now) {
        try { ConfigWatch.check(ctx); } catch (Throwable t) { Store.log(ctx, "ConfigWatch 异常 " + t); }
        try { Todos.cleanupIfChanged(ctx); Said.cleanup(ctx); } catch (Throwable ignored) { }   // 电脑应用过的待办点击，从点击记录里拿掉（数据线直接推 todos.json 时没有别的信号）
        SelfUpdate.tick(ctx, now);                       // 手机 App 自己查新版、到点另起线程更新（强制，没有开关；这里只看时间，秒回）
        StoryWidget.refreshIfChanged(ctx);              // 连环画换了（比如用数据线直接推过来的）就把桌面小组件重画一遍
        for (Mod m : ALL) {
            St s = ST.get(m.name());
            if (s == null) { s = new St(); ST.put(m.name(), s); }
            boolean on = cfg.modOn(m.name(), m.defaultOn());
            try {
                if (on && !s.running) { m.start(ctx, cfg); s.running = true; Store.log(ctx, "模块启动 " + m.name()); }
                else if (!on && s.running) { m.stop(); s.running = false; Store.log(ctx, "模块停止 " + m.name()); }
            } catch (Throwable t) { fail(ctx, s, m, "start/stop", t); }
            if (on && s.running) {
                long t0 = System.currentTimeMillis();
                try { m.tick(ctx, cfg, now); s.ticks++; s.lastTickMs = now; }
                catch (Throwable t) { fail(ctx, s, m, "tick", t); }
                s.lastCostMs = System.currentTimeMillis() - t0;
                String dk = Store.day(now);
                if (!dk.equals(s.dayKey)) { s.dayKey = dk; s.todayTicks = 0; s.todayCostMs = 0; }
                s.todayTicks++; s.todayCostMs += s.lastCostMs;
                if (s.lastCostMs > 2000) Store.log(ctx, "模块 " + m.name() + " tick 用了 " + s.lastCostMs + "ms（超过 2 秒）");
            }
        }
        writeHealth(ctx, now);
    }

    private static void fail(Context ctx, St s, Mod m, String where, Throwable t) {
        s.errors++; s.lastErr = where + ": " + t; s.lastErrAt = System.currentTimeMillis();
        Store.log(ctx, "模块 " + m.name() + " " + where + " 异常 " + t);
    }

    /** 所有运行中模块要求的最早下次唤醒时间；0 = 没有要求。 */
    static synchronized long wantNext(long now) {
        long best = 0;
        for (Mod m : ALL) {
            St s = ST.get(m.name());
            if (s == null || !s.running) continue;
            try {
                long w = m.wantNext(now);
                if (w > 0 && (best == 0 || w < best)) best = w;
            } catch (Throwable ignored) { }
        }
        return best;
    }

    static synchronized void stopAll(Context ctx) {
        for (Mod m : ALL) {
            St s = ST.get(m.name());
            if (s != null && s.running) { try { m.stop(); } catch (Throwable ignored) { } s.running = false; }
        }
    }

    /** 全部模块 stop 再按开关 start（Fix restart_modules 用）：重读配置、重新注册监听和任务。在 ModHost 锁里执行，不会和 tick 交叉。 */
    static synchronized void restartAll(Context ctx) {
        Cfg cfg = Cfg.load(ctx);
        for (Mod m : ALL) {
            St s = ST.get(m.name());
            if (s == null) { s = new St(); ST.put(m.name(), s); }
            if (s.running) {
                try { m.stop(); } catch (Throwable t) { fail(ctx, s, m, "stop", t); }
                s.running = false;
            }
            if (cfg.modOn(m.name(), m.defaultOn())) {
                try { m.start(ctx, cfg); s.running = true; }
                catch (Throwable t) { fail(ctx, s, m, "start", t); }
            }
        }
        Store.log(ctx, "模块全部重启（restartAll）");
        writeHealth(ctx, System.currentTimeMillis());
    }

    private static void writeHealth(Context ctx, long now) {
        try {
            JSONObject mods = new JSONObject();
            for (Mod m : ALL) {
                St s = ST.get(m.name());
                if (s == null) continue;
                JSONObject o = new JSONObject();
                try { JSONObject h = m.health(); if (h != null) { for (java.util.Iterator<String> it = h.keys(); it.hasNext(); ) { String k = it.next(); o.put(k, h.get(k)); } } } catch (Throwable ignored) { }
                o.put("running", s.running).put("ticks", s.ticks).put("errors", s.errors).put("last_tick", s.lastTickMs == 0 ? 0 : s.lastTickMs)
                        .put("cost_ms", s.lastCostMs).put("today_ticks", s.todayTicks).put("today_tick_ms", s.todayCostMs).put("last_error", s.lastErr).put("last_error_at", s.lastErrAt);
                mods.put(m.name(), o);
            }
            JSONObject root = new JSONObject().put("updated", now).put("updated_iso", Store.iso(now)).put("mods", mods);
            JSONObject notif = readJson(new File(new File(Store.root(ctx), "health"), "notif.json"));
            if (notif != null) root.put("notif", notif);
            File tmp = new File(Store.root(ctx), "health.json.tmp");
            try (FileOutputStream w = new FileOutputStream(tmp)) { w.write(root.toString(1).getBytes("UTF-8")); }
            tmp.renameTo(new File(Store.root(ctx), "health.json"));
        } catch (Throwable ignored) { }
    }

    static JSONObject readJson(File f) {
        try {
            if (!f.exists()) return null;
            byte[] b = new byte[(int) f.length()];
            try (FileInputStream in = new FileInputStream(f)) { in.read(b); }
            return new JSONObject(new String(b, "UTF-8"));
        } catch (Throwable e) { return null; }
    }
}
