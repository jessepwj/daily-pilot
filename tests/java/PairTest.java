package app.dailypilot.companion;

/** Reading a link, and handing the invitation in it to the Hub the test has started. */
public final class PairTest {
    static final String K = "k=AbCdEfGhIjKlMnOpQrStUv";

    public static void main(String[] a) {
        if (a.length > 0) {
            for (int i = 1; i < a.length; i++) {
                PairClient.Answer r = PairClient.redeem(PairLink.parse(a[0]), a[i]);
                System.out.println(r.status + " " + r.ip + " " + r.body);
            }
            return;
        }
        PairLink l = PairLink.parse("http://192.168.1.10:18766/c#" + K + "&f=AAECAwQFBgcICQoLDA0ODw&a=192.168.1.10,100.64.0.9");
        check("the whole link", l != null && l.code.equals("AbCdEfGhIjKlMnOpQrStUv") && l.port == 18766 && l.cert.equals("000102030405060708090A0B0C0D0E0F")
                && l.addresses.toString().equals("[192.168.1.10, 100.64.0.9]"));
        l = PairLink.parse("你好，用这个连：http://192.168.1.10:18766/c#" + K + "&a=192.168.1.10，十分钟内有效。");
        check("in the middle of a message", l != null && l.addresses.size() == 1 && l.cert.isEmpty());
        l = PairLink.parse("dailypilot://c#" + K + "&a=192.168.1.10%2C10.0.0.4&p=18790");
        check("from the browser", l != null && l.port == 18790 && l.addresses.size() == 2);
        check("a full stop behind it", PairLink.parse("http://192.168.1.10:18766/c#" + K + "&a=192.168.1.10.").addresses.size() == 1);
        for (String no : new String[]{null, "", "https://example.com/", "http://192.168.1.10:18766/", "http://192.168.1.10:18766/c", "http://192.168.1.10:18766/c#k=short",
                "WIFI:T:WPA;S:home;P:secret;;", "http://192.168.1.10:99999/c#" + K}) {
            check("not ours: " + no, PairLink.parse(no) == null);
        }
        check("an address on the internet is no computer at home", PairLink.parse("http://8.8.8.8:18766/c#" + K + "&a=8.8.4.4,1.1.1.1") == null);
        check("and is left out when there are others", PairLink.parse("http://8.8.8.8:18766/c#" + K + "&a=8.8.4.4,10.0.0.4").addresses.toString().equals("[10.0.0.4]"));
        check("a certificate that cannot be read is not the same as none", PairLink.parse("http://192.168.1.10:18766/c#" + K + "&f=AAEC") == null);
        String[] had = {"192.168.1.150", "10.0.0.7"};
        String ts = "100.64.0.9";
        check("a new address from the router takes the place of the old one", String.join(" ", PairLink.lanNow("192.168.1.152,100.64.0.9", had, ts)).equals("192.168.1.152 10.0.0.7"));
        check("the same stays the same", String.join(" ", PairLink.lanNow("192.168.1.150, 10.0.0.7", had, "10.0.0.7")).equals("192.168.1.150 10.0.0.7"));
        check("nothing said, nothing forgotten", PairLink.lanNow("100.64.0.9", had, ts) == had && PairLink.lanNow("", had, ts) == had && PairLink.lanNow("8.8.8.8,x", had, "home.lan") == had);
        check("a computer that still has yesterday's in mind does not take away the one it was reached at", String.join(" ", PairLink.lanNow("192.168.1.150", new String[]{"192.168.1.152"}, "192.168.1.152")).equals("192.168.1.152 192.168.1.150"));
        computers();
        check("near", PairLink.isNear("172.31.0.1") && PairLink.isNear("100.127.0.1") && !PairLink.isNear("172.32.0.1") && !PairLink.isNear("100.128.0.1")
                && !PairLink.isNear("1.2.3") && !PairLink.isNear("256.1.1.1") && !PairLink.isNear("home.lan"));
    }

    static String[] pc(String... of) { // id, token, certificate, port, number, code, Tailscale, name, LAN
        return of;
    }

    static void computers() {
        String[] mac = pc("m", "t1", "AA", "18766", "n1", "", "100.64.0.9", "Mac\nmacos", "192.168.1.10 10.0.0.4"), pc = pc("w", "t2", "BB", "18766", "", "", "", "Office\nwindows", "192.168.1.20");
        String[][] had = {mac, pc};
        check("the same Hub, somewhere else now", PairLink.same(had, pc("", "t9", "BB", "18770", "", "", "100.64.0.9", "Office\nwindows", "192.168.7.7")) == 1);
        check("edited: its address may be that of another one", PairLink.same(had, pc("w", "", "", "18766", "", "", "100.64.0.9", "Office\nwindows", "192.168.1.10")) == 1);
        check("a second Hub on that computer does not take the place of the first", PairLink.same(had, pc("", "t3", "CC", "18780", "n1", "", "100.64.0.9", "Mac\nmacos", "192.168.1.10")) == -1);
        check("set up anew, with another certificate", PairLink.same(had, pc("", "t3", "CC", "18766", "n1", "", "100.64.0.9", "Mac\nmacos", "192.168.1.11")) == 0);
        check("by its name and one address", PairLink.same(had, pc("", "t4", "", "18766", "", "", "", "Office\nwindows", "10.0.0.9 192.168.1.20")) == 1);
        check("the name alone is not enough", PairLink.same(had, pc("", "t4", "", "18766", "", "", "", "Office\nwindows", "10.0.0.9")) == -1);
        check("nor is nothing at all", PairLink.same(had, pc("", "", "", "", "", "", "", "Office\nwindows", "")) == -1 && PairLink.same(new String[0][], mac) == -1);
    }

    static void check(String what, boolean ok) { System.out.println((ok ? "ok " : "FAIL ") + what); }
}
