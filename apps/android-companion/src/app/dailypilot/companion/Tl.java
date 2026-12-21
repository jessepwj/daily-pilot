package app.dailypilot.companion;

import android.content.Context;

import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;

/**
 * 「时间线」标签的数据层（本人 2026-10-16：不要打开网页的方式，但内容跟网页一模一样、后面只维护一份）。
 *
 * 内容就是电脑上 tl-serve 出的日页 / 总览页（phone-lab/scripts/tl/view.py 那一份），App 不再另画：这里原生取 HTML 文本并存一份，
 * TimelineView 用内嵌 WebView 把它显示在 App 里（不跳浏览器、不开新页）。页面里的反馈框、待办标签照常用页面自己的脚本交给同一台 tl-serve。
 * 地址：config.json 写了 tl_url 就只用它（只取 主机:端口）；没写就看手机本机的中转 127.0.0.1:18766 在不在监听，在就走中转；
 * 两样都没有就提示「还没配置」（不连任何缺省地址）。为什么要中转：App 被排除在 Tailscale 之外（为了能绑眼镜热点）时直连不通；
 * 电脑端的 tl_relay.py 用 shell 身份在手机上起 127.0.0.1:18766 → 电脑的转发，由电脑端定时保证它在。
 * 不暴露到公网：主机必须是私网 / Tailscale（100.64–127.x、10.x、172.16–31.x、192.168.x、127.x、*.ts.net、localhost），别的一律不连。
 * 明文 http 靠 manifest 的 usesCleartextTraffic（App 本来就要用 http 连眼镜热点）。
 * 每次取到的页面存一份在 files/tl/，Mac 连不上（不在 Tailscale、Mac 睡了）时照样显示上次存的，并说明是旧的。
 * 全部是阻塞调用，只能在后台线程用。
 */
final class Tl {
    static final String DEF_URL = "";   // 没有缺省地址：必须由 config.json 的 tl_url 配（或有本机中转）
    private static final String UNSET_MSG = "还没有配置时间线的电脑地址（config.json 的 tl_url，形如 http://电脑地址:8765/index.html），手机上也没有本机中转。电脑端装好Daily Pilot后会自动写入。";
    /** 手机本机中转的端口（要跟 scripts/tl_relay.py 的 RELAY_PORT 一致）。 */
    static final int RELAY_PORT = 18766;
    private static final String RELAY_BASE = "http://127.0.0.1:" + RELAY_PORT;
    private static volatile String picked;

    /** 取数失败：kind = unsafe（地址不安全）/ unset（还没配地址）/ offline（连不上）/ http（服务返回错误）/ nodata（这天没数据）。 */
    static final class Err extends Exception {
        final String kind;
        final int code;
        Err(String kind, String msg, int code) { super(msg); this.kind = kind; this.code = code; }
    }

    private Tl() { }

    /** config.json 里手动写的 tl_url；没写返回 null。 */
    private static String explicitUrl(Context c) {
        try {
            JSONObject cfg = ConfigWatch.readConfig(c.getApplicationContext());
            if (cfg != null) {
                String v = cfg.optString("tl_url", "").trim();
                if (!v.isEmpty()) return v;
            }
        } catch (Throwable ignored) { }
        return null;
    }

    /**
     * 走本机中转时给 tl-serve 看的口令（config.json 的 tl_key，Mac 侧 scripts/tl_relay.py 生成并写入；没配就不带）。
     * 为什么：中转监听在手机回环地址上，手机里别的 App 也连得到；tl-serve 对「经手机中转来的请求」要求带这个口令（cookie tlk），别的 App 没有。
     */
    static String key(Context c) {
        try {
            JSONObject cfg = ConfigWatch.readConfig(c.getApplicationContext());
            if (cfg != null) return cfg.optString("tl_key", "").trim();
        } catch (Throwable ignored) { }
        return "";
    }

    /** 本机中转的基准地址（给 WebView 种 cookie 用）。 */
    static boolean isRelay(String base) { return RELAY_BASE.equals(base); }

