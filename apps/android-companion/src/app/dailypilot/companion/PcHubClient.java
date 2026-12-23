package app.dailypilot.companion;

import android.content.Context;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.net.NetworkRequest;
import android.os.Build;
import android.os.SystemClock;
import android.util.Base64;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.InetAddress;
import java.net.Proxy;
import java.net.URL;
import java.net.URLDecoder;
import java.net.URLEncoder;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.security.cert.CertificateException;
import java.security.cert.X509Certificate;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.ConcurrentHashMap;
import java.util.zip.GZIPInputStream;

import javax.net.ssl.HostnameVerifier;
import javax.net.ssl.HttpsURLConnection;
import javax.net.ssl.SSLContext;
import javax.net.ssl.SSLSocketFactory;
import javax.net.ssl.TrustManager;
import javax.net.ssl.X509TrustManager;

/**
 * AI 指挥台轻量 HTTP 客户端（纯 Java，零第三方依赖，Android 8.0+ 全兼容）。
 *
 * 安全保证：
 * 1. 强制绕过系统代理（Proxy.NO_PROXY），并校验目标地址必须属于私网 / Tailscale / 回环；
 * 2. Hub 访问令牌仅在 Java 层注入 `X-DailyPilot-Token`，绝不暴露给 WebView JS；
 * 3. 智能优选路由：上次连通地址 → 同局域网 IP（短超时 900ms）→ Tailscale IP（3500ms）。
 */
final class PcHubClient {
    private static final long LOCAL_IPS_TTL_MS = 15_000L;
    private static volatile List<String> sCachedLocalIps = null;
    private static volatile long sLocalIpsTs = 0L;
    private static volatile long sLastOfflineLogMs = 0L;
    private static volatile boolean sNetCallbackRegistered = false;
    private static final ConcurrentHashMap<Integer, HttpURLConnection> sActiveConns = new ConcurrentHashMap<>();
    private static final java.util.Set<String> sOnceHosts = ConcurrentHashMap.newKeySet();
    private static final HostnameVerifier ALLOWED_HOST_VERIFIER = (hostname, session) -> isAllowedHostIp(hostname);

    private PcHubClient() { }

    private static void ensureNetworkCallback(Context ctx) {
        if (sNetCallbackRegistered || ctx == null) return;
        synchronized (PcHubClient.class) {
            if (sNetCallbackRegistered) return;
            try {
                ConnectivityManager cm = (ConnectivityManager) ctx.getApplicationContext().getSystemService(Context.CONNECTIVITY_SERVICE);
                if (cm == null) return;
                ConnectivityManager.NetworkCallback cb = new ConnectivityManager.NetworkCallback() {
                    @Override public void onAvailable(Network network) {
                        invalidateLocalIps();
                        PcHosts.clearLastHubRouteCache();
                        AiReplyWatch.askAgain(null);  // a question kept over the old network is never answered
                    }
                    @Override public void onLost(Network network) {
                        invalidateLocalIps();
                        PcHosts.clearLastHubRouteCache();
                    }
                    @Override public void onCapabilitiesChanged(Network network, NetworkCapabilities caps) {
                        invalidateLocalIps();
                    }
                };
                if (Build.VERSION.SDK_INT >= 24) {
                    cm.registerDefaultNetworkCallback(cb);
                } else {
                    cm.registerNetworkCallback(new NetworkRequest.Builder().build(), cb);
                }
                sNetCallbackRegistered = true;
            } catch (Throwable ignored) { }
        }
    }

    static void cancelRequest(int reqId) {
        if (reqId <= 0) return;
        HttpURLConnection conn = sActiveConns.remove(reqId);
        if (conn != null) {
            new Thread(() -> {
                try { conn.disconnect(); } catch (Throwable ignored) { }
            }, "dp-hub-cancel").start();
        }
    }

