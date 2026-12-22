package app.dailypilot.companion;

/**
 * 周围有没有人在说话：借全天录音已经在读的声音，每 0.5 秒一块算一次能量和过零率，几乎不多耗电（不另开麦克风、不存声音、不识别内容）。
 * 判断「有声」= 能量明显高于自己跟踪的底噪（约 +10 dB）且过零率在人声范围；把有声毫秒数和总毫秒数按秒记在 10 分钟的环里，
 * 拍照策略问「最近 N 秒里有声占多少」。录音停着（夜间在家、被占麦）就没有数据，ratio 返回 -1（不要当成安静）。
 * 分不出是本人在说还是别人在说；只在不在标记点的户外才用它加密拍照，办公室里本人口述不会触发。
 */
final class Speech {
    private static final int N = 600;                         // 10 分钟，每秒一格
    private static final long[] stamp = new long[N];          // 这一格对应的 epoch 秒
    private static final int[] voicedMs = new int[N];
    private static final int[] totalMs = new int[N];
    private static double floor = 300;                        // 底噪（均方根，16 位样本）
    static volatile long lastDataMs = 0;
    static volatile int lastRms = 0;

    private static long lastCheckMs = 0, mutedUntilMs = 0;
    static volatile boolean muted = false;
    static volatile long statMutedMs = 0, statFedMs = 0, statVoicedMs = 0;   // 自服务启动累计：被外放剔除的、计入的、判为有声的毫秒

    /** 手机自己在放声音（视频、音乐、通话、提示音）：这段麦克风里的声音是外放的，不是周围人说话，整段不计（本人 2026-10-16 提醒）。 */
    private static void checkPlayback(android.content.Context c, long nowMs) {
        if (nowMs - lastCheckMs < 2000) return;
        lastCheckMs = nowMs;
        try {
            android.media.AudioManager am = (android.media.AudioManager) c.getSystemService(android.content.Context.AUDIO_SERVICE);
            boolean playing = am.isMusicActive() || am.getMode() != android.media.AudioManager.MODE_NORMAL;
            if (!playing) {
                java.util.List<android.media.AudioPlaybackConfiguration> l = am.getActivePlaybackConfigurations();
                playing = l != null && !l.isEmpty();
            }
            if (playing) mutedUntilMs = nowMs + 4000;   // 播完再空 4 秒，免得尾音和房间回声被算进去
        } catch (Throwable ignored) { }
    }

    /** 读到一块 PCM（RecService 的读线程里调）。buf 里从 from 起 n 个样本、采样率 rate。全零（被占麦）、手机在外放时不记。 */
    static synchronized void feed(android.content.Context ctx, short[] buf, int from, int n, int rate, long nowMs) {
        if (n <= 0 || rate <= 0) return;
        checkPlayback(ctx, nowMs);
        muted = nowMs < mutedUntilMs;
        int chunkMs = (int) (n * 1000L / rate);
        if (muted) { statMutedMs += chunkMs; return; }
        statFedMs += chunkMs;
        long sum = 0;
        int zc = 0;
        short prev = 0;
        boolean any = false;
        for (int i = 0; i < n; i++) {
            short s = buf[from + i];
            if (s != 0) any = true;
            sum += (long) s * s;
            if (i > 0 && ((s >= 0) != (prev >= 0))) zc++;
            prev = s;
        }
        if (!any) return;
        double rms = Math.sqrt((double) sum / n);
        double zcr = (double) zc / n;
        int ms = (int) (n * 1000L / rate);
        // 底噪：比它低就很快跟下来，比它高只缓慢往上爬（说话时不会把底噪抬走）
        if (rms < floor) floor = floor * 0.9 + rms * 0.1; else floor += (rms - floor) * 0.002;
        if (floor < 30) floor = 30;
        boolean voiced = rms > floor * 3.2 && rms > 150 && zcr > 0.015 && zcr < 0.30;
        long sec = nowMs / 1000;
        int k = (int) (sec % N);
        if (stamp[k] != sec) { stamp[k] = sec; voicedMs[k] = 0; totalMs[k] = 0; }
        totalMs[k] += ms;
        if (voiced) { voicedMs[k] += ms; statVoicedMs += ms; }
        lastDataMs = nowMs;
        lastRms = (int) rms;
    }

    /** 最近 sec 秒里有声占比；数据不到一半（录音没开）返回 -1。 */
    static synchronized double ratio(int sec, long nowMs) {
        long end = nowMs / 1000;
        long t = 0, v = 0;
        for (long s = end - sec + 1; s <= end; s++) {
            int k = (int) (((s % N) + N) % N);
            if (stamp[k] == s) { t += totalMs[k]; v += voicedMs[k]; }
        }
        if (t < sec * 1000L / 2) return -1;
        return (double) v / t;
    }

    static synchronized int floorRms() { return (int) floor; }
}
