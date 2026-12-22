package app.dailypilot.companion;

import android.app.AlertDialog;
import android.content.ContentResolver;
import android.content.DialogInterface;
import android.text.InputType;
import android.view.WindowManager;
import android.widget.EditText;
import android.content.ContentValues;
import android.content.Intent;
import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.os.Build;
import android.os.Environment;
import android.provider.MediaStore;
import android.webkit.JavascriptInterface;
import android.widget.Toast;
import java.io.OutputStream;
import android.graphics.drawable.GradientDrawable;
import android.app.Activity;
import android.content.Context;
import android.graphics.drawable.Drawable;
import android.net.Uri;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.TextView;

import app.dailypilot.companion.MainActivity.Ui;

import org.json.JSONObject;

import java.io.File;
import java.io.FileInputStream;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * App 第一个标签「连环画」：每天整理完，电脑把画好的页面（story/ 目录：每天一页、各种样式、画册首页、插画）
 * 经无线桥接送到手机的 files/story/ 里，这里用内嵌 WebView 直接打开本地文件，所以不联网、电脑关着也能看。
 *
 * 打开哪一页：story/latest.json 里记着最新一天；简洁模式看当天自动挑的样式（story/日期.html），
 * 专业模式看信息最全的那一版（story/tech/日期.html，没有就退回前者）。页面里的换样式、翻前后天、画册都是页面自己的链接。
 * 只允许在 story/ 目录里跳转，别的链接一律不开；页面不许联网。
 * 还没有任何一篇时显示一段说明，不白屏。
 */
final class StoryView {
    static final String DIR = "story";
    private static final Pattern DAY_PAGE = Pattern.compile("\\d{4}-\\d{2}-\\d{2}\\.html");
    private static final Pattern DAY_IN = Pattern.compile("(\\d{4}-\\d{2}-\\d{2})\\.html");

    private final Activity act;
    private final Ui ui;
    private final FrameLayout root;
    private final LinearLayout empty;
    private WebView web;
    private TextView demoPill;      // 演示模式下浮在页面底部的小字「示例内容」，出现几秒后自己淡出
    private String curUrl = "";     // 正在看的那一页
    private boolean demo;

    /** 放映页要占满整屏：进了放映页请外面把底部标签栏收起来，离开再放回来。 */
    interface Chrome { void immersive(boolean on); }
    private Chrome chrome;
    private boolean immersive;
    void setChrome(Chrome c) { chrome = c; }
    boolean immersive() { return immersive; }
    private String shown = "";      // 上次自动打开的是哪一版（"日期|更新时间|模式"），变了才重新打开，不打断正在翻的人
    private boolean pro;

