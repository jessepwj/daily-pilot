#!/usr/bin/env python3
"""serve：时间线网页的小服务（常驻；macOS 上由 launchd 起，任务名见 daily-pilot full jobs）。

  python3 tl/serve.py [--port 8765]

做三件事：
  1. 只读地提供 <时间线>/html/ 下的网页（日页、总览页、照片），路径不许越出这个目录；html 页面里没带反馈框的（日页、总览页以外的），送出时塞一份（fbkit.snippet），所以每个页面都能交反馈；
  1b. 页面响应带 ETag（页面内容的哈希，塞反馈框之后的字节）；请求带 If-None-Match 且没变就回 304、不带正文（2026-10-17：手机 App 每分钟整页取一次日页约 28 万字节，
     页面没变时不该整页重传）。html 的 Cache-Control 是 no-cache（可以存、每次要问一下），不是 no-store。四道访问防护在 304 之前照常检查。
  1c. gzip（2026-10-17）：html 页面在请求的 Accept-Encoding 接受 gzip 时压缩（Content-Encoding: gzip；日页 28 万字节压到 8 万左右），不带的照旧回原文；页面一律带 Vary: Accept-Encoding。
     压缩版有自己的强 ETag（原版 "abc"、压缩版 "abc-gzip"），带哪个来问就按哪个比；照片等静态文件、/api 接口不压。
  2. 手机 App「时间线」标签内嵌显示的就是这里的日页 / 总览页（2026-10-16 本人：不要打开网页的方式，但内容跟网页一模一样、只维护一份），只多一个 GET /api/app/latest（最新有页面的日子）。
  3. 收本人在网页上交的反馈和给待办打的标签（App 原生页也用同样的 POST /api/feedback、/api/tag）：
       GET  /api/status?day=YYYY-MM-DD|page=index|page=other   页面打开时读（也是 60 秒一次、切回标签页时）：这页自己的反馈（在这个页面交的才算；日页还要是这一天的日页）和其中最近几条（含是否已被 learn 读过、处理结果一句话）、
                           别处来的反馈 elsewhere（会话里说的、飞书回复、别的页面交的，页面上单列折叠着）、
                           这页每个条目的状态（账本里已办 / 不用做了 / 在等谁 / 已安排）和本人反馈过没有；实时算，不是发布时写死的（tl/status.py）
       GET  /api/event-meta?day=YYYY-MM-DD&id=<事件编号>&gen=<页面的 generated>   日页详情面板点开「更多信息」时按需取这件事 meta 的全部字段（页面瘦身，tl/view.py _slim_event）；gen 对不上回 {stale:true}
       GET  /api/feedback?day=YYYY-MM-DD   这一天已交的反馈（含是否已被 learn 读过）+ 待办标签状态（旧接口，保留）
       POST /api/feedback  {day, text, page, refs}   交一段反馈（语音输入一次说完的那种）；page = {type day|index|other, path, day, hash, open, view}：在哪个页面交的（缺省按日页）；
                           refs = [{kind, label, text, thread, n, ledger_id}]：本人点条目旁边的「引」按钮引用进反馈框的那些条目（label 就是插在文字里的那串，文字里已删掉的不存；最多 30 条）
       POST /api/tag       {day, ledger_id 或 text, tag, note, who, key, page, advice}
                           tag ∈ 已办 | 不用做了 | 还在等 | 写一句 | 撤销 | 同意建议 | 不同意建议
                           后两个是本人对研判（judge）建议的态度：不改账本状态，账本历史里记一笔；advice = {do, verdict, stage, judge_id}（建议的内容，存进 tags.jsonl 和 answers.jsonl）；撤销照旧弹掉最后一条有效记录（包括态度）
                           快路径（AI 代办开着，2026-10-20）：点「同意建议」且这条建议是对外发消息（不涉及钱、承诺、账号、发布上线、删除）、现在不在 00:00–08:00，存完标签就在后台起
                           skel/agent_todo.py fast-send：把这条同意排成 owner=AI 的代办并马上派发，不用等下一次整理开跑前的学反馈。夜里点的留到早上 08:33 的 dispatch 先处理。

绑定：默认只绑 127.0.0.1（webcfg.REMOTE=False，即 web.remote=false，网页不对外）；REMOTE=True 时另绑本机 Tailscale 地址，没起来每 20 秒重试；任何时候不绑 0.0.0.0。
再加三道防护：请求来源必须是本机或 Tailscale 的 CGNAT 段、Host 头必须是本机或 Tailscale 的名字（防 DNS 重绑定）、
POST 必须是 application/json 且带 Origin 时必须同源（网页里别的站点不能偷偷提交）。请求体限制 64KB。
第四道（10-16 手机眼镜线要求）：主手机 App 被排除在 Tailscale VPN 外，经手机本机中转 127.0.0.1:18766 → 这里；手机里任何 App 都能连手机的 127.0.0.1，
所以来源是 Tailscale 地址、Host 却是本机名的请求（= 经中转进来的）要带 cookie tlk，等于 <state_dir>/tl-relay-token 的内容，不对回 403。

反馈怎么落：
  - 两种都追加进 <手机数据根>/reports/answers.jsonl，格式和飞书回复一致：{day 针对哪天, time, message_id "web-<毫秒时间戳>", text, source "web", kind "feedback"|"tag", ...}。
    反馈还带 page（在哪个页面交的：类型、路径、日页的日期、#片段、展开的区块、当时看到哪一块；手机 App 里交的另带 via=app）、page_type（day|index|other，方便筛）和
    page_items：交的那一刻那个页面上的决定、待办、问题（总览页是近几天的待办汇总，带所属日期），按页面顺序编号（tl/pageitems.py），待办配上账本编号，learn 靠它对上「第一个、第二个」。
    day：日页 = 那天；总览页、别的页 = 交的当天（另有 page_type）。
    learn.py 和 understand.py 的 facts_text 读这个文件，所以不用改它们就能用上；learn 对网页标签（账本已当场改）不再重复改账本。
  - 标签另外当场改账本（skel/ledger.py：已办 → done，不用做了 → dropped，还在等 → waiting，写一句只记历史；撤销 = 恢复到上一个标签之前）。
    每次标签也记一行进 <时间线>/理解/_feedback/tags.jsonl（网页重新打开时的状态、撤销、publish 写账本前补回都读它）。
  - 待办没有 ledger_id 的，按文字在账本里找最像的（相似度 ≥ 0.6）；找不到就新建一条（LW<日期>-<时分秒>）再标。
"""
import argparse
import datetime as dt
import gzip
import hashlib
import hmac
import ipaddress
import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlsplit, parse_qs

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
os.environ.setdefault("PHONE_ID", "main")
import prconfig  # noqa: E402
from skel import agent_todo as A  # noqa: E402
from skel import features  # noqa: E402
from skel import ledger as L  # noqa: E402
from tl import core, fbkit, pageitems, status, webcfg  # noqa: E402
from portable import fcntl  # noqa: E402  跨平台：Windows 上用 msvcrt 实现同样的 flock

