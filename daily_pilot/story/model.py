"""Turn an organized day (the `record publish` payload) into plain story data for the comic page.

The AI organizer may pass a ready-made `story` block (title, panels, highlight, closing). When it
does not, the story is assembled from `summary` + `timeline`, so a comic always comes out.
"""

from __future__ import annotations

import re
from datetime import date as _date
from typing import Any

from daily_pilot.story.packs import Pack

MAX_PANELS = 12
WEEKDAYS = ("星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日")
_WIKILINK = re.compile(r"\[\[(?:[^\]|]*\|)?([^\]]+)\]\]")
_CLAUSE_END = re.compile(r"[，。；！？,.;!?\n]")
AVATAR_COLORS = ("#F28C28", "#3F8F8B", "#E9785E", "#5B7DB1", "#8DB580", "#B07CC6", "#D9A441", "#4FA3B8")


def clean_text(value: Any) -> str:
    """Display text: Obsidian `[[links]]` become plain names, whitespace is tidied."""
    text = "" if value is None else str(value)
    text = _WIKILINK.sub(lambda m: "\x01" + m.group(1).split("/")[-1] + "\x02", text)
    # "发给 [[李姐]]" should read "发给李姐": drop the spaces that only existed to set the link apart
    text = re.sub(r"(?<=[\u4e00-\u9fff])\s*\x01(?=[\u4e00-\u9fff])", "", text)
    text = re.sub(r"(?<=[\u4e00-\u9fff])\x02\s*(?=[\u4e00-\u9fff，。；！？、：])", "", text)
    text = text.replace("\x01", "").replace("\x02", "")
    return re.sub(r"\s+", " ", text).strip()


def _own_todo(item: Any) -> str:
    """A new to-do as the comic tells it: a sentence, or the organizer's {"text", "type", ...}. What waits on
    someone else or was handed to an AI is not the person's to remember, so it is not on the page."""
    if isinstance(item, dict):
        kind = str(item.get("type") or "").replace(" ", "").lower()
        if kind in ("在等别人", "在等", "等别人", "waiting", "wait", "交给ai", "ai"):
            return ""
        return str(item.get("text") or "")
    return "" if item is None else str(item)


def name_initial(name: str) -> str:
    """One character for a round avatar: 小周 -> 周, 李姐 -> 李, Tom -> T."""
    name = name.strip()
    if not name:
        return ""
    if len(name) >= 2 and name[0] in "小老阿大" and "\u4e00" <= name[1] <= "\u9fff":
        return name[1]
    return name[0].upper()


def _parse_day(day: str) -> _date | None:
    try:
        y, m, d = (int(x) for x in str(day)[:10].split("-"))
        return _date(y, m, d)
    except (ValueError, TypeError):
        return None


def date_labels(day: str) -> dict[str, str]:
    d = _parse_day(day)
    if d is None:
        return {"date": str(day), "date_cn": str(day), "month_cn": "", "day_num": "", "year": "", "weekday": "", "month_num": ""}
    return {
        "date": d.isoformat(),
        "date_cn": f"{d.month}月{d.day}日",
        "month_cn": f"{d.month}月",
        "month_num": f"{d.month:02d}",
        "day_num": f"{d.day:02d}",
        "year": str(d.year),
        "weekday": WEEKDAYS[d.weekday()],
    }


def _first_clause(text: str, limit: int = 18) -> str:
    """A whole clause from the start of `text`, or '' when even the first clause is too long."""
    text = clean_text(text)
    if not text:
        return ""
    m = _CLAUSE_END.search(text)
    clause = text[: m.start()] if m else text
    return clause if 0 < len(clause) <= limit else ""


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    return list(value) if isinstance(value, (list, tuple)) else [value]


def _panel_from_story(item: Any) -> dict[str, str] | None:
    if isinstance(item, str):
        item = {"caption": item}
    if not isinstance(item, dict):
        return None
    caption = clean_text(item.get("caption") or item.get("text") or item.get("detail") or item.get("title"))
    if not caption:
        return None
    return {
        "time": clean_text(item.get("time")),
        "scene": clean_text(item.get("scene")),
        "caption": caption,
        "say": clean_text(item.get("say")),
        "who": clean_text(item.get("who")),
        "hint": clean_text(item.get("title")),
    }


def _panel_from_timeline(item: Any) -> dict[str, str] | None:
    if isinstance(item, str):
        text = clean_text(item)
        return {"time": "", "scene": "", "caption": text, "say": "", "who": "", "hint": text} if text else None
    if not isinstance(item, dict):
        return None
    title, detail = clean_text(item.get("title")), clean_text(item.get("detail"))
    caption = detail or title
    if not caption:
        return None
    return {"time": clean_text(item.get("time")), "scene": clean_text(item.get("scene")), "caption": caption, "say": "", "who": "", "hint": title}


