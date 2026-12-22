package app.dailypilot.companion;

import android.content.Context;
import android.os.Build;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.BufferedInputStream;
import java.io.BufferedReader;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.net.URLDecoder;
import java.security.MessageDigest;
import java.util.HashMap;
import java.util.Locale;
import java.util.Map;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * 局域网 / Tailscale 免 ADB 安全无线桥接服务（Android 8.0+ 全兼容，零第三方依赖）。
 *
 * 安全边界：
 * 1. 只有配置了长度 >= 16 的 `bridge_token` 时才会启动（默认不开启、不开端口）；
 * 2. 只接受私网 / Tailscale / 本机来源 IP（10/8、172.16/12、192.168/16、100.64/10、127/8），公网来源直接断开；
 * 3. 每个请求强制校验 `X-DailyPilot-Token`（也认旧名 `X-Bridge-Token`），常量时间比较；
 * 4. 文件读取严格限制在伴侣 App 自己的 `files/` 目录内（防路径穿越）。
 */
final class PcBridge {
    static final int DEFAULT_PORT = 18765;
    private static final int MAX_BODY = 256 * 1024;

    private static volatile ServerSocket server;
    private static volatile Thread acceptThread;
    private static volatile ExecutorService pool;
    private static volatile String activeToken = "";
    private static volatile int activePort = 0;

    static synchronized void sync(Context ctx) {
        if (ctx == null) return;
        Context app = ctx.getApplicationContext() != null ? ctx.getApplicationContext() : ctx;
        JSONObject cfg = ConfigWatch.readConfig(app);
        String tok = cfg == null ? "" : cfg.optString("bridge_token", "").trim();
        int port = cfg == null ? DEFAULT_PORT : cfg.optInt("bridge_port", DEFAULT_PORT);
        if (port < 1024 || port > 65535) port = DEFAULT_PORT;

        if (tok.length() < 16) {
            if (server != null) {
                Store.log(app, "PcBridge 未配置有效 bridge_token，停止无线桥接");
                stop();
            }
            return;
        }
        if (server != null && !server.isClosed() && tok.equals(activeToken) && port == activePort) {
            return;
        }
        stop();
        try {
            ServerSocket ss = new ServerSocket(port);
            ss.setReuseAddress(true);
            server = ss;
            activeToken = tok;
            activePort = port;
            pool = Executors.newCachedThreadPool();
            final ServerSocket bound = ss;
            final Context c = app;
            acceptThread = new Thread(() -> acceptLoop(c, bound), "dp-bridge");
            acceptThread.setDaemon(true);
            acceptThread.start();
            Store.log(app, "PcBridge 免 ADB 无线桥接已启动 port=" + port);
        } catch (Throwable t) {
            Store.log(app, "PcBridge 启动失败 port=" + port + " " + t);
            stop();
        }
    }

    static synchronized void stop() {
        ServerSocket ss = server;
        server = null;
        activePort = 0;
        activeToken = "";
        if (ss != null) { try { ss.close(); } catch (Throwable ignored) { } }
        ExecutorService ex = pool;
        pool = null;
        if (ex != null) { try { ex.shutdownNow(); } catch (Throwable ignored) { } }
        acceptThread = null;
    }

    static boolean isRunning() { return server != null && !server.isClosed(); }

    static int port() { return activePort; }

    private static void acceptLoop(final Context ctx, final ServerSocket ss) {
        while (!ss.isClosed() && server == ss) {
            try {
                final Socket s = ss.accept();
                ExecutorService ex = pool;
                if (ex != null && !ex.isShutdown()) {
                    ex.execute(() -> handleClient(ctx, s));
                } else {
                    try { s.close(); } catch (Throwable ignored) { }
                }
            } catch (Throwable t) {
                if (ss.isClosed()) break;
                try { Thread.sleep(1000); } catch (InterruptedException e) { break; }   // 比如句柄用完了：立刻再试只会占满一个核
            }
        }
    }

    static boolean isPrivateOrTailscale(InetAddress addr) {
        if (addr == null) return false;
        if (addr.isLoopbackAddress() || addr.isSiteLocalAddress() || addr.isLinkLocalAddress()) return true;
        byte[] b = addr.getAddress();
        if (b != null && b.length == 4) {
            int b0 = b[0] & 0xFF, b1 = b[1] & 0xFF;
            if (b0 == 100 && b1 >= 64 && b1 <= 127) return true;   // Tailscale CGNAT 100.64.0.0/10
            if (b0 == 10 || b0 == 127) return true;
            if (b0 == 192 && b1 == 168) return true;
            if (b0 == 172 && b1 >= 16 && b1 <= 31) return true;
        }
        return false;
    }

