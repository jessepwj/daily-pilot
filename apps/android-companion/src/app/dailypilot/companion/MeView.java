package app.dailypilot.companion;

import android.app.Activity;
import android.content.Context;
import android.net.Uri;
import android.view.View;
import android.view.ViewGroup;
import android.webkit.JavascriptInterface;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;

import app.dailypilot.companion.MainActivity.Ui;

import org.json.JSONObject;

/**
 * 「我的」页（简洁模式下的第二个标签）：好不好、今天记了多少、最新一篇连环画、录音和暂停、电脑来没来取。
 * 界面是安装包里自带的一页网页（assets/ui/me.html），这里只负责把状态数据交给它、把它的几个按钮接回原生操作。
 * 待办区也在这一页里：数据是电脑送来的 story/todos.json 加上手机上点过的（Todos），点一下记进 files/todo/marks.jsonl。
 * 这个 WebView 只打开安装包里的这一页，不联网，也不打开别的任何地址；给网页的接口只有下面几个。
 * 专业模式不用这一页，仍然是原生的详细状态页。
 */
final class MeView {
    interface Host {
        void pause(int kind);          // 0 恢复，1 暂停一小时，2 今天先不记
        void openSettings();
        void openStory();
        void openPage(String rel);
        void setMode(boolean pro);
        void setSkin(String skin);
    }

    private static final String PAGE = "file:///android_asset/ui/me.html";

    private final Activity act;
    private final Host host;
    private final FrameLayout root;
    private WebView web;

    MeView(Activity act, Ui ui, Host host) {
        this.act = act;
        this.host = host;
        root = new FrameLayout(act);
        root.setBackgroundColor(ui.bg);
    }

    View view() { return root; }

    /** 标签可见时调用：第一次才建网页，之后只叫它重新取一次数据。 */
    void onShow() {
        try {
            if (web == null) {
                web = new WebView(act);
                web.setOverScrollMode(View.OVER_SCROLL_NEVER);
                web.setVerticalScrollBarEnabled(false);
                WebSettings s = web.getSettings();
                s.setJavaScriptEnabled(true);
                s.setBlockNetworkLoads(true);
                s.setAllowFileAccess(true);
                s.setAllowContentAccess(false);
                s.setSupportZoom(false);
                s.setTextZoom(100);
                web.addJavascriptInterface(new Bridge(), "DP");
                web.setWebViewClient(new WebViewClient() {
                    @Override public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest req) {
                        return req == null || !PAGE.equals(String.valueOf(req.getUrl()));   // 只待在自带的这一页
                    }
                });
                root.addView(web, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
                web.loadUrl(PAGE);
            } else {
                web.onResume();
                refresh();
            }
        } catch (Throwable t) {
            Store.log(act, "「我的」页打开失败：" + t);
        }
    }

    /** 标签切走、离开 App 时调用：看不见的网页不许再画、再取数。 */
    void onHide() {
        try { if (web != null) web.onPause(); } catch (Throwable ignored) { }
    }

    /** 做完一个操作（暂停、恢复）后让页面马上重画。 */
    void refresh() {
        try { if (web != null) web.evaluateJavascript("window.dpRefresh&&window.dpRefresh()", null); } catch (Throwable ignored) { }
    }

    void destroy() {
        try {
            if (web != null) {
                root.removeView(web);
                web.destroy();
                web = null;
            }
        } catch (Throwable ignored) { }
    }

    /**
     * 整个 App 用哪套皮肤：swiss（瑞士精工·主默认）、aurora（液态极光）或 pop（波普画报）。
     * 兼容旧配置值：paper -> swiss，holo -> aurora。
     */
    static String skinOf(Context app) {
        try {
            JSONObject cfg = ConfigWatch.readConfig(app);
            String skin = cfg == null ? "auto" : cfg.optString("ui_skin", "auto");
            if ("swiss".equals(skin) || "aurora".equals(skin) || "pop".equals(skin)) return skin;
            if ("holo".equals(skin)) return "aurora";
            if ("paper".equals(skin) || "clean".equals(skin)) return "swiss";
            JSONObject info = StoryView.latestInfo(app);
            String taste = info == null ? "" : info.optString("taste", "");
            return "scifi".equals(taste) || "pixel".equals(taste) ? "aurora" : "swiss";
        } catch (Throwable t) {
            return "swiss";
        }
    }

