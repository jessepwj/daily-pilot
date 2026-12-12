"""Offline reading desk for already rendered days. No raw events, model or live ledger.

The full-tier renderer also loads this module from its own checkout, so keep it
standalone and standard-library only. Day text never enters a URL or a template.
"""
from __future__ import annotations

from datetime import date
import hashlib
import json
import re
import unicodedata
from pathlib import Path
from typing import Any, Callable

TEMPLATE = Path(__file__).resolve().parent / "themes" / "_recall"
Row = dict[str, Any]


def text(x: Any) -> str:
    return x.strip() if isinstance(x, str) else ""


def seq(x: Any) -> list:
    return x if isinstance(x, list) else []


def day_ok(value: Any) -> bool:
    if not isinstance(value, str) or not re.fullmatch("[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        return False
    try:
        return date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def fingerprint(*parts: str) -> str:
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()[:24]


def _day(day: str, title: str, mood: str = "", picture: str = "") -> Row:
    return {"day": day, "title": title, "mood": mood, "picture": picture, "people": [], "items": []}


def _person(day: Row, name: str) -> None:
    if name and name not in ("本人", "自己", "我自己", "我", "你", "你自己", "AI") and name not in day["people"]:
        day["people"].append(name)


def _add(day: Row, kind: str, value: str, *, at: str = "", source: str = "", name: str = "",
         since: str = "", anchor: str = "", warning: str = "", group: str = "") -> None:
    if not value:
        return
    # IDs survive a reorder, but an edited sentence must never inherit somebody else's star.
    key = fingerprint(day["day"], kind, value, at, name, since, anchor, group, source)
    row = {"id": key, "kind": kind, "text": value}
    for k, v in (("time", at), ("source", source), ("name", name), ("since", since),
                 ("anchor", anchor), ("warning", warning), ("group", group)):
        if v:
            row[k] = v
    day["items"].append(row)


def _finish(day: Row) -> Row:
    day["items"] = list({r["id"]: r for r in day["items"]}.values())
    if not day["items"] and day["title"]:
        _add(day, "note", day["title"], source="标题")
    return day


def story_days(stories: dict[str, Row], thumbs: dict[str, str], exists: Callable[[str], bool]) -> list[Row]:
    """Only use display fields from a drawn story. Do not re-read the source diary."""
    from daily_pilot.story.people import mentions

    result = []
    for key, s in stories.items():
        if not day_ok(key) or not isinstance(s, dict) or s.get("date", key) != key or not exists(key):
            continue
        d = _day(key, text(s.get("title")), text(s.get("mood")), thumbs.get(key, ""))
        for field, kind, label in (("decisions", "decision", "决定"), ("todos", "todo", "当天记下"),
                                   ("done_todos", "done", "当天办完"), ("carry_todos", "carry", "此前记下")):
            for row in seq(s.get(field)):
                value = text(row.get("text")) if isinstance(row, dict) else text(row)
                since = row.get("since") if field == "carry_todos" and isinstance(row, dict) else ""
                since = since if day_ok(since) and since < key else ""
                links = s.get("task_links")
                group = ""
                if kind != "decision" and isinstance(links, dict):
                    group = text(links.get(fingerprint(key, kind, value, since)))
                    if not re.fullmatch("[0-9a-f]{24}", group):
                        group = ""
                _add(d, kind, value, source=label, since=since, group=group)
        seen = set()
        for field, label in (("highlight", "高光"), ("summary", "摘要")):
            value = text(s.get(field))
            if value and value not in seen and value != d["title"]:
                _add(d, "note", value, source=label)
                seen.add(value)
        for who in seq(s.get("people")):
            name = text(who.get("name")) if isinstance(who, dict) else text(who)
            _person(d, name)
            if name in d["people"]:
                note = text(who.get("note")) if isinstance(who, dict) else ""
                _add(d, "person", note or name, name=name, source="人物")
        if not s.get("quiet_day"):
            for i, panel in enumerate(seq(s.get("panels")), 1):
                if not isinstance(panel, dict):
                    continue
                at, caption = text(panel.get("time")), text(panel.get("caption"))
                name, say = text(panel.get("who")), text(panel.get("say"))
                # A dialogue speaker is not automatically the subject of the narration.
                if caption not in seen:
                    _add(d, "note", caption, at=at, source=f"第 {i} 格")
                if say:
                    _add(d, "note", say, at=at, name=name, source=f"第 {i} 格对白")
                    _person(d, name)
        if d["items"] or d["title"]:
            result.append(_finish(d))

    # A person featured that day is not a party to all its decisions. Only associate
    # exact speakers, named notes and literal mentions, respecting longer names.
    names = {name for d in result for name in d["people"]}
    for d in result:
        for item in d["items"]:
            related = [name for name in d["people"] if name != item.get("name") and name in item["text"]
                       and mentions(name, item["text"], names)]
            if related:
                item["mentions"] = related
    _isolate_repeats(result)
    return result


def _isolate_repeats(days: list[Row]) -> None:
    """Unnumbered tasks are hints. Identical new tasks on distinct dates can be different.

    Link an explicitly dated carry to its own start. Never infer which instance was
    completed when the completion does not identify an origin.
    """
    starts: dict[str, set[str]] = {}
    for d in days:
        for r in d["items"]:
            if r["kind"] == "todo":
                starts.setdefault(r["text"], set()).add(d["day"])
            elif r["kind"] == "carry" and r.get("since"):
                starts.setdefault(r["text"], set()).add(r["since"])
    for d in days:
        for r in d["items"]:
            if r.get("group") or r["kind"] not in ("todo", "carry", "done"):
                continue
            origins = starts.get(r["text"], set())
            if len(origins) > 1:
                origin = d["day"] if r["kind"] == "todo" else r.get("since")
                r["hint"] = fingerprint("origin", origin, r["text"]) if origin else r["id"]


def timeline_days(days: list[Row], exists: Callable[[str], bool]) -> list[Row]:
    """Use narrated threads and visible cards, not raw lanes, folded items, guesses or contact IDs."""
    result = []
    for obj in days:
        if not isinstance(obj, dict):
            continue
        key = obj.get("day")
        if not day_ok(key) or not exists(key):
            continue
        d = _day(key, text(obj.get("headline")))
        has_threads = any(isinstance(t, dict) and t.get("title") for t in seq(obj.get("threads")))
        threads = {x["id"]: x for x in seq(obj.get("threads"))
                   if isinstance(x, dict) and text(x.get("id")) and text(x.get("title"))}
        shown = obj.get("shown")
        source = (shown if isinstance(shown, dict) else {}) if has_threads else obj
        for field, kind, label in (("decisions", "decision", "决定"), ("todos", "todo", "待办"),
                                   ("questions", "question", "要确认")):
            if not has_threads and kind == "question":
                continue  # legacy views only rendered decisions and to-dos
            for row in seq(source.get(field)):
                if not isinstance(row, dict) or row.get("show") is False:
                    continue
                thread = threads.get(text(row.get("thread")), {})
                anchor = text(thread.get("id"))
                if has_threads and (not thread or thread.get("level") == "routine"):
                    continue
                value = text(row.get("q" if field == "questions" else "text"))
                name = text(row.get("who")) if kind == "todo" else ""
                style = kind
                if kind == "todo":
                    judge = row.get("judge")
                    owner = text(judge.get("owner")) if isinstance(obj.get("agent"), list) and isinstance(judge, dict) else ""
                    if owner == "AI":
                        style = "agent"
                    elif owner == "对方" or text(row.get("kind")) == "等对方":
                        style = "waiting"
                    elif text(row.get("status")) == "已办":
                        style = "done"
                warning = {"missing": "原话未核实", "partial": "原话仅部分核实"}.get(text(row.get("qc")), "")
                token = text(row.get("ledger_id")) if kind == "todo" else ""
                if token.casefold() in {"none", "null", "new", "n/a", "unknown", "未生成", "新建", "-", "?"}:
                    token = ""
                _add(d, style, value, group=fingerprint(token) if token else "", at=text(thread.get("anchor")), name=name if name != "本人" else "",
                     anchor="" if style in ("waiting", "agent") else anchor,
                     source=text(thread.get("title")) or label, warning=warning)
                if value:
                    _person(d, name)
        for tid, t in threads.items():
            name = text(t.get("who")).removeprefix("和")
            title, body = text(t.get("title")), text(t.get("result"))
            if t.get("level") == "routine":
                body = ""
            _add(d, "note", body or title, at=text(t.get("anchor")), name=name, anchor=tid,
                 source=title if body else "当天的事")
            _person(d, name)
        if not has_threads:
            _add(d, "note", text(obj.get("story")), source="当天概述")
        if d["items"] or d["title"]:
            result.append(_finish(d))
    return result


def render(days: list[Row], folder: Path, *, timeline: bool = False, skin: str = "paper",
           hero: str = "", demo: bool = False, history: Row | None = None) -> str:
    """Embed only the fields selected for this reader. No file or network requests for data."""
    mode = "timeline" if timeline else "story"
    data = {"mode": mode, "skin": skin, "hero": hero, "demo": demo,
            "scope": fingerprint(str(folder.resolve()), mode), "days": sorted(days, key=lambda d: d["day"], reverse=True)}
    if history is not None and not timeline:
        data.update(history=history, scope=fingerprint(str(folder.resolve()), "private-history"))
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    payload = payload.replace("<", r"\u003c").replace(">", r"\u003e").replace("&", r"\u0026")
    payload = payload.replace("\u2028", r"\u2028").replace("\u2029", r"\u2029")
    html = (TEMPLATE / "page.html").read_text(encoding="utf-8")
    for marker, filename in (("/*RECALL_CSS*/", "style.css"), ("/*RECALL_JS*/", "script.js")):
        html = html.replace(marker, (TEMPLATE / filename).read_text(encoding="utf-8"))
    return html.replace("<!--RECALL_DATA-->", payload)


def write_page(path: Path, html: str) -> None:
    """Replace atomically so a failed build cannot leave a partial page."""
    import os
    from tempfile import NamedTemporaryFile

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = None
    try:
        with NamedTemporaryFile(dir=path.parent, prefix=".recall-", delete=False) as f:
            tmp = Path(f.name)
            f.write(html.encode("utf-8"))
        os.replace(tmp, path)
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def find(days: list[Row], query: str, *, start: str = "", end: str = "", person: str = "",
         kind: str = "", limit: int = 20) -> Row:
    """Agent-friendly, bounded search over the same display rows as the album."""
    if (start and not day_ok(start)) or (end and not day_ok(end)) or (start and end and start > end):
        return {"ok": False, "error": "请用 YYYY-MM-DD，开始日期不能晚于结束日期。"}
    if not 1 <= limit <= 100:
        return {"ok": False, "error": "每次可返回 1 到 100 条。"}
    if not any((query.strip(), person, kind, start, end)):
        return {"ok": False, "error": "输入关键词，或指定人物、类型和日期中的任一项。"}

    def fold(s):
        return unicodedata.normalize("NFKC", s.lower())

    terms, dates = [], []
    for part in fold(query).split():
        m = re.fullmatch(r"(?:(\d{4})[年./-])?(\d{1,2})[月./-](\d{1,2})日?", part)
        if m:
            dates.append((m[1] + "-" if m[1] else "") + m[2].zfill(2) + "-" + m[3].zfill(2))
        else:
            terms.append(part)
    hits = []
    total = 0
    for d in sorted(days, key=lambda row: row["day"], reverse=True):
        day = d["day"]
        if (start and day < start) or (end and day > end) or any(not day.endswith(dt) for dt in dates):
            continue
        week = "周" + "一二三四五六日"[date.fromisoformat(day).weekday()]
        header = fold(" ".join([d["title"], d["mood"], week]))
        for r in d["items"]:
            if kind and kind != r["kind"]:
                continue
            if person and person != r.get("name") and person not in r.get("mentions", []):
                continue
            body = fold(" ".join(r.get(k, "") for k in ("text", "name", "source", "time")))
            if not all(term in body or term in header for term in terms):
                continue
            total += 1
            if len(hits) < limit:
                fields = {k: r[k] for k in ("text", "source", "kind", "time", "name", "since", "warning") if k in r}
                hits.append({"day": day, "page": f"story/{day}.html", **fields})
    return {"ok": True, "hits": hits, "total": total, "more": total > len(hits),
            "note": "只查已生成的画册。待办是当日记录，当前状态要另查账本。"}