    private static void handleClient(Context ctx, Socket s) {
        try {
            s.setSoTimeout(15_000);
            if (!isPrivateOrTailscale(s.getInetAddress())) {
                s.close();
                return;
            }
            BufferedInputStream bis = new BufferedInputStream(s.getInputStream());
            OutputStream out = s.getOutputStream();

            // Read HTTP request line & headers
            ByteArrayOutputStream headBuf = new ByteArrayOutputStream();
            int prev = -1, cur, crlf = 0;
            while ((cur = bis.read()) != -1) {
                headBuf.write(cur);
                if (headBuf.size() > 16384) { sendJson(out, 413, err("header too large")); return; }
                if (prev == '\r' && cur == '\n') {
                    crlf++;
                    if (crlf == 2) break;
                } else if (cur != '\r') {
                    crlf = 0;
                }
                prev = cur;
            }
            String headStr = new String(headBuf.toByteArray(), "UTF-8");
            String[] lines = headStr.split("\r\n");
            if (lines.length == 0) return;
            String[] req = lines[0].split(" ");
            if (req.length < 2) { sendJson(out, 400, err("bad request")); return; }
            String httpMethod = req[0].toUpperCase(Locale.US);
            String fullPath = req[1];

            Map<String, String> headers = new HashMap<>();
            for (int i = 1; i < lines.length; i++) {
                int idx = lines[i].indexOf(':');
                if (idx > 0) headers.put(lines[i].substring(0, idx).trim().toLowerCase(Locale.US), lines[i].substring(idx + 1).trim());
            }

            // Constant-time token verification
            String tok = headers.get("x-dailypilot-token");
            if (tok == null || tok.isEmpty()) tok = headers.get("x-bridge-token");   // 旧版电脑端脚本用的名字
            String expected = activeToken;
            if (tok == null || expected.isEmpty() || !MessageDigest.isEqual(tok.getBytes("UTF-8"), expected.getBytes("UTF-8"))) {
                sendJson(out, 403, err("unauthorized"));
                return;
            }

            String path = fullPath;
            Map<String, String> q = new HashMap<>();
            int qi = fullPath.indexOf('?');
            if (qi >= 0) {
                path = fullPath.substring(0, qi);
                for (String kv : fullPath.substring(qi + 1).split("&")) {
                    int eq = kv.indexOf('=');
                    if (eq > 0) q.put(URLDecoder.decode(kv.substring(0, eq), "UTF-8"), URLDecoder.decode(kv.substring(eq + 1), "UTF-8"));
                }
            }

            long contentLen = 0;
            try { if (headers.containsKey("content-length")) contentLen = Long.parseLong(headers.get("content-length")); } catch (Exception ignored) { }

            // Binary streaming route for wireless OTA APK self-update (token + private IP already verified above)
            if ("POST".equals(httpMethod) && "/update/upload".equals(path)) {
                handleApkUpload(ctx, bis, contentLen, out);
                return;
            }

            // Binary streaming route: the PC sends one file of the rendered comic (html / picture) into files/story/
            if ("POST".equals(httpMethod) && "/story/put".equals(path)) {
                handleStoryPut(ctx, bis, contentLen, q.get("path"), out);
                return;
            }

            if (contentLen > MAX_BODY) { sendJson(out, 413, err("body too large")); return; }
            byte[] bodyBytes = new byte[(int) Math.max(0, contentLen)];
            int read = 0;
            while (read < bodyBytes.length) {
                int r = bis.read(bodyBytes, read, bodyBytes.length - read);
                if (r < 0) break;
                read += r;
            }
            String bodyStr = read > 0 ? new String(bodyBytes, 0, read, "UTF-8") : "";

            dispatchRoute(ctx, httpMethod, path, q, bodyStr, out);
        } catch (Throwable ignored) {
        } finally {
            try { s.close(); } catch (Throwable ignored) { }
        }
    }

