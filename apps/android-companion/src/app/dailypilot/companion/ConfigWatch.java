package app.dailypilot.companion;

import android.content.Context;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Iterator;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;

/**
 * 配置改动记时间轴，以及 Ctl / SettingsActivity 写配置的唯一入口。
 * check()：把 config.json 和上次快照 config.last.json 逐个顶层键比较，变了就往时间轴写 config/change {key,old,new,who}。
 * who 来自标记文件 config.who（写配置前写入 adb 或 ui，记完删），没有就是 file（Mac 直接 adb push 改文件）。
 * 所有方法共用一把锁；ModHost 线程、Binder 线程、界面线程都可以调。
 */
final class ConfigWatch {
    private static final Object LOCK = new Object();
    private static final int BRIEF_MAX = 500;

    private ConfigWatch() { }

    /** ModHost 每轮调用。首次没有快照只存快照不记；config.json 缺失或解析失败就跳过（可能正在被写）。 */
    static void check(Context c) {
        synchronized (LOCK) { checkLocked(c); }
    }

    // ---------- 读写入口（Ctl / SettingsActivity 用） ----------

    /** 读 config.json：文件不存在返回空对象；解析失败返回 null。 */
    static JSONObject readConfig(Context c) {
        synchronized (LOCK) {
            File f = cfgFile(c);
            if (!f.exists()) return new JSONObject();
            return readObj(f);
        }
    }

    /**
     * 把 patch 浅合并进 config.json（值为 JSON null 的键表示删除），写文件并立刻记时间轴；返回合并后的全文。
     * config.json 存在但解析失败时抛 IllegalStateException，不覆盖。changedOut 非空时填入真正变了的键。
     */
    static JSONObject patchConfig(Context c, JSONObject patch, String who, List<String> changedOut) throws Exception {
        synchronized (LOCK) {
            File f = cfgFile(c);
            JSONObject cur = f.exists() ? readObj(f) : new JSONObject();
            // CamService 清一次性开关是原地改写，可能正好读到半截：等一下再读，最多三次
            for (int i = 0; cur == null && i < 3; i++) {
                try { Thread.sleep(150); } catch (InterruptedException ignored) { }
                cur = readObj(f);
            }
            if (cur == null) throw new IllegalStateException("config.json 解析失败，没有改动（先修好文件）");
            JSONObject merged = new JSONObject(cur.toString());
            for (Iterator<String> it = patch.keys(); it.hasNext(); ) {
                String k = it.next();
                Object v = patch.get(k);
                if (v == null || v == JSONObject.NULL) {
                    merged.remove(k);
                } else {
                    Object old = cur.opt(k);
                    // 值没变就不动，保持文件里原来的数字写法和键顺序
                    if (old != null && canon(old).equals(canon(v))) continue;
                    merged.put(k, v);
                }
                if (changedOut != null && !changedOut.contains(k)) {
                    if (!sameValue(cur, merged, k)) changedOut.add(k);
                }
            }
            writeLocked(c, merged, who);
            return merged;
        }
    }

    // ---------- 内部：比较与快照 ----------

    private static void checkLocked(Context c) {
        JSONObject cur = readObj(cfgFile(c));
        if (cur == null) return;
        File sf = snapFile(c);
        JSONObject last = readObj(sf);
        if (last == null) { saveObj(sf, cur); return; }

        Set<String> keys = new LinkedHashSet<>();
        for (Iterator<String> it = last.keys(); it.hasNext(); ) keys.add(it.next());
        for (Iterator<String> it = cur.keys(); it.hasNext(); ) keys.add(it.next());

        String who = null;
        int n = 0;
        for (String k : keys) {
            Object o = last.opt(k), v = cur.opt(k);
            String so = o == null ? null : canon(o), sv = v == null ? null : canon(v);
            if (so == null ? sv == null : so.equals(sv)) continue;
            if (who == null) who = readWho(c);
            try {
                JSONObject d = new JSONObject().put("key", k).put("old", brief(o)).put("new", brief(v)).put("who", who);
                Timeline.add(c, "config", "change", d);
                n++;
            } catch (Throwable t) { Store.log(c, "ConfigWatch 记录失败 " + k + " " + t); }
        }
        File wf = whoFile(c);
        if (n > 0) { saveObj(sf, cur); wf.delete(); }   // 没变化就不写盘
        else if (wf.exists() && System.currentTimeMillis() - wf.lastModified() > 120_000) wf.delete();   // 没人认领的旧标记
    }

    private static void writeLocked(Context c, JSONObject cfg, String who) {
        whoFile(c).delete();
        checkLocked(c);   // 先把别人（比如 Mac 直接改文件、CamService 回写一次性开关）的改动记成 file
        if (!snapFile(c).exists()) {
            JSONObject cur = readObj(cfgFile(c));
            saveObj(snapFile(c), cur == null ? new JSONObject() : cur);
        }
        writeText(whoFile(c), who);
        if (!saveObj(cfgFile(c), cfg)) {
            whoFile(c).delete();
            throw new IllegalStateException("写 config.json 失败");
        }
        checkLocked(c);   // 立刻记下这次改动，who 不会被后面的别人冒领
        whoFile(c).delete();
    }

