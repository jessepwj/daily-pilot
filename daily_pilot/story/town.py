"""The pixel town ("像素小镇"): one day replayed on a map.

A look can ask for more than pictures. The `town` pack carries a small town (the same map by day and by
night), where its streets are, and where each kind of scene happens. This module turns a day's story into
what the page's little engine plays: a list of stops (which place, who is there, what gets said) and a pixel
look for every person, the same every day.

Nothing here draws: `themes/pixel/script.js` does. No AI call, no network, nothing per day to write.

    <pack>/town/town.json    size, walkable cells, places, scene -> place rules   (see docs/story-themes.md)
    <pack>/town/day.png      the map in daylight
    <pack>/town/night.png    the very same map at night (pixel-aligned: the page fades between the two)
"""

from __future__ import annotations

import hashlib
import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from daily_pilot.config import load_config
from daily_pilot.story.model import AVATAR_COLORS
from daily_pilot.story.packs import Pack, _file_data_uri

TOWN_DIR = "town"
ME = ("", "我", "你", "自己", "本人")

HAIRS = ("#2f2430", "#4a3a2a", "#7a4a2a", "#1f1f2e", "#5a3825", "#8a5a3a")
SKINS = ("#f6d2b0", "#f4c9a0", "#eec4a0", "#e0a878")
PANTS = ("#3d5a80", "#5b4b8a", "#457b9d", "#2b2d42", "#4a4e69", "#354f52")
CAPS = ("#ef476f", "#3a86ff", "#06d6a0", "#ffb703")
GRAY_HAIR = "#c9c9d2"
DEFAULT_PLAYER = {"hair": "#4a3a2a", "skin": "#f4c9a0", "top": "#f4f1e8", "pants": "#3d5a80", "scarf": "#2ec4b6", "style": "short"}
STYLES = ("short", "long", "bun", "cap", "thin")

_KID = ("孩子", "宝宝", "儿子", "女儿", "娃", "小朋友", "闺女", "宝贝", "小孩")
_ELDER = ("奶奶", "爷爷", "外公", "外婆", "姥姥", "姥爷", "老爷子", "老太太")
_FEMALE = ("妈", "姐", "妹", "姨", "婶", "姑", "嫂", "奶", "婆", "女士", "小姐", "太太", "老婆", "媳妇", "女儿", "闺女", "夫人")
_MALE = ("爸", "哥", "弟", "叔", "伯", "舅", "爷", "先生", "老公", "儿子", "师傅")
_FAMILY = ("孩子", "宝宝", "女儿", "儿子", "妈妈", "爸爸", "老婆", "老公", "爱人", "爷爷", "奶奶", "外公", "外婆", "姥姥", "姥爷")
_ROLES = ("同事", "朋友", "同学", "客户", "老板", "领导", "医生", "老师", "邻居", "师傅")


@lru_cache(maxsize=8)
def _read_town(path: str, mtime: float) -> dict[str, Any] | None:
    try:
        town = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    ok = isinstance(town, dict) and isinstance(town.get("places"), dict) and town.get("walk") and town.get("home") in town["places"]
    return town if ok else None


def load_town(pack: Pack) -> dict[str, Any] | None:
    """The pack's town, or None when this pack has no map (most do not)."""
    f = pack.root / TOWN_DIR / "town.json"
    if not f.is_file() or not (pack.root / TOWN_DIR / "day.png").is_file():
        return None
    return _read_town(str(f), f.stat().st_mtime)


def _mins(hhmm: Any) -> int | None:
    try:
        h, m = str(hhmm).strip().split(":")[:2]
        return max(0, min(24 * 60 - 1, int(h) * 60 + int(m)))
    except (ValueError, AttributeError):
        return None


