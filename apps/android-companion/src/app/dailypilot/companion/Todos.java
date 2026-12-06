package app.dailypilot.companion;

import android.content.Context;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.RandomAccessFile;
import java.nio.channels.FileChannel;
import java.nio.channels.FileLock;
import java.security.SecureRandom;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Calendar;
import java.util.Collections;
import java.util.Comparator;
import java.util.Date;
import java.util.HashSet;
import java.util.Iterator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.Callable;
import java.util.regex.Pattern;

/**
 * 手机上的待办。
 *
 * 读：电脑每次推连环画、每次待办有变化，都会把一份完整的单子写到 story/todos.json
 * （schema 1：items 是还挂着的事，recent_closed 是最近 3 天关掉的，marks_applied 是电脑已经应用过的点击编号）。
 * 写：用户在手机上点一下（「我的」页、早上提醒通知上的按钮），就往 files/todo/marks.jsonl 追加一行，电脑下次来取的时候照着改单子。
 *
 * 点了以后马上在本机生效：页面和通知都是「todos.json 加上还没被电脑应用的点击」算出来的样子。
 * 电脑应用完会推来新的 todos.json，它的 marks_applied 里有这次点击，这里就把那一行从 marks.jsonl 里删掉（{@link #cleanup}）。
 * 电脑关着的时候点击留在文件里，连上以后再同步；留满 30 天还没人取的丢掉（那时单子早就不是这个样子了）。
 *
 * 写文件的约定：追加是一次 write（O_APPEND），重写是先写临时文件再改名；主进程和 :notif 进程可能同时来写，
 * 所以每次写都先拿一把文件锁（锁文件放在应用的私有目录里，外部存储上的锁不可靠）。读的人不拿锁，读到半行就跳过那一行。
 * 叠加的规则（{@link #effective}）和 assets/ui/me.html 里的 effective() 是同一套，改一边要改另一边。
 */
final class Todos {
    static final String FILE = "todos.json";            // 在 story/ 里
    static final String MARKS_DIR = "todo";             // 不在 story/ 里，免得被推连环画时清掉
    static final String MARKS_FILE = "marks.jsonl";
    private static final long MAX_TODOS_BYTES = 3L * 1024 * 1024;
    private static final long MARK_KEEP_MS = 30L * 24 * 3600_000L;
    private static final Pattern ID_OK = Pattern.compile("[A-Za-z0-9_-]{1,40}");
    private static final Object LOCK = new Object();
    private static final SecureRandom RND = new SecureRandom();

    private static long cacheStamp = -1;                // load() 的缓存：文件没变就不重新解析
    private static JSONObject cacheObj;
    private static volatile long cleanedStamp = -1;     // 上次按哪一份 todos.json 清理过 marks.jsonl

    private Todos() { }

    static File todosFile(Context c) { return new File(StoryView.dir(c), FILE); }

    static File marksFile(Context c) { return new File(Store.dir(c, MARKS_DIR), MARKS_FILE); }

    /** 文件改过没有的记号（早上的提醒、小组件用来判断要不要重画）。 */
    static long stamp(Context c) {
        File t = todosFile(c), m = new File(new File(Store.root(c), MARKS_DIR), MARKS_FILE);
        return (t.isFile() ? t.lastModified() * 31 + t.length() : 0) * 17 + (m.isFile() ? m.lastModified() + m.length() : 0);
    }

    /** JSON 里写 null 的字段，optString 会读成字符串 "null"：这里统一当没写。 */
    static String str(JSONObject o, String k) {
        if (o == null || o.isNull(k)) return "";
        return o.optString(k, "");
    }

    // ---------------------------------------------------------------- 读 todos.json

