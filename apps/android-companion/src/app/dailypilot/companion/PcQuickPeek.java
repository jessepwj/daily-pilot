package app.dailypilot.companion;

import android.content.Context;
import android.graphics.ImageFormat;
import android.graphics.Rect;
import android.graphics.YuvImage;
import android.media.Image;
import android.media.MediaCodec;
import android.media.MediaFormat;
import android.os.Build;
import android.os.SystemClock;
import android.util.Base64;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.nio.ByteBuffer;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;

import ren.onekb.openuu.NativeCallbackListener;
import ren.onekb.openuu.OpenUUNativeBridge;

/**
 * 零持续视频流的 OpenUU 单帧静图兜底抓取器。
 *
 * 当电脑 AI Hub 的 HTTP 截图因 macOS 宿主权限暂不可用时，借用已授权的 OpenUU 主机端
 * 建立一次极短连接，收到首个完整关键帧后用 MediaCodec 离屏解出 YUV Image 并压缩为 JPEG，
 * 随后立即断开并销毁 native runtime（总超时 <= 7 秒，不留任何后台流）。
 */
final class PcQuickPeek {
    private static final int CODEC_H264 = 1;
    private static final int CODEC_HEVC = 2;
    private static final int FULL_DESKTOP_WINDOW_ID = 0x7FFF_FFFE;
    private static final byte[] START_CODE_4 = {0, 0, 0, 1};

    private PcQuickPeek() { }

