"""Everyone who shows up in the record ("这些日子里的人").

Built from the days that are already drawn (`story/data/*.json`), like the weekly and monthly look-backs: no AI
call, no network. Every time a day is published the page is re-drawn.

    <vault>/story/people.html

One card per person: on how many days they appear, when they were last around, what was noted about them on the
most recent of those days, and the promises still open that mention them. People are grouped by how recently
they were around, so the page answers the two questions a record of days is good for: who have I been dealing
with lately, and who have I not heard from in a while.
"""

from __future__ import annotations

import re
import zlib
from datetime import date, datetime
from pathlib import Path
from typing import Any

from daily_pilot import __version__
from daily_pilot.story import mustache
from daily_pilot.story.model import AVATAR_COLORS, clean_text, name_initial
from daily_pilot.story.packs import Pack

PEOPLE_TEMPLATE_DIR = Path(__file__).resolve().parent / "themes" / "_people"
RECENT_DAYS = 7      # "这几天"
QUIET_DAYS = 30      # longer than this without a trace: "好久不见"
CARDS_MAX = 60       # full cards on the page; the rest are listed by name
MOMENTS = 3          # what was noted, on the most recent days
_NOT_PEOPLE = {"我", "自己", "本人", "我自己"}   # the record is the user's own: they are not one of the people in it
WD = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")


def _day(iso: str) -> date | None:
    try:
        return date.fromisoformat(iso)
    except ValueError:
        return None


def _when(d: date) -> str:
    return f"{d.month}月{d.day}日"


def _ago(n: int) -> str:
    return "今天" if n <= 0 else "昨天" if n == 1 else "前天" if n == 2 else f"{n} 天前"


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


def color_of(name: str) -> str:
    """The same person keeps the same colour on the people page and in the weekly and monthly look-backs.
    (A day's own page colours its few people by their order that day, so that no two of them look alike.)"""
    return AVATAR_COLORS[zlib.crc32(name.encode("utf-8")) % len(AVATAR_COLORS)]