    private static void dispatchRoute(Context ctx, String httpMethod, String path, Map<String, String> q, String bodyStr, OutputStream out) throws Exception {
        switch (path) {
            case "/ping": {
                JSONObject o = new JSONObject()
                        .put("ok", true)
                        .put("bridge", true)
                        .put("port", activePort)
                        .put("device", Build.MANUFACTURER + " " + Build.MODEL)
                        .put("android", Build.VERSION.RELEASE)
                        .put("sdk", Build.VERSION.SDK_INT)
                        .put("a11y_ready", PilotA11y.isReady())
                        .put("rec", Report.recBrief(Rec.status(ctx)));
                sendJson(out, 200, o);
                return;
            }
            case "/ctl": {
                String method = q.get("method");
                String arg = q.get("arg");
                if ("POST".equals(httpMethod) && !bodyStr.isEmpty()) {
                    JSONObject b = new JSONObject(bodyStr);
                    if (method == null || method.isEmpty()) method = b.optString("method", "");
                    if (arg == null && b.has("arg")) arg = b.isNull("arg") ? null : b.optString("arg", "");
                }
                if (method == null || method.isEmpty()) { sendJson(out, 400, err("missing method")); return; }
                JSONObject res = Ctl.dispatch(ctx, method, arg);
                sendJson(out, 200, res);
                return;
            }
            case "/story/list": {
                // 手机里现在有哪些连环画文件（路径相对 story/），电脑据此只送变了的
                sendJson(out, 200, storyList(ctx));
                return;
            }
            case "/story/done": {
                // 一批文件送完：记下最新一天，按需删掉电脑那边已经没有的旧文件，再发一条「画好了」的通知
                if (!"POST".equals(httpMethod)) { sendJson(out, 405, err("post required")); return; }
                JSONObject b = bodyStr.isEmpty() ? new JSONObject() : new JSONObject(bodyStr);
                sendJson(out, 200, storyDone(ctx, b));
                return;
            }
            case "/write-meta": {
                // 旧版电脑端脚本回写「已确认拉取」清单用的接口，只许写这两个固定文件
                if (!"POST".equals(httpMethod)) { sendJson(out, 405, err("post required")); return; }
                JSONObject b = bodyStr.isEmpty() ? new JSONObject() : new JSONObject(bodyStr);
                String rel = b.optString("path", "").trim();
                if (!"confirmed/app_pull.txt".equals(rel) && !"mac_seen.json".equals(rel)) {
                    sendJson(out, 403, err("meta path not allowed: " + rel));
                    return;
                }
                File f = resolveSafeFile(ctx, rel);
                if (f == null) { sendJson(out, 400, err("bad path")); return; }
                byte[] data = b.optString("content", "").getBytes("UTF-8");
                writeAtomic(f, data);
                sendJson(out, 200, new JSONObject().put("ok", true).put("path", rel).put("bytes", data.length));
                return;
            }
            case "/files": {
                String rel = q.get("dir");
                JSONObject res = listFilesRecursive(ctx, rel == null ? "" : rel);
                sendJson(out, 200, res);
                return;
            }
            case "/file": {
                String rel = q.get("path");
                if (rel == null || rel.isEmpty()) { sendJson(out, 400, err("missing path")); return; }
                File f = resolveSafeFile(ctx, rel);
                if (f == null || !f.isFile()) { sendJson(out, 404, err("not found")); return; }
                long offset = 0;   // 断点续传：大文件传到一半断了，电脑从已收到的位置接着要
                try { if (q.containsKey("offset")) offset = Math.max(0L, Long.parseLong(q.get("offset"))); } catch (Exception ignored) { }
                sendFile(out, f, offset);
                return;
            }
            case "/a11y/look": {
                JSONObject b = bodyStr.isEmpty() ? new JSONObject() : new JSONObject(bodyStr);
                boolean shot = b.optBoolean("screenshot", true);
                sendJson(out, 200, PilotA11y.look(ctx, shot));
                return;
            }
            case "/a11y/tap": {
                JSONObject b = bodyStr.isEmpty() ? new JSONObject() : new JSONObject(bodyStr);
                if (b.has("text") && !b.optString("text", "").isEmpty()) {
                    sendJson(out, 200, PilotA11y.tapText(b.optString("text")));
                } else {
                    sendJson(out, 200, PilotA11y.tap(b.optInt("x", 0), b.optInt("y", 0)));
                }
                return;
            }
            case "/a11y/long-press": {
                JSONObject b = bodyStr.isEmpty() ? new JSONObject() : new JSONObject(bodyStr);
                sendJson(out, 200, PilotA11y.longPress(b.optInt("x", 0), b.optInt("y", 0), b.optInt("ms", 800)));
                return;
            }
            case "/a11y/swipe": {
                JSONObject b = bodyStr.isEmpty() ? new JSONObject() : new JSONObject(bodyStr);
                sendJson(out, 200, PilotA11y.swipe(b.optInt("x1"), b.optInt("y1"), b.optInt("x2"), b.optInt("y2"), b.optInt("ms", 300)));
                return;
            }
            case "/a11y/type": {
                JSONObject b = bodyStr.isEmpty() ? new JSONObject() : new JSONObject(bodyStr);
                sendJson(out, 200, PilotA11y.typeText(ctx, b.optString("text", "")));
                return;
            }
            case "/a11y/key": {
                JSONObject b = bodyStr.isEmpty() ? new JSONObject() : new JSONObject(bodyStr);
                sendJson(out, 200, PilotA11y.pressKey(b.optString("key", "")));
                return;
            }
            case "/pc/pair": {
                if (!"POST".equals(httpMethod)) { sendJson(out, 405, err("post required")); return; }
                JSONObject b = bodyStr.isEmpty() ? new JSONObject() : new JSONObject(bodyStr);
                sendJson(out, 200, PcHosts.upsertFromPair(ctx, b));
                return;
            }
            case "/pc/list": {
                sendJson(out, 200, new JSONObject()
                        .put("ok", true)
                        .put("hosts", PcHosts.listForUi(ctx))
                        .put("prefs", PcHosts.prefs(ctx)));
                return;
            }
            case "/app/open": {
                JSONObject b = bodyStr.isEmpty() ? new JSONObject() : new JSONObject(bodyStr);
                String pkg = b.optString("package", "").trim();
                String url = b.optString("url", "").trim();
                sendJson(out, 200, openAppOrUrl(ctx, pkg, url));
                return;
            }
            case "/app/list": {
                String kw = q.get("query");
                sendJson(out, 200, listLaunchableApps(ctx, kw == null ? "" : kw));
                return;
            }
            case "/call_rec/list": {
                sendJson(out, 200, listSystemCallRecs());
                return;
            }
            case "/call_rec/file": {
                String src = q.get("src");
                String name = q.get("name");
                File f = resolveSystemCallRecFile(src, name);
                if (f == null || !f.isFile()) { sendJson(out, 404, err("call rec not found")); return; }
                sendFile(out, f);
                return;
            }
            default:
                sendJson(out, 404, err("unknown route: " + path));
        }
    }

