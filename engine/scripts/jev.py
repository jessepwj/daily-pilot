#!/usr/bin/env python3
"""调 Jev（TypeSafe 的判断模型）：给一段聊天，回答 7 个固定问题；再给 3 条候选回复排序。

问题集直接用 jev-chat-jarvis 仓库里校准过的 questions.py（MIT 许可，原版放在 third_party/jev-tools，
版权归 jev-chat 项目所有）。接口和请求格式照它安卓版源码：
  POST https://api.typesafe.ai/v1/systemone    Authorization: Bearer <key>
  body: {"model": "jev-latest", "state": {...}, "questions": {...}}   →   {"answers": {...}}

Jev 是可选功能（缺省关）：phone.control.jev=true、放好 third_party/jev-tools/questions.py（jev-chat 项目的问题集）、配好 TYPESAFE_API_KEY
三样齐了才能用，缺哪样 unavailable() 说哪样；没有它时 ph.py go/pick 不能用，其余命令（look、tap、tab、wx 读屏等）不受影响。
密钥走 prconfig.secret("TYPESAFE_API_KEY")（环境变量或 secrets.env），只在内存里用，不打印、不写文件。
聊天内容会发给 TypeSafe；只发最近 10 条消息的文字和方向，不发截图。

用法：
  jev.py judge  消息.json [--relationship 关系描述]     消息.json 是 [{"from":"me|other","text":"..."}]
  jev.py rank   消息.json 候选1 候选2 候选3
"""
import argparse, base64, http.client, json, os, socket, subprocess, sys, tempfile, threading, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "third_party", "jev-tools"))
import prconfig  # noqa: E402
import phone_conf as PC  # noqa: E402
try:
    import questions as Q  # noqa: E402  jev-chat 项目的问题集（MIT）
except ImportError:  # 没放进 third_party/jev-tools/：Jev 不可用，unavailable() 会说清楚，不在 import 时崩
    Q = None

API_URL = "https://api.typesafe.ai/v1/systemone"
MODEL = "jev-latest"


def unavailable():
    """Jev 现在能不能用：能用返回 ""，不能用返回一句话原因（含怎么开）。不联网、不读密钥内容。"""
    if not PC.jev_enabled():
        return "Jev 没开（phone.control.jev=false）。go / pick 需要 Jev 当导航裁判：在配置里设 {\"phone\": {\"control\": {\"jev\": true}}}，并配好 TYPESAFE_API_KEY；其余命令不需要它。"
    if Q is None:
        return "Jev 没装：缺 third_party/jev-tools/questions.py（jev-chat 项目的问题集，MIT 许可，不随仓库发；放进去再试）。"
    if not prconfig.secret("TYPESAFE_API_KEY"):
        return "Jev 没配密钥：环境变量或 secrets.env 里要有 TYPESAFE_API_KEY（见 config/secrets.example.env）。"
    return ""


def _require():
    why = unavailable()
    if why:
        raise SystemExit(why)


def _key():
    k = prconfig.secret("TYPESAFE_API_KEY")
    if not k:
        raise SystemExit("没找到 TYPESAFE_API_KEY（环境变量或 secrets.env）。")
    return k


_conn = None
_lock = threading.Lock()
API_HOST = "api.typesafe.ai"


def _new_conn(timeout):
    """本机要走代理才出得了国门（直连会被 TypeSafe 回 451 not available in your region）：读环境变量里的 HTTPS 代理，做 CONNECT 隧道。"""
    import urllib.parse
    px = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy") or os.environ.get("ALL_PROXY") or os.environ.get("all_proxy") or ""
    if px.startswith("http"):
        u = urllib.parse.urlparse(px)
        c = http.client.HTTPSConnection(u.hostname, u.port or 80, timeout=timeout)
        c.set_tunnel(API_HOST, 443)
        return c
    return http.client.HTTPSConnection(API_HOST, timeout=timeout)


# 常驻进程 jevd 走 unix socket：Windows 没有（AF_UNIX、getuid），那边直接不用，每次自己建连接
DAEMON_SOCK = os.path.join(tempfile.gettempdir(), f"jevd-{os.getuid()}.sock") if hasattr(os, "getuid") else ""
DAEMON_PY = os.path.join(HERE, "..", "third_party", "jev-ultrafast", ".venv", "bin", "python")
USE_DAEMON = os.environ.get("JEV_NO_DAEMON") != "1" and bool(DAEMON_SOCK) and hasattr(socket, "AF_UNIX")
_spawned = False