MAX_BODY = 64 * 1024
MAX_TEXT = 20000            # 一段语音输入的反馈
MAX_NOTE = 500
MAX_TODO = 600
MAX_REFS = 30               # 一条反馈最多带多少条引用
ADV_DO_MAX = 400            # 研判建议（advice.do）存多长
TAGS_KEEP_DAYS = 90
STATIC_EXT = {".html", ".htm", ".css", ".js", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".ico", ".txt"}
DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
PAGE_TYPES = ("day", "index", "other")
TS_NET = ipaddress.ip_network(".".join(("100", "64", "0", "0")) + "/10")      # Tailscale 的 CGNAT 网段
RELAY_TOKEN_FILE = os.path.join(prconfig.path("paths.state_dir"), "tl-relay-token")     # 手机眼镜线生成（600），App 配置里写同一份
LOCK = threading.Lock()


def log(msg):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), msg, file=sys.stderr, flush=True)


# ---------------------------------------------------------------- 路径（函数而不是常量：测试时可以换 core.TL_ROOT）
def html_dir():
    return os.path.join(core.TL_ROOT, "html")


def tags_path():
    return L.web_tags_path()


def answers_path():
    return status.answers_path()


def learned_path():
    return status.learned_path()


# ---------------------------------------------------------------- jsonl
def read_jsonl(p):
    return status.read_jsonl(p)


def append_jsonl(p, rec):
    """追加一行（上锁，文件末尾没换行先补一个换行，写完 fsync）。"""
    os.makedirs(os.path.dirname(p), exist_ok=True)
    line = json.dumps(rec, ensure_ascii=False) + "\n"
    with open(p, "a+b") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            f.seek(0, os.SEEK_END)
            if f.tell() > 0:
                f.seek(-1, os.SEEK_END)
                if f.read(1) != b"\n":
                    f.write(b"\n")
            f.write(line.encode("utf-8"))
            f.flush()
            os.fsync(f.fileno())
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


_last_id = [0]


def new_id():
    """web-<毫秒时间戳>；同一毫秒撞了就加一。"""
    ms = int(time.time() * 1000)
    if ms <= _last_id[0]:
        ms = _last_id[0] + 1
    _last_id[0] = ms
    return f"web-{ms}"


def stamp():
    return time.strftime("%Y-%m-%d %H:%M")


class BadRequest(Exception):
    def __init__(self, msg, code=400):
        super().__init__(msg)
        self.code = code


# ---------------------------------------------------------------- 校验
def check_day(day):
    if not isinstance(day, str) or not DAY_RE.match(day):
        raise BadRequest("day 要是 YYYY-MM-DD")
    try:
        d = dt.date.fromisoformat(day)
    except ValueError:
        raise BadRequest("day 不是有效日期")
    today = dt.date.today()
    if d > today + dt.timedelta(days=1) or d < today - dt.timedelta(days=800):
        raise BadRequest("day 超出范围")
    return day


def clean_text(s, cap, name, required=True):
    s = "" if s is None else str(s)
    s = s.replace("\x00", "").strip()
    if required and not s:
        raise BadRequest(f"{name}不能为空")
    if len(s) > cap:
        raise BadRequest(f"{name}太长（最多 {cap} 字）", 413)
    return s


def clean_page(raw, day_raw):
    """交反馈时带来的「在哪个页面交的」→ (这条记的 day, page dict)。日页的 day 要合法，总览页和别的页的 day 记交的当天；缺 page 的旧页面按日页算。
    page：{type day|index|other, path, day, hash, open [展开的区块], view 当时看到哪一块}，全部清洗过长度，不信页面传来的任何东西。"""
    raw = raw if isinstance(raw, dict) else {}
    ptype = raw.get("type") if raw.get("type") in PAGE_TYPES else "day"
    if ptype == "day":
        day = check_day(day_raw)
    else:
        day = time.strftime("%Y-%m-%d")
    def cut(x, n):      # 页面上下文只是辅助信息：不是字符串的当没有，太长的截断，绝不因为它让反馈交不上
        return x.replace("\x00", "").strip()[:n] if isinstance(x, str) else (str(x)[:n] if isinstance(x, (int, float)) and not isinstance(x, bool) else "")
    path = urlsplit(cut(raw.get("path"), 200)).path
    if not path.startswith("/") or any(ord(c) < 32 for c in path):
        path = f"/{day}.html" if ptype == "day" else ("/index.html" if ptype == "index" else "/")
    opens = [cut(x, 60) for x in (raw.get("open") if isinstance(raw.get("open"), list) else [])[:12] if isinstance(x, str)]
    page = {"type": ptype, "path": path, "day": day if ptype == "day" else "", "hash": cut(raw.get("hash"), 300), "open": [x for x in opens if x], "view": cut(raw.get("view"), 80)}
    if raw.get("via") == "app":      # 手机 App「时间线」标签里交的（页面脚本认出 App 的 User-Agent）；只记 app，别的值不信
        page["via"] = "app"
    return day, page