def collect(stories: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """One record per name over all drawn days, oldest day first inside each record:
    {"name", "days": [iso...], "moments": [{"day": iso, "text": str}...]}."""
    people: dict[str, dict[str, Any]] = {}
    for iso in sorted(stories):
        s = stories.get(iso) or {}
        panels = s.get("panels") or []
        todays = [clean_text(p.get("name") if isinstance(p, dict) else p) for p in s.get("people") or []]
        for p in s.get("people") or []:
            name = clean_text(p.get("name") if isinstance(p, dict) else p)
            if not name or name in _NOT_PEOPLE:
                continue
            rec = people.setdefault(name, {"name": name, "days": [], "moments": []})
            if iso in rec["days"]:
                continue
            rec["days"].append(iso)
            text = clean_text(p.get("note")) if isinstance(p, dict) else ""
            if not text:  # nothing noted about them: the moment of the day they are in says it
                hit = next((x for x in panels if isinstance(x, dict) and (x.get("who") == name or mentions(name, str(x.get("caption") or ""), todays))), None)
                text = clean_text(hit.get("caption")) if hit else ""
            rec["moments"].append({"day": iso, "text": text})
    return list(people.values())


def build_people_context(
    stories: dict[str, dict[str, Any]],
    pack: Pack,
    default_pack: Pack,
    skin: str = "paper",
    open_todos: list[dict[str, Any]] | None = None,
    today: str | None = None,
) -> dict[str, Any]:
    """`stories`: every drawn day (date -> story data). `open_todos`: the promises still open today."""
    from daily_pilot.story.week import skin_font

    today_d = _day(today or "") or datetime.now().date()
    opens = [{"text": clean_text(str(t.get("text", ""))), "age": int(t.get("age_days", 0) or 0)} for t in (open_todos or []) if t.get("text")]

    cards: list[dict[str, Any]] = []
    records = collect(stories)
    everyone = [r["name"] for r in records]
    for rec in records:
        last = _day(rec["days"][-1])
        if last is None:
            continue
        gone = (today_d - last).days
        n = len(rec["days"])
        moments: list[dict[str, str]] = []
        for m in reversed(rec["moments"]):
            d = _day(m["day"])
            if d is None or not m["text"] or any(m["text"] == x["text"] for x in moments):
                continue   # the same words on several days are said once, with the latest of those days
            moments.append({"when": _when(d), "text": m["text"], "href": f"{m['day']}.html"})
            if len(moments) >= MOMENTS:
                break
        mine = [{"text": o["text"], "when": "今天记的" if o["age"] <= 0 else "昨天记的" if o["age"] == 1 else f"{o['age']} 天前记的", "old": o["age"] >= 3}
                for o in opens if mentions(rec["name"], o["text"], everyone)][:2]
        cards.append({
            "name": rec["name"],
            "initial": name_initial(rec["name"]),
            "color": color_of(rec["name"]),
            "n": n,
            "gone": gone,
            "count_text": f"{n} 天有来往" if n >= 2 else "出现过一次",
            "last_text": f"{'最近 ' if n >= 2 else ''}{_when(last)} {WD[last.weekday()]}（{_ago(gone)}）",
            "last_href": f"{rec['days'][-1]}.html",
            "last_when": _when(last),
            "moments": moments,
            "has_moments": bool(moments),
            "open": mine,
            "has_open": bool(mine),
        })

    # whoever was around most comes first; among equals, whoever was around last
    recent = sorted((c for c in cards if c["gone"] <= RECENT_DAYS), key=lambda c: (-c["n"], c["gone"], c["name"]))
    earlier = sorted((c for c in cards if RECENT_DAYS < c["gone"] <= QUIET_DAYS and c["n"] >= 2), key=lambda c: (-c["n"], c["gone"], c["name"]))
    quiet = sorted((c for c in cards if c["gone"] > QUIET_DAYS and c["n"] >= 2), key=lambda c: (-c["n"], c["gone"], c["name"]))
    once = sorted((c for c in cards if c["gone"] > RECENT_DAYS and c["n"] < 2), key=lambda c: (c["gone"], c["name"]))

    groups: list[dict[str, Any]] = []
    room = CARDS_MAX
    overflow: list[dict[str, Any]] = []
    for label, note, items in (
        ("这几天", "", recent),
        ("前些日子", "", earlier),
        ("好久不见", "一个月以上没在记录里出现，以前来往过不止一次。", quiet),
    ):
        shown = items[:room]
        room -= len(shown)
        if shown:
            groups.append({"label": label, "note": note, "people": shown})
        overflow += items[len(shown):]   # no room for a card: at least the name is listed
    once_label = "还有这些人" if overflow else "只出现过一次的"
    once = once + overflow

    total = len(cards)
    busy = max(recent, key=lambda c: c["n"], default=None)
    with_open = sum(1 for c in cards if c["has_open"])
    lede_bits = [f"一共记下了 {total} 位"]
    if busy and busy["n"] >= 2:
        lede_bits.append(f"这几天来往最多的是{busy['name']}")
    lede = "，".join(lede_bits) + "。" + (f"有 {len(quiet)} 位好久不见了。" if quiet else "")

    tiles = [t for t in (
        {"value": str(total), "label": "位人物"},
        {"value": str(len(recent)), "label": "位最近有来往"} if len(recent) != total else None,   # everyone: said already
        {"value": str(with_open), "label": "位有事没办完"} if with_open else None,
        {"value": str(len(quiet)), "label": "位好久不见"} if quiet else None,
    ) if t][:3]   # three to a row on a phone: a label is six characters at most, or it wraps and leaves one behind
    if len(tiles) < 2:
        tiles.append({"value": str(len(stories)), "label": "天的记录"})

    base = f"assets/{pack.id}"
    return {
        "skin": skin,
        "total": total,
        "lede": lede,
        "tiles": tiles,
        "tiles_three": len(tiles) == 3,
        "groups": groups,
        "once": [{"name": c["name"], "initial": c["initial"], "color": c["color"], "days_text": c["last_when"], "href": c["last_href"]} for c in once],
        "has_once": bool(once),
        "once_label": once_label,
        "album_href": "index.html",
        "skin_font": skin_font(pack, base),
        "css": (PEOPLE_TEMPLATE_DIR.parent / "_week" / "style.css").read_text(encoding="utf-8")
               + "\n" + (PEOPLE_TEMPLATE_DIR / "style.css").read_text(encoding="utf-8"),
        "version": __version__,
    }


def render_people_html(ctx: dict[str, Any]) -> str:
    return mustache.render((PEOPLE_TEMPLATE_DIR / "page.html").read_text(encoding="utf-8"), ctx)
