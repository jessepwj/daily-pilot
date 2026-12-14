"""Offline reading desk for already rendered days. No raw events, model or live ledger.

The full-tier renderer also loads this module from its own checkout, so keep it
standalone and standard-library only. Day text never enters a URL or a template.
"""
from __future__ import annotations

from calendar import monthrange
from datetime import date, timedelta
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


# A name that goes on into a longer title or another word is somebody (or something) else: 王总 / 王总监,
# 李工 / 李工程师, 小周 / 小周末. Only the whole continuation counts, so that "王总经常加班", "给王总工作报告",
# "王总监督项目" and "李工程进度" are still about 王总 and 李工.
_GOES_ON = {
    "总": re.compile(r"监(?!督)|裁(?![决定判])|经理|工程师|工(?![作程])|编(?![辑写])|助理"),
    "工": re.compile(r"程师"),
    "周": re.compile(r"末"),
}


def mentions(name: str, text: str, names: Any = ()) -> bool:
    """Whether `text` talks about `name`. A name inside a longer one does not count: "王总" is not in "给王总监发
    修改稿", and "李明" is not in "发给李明亮" when 李明亮 is another person of the record (`names`: everyone known)."""
    if len(name) < 2 or not text:
        return False
    longer = [(n, n.find(name)) for n in names if n != name and name in n]
    i = text.find(name)
    while i >= 0:
        goes_on = _GOES_ON.get(name[-1])
        if not (goes_on and goes_on.match(text, i + len(name))) and not any(i - off >= 0 and text.startswith(n, i - off) for n, off in longer):
            return True
        i = text.find(name, i + 1)
    return False


def story_days(stories: dict[str, Row], thumbs: dict[str, str], exists: Callable[[str], bool]) -> list[Row]:
    """Only use display fields from a drawn story. Do not re-read the source diary."""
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

    _direct_mentions(result)
    _isolate_repeats(result)
    return result


def _direct_mentions(result: list[Row]) -> None:
    # A person featured that day is not a party to all its decisions. Only associate
    # exact speakers, named notes and literal mentions, respecting longer names.
    names = {name for d in result for name in d["people"]}
    for d in result:
        for item in d["items"]:
            related = [name for name in d["people"] if name != item.get("name") and name in item["text"]
                       and mentions(name, item["text"], names)]
            if related:
                item["mentions"] = related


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
    _direct_mentions(result)
    return result


def render(days: list[Row], folder: Path, *, timeline: bool = False, skin: str = "paper",
           hero: str = "", demo: bool = False, history: Row | None = None) -> str:
    """Embed only the fields selected for this reader. No file or network requests for data."""
    mode = "timeline" if timeline else "story"
    data = {"mode": mode, "skin": skin, "hero": hero, "demo": demo,
            "scope": fingerprint(str(folder.resolve()), mode), "days": sorted(days, key=lambda d: d["day"], reverse=True)}
    data["briefs"] = briefs(data["days"])
    if history is not None and not timeline:
        data.update(history=history, scope=fingerprint(str(folder.resolve()), "private-history"))
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    payload = payload.replace("<", r"\u003c").replace(">", r"\u003e").replace("&", r"\u0026")
    payload = payload.replace("\u2028", r"\u2028").replace("\u2029", r"\u2029")
    html = (TEMPLATE / "page.html").read_text(encoding="utf-8")
    script = (TEMPLATE / "script.js").read_text(encoding="utf-8")
    for name in ("history", "meeting", "revisit", "navigation", "pickers", "reading", "search", "transfer", "month"):
        module = (TEMPLATE / f"{name}.js").read_text(encoding="utf-8")
        script = script.replace("/*MODULE_" + name.upper() + "*/", module)
    html = html.replace("/*RECALL_CSS*/", (TEMPLATE / "style.css").read_text(encoding="utf-8"))
    return html.replace("/*RECALL_JS*/", script).replace("<!--RECALL_DATA-->", payload)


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


