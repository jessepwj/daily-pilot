package app.dailypilot.companion;

import java.util.ArrayList;
import java.util.List;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * What the code on the computer's screen says, or the link beside it: where the computer is, which certificate it has and
 * the name of the invitation. {@code http://<address>:<port>/c#k=<invitation>&f=<certificate>&a=<all addresses>}; from a
 * browser it comes as {@code dailypilot://c#…&p=<port>}. Plain Java, so the tests can run it.
 */
final class PairLink {
    private static final Pattern LINK = Pattern.compile(
            "(?:https?://([0-9.]+)(?::([0-9]{1,5}))?/c|dailypilot://c/?)#([\\w=&,.%-]+)", Pattern.CASE_INSENSITIVE);
    private static final int MOST = 8;

    final String code;
    /** The start of the certificate's SHA-256, in hex; empty for a computer without one. */
    final String cert;
    final int port;
    final List<String> addresses;

    private PairLink(String code, String cert, int port, List<String> addresses) {
        this.code = code;
        this.cert = cert;
        this.port = port;
        this.addresses = addresses;
    }

    /** The link in a text, whatever stands around it. Null: there is none, or it leads out of the house. */
    static PairLink parse(String text) {
        Matcher m = LINK.matcher(text == null ? "" : text);
        if (!m.find()) return null;
        String code = "", cert = "", at = "", port = m.group(2);
        for (String part : m.group(3).replace("%2C", ",").replace("%2c", ",").split("&")) {
            if (part.startsWith("k=")) code = part.substring(2);
            else if (part.startsWith("f=")) cert = part.substring(2);
            else if (part.startsWith("a=")) at = part.substring(2);
            else if (part.startsWith("p=")) port = part.substring(2);
        }
        if (!code.matches("[\\w-]{16,64}")) return null;
        String hex = hex(cert);
        if (hex == null) return null;   // it names a certificate, and cannot be read: not the same as naming none
        List<String> all = new ArrayList<>();
        for (String a : ((m.group(1) == null ? "" : m.group(1)) + "," + at).split(",")) {
            String ip = a.replaceAll("\\.+$", "");
            if (isNear(ip) && !all.contains(ip) && all.size() < MOST) all.add(ip);
        }
        int p;
        try { p = port == null ? 80 : Integer.parseInt(port); } catch (NumberFormatException e) { return null; }
        return all.isEmpty() || p < 1 || p > 65535 ? null : new PairLink(code, hex, p, all);
    }

    /** At home or over Tailscale; an address on the internet is never the user's computer. */
    static boolean isNear(String ip) {
        String[] p = ip.split("\\.", -1);
        if (p.length != 4) return false;
        int[] b = new int[4];
        for (int i = 0; i < 4; i++) {
            if (!p[i].matches("[0-9]{1,3}") || (b[i] = Integer.parseInt(p[i])) > 255) return false;
        }
        return b[0] == 10 || b[0] == 127 || b[0] == 192 && b[1] == 168 || b[0] == 172 && b[1] >= 16 && b[1] <= 31
                || b[0] == 169 && b[1] == 254 || isTailscale(ip);
    }

    /** Where the computer says it is now. What was known from other networks stays behind it: a laptop goes back there.
     *  used: where it was just reached; that one is right, whatever the computer knows about itself. */
    static String[] lanNow(String told, String[] before, String used) {
        java.util.LinkedHashSet<String> out = new java.util.LinkedHashSet<>();
        java.util.Set<String> nets = new java.util.HashSet<>();
        for (String raw : ((told + ",").contains(used + ",") ? told : used + "," + told).split(",")) {
            String ip = raw.trim();
            if (!isNear(ip) || isTailscale(ip) || ip.startsWith("127.")) continue;
            out.add(ip);
            nets.add(ip.substring(0, ip.lastIndexOf('.')));
        }
        if (out.isEmpty()) return before;
        for (String ip : before) if (out.size() < 5 && !nets.contains(ip.substring(0, Math.max(0, ip.lastIndexOf('.'))))) out.add(ip);
        return out.toArray(new String[0]);
    }

    static boolean isTailscale(String ip) {
        String[] p = ip.split("\\.");
        return p.length == 4 && p[0].equals("100") && Integer.parseInt(p[1]) >= 64 && Integer.parseInt(p[1]) <= 127;
    }

    /** base64url to hex. Null: not that, or too short to tell one computer from another. */
    private static String hex(String b64) {
        if (b64.isEmpty()) return "";
        StringBuilder out = new StringBuilder();
        int bits = 0, n = 0;
        for (char c : b64.toCharArray()) {
            int v = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_".indexOf(c);
            if (v < 0) return null;
            bits = bits << 6 | v;
            n += 6;
            if (n >= 8) {
                n -= 8;
                out.append(String.format("%02X", bits >> n & 0xff));
                bits &= (1 << n) - 1;
            }
        }
        return out.length() < 32 ? null : out.toString();
    }
}