    StoryView(Activity act, Ui ui, boolean pro) {
        this.act = act;
        this.ui = ui;
        this.pro = pro;
        root = new FrameLayout(act);
        root.setBackgroundColor(ui.bg);
        empty = buildEmpty();
        root.addView(empty, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
    }

    View view() { return root; }

    static File dir(Context c) { return new File(Store.root(c), DIR); }

    /** 手机里有没有至少一篇。 */
    static boolean hasAny(Context c) { return latestDay(c) != null; }

    static JSONObject latestInfo(Context c) {
        File f = new File(dir(c), "latest.json");
        if (!f.isFile() || f.length() > 64 * 1024) return null;
        try (FileInputStream in = new FileInputStream(f)) {
            byte[] buf = new byte[(int) f.length()];
            int n = 0;
            while (n < buf.length) {
                int r = in.read(buf, n, buf.length - n);
                if (r < 0) break;
                n += r;
            }
            return new JSONObject(new String(buf, 0, n, "UTF-8"));
        } catch (Throwable t) {
            return null;
        }
    }

    /** 常驻通知第二行：最新一篇连环画叫什么；一篇都没有时说它什么时候会有。 */
    static String latestLine(Context c) {
        try {
            JSONObject info = latestInfo(c);
            String day = latestDay(c);
            if (day == null) return "电脑上的 AI 整理完第一天，连环画就会出现在这里";
            String title = info == null ? "" : info.optString("title", "").trim();
            String md = Integer.parseInt(day.substring(5, 7)) + " 月 " + Integer.parseInt(day.substring(8, 10)) + " 日";
            return title.isEmpty() ? "最新一篇连环画：" + md + "，点开看看" : "最新一篇连环画：《" + title + "》";
        } catch (Throwable t) {
            return "";
        }
    }

    /** 最新一天（"2026-12-04"）：先信 latest.json，没有就看目录里日期最大的那一页。 */
    static String latestDay(Context c) {
        File d = dir(c);
        JSONObject info = latestInfo(c);
        if (info != null) {
            String day = info.optString("latest", "");
            if (new File(d, day + ".html").isFile()) return day;
        }
        String[] names = d.list();
        String best = null;
        if (names != null) {
            for (String n : names) {
                if (DAY_PAGE.matcher(n).matches() && (best == null || n.compareTo(best) > 0)) best = n;
            }
        }
        return best == null ? null : best.substring(0, 10);
    }

    private File pageFor(String day) {
        File d = dir(act);
        if (pro) {
            File tech = new File(new File(d, "tech"), day + ".html");
            if (tech.isFile()) return tech;
        }
        return new File(d, day + ".html");
    }

    /** 界面收掉前读到哪了（MainActivity.rest）：同一篇再打开时回到那一页、那一屏。 */
    private static String keptKey = "", keptUrl = "";
    private static int keptY;

    void keepPlace() {
        if (web == null || immersive || curUrl.isEmpty()) { keptKey = ""; return; }
        keptKey = shown;
        keptUrl = curUrl;
        keptY = web.getScrollY();
    }

    /** 标签切走、离开 App 时调用：看不见的网页不许再放动画、再出声。 */
    void onHide() {
        try { if (web != null) web.onPause(); } catch (Throwable ignored) { }
    }

    /** 标签可见时调用：有新的一篇（或切了模式）就打开它，否则保持用户正在看的那一页。 */
    void onShow() {
        try {
            String day = latestDay(act);
            if (day == null) {
                empty.setVisibility(View.VISIBLE);
                if (web != null) web.setVisibility(View.GONE);
                return;
            }
            JSONObject info = latestInfo(act);
            String key = day + "|" + (info == null ? 0 : info.optLong("updated", 0)) + "|" + pro;
            ensureWeb();
            web.onResume();
            empty.setVisibility(View.GONE);
            web.setVisibility(View.VISIBLE);
            if (!key.equals(shown)) {
                shown = key;
                boolean back = key.equals(keptKey);
                if (!back) keptY = 0;
                web.loadUrl(back ? keptUrl : Uri.fromFile(pageFor(day)).toString());
                keptKey = "";
            }
            demo = info != null && info.optBoolean("demo", false);
            if (demo) showDemoPill();
            else if (demoPill != null) demoPill.setVisibility(View.GONE);
        } catch (Throwable t) {
            Store.log(act, "连环画页打开失败：" + t);
        }
    }

    /** 换了一页：放映页隐藏底栏；多皮肤回顾/画册/海报/放映页同步 App 当前皮肤（swiss / aurora / pop）。 */
    private void onPage(WebView v, String url, boolean finished) {
        try {
            boolean play = url != null && url.contains("/story/play/");
            if (play != immersive) {
                immersive = play;
                if (chrome != null) chrome.immersive(play);
            }
            if (url != null) curUrl = url;
        } catch (Throwable ignored) { }
        if (finished && v != null && url != null) {
            if (keptY > 0 && url.equals(keptUrl)) {
                final int y = keptY;
                keptY = 0;
                v.postDelayed(new Runnable() { @Override public void run() { v.scrollTo(0, y); } }, 250);
            }
            addSay(v);
            if (!immersive) Calm.on(v);   // 放映页自己往下播，不能停
            try {
                boolean multiSkin = url.contains("/story/week/") || url.contains("/story/month/")
                        || url.contains("/story/poster/") || url.contains("/story/play/")
                        || url.endsWith("/story/recall.html")
                        || url.endsWith("/story/index.html") || url.endsWith("/story/people.html");
                if (url.equals(recallUrl())) RecallExport.enable(v);
                if (multiSkin) {
                    String sk = MeView.skinOf(act.getApplicationContext());
                    v.evaluateJavascript("if(window.dpSetSkin)window.dpSetSkin('" + sk + "');else document.documentElement.setAttribute('data-skin','" + sk + "');var s=document.getElementById('stage');if(s)s.setAttribute('data-skin','" + sk + "');", null);
                }
            } catch (Throwable ignored) { }
        }
    }

    /** 给海报页的接口：把海报那一块存成图片放进相册，或者直接交给系统的分享。 */
    private final class AppBridge {
        @JavascriptInterface public void say() {
            act.runOnUiThread(new Runnable() {
                @Override public void run() {
                    try {
                        if (!act.isFinishing()) askSay();
                    } catch (Throwable t) {
                        Store.log(act, "「说一句」框没打开：" + t);
                    }
                }
            });
        }

        @JavascriptInterface public void savePoster(final int x, final int y, final int w, final int h, final String name, final int share) {
            act.runOnUiThread(new Runnable() {
                @Override public void run() { capture(x, y, w, h, name, share == 1); }
            });
        }
    }

    private void capture(int x, int y, int w, int h, String name, boolean share) {
        try {
            if (web == null || web.getWidth() <= 0 || web.getHeight() <= 0) return;
            Bitmap full = Bitmap.createBitmap(web.getWidth(), web.getHeight(), Bitmap.Config.ARGB_8888);
            Canvas c = new Canvas(full);
            c.translate(-web.getScrollX(), -web.getScrollY());
            web.draw(c);
            int x0 = Math.max(0, Math.min(x, full.getWidth() - 1)), y0 = Math.max(0, Math.min(y, full.getHeight() - 1));
            int w0 = Math.max(1, Math.min(w, full.getWidth() - x0)), h0 = Math.max(1, Math.min(h, full.getHeight() - y0));
            Bitmap out = Bitmap.createBitmap(full, x0, y0, w0, h0);
            if (out != full) full.recycle();
            if (Build.VERSION.SDK_INT < 29) {   // 老系统往相册写要另外的权限，不为这个去要：截屏一样能用
                Toast.makeText(act, "这台手机请直接截屏保存", Toast.LENGTH_LONG).show();
                return;
            }
            String safe = (name == null || name.isEmpty() ? "daily-pilot" : name).replaceAll("[\\\\/:*?\"<>|\\s]+", "-");
            ContentResolver cr = act.getContentResolver();
            ContentValues v = new ContentValues();
            v.put(MediaStore.Images.Media.DISPLAY_NAME, safe + "-" + (System.currentTimeMillis() / 1000) + ".png");
            v.put(MediaStore.Images.Media.MIME_TYPE, "image/png");
            v.put(MediaStore.Images.Media.RELATIVE_PATH, Environment.DIRECTORY_PICTURES + "/DailyPilot");
            v.put(MediaStore.Images.Media.IS_PENDING, 1);
            Uri uri = cr.insert(MediaStore.Images.Media.getContentUri(MediaStore.VOLUME_EXTERNAL_PRIMARY), v);
            if (uri == null) throw new IllegalStateException("相册不接收");
            try (OutputStream os = cr.openOutputStream(uri)) {
                if (os == null || !out.compress(Bitmap.CompressFormat.PNG, 100, os)) throw new IllegalStateException("写图片失败");
            }
            v.clear();
            v.put(MediaStore.Images.Media.IS_PENDING, 0);
            cr.update(uri, v, null, null);
            out.recycle();
            if (share) {
                Intent i = new Intent(Intent.ACTION_SEND);
                i.setType("image/png");
                i.putExtra(Intent.EXTRA_STREAM, uri);
                i.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
                act.startActivity(Intent.createChooser(i, "把这张海报发出去"));
            } else {
                Toast.makeText(act, "已经存到相册里了（相册 › DailyPilot）", Toast.LENGTH_LONG).show();
            }
            Store.log(act, "海报已存相册" + (share ? "并打开分享" : ""));
        } catch (Throwable t) {
            Store.log(act, "存海报失败：" + t);
            Toast.makeText(act, "没存成，直接截屏也可以", Toast.LENGTH_LONG).show();
        }
    }

    /** 正在看的是哪一天（日页、换了样式的那一天）；画册首页、回顾页这些不是某一天的，返回空。 */
    private String curDay() {
        Matcher m = DAY_IN.matcher(curUrl == null ? "" : curUrl);
        return m.find() ? m.group(1) : "";
    }

    /**
     * 「说一句」放在每一天那一页的最后（页面本身不动，App 打开时在末尾加一小块）：浮在上面会挡住页面底部的字和按钮。
     * 只加在某一天的页面上（画册首页、回顾、放映页不加），示例内容不加。
     */
    private static final String SAY_JS =
            "(function(){if(document.getElementById('dp-say'))return;"
            + "var d=document.createElement('div');d.id='dp-say';"
            + "d.style.cssText='margin:28px 16px 40px;padding:16px 18px;border-radius:16px;background:rgba(128,128,128,.14);"
            + "font:15px/1.5 -apple-system,system-ui,sans-serif;color:inherit;display:flex;align-items:center;gap:12px';"
            + "var t=document.createElement('div');t.style.cssText='flex:1;opacity:.85';"
            + "t.textContent='这一篇哪里画错了、漏了什么，或者以后想怎么画？';"
            + "function lum(c){var m=String(c||'').match(/[\\d.]+/g);if(!m||m.length<3)return -1;if(m.length>3&&parseFloat(m[3])===0)return -1;"
            + "return 0.299*parseFloat(m[0])+0.587*parseFloat(m[1])+0.114*parseFloat(m[2]);}"
            + "var L=lum(getComputedStyle(document.body).backgroundColor);if(L<0)L=lum(getComputedStyle(document.documentElement).backgroundColor);"
            + "var dark=L>=0?L<140:APPDARK;"
            + "var b=document.createElement('button');b.textContent='说一句';"
            + "b.style.cssText='flex:none;border:0;border-radius:999px;padding:9px 18px;font:600 15px system-ui,sans-serif;'"
            + "+(dark?'background:#fff;color:#141A22':'background:#141A22;color:#fff');"
            + "b.onclick=function(){try{DPApp.say()}catch(e){}};"
            + "d.appendChild(t);d.appendChild(b);document.body.appendChild(d);})();";

    private void addSay(WebView v) {
        try {
            if (v == null || demo || immersive || curDay().isEmpty() || curUrl.contains("/story/poster/")) return;   // 海报是拿去分享的，不加
            int c = ui.bg;      // 页面自己没有底色时，看 App 的底色（页面就画在它上面）
            boolean appDark = 0.299 * ((c >> 16) & 255) + 0.587 * ((c >> 8) & 255) + 0.114 * (c & 255) < 140;
            v.evaluateJavascript(SAY_JS.replace("APPDARK", appDark ? "true" : "false"), null);
        } catch (Throwable ignored) { }
    }

    private void askSay() {
        final String day = curDay();
        final String page = curUrl == null ? "" : curUrl.replaceFirst("^.*?/story/", "story/");
        String what;
        try {
            what = day.isEmpty() ? "说说这些连环画" : "说说 " + Integer.parseInt(day.substring(5, 7)) + " 月 " + Integer.parseInt(day.substring(8, 10)) + " 日这一篇";
        } catch (Throwable t) {
            what = "说说这一篇";
        }
        LinearLayout box = new LinearLayout(act);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setPadding(ui.dp(22), ui.dp(6), ui.dp(22), 0);
        TextView tip = new TextView(act);
        tip.setText("哪里画错了、漏了什么、以后想怎么画，直接说。下一次整理会照着改。");
        tip.setTextSize(13);
        tip.setTextColor(0xFF6B7280);
        box.addView(tip);
        final EditText in = new EditText(act);
        in.setHint("比如：第 3 格那句话不是我说的；下午见客户这件事没画上；以后别画这么长");
        in.setTextSize(15);
        in.setMinLines(3);
        in.setMaxLines(8);
        in.setGravity(Gravity.TOP | Gravity.START);
        in.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_MULTI_LINE | InputType.TYPE_TEXT_FLAG_CAP_SENTENCES);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.topMargin = ui.dp(10);
        box.addView(in, lp);
        int waiting = Said.pending(act);
        if (waiting > 0) {
            TextView w = new TextView(act);
            w.setText("还有 " + waiting + " 句在手机上，等电脑来取（电脑开着、连得上手机时，一个钟头内会取走）");
            w.setTextSize(12);
            w.setTextColor(0xFF9CA3AF);
            w.setPadding(0, ui.dp(6), 0, 0);
            box.addView(w);
        }
        AlertDialog d = new AlertDialog.Builder(act)
                .setTitle(what)
                .setView(box)
                .setNegativeButton("算了", null)
                .setPositiveButton("记下", null)            // 自己接管：没写字、没记下来时框不关，字不丢
                .create();
        d.setOnShowListener(new DialogInterface.OnShowListener() {
            @Override public void onShow(final DialogInterface di) {
                d.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener(new View.OnClickListener() {
                    @Override public void onClick(View v) {
                        String text = in.getText() == null ? "" : in.getText().toString();
                        if (text.trim().isEmpty()) {
                            in.setError("先写一句再记下");
                            return;
                        }
                        String id = Said.add(act.getApplicationContext(), day, page, text);
                        if (id == null) {
                            Toast.makeText(act, "没记下来，字还在，再点一次「记下」", Toast.LENGTH_LONG).show();
                            return;
                        }
                        Toast.makeText(act, "记下了。电脑来取的时候带走，下一次整理会照着改", Toast.LENGTH_LONG).show();
                        d.dismiss();
                    }
                });
            }
        });
        try {
            if (d.getWindow() != null) d.getWindow().setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_STATE_VISIBLE);
        } catch (Throwable ignored) { }
        if (act.isFinishing()) return;
        d.show();
        in.requestFocus();
    }

    /** 手机里放的是示例而不是用户自己的日子时，提醒一下；不挡内容，六秒后淡出。 */
    private void showDemoPill() {
        if (demoPill == null) {
            demoPill = new TextView(act);
            demoPill.setText("示例内容 · 你自己的第一篇整理完会自动换掉");
            demoPill.setTextSize(12);
            demoPill.setTextColor(0xFFFFFFFF);
            demoPill.setPadding(ui.dp(14), ui.dp(7), ui.dp(14), ui.dp(7));
            GradientDrawable g = new GradientDrawable();
            g.setColor(0xCC141A22);
            g.setCornerRadius(ui.dp(999));
            demoPill.setBackground(g);
            FrameLayout.LayoutParams lp = new FrameLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.BOTTOM | Gravity.CENTER_HORIZONTAL);
            lp.bottomMargin = ui.dp(82);
            root.addView(demoPill, lp);
        }
        demoPill.animate().cancel();
        demoPill.setAlpha(1f);
        demoPill.setVisibility(View.VISIBLE);
        demoPill.bringToFront();
        demoPill.animate().alpha(0f).setStartDelay(6000).setDuration(600).withEndAction(new Runnable() {
            @Override public void run() { if (demoPill != null) demoPill.setVisibility(View.GONE); }
        });
    }

    /** 直接打开 story/ 目录里的某一页（比如「这一周」回顾）。路径不在目录里或文件不存在就不动。 */
    void open(String rel) {
        try {
            if (rel == null || rel.isEmpty() || rel.contains("..")) return;
            File d = dir(act);
            File f = new File(d, rel);
            if (!f.isFile() || !f.getCanonicalPath().startsWith(d.getCanonicalPath() + File.separator)) return;
            ensureWeb();
            empty.setVisibility(View.GONE);
            web.setVisibility(View.VISIBLE);
            web.loadUrl(Uri.fromFile(f).toString());
        } catch (Throwable t) {
            Store.log(act, "连环画页打开指定页面失败：" + t);
        }
    }

    void setPro(boolean pro) {
        this.pro = pro;
    }

    private String recallUrl() { return Uri.fromFile(new File(dir(act), "recall.html")).toString(); }

    /** 返回键：回看时先收起弹窗，再退到上一页。 */
    boolean back() {
        if (web != null && web.getVisibility() == View.VISIBLE && web.canGoBack()) {
            if (recallUrl().equals(web.getUrl())) {
                final WebView current = web;
                current.evaluateJavascript("!!(window.dpRecallBack&&window.dpRecallBack())", value -> {
                    if (!"true".equals(value) && web == current && recallUrl().equals(current.getUrl()) && current.canGoBack()) current.goBack();
                });
            } else web.goBack();
            return true;
        }
        return false;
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

    private void ensureWeb() {
        if (web != null) return;
        web = new WebView(act);
        web.setBackgroundColor(ui.bg);
        web.setOverScrollMode(View.OVER_SCROLL_NEVER);
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);          // 个别样式有一点点入场动画脚本
        s.setDomStorageEnabled(true);            // 回看页保存条目标记，临时保留从日页返回的位置
        s.setAllowFileAccess(true);            // 页面和插画都是本机文件
        s.setAllowContentAccess(false);
        s.setBlockNetworkLoads(true);          // 只看本机内容，不许联网
        s.setSupportZoom(false);
        s.setBuiltInZoomControls(false);
        s.setTextZoom(100);
        s.setLoadWithOverviewMode(false);
        s.setUseWideViewPort(true);
        final String base;
        String b;
        try { b = dir(act).getCanonicalPath(); } catch (Throwable t) { b = dir(act).getAbsolutePath(); }
        base = b;
        web.addJavascriptInterface(new AppBridge(), "DPApp");   // 只给本机 story/ 目录里的页面用：存海报
        web.setWebViewClient(new WebViewClient() {
            @Override public void onPageFinished(WebView v, String url) { onPage(v, url, true); }

            @Override public void doUpdateVisitedHistory(WebView v, String url, boolean isReload) { onPage(v, url, false); }

            @Override public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest req) {
                if (RecallExport.intercept(act, v, req, recallUrl())) return true;
                return route(v, req == null ? null : req.getUrl(), base);
            }

            @SuppressWarnings("deprecation")
            @Override public boolean shouldOverrideUrlLoading(WebView v, String url) {
                return route(v, url == null ? null : Uri.parse(url), base);
            }
        });
        root.addView(web, 0, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
    }

    /**
     * 页面里点了一个链接：story/ 目录里有的就放行；目录外的一律不开。
     * 别的样式在手机里只留最近一段时间的，更早的日子点了换样式会找不到文件，这时退回那一天的默认那一版，不给人看报错页。
     * 返回 true 表示「我来处理，别按原链接打开」。
     */
    private static boolean route(WebView v, Uri u, String base) {
        if (!inside(u, base)) return true;
        try {
            File f = new File(u.getPath());
            if (f.isFile()) return false;
            File top = new File(base, f.getName());
            if (top.isFile()) v.loadUrl(Uri.fromFile(top).toString());
        } catch (Throwable ignored) { }
        return true;
    }

    /** 只放行 story/ 目录里的本机页面。 */
    private static boolean inside(Uri u, String base) {
        try {
            if (u == null || !"file".equals(u.getScheme()) || u.getPath() == null) return false;
            String p = new File(u.getPath()).getCanonicalPath();
            return p.startsWith(base + File.separator);
        } catch (Throwable t) {
            return false;
        }
    }

    private LinearLayout buildEmpty() {
        LinearLayout box = ui.vbox();
        box.setGravity(Gravity.CENTER);
        box.setPadding(ui.dp(32), ui.dp(24), ui.dp(32), ui.dp(48));
        try {
            int id = act.getResources().getIdentifier("ic_launcher", "mipmap", act.getPackageName());
            Drawable d = id == 0 ? null : act.getDrawable(id);
            if (d != null) {
                ImageView iv = new ImageView(act);
                iv.setImageDrawable(d);
                box.addView(iv, ui.lp(ui.dp(96), ui.dp(96), 0, 0, 0, 20));
            }
        } catch (Throwable ignored) { }
        TextView t1 = ui.tv("还没有连环画", 22, ui.text, Ui.W_BOLD);
        t1.setGravity(Gravity.CENTER);
        box.addView(t1);
        TextView t2 = ui.tv("电脑上的 AI 助手整理完第一天，画好的连环画就会出现在这里。之后每天中午和晚上自动更新，电脑关着也能翻以前的。", 15, ui.sub, Ui.W_REG);
        t2.setGravity(Gravity.CENTER);
        t2.setLineSpacing(0, 1.3f);
        t2.setPadding(0, ui.dp(10), 0, 0);
        box.addView(t2);
        TextView t3 = ui.tv("想现在就看：对电脑上的 AI 助手说「整理今天」。", 14, ui.accent, Ui.W_MED);
        t3.setGravity(Gravity.CENTER);
        t3.setPadding(0, ui.dp(18), 0, 0);
        box.addView(t3);
        return box;
    }
}