def _daemon_call(req, timeout=45):
    """跟常驻进程 jevd 说话（unix socket，一行进一行出）。连不上抛 OSError。"""
    s = socket.socket(socket.AF_UNIX)
    s.settimeout(timeout)
    try:
        s.connect(DAEMON_SOCK)
        s.sendall((json.dumps(req, ensure_ascii=False) + "\n").encode())
        buf = b""
        while not buf.endswith(b"\n"):
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
    finally:
        s.close()
    return json.loads(buf)


HEDGE = os.environ.get("JEV_HEDGE", "0") == "1"   # 2026-10-31 默认关：交替各 20 次实测（间隔 4 秒）单发中位 0.38/p90 0.46/最大 0.52 秒，双发 0.45/0.51/0.65 秒，对冲没带来好处还多一倍请求；JEV_HEDGE=1 打开


def _daemon_call_hedged(req, timeout=45):
    """同一个请求同时发两份给 jevd，谁先回 200 用谁（对冲请求，只削云端偶发的慢尾巴）。实测 28 次（Omni 带图，800 像素 q60，间隔 1 秒）：
    单发 中位 0.56 秒、平均 0.61、p90 0.83、最大 1.19；双发取先到 中位 0.37、平均 0.44、p90 0.48、最大 1.00；再测 24 次经 _post：单发 中位 0.87、双发 0.48（文字请求没差别，所以只对带图的用）。多花一份 token（每次约千分之一美元），推理是只读的，重复无副作用。
    两份都没回 200 就返回最后一个结果（让调用方按原来的错误路径处理）；两份都抛错才抛。JEV_HEDGE=0 关。"""
    if not HEDGE:
        return _daemon_call(req, timeout)
    import threading
    box, done = [], threading.Event()
    lock = threading.Lock()

    def w():
        try:
            r = _daemon_call(req, timeout)
        except Exception as e:  # noqa: BLE001
            r = e
        with lock:
            box.append(r)
            if (isinstance(r, dict) and r.get("status") == 200 and isinstance(r.get("json"), dict)) or len(box) == 2:
                done.set()
    ths = [threading.Thread(target=w, daemon=True) for _ in range(2)]
    for t in ths:
        t.start()
    done.wait(timeout + 5)
    with lock:
        got = list(box)
    for r in got:
        if isinstance(r, dict) and r.get("status") == 200 and isinstance(r.get("json"), dict):
            return r
    for r in got:
        if isinstance(r, dict):
            return r
    raise got[0] if got else OSError("jevd 对冲请求没有回应")


def _spawn_daemon():
    """后台拉起 jevd（只拉一次）。它用 jev-ultrafast/.venv 的 python（要 httpx[http2]）；没有这个环境就静默跳过，走原来的直连。"""
    global _spawned
    if _spawned or not USE_DAEMON or not os.path.exists(DAEMON_PY):
        return
    _spawned = True
    subprocess.Popen([DAEMON_PY, os.path.join(HERE, "jevd.py")], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)


def warm():
    """提前把到 Jev 的连接建好、并让常驻进程 jevd 开始心跳，和读界面树并行；第一次决策就不用再等握手。
    有 jevd：只发一个 warm（它的连接是常驻的，活跃期间每 2 秒心跳，不用每个进程重新握手）。
    没有 jevd：先拉起它供下一条命令用，本进程这次仍然自己建连接（隧道加 TLS 实测 0.4 到 1.2 秒）。"""
    def _w():
        global _conn
        if unavailable():  # 没开/没装/没密钥：不白建连接
            return
        if USE_DAEMON:
            try:
                _daemon_call({"op": "warm"}, 20)
                return
            except OSError:
                _spawn_daemon()
        with _lock:
            if _conn is not None:
                return
            c = _new_conn(40)
            try:
                c.connect()
            except Exception:
                return
            _conn = c
    threading.Thread(target=_w, daemon=True).start()


