package app.dailypilot.companion;

import android.app.KeyguardManager;
import android.content.Context;
import android.os.PowerManager;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;

/**
 * 手机已发 AI 会话的后台完成追踪器（零 idle 耗电）：
 * - 仅当有「手机发出去且尚未完成」的追踪项时才启动轻量轮询（每 3s 调一次 POST /hub/watch_check）；
 * - 全部完成或超时（30 分钟）后立即退出线程，平时 0 请求、0 电量开销；
 * - 若用户此刻正亮屏解锁且盯着同一个会话则静默跳过，否则触发微信式弹窗 + 震动 + 息屏亮屏展示。
 */
final class AiReplyWatch {
    private static final String FILE_NAME = "ai_watches.json";
    private static final long EXPIRE_MS = 30L * 60_000L;
    private static final Object LOCK = new Object();
    private static final List<JSONObject> WATCHES = new ArrayList<>();
    private static boolean loaded = false;
    private static Thread worker = null;
    private static Context appCtx = null;

    private static volatile boolean fgVisible = false;
    private static volatile String fgTool = "";
    private static volatile String fgSessionId = "";

    private AiReplyWatch() { }

    static void setForeground(boolean visible, String tool, String sessionId) {
        fgVisible = visible;
        fgTool = tool == null ? "" : tool.trim().toLowerCase();
        fgSessionId = sessionId == null ? "" : sessionId.trim();
    }

    private static boolean isViewingRightNow(Context ctx, String tool, String sessionId) {
        if (!fgVisible) return false;
        if (!fgTool.equals(tool == null ? "" : tool.trim().toLowerCase())) return false;
        String sid = sessionId == null ? "" : sessionId.trim();
        if (sid.isEmpty() || !fgSessionId.equals(sid)) return false;
        try {
            PowerManager pm = (PowerManager) ctx.getSystemService(Context.POWER_SERVICE);
            if (pm != null && !pm.isInteractive()) return false;
            KeyguardManager km = (KeyguardManager) ctx.getSystemService(Context.KEYGUARD_SERVICE);
            if (km != null && km.isKeyguardLocked()) return false;
        } catch (Throwable ignored) { }
        return true;
    }

    private static File file(Context ctx) {
        return new File(Store.root(ctx), FILE_NAME);
    }

    private static void ensureLoadedLocked(Context ctx) {
        if (loaded) return;
        loaded = true;
        File f = file(ctx);
        if (!f.isFile()) return;
        try (FileInputStream fis = new FileInputStream(f)) {
            ByteArrayOutputStream bos = new ByteArrayOutputStream();
            byte[] buf = new byte[2048];
            int n;
            while ((n = fis.read(buf)) >= 0) bos.write(buf, 0, n);
            JSONArray arr = new JSONArray(new String(bos.toByteArray(), "UTF-8"));
            long now = System.currentTimeMillis();
            for (int i = 0; i < arr.length(); i++) {
                JSONObject o = arr.optJSONObject(i);
                if (o != null && now - o.optLong("sent_at_ms", 0L) < EXPIRE_MS) {
                    WATCHES.add(o);
                }
            }
        } catch (Throwable ignored) { }
    }

    private static void persistLocked(Context ctx) {
        try {
            File f = file(ctx);
            JSONArray arr = new JSONArray();
            for (JSONObject o : WATCHES) arr.put(o);
            File parent = f.getParentFile();
            if (parent != null && !parent.exists()) parent.mkdirs();
            try (FileOutputStream fos = new FileOutputStream(f)) {
                fos.write(arr.toString().getBytes("UTF-8"));
            }
        } catch (Throwable ignored) { }
    }

    static void track(Context ctx, String hostId, String tool, String sessionId, String title, int baselineSeq, String baselinePreview) {
        track(ctx, hostId, tool, sessionId, title, baselineSeq, 0, baselinePreview);
    }