    private static final String[][] SYSTEM_CALL_REC_DIRS = {
            {"call", "/sdcard/MIUI/sound_recorder/call_rec"},
            {"app_call", "/sdcard/MIUI/sound_recorder/app_rec"},
            {"call_hw", "/sdcard/Sounds/CallRecord"},
            {"call_std", "/sdcard/Recordings/Call"},
            {"call_oppo", "/sdcard/Music/Recordings/Call Recordings"},
            {"call_oppo2", "/sdcard/Recordings/Call Recordings"},
            {"app_call_oppo", "/sdcard/Music/Recordings/App Recordings"},
            {"call_vivo", "/sdcard/Record/Call"},
            {"app_call_vivo", "/sdcard/Record/AppCall"},
            {"call_sam", "/sdcard/Call"},
    };

    private static boolean isAudioFileName(String name) {
        String low = name.toLowerCase(Locale.US);
        return low.endsWith(".mp3") || low.endsWith(".m4a") || low.endsWith(".wav")
                || low.endsWith(".aac") || low.endsWith(".amr") || low.endsWith(".opus") || low.endsWith(".ogg");
    }

    private static JSONObject listSystemCallRecs() throws Exception {
        JSONArray arr = new JSONArray();
        for (String[] pair : SYSTEM_CALL_REC_DIRS) {
            File d = new File(pair[1]);
            if (!d.isDirectory()) continue;
            File[] fs = d.listFiles();
            if (fs == null) continue;
            java.util.Arrays.sort(fs, (a, b) -> Long.compare(b.lastModified(), a.lastModified()));
            int count = 0;
            for (File f : fs) {
                if (!f.isFile() || !isAudioFileName(f.getName()) || f.length() < 1024) continue;
                arr.put(new JSONObject().put("src", pair[0]).put("name", f.getName()).put("size", f.length()).put("mtime", f.lastModified()));
                count++;
                if (count >= 60 || arr.length() >= 300) break;
            }
        }
        return new JSONObject().put("ok", true).put("entries", arr);
    }

    private static File resolveSystemCallRecFile(String src, String name) throws Exception {
        if (src == null || name == null || name.isEmpty() || name.contains("/") || name.contains("\\") || name.contains("..")) return null;
        if (!isAudioFileName(name)) return null;
        for (String[] pair : SYSTEM_CALL_REC_DIRS) {
            if (pair[0].equals(src)) {
                File dir = new File(pair[1]).getCanonicalFile();
                File f = new File(dir, name).getCanonicalFile();
                if (f.getParentFile() != null && f.getParentFile().equals(dir) && f.isFile()) return f;
                return null;
            }
        }
        return null;
    }