def close_conn():
    global _conn
    if _conn is not None:
        try:
            _conn.close()
        except Exception:
            pass
        _conn = None


TOTAL_BUDGET = int(os.environ.get("JEV_TOTAL_BUDGET", "75"))  # 一次请求从开始（含守护进程那一段）到放弃的总秒数


def _post(state, questions, timeout=40, fresh=False, assets=None, model=None):
    """复用同一条 HTTPS 连接（知识库实测：每次新建连接，TLS 握手单独占 0.85 到 1.24 秒）。
    fresh=True 强制先断开重连，只用于测速对照。连接被对端关掉时自动重连一次。
    assets：带图时的 {占位名: {"type":"image","format":"jpg","data_base64":…}}，占位名要出现在 state 或问题文字里；
    带图要加请求头 TypeSafe-Danger-Zone-Images: true（云端 jev-1.14.0 起收图，实验性；每边 280 到 1568 像素、PNG/JPEG）。model 缺省用 MODEL。"""
    global _conn
    _require()
    key = _key()
    req = {"model": model or MODEL, "state": state, "questions": questions}
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json; charset=utf-8",
               "Accept": "application/json", "Connection": "keep-alive"}
    if assets:
        req["assets"] = assets
        headers["TypeSafe-Danger-Zone-Images"] = "true"
    body = json.dumps(req, ensure_ascii=False).encode()
    t = time.time()
    if USE_DAEMON and not fresh:
        try:
            r = (_daemon_call_hedged if assets else _daemon_call)({"op": "post", "images": bool(assets), "body": req}, timeout)   # 只对带图请求对冲：文字请求很小，实测单发 0.40/双发 0.38 秒没差别
            if r.get("status") == 200 and isinstance(r.get("json"), dict):
                out = r["json"]
                out["_elapsed_s"] = round(time.time() - t, 2)
                out["_via"] = "jevd"
                return out
            # 返回了错误：落到下面的直连路径，由它重试并给出带状态码的报错
        except (OSError, ValueError):
            _spawn_daemon()
    with _lock:
        if fresh:
            close_conn()
        # 到 api.typesafe.ai 的跨境链路偶发断开（RemoteDisconnected、SSLEOFError）：知识库实测 3 次重试扛不住，5 次加递增退避才稳
        for attempt in range(5):
            remaining = t + TOTAL_BUDGET - time.time()  # 总时限：网络黑洞时每次重试都等满 timeout，最坏要等四分钟以上，go 看起来像死机
            if remaining <= 2:
                close_conn()
                raise SystemExit(f"Jev 接口 {TOTAL_BUDGET} 秒内没有应答（网络不通或代理断了？）。")
            if _conn is None:
                _conn = _new_conn(min(timeout, remaining))
            try:
                _conn.request("POST", "/v1/systemone", body=body, headers=headers)
                resp = _conn.getresponse()
                raw = resp.read()
                break
            except (http.client.HTTPException, OSError):
                close_conn()
                if attempt == 4:
                    raise SystemExit("Jev 接口连接失败（重试 5 次都不行）。")
                time.sleep(0.6 * (attempt + 1))
        if resp.getheader("Connection", "").lower() == "close":
            close_conn()
    if resp.status != 200:
        msg = raw.decode("utf-8", "replace")[:400].replace(key, "[REDACTED]")
        raise SystemExit(f"Jev 接口返回 {resp.status}: {msg}")
    out = json.loads(raw.decode())
    out["_elapsed_s"] = round(time.time() - t, 2)
    return out


def build_state(messages, relationship="", background=""):
    """照安卓版 JevQuestions.buildState：from 用 me/other，带 latest_from，只取最近 10 条。"""
    last = messages[-10:]
    chat = {"relationship": relationship, "messages": [{"from": m["from"], "text": m["text"]} for m in last],
            "latest_from": last[-1]["from"] if last else "other"}
    state = {"chat": chat}
    if background:
        state["background"] = background
    return state


def judge(messages, relationship=""):
    """messages: [{"from":"me"|"other","text":...}]，只取最近 10 条。"""
    _require()
    state = build_state(messages, relationship)
    return _post(state, Q.JUDGE_QUESTIONS)


def rank(messages, candidates, relationship=""):
    _require()
    state = build_state(messages, relationship)
    return _post(state, Q.build_rank_question(candidates))


