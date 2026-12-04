package app.dailypilot.companion;

import android.content.Context;

import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.File;
import java.io.FileOutputStream;
import java.io.FileReader;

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

    /** 今天这个来源、这种事件记了几条（首页的“今天 N 次”用它：模块重启后内存计数会清零，时间轴不会）。读不出来返回 0。 */
    static int countToday(Context c, String source, String kind) {
        int n = 0;
        try {
            File f = new File(Store.dir(c, "timeline"), Store.day(System.currentTimeMillis()) + ".jsonl");
            if (!f.exists()) return 0;
            String key = "\"source\":\"" + source + "\",\"kind\":\"" + kind + "\"";
            try (BufferedReader br = new BufferedReader(new FileReader(f))) {
                String line;
                while ((line = br.readLine()) != null) if (line.contains(key)) n++;
            }
        } catch (Throwable ignored) { }
        return n;
    }
}
