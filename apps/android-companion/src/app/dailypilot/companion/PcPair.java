package app.dailypilot.companion;

import android.content.Context;
import android.os.Build;
import android.provider.Settings;

import org.json.JSONObject;

/** From a scanned or pasted link to a computer in the list. What went wrong comes back in words for the person holding the phone. */
final class PcPair {
    /** Only what describes a computer. An id, or being the default one, is for this phone to say. */
    private static final String[] TAKEN = {"name", "os", "port", "hub_port", "lan_ips", "tailscale_ip", "device_id", "device_code", "pin", "hub_token", "hub_cert_sha256"};

    private PcPair() { }

    static JSONObject connect(Context app, String text) {
        try {
            PairLink link = PairLink.parse(text);
            if (link == null) return no("not_a_link", "这不是电脑上给的链接", "在电脑的二维码页面上点「复制」，把那条链接整条发到手机上。");
            PairClient.Answer a = PairClient.redeem(link, phoneName(app));
            if (a.status <= 0) {
                Store.log(app, "PcPair " + (a.status == PairClient.OTHER_COMPUTER ? "other computer" : "unreachable") + ", addresses=" + link.addresses.size());
                if (a.status == PairClient.OTHER_COMPUTER) return no("changed", "电脑的地址变了", "这个地址上现在是另一台机器。在电脑上点「换一个」，再扫一次。");
                if (PcRemoteEngine.localIpv4Addresses().isEmpty()) return no("unreachable", "手机现在没有网络", "连上和电脑一样的 Wi-Fi，再试一次。");
                return no("unreachable", "没找到这台电脑", "手机和电脑要连着同一个 Wi-Fi，或者两边都打开 Tailscale。电脑是 Windows 的话，也可能是防火墙没放行：对电脑上的 AI 说「放行 Daily Pilot 的防火墙」。");
            }
            JSONObject got = new JSONObject(a.body);
            if (!got.optBoolean("ok", false)) {
                String code = got.optString("code", "");
                return no(code, "used".equals(code) ? "这个二维码用过了" : "expired".equals(code) ? "这个二维码过期了" : "这个二维码失效了",
                        "在电脑上点「换一个」，再扫一次。");
            }
            String cert = got.optString("hub_cert_sha256", "");
            if (got.optString("hub_token", "").isEmpty() || !cert.toUpperCase(java.util.Locale.US).startsWith(link.cert)) {
                return no("bad_answer", "电脑给的内容不完整", "在电脑上点「换一个」，再扫一次。还不行就让电脑上的 AI 更新 Daily Pilot。");
            }
            JSONObject host = new JSONObject();
            for (String k : TAKEN) if (got.has(k)) host.put(k, got.get(k));
            int before = PcHosts.listForUi(app).length();
            JSONObject res = PcHosts.upsertFromPair(app, host);
            PcHosts.recordLastHub(app, res.optString("host_id", ""), a.base, PairLink.isTailscale(a.ip) ? "Tailscale" : "局域网", 0);   // the way it answered just now
            return res.put("known", res.optInt("count", 0) == before);
        } catch (Throwable t) {
            Store.log(app, "PcPair failed: " + t.getClass().getSimpleName());
            return no("failed", "没连成", "再扫一次试试。还不行就让电脑上的 AI 看看。");
        }
    }

    private static JSONObject no(String code, String title, String how) {
        JSONObject o = new JSONObject();
        try { o.put("ok", false).put("code", code).put("error", title).put("how", how); } catch (Throwable ignored) { }
        return o;
    }

    private static String phoneName(Context app) {
        try {
            String own = Settings.Global.getString(app.getContentResolver(), "device_name");
            if (own != null && !own.trim().isEmpty()) return own.trim();
        } catch (Throwable ignored) { }
        return Build.MODEL == null ? "" : Build.MODEL;
    }
}