    private static void logOfflineThrottled(Context ctx, String detail) {
        long now = SystemClock.elapsedRealtime();
        if (now - sLastOfflineLogMs < 15_000L) return;
        sLastOfflineLogMs = now;
        try { Store.log(ctx, "PcHubClient offline: " + detail); } catch (Throwable ignored) { }
    }

    private static List<String> cachedLocalIpv4() {
        long now = SystemClock.elapsedRealtime();
        List<String> cur = sCachedLocalIps;
        if (cur != null && (now - sLocalIpsTs) < LOCAL_IPS_TTL_MS) {
            return cur;
        }
        List<String> fresh = PcRemoteEngine.localIpv4Addresses();
        sCachedLocalIps = fresh;
        sLocalIpsTs = now;
        return fresh;
    }

    private static void invalidateLocalIps() {
        sLocalIpsTs = 0L;
    }

    private static final class Candidate {
        final String baseUrl;
        final String linkLabel;
        final int connectTimeoutMs;

        Candidate(String baseUrl, String linkLabel, int connectTimeoutMs) {
            this.baseUrl = baseUrl;
            this.linkLabel = linkLabel;
            this.connectTimeoutMs = connectTimeoutMs;
        }
    }

    private static boolean isAllowedHostIp(String ip) {
        if (ip == null || ip.trim().isEmpty()) return false;
        try {
            return PcBridge.isPrivateOrTailscale(InetAddress.getByName(ip.trim()));
        } catch (Throwable t) {
            return false;
        }
    }

    private static final ConcurrentHashMap<String, SSLSocketFactory> sPinFactories = new ConcurrentHashMap<>();

    private static String normalizePin(String raw) {
        if (raw == null) return "";
        String s = raw.trim().toUpperCase(Locale.US).replace(":", "");
        return s.length() == 64 ? s : "";
    }

    private static byte[] hexToBytes(String hex) {
        byte[] out = new byte[hex.length() / 2];
        for (int i = 0; i < out.length; i++) {
            out[i] = (byte) Integer.parseInt(hex.substring(i * 2, i * 2 + 2), 16);
        }
        return out;
    }

    private static SSLSocketFactory pinnedFactory(final String pinHex) throws Exception {
        SSLSocketFactory cached = sPinFactories.get(pinHex);
        if (cached != null) return cached;
        final byte[] expected = hexToBytes(pinHex);
        TrustManager[] tms = new TrustManager[]{
                new X509TrustManager() {
                    @Override public void checkClientTrusted(X509Certificate[] chain, String authType) { }
                    @Override public void checkServerTrusted(X509Certificate[] chain, String authType) throws CertificateException {
                        if (chain == null || chain.length == 0 || chain[0] == null) {
                            throw new CertificateException("empty server certificate");
                        }
                        try {
                            byte[] got = MessageDigest.getInstance("SHA-256").digest(chain[0].getEncoded());
                            if (!MessageDigest.isEqual(got, expected)) {
                                throw new CertificateException("hub cert fingerprint mismatch");
                            }
                        } catch (CertificateException ce) {
                            throw ce;
                        } catch (Throwable t) {
                            throw new CertificateException("cert verification failed", t);
                        }
                    }
                    @Override public X509Certificate[] getAcceptedIssuers() { return new X509Certificate[0]; }
                }
        };
        SSLContext sc = SSLContext.getInstance("TLS");
        sc.init(null, tms, new SecureRandom());
        SSLSocketFactory sf = sc.getSocketFactory();
        sPinFactories.put(pinHex, sf);
        return sf;
    }

    private static HttpURLConnection openPinned(Candidate c, String fullPath, String pinHex) throws Exception {
        URL url = new URL(c.baseUrl + fullPath);
        HttpURLConnection conn = (HttpURLConnection) url.openConnection(Proxy.NO_PROXY);
        conn.setInstanceFollowRedirects(false);
        if (conn instanceof HttpsURLConnection && !pinHex.isEmpty()) {
            HttpsURLConnection hc = (HttpsURLConnection) conn;
            hc.setSSLSocketFactory(pinnedFactory(pinHex));
            hc.setHostnameVerifier(ALLOWED_HOST_VERIFIER);
        }
        return conn;
    }

