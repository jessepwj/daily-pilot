package app.dailypilot.companion;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.app.usage.UsageEvents;
import android.app.usage.UsageStatsManager;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.media.AudioFormat;
import android.media.AudioManager;
import android.media.AudioRecord;
import android.media.AudioRecordingConfiguration;
import android.media.AudioTimestamp;
import android.media.MediaCodec;
import android.media.MediaCodecInfo;
import android.media.MediaFormat;
import android.media.MediaRecorder;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.Process;
import android.os.SystemClock;
import android.telephony.TelephonyManager;

import org.json.JSONObject;

import java.io.BufferedOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.OutputStream;
import java.nio.ByteBuffer;
import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * 全天录音服务（前台服务，type=microphone）。采集 AudioRecord → AAC 编码 → ADTS 流写 .aac（被杀不坏）→ 段结束转 m4a。
 * 时间轴事件与字段见 RECORDING.md。启动路径见 Rec.requestStart（悬浮窗绕过后台开麦限制）。
 */
public class RecService extends Service {
    static volatile RecService inst;
    static volatile long loopBeatMs = 0;   // 主循环最近一次转动的时刻（uptimeMillis：手机睡着的时间不算卡住），给 Rec.watch 判卡死用
    private static final long NAP_IDLE_MS = 10_000;   // 待机时多久转一圈：要明显小于 Rec 里判断「还活着」的 40 秒
    private static final int NID = 40;   // 原来是 20，和「提醒」那一类的编号（20–39）撞了，两条通知会互相盖掉
    private static final String CH = "glasscam_rec";

    private volatile boolean quit = false;
    private volatile boolean wake = false;
    private final Object nap = new Object();     // 主循环歇着的时候等在这上面，有事就叫醒
    private volatile String stopReason = "";
    private Thread worker;
    private volatile String curName = "";
    private final ExecutorService remuxer = Executors.newSingleThreadExecutor();

    // ----- 配置快照 -----
    private int rate = 16000, kbps = 32, segMin = 30;
    private int readMs = 0;                  // 0 = 一直等着读；大于 0 = 每隔这么多毫秒取一次
    private String srcName = "voice_recognition";
    private String cfgSig = "";
    private boolean keepOverlay = false;

    // ----- 采集状态 -----
    private AudioRecord ar;
    private long anchorMs = 0;          // 当前 AudioRecord 第 0 帧对应的墙钟毫秒
    private boolean anchorOk = false;
    private long framesRead = 0;        // 当前 AudioRecord 已读帧数
    private RecClock clock;             // 数出来的时间和钟点对不对得上
    private long lastHeardMs = 0;       // 最近一次读到声音的时刻
    private long zeroRunFrames = 0;     // 末尾连续全零帧数
    private volatile boolean cbSilenced = false;
    private AudioManager.AudioRecordingCallback cb;
    private Seg seg;
    private boolean paused = false;
    private String pauseReason = "";
    private String pauseBy = "";
    private long pauseTs = 0;
    private boolean manualPause = false;
    private String startWhy = "schedule";
    private boolean everStarted = false;
    private int openFails = 0;
    private String lastErr = "";
    private long maxDriftMs = 0, lastDriftMs = 0, lostMs = 0;   // 系统少给的声音：一次最多、最近一次、累计
    private long lastBeat = 0, lastDecide = 0, lastPoll = 0, stopCandSince = 0;
    private volatile long lastNotif = 0;         // 0 = 马上重写通知
    private long stateSince = 0;
    private String state = "starting", stateReason = "";
    private String lastEvent = "";

    private static final class Seg {
        File file; String name; long startMs; long frames = 0; long bytes = 0; long filledMs = 0;
        OutputStream out; MediaCodec enc; boolean eos = false;
    }

    @Override public void onCreate() {
        super.onCreate();
        inst = this;
        loopBeatMs = SystemClock.uptimeMillis();
    }

    @Override public IBinder onBind(Intent i) { return null; }

    String currentName() { return curName; }

    void wakeUp() { wake = true; synchronized (nap) { nap.notifyAll(); } }

    void requestStop(String reason) { stopReason = reason; quit = true; wakeUp(); }

    @Override public int onStartCommand(Intent i, int flags, int startId) {
        String why = i == null ? "sticky" : i.getStringExtra("why");
        if (why != null && !why.isEmpty()) startWhy = why.contains("/") ? why.substring(0, why.indexOf('/')) : why;
        try {
            Notification nf = buildNotif("Daily Pilot · 正在启动录音", "");
            if (android.os.Build.VERSION.SDK_INT >= 30) startForeground(NID, nf, ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE);
            else startForeground(NID, nf);
            shownNotif = ""; lastNotif = 0;   // 上面这条把原来的字盖掉了，主循环里重新写
        } catch (Throwable t) {
            String m = String.valueOf(t);
            Store.log(this, "rec startForeground(microphone) 失败 " + m);
            Timeline.add(this, "rec", "rec_error", Report.jo("stage", "start_foreground", "error", m.length() > 400 ? m.substring(0, 400) : m));
            recoverLost();   // 先把上个进程被杀留下的那一段登记上（运行记录一旦被下面改成 error，recoverLost 就认不出了，10-16 有 7 个文件因此没行）
            writeState(false, "error", "无法以麦克风类型前台运行：" + m, System.currentTimeMillis());
            Rec.removeOverlay(this);
            stopSelf();
            return START_NOT_STICKY;
        }
        final Context ctx = this;
        new Handler(Looper.getMainLooper()).postDelayed(new Runnable() {
            @Override public void run() { if (!keepOverlay) Rec.removeOverlay(ctx); }
        }, 2500);
        synchronized (this) {
            if (worker == null || !worker.isAlive()) {
                quit = false; stopReason = "";
                worker = new Thread(new Runnable() { @Override public void run() { runLoop(); } }, "gc-rec");
                worker.start();
            }
        }
        return START_NOT_STICKY;
    }

    @Override public void onDestroy() {
        quit = true;
        if (stopReason.isEmpty()) stopReason = "killed";
        wakeUp();
        Thread w = worker;
        try { if (w != null) w.join(3000); } catch (InterruptedException ignored) { }
        remuxer.shutdown();
        if (inst == this) inst = null;
        super.onDestroy();
    }

    // ---------- 主循环 ----------

    private static final int D_RUN = 0, D_IDLE = 1, D_STOP = 2;
    private boolean idle = false, idleEmitted = false;
    private String idleReason = "";
    private long nextProbeMs = 0, probeBackoff = 1500;