    private static void handleApkUpload(Context ctx, BufferedInputStream bis, long contentLen, OutputStream out) throws Exception {
        long maxApk = 80L * 1024 * 1024;
        if (contentLen <= 1024 || contentLen > maxApk) {
            sendJson(out, 400, err("APK 大小不合法：" + contentLen));
            return;
        }
        File updDir = Store.dir(ctx, Updater.DIR);
        File tmp = new File(updDir, "daily-pilot-update.apk.part");
        File dst = new File(updDir, "daily-pilot-update.apk");
        long written = 0;
        byte[] buf = new byte[32768];
        try (java.io.FileOutputStream fos = new java.io.FileOutputStream(tmp)) {
            while (written < contentLen) {
                int want = (int) Math.min(buf.length, contentLen - written);
                int r = bis.read(buf, 0, want);
                if (r < 0) break;
                fos.write(buf, 0, r);
                written += r;
            }
        }
        if (written != contentLen) {
            try { tmp.delete(); } catch (Throwable ignored) { }
            sendJson(out, 400, err("APK 传输不完整：" + written + "/" + contentLen));
            return;
        }
        if (dst.exists()) dst.delete();
        if (!tmp.renameTo(dst)) {
            try { tmp.delete(); } catch (Throwable ignored) { }
            sendJson(out, 500, err("无法保存更新 APK"));
            return;
        }
        Store.log(ctx, "PcBridge 收到无线推送 APK (" + written + " bytes)，触发 Updater 自更新");
        JSONObject res = Updater.install(ctx, dst.getName());
        sendJson(out, 200, res);
    }

    private static void writeAtomic(File f, byte[] data) throws Exception {
        File parent = f.getParentFile();
        if (parent != null && !parent.exists()) parent.mkdirs();
        File tmp = new File(parent, f.getName() + ".tmp");
        try (java.io.FileOutputStream fos = new java.io.FileOutputStream(tmp)) { fos.write(data); }
        if (!tmp.renameTo(f)) {
            try (java.io.FileOutputStream fos = new java.io.FileOutputStream(f)) { fos.write(data); }
            tmp.delete();
        }
    }

    /** story/ 里允许出现的文件：网页、插画、清单。别的一律不收。 */
    private static boolean storyNameOk(String rel) {
        if (rel == null || rel.isEmpty() || rel.length() > 200) return false;
        String low = rel.toLowerCase(Locale.US);
        return low.endsWith(".html") || low.endsWith(".webp") || low.endsWith(".png") || low.endsWith(".jpg") || low.endsWith(".json") || low.endsWith(".css") || low.endsWith(".js") || low.endsWith(".woff2");
    }

    private static void handleStoryPut(Context ctx, BufferedInputStream bis, long contentLen, String rel, OutputStream out) throws Exception {
        long max = 12L * 1024 * 1024;
        if (contentLen < 0 || contentLen > max) { sendJson(out, 400, err("文件大小不合法：" + contentLen)); return; }
        File dst = storyNameOk(rel) ? resolveSafeFile(ctx, StoryView.DIR + "/" + rel) : null;
        if (dst == null) { sendJson(out, 400, err("bad story path: " + rel)); return; }
        File parent = dst.getParentFile();
        if (parent != null && !parent.exists()) parent.mkdirs();
        File tmp = new File(parent, dst.getName() + ".part");
        long written = 0;
        byte[] buf = new byte[32768];
        try (java.io.FileOutputStream fos = new java.io.FileOutputStream(tmp)) {
            while (written < contentLen) {
                int r = bis.read(buf, 0, (int) Math.min(buf.length, contentLen - written));
                if (r < 0) break;
                fos.write(buf, 0, r);
                written += r;
            }
        }
        if (written != contentLen) {
            tmp.delete();
            sendJson(out, 400, err("传输不完整：" + written + "/" + contentLen));
            return;
        }
        if (dst.exists()) dst.delete();
        if (!tmp.renameTo(dst)) { tmp.delete(); sendJson(out, 500, err("无法保存 " + rel)); return; }
        if (Todos.FILE.equals(rel)) {                    // 新的待办单到了：清掉电脑已应用的点击和已取走的「说一句」，桌面小组件按新件数重画
            Todos.cleanupIfChanged(ctx);
            Said.cleanup(ctx);
            StoryWidget.refresh(ctx);
        }
        sendJson(out, 200, new JSONObject().put("ok", true).put("path", rel).put("bytes", written));
    }

