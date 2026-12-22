package app.dailypilot.companion;

import android.app.Activity;
import android.content.Intent;
import android.net.Uri;
import android.os.Handler;
import android.os.Looper;
import android.text.TextUtils;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.webkit.CookieManager;
import android.webkit.JavascriptInterface;
import android.webkit.RenderProcessGoneDetail;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;

import app.dailypilot.companion.MainActivity.Ui;

import org.json.JSONObject;

import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Date;
import java.util.Locale;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * App 底部第一个标签「时间线」（本人 2026-10-16：时间线是最重要的界面；不要「打开网页」的方式，但内容跟网页一模一样、只维护一份）。
 *
 * 内容不在 App 里另画：显示的就是电脑上 tl-serve 出的日页 / 总览页（phone-lab/scripts/tl/view.py 那一份，改页面的人只改它）。
 * App 只做外壳：
 *   · 自己（原生）取页面 HTML 并存在手机里，电脑连不上（不在 Tailscale、Mac 睡了）时照样显示上次存的，上面加一条横幅说明是旧的，不会白屏；
 *   · 页面用内嵌 WebView 显示，不跳浏览器；页面里的日期切换、反馈框、待办标签都是页面自己的脚本，照常交给同一台 tl-serve；
 *   · 页头（标题、取到时间、总览 / 今天、刷新）、返回键、离线 / 出错说明都是原生的。
 * 进来先看最新一天（GET /api/app/latest）；可见时每分钟看一次有没有新内容，有才重画并保持滚动位置（正在页面里输入时不重画）。
 * 只放行私网 / Tailscale 地址（见 Tl.java）；页面里的链接：日页 / 总览页在本标签里切换，同一台电脑上的别的东西交给手机浏览器，其余不开。
 */
final class TimelineView {
    private static final long POLL_MS = 60_000L;
    private static final String PAGE_RE = "/(\\d{4}-\\d{2}-\\d{2}|index|recall)\\.html";
    private static final String UA_TAG = " GlasscamApp/1";
    /** 页面里是不是正在输入（有焦点的输入框，或输入框里有没交出去的字）。 */
    private static final String BUSY_JS = "(function(){if(window.dpOverlayOpen&&window.dpOverlayOpen())return true;if(window.dpRecallBusy&&window.dpRecallBusy())return true;var a=document.activeElement;"
            + "if(a&&(a.tagName=='TEXTAREA'||a.tagName=='INPUT'||a.isContentEditable))return true;"
            + "var l=document.querySelectorAll('textarea,input[type=text]');"
            + "for(var i=0;i<l.length;i++)if(l[i].value)return true;return false;})()";

    private final Activity act;
    private final Ui ui;
    private final LinearLayout root;
    private final TextView hSub, hMode, banner;
    private final FrameLayout stage;
    private final LinearLayout msg;
    private final TextView msgTitle, msgBody;
    private final LinearLayout msgButtons;
    private WebView wv;
    private final Handler h = new Handler(Looper.getMainLooper());
    private final ExecutorService ex = Executors.newSingleThreadExecutor();
    private final ArrayList<String> back = new ArrayList<>();

    private String anchorPath = "", anchorId = "";
    private String cur;                 // 想看的页面路径（/2026-10-16.html、/index.html）；null = 最新一天
    private String shownPath, shownHtml, shownBase, pageTitle = "";
    private int seq, inflight, pendingY;
    private boolean visible, firstDone, clearPending, refreshing, stale;
    private volatile boolean pageOverlayOpen = false;
    private long lastFetch, displayedAt;
    private boolean newReaderAvailable;
    private final Runnable poll = new Runnable() {
        @Override public void run() {
            if (!visible) return;
            if (inflight == 0) fetch(false, true);
            h.postDelayed(this, POLL_MS);
        }
    };