    private void runLoop() {
        Process.setThreadPriority(Process.THREAD_PRIORITY_URGENT_AUDIO);
        final Context c = this;
        try {
            recoverLost();
            loadCfg(Cfg.load(c));
            registerCb();
            setState("starting", "启动中", System.currentTimeMillis());
            writeState(true);
            short[] buf = new short[rate / 2];
            boolean more = false;            // 上次没取完，马上接着取
            while (!quit) {
                long now = System.currentTimeMillis();
                loopBeatMs = SystemClock.uptimeMillis();
                if (wake || now - lastDecide >= 15_000) {
                    wake = false; lastDecide = now;
                    int d = decide(now);
                    if (d == D_STOP) break;
                    boolean wasIdle = idle;
                    idle = d == D_IDLE;
                    if (wasIdle && !idle) { startWhy = "night".equals(idleReason) ? "resume_after_night" : "manual"; idleEmitted = false; }
                }
                if (now - lastBeat >= 10_000) { lastBeat = now; writeState(true); }
                // 状态变了马上改通知；「今天已录多久」每分钟都在变，熄着屏没人看就不报
                if (lastNotif == 0 || (now - lastNotif >= 60_000 && screenOn())) { lastNotif = now; updateNotif(); }
                if (idle) {
                    // 夜间在家 / 人工停止：录音服务不退出（前台服务一直在，凌晨 07:00 才能不靠后台启动直接开麦），只放掉麦克风和文件。
                    enterIdle(now);
                    sleep(NAP_IDLE_MS);
                    continue;
                }
                if (manualPause) {
                    if (seg != null) closeSegment("pause", "manual", true);
                    releaseAudio();
                    setState("paused", "人工暂停", now);
                    sleep(NAP_IDLE_MS);
                    continue;
                }
                if (ar == null) {
                    if (paused) {
                        // 让路：被占麦时放掉了麦克风，等别人用完（没有别的录音、不在通话）再试着拿回来
                        if (now < nextProbeMs) { sleep(300); continue; }
                        // 让路期间不抢麦：别的应用（语音输入、微信语音/视频通话、抖音拍视频）在用，宁可少录几分钟，也不能让对方那边没声或断掉。
                        // 让路一直不结束的情况只在 Care 里记一笔（Care.watchRec 的 rec_long_pause），不强行重开（整理线 10-17 要求，R5a 已撤）。
                        if (!canReopen()) { nextProbeMs = now + 500; setState("paused", pauseText(), pauseTs); sleep(300); continue; }
                    }
                    if (!openAudio()) { sleep(Math.min(30_000, 3000L * Math.max(1, openFails))); continue; }
                }
                AudioRecord r = ar;
                if (r == null) continue;
                int want = readMs > 0 ? rate * readMs / 500 : rate / 2;
                if (buf.length != want) buf = new short[want];
                int n;
                if (readMs > 0) {
                    // 攒一会儿再一次取完：守着读的话，系统每送来一小块（约 20 毫秒）就要把这个线程叫醒一次
                    if (!more) sleep(readMs);
                    n = r.read(buf, 0, buf.length, AudioRecord.READ_NON_BLOCKING);
                    more = n == buf.length;
                    if (n == 0 && System.currentTimeMillis() - lastHeardMs > 10_000) n = AudioRecord.ERROR;   // 开着麦却一直没声音来
                } else n = r.read(buf, 0, buf.length);
                if (n < 0) { onReadError(n); continue; }
                if (n == 0) continue;
                lastHeardMs = System.currentTimeMillis();
                handleChunk(buf, n, lastHeardMs);
            }
        } catch (Throwable t) {
            lastErr = String.valueOf(t);
            Store.log(c, "rec 主循环异常 " + t);
            Timeline.add(c, "rec", "rec_error", Report.jo("stage", "loop", "error", lastErr));
            try { if (seg != null) closeSegment("error", "", false); } catch (Throwable ignored) { }
            stopReason = "error";
        } finally {
            finish();
        }
    }

    private void enterIdle(long now) {
        if (!idleEmitted) {
            idleEmitted = true;
            String file = seg != null ? seg.name : curName;
            long off = seg != null ? seg.frames * 1000L / rate : 0;
            boolean had = seg != null || everStarted;
            if (seg != null) closeSegment("stop", idleReason, false);
            if (had) {
                Timeline.addAt(this, now, "rec", "rec_stop", Report.jo("file", file, "offset_ms", off, "reason", idleReason));
                lastEvent = "rec_stop";
            }
            everStarted = false; paused = false; manualPause = false;
            releaseAudio();
            Store.log(this, "rec 进入待机 reason=" + idleReason);
        }
        setState("night".equals(idleReason) ? "night" : "stopped", "night".equals(idleReason) ? "夜里按规则不录（服务待命，到点自动开录）" : "人工停止中（服务待命）", now);
    }

    /** 此刻麦克风是不是空着：没有别的录音客户端，不在通话（含微信语音通话）。 */
    private boolean canReopen() {
        try {
            AudioManager am = (AudioManager) getSystemService(AUDIO_SERVICE);
            if (am.getMode() != AudioManager.MODE_NORMAL) return false;
            try {
                if (((TelephonyManager) getSystemService(TELEPHONY_SERVICE)).getCallState() != TelephonyManager.CALL_STATE_IDLE) return false;
            } catch (Throwable ignored) { }
            List<AudioRecordingConfiguration> l = am.getActiveRecordingConfigurations();
            return l == null || l.isEmpty();
        } catch (Throwable t) { return true; }
    }

    /** 歇一会儿；要停、要重新判断（wakeUp）时马上醒。 */
    private void sleep(long ms) {
        long end = SystemClock.uptimeMillis() + ms;
        synchronized (nap) {
            while (!quit && !wake) {
                long left = end - SystemClock.uptimeMillis();
                if (left <= 0) return;
                try { nap.wait(left); } catch (InterruptedException e) { return; }
            }
        }
    }

    private boolean screenOn() {
        try { return ((android.os.PowerManager) getSystemService(POWER_SERVICE)).isInteractive(); } catch (Throwable t) { return true; }
    }

    /** 定时判断该不该继续录。返回 D_RUN / D_IDLE（夜间在家、人工停止：服务待命）/ D_STOP（模块关了：服务退出）。 */
    private int decide(long now) {
        Cfg cfg = Cfg.load(this);
        loadCfg(cfg);
        String[] why = new String[1];
        boolean should = Rec.shouldRecord(this, cfg, now, why);
        JSONObject ctl = Rec.readCtl(this, now);
        manualPause = ctl != null && "pause".equals(ctl.optString("hold"));
        if (!should) {
            if ("off".equals(why[0])) { stopReason = "disabled"; return D_STOP; }
            // 夜间在家的判断要连续 60 秒都成立才停，避免定位抖动来回切；手动停止马上停
            boolean night = why[0] != null && why[0].startsWith("night");
            if (night) {
                if (stopCandSince == 0) stopCandSince = now;
                if (now - stopCandSince < 60_000) return idle ? D_IDLE : D_RUN;
            }
            idleReason = night ? "night" : "manual";
            return D_IDLE;
        }
        stopCandSince = 0;
        return D_RUN;
    }