OPS = {
    "TAP": "Tap one of the controls listed in tap_target. Use this to open a page, switch a tab or enter a list item.",
    "SCROLL_DOWN": "Scroll down to reveal more content below (in a full-screen video feed this moves on to the next video). Use only if the control or content needed for the goal is not on screen.",
    "SCROLL_UP": "Scroll up to reveal content above (in a full-screen video feed this goes back to the previous video).",
    "BACK": "Press the system Back button, to leave a wrong page or close a panel.",
    "WAIT": "Wait one second because the page looks like it is still loading.",
    "DONE": "The goal is already achieved: the current screen is the final state the goal asked for. Nothing more to do.",
    "BLOCKED": "The goal cannot be reached from here without a risky or irreversible action, or no control on screen is relevant.",
}


# 扩展操作集（2026-10-10 晚，本人问「不光是点控件，手机的基础操作他也应该会做吧」）：离线探针 scratch/ops_probe.py 21 个合成页面 42 次里 40 次选对，
# 原有 TAP/SCROLL/BACK/DONE 的判断没被带偏。Jev 是按文字描述的选项判断，不用重训。环境变量 PHONELAB_NO_EXT=1 可关掉（对照用）。
EXT_OPS = {
    "HOME": "Press the Home button to show the phone's home screen (desktop). Use it when the goal is about the home screen itself, or to leave the current app when nothing else fits. If the goal is to open a named app, prefer OPEN_APP.",
    "RECENTS": "Open the recent apps overview (app switcher) to switch to a recently used app.",
    "NOTIFICATIONS": "Pull down the notification shade from the top of the screen, to read or open notifications.",
    "SWIPE_LEFT": "Swipe horizontally from right to left on the screen or on the control given in tap_target: next page, next card, or reveal items hidden to the right in a horizontally scrolling row.",
    "SWIPE_RIGHT": "Swipe horizontally from left to right: previous page, or go back to items hidden to the left.",
    "LONG_PRESS": "Press and hold the control given in tap_target for one second, to open its context menu (delete, copy, select, reorder).",
    "DOUBLE_TAP": "Double-tap the main content in the middle of the screen (for example double-tap a video or a photo to like it). No tap_target is needed.",
    "SCREENSHOT": "Take a screenshot of the current screen.",
    "VOLUME_UP": "Press the volume up key.",
    "VOLUME_DOWN": "Press the volume down key.",
    "PINCH_OUT": "Spread two fingers apart on the main content (zoom in): enlarge a photo, a map or a page.",
    "PINCH_IN": "Pinch two fingers together on the main content (zoom out): shrink a photo, a map or a page.",
}
ENTER_OP = "Press the Enter key to submit the text in the focused input box (for example a search box without a search button). Only choose it when the goal asks to search or submit and the text is already typed."
OPEN_APP_OP = "Launch another app directly by name, from anywhere. Preferred when the goal asks to open a named app that is not the current app. The app is given in open_target."
TARGET_OPS = ("TAP", "LONG_PRESS")  # 要从 tap_target 里选一个控件的操作（左右滑可选也可不选，双击点屏幕正中央）


CONFIRM_Q = ("This step would cause an externally visible or irreversible effect: sending or posting something, liking, following, "
             "favoriting, buying or paying, deleting, or changing a setting. A human must confirm such a step first.")


OCR_ONLY_NOTE = ("The screen list was read by OCR text only. Only controls that have visible text are listed; icon-only buttons "
                 "(heart, back arrow, close X, magnifier, plus) are NOT listed. If the control the goal needs is not in the list, "
                 "answer BLOCKED instead of tapping a different item.")


def cand_line(c, marked=()):
    """清单里的一行。marked 里的键是图上画了红框的没名字图标：写成 icon (red box)，让模型去图上看框里画的是什么。"""
    nm = "icon (red box)" if c["key"] in marked else c["name"]
    return f'{c["kind"]}: {nm} [{c["pos"]}]' + (" (currently selected)" if c.get("sel") else "") + (" (title of the chat that is open right now)" if c.get("title") else "")