    /** 电脑送来的单子；没有、读不出来、不是 schema 1 就返回 null（页面和通知照老样子用 latest.json 里的 todos）。返回的对象是缓存，别改它。 */
    static synchronized JSONObject load(Context c) {
        try {
            File f = todosFile(c);
            if (!f.isFile() || f.length() <= 2 || f.length() > MAX_TODOS_BYTES) { cacheStamp = -1; cacheObj = null; return null; }
            long st = f.lastModified() * 31 + f.length();
            if (st == cacheStamp && cacheObj != null) return cacheObj;
            JSONObject o = new JSONObject(readAll(f));
            if (o.optInt("schema", 0) != 1 || o.optJSONArray("items") == null) { cacheStamp = -1; cacheObj = null; return null; }
            cacheStamp = st;
            cacheObj = o;
            return o;
        } catch (Throwable t) {
            cacheStamp = -1;
            cacheObj = null;
            return null;
        }
    }

    private static String readAll(File f) throws IOException {
        try (FileInputStream in = new FileInputStream(f)) {
            ByteArrayOutputStream bo = new ByteArrayOutputStream((int) Math.max(64, f.length()));
            byte[] buf = new byte[16384];
            int n;
            while ((n = in.read(buf)) >= 0) bo.write(buf, 0, n);
            return new String(bo.toByteArray(), "UTF-8");
        }
    }

    private static Set<String> appliedSet(JSONObject todo) {
        Set<String> s = new HashSet<>();
        JSONArray a = todo == null ? null : todo.optJSONArray("marks_applied");
        if (a != null) for (int i = 0; i < a.length(); i++) s.add(a.optString(i, ""));
        return s;
    }

    /** 给「我的」页的一份：todos.json 加上还没被电脑应用的点击（marks）。页面自己按点击叠加显示。没有 todos.json 返回 null。 */
    static JSONObject forPage(Context c) {
        JSONObject t = load(c);
        if (t == null) return null;
        try {
            JSONObject o = new JSONObject();
            Iterator<String> it = t.keys();
            while (it.hasNext()) {
                String k = it.next();
                if (!"marks_applied".equals(k)) o.put(k, t.get(k));    // 浅拷贝：子数组是共用的，只读
            }
            JSONArray ms = new JSONArray();
            for (JSONObject m : pendingMarks(c, t)) ms.put(m);
            o.put("marks", ms);
            File f = todosFile(c);
            o.put("file_t", f.lastModified());                        // 这份单子是手机什么时候收到的（电脑多久没送了页面要提醒）
            return o;
        } catch (Throwable e) {
            return null;
        }
    }

    // ---------------------------------------------------------------- 点击

    static boolean validAction(String a) {
        return "done".equals(a) || "drop".equals(a) || "wait".equals(a) || "open".equals(a) || "undo".equals(a);
    }

    /** marks.jsonl 里读得懂的点击，按文件里的先后；同一个点击编号只算一次。 */
    static List<JSONObject> readMarks(Context c) {
        List<JSONObject> out = new ArrayList<>();
        try {
            File f = marksFile(c);
            if (!f.isFile() || f.length() > 4L * 1024 * 1024) return out;
            Set<String> seen = new HashSet<>();
            for (String line : readAll(f).split("\n")) {
                line = line.trim();
                if (line.isEmpty()) continue;
                try {
                    JSONObject m = new JSONObject(line);
                    String mk = str(m, "mark"), id = str(m, "id");
                    if (mk.isEmpty() || !ID_OK.matcher(id).matches() || !validAction(str(m, "action")) || !seen.add(mk)) continue;
                    out.add(m);
                } catch (Throwable ignored) { }     // 写到一半的行：跳过
            }
        } catch (Throwable ignored) { }
        return out;
    }

    /** 还没被电脑应用的点击（todo 是当前的 todos.json，可以是 null）。 */
    static List<JSONObject> pendingMarks(Context c, JSONObject todo) {
        Set<String> applied = appliedSet(todo);
        List<JSONObject> out = new ArrayList<>();
        for (JSONObject m : readMarks(c)) if (!applied.contains(str(m, "mark"))) out.add(m);
        return out;
    }

    /** 记一次点击。返回点击编号，记不下来返回 null。 */
    static String mark(Context c, String id, String action, String src) {
        List<String> r = markAll(c, Collections.singletonList(id), action, src);
        return r == null || r.isEmpty() ? null : r.get(0);
    }