def query_dates(query: str, today: date) -> tuple[list[str], list[Row]]:
    """Dates constrain each other. Quoted tokens always search the display text."""
    words, filters = [], []

    def interval(token: str) -> tuple[str, str, str] | None:
        relative = {"今天": 0, "今日": 0, "昨天": 1, "昨日": 1, "前天": 2}
        if token in relative:
            value = (today - timedelta(days=relative[token])).isoformat()
            return value, value, ""
        week = re.fullmatch(r"(上|本|这)(?:周|星期)([一二三四五六日天]?)", token)
        if week:
            monday = today - timedelta(days=today.weekday() + (7 if week[1] == "上" else 0))
            if week[2]:
                value = (monday + timedelta(days="一二三四五六日".index(week[2].replace("天", "日")))).isoformat()
                return value, value, ""
            return monday.isoformat(), (monday + timedelta(days=6)).isoformat(), ""
        if token in ("上月", "上个月", "本月", "这月", "这个月"):
            end = today.replace(day=1)
            if token.startswith("上"):
                end -= timedelta(days=1)
            return end.replace(day=1).isoformat(), end.replace(day=monthrange(end.year, end.month)[1]).isoformat(), ""
        named = re.fullmatch(r"([0-9]{4}|今|去)年", token)
        if named:
            year = int(named[1]) if named[1].isdigit() else today.year - int(token == "去年")
            return date(year, 1, 1).isoformat(), date(year, 12, 31).isoformat(), ""
        month = re.fullmatch(r"(?:([0-9]{4})年|(今年|去年))?([0-9]{1,2})月", token)
        short = re.fullmatch(r"([0-9]{4})[/-]([0-9]{1,2})", token)
        if month or short:
            number = int(short[2] if short else month[3])
            year = int(short[1] if short else month[1] or today.year - int(month[2] == "去年"))
            if month and not month[1] and not month[2]:
                return "", "", date(2000, number, 1).strftime("%m")
            return date(year, number, 1).isoformat(), date(year, number, monthrange(year, number)[1]).isoformat(), ""
        day = re.fullmatch(r"(?:([0-9]{4})[年./-])?([0-9]{1,2})[月./-]([0-9]{1,2})[日号]?", token)
        if day:
            value = date(int(day[1] or 2000), int(day[2]), int(day[3])).isoformat()
            return (value, value, "") if day[1] else ("", "", value[5:])
        return None

    normalized = unicodedata.normalize("NFKC", query.lower())
    for part in re.findall(r'"[^"]+"|“[^”]+”|\S+', normalized):
        if len(part) > 2 and (part[0], part[-1]) in (('"', '"'), ("“", "”")) and part[1:-1].strip():
            words.append(part[1:-1].strip())
            continue
        try:
            window = interval(part)
        except (OverflowError, ValueError):
            window = None   # "3.50" is a number, not a broken date filter.
        if window:
            start, end, annual = window
            filters.append({"token": part, "start": start, "end": end, "annual": annual})
        else:
            words.append(part)
    return words, filters


def find(days: list[Row], query: str, *, start: str = "", end: str = "", person: str = "",
         kind: str = "", limit: int = 20, today: date | None = None) -> Row:
    """Agent-friendly, bounded search over the same display rows as the album."""
    if (start and not day_ok(start)) or (end and not day_ok(end)) or (start and end and start > end):
        return {"ok": False, "error": "请用 YYYY-MM-DD，开始日期不能晚于结束日期。"}
    if not 1 <= limit <= 100:
        return {"ok": False, "error": "每次可返回 1 到 100 条。"}
    if not any((query.strip(), person, kind, start, end)):
        return {"ok": False, "error": "输入关键词，或指定人物、类型和日期中的任一项。"}

    def fold(s):
        return unicodedata.normalize("NFKC", s.lower())

    terms, dates = query_dates(query, today or date.today())

    def outside(day: str, d: Row) -> bool:
        if d["annual"]:
            return not day[5:].startswith(d["annual"])
        return day < d["start"] or day > d["end"]

    hits = []
    total = 0
    for d in sorted(days, key=lambda row: row["day"], reverse=True):
        day = d["day"]
        if (start and day < start) or (end and day > end) or any(outside(day, dt) for dt in dates):
            continue
        week = "周" + "一二三四五六日"[date.fromisoformat(day).weekday()]
        header = fold(" ".join([d["title"], d["mood"], week, "星期" + week[-1], "周天 星期天" if week == "周日" else ""]))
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
    return {"ok": True, "hits": hits, "total": total, "more": total > len(hits), "date_filters": dates,
            "note": "只查已生成的画册。待办是当日记录，当前状态要另查账本。"}


