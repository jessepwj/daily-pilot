package app.dailypilot.companion;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.content.Intent;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.Matrix;
import android.media.ExifInterface;
import android.net.Uri;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.util.Base64;
import android.view.View;
import android.view.ViewGroup;
import android.webkit.ConsoleMessage;
import android.webkit.JavascriptInterface;
import android.webkit.JsResult;
import android.webkit.RenderProcessGoneDetail;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;
import android.widget.Toast;

import app.dailypilot.companion.MainActivity.Ui;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

import ren.onekb.openuu.NativeCallbackListener;
import ren.onekb.openuu.OpenUUNativeBridge;

/**
 * 「电脑 / AI 指挥台」标签页：
 * - WebView 加载自带 assets/ui/pc.html（复用 swiss / aurora / pop 三套皮肤，禁止 WebView 直连外网）；
 * - 主体为手机原生文本优先 AI 会话流（Claude / 反重力 / Codex / Gemini），通过 PcHubClient 走私网/Tailscale 通道；
 * - 右侧常驻「看桌面」应急抽屉：秒抓静态截图（HTTP 优先，权限不足自动退回 OpenUU 单帧离屏抓取）、
 *   一键进入整屏桌面、直达指定桌面窗口（Ego 浏览器、AI 窗口等）。
 */
final class PcTabView {
    private static final String PAGE = "file:///android_asset/ui/pc.html";
    private static final int PICK_IMAGES_REQ = 7442;
    private static final int MAX_PICK_IMAGES = 4;
    private static final int SCAN_REQ = 7443;
    private static volatile boolean nativeCtxInited = false;

    interface Chrome { void barColor(int statusColor); }

    private final Activity act;
    private final FrameLayout root;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final ExecutorService hubPool = Executors.newCachedThreadPool();
    private final ConcurrentHashMap<String, File> pickedFiles = new ConcurrentHashMap<>();
    private WebView web;
    private Chrome chrome;
    private int lastStatusColor = 0;
    private long discoveryHandle;
    private volatile boolean discoveryStarting;
    private volatile boolean visible;
    private volatile boolean jsCanGoBack = false;
    private String lastPeersJson = "[]";
    private String curHost = "";
    private String curTool = "";
    private String curSessionId = "";
    private volatile String pendingOpenJson = "";  // what the page has not been told yet: it is still loading, or not there
    private volatile String pendingPicked = "";
    private volatile String pendingLink = "";

    private final Runnable pollPeers = new Runnable() {
        @Override public void run() {
            if (!visible || discoveryHandle == 0L || PcRemoteActivity.isActive) return;
            try {
                String json = OpenUUNativeBridge.nativeListPeersJson(discoveryHandle);
                if (json != null && !json.equals(lastPeersJson)) {
                    lastPeersJson = json;
                    refresh();
                }
            } catch (Throwable ignored) { }
            main.postDelayed(this, 4000L);
        }
    };

    PcTabView(Activity act, Ui ui) {
        this.act = act;
        this.root = new FrameLayout(act);
        this.root.setBackgroundColor(ui.bg);
    }

    View view() { return root; }

    void setChrome(Chrome c) { this.chrome = c; }

    int statusBarColor() { return lastStatusColor; }

    void onImeChanged(boolean open) {
        evalJs("window.dpPcIme&&window.dpPcIme(" + (open ? "true" : "false") + ")");
    }

    static synchronized int initNativeContextOnce(Context app) {
        if (!OpenUUNativeBridge.isLoaded()) return -1;
        if (nativeCtxInited) return 0;
        int rc = OpenUUNativeBridge.nativeInitAndroidContext(app);
        File cfgDir = new File(Store.root(app), "openuu");
        File cacheDir = new File(app.getCacheDir(), "openuu");
        if (!cfgDir.exists()) cfgDir.mkdirs();
        if (!cacheDir.exists()) cacheDir.mkdirs();
        OpenUUNativeBridge.nativeSetAppDirs(cfgDir.getAbsolutePath(), cacheDir.getAbsolutePath());
        nativeCtxInited = true;
        return rc;
    }