    private static List<Candidate> buildCandidates(Context ctx, PcHosts.HostRouteInfo host) {
        List<Candidate> list = new ArrayList<>();
        List<String> seen = new ArrayList<>();
        int port = host.hubPort;
        if (port < 1 || port > 65535) port = PcHosts.DEFAULT_HUB_PORT;
        String pinHex = normalizePin(host.hubCertSha256);
        String scheme = pinHex.isEmpty() ? "http" : "https";

        List<String> localIps = cachedLocalIpv4();
        String hostId = host.id;
        String lastUrl = PcHosts.fastLastHubUrl(hostId);
        String lastLink = PcHosts.fastLastHubLink(hostId);

        // Always prioritize same-/24 LAN IP first (even if last connected via Tailscale)
        if (host.lanIps != null) {
            for (String rawIp : host.lanIps) {
                String ip = rawIp == null ? "" : rawIp.trim();
                if (!isAllowedHostIp(ip)) continue;
                String url = scheme + "://" + ip + ":" + port;
                if (seen.contains(url)) continue;
                if (sameLan24(ip, localIps)) {
                    list.add(new Candidate(url, "局域网", 800));
                    seen.add(url);
                }
            }
        }

        // Reuse cached non-LAN URL if still allowed and not already added
        if (!lastUrl.isEmpty()) {
            try {
                URL u = new URL(lastUrl);
                String proto = u.getProtocol() == null ? "" : u.getProtocol().toLowerCase(Locale.US);
                if (("http".equals(proto) || "https".equals(proto)) && isAllowedHostIp(u.getHost())) {
                    String candUrl = (!pinHex.isEmpty() && "http".equals(proto))
                            ? ("https://" + u.getHost() + ":" + (u.getPort() > 0 ? u.getPort() : port))
                            : lastUrl;
                    if (!seen.contains(candUrl) && (!"局域网".equals(lastLink) || sameLan24(u.getHost(), localIps))) {
                        int to = "局域网".equals(lastLink) ? 800 : 3500;
                        list.add(new Candidate(candUrl, lastLink, to));
                        seen.add(candUrl);
                    }
                }
            } catch (Throwable ignored) { }
        }

        String tsIp = host.tailscaleIp == null ? "" : host.tailscaleIp.trim();
        boolean hasTailscale = isAllowedHostIp(tsIp);
        if (hasTailscale) {
            String url = scheme + "://" + tsIp + ":" + port;
            if (!seen.contains(url)) {
                list.add(new Candidate(url, "Tailscale", 3500));
                seen.add(url);
            }
        }

        // Only try cross-subnet LAN IPs when no Tailscale route is configured
        if (!hasTailscale && host.lanIps != null) {
            for (String rawIp : host.lanIps) {
                String ip = rawIp == null ? "" : rawIp.trim();
                if (!isAllowedHostIp(ip)) continue;
                String url = scheme + "://" + ip + ":" + port;
                if (seen.contains(url)) continue;
                list.add(new Candidate(url, "局域网", 1200));
                seen.add(url);
            }
        }
        return list;
    }

    private static boolean sameLan24(String ip, List<String> localIps) {
        if (ip == null || !ip.contains(".")) return false;
        String[] p = ip.split("\\.");
        if (p.length != 4) return false;
        String prefix = p[0] + "." + p[1] + "." + p[2] + ".";
        for (String lip : localIps) {
            if (lip != null && lip.startsWith(prefix)) return true;
        }
        return false;
    }

    private static JSONObject errObj(String code, String msg) {
        JSONObject o = new JSONObject();
        try {
            o.put("ok", false);
            o.put("code", code);
            o.put("error", msg);
        } catch (Throwable ignored) { }
        return o;
    }

