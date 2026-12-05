"""The monthly look-back ("这个月").

Built the same way as the weekly one: from the days that are already drawn (`story/data/*.json`), with no AI
call and no network. Every time a day is published its month is re-drawn.

    <vault>/story/month/2026-12.html

What a month has that a week does not: a calendar wall (every recorded day is a small picture in its place),
the longest run of days in a row, and the weeks of the month with their one-line verdicts. It wears the same
four skins as the week page and reuses its stylesheet; `themes/_month/style.css` only adds the calendar.
"""

from __future__ import annotations

import calendar
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from daily_pilot import __version__
from daily_pilot.story import mustache
from daily_pilot.story.model import clean_text
from daily_pilot.story.packs import Pack

MONTH_TEMPLATE_DIR = Path(__file__).resolve().parent / "themes" / "_month"
MIN_DAYS = 3   # fewer days than this is not a month worth looking back on yet


def month_key(day: str) -> str:
    return day[:7] if len(day) >= 7 and day[4:5] == "-" and day[:4].isdigit() and day[5:7].isdigit() else ""


def month_first(key: str) -> date | None:
    try:
        y, m = key.split("-")
        return date(int(y), int(m), 1)
    except ValueError:
        return None


def list_months(days: list[str]) -> list[dict[str, Any]]:
    """Months with enough recorded days, oldest first."""
    by: dict[str, list[str]] = {}
    for day in days:
        k = month_key(day)
        if k:
            by.setdefault(k, []).append(day)
    return [{"key": k, "days": sorted(v)} for k, v in sorted(by.items()) if len(v) >= MIN_DAYS]


