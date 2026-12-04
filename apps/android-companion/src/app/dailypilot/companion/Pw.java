package app.dailypilot.companion;

import android.content.Context;
import android.content.SharedPreferences;

import java.util.HashMap;
import java.util.Map;

/**
 * 用量表（耗电记录用）：各处代码把「录音多久、GPS 开了多久、蓝牙扫了多久…」记在这里，Power 模块每小时取差值乘典型电流估算耗电。
 * 全是累计值（毫秒或次数），存在 SharedPreferences("pw") 里，进程重启不清零；只在主进程用（:notif 进程的 CPU 由 Power 读 /proc 取）。
 * 调用要便宜、不抛异常：on/off 用来记「这段时间一直开着」（GPS、眼镜连接、唤醒锁），addMs 用来记「又过去了这么久」（录音块）。
 */
final class Pw {
    private static final Map<String, Long> base = new HashMap<>();    // 启动时从磁盘读到的累计
    private static final Map<String, Long> delta = new HashMap<>();   // 进程启动后新增
    private static final Map<String, Long> since = new HashMap<>();   // on() 的起点（正在开着）
    private static final Map<String, Integer> depth = new HashMap<>();
    private static boolean loaded;

    private Pw() { }

    static synchronized void load(Context c) {
        if (loaded) return;
        loaded = true;
        try {
            SharedPreferences sp = c.getSharedPreferences("pw", Context.MODE_PRIVATE);
            for (Map.Entry<String, ?> e : sp.getAll().entrySet()) {
                if (e.getValue() instanceof Long) base.put(e.getKey(), (Long) e.getValue());
            }
        } catch (Throwable ignored) { }
    }

    /** 累计值落盘（Power 每轮调一次）。 */
    static synchronized void save(Context c) {
        try {
            SharedPreferences.Editor ed = c.getSharedPreferences("pw", Context.MODE_PRIVATE).edit();
            long now = System.currentTimeMillis();
            for (String k : keys(now)) ed.putLong(k, get(k, now));
            ed.apply();
        } catch (Throwable ignored) { }
    }

    private static java.util.Set<String> keys(long now) {
        java.util.Set<String> s = new java.util.HashSet<>(base.keySet());
        s.addAll(delta.keySet());
        s.addAll(since.keySet());
        return s;
    }

    static synchronized void addMs(String k, long ms) {
        if (ms <= 0) return;
        Long v = delta.get(k);
        delta.put(k, (v == null ? 0 : v) + ms);
    }

    static void inc(String k) { addMs(k, 1); }

    /** 开始计时；嵌套调用按次数配对（两个来源同时开 GPS，都关了才停表）。 */
    static synchronized void on(String k) {
        Integer d = depth.get(k);
        if (d == null || d == 0) since.put(k, System.currentTimeMillis());
        depth.put(k, (d == null ? 0 : d) + 1);
    }

    static synchronized void off(String k) {
        Integer d = depth.get(k);
        if (d == null || d <= 0) return;
        if (d == 1) {
            Long s = since.remove(k);
            if (s != null) addMs(k, System.currentTimeMillis() - s);
        }
        depth.put(k, d - 1);
    }

    /** 强制关（对应的 off 可能丢了，比如连接异常断开重复回调）。 */
    static synchronized void offAll(String k) {
        Integer d = depth.get(k);
        if (d == null || d <= 0) return;
        depth.put(k, 1);
        off(k);
    }

    static synchronized long get(String k) { return get(k, System.currentTimeMillis()); }

    private static long get(String k, long now) {
        long v = 0;
        Long b = base.get(k), d = delta.get(k), s = since.get(k);
        if (b != null) v += b;
        if (d != null) v += d;
        if (s != null) v += Math.max(0, now - s);
        return v;
    }

    /** 当前所有累计值的快照（Power 取一小时的差值用）。 */
    static synchronized Map<String, Long> snapshot() {
        long now = System.currentTimeMillis();
        Map<String, Long> m = new HashMap<>();
        for (String k : keys(now)) m.put(k, get(k, now));
        return m;
    }
}
