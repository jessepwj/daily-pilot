"""The phone's PC page in a browser without a window, against made-up computers.

`Phone(...)` opens the real `pc.html` with a stand-in for the App's bridge; every request goes to a `Computer`, which
answers like the program on a computer does. Nothing here touches the desktop, a phone or a real conversation."""

import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

PAGE = Path(__file__).resolve().parents[1] / "apps/android-companion/assets/ui/pc.html"
OWN = [{"tool": t, "label": n, "generic": False, "state": "idle"} for t, n in (("claude", "Claude"), ("antigravity", "Antigravity"), ("codex", "Codex"), ("gemini", "Gemini"))]
WORK = {"tool": "workbuddy", "label": "WorkBuddy", "generic": True, "bundle": "wb", "state": "idle"}
OFFLINE = {"ok": False, "code": "hub_offline", "error": "暂时连不上电脑"}
LOST = {"ok": False, "code": "write_unconfirmed", "error": "没收到电脑确认"}

BRIDGE = """<script>
window.DP_PC = new Proxy({
  hubRequest(id, host, method, path, body) {
    fetch('/ask', {method: 'POST', body: JSON.stringify({host, method, path, body: body ? JSON.parse(body) : null})})
      .then(r => r.text()).then(t => window.__dpHubCb && window.__dpHubCb(id, t));
  },
  hubUpload(id, host, pic) { setTimeout(() => window.__dpHubCb(id, JSON.stringify({ok: true, attachment_id: host + '-' + pic})), window.upMs || 50); },
  consumePendingOpen() { const v = sessionStorage.open || ''; sessionStorage.open = ''; return v; },
  consumePicked() { const v = sessionStorage.picked || ''; sessionStorage.picked = ''; return v; },
  consumeLink() { const v = sessionStorage.link || ''; sessionStorage.link = ''; return v; },
  removeHost(id) { hosts(hosts().filter(h => h.id !== id)); return true; },
  setDefault(id) { hosts(hosts().map(h => ({...h, default_host: h.id === id}))); return true; },
  state() { return JSON.stringify({skin: '%SKIN%', hosts: hosts()}); }
}, {get(o, k) { return o[k] || function () { (window.told[k] = window.told[k] || []).push([].slice.call(arguments)); return ''; }; }});
window.told = {}; window.errors = []; window.confirm = () => true;
window.addEventListener('error', e => errors.push(e.message + ' @' + e.lineno));
function hosts(l) { if (l) localStorage.hosts = JSON.stringify(l); return JSON.parse(localStorage.hosts || '%HOSTS%'); }
</script>"""


