package app.dailypilot.companion;

import android.media.AudioAttributes;
import android.media.AudioFormat;
import android.media.AudioTrack;
import android.media.MediaCodec;
import android.media.MediaCodecInfo;
import android.media.MediaFormat;
import android.os.Process;

import java.nio.ByteBuffer;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.atomic.AtomicBoolean;

/**
 * 原生低延迟远端音频播放（参考 OpenUU AudioStreamPlayer.kt 移植为纯 Java，兼容 Android 8.0–16）。
 * 支持 AAC-LC（codec=3）硬件/系统解码与 PCM S16LE（codec=1）直通至 48kHz 立体声 AudioTrack。
 */
final class PcAudioPlayer {
    private static final int CODEC_PCM_S16LE = 1;
    private static final int CODEC_AAC_LC = 3;
    private static final int AUDIO_FLAG_CONFIG = 0x02;
    private static final int MAX_QUEUED_PACKETS = 20;

    private static final class AudioPacket {
        final boolean stop;
        final int codec;
        final int channels;
        final int sampleRate;
        final long timestampUs;
        final byte[] data;

        AudioPacket(boolean stop, int codec, int channels, int sampleRate, long timestampUs, byte[] data) {
            this.stop = stop;
            this.codec = codec;
            this.channels = channels;
            this.sampleRate = sampleRate;
            this.timestampUs = timestampUs;
            this.data = data;
        }
    }

    private final ArrayBlockingQueue<AudioPacket> queue = new ArrayBlockingQueue<>(MAX_QUEUED_PACKETS + 4);
    private final AtomicBoolean muted = new AtomicBoolean(false);
    private final AtomicBoolean released = new AtomicBoolean(false);
    private final Thread worker;

    PcAudioPlayer() {
        worker = new Thread(this::runLoop, "dp-pc-audio");
        worker.setDaemon(true);
        worker.start();
    }

    void setMuted(boolean isMuted) {
        boolean prev = muted.getAndSet(isMuted);
        if (!prev && isMuted) {
            queue.clear();
            queue.offer(new AudioPacket(true, 0, 2, 48000, 0L, null));
        }
    }

    void stop() {
        queue.clear();
        queue.offer(new AudioPacket(true, 0, 2, 48000, 0L, null));
    }

    void release() {
        if (!released.compareAndSet(false, true)) return;
        queue.clear();
        queue.offer(new AudioPacket(true, 0, 2, 48000, 0L, null));
        worker.interrupt();
    }

    void submitFrame(int codec, int flags, int channels, int sampleRate, long timestampUs, byte[] data) {
        if (released.get() || muted.get()) return;
        if ((flags & AUDIO_FLAG_CONFIG) != 0 || data == null || data.length == 0) return;
        while (queue.size() >= MAX_QUEUED_PACKETS) {
            queue.poll();
        }
        int ch = channels < 1 ? 1 : Math.min(channels, 2);
        int sr = sampleRate > 0 ? sampleRate : 48000;
        queue.offer(new AudioPacket(false, codec, ch, sr, timestampUs, data));
    }