    /** 一次记一批（「都办完了」）：整批一次写进去，要么都在要么都不在。返回写下的点击编号；动作不对或一条都写不下去返回 null。 */
    static List<String> markAll(final Context c, List<String> ids, String action, String src) {
        if (ids == null || !validAction(action)) return null;
        try {
            JSONObject todo = load(c);
            long now = System.currentTimeMillis();
            List<String> marks = new ArrayList<>();
            Set<String> seenIds = new HashSet<>();
            StringBuilder sb = new StringBuilder();
            for (String raw : ids) {
                String id = raw == null ? "" : raw.trim();
                if (!ID_OK.matcher(id).matches() || !seenIds.add(id)) continue;
                String mk;
                do { mk = "m-" + now + "-" + String.format(Locale.US, "%04x", RND.nextInt(0x10000)); } while (marks.contains(mk));
                JSONObject o = new JSONObject().put("mark", mk).put("id", id).put("action", action).put("at", now)
                        .put("text", textOf(todo, id)).put("src", src == null || src.isEmpty() ? "me" : src);
                sb.append(o.toString()).append('\n');
                marks.add(mk);
            }
            if (marks.isEmpty()) return null;
            final String lines = sb.toString();
            withLock(c, new Callable<Void>() {
                @Override public Void call() throws Exception {
                    File f = marksFile(c);
                    boolean needNl = false;
                    if (f.length() > 0) {        // 上一次没写完的半行：先换行，免得和这次的粘在一起
                        try (RandomAccessFile r = new RandomAccessFile(f, "r")) { r.seek(f.length() - 1); needNl = r.read() != '\n'; }
                    }
                    try (FileOutputStream w = new FileOutputStream(f, true)) {
                        w.write(((needNl ? "\n" : "") + lines).getBytes("UTF-8"));
                        w.getFD().sync();
                    }
                    return null;
                }
            });
            return marks;
        } catch (Throwable t) {
            Store.log(c, "待办点击没记下来 " + t);
            return null;
        }
    }

    private static String textOf(JSONObject todo, String id) {
        if (todo == null) return "";
        for (String k : new String[]{"items", "recent_closed"}) {
            JSONArray a = todo.optJSONArray(k);
            if (a == null) continue;
            for (int i = 0; i < a.length(); i++) {
                JSONObject it = a.optJSONObject(i);
                if (it != null && id.equals(str(it, "id"))) {
                    String t = str(it, "text");
                    return t.length() > 200 ? t.substring(0, 200) : t;
                }
            }
        }
        return "";
    }

    /** 点完以后让桌面小组件马上按新的件数重画。 */
    static void afterMark(Context c) {
        try { StoryWidget.refresh(c); } catch (Throwable ignored) { }
    }

    // ---------------------------------------------------------------- 清理

    /** 看到新的 todos.json 才清理：把它的 marks_applied 里有的点击从 marks.jsonl 里删掉，顺便丢掉留了 30 天还没人取的。 */
    static void cleanupIfChanged(Context c) {
        try {
            File f = todosFile(c);
            long st = f.isFile() ? f.lastModified() * 31 + f.length() : 0;
            if (st == cleanedStamp) return;
            cleanup(c);
            cleanedStamp = st;
        } catch (Throwable t) {
            Store.log(c, "待办点击清理失败 " + t);
        }
    }

