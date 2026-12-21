package app.dailypilot.companion;

import android.media.MediaCodec;
import android.media.MediaCodecInfo;
import android.media.MediaCodecList;
import android.media.MediaFormat;
import android.os.Build;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.SystemClock;
import android.view.Surface;

import java.nio.ByteBuffer;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicLong;

/**
 * 原生低延迟 H.264 / HEVC 硬件视频解码器（参考 OpenUU VideoDecoderSurface.kt 移植为纯 Java，兼容 Android 8.0–16）。
 *
 * 特点：
 * 1. 独立 HandlerThread 解码 + 有界队列（拥塞时丢旧非关键帧保实时性）；
 * 2. 缓存 VPS/SPS/PPS 与最近一个 GOP（<=16 帧），Surface 刚挂上或横竖屏重建后立即重放避免黑屏；
 * 3. 丢帧/异常自动 350ms 防抖请求关键帧恢复；
 * 4. 针对 Retina 2x 名义分辨率用 <=1920 探测硬件解码能力，避免中端机误退回 CPU 软解。
 */
final class PcVideoDecoder {
    interface Listener {
        void onRequestKeyframe();
        void onFirstFrame(int width, int height, int actualWidth, int actualHeight);
        void onTelemetry(String codec, int fps, double bitrateMbps, int nominalW, int nominalH, int actualW, int actualH, long decodedFrames);
    }

    static final int CODEC_H264 = 1;
    static final int CODEC_HEVC = 2;
    private static final int FLAG_KEYFRAME = 0x01;
    private static final int MAX_PENDING_PACKETS = 32;
    private static final int MAX_CACHED_GOP_FRAMES = 16;
    private static final byte[] START_CODE_4 = {0, 0, 0, 1};

    private static final class Packet {
        final int codecType;
        final int flags;
        final long timestampUs;
        final int width;
        final int height;
        final byte[] data;
        final boolean isKeyframe;

        Packet(int codecType, int flags, long timestampUs, int width, int height, byte[] data) {
            this.codecType = codecType;
            this.flags = flags;
            this.timestampUs = timestampUs;
            this.width = width;
            this.height = height;
            this.data = data;
            this.isKeyframe = (flags & FLAG_KEYFRAME) != 0;
        }
    }

    private final Listener listener;
    private final HandlerThread thread;
    private final Handler handler;
    private final AtomicBoolean released = new AtomicBoolean(false);
    private final AtomicLong generation = new AtomicLong(0L);
    private final Object inboxLock = new Object();
    private final ArrayDeque<Packet> inbox = new ArrayDeque<>();
    private boolean drainScheduled;

    // 仅在 handler 线程读写
    private Surface surface;
    private MediaCodec codec;
    private int configuredCodecType;
    private int configuredWidth;
    private int configuredHeight;
    private int actualWidth;
    private int actualHeight;
    private byte[] cachedVps;
    private byte[] cachedSps;
    private byte[] cachedPps;
    private final ArrayList<Packet> cachedGop = new ArrayList<>();
    private boolean cachedGopTruncated;
    private boolean waitingForIdr = true;
    private boolean retryPending;
    private long nextKeyReqMs;
    private boolean firstFrameNotified;
    private long totalDecodedFrames;
    private long lastQueuedPtsUs;
    private long statsWindowStartMs;
    private int statsFramesInWindow;
    private long statsBytesInWindow;
    private long lastTelemetryEmitMs;
    private int currentFps;
    private double currentBitrateMbps;
    private int lastEmitNomW, lastEmitNomH, lastEmitActW, lastEmitActH;

    private final Runnable drainTask = this::drainInbox;
    private final Runnable retryKeyframeTask = () -> {
        if (released.get() || !retryPending) return;
        retryPending = false;
        requestRecoveryKeyframe();
    };

    PcVideoDecoder(Listener listener) {
        this.listener = listener;
        thread = new HandlerThread("dp-pc-video");
        thread.start();
        handler = new Handler(thread.getLooper());
    }

