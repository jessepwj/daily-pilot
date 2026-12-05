"""Following up: what is still open, what got done, and what the organizer should know before writing today.

The daily comic is only half of the job. The other half is that a promise made on Tuesday is still
remembered on Friday, is quietly ticked off when the day's material shows it was kept, and that today's
story is written by someone who knows what happened earlier this week and how this person likes it told.

Everything here reads and writes plain files in the user's vault:
  wiki/todos.md         `- [ ] [YYYY-MM-DD] text`  ->  `- [x] [YYYY-MM-DD] text ✅ YYYY-MM-DD`
  wiki/preferences.md   one bullet per thing the user said about how they want their days organized
  story/data/*.json     the last few days' titles, highlights and closings (written by the comic)
"""

from __future__ import annotations

import difflib
import hashlib
import json
import re
from datetime import date, datetime
from pathlib import Path
from typing import Any

TODO_LINE = re.compile(r"^- \[( |x|X)\] \[(\d{4}-\d{2}-\d{2})\] (.+?)\s*$")
DONE_MARK = re.compile(r"\s*✅\s*\d{4}-\d{2}-\d{2}\s*$")
PREFS_HEADER = "# 整理偏好\n\n> 用户对「每天怎么整理、怎么画」说过的要求，一条一行。整理前会先读这里。\n\n"


_NUMERALS = set("0123456789零〇一二三四五六七八九十百千万两")
_FILLER = re.compile(r"[\s\[\]，。、！？,.!?:：；;（）()「」『』“”\"'·\-—~～]+")


def display_text(text: str) -> str:
    """A to-do as a person reads it: no wiki brackets, no stray spaces between Chinese words."""
    out = re.sub(r"\[\[(?:[^\]|]*\|)?([^\]]*)\]\]", r"\1", str(text))
    out = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])", "", out)
    return " ".join(out.split())


def same_todo(a: str, b: str) -> bool:
    """True when two wordings are evidently the same to-do, so it is not written down twice.

    Deliberately strict: only a longer/shorter wording of the same sentence counts. A different name, verb,
    day or number (周五/周六, 第一版/第二版, 王总/李总) is a different thing to do.
    """
    x, y = _FILLER.sub("", str(a)), _FILLER.sub("", str(b))
    if not x or not y:
        return False
    if x == y:
        return True
    short, long_ = (x, y) if len(x) <= len(y) else (y, x)
    if len(short) < 8:
        return False
    if [c for c in x if c in _NUMERALS] != [c for c in y if c in _NUMERALS]:
        return False
    ops = difflib.SequenceMatcher(None, short, long_, autojunk=False).get_opcodes()
    if any(op[0] == "replace" for op in ops):
        return False
    extra = sum((i2 - i1) + (j2 - j1) for tag, i1, i2, j1, j2 in ops if tag != "equal")
    return extra <= max(2, int(len(long_) * 0.25))


def find_open_same(root: Path, text: str) -> dict[str, Any] | None:
    """The open item this text repeats, if any."""
    for t in read_todos(root):
        if not t["done"] and same_todo(t["text"], text):
            return t
    return None


def todo_id(day: str, text: str) -> str:
    return hashlib.sha1(f"{day}|{text}".encode("utf-8")).hexdigest()[:6]


def _todos_file(root: Path) -> Path:
    return root / "wiki" / "todos.md"


def _days_between(a: str, b: str) -> int:
    try:
        return (date.fromisoformat(b) - date.fromisoformat(a)).days
    except ValueError:
        return 0


def read_todos(root: Path) -> list[dict[str, Any]]:
    f = _todos_file(root)
    if not f.is_file():
        return []
    out: list[dict[str, Any]] = []
    for i, line in enumerate(f.read_text(encoding="utf-8").splitlines()):
        m = TODO_LINE.match(line)
        if not m:
            continue
        done = m.group(1) != " "
        text = DONE_MARK.sub("", m.group(3)) if done else m.group(3)
        out.append({"id": todo_id(m.group(2), text), "done": done, "day": m.group(2), "text": text, "line": i})
    return out


def open_todos(root: Path, today: str | None = None) -> list[dict[str, Any]]:
    """Open items, oldest first, each with how many days it has been waiting."""
    today = today or datetime.now().strftime("%Y-%m-%d")
    items = [dict(t, age_days=max(0, _days_between(t["day"], today))) for t in read_todos(root) if not t["done"]]
    return sorted(items, key=lambda t: (t["day"], t["line"]))


