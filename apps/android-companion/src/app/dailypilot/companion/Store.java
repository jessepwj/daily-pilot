package app.dailypilot.companion;

import android.content.Context;

import org.json.JSONObject;

import java.io.File;
import java.io.FileOutputStream;
import java.io.FileWriter;
import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.Locale;

/** 文件落点与日志。全部在应用专属外部目录 /sdcard/Android/data/app.dailypilot.companion/files/ 下，Mac 用 adb 读写。 */
final class Store {
    static File root(Context c) {
        File d = c.getExternalFilesDir(null);
        if (d == null) d = c.getFilesDir();
        d.mkdirs();
        return d;
    }

    static File dir(Context c, String sub) {
        File d = new File(root(c), sub);
        d.mkdirs();
        return d;
    }

    static String day(long t) { return new SimpleDateFormat("yyyyMMdd", Locale.US).format(new Date(t)); }

    static String iso(long t) { return new SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss.SSSXXX", Locale.US).format(new Date(t)); }

    static synchronized void log(Context c, String msg) {
        try {
            File f = new File(root(c), "glasscam.log");
            if (f.length() > 1_500_000) f.renameTo(new File(root(c), "glasscam.log.1"));
            try (FileWriter w = new FileWriter(f, true)) {
                w.write(new SimpleDateFormat("MM-dd HH:mm:ss.SSS", Locale.US).format(new Date()) + " " + msg + "\n");
            }
        } catch (Exception ignored) { }
    }

    /** 追加一行 JSON 到 sub/日期.jsonl（shots、events 等清单）。 */
    static synchronized void append(Context c, String sub, long t, JSONObject o) {
        try {
            o.put("t", t);
            o.put("iso", iso(t));
            File f = new File(dir(c, sub), day(t) + ".jsonl");
            try (FileWriter w = new FileWriter(f, true)) { w.write(o.toString() + "\n"); }
            if (sub.equals("shots") || sub.equals("events")) {
                JSONObject d = new JSONObject(o.toString());
                d.remove("t"); d.remove("iso");
                Timeline.addAt(c, t, "glasses", sub.equals("shots") ? "shot" : d.optString("ev", "event"), d);
            }
        } catch (Exception e) { log(c, "append fail " + e); }
    }

    static synchronized void writeStatus(Context c, JSONObject o) {
        try {
            File tmp = new File(root(c), "status.json.tmp");
            try (FileOutputStream w = new FileOutputStream(tmp)) { w.write(o.toString(1).getBytes("UTF-8")); }
            tmp.renameTo(new File(root(c), "status.json"));
        } catch (Exception ignored) { }
    }
}
