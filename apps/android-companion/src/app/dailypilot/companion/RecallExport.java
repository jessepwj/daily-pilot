package app.dailypilot.companion;

import android.app.Activity;
import android.content.Intent;
import android.net.Uri;
import android.text.TextUtils;
import android.webkit.WebResourceRequest;
import android.webkit.WebView;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.OutputStream;
import java.nio.charset.StandardCharsets;

/** A user-picked export from the top-level reader. No filesystem or clipboard API is exposed to pages. */
final class RecallExport {
    private static final int PICK_FILE = 7441;
    private static final String ACTION = "dprecall://local/save";
    private static final int MAX_CHARS = 512 * 1024;
    private final Activity activity;
    private byte[] pending;

    RecallExport(Activity activity) { this.activity = activity; }

    static void enable(WebView view) {
        view.evaluateJavascript("window.dpReaderCanSave=true", null);
    }

    /** Consume the fixed signal even if rejected. No user text is ever passed in a URL. */
    static boolean intercept(Activity a, WebView view, WebResourceRequest request, String expected) {
        if (request == null || !ACTION.equals(request.getUrl().toString())) return false;
        if (!(a instanceof MainActivity) || !request.isForMainFrame() || !request.hasGesture()
                || expected == null || !expected.equals(view.getUrl())) return true;
        final RecallExport export = ((MainActivity) a).recallExport;
        view.evaluateJavascript("typeof window.dpTakeExcerpt==='function'?window.dpTakeExcerpt():null", result -> {
            if (a.isFinishing() || a.isDestroyed() || !expected.equals(view.getUrl())) return;
            export.pick(result);
        });
        return true;
    }

    private void notifyUser(String text) { Toast.makeText(activity, text, Toast.LENGTH_SHORT).show(); }

    private static String safe(String value) {
        return TextUtils.htmlEncode(value);
    }

    // Use a fresh, script-free document. Do not write arbitrary HTML supplied by a WebView.
    private static String readingPage(JSONObject doc) throws Exception {
        JSONArray rows = doc.getJSONArray("lines");
        if (rows.length() < 1) throw new IllegalArgumentException();
        String title = safe(doc.getString("title"));
        StringBuilder html = new StringBuilder("<!doctype html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
                + "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; style-src 'unsafe-inline'\">"
                + "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
                + "<title>" + title + "</title><style>body{font:17px/1.75 system-ui,sans-serif;background:#f8f6ef;color:#21372f;"
                + "max-width:720px;margin:24px auto;padding:16px;overflow-wrap:anywhere}h1,h2{line-height:1.4}h2{font-size:19px;color:#185343}"
                + "article{border:1px solid #deded8;background:white;border-radius:12px;padding:16px;margin:12px 0;break-inside:avoid}"
                + "small{color:#54675e}strong{color:#8a4609}p{margin:5px 0}</style></head><body><h1>" + title + "</h1>");
        html.append("<small>").append(safe(doc.getString("hint"))).append("</small>");
        String last = "";
        for (int i = 0; i < rows.length(); i++) {
            JSONObject row = rows.getJSONObject(i);
            String heading = safe(row.getString("heading"));
            if (!heading.equals(last)) html.append("<h2>").append(heading).append("</h2>");
            last = heading;
            html.append("<article><small>").append(safe(row.getString("source"))).append("</small><p>")
                    .append(safe(row.getString("text"))).append("</p>");
            String warning = row.optString("warning");
            if (!warning.isEmpty()) html.append("<strong>").append(safe(warning)).append("</strong>");
            html.append("</article>");
        }
        return html.append("</body></html>").toString();
    }

    private void pick(String result) {
        if (pending != null) return;
        if (result == null || "null".equals(result)) {   // the page had no excerpt ready (evaluateJavascript hands back the text "null")
            notifyUser("摘录已过期，请回到页面重新选择。");
            return;
        }
        if (result.length() > MAX_CHARS) {
            notifyUser("摘录太长，请分几次保存。");
            return;
        }
        try {
            JSONObject doc = new JSONObject(result);
            String type = doc.getString("type");
            boolean md = "md".equals(type);
            if (!md && !"html".equals(type)) throw new IllegalArgumentException();
            String contents = md ? doc.getString("text").replace("<", "&lt;") : readingPage(doc);
            if (contents.trim().isEmpty()) throw new IllegalArgumentException();
            String base = doc.optString("base");
            if (!base.matches("(回看摘录|会前摘录|决定复盘)-[0-9]{4}-[0-9]{2}-[0-9]{2}")) base = "回看摘录";
            Intent intent = new Intent(Intent.ACTION_CREATE_DOCUMENT);
            intent.addCategory(Intent.CATEGORY_OPENABLE);
            intent.setType(md ? "text/markdown" : "text/html");
            intent.putExtra(Intent.EXTRA_TITLE, base + (md ? ".md" : ".html"));
            pending = contents.getBytes(StandardCharsets.UTF_8);
            activity.startActivityForResult(intent, PICK_FILE);
        } catch (Exception ex) {
            pending = null;
            notifyUser("无法打开保存窗口，可以改用复制文字。");
        }
    }

    boolean result(int requestCode, int resultCode, Intent data) {
        if (requestCode != PICK_FILE) return false;
        final byte[] bytes = pending;
        pending = null;
        if (resultCode != Activity.RESULT_OK || data == null || data.getData() == null) return true;
        final Uri target = data.getData();
        if (bytes == null || !"content".equals(target.getScheme())) {
            notifyUser("页面已刷新，请重新选择摘录。");
            return true;
        }
        new Thread(() -> {
            try {
                try (OutputStream out = activity.getContentResolver().openOutputStream(target, "wt")) {
                    if (out == null) throw new IllegalStateException();
                    out.write(bytes);
                }
                activity.runOnUiThread(() -> notifyUser("摘录已保存"));
            } catch (Exception ex) {
                activity.runOnUiThread(() -> notifyUser("保存失败，请换个位置再试。"));
            }
        }, "recall-save").start();
        return true;
    }
}
