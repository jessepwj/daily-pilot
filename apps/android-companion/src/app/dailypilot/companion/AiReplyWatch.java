package app.dailypilot.companion;

import android.app.KeyguardManager;
import android.content.Context;
import android.os.PowerManager;
import android.os.SystemClock;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicInteger;

/**
 * 手机已发 AI 会话的后台完成追踪器：
 * - 仅当有「手机发出去且尚未完成」的追踪项时才有线程（每台电脑一个），平时 0 请求；
 * - 问一次，电脑等到有结果（或 4 分钟）才答，期间手机可以睡：一小时约 15 次请求，不是每 3 秒一次。所以能一直等到 12 小时；
 * - 旧版电脑端不会等，仍旧每 3–5 秒问一次，最多 30 分钟；
 * - 若用户此刻正亮屏解锁且盯着同一个会话则静默跳过，否则触发微信式弹窗 + 震动 + 息屏亮屏展示。
 */
final class AiReplyWatch {
    private static final String FILE_NAME = "ai_watches.json";
    private static final long EXPIRE_MS = 12L * 3600_000L;
    private static final long EXPIRE_POLLING_MS = 30L * 60_000L;
    private static final int WAIT_S = 240;
    private static final Object LOCK = new Object();
    private static final List<JSONObject> WATCHES = new ArrayList<>();
    private static boolean loaded = false;
    private static Context appCtx = null;
    private static final AtomicInteger REQ = new AtomicInteger(1 << 30);  // far from the ids the page counts up from 1

    /** One computer that is being asked. Each has a thread of its own: neither waits for the other, and both may keep the question long. */
    private static final class Ask {
        final String host;
        Thread thread;
        volatile int req;              // the question that is out
        volatile boolean held = true;  // does it keep the question until there is an answer? Assumed until it answers at once
        volatile int fails;
        private PowerManager.WakeLock wl;

        Ask(String host) { this.host = host; }

        /** Awake for so long from now on, whatever the screen does meanwhile. */
        void awake(Context app, long ms) {
            try {
                if (wl == null) {
                    wl = ((PowerManager) app.getSystemService(Context.POWER_SERVICE)).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "dailypilot:ai_watch_poll");
                    wl.setReferenceCounted(false);
                }
                wl.acquire(ms);
            } catch (Throwable ignored) { }
        }