    void onShow() {
        visible = true;
        AiReplyWatch.setForeground(true, curHost, curTool, curSessionId);
        try {
            if (web == null) {
                web = new WebView(act);
                web.setOverScrollMode(View.OVER_SCROLL_NEVER);
                web.setVerticalScrollBarEnabled(false);
                WebSettings s = web.getSettings();
                s.setJavaScriptEnabled(true);
                s.setDomStorageEnabled(true);
                s.setBlockNetworkLoads(true);
                s.setAllowFileAccess(false);
                s.setAllowFileAccessFromFileURLs(false);
                s.setAllowUniversalAccessFromFileURLs(false);
                s.setAllowContentAccess(false);
                s.setGeolocationEnabled(false);
                s.setSupportZoom(false);
                s.setTextZoom(100);
                web.addJavascriptInterface(new Bridge(), "DP_PC");
                web.setWebChromeClient(new WebChromeClient() {
                    @Override public boolean onConsoleMessage(ConsoleMessage cm) {
                        if (cm != null && cm.messageLevel() == ConsoleMessage.MessageLevel.ERROR) {
                            Store.log(act, "PcTabView JS ERROR: " + cm.message() + " @" + cm.lineNumber());
                        }
                        return true;
                    }

                    @Override public boolean onJsConfirm(WebView v, String url, String message, final JsResult result) {
                        try {
                            new AlertDialog.Builder(act)
                                    .setTitle("Daily Pilot")
                                    .setMessage(message == null ? "" : message)
                                    .setPositiveButton("确定", (d, w) -> result.confirm())
                                    .setNegativeButton("取消", (d, w) -> result.cancel())
                                    .setOnCancelListener(d -> result.cancel())
                                    .show();
                            return true;
                        } catch (Throwable t) {
                            result.cancel();
                            return true;
                        }
                    }
                });
                web.setWebViewClient(new WebViewClient() {
                    @Override public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest req) {
                        String to = req == null ? "" : String.valueOf(req.getUrl());
                        if (PAGE.equals(to)) return false;
                        // A link in an answer opens in the phone's browser; this page itself never goes anywhere.
                        if (req != null && req.hasGesture() && to.matches("(?i)https?://.+")) try {
                            act.startActivity(new Intent(Intent.ACTION_VIEW, req.getUrl()).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
                        } catch (Throwable t) {
                            Toast.makeText(act, "手机上没有能打开网页的软件", Toast.LENGTH_SHORT).show();
                        }
                        return true;
                    }

                    @Override public boolean onRenderProcessGone(WebView view, RenderProcessGoneDetail detail) {
                        Store.log(act, "PcTabView renderer gone, rebuilding WebView");
                        try {
                            root.removeView(view);
                            view.destroy();
                        } catch (Throwable ignored) { }
                        if (web == view) web = null;
                        if (visible) main.post(PcTabView.this::onShow);
                        return true;
                    }
                });
                root.addView(web, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
                web.loadUrl(PAGE);
            } else {
                web.onResume();
                evalJs("window.dpPcVisible&&window.dpPcVisible(true)");
                if (chrome != null && lastStatusColor != 0) chrome.barColor(lastStatusColor);
            }
            // Start LAN discovery only if no host is paired yet (save battery/sockets for AI Hub users)
            if (PcHosts.listForUi(act.getApplicationContext()).length() == 0) {
                startDiscovery();
            }
        } catch (Throwable t) {
            Store.log(act, "PcTabView onShow 失败: " + t);
        }
    }

    void onHide() {
        visible = false;
        AiReplyWatch.setForeground(false, curHost, curTool, curSessionId);
        main.removeCallbacks(pollPeers);
        stopDiscovery();
        evalJs("window.dpPcVisible&&window.dpPcVisible(false)");
        try { if (web != null) web.onPause(); } catch (Throwable ignored) { }
    }

    /** 选好还没发出去的图片只在内存里，这时不能把页面收掉。 */
    boolean hasPicked() { return !pickedFiles.isEmpty(); }

    void openSession(String hostId, String tool, String sessionId, String title) {
        String t = tool == null ? "" : tool.trim().toLowerCase();
        if (t.isEmpty()) return;
        String sid = sessionId == null ? "" : sessionId.trim();
        String ttl = title == null ? "" : title.trim();
        String hid = hostId == null ? "" : hostId.trim();
        curHost = hid;
        curTool = t;
        curSessionId = sid;
        AiReplyNotifier.cancelForSession(act.getApplicationContext(), hid, t, sid);
        try {
            String json = new JSONObject().put("tool", t).put("session_id", sid).put("title", ttl).put("host_id", hid).toString();
            pendingOpenJson = json;
            tellPage("dpPcOpenSession", JSONObject.quote(t) + "," + JSONObject.quote(sid) + "," + JSONObject.quote(ttl) + "," + JSONObject.quote(hid),
                    () -> { if (json.equals(pendingOpenJson)) pendingOpenJson = ""; });  // been there: a page built again later must not go back to it
        } catch (Throwable ignored) { }
    }

    /** A link to a computer, for the page to connect with. ask: it came from a browser, where the user may not have meant to. */
    void offerLink(String link, boolean ask) {
        if (link == null || link.isEmpty()) return;
        try {
            final String json = new JSONObject().put("link", link).put("ask", ask).toString();
            pendingLink = json;
            tellPage("dpPcLink", JSONObject.quote(json), () -> { if (json.equals(pendingLink)) pendingLink = ""; });
        } catch (Throwable ignored) { }
    }

    /** Call a function of the page. told runs only if there was one: a page still loading asks by itself for what it missed. */
    private void tellPage(final String fn, final String args, final Runnable told) {
        main.post(() -> {
            try {
                if (web == null) return;
                web.evaluateJavascript("(function(){if(!window." + fn + ")return false;window." + fn + "(" + args + ");return true})()",
                        done -> { if ("true".equals(done)) told.run(); });
            } catch (Throwable ignored) { }
        });
    }

    boolean back() {
        if (!jsCanGoBack || web == null) return false;
        evalJs("window.dpPcBack&&window.dpPcBack()");
        return true;
    }

    boolean onActivityResult(int requestCode, int resultCode, Intent data) {
        if (requestCode == SCAN_REQ) {
            if (resultCode == Activity.RESULT_OK && data != null) {
                if (data.getBooleanExtra(ScanActivity.PASTE, false)) evalJs("window.dpPcTypeLink&&window.dpPcTypeLink()");
                else offerLink(data.getStringExtra(ScanActivity.LINK), false);
            }
            return true;
        }
        if (requestCode != PICK_IMAGES_REQ) return false;
        if (resultCode != Activity.RESULT_OK || data == null) return true;
        final List<Uri> uris = new ArrayList<>();
        try {
            if (data.getClipData() != null) {
                int cnt = Math.min(MAX_PICK_IMAGES, data.getClipData().getItemCount());
                for (int i = 0; i < cnt; i++) {
                    Uri u = data.getClipData().getItemAt(i).getUri();
                    if (u != null) uris.add(u);
                }
            } else if (data.getData() != null) {
                uris.add(data.getData());
            }
        } catch (Throwable ignored) { }
        if (uris.isEmpty()) return true;
        final Context app = act.getApplicationContext();
        hubPool.execute(() -> {
            JSONArray items = new JSONArray();
            File dir = new File(app.getCacheDir(), "hub_uploads");
            if (!dir.exists()) dir.mkdirs();
            for (Uri uri : uris) {
                try {
                    JSONObject item = compressPickedImage(app, dir, uri);
                    if (item != null) items.put(item);
                } catch (Throwable t) {
                    Store.log(app, "PcTabView 图片处理失败: " + t.getMessage());
                }
            }
            if (items.length() > 0) {
                final String json = items.toString();
                pendingPicked = json;
                tellPage("__dpPickedImages", JSONObject.quote(json), () -> { if (json.equals(pendingPicked)) pendingPicked = ""; });
            } else {
                main.post(() -> Toast.makeText(act, "读取图片失败，请换一张重试", Toast.LENGTH_SHORT).show());
            }
        });
        return true;
    }

    private JSONObject compressPickedImage(Context app, File dir, Uri uri) throws Exception {
        BitmapFactory.Options opts = new BitmapFactory.Options();
        opts.inJustDecodeBounds = true;
        try (InputStream is = app.getContentResolver().openInputStream(uri)) {
            if (is == null) return null;
            BitmapFactory.decodeStream(is, null, opts);
        }
        int srcW = opts.outWidth, srcH = opts.outHeight;
        if (srcW <= 0 || srcH <= 0) return null;
        boolean onTailscale = "Tailscale".equals(PcHosts.fastLastHubLink(""));
        if (!onTailscale) {
            PcHosts.HostRouteInfo def = PcHosts.getRouteById(app, "");
            if (def != null) onTailscale = "Tailscale".equals(PcHosts.fastLastHubLink(def.id));
        }
        int maxDim = onTailscale ? 1280 : 1600;
        int jpegQ = onTailscale ? 76 : 84;
        int sample = 1;
        while ((srcW / sample) > maxDim * 2 || (srcH / sample) > maxDim * 2) {
            sample *= 2;
        }
        BitmapFactory.Options dOpts = new BitmapFactory.Options();
        dOpts.inSampleSize = sample;
        Bitmap bmp;
        try (InputStream is = app.getContentResolver().openInputStream(uri)) {
            if (is == null) return null;
            bmp = BitmapFactory.decodeStream(is, null, dOpts);
        }
        if (bmp == null) return null;

        int rotate = 0;
        try (InputStream is = app.getContentResolver().openInputStream(uri)) {
            if (is != null) {
                ExifInterface exif = new ExifInterface(is);
                int ori = exif.getAttributeInt(ExifInterface.TAG_ORIENTATION, ExifInterface.ORIENTATION_NORMAL);
                if (ori == ExifInterface.ORIENTATION_ROTATE_90) rotate = 90;
                else if (ori == ExifInterface.ORIENTATION_ROTATE_180) rotate = 180;
                else if (ori == ExifInterface.ORIENTATION_ROTATE_270) rotate = 270;
            }
        } catch (Throwable ignored) { }

        int bw = bmp.getWidth(), bh = bmp.getHeight();
        float scale = 1f;
        int longEdge = Math.max(bw, bh);
        if (longEdge > maxDim) scale = (float) maxDim / (float) longEdge;
        if (rotate != 0 || scale < 0.99f) {
            Matrix m = new Matrix();
            if (scale < 0.99f) m.postScale(scale, scale);
            if (rotate != 0) m.postRotate(rotate);
            Bitmap scaled = Bitmap.createBitmap(bmp, 0, 0, bw, bh, m, true);
            if (scaled != bmp) bmp.recycle();
            bmp = scaled;
        }

        String localId = UUID.randomUUID().toString().replace("-", "").substring(0, 12);
        File out = new File(dir, localId + ".jpg");
        try (FileOutputStream fos = new FileOutputStream(out)) {
            bmp.compress(Bitmap.CompressFormat.JPEG, jpegQ, fos);
        }
        // Create compact 180px thumbnail for instant preview inside the composer strip
        int tw = bmp.getWidth(), th = bmp.getHeight();
        int tLong = Math.max(tw, th);
        float ts = tLong > 180 ? (180f / (float) tLong) : 1f;
        Bitmap thumb = Bitmap.createScaledBitmap(bmp, Math.max(1, Math.round(tw * ts)), Math.max(1, Math.round(th * ts)), true);
        ByteArrayOutputStream bos = new ByteArrayOutputStream();
        thumb.compress(Bitmap.CompressFormat.JPEG, 76, bos);
        String thumbUrl = "data:image/jpeg;base64," + Base64.encodeToString(bos.toByteArray(), Base64.NO_WRAP);
        if (thumb != bmp) thumb.recycle();
        int fw = bmp.getWidth(), fh = bmp.getHeight();
        bmp.recycle();

        pickedFiles.put(localId, out);
        JSONObject o = new JSONObject();
        o.put("local_id", localId);
        o.put("name", localId + ".jpg");
        o.put("bytes", out.length());
        o.put("width", fw);
        o.put("height", fh);
        o.put("thumb", thumbUrl);
        return o;
    }

    void refresh() {
        evalJs("window.dpPcRefresh&&window.dpPcRefresh()");
    }

    void destroy() {
        visible = false;
        main.removeCallbacks(pollPeers);
        stopDiscovery();
        hubPool.shutdownNow();
        try {
            if (web != null) {
                root.removeView(web);
                web.destroy();
                web = null;
            }
        } catch (Throwable ignored) { }
    }

    private void evalJs(final String script) {
        main.post(() -> {
            try {
                if (web != null) web.evaluateJavascript(script, null);
            } catch (Throwable ignored) { }
        });
    }

    private void deliverHubCb(final int reqId, final String jsonResult) {
        final String quoted = JSONObject.quote(jsonResult == null ? "{}" : jsonResult);
        evalJs("window.__dpHubCb&&window.__dpHubCb(" + reqId + "," + quoted + ")");
    }

    /**
     * The picture behind an id. This view forgets what was picked when the page is closed, while the message that did not go
     * is kept for a day and can still be sent again: its picture is looked up in the folder by name.
     */
    private File pickedFile(String localId) {
        File f = localId == null ? null : pickedFiles.get(localId);
        return f != null && f.isFile() ? f : PickedPics.find(new File(act.getCacheDir(), "hub_uploads"), localId);
    }

    private void pruneOldUploads() {
        try {
            File dir = new File(act.getCacheDir(), "hub_uploads");
            File[] files = dir.listFiles();
            if (files == null) return;
            long cutoff = System.currentTimeMillis() - 25L * 3600_000L;   // a message that did not go is offered again for 24 hours
            for (File f : files) {
                if (f != null && f.isFile() && f.lastModified() < cutoff) {
                    try { f.delete(); } catch (Throwable ignored) { }
                }
            }
        } catch (Throwable ignored) { }
    }

    private void destroyHandleAsync(final long h) {
        if (h == 0L || !OpenUUNativeBridge.isLoaded()) return;
        new Thread(() -> {
            try { OpenUUNativeBridge.nativeDestroyRuntime(h); } catch (Throwable ignored) { }
        }, "dp-pc-disc-stop").start();
    }

    private void startDiscovery() {
        if (PcRemoteActivity.isActive) return;
        if (discoveryHandle != 0L) {
            main.removeCallbacks(pollPeers);
            main.postDelayed(pollPeers, 1500L);
            return;
        }
        if (discoveryStarting) return;
        discoveryStarting = true;
        final Context app = act.getApplicationContext();
        new Thread(() -> {
            try {
                pruneOldUploads();
                if (!visible || PcRemoteActivity.isActive) return;
                if (!OpenUUNativeBridge.ensureLoaded()) return;
                initNativeContextOnce(app);
                String devName = "DailyPilot-" + (android.os.Build.MODEL == null ? "Android" : android.os.Build.MODEL);
                long h = OpenUUNativeBridge.nativeCreateRuntime(devName, new NativeCallbackListener() {
                    @Override public void onControl(String json) { }
                    @Override public void onVideo(int codec, int flags, int windowId, long timestampUs, int width, int height, byte[] data) { }
                    @Override public void onAudio(int codec, int flags, int channels, int sampleRate, long timestampUs, byte[] data) { }
                    @Override public void onStatus(String message) { }
                    @Override public void onProbeResult(String json) { }
                });
                if (h == 0L) return;
                OpenUUNativeBridge.nativeStartDiscovery(h);
                main.post(() -> {
                    discoveryStarting = false;
                    if (!visible || PcRemoteActivity.isActive) {
                        destroyHandleAsync(h);
                        return;
                    }
                    long prev = discoveryHandle;
                    discoveryHandle = h;
                    if (prev != 0L && prev != h) destroyHandleAsync(prev);
                    main.removeCallbacks(pollPeers);
                    main.postDelayed(pollPeers, 1500L);
                });
                return;
            } catch (Throwable t) {
                Store.log(app, "PcTabView discovery 异常: " + t.getMessage());
            }
            main.post(() -> discoveryStarting = false);
        }, "dp-pc-disc").start();
    }

    private void stopDiscovery() {
        discoveryStarting = false;
        long h = discoveryHandle;
        discoveryHandle = 0L;
        destroyHandleAsync(h);
        pruneOldUploads();
    }

    private String stateJson() {
        Context app = act.getApplicationContext();
        JSONObject o = new JSONObject();
        try {
            o.put("skin", MeView.skinOf(app));
            o.put("native_ok", OpenUUNativeBridge.isLoaded() || OpenUUNativeBridge.isAvailable(app));
            o.put("native_err", OpenUUNativeBridge.loadError());
            o.put("hosts", PcHosts.listForUi(app));
            o.put("prefs", PcHosts.prefs(app));
            JSONArray localIps = new JSONArray();
            List<String> ips = PcRemoteEngine.localIpv4Addresses();
            for (String ip : ips) localIps.put(ip);
            o.put("local_ips", localIps);
            JSONArray peers;
            try {
                peers = new JSONArray(lastPeersJson);
            } catch (Throwable t) {
                peers = new JSONArray();
            }
            o.put("peers", peers);
        } catch (Throwable t) {
            Store.log(app, "PcTabView stateJson 失败: " + t);
        }
        return o.toString();
    }

    private final class Bridge {
        @JavascriptInterface public String state() {
            return stateJson();
        }

        @JavascriptInterface public void setCanGoBack(boolean can) {
            jsCanGoBack = can;
        }

        @JavascriptInterface public void setBarColor(final int color) {
            lastStatusColor = color;
            main.post(() -> {
                if (visible && chrome != null) chrome.barColor(color);
            });
        }

        @JavascriptInterface public void setActiveSession(final String tool, final String sessionId, final String hostId) {
            curHost = hostId == null ? "" : hostId.trim();
            curTool = tool == null ? "" : tool.trim().toLowerCase();
            curSessionId = sessionId == null ? "" : sessionId.trim();
            AiReplyWatch.setForeground(visible, curHost, curTool, curSessionId);
            if (visible && !curTool.isEmpty() && !curSessionId.isEmpty()) {
                AiReplyNotifier.cancelForSession(act.getApplicationContext(), curHost, curTool, curSessionId);
            }
        }

        @JavascriptInterface public void watchSession(final String json) {
            try {
                JSONObject o = new JSONObject(json);
                AiReplyBanner.nameTool(act.getApplicationContext(), o.optString("tool", ""), o.optString("tool_label", ""));
                AiReplyWatch.track(
                        act.getApplicationContext(),
                        o.optString("host_id", ""),
                        o.optString("tool", ""),
                        o.optString("session_id", ""),
                        o.optString("title", ""),
                        o.optInt("baseline_seq", 0),
                        o.optInt("baseline_user_seq", 0),
                        o.optString("baseline_preview", "")
                );
            } catch (Throwable ignored) { }
        }

        @JavascriptInterface public void unwatchSession(final String tool, final String sessionId, final String hostId) {
            AiReplyWatch.untrack(act.getApplicationContext(), hostId, tool, sessionId);
        }

        @JavascriptInterface public String consumePendingOpen() {
            String out = pendingOpenJson;
            pendingOpenJson = "";
            return out == null ? "" : out;
        }

        /** Pictures chosen while there was no page to take them (the system had closed the App meanwhile). */
        @JavascriptInterface public String consumePicked() {
            String out = pendingPicked;
            pendingPicked = "";
            return out == null ? "" : out;
        }

        @JavascriptInterface public void hubRequest(final int reqId, final String hostId, final String method, final String path, final String bodyJson) {
            final Context app = act.getApplicationContext();
            hubPool.execute(() -> {
                JSONObject res;
                try {
                    res = PcHubClient.requestJson(app, hostId, method, path, bodyJson, reqId);
                    if (path != null && path.startsWith("/hub/remote")) PcHosts.takePin(app, hostId, res);  // it goes no further than this
                } catch (Throwable t) {
                    res = new JSONObject();
                    try { res.put("ok", false).put("error", t.getMessage()); } catch (Throwable ignored) { }
                }
                deliverHubCb(reqId, res.toString());
            });
        }

        @JavascriptInterface public void hubCancel(final int reqId) {
            PcHubClient.cancelRequest(reqId);
        }

        @JavascriptInterface public void pickImages(final int maxCount) {
            final int limit = Math.max(1, Math.min(MAX_PICK_IMAGES, maxCount <= 0 ? MAX_PICK_IMAGES : maxCount));
            act.runOnUiThread(() -> {
                try {
                    Intent pick = null;
                    if (Build.VERSION.SDK_INT >= 33) {
                        Intent pp = new Intent("android.provider.action.PICK_IMAGES");
                        pp.setType("image/*");
                        if (limit > 1) {
                            pp.putExtra("android.provider.extra.PICK_IMAGES_MAX", limit);
                        }
                        if (pp.resolveActivity(act.getPackageManager()) != null) {
                            pick = pp;
                        }
                    }
                    if (pick == null) {
                        Intent gc = new Intent(Intent.ACTION_GET_CONTENT);
                        gc.addCategory(Intent.CATEGORY_OPENABLE);
                        gc.setType("image/*");
                        if (limit > 1) gc.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true);
                        pick = Intent.createChooser(gc, "选择图片");
                    }
                    act.startActivityForResult(pick, PICK_IMAGES_REQ);
                } catch (Throwable t) {
                    Toast.makeText(act, "无法打开相册：" + t.getMessage(), Toast.LENGTH_SHORT).show();
                }
            });
        }

        @JavascriptInterface public void hubUpload(final int reqId, final String hostId, final String localId) {
            final Context app = act.getApplicationContext();
            hubPool.execute(() -> {
                File f = pickedFile(localId);
                JSONObject res;
                if (f == null || !f.isFile()) {
                    res = new JSONObject();
                    try { res.put("ok", false).put("error", "本地图片已失效，请重新选择"); } catch (Throwable ignored) { }
                } else {
                    res = PcHubClient.uploadAttachment(app, hostId, f, f.getName(), "image/jpeg");
                    if (res.optBoolean("ok", false)) {
                        pickedFiles.remove(localId);
                        try { f.delete(); } catch (Throwable ignored) { }
                    }
                }
                deliverHubCb(reqId, res.toString());
            });
        }

        @JavascriptInterface public void clearPicked(final String localId) {
            if (localId == null || localId.isEmpty()) return;
            File f = pickedFile(localId);
            pickedFiles.remove(localId);
            if (f != null) {
                try { f.delete(); } catch (Throwable ignored) { }
            }
        }

        @JavascriptInterface public void quickPeek(final int reqId, final String hostId) {
            final Context app = act.getApplicationContext();
            hubPool.execute(() -> {
                JSONObject res = PcHubClient.fetchPeekBase64(app, hostId, 1080, 72);
                if (!res.optBoolean("ok", false)) {
                    String code = res.optString("code", "");
                    if ("screen_permission_required".equals(code) || "peek_timeout".equals(code) || "hub_offline".equals(code) || "no_hub_token".equals(code)) {
                        // Zero-stream single-frame OpenUU fallback
                        JSONObject fb = PcQuickPeek.captureOnce(app, hostId);
                        if (fb.optBoolean("ok", false)) {
                            res = fb;
                        } else if (!res.has("fallback_error")) {
                            try { res.put("fallback_error", fb.optString("error", "")); } catch (Throwable ignored) { }
                        }
                    }
                }
                deliverHubCb(reqId, res.toString());
            });
        }

        @JavascriptInterface public void openRemote(final String hostId, final boolean fullDesktop, final String bundleId) {
            openRemoteWindow(hostId, fullDesktop, bundleId, 0);
        }

        @JavascriptInterface public void openRemoteWindow(final String hostId, final boolean fullDesktop, final String bundleId, final int windowId) {
            act.runOnUiThread(() -> {
                stopDiscovery();
                Intent in = new Intent(act, PcRemoteActivity.class);
                in.putExtra("host_id", hostId == null ? "" : hostId);
                in.putExtra("full_desktop", fullDesktop);
                if (bundleId != null && !bundleId.isEmpty()) in.putExtra("bundle_id", bundleId);
                if (windowId > 0) in.putExtra("window_id", windowId);
                act.startActivity(in);
            });
        }

        @JavascriptInterface public void scanLink() {
            act.runOnUiThread(() -> {
                try {
                    act.startActivityForResult(new Intent(act, ScanActivity.class), SCAN_REQ);
                } catch (Throwable t) {
                    Toast.makeText(act, "打不开扫一扫，粘贴链接也一样能连", Toast.LENGTH_SHORT).show();
                }
            });
        }

        /** The link the user copied, and only that: whatever else is on the clipboard is none of the page's business. */
        @JavascriptInterface public String copiedLink() {
            try {
                ClipboardManager cm = (ClipboardManager) act.getSystemService(Context.CLIPBOARD_SERVICE);
                ClipData c = cm == null ? null : cm.getPrimaryClip();
                CharSequence t = c == null || c.getItemCount() == 0 ? null : c.getItemAt(0).coerceToText(act);
                return t != null && PairLink.parse(t.toString()) != null ? t.toString() : "";
            } catch (Throwable ignored) {
                return "";
            }
        }

        @JavascriptInterface public void connectLink(final int reqId, final String link) {
            final Context app = act.getApplicationContext();
            hubPool.execute(() -> deliverHubCb(reqId, PcPair.connect(app, link).toString()));
        }

        /** A link that came while there was no page to take it. */
        @JavascriptInterface public String consumeLink() {
            String out = pendingLink;
            pendingLink = "";
            return out == null ? "" : out;
        }

        @JavascriptInterface public void scanPeers() {
            act.runOnUiThread(PcTabView.this::startDiscovery);
        }

        @JavascriptInterface public void copyText(final String text) {
            act.runOnUiThread(() -> {
                try {
                    ClipboardManager cm = (ClipboardManager) act.getSystemService(Context.CLIPBOARD_SERVICE);
                    if (cm != null && text != null) {
                        cm.setPrimaryClip(ClipData.newPlainText("DailyPilotAI", text));
                        Toast.makeText(act, "已复制到剪贴板", Toast.LENGTH_SHORT).show();
                    }
                } catch (Throwable ignored) { }
            });
        }

        @JavascriptInterface public void rotateHubToken(final int reqId, final String hostId) {
            final Context app = act.getApplicationContext();
            hubPool.execute(() -> {
                JSONObject res = PcHubClient.rotateHubToken(app, hostId);
                deliverHubCb(reqId, res.toString());
            });
        }

        @JavascriptInterface public String saveHost(String json) {
            try {
                JSONObject b = new JSONObject(json);
                return PcHosts.upsertFromPair(act.getApplicationContext(), b).toString();
            } catch (Throwable t) {
                return "{\"ok\":false,\"error\":\"保存失败\"}";
            }
        }

        @JavascriptInterface public boolean removeHost(String hostId) {
            return PcHosts.remove(act.getApplicationContext(), hostId);
        }

        @JavascriptInterface public boolean setDefault(String hostId) {
            return PcHosts.setDefault(act.getApplicationContext(), hostId);
        }

        @JavascriptInterface public void updatePrefs(String json) {
            try {
                PcHosts.updatePrefs(act.getApplicationContext(), new JSONObject(json));
            } catch (Throwable ignored) { }
        }
    }
}
