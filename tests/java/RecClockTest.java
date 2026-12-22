package app.dailypilot.companion;

import java.util.Random;

/** Plays a day of recording through RecClock the way RecService does and prints how far the file's time is from the wall clock. */
public final class RecClockTest {
    static final int CHUNK = 500;

    interface World {
        /** Milliseconds of sound the system drops before this moment. */
        default long lost(long t) { return 0; }
        /** How late the reader is at this moment. */
        default long late(long t) { return 0; }
        /** Added to the wall clock from this moment on. */
        default long wallShift(long t) { return 0; }
        /** The sample clock runs this many parts per million slow. */
        default double slowPpm() { return 0; }
    }

    /** {fills, filled ms, worst error at the end of any file, error at the very end, files} */
    static long[] play(World w, long hours, long rotateMs) {
        Random r = new Random(7);
        long up0 = 5_000_000, wall0 = 1_790_000_000_000L, t = 0, end = hours * 3_600_000L;
        RecClock c = new RecClock(wall0 + w.wallShift(0), up0);
        double heard = 0;                        // sound we were given
        long anchor = wall0 + w.wallShift(0), fills = 0, filled = 0, worst = 0, files = 1, nextRotate = rotateMs, err = 0;
        while (t < end) {
            t += CHUNK;
            heard += CHUNK * (1 - w.slowPpm() / 1e6) - w.lost(t);
            long up = up0 + t + 20 + r.nextInt(20) + w.late(t), wall = wall0 + (up - up0) + w.wallShift(t);
            long gap = c.read(up, (long) heard);
            if (gap > 0) { fills++; filled += gap; anchor += gap; }
            err = (wall0 + w.wallShift(t) + t) - (anchor + (long) heard);
            if (t >= nextRotate) {
                worst = Math.max(worst, Math.abs(err));
                anchor += c.off(wall, up);
                c.aligned(wall, up);
                nextRotate += rotateMs;
                files++;
                err = (wall0 + w.wallShift(t) + t) - (anchor + (long) heard);
            }
        }
        return new long[]{fills, filled, Math.max(worst, Math.abs(err)), err, files};
    }

    static void check(boolean ok, String what, long[] r) {
        System.out.println((ok ? "ok   " : "FAIL ") + what + " " + java.util.Arrays.toString(r));
        if (!ok) failed = true;
    }

    static boolean failed;

    public static void main(String[] a) {
        final long half = 30 * 60_000L;
        long[] r = play(new World() { }, 15, half);
        check(r[0] == 0 && r[2] <= 40, "nothing lost, nothing filled", r);

        r = play(new World() { @Override public long lost(long t) { return t == 700_000 ? 800 : 0; } }, 1, half);
        check(r[0] == 1 && Math.abs(r[1] - 800) <= 40 && Math.abs(r[3]) <= 40, "one gap of 0.8 s is filled once", r);

        r = play(new World() { @Override public long lost(long t) { return t % 60_000 == 0 ? 200 : 0; } }, 15, half);
        check(r[2] <= 640 && Math.abs(r[3]) <= 640, "a bad day, 0.2 s lost every minute (3 minutes in all), never far off", r);

        r = play(new World() { @Override public double slowPpm() { return 60; } }, 15, half);
        check(r[0] == 0 && r[2] <= 160, "a slow crystal is put right at the next file, no silence added", r);

        r = play(new World() { @Override public double slowPpm() { return -60; } }, 15, half);
        check(r[0] == 0 && r[2] <= 160, "a fast crystal too", r);

        r = play(new World() { @Override public long late(long t) { return t > 600_000 && t < 604_000 ? 3000 : 0; } }, 1, half);
        check(r[0] == 0 && Math.abs(r[3]) <= 40, "reading late for a few seconds is not a gap", r);

        r = play(new World() { @Override public long late(long t) { return t > 600_000 && t < 630_000 ? 1000 : 0; } }, 2, half);
        check(Math.abs(r[3]) <= 40, "late for half a minute may be taken for a gap, the next file is right again", r);

        r = play(new World() { @Override public long wallShift(long t) { return t > 600_000 ? 2000 : 0; } }, 1, half);
        check(r[0] == 0 && Math.abs(r[3]) <= 40, "the clock was set: the next file starts at the new time", r);

        r = play(new World() { @Override public long lost(long t) { return t == 900_000 ? 60_000 : 0; } }, 1, half);
        check(r[0] == 1 && Math.abs(r[1] - 60_000) <= 40 && Math.abs(r[3]) <= 40, "a minute gone is found in one go", r);
        System.exit(failed ? 1 : 0);
    }
}