def _thin(panels: list[dict[str, str]], limit: int) -> list[dict[str, str]]:
    """More moments than one page carries: keep the first, the last and an even spread in between. Cutting the
    tail instead would drop the evening, which is often where the day's highlight is."""
    n = len(panels)
    if n <= limit:
        return panels
    keep = sorted({round(i * (n - 1) / (limit - 1)) for i in range(limit)})
    return [panels[i] for i in keep]


def build_story(payload: dict[str, Any], pack: Pack) -> dict[str, Any]:
    """Normalize one day into story data (pure JSON, no images) that every theme renders."""
    block = payload.get("story") if isinstance(payload.get("story"), dict) else {}
    day = str(payload.get("date") or block.get("date") or _date.today().isoformat())[:10]
    labels = date_labels(day)
    summary = clean_text(payload.get("summary"))

    panels = [p for p in (_panel_from_story(x) for x in _as_list(block.get("panels"))) if p]
    auto_built = not panels
    if auto_built:
        panels = [p for p in (_panel_from_timeline(x) for x in _as_list(payload.get("timeline"))) if p]
    if not panels and summary:
        panels = [{"time": "", "scene": "", "caption": summary, "say": "", "who": "", "hint": summary}]
    dropped = max(0, len(panels) - MAX_PANELS)
    panels = _thin(panels, MAX_PANELS)

    used: list[str] = []
    for i, p in enumerate(panels, start=1):
        key = pack.resolve(p["scene"], f"{p['hint']} {p['caption']} {p['say']}", avoid=used)
        used.append(key)
        p["scene"] = key
        p["scene_label"] = str(pack.scene(key).get("label", ""))
        p["n"] = i
        p.pop("hint", None)

    quiet_day = not panels
    if quiet_day:
        key = "quiet" if pack.has("quiet") else pack.match("")
        panels = [{
            "time": "", "scene": key, "scene_label": str(pack.scene(key).get("label", "")), "n": 1,
            "caption": "今天没有留下多少记录。也挺好，平平静静的一天。", "say": "", "who": "",
        }]

    timeline: list[dict[str, str]] = []
    for item in _as_list(payload.get("timeline")):
        if isinstance(item, dict):
            row = {"time": clean_text(item.get("time")), "title": clean_text(item.get("title")), "detail": clean_text(item.get("detail"))}
        else:
            row = {"time": "", "title": clean_text(item), "detail": ""}
        if row["title"] or row["detail"]:
            timeline.append(row)

    title = clean_text(block.get("title")) or _first_clause(summary) or (f"{labels['date_cn']}的一天" if labels["date_cn"] else "今天的故事")
    todos = [t for t in (clean_text(_own_todo(x)) for x in _as_list(payload.get("todos"))) if t]
    decisions = [t for t in (clean_text(x) for x in _as_list(payload.get("decisions"))) if t]
    # Following up (filled in by the publisher): older promises still open, and what got ticked off today.
    carry: list[dict[str, str]] = []
    for c in _as_list(payload.get("carry_todos"))[:3]:
        text = clean_text(c.get("text") if isinstance(c, dict) else c)
        if text and text not in todos:
            carry.append({"text": text, "since": str(c.get("day", "")) if isinstance(c, dict) else ""})
    done = [t for t in (clean_text(x) for x in _as_list(payload.get("done_todos"))) if t][:6]

    people: list[dict[str, str]] = []
    for i, p in enumerate(_as_list(payload.get("people"))):
        name = clean_text(p.get("name") if isinstance(p, dict) else p)
        if not name:
            continue
        note = clean_text(p.get("note")) if isinstance(p, dict) else ""
        people.append({"name": name, "note": note, "initial": name_initial(name), "color": AVATAR_COLORS[i % len(AVATAR_COLORS)]})

    closing = clean_text(block.get("closing"))
    if not closing:
        closing = f"明天别忘了：{todos[0]}" if todos else "今天就画到这里，晚安。"

    stats = []
    if not quiet_day:
        stats.append({"value": str(len(panels)), "label": "个片段"})
    if people:
        stats.append({"value": str(len(people)), "label": "位出场人物"})
    if decisions:
        stats.append({"value": str(len(decisions)), "label": "件事定下来"})
    if todos:
        stats.append({"value": str(len(todos)), "label": "件事要记得"})
    if done and len(stats) < 4:
        stats.append({"value": str(len(done)), "label": "件事做完了"})

    return {
        **labels,
        "title": title,
        "mood": clean_text(block.get("mood")),
        "summary": summary,
        "panels": panels,
        "highlight": clean_text(block.get("highlight")),
        "closing": closing,
        "todos": todos,
        "carry_todos": carry,
        "done_todos": done,
        "decisions": decisions,
        "people": people,
        "stats": stats,
        "timeline": timeline,
        "theme": clean_text(block.get("theme")),
        "auto_built": auto_built,
        "quiet_day": quiet_day,
        "panels_dropped": dropped,
    }