    private void runLoop() {
        try { Process.setThreadPriority(Process.THREAD_PRIORITY_URGENT_AUDIO); } catch (Throwable ignored) { }

        MediaCodec decoder = null;
        AudioTrack track = null;
        int decSr = 0, decCh = 0;
        int trackSr = 0, trackCh = 0;
        MediaCodec.BufferInfo info = new MediaCodec.BufferInfo();

        while (!released.get()) {
            AudioPacket pkt;
            try {
                pkt = queue.take();
            } catch (InterruptedException ie) {
                if (released.get()) break;
                continue;
            }
            if (pkt.stop) {
                if (track != null) {
                    try { track.pause(); track.flush(); track.release(); } catch (Throwable ignored) { }
                    track = null;
                    trackSr = 0;
                    trackCh = 0;
                }
                if (decoder != null) {
                    try { decoder.stop(); decoder.release(); } catch (Throwable ignored) { }
                    decoder = null;
                    decSr = 0;
                    decCh = 0;
                }
                continue;
            }
            if (muted.get() || pkt.data == null || pkt.data.length == 0) continue;

            try {
                if (pkt.codec == CODEC_PCM_S16LE) {
                    if (track == null || trackSr != pkt.sampleRate || trackCh != pkt.channels) {
                        track = recreateTrack(track, pkt.sampleRate, pkt.channels);
                        trackSr = pkt.sampleRate;
                        trackCh = pkt.channels;
                    }
                    if (track != null) {
                        track.write(pkt.data, 0, pkt.data.length);
                    }
                } else if (pkt.codec == CODEC_AAC_LC) {
                    if (decoder == null || decSr != pkt.sampleRate || decCh != pkt.channels) {
                        if (decoder != null) {
                            try { decoder.stop(); decoder.release(); } catch (Throwable ignored) { }
                        }
                        decoder = createAacDecoder(pkt.sampleRate, pkt.channels);
                        decSr = pkt.sampleRate;
                        decCh = pkt.channels;
                    }
                    if (decoder == null) continue;
                    int inIdx = decoder.dequeueInputBuffer(10_000L);
                    if (inIdx >= 0) {
                        ByteBuffer ib = decoder.getInputBuffer(inIdx);
                        if (ib != null) {
                            ib.clear();
                            if (ib.capacity() >= pkt.data.length) {
                                ib.put(pkt.data);
                                decoder.queueInputBuffer(inIdx, 0, pkt.data.length, pkt.timestampUs, 0);
                            } else {
                                decoder.queueInputBuffer(inIdx, 0, 0, pkt.timestampUs, 0);
                            }
                        }
                    }
                    int outIdx;
                    while ((outIdx = decoder.dequeueOutputBuffer(info, 2_000L)) >= 0) {
                        ByteBuffer ob = decoder.getOutputBuffer(outIdx);
                        if (ob != null && info.size > 0) {
                            byte[] pcm = new byte[info.size];
                            ob.position(info.offset);
                            ob.limit(info.offset + info.size);
                            ob.get(pcm);
                            if (track == null || trackSr != pkt.sampleRate || trackCh != pkt.channels) {
                                track = recreateTrack(track, pkt.sampleRate, pkt.channels);
                                trackSr = pkt.sampleRate;
                                trackCh = pkt.channels;
                            }
                            if (track != null) {
                                track.write(pcm, 0, pcm.length);
                            }
                        }
                        decoder.releaseOutputBuffer(outIdx, false);
                    }
                }
            } catch (Throwable t) {
                if (decoder != null) {
                    try { decoder.stop(); decoder.release(); } catch (Throwable ignored) { }
                    decoder = null;
                    decSr = 0;
                    decCh = 0;
                }
            }
        }

        if (track != null) {
            try { track.pause(); track.flush(); track.release(); } catch (Throwable ignored) { }
        }
        if (decoder != null) {
            try { decoder.stop(); decoder.release(); } catch (Throwable ignored) { }
        }
    }

    private static AudioTrack recreateTrack(AudioTrack old, int sr, int ch) {
        if (old != null) {
            try { old.pause(); old.flush(); old.release(); } catch (Throwable ignored) { }
        }
        int mask = ch == 1 ? AudioFormat.CHANNEL_OUT_MONO : AudioFormat.CHANNEL_OUT_STEREO;
        int minBuf = AudioTrack.getMinBufferSize(sr, mask, AudioFormat.ENCODING_PCM_16BIT);
        if (minBuf <= 0) return null;
        int targetBuf = Math.max(4096, minBuf * 2);
        AudioTrack t = new AudioTrack.Builder()
                .setAudioAttributes(new AudioAttributes.Builder()
                        .setUsage(AudioAttributes.USAGE_MEDIA)
                        .setContentType(AudioAttributes.CONTENT_TYPE_MOVIE)
                        .build())
                .setAudioFormat(new AudioFormat.Builder()
                        .setSampleRate(sr)
                        .setChannelMask(mask)
                        .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                        .build())
                .setBufferSizeInBytes(targetBuf)
                .setTransferMode(AudioTrack.MODE_STREAM)
                .build();
        t.play();
        return t;
    }

    private static MediaCodec createAacDecoder(int sr, int ch) {
        try {
            MediaCodec mc = MediaCodec.createDecoderByType(MediaFormat.MIMETYPE_AUDIO_AAC);
            MediaFormat fmt = MediaFormat.createAudioFormat(MediaFormat.MIMETYPE_AUDIO_AAC, sr, ch);
            fmt.setInteger(MediaFormat.KEY_AAC_PROFILE, MediaCodecInfo.CodecProfileLevel.AACObjectLC);
            fmt.setInteger(MediaFormat.KEY_IS_ADTS, 0);
            int srIdx = sampleRateIndex(sr);
            byte[] asc = new byte[]{(byte) ((2 << 3) | (srIdx >> 1)), (byte) (((srIdx & 1) << 7) | (ch << 3))};
            fmt.setByteBuffer("csd-0", ByteBuffer.wrap(asc));
            mc.configure(fmt, null, null, 0);
            mc.start();
            return mc;
        } catch (Throwable t) {
            return null;
        }
    }

    private static int sampleRateIndex(int sr) {
        int[] table = {96000, 88200, 64000, 48000, 44100, 32000, 24000, 22050, 16000, 12000, 11025, 8000, 7350};
        for (int i = 0; i < table.length; i++) {
            if (table[i] == sr) return i;
        }
        return 3; // 48000
    }
}
