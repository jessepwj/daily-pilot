package app.dailypilot.companion;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.Proxy;
import java.net.URL;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.security.cert.CertificateException;
import java.security.cert.X509Certificate;
import java.util.List;
import java.util.Map;
import java.util.concurrent.BlockingQueue;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.LinkedBlockingQueue;
import java.util.concurrent.TimeUnit;

import javax.net.ssl.HttpsURLConnection;
import javax.net.ssl.SSLContext;
import javax.net.ssl.SSLSocketFactory;
import javax.net.ssl.TrustManager;
import javax.net.ssl.X509TrustManager;

/**
 * Hands an invitation back to the computer it came from. All its addresses at the same time, the house first; only the
 * computer whose certificate the code named gets to see it. Plain Java, so the tests can run it against a real Hub.
 */
final class PairClient {
    static final int UNREACHABLE = 0, OTHER_COMPUTER = -1;
    private static final int CONNECT_MS = 5_000, READ_MS = 12_000, ALL_MS = 20_000, TAILSCALE_LATER_MS = 350;

    static final class Answer {
        /** HTTP status, or one of the two above. */
        int status = UNREACHABLE;
        String body = "", ip = "", base = "";
    }

    /** One per invitation, so that asking again after a lost answer is the same phone asking. */
    private static final Map<String, String> NONCES = new ConcurrentHashMap<>();

    private PairClient() { }

    static Answer redeem(final PairLink link, String phone) {
        String fresh = random(), had = NONCES.putIfAbsent(link.code, fresh);
        final byte[] body = bytes("{\"k\":\"" + link.code + "\",\"nonce\":\"" + (had == null ? fresh : had) + "\",\"phone\":\"" + plain(phone) + "\"}");
        final BlockingQueue<Answer> answers = new LinkedBlockingQueue<>();
        final List<HttpURLConnection> open = new CopyOnWriteArrayList<>();
        boolean house = false;
        for (String ip : link.addresses) house |= !PairLink.isTailscale(ip);
        for (final String ip : link.addresses) {
            final int later = house && PairLink.isTailscale(ip) ? TAILSCALE_LATER_MS : 0;
            Thread t = new Thread(() -> answers.add(ask(link, ip, body, later, open)), "dp-pair");
            t.setDaemon(true);
            t.start();
        }
        Answer worst = new Answer();
        long until = System.nanoTime() + ALL_MS * 1_000_000L;
        try {
            for (int left = link.addresses.size(); left > 0; left--) {
                Answer a = answers.poll(Math.max(1, until - System.nanoTime()), TimeUnit.NANOSECONDS);
                if (a == null) break;
                if (a.status > 0) return a;
                if (a.status == OTHER_COMPUTER) worst = a;
            }
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        } finally {
            for (final HttpURLConnection c : open) new Thread(() -> drop(c), "dp-pair-end").start();
        }
        return worst;
    }

    private static Answer ask(PairLink link, String ip, byte[] body, int later, List<HttpURLConnection> open) {
        Answer a = new Answer();
        a.ip = ip;
        a.base = (link.cert.isEmpty() ? "http" : "https") + "://" + ip + ":" + link.port;
        for (int turn = 0; turn < 2; turn++) {
            HttpURLConnection c = null;
            boolean sent = false;
            try {
                if (turn == 0 && later > 0) Thread.sleep(later);
                c = (HttpURLConnection) new URL(a.base + "/hub/pair/redeem").openConnection(Proxy.NO_PROXY);
                open.add(c);
                if (c instanceof HttpsURLConnection) {
                    ((HttpsURLConnection) c).setSSLSocketFactory(only(link.cert));
                    ((HttpsURLConnection) c).setHostnameVerifier((name, session) -> true);   // it is the certificate that says who it is
                }
                c.setInstanceFollowRedirects(false);
                c.setConnectTimeout(CONNECT_MS);
                c.setReadTimeout(READ_MS);
                c.setUseCaches(false);
                c.setRequestMethod("POST");
                c.setDoOutput(true);
                c.setRequestProperty("Content-Type", "application/json; charset=utf-8");
                c.setRequestProperty("Connection", "close");
                c.setFixedLengthStreamingMode(body.length);
                try (OutputStream out = c.getOutputStream()) { sent = true; out.write(body); }
                int status = c.getResponseCode();
                String said = read(status < 400 ? c.getInputStream() : c.getErrorStream());
                if ((status == 200 || status == 410) && said.startsWith("{")) {   // whatever else answers at this address is not the Hub
                    a.status = status;
                    a.body = said;
                }
                return a;
            } catch (InterruptedException e) {
                return a;
            } catch (Exception e) {
                for (Throwable why = e; why != null; why = why.getCause()) {
                    if (why instanceof CertificateException) { a.status = OTHER_COMPUTER; return a; }
                }
                if (!sent) return a;   // otherwise it may have arrived and only the answer got lost: once more, it is the same nonce
            } finally {
                if (c != null) { open.remove(c); drop(c); }
            }
        }
        return a;
    }

    /** Takes the one certificate that starts like this and no other, whoever signed it. */
    private static SSLSocketFactory only(final String start) throws Exception {
        SSLContext tls = SSLContext.getInstance("TLS");
        tls.init(null, new TrustManager[]{new X509TrustManager() {
            @Override public void checkClientTrusted(X509Certificate[] chain, String type) throws CertificateException { throw new CertificateException("no clients here"); }
            @Override public void checkServerTrusted(X509Certificate[] chain, String type) throws CertificateException {
                try {
                    StringBuilder got = new StringBuilder();
                    for (byte b : MessageDigest.getInstance("SHA-256").digest(chain[0].getEncoded())) got.append(String.format("%02X", b & 0xff));
                    if (got.toString().startsWith(start)) return;
                } catch (Exception e) {
                    throw new CertificateException(e);
                }
                throw new CertificateException("another computer");
            }
            @Override public X509Certificate[] getAcceptedIssuers() { return new X509Certificate[0]; }
        }}, new SecureRandom());
        return tls.getSocketFactory();
    }

    private static String read(InputStream in) throws IOException {
        if (in == null) return "";
        try (InputStream is = in) {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buf = new byte[4096];
            for (int n; (n = is.read(buf)) >= 0 && out.size() < 64 * 1024; ) out.write(buf, 0, n);
            return out.toString("UTF-8").trim();
        }
    }

    private static void drop(HttpURLConnection c) {
        try { c.disconnect(); } catch (RuntimeException ignored) { }
    }

    private static String random() {
        byte[] b = new byte[16];
        new SecureRandom().nextBytes(b);
        StringBuilder s = new StringBuilder();
        for (byte x : b) s.append(String.format("%02x", x & 0xff));
        return s.toString();
    }

    private static String plain(String name) {
        return name == null ? "" : name.replaceAll("[\"\\\\\\p{Cntrl}]", " ").trim();
    }

    private static byte[] bytes(String s) {
        return s.getBytes(java.nio.charset.StandardCharsets.UTF_8);
    }
}