    void attachSurface(final Surface newSurface) {
        if (released.get()) return;
        handler.post(() -> {
            if (released.get()) return;
            if (newSurface == null || !newSurface.isValid()) {
                surface = null;
                waitingForIdr = true;
                stopAndReleaseCodec();
                return;
            }
            if (surface == newSurface) return;
            surface = newSurface;
            firstFrameNotified = false;
            totalDecodedFrames = 0L;
            stopAndReleaseCodec();
            waitingForIdr = true;
            cancelPendingKeyRetry();
            if (configuredCodecType != 0 && configuredWidth > 0 && configuredHeight > 0 && hasCachedCsd(configuredCodecType)) {
                if (configureCodecLocked(configuredCodecType, configuredWidth, configuredHeight)) {
                    if (!replayCachedGopLocked()) return;
                }
            }
            if (cachedGopTruncated) {
                requestRecoveryKeyframe();
            } else {
                awaitReference();
            }
        });
    }

    void resetStream() {
        if (released.get()) return;
        generation.incrementAndGet();
        synchronized (inboxLock) {
            inbox.clear();
        }
        handler.post(() -> {
            if (released.get()) return;
            stopAndReleaseCodec();
            cachedVps = null;
            cachedSps = null;
            cachedPps = null;
            cachedGop.clear();
            cachedGopTruncated = false;
            configuredCodecType = 0;
            configuredWidth = 0;
            configuredHeight = 0;
            waitingForIdr = true;
            nextKeyReqMs = 0L;
            cancelPendingKeyRetry();
            firstFrameNotified = false;
            totalDecodedFrames = 0L;
            lastQueuedPtsUs = 0L;
            statsWindowStartMs = 0L;
            statsFramesInWindow = 0;
            statsBytesInWindow = 0L;
            lastTelemetryEmitMs = 0L;
            currentFps = 0;
            currentBitrateMbps = 0.0;
            lastEmitNomW = 0;
            lastEmitNomH = 0;
            lastEmitActW = 0;
            lastEmitActH = 0;
        });
    }

    void requestIfWaiting() {
        if (released.get()) return;
        handler.post(() -> {
            if (!released.get() && surface != null && surface.isValid()) {
                awaitReference();
            }
        });
    }

    void submitFrame(int codecType, int flags, long timestampUs, int width, int height, byte[] data) {
        if (released.get() || data == null || data.length == 0) return;
        Packet pkt = new Packet(codecType, flags, timestampUs, width, height, data);
        boolean schedule;
        synchronized (inboxLock) {
            if (pkt.isKeyframe) {
                // 关键帧到来：清掉过期非关键帧，防止积压拉高延迟
                while (!inbox.isEmpty() && !inbox.peekLast().isKeyframe) {
                    inbox.removeLast();
                }
            }
            while (inbox.size() >= MAX_PENDING_PACKETS) {
                Packet dropped = inbox.pollFirst();
                if (dropped != null && !pkt.isKeyframe) {
                    // 标记丢参考帧，待 handler 线程拉关键帧
                }
            }
            inbox.addLast(pkt);
            schedule = !drainScheduled;
            if (schedule) drainScheduled = true;
        }
        if (schedule) handler.post(drainTask);
    }

    void release() {
        if (!released.compareAndSet(false, true)) return;
        synchronized (inboxLock) {
            inbox.clear();
            drainScheduled = false;
        }
        handler.post(() -> {
            cancelPendingKeyRetry();
            surface = null;
            cachedGop.clear();
            stopAndReleaseCodec();
            thread.quitSafely();
        });
    }

    private void drainInbox() {
        while (!released.get()) {
            Packet pkt;
            synchronized (inboxLock) {
                pkt = inbox.pollFirst();
                if (pkt == null) {
                    drainScheduled = false;
                    return;
                }
            }
            processPacket(pkt);
        }
    }

    private void cancelPendingKeyRetry() {
        if (retryPending) {
            handler.removeCallbacks(retryKeyframeTask);
            retryPending = false;
        }
    }

    private void requestRecoveryKeyframe() {
        waitingForIdr = true;
        if (retryPending) return;
        long now = SystemClock.uptimeMillis();
        if (now < nextKeyReqMs) {
            retryPending = true;
            handler.postDelayed(retryKeyframeTask, nextKeyReqMs - now);
        } else {
            nextKeyReqMs = now + 350L;
            if (listener != null) listener.onRequestKeyframe();
        }
    }

    private void awaitReference() {
        if (!waitingForIdr || retryPending || SystemClock.uptimeMillis() < nextKeyReqMs) return;
        requestRecoveryKeyframe();
        retryPending = true;
        handler.postDelayed(retryKeyframeTask, 700L);
    }

