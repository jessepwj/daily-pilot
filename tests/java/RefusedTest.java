package app.dailypilot.companion;

/** What a refusal says about the password. */
public final class RefusedTest {
    static final String BOTH = "设备代码不存在或访问密码错误";

    static void is(boolean want, String said, String way, boolean known) {
        if (PcRefused.password(said, way, known) != want) throw new AssertionError(said + " / " + way + " / " + known);
        System.out.println("ok " + way);
    }

    public static void main(String[] a) {
        for (String way : new String[]{"lan", "tailscale", "lan_other"}) for (boolean known : new boolean[]{true, false}) is(true, BOTH, way, known);   // the computer itself says so
        is(false, BOTH, "code", true);           // it did not answer at its address, or had let us in before: it is off or away
        is(false, BOTH, "smart", true);
        is(true, BOTH, "code", false);           // the code and the password are all there is: look at what was typed
        is(false, "连接超时", "lan", false);
        is(false, null, "lan", false);
        is(false, "寻址服务没有回应", "code", false);    // the phone has no network: that says nothing about the password
        if (!PcRefused.unreached("寻址服务没有回应") || PcRefused.unreached(BOTH) || PcRefused.unreached(null)) throw new AssertionError("unreached");
        if (PcRefused.LOOKUPS >= 5 || !PcRefused.lookup("code") || !PcRefused.lookup("smart") || PcRefused.lookup("tailscale")) throw new AssertionError("lookups");
    }
}