    private static int parseWaitSeconds(String rawPath) {
        if (rawPath == null) return 0;
        int idx = rawPath.indexOf("wait=");
        if (idx < 0) return 0;
        int start = idx + 5;
        int end = rawPath.indexOf('&', start);
        String v = end >= 0 ? rawPath.substring(start, end) : rawPath.substring(start);
        try {
            return Math.max(0, Math.min(300, Integer.parseInt(v.trim())));
        } catch (Throwable ignored) {
            return 0;
        }
    }

    static JSONObject requestJson(Context ctx, String hostId, String method, String path, String bodyJson) {
        return requestJson(ctx, hostId, method, path, bodyJson, 0);
    }

    static JSONObject requestJson(Context ctx, String hostId, String method, String path, String bodyJson, int reqId) {
        ensureNetworkCallback(ctx);
        PcHosts.HostRouteInfo host = PcHosts.getRouteById(ctx, hostId);
        if (host == null) return errObj("no_host", "未找到电脑配置，请先配对");
        String token = host.hubToken;
        if (token.isEmpty()) return errObj("no_hub_token", "这台电脑还没连好：在「连接设置」里点「添加电脑」，扫一下电脑上的二维码");
        if (path == null || !path.startsWith("/hub/")) return errObj("bad_path", "非法的请求路径");

        List<Candidate> cands = buildCandidates(ctx, host);
        if (cands.isEmpty()) return errObj("no_addr", "电脑缺少可用局域网 / Tailscale 地址");

        String httpMethod = (method == null || method.isEmpty()) ? "GET" : method.toUpperCase();
        boolean isWrite = "POST".equals(httpMethod) || "PUT".equals(httpMethod);
        int waitSec = parseWaitSeconds(path);
        // Sending through a window can take a while: the computer may wait until nobody is typing.
        int readTimeoutMs = isWrite && waitSec == 0 ? 55_000 : Math.max(12_000, waitSec * 1000 + 8_000);
        byte[] bodyBytes = null;
        if (isWrite && bodyJson != null && !bodyJson.isEmpty()) {
            try { bodyBytes = bodyJson.getBytes("UTF-8"); } catch (Throwable ignored) { }
        }

        String rawPath = path;
        String ifNoneMatch = "";
        int inmIdx = rawPath.indexOf("&_inm=");
        if (inmIdx < 0) inmIdx = rawPath.indexOf("?_inm=");
        if (inmIdx >= 0) {
            int valStart = inmIdx + 6;
            int amp = rawPath.indexOf('&', valStart);
            String encVal = amp >= 0 ? rawPath.substring(valStart, amp) : rawPath.substring(valStart);
            try { ifNoneMatch = URLDecoder.decode(encVal, "UTF-8").trim(); } catch (Throwable ignored) { ifNoneMatch = encVal.trim(); }
            if (amp >= 0) {
                rawPath = rawPath.substring(0, inmIdx) + (rawPath.charAt(inmIdx) == '?' ? "?" : "&") + rawPath.substring(amp + 1);
            } else {
                rawPath = rawPath.substring(0, inmIdx);
            }
        }

        // A message id makes a repeat harmless, but only on a computer that knows about ids.
        boolean isSafeRetryPost = isWrite && (rawPath.startsWith("/hub/watch_check")
                || (sOnceHosts.contains(host.id) && bodyJson != null && bodyJson.contains("\"client_msg_id\"")));
        String pinHex = normalizePin(host.hubCertSha256);
        String lastErr = "无法连接电脑 AI Hub";
        String resolvedId = host.id;
        boolean mayHaveArrived = false;  // on any road: that the next one is closed says nothing about the one before
        for (Candidate c : cands) {
            int maxAttempts = 2;
            for (int attempt = 0; attempt < maxAttempts; attempt++) {
                boolean forceFresh = (attempt > 0);
                HttpURLConnection conn = null;
                boolean keepAliveOk = false;
                boolean writeStarted = false;
                long t0 = SystemClock.elapsedRealtime();
                try {
                    conn = openPinned(c, rawPath, pinHex);
                    if (reqId > 0) sActiveConns.put(reqId, conn);
                    conn.setRequestMethod(httpMethod);
                    conn.setConnectTimeout(c.connectTimeoutMs);
                    conn.setReadTimeout(readTimeoutMs);
                    conn.setUseCaches(false);
                    conn.setRequestProperty("X-DailyPilot-Token", token);
                    conn.setRequestProperty("Accept", "application/json");
                    conn.setRequestProperty("Connection", forceFresh ? "close" : "keep-alive");
                    if (!isWrite) {
                        conn.setRequestProperty("Accept-Encoding", "gzip");
                        if (!ifNoneMatch.isEmpty()) {
                            conn.setRequestProperty("If-None-Match", ifNoneMatch);
                        }
                    }
                    if (bodyBytes != null) {
                        conn.setDoOutput(true);
                        conn.setRequestProperty("Content-Type", "application/json; charset=utf-8");
                        conn.setFixedLengthStreamingMode(bodyBytes.length);
                        try (OutputStream os = conn.getOutputStream()) {
                            writeStarted = true;
                            os.write(bodyBytes);
                        }
                    }
                    if (isWrite) writeStarted = true;
                    int code = conn.getResponseCode();
                    int rtt = waitSec > 0 ? 0 : (int) Math.max(1L, SystemClock.elapsedRealtime() - t0);  // 0: a kept question says nothing about the link
                    if ("1".equals(conn.getHeaderField("X-DailyPilot-Once"))) sOnceHosts.add(host.id);
                    String at = conn.getHeaderField("X-DailyPilot-At");
                    if (at != null && (!pinHex.isEmpty() || "Tailscale".equals(c.linkLabel))) PcHosts.nowAt(ctx, host, at, String.valueOf(conn.getURL().getHost()));  // else anybody on the network could have said it
                    String respEtag = conn.getHeaderField("ETag");
                    if (code == 304) {
                        PcHosts.recordLastHub(ctx, resolvedId, c.baseUrl, c.linkLabel, rtt);
                        keepAliveOk = !forceFresh;
                        JSONObject nm = new JSONObject();
                        nm.put("ok", true);
                        nm.put("not_modified", true);
                        nm.put("_link", c.linkLabel);
                        nm.put("_rtt_ms", rtt);
                        nm.put("_http_code", 304);
                        if (respEtag != null && !respEtag.isEmpty()) nm.put("_etag", respEtag);
                        return nm;
                    }
                    InputStream is = (code >= 200 && code < 400) ? conn.getInputStream() : conn.getErrorStream();
                    String enc = conn.getHeaderField("Content-Encoding");
                    if (is != null && enc != null && enc.toLowerCase().contains("gzip")) {
                        is = new GZIPInputStream(is);
                    }
                    byte[] respBytes = readAll(is, 3 * 1024 * 1024);
                    PcHosts.recordLastHub(ctx, resolvedId, c.baseUrl, c.linkLabel, rtt);
                    keepAliveOk = !forceFresh && code >= 200 && code < 500;

                    String txt = new String(respBytes, "UTF-8");
                    JSONObject json;
                    try {
                        json = txt.trim().isEmpty() ? new JSONObject() : new JSONObject(txt);
                    } catch (Throwable t) {
                        json = errObj("bad_json", "响应格式异常 (HTTP " + code + ")");
                    }
                    if (code == 403) {
                        return errObj("unauthorized", "电脑换过钥匙了，要重新连一次：在「连接设置」里点「添加电脑」，扫一下电脑上的二维码");
                    }
                    if (code == 429) {
                        return errObj("rate_limited", "认证失败次数过多，请稍后再试");
                    }
                    String certPin = json.optString("cert_sha256", "").trim();
                    if (code == 200 && pinHex.isEmpty() && "Tailscale".equals(c.linkLabel) && !certPin.isEmpty()) {
                        PcHosts.updateHubCertSha256(ctx, resolvedId, certPin);
                    }
                    if (!json.has("ok")) json.put("ok", code >= 200 && code < 300);
                    json.put("_link", c.linkLabel);
                    json.put("_rtt_ms", rtt);
                    json.put("_http_code", code);
                    if (respEtag != null && !respEtag.isEmpty()) json.put("_etag", respEtag);
                    return json;
                } catch (Throwable t) {
                    if (reqId > 0 && !sActiveConns.containsKey(reqId)) {
                        JSONObject cancelled = errObj("cancelled", "请求已取消");
                        try { cancelled.put("cancelled", true); } catch (Throwable ignored) { }
                        return cancelled;
                    }
                    // A lost acknowledgement is not proof the desktop failed to act.
                    // Changing routes here would send, create or interrupt twice.
                    mayHaveArrived |= writeStarted;
                    if (writeStarted && !isSafeRetryPost) {
                        return errObj("write_unconfirmed", "未收到电脑确认，请先查看会话状态再决定是否重试");
                    }
                    long elapsed = SystemClock.elapsedRealtime() - t0;
                    String ename = t.getClass().getSimpleName();
                    lastErr = ename + ": " + (t.getMessage() == null ? "连接失败" : t.getMessage());
                    boolean staleSocket = (t instanceof java.io.EOFException) || (t instanceof java.net.SocketException);
                    boolean canRetryFresh = attempt == 0 && staleSocket && elapsed < 800L && (!isWrite || isSafeRetryPost);
                    if (canRetryFresh) {
                        continue;
                    }
                    invalidateLocalIps();
                    break;
                } finally {
                    if (reqId > 0 && conn != null) sActiveConns.remove(reqId, conn);
                    if (conn != null && !keepAliveOk) {
                        try { conn.disconnect(); } catch (Throwable ignored) { }
                    }
                }
            }
        }
        // Query parameters can include conversation identifiers or titles.
        int queryAt = rawPath.indexOf('?');
        logOfflineThrottled(ctx, (queryAt < 0 ? rawPath : rawPath.substring(0, queryAt)) + " -> offline (" + lastErr + ")");
        if (mayHaveArrived) return errObj("write_unconfirmed", "没收到电脑确认，可能已经送到了");
        return errObj("hub_offline", "暂时连不上电脑");
    }