    private void processPacket(Packet pkt) {
        List<byte[]> nalus = splitAnnexBNalus(pkt.data);
        boolean csdChanged = false;
        boolean hasSlice = false;
        boolean isIdr = pkt.isKeyframe;

        for (byte[] nalu : nalus) {
            if (nalu.length == 0) continue;
            if (pkt.codecType == CODEC_HEVC) {
                int type = (nalu[0] >> 1) & 0x3F;
                if (type == 32) {
                    if (!Arrays.equals(cachedVps, nalu)) {
                        cachedVps = nalu;
                        csdChanged = true;
                    }
                } else if (type == 33) {
                    if (!Arrays.equals(cachedSps, nalu)) {
                        cachedSps = nalu;
                        csdChanged = true;
                    }
                } else if (type == 34) {
                    if (!Arrays.equals(cachedPps, nalu)) {
                        cachedPps = nalu;
                        csdChanged = true;
                    }
                } else if (type >= 0 && type <= 21) {
                    hasSlice = true;
                    if (type >= 16 && type <= 21) isIdr = true;
                }
            } else {
                int type = nalu[0] & 0x1F;
                if (type == 7) {
                    if (!Arrays.equals(cachedSps, nalu)) {
                        cachedSps = nalu;
                        csdChanged = true;
                    }
                } else if (type == 8) {
                    if (!Arrays.equals(cachedPps, nalu)) {
                        cachedPps = nalu;
                        csdChanged = true;
                    }
                } else if (type == 1 || type == 5) {
                    hasSlice = true;
                    if (type == 5) isIdr = true;
                }
            }
        }
        if (nalus.isEmpty()) {
            hasSlice = true;
        }

        int safeW = pkt.width > 0 ? pkt.width : Math.max(configuredWidth, 1280);
        int safeH = pkt.height > 0 ? pkt.height : Math.max(configuredHeight, 720);

        if (hasSlice) {
            if (isIdr || csdChanged || safeW != configuredWidth || safeH != configuredHeight) {
                cachedGop.clear();
                cachedGopTruncated = false;
                cachedGop.add(new Packet(pkt.codecType, pkt.flags | (isIdr ? FLAG_KEYFRAME : 0), pkt.timestampUs, safeW, safeH, pkt.data.clone()));
            } else if (!cachedGop.isEmpty() && cachedGop.size() < MAX_CACHED_GOP_FRAMES) {
                cachedGop.add(new Packet(pkt.codecType, pkt.flags, pkt.timestampUs, safeW, safeH, pkt.data.clone()));
            } else if (!cachedGop.isEmpty()) {
                cachedGopTruncated = true;
            }
        }

        boolean needsReconf = codec == null
                || pkt.codecType != configuredCodecType
                || safeW != configuredWidth
                || safeH != configuredHeight
                || csdChanged;

        if (needsReconf) {
            if (!hasCachedCsd(pkt.codecType) || surface == null || !surface.isValid()) {
                configuredCodecType = pkt.codecType;
                configuredWidth = safeW;
                configuredHeight = safeH;
                if (hasSlice && surface != null && surface.isValid()) awaitReference();
                return;
            }
            if (!configureCodecLocked(pkt.codecType, safeW, safeH)) {
                return;
            }
        }

        if (!hasSlice) return;
        if (waitingForIdr && !isIdr) {
            awaitReference();
            return;
        }

        MediaCodec active = codec;
        if (active == null) return;
        if (statsWindowStartMs == 0L) statsWindowStartMs = System.currentTimeMillis();
        try {
            if (!queueRawSliceLocked(active, pkt.data, pkt.timestampUs, isIdr)) {
                requestRecoveryKeyframe();
                return;
            }
            if (isIdr) {
                waitingForIdr = false;
                cancelPendingKeyRetry();
            }
            statsBytesInWindow += pkt.data.length;
            boolean empty;
            synchronized (inboxLock) { empty = inbox.isEmpty(); }
            drainOutputLocked(active, pkt.codecType, safeW, safeH, empty);
        } catch (Throwable t) {
            stopAndReleaseCodec();
            requestRecoveryKeyframe();
        }
    }