    static JSONObject captureOnce(Context ctx, String hostId) {
        if (!OpenUUNativeBridge.ensureLoaded()) {
            return err("native_unavailable", "原生远控库未加载：" + OpenUUNativeBridge.loadError());
        }
        if (PcRemoteActivity.isActive) {
            return err("remote_active", "当前正在实时远控中");
        }
        JSONObject host = PcHosts.getById(ctx, hostId);
        if (host == null) return err("no_host", "未找到电脑配置");

        long t0 = SystemClock.elapsedRealtime();
        Context app = ctx.getApplicationContext();
        PcTabView.initNativeContextOnce(app);

        final CountDownLatch done = new CountDownLatch(1);
        final AtomicBoolean gotFrame = new AtomicBoolean(false);
        final AtomicBoolean streamStarted = new AtomicBoolean(false);
        final String[] resultDataUrl = {null};
        final String[] resultErr = {"超时未收到桌面首帧"};
        final long[] handleRef = {0L};
        final Object decLock = new Object();
        final byte[][] csd = new byte[3][]; // vps, sps, pps

        try {
            int port = host.optInt("port", PcHosts.DEFAULT_PORT);
            String pin = host.optString("pin", "");
            int tailscaleMode = PcHosts.prefs(app).optInt("tailscale_mode", 1);
            try { OpenUUNativeBridge.nativeSetTailscaleMode(tailscaleMode); } catch (Throwable ignored) { }

            String devName = "DailyPilot-Peek-" + (Build.MODEL == null ? "Android" : Build.MODEL);
            long h = OpenUUNativeBridge.nativeCreateRuntime(devName, new NativeCallbackListener() {
                @Override public void onControl(String json) {
                    if (done.getCount() == 0 || json == null) return;
                    try {
                        JSONObject o = new JSONObject(json);
                        String type = o.optString("type", "");
                        if (("window_list".equals(type) || "link_quality".equals(type) || "connected".equals(type)) && streamStarted.compareAndSet(false, true)) {
                            long lh = handleRef[0];
                            if (lh != 0L) {
                                OpenUUNativeBridge.nativeStartRemoteSession(lh, PcRemoteEngine.FULL_DESKTOP_BUNDLE_ID, FULL_DESKTOP_WINDOW_ID);
                                OpenUUNativeBridge.nativeRequestKeyframe(lh, FULL_DESKTOP_WINDOW_ID);
                            }
                        } else if ("auth_failed".equals(type)) {
                            resultErr[0] = "访问密码 PIN 校验失败";
                            done.countDown();
                        }
                    } catch (Throwable ignored) { }
                }

                @Override public void onVideo(int codec, int flags, int windowId, long timestampUs, int width, int height, byte[] data) {
                    if (gotFrame.get() || data == null || data.length < 16) return;
                    if (width < 64 || height < 64) return;
                    synchronized (decLock) {
                        if (gotFrame.get()) return;
                        byte[] annexB = ensureAnnexB(data);
                        extractCsd(codec, annexB, csd);
                        if (codec == CODEC_HEVC && (csd[0] == null || csd[1] == null || csd[2] == null)) return;
                        if (codec == CODEC_H264 && (csd[1] == null || csd[2] == null)) return;
                        if ((flags & 0x01) == 0) return; // only decode IDR keyframe for instant clean frame

                        String jpgUrl = decodeKeyframeToJpegDataUrl(codec, width, height, annexB, csd, timestampUs);
                        if (jpgUrl != null) {
                            resultDataUrl[0] = jpgUrl;
                            gotFrame.set(true);
                            done.countDown();
                        }
                    }
                }

                @Override public void onAudio(int codec, int flags, int channels, int sampleRate, long timestampUs, byte[] data) { }
                @Override public void onStatus(String message) {
                    if (message != null && (message.contains("已连接") || message.contains("connected")) && streamStarted.compareAndSet(false, true)) {
                        long lh = handleRef[0];
                        if (lh != 0L) {
                            try {
                                OpenUUNativeBridge.nativeStartRemoteSession(lh, PcRemoteEngine.FULL_DESKTOP_BUNDLE_ID, FULL_DESKTOP_WINDOW_ID);
                                OpenUUNativeBridge.nativeRequestKeyframe(lh, FULL_DESKTOP_WINDOW_ID);
                            } catch (Throwable ignored) { }
                        }
                    }
                }
                @Override public void onProbeResult(String json) { }
            });
            if (h == 0L) return err("runtime_failed", "无法创建单帧抓图引擎");
            handleRef[0] = h;

            List<String> targets = candidateIps(host);
            if (targets.isEmpty()) {
                return err("no_addr", "缺少局域网或 Tailscale 地址");
            }
            boolean connectedCall = false;
            for (String ip : targets) {
                if (gotFrame.get()) break;
                int rc = OpenUUNativeBridge.nativeConnectClient(h, ip, port, pin);
                if (rc == 0) {
                    connectedCall = true;
                    // Also trigger full desktop shortly in case link_quality arrives late
                    if (done.await(3200, TimeUnit.MILLISECONDS)) break;
                    if (!streamStarted.get() && !gotFrame.get()) {
                        try {
                            OpenUUNativeBridge.nativeStartRemoteSession(h, PcRemoteEngine.FULL_DESKTOP_BUNDLE_ID, FULL_DESKTOP_WINDOW_ID);
                            OpenUUNativeBridge.nativeRequestKeyframe(h, FULL_DESKTOP_WINDOW_ID);
                        } catch (Throwable ignored) { }
                    }
                    if (done.await(2600, TimeUnit.MILLISECONDS)) break;
                }
            }
            if (!connectedCall) {
                resultErr[0] = "无法连接电脑端 OpenUU";
            }
        } catch (Throwable t) {
            resultErr[0] = t.getMessage() == null ? "单帧抓取异常" : t.getMessage();
        } finally {
            long lh = handleRef[0];
            handleRef[0] = 0L;
            if (lh != 0L) {
                try { OpenUUNativeBridge.nativeStopRemoteSession(lh, FULL_DESKTOP_WINDOW_ID); } catch (Throwable ignored) { }
                try { OpenUUNativeBridge.nativeDisconnect(lh); } catch (Throwable ignored) { }
                try { OpenUUNativeBridge.nativeDestroyRuntime(lh); } catch (Throwable ignored) { }
            }
        }

        if (resultDataUrl[0] != null) {
            int ms = (int) Math.max(1L, SystemClock.elapsedRealtime() - t0);
            try {
                return new JSONObject()
                        .put("ok", true)
                        .put("data_url", resultDataUrl[0])
                        .put("source", "OpenUU 单帧")
                        .put("ms", ms);
            } catch (Throwable ignored) { }
        }
        return err("peek_timeout", resultErr[0]);
    }