    private void loadCfg(Cfg cfg) {
        JSONObject rc = cfg.modCfg("rec");
        int r = rc.optInt("sample_rate", 16000);
        if (r != 16000 && r != 8000 && r != 24000 && r != 32000 && r != 44100 && r != 48000) r = 16000;
        int k = Math.max(16, Math.min(128, rc.optInt("bitrate_kbps", 32)));
        int sm = Math.max(1, Math.min(240, rc.optInt("segment_min", 30)));
        int rm = rc.optInt("read_ms", 0);
        readMs = rm <= 0 ? 0 : Math.max(200, Math.min(3000, rm));
        String s = rc.optString("source", "voice_recognition");
        String sig = r + "/" + k + "/" + s;
        keepOverlay = rc.optBoolean("keep_overlay", false);
        boolean changed = !cfgSig.isEmpty() && !sig.equals(cfgSig);
        rate = r; kbps = k; segMin = sm; srcName = s; cfgSig = sig;
        if (changed && ar != null) {
            // 音源/码率/采样率改了：关当前段，下个循环用新参数重开
            Store.log(this, "rec 参数变化 " + sig + "，换文件重开");
            if (seg != null) { switchFrom = seg.name; switchReason = "config"; switchOff = seg.frames * 1000L / rate; closeSegment("config", "", false); }
            releaseAudio();
        }
    }

    private int srcConst(String s) {
        switch (s) {
            case "mic": return MediaRecorder.AudioSource.MIC;
            case "camcorder": return MediaRecorder.AudioSource.CAMCORDER;
            case "unprocessed": return MediaRecorder.AudioSource.UNPROCESSED;
            default: return MediaRecorder.AudioSource.VOICE_RECOGNITION;
        }
    }

    // ---------- AudioRecord ----------

    private boolean openAudio() {
        try {
            int min = AudioRecord.getMinBufferSize(rate, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT);
            int bytes = Math.max(min * 4, rate * 2 * (readMs > 0 ? 8 : 4));   // 能存 4 秒；隔一会儿才取的话存 8 秒，手机忙起来晚取几秒也不丢
            AudioRecord r = new AudioRecord.Builder().setAudioSource(srcConst(srcName))
                    .setAudioFormat(new AudioFormat.Builder().setEncoding(AudioFormat.ENCODING_PCM_16BIT).setSampleRate(rate).setChannelMask(AudioFormat.CHANNEL_IN_MONO).build())
                    .setBufferSizeInBytes(bytes).build();
            if (r.getState() != AudioRecord.STATE_INITIALIZED) { r.release(); throw new IllegalStateException("AudioRecord 未初始化（RECORD_AUDIO 权限？）"); }
            r.startRecording();
            if (r.getRecordingState() != AudioRecord.RECORDSTATE_RECORDING) { r.release(); throw new IllegalStateException("startRecording 后不是录音状态（麦克风被占用？）"); }
            ar = r; framesRead = 0; zeroRunFrames = 0; anchorOk = false; anchorMs = 0; openFails = 0; cbSilenced = false; warm.clear();
            lastHeardMs = System.currentTimeMillis();
            clock = new RecClock(lastHeardMs, SystemClock.elapsedRealtime());
            return true;
        } catch (Throwable t) {
            openFails++;
            lastErr = String.valueOf(t);
            Store.log(this, "rec 打开 AudioRecord 失败(" + openFails + ") " + t);
            if (openFails == 1 || openFails % 10 == 0) Timeline.add(this, "rec", "rec_error", Report.jo("stage", "open_audio", "error", lastErr, "tries", openFails));
            if (openFails >= 3) setState("error", "打不开麦克风：" + lastErr, System.currentTimeMillis());
            return false;
        }
    }

    private void releaseAudio() {
        AudioRecord r = ar;
        ar = null;
        if (r != null) { try { r.stop(); } catch (Throwable ignored) { } try { r.release(); } catch (Throwable ignored) { } }
        anchorOk = false;
    }

    private void onReadError(int code) {
        long now = System.currentTimeMillis();
        Store.log(this, "rec read 错误 " + code);
        String reason = detectReason();
        String by = topPkg();
        if (seg != null) {
            long ptsFrames = framesRead;
            enterPause(reason, by, now, ptsFrames);
        }
        releaseAudio();
        paused = true;
        sleep(2000);
    }

    private final java.util.ArrayList<short[]> warm = new java.util.ArrayList<>();
    private long warmStartFrame = 0, warmFrames = 0;

    /**
     * 读到一块数据。开头约 1.5 秒先缓存，等 AudioRecord.getTimestamp 稳定后再标定第 0 帧的墙钟时刻
     * （刚开录的头一两个时间戳偏差可达 0.4 秒，实测），然后把缓存的数据按顺序补处理，一点不丢。
     */
    private void handleChunk(short[] buf, int n, long nowMs) {
        try { for (int i = 0; i < n; i += rate / 2) Speech.feed(this, buf, i, Math.min(rate / 2, n - i), rate, nowMs); } catch (Throwable ignored) { }   // 有没有人在说话：拍照策略用，不影响录音
        if (rate > 0) Pw.addMs("rec_ms", n * 1000L / rate);   // 耗电记录：录了多久
        long chunkStartFrame = framesRead;
        framesRead += n;
        long gap = clock.read(SystemClock.elapsedRealtime(), framesRead * 1000L / rate);
        if (!anchorOk) {
            if (warm.isEmpty()) { warmStartFrame = chunkStartFrame; warmFrames = 0; }
            warm.add(java.util.Arrays.copyOf(buf, n));
            warmFrames += n;
            if (warmFrames < rate * 3 / 2) return;
            long nowNs = System.nanoTime();
            long a = nowMs - framesRead * 1000L / rate;   // 备用：这块数据刚读到，末尾≈现在
            try {
                AudioTimestamp ts = new AudioTimestamp();
                if (ar.getTimestamp(ts, AudioTimestamp.TIMEBASE_MONOTONIC) == AudioRecord.SUCCESS) {
                    long wallAtTs = nowMs - (nowNs - ts.nanoTime) / 1_000_000L;
                    long byTs = wallAtTs - ts.framePosition * 1000L / rate;
                    // 系统报的位置有时会多数几百毫秒（那些声音并没有交到我们手里）：两边差太多就信读到的
                    if (Math.abs(byTs - a) <= 200) a = byTs;
                    else Store.log(this, "rec 系统时间戳和读到的声音差 " + (byTs - a) + "ms，按读到的算");
                }
            } catch (Throwable ignored) { }
            anchorMs = a; anchorOk = true;
            java.util.ArrayList<short[]> list = new java.util.ArrayList<>(warm);
            warm.clear();
            long f = warmStartFrame;
            for (short[] w : list) { if (ar == null) break; processChunk(w, w.length, f, nowMs); f += w.length; }
            return;
        }
        if (gap > 0) fillGap(gap);
        processChunk(buf, n, chunkStartFrame, nowMs);
    }

