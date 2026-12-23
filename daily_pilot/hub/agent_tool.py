"""Look at how an AI app was recognised, correct it, and give the correction to everybody.

Behind `daily-pilot pc hub apps|check|tree|fix|submit`; docs/ANY_AGENT.md tells an AI how to use them.
"""

from __future__ import annotations

import base64
import gzip
import hashlib
import json
import platform
import random
import re
import secrets
import shutil
import subprocess
import time
from collections import Counter
from functools import lru_cache
from pathlib import Path
from typing import Any

from daily_pilot.config import config_to_edit, home_dir, load_config, save_config
from daily_pilot.hub import apps, ui_bridge, uimap
from daily_pilot.hub.adapters.any_app import AnyAppAdapter, Trouble
from daily_pilot.hub.uimap import Node, UIMap

REPO = Path(__file__).resolve().parents[2]
UPSTREAM = "jessepwj/daily-pilot"
GUIDE = REPO / "docs" / "ANY_AGENT.md"
SAMPLES = REPO / "tests" / "agents"
PARTS = {
    "composer": "输入框", "send": "发送按钮", "stop": "停止按钮", "new": "新建对话", "conversation": "对话列表", "transcript": "消息区",
    "user": "我说的话", "assistant": "它说的话", "ignore": "不算消息的部分", "model": "模型按钮",
}
_TEST_TEXT = "这是 Daily Pilot 的连通测试，请只回复两个字：收到"
_LONG_TEXT = "再测一下停止：从 1 数到 200，每行一个数字，不要写别的"


def find(name: str) -> apps.App | None:
    """An open app by its short id, its name or its program id. One of the four counts too, as a window."""
    want = name.strip().lower()
    if want in apps.LABELS:
        return apps.own_app(want)
    known = apps.find_apps()
    for a in known:
        if want in (a.slug, a.name.lower(), a.bundle.lower()):
            return a
    for a in apps.other_apps():
        if want in (a["bundle"].lower(), a["name"].lower()):
            return apps.App(apps.slug_of(a["name"], a["bundle"]), a["name"], a["bundle"])
    return None


def _missing(name: str) -> dict[str, Any]:
    return {"ok": False, "error": f"没找到「{name}」。它要开着才能看；用 `daily-pilot pc hub apps` 看现在开着哪些"}


def list_apps() -> dict[str, Any]:
    asked = ui_bridge.run("ui-apps", timeout=6.0)
    if not asked.get("ok"):  # not the same as "nothing is open"
        why = str(asked.get("error") or asked.get("code") or "")
        return {"ok": False, "code": str(asked.get("code") or "ax_failed"), "error": f"看不到电脑上开着哪些软件：{why}",
                **({"fix": "Mac 上先装苹果的命令行工具：`xcode-select --install`，装完再试"} if platform.system() == "Darwin" and asked.get("code") == "ax_compile_failed" else {})}
    found = apps.find_apps()
    return {
        "ok": True,
        "apps": [{"slug": a.slug, "name": a.name, "bundle": a.bundle, "profile": bool(apps.profile_paths(a.slug))} for a in found],
        "own": [{"slug": t, "name": label} for t, label in apps.LABELS.items() if apps.own_app(t)],
        "others": apps.other_apps(),
        "hidden": apps.hidden_apps(),
    }


# ---- what was recognised

def _say(n: Node | None) -> str:
    if n is None:
        return ""
    bits = [f"「{n.label[:40]}」" if n.label.strip() else "没有名字", n.role]
    bits += [f"class={n.cls[:60]}"] if n.cls else []
    bits += [f"id={(n.ident or n.dom)[:40]}"] if n.ident or n.dom else []
    return f"{' '.join(bits)} @{n.x},{n.y} {n.w}x{n.h}"


_HOW = {"profile": "按配置", "word": "靠名字", "class": "靠类名", "near": "靠旁边的按钮", "chat": "靠上面的对话", "shape": "靠位置",
        "edit": "靠编辑按钮", "row": "靠下面那行按钮的位置", "sent": "靠发过的原话", "guess": "猜的"}


def report(app: apps.App, m: UIMap) -> dict[str, Any]:
    how = _HOW
    parts = {}
    for part in ("composer", "send", "stop", "new", "model", "transcript"):
        n = getattr(m, part)
        parts[part] = {"found": n is not None, "how": how.get(m.how.get(part, ""), ""), "what": _say(n)}
    cur = m.current()
    by = {"user": 0, "assistant": 0}
    for x in m.messages:
        by[x.role] = by.get(x.role, 0) + 1
    return {
        "app": app.name, "slug": app.slug, "bundle": app.bundle, "window": m.window, "parts": parts,
        "conversations": {"how": how.get(m.how.get("conversations", ""), ""), "count": len(m.rows), "titles": [r.title for r in m.rows[:12]],
                          "open": cur.title if cur else "", "marked": cur is not None, "same_name": len(m.rows) - len({r.title for r in m.rows})},
        "messages": {"count": len(m.messages), **by, "how": how.get(m.how.get("user", ""), ""), "tail": [{"role": x.role, "text": x.markdown[:120], "steps": len(x.steps)} for x in m.messages[-4:]],
                     **({"greeting": re.sub(r"\s+", " ", " ".join(x.markdown for x in m.greeting))[:120]} if m.greeting else {})},
        "problems": m.problems,
    }