SCREENSHOT_NOTE = ("The screenshot is the current screen. A list entry labelled 'icon (red box)' has no name: in the screenshot it is outlined by a red box "
                   "labelled with its key, so look at the picture inside the box to decide what the icon is.")


def build_questions(cands, goal, with_confirm=True, inputs=None, text=None, ext=True, open_apps=None, enter=False, marked=()):
    """一次请求里并行问：操作（含 DONE/BLOCKED）、点击目标、可选的输入目标、以及 needs_confirm（这一步危险不危险）。
    对照实验（知识库 jev_bench，29 个真实页面目标）：这样问准确率 97%；把 DONE/BLOCKED 混进目标选项里（知识库 jev-cu 的写法）只有 86%，
    因为它不会说『已经到了』；needs_confirm 对『点赞、收藏』这类危险步给 0.61 到 0.78，安全步最高 0.32，分得开（阈值 0.45）。
    ext：带上扩展操作集（回桌面、最近应用、下拉通知、左右滑、长按、双击、截图、音量）；open_apps：{key: 名字}，给了就多一个 OPEN_APP 和 open_target。"""
    ops = dict(OPS)
    if ext and not os.environ.get("PHONELAB_NO_EXT"):
        ops.update(EXT_OPS)
        if open_apps:
            ops["OPEN_APP"] = OPEN_APP_OP
        if enter:
            ops["ENTER"] = ENTER_OP
    else:
        ext = False
    if not cands:
        for k in TARGET_OPS:
            ops.pop(k, None)
    if inputs and text:
        ops["TYPE_TEXT"] = ("Type the exact text that the user supplied into one of the input boxes listed in type_target. "
                            "Use it for a search box when the goal needs a search and the box is still empty or has other text.")
    q = {"op": {"type": "choice", "criteria": ops, "instructions":
                "You operate an Android phone. Pick the single next step that makes progress toward the goal, judging from the screen list and the history. "
                "Prefer TAP on the control whose label matches the goal. " + ("Use the other operations only when the goal needs them. " if ext else "")
                + "Never repeat an action that already had no effect. "
                "Choose DONE only when the screen already shows what the goal asks for. "
                "If the control the goal needs is not on the screen: when the screen is a menu, sheet or list that the goal itself just opened (for example after a long press, showing items like reply, share, favorite), "
                "the needed item is probably hidden further away: SCROLL_DOWN when the items are stacked vertically (one item per row), SWIPE_LEFT only when they sit in one horizontal row of icons; otherwise you are probably inside an unrelated panel, popup or sub-page that covers it: "
                "leave it first (BACK, or TAP its close/back control). Do not choose DONE."}}
    if cands:
        q["tap_target"] = {"type": "choice", "criteria": {c["key"]: cand_line(c, marked) for c in cands}, "instructions":
                           "If the next step is TAP or LONG_PRESS (or a horizontal swipe along one row), which listed control is the target? Choose the one whose label best matches the goal; "
                           "if the same label appears twice, use the position tag and the goal's wording to decide. "
                           "When an avatar, a name and a card all belong to one list item and would open the same thing, choose the main body of the item (the card or row), not the small avatar or name unless the goal is about the person."}
    if inputs and text:
        q["type_target"] = {"type": "choice", "criteria": {c["key"]: f'{c["name"]} [{c["pos"]}]' for c in inputs}, "instructions":
                            "If the next step is TYPE_TEXT, which input box should receive the text? Prefer a search box."}
    if ext and open_apps:
        q["open_target"] = {"type": "choice", "criteria": dict(open_apps), "instructions": "If the next step is OPEN_APP, which app should be launched?"}
    if with_confirm:
        q["needs_confirm"] = {"type": "noul", "instructions": CONFIRM_Q}
    return q


NO_BOX_NOTE = ("The user supplied a text that must be typed, but it has NOT been typed yet and no input box is on the screen right now. "
               "First open the search page or focus the search field: tap the search bar itself (the placeholder or hint area). "
               "Do not tap a search/submit button (it would search whatever the bar currently holds, not the supplied text), "
               "and do not open any result or item. Once an input box appears, the text can be typed into it.")  # 知乎首页右边红色「搜索」按钮搜的是搜索栏里轮播的热搜词，不是要搜的字；Jev 看不见 text，只能猜（2026-10-12）