    /** 时间线有没有可用的目标：配了 tl_url，或者电脑端写过中转口令 tl_key，或者以前取数成功过。纯本地判断，不联网（主线程可调）。
     *  首页用它决定新装时先看哪一页：没配就先落在「状态」页，不让新用户一打开就面对「还没配置」。 */
    static boolean configured(Context c) {
        try { if (explicitUrl(c) != null || !key(c).isEmpty()) return true; } catch (Throwable ignored) { }
        try { return lastPicked(c) != null; } catch (Throwable t) { return false; }
    }

    /** 配置的地址；没配返回缺省（空）。 */
    static String url(Context c) {
        String v = explicitUrl(c);
        return v == null ? DEF_URL : v;
    }

    /** 只放行私网 / Tailscale。 */
    static boolean privateHost(String h) {
        if (h == null || h.isEmpty()) return false;
        String x = h.toLowerCase(java.util.Locale.US);
        if (x.equals("localhost") || x.endsWith(".ts.net")) return true;
        String[] p = x.split("\\.");
        if (p.length != 4) return false;
        int[] n = new int[4];
        try { for (int i = 0; i < 4; i++) n[i] = Integer.parseInt(p[i]); } catch (Throwable t) { return false; }
        for (int v : n) if (v < 0 || v > 255) return false;
        if (n[0] == 127 || n[0] == 10) return true;
        if (n[0] == 100 && n[1] >= 64 && n[1] <= 127) return true;
        if (n[0] == 172 && n[1] >= 16 && n[1] <= 31) return true;
        return n[0] == 192 && n[1] == 168;
    }

    /** "http://主机:端口"；地址不安全时抛 unsafe。手动配了 tl_url 用它；没配用上次取数成功的（没选过读上次存的，再没有就直连）。 */
    static String base(Context c) throws Err {
        String ex = explicitUrl(c);
        if (ex != null) return baseOf(ex);
        String b = picked;
        if (b == null) b = lastPicked(c);
        if (b != null) return b;
        if (DEF_URL.isEmpty()) throw new Err("unset", UNSET_MSG, 0);
        return baseOf(DEF_URL);
    }

    private static String baseOf(String u) throws Err {
        android.net.Uri p = android.net.Uri.parse(u);
        String host = p.getHost();
        if (host == null || !privateHost(host) || !"http".equals(p.getScheme()) && !"https".equals(p.getScheme())) {
            throw new Err("unsafe", "配置的时间线地址 " + u + " 不是私网或 Tailscale 地址，为了不把个人记录暴露到公网，不连。", 0);
        }
        int port = p.getPort();
        return p.getScheme() + "://" + host + (port > 0 ? ":" + port : "");
    }

    private static File pickFile(Context c) { return new File(Store.dir(c, "tl"), "base.txt"); }

    private static String lastPicked(Context c) {
        try {
            File f = pickFile(c);
            if (!f.exists()) return null;
            String v = read(f).trim();
            return v.equals(RELAY_BASE) || (!DEF_URL.isEmpty() && v.equals(baseOf(DEF_URL))) ? v : null;
        } catch (Throwable t) { return null; }
    }

    /** 这一轮取数成功用的是哪个地址：存下来，给还没取数时（先摆缓存页）的显示用。 */
    private static void remember(Context c, String b) {
        boolean changed = !b.equals(picked);
        picked = b;
        if (changed) { try { write(pickFile(c), b); } catch (Throwable ignored) { } }
    }

    /** 给人看的目标：走中转时说的是电脑的地址，不是 127.0.0.1。 */
    private static String target(String b) {
        try {
            String d = DEF_URL.isEmpty() ? "电脑" : baseOf(DEF_URL).replaceFirst("^https?://", "");
            return RELAY_BASE.equals(b) ? d + "（经手机本机中转）" : b.replaceFirst("^https?://", "");
        } catch (Err e) { return b; }
    }

    /** 本机中转没在监听（连接被拒）：换直连。 */
    private static final class Refused extends Exception { }

    // ---------- 请求 ----------

    /** GET 一个返回 JSON 的接口（只用在 /api/app/latest）。 */
    static JSONObject get(Context c, String path) throws Err {
        String txt = request(c, path, "application/json", null).text;
        JSONObject o;
        try { o = new JSONObject(txt); } catch (Throwable t) { throw new Err("http", "时间线服务返回的不是 JSON", 0); }
        if (!o.optBoolean("ok", true)) throw new Err("http", o.optString("error", "时间线服务返回错误"), 0);
        return o;
    }