    private static List<String> candidateIps(JSONObject host) {
        List<String> out = new ArrayList<>();
        List<String> localIps = PcRemoteEngine.localIpv4Addresses();
        JSONArray lan = host.optJSONArray("lan_ips");
        if (lan != null) {
            for (int i = 0; i < lan.length(); i++) {
                String ip = lan.optString(i, "").trim();
                if (!ip.isEmpty() && sameLan(ip, localIps) && !out.contains(ip)) out.add(ip);
            }
        }
        String ts = host.optString("tailscale_ip", "").trim();
        if (!ts.isEmpty() && !out.contains(ts)) out.add(ts);
        if (lan != null) {
            for (int i = 0; i < lan.length(); i++) {
                String ip = lan.optString(i, "").trim();
                if (!ip.isEmpty() && !out.contains(ip)) out.add(ip);
            }
        }
        return out;
    }

    private static boolean sameLan(String ip, List<String> locals) {
        String[] p = ip.split("\\.");
        if (p.length != 4) return false;
        String pref = p[0] + "." + p[1] + "." + p[2] + ".";
        for (String l : locals) {
            if (l != null && l.startsWith(pref)) return true;
        }
        return false;
    }

    private static byte[] ensureAnnexB(byte[] data) {
        if (data.length >= 4 && data[0] == 0 && data[1] == 0 && (data[2] == 1 || (data[2] == 0 && data[3] == 1))) {
            return data;
        }
        // AVCC/HVCC fallback: 4-byte length-prefixed NALUs
        ByteArrayOutputStream out = new ByteArrayOutputStream(data.length + 16);
        int i = 0;
        while (i + 4 <= data.length) {
            int len = ((data[i] & 0xFF) << 24) | ((data[i + 1] & 0xFF) << 16) | ((data[i + 2] & 0xFF) << 8) | (data[i + 3] & 0xFF);
            i += 4;
            if (len <= 0 || i + len > data.length) return data;
            out.write(START_CODE_4, 0, 4);
            out.write(data, i, len);
            i += len;
        }
        return out.toByteArray();
    }

    private static void extractCsd(int codec, byte[] annexB, byte[][] csd) {
        int n = annexB.length;
        int i = 0;
        while (i < n - 4) {
            int scLen = startCodeLen(annexB, i);
            if (scLen == 0) { i++; continue; }
            int nalStart = i + scLen;
            int nalEnd = n;
            int j = nalStart;
            while (j < n - 3) {
                if (startCodeLen(annexB, j) > 0) { nalEnd = j; break; }
                j++;
            }
            if (nalEnd > nalStart) {
                byte[] nalu = new byte[4 + (nalEnd - nalStart)];
                System.arraycopy(START_CODE_4, 0, nalu, 0, 4);
                System.arraycopy(annexB, nalStart, nalu, 4, nalEnd - nalStart);
                if (codec == CODEC_HEVC) {
                    int t = (annexB[nalStart] >> 1) & 0x3F;
                    if (t == 32) csd[0] = nalu;
                    else if (t == 33) csd[1] = nalu;
                    else if (t == 34) csd[2] = nalu;
                } else {
                    int t = annexB[nalStart] & 0x1F;
                    if (t == 7) csd[1] = nalu;
                    else if (t == 8) csd[2] = nalu;
                }
            }
            i = nalEnd;
        }
    }

    private static int startCodeLen(byte[] d, int i) {
        if (i + 3 < d.length && d[i] == 0 && d[i + 1] == 0 && d[i + 2] == 0 && d[i + 3] == 1) return 4;
        if (i + 2 < d.length && d[i] == 0 && d[i + 1] == 0 && d[i + 2] == 1) return 3;
        return 0;
    }

