package app.dailypilot.companion;

/**
 * What a refusal says about the password. The engine has one sentence for two things, "no such code, or the wrong
 * password". From the computer itself it means the password. From the service that looks a code up it mostly means that
 * the computer is off, asleep or without a network just now, and the password is fine: said as a wrong password, it sent
 * people after the wrong thing, and nothing was tried again. Plain Java, so the tests can run it.
 */
final class PcRefused {
    /** So often a code is looked up before it is let be: after five refusals the service says no for five minutes, to the right password too. */
    static final int LOOKUPS = 3;

    private PcRefused() { }

    static boolean lookup(String way) {
        return "code".equals(way) || "smart".equals(way);
    }

    static boolean either(String said) {
        return said != null && (said.contains("密码错误") || said.contains("设备代码不存在"));
    }

    /** The service that knows the codes did not answer, most likely because the phone has no network just now. OpenUU itself says
     *  "not found or wrong password" for that, too; our build of it does not (scripts/openuu-android.patch). */
    static boolean unreached(String said) {
        return said != null && said.contains("寻址服务没有回应");
    }

    /** way: the kind of the attempt that got the answer. known: there was another way to try, or this password has worked before. */
    static boolean password(String said, String way, boolean known) {
        return either(said) && !(known && lookup(way));
    }
}