    static void track(Context ctx, String hostId, String tool, String sessionId, String title, int baselineSeq, int baselineUserSeq, String baselinePreview) {
        if (ctx == null || tool == null || tool.trim().isEmpty()) return;
        Context app = ctx.getApplicationContext();
        String t = tool.trim().toLowerCase();
        String sid = sessionId == null ? "" : sessionId.trim();
        synchronized (LOCK) {
            appCtx = app;
            ensureLoadedLocked(app);
            // Different desktops may use the same session id (e.g. Gemini active).
            for (int i = WATCHES.size() - 1; i >= 0; i--) {
                JSONObject o = WATCHES.get(i);
                if ((hostId == null ? "" : hostId).equals(o.optString("host_id", ""))
                        && t.equals(o.optString("tool")) && sid.equals(o.optString("session_id"))) {
                    WATCHES.remove(i);
                }
            }
            try {
                JSONObject item = new JSONObject()
                        .put("watch_id", UUID.randomUUID().toString().replace("-", "").substring(0, 8))
                        .put("host_id", hostId == null ? "" : hostId)
                        .put("tool", t)
                        .put("session_id", sid)
                        .put("title", title == null ? "" : title)
                        .put("sent_at_ms", System.currentTimeMillis())
                        .put("baseline_seq", Math.max(0, baselineSeq))
                        .put("baseline_user_seq", Math.max(0, baselineUserSeq))
                        .put("baseline_preview", baselinePreview == null ? "" : baselinePreview)
                        .put("saw_running", false);
                WATCHES.add(item);
                while (WATCHES.size() > 12) WATCHES.remove(0);
            } catch (Throwable ignored) { }
            persistLocked(app);
            ensureWorkerLocked();
        }
    }

    static void untrack(Context ctx, String tool, String sessionId) {
        if (ctx == null || tool == null) return;
        Context app = ctx.getApplicationContext();
        String t = tool.trim().toLowerCase();
        String sid = sessionId == null ? "" : sessionId.trim();
        synchronized (LOCK) {
            ensureLoadedLocked(app);
            boolean changed = false;
            for (int i = WATCHES.size() - 1; i >= 0; i--) {
                JSONObject o = WATCHES.get(i);
                if (t.equals(o.optString("tool")) && sid.equals(o.optString("session_id"))) {
                    WATCHES.remove(i);
                    changed = true;
                }
            }
            if (changed) {
                persistLocked(app);
                if (WATCHES.isEmpty()) LOCK.notifyAll();
            }
        }
    }

    static void resumePending(Context ctx) {
        if (ctx == null) return;
        Context app = ctx.getApplicationContext();
        synchronized (LOCK) {
            appCtx = app;
            ensureLoadedLocked(app);
            if (!WATCHES.isEmpty()) ensureWorkerLocked();
        }
    }

    private static void ensureWorkerLocked() {
        if (worker != null && worker.isAlive()) return;
        failStreak = 0;
        worker = new Thread(AiReplyWatch::loop, "dp-ai-watch");
        worker.setDaemon(true);
        worker.start();
    }

    private static volatile int failStreak = 0;