    TimelineView(Activity a, Ui ui) {
        this.act = a;
        this.ui = ui;
        root = ui.vbox();
        root.setBackgroundColor(ui.bg);

        LinearLayout head = ui.hbox();
        head.setGravity(Gravity.CENTER_VERTICAL);
        head.setBackgroundColor(ui.surface);
        head.setPadding(ui.dp(16), ui.dp(6), ui.dp(6), ui.dp(6));
        LinearLayout titles = ui.vbox();
        TextView hTitle = ui.tv("时间线", 19, ui.text, Ui.W_BOLD);
        hSub = ui.tv("读取中…", 11.5f, ui.sub, Ui.W_REG);
        hSub.setSingleLine(true);
        hSub.setEllipsize(TextUtils.TruncateAt.END);
        titles.addView(hTitle);
        titles.addView(hSub);
        head.addView(titles, ui.lpw(1f));
        hMode = ui.textButton("总览", ui.accent, new View.OnClickListener() {
            @Override public void onClick(View v) { toggleOverview(); }
        });
        hMode.setTextSize(13.5f);
        hMode.setMinHeight(ui.dp(40));
        head.addView(hMode);
        TextView hRefresh = ui.textButton("刷新", ui.accent, new View.OnClickListener() {
            @Override public void onClick(View v) { refreshing = true; hSub.setText("刷新中…"); fetch(false, false); }
        });
        hRefresh.setTextSize(13.5f);
        hRefresh.setMinHeight(ui.dp(40));
        head.addView(hRefresh);
        root.addView(head, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        root.addView(ui.hline());

        banner = ui.tv("", 13, ui.warn, Ui.W_REG);
        banner.setBackgroundColor(ui.warnSoft);
        banner.setPadding(ui.dp(16), ui.dp(8), ui.dp(16), ui.dp(8));
        banner.setVisibility(View.GONE);
        banner.setOnClickListener(new View.OnClickListener() {
            @Override public void onClick(View v) { refreshing = true; hSub.setText("刷新中…"); fetch(false, false); }
        });
        root.addView(banner, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        stage = new FrameLayout(a);
        root.addView(stage, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));

        msg = ui.vbox();
        msg.setGravity(Gravity.CENTER_HORIZONTAL);
        msg.setPadding(ui.dp(28), ui.dp(48), ui.dp(28), ui.dp(24));
        msg.setBackgroundColor(ui.bg);
        msgTitle = ui.tv("读取中…", 18, ui.text, Ui.W_BOLD);
        msgTitle.setGravity(Gravity.CENTER);
        msgBody = ui.tv("", 14, ui.sub, Ui.W_REG);
        msgBody.setGravity(Gravity.CENTER);
        msgButtons = ui.hbox();
        msgButtons.setGravity(Gravity.CENTER);
        msg.addView(msgTitle, ui.lp(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        msg.addView(msgBody, ui.lp(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT, 0, 10, 0, 18));
        msg.addView(msgButtons, ui.lp(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        stage.addView(msg, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        cur = keptCur;
        keptCur = null;
    }

    /** 界面收掉前看的是哪一页、哪一屏（MainActivity.rest）；最新一天就不记，下次打开给最新的。 */
    private static String keptCur, keptPath;
    private static int keptY;

    void keepPlace() {
        if (wv == null || shownPath == null) return;
        JSONObject l = Tl.cacheGet(act, "latest");
        String latest = l == null ? "" : "/" + l.optString("day", "") + ".html";
        keptCur = shownPath.equals(latest) ? null : shownPath;
        keptPath = shownPath;
        keptY = wv.getScrollY();
    }

    View view() { return root; }

    // =====================================================================
    // WebView
    // =====================================================================

    private void newWebView() {
        if (wv != null) {
            stage.removeView(wv);
            try { wv.destroy(); } catch (Throwable ignored) { }
        }
        shownPath = null;
        shownHtml = null;
        shownBase = null;
        WebView w = new WebView(act);
        // 与当前 App 皮肤底色对齐；view.py 已原生支持 swiss / aurora / pop，不再强制反色
        w.setBackgroundColor(ui.bg);
        w.setOverScrollMode(View.OVER_SCROLL_NEVER);
        WebSettings s = w.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);               // 反馈框的草稿存在 localStorage
        s.setSupportZoom(false);
        s.setBuiltInZoomControls(false);
        s.setDisplayZoomControls(false);
        s.setTextZoom(100);
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(false);
        s.setSupportMultipleWindows(false);
        s.setUserAgentString(s.getUserAgentString() + UA_TAG);   // 页面可以据此认出自己在 App 里
        w.addJavascriptInterface(new Object() {
            @JavascriptInterface public void setOverlayOpen(boolean open) { pageOverlayOpen = open; }
        }, "dpTlHost");
        w.setWebViewClient(new WebViewClient() {
            @Override public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest r) {
                String reader = sameBase() ? shownBase + "/recall.html" : null;
                if (RecallExport.intercept(act, v, r, reader)) return true;
                return handleLink(r.getUrl());
            }

            @Override public void onPageFinished(WebView v, String url) {
                pageOverlayOpen = false;
                if (url == null || !url.contains("/play/")) Calm.on(v);
                try {
                    String sk = MeView.skinOf(act.getApplicationContext());
                    v.evaluateJavascript("window.dpSetSkin&&window.dpSetSkin('" + sk + "')", null);
                } catch (Throwable ignored) { }
                if (url != null && url.equals(shownBase + "/recall.html")) RecallExport.enable(v);
                if (!anchorId.isEmpty() && anchorPath.equals(shownPath) && url != null && url.equals(shownBase + anchorPath)) {
                    final String ident = JSONObject.quote(anchorId);
                    v.evaluateJavascript("(function(k){var n=document.getElementById(k);if(!n||!n.classList.contains('vp'))return;"
                            + "n.tabIndex=-1;n.focus({preventScroll:true});n.scrollIntoView({block:'center'});"
                            + "var c=n.querySelector('.vbd');if(c)c.style.outline='3px solid var(--accent)';})(" + ident + ")", null);
                    pendingY = 0;
                    anchorPath = anchorId = "";
                }
                if (clearPending) { clearPending = false; v.clearHistory(); }
                if (pendingY > 0) {
                    final int y = pendingY;
                    pendingY = 0;
                    final WebView vv = v;
                    h.postDelayed(new Runnable() { @Override public void run() { vv.scrollTo(0, y); } }, 80);
                    h.postDelayed(new Runnable() { @Override public void run() { vv.scrollTo(0, y); } }, 400);
                }
            }

            @Override public boolean onRenderProcessGone(WebView v, RenderProcessGoneDetail d) {
                // 页面进程被系统收了：换一个新的 WebView 重新显示，别带着 App 一起崩
                h.post(new Runnable() { @Override public void run() { newWebView(); fetch(true, false); } });
                return true;
            }
        });
        w.setWebChromeClient(new WebChromeClient() {
            @Override public void onReceivedTitle(WebView v, String title) {
                pageTitle = title == null ? "" : title;
                updateSub();
            }
        });
        stage.addView(w, 0, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        wv = w;
    }

    /** 页面里点了链接：日页 / 总览页在本标签里换；同一台电脑上的别的东西（照片原图等）交给手机浏览器；其余一律不开。 */
    private boolean handleLink(Uri u) {
        String bh = baseHost();
        if (bh == null || u == null || u.getHost() == null) return true;
        String hp = u.getHost() + (u.getPort() > 0 ? ":" + u.getPort() : "");
        if (!hp.equalsIgnoreCase(bh)) return true;
        String path = u.getPath() == null || u.getPath().isEmpty() ? "/" : u.getPath();
        if (path.equals("/")) path = "/index.html";
        if (path.matches(PAGE_RE)) {
            if (path.equals(shownPath)) return false;       // 同一页里的锚点，WebView 自己处理
            String fragment = u.getFragment();
            anchorId = fragment != null && fragment.matches("th-[A-Za-z0-9_.-]{1,80}") ? fragment : "";
            anchorPath = path;
            open(path);
            return true;
        }
        try {
            Intent in = new Intent(Intent.ACTION_VIEW, u);
            in.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            act.startActivity(in);
        } catch (Throwable ignored) { }
        return true;
    }

    private boolean sameBase() {
        try { return Tl.base(act).equals(shownBase); } catch (Throwable t) { return false; }
    }

    private String baseHost() {
        if (shownBase != null) return shownBase.replaceFirst("^https?://", "");      // 链接按页面加载时的基准地址比
        try { return Tl.base(act).replaceFirst("^https?://", ""); } catch (Throwable t) { return null; }
    }

    // =====================================================================
    // 显示 / 切换
    // =====================================================================

    void onShow() {
        visible = true;
        h.removeCallbacks(poll);
        if (wv == null) newWebView();       // 第一次看到才建：每个网页都占几十 MB
        try { wv.onResume(); } catch (Throwable ignored) { }
        if (!firstDone) { firstDone = true; fetch(true, false); }
        else if (System.currentTimeMillis() - lastFetch > 20_000L && inflight == 0) fetch(false, true);
        h.postDelayed(poll, POLL_MS);
    }

    void onHide() {
        visible = false;
        h.removeCallbacks(poll);
        try { if (wv != null) wv.onPause(); } catch (Throwable ignored) { }
    }

    void destroy() {
        visible = false;
        h.removeCallbacks(poll);
        ex.shutdownNow();
        try { if (wv != null) wv.destroy(); } catch (Throwable ignored) { }
    }

    /** 返回键：先关页面里的全屏阅读抽屉，再退回上一个看过的页面；没有可退的返回 false，让 App 照常处理。 */
    boolean back() {
        if (pageOverlayOpen && wv != null) {
            pageOverlayOpen = false;
            wv.evaluateJavascript("window.dpOverlayClose&&window.dpOverlayClose()", null);
            return true;
        }
        if (back.isEmpty()) return false;
        if ("/recall.html".equals(shownPath) && wv != null) {
            final WebView view = wv;
            view.evaluateJavascript("!!(window.dpRecallBack&&window.dpRecallBack())", value -> {
                if (!"true".equals(value) && view == wv && "/recall.html".equals(shownPath) && !back.isEmpty()) popPage();
            });
        } else popPage();
        return true;
    }

    private void popPage() {
        anchorPath = anchorId = "";
        cur = back.remove(back.size() - 1);
        fetch(true, false);
    }

    private void open(String path) {
        if (cur != null && !cur.equals(path)) {
            back.add(cur);
            while (back.size() > 30) back.remove(0);
        } else if (cur == null && shownPath != null && !shownPath.equals(path)) {
            back.add(shownPath);
        }
        cur = path;
        fetch(true, false);
    }

    private void toggleOverview() {
        anchorPath = anchorId = "";
        if ("/index.html".equals(shownPath)) {
            back.clear();
            cur = null;                  // 回到最新一天
            fetch(true, false);
        } else {
            open("/index.html");
        }
    }

    // =====================================================================
    // 取页面
    // =====================================================================

    private static String key(String path) { return path.replaceFirst("^/", "").replaceFirst("\\.html$", ""); }

    /**
     * 先取（可选地先把手机里存的那份摆出来），取到就换成新的；取不到用存的并说明，没有存的才显示错误。
     * quiet = 后台定时看一眼：没变就什么也不动，变了但本人正在页面里输入就先不换。
     */
    private void fetch(final boolean cacheFirst, final boolean quiet) {
        final int my = ++seq;
        final String want = cur;
        if (cacheFirst) {
            String p = want;
            if (p == null) {
                JSONObject l = Tl.cacheGet(act, "latest");
                String d = l == null ? "" : l.optString("day", "");
                p = d.isEmpty() ? null : "/" + d + ".html";
            }
            String html = p == null ? null : Tl.cacheGetText(act, key(p));
            if (html != null) show(p, html, null);
            else if (shownHtml == null) showLoading();
        }
        inflight++;
        ex.execute(new Runnable() {
            @Override public void run() {
                String path = want;
                try {
                    if (path == null) path = latestPath();
                    // 带 ETag 取：没变回 304（0 字节），用手里缓存的页；变了才换新页和新 ETag
                    String cached = Tl.cacheGetText(act, key(path));
                    String etag = cached == null ? null : Tl.cacheGetEtag(act, key(path));
                    Tl.Page pg = Tl.getPage(act, path, etag);
                    final String html;
                    if (pg.text == null && cached != null) {
                        html = cached;
                        Tl.cacheTouch(act, key(path));
                    } else if (pg.text == null) {
                        pg = Tl.getPage(act, path, null);   // 304 但缓存页没了（被清掉）：整页重取
                        html = pg.text;
                        if (html == null) throw new Tl.Err("http", "时间线页面内容为空", 0);
                        Tl.cachePutText(act, key(path), html);
                        Tl.cachePutEtag(act, key(path), pg.etag);
                    } else {
                        html = pg.text;
                        Tl.cachePutText(act, key(path), html);
                        Tl.cachePutEtag(act, key(path), pg.etag);
                    }
                    Tl.cacheTrim(act);
                    final String fp = path;
                    h.post(new Runnable() {
                        @Override public void run() {
                            inflight--;
                            if (my != seq) return;
                            lastFetch = System.currentTimeMillis();
                            refreshing = false;
                            if (quiet && fp.equals(shownPath) && html.equals(shownHtml) && sameBase()) {
                                // Reconnection can leave the document intact even with an open dialog.
                                stale = newReaderAvailable = false;
                                displayedAt = lastFetch;
                                banner.setVisibility(View.GONE);
                                updateSub();
                                return;
                            }
                            if (quiet && fp.equals(shownPath) && wv != null) {
                                // 定时看到有新内容：本人正在页面里输入就先不换，下一轮再换
                                wv.evaluateJavascript(BUSY_JS, new ValueCallback<String>() {
                                    @Override public void onReceiveValue(String v) {
                                        if (my != seq) return;
                                        if ("true".equals(v)) {
                                            if ("/recall.html".equals(fp)) {
                                                newReaderAvailable = true;
                                                stale = false;
                                                banner.setText("有新记录。点这里刷新，或继续看这一页。");
                                                banner.setVisibility(View.VISIBLE);
                                            }
                                            updateSub(); return;
                                        }
                                        cur = fp;
                                        show(fp, html, null);
                                    }
                                });
                                return;
                            }
                            cur = fp;
                            show(fp, html, null);
                        }
                    });
                } catch (final Tl.Err e) {
                    final String fp = path;
                    h.post(new Runnable() {
                        @Override public void run() {
                            inflight--;
                            if (my != seq) return;
                            refreshing = false;
                            if (quiet && "/recall.html".equals(fp) && fp.equals(shownPath) && sameBase()
                                    && shownHtml != null && !"unsafe".equals(e.kind) && !"unset".equals(e.kind) && !"nodata".equals(e.kind)) {
                                // The cache may be newer than what the person is still reading.
                                stale = true;
                                banner.setText("暂时离线，仍可阅读。点这里重新连接。");
                                banner.setVisibility(View.VISIBLE);
                                updateSub();
                                return;
                            }
                            failed(fp, e);
                        }
                    });
                }
            }
        });
    }

    /** 最新一天的页面路径：问电脑；电脑问不到用上次记的；都没有就抛错。 */
    private String latestPath() throws Tl.Err {
        try {
            JSONObject l = Tl.get(act, "/api/app/latest");
            Tl.cachePut(act, "latest", l);
            String d = l.optString("day", "");
            return d.isEmpty() ? "/index.html" : "/" + d + ".html";
        } catch (Tl.Err e) {
            if ("unsafe".equals(e.kind) || "unset".equals(e.kind)) throw e;
            JSONObject l = Tl.cacheGet(act, "latest");
            String d = l == null ? "" : l.optString("day", "");
            if (!d.isEmpty()) return "/" + d + ".html";
            throw e;
        }
    }

    private void failed(String path, Tl.Err e) {
        if ("unsafe".equals(e.kind) || "unset".equals(e.kind) || "nodata".equals(e.kind) || path == null) { showError(e); return; }
        String html = Tl.cacheGetText(act, key(path));
        if (html == null) { showError(e); return; }
        cur = path;
        String note = "/recall.html".equals(path) ? "暂时离线，仍可阅读。点这里重新连接。"
                : "当前显示手机保存的旧内容。提问和标记需要联网，点这里重试。";
        show(path, html, note);
    }

    private void show(String path, String html, String note) {
        String b;
        try { b = Tl.base(act); } catch (Tl.Err e) { showError(e); return; }
        boolean same = path.equals(shownPath) && html.equals(shownHtml) && b.equals(shownBase);
        if (!same) {
            pageOverlayOpen = false;
            shownBase = b;
            pendingY = path.equals(shownPath) ? wv.getScrollY() : path.equals(keptPath) ? keptY : 0;
            keptPath = null;
            shownPath = path;
            shownHtml = html;
            clearPending = true;
            // 基准地址设成电脑上这一页的真实地址：页面里的相对链接、缩略图、/api/ 请求都按它解析，页面自己的脚本不用改
            if (Tl.isRelay(b)) {       // 经手机本机中转时，页面自己的 /api 请求也要带口令（见 Tl.key）
                String k = Tl.key(act);
                if (!k.isEmpty()) CookieManager.getInstance().setCookie(b + "/", "tlk=" + k + "; Path=/");
            }
            // The document picker accepts a gesture only from this exact page. A null
            // history URL makes WebView.getUrl() return about:blank even on a valid page.
            String historyUrl = "/recall.html".equals(path) ? b + path : null;
            wv.loadDataWithBaseURL(b + path, html, "text/html", "UTF-8", historyUrl);
        }
        msg.setVisibility(View.GONE);
        newReaderAvailable = false;
        displayedAt = Tl.cacheTime(act, key(path));
        stale = note != null;
        if (note == null) banner.setVisibility(View.GONE);
        else { banner.setText(note); banner.setVisibility(View.VISIBLE); }
        hMode.setText("/index.html".equals(path) ? "今天" : "总览");
        updateSub();
    }

    private void updateSub() {
        if (refreshing) return;
        String t = pageTitle.replaceFirst("\\s*[·|\\-–—]\\s*个人时间线\\s*$", "");
        long at = shownPath == null ? 0 : Tl.cacheTime(act, key(shownPath));
        String live = stale ? "离线 · " + fmtTime(displayedAt > 0 ? displayedAt : at)
                : newReaderAvailable ? "有新记录" : "更新于 " + fmtTime(lastFetch > 0 ? lastFetch : at);
        hSub.setText((t.isEmpty() ? "" : t + " · ") + live);
    }

    private static String fmtTime(long ms) {
        if (ms <= 0) return "—";
        Date d = new Date(ms);
        String day = new SimpleDateFormat("yyyy-MM-dd", Locale.US).format(d);
        boolean today = day.equals(new SimpleDateFormat("yyyy-MM-dd", Locale.US).format(new Date()));
        return new SimpleDateFormat(today ? "HH:mm" : "MM-dd HH:mm", Locale.US).format(d);
    }

    private void showLoading() {
        msgTitle.setText("读取中…");
        msgBody.setText("正在从电脑取时间线");
        msgButtons.removeAllViews();
        msg.setVisibility(View.VISIBLE);
        banner.setVisibility(View.GONE);
        hSub.setText("读取中…");
    }

    private void showError(final Tl.Err e) {
        boolean nodata = "nodata".equals(e.kind), unsafe = "unsafe".equals(e.kind), unset = "unset".equals(e.kind);
        msgTitle.setText(unsafe ? "时间线地址不安全" : unset ? "还没配置电脑地址" : nodata ? "这一页还没有" : "连不上电脑");
        msgBody.setText(e.getMessage() + ("offline".equals(e.kind)
                ? "\n\n手机里还没存过这一页。电脑开着、手机的 Tailscale 连上后会自动显示。" : ""));
        msgButtons.removeAllViews();
        if (!unsafe) {
            msgButtons.addView(ui.button(nodata ? "看最新一天" : "重试", Ui.B_PRIMARY, new View.OnClickListener() {
                @Override public void onClick(View v) {
                    if ("nodata".equals(e.kind)) { cur = null; back.clear(); }
                    fetch(true, false);
                }
            }), ui.lp(ui.dp(140), ViewGroup.LayoutParams.WRAP_CONTENT, 4, 0, 4, 0));
        }
        if ("offline".equals(e.kind)) {
            msgButtons.addView(ui.button("打开 Tailscale", Ui.B_OUTLINE, new View.OnClickListener() {
                @Override public void onClick(View v) {
                    try {
                        Intent in = act.getPackageManager().getLaunchIntentForPackage("com.tailscale.ipn");
                        if (in != null) act.startActivity(in);
                    } catch (Throwable ignored) { }
                }
            }), ui.lp(ui.dp(150), ViewGroup.LayoutParams.WRAP_CONTENT, 4, 0, 4, 0));
        }
        msg.setVisibility(View.VISIBLE);
        banner.setVisibility(View.GONE);
        stale = false;
        hSub.setText(unsafe ? "地址不安全，没连" : unset ? "还没配置地址" : nodata ? "没有这一页" : "没连上");
    }
}