    /** GET 一个页面（日页、总览页）的 HTML 文本。 */
    static String getText(Context c, String path) throws Err { return request(c, path, "text/html", null).text; }

    /** 一次取页结果：text==null 表示服务器回 304（和手里的 ETag 一致，页面没变，不用再传整页）。 */
    static final class Page { String text; String etag; }

    /**
     * 带条件取页：etag 不空就带 If-None-Match；没变回 304（0 字节），变了回新页和新 ETag。
     * 不手动设 Accept-Encoding：HttpURLConnection 自己协商 gzip 并解压（服务端 10-17 10:03 起开 gzip，压缩版 ETag 是原版加 -gzip，原样带回去才能 304）。
     */
    static Page getPage(Context c, String path, String etag) throws Err { return request(c, path, "text/html", etag); }

    /** 配了 tl_url 就只连它；没配就连本机中转，被拒（中转没起）就提示还没配置。 */
    private static Page request(Context c, String path, String accept, String inm) throws Err {
        final String down = "手机上的本机中转没起（127.0.0.1:" + RELAY_PORT + " 拒绝连接），电脑会定时补起";
        if (explicitUrl(c) != null) {
            try { return requestOn(c, base(c), path, accept, false, inm); } catch (Refused r) { throw new Err("offline", down, 0); }
        }
        try {
            Page t = requestOn(c, RELAY_BASE, path, accept, false, inm);
            remember(c, RELAY_BASE);
            return t;
        } catch (Refused r) {
            // 中转没起，往下直连
        }
        if (DEF_URL.isEmpty()) throw new Err("unset", UNSET_MSG, 0);
        String d = baseOf(DEF_URL);
        try {
            Page t = requestOn(c, d, path, accept, true, inm);
            remember(c, d);
            return t;
        } catch (Refused r) {
            throw new Err("offline", down, 0);
        }
    }

    private static Page requestOn(Context c, String b, String path, String accept, boolean noRelay, String inm) throws Err, Refused {
        final String hint = noRelay ? "；也没找到手机上的本机中转，电脑会定时补起" : "";
        HttpURLConnection h = null;
        try {
            h = (HttpURLConnection) new URL(b + path).openConnection(java.net.Proxy.NO_PROXY);
            h.setInstanceFollowRedirects(false);
            h.setConnectTimeout(5000);
            h.setReadTimeout(20000);
            h.setRequestMethod("GET");
            h.setRequestProperty("Accept", accept);
            if (inm != null && !inm.isEmpty()) h.setRequestProperty("If-None-Match", inm);
            if (RELAY_BASE.equals(b)) { String k = key(c); if (!k.isEmpty()) h.setRequestProperty("Cookie", "tlk=" + k); }
            int code = h.getResponseCode();
            Page pg = new Page();
            if (code == 304) { pg.etag = inm; return pg; }   // 没变：text 留 null
            pg.etag = h.getHeaderField("ETag");
            InputStream in = code >= 400 ? h.getErrorStream() : h.getInputStream();
            String txt = in == null ? "" : readAll(in);
            if (code == 404) throw new Err("nodata", "电脑上还没有这一页（" + path + "）", code);
            if (code >= 400) {
                String msg = "";
                try { msg = new JSONObject(txt).optString("error", ""); } catch (Throwable ignored) { }
                if (msg.isEmpty() && code == 503) msg = "电脑的外接硬盘没插，时间线暂时打不开";
                throw new Err("http", msg.isEmpty() ? "时间线服务返回 " + code : msg, code);
            }
            pg.text = txt;
            return pg;
        } catch (Err e) {
            throw e;
        } catch (java.net.SocketTimeoutException e) {
            throw new Err("offline", "连 " + target(b) + " 超时（电脑睡着了，或手机的 Tailscale 没连上）" + hint, 0);
        } catch (java.net.ConnectException e) {
            if (RELAY_BASE.equals(b)) throw new Refused();
            throw new Err("offline", target(b) + " 拒绝连接（电脑上的网页服务没起，或手机到不了这个地址）" + hint, 0);
        } catch (java.net.UnknownHostException e) {
            throw new Err("offline", "找不到主机 " + target(b), 0);
        } catch (Throwable e) {
            throw new Err("offline", RELAY_BASE.equals(b)
                    ? "手机上的中转连不到电脑 " + target(b).replace("（经手机本机中转）", "") + "（电脑睡着了，或手机的 Tailscale 没连上）"
                    : "连不上电脑：" + (e.getMessage() == null ? e.toString() : e.getMessage()) + hint, 0);
        } finally {
            if (h != null) h.disconnect();
        }
    }

