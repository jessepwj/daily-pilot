package app.dailypilot.companion;

/**
 * 录音里的时间和钟点对不对得上。
 *
 * 录音里的时间是数采样点数出来的。手机忙的时候系统会少给一截声音，数出来的时间就比钟点慢，而且只会越积越多：
 * 2026-12-19 从早到晚差到 10 秒，当天越靠后的录音和聊天、通知对得越不准。
 *
 * 看法：每读完一块，算「现在 − 已经读到的声音有多长」。读得晚了只会让这个数偶尔偏大，声音少给了才会让它一直偏大，
 * 所以取一小段时间里的最小值，它比上次对好时高出多少，就少给了多少。
 *
 * 不用任何安卓的类，电脑上就能测（tests/test_rec_clock.py）。
 */
final class RecClock {
    static final long LOOK_MS = 10_000;      // 多久对一次
    static final long GAP_MS = 300;          // 少给了这么多才补；更小的等换文件时一起对齐
    private static final long NONE = Long.MAX_VALUE;

    private long start = NONE;               // 上次对好时的最小值（刚开麦时是开头那一小段的）
    private long given = 0;                  // 从那以后已经补了多少
    private long last = NONE, low = NONE;    // 上一小段、这一小段的最小值
    private long lookAt = 0;
    private int looks = 0;
    private long wall;                       // 上次对好时「钟点 − 开机时长」；钟点被校正过，它就会变

    /** 刚开麦（或重新开麦）时建一个。wallMs、upMs 是同一刻的钟点和开机时长。 */
    RecClock(long wallMs, long upMs) { wall = wallMs - upMs; }

    /** 每读完一块叫一次，heardMs = 开麦以来读到的声音有多长（补的静音不算）。返回该补多长的静音（毫秒），平时是 0。 */
    long read(long upMs, long heardMs) {
        low = Math.min(low, upMs - heardMs);
        if (lookAt == 0) lookAt = upMs + LOOK_MS;
        if (upMs < lookAt) return 0;
        lookAt = upMs + LOOK_MS;
        last = low;
        low = NONE;
        if (start == NONE || (++looks < 3 && last < start)) start = last;   // 刚开麦那半分钟手机可能正忙，取其中最准的
        long gap = last - start - given;
        if (gap < GAP_MS) return 0;
        given += gap;
        return gap;
    }

    /** 现在的钟点比录音里数出来的（连补的静音在内）快多少毫秒，负数 = 慢。只看，不改。 */
    long off(long wallMs, long upMs) {
        return (start == NONE ? 0 : Math.min(last, low) - start - given) + (wallMs - upMs - wall);
    }

    /** 换文件时叫：上面那个差已经算进新文件的开头了，从这里重新数起。 */
    void aligned(long wallMs, long upMs) {
        if (start != NONE) start = Math.min(last, low);
        given = 0;
        wall = wallMs - upMs;
    }
}