    static void cleanup(final Context c) throws Exception {
        final Set<String> applied = appliedSet(load(c));
        final long oldest = System.currentTimeMillis() - MARK_KEEP_MS;
        final File f = marksFile(c);
        if (!f.isFile() || f.length() == 0) return;
        withLock(c, new Callable<Void>() {
            @Override public Void call() throws Exception {
                String[] lines = readAll(f).split("\n");
                StringBuilder keep = new StringBuilder();
                int total = 0, kept = 0;
                for (String line : lines) {
                    line = line.trim();
                    if (line.isEmpty()) continue;
                    total++;
                    boolean drop = true;                // 读不懂的行也丢掉：留着只会一直被跳过
                    try {
                        JSONObject m = new JSONObject(line);
                        drop = applied.contains(str(m, "mark")) || m.optLong("at", 0) < oldest || str(m, "mark").isEmpty();
                    } catch (Throwable ignored) { }
                    if (!drop) { keep.append(line).append('\n'); kept++; }
                }
                if (kept == total) return null;         // 没有要删的：不重写
                File tmp = new File(f.getPath() + ".tmp");
                try (FileOutputStream w = new FileOutputStream(tmp)) {
                    w.write(keep.toString().getBytes("UTF-8"));
                    w.getFD().sync();
                }
                if (!tmp.renameTo(f)) {                 // 改名不成就直接覆盖：这是在锁里，没有人在同时写
                    try (FileOutputStream w = new FileOutputStream(f)) { w.write(keep.toString().getBytes("UTF-8")); }
                    tmp.delete();
                }
                return null;
            }
        });
    }

    /** 同一个进程里靠 synchronized，两个进程之间靠文件锁。拿不到锁（3 秒）也照做：丢一行点击比卡住界面糟，但这几乎不会发生。 */
    private static <T> T withLock(Context c, Callable<T> job) throws Exception {
        synchronized (LOCK) {
            RandomAccessFile raf = null;
            FileChannel ch = null;
            FileLock lk = null;
            try {
                raf = new RandomAccessFile(new File(c.getFilesDir(), "todo.lock"), "rw");
                ch = raf.getChannel();
                long until = System.currentTimeMillis() + 3000;
                while (lk == null) {
                    try { lk = ch.tryLock(); } catch (Throwable e) { break; }
                    if (lk == null) {
                        if (System.currentTimeMillis() > until) break;
                        Thread.sleep(20);
                    }
                }
            } catch (Throwable ignored) { }
            try {
                return job.call();
            } finally {
                try { if (lk != null) lk.release(); } catch (Throwable ignored) { }
                try { if (ch != null) ch.close(); } catch (Throwable ignored) { }
                try { if (raf != null) raf.close(); } catch (Throwable ignored) { }
            }
        }
    }

    // ---------------------------------------------------------------- 叠加

    /**
     * 每件事按还没被电脑应用的点击算「现在是什么」：id → done / drop / wait / open / reopen，没点过的没有这一项。
     * 规则：同一件事的点击按先后入栈；undo 撤掉栈顶那一次（栈是空的就是撤销电脑那边已经关掉的，记成 reopen）；最后看栈顶。
     */
    static Map<String, String> effective(List<JSONObject> marks) {
        Map<String, ArrayList<String>> st = new LinkedHashMap<>();
        for (JSONObject m : marks) {
            String id = str(m, "id"), a = str(m, "action");
            ArrayList<String> s = st.get(id);
            if (s == null) { s = new ArrayList<>(); st.put(id, s); }
            if ("undo".equals(a)) {
                if (s.isEmpty()) s.add("reopen");
                else if (!"reopen".equals(s.get(s.size() - 1))) s.remove(s.size() - 1);
            } else {
                s.add(a);
            }
        }
        Map<String, String> out = new LinkedHashMap<>();
        for (Map.Entry<String, ArrayList<String>> e : st.entrySet()) {
            ArrayList<String> s = e.getValue();
            if (!s.isEmpty()) out.put(e.getKey(), s.get(s.size() - 1));
        }
        return out;
    }

    /** 叠加以后各栏的事（只给通知和小组件用；页面自己画）。 */
    static final class View {
        final List<JSONObject> open = new ArrayList<>(), maybe = new ArrayList<>(), waiting = new ArrayList<>(), ai = new ArrayList<>();
    }