    private boolean replayCachedGopLocked() {
        MediaCodec active = codec;
        if (active == null || cachedGop.isEmpty()) return true;
        for (Packet p : cachedGop) {
            if (waitingForIdr && !p.isKeyframe) continue;
            try {
                if (!queueRawSliceLocked(active, p.data, p.timestampUs, p.isKeyframe)) {
                    requestRecoveryKeyframe();
                    return false;
                }
                if (p.isKeyframe) {
                    waitingForIdr = false;
                    cancelPendingKeyRetry();
                }
                drainOutputLocked(active, p.codecType, p.width, p.height, false);
            } catch (Throwable t) {
                requestRecoveryKeyframe();
                return false;
            }
        }
        return true;
    }

    private boolean queueRawSliceLocked(MediaCodec active, byte[] data, long ptsUs, boolean isIdr) {
        int inIdx = active.dequeueInputBuffer(12_000L);
        if (inIdx < 0) {
            drainOutputLocked(active, configuredCodecType, configuredWidth, configuredHeight, false);
            inIdx = active.dequeueInputBuffer(0L);
        }
        if (inIdx < 0) return false;
        ByteBuffer buf = active.getInputBuffer(inIdx);
        if (buf == null) return false;
        buf.clear();
        if (buf.capacity() < data.length) {
            active.queueInputBuffer(inIdx, 0, 0, ptsUs, 0);
            return false;
        }
        buf.put(data);
        int flags = isIdr ? MediaCodec.BUFFER_FLAG_KEY_FRAME : 0;
        active.queueInputBuffer(inIdx, 0, data.length, ptsUs, flags);
        lastQueuedPtsUs = ptsUs;
        return true;
    }

    private void drainOutputLocked(MediaCodec active, int codecType, int width, int height, boolean waitWhenEmpty) {
        MediaCodec.BufferInfo info = new MediaCodec.BufferInfo();
        long timeoutUs = totalDecodedFrames == 0L ? 8_000L : (totalDecodedFrames < 5L ? 3_000L : (waitWhenEmpty ? 2_500L : 0L));
        while (true) {
            int outIdx = active.dequeueOutputBuffer(info, timeoutUs);
            if (outIdx >= 0) {
                timeoutUs = 0L;
                boolean isVideo = (info.flags & (MediaCodec.BUFFER_FLAG_CODEC_CONFIG | MediaCodec.BUFFER_FLAG_END_OF_STREAM)) == 0;
                boolean render = isVideo && surface != null && surface.isValid();
                active.releaseOutputBuffer(outIdx, render);
                if (render) {
                    totalDecodedFrames++;
                    statsFramesInWindow++;
                    if (!firstFrameNotified) {
                        firstFrameNotified = true;
                        if (listener != null) listener.onFirstFrame(width, height, actualWidth, actualHeight);
                    }
                    maybeEmitTelemetry(codecType, width, height);
                }
            } else if (outIdx == MediaCodec.INFO_OUTPUT_FORMAT_CHANGED) {
                try {
                    MediaFormat outFmt = active.getOutputFormat();
                    int cropW = 0, cropH = 0;
                    if (outFmt.containsKey("crop-right") && outFmt.containsKey("crop-left")) {
                        cropW = outFmt.getInteger("crop-right") - outFmt.getInteger("crop-left") + 1;
                    }
                    if (outFmt.containsKey("crop-bottom") && outFmt.containsKey("crop-top")) {
                        cropH = outFmt.getInteger("crop-bottom") - outFmt.getInteger("crop-top") + 1;
                    }
                    actualWidth = cropW > 0 ? cropW : outFmt.getInteger(MediaFormat.KEY_WIDTH);
                    actualHeight = cropH > 0 ? cropH : outFmt.getInteger(MediaFormat.KEY_HEIGHT);
                } catch (Throwable ignored) { }
                timeoutUs = totalDecodedFrames == 0L ? 8_000L : 0L;
            } else {
                break;
            }
        }
    }