def _cut(x, n):
    """页面传来的辅助信息：不是字符串当没有，去掉空字符和首尾空白，太长截断；绝不抛。"""
    return x.replace("\x00", "").strip()[:n] if isinstance(x, str) else ""


def clean_advice(raw):
    """POST /api/tag 带来的 advice = {do, verdict, stage, judge_id}（本人对哪条建议点的态度）→ 清洗后的 dict；没有可用内容返回 None。不信页面传来的任何东西，不抛。"""
    if not isinstance(raw, dict):
        return None
    out = {"do": _cut(raw.get("do"), ADV_DO_MAX), "verdict": _cut(raw.get("verdict"), 20), "stage": _cut(raw.get("stage"), 20), "judge_id": _cut(raw.get("judge_id"), 40)}
    return out if any(out.values()) else None


def clean_refs(raw, text):
    """POST /api/feedback 带来的 refs（本人点条目旁边的「引」按钮引用进反馈框的那些）→ 清洗后的列表，最多 MAX_REFS 条，每条只留 kind/label/text/thread/n/ledger_id。
    label 是插在反馈文字里的那串：没有 label 的、label 在最终文字里已经不在的（本人删掉了）、同一个 label 重复的都不存。
    不是列表、不是 dict、字段类型不对一律当没有；绝不因为它让反馈交不上（不抛）。"""
    if not isinstance(raw, list):
        return []
    out, seen = [], set()
    for r in raw:
        if len(out) >= MAX_REFS:
            break
        if not isinstance(r, dict):
            continue
        label = _cut(r.get("label"), 200)
        if not label or label in seen or label not in text:
            continue
        seen.add(label)
        n = r.get("n")
        n = n if isinstance(n, int) and not isinstance(n, bool) else (int(n) if isinstance(n, str) and n.isdigit() and len(n) <= 4 else 0)
        out.append({"kind": _cut(r.get("kind"), 20), "label": label, "text": _cut(r.get("text"), 200), "thread": _cut(r.get("thread"), 80),
                    "n": n if 0 < n < 10000 else 0, "ledger_id": _cut(r.get("ledger_id"), 80)})
    return out


# ---------------------------------------------------------------- 标签状态
def tag_records(days=TAGS_KEEP_DAYS):
    return L.web_tag_records(days)


def build_groups(recs):
    """按 ledger_id 重放：撤销弹掉上一条有效记录。返回 {ledger_id: {active: [...], keys: [...], texts: [...]}}。"""
    groups = {}
    for r in recs:
        g = groups.setdefault(r.get("ledger_id", ""), {"active": [], "keys": [], "texts": []})
        if r.get("key") and r["key"] not in g["keys"]:
            g["keys"].append(r["key"])
        if r.get("text") and r["text"] not in g["texts"]:
            g["texts"].append(r["text"])
        if r["tag"] == "撤销":
            if g["active"]:
                g["active"].pop()
        else:
            g["active"].append(r)
    return groups


def summarize(groups, ledger):
    by_id = {x.get("id"): x for x in ledger.get("items", [])}
    out = {}
    for lid, g in groups.items():
        act = g["active"]
        st = next((r for r in reversed(act) if r["tag"] in L.WEB_TAGS), None)
        vt = next((r for r in reversed(act) if r["tag"] in L.WEB_VOTES), None)        # 最近一条有效的态度（同意建议 | 不同意建议）
        sn = next((r for r in reversed(act) if r["tag"] == "延后"), None)
        nt = next((r for r in reversed(act) if r.get("note")), None)
        item = by_id.get(lid)
        out[lid] = {"ledger_id": lid, "tag": st["tag"] if st else "", "tag_at": st["at"] if st else "",
                    "vote": vt["tag"] if vt else "", "vote_at": vt["at"] if vt else "", "vote_do": str((vt.get("advice") or {}).get("do") or "")[:ADV_DO_MAX] if vt and isinstance(vt.get("advice"), dict) else "",
                    "snooze": sn.get("remind_on", "") if sn else "", "snooze_at": sn.get("at", "") if sn else "",
                    "note": nt["note"] if nt else "", "note_at": nt["at"] if nt else "", "can_undo": bool(act),
                    "undo_label": ("撤销「" + act[-1]["tag"] + "」") if act and (act[-1]["tag"] in L.WEB_TAGS or act[-1]["tag"] in L.WEB_VOTES or act[-1]["tag"] == "延后") else ("撤销这一句" if act else ""),
                    "keys": g["keys"][-6:], "texts": [t[:200] for t in g["texts"][-4:]],
                    "text": (item or {}).get("text", "")[:200], "status": (item or {}).get("status", "")}
    return out


def resolve_group(groups, ledger, ledger_id, key, text):
    """这条待办对应哪个账本条目：页面给的编号 → 已经打过标签的同一条（key 或文字相同）→ 账本里文字最像的。返回 (ledger_id, 条目或 None)。"""
    if ledger_id and (ledger_id in groups or L.find_item(ledger, ledger_id)):
        return ledger_id, L.find_item(ledger, ledger_id)
    if key:
        for lid, g in groups.items():
            if key in g["keys"]:
                return lid, L.find_item(ledger, lid)
    if text:
        for lid, g in groups.items():
            if any(L.sim(text, t) >= 0.85 for t in g["texts"]):
                return lid, L.find_item(ledger, lid)
    item = L.find_item(ledger, "", text)
    return (item["id"], item) if item else ("", None)