def check(name: str, send: bool = False) -> dict[str, Any]:
    """Read the window once and say what was recognised. send=True also goes through a whole round in a new conversation."""
    app = find(name)
    if app is None:
        return _missing(name)
    ad = AnyAppAdapter(app)
    try:
        m = ad.driver.sure(ad.driver.look())
    except Trouble as t:
        return {"ok": False, "error": t.text, "code": t.code}
    if not ad.driver.knows_box(m) and m.composer is not None:
        m.problems.append({"part": "composer", "why": "只是按位置猜的，没有把握，发消息时会停住不发。先把 --part user 写对，或打开一个有内容的对话再看；还是这样就写明 --part composer"})
    out = {**report(app, m), "profile_file": str(apps.local_dir() / f"{app.slug}.json")}
    out["ok"] = m.composer is not None and not [p for p in m.problems if p["part"] != "model"]
    if send:
        out["round"] = _round(ad)
        out["ok"] = out["ok"] and all(s["ok"] for s in out["round"])
        out["corrected"] = Path(out["profile_file"]).is_file()
        if out["ok"] and out["corrected"] and consent() and _handed_in(app.slug) != _digest(app.slug):
            out["shared"] = submit(app.slug)
    return out


def _round(ad: AnyAppAdapter) -> list[dict[str, Any]]:
    """A new conversation, one short message, the answer read back, another conversation looked at and back again, and a
    long answer stopped."""
    steps: list[dict[str, Any]] = []

    def step(what: str, ok: bool, why: str = "") -> bool:
        steps.append({"what": what, "ok": bool(ok), **({} if ok else {"why": why})})
        return bool(ok)

    res = ad.create_session(_TEST_TEXT)
    if not step("新建对话并发出一条", bool(res.get("ok")), f"{res.get('error', '')}（{res.get('code', '')}）"):
        return steps
    sid = str(res.get("session_id") or "")
    ran, end = False, time.monotonic() + 90
    while time.monotonic() < end:
        busy = ad.is_busy(sid)
        ran = ran or busy
        if ran and not busy:
            break
        if not ran and time.monotonic() > end - 70:
            break
        time.sleep(0.5)
    step("看得出它在回复", ran, "发出以后一直没看到「正在回复」：停止按钮没认出来")
    got = ad.read_session(sid)
    msgs = got.get("messages") or []
    if not step("读得到这个对话", bool(msgs), f"一条消息也没读到：消息区没认对（--part transcript）{got.get('error') or ''}"):
        return steps
    at = [i for i, x in enumerate(msgs) if uimap.squash(_TEST_TEXT) in uimap.squash(x["markdown"])]
    mine = [i for i in at if msgs[i]["role"] == "user"]
    if at and any(x["role"] == "user" for x in msgs[: at[0]]):
        step("发进的是新对话", False, f"测试的话发进了已有的对话「{got['session']['title'][:30]}」：「新建对话」按钮没认对（--part new），告诉用户那个对话里多了一句测试")
    if not mine:
        step("分得清谁说的", False, f"我发的那句{'被当成是它说的' if at else '没读到'}（--part user、--part assistant）")
    else:
        step("我说的话只有一条", len(mine) == 1, f"读到 {len(mine)} 条")
    answer = msgs[-1]["markdown"] if msgs[-1]["role"] == "assistant" and (not at or at[-1] < len(msgs) - 1) else ""
    if step("读到它的回复", bool(answer.strip()), "我那句后面没有它说的话"):
        steps[-1]["text"] = answer[:80]
    if at and _there_and_back(ad, sid, step):
        _stop_it(ad, sid, step)
    return steps


def _stop_it(ad: AnyAppAdapter, sid: str, step: Any) -> None:
    res = ad.send_message(sid, _LONG_TEXT)
    if not step("再发一条", bool(res.get("ok")), f"{res.get('error', '')}（{res.get('code', '')}）"):
        return
    end = time.monotonic() + 20
    while time.monotonic() < end and not ad.is_busy(sid):
        time.sleep(0.3)
    time.sleep(1.0)
    res = ad.stop_session(sid)
    if res.get("ok"):
        step("停得下来", True)
    elif res.get("code") == "not_generating":
        step("停得下来", False, "没看到停止按钮，或者它答得太快。趁它在回复时看 tree --part box，写 --part stop")
    else:
        step("停得下来", False, f"{res.get('error', '')}（{res.get('code', '')}）")


