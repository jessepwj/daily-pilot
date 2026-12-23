package app.dailypilot.companion;

import java.util.Set;

/** Which window of the computer to show once it has sent its list of windows. Apart from the engine, so that it can be
 *  tried without a phone: the computer answers every choice with the list, so a rule here that chooses what is already
 *  shown goes round for ever. */
final class PcWindowPick {
    static final int FULL_DESKTOP = 0x7FFF_FF00;

    private PcWindowPick() { }

    /** @param cur       what is shown now (0: nothing yet)
     *  @param now       the windows in the list, in its order
     *  @param before    those of the list before it; null when this is the first
     *  @param fullAsked the whole desktop has been asked for and has not come yet
     *  @param appAsked  an app that was not running has been asked for: its window is to be shown
     *  @param takeFirst nothing in particular was asked for
     *  @return the window to go to, 0 to stay */
    static int next(int cur, int[] now, Set<Integer> before, boolean fullAsked, boolean appAsked, boolean takeFirst) {
        if (cur == FULL_DESKTOP && !appAsked) return 0;      // a window that opens is seen on the desktop anyway
        boolean full = false;
        int first = 0, opened = 0;
        for (int w : now) {
            if (w == FULL_DESKTOP) { full = true; continue; }
            if (first == 0) first = w;
            if (before != null && !before.isEmpty() && !before.contains(w)) opened = w;
        }
        if (fullAsked && full) return FULL_DESKTOP;
        if (opened != 0) return opened;
        if (cur == 0 && takeFirst) return first != 0 ? first : full ? FULL_DESKTOP : 0;
        return 0;
    }
}