def tag_sentence(tag, todo_text, note, advice=None, undo_tag="", remind_on="", as_rule=False):
    t = todo_text
    adv_do = str((advice or {}).get("do") or "") if isinstance(advice, dict) else ""
    if tag == "已办":
        s = f"【网页标签】本人在网页上把待办「{t}」标为「已办」（这件事本人已经办了；账本已当场改成 done）"
    elif tag == "不用做了":
        s = f"【网页标签】本人在网页上把待办「{t}」标为「不用做了」（不用再做，也不用再提醒；账本已当场改成 dropped）"
    elif tag == "还在等":
        s = f"【网页标签】本人在网页上把待办「{t}」标为「还在等」（事还没完，在等对方或时机；账本已当场改成 waiting）"
    elif tag == "延后":
        s = f"【网页标签】本人在网页上把待办「{t}」延后到 {remind_on} 再提醒（到那天前不再打扰；账本 remind_on 已当场更新）"
    elif tag == "写一句":
        s = f"【网页标签·立规矩】本人在网页上针对待办「{t}」定了一条长期整理规矩" if as_rule else f"【网页标签】本人在网页上给待办「{t}」写了一句"
    elif tag in L.WEB_VOTES:      # 对研判建议的态度：账本状态不变
        s = f"【网页标签】本人在网页上对待办「{t}」的建议" + (f"「{adv_do}」" if adv_do else "") + f"点了「{'同意' if tag == '同意建议' else '不同意'}」（这是本人对建议的态度；账本状态不变）"
    elif undo_tag in L.WEB_VOTES:
        s = f"【网页标签】本人在网页上撤销了对待办「{t}」的建议态度「{undo_tag}」（账本状态不变）"
    elif undo_tag == "延后":
        s = f"【网页标签】本人在网页上撤销了对待办「{t}」的延后提醒（remind_on 已恢复）"
    else:
        s = f"【网页标签】本人在网页上撤销了对待办「{t}」的上一个标签（账本已恢复）"
    return s + (f"：{note}" if note else "")


# ---------------------------------------------------------------- 接口：交反馈、打标签、读状态
def submit_feedback(body):
    day, page = clean_page(body.get("page"), body.get("day"))
    text = clean_text(body.get("text"), MAX_TEXT, "反馈")
    with LOCK:
        p = answers_path()
        now = time.time()
        for a in reversed(read_jsonl(p)[-30:]):       # 连点两下：60 秒内同一页同一段话只收一条
            if a.get("source") == "web" and a.get("kind") == "feedback" and a.get("day") == day and a.get("text") == text and (a.get("page") or {}).get("type", "day") == page["type"]:
                ms = int(str(a.get("message_id", "web-0"))[4:] or 0)
                if now * 1000 - ms < 60000:
                    return {"ok": True, "id": a["message_id"], "duplicate": True}
        rec = {"day": day, "time": stamp(), "message_id": new_id(), "text": text, "source": "web", "kind": "feedback", "page": page, "page_type": page["type"]}
        try:      # 本人是看着页面按顺序一条条说的（「第一个……第二个……」）：存下这一刻那个页面上的条目和顺序（待办配上账本编号），凌晨重出页面后 learn 也对得上
            rec["page_items"] = status.page_items(page["type"], day, L.load())
        except Exception as e:  # noqa: BLE001
            log(f"存页面条目失败（不影响收反馈）：{type(e).__name__}: {e}")
        refs = clean_refs(body.get("refs"), text)      # 本人点「引」把条目引用进框里的（label 还在文字里的才存）；没有就不加这个键，记录和以前一样
        if refs:
            rec["refs"] = refs
        append_jsonl(p, rec)
    log(f"收到反馈 {rec['message_id']} page={page['type']} day={day} {len(text)} 字" + (f" 引用 {len(rec['refs'])} 条" if rec.get("refs") else ""))
    row = status.public_row(status.feedback_row(rec, status.learned_map(), status.today_str()))
    return {"ok": True, "id": rec["message_id"], "time": rec["time"], "row": row}


FAST_LOG = os.path.join(prconfig.path("paths.state_dir"), "agent-todo-fast.log")


def spawn_fast_send():
    """后台起 skel/agent_todo.py fast-send（只处理表态、排上同意了的对外消息、派发到期的）。单独成函数：测试里换掉它，不真起进程。"""
    os.makedirs(os.path.dirname(FAST_LOG), exist_ok=True)
    with open(FAST_LOG, "a", encoding="utf-8") as lg:
        subprocess.Popen([sys.executable, A.__file__, "fast-send"], cwd=SCRIPTS, stdout=lg, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)


def maybe_fast_send(day, advice):
    """本人点了「同意建议」之后的快路径：AI 代办开着、这条建议是对外发消息的（见 A.fast_ok）才起后台进程；返回起没起。出错只记日志，不影响标签已经存下。"""
    if not features.agent_todo_on() or not advice or not advice.get("judge_id"):
        return False
    try:
        if not A.fast_ok(A.advice_for(day, advice["judge_id"]), advice.get("verdict", "")):
            return False
        spawn_fast_send()
        log(f"同意建议 {advice['judge_id']}（{day}）是对外发消息，已在后台排上并派发")
        return True
    except Exception as e:  # noqa: BLE001
        log(f"快路径没起成（标签已存，下一次学反馈会处理）：{type(e).__name__}: {e}")
        return False