def fill_minutes(panels: list[dict[str, Any]]) -> list[int]:
    """A clock time for every stop: the ones the day gave, the rest spread between their neighbours.
    Never runs backwards; a stop just after midnight counts as 24:xx."""
    raw = [_mins(p.get("time", "")) for p in panels]
    n = len(raw)
    known = [(i, m) for i, m in enumerate(raw) if m is not None]
    if not known:
        return [round(9 * 60 + (12 * 60) * (i / (n - 1) if n > 1 else 0.25)) for i in range(n)]
    out: list[int] = [0] * n
    fixed: list[tuple[int, int]] = []
    last = None
    for i, m in known:
        if last is not None and m < last - 6 * 60:
            m += 24 * 60          # 00:40 after 23:10 is the same night, not the morning before
        m = max(m, last or 0)
        fixed.append((i, m))
        last = m
    for i, m in fixed:
        out[i] = m
    first_i, first_m = fixed[0]
    for i in range(first_i - 1, -1, -1):
        out[i] = max(5 * 60, out[i + 1] - 45)
    last_i, last_m = fixed[-1]
    for i in range(last_i + 1, n):
        out[i] = out[i - 1] + 45
    for (a, ma), (b, mb) in zip(fixed, fixed[1:]):
        for i in range(a + 1, b):
            out[i] = round(ma + (mb - ma) * (i - a) / (b - a))
    return out


_LATER = ("明天", "后天", "下周", "下个月", "周末", "以后", "改天", "回头", "打算", "准备", "约了", "约好", "答应", "想去", "要去", "计划", "提醒", "记得")
_CLAUSE = __import__("re").compile(r"[，。；！？、,.;!?\n]")
_EVENING = ("晚上", "睡前", "夜里", "深夜", "半夜")
_BEDTIME = ("睡前", "临睡", "睡觉前", "入睡前")      # nobody goes to bed at the office: these mean home
_VIA = (("视频", "视频里"), ("电话", "电话里"), ("来电", "电话里"), ("打来", "电话里"), ("微信", "微信里"), ("语音", "微信里"),
        ("消息", "微信里"), ("群里", "微信里"), ("发来", "微信里"), ("邮件", "邮件里"))
_SCENE_VIA = {"phone_call": "电话里", "chat": "微信里", "video_call": "视频里"}


def _via(clause: str) -> str:
    return next((label for word, label in _VIA if word in clause), "")


def _there(name: str, caption: str) -> bool:
    """Is this person standing there, or only on the phone? ("姥姥打来视频" -> on the phone.)"""
    clauses = [c for c in _CLAUSE.split(caption) if name in c]
    return not clauses or not all(_via(c) for c in clauses)


def _hint(town: dict[str, Any], text: str) -> str:
    """A place the text itself names ("在公园走了一圈" -> the park). Clauses about later ("周末去车站接她") do not count."""
    for clause in _CLAUSE.split(text):
        if not clause or any(w in clause for w in _LATER):
            continue
        for word, place in town.get("hints", []):
            if word and word in clause and place in town["places"]:
                return place
    return ""


def pick_place(
    town: dict[str, Any], scene: str, text: str, cur: str, mins: int | None, weekend: bool = False, base: str = "", evening: bool = False
) -> str:
    """Where on the map this moment happens.

    Three kinds of scene rule (`scenes` in town.json):
      {"place": X}              it is that place (a word in the text may narrow it: the park's playground)
      {"go": X}                 the person goes somewhere for it: a place named in the text, else X
      {"flex": X, "stay": [..]} it happens wherever they already are when that is a sensible spot (`stay`, default the
                                town's `anchors`), else back where they were based (the office after lunch), else at X.
                                `"firm": true` skips the "based" step: a meeting is at the office even if the morning was at home.
      {"flex": ""}              anywhere: they stay put
    Late in the day (after nine, or the text says 晚上/夜里) nobody is left standing in the park: unless they are somewhere
    people do stay late (`late_ok`), it is home. "睡前" is home wherever they were.
    `cur` is where they are now, `base` the last place they settled in since their last journey.
    """
    places = town["places"]
    home = town.get("home", "home")
    spec = town.get("scenes", {}).get(scene) or {"flex": ""}
    clock = None if mins is None else mins % (24 * 60)

    def known(p: str) -> str:
        return p if p in places else ""

    def by_time() -> str:
        if clock is not None and not weekend and 9 * 60 <= clock < 18 * 60 + 30 and "office" in places:
            return "office"
        return home

    if "place" in spec:
        fixed = known(spec["place"]) or home
        hinted = _hint(town, text)
        return hinted if hinted and town.get("within", {}).get(hinted) == fixed else fixed
    if "go" in spec:
        return _hint(town, text) or known(spec["go"]) or home
    default, stay = spec.get("flex", ""), spec.get("stay")
    if any(w in text for w in _BEDTIME):
        return home
    late = evening or (clock is not None and not (7 * 60 <= clock < 21 * 60))
    out_late = late and cur not in town.get("late_ok", [home])      # still in the park at bedtime: not likely
    hinted = _hint(town, text)
    if not default and stay is None:
        if hinted == home:
            return home               # "到家已经十一点多" settles it even for things that can happen anywhere
        if cur and not out_late:
            return cur
        return home if late else by_time()
    if hinted:
        return hinted
    allowed = stay if stay is not None else town.get("anchors", [])
    if cur and cur in allowed and not out_late:
        return cur
    if spec.get("firm"):
        return known(default) or home
    if base and base in allowed:
        return base
    if late:
        return home
    if default == "office" and by_time() != "office":
        return home               # "at the computer" on a Sunday is the desk at home
    return known(default) or by_time()