    private void maybeEmitTelemetry(int codecType, int width, int height) {
        long now = System.currentTimeMillis();
        long elapsed = Math.max(1L, now - statsWindowStartMs);
        if (elapsed >= 1000L) {
            currentFps = (int) Math.round((statsFramesInWindow * 1000.0) / elapsed);
            currentBitrateMbps = (statsBytesInWindow * 8.0) / (elapsed * 1000.0);
            statsWindowStartMs = now;
            statsFramesInWindow = 0;
            statsBytesInWindow = 0L;
        }
        boolean dimsChanged = width != lastEmitNomW || height != lastEmitNomH
                || actualWidth != lastEmitActW || actualHeight != lastEmitActH;
        if (totalDecodedFrames <= 5L || dimsChanged || now - lastTelemetryEmitMs >= 500L) {
            lastTelemetryEmitMs = now;
            lastEmitNomW = width;
            lastEmitNomH = height;
            lastEmitActW = actualWidth;
            lastEmitActH = actualHeight;
            if (listener != null) {
                listener.onTelemetry(
                        codecType == CODEC_HEVC ? "HEVC" : "H.264",
                        currentFps > 0 ? currentFps : statsFramesInWindow,
                        currentBitrateMbps,
                        width,
                        height,
                        actualWidth,
                        actualHeight,
                        totalDecodedFrames
                );
            }
        }
    }

    private boolean hasCachedCsd(int codecType) {
        return codecType == CODEC_HEVC
                ? (cachedVps != null && cachedSps != null && cachedPps != null)
                : (cachedSps != null && cachedPps != null);
    }

    private static int[] clampLongEdge(int w, int h, int maxEdge) {
        int longest = Math.max(w, h);
        if (longest <= maxEdge || longest <= 0) return new int[]{w, h};
        float scale = (float) maxEdge / (float) longest;
        int cw = Math.max(64, ((int) (w * scale) / 2) * 2);
        int ch = Math.max(64, ((int) (h * scale) / 2) * 2);
        return new int[]{cw, ch};
    }

    private String findPreferredDecoderName(String mime, int width, int height) {
        try {
            MediaCodecInfo[] infos = new MediaCodecList(MediaCodecList.REGULAR_CODECS).getCodecInfos();
            String swCandidate = null;
            boolean hwOk = false;
            int[] probe = clampLongEdge(width, height, 1920);
            for (MediaCodecInfo info : infos) {
                if (info.isEncoder()) continue;
                boolean supports = false;
                for (String t : info.getSupportedTypes()) {
                    if (t.equalsIgnoreCase(mime)) {
                        supports = true;
                        break;
                    }
                }
                if (!supports) continue;
                String name = info.getName().toLowerCase(Locale.US);
                boolean isSw;
                if (Build.VERSION.SDK_INT >= 29) {
                    isSw = info.isSoftwareOnly();
                } else {
                    isSw = name.startsWith("c2.android.") || name.startsWith("omx.google.");
                }
                MediaCodecInfo.VideoCapabilities vc = null;
                try {
                    MediaCodecInfo.CodecCapabilities cc = info.getCapabilitiesForType(mime);
                    if (cc != null) vc = cc.getVideoCapabilities();
                } catch (Throwable ignored) { }
                boolean exactOk = true;
                boolean probeOk = true;
                try {
                    if (vc != null) {
                        exactOk = vc.isSizeSupported(width, height);
                        probeOk = exactOk || vc.isSizeSupported(probe[0], probe[1]);
                    }
                } catch (Throwable ignored) { }
                if (isSw) {
                    if (swCandidate == null && (exactOk || probeOk)) swCandidate = info.getName();
                } else if (probeOk) {
                    hwOk = true;
                }
            }
            return hwOk ? null : swCandidate;
        } catch (Throwable ignored) {
            return null;
        }
    }