def submit_tag(body):
    day = check_day(body.get("day"))
    tag = body.get("tag")
    if tag not in L.WEB_ACTIONS:
        raise BadRequest("tag 要是：" + "、".join(L.WEB_ACTIONS))
    text = clean_text(body.get("text"), MAX_TODO, "待办原文", required=False)
    ledger_id = clean_text(body.get("ledger_id"), 80, "ledger_id", required=False)
    key = clean_text(body.get("key"), 64, "key", required=False)
    note = clean_text(body.get("note"), MAX_NOTE, "备注", required=(tag == "写一句"))
    who = clean_text(body.get("who"), 40, "who", required=False)
    page = clean_page(body.get("page"), day)[1] if isinstance(body.get("page"), dict) else None      # 在哪个页面标的（缺了就不记）
    advice = clean_advice(body.get("advice")) if tag in L.WEB_VOTES else None      # 同意 / 不同意的是哪一条建议；别的标签带了也不存
    remind_on = ""
    if tag == "延后":
        remind_on = clean_text(body.get("remind_on"), 10, "延后日期")
        if not DAY_RE.match(remind_on):
            raise BadRequest("延后日期要是 YYYY-MM-DD")
        try:
            rd = dt.date.fromisoformat(remind_on)
        except ValueError:
            raise BadRequest("延后日期不是有效日期")
        today = dt.date.today()
        if rd <= today or rd > today + dt.timedelta(days=365):
            raise BadRequest("延后日期要大于今天且在一年内")
    as_rule = bool(body.get("as_rule")) if tag == "写一句" else False
    if not (text or ledger_id or key):
        raise BadRequest("要给 ledger_id 或待办原文")
    with LOCK, L.file_lock():
        ledger = L.load()
        recs = tag_records()
        groups = build_groups(recs)
        lid, item = resolve_group(groups, ledger, ledger_id, key, text)
        created = False
        at = stamp()
        rid = new_id()
        if tag == "撤销":
            g = groups.get(lid)
            if not lid or not g or not g["active"]:
                raise BadRequest("没有可撤销的标签", 409)
            popped = g["active"][-1]
            rec = {"id": rid, "at": at, "day": day, "tag": "撤销", "ledger_id": lid, "key": key, "text": text or popped.get("text", ""),
                   "undo_of": popped["id"], "undo_tag": popped["tag"], "restore_status": popped.get("prev_status") if popped["tag"] in L.WEB_TAGS else None}
            if popped["tag"] == "延后":
                rec["restore_remind_on"] = str(popped.get("prev_remind_on") or "")
        else:
            if not lid:
                if not text:
                    raise BadRequest("账本里找不到这条，又没给待办原文", 404)
                lid, created = L.web_new_id(ledger.get("items", []), at + ":00"), True
            elif item is None:                   # 以前网页新建的条目被别处写回的账本盖掉了：照记录重建
                text = text or (groups.get(lid, {}).get("texts") or [""])[-1]
                if not text:
                    raise BadRequest("账本里找不到这条，又没给待办原文", 404)
                created = True
            rec = {"id": rid, "at": at, "day": day, "tag": tag, "ledger_id": lid, "key": key, "text": text or (item or {}).get("text", ""),
                   "who": who, "note": note, "created": created, "prev_status": "open" if created else (item or {}).get("status", "open")}
            if tag == "延后":
                rec["remind_on"] = remind_on
                rec["prev_remind_on"] = str((item or {}).get("remind_on") or "")
            if as_rule:
                rec["as_rule"] = True
            if advice:
                rec["advice"] = advice
        # 先记 tags.jsonl（重放的依据），再改账本，最后写 answers.jsonl；中途死了 publish 前 reapply_web 能补账本
        append_jsonl(tags_path(), rec)
        L.web_apply(ledger, rec)
        L.save(ledger)
        groups = build_groups(tag_records())
        summ = summarize({lid: groups[lid]}, ledger)[lid]
        todo_text = rec["text"] or summ["text"]
        ans = {"day": day, "time": at, "message_id": rid, "text": tag_sentence(tag, todo_text, note if tag != "撤销" else "", advice, rec.get("undo_tag", "") if tag == "撤销" else "", remind_on=remind_on, as_rule=as_rule),
               "source": "web", "kind": "tag", "tag": tag, "ledger_id": lid, "applied": True}
        if note and tag != "撤销":
            ans["note"] = note
        if remind_on:
            ans["remind_on"] = remind_on
        if as_rule:
            ans["as_rule"] = True
        if advice:
            ans["advice"] = advice
        if page:
            ans["page"], ans["page_type"] = page, page["type"]
        append_jsonl(answers_path(), ans)
    log(f"标签 {rid} day={day} {tag} → {lid}{'（新建）' if created else ''}")
    if tag == "同意建议":
        maybe_fast_send(day, advice)
    return {"ok": True, "id": rid, "ledger_id": lid, "created": created, "summary": summ}


BATCH_TAGS = ("已办", "不用做了", "还在等", "延后")
MAX_BATCH = 30


def submit_tag_batch(body):
    day = check_day(body.get("day"))
    tag = body.get("tag")
    if tag not in BATCH_TAGS:
        raise BadRequest("批量 tag 要是：" + "、".join(BATCH_TAGS))
    items = body.get("items")
    if not isinstance(items, list) or not items:
        raise BadRequest("items 不能为空")
    if len(items) > MAX_BATCH:
        raise BadRequest(f"单次批量最多 {MAX_BATCH} 条", 413)
    note = clean_text(body.get("note"), MAX_NOTE, "备注", required=False)
    remind_on = body.get("remind_on") if tag == "延后" else ""
    page = body.get("page") if isinstance(body.get("page"), dict) else None
    results = []
    for raw in items:
        if not isinstance(raw, dict):
            raise BadRequest("items 每项要是 JSON 对象")
        single = {"day": day, "tag": tag, "note": raw.get("note") if raw.get("note") is not None else note,
                  "ledger_id": raw.get("ledger_id") or "", "text": raw.get("text") or "",
                  "who": raw.get("who") or "", "key": raw.get("key") or ""}
        if remind_on:
            single["remind_on"] = remind_on
        if page:
            single["page"] = page
        results.append(submit_tag(single))
    return {"ok": True, "count": len(results), "results": results}


def view_feedback(day):
    """旧接口（保留）：这一天已交的反馈 + 待办标签状态。新网页读 view_status。"""
    check_day(day)
    fb = [status.public_row(r) for r in status.web_feedback() if r["day"] == day and r["page"].get("type") == "day"]      # 只要在这天的日页交的（总览页交的 day 记交的当天，不算）
    return {"ok": True, "day": day, "now": stamp(), "feedback": fb, "tags": summarize(build_groups(tag_records()), L.load())}


def view_status(query):
    """GET /api/status?day=YYYY-MM-DD | page=index | page=other：页面打开时读的一切（反馈、处理结果、条目状态），实时算。"""
    day = (query.get("day") or [""])[0]
    if day:
        check_day(day)
        return status.build("day", day, summarize(build_groups(tag_records()), L.load()))
    ptype = (query.get("page") or ["index"])[0]
    if ptype not in ("index", "other"):
        raise BadRequest("page 要是 index 或 other")
    return status.build(ptype)