    private static JSONObject storyDone(Context ctx, JSONObject b) throws Exception {
        File root = StoryView.dir(ctx);
        if (!root.exists()) root.mkdirs();
        int removed = 0;
        JSONArray remove = b.optJSONArray("remove");   // 电脑那边已经没有的旧文件，点名删掉
        if (remove != null) {
            for (int i = 0; i < remove.length() && i < 20000; i++) {
                String rel = remove.optString(i, "");
                File f = storyNameOk(rel) ? resolveSafeFile(ctx, StoryView.DIR + "/" + rel) : null;
                if (f != null && f.isFile() && f.delete()) removed++;
            }
        }
        JSONArray keep = b.optJSONArray("keep");
        if (keep != null && keep.length() > 0) {
            java.util.Set<String> want = new java.util.HashSet<>();
            for (int i = 0; i < keep.length(); i++) want.add(keep.optString(i, ""));
            want.add("latest.json");
            want.add(Todos.FILE);                        // 待办单（todos.json）不属于连环画文件，电脑的清单里没有它也不能删
            removed = pruneStory(root, root.getCanonicalPath(), want, 0);
        }
        String day = b.optString("latest", "");
        String title = b.optString("title", "");
        JSONObject info = new JSONObject().put("latest", day).put("title", title).put("updated", System.currentTimeMillis())
                .put("taste", b.optString("taste", ""));   // 这位用户连环画的口味；「我的」页据此选皮肤
        if (b.optBoolean("demo", false)) info.put("demo", true);   // 这是示例内容，不是用户自己的日子
        // 还没做完的事（电脑整理时记下的）。新版电脑端另送完整的 todos.json，「我的」页读那一份；这里是给读不到它时用的老单子，
        // 不再只留 12 条。但 latest.json 超过 64KB 就读不出来了（StoryView.latestInfo），所以最多留 100 条；总件数在 todos_open 里。
        JSONArray todos = b.optJSONArray("todos");
        if (todos != null) {
            JSONArray keepTodos = new JSONArray();
            for (int i = 0; i < todos.length() && keepTodos.length() < 100; i++) {
                JSONObject t = todos.optJSONObject(i);
                String text = t == null ? "" : t.optString("text", "").trim();
                if (text.isEmpty()) continue;
                if (text.length() > 120) text = text.substring(0, 120);
                keepTodos.put(new JSONObject().put("text", text).put("day", t.optString("day", "")).put("age_days", t.optInt("age_days", 0)));
            }
            info.put("todos", keepTodos).put("todos_open", Math.max(keepTodos.length(), b.optInt("todos_open", 0)));
        }
        JSONObject week = b.optJSONObject("week");      // 最新一篇「这一周」回顾：{href, range, days, complete, tag}
        boolean weekDone = false;
        if (week != null) {
            String href = week.optString("href", "");
            if (href.startsWith("week/") && storyNameOk(href) && resolveSafeFile(ctx, StoryView.DIR + "/" + href) != null) {
                String tag = week.optString("tag", "").trim();       // 一句话的结论：「先苦后甜的一周」
                if (tag.length() > 24) tag = tag.substring(0, 24);
                info.put("week", new JSONObject().put("href", href).put("range", week.optString("range", ""))
                        .put("days", week.optInt("days", 0)).put("complete", week.optBoolean("complete", false)).put("tag", tag));
                weekDone = week.optBoolean("complete", false);
            }
        }
        // 两张图在 story/ 里的位置：今天最要紧的那一幕（「画好了」的通知里带上）、主角的小头像（早上的提醒用）
        String hero = b.optString("hero", ""), avatar = b.optString("avatar", "");
        if (hero.startsWith("assets/") && storyNameOk(hero) && !hero.contains("..")) info.put("hero", hero); else hero = "";
        if (avatar.startsWith("assets/") && storyNameOk(avatar) && !avatar.contains("..")) info.put("avatar", avatar);
        JSONObject nums = b.optJSONObject("numbers");   // 「我的」页开头的三个数：连着记了几天、这周几个片段、勾掉了几件事
        if (nums != null) {
            info.put("numbers", new JSONObject().put("streak", Math.max(0, nums.optInt("streak", 0))).put("days", Math.max(0, nums.optInt("days", 0)))
                    .put("week_panels", Math.max(0, nums.optInt("week_panels", 0))).put("done", Math.max(0, nums.optInt("done", 0))));
        }
        writeAtomic(new File(root, "latest.json"), info.toString().getBytes("UTF-8"));
        Todos.cleanupIfChanged(ctx);                     // 电脑已经应用的点击，从手机的点击记录里拿掉
        Said.cleanup(ctx);                               // 电脑已经取走的「说一句」也拿掉
        StoryWidget.refresh(ctx);                        // 桌面上放了小组件的话，马上换成这一篇
        boolean notified = false;
        if (b.optBoolean("notify", false) && !day.isEmpty()) {
            String when = dayWord(day);                  // 今天 / 昨天 / 12月3日：夜里才整理、补画落下的日子时，画的不是今天
            String line = title.isEmpty() ? "点开看看" + ("今天".equals(when) ? "今天" : "那天") + "都发生了什么" : "《" + title + "》点开看看";
            if (weekDone) line += "；这一周的回顾也做好了";
            notified = Notifs.story(ctx, when + "的连环画画好了", line, Notifs.storyPicture(ctx, hero, 1024));
        }
        Store.log(ctx, "PcBridge 收到连环画 " + day + (removed > 0 ? "，清掉旧文件 " + removed + " 个" : ""));
        return new JSONObject().put("ok", true).put("latest", day).put("removed", removed).put("notified", notified);
    }