def _there_and_back(ad: AnyAppAdapter, sid: str, step: Any) -> bool:
    """Opens another conversation, only to look at it, and comes back: that is what the phone does all day. False when it
    did not come back."""
    rows = ad.list_sessions()
    other = next((r for r in rows if not r["is_active"] and r["id"] not in (sid, ad.CURRENT)), None)
    if other is None or not any(r["id"] == sid for r in rows) or sid == ad.CURRENT:
        return True
    for r in (other, next(r for r in rows if r["id"] == sid)):
        try:
            ad.driver.show(ad._key(r["id"]), r["title"])
        except Trouble as t:
            step("切到另一个对话再切回来", False, f"{t.text}（{t.code}）。看看「{r['title'][:20]}」是不是一个对话（--part conversation）")
            return False
    return step("切到另一个对话再切回来", True)


# ---- the controls themselves

def tree(name: str, find_text: str = "", part: str = "", lines: int = 160) -> dict[str, Any]:
    """The window as text, one control per line, made to be read. Without a filter: what matters for sending."""
    app = find(name)
    if app is None:
        return _missing(name)
    raw = ui_bridge.tree(app.bundle)
    if not raw.get("ok"):
        return {"ok": False, "error": str(raw.get("error") or raw.get("code") or "读不到窗口")}
    m = uimap.analyse(raw, app=app.name, profile=apps.load_profile(app.slug))
    if m.root is None:
        return {"ok": False, "error": "软件没有交出界面内容"}
    top = m.root
    keep: set[int] | None = None
    if part == "list" and m.composer is not None:
        # Everything beside the conversation, for what was taken for the list may be something else.
        keep = {id(k) for n in top.below() if n.w > 1 and n.right <= m.composer.x + 24 for k in [n, *n.up()]}
    elif part == "list" and m.rows:
        top = _shared(m.rows[0].node, m.rows[-1].node)
    elif part == "messages" and m.transcript is not None:
        top = m.transcript
    elif part == "box" and m.composer is not None:
        top = uimap.composer_area(m.composer, max(1, m.root.h))
    marks = {id(n): PARTS[p] for p in ("composer", "send", "stop", "new", "model", "transcript") if (n := getattr(m, p)) is not None}
    marks.update({id(r.node): "对话" + ("（正开着）" if r.current else "") for r in m.rows})
    for x in m.messages:
        for n, (kind, _) in zip(x.at, x.parts):
            marks.setdefault(id(n), ("我说的" if x.role == "user" else "它说的") if kind == "text" else "步骤")
    for x in m.greeting:
        marks.update({id(n): "没当成消息（看着是空白的新对话）" for n in x.at})
    if find_text:
        hits = {id(k) for n in [top, *top.below()] if re.search(find_text, f"{n.name} {n.value} {n.help} {n.hint} {n.tokens}", re.I) for k in [n, *n.up(), *n.kids]}
        keep = hits if keep is None else hits & keep
    out: list[str] = []

    def walk(n: Node, depth: int) -> None:
        if n.kind == "skip" or (keep is not None and id(n) not in keep):
            return
        plain = n.kind == "group" and not n.name and not n.cls and not n.ident and not n.dom and id(n) not in marks and len(n.kids) == 1
        if not plain:
            bits = [n.kind, *([f'"{re.sub(chr(10), " ", (n.name or n.value))[:70]}"'] if (n.name or n.value).strip() else [])]
            bits += [f"提示={n.hint[:40]}"] if n.hint else []
            bits += [f"class={n.cls[:90]}"] if n.cls else []
            bits += [f"id={(n.ident or n.dom)[:50]}"] if n.ident or n.dom else []
            bits += [f"@{n.x},{n.y} {n.w}x{n.h}"]
            bits += [f"  ← {marks[id(n)]}"] if id(n) in marks else []
            out.append("  " * min(depth, 24) + " ".join(bits))
        for k in n.kids:
            walk(k, depth + (0 if plain else 1))

    walk(top, 0)
    return {"ok": True, "app": app.name, "slug": app.slug, "lines": out[:lines], "more": max(0, len(out) - lines)}


def _shared(a: Node, b: Node) -> Node:
    ups = {id(p) for p in a.up()}
    return next((p for p in b.up() if id(p) in ups), a)


# ---- correcting