    static View view(Context c, JSONObject todo) {
        View v = new View();
        Map<String, String> eff = effective(pendingMarks(c, todo));
        JSONArray items = todo.optJSONArray("items");
        for (int i = 0; items != null && i < items.length(); i++) {
            JSONObject it = items.optJSONObject(i);
            if (it == null || str(it, "text").trim().isEmpty()) continue;
            String st = str(it, "state").isEmpty() ? "open" : str(it, "state");
            String a = eff.get(str(it, "id"));
            if ("done".equals(a) || "drop".equals(a)) continue;
            if ("wait".equals(a)) st = "waiting";
            else if ("open".equals(a)) st = "open";
            add(v, st, it);
        }
        JSONArray rc = todo.optJSONArray("recent_closed");        // 撤销了电脑那边已经关掉的事：回到电脑说的那一栏（back，老电脑端没有就是「还要做」）
        for (int i = 0; rc != null && i < rc.length(); i++) {
            JSONObject it = rc.optJSONObject(i);
            if (it == null || str(it, "text").trim().isEmpty()) continue;
            String a = eff.get(str(it, "id"));
            if ("reopen".equals(a)) add(v, str(it, "back").isEmpty() ? "open" : str(it, "back"), it);
            else if ("open".equals(a)) add(v, "open", it);
            else if ("wait".equals(a)) add(v, "waiting", it);
        }
        sortOpen(v.open);
        return v;
    }

    private static void add(View v, String state, JSONObject it) {
        if ("open".equals(state)) v.open.add(it);
        else if ("maybe".equals(state)) v.maybe.add(it);
        else if ("waiting".equals(state)) v.waiting.add(it);
        else if ("ai".equals(state)) v.ai.add(it);
    }

    /** 还要做的：期限近的在前（没写期限的排后面），期限一样的新记的在前。 */
    static void sortOpen(List<JSONObject> list) {
        Collections.sort(list, new Comparator<JSONObject>() {
            @Override public int compare(JSONObject a, JSONObject b) {
                String da = str(a, "due"), db = str(b, "due");
                boolean ea = da.isEmpty(), eb = db.isEmpty();
                if (ea != eb) return ea ? 1 : -1;
                if (!ea) { int r = da.compareTo(db); if (r != 0) return r; }
                return str(b, "day").compareTo(str(a, "day"));
            }
        });
    }

    /** 小组件和通知标题要的件数：只数还要做的。没有 todos.json（老电脑端）返回 -1，调用方走老办法。 */
    static int openCount(Context c) {
        JSONObject t = load(c);
        return t == null ? -1 : view(c, t).open.size();
    }

    // ---------------------------------------------------------------- 日期

    /** 「2026-12-06」离现在（本地日期）差几天：今天是 0，过去是正数、将来是负数；看不懂返回 Integer.MIN_VALUE。 */
    static int daysAgo(String day, long now) {
        try {
            if (day == null || day.length() < 10) return Integer.MIN_VALUE;
            Date d = new SimpleDateFormat("yyyy-MM-dd", Locale.US).parse(day.substring(0, 10));
            Calendar a = Calendar.getInstance(), b = Calendar.getInstance();
            a.setTime(d);
            b.setTimeInMillis(now);
            for (Calendar x : new Calendar[]{a, b}) { x.set(Calendar.HOUR_OF_DAY, 12); x.set(Calendar.MINUTE, 0); x.set(Calendar.SECOND, 0); x.set(Calendar.MILLISECOND, 0); }
            return (int) Math.round((b.getTimeInMillis() - a.getTimeInMillis()) / 86_400_000.0);
        } catch (Throwable t) {
            return Integer.MIN_VALUE;
        }
    }

    /** 期限怎么说：已过期 2 天 / 今天到期 / 明天到期 / 12月8日到期；没写期限返回空串。 */
    static String dueWord(String due, long now) {
        int d = daysAgo(due, now);
        if (d == Integer.MIN_VALUE) return "";
        if (d > 0) return "已过期 " + d + " 天";
        if (d == 0) return "今天到期";
        if (d == -1) return "明天到期";
        try { return Integer.parseInt(due.substring(5, 7)) + "月" + Integer.parseInt(due.substring(8, 10)) + "日到期"; } catch (Throwable t) { return ""; }
    }
}