    /** 通知里怎么称呼刚画好的那一天：今天、昨天，再早就写「12月3日」。日期看不懂时按今天说。 */
    static String dayWord(String day) {
        try {
            java.text.SimpleDateFormat f = new java.text.SimpleDateFormat("yyyy-MM-dd", java.util.Locale.US);
            java.util.Calendar c = java.util.Calendar.getInstance();
            if (day.equals(f.format(c.getTime()))) return "今天";
            c.add(java.util.Calendar.DAY_OF_MONTH, -1);
            if (day.equals(f.format(c.getTime()))) return "昨天";
            return Integer.parseInt(day.substring(5, 7)) + "月" + Integer.parseInt(day.substring(8, 10)) + "日";
        } catch (Throwable t) {
            return "今天";
        }
    }

    private static JSONObject storyList(Context ctx) throws Exception {
        File root = StoryView.dir(ctx);
        JSONArray arr = new JSONArray();
        if (root.isDirectory()) walkStory(root, root.getCanonicalPath(), arr, 0);
        return new JSONObject().put("ok", true).put("count", arr.length()).put("entries", arr);
    }

    private static void walkStory(File dir, String base, JSONArray out, int depth) throws Exception {
        if (depth > 5 || out.length() >= 20000) return;
        File[] fs = dir.listFiles();
        if (fs == null) return;
        for (File f : fs) {
            if (f.isDirectory()) { walkStory(f, base, out, depth + 1); continue; }
            String cp = f.getCanonicalPath();
            if (!cp.startsWith(base + File.separator)) continue;
            String rel = cp.substring(base.length() + 1).replace(File.separatorChar, '/');
            out.put(new JSONObject().put("path", rel).put("size", f.length()).put("mtime", f.lastModified()));
            if (out.length() >= 20000) return;
        }
    }

    private static int pruneStory(File dir, String base, java.util.Set<String> keep, int depth) throws Exception {
        int n = 0;
        File[] fs = dir.listFiles();
        if (fs == null || depth > 4) return 0;
        for (File f : fs) {
            if (f.isDirectory()) { n += pruneStory(f, base, keep, depth + 1); continue; }
            String cp = f.getCanonicalPath();
            if (!cp.startsWith(base + File.separator)) continue;
            String rel = cp.substring(base.length() + 1).replace(File.separatorChar, '/');
            if (!keep.contains(rel) && f.delete()) n++;
        }
        return n;
    }