    private static String readAll(InputStream in) throws Exception {
        ByteArrayOutputStream bo = new ByteArrayOutputStream();
        byte[] buf = new byte[16384];
        int n;
        while ((n = in.read(buf)) > 0) bo.write(buf, 0, n);
        return bo.toString("UTF-8");
    }

    // ---------- 缓存 ----------

    private static File cacheFile(Context c, String name, String ext) {
        return new File(Store.dir(c, "tl"), name.replaceAll("[^A-Za-z0-9_.-]", "_") + ext);
    }

    private static void write(File f, String txt) throws Exception {
        File t = new File(f.getPath() + ".tmp");
        try (FileOutputStream w = new FileOutputStream(t)) { w.write(txt.getBytes("UTF-8")); }
        t.renameTo(f);
    }

    private static String read(File f) throws Exception {
        byte[] b = new byte[(int) f.length()];
        try (FileInputStream in = new FileInputStream(f)) { in.read(b); }
        return new String(b, "UTF-8");
    }

    /** 存一份页面 HTML；文件修改时间就是取到的时刻。 */
    static void cachePutText(Context c, String name, String html) {
        try { write(cacheFile(c, name, ".html"), html); } catch (Throwable ignored) { }
    }

    /** 页面对应的 ETag（取页时服务器给的）；没有返回 null。只在缓存页还在时才用。 */
    static String cacheGetEtag(Context c, String name) {
        try {
            File f = cacheFile(c, name, ".etag");
            return f.exists() && cacheFile(c, name, ".html").exists() ? read(f) : null;
        } catch (Throwable t) { return null; }
    }

    /** 存 ETag；etag 空就删掉旧的（服务器没给，下次整页取）。要在 cachePutText 之后调用。 */
    static void cachePutEtag(Context c, String name, String etag) {
        try {
            File f = cacheFile(c, name, ".etag");
            if (etag == null || etag.isEmpty()) f.delete(); else write(f, etag);
        } catch (Throwable ignored) { }
    }

    /** 304 没变：缓存页内容不动，只把「取到的时刻」更新成现在（cacheTime 用文件修改时间）。 */
    static void cacheTouch(Context c, String name) {
        try { cacheFile(c, name, ".html").setLastModified(System.currentTimeMillis()); } catch (Throwable ignored) { }
    }

    static String cacheGetText(Context c, String name) {
        try {
            File f = cacheFile(c, name, ".html");
            return f.exists() ? read(f) : null;
        } catch (Throwable t) { return null; }
    }

    /** 这份页面是什么时候取到的（毫秒）；没有返回 0。 */
    static long cacheTime(Context c, String name) {
        File f = cacheFile(c, name, ".html");
        return f.exists() ? f.lastModified() : 0L;
    }

    /** 存一个小 JSON（「最新一天」的指向）。 */
    static void cachePut(Context c, String name, JSONObject o) {
        try { write(cacheFile(c, name, ".json"), o.toString()); } catch (Throwable ignored) { }
    }

    static JSONObject cacheGet(Context c, String name) {
        try {
            File f = cacheFile(c, name, ".json");
            return f.exists() ? new JSONObject(read(f)) : null;
        } catch (Throwable t) { return null; }
    }

    /** 缓存只留最近 30 份页面，免得越攒越多。 */
    static void cacheTrim(Context c) {
        try {
            File[] fs = Store.dir(c, "tl").listFiles();
            if (fs == null || fs.length <= 32) return;
            java.util.Arrays.sort(fs, (a, b) -> Long.compare(b.lastModified(), a.lastModified()));
            for (int i = 32; i < fs.length; i++) fs[i].delete();
        } catch (Throwable ignored) { }
    }
}