def decide(goal, app, cands, history, inputs=None, text=None, fresh=False, with_confirm=True, ocr_only=False, open_apps=None, enter=False, text_pending=False, image=None, marked=()):
    """手机界面『下一步做什么』：操作和点击目标放在同一个请求里问（别人的 Jev 浏览器/手机项目都这么做，一次往返出多个决定）。
    只采用与所选操作匹配的那个答案。cands 来自 uiread.candidates。history 是 [{"action","result"}]。
    inputs：页面上的输入框候选（带 key）；text：本次允许输入的原文（由人给，Jev 只决定往哪个框里输，不写内容）。"""
    screen = [f'{c["key"]} {cand_line(c, marked)}' for c in cands]
    state = {"goal": goal, "app": app, "screen": "\n".join(screen), "history": history[-6:]}
    assets = None
    if image:   # 同一个请求带一张压缩截图（有没名字的图标时，图标在图上画红框）：其余和纯文字完全一样
        assets = {"SCREENSHOT_IMG": {"type": "image", "format": "jpg", "data_base64": base64.b64encode(open(image, "rb").read()).decode()}}
        state["screenshot"] = "SCREENSHOT_IMG"
        state["screenshot_note"] = SCREENSHOT_NOTE
    if ocr_only:
        state["screen_note"] = OCR_ONLY_NOTE
    if inputs and text:
        state["text_to_type"] = text
        state["inputs"] = "\n".join(f'{c["key"]} {c["name"]} [{c["pos"]}]' for c in inputs)
    elif text and text_pending:
        state["text_note"] = NO_BOX_NOTE
    r = _post(state, build_questions(cands, goal, with_confirm, inputs, text, open_apps=open_apps, enter=enter, marked=marked), fresh=fresh, assets=assets)
    a = r.get("answers", {})
    op = a.get("op", {})
    tt = a.get("tap_target", {})
    ty = a.get("type_target", {})
    ot = a.get("open_target", {})
    return {"open_target": ot.get("choice"), "open_conf": ot.get("confidence", 0), "op": op.get("choice"), "op_conf": op.get("confidence", 0), "target": tt.get("choice"), "target_conf": tt.get("confidence", 0),
            "type_target": ty.get("choice"), "type_conf": ty.get("confidence", 0),
            "confirm": a.get("needs_confirm", {}).get("noul"),
            "op_probs": op.get("probabilities", {}), "target_probs": tt.get("probabilities", {}),
            "elapsed": r.get("_elapsed_s"), "usage": r.get("usage", {}), "_state": state, "_answers": a}


def summarize(resp):
    """把原始应答压成一行一项，给人和模型看。"""
    a = resp.get("answers", resp)
    lines = []
    for k, v in a.items():
        if isinstance(v, dict):
            if "choice" in v:
                lines.append(f'{k}: {v["choice"]} (信心 {v.get("confidence", 0):.2f})')
            elif "score" in v:
                lines.append(f'{k}: 分数 {v["score"]:.2f} (信心 {v.get("confidence", 0):.2f})')
            elif "noul" in v:
                lines.append(f'{k}: 倾向为真 {v["noul"]:.2f}')
            else:
                lines.append(f"{k}: {json.dumps(v, ensure_ascii=False)[:120]}")
    lines.append(f'[用时 {resp.get("_elapsed_s")}s]')
    return "\n".join(lines)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sp = ap.add_subparsers(dest="cmd", required=True)
    a = sp.add_parser("judge"); a.add_argument("file"); a.add_argument("--relationship", default=""); a.add_argument("--raw", action="store_true")
    b = sp.add_parser("rank"); b.add_argument("file"); b.add_argument("c1"); b.add_argument("c2"); b.add_argument("c3"); b.add_argument("--relationship", default=""); b.add_argument("--raw", action="store_true")
    args = ap.parse_args()
    _require()     # 没开/没装/没密钥：先说清楚，别等读文件、联网才出错
    msgs = json.load(open(args.file, encoding="utf-8"))
    r = judge(msgs, args.relationship) if args.cmd == "judge" else rank(msgs, [args.c1, args.c2, args.c3], args.relationship)
    print(json.dumps(r, ensure_ascii=False, indent=1) if args.raw else summarize(r))
