package app.dailypilot.companion;

import java.util.Arrays;
import java.util.HashSet;
import java.util.Set;

/** Which window of the computer the phone goes to, played against a computer that answers every choice with its list. */
public final class PickTest {
    static final int FULL = PcWindowPick.FULL_DESKTOP;

    public static void main(String[] a) {
        int cur = 0, chosen = 0;
        Set<Integer> known = null;
        boolean asked = true;
        for (int round = 0; round < 50; round++) {
            int go = PcWindowPick.next(cur, new int[]{FULL, 7, 8}, known, asked, false, false);
            asked = false;
            known = set(FULL, 7, 8);
            if (go != 0) { cur = go; chosen++; } else if (round > 0) break;
        }
        check("the whole desktop is chosen once, not once for every list", cur == FULL && chosen == 1);
        check("shown already when the first list comes: left alone", PcWindowPick.next(FULL, new int[]{FULL, 7}, null, true, false, false) == 0);
        check("a window that opens does not take the desktop away", PcWindowPick.next(FULL, new int[]{FULL, 7, 9}, set(FULL, 7), false, false, false) == 0);
        check("an app asked for from the desktop is gone to when its window opens", PcWindowPick.next(FULL, new int[]{FULL, 7, 9}, set(FULL, 7), false, true, false) == 9);
        check("and not before", PcWindowPick.next(FULL, new int[]{FULL, 7}, set(FULL, 7), false, true, false) == 0);
        check("in a window: one that opens is gone to", PcWindowPick.next(7, new int[]{7, 9}, set(7), false, false, false) == 9);
        check("the desktop turning up in the list is no window that opened", PcWindowPick.next(7, new int[]{7, FULL}, set(7), false, false, false) == 0);
        check("the desktop asked for from a window", PcWindowPick.next(7, new int[]{7, FULL}, set(7), true, false, false) == FULL);
        check("asked for and not there yet: wait", PcWindowPick.next(7, new int[]{7}, set(7), true, false, false) == 0);
        check("nothing asked for: the first window", PcWindowPick.next(0, new int[]{FULL, 5, 6}, null, false, false, true) == 5);
        check("no window at all: the desktop", PcWindowPick.next(0, new int[]{FULL}, null, false, false, true) == FULL);
        check("the other windows of the app just gone to come with it: stay where one wanted to be", PcWindowPick.next(11, new int[]{7, 11, 12, 13}, set(7), false, false, false) == 0);
        check("the same from the desktop", PcWindowPick.next(11, new int[]{FULL, 11, 12, 13}, set(FULL), false, false, false) == 0);
        check("the window that was shown is closed: the next one", PcWindowPick.next(11, new int[]{12, 13}, set(11, 12, 13), false, false, false) == 12);
        check("closed, and only the desktop is left", PcWindowPick.next(11, new int[]{FULL}, set(FULL, 11), false, false, false) == FULL);
        check("closed, and nothing is left", PcWindowPick.next(11, new int[]{}, set(11), false, false, false) == 0 && PcWindowPick.closed(11, new int[]{}, set(11)));
        check("said once, not with every list", !PcWindowPick.closed(11, new int[]{}, set()) && !PcWindowPick.closed(11, new int[]{11}, set(11)) && !PcWindowPick.closed(FULL, new int[]{7}, set(FULL, 7)));
        check("an app opened after that is gone to", PcWindowPick.next(11, new int[]{30}, set(), false, true, false) == 30);
        check("chosen and not listed yet: wait for it", PcWindowPick.next(11, new int[]{7}, set(7), false, false, false) == 0);
        check("the first list is not a crowd of windows that opened", PcWindowPick.next(7, new int[]{7, 8, 9}, null, false, false, false) == 0);
    }

    private static Set<Integer> set(Integer... w) { return new HashSet<>(Arrays.asList(w)); }

    private static void check(String what, boolean ok) {
        if (!ok) throw new AssertionError(what);
        System.out.println("ok " + what);
    }
}
