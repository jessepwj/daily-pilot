"""The weekly look-back ("这一周").

Built from the days that are already drawn (`story/data/*.json`): no AI call, no network, no extra work
for the user. Every time a day is published, the week it belongs to is re-drawn, so on Sunday night the
page is simply complete.

    <vault>/story/week/2026-W49.html

It is not a theme of its own: it follows the person's taste through four skins of one template
(paper = cute, clean = plain and quiet, holo = sci-fi, pixel = the pixel town), the same four the album uses.
"""

from __future__ import annotations

from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from daily_pilot import __version__
from daily_pilot.story import mustache
from daily_pilot.story.model import clean_text, date_labels
from daily_pilot.story.packs import Pack, load_pack

WEEK_TEMPLATE_DIR = Path(__file__).resolve().parent / "themes" / "_week"
SKINS = {"cute": "paper", "clean": "clean", "scifi": "holo", "pixel": "pixel"}
SKIN_PACK = {"holo": "holo", "pixel": "town"}  # a skin may bring its own pictures, like the looks of the same family
WD = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")
MIN_DAYS = 2  # a look-back at a single day is just that day again


def _d(day: str) -> date | None:
    try:
        return date.fromisoformat(day)
    except ValueError:
        return None


def week_key(day: str) -> str:
    d = _d(day)
    if d is None:
        return ""
    y, w, _ = d.isocalendar()
    return f"{y}-W{w:02d}"


def week_monday(key: str) -> date | None:
    try:
        y, w = key.split("-W")
        return date.fromisocalendar(int(y), int(w), 1)
    except ValueError:
        return None


def list_weeks(days: list[str]) -> list[dict[str, Any]]:
    """Weeks that have enough recorded days to be worth a look-back, oldest first."""
    by: dict[str, list[str]] = {}
    for day in days:
        k = week_key(day)
        if k:
            by.setdefault(k, []).append(day)
    return [{"key": k, "days": sorted(v)} for k, v in sorted(by.items()) if len(v) >= MIN_DAYS]


def tag_of(key: str, stories: dict[str, dict[str, Any]], all_days: list[str]) -> str:
    """The one-line verdict of a week ("先苦后甜的一周"; the rules are `play.week_tag`). `stories`: date -> day data,
    at least this week's days. `all_days`: every recorded day, oldest first: they tell whether this is the very
    first week of the record and whether the week is over (its Sunday is drawn, or a later day is)."""
    from daily_pilot.story.play import week_tag_for

    monday = week_monday(key)
    if monday is None:
        return ""
    dates = [(monday + timedelta(days=i)).isoformat() for i in range(7)]
    first = bool(all_days) and all_days[0] >= dates[0]
    over = bool(all_days) and all_days[-1] >= dates[-1]
    return week_tag_for([stories[d] for d in dates if stories.get(d)], first=first, over=over)


def range_cn(monday: date) -> str:
    sunday = monday + timedelta(days=6)
    if monday.month == sunday.month:
        return f"{monday.month}月{monday.day}日 – {sunday.day}日"
    return f"{monday.month}月{monday.day}日 – {sunday.month}月{sunday.day}日"


def _texts(items: Any) -> list[str]:
    out: list[str] = []
    for it in items or []:
        t = it.get("text", "") if isinstance(it, dict) else it
        t = clean_text(str(t or ""))
        if t:
            out.append(t)
    return out


def _mins(hhmm: str) -> int | None:
    try:
        h, m = str(hhmm).split(":")
        return int(h) * 60 + int(m)
    except ValueError:
        return None


def skin_pack(skin: str, default_pack: Pack) -> Pack:
    wanted = SKIN_PACK.get(skin, "")
    if not wanted or wanted == default_pack.id:
        return default_pack
    try:
        found = load_pack(wanted)
    except FileNotFoundError:
        return default_pack
    return found if found.id == wanted else default_pack


def skin_font(pack: Pack, assets_base: str | None) -> str:
    """The pixel skin is set in the town pack's own pixel font (other packs have none: system fonts)."""
    from daily_pilot.story.town import _asset  # late: keeps this module free of the town engine

    return _asset(pack, "pixel.woff2", assets_base)