    private static boolean sameValue(JSONObject a, JSONObject b, String k) {
        Object x = a.opt(k), y = b.opt(k);
        if (x == null || y == null) return x == y;
        return canon(x).equals(canon(y));
    }

    private static String readWho(Context c) {
        String s = readText(whoFile(c));
        if (s == null) return "file";
        s = s.trim();
        if (s.isEmpty()) return "file";
        int nl = s.indexOf('\n');
        if (nl >= 0) s = s.substring(0, nl).trim();
        return s.length() > 20 ? s.substring(0, 20) : s;
    }

    /** 时间轴里的值：太长的截断成字符串，避免时间轴膨胀。 */
    private static Object brief(Object v) {
        if (v == null) return JSONObject.NULL;
        if (v instanceof String) {
            String s = (String) v;
            return s.length() > BRIEF_MAX ? s.substring(0, BRIEF_MAX) + "…" : s;
        }
        if (v instanceof JSONObject || v instanceof JSONArray) {
            String s = v.toString();
            return s.length() > BRIEF_MAX ? s.substring(0, BRIEF_MAX) + "…" : v;
        }
        return v;
    }

    // ---------- 规范化比较：键排序、数字 1 和 1.0 视为相同 ----------

    static String canon(Object v) {
        StringBuilder sb = new StringBuilder();
        canon(v, sb);
        return sb.toString();
    }

    private static void canon(Object v, StringBuilder sb) {
        if (v == null || v == JSONObject.NULL) {
            sb.append("null");
        } else if (v instanceof JSONObject) {
            JSONObject o = (JSONObject) v;
            List<String> ks = new ArrayList<>();
            for (Iterator<String> it = o.keys(); it.hasNext(); ) ks.add(it.next());
            Collections.sort(ks);
            sb.append('{');
            boolean first = true;
            for (String k : ks) {
                if (!first) sb.append(',');
                first = false;
                sb.append(JSONObject.quote(k)).append(':');
                canon(o.opt(k), sb);
            }
            sb.append('}');
        } else if (v instanceof JSONArray) {
            JSONArray a = (JSONArray) v;
            sb.append('[');
            for (int i = 0; i < a.length(); i++) {
                if (i > 0) sb.append(',');
                canon(a.opt(i), sb);
            }
            sb.append(']');
        } else if (v instanceof String) {
            sb.append(JSONObject.quote((String) v));
        } else if (v instanceof Boolean) {
            sb.append(v.toString());
        } else if (v instanceof Number) {
            String s = v.toString();
            try { sb.append(new java.math.BigDecimal(s).stripTrailingZeros().toPlainString()); }
            catch (Exception e) { sb.append(s); }
        } else {
            sb.append(JSONObject.quote(String.valueOf(v)));
        }
    }

    // ---------- 文件 ----------

    static File cfgFile(Context c) { return new File(Store.root(c), "config.json"); }

    private static File snapFile(Context c) { return new File(Store.root(c), "config.last.json"); }

    private static File whoFile(Context c) { return new File(Store.root(c), "config.who"); }

    static String readText(File f) {
        try {
            if (!f.exists()) return null;
            long len = f.length();
            if (len > 8_000_000) return null;
            byte[] b = new byte[(int) len];
            int got = 0;
            try (FileInputStream in = new FileInputStream(f)) {
                int r;
                while (got < b.length && (r = in.read(b, got, b.length - got)) > 0) got += r;
            }
            return new String(b, 0, got, "UTF-8");
        } catch (Throwable e) { return null; }
    }

    /** 读 JSON 对象；文件不存在、空或不是合法对象都返回 null。 */
    static JSONObject readObj(File f) {
        try {
            String s = readText(f);
            if (s == null || s.trim().isEmpty()) return null;
            return new JSONObject(s);
        } catch (Throwable e) { return null; }
    }

    private static void writeText(File f, String s) {
        try (FileOutputStream w = new FileOutputStream(f)) { w.write(s.getBytes("UTF-8")); }
        catch (Throwable ignored) { }
    }

    /** 先写 .tmp 再改名，读的人不会读到半截。 */
    private static boolean saveObj(File f, JSONObject o) {
        try {
            File tmp = new File(f.getPath() + ".tmp");
            try (FileOutputStream w = new FileOutputStream(tmp)) { w.write(o.toString(1).getBytes("UTF-8")); }
            if (tmp.renameTo(f)) return true;
            try (FileOutputStream w = new FileOutputStream(f)) { w.write(o.toString(1).getBytes("UTF-8")); }
            tmp.delete();
            return true;
        } catch (Throwable e) { return false; }
    }
}