def month_tag(
    moods: list[str], n_days: int, n_panels: int, n_people: int, n_decisions: int, n_done: int,
    days_in_month: int = 30, first: bool = False, over: bool = False,
) -> str:
    """One line for the whole month, by the same plain and gentle rules as the week's (`play.week_tag`): it names
    the shape of the month and never cheers over a month that had illness, tears or a fight in it.
    `moods`: the recorded days in order ("" where a day has none)."""
    from daily_pilot.story.moods import mood_kind

    if n_days <= 4:
        return "刚刚开始记的一个月" if first else "刚刚开始的一个月" if not over else "只记了几天的一个月"
    kinds = [mood_kind(m) for m in moods]
    heavy = [k == "heavy" for k in kinds]
    hard = [k in ("heavy", "hard") for k in kinds]
    bright = [k == "bright" for k in kinds]
    third = max(1, len(kinds) // 3)
    if sum(heavy) >= 3:                    # a month with that much illness or grief in it is not summed up as "sweet in the end"
        return "不太容易的一个月"
    if sum(hard[:third]) >= 2 and not any(hard[-third:]) and sum(bright[-third:]) >= 2:
        return "先苦后甜的一个月"
    if sum(hard) * 2 >= len(kinds) and sum(hard) >= 4:
        return "有点辛苦的一个月"
    if any(heavy):
        return "有起有落的一个月"
    if over and n_days >= days_in_month:
        return "一天都没落下的一个月"
    if n_decisions >= 15:
        return "事情一件件落地的一个月"
    if n_done >= 12:
        return "说到做到的一个月"
    if n_people >= 15:
        return "见了很多人的一个月"
    if n_days and n_panels / n_days >= 7:
        return "满满当当的一个月"
    if sum(bright) * 2 > len(kinds):
        return "心情不错的一个月"
    return "平平稳稳的一个月"


def _texts(items: Any) -> list[str]:
    out: list[str] = []
    for it in items or []:
        t = clean_text(str((it.get("text", "") if isinstance(it, dict) else it) or ""))
        if t:
            out.append(t)
    return out


def _mins(hhmm: Any) -> int | None:
    try:
        h, m = str(hhmm).split(":")
        return int(h) * 60 + int(m)
    except ValueError:
        return None


def spread(items: list[Any], n: int) -> list[Any]:
    """At most `n` of `items`, taken evenly over the whole run and kept in order: a long month is shown from its
    first week to its last, not only its first days."""
    if n <= 0 or len(items) <= n:
        return list(items)
    if n == 1:
        return [items[-1]]
    step = (len(items) - 1) / (n - 1)
    return [items[i] for i in sorted({round(k * step) for k in range(n)})]


def longest_run(days: list[str]) -> int:
    """The longest stretch of days in a row among `days` (ISO dates)."""
    best = run = 0
    prev: date | None = None
    for iso in sorted(days):
        try:
            d = date.fromisoformat(iso)
        except ValueError:
            continue
        run = run + 1 if prev is not None and d - prev == timedelta(days=1) else 1
        best = max(best, run)
        prev = d
    return best


def tag_of(key: str, stories: dict[str, dict[str, Any]], all_days: list[str]) -> str:
    """`month_tag` for one month. `stories`: date -> day data (at least this month's). `all_days`: every recorded
    day, oldest first: they tell whether this is the first month of the record and whether the month is over."""
    first_day = month_first(key)
    if first_day is None:
        return ""
    n_in_month = calendar.monthrange(first_day.year, first_day.month)[1]
    last_iso = first_day.replace(day=n_in_month).isoformat()
    mine = [stories[d] for d in sorted(stories) if month_key(d) == key and stories.get(d)]
    people: set[str] = set()
    decisions: set[str] = set()
    done: set[str] = set()
    for s in mine:
        people.update(str(p["name"]) for p in (s.get("people") or []) if isinstance(p, dict) and p.get("name"))
        decisions.update(_texts(s.get("decisions")))
        done.update(_texts(s.get("done_todos")))
    return month_tag(
        [str(s.get("mood") or "") for s in mine], len(mine), sum(len(s.get("panels") or []) for s in mine),
        len(people), len(decisions), len(done), days_in_month=n_in_month,
        first=bool(all_days) and all_days[0] >= first_day.isoformat(),
        over=(bool(all_days) and all_days[-1] >= last_iso) or datetime.now().date().isoformat() > last_iso,
    )


def _month_name(key: str, this_year: int) -> str:
    d = month_first(key) if key else None
    if d is None:
        return ""
    return f"{d.month} 月" if d.year == this_year else f"{d.year} 年 {d.month} 月"


def build_month_context(
    stories: dict[str, dict[str, Any]],
    key: str,
    pack: Pack,
    default_pack: Pack,
    skin: str = "paper",
    open_todos: list[dict[str, Any]] | None = None,
    weeks: list[dict[str, Any]] | None = None,
    prev_key: str = "",
    next_key: str = "",
    today: str | None = None,
    tag: str = "",
    people_href: str = "",
) -> dict[str, Any]:
    """`stories`: the recorded days of this month (date -> story data). `open_todos`: only for the current month.
    `weeks`: this month's weekly look-backs that have a page: [{"href", "label", "range", "tag"}]."""
    from daily_pilot.story.moods import mood_kind
    from daily_pilot.story.people import color_of
    from daily_pilot.story.render import _img
    from daily_pilot.story.week import WD, skin_font

    first_day = month_first(key) or date.today().replace(day=1)
    n_in_month = calendar.monthrange(first_day.year, first_day.month)[1]
    try:
        today_d = date.fromisoformat(today or "")
    except ValueError:
        today_d = datetime.now().date()
    base = f"../assets/{pack.id}"

    panels_total = 0
    people: dict[str, dict[str, Any]] = {}
    highlights: list[dict[str, str]] = []
    decisions: list[dict[str, str]] = []
    done: list[str] = []
    moods: Counter[str] = Counter()
    busiest: tuple[int, str] = (0, "")
    earliest: tuple[int, str, str] | None = None
    latest: tuple[int, str, str] | None = None
    blank = {"blank": True, "has": False, "today": False, "later": False}
    cells: list[dict[str, Any]] = [dict(blank) for _ in range(first_day.weekday())]

    for n in range(1, n_in_month + 1):
        d = first_day.replace(day=n)
        iso = d.isoformat()
        s = stories.get(iso)
        date_cn = f"{d.month}月{d.day}日"
        cell: dict[str, Any] = {"blank": False, "num": n, "has": bool(s), "today": d == today_d, "later": d > today_d, "href": f"../{iso}.html",
                                "thumb": "", "title": "", "is_bright": False, "is_hard": False, "is_heavy": False}
        if not s:
            cells.append(cell)
            continue
        panels = s.get("panels") or []
        panels_total += len(panels)
        kind = mood_kind(str(s.get("mood") or ""))
        cell.update({
            "thumb": _img(pack, panels[0].get("scene", "") if panels else "", base, thumb=True, fallback=default_pack),
            "title": str(s.get("title") or date_cn),
            "is_bright": kind == "bright", "is_hard": kind == "hard", "is_heavy": kind == "heavy",
        })
        cells.append(cell)

        if s.get("mood"):
            moods[str(s["mood"])] += 1
        if len(panels) > busiest[0]:
            busiest = (len(panels), date_cn)
        times = [(m, str(p.get("time", ""))) for p in panels if (m := _mins(p.get("time", ""))) is not None]
        if times:
            lo, hi = min(times), max(times)
            if earliest is None or lo[0] < earliest[0]:
                earliest = (lo[0], lo[1], date_cn)
            if latest is None or hi[0] > latest[0]:
                latest = (hi[0], hi[1], date_cn)
        hl = clean_text(str(s.get("highlight", "") or ""))
        if hl and all(hl != x["text"] for x in highlights):
            highlights.append({"text": hl, "when": f"{date_cn} {WD[d.weekday()]}", "href": f"../{iso}.html"})
        for t in _texts(s.get("decisions")):
            if all(t != x["text"] for x in decisions):
                decisions.append({"text": t, "when": date_cn})
        for t in _texts(s.get("done_todos")):
            if t not in done:
                done.append(t)
        for p in s.get("people") or []:
            if not isinstance(p, dict) or not p.get("name"):
                continue
            rec = people.setdefault(str(p["name"]), {"name": str(p["name"]), "initial": p.get("initial", str(p["name"])[:1]),
                                                     "color": color_of(str(p["name"])), "days": 0, "last": ""})
            rec["days"] += 1
            rec["last"] = iso
    while len(cells) % 7:
        cells.append(dict(blank))
    rows = [{"cells": cells[i: i + 7]} for i in range(0, len(cells), 7)]

    recorded = sorted(d for d in stories if stories.get(d))
    n_days = len(recorded)
    # most days first; among equals whoever was around most recently (not whoever sorts first by name)
    top_people = sorted(sorted(people.values(), key=lambda r: r["name"]), key=lambda r: (r["days"], r["last"]), reverse=True)[:8]
    for r in top_people:
        r["days_text"] = f"{r['days']} 天都有来往" if r["days"] >= 2 else "见过一次"

    tiles = [t for t in (
        {"value": str(n_days), "label": "天有记录"},
        {"value": str(panels_total), "label": "个片段"},
        {"value": str(len(people)), "label": "位来往的人"} if people else None,
        {"value": str(len(decisions)), "label": "件事定下来"} if decisions else None,
        {"value": str(len(done)), "label": "件事做完了"} if done and not decisions else None,
    ) if t][:4]

    facts: list[dict[str, str]] = []
    run = longest_run(recorded)
    if run >= 3:
        facts.append({"k": "连着记得最久", "v": f"{run} 天没断"})
    if busiest[0]:
        facts.append({"k": "最满的一天", "v": f"{busiest[1]}，{busiest[0]} 个片段"})
    if earliest:
        facts.append({"k": "最早开始", "v": f"{earliest[2]} {earliest[1]}"})
    if latest and (not earliest or latest[0] != earliest[0]):
        facts.append({"k": "最晚收工", "v": f"{latest[2]} {latest[1]}"})
    if moods and moods.most_common(1)[0][1] >= 3:
        m, c = moods.most_common(1)[0]
        facts.append({"k": "出现最多的心情", "v": f"{m}，{c} 天"})
    facts = facts[:4]

    over = today_d > first_day.replace(day=n_in_month)
    lede_bits = [f"这个月{'' if over else '到现在'}记下了 {n_days} 天、{panels_total} 个片段"]
    if top_people and top_people[0]["days"] >= 2:
        lede_bits.append(f"来往最多的是{top_people[0]['name']}")
    lede = "，".join(lede_bits) + "。"

    open_rows: list[dict[str, Any]] = []
    for t in (open_todos or [])[:6]:
        age = int(t.get("age_days", 0) or 0)
        open_rows.append({"text": clean_text(str(t.get("text", ""))),
                          "when": "今天记的" if age <= 0 else "昨天记的" if age == 1 else f"{age} 天前记的", "old": age >= 3})
    open_count = len(open_todos or [])

    return {
        "skin": skin,
        "key": key,
        "month_label": f"{first_day.year} 年 {first_day.month} 月",
        "month_cn": f"{first_day.month} 月",
        "year": str(first_day.year),
        "over": over,
        "lede": lede,
        "tag": tag,
        "wd": [{"d": x[1]} for x in WD],
        "rows": rows,
        "tiles": tiles,
        "tiles_three": len(tiles) == 3,
        "highlights": spread(highlights, 6),
        "has_highlights": bool(highlights),
        "facts": facts,
        "has_facts": bool(facts),
        "people": top_people,
        "has_people": bool(top_people),
        "people_href": people_href,
        "decisions": spread(decisions, 10),
        "has_decisions": bool(decisions),
        "decisions_more": len(decisions) - 10 if len(decisions) > 10 else 0,
        "done": [{"text": t} for t in spread(done, 8)],
        "has_done": bool(done),
        "done_count": len(done),
        "open": open_rows,
        "has_open": bool(open_rows),
        "open_count": open_count,
        "open_more": open_count - len(open_rows) if open_count > len(open_rows) else 0,
        "weeks": weeks or [],
        "has_weeks": bool(weeks),
        "prev_href": f"{prev_key}.html" if prev_key else "",
        "next_href": f"{next_key}.html" if next_key else "",
        # the neighbours are the nearest months that have a page, which is not always the month before or after
        "prev_label": _month_name(prev_key, first_day.year),
        "next_label": _month_name(next_key, first_day.year),
        "album_href": "../index.html",
        "days": n_days,
        "panels": panels_total,
        "skin_font": skin_font(pack, base),
        "css": (MONTH_TEMPLATE_DIR.parent / "_week" / "style.css").read_text(encoding="utf-8")
               + "\n" + (MONTH_TEMPLATE_DIR / "style.css").read_text(encoding="utf-8"),
        "version": __version__,
    }


def render_month_html(ctx: dict[str, Any]) -> str:
    return mustache.render((MONTH_TEMPLATE_DIR / "page.html").read_text(encoding="utf-8"), ctx)