    /** 系统少给了 ms 毫秒的声音（手机忙的时候会）：补上等长的静音，后面的声音和钟点重新对上；少得多就换一个文件。 */
    private void fillGap(long ms) {
        lostMs += ms; lastDriftMs = ms; maxDriftMs = Math.max(maxDriftMs, ms);
        Store.log(this, "rec 系统少给了 " + ms + "ms 声音，" + (seg == null ? "对好钟点" : ms <= 5_000 ? "补上静音" : "换个文件") + "（累计 " + lostMs + "ms）");
        if (seg != null && ms <= 5_000) {
            int k = (int) (ms * rate / 1000);
            short[] zero = new short[rate / 2];
            for (int left = k; left > 0 && !quit; left -= zero.length) writePcm(zero, Math.min(left, zero.length));
            segFirstFrame -= k;            // 补进去的也占文件里的位置
            seg.filledMs += ms;
        } else if (seg != null) {
            switchFrom = seg.name; switchReason = "gap"; switchOff = seg.frames * 1000L / rate;
            closeSegment("gap", "", false);
        }
        anchorMs += ms;
    }

    private void processChunk(short[] buf, int n, long chunkStartFrame, long nowMs) {
        long endFrame = chunkStartFrame + n;
        // 末尾连续全零
        int tz = 0;
        for (int i = n - 1; i >= 0 && buf[i] == 0; i--) tz++;
        if (tz == n) zeroRunFrames += n; else zeroRunFrames = tz;
        // 被占麦：回调 + 每 2 秒主动查一次自己这路的 silenced
        if (nowMs - lastPoll >= 2000) {
            lastPoll = nowMs;
            try {
                AudioRecord r0 = ar;
                AudioRecordingConfiguration rc = r0 == null ? null : r0.getActiveRecordingConfiguration();
                if (rc != null) cbSilenced = android.os.Build.VERSION.SDK_INT >= 29 && rc.isClientSilenced();
            } catch (Throwable ignored) { }
        }
        boolean sim = nowMs < simUntil;
        // 刚重开、还没拿到过真声音（paused 或还没开段）时，头 1.5 秒（正好是上面 warm 缓存的长度）全是零 = 麦克风还被更高优先级的占着：
        // 当场判静音退避。以前要等 2 秒零或回调才判，这 1.5 秒会开出一段全零文件、报 rec_resume，随后被静音时退避又被清回 1.5 秒，
        // 结果每 4 秒开关一次麦克风（11-11 一天 222 次空转、222 个全零小文件，期间别的应用的语音输入被反复打扰）。
        boolean unconfirmed = paused || seg == null;
        boolean silenced = cbSilenced || sim || zeroRunFrames * 1000L / rate >= (unconfirmed ? 1500 : 2000);
        if (silenced) {
            if (!paused) {
                String reason = sim ? simReason : detectReason();
                // 沉默真正开始的位置：末尾零段起点（回调很快时零段很短，用当前读到的位置）
                long pf = endFrame - (!sim && zeroRunFrames * 1000L / rate >= 100 ? zeroRunFrames : 0);
                enterPause(reason, topPkg(), anchorMs + pf * 1000L / rate, pf);
                probeBackoff = 1500;
            } else {
                probeBackoff = Math.min(30_000, probeBackoff * 2);   // 试着拿回来又被静音：退避
            }
            setState("paused", pauseText(), pauseTs);
            // 让路：放掉麦克风，别一直占着（占着会让小米录音机等不到「麦克风空闲」而无法自动恢复；通话时也不该占）
            releaseAudio();
            warm.clear();
            nextProbeMs = nowMs + probeBackoff;
            return;
        }
        // 还没拿到真声音，这一块又全是零：先等，不开段、不报 rec_resume、不清退避（零够 1.5 秒上面会判静音，中间来了真声音这里就放行）
        if (unconfirmed && tz == n) return;
        probeBackoff = 1500;
        int from = 0;
        if (paused || seg == null) {
            // 新段的头：恢复占麦、刚起录、换参数。占麦刚结束或麦克风刚打开时这一块的开头常有一小段全零，丢掉它，
            // 让文件的第一个采样就是真声音，文件名/事件时刻也跟着对准真声音（最多丢 1 秒）。
            int lead = 0;
            while (lead < n && buf[lead] == 0 && lead < rate) lead++;
            if (lead >= n) lead = 0;
            from = lead;
            long startFrame = chunkStartFrame + from;
            long startTs = anchorMs + startFrame * 1000L / rate;
            if (paused) {
                paused = false;
                openSegment(startFrame, everStarted ? "resume" : "start", startTs);
            } else {
                openSegment(startFrame, everStarted ? (switchReason.isEmpty() ? "resume" : "switch") : "start", startTs);
            }
        }
        if (from > 0) { short[] cut = java.util.Arrays.copyOfRange(buf, from, n); writePcm(cut, cut.length); }
        else writePcm(buf, n);
        setState("recording", "录音中", seg.startMs);
        // 对齐整点/半点切段
        long segMs = segMin * 60_000L;
        long boundary = (seg.startMs / segMs + 1) * segMs;
        long chunkEndMs = anchorMs + endFrame * 1000L / rate;
        long wall = System.currentTimeMillis(), up = SystemClock.elapsedRealtime();
        long off = chunkEndMs >= boundary ? clock.off(wall, up) : 0;   // 数出来的时间和钟点的零头（采样快慢、零星少给的、钟点被校正过）
        if (chunkEndMs >= boundary && (chunkEndMs + off >= boundary || off < -60_000)) {
            String fromName = seg.name;
            long endOff = seg.frames * 1000L / rate;
            closeSegment("rotate", "", false);
            anchorMs += off;               // 新文件从对好的钟点开始
            clock.aligned(wall, up);
            if (Math.abs(off) >= 100) Store.log(this, "rec 换文件时对钟点 " + off + "ms");
            openSegment(endFrame, "rotate", anchorMs + endFrame * 1000L / rate);
            Timeline.addAt(this, anchorMs + endFrame * 1000L / rate, "rec", "rec_file_switch",
                    Report.jo("from", fromName, "from_end_offset_ms", endOff, "file", seg.name, "offset_ms", 0, "reason", "rotate"));
            lastEvent = "rec_file_switch";
        }
    }