    private static JSONObject openAppOrUrl(Context ctx, String pkg, String url) throws Exception {
        android.content.Intent intent = null;
        if (url != null && !url.isEmpty()) {
            intent = new android.content.Intent(android.content.Intent.ACTION_VIEW, android.net.Uri.parse(url));
        } else if (pkg != null && !pkg.isEmpty()) {
            intent = ctx.getPackageManager().getLaunchIntentForPackage(pkg);
        }
        if (intent == null) {
            return err("无法打开目标应用或链接：" + (pkg.isEmpty() ? url : pkg));
        }
        intent.addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK);
        ctx.startActivity(intent);
        return new JSONObject().put("ok", true).put("transport", "companion_bridge").put("package", pkg).put("url", url);
    }

    private static JSONObject listLaunchableApps(Context ctx, String query) throws Exception {
        android.content.pm.PackageManager pm = ctx.getPackageManager();
        android.content.Intent mainIntent = new android.content.Intent(android.content.Intent.ACTION_MAIN, null);
        mainIntent.addCategory(android.content.Intent.CATEGORY_LAUNCHER);
        java.util.List<android.content.pm.ResolveInfo> infos = pm.queryIntentActivities(mainIntent, 0);
        String low = query == null ? "" : query.trim().toLowerCase(Locale.ROOT);
        JSONArray arr = new JSONArray();
        java.util.Set<String> seen = new java.util.HashSet<>();
        for (android.content.pm.ResolveInfo ri : infos) {
            if (ri == null || ri.activityInfo == null) continue;
            String pkg = ri.activityInfo.packageName;
            if (pkg == null || seen.contains(pkg)) continue;
            String label = String.valueOf(ri.loadLabel(pm));
            if (!low.isEmpty() && !pkg.toLowerCase(Locale.ROOT).contains(low) && !label.toLowerCase(Locale.ROOT).contains(low)) continue;
            seen.add(pkg);
            arr.put(new JSONObject().put("package", pkg).put("label", label));
            if (arr.length() >= 300) break;
        }
        return new JSONObject().put("ok", true).put("transport", "companion_bridge").put("count", arr.length()).put("apps", arr);
    }

    private static File resolveSafeFile(Context ctx, String rel) throws Exception {
        String clean = rel.trim();
        while (clean.startsWith("./")) clean = clean.substring(2);
        if (clean.startsWith("/") || clean.indexOf('\0') >= 0 || clean.indexOf('\\') >= 0) return null;
        for (String seg : clean.split("/")) if (seg.equals("..")) return null;
        File root = Store.root(ctx);
        File target = clean.isEmpty() || clean.equals(".") ? root : new File(root, clean);
        String cRoot = root.getCanonicalPath();
        String cTarget = target.getCanonicalPath();
        if (!cTarget.equals(cRoot) && !cTarget.startsWith(cRoot + File.separator)) return null;
        return target;
    }

    private static JSONObject listFilesRecursive(Context ctx, String rel) throws Exception {
        File dir = resolveSafeFile(ctx, rel);
        if (dir == null || !dir.isDirectory()) return err("dir not found: " + rel);
        JSONArray arr = new JSONArray();
        String base = Store.root(ctx).getCanonicalPath();
        walkFiles(dir, base, arr, 0);
        return new JSONObject().put("ok", true).put("dir", rel).put("entries", arr);
    }

    private static void walkFiles(File dir, String base, JSONArray out, int depth) throws Exception {
        if (depth > 4 || out.length() >= 800) return;
        File[] fs = dir.listFiles();
        if (fs == null) return;
        java.util.Arrays.sort(fs, (a, b) -> a.getName().compareTo(b.getName()));
        for (File f : fs) {
            if (f.isDirectory()) {
                walkFiles(f, base, out, depth + 1);
            } else if (f.isFile()) {
                String cp = f.getCanonicalPath();
                if (!cp.startsWith(base + File.separator)) continue;
                String rel = cp.substring(base.length() + 1).replace(File.separatorChar, '/');
                out.put(new JSONObject().put("path", rel).put("size", f.length()).put("mtime", f.lastModified()));
                if (out.length() >= 800) break;
            }
        }
    }

    private static JSONObject err(String m) {
        try { return new JSONObject().put("ok", false).put("error", m); } catch (Exception e) { return new JSONObject(); }
    }

    private static void sendJson(OutputStream out, int code, JSONObject obj) throws Exception {
        byte[] data = obj.toString().getBytes("UTF-8");
        String status = code == 200 ? "OK" : (code == 403 ? "Forbidden" : (code == 404 ? "Not Found" : "Error"));
        String head = "HTTP/1.1 " + code + " " + status + "\r\n"
                + "Content-Type: application/json; charset=utf-8\r\n"
                + "Content-Length: " + data.length + "\r\n"
                + "Connection: close\r\n\r\n";
        out.write(head.getBytes("US-ASCII"));
        out.write(data);
        out.flush();
    }

    private static void sendFile(OutputStream out, File f) throws Exception { sendFile(out, f, 0); }

    private static void sendFile(OutputStream out, File f, long offset) throws Exception {
        long total = f.length();
        if (offset > total) offset = total;
        long len = total - offset;
        String head = "HTTP/1.1 200 OK\r\n"
                + "Content-Type: application/octet-stream\r\n"
                + "Content-Length: " + len + "\r\n"
                + "Connection: close\r\n\r\n";
        out.write(head.getBytes("US-ASCII"));
        byte[] buf = new byte[32768];
        try (FileInputStream fis = new FileInputStream(f)) {
            long skip = offset;
            while (skip > 0) {
                long k = fis.skip(skip);
                if (k <= 0) break;
                skip -= k;
            }
            int n;
            while ((n = fis.read(buf)) > 0) out.write(buf, 0, n);
        }
        out.flush();
    }
}