    static JSONObject uploadAttachment(Context ctx, String hostId, File file, String displayName, String mimeType) {
        ensureNetworkCallback(ctx);
        PcHosts.HostRouteInfo host = PcHosts.getRouteById(ctx, hostId);
        if (host == null) return errObj("no_host", "未找到电脑配置，请先配对");
        String token = host.hubToken;
        if (token.isEmpty()) return errObj("no_hub_token", "尚未配对 AI 指挥台令牌");
        if (file == null || !file.isFile() || file.length() <= 0) return errObj("bad_file", "本地图片不存在");

        List<Candidate> cands = buildCandidates(ctx, host);
        if (cands.isEmpty()) return errObj("no_addr", "电脑缺少可用局域网 / Tailscale 地址");

        long fileLen = file.length();
        String encName = "photo.jpg";
        try { encName = URLEncoder.encode(displayName == null || displayName.isEmpty() ? "photo.jpg" : displayName, "UTF-8"); } catch (Throwable ignored) { }
        String path = "/hub/upload?name=" + encName;
        String ctype = (mimeType == null || mimeType.isEmpty()) ? "image/jpeg" : mimeType;

        String pinHex = normalizePin(host.hubCertSha256);
        String lastErr = "图片上传失败";
        String resolvedId = host.id;
        for (Candidate c : cands) {
            for (int attempt = 0; attempt < 2; attempt++) {
                boolean forceFresh = (attempt > 0);
                HttpURLConnection conn = null;
                boolean keepAliveOk = false;
                long t0 = SystemClock.elapsedRealtime();
                try {
                    conn = openPinned(c, path, pinHex);
                    conn.setRequestMethod("POST");
                    conn.setDoOutput(true);
                    conn.setConnectTimeout(Math.max(c.connectTimeoutMs, 2500));
                    conn.setReadTimeout(30_000);
                    conn.setUseCaches(false);
                    conn.setRequestProperty("X-DailyPilot-Token", token);
                    conn.setRequestProperty("Accept", "application/json");
                    conn.setRequestProperty("Content-Type", ctype);
                    conn.setRequestProperty("Connection", forceFresh ? "close" : "keep-alive");
                    conn.setFixedLengthStreamingMode(fileLen);
                    try (OutputStream os = conn.getOutputStream(); FileInputStream fis = new FileInputStream(file)) {
                        byte[] buf = new byte[16384];
                        int n;
                        while ((n = fis.read(buf)) >= 0) {
                            if (n > 0) os.write(buf, 0, n);
                        }
                        os.flush();
                    }
                    int code = conn.getResponseCode();
                    InputStream is = (code >= 200 && code < 400) ? conn.getInputStream() : conn.getErrorStream();
                    byte[] respBytes = readAll(is, 256 * 1024);
                    int rtt = (int) Math.max(1L, SystemClock.elapsedRealtime() - t0);
                    PcHosts.recordLastHub(ctx, resolvedId, c.baseUrl, c.linkLabel, rtt);
                    keepAliveOk = !forceFresh && code >= 200 && code < 500;
                    String txt = new String(respBytes, "UTF-8");
                    JSONObject json = txt.trim().isEmpty() ? new JSONObject() : new JSONObject(txt);
                    if (code == 403) return errObj("unauthorized", "AI Hub 令牌不匹配");
                    if (!json.has("ok")) json.put("ok", code >= 200 && code < 300);
                    json.put("_link", c.linkLabel);
                    json.put("_rtt_ms", rtt);
                    json.put("_http_code", code);
                    return json;
                } catch (Throwable t) {
                    long elapsed = SystemClock.elapsedRealtime() - t0;
                    boolean stale = (t instanceof java.io.EOFException) || (t instanceof java.net.SocketException);
                    lastErr = t.getClass().getSimpleName() + ": " + (t.getMessage() == null ? "上传失败" : t.getMessage());
                    if (attempt == 0 && stale && elapsed < 800L) continue;
                    break;
                } finally {
                    if (conn != null && !keepAliveOk) {
                        try { conn.disconnect(); } catch (Throwable ignored) { }
                    }
                }
            }
        }
        Store.log(ctx, "hub 图片上传失败: " + lastErr);
        return errObj("hub_offline", "电脑没连上，图片没传过去");
    }