_meta_cache = {}      # day -> ((mtime_ns, size), {事件编号: meta}, generated)；事件文件没变就不重读（一天的事件文件几百 KB）
META_CACHE_DAYS = 4


def view_event_meta(query):
    """GET /api/event-meta?day=YYYY-MM-DD&id=<事件编号>&gen=<页面里的 generated>：日页详情面板点开「更多信息」时按需取这件事的 meta 全部字段。
    为什么：页面里只嵌画图用得到的几个 meta 键（tl/view.py _slim_event），其余（来源路径、包名、画面文字逐字稿……）占了页面 4 万字节，平时没人看。
    gen 是页面生成时事件文件的 generated；事件文件之后又重出过（generated 不同）就回 stale，页面提示刷新，不把别的事件的信息当成这件的。
    返回 {ok, id, meta}；没有这件事的 meta 回空 {}。"""
    day = check_day((query.get("day") or [""])[0])
    eid = (query.get("id") or [""])[0]
    if not eid or len(eid) > 80:
        raise BadRequest("id 不对")
    gen = (query.get("gen") or [""])[0][:64]
    p = core.events_path(day)
    try:
        st = os.stat(p)
    except OSError:
        raise BadRequest("没有这一天的事件文件", 404)
    key = (st.st_mtime_ns, st.st_size)
    ent = _meta_cache.get(day)
    if not ent or ent[0] != key:
        data = core.load_json(p)
        if not isinstance(data, dict):
            raise BadRequest("这一天的事件文件读不了", 500)
        idx = {str(e.get("id")): e["meta"] for e in (data.get("events") if isinstance(data.get("events"), list) else []) if isinstance(e, dict) and e.get("id") is not None and isinstance(e.get("meta"), dict)}
        ent = (key, idx, str(data.get("generated") or ""))
        if len(_meta_cache) >= META_CACHE_DAYS:
            _meta_cache.pop(next(iter(_meta_cache)), None)
        _meta_cache[day] = ent
    if gen and ent[2] and gen != ent[2]:
        return {"ok": True, "stale": True}
    return {"ok": True, "id": eid, "meta": ent[1].get(eid) or {}}


def reapply_on_start():
    """启动时把 tags.jsonl 里账本没有的标签补上（上次中途死了的）。"""
    try:
        with L.file_lock():
            ledger = L.load()
            _, n = L.reapply_web(ledger, tag_records(14))
            if n:
                L.save(ledger)
                log(f"启动时补回 {n} 条标签到账本")
    except Exception as e:  # noqa: BLE001
        log(f"启动补账本失败：{type(e).__name__}: {e}")


# ---------------------------------------------------------------- HTTP
def host_name(h):
    h = (h or "").strip().lower()
    if h.startswith("["):
        return h[1:].split("]")[0]
    return h.rsplit(":", 1)[0] if h.count(":") == 1 else h


def host_ok(h):
    n = host_name(h)
    if not webcfg.REMOTE:
        return n in ("127.0.0.1", "localhost")
    return n in ("127.0.0.1", "localhost", webcfg.tailscale_ip() or "-") or n.endswith(".ts.net")


def peer_ok(addr):
    try:
        ip = ipaddress.ip_address(addr)
    except ValueError:
        return False
    return ip.is_loopback or ip in TS_NET