    private void enterPause(String reason, String by, long ts, long atFrame) {
        paused = true; pauseReason = reason; pauseBy = by == null ? "" : by; pauseTs = ts;
        if (seg != null) {
            // 事件偏移 = 沉默开始处的文件偏移（段里尾部那一截零不算）
            long off = Math.max(0, Math.min(seg.frames, atFrame - segStartFrame())) * 1000L / rate;
            String file = seg.name;
            closeSegment("pause", reason, false);
            JSONObject d = Report.jo("file", file, "offset_ms", off, "reason", reason);
            try { if (!pauseBy.isEmpty()) d.put("by", pauseBy); d.put("mode", audioMode()).put("others", othersInfo()); } catch (Throwable ignored) { }
            Timeline.addAt(this, ts, "rec", "rec_pause", d);
            lastEvent = "rec_pause";
        } else {
            Timeline.addAt(this, ts, "rec", "rec_pause", Report.jo("file", curName, "offset_ms", 0, "reason", reason));
        }
        Rec.countPause(this, ts, reason);
        Store.log(this, "rec 暂停 reason=" + reason + " by=" + pauseBy);
        writeState(true);
    }

    private String switchFrom = "", switchReason = "";
    private long switchOff = 0;
    private long segFirstFrame = 0;
    private long segStartFrame() { return segFirstFrame; }

    private int audioMode() {
        try { return ((AudioManager) getSystemService(AUDIO_SERVICE)).getMode(); } catch (Throwable t) { return -1; }
    }

    /** 此刻系统里其他录音客户端（来源编号：1=MIC 5=CAMCORDER 6=VOICE_RECOGNITION 7=VOICE_COMMUNICATION，silenced 表示它自己也被静音）。 */
    private org.json.JSONArray othersInfo() {
        org.json.JSONArray a = new org.json.JSONArray();
        try {
            AudioRecord r = ar;
            int sid = r == null ? -1 : r.getAudioSessionId();
            List<AudioRecordingConfiguration> l = ((AudioManager) getSystemService(AUDIO_SERVICE)).getActiveRecordingConfigurations();
            if (l != null) for (AudioRecordingConfiguration c : l) {
                if (c.getClientAudioSessionId() == sid) continue;
                a.put(Report.jo("src", c.getClientAudioSource(), "silenced", android.os.Build.VERSION.SDK_INT >= 29 && c.isClientSilenced()));
            }
        } catch (Throwable ignored) { }
        return a;
    }

    private String pauseText() {
        String r = pauseReason;
        String t = "call".equals(r) ? "电话中，麦克风被占用" : "voip".equals(r) ? "语音/视频通话中，麦克风被占用" : "manual".equals(r) ? "人工暂停" : "麦克风被别的应用占用";
        return pauseBy.isEmpty() || "manual".equals(r) ? t : t + "（" + pauseBy + "）";
    }

    private String detectReason() {
        try {
            AudioManager am = (AudioManager) getSystemService(AUDIO_SERVICE);
            int mode = am.getMode();
            int cs = TelephonyManager.CALL_STATE_IDLE;
            try { cs = ((TelephonyManager) getSystemService(TELEPHONY_SERVICE)).getCallState(); } catch (Throwable ignored) { }
            if (mode == AudioManager.MODE_IN_CALL || mode == AudioManager.MODE_RINGTONE || cs != TelephonyManager.CALL_STATE_IDLE) return "call";
            if (mode == AudioManager.MODE_IN_COMMUNICATION) return "voip";
            List<AudioRecordingConfiguration> l = am.getActiveRecordingConfigurations();
            if (l != null) for (AudioRecordingConfiguration c : l) if (c.getClientAudioSource() == MediaRecorder.AudioSource.VOICE_COMMUNICATION) return "voip";
        } catch (Throwable ignored) { }
        return "other";
    }

    /** 最近前台应用的包名（占麦时附在事件上，帮助判断是谁）；查不到返回空。 */
    private String topPkg() {
        try {
            UsageStatsManager um = (UsageStatsManager) getSystemService(USAGE_STATS_SERVICE);
            long now = System.currentTimeMillis();
            UsageEvents ev = um.queryEvents(now - 1_800_000L, now);
            UsageEvents.Event e = new UsageEvents.Event();
            String top = "";
            while (ev.hasNextEvent()) {
                ev.getNextEvent(e);
                if (e.getEventType() == UsageEvents.Event.ACTIVITY_RESUMED) top = e.getPackageName();
                else if (e.getEventType() == UsageEvents.Event.ACTIVITY_PAUSED && e.getPackageName().equals(top)) top = "";
            }
            return top;
        } catch (Throwable t) { return ""; }
    }

    private void registerCb() {
        try {
            cb = new AudioManager.AudioRecordingCallback() {
                @Override public void onRecordingConfigChanged(List<AudioRecordingConfiguration> configs) {
                    AudioRecord r = ar;
                    if (r == null || configs == null) return;
                    try {
                        int sid = r.getAudioSessionId();
                        for (AudioRecordingConfiguration c : configs) {
                            if (c.getClientAudioSessionId() == sid) { cbSilenced = android.os.Build.VERSION.SDK_INT >= 29 && c.isClientSilenced(); return; }
                        }
                    } catch (Throwable ignored) { }
                }
            };
            ((AudioManager) getSystemService(AUDIO_SERVICE)).registerAudioRecordingCallback(cb, new Handler(Looper.getMainLooper()));
        } catch (Throwable t) { Store.log(this, "rec 注册占麦回调失败 " + t); }
    }

    private void unregisterCb() {
        try { if (cb != null) ((AudioManager) getSystemService(AUDIO_SERVICE)).unregisterAudioRecordingCallback(cb); } catch (Throwable ignored) { }
        cb = null;
    }

    // ---------- 段与编码 ----------

    private static String stamp(long t) { return new SimpleDateFormat("yyyyMMdd_HHmmss", Locale.US).format(new Date(t)); }