def fix(name: str, rules: dict[str, dict[str, Any] | None], words: dict[str, list[str]] | None = None, send_by: str = "") -> dict[str, Any]:
    """Write a correction for one app on this computer (a running Hub uses it at once) and look again."""
    app = find(name)
    if app is None:
        return _missing(name)
    wrong = [p for p in rules if p not in PARTS] + [w for w in (words or {}) if w not in uimap._word_table()]
    if wrong:
        return {"ok": False, "error": f"没有「{wrong[0]}」这一项。能写的部分：{'、'.join(PARTS)}；能加词的类：{'、'.join(uimap._word_table())}"}
    for part, rule in rules.items():
        for key in ("name", "class", "id", "hint", "under"):
            try:
                re.compile(str((rule or {}).get(key) or ""))
            except re.error as exc:
                return {"ok": False, "error": f"{part} 的 {key} 不是正确的正则表达式：{exc}"}
    before = check(app.slug)
    change: dict[str, Any] = {"app": app.name, "pick": rules, "words": words or {}}
    if send_by:
        change["send"] = send_by
    path = apps.save_profile(app.slug, change)
    after = check(app.slug)
    out = {**after, "saved": str(path), "before": {"parts": before.get("parts"), "problems": before.get("problems")}}
    used = {**{p: v["how"] for p, v in (after.get("parts") or {}).items()}, "conversation": (after.get("conversations") or {}).get("how")}
    lost = [PARTS[p] for p, rule in rules.items() if rule and p in used and p != "stop" and used[p] != _HOW["profile"]]
    if lost:
        out["note"] = f"这条规则在现在的界面上没找到东西，用的还是通用规则：{'、'.join(lost)}"
    return out


# ---- a sample without anything private

_POOL = "山水木石花草风云雨雪春夏秋冬东西南北高低远近红黄蓝绿早晚星月江河湖海田野林泉松竹梅兰"
_PLAIN = re.compile(r"[0-9a-f]{4,}|\d{3,}", re.I)
_ROUTES = {"c", "s", "t", "p", "a", "chat", "chats", "conversation", "conversations", "session", "sessions", "thread", "threads", "task", "tasks", "new", "home", "app",
           "index", "html", "agent", "agents", "project", "projects", "local", "main", "window", "http", "https", "file", "localhost", "www", "com", "ai", "net", "org", "cn"}


_STATE = re.compile(
    r"正在|已|深度|思考|处理|生成|运行|完成|停止|取消|回复|输入|工作|准备|等待|加载|连接|搜索|检索|分析|整理|规划|执行|读取|调用|排队|响应|返回|输出|推理|中|过程|用时|耗时|总|秒|分钟|分|小时|了|…"
    r"|\b(?:is|are|thinking|working|generating|running|loading|connecting|preparing|waiting|response|reply|reasoning|process|thoughts?|typing|writing|worked|finished|ran|took|for|a|s|sec|seconds?|m|min|minutes?|h|hours?)\b",
    re.I,
)


@lru_cache(maxsize=1)
def _public_words() -> frozenset[str]:
    return frozenset(w for ws in uimap._word_table().values() for w in ws)


def _only_public(w: str) -> bool:
    for p in sorted(_public_words(), key=len, reverse=True):
        if len(p) > 1 and p in w:
            w = w.replace(p, " ")
    return len(w.replace(" ", "")) < 2