def relay_token():
    try:
        with open(RELAY_TOKEN_FILE, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def relay_ok(addr, host, cookie):
    """经手机中转进来的（来源是 Tailscale 地址、Host 是 127.0.0.1/localhost）要带 cookie tlk = 口令；口令文件读不到也拒。
    Mac 本机来源、手机浏览器直连 Tailscale 地址不走这条。"""
    try:
        if ipaddress.ip_address(addr).is_loopback:
            return True
    except ValueError:
        return False
    if host_name(host) not in ("127.0.0.1", "localhost"):
        return True
    tok = relay_token()
    vals = [p.split("=", 1)[1].strip() for p in (cookie or "").split(";") if p.strip().startswith("tlk=")]
    return bool(tok) and any(hmac.compare_digest(v.encode(), tok.encode()) for v in vals)


def latest_day():
    """html 目录里最新的 YYYY-MM-DD.html 的日子；没有返回空串。"""
    try:
        names = [n[:-5] for n in os.listdir(html_dir()) if n.endswith(".html") and DAY_RE.match(n[:-5])]
    except OSError:
        return ""
    return max(names) if names else ""


def safe_path(rel):
    """URL 路径 → html 目录里的文件；越出目录、点开头、符号链接指到外面都不行。返回绝对路径或 None。"""
    root = os.path.realpath(html_dir())
    rel = unquote(rel).lstrip("/")
    if "\x00" in rel or "\\" in rel:
        return None
    parts = [p for p in rel.split("/") if p]
    if any(p in (".", "..") or p.startswith(".") for p in parts):
        return None
    p = os.path.realpath(os.path.join(root, *parts)) if parts else os.path.join(root, "index.html")
    if not (p == root or p.startswith(root + os.sep)):
        return None
    if os.path.splitext(p)[1].lower() not in STATIC_EXT or not os.path.isfile(p):
        return None
    return p


MAX_HTML = 8 * 1024 * 1024
BODY_END = re.compile(rb"</body\s*>", re.I)


def inject_widget(data):
    """html 页面没带反馈框（页面里没有 id="tl-fb-kit" 的脚本，也不是 10-16 以前自带旧反馈框的老日页）就在最后一个 </body> 前塞一份（样式 + 脚本 + 启动），
    没有 </body> 就接在末尾（超过 8MB 的页面调用方不送进来，原样送）。"""
    if b'id="tl-fb-kit"' in data or b'id="s-fb"' in data:
        return data
    snip = fbkit.snippet(webcfg.base_url()).encode("utf-8")
    ms = list(BODY_END.finditer(data))
    return data[:ms[-1].start()] + snip + data[ms[-1].start():] if ms else data + snip


GZIP_MIN = 1024            # 小于这么多字节不压缩（压了也省不了几个字节）
GZIP_LEVEL = 6
_gz_cache = {}             # 页面 ETag -> 压缩后的字节；每分钟被取一次的页面没变就不重复压缩
GZ_CACHE_N = 8


def accepts_gzip(header):
    """请求的 Accept-Encoding 接受 gzip 吗：逗号分隔，每项可带 ;q=（q=0 表示不要）；gzip / x-gzip 写明的以写明的为准，没写明看 *。"""
    ok = star = None
    for part in (header or "").split(","):
        name, _, params = part.strip().partition(";")
        name = name.strip().lower()
        if not name:
            continue
        q = 1.0
        for pr in params.split(";"):
            k, _, v = pr.strip().partition("=")
            if k.strip().lower() == "q":
                try:
                    q = float(v.strip())
                except ValueError:
                    q = 0.0
        if name in ("gzip", "x-gzip"):
            ok = q > 0
        elif name == "*":
            star = q > 0
    return ok if ok is not None else bool(star)


def gzip_variant(etag):
    """压缩版的 ETag：在原版（强标记 "abc"）的基础上加后缀 "abc-gzip"。压缩版和原版是两种表示，字节不同，强 ETag 不能共用；
    客户端存的是哪个就带哪个来问，各比各的，不会出现拿原版的标记去换到压缩版的 304（或反过来）。"""
    return etag[:-1] + '-gzip"' if etag.endswith('"') else etag + "-gzip"


def gzipped(data, key):
    z = _gz_cache.get(key)
    if z is None:
        z = gzip.compress(data, compresslevel=GZIP_LEVEL, mtime=0)      # mtime=0：同样的内容压出同样的字节
        if len(_gz_cache) >= GZ_CACHE_N:
            _gz_cache.pop(next(iter(_gz_cache)), None)
        _gz_cache[key] = z
    return z


def etag_matches(header, etag):
    """请求的 If-None-Match 里有没有这个 ETag（支持 * 、逗号分隔的多个、W/ 弱标记；静态文件比较用弱比较）。"""
    h = (header or "").strip()
    if not h:
        return False
    if h == "*":
        return True
    norm = lambda t: t.strip()[2:] if t.strip().startswith("W/") else t.strip()
    return any(norm(t) == norm(etag) for t in h.split(","))


class Handler(BaseHTTPRequestHandler):
    server_version = "tl-serve"
    sys_version = ""
    protocol_version = "HTTP/1.1"
    timeout = 20

    def log_message(self, fmt, *args):      # 只记方法、路径、状态，不记请求体
        log(f"{self.client_address[0]} {fmt % args}")

    def _send(self, code, body=b"", ctype="application/json; charset=utf-8", extra=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, code, obj):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"), extra={"Cache-Control": "no-store"})

    def _guard(self):
        """来源、Host 检查。不通过返回 False（已回 403）。"""
        if not peer_ok(self.client_address[0]):
            self._json(403, {"ok": False, "error": "来源不允许"})
            return False
        if not host_ok(self.headers.get("Host")):
            self._json(403, {"ok": False, "error": "Host 不允许"})
            return False
        if not relay_ok(self.client_address[0], self.headers.get("Host"), self.headers.get("Cookie")):
            self._json(403, {"ok": False, "error": "经手机中转的请求口令不对"})
            return False
        return True

    def do_HEAD(self):
        self.do_GET()

    def do_OPTIONS(self):
        self.close_connection = True
        self._json(405, {"ok": False, "error": "不支持"})

    def do_GET(self):
        try:
            if not self._guard():
                return
            u = urlsplit(self.path)
            if u.path == "/favicon.ico":
                return self._send(204, b"", "image/x-icon", {"Cache-Control": "private, max-age=86400"})
            if u.path == "/api/health":
                return self._json(200, {"ok": True, "time": stamp(), "disk": not core.disk_ok(), "app": "rizhi-tl", "root": prconfig.data_root_id(core.DISK)})
            if u.path.startswith("/api/"):
                if core.disk_ok():
                    return self._json(503, {"ok": False, "error": "数据目录不可用（外接硬盘没插？）"})
                if u.path == "/api/feedback":
                    return self._json(200, view_feedback((parse_qs(u.query).get("day") or [""])[0]))
                if u.path == "/api/status":
                    return self._json(200, view_status(parse_qs(u.query)))
                if u.path == "/api/event-meta":         # 日页详情「更多信息」按需取（页面里只嵌画图用的几个 meta 键）
                    return self._json(200, view_event_meta(parse_qs(u.query)))
                if u.path == "/api/app/latest":         # 手机 App「时间线」页进来先看哪一天：最新一个已生成页面的日子（页面本身就是网页那一份，App 只内嵌显示）
                    return self._json(200, {"ok": True, "day": latest_day()})
                return self._json(404, {"ok": False, "error": "没有这个接口"})
            if core.disk_ok():
                return self._send(503, "数据目录不可用（外接硬盘没插？），网页暂时打不开".encode("utf-8"), "text/plain; charset=utf-8")
            p = safe_path(u.path)
            if not p:
                return self._send(404, "没有这个页面".encode("utf-8"), "text/plain; charset=utf-8")
            ctype = mimetypes.guess_type(p)[0] or "application/octet-stream"
            if ctype.startswith("text/") or ctype in ("application/javascript", "image/svg+xml"):
                ctype += "; charset=utf-8"
            is_html = p.endswith((".html", ".htm"))
            data = None
            if is_html and os.path.getsize(p) <= MAX_HTML:         # 每个 html 页面都要有反馈框：日页、总览页自己带了，别的页送出时塞一份
                with open(p, "rb") as f:
                    data = inject_widget(f.read())
            size = len(data) if data is not None else os.path.getsize(p)
            cache = "no-cache" if is_html else "private, max-age=3600"      # html：浏览器可以存，但每次要带 ETag 问一下（没变回 304）；不是 no-store
            if data is not None:
                etag = '"' + hashlib.sha256(data).hexdigest()[:32] + '"'      # 页面内容（含送出时塞的反馈框）的哈希：页面重出、反馈框代码变了才会变
            else:
                st = os.stat(p)
                etag = '"%x-%x"' % (st.st_mtime_ns, st.st_size)
            # gzip（2026-10-17）：只压 html 页面，且请求的 Accept-Encoding 接受 gzip 才压；不带的照旧回原文。页面一律带 Vary: Accept-Encoding（缓存要按它分开存）；
            # 压缩版用自己的 ETag（原版的后面加 -gzip），304 按各自的比
            gz = data is not None and len(data) >= GZIP_MIN and accepts_gzip(self.headers.get("Accept-Encoding"))
            body, enc_etag = data, etag
            if gz:
                enc_etag = gzip_variant(etag)
            vary = {"Vary": "Accept-Encoding"} if data is not None else {}
            if etag_matches(self.headers.get("If-None-Match"), enc_etag):          # 没变：不带正文（防护已在上面 _guard 过了）
                self.send_response(304)
                self.send_header("ETag", enc_etag)
                self.send_header("Cache-Control", cache)
                for k, v in vary.items():
                    self.send_header(k, v)
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Referrer-Policy", "no-referrer")
                self.end_headers()
                return
            if gz:
                body = gzipped(data, etag)
                size = len(body)
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(size))
            self.send_header("Cache-Control", cache)
            self.send_header("ETag", enc_etag)
            for k, v in vary.items():
                self.send_header(k, v)
            if gz:
                self.send_header("Content-Encoding", "gzip")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            if self.command != "HEAD":
                if data is not None:
                    self.wfile.write(body)
                else:
                    with open(p, "rb") as f:
                        shutil.copyfileobj(f, self.wfile)
        except BadRequest as e:
            self._json(e.code, {"ok": False, "error": str(e)})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:  # noqa: BLE001
            log("GET 出错：\n" + traceback.format_exc())
            try:
                self._json(500, {"ok": False, "error": "服务出错了，看 " + os.path.join(prconfig.path("paths.state_dir"), "tl-serve.log")})
            except OSError:
                pass

    def do_POST(self):
        try:
            if not self._guard():
                self.close_connection = True
                return
            u = urlsplit(self.path)
            if u.path not in ("/api/feedback", "/api/tag", "/api/tag-batch"):
                self.close_connection = True
                return self._json(404, {"ok": False, "error": "没有这个接口"})
            if (self.headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/json":
                self.close_connection = True
                return self._json(415, {"ok": False, "error": "Content-Type 要是 application/json"})
            origin = self.headers.get("Origin")
            if origin and urlsplit(origin).netloc.lower() != (self.headers.get("Host") or "").lower():
                self.close_connection = True
                return self._json(403, {"ok": False, "error": "跨站请求不允许"})
            try:
                n = int(self.headers.get("Content-Length") or "")
            except ValueError:
                self.close_connection = True
                return self._json(411, {"ok": False, "error": "要有 Content-Length"})
            if n < 0 or n > MAX_BODY:
                self.close_connection = True
                return self._json(413, {"ok": False, "error": f"请求体太大（最多 {MAX_BODY // 1024}KB）"})
            raw = self.rfile.read(n)
            try:
                body = json.loads(raw.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                return self._json(400, {"ok": False, "error": "请求体不是合法 JSON"})
            if not isinstance(body, dict):
                return self._json(400, {"ok": False, "error": "请求体要是 JSON 对象"})
            if core.disk_ok():
                return self._json(503, {"ok": False, "error": "数据目录不可用（外接硬盘没插？），暂时存不了"})
            if u.path == "/api/feedback":
                res = submit_feedback(body)
            elif u.path == "/api/tag-batch":
                res = submit_tag_batch(body)
            else:
                res = submit_tag(body)
            self._json(200, res)
        except BadRequest as e:
            self._json(e.code, {"ok": False, "error": str(e)})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:  # noqa: BLE001
            log("POST 出错：\n" + traceback.format_exc())
            try:
                self._json(500, {"ok": False, "error": "服务出错了，看 " + os.path.join(prconfig.path("paths.state_dir"), "tl-serve.log")})
            except OSError:
                pass


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 32


def run_tailscale(port):
    """Tailscale 地址的那个监听：地址还没就绪（刚开机、Tailscale 没起来）就每 20 秒重试。"""
    warned = False
    while True:
        ip = webcfg.tailscale_ip()       # 配了用配的，没配问 tailscale ip -4；问不到就等（空地址会绑到所有网卡，绝不能绑）
        if not ip:
            if not warned:
                log("web.remote 开着，但没有 Tailscale 地址（web.tailscale_ip 没配，tailscale ip -4 也问不到），每 20 秒重试；这期间只绑本机")
                warned = True
            time.sleep(20)
            continue
        try:
            srv = Server((ip, port), Handler)
        except OSError as e:
            if not warned:
                log(f"绑 {ip}:{port} 失败（{e}），每 20 秒重试")
                warned = True
            time.sleep(20)
            continue
        log(f"监听 http://{ip}:{port}")
        warned = False
        try:
            srv.serve_forever()
        except Exception:  # noqa: BLE001
            log("tailscale 监听出错：\n" + traceback.format_exc())
        finally:
            srv.server_close()
        time.sleep(5)


def main():
    ap = argparse.ArgumentParser(description="时间线网页服务：只读提供 html 目录，收反馈和待办标签")
    ap.add_argument("--port", type=int, default=webcfg.PORT)
    ap.add_argument("--loopback-only", action="store_true", help="只绑 127.0.0.1（测试用）")
    a = ap.parse_args()
    reapply_on_start()
    if webcfg.REMOTE and not a.loopback_only:          # 默认 REMOTE=False：只在本机（本人 10-15 要求不对外）
        threading.Thread(target=run_tailscale, args=(a.port,), daemon=True).start()
    try:
        srv = Server((webcfg.LOOPBACK, a.port), Handler)
    except OSError as e:
        log(f"绑 127.0.0.1:{a.port} 失败：{e}")
        sys.exit(2)
    log(f"监听 http://{webcfg.LOOPBACK}:{a.port}，网页目录 {html_dir()}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