    static JSONObject fetchPeekBase64(Context ctx, String hostId, int maxW, int quality) {
        ensureNetworkCallback(ctx);
        PcHosts.HostRouteInfo host = PcHosts.getRouteById(ctx, hostId);
        if (host == null) return errObj("no_host", "未找到电脑配置");
        String token = host.hubToken;
        if (token.isEmpty()) return errObj("no_hub_token", "尚未配对 AI Hub 令牌");

        List<Candidate> cands = buildCandidates(ctx, host);
        if (cands.isEmpty()) return errObj("no_addr", "电脑缺少可用地址");
        String path = "/hub/peek.jpg?w=" + maxW + "&q=" + quality;

        String pinHex = normalizePin(host.hubCertSha256);
        String lastErr = "静图抓取失败";
        String resolvedId = host.id;
        for (Candidate c : cands) {
            for (int attempt = 0; attempt < 2; attempt++) {
                boolean forceFresh = (attempt > 0);
                HttpURLConnection conn = null;
                boolean keepAliveOk = false;
                long t0 = SystemClock.elapsedRealtime();
                try {
                    conn = openPinned(c, path, pinHex);
                    conn.setRequestMethod("GET");
                    conn.setConnectTimeout(c.connectTimeoutMs);
                    conn.setReadTimeout(11_000);
                    conn.setUseCaches(false);
                    conn.setRequestProperty("X-DailyPilot-Token", token);
                    conn.setRequestProperty("Connection", forceFresh ? "close" : "keep-alive");

                    int code = conn.getResponseCode();
                    int rtt = (int) Math.max(1L, SystemClock.elapsedRealtime() - t0);
                    if (code == 200) {
                        byte[] jpg = readAll(conn.getInputStream(), 4 * 1024 * 1024);
                        keepAliveOk = !forceFresh;
                        if (jpg.length > 512) {
                            PcHosts.recordLastHub(ctx, resolvedId, c.baseUrl, c.linkLabel, rtt);
                            String b64 = Base64.encodeToString(jpg, Base64.NO_WRAP);
                            JSONObject o = new JSONObject();
                            o.put("ok", true);
                            o.put("data_url", "data:image/jpeg;base64," + b64);
                            o.put("source", "HTTP 静图");
                            o.put("link", c.linkLabel);
                            o.put("bytes", jpg.length);
                            o.put("ms", rtt);
                            return o;
                        }
                    }
                    if (code == 503) {
                        byte[] raw = readAll(conn.getErrorStream(), 32 * 1024);
                        keepAliveOk = !forceFresh;
                        String txt = new String(raw, "UTF-8");
                        JSONObject j = txt.trim().isEmpty() ? new JSONObject() : new JSONObject(txt);
                        j.put("ok", false);
                        if (!j.has("code")) j.put("code", "screen_permission_required");
                        return j;
                    }
                    if (code == 403) {
                        return errObj("unauthorized", "AI Hub 令牌不匹配");
                    }
                    lastErr = "HTTP " + code;
                    break;
                } catch (Throwable t) {
                    long elapsed = SystemClock.elapsedRealtime() - t0;
                    boolean stale = (t instanceof java.io.EOFException) || (t instanceof java.net.SocketException);
                    lastErr = t.getMessage() == null ? "连接失败" : t.getMessage();
                    if (attempt == 0 && stale && elapsed < 800L) continue;
                    break;
                } finally {
                    if (conn != null && !keepAliveOk) {
                        try { conn.disconnect(); } catch (Throwable ignored) { }
                    }
                }
            }
        }
        return errObj("hub_offline", lastErr);
    }

