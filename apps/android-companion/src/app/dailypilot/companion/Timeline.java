package app.dailypilot.companion;

import android.content.Context;

import org.json.JSONObject;

import java.io.File;
import java.io.FileOutputStream;
import java.io.RandomAccessFile;
import java.util.HashMap;
import java.util.Map;

/**
 * 手机侧每日时间轴：files/timeline/YYYYMMDD.jsonl，一行 {"ts":毫秒(事件真实发生时刻),"source":..,"kind":..,"data":{..}}。
 * 单次 write 以 O_APPEND 追加，主进程和 :notif 进程可以同时写。文件按 ts 所在的日子归档。
 */
final class Timeline {
    static void add(Context c, String source, String kind, JSONObject data) {
        addAt(c, System.currentTimeMillis(), source, kind, data);
    }

    /** 事件真实发生时刻已知（比如通话起止、前台应用切换）就用这个。 */
    static void addAt(Context c, long ts, String source, String kind, JSONObject data) {
        try {
            JSONObject o = new JSONObject();
            o.put("ts", ts).put("source", source).put("kind", kind).put("data", data == null ? new JSONObject() : data);
            byte[] b = (o.toString() + "\n").getBytes("UTF-8");
            File f = new File(Store.dir(c, "timeline"), Store.day(ts) + ".jsonl");
            try (FileOutputStream w = new FileOutputStream(f, true)) { w.write(b); }
        } catch (Throwable e) {
            Store.log(c, "timeline fail " + e);
        }
    }

    private static final Map<String, Integer> COUNTS = new HashMap<>();   // 今天的「来源/种类」→ 条数
    private static String countDay = "";
    private static long countOff;                                         // 今天的文件数到哪儿了

    /** 今天这个来源、这种事件记了几条（首页的“今天 N 次”用它：模块重启后内存计数会清零，时间轴不会）。读不出来返回 0。 */
    static synchronized int countToday(Context c, String source, String kind) {
        try { countNew(c); } catch (Throwable ignored) { }
        Integer n = COUNTS.get(source + "/" + kind);
        return n == null ? 0 : n;
    }

    /** 只数上次之后新增的整行：一天的时间轴有几百 KB，状态页几秒就问一次。 */
    private static void countNew(Context c) throws java.io.IOException {
        String day = Store.day(System.currentTimeMillis());
        File f = new File(Store.dir(c, "timeline"), day + ".jsonl");
        long len = f.length();
        if (!day.equals(countDay) || len < countOff) { countDay = day; countOff = 0; COUNTS.clear(); }
        if (len <= countOff) return;
        try (RandomAccessFile r = new RandomAccessFile(f, "r")) {
            byte[] buf = new byte[(int) Math.min(len - countOff, 1 << 20)];
            while (countOff < len) {
                int want = (int) Math.min(len - countOff, buf.length);
                r.seek(countOff);
                r.readFully(buf, 0, want);
                int end = want;
                while (end > 0 && buf[end - 1] != '\n') end--;
                if (end == 0) return;                          // 最后一行还没写完，下次再数
                for (String line : new String(buf, 0, end, "UTF-8").split("\n")) {
                    int a = line.indexOf("\"source\":\""), k = line.indexOf("\",\"kind\":\"", a + 10);
                    int e = k < 0 ? -1 : line.indexOf('"', k + 10);
                    if (a < 0 || e < 0) continue;
                    String key = line.substring(a + 10, k) + "/" + line.substring(k + 10, e);
                    Integer n = COUNTS.get(key);
                    COUNTS.put(key, n == null ? 1 : n + 1);
                }
                countOff += end;
            }
        }
    }
}