        void rest() {
            try { if (wl != null && wl.isHeld()) wl.release(); } catch (Throwable ignored) { }
        }
    }

    private static final Map<String, Ask> ASKS = new HashMap<>();

    private static volatile boolean fgVisible = false;
    private static volatile String fgHost = "";
    private static volatile String fgTool = "";
    private static volatile String fgSessionId = "";

    private AiReplyWatch() { }

    static void setForeground(boolean visible, String hostId, String tool, String sessionId) {
        fgVisible = visible;
        fgHost = hostId == null ? "" : hostId.trim();
        fgTool = tool == null ? "" : tool.trim().toLowerCase();
        fgSessionId = sessionId == null ? "" : sessionId.trim();
    }

    private static boolean isViewingRightNow(Context ctx, String hostId, String tool, String sessionId) {
        if (!fgVisible) return false;
        if (!fgHost.equals(hostId == null ? "" : hostId.trim())) return false;  // the same conversation name on another computer is another one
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

    /** Titles and the first words of answers: kept where no other app can read them. */
    private static File file(Context ctx) {
        return new File(ctx.getFilesDir(), FILE_NAME);
    }

    private static void ensureLoadedLocked(Context ctx) {
        if (loaded) return;
        loaded = true;
        File f = file(ctx), before = new File(Store.root(ctx), FILE_NAME);  // before: App 1.21.16 and older
        boolean moved = !before.equals(f) && before.isFile();
        readLocked(moved && !f.isFile() ? before : f);
        if (moved) {
            persistLocked(ctx);
            before.delete();
        }
    }

    private static void readLocked(File f) {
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
            ensureWorkersLocked();
        }
        askAgain(hostId == null ? "" : hostId);
    }

    /** The list or the network (null: every computer) has changed: end the question that is kept there, the loop asks a new one. */
    static void askAgain(String hostId) {
        synchronized (LOCK) {
            for (Ask a : ASKS.values()) {
                if (hostId != null && !hostId.equals(a.host)) continue;
                a.fails = Math.min(a.fails, 1);
                PcHubClient.cancelRequest(a.req);
            }
            LOCK.notifyAll();
        }
    }

    static void untrack(Context ctx, String hostId, String tool, String sessionId) {
        if (ctx == null || tool == null) return;
        String hid = hostId == null ? "" : hostId.trim();
        Context app = ctx.getApplicationContext();
        String t = tool.trim().toLowerCase();
        String sid = sessionId == null ? "" : sessionId.trim();
        synchronized (LOCK) {
            ensureLoadedLocked(app);
            boolean changed = false;
            for (int i = WATCHES.size() - 1; i >= 0; i--) {
                JSONObject o = WATCHES.get(i);
                if (hid.equals(o.optString("host_id", "")) && t.equals(o.optString("tool")) && sid.equals(o.optString("session_id"))) {
                    WATCHES.remove(i);
                    changed = true;
                }
            }
            if (changed) {
                persistLocked(app);
                LOCK.notifyAll();
            }
        }
    }

    static void resumePending(Context ctx) {
        if (ctx == null) return;
        Context app = ctx.getApplicationContext();
        synchronized (LOCK) {
            appCtx = app;
            ensureLoadedLocked(app);
            ensureWorkersLocked();
        }
    }

    private static void ensureWorkersLocked() {
        for (JSONObject o : WATCHES) {
            String hid = o.optString("host_id", "");
            Ask a = ASKS.get(hid);
            if (a != null && a.thread.isAlive()) continue;
            final Ask fresh = new Ask(hid);
            fresh.thread = new Thread(() -> loop(fresh), "dp-ai-watch");
            fresh.thread.setDaemon(true);
            ASKS.put(hid, fresh);
            fresh.thread.start();
        }
    }

    private static void loop(Ask a) {
        try {
            while (true) {
                Context app;
                List<JSONObject> snap = new ArrayList<>();
                synchronized (LOCK) {
                    app = appCtx;
                    long now = System.currentTimeMillis(), oldestMs = Long.MAX_VALUE;
                    long expireMs = a.held ? EXPIRE_MS : EXPIRE_POLLING_MS;
                    boolean pruned = false;
                    for (int i = WATCHES.size() - 1; i >= 0; i--) {
                        JSONObject o = WATCHES.get(i);
                        if (!a.host.equals(o.optString("host_id", ""))) continue;
                        long sent = o.optLong("sent_at_ms", 0L);
                        if (now - sent >= expireMs) {
                            WATCHES.remove(i);
                            pruned = true;
                        } else oldestMs = Math.min(oldestMs, sent);
                    }
                    if (pruned) persistLocked(app);
                    if (app == null || oldestMs == Long.MAX_VALUE) {
                        if (ASKS.get(a.host) == a) ASKS.remove(a.host);
                        return;
                    }
                    long baseSleepMs = a.held ? 400L : (now - oldestMs) > 180_000L ? 5000L : 3000L;
                    long sleepMs = a.fails <= 0 ? baseSleepMs : a.fails >= 10 ? 300_000L : Math.min(60_000L, 5000L * (1L << Math.min(4, a.fails - 1)));
                    // Right after an answer the next question follows at once and the phone stays awake for it; a long pause it may sleep through.
                    if (sleepMs > 1000L) a.rest();
                    LOCK.wait(sleepMs);
                    // Build the batch after waiting. Cancelled and replaced watches should
                    // not wake the CPU or issue one last network request.
                    for (JSONObject o : WATCHES) {
                        if (!a.host.equals(o.optString("host_id", ""))) continue;
                        try { snap.add(new JSONObject(o.toString())); } catch (Throwable ignored) { }
                    }
                }
                // Even when the user is viewing the chat, still check silently so finished watches
                // are removed immediately and never pop later as zombie alerts on tab switch/lock.
                if (!snap.isEmpty()) ask(app, a, snap);
            }
        } catch (InterruptedException stop) {
            synchronized (LOCK) { if (ASKS.get(a.host) == a) ASKS.remove(a.host); }
        } finally {
            a.rest();
        }
    }

    private static void ask(Context app, Ask a, List<JSONObject> snap) {
        JSONObject payload = new JSONObject();
        try { payload.put("items", new JSONArray(snap)); } catch (Throwable ignored) { }
        long t0 = SystemClock.elapsedRealtime();
        int id = REQ.incrementAndGet();
        a.req = id;
        a.awake(app, a.held ? 5000L : 16_000L);  // awake while asking, asleep while the computer keeps the question: the answer wakes the phone
        JSONObject res = PcHubClient.requestJson(app, a.host, "POST", "/hub/watch_check?wait=" + WAIT_S, payload.toString(), id);
        a.awake(app, 16_000L);                   // and awake while telling the user, until the next question is out
        if (res != null && res.optBoolean("cancelled", false)) return;
        if (res == null || !res.optBoolean("ok", false)) {
            a.fails = Math.min(10, a.fails + 1);
            return;
        }
        a.held = res.optBoolean("held", false);
        JSONArray results = res.optJSONArray("results");
        List<JSONObject> toNotify = new ArrayList<>();
        synchronized (LOCK) {
            boolean changed = false;
            for (int i = 0; results != null && i < results.length(); i++) {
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
                    r.put("_was", w.optString("session_id"));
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
        // A computer that keeps the question answers at once only when there is news. Without any, something is wrong
        // over there, and asking two or three times a second for hours does not put it right.
        boolean forNothing = a.held && toNotify.isEmpty() && SystemClock.elapsedRealtime() - t0 < 5000L;
        a.fails = forNothing ? Math.min(10, a.fails + 1) : 0;

        for (JSONObject r : toNotify) {
            String tool = r.optString("tool", "");
            String sid = r.optString("session_id", "");
            // Just named after its first answer, the page may still have it under the name before.
            if (isViewingRightNow(app, a.host, tool, sid) || isViewingRightNow(app, a.host, tool, r.optString("_was", ""))) continue;
            AiReplyNotifier.notifyReply(app, a.host, tool, sid, r.optString("title", ""), r.optString("preview", ""), r.optString("kind", "done"));
        }
    }
}
