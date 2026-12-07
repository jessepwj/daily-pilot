package app.dailypilot.companion;

import android.content.Context;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.RandomAccessFile;
import java.util.HashSet;
import java.util.Locale;
import java.util.Random;
import java.util.Set;

/**
 * 看连环画时「说一句」：哪里画错了、漏了什么、以后想怎么画，打一句（或用输入法的语音）就行。
 *
 * 写：files/say/notes.jsonl，一句一行 {id, at 毫秒, day 说的是哪一天（看画册首页时是空）, page 当时看的是哪一页, text}。
 * 不联网也能说：电脑下次来取（和待办勾选 todo/marks.jsonl 同一条路），取走以后在 story/todos.json 的 said_received 里列出编号，
 * 这里就把那几行删掉；一直没被取走的，30 天后也删掉，免得越攒越多。
 * 电脑那边：完整档交给整理（和网页上写的一样，下一次整理会照着改），简单档打包进当天的材料给 AI 整理时看。
 */
final class Said {
    static final String DIR = "say";                    // 不在 story/ 里，免得被推连环画时清掉
    static final String FILE = "notes.jsonl";
    static final int MAX_CHARS = 2000;
    private static final long KEEP_MS = 30L * 24 * 3600 * 1000;
    private static final Random RND = new Random();

    private Said() { }

    static File file(Context c) {
        File d = new File(Store.root(c), DIR);
        //noinspection ResultOfMethodCallIgnored
        d.mkdirs();
        return new File(d, FILE);
    }

    /** 记一句。返回这句的编号；没写进去返回 null。 */
    static synchronized String add(Context c, String day, String page, String text) {
        String t = text == null ? "" : text.trim();
        if (t.isEmpty()) return null;
        if (t.length() > MAX_CHARS) t = t.substring(0, MAX_CHARS);
        try {
            cleanup(c);
            long now = System.currentTimeMillis();
            String id = "s-" + now + "-" + String.format(Locale.US, "%04x", RND.nextInt(0x10000));
            JSONObject o = new JSONObject().put("id", id).put("at", now).put("day", day == null ? "" : day)
                    .put("page", page == null ? "" : page).put("text", t);
            File f = file(c);
            boolean needNl = false;
            if (f.length() > 0) {        // 上一次没写完的半行：先换行，免得和这次的粘在一起
                try (RandomAccessFile r = new RandomAccessFile(f, "r")) { r.seek(f.length() - 1); needNl = r.read() != '\n'; }
            }
            try (FileOutputStream w = new FileOutputStream(f, true)) {
                w.write(((needNl ? "\n" : "") + o.toString() + "\n").getBytes("UTF-8"));
                w.getFD().sync();
            }
            Store.log(c, "连环画上说了一句（" + (day == null || day.isEmpty() ? "画册" : day) + "，" + t.length() + " 字）");
            return id;
        } catch (Throwable e) {
            Store.log(c, "「说一句」没记下来 " + e);
            return null;
        }
    }

    /** 电脑已经取走的（story/todos.json 的 said_received）和放了 30 天的删掉。 */
    static synchronized void cleanup(Context c) {
        try {
            File f = file(c);
            if (!f.isFile() || f.length() == 0) return;
            Set<String> got = received(c);
            long oldest = System.currentTimeMillis() - KEEP_MS;
            String[] lines = read(f).split("\n");
            StringBuilder keep = new StringBuilder();
            int total = 0, kept = 0;
            for (String line : lines) {
                line = line.trim();
                if (line.isEmpty()) continue;
                total++;
                boolean drop = true;            // 读不懂的行也丢掉：留着只会一直被跳过
                try {
                    JSONObject o = new JSONObject(line);
                    String id = o.optString("id", "");
                    drop = id.isEmpty() || got.contains(id) || o.optLong("at", 0) < oldest;
                } catch (Throwable ignored) { }
                if (!drop) { keep.append(line).append('\n'); kept++; }
            }
            if (kept == total) return;
            File tmp = new File(f.getPath() + ".tmp");
            try (FileOutputStream w = new FileOutputStream(tmp)) {
                w.write(keep.toString().getBytes("UTF-8"));
                w.getFD().sync();
            }
            if (!tmp.renameTo(f)) {
                try (FileOutputStream w = new FileOutputStream(f)) { w.write(keep.toString().getBytes("UTF-8")); }
                //noinspection ResultOfMethodCallIgnored
                tmp.delete();
            }
        } catch (Throwable e) {
            Store.log(c, "「说一句」清理失败 " + e);
        }
    }

    /** 还在手机上、电脑没取走的有几句。 */
    static synchronized int pending(Context c) {
        try {
            File f = file(c);
            if (!f.isFile() || f.length() == 0) return 0;
            Set<String> got = received(c);
            int n = 0;
            for (String line : read(f).split("\n")) {
                line = line.trim();
                if (line.isEmpty()) continue;
                try {
                    String id = new JSONObject(line).optString("id", "");
                    if (!id.isEmpty() && !got.contains(id)) n++;
                } catch (Throwable ignored) { }
            }
            return n;
        } catch (Throwable e) {
            return 0;
        }
    }

    private static Set<String> received(Context c) {
        Set<String> out = new HashSet<>();
        try {
            JSONObject todo = Todos.load(c);
            JSONArray a = todo == null ? null : todo.optJSONArray("said_received");
            if (a != null) for (int i = 0; i < a.length(); i++) out.add(a.optString(i, ""));
        } catch (Throwable ignored) { }
        return out;
    }

    private static String read(File f) throws Exception {
        try (FileInputStream in = new FileInputStream(f); ByteArrayOutputStream bo = new ByteArrayOutputStream()) {
            byte[] buf = new byte[8192];
            int n;
            while ((n = in.read(buf)) > 0) bo.write(buf, 0, n);
            return bo.toString("UTF-8");
        }
    }
}