def plan_stops(story: dict[str, Any], town: dict[str, Any]) -> list[dict[str, Any]]:
    """One stop per panel: where, when, who stands there, and the lines of dialogue in order."""
    panels = story.get("panels") or []
    names = [str(p.get("name", "")) for p in story.get("people") or [] if p.get("name")]
    weekend = str(story.get("weekday", "")) in ("星期六", "星期日")
    minutes = fill_minutes(panels)
    scenes = town.get("scenes", {})
    places = town["places"]
    cur = base = ""
    stops: list[dict[str, Any]] = []
    for p, mins in zip(panels, minutes):
        scene = str(p.get("scene", ""))
        spec = scenes.get(scene, {})
        caption, say, who = str(p.get("caption", "")), str(p.get("say", "")), str(p.get("who", ""))
        place = pick_place(town, scene, caption, cur, mins, weekend, base, any(w in caption for w in _EVENING))
        cur = place
        if scene in town.get("travel", []):
            base = ""             # a journey: wherever they were based before, they have left it
        elif place in town.get("anchors", []):
            base = place
        mentioned = [n for n in names if n in caption or n in say]
        speaker = "" if who in ME else who
        if speaker and speaker not in mentioned:
            mentioned.append(speaker)
        if spec.get("meet"):
            # family the day did not list by name still belongs in the picture ("带孩子去公园"); a plain "同事" only when nobody is named
            more = [w for w in _FAMILY if w in caption and not any(w in n for n in mentioned)]
            if not mentioned and not more:
                more = [w for w in _ROLES if w in caption][:1]
            mentioned += more
        here = [n for n in mentioned if _there(n, caption)][:4] if spec.get("meet") else []
        lines: list[dict[str, Any]] = [{"who": "", "text": caption}]
        if say:
            line: dict[str, Any] = {"who": speaker, "me": not speaker, "text": say}
            if speaker and speaker not in here:      # heard, not seen: say how (on the phone, in a chat)
                line["via"] = _SCENE_VIA.get(scene) or next((_via(c) for c in _CLAUSE.split(caption) if speaker in c and _via(c)), "")
            lines.append(line)
        stops.append({
            "n": p.get("n", len(stops) + 1),
            "time": str(p.get("time", "")),
            "mins": mins,
            "scene": scene,
            "place": place,
            "place_name": str(places.get(place, {}).get("name", "")),
            "emote": str(spec.get("emote", "")),
            "fx": str(spec.get("fx", "")),
            "npcs": here,
            "lines": lines,
        })
    return stops