    static JSONObject rotateHubToken(Context ctx, String hostId) {
        JSONObject res = requestJson(ctx, hostId, "POST", "/hub/rotate_token", "{}");
        if (!res.optBoolean("ok", false)) return res;
        String newTok = res.optString("new_token", "").trim();
        if (newTok.isEmpty()) return errObj("bad_response", "电脑未返回新令牌");
        JSONObject host = PcHosts.getById(ctx, hostId);
        String rid = host == null ? hostId : host.optString("id", hostId);
        if (!PcHosts.updateHubToken(ctx, rid, newTok)) {
            return errObj("save_failed", "新令牌保存失败，请重新配对");
        }
        String certSha = res.optString("cert_sha256", "").trim();
        if (!certSha.isEmpty()) {
            PcHosts.updateHubCertSha256(ctx, rid, certSha);
        }
        JSONObject safe = new JSONObject();
        try { safe.put("ok", true).put("rotated", true); } catch (Throwable ignored) { }
        return safe;
    }

    private static byte[] readAll(InputStream is, int maxBytes) throws Exception {
        if (is == null) return new byte[0];
        ByteArrayOutputStream bos = new ByteArrayOutputStream();
        byte[] buf = new byte[16384];
        int n;
        int total = 0;
        try {
            while ((n = is.read(buf)) >= 0) {
                if (total + n > maxBytes) {
                    bos.write(buf, 0, Math.max(0, maxBytes - total));
                    break;
                }
                bos.write(buf, 0, n);
                total += n;
            }
        } finally {
            try { is.close(); } catch (Throwable ignored) { }
        }
        return bos.toByteArray();
    }
}