    private void openSegment(long frameIdx, String why, long startMs) {
        Seg s = new Seg();
        try {
            File dir = Rec.dayDir(this, startMs);
            long t = startMs;
            File f;
            do { f = new File(dir, "rec_" + stamp(t) + ".aac"); t += 1000; } while (f.exists() || new File(dir, f.getName().replace(".aac", ".m4a")).exists());
            s.file = f; s.name = f.getName().replace(".aac", ".m4a"); s.startMs = startMs;
            s.out = new BufferedOutputStream(new FileOutputStream(f), 32768);   // 一块（半秒到几秒）写一次盘，见 writePcm 末尾
            MediaFormat fmt = MediaFormat.createAudioFormat(MediaFormat.MIMETYPE_AUDIO_AAC, rate, 1);
            fmt.setInteger(MediaFormat.KEY_AAC_PROFILE, MediaCodecInfo.CodecProfileLevel.AACObjectLC);
            fmt.setInteger(MediaFormat.KEY_BIT_RATE, kbps * 1000);
            fmt.setInteger(MediaFormat.KEY_MAX_INPUT_SIZE, 32768);
            s.enc = MediaCodec.createEncoderByType(MediaFormat.MIMETYPE_AUDIO_AAC);
            s.enc.configure(fmt, null, null, MediaCodec.CONFIGURE_FLAG_ENCODE);
            s.enc.start();
            seg = s; segFirstFrame = frameIdx; curName = f.getName();
            if ("start".equals(why)) {
                everStarted = true;
                pauseReason = ""; pauseBy = ""; pauseTs = 0;
                Timeline.addAt(this, startMs, "rec", "rec_start", Report.jo("file", s.name, "offset_ms", 0, "why", startWhy, "source", srcName, "bitrate_kbps", kbps, "rate", rate));
                lastEvent = "rec_start";
            } else if ("switch".equals(why)) {
                Timeline.addAt(this, startMs, "rec", "rec_file_switch", Report.jo("from", switchFrom, "from_end_offset_ms", switchOff, "file", s.name, "offset_ms", 0, "reason", switchReason));
                lastEvent = "rec_file_switch";
                switchReason = ""; switchFrom = "";
            } else if ("resume".equals(why)) {
                Timeline.addAt(this, startMs, "rec", "rec_resume", Report.jo("file", s.name, "offset_ms", 0, "reason", pauseReason.isEmpty() ? "other" : pauseReason, "paused_ms", pauseTs > 0 ? Math.max(0, startMs - pauseTs) : 0));
                lastEvent = "rec_resume";
                pauseReason = ""; pauseBy = ""; pauseTs = 0;
            }
            Store.log(this, "rec 开段 " + f.getName() + " why=" + why + " src=" + srcName + " " + kbps + "kbps");
        } catch (Throwable t) {
            lastErr = String.valueOf(t);
            Store.log(this, "rec 开段失败 " + t);
            Timeline.add(this, "rec", "rec_error", Report.jo("stage", "open_segment", "error", lastErr));
            try { if (s.enc != null) s.enc.release(); } catch (Throwable ignored) { }
            try { if (s.out != null) s.out.close(); } catch (Throwable ignored) { }
            seg = null;
            throw new RuntimeException(t);
        }
    }

    private void writePcm(short[] buf, int n) {
        Seg s = seg;
        byte[] b = new byte[n * 2];
        for (int i = 0; i < n; i++) { b[2 * i] = (byte) (buf[i] & 0xff); b[2 * i + 1] = (byte) ((buf[i] >> 8) & 0xff); }
        int off = 0;
        long busySinceMs = 0L;
        MediaCodec.BufferInfo bi = new MediaCodec.BufferInfo();
        while (off < b.length && !quit) {
            int idx = s.enc.dequeueInputBuffer(20_000);
            if (idx < 0) {
                drain(s, bi);
                long nowMs = SystemClock.elapsedRealtime();
                if (busySinceMs == 0L) busySinceMs = nowMs;
                else if (nowMs - busySinceMs > 2000L) throw new RuntimeException("aac encoder input timeout");
                continue;
            }
            busySinceMs = 0L;
            ByteBuffer ib = s.enc.getInputBuffer(idx);
            ib.clear();
            int len = Math.min(ib.capacity(), b.length - off);
            ib.put(b, off, len);
            long ptsUs = (s.frames + off / 2) * 1_000_000L / rate;
            s.enc.queueInputBuffer(idx, 0, len, ptsUs, 0);
            off += len;
            drain(s, bi);
        }
        s.frames += n;
        try { s.out.flush(); } catch (Throwable e) { lastErr = String.valueOf(e); }
    }

    private void drain(Seg s, MediaCodec.BufferInfo bi) {
        while (true) {
            int o = s.enc.dequeueOutputBuffer(bi, 0);
            if (o >= 0) {
                ByteBuffer ob = s.enc.getOutputBuffer(o);
                if ((bi.flags & MediaCodec.BUFFER_FLAG_CODEC_CONFIG) == 0 && bi.size > 0) {
                    byte[] d = new byte[bi.size + 7];
                    adts(d);
                    ob.position(bi.offset); ob.limit(bi.offset + bi.size);
                    ob.get(d, 7, bi.size);
                    try { s.out.write(d); s.bytes += d.length; } catch (Throwable e) { lastErr = String.valueOf(e); }
                }
                boolean end = (bi.flags & MediaCodec.BUFFER_FLAG_END_OF_STREAM) != 0;
                s.enc.releaseOutputBuffer(o, false);
                if (end) { s.eos = true; return; }
            } else if (o == MediaCodec.INFO_TRY_AGAIN_LATER) return;
            // INFO_OUTPUT_FORMAT_CHANGED / BUFFERS_CHANGED 忽略
        }
    }

    private static final int[] ADTS_RATES = {96000, 88200, 64000, 48000, 44100, 32000, 24000, 22050, 16000, 12000, 11025, 8000, 7350};

    /** 把 7 个字节的 ADTS 头写在 h 的最前面，h 的其余部分是这一帧的数据。 */
    private void adts(byte[] h) {
        int len = h.length, fi = 8;
        for (int i = 0; i < ADTS_RATES.length; i++) if (ADTS_RATES[i] == rate) { fi = i; break; }
        int profile = 2, chan = 1;
        h[0] = (byte) 0xFF; h[1] = (byte) 0xF1;
        h[2] = (byte) (((profile - 1) << 6) | (fi << 2) | (chan >> 2));
        h[3] = (byte) (((chan & 3) << 6) | (len >> 11));
        h[4] = (byte) ((len & 0x7FF) >> 3);
        h[5] = (byte) (((len & 7) << 5) | 0x1F);
        h[6] = (byte) 0xFC;
    }

    /** 关当前段：EOS 排空 → 写 segments.jsonl → 后台转 m4a。emit=true 时同时写 rec_pause（人工暂停/换参数用的简单路径）。 */
    private void closeSegment(String endReason, String reason, boolean emit) {
        Seg s = seg;
        if (s == null) return;
        seg = null;
        long endMs = anchorMs + framesRead * 1000L / Math.max(1, rate);
        long durMs = s.frames * 1000L / rate;
        try {
            MediaCodec.BufferInfo bi = new MediaCodec.BufferInfo();
            int idx = s.enc.dequeueInputBuffer(200_000);
            if (idx >= 0) s.enc.queueInputBuffer(idx, 0, 0, s.frames * 1_000_000L / rate, MediaCodec.BUFFER_FLAG_END_OF_STREAM);
            long until = System.currentTimeMillis() + 1500;
            while (!s.eos && System.currentTimeMillis() < until) { drain(s, bi); if (!s.eos) { try { Thread.sleep(20); } catch (InterruptedException ignored) { } } }
        } catch (Throwable t) { Store.log(this, "rec 收尾编码器异常 " + t); }
        try { s.enc.stop(); } catch (Throwable ignored) { }
        try { s.enc.release(); } catch (Throwable ignored) { }
        try { s.out.flush(); s.out.close(); } catch (Throwable ignored) { }
        curName = "";
        try {
            Rec.appendSegment(this, s.startMs, Report.jo("file", s.name, "start_ms", s.startMs, "end_ms", s.startMs + durMs, "dur_ms", durMs, "bytes", s.bytes,
                    "source", srcName, "bitrate_kbps", kbps, "rate", rate, "end_reason", endReason, "m4a", false, "filled_ms", s.filledMs));
        } catch (Throwable ignored) { }
        if (emit) {
            Timeline.addAt(this, System.currentTimeMillis(), "rec", "rec_pause", Report.jo("file", s.name, "offset_ms", durMs, "reason", reason.isEmpty() ? "other" : reason));
            Rec.countPause(this, System.currentTimeMillis(), reason.isEmpty() ? "other" : reason);
            lastEvent = "rec_pause";
            paused = true; pauseReason = reason; pauseTs = System.currentTimeMillis();
        }
        final File aac = s.file;
        final File m4a = new File(s.file.getParentFile(), s.name);
        final long startForMark = s.startMs;
        final Context c = this;
        try {
            remuxer.execute(new Runnable() {
                @Override public void run() {
                    try {
                        if (Rec.remuxAtomic(c, aac, m4a)) Rec.markM4a(c, startForMark, m4a.getName(), 0, m4a.length());
                    } catch (Throwable t) { Store.log(c, "rec 转 m4a 异常 " + t); }
                }
            });
        } catch (Throwable ignored) { }
    }