    private static void loop() {
        while (true) {
            Context app;
            List<JSONObject> snap;
            long oldestMs = Long.MAX_VALUE;
            long now = System.currentTimeMillis();
            synchronized (LOCK) {
                app = appCtx;
                if (app == null) {
                    worker = null;
                    return;
                }
                boolean pruned = false;
                for (int i = WATCHES.size() - 1; i >= 0; i--) {
                    long sent = WATCHES.get(i).optLong("sent_at_ms", 0L);
                    if (now - sent >= EXPIRE_MS) {
                        WATCHES.remove(i);
                        pruned = true;
                    } else if (sent < oldestMs) {
                        oldestMs = sent;
                    }
                }
                if (pruned) persistLocked(app);
                if (WATCHES.isEmpty()) {
                    worker = null;
                    return;
                }
                long baseSleepMs = (now - oldestMs) > 180_000L ? 5000L : 3000L;
                long sleepMs = failStreak <= 0 ? baseSleepMs : Math.min(60_000L, 5000L * (1L << Math.min(4, failStreak - 1)));
                try { LOCK.wait(sleepMs); } catch (InterruptedException interrupted) {
                    worker = null;
                    return;
                }
                // Build the batch after waiting. Cancelled and replaced watches should
                // not wake the CPU or issue one last network request.
                snap = new ArrayList<>();
                long checkTime = System.currentTimeMillis();
                for (JSONObject o : WATCHES) {
                    if (checkTime - o.optLong("sent_at_ms", 0L) >= EXPIRE_MS) continue;
                    try { snap.add(new JSONObject(o.toString())); } catch (Throwable ignored) { }
                }
                if (snap.isEmpty()) continue;
            }

            // Even when the user is viewing the chat, still check silently so finished watches
            // are removed immediately and never pop later as zombie alerts on tab switch/lock.
            // Brief partial wakelock while checking over Tailscale/5G with screen off
            PowerManager.WakeLock wl = null;
            try {
                PowerManager pm = (PowerManager) app.getSystemService(Context.POWER_SERVICE);
                if (pm != null && !pm.isInteractive()) {
                    wl = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "dailypilot:ai_watch_poll");
                    wl.setReferenceCounted(false);
                    wl.acquire(16000L);
                }
            } catch (Throwable ignored) { }

            try {
                checkByHost(app, snap);
            } finally {
                if (wl != null) {
                    try { if (wl.isHeld()) wl.release(); } catch (Throwable ignored) { }
                }
            }
        }
    }

    private static void checkByHost(Context app, List<JSONObject> snap) {
        // Group by host_id (normally 1 host)
        List<String> hostIds = new ArrayList<>();
        for (JSONObject o : snap) {
            String hid = o.optString("host_id", "");
            if (!hostIds.contains(hid)) hostIds.add(hid);
        }
        boolean anyOk = false;
        for (String hid : hostIds) {
            JSONArray items = new JSONArray();
            for (JSONObject o : snap) {
                if (hid.equals(o.optString("host_id", ""))) items.put(o);
            }
            if (items.length() == 0) continue;
            JSONObject payload = new JSONObject();
            try { payload.put("items", items); } catch (Throwable ignored) { }
            JSONObject res = PcHubClient.requestJson(app, hid, "POST", "/hub/watch_check", payload.toString());
            if (res == null || !res.optBoolean("ok", false)) continue;
            anyOk = true;
            JSONArray results = res.optJSONArray("results");
            if (results == null) continue;

            List<JSONObject> toNotify = new ArrayList<>();
            synchronized (LOCK) {
                boolean changed = false;
                for (int i = 0; i < results.length(); i++) {
                    JSONObject r = results.optJSONObject(i);
                    if (r == null) continue;
                    String wid = r.optString("watch_id", "");
                    int idx = -1;
                    for (int j = 0; j < WATCHES.size(); j++) {
                        if (wid.equals(WATCHES.get(j).optString("watch_id", ""))) { idx = j; break; }
                    }
                    if (idx < 0) continue;
                    JSONObject w = WATCHES.get(idx);
                    try {
                        String rSid = r.optString("session_id", "");
                        if (!rSid.isEmpty() && !rSid.equals(w.optString("session_id"))) {
                            w.put("session_id", rSid);
                            changed = true;
                        }
                        String rTitle = r.optString("title", "");
                        if (!rTitle.isEmpty() && !rTitle.equals(w.optString("title"))) {
                            w.put("title", rTitle);
                            changed = true;
                        }
                        if (r.optBoolean("saw_running", false) && !w.optBoolean("saw_running", false)) {
                            w.put("saw_running", true);
                            changed = true;
                        }
                    } catch (Throwable ignored) { }
                    if (r.optBoolean("done", false)) {
                        WATCHES.remove(idx);
                        changed = true;
                        toNotify.add(r);
                    }
                }
                if (changed) persistLocked(app);
            }

            for (JSONObject r : toNotify) {
                String tool = r.optString("tool", "");
                String sid = r.optString("session_id", "");
                String title = r.optString("title", "");
                String preview = r.optString("preview", "");
                String kind = r.optString("kind", "done");
                if (isViewingRightNow(app, tool, sid)) {
                    continue;
                }
                AiReplyNotifier.notifyReply(app, tool, sid, title, preview, kind);
            }
        }
        if (anyOk) failStreak = 0;
        else failStreak = Math.min(10, failStreak + 1);
    }
}