def look_for(name: str, color: str = "") -> dict[str, Any]:
    """A pixel person for a name: always the same for the same name, and a fair guess from what they are called
    (妈妈 gets long hair, 爷爷 grey hair, 孩子 is small). The shirt is the colour of their round avatar elsewhere."""
    h = int(hashlib.sha1(name.encode("utf-8")).hexdigest()[:8], 16)
    kid = any(k in name for k in _KID)
    elder = any(k in name for k in _ELDER)
    female = any(k in name for k in _FEMALE)
    male = any(k in name for k in _MALE) and not female
    if kid:
        style = "bun" if ("女" in name or "闺" in name) else "short"
    elif elder:
        style = "bun" if female else "thin"
    elif female:
        style = ("long", "bun", "long")[h % 3]
    elif male:
        style = ("short", "short", "cap")[h % 3]
    else:
        style = ("short", "long", "short", "bun", "cap")[h % 5]
    look: dict[str, Any] = {
        "hair": GRAY_HAIR if elder else HAIRS[(h >> 3) % len(HAIRS)],
        "skin": SKINS[(h >> 7) % len(SKINS)],
        "top": color or AVATAR_COLORS[(h >> 23) % len(AVATAR_COLORS)],
        "pants": PANTS[(h >> 11) % len(PANTS)],
        "style": style,
    }
    if (elder and not female) or (not kid and (h >> 15) % 4 == 0):
        look["glasses"] = True
    if kid:
        look["kid"] = True
    if style == "cap":
        look["cap"] = CAPS[(h >> 19) % len(CAPS)]
    return look


def _hex(value: Any) -> str:
    s = str(value or "").strip()
    return s if len(s) == 7 and s[0] == "#" and all(c in "0123456789abcdefABCDEF" for c in s[1:]) else ""


def player_look() -> dict[str, Any]:
    """The user's own pixel person: `story.avatar` in the config (their AI sets it once, from what it knows of
    them: hair, glasses, a favourite colour), on top of a plain default."""
    look = dict(DEFAULT_PLAYER)
    custom = load_config().get("story", {}).get("avatar")
    if isinstance(custom, dict):
        for key in ("hair", "skin", "top", "pants", "scarf", "cap"):
            if _hex(custom.get(key)):
                look[key] = _hex(custom.get(key))
        if custom.get("scarf") in ("", False, None) and "scarf" in custom:
            look.pop("scarf", None)
        if custom.get("style") in STYLES:
            look["style"] = custom["style"]
        if custom.get("glasses"):
            look["glasses"] = True
    return look


def _asset(pack: Pack, name: str, assets_base: str | None) -> str:
    f = pack.root / TOWN_DIR / name
    if not f.is_file():
        return ""
    return _file_data_uri(str(f)) if assets_base is None else f"{assets_base}/{TOWN_DIR}/{name}"


def town_context(story: dict[str, Any], pack: Pack, assets_base: str | None) -> dict[str, Any]:
    """What a town look gets on top of the usual: `has_town`, `town_json` (everything the engine plays, to be put
    in a `<script type="application/json">`), the map pictures, and the place of every panel."""
    town = load_town(pack)
    if not town:
        return {"has_town": False}
    stops = plan_stops(story, town)
    cast: dict[str, dict[str, Any]] = {}
    colors = {str(p.get("name", "")): str(p.get("color", "")) for p in story.get("people") or []}
    for s in stops:
        for name in s["npcs"] + [ln["who"] for ln in s["lines"] if ln.get("who")]:
            if name and name not in cast:
                cast[name] = look_for(name, colors.get(name, ""))
    data = {
        "town": {
            **{k: town[k] for k in ("w", "h", "cell", "home", "places", "walk") if k in town},
            "day": _asset(pack, "day.png", assets_base),
            "night": _asset(pack, "night.png", assets_base),
        },
        "day": {k: story.get(k, "") for k in ("date", "date_cn", "weekday", "title", "mood", "highlight", "closing")},
        "narrator": pack.protagonist or "小航",
        "player": player_look(),
        "cast": cast,
        "stops": stops,
        "result": {
            "stats": story.get("stats") or [],
            "done": len(story.get("done_todos") or []),
            "todos": len(story.get("todos") or []) + len(story.get("carry_todos") or []),
            "places": len({s["place"] for s in stops if s["place"] != "road"}),
        },
    }
    return {
        "has_town": True,
        "town_json": json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/"),
        "town_day_img": data["town"]["day"],
        "town_night_img": data["town"]["night"],
        "town_font": _asset(pack, "pixel.woff2", assets_base),
        "town_places": {s["n"]: s["place_name"] for s in stops},
    }