    private static String decodeKeyframeToJpegDataUrl(int codec, int w, int h, byte[] frame, byte[][] csd, long ptsUs) {
        MediaCodec dec = null;
        try {
            String mime = codec == CODEC_HEVC ? MediaFormat.MIMETYPE_VIDEO_HEVC : MediaFormat.MIMETYPE_VIDEO_AVC;
            dec = MediaCodec.createDecoderByType(mime);
            MediaFormat fmt = MediaFormat.createVideoFormat(mime, w, h);
            if (codec == CODEC_HEVC) {
                ByteArrayOutputStream csd0 = new ByteArrayOutputStream();
                csd0.write(csd[0]);
                csd0.write(csd[1]);
                csd0.write(csd[2]);
                fmt.setByteBuffer("csd-0", ByteBuffer.wrap(csd0.toByteArray()));
            } else {
                fmt.setByteBuffer("csd-0", ByteBuffer.wrap(csd[1]));
                fmt.setByteBuffer("csd-1", ByteBuffer.wrap(csd[2]));
            }
            dec.configure(fmt, null, null, 0);
            dec.start();

            int inIdx = dec.dequeueInputBuffer(400_000L);
            if (inIdx >= 0) {
                ByteBuffer inBuf = dec.getInputBuffer(inIdx);
                if (inBuf != null) {
                    inBuf.clear();
                    inBuf.put(frame);
                    dec.queueInputBuffer(inIdx, 0, frame.length, ptsUs, 0);
                }
            }
            // Send EOS to flush single frame cleanly
            int eosIdx = dec.dequeueInputBuffer(200_000L);
            if (eosIdx >= 0) {
                dec.queueInputBuffer(eosIdx, 0, 0, ptsUs + 1, MediaCodec.BUFFER_FLAG_END_OF_STREAM);
            }

            MediaCodec.BufferInfo info = new MediaCodec.BufferInfo();
            long deadline = SystemClock.elapsedRealtime() + 1800L;
            while (SystemClock.elapsedRealtime() < deadline) {
                int outIdx = dec.dequeueOutputBuffer(info, 150_000L);
                if (outIdx >= 0) {
                    Image img = dec.getOutputImage(outIdx);
                    String res = null;
                    if (img != null) {
                        res = imageYuvToJpegDataUrl(img, 74);
                        img.close();
                    }
                    dec.releaseOutputBuffer(outIdx, false);
                    if (res != null) return res;
                    if ((info.flags & MediaCodec.BUFFER_FLAG_END_OF_STREAM) != 0) break;
                } else if (outIdx == MediaCodec.INFO_TRY_AGAIN_LATER) {
                    // keep waiting
                }
            }
        } catch (Throwable ignored) {
        } finally {
            if (dec != null) {
                try { dec.stop(); } catch (Throwable ignored) { }
                try { dec.release(); } catch (Throwable ignored) { }
            }
        }
        return null;
    }

    private static String imageYuvToJpegDataUrl(Image img, int quality) {
        int w = img.getWidth();
        int h = img.getHeight();
        Image.Plane[] planes = img.getPlanes();
        if (planes == null || planes.length < 3 || w <= 0 || h <= 0) return null;

        byte[] nv21 = new byte[w * h * 3 / 2];
        // Y plane
        ByteBuffer yBuf = planes[0].getBuffer();
        int yRowStride = planes[0].getRowStride();
        int yPixStride = planes[0].getPixelStride();
        int pos = 0;
        for (int r = 0; r < h; r++) {
            int rowStart = r * yRowStride;
            if (yPixStride == 1) {
                yBuf.position(rowStart);
                yBuf.get(nv21, pos, w);
                pos += w;
            } else {
                for (int c = 0; c < w; c++) {
                    nv21[pos++] = yBuf.get(rowStart + c * yPixStride);
                }
            }
        }
        // Interleaved VU (NV21)
        ByteBuffer uBuf = planes[1].getBuffer();
        ByteBuffer vBuf = planes[2].getBuffer();
        int uRowStride = planes[1].getRowStride();
        int uPixStride = planes[1].getPixelStride();
        int vRowStride = planes[2].getRowStride();
        int vPixStride = planes[2].getPixelStride();
        int cw = w / 2;
        int ch = h / 2;
        for (int r = 0; r < ch; r++) {
            int uRow = r * uRowStride;
            int vRow = r * vRowStride;
            for (int c = 0; c < cw; c++) {
                nv21[pos++] = vBuf.get(vRow + c * vPixStride);
                nv21[pos++] = uBuf.get(uRow + c * uPixStride);
            }
        }
        YuvImage yuv = new YuvImage(nv21, ImageFormat.NV21, w, h, null);
        ByteArrayOutputStream out = new ByteArrayOutputStream(64 * 1024);
        if (!yuv.compressToJpeg(new Rect(0, 0, w, h), quality, out)) return null;
        byte[] jpg = out.toByteArray();
        return "data:image/jpeg;base64," + Base64.encodeToString(jpg, Base64.NO_WRAP);
    }

    private static JSONObject err(String code, String msg) {
        JSONObject o = new JSONObject();
        try {
            o.put("ok", false);
            o.put("code", code);
            o.put("error", msg);
        } catch (Throwable ignored) { }
        return o;
    }
}
