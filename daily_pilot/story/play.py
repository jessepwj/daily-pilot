"""Play mode ("今日放映" / "一周放映"): a day, or a week, as a short film of cards that plays by itself.

The comic is something you read; this is something you watch, and something you can point a camera at.
Cards follow each other like a phone "story": the cover, every panel with its line appearing clause by
clause, the highlight, the promises (ticked off, newly written down, still waiting), the numbers, good night.
The weekly one counts the week up: the seven days, the people, the hours, the highlights, what got done.

Like the album, the look-back and the poster it is not a theme: one template, four skins that follow the
person's taste (paper = cute, clean, holo = sci-fi, pixel). Nothing is written by a model here: every card
is arithmetic over days that are already drawn.

    <vault>/story/play/<date>.html        "▶ 放映" on a day's page
    <vault>/story/play/<year>-W<nn>.html  "放映这一周" on the weekly look-back
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from daily_pilot import __version__
from daily_pilot.story import mustache
from daily_pilot.story.model import clean_text
from daily_pilot.story.packs import Pack

PLAY_TEMPLATE_DIR = Path(__file__).resolve().parent / "themes" / "_play"
_CLAUSE = re.compile(r"[^，。！？；：]+[，。！？；：]*")
MAX_CLAUSES = 6



def clauses(text: str) -> list[str]:
    """A sentence cut at its punctuation, so it can appear one breath at a time. Very short pieces join the
    next one, and a long sentence never becomes more than `MAX_CLAUSES` pieces."""
    text = clean_text(text or "")
    parts = [p for p in _CLAUSE.findall(text) if p.strip()]
    if not parts:
        return [text] if text else []
    out: list[str] = []
    carry = ""
    for p in parts:
        carry += p
        if len(carry.strip("，。！？；： ")) >= 4:
            out.append(carry)
            carry = ""
    if carry:
        if out:
            out[-1] += carry
        else:
            out.append(carry)
    while len(out) > MAX_CLAUSES:  # join the two shortest neighbours until it fits
        i = min(range(len(out) - 1), key=lambda k: len(out[k]) + len(out[k + 1]))
        out[i: i + 2] = [out[i] + out[i + 1]]
    return out


def playable(story: dict[str, Any] | None) -> bool:
    """A day worth playing: at least two real panels (a quiet day is one picture; there is nothing to play)."""
    return bool(story) and not story.get("quiet_day") and len(story.get("panels") or []) >= 2


def _texts(items: Any) -> list[str]:
    out: list[str] = []
    for it in items or []:
        t = clean_text(str((it.get("text", "") if isinstance(it, dict) else it) or ""))
        if t:
            out.append(t)
    return out


def _mins(hhmm: str) -> int | None:
    try:
        h, m = str(hhmm).split(":")
        return int(h) * 60 + int(m)
    except ValueError:
        return None


def build_day_deck(story: dict[str, Any], pack: Pack, default_pack: Pack, assets_base: str | None) -> dict[str, Any]:
    """What the player needs for one day. `assets_base=None` embeds the pictures."""
    from daily_pilot.story.poster import pick_hero
    from daily_pilot.story.render import _img  # late: render imports us

    def pic(key: str, thumb: bool = False) -> str:
        return _img(pack, key, assets_base, thumb=thumb, fallback=default_pack)

    def focus(key: str) -> str:
        return (pack if pack.has(key) else default_pack).focus(key)

    panels = story.get("panels") or []
    hero = pick_hero(story)
    return {
        "date_cn": story.get("date_cn", ""),
        "month": story.get("month_num", ""),
        "day": story.get("day_num", ""),
        "weekday": story.get("weekday", ""),
        "year": story.get("year", ""),
        "title": str(story.get("title") or story.get("date_cn") or ""),
        "mood": story.get("mood", "") or "",
        "panels": [{
            "n": p.get("n", i + 1),
            "time": str(p.get("time") or ""),
            "label": str(p.get("scene_label") or ""),
            "img": pic(p.get("scene", "")),
            "thumb": pic(p.get("scene", ""), True),
            "focus": focus(p.get("scene", "")),
            "who": str(p.get("who") or ""),
            "say": clean_text(str(p.get("say") or "")),
            "cap": clauses(str(p.get("caption") or "")),
        } for i, p in enumerate(panels)],
        "highlight": clauses(str(story.get("highlight") or "")),
        # the picture of the moment the highlight is about, the way the poster picks it
        "highlight_img": pic(panels[hero].get("scene", "")) if hero >= 0 else "",
        "done": _texts(story.get("done_todos")),
        "todos": _texts(story.get("todos")),
        "carry": _texts(story.get("carry_todos")),
        "stats": [{"value": str(s.get("value", "")), "label": str(s.get("label", ""))}
                  for s in (story.get("stats") or []) if isinstance(s, dict) and str(s.get("value", "")).strip()],
        "people": [{"name": p["name"], "initial": p.get("initial", str(p["name"])[:1]), "color": p.get("color", "#F28C28")}
                   for p in (story.get("people") or []) if isinstance(p, dict) and p.get("name")],
        "decisions": _texts(story.get("decisions")),
        "goodnight_img": pic("goodnight"),
        "closing": clean_text(str(story.get("closing") or "")),
    }


def week_tag(
    moods: list[str], n_days: int, n_panels: int, n_people: int, n_decisions: int, n_done: int,
    first: bool = False, over: bool = False,
) -> str:
    """One line for the whole week, by plain rules over what was recorded (`moods`: the recorded days in order,
    "" where a day has none). Deliberately modest: it names the shape of the week, it does not judge it.
    `first`: the very first week of this record. `over`: no more days will join this week.

    The line is printed large on pages people show around, so it errs on the gentle side: a week that had a
    heavy day (illness, tears, a fight) never gets a cheerful or a boastful line."""
    from daily_pilot.story.moods import mood_kind

    if n_days <= 2:
        if first:
            return "刚刚开始记的一周"
        if not over:
            return "刚刚开始的一周"
        return "只记了一天的一周" if n_days <= 1 else "只记了两天的一周"
    kinds = [mood_kind(m) for m in moods]
    heavy = [k == "heavy" for k in kinds]
    hard = [k in ("heavy", "hard") for k in kinds]
    bright = [k == "bright" for k in kinds]
    half = len(kinds) // 2
    # it started hard and ended well (a week that began well and dipped in the middle is "ups and downs", below)
    if any(hard[:max(1, half)]) and not any(bright[:hard.index(True)]) and not any(hard[-2:]) and any(bright[-2:]):
        return "先苦后甜的一周"
    if sum(heavy) >= 2:
        return "不太容易的一周"
    if sum(hard) * 2 >= len(kinds) and sum(hard) >= 2:
        return "有点辛苦的一周"
    if any(heavy):
        return "有起有落的一周"
    if n_decisions >= 6:
        return "事情一件件落地的一周"
    if n_done >= 4:
        return "说到做到的一周"
    if n_people >= 8:
        return "见了很多人的一周"
    if n_days and n_panels / n_days >= 7:
        return "满满当当的一周"
    if sum(bright) * 2 > len(kinds):
        return "心情不错的一周"
    return "平平稳稳的一周"


def week_tag_for(stories: list[dict[str, Any]], first: bool = False, over: bool = False) -> str:
    """`week_tag` for the recorded days of one week, oldest first. The album, the look-back, the play page and
    the phone all call this (through `week.tag_of`), so they say the same thing about the same week."""
    people: set[str] = set()
    decisions: set[str] = set()
    done: set[str] = set()
    for s in stories:
        people.update(str(p["name"]) for p in (s.get("people") or []) if isinstance(p, dict) and p.get("name"))
        decisions.update(_texts(s.get("decisions")))
        done.update(_texts(s.get("done_todos")))
    return week_tag([str(s.get("mood") or "") for s in stories], len(stories),
                    sum(len(s.get("panels") or []) for s in stories), len(people), len(decisions), len(done),
                    first=first, over=over)


def build_week_deck(
    stories: dict[str, dict[str, Any]],
    key: str,
    pack: Pack,
    default_pack: Pack,
    assets_base: str | None,
    open_todos: list[dict[str, Any]] | None = None,
    tag: str = "",
) -> dict[str, Any]:
    """`stories`: the recorded days of this week (date -> story data). `open_todos`: only for the current week.
    `tag`: the week's one-line verdict (`week.tag_of`); worked out from these days alone when it is not given."""
    from daily_pilot.story.render import _img
    from daily_pilot.story.week import WD, range_cn, week_monday

    monday = week_monday(key) or date.today()
    slots: list[dict[str, Any]] = []
    people: dict[str, dict[str, Any]] = {}
    hls: list[dict[str, str]] = []
    decisions: list[str] = []
    done: list[str] = []
    moods: list[str] = []
    n_panels = 0
    earliest: tuple[int, str, str] | None = None
    latest: tuple[int, str, str] | None = None
    busiest: tuple[int, str] = (0, "")
    for i in range(7):
        iso = (monday + timedelta(days=i)).isoformat()
        s = stories.get(iso)
        slot: dict[str, Any] = {"wd": WD[i], "title": "", "mood": "", "thumb": "", "n": 0, "first": "", "last": ""}
        if s:
            panels = s.get("panels") or []
            times = sorted((m, str(p.get("time", ""))) for p in panels if (m := _mins(p.get("time", ""))) is not None)
            slot.update({
                "title": str(s.get("title") or ""),
                "mood": str(s.get("mood") or ""),
                "thumb": _img(pack, panels[0].get("scene", "") if panels else "", assets_base, thumb=True, fallback=default_pack),
                "n": len(panels),
                "first": times[0][1] if times else "",
                "last": times[-1][1] if times else "",
            })
            n_panels += len(panels)
            moods.append(slot["mood"])
            if len(panels) > busiest[0]:
                busiest = (len(panels), WD[i])
            if times:
                if earliest is None or times[0][0] < earliest[0]:
                    earliest = (times[0][0], times[0][1], WD[i])
                if latest is None or times[-1][0] > latest[0]:
                    latest = (times[-1][0], times[-1][1], WD[i])
            hl = clean_text(str(s.get("highlight") or ""))
            if hl:
                hls.append({"text": hl, "wd": WD[i]})
            for t in _texts(s.get("decisions")):
                if t not in decisions:
                    decisions.append(t)
            for t in _texts(s.get("done_todos")):
                if t not in done:
                    done.append(t)
            for p in s.get("people") or []:
                if isinstance(p, dict) and p.get("name"):
                    rec = people.setdefault(str(p["name"]), {"name": str(p["name"]), "initial": p.get("initial", str(p["name"])[:1]), "days": 0})
                    rec["days"] += 1
        slots.append(slot)

    n_days = sum(1 for s in slots if s["n"])
    top_people = sorted(people.values(), key=lambda r: (-r["days"], r["name"]))[:8]
    # three highlights at most, spread over the week rather than the first three
    if len(hls) > 3:
        hls = [hls[0], hls[len(hls) // 2], hls[-1]]
    open_texts = [t for t in (clean_text(str(o.get("text", ""))) for o in (open_todos or [])) if t]
    y, w = key.split("-W")
    return {
        "week_no": int(w),
        "label": f"{y} 年第 {int(w)} 周",
        "range": range_cn(monday),
        "slots": slots,
        "n_days": n_days,
        "n_panels": n_panels,
        "n_people": len(people),
        "n_dec": len(decisions),
        "top_people": top_people,
        "hls": hls,
        "n_done": len(done),
        "done": done[:4],
        "n_open": len(open_texts),
        "open": open_texts[:4],
        "earliest": {"wd": earliest[2], "t": earliest[1]} if earliest else None,
        "latest": {"wd": latest[2], "t": latest[1]} if latest else None,
        "busiest": {"wd": busiest[1], "n": busiest[0]},
        "tag": tag or week_tag_for([st for i in range(7) if (st := stories.get((monday + timedelta(days=i)).isoformat()))]),
    }


def build_play_context(
    kind: str,
    deck: dict[str, Any],
    pack: Pack,
    default_pack: Pack,
    skin: str = "paper",
    assets_base: str | None = None,
    back_href: str = "",
    poster_href: str = "",
) -> dict[str, Any]:
    from daily_pilot.story.render import _img, share_credit
    from daily_pilot.story.week import skin_font as _skin_font

    data = {"kind": kind, kind: deck, "back": back_href, "poster": poster_href, "credit": share_credit()}
    title = f"今日放映 · {deck.get('date_cn', '')}" if kind == "day" else f"一周放映 · 第 {deck.get('week_no', '')} 周"
    return {
        "skin": skin,
        "page_title": title,
        "hud_title": title,
        "avatar_img": _img(pack, "avatar", assets_base, thumb=True, fallback=default_pack),
        "back_href": back_href,
        "skin_font": _skin_font(pack, assets_base),
        # inside <script type="application/json">: only "</" could end the element early
        "data_json": json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/"),
        "css": (PLAY_TEMPLATE_DIR / "style.css").read_text(encoding="utf-8"),
        "js": (PLAY_TEMPLATE_DIR / "script.js").read_text(encoding="utf-8"),
        "version": __version__,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
    }


def render_play_html(ctx: dict[str, Any]) -> str:
    return mustache.render((PLAY_TEMPLATE_DIR / "page.html").read_text(encoding="utf-8"), ctx)