def build_week_context(
    stories: dict[str, dict[str, Any]],
    key: str,
    pack: Pack,
    default_pack: Pack,
    skin: str = "paper",
    open_todos: list[dict[str, Any]] | None = None,
    prev_key: str = "",
    next_key: str = "",
    today: str | None = None,
    play_href: str = "",
    tag: str = "",
) -> dict[str, Any]:
    """`stories`: the recorded days of this week (date -> story data). `open_todos`: only for the current week.
    `tag`: the week's one-line verdict (`tag_of`); worked out from these days alone when it is not given."""
    from daily_pilot.story.people import color_of  # the same person wears the same colour on every look-back
    from daily_pilot.story.play import week_tag_for
    from daily_pilot.story.render import _img  # shared picture lookup (late import: render imports this module)

    monday = week_monday(key) or date.today()
    today_d = _d(today or "") or datetime.now().date()
    base = f"../assets/{pack.id}"
    slots: list[dict[str, Any]] = []
    panels_total = 0
    people: dict[str, dict[str, Any]] = {}
    highlights: list[dict[str, str]] = []
    decisions: list[dict[str, str]] = []
    done: list[str] = []
    moods: Counter[str] = Counter()
    busiest: tuple[int, str] = (0, "")
    earliest: tuple[int, str, str] | None = None
    latest: tuple[int, str, str] | None = None

    for i in range(7):
        d = monday + timedelta(days=i)
        iso = d.isoformat()
        s = stories.get(iso)
        slot: dict[str, Any] = {"wd": WD[i][1], "weekday": WD[i], "date": iso, "date_cn": f"{d.month}月{d.day}日", "has": bool(s)}
        if not s:
            slot["gap_text"] = "还没到" if d > today_d else "这天没有记"
            slots.append(slot)
            continue
        panels = s.get("panels") or []
        panels_total += len(panels)
        first_scene = panels[0].get("scene", "") if panels else ""
        slot.update({
            "title": s.get("title", "") or slot["date_cn"],
            "mood": s.get("mood", "") or "",
            "panel_count": len(panels),
            "thumb": _img(pack, first_scene, base, thumb=True, fallback=default_pack),
        })
        slots.append(slot)

        if s.get("mood"):
            moods[str(s["mood"])] += 1
        if len(panels) > busiest[0]:
            busiest = (len(panels), WD[i])
        times = [(m, str(p.get("time", ""))) for p in panels if (m := _mins(p.get("time", ""))) is not None]
        if times:
            lo, hi = min(times), max(times)
            if earliest is None or lo[0] < earliest[0]:
                earliest = (lo[0], lo[1], WD[i])
            if latest is None or hi[0] > latest[0]:
                latest = (hi[0], hi[1], WD[i])
        hl = clean_text(str(s.get("highlight", "") or ""))
        if hl:
            highlights.append({"text": hl, "weekday": WD[i]})
        for t in _texts(s.get("decisions")):
            if all(t != x["text"] for x in decisions):
                decisions.append({"text": t, "weekday": WD[i]})
        for t in _texts(s.get("done_todos")):
            if t not in done:
                done.append(t)
        for p in s.get("people") or []:
            if not isinstance(p, dict) or not p.get("name"):
                continue
            rec = people.setdefault(str(p["name"]), {"name": str(p["name"]), "initial": p.get("initial", str(p["name"])[:1]),
                                                     "color": color_of(str(p["name"])), "days": 0})
            rec["days"] += 1

    n_days = sum(1 for s in slots if s["has"])
    top_people = sorted(people.values(), key=lambda r: (-r["days"], r["name"]))[:8]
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
    if n_days >= 2:
        if busiest[0]:
            facts.append({"k": "最满的一天", "v": f"{busiest[1]}，{busiest[0]} 个片段"})
        if earliest:
            facts.append({"k": "最早开始", "v": f"{earliest[2]} {earliest[1]}"})
        if latest and (not earliest or latest[0] != earliest[0]):
            facts.append({"k": "最晚收工", "v": f"{latest[2]} {latest[1]}"})
        if moods and moods.most_common(1)[0][1] >= 2:
            m, c = moods.most_common(1)[0]
            facts.append({"k": "出现最多的心情", "v": f"{m}，{c} 天"})

    lede_bits = [f"这一周记下了 {n_days} 天、{panels_total} 个片段"]
    if top_people and top_people[0]["days"] >= 2:
        lede_bits.append(f"来往最多的是{top_people[0]['name']}")
    lede = "，".join(lede_bits) + "。"

    open_rows: list[dict[str, str]] = []
    for t in (open_todos or [])[:6]:
        age = int(t.get("age_days", 0) or 0)
        open_rows.append({"text": clean_text(str(t.get("text", ""))),
                          "when": "今天记的" if age <= 0 else "昨天记的" if age == 1 else f"{age} 天前记的", "old": age >= 3})
    open_count = len(open_todos or [])

    y, w = key.split("-W")
    return {
        "skin": skin,
        "key": key,
        "week_label": f"{y} 年第 {int(w)} 周",
        "range_cn": range_cn(monday),
        "lede": lede,
        "slots": slots,
        "tiles": tiles,
        "tiles_three": len(tiles) == 3,
        "highlights": highlights[:4],
        "has_highlights": bool(highlights),
        "facts": facts,
        "has_facts": bool(facts),
        "people": top_people,
        "has_people": bool(top_people),
        "decisions": decisions[:8],
        "has_decisions": bool(decisions),
        "done": [{"text": t} for t in done[:8]],
        "has_done": bool(done),
        "done_count": len(done),
        "open": open_rows,
        "has_open": bool(open_rows),
        "open_count": open_count,
        "open_more": open_count - len(open_rows) if open_count > len(open_rows) else 0,
        "prev_href": f"{prev_key}.html" if prev_key else "",
        "next_href": f"{next_key}.html" if next_key else "",
        "album_href": "../index.html",
        "play_href": play_href,
        # one modest line for the whole week (rules, no model), the same one the play page ends on
        "tag": tag or week_tag_for([st for i in range(7) if (st := stories.get((monday + timedelta(days=i)).isoformat()))]),
        "days": n_days,
        "panels": panels_total,
        "skin_font": skin_font(pack, base),
        "css": (WEEK_TEMPLATE_DIR / "style.css").read_text(encoding="utf-8"),
        "version": __version__,
    }


def render_week_html(ctx: dict[str, Any]) -> str:
    return mustache.render((WEEK_TEMPLATE_DIR / "page.html").read_text(encoding="utf-8"), ctx)