def close_todos(root: Path, refs: list[str], done_day: str | None = None) -> list[dict[str, Any]]:
    """Tick off open items. A ref is an id from `open_todos`, or (a recognisable part of) the item's text."""
    done_day = done_day or datetime.now().strftime("%Y-%m-%d")
    f = _todos_file(root)
    if not f.is_file():
        return []
    wanted = [str(r).strip() for r in refs if str(r).strip()]
    if not wanted:
        return []
    lines = f.read_text(encoding="utf-8").splitlines()
    pending = [t for t in read_todos(root) if not t["done"]]
    hits: dict[int, dict[str, Any]] = {}
    for r in wanted:
        by_id = [t for t in pending if t["id"] == r]
        if by_id:
            hits.update({t["line"]: t for t in by_id})
            continue
        if len(r) < 3:
            continue
        plain = lambda t: t["text"].replace("[[", "").replace("]]", "")  # noqa: E731
        by_text = [t for t in pending if r in t["text"] or r in plain(t) or plain(t) in r]
        if len(by_text) == 1:  # a few words are enough, but only when they point at exactly one item
            hits[by_text[0]["line"]] = by_text[0]
    closed: list[dict[str, Any]] = []
    for line_no in sorted(hits):
        t = hits[line_no]
        lines[line_no] = f"- [x] [{t['day']}] {t['text']} ✅ {done_day}"
        closed.append({"id": t["id"], "day": t["day"], "text": t["text"]})
    if closed:
        f.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return closed


# ---------------------------------------------------------------------------------------
# How this person likes their days told
# ---------------------------------------------------------------------------------------
def _prefs_file(root: Path) -> Path:
    return root / "wiki" / "preferences.md"


def read_prefs(root: Path) -> list[str]:
    f = _prefs_file(root)
    if not f.is_file():
        return []
    return [ln[2:].strip() for ln in f.read_text(encoding="utf-8").splitlines() if ln.startswith("- ") and ln[2:].strip()]


def add_pref(root: Path, text: str) -> dict[str, Any]:
    text = " ".join(str(text).split())
    if not text:
        return {"ok": False, "error": "偏好内容是空的"}
    f = _prefs_file(root)
    f.parent.mkdir(parents=True, exist_ok=True)
    prefs = read_prefs(root)
    if text not in prefs:
        body = f.read_text(encoding="utf-8") if f.is_file() else PREFS_HEADER
        f.write_text(body.rstrip("\n") + f"\n- {text}\n", encoding="utf-8")
        prefs.append(text)
    return {"ok": True, "preferences": prefs, "file": str(f)}


def remove_pref(root: Path, index: int) -> dict[str, Any]:
    prefs = read_prefs(root)
    if not 1 <= index <= len(prefs):
        return {"ok": False, "error": f"没有第 {index} 条", "preferences": prefs}
    gone = prefs.pop(index - 1)
    _prefs_file(root).write_text(PREFS_HEADER + "".join(f"- {p}\n" for p in prefs), encoding="utf-8")
    return {"ok": True, "removed": gone, "preferences": prefs}


# ---------------------------------------------------------------------------------------
# What happened lately
# ---------------------------------------------------------------------------------------
def recent_days(root: Path, day: str, n: int = 7) -> list[dict[str, str]]:
    d = root / "story" / "data"
    if not d.is_dir():
        return []
    out: list[dict[str, str]] = []
    for p in sorted(d.glob("????-??-??.json")):
        if p.stem >= day:
            continue
        try:
            s = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        out.append({
            "date": p.stem,
            "title": str(s.get("title", "")),
            "mood": str(s.get("mood", "") or ""),
            "highlight": str(s.get("highlight", "") or ""),
            "closing": str(s.get("closing", "") or ""),
            "people": "、".join(str(x.get("name", "")) for x in (s.get("people") or [])[:6] if isinstance(x, dict)),
        })
    return out[-n:]


def context(root: Path, day: str) -> dict[str, Any]:
    """Everything the organizer should have in mind before writing `day`."""
    return {
        "preferences": read_prefs(root),
        "recent_days": recent_days(root, day),
        "open_todos": [{k: t[k] for k in ("id", "day", "text", "age_days")} for t in open_todos(root, day)],
    }


def context_md(ctx: dict[str, Any]) -> list[str]:
    """The same, as the first section of the day's material (plain Markdown the AI reads first)."""
    prefs, days, todos = ctx.get("preferences") or [], ctx.get("recent_days") or [], ctx.get("open_todos") or []
    if not (prefs or days or todos):
        return []
    md = ["## 前情提要（写今天之前先看）", ""]
    if prefs:
        md.append("### 这位用户对整理的要求（照做）")
        md.extend(f"- {p}" for p in prefs)
        md.append("")
    if days:
        md.append("### 最近几天")
        for d in days:
            bits = [f"《{d['title']}》" if d["title"] else "", f"心情：{d['mood']}" if d["mood"] else "",
                    f"高光：{d['highlight']}" if d["highlight"] else "", f"结尾：{d['closing']}" if d["closing"] else "",
                    f"来往的人：{d['people']}" if d["people"] else ""]
            md.append(f"- {d['date']} " + "；".join(b for b in bits if b))
        md.append("")
    if todos:
        md.append(f"### 还没做完的事（{len(todos)} 件，方括号里是编号）")
        for t in todos[:30]:
            wait = f"，已经 {t['age_days']} 天" if t["age_days"] >= 2 else ""
            md.append(f"- [{t['id']}] {t['day']} 记下：{t['text']}{wait}")
        md.append("")
    md.append("用法：今天的素材里看得出哪件已经做完（比如东西已经发出去了、电话已经回了），就把它的编号写进 `todos_done`；"
              "拿不准就不写，不要猜。今天的故事可以接上前几天（「昨天说要发的报表，今天发了」）。已经在上面的事不要再重复记成新的待办。")
    md.append("")
    return md