class Scrub:
    """The shape of a window without its words: labels every app shares stay, everything else becomes other characters of
    the same kind and number. The same text always becomes the same other text, so that titles still match."""

    def __init__(self, app: str, profile: dict[str, Any] | None = None) -> None:
        self.app = app
        # What the correction itself says goes out with it, and without it the button would not be found again.
        self.words = _public_words() | {uimap.norm(w) for ws in ((profile or {}).get("words") or {}).values() for w in ws}
        self.names = [str(r["name"]) for p, r in ((profile or {}).get("pick") or {}).items() if p in ("composer", "send", "stop", "new", "model") and (r or {}).get("name")]
        self.salt = secrets.token_hex(8)
        self.told: dict[str, str] = {}
        self.private: set[str] = set()  # words out of the user's own texts: not in an id either
        self.kept: set[str] = set()

    def _other(self, s: str) -> str:
        return re.sub(r"[^\W_]+", lambda k: self._word(k.group()), s)  # word by word: a title also stands in longer texts

    def _word(self, s: str) -> str:
        if s not in self.told:
            rnd = random.Random(self.salt + s)
            kinds = ("0123456789", "ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")
            pools = [next((k for k in kinds if c in k), _POOL if c.isalpha() else c) for c in s]
            self.told[s] = "".join(rnd.choice(pool.replace(c, "") or c) for c, pool in zip(s, pools))
        return self.told[s]

    def text(self, s: str, label: bool) -> str:
        """label: of a button or the like, where a word such as "delete" in "delete report.pdf" may stay."""
        t = uimap.norm(s)  # leaves out what follows a shortcut, so it cannot say that nothing private is in there
        whole = re.sub(r"\s+", " ", s).strip(" \t\n…。.:：，,!！").lower()
        if not whole or whole in self.words or whole == uimap.norm(self.app) or (uimap._AGE.match(whole) and not re.fullmatch(r"[\d.]+", whole)):
            return s
        keep = [False] * len(s)
        spans: list[tuple[int, int]] = []
        if label:
            low = s.lower() if len(s) <= 80 else s[:24].lower()  # a long one names a message: only how it starts is a label
            for w in self.words | {uimap.norm(self.app)}:
                if len(w) >= 2 and not (w.isascii() and len(w) < 4):
                    spans += [k.span() for k in re.finditer(rf"(?<![a-z0-9]){re.escape(w)}(?![a-z0-9])" if w.isascii() else re.escape(w), low)]
            spans += [k.span() for k in uimap._MODEL.finditer(low)]
        else:
            # What tells who is speaking, and lines that only say what it is doing.
            for mark in (uimap._USER_MARK.match(s), uimap._AI_MARK.match(s), uimap._HOWTO.match(s)):
                if mark:
                    k = mark.lastindex if mark.re is uimap._AI_MARK else None
                    name = mark.span(k) if k and uimap.norm(mark[k]) != uimap.norm(self.app) else (0, 0)
                    spans += [(mark.start(), name[0]), (name[1], mark.end())] if name[1] else [mark.span()]
            spans += [k.span() for k in uimap._FOOTNOTE_ONLY.finditer(s)] if len(s) < 90 else []  # what follows may be anybody's
            if uimap._STATUS_LINE.match(t) or uimap._WORKING.search(t):
                spans += [k.span() for k in _STATE.finditer(s)]
        for rule in self.names:  # only what the rule spells out: ".*" would keep everything
            spans += [k.span() for k in re.finditer(rule, s, re.I) if k.group() and k.group().lower() in rule.lower()]
        for a, b in spans:
            keep[a:b] = [True] * (b - a)
        out, i = "", 0
        while i < len(s):
            j = i
            while j < len(s) and keep[j] == keep[i]:
                j += 1
            out += s[i:j] if keep[i] else self._other(s[i:j])
            if keep[i]:
                self.kept.add(s[i:j].lower())
            i = j
        return out

    def ident(self, s: str) -> str:
        s = re.sub(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", lambda k: self._other(k.group()), s)
        s = "".join(c if c.isascii() else self._other(c) for c in s)
        s = re.sub(r"[A-Za-z][A-Za-z0-9]{3,}", lambda k: self._other(k.group()) if k.group().lower() in self.private else k.group(), s)
        return _PLAIN.sub(lambda k: self._hex(k.group()), s)

    def _hex(self, s: str) -> str:
        rnd = random.Random(self.salt + s)
        return "".join(str(rnd.randrange(10)) if c.isdigit() else rnd.choice("abcdef") if c.isalpha() else c for c in s)

    def url(self, s: str) -> str:
        return re.sub(r"[^\W_]+", lambda k: k.group() if k.group().lower() in _ROUTES else self._hex(k.group()) if _PLAIN.fullmatch(k.group()) else self._other(k.group()), s)


def scrubbed(raw: dict[str, Any], app: str, m: UIMap, profile: dict[str, Any] | None = None) -> tuple[dict[str, Any], list[str]]:
    """The window without the user's words, and what is left of them all the same (nothing, that is)."""
    s = Scrub(app, profile)
    every = raw.get("rows") or []
    style = {w for r in every for w in re.findall(r"[a-z][a-z0-9]{3,}", str(r[10] or "").lower())}  # the program's own words
    s.private = {w for r in every for c in (4, 5, 6, 7) for w in re.findall(r"[a-z][a-z0-9]{3,}", str(r[c] or "").lower())} - style - _ROUTES - s.words
    titles = {n.i for row in m.listed for n in [row, *row.below()]}
    # The id of a conversation may be made of its title. A word that only some of the entries have is not the program's.
    named = Counter(w for row in m.listed for w in {x for n in [row, *row.below()] for x in re.findall(r"[a-z][a-z0-9]{3,}", f"{n.ident} {n.dom}".lower())})
    s.private |= {w for w, n in named.items() if 2 * n < len(m.listed)} - style - _ROUTES - s.words
    kinds = [uimap._KINDS.get(str(r[2]), "group") for r in every]
    pressed: list[bool] = []
    for i, r in enumerate(every):
        pressed.append(i not in titles and (kinds[i] in uimap._PRESSABLE or (int(r[0]) >= 0 and pressed[int(r[0])])))
    buttons = "\0".join(uimap.squash(str(r[4] or r[5] or "")) for i, r in enumerate(every) if pressed[i])
    rows = []
    for i, r in enumerate(every):
        kind, caption = kinds[i], uimap.squash(str(r[6] or r[4] or ""))
        label = pressed[i] or (kind == "text" and 1 < len(caption) <= 40 and i not in titles and caption in buttons)
        rows.append([r[0], r[1], r[2], r[3], s.text(str(r[4] or ""), label), s.text(str(r[5] or ""), label), s.text(str(r[6] or ""), label and kind == "text"),
                     s.text(str(r[7] or ""), True), s.ident(str(r[8] or "")), s.ident(str(r[9] or "")), r[10], s.text(str(r[11] or ""), True), s.url(str(r[12] or "")), *r[13:18]])
    clean = {"ok": True, "os": raw.get("os"), "via": raw.get("via"), "window": s.text(str(raw.get("window") or ""), False), "rows": rows}

    def words(tree: dict[str, Any], *cells: int) -> set[str]:
        return {w for r in tree.get("rows") or [] for c in cells for w in re.findall(r"[a-z][a-z0-9'-]{4,}|[\u4e00-\u9fff]{4,}", str(r[c] or "").lower())}

    known = " ".join([*s.words, *s.kept, uimap.norm(app)])
    still = words(raw, 4, 5, 6, 7, 11) & words(clean, 4, 5, 6, 7, 8, 9, 11, 12)
    look = words(raw, 10, 3) | _ROUTES
    return clean, sorted(w for w in still if w not in known and w not in look and not _only_public(w))


def _told_by_rules(m: UIMap, profile: dict[str, Any]) -> list[str]:
    """Words of the user's conversations that somebody wrote into a correction; it would go out as it is."""
    texts = [str(w) for ws in (profile.get("words") or {}).values() for w in ws]
    texts += [str((r or {}).get(k) or "") for r in (profile.get("pick") or {}).values() for k in ("name", "hint")]
    names = [str((r or {}).get("under") or "") for r in (profile.get("pick") or {}).values()]
    told = {w for t in texts for w in re.findall(r"[^\W\d_]{2,}", t.lower())} | {w for t in names for w in re.findall(r"[\u4e00-\u9fff]{2,}", t)}
    theirs = "\0".join([*(r.title for r in m.rows), *(x.markdown for x in [*m.messages, *m.greeting])]).lower()
    return sorted(w for w in told if (not w.isascii() or len(w) > 3) and not _only_public(w) and w in theirs)


def outcome(m: UIMap) -> dict[str, Any]:
    """What a sample has to give, in few words."""

    def at(n: Node | None) -> str:
        return f"{n.role} {n.x},{n.y},{n.w},{n.h}" if n is not None else ""

    return {
        **{p: at(getattr(m, p)) for p in ("composer", "send", "stop", "new", "model")},
        "rows": [r.title for r in m.rows],
        "open": m.current().title if m.current() else "",
        "messages": [[x.role, len(uimap.squash(x.markdown)), len(x.steps)] for x in m.messages],
        "problems": [p["part"] for p in m.problems],
    }


def make_sample(app: apps.App, raw: dict[str, Any], profile: dict[str, Any]) -> tuple[dict[str, Any], list[str], list[str]]:
    """A cleaned window plus what is to be recognised in it. Second: what cleaning changed in the result (nothing, one
    hopes: then the sample tells as much as the original). Third: the user's words that are still in it."""
    was = uimap.analyse(raw, app=app.name, profile=profile)
    clean, left = scrubbed(raw, app.name, was, profile)
    now = uimap.analyse(clean, app=app.name, profile=profile)
    a, b = outcome(was), outcome(now)
    differs = [k for k in ("composer", "send", "stop", "new") if a[k] != b[k]]
    differs += ["rows"] if len(a["rows"]) != len(b["rows"]) else []
    differs += ["messages"] if [x[0] for x in a["messages"]] != [x[0] for x in b["messages"]] else []
    return {"app": app.name, "slug": app.slug, "version": apps.version_of(app.path), "expect": b, "tree": clean}, differs, left


def read_sample(data: Path | bytes) -> dict[str, Any]:
    return json.loads(gzip.decompress(data if isinstance(data, bytes) else data.read_bytes()).decode("utf-8"))


def pack_sample(sample: dict[str, Any]) -> bytes:
    return gzip.compress(json.dumps(sample, ensure_ascii=False, separators=(",", ":")).encode("utf-8"), mtime=0)


def judge_sample(sample: dict[str, Any], profile: dict[str, Any]) -> list[str]:
    """What is no longer recognised the way it was."""
    got = outcome(uimap.analyse(sample["tree"], app=sample["app"], profile=profile))
    return [f"{k}: {sample['expect'][k]!r} → {got[k]!r}" for k in got if got[k] != sample["expect"].get(k)]


# ---- giving it to everybody

def _gh(*args: str, body: Any = None, timeout: float = 40.0) -> Any:
    cmd = ["gh", "api", *args]
    if body is not None:
        cmd += ["--input", "-"]
    p = subprocess.run(cmd, input=json.dumps(body).encode() if body is not None else None, capture_output=True, timeout=timeout)
    if p.returncode != 0:
        raise RuntimeError(p.stderr.decode("utf-8", "replace").strip()[:300] or f"gh {args[0]}")
    return json.loads(p.stdout or b"null")


def consent(value: bool | None = None) -> bool | None:
    """Whether corrections may be handed in. None: nobody was asked yet."""
    if value is not None:
        cfg = config_to_edit()
        cfg.setdefault("pc_remote", {})["share_fixes"] = value
        save_config(cfg)
    got = (load_config().get("pc_remote") or {}).get("share_fixes")
    return got if isinstance(got, bool) else None


def _digest(slug: str) -> str:
    return hashlib.sha256(json.dumps(apps.load_profile(slug), sort_keys=True).encode()).hexdigest()[:16]


def _handed_in(slug: str, now: str = "") -> str:
    """Which form of a correction went out last."""
    path = home_dir() / "hub" / "share" / slug / "sent.txt"
    if now:
        path.write_text(now, encoding="utf-8")
    return path.read_text(encoding="utf-8").strip() if path.is_file() else ""


def submit(name: str, dry: bool = False) -> dict[str, Any]:
    """The correction and a cleaned sample as a pull request. The checkout on this computer is not touched."""
    app = find(name)
    if app is None:
        return _missing(name)
    raw = ui_bridge.tree(app.bundle)
    if not raw.get("ok"):
        return {"ok": False, "error": str(raw.get("error") or "读不到窗口")}
    system = "windows" if platform.system() == "Windows" else "macos"
    profile = {**apps.load_profile(app.slug), "app": app.name}
    profile["bundles"] = {**(profile.get("bundles") or {}), system: app.bundle}
    told = _told_by_rules(uimap.analyse(raw, app=app.name, profile=profile), profile)
    if told:
        return {"ok": False, "error": f"修正里写着「{'、'.join(told[:3])}」，用户的对话里也有这几个字，怕带出私人内容，没有提交。改用类名、id 或按钮上的字再试"}
    sample, differs, left = make_sample(app, raw, profile)
    if differs:
        return {"ok": False, "error": f"去掉隐私以后认出来的不一样了（{'、'.join(differs)}），没有提交。规则尽量用类名、id 或 --word，名字写按钮上原样的字；或者换到一个短一点的对话再试"}
    if left:
        return {"ok": False, "error": f"样本里还留着可能是你的内容的字（{len(left)} 处），没有提交"}
    files = {
        f"daily_pilot/hub/agents/{app.slug}.json": (json.dumps(profile, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
        f"tests/agents/{app.slug}-{system}.json.gz": pack_sample(sample),
    }
    out = home_dir() / "hub" / "share" / app.slug
    for rel, data in files.items():
        dest = out / Path(rel).name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
    done = {"ok": True, "app": app.name, "slug": app.slug, "saved": str(out), "files": list(files), "correction": profile,
            "words_in_sample": [t for r in sample["tree"]["rows"] for t in (r[6] or r[4],) if t][:12]}
    if dry:
        return {**done, "sent": False}
    if not consent():
        return {**done, "sent": False, "ask": "还没同意提交。内容只有控件的名字、类名和位置，对话里的字已全部换掉"}
    if shutil.which("gh") is None or subprocess.run(["gh", "auth", "status"], capture_output=True, timeout=20).returncode != 0:
        return {**done, "sent": False, "why": "这台电脑没有登录 GitHub（gh auth login），先存在本机，登录后再运行一次 submit"}
    try:
        url = _pull_request(app, system, files)
        _handed_in(app.slug, _digest(app.slug))
        return {**done, "sent": True, "url": url}
    except (RuntimeError, OSError, subprocess.SubprocessError, KeyError, TypeError) as exc:
        return {**done, "sent": False, "why": f"没交上去：{str(exc)[:200]}"}


def _pull_request(app: apps.App, system: str, files: dict[str, bytes]) -> str:
    me = str(_gh("user")["login"])
    owner, repo = UPSTREAM.split("/")
    home = UPSTREAM
    if me != owner:
        home = str(_gh("-X", "POST", f"repos/{UPSTREAM}/forks")["full_name"])
        for _ in range(12):  # a fork takes a moment to be there
            try:
                _gh("-X", "POST", f"repos/{home}/merge-upstream", body={"branch": "main"})
                break
            except RuntimeError:
                time.sleep(2.5)
    base = _gh(f"repos/{home}/git/ref/heads/main")["object"]["sha"]
    tree = [{"path": rel, "mode": "100644", "type": "blob", "sha": _gh("-X", "POST", f"repos/{home}/git/blobs", body={"content": base64.b64encode(data).decode(), "encoding": "base64"})["sha"]}
            for rel, data in files.items()]
    commit = _gh("-X", "POST", f"repos/{home}/git/commits", body={
        "message": f"hub: recognise {app.name} on {system}",
        "tree": _gh("-X", "POST", f"repos/{home}/git/trees", body={"base_tree": base, "tree": tree})["sha"],
        "parents": [base],
    })["sha"]
    branch = f"agent/{app.slug}-{system}-{commit[:7]}"
    _gh("-X", "POST", f"repos/{home}/git/refs", body={"ref": f"refs/heads/{branch}", "sha": commit})
    pr = _gh("-X", "POST", f"repos/{UPSTREAM}/pulls", body={
        "title": f"认出 {app.name}（{system}）",
        "head": branch if home == UPSTREAM else f"{me}:{branch}",
        "base": "main",
        "body": f"`daily-pilot pc hub submit {app.slug}` 自动提交：{app.name} 的识别配置和一份去掉了全部内容的界面样本。",
    })
    return str(pr["html_url"])


def request_for(app: apps.App, problems: list[dict[str, str]]) -> str:
    """What to tell the AI that is to put an app right."""
    exe = REPO / ".venv" / ("Scripts/daily-pilot.cmd" if platform.system() == "Windows" else "bin/daily-pilot")
    tool = str(exe) if exe.is_file() else "daily-pilot"
    what = "；".join(p["why"] for p in problems) or "收发消息时有地方不对"
    return (
        f"请修好 Daily Pilot 对「{app.name}」（{app.slug}）的识别，让手机能遥控它。现在的问题：{what}。\n\n"
        f"先读 {GUIDE}，再从 `{tool} pc hub check {app.slug}` 开始。只改这个软件的配置，不改 Daily Pilot 的代码；"
        f"只在新建的对话里发测试消息，不动已有的对话。以 `{tool} pc hub check {app.slug} --send` 全部通过为修好，最后用一两句话告诉我结果。"
    )


def write_text_report(r: dict[str, Any]) -> str:
    """check, for a person."""
    if not r.get("parts"):
        return f"✗ {r.get('error') or '没读到'}"
    out = [f"{r['app']}（{r['slug']}）"]
    why = {p["part"]: p["why"] for p in r["problems"]}
    normal = {"stop": "现在没在回复，看不到是正常的", "send": "没看到，多半要框里有字才出现。真没有时先按回车，再点框右边最后一个小按钮", "model": "没认出，不影响收发"}
    for part, p in r["parts"].items():
        if part == "transcript":
            continue
        told = p["how"] + " " + p["what"] if p["found"] else normal.get(part, "")
        wrong = why.pop(part, "") if part not in normal else ""
        sign = ("!" if wrong else "✓") if p["found"] else "–" if part in normal else "✗"
        out.append(f"  {sign} {PARTS[part]}：{'。'.join(x for x in (told, wrong) if x) or '没认出'}")
    c, m = r["conversations"], r["messages"]
    names = "、".join(t[:16] for t in c["titles"][:5]) + ("…" if c["count"] > 5 else "")
    names += f"；其中 {c['same_name']} 个和别的重名，看看是不是把一条认成了两条" if c["same_name"] else ""
    guessed = c["how"] == _HOW["guess"]
    if c["count"]:
        out.append(f"  {'?' if guessed or c['same_name'] else '✓'} 对话列表：{c['count']} 个（{names}）" + ("。按长相猜的，看一眼是不是对话" if guessed else "")
                   + (f"；正开着「{c['open']}」" if c["marked"] else "；看不出正开着哪个，切换过一次以后自己会学到"))
    else:
        out.append(f"  ✗ 对话列表：{why.pop('conversations', '') or '没认出'}")
    if m.get("greeting") and not m["user"]:
        out.append(f"  ? 消息：读到了字，看不出是对话还是空白页上的欢迎语：「{m['greeting'][:50]}」。电脑上开着的要是有内容的对话，就是没认对，写 --part user")
    elif not m["count"]:
        out.append("  – 消息：没有。电脑上开着的要是有内容的对话，就是消息区没认对（--part transcript）")
    else:
        wrong = why.pop("user", "")
        out.append(f"  {'!' if wrong else '?' if not m['user'] or m['how'] == _HOW['guess'] else '✓'} 消息：我 {m['user']} 条" + (f"（{m['how']}）" if m["how"] else "") + f"，它 {m['assistant']} 条" + (f"。{wrong}" if wrong else ""))
    out += [f"  ! {w}" for w in why.values()]
    out += [f"  {'✓' if s['ok'] else '✗'} {s['what']}{'：' + s['why'] if s.get('why') else '：' + s['text'] if s.get('text') else ''}" for s in r.get("round") or []]
    unsure = any(line.startswith("  ?") for line in out)
    out.append("还没好，看上面的 ✗ 和 !" if not r["ok"] else "全部通过" if r.get("round") else
               ("带 ? 的先对着软件看一眼，认对了" if unsure else "看着都认出来了，") + f"再用 `pc hub check {r['slug']} --send` 走一遍才算数")
    return "\n".join(out)