    /** 上次进程被杀留下的运行记录：补 rec_lost 与 segments.jsonl 条目（.aac 稍后由清扫转 m4a）。 */
    private void recoverLost() {
        try {
            JSONObject prev = Rec.readState(this);
            if (prev == null || !prev.optBoolean("service_running", false)) return;
            long beat = prev.optLong("last_beat_ms", 0);
            if (beat <= 0) return;
            long now = System.currentTimeMillis();
            String file = prev.optString("file", "");
            long segStart = prev.optLong("seg_start_ms", 0);
            long off = prev.optLong("offset_ms", 0);
            String st = prev.optString("state", "");
            Timeline.addAt(this, now, "rec", "rec_lost", Report.jo("file", file, "last_beat_ms", beat, "from_ms", beat, "to_ms", now, "reason", "process_died", "prev_state", st));
            if (!file.isEmpty() && segStart > 0 && ("recording".equals(st))) {
                Rec.appendSegment(this, segStart, Report.jo("file", file, "start_ms", segStart, "end_ms", segStart + off, "dur_ms", off, "bytes", -1,
                        "source", prev.optString("source", ""), "bitrate_kbps", prev.optInt("bitrate_kbps", 0), "rate", prev.optInt("rate", 0), "end_reason", "lost", "m4a", false, "approx", true));
            }
            Store.log(this, "rec 上次运行被打断：最后心跳 " + Store.iso(beat) + " 文件 " + file);
            lastEvent = "rec_lost";
        } catch (Throwable t) { Store.log(this, "rec 恢复检查异常 " + t); }
    }

    private void finish() {
        long now = System.currentTimeMillis();
        String reason = stopReason.isEmpty() ? "error" : stopReason;
        try {
            String file = seg != null ? seg.name : curName;
            long off = seg != null ? seg.frames * 1000L / rate : 0;
            boolean had = seg != null || everStarted;
            if (seg != null) closeSegment("stop", reason, false);
            if (had) {
                Timeline.addAt(this, now, "rec", "rec_stop", Report.jo("file", file, "offset_ms", off, "reason", reason));
                lastEvent = "rec_stop";
            }
        } catch (Throwable t) { Store.log(this, "rec 收尾异常 " + t); }
        releaseAudio();
        unregisterCb();
        String st = "night".equals(reason) ? "night" : ("manual".equals(reason) ? "stopped" : ("disabled".equals(reason) ? "off" : ("killed".equals(reason) ? "down" : "error")));
        writeState(false, st, "停止：" + reason, now);
        Store.log(this, "rec 服务结束 reason=" + reason);
        try { stopForeground(true); } catch (Throwable ignored) { }
        try { stopSelf(); } catch (Throwable ignored) { }
    }

    // ---------- 音源 A/B 实测（诊断用）：同时开 4 路不同音源，各存一份 16k 单声道 wav，同一环境同一时刻，方便转写对比 ----------

    private volatile boolean abRunning = false;
    private volatile long simUntil = 0;
    private volatile String simReason = "other";

    /** 测试用：假装被占麦 secs 秒（reason=call|voip|other），走和真占麦完全相同的暂停/恢复路径。 */
    void simSilence(int secs, String reason) { simReason = reason == null || reason.isEmpty() ? "other" : reason; simUntil = System.currentTimeMillis() + secs * 1000L; }