    /** 页面要用的全部数据，一次给齐。全是读小文件和系统状态，不联网。 */
    private static String stateJson(Context app) {
        // 电脑已经应用过的待办点击：打开页面时顺手从点击记录里拿掉（只用数据线、又没开录音的手机，别处等不到这个时机）
        try { Todos.cleanupIfChanged(app); } catch (Throwable ignored) { }
        JSONObject o = new JSONObject();
        try {
            long now = System.currentTimeMillis();
            o.put("now", now);
            JSONObject rep = null, cfg = null;
            try { rep = Report.build(app); } catch (Throwable ignored) { }
            try { cfg = ConfigWatch.readConfig(app); } catch (Throwable ignored) { }
            o.put("report", rep == null ? new JSONObject() : rep);
            try { o.put("rec", Rec.status(app)); } catch (Throwable ignored) { }
            o.put("pause_until_ms", MainActivity.pausedUntil(rep == null ? new JSONObject() : rep, cfg));
            o.put("ui_mode", cfg == null ? "simple" : cfg.optString("ui_mode", "simple"));
            JSONObject story = new JSONObject();
            JSONObject info = StoryView.latestInfo(app);
            String day = StoryView.latestDay(app);
            if (day != null) story.put("latest", day).put("title", info == null ? "" : info.optString("title", ""));
            if (info != null && info.optJSONArray("todos") != null) {
                story.put("todos", info.optJSONArray("todos")).put("todos_open", info.optInt("todos_open", 0));
            }
            // 新版电脑端送的完整待办单（story/todos.json）加上手机上点过、电脑还没应用的点击；没有就是老电脑端，页面照老样子显示上面的 todos、不给按钮
            JSONObject todo = Todos.forPage(app);
            if (todo != null) story.put("todo", todo);
            if (info != null && info.optJSONObject("week") != null) story.put("week", info.optJSONObject("week"));
            if (info != null && info.optJSONObject("numbers") != null) story.put("numbers", info.optJSONObject("numbers"));
            if (info != null && info.optBoolean("demo", false)) story.put("demo", true);
            if (info != null) {
                String heroRel = info.optString("hero", "").trim();
                if (!heroRel.isEmpty() && !heroRel.contains("..")) {
                    java.io.File hf = new java.io.File(StoryView.dir(app), heroRel);
                    if (hf.isFile()) story.put("hero", Uri.fromFile(hf).toString());
                }
            }
            if (day != null && new java.io.File(new java.io.File(StoryView.dir(app), "poster"), day + ".html").isFile()) story.put("poster", "poster/" + day + ".html");
            // 放映：这一天、这一周各有一页会自己播的小片（电脑端画好一起送来的），有才给按钮
            if (day != null && new java.io.File(new java.io.File(StoryView.dir(app), "play"), day + ".html").isFile()) story.put("play", "play/" + day + ".html");
            JSONObject wk = story.optJSONObject("week");
            if (wk != null && wk.optString("href", "").startsWith("week/")) {
                String rel = "play/" + wk.optString("href", "").substring(5);
                if (new java.io.File(StoryView.dir(app), rel).isFile()) wk.put("play", rel);
            }
            // 这个月的回顾、人物页：电脑端画好一起送来的，有才给按钮
            try {
                java.io.File sd = StoryView.dir(app);
                if (new java.io.File(sd, "people.html").isFile()) story.put("people", "people.html");
                String[] ms = new java.io.File(sd, "month").list();
                String best = null;
                if (ms != null) for (String n : ms) if (n.matches("\\d{4}-\\d{2}\\.html") && (best == null || n.compareTo(best) > 0)) best = n;
                if (best != null) story.put("month", "month/" + best);
            } catch (Throwable ignored) { }
            o.put("story", story);
            o.put("skin", skinOf(app));
            String ver = rep == null ? "" : rep.optString("version", "");
            o.put("version", ver);
        } catch (Throwable t) {
            Store.log(app, "「我的」页取数失败：" + t);
        }
        return o.toString();
    }

    /** 给网页的接口。除了 state() 都只是把一次点按转回主线程上的原生操作。 */
    private final class Bridge {
        @JavascriptInterface public String state() { return stateJson(act.getApplicationContext()); }

        @JavascriptInterface public void pause(final int kind) {
            act.runOnUiThread(new Runnable() { @Override public void run() { if (kind >= 0 && kind <= 2) host.pause(kind); } });
        }

        @JavascriptInterface public void openSettings() {
            act.runOnUiThread(new Runnable() { @Override public void run() { host.openSettings(); } });
        }

        @JavascriptInterface public void openStory() {
            act.runOnUiThread(new Runnable() { @Override public void run() { host.openStory(); } });
        }

        @JavascriptInterface public void openPage(final String rel) {
            act.runOnUiThread(new Runnable() { @Override public void run() { host.openPage(rel); } });
        }

        @JavascriptInterface public void setMode(final boolean pro) {
            act.runOnUiThread(new Runnable() { @Override public void run() { host.setMode(pro); } });
        }

        /**
         * 待办点一下：action 是 done 办完了 / drop 不做了 / wait 还在等别人 / open 还没办完 / undo 撤销。
         * 记进 files/todo/marks.jsonl，电脑下次来取时应用；页面自己按点过的样子叠加显示。返回 {"ok":true,"marks":[点击编号]} 或 {"ok":false}。
         */
        @JavascriptInterface public String markTodo(String id, String action) {
            return mark(java.util.Collections.singletonList(id), action);
        }

        /** 一批一起点（「都办完了」）：ids 是编号组成的 JSON 数组。 */
        @JavascriptInterface public String markAll(String idsJson, String action) {
            java.util.List<String> ids = new java.util.ArrayList<>();
            try {
                org.json.JSONArray a = new org.json.JSONArray(idsJson);
                for (int i = 0; i < a.length() && i < 500; i++) ids.add(a.optString(i, ""));
            } catch (Throwable ignored) { }
            return mark(ids, action);
        }

        private String mark(java.util.List<String> ids, String action) {
            Context app = act.getApplicationContext();
            java.util.List<String> marks = Todos.markAll(app, ids, action, "me");
            if (marks == null) return "{\"ok\":false}";
            Todos.afterMark(app);
            org.json.JSONArray arr = new org.json.JSONArray();
            for (String m : marks) arr.put(m);
            return "{\"ok\":true,\"marks\":" + arr + "}";
        }

        @JavascriptInterface public void setSkin(final String skin) {
            act.runOnUiThread(new Runnable() { @Override public void run() { host.setSkin(skin); } });
        }
    }
}