def browser():
    # First the one without a window of its own: on a Mac the usual Chrome shows in the Dock for a moment each time, --headless or not.
    names = ("chrome-headless-shell", "google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "chrome")
    places = [shutil.which(n) for n in names]
    places.insert(1, os.path.expanduser("~/.cache/chrome-headless-shell/chrome-headless-shell"))
    return next(
        (p for p in (*places, "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/Applications/Chromium.app/Contents/MacOS/Chromium") if p and os.path.exists(p)),
        None,
    )


def row(tool, sid, title, status="idle", **more):
    return {"id": sid, "tool": tool, "title": title, "status": status, "project": "p", "updated_ms": int(time.time() * 1000) - 60_000, "last_preview": "…", **more}


def talk(tool, title, words, status="idle", **more):
    now = int(time.time() * 1000)
    said = [{"seq": 1, "role": "user", "markdown": "问：" + words, "ts_ms": now}, {"seq": 2, "role": "assistant", "markdown": "答：" + words, "ts_ms": now, "end": True}]
    return {"tool": tool, "title": title, "status": status, "messages": said, **more}


class Computer:
    """rows: app -> its conversations; talks: id -> one conversation. instead(method, path, body) may answer first."""

    def __init__(self, **rows):
        self.rows, self.talks, self.agents = rows, {}, [*OWN, WORK]
        self.instead, self.away, self.slow = None, False, {}

    def answer(self, method, path, body):
        u = urlparse(path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        time.sleep(self.slow.get(u.path, 0))
        if self.away:
            return dict(OFFLINE)
        r = self.instead(method, path, body) if self.instead else None
        if r is None:
            r = self._answer(method, u.path, q)
        if r.get("code") in ("hub_offline", "write_unconfirmed"):
            return r
        return {"_link": "Wi-Fi", "_rtt_ms": 12, **r}

    def _answer(self, method, path, q):
        rows = self.rows.get(q.get("tool", ""), [])
        if path == "/hub/bootstrap":
            picked = next((r["id"] for r in rows if r["id"] == q.get("id")), rows[0]["id"] if rows else "")
            detail = self._talk(picked) if picked in self.talks else None
            return {"ok": True, "tool": q["tool"], "sessions": rows, "active_id": picked, "detail": detail, "agents": self.agents, "tools_status": {}}
        if path == "/hub/session":
            return self._talk(q["id"]) if q["id"] in self.talks else {"ok": False, "error": "未找到会话记录"}
        if path == "/hub/sessions":
            return {"ok": True, "sessions": rows, "agents": self.agents}
        return {"ok": True}

    def _talk(self, sid):
        d = self.talks[sid]
        head = {"id": sid, "tool": d["tool"], "title": d["title"], "status": d["status"], "model": "", "updated_ms": int(time.time() * 1000)}
        rest = {"queued_items": d.get("queued", []), "desktop_actions": d.get("actions", []), "waiting": d.get("waiting", []), "joins": d.get("joins", False), "problems": d.get("problems", [])}
        return {"ok": True, "session": head, "status": d["status"], "messages": d["messages"], "total_messages": len(d["messages"]), "has_more": False,
                "can_send": not d.get("hint"), "send_hint": d.get("hint", ""), "compact": True, **rest}


class Phone:
    def __init__(self, skin="swiss", size=(412, 892), **computers):
        self.computers, self.asked = computers, []
        about = [{"id": i, "name": i.upper(), "short": i.upper(), "os": "macos", "has_hub": True, "has_tls": True, "default_host": n == 0} for n, i in enumerate(computers)]
        html = PAGE.read_text(encoding="utf-8").replace("<head>", "<head>" + BRIDGE.replace("%SKIN%", skin).replace("%HOSTS%", json.dumps(about)), 1).encode()
        phone = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def _send(self, raw, kind):
                self.send_response(200)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                self._send(html if self.path == "/pc" else b"", "text/html; charset=utf-8")

            def do_POST(self):
                m = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                phone.asked.append((m["host"], m["path"], m["body"]))
                self._send(json.dumps(phone.computers[m["host"]].answer(m["method"], m["path"], m["body"])).encode(), "application/json")

        self.web = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.web.daemon_threads = True
        threading.Thread(target=self.web.serve_forever, daemon=True).start()
        self._start(*size)

    # ---- the browser, spoken to over a pipe
    def _start(self, w, h):
        self.dir = tempfile.mkdtemp(prefix="dp-page-")
        r1, w1 = os.pipe()
        r2, w2 = os.pipe()
        flags = ["--headless=new", "--remote-debugging-pipe", f"--user-data-dir={self.dir}", "--no-first-run", "--no-default-browser-check", "--disable-extensions", "--mute-audio"]
        flags += ["--use-mock-keychain", "--password-store=basic", "--lang=zh-CN", "about:blank"]
        run = ["/bin/sh", "-c", f'exec "$0" "$@" 3<&{r1} 4>&{w2}', browser(), *flags]
        self.p = subprocess.Popen(run, pass_fds=(r1, w2), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        os.close(r1)
        os.close(w2)
        self.out, self.inp = os.fdopen(w1, "wb", 0), os.fdopen(r2, "rb", 0)
        self.n, self.waiting, self.session, self.lock = 0, {}, None, threading.Lock()
        threading.Thread(target=self._read, daemon=True).start()
        page = next(t for t in self.cmd("Target.getTargets")["targetInfos"] if t["type"] == "page")["targetId"]
        self.session = self.cmd("Target.attachToTarget", targetId=page, flatten=True)["sessionId"]
        self.cmd("Page.enable")
        self.cmd("Emulation.setDeviceMetricsOverride", width=w, height=h, deviceScaleFactor=1, mobile=True)

    def _read(self):
        buf = b""
        while chunk := self.inp.read(1 << 16):
            buf += chunk
            while b"\0" in buf:
                one, buf = buf.split(b"\0", 1)
                m = json.loads(one)
                if m.get("id") in self.waiting:
                    got = self.waiting[m["id"]]
                    got.append(m)
                    got[0].set()

    def cmd(self, method, **params):
        with self.lock:
            self.n += 1
            i = self.n
        got = self.waiting[i] = [threading.Event()]
        msg = {"id": i, "method": method, "params": params}
        if self.session and not method.startswith("Target."):
            msg["sessionId"] = self.session
        self.out.write(json.dumps(msg).encode() + b"\0")
        if not got[0].wait(20):
            raise TimeoutError(method)
        del self.waiting[i]
        if "error" in got[1]:
            raise RuntimeError(f"{method}: {got[1]['error'].get('message')}")
        return got[1].get("result", {})

    def js(self, code):
        r = self.cmd("Runtime.evaluate", expression=code, returnByValue=True, awaitPromise=True, userGesture=True)
        if "exceptionDetails" in r:
            raise RuntimeError(r["exceptionDetails"].get("exception", {}).get("description", code))
        return r["result"].get("value")

    def close(self):
        self.p.kill()
        self.p.wait()
        self.web.shutdown()
        self.web.server_close()
        shutil.rmtree(self.dir, ignore_errors=True)

    # ---- what a user does and sees
    def load(self, tool="", forget=False):
        """Open the page. tool: the app it was at; forget: without the conversations kept from last time."""
        if not getattr(self, "loaded", False):
            self.cmd("Page.navigate", url=f"http://127.0.0.1:{self.web.server_address[1]}/pc")
            self.until("document.readyState === 'complete' && !!window.dpPcRefresh")
            self.loaded = True
            if not tool and not forget:
                return self
        if tool:
            self.js(f"localStorage.setItem('dp_ai_tool', {json.dumps(tool)})")
        if forget:
            self.js("Object.keys(localStorage).filter(k => k.indexOf('dp_ai_snap_v1') === 0).forEach(k => localStorage.removeItem(k)); window.onpagehide = null")
            once = self.cmd("Page.addScriptToEvaluateOnNewDocument", source="Object.keys(localStorage).filter(k => k.indexOf('dp_ai_snap_v1') === 0).forEach(k => localStorage.removeItem(k))")
        self.js("window.gone = true")
        self.cmd("Page.reload")
        self.until("!window.gone && document.readyState === 'complete' && !!window.dpPcRefresh")
        if forget:
            self.cmd("Page.removeScriptToEvaluateOnNewDocument", identifier=once["identifier"])
        return self

    def until(self, code, seconds=12.0):
        end = time.monotonic() + seconds
        while True:
            try:
                if v := self.js(code):
                    return v
            except RuntimeError:
                pass  # between two pages
            if time.monotonic() > end:
                raise AssertionError(f"not within {seconds} s: {code}\n--- title: {self.title}\n--- conversation: {self.stream}\n--- bar: {self.bar}")
            time.sleep(0.04)

    def shows(self, *words, seconds=12.0):
        for w in words:
            self.until(f"document.getElementById('stream').innerText.indexOf({json.dumps(w)}) >= 0", seconds)

    def go(self, tool, sid, title, host=""):
        self.js(f"window.dpPcOpenSession({json.dumps(tool)}, {json.dumps(sid)}, {json.dumps(title)}, {json.dumps(host)})")

    def tab(self, tool):
        self.tap(f"#appTabs [data-ai={tool}]")

    def tap(self, where, nth=0):
        self.until(f"!!document.querySelectorAll({json.dumps(where)})[{nth}]")
        self.js(f"document.querySelectorAll({json.dumps(where)})[{nth}].click()")

    def write(self, text):
        self.js(f"(() => {{ const e = document.getElementById('chatInput'); e.value = {json.dumps(text)}; e.dispatchEvent(new Event('input')); }})()")

    def send(self, text=None):
        if text is not None:
            self.write(text)
        self.js("document.getElementById('btnSend').click()")

    def pick(self, pic):
        self.js(f"__dpPickedImages(JSON.stringify([{{local_id: {json.dumps(pic)}, name: 'a.jpg', bytes: 1000, thumb: 'data:image/gif;base64,R0lGODlhAQABAAAAACw='}}]))")

    def sent(self, path="/hub/send"):
        return [(host, body) for host, p, body in list(self.asked) if p.split("?")[0] == path]

    def until_sent(self, count, path="/hub/send"):
        end = time.monotonic() + 8
        while len(self.sent(path)) < count:
            assert time.monotonic() < end, f"{path}: {self.sent(path)}"
            time.sleep(0.03)
        return [b for _, b in self.sent(path)]

    stream = property(lambda self: self.js("document.getElementById('stream').innerText"))
    title = property(lambda self: self.js("document.getElementById('metaTitle').textContent"))
    link = property(lambda self: self.js("document.getElementById('metaLink').textContent"))
    bar = property(lambda self: self.js("document.getElementById('queueBar').innerText"))
    toast = property(lambda self: self.js("document.getElementById('toast').textContent"))
    text = property(lambda self: self.js("document.getElementById('chatInput').value"))
    pics = property(lambda self: self.js("document.querySelectorAll('.att-chip').length"))