    boolean startAb(final int secs, final boolean seq) {
        if (abRunning) return false;
        abRunning = true;
        final Context c = this;
        Thread t = new Thread(new Runnable() {
            @Override public void run() {
                final String[] names = {"mic", "voice_recognition", "camcorder", "unprocessed"};
                final int[] srcs = {MediaRecorder.AudioSource.MIC, MediaRecorder.AudioSource.VOICE_RECOGNITION, MediaRecorder.AudioSource.CAMCORDER, MediaRecorder.AudioSource.UNPROCESSED};
                long[] n = new long[4];
                double[] sumsq = new double[4];
                int[] peak = new int[4];
                java.util.ArrayList<java.util.ArrayList<Float>> frames = new java.util.ArrayList<>();
                for (int i = 0; i < 4; i++) frames.add(new java.util.ArrayList<Float>());
                long t0 = System.currentTimeMillis();
                File dir = new File(Rec.recDir(c), "ab");
                dir.mkdirs();
                String tag = stamp(t0) + (seq ? "_seq" : "");
                JSONObject sum = new JSONObject();
                int[][] groups = seq ? new int[][]{{0}, {1}, {2}, {3}} : new int[][]{{0, 1, 2, 3}};
                int per = seq ? Math.max(5, secs / 4) : secs;
                try {
                    for (int[] g : groups) {
                        AudioRecord[] rs = new AudioRecord[4];
                        FileOutputStream[] os = new FileOutputStream[4];
                        for (int i : g) {
                            try {
                                rs[i] = new AudioRecord.Builder().setAudioSource(srcs[i])
                                        .setAudioFormat(new AudioFormat.Builder().setEncoding(AudioFormat.ENCODING_PCM_16BIT).setSampleRate(16000).setChannelMask(AudioFormat.CHANNEL_IN_MONO).build())
                                        .setBufferSizeInBytes(16000 * 2 * 4).build();
                                if (rs[i].getState() != AudioRecord.STATE_INITIALIZED) { rs[i].release(); rs[i] = null; sum.put(names[i] + "_error", "未初始化"); continue; }
                                os[i] = new FileOutputStream(new File(dir, "ab_" + tag + "_" + names[i] + ".wav"));
                                os[i].write(new byte[44]);
                                rs[i].startRecording();
                            } catch (Throwable e) { rs[i] = null; sum.put(names[i] + "_error", String.valueOf(e)); }
                        }
                        short[] buf = new short[1600];
                        long end = System.currentTimeMillis() + per * 1000L;
                        while (System.currentTimeMillis() < end && !quit) {
                            for (int i : g) {
                                if (rs[i] == null) continue;
                                int r = rs[i].read(buf, 0, buf.length, AudioRecord.READ_NON_BLOCKING);
                                if (r <= 0) continue;
                                byte[] b = new byte[r * 2];
                                double ss = 0;
                                for (int k = 0; k < r; k++) { b[2 * k] = (byte) (buf[k] & 0xff); b[2 * k + 1] = (byte) ((buf[k] >> 8) & 0xff); int a = Math.abs(buf[k]); if (a > peak[i]) peak[i] = a; ss += (double) buf[k] * buf[k]; }
                                os[i].write(b);
                                n[i] += r; sumsq[i] += ss;
                                frames.get(i).add((float) Math.sqrt(ss / r));
                            }
                            try { Thread.sleep(40); } catch (InterruptedException ignored) { }
                        }
                        for (int i : g) {
                            try { if (rs[i] != null) { rs[i].stop(); rs[i].release(); } } catch (Throwable ignored) { }
                            try {
                                if (os[i] != null) {
                                    os[i].close();
                                    java.io.RandomAccessFile f = new java.io.RandomAccessFile(new File(dir, "ab_" + tag + "_" + names[i] + ".wav"), "rw");
                                    long dl = n[i] * 2;
                                    byte[] h = new byte[44];
                                    ByteBuffer bb = ByteBuffer.wrap(h).order(java.nio.ByteOrder.LITTLE_ENDIAN);
                                    bb.put("RIFF".getBytes()).putInt((int) (36 + dl)).put("WAVEfmt ".getBytes()).putInt(16).putShort((short) 1).putShort((short) 1).putInt(16000).putInt(32000).putShort((short) 2).putShort((short) 16).put("data".getBytes()).putInt((int) dl);
                                    f.seek(0); f.write(h); f.close();
                                }
                            } catch (Throwable ignored) { }
                        }
                    }
                    for (int i = 0; i < 4; i++) {
                        java.util.ArrayList<Float> fl = frames.get(i);
                        if (fl.isEmpty()) continue;
                        java.util.Collections.sort(fl);
                        double p10 = fl.get(fl.size() / 10), p90 = fl.get(fl.size() * 9 / 10);
                        sum.put(names[i], Report.jo("samples", n[i], "rms", n[i] == 0 ? 0 : Math.sqrt(sumsq[i] / n[i]), "peak", peak[i], "noise_p10", p10, "speech_p90", p90, "snr_db", p10 > 0 ? 20 * Math.log10(p90 / p10) : 0));
                    }
                } catch (Throwable e) {
                    try { sum.put("error", String.valueOf(e)); } catch (Throwable ignored) { }
                } finally {
                    try {
                        sum.put("start_ms", t0).put("secs", secs).put("tag", tag).put("seq", seq);
                        try (FileOutputStream w = new FileOutputStream(new File(dir, "ab_" + tag + "_summary.json"))) { w.write(sum.toString(1).getBytes("UTF-8")); }
                    } catch (Throwable ignored) { }
                    Timeline.add(c, "rec", "rec_ab", sum);
                    abRunning = false;
                }
            }
        }, "gc-rec-ab");
        t.start();
        return true;
    }

    // ---------- 状态文件与通知 ----------

    private void setState(String s, String reason, long since) {
        boolean changed = !s.equals(state);
        if (changed) { state = s; stateSince = System.currentTimeMillis(); }
        boolean rc = !reason.equals(stateReason);
        stateReason = reason;
        if (changed || rc) { writeState(true); updateNotifSoon(); }
    }

    private void updateNotifSoon() { lastNotif = 0; }

    private void writeState(boolean running) { writeState(running, state, stateReason, System.currentTimeMillis()); }

    private void writeState(boolean running, String st, String reason, long now) {
        try {
            JSONObject o = new JSONObject();
            Seg s = seg;
            o.put("service_running", running).put("last_beat_ms", now).put("state", st).put("state_reason", reason)
                    .put("since_ms", stateSince == 0 ? now : stateSince)
                    .put("source", srcName).put("bitrate_kbps", kbps).put("rate", rate)
                    .put("silenced", paused && !manualPause).put("pause_reason", pauseReason).put("pause_since_ms", pauseTs).put("by", pauseBy)
                    .put("max_drift_ms", maxDriftMs).put("last_drift_ms", lastDriftMs).put("lost_ms", lostMs).put("last_event", lastEvent).put("last_error", lastErr);
            if (s != null) o.put("file", s.name).put("seg_start_ms", s.startMs).put("offset_ms", s.frames * 1000L / rate);
            File tmp = new File(Rec.recDir(this), "state.json.tmp");
            try (FileOutputStream w = new FileOutputStream(tmp)) { w.write(o.toString(1).getBytes("UTF-8")); }
            tmp.renameTo(new File(Rec.recDir(this), "state.json"));
        } catch (Throwable ignored) { }
    }

    private Notification buildNotif(String title, String text) {
        NotificationManager nm = getSystemService(NotificationManager.class);
        if (nm.getNotificationChannel(CH) == null) nm.createNotificationChannel(new NotificationChannel(CH, "全天录音", NotificationManager.IMPORTANCE_LOW));
        PendingIntent open = PendingIntent.getActivity(this, 4, new Intent(this, MainActivity.class), PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
        return new Notification.Builder(this, CH).setContentTitle(title).setContentText(text).setSmallIcon(Notifs.statIcon(this))
                .setOngoing(true).setShowWhen(false).setContentIntent(open).build();
    }

    private volatile String shownNotif = "";

    private void updateNotif() {
        try {
            JSONObject st = Rec.status(this);
            long ms = st.optLong("today_rec_ms", 0);
            String dur = (ms / 3600_000L) + "小时" + ((ms / 60_000L) % 60) + "分";
            String title = "Daily Pilot · " + (paused ? "录音暂停中" : "recording".equals(state) ? "正在录音" : "night".equals(state) ? "夜里不录音"
                    : "stopped".equals(state) ? "录音已停止" : "error".equals(state) ? "录音出错" : "录音启动中");
            String text = (paused ? pauseText() + " · " : "") + "今天已录 " + dur + (seg != null ? " · 当前段 " + seg.name.replace("rec_", "").replace(".m4a", "") : "");
            if ((title + text).equals(shownNotif)) return;
            shownNotif = title + text;
            ((NotificationManager) getSystemService(NOTIFICATION_SERVICE)).notify(NID, buildNotif(title, text));
        } catch (Throwable ignored) { }
    }
}