    private MediaFormat buildFormat(String mime, int codecType, int w, int h, boolean lowLatency) {
        MediaFormat fmt = MediaFormat.createVideoFormat(mime, w, h);
        fmt.setInteger(MediaFormat.KEY_PRIORITY, 0);
        if (lowLatency && Build.VERSION.SDK_INT >= 30) {
            fmt.setInteger("low-latency", 1);
        }
        if (codecType == CODEC_HEVC) {
            int total = 0;
            if (cachedVps != null) total += 4 + cachedVps.length;
            if (cachedSps != null) total += 4 + cachedSps.length;
            if (cachedPps != null) total += 4 + cachedPps.length;
            byte[] csd = new byte[total];
            int off = 0;
            for (byte[] n : new byte[][]{cachedVps, cachedSps, cachedPps}) {
                if (n == null) continue;
                System.arraycopy(START_CODE_4, 0, csd, off, 4);
                off += 4;
                System.arraycopy(n, 0, csd, off, n.length);
                off += n.length;
            }
            fmt.setByteBuffer("csd-0", ByteBuffer.wrap(csd));
        } else {
            if (cachedSps != null) {
                byte[] b = new byte[4 + cachedSps.length];
                System.arraycopy(START_CODE_4, 0, b, 0, 4);
                System.arraycopy(cachedSps, 0, b, 4, cachedSps.length);
                fmt.setByteBuffer("csd-0", ByteBuffer.wrap(b));
            }
            if (cachedPps != null) {
                byte[] b = new byte[4 + cachedPps.length];
                System.arraycopy(START_CODE_4, 0, b, 0, 4);
                System.arraycopy(cachedPps, 0, b, 4, cachedPps.length);
                fmt.setByteBuffer("csd-1", ByteBuffer.wrap(b));
            }
        }
        return fmt;
    }

    private boolean configureCodecLocked(int codecType, int width, int height) {
        stopAndReleaseCodec();
        Surface target = surface;
        if (target == null || !target.isValid()) return false;
        String mime = codecType == CODEC_HEVC ? MediaFormat.MIMETYPE_VIDEO_HEVC : MediaFormat.MIMETYPE_VIDEO_AVC;
        String preferred = findPreferredDecoderName(mime, width, height);

        ArrayList<int[]> tries = new ArrayList<>();
        if (Math.max(width, height) > 1920) {
            tries.add(clampLongEdge(width, height, 1920));
        }
        tries.add(new int[]{width, height});

        MediaCodec started = tryStartCodec(mime, codecType, target, preferred, tries);
        if (started == null && preferred != null) {
            started = tryStartCodec(mime, codecType, target, null, tries);
        }
        if (started == null) {
            stopAndReleaseCodec();
            return false;
        }
        codec = started;
        configuredCodecType = codecType;
        configuredWidth = width;
        configuredHeight = height;
        waitingForIdr = true;
        lastQueuedPtsUs = 0L;
        return true;
    }

    private MediaCodec tryStartCodec(String mime, int codecType, Surface target, String byName, List<int[]> tries) {
        boolean[] latOpts = Build.VERSION.SDK_INT >= 30 ? new boolean[]{true, false} : new boolean[]{false};
        for (int[] sz : tries) {
            for (boolean ll : latOpts) {
                MediaCodec mc = null;
                try {
                    mc = byName != null ? MediaCodec.createByCodecName(byName) : MediaCodec.createDecoderByType(mime);
                    mc.configure(buildFormat(mime, codecType, sz[0], sz[1], ll), target, null, 0);
                    mc.start();
                    return mc;
                } catch (Throwable t) {
                    if (mc != null) {
                        try { mc.release(); } catch (Throwable ignored) { }
                    }
                }
            }
        }
        return null;
    }

    private void stopAndReleaseCodec() {
        actualWidth = 0;
        actualHeight = 0;
        MediaCodec active = codec;
        codec = null;
        if (active == null) return;
        try { active.stop(); } catch (Throwable ignored) { }
        try { active.release(); } catch (Throwable ignored) { }
    }

    private static List<byte[]> splitAnnexBNalus(byte[] data) {
        int n = data.length;
        ArrayList<Integer> starts = new ArrayList<>(8);
        ArrayList<Integer> lens = new ArrayList<>(8);
        int i = 0;
        while (i + 3 <= n) {
            if (data[i] == 0 && data[i + 1] == 0) {
                if (i + 3 < n && data[i + 2] == 0 && data[i + 3] == 1) {
                    starts.add(i);
                    lens.add(4);
                    i += 4;
                    continue;
                } else if (data[i + 2] == 1) {
                    starts.add(i);
                    lens.add(3);
                    i += 3;
                    continue;
                }
            }
            i++;
        }
        if (starts.isEmpty()) return new ArrayList<>(0);
        ArrayList<byte[]> out = new ArrayList<>(starts.size());
        for (int idx = 0; idx < starts.size(); idx++) {
            int ps = starts.get(idx) + lens.get(idx);
            int pe = idx + 1 < starts.size() ? starts.get(idx + 1) : n;
            if (pe > ps) {
                out.add(Arrays.copyOfRange(data, ps, pe));
            }
        }
        return out;
    }
}