_BRIEF_KIND = {"decision": "decisions", "todo": "tasks", "carry": "tasks", "done": "done",
               "question": "questions", "waiting": "waiting", "agent": "agent",
               "note": "moments", "person": "moments"}


def _brief_order(r: Row) -> tuple[bool, int, bool]:
    """Keep each day's known times in reverse order, preserving ties and untimed items."""
    stamp = text(r.get("time"))
    minutes = -1
    if re.fullmatch(r"(?:[01]?\d|2[0-3]):[0-5]\d", stamp):
        h, m = stamp.split(":")
        minutes = int(h) * 60 + int(m)
    return (r["kind"] == "note", -minutes, r["kind"] != "done")


def briefs(days: list[Row]) -> dict[str, Row]:
    """A small index of direct evidence only. The web reader and CLI resolve the same IDs.

    Keep distinct most-recent entries, rather than calling an old task outstanding.
    In particular, never assign all decisions of a day to someone seen that day.
    """
    out: dict[str, Row] = {}
    seen: dict[str, set[tuple]] = {}
    for d in sorted(days, key=lambda row: row["day"], reverse=True):
        present = set(d["people"])
        day_seen: set[str] = set()
        # A named note is preferable to a paragraph summarising the whole day.
        for r in sorted(d["items"], key=_brief_order):
            section = _BRIEF_KIND.get(r["kind"])
            if not section:
                continue
            for name in dict.fromkeys([r.get("name"), *r.get("mentions", [])]):
                if not name or name not in present:
                    continue
                card = out.setdefault(name, {"first": d["day"], "last": d["day"], "count": 0, "days": 0, "sections": {}})
                card["first"] = d["day"]
                card["count"] += 1
                if name not in day_seen:
                    day_seen.add(name)
                    card["days"] += 1
                if section == "moments" and (r["text"] == name or r.get("source") in ("摘要", "当天概述")):
                    continue  # not a specific episode, may contain unrelated material
                used = seen.setdefault(name, set())
                if r.get("group"):
                    identity = ("task", r["group"])
                elif section == "moments":
                    identity = ("moment", d["day"])
                else:
                    identity = ("entry", d["day"], section, r["text"])
                if identity in used:
                    continue
                used.add(identity)
                bucket = card["sections"].setdefault(section, {"total": 0, "ids": []})
                bucket["total"] += 1
                if len(bucket["ids"]) < 3:
                    bucket["ids"].append(r["id"])
    return out


def brief(days: list[Row], person: str) -> Row:
    """A bounded, source-linked result for a personal meeting. No raw day titles or ledger fields."""
    name = text(person)
    card = briefs(days).get(name)
    if not card:
        return {"ok": False, "code": "ERR_NO_PERSON", "error": "没有找到这个名字的明确记录，请按画册里的名字查询。"}
    entries = {r["id"]: (d, r) for d in days for r in d["items"]}
    sections = {}
    for kind, bucket in card["sections"].items():
        lines = []
        for key in bucket["ids"]:
            d, r = entries[key]
            row = {k: r[k] for k in ("text", "source", "kind", "time", "warning", "since") if k in r}
            lines.append({**row, "day": d["day"], "page": f"story/{d['day']}.html"})
        sections[kind] = {"total": bucket["total"], "items": lines}
    return {"ok": True, "person": name, **card, "sections": sections,
            "note": "仅按明确点名和署名的画册记录整理，每类最多三条。请核对同名人物，待办显示当时的记录。"}
