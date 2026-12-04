package app.dailypilot.companion;

import android.annotation.SuppressLint;
import android.content.Context;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.net.NetworkRequest;
import android.net.wifi.WifiNetworkSpecifier;

import java.io.BufferedReader;
import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** 让眼镜开热点，手机临时连上，下载 media.config 里还没拿过的文件，然后放掉热点（Wi-Fi 自动切回原网络）。 */
@SuppressLint("MissingPermission")
final class Transfer {
    static final class Result {
        boolean ok; int files; long bytes; String err = ""; String ip = ""; int listed; long ms;
    }

    /** 眼镜热点网络里眼镜的地址：DHCP 服务器（API 30+）优先，其次默认路由的 IPv4 网关，最后 config 里手填的 glass_ap_ip；都没有返回 null。 */
    private static String apAddress(ConnectivityManager cm, Network n, String manual) {
        try {
            android.net.LinkProperties lp = cm.getLinkProperties(n);
            if (lp != null) {
                if (android.os.Build.VERSION.SDK_INT >= 30) {
                    java.net.InetAddress d = lp.getDhcpServerAddress();
                    if (d instanceof java.net.Inet4Address) return d.getHostAddress();
                }
                for (android.net.RouteInfo ri : lp.getRoutes()) {
                    java.net.InetAddress g = ri.getGateway();
                    if (ri.isDefaultRoute() && g instanceof java.net.Inet4Address) return g.getHostAddress();
                }
            }
        } catch (Throwable ignored) { }
        return manual == null || manual.isEmpty() ? null : manual;
    }

    private static final Pattern NAME = Pattern.compile("[0-9A-Za-z_\\-]+\\.(?i:jpg|jpeg|png|mp4|mov|wav|opus|m4a|mp3)");

    static Result run(Context ctx, Link link, int wifiTimeoutSec) {
        Result r = new Result();
        long t0 = System.currentTimeMillis();
        ConnectivityManager cm = (ConnectivityManager) ctx.getSystemService(Context.CONNECTIVITY_SERVICE);
        ConnectivityManager.NetworkCallback cb = null;
        ScheduledExecutorService hb = null;
        Link.Report prev = link.report;
        try {
            final String[] ip = {null};
            link.report = (act, p) -> {
                if (act == Proto.ACT_REPORT && p.length == 5 && p[0] == 8)
                    ip[0] = (p[1] & 0xFF) + "." + (p[2] & 0xFF) + "." + (p[3] & 0xFF) + "." + (p[4] & 0xFF);
                if (prev != null) prev.onReport(act, p);   // 传输期间别的上报（未同步数）照样交给 CamService 数手动拍照
            };
            // 眼镜刚拍完照会停在「拍照状态」（回包第 5 字节=1），这时不肯开热点；先等它空闲（02 01 09 回 ff ff），
            // 再同 DZZ 发 02 01 0f，最后 02 01 04 02。回包 [3]==1 才带热点信息（SSID、密码），[3]==0 表示被拒。
            byte[] rep = null;
            for (int attempt = 0; attempt < 4 && rep == null; attempt++) {
                for (int i = 0; i < 8; i++) {
                    byte[] idle = link.ask(Proto.ACT_CONTROL, new byte[]{2, 1, 9}, 3000, p -> p.length >= 4 && p[2] == 9);
                    if (idle != null && (idle[3] & 0xFF) == 0xFF) break;
                    Thread.sleep(3000);
                }
                link.ask(Proto.ACT_CONTROL, new byte[]{2, 1, 0x0f}, 3000, p -> p.length >= 4 && p[2] == 0x0f);
                byte[] x = link.ask(Proto.ACT_CONTROL, new byte[]{2, 1, 4, 2}, 8000, p -> p.length >= 5 && p[0] == 2 && p[1] == 1 && p[2] == 4);
                if (x != null && x.length >= 8 && (x[3] & 0xFF) == 1) rep = x;
                else { Store.log(ctx, "开热点被拒 回包=" + Proto.hex(x)); Thread.sleep(4000); }
            }
            if (rep == null) { r.err = "no_ap_reply"; return r; }
            int sl = rep[4] & 0xFF, pl = rep[6] & 0xFF;
            if (rep.length < 8 + sl + pl) { r.err = "bad_ap_reply:" + Proto.hex(rep); return r; }
            String ssid = new String(rep, 8, sl, "UTF-8");
            String pw = new String(rep, 8 + sl, pl, "UTF-8");
            Store.log(ctx, "眼镜热点 " + ssid);

            if (android.os.Build.VERSION.SDK_INT < 29) { r.err = "wifi_specifier_requires_android_10"; return r; }
            WifiNetworkSpecifier spec = new WifiNetworkSpecifier.Builder().setSsid(ssid).setWpa2Passphrase(pw).build();
            NetworkRequest req = new NetworkRequest.Builder()
                    .addTransportType(NetworkCapabilities.TRANSPORT_WIFI)
                    .removeCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)
                    .setNetworkSpecifier(spec).build();
            final Network[] net = new Network[1];
            final CountDownLatch got = new CountDownLatch(1);
            cb = new ConnectivityManager.NetworkCallback() {
                @Override public void onAvailable(Network n) { net[0] = n; got.countDown(); }
                @Override public void onUnavailable() { got.countDown(); }
            };
            cm.requestNetwork(req, cb, wifiTimeoutSec * 1000);
            got.await(wifiTimeoutSec + 5, TimeUnit.SECONDS);
            if (net[0] == null) { r.err = "wifi_unavailable"; return r; }
            Store.log(ctx, "已连上眼镜热点 " + (System.currentTimeMillis() - t0) + "ms");
            for (int i = 0; i < 12 && ip[0] == null; i++) Thread.sleep(250);
            // 眼镜没在回包里报 IP：取这个热点网络的 DHCP 服务器 / 网关地址（眼镜就是热点的主机），再不行用 config 的 glass_ap_ip
            if (ip[0] == null) ip[0] = apAddress(cm, net[0], Cfg.load(ctx).raw.optString("glass_ap_ip", "").trim());
            if (ip[0] == null || ip[0].isEmpty()) { r.err = "no_ap_ip"; return r; }
            r.ip = ip[0];

            hb = Executors.newSingleThreadScheduledExecutor();
            hb.scheduleAtFixedRate(() -> link.send(Proto.ACT_HEARTBEAT, new byte[]{4, 1}), 0, 4, TimeUnit.SECONDS);

            String cfg = null;
            for (int i = 0; i < 6 && (cfg == null || cfg.trim().isEmpty()); i++) {
                try { cfg = http(net[0], "http://" + r.ip + "/files/media.config", 10000); }
                catch (Exception e) { Store.log(ctx, "media.config 第" + (i + 1) + "次失败 " + e); }
                if (cfg == null || cfg.trim().isEmpty()) Thread.sleep(2000);
            }
            if (cfg == null || cfg.trim().isEmpty()) { r.err = "no_media_config"; return r; }
            try (FileOutputStream w = new FileOutputStream(new File(Store.root(ctx), "media_config_last.txt"))) { w.write(cfg.getBytes("UTF-8")); }
            Set<String> names = new LinkedHashSet<>();
            Matcher m = NAME.matcher(cfg);
            while (m.find()) names.add(m.group());
            r.listed = names.size();
            Set<String> done = readDone(ctx);
            for (String n : names) {
                if (done.contains(n)) continue;
                File out = new File(Store.dir(ctx, "raw/" + folder(n)), n);
                File part = new File(out.getPath() + ".part");
                long got1 = download(net[0], "http://" + r.ip + "/files/" + n, part);
                if (got1 <= 0) { Store.log(ctx, "下载失败 " + n); continue; }
                part.renameTo(out);
                addDone(ctx, n);
                r.files++; r.bytes += got1;
            }
            r.ok = true;
            return r;
        } catch (Exception e) {
            r.err = "exception:" + e;
            return r;
        } finally {
            link.report = prev;
            if (hb != null) hb.shutdownNow();
            if (cb != null) { try { cm.unregisterNetworkCallback(cb); } catch (Exception ignored) { } }
            r.ms = System.currentTimeMillis() - t0;
        }
    }

    /** 文件名前 8 位是日期（眼镜校过时）；2000 开头的是没校时拍的，单独放。 */
    static String folder(String name) {
        if (name.length() >= 8 && name.substring(0, 8).matches("20[0-9]{6}")) {
            return name.startsWith("2000") ? "unsynced" : name.substring(0, 8);
        }
        return "other";
    }

    private static String http(Network net, String url, int readMs) throws Exception {
        HttpURLConnection c = (HttpURLConnection) net.openConnection(new URL(url));
        c.setConnectTimeout(8000);
        c.setReadTimeout(readMs);
        try {
            if (c.getResponseCode() != 200) throw new Exception("HTTP " + c.getResponseCode());
            try (BufferedReader br = new BufferedReader(new InputStreamReader(c.getInputStream(), "UTF-8"))) {
                StringBuilder s = new StringBuilder();
                char[] buf = new char[4096];
                int n;
                while ((n = br.read(buf)) > 0) s.append(buf, 0, n);
                return s.toString();
            }
        } finally { c.disconnect(); }
    }

    private static long download(Network net, String url, File dst) {
        HttpURLConnection c = null;
        try {
            c = (HttpURLConnection) net.openConnection(new URL(url));
            c.setConnectTimeout(8000);
            c.setReadTimeout(20000);
            if (c.getResponseCode() != 200) return -1;
            long len = c.getContentLengthLong(), total = 0;
            try (InputStream in = c.getInputStream(); FileOutputStream out = new FileOutputStream(dst)) {
                byte[] buf = new byte[64 * 1024];
                int n;
                while ((n = in.read(buf)) > 0) { out.write(buf, 0, n); total += n; }
            }
            if (len > 0 && total != len) { dst.delete(); return -1; }
            return total;
        } catch (Exception e) {
            dst.delete();
            return -1;
        } finally { if (c != null) c.disconnect(); }
    }

    private static Set<String> readDone(Context ctx) {
        Set<String> s = new java.util.HashSet<>();
        File f = new File(Store.root(ctx), "done.txt");
        if (!f.exists()) return s;
        try (BufferedReader br = new BufferedReader(new java.io.FileReader(f))) {
            String l;
            while ((l = br.readLine()) != null) s.add(l.trim());
        } catch (Exception ignored) { }
        return s;
    }

    private static void addDone(Context ctx, String n) {
        try (java.io.FileWriter w = new java.io.FileWriter(new File(Store.root(ctx), "done.txt"), true)) { w.write(n + "\n"); }
        catch (Exception ignored) { }
    }
}
