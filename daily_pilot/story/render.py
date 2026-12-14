"""Render the daily comic ("连环画") from story data + an art pack + a theme.

Output lives next to the Obsidian vault pages:

    <vault>/story/index.html                 album of every day (the "画册")
    <vault>/story/<date>.html                today's comic in the default theme
    <vault>/story/<theme>/<date>.html        the same day in every other theme (one tap to switch)
    <vault>/story/assets/<pack>/...          shared pictures (copied once)
    <vault>/story/data/<date>.json           normalized story data, so pages can be re-rendered

Themes are plain HTML + CSS (see `daily_pilot/story/mustache.py` for the tiny template syntax).
Rendering never needs an image model or network access.
"""

from __future__ import annotations

import html
import json
import re
import shutil
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from daily_pilot import __version__
from daily_pilot.config import home_dir, load_config
from daily_pilot.story import mustache
from daily_pilot.story.model import build_story, date_labels
from daily_pilot.story.moods import is_hard
from daily_pilot.story import town as _town
from daily_pilot.story.packs import Pack, load_pack

BUILTIN_THEMES_DIR = Path(__file__).resolve().parent / "themes"
DEFAULT_THEME = "comic"
PRO_THEME = "tech"
ALBUM_TEMPLATE_DIR = BUILTIN_THEMES_DIR / "_album"
TILTS = ("tilt-a", "tilt-b", "tilt-c", "tilt-d")
NOTE_COLORS = ("note-yellow", "note-pink", "note-teal", "note-green")


# ---------------------------------------------------------------------------------------
# Themes
# ---------------------------------------------------------------------------------------
def user_themes_dir() -> Path:
    return home_dir() / "story_themes"


def _theme_dirs() -> list[Path]:
    dirs: list[Path] = []
    for base in (user_themes_dir(), BUILTIN_THEMES_DIR):
        if base.is_dir():
            dirs += sorted(d for d in base.iterdir() if not d.name.startswith("_") and (d / "page.html").is_file())
    return dirs


def list_themes() -> list[dict[str, Any]]:
    out, seen = [], set()
    for d in _theme_dirs():
        meta: dict[str, Any] = {}
        try:
            meta = json.loads((d / "theme.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        tid = str(meta.get("id") or d.name)
        if tid in seen:
            continue
        seen.add(tid)
        out.append({
            "id": tid,
            "name": str(meta.get("name") or tid),
            "description": str(meta.get("description") or ""),
            "suits": str(meta.get("suits") or ""),
            "audience": str(meta.get("audience") or "simple"),
            "taste": str(meta.get("taste") or "cute"),
            "pack": str(meta.get("pack") or ""),
            "reveal": str(meta.get("reveal") or ""),
            "order": int(meta.get("order", 100)),
            "path": str(d),
        })
    out.sort(key=lambda t: (t["order"], t["id"]))
    return out


def _theme_path(theme_id: str) -> Path:
    for t in list_themes():
        if t["id"] == theme_id:
            return Path(t["path"])
    raise FileNotFoundError(f"找不到连环画样式：{theme_id}（可用：{', '.join(t['id'] for t in list_themes())}）")


AUTO = "auto"
_CALM_SCENES = {"family", "park", "morning", "sleep", "coffee", "cook", "chores", "relax", "quiet", "rain", "study", "meal", "walk", "think"}
_OUTING_SCENES = {"travel", "celebrate", "dinner_out", "group", "toast", "flight", "train", "shopping", "exercise", "bike", "drive"}
_CUTE_SCENES = {"kid", "pet", "family", "celebrate", "good_news", "help", "group", "cook"}
_HEAVY_SCENES = {"overtime", "stuck", "bad_news", "argue", "doctor", "rain", "wait"}


def configured_theme() -> str:
    """`auto` (default: decide per day) or a theme id the user fixed with `story theme <id>`."""
    wanted = str(load_config().get("story", {}).get("theme") or AUTO).strip() or AUTO
    if wanted == AUTO:
        return AUTO
    return wanted if wanted in [t["id"] for t in list_themes()] else AUTO


TASTES = ("auto", "cute", "clean", "scifi", "pixel")
FAMILIES = TASTES[1:]


def choose_theme(story: dict[str, Any], audience: str = "simple", taste: str = "auto") -> str:
    """Pick a look from the day itself when neither the user nor the organizer chose one.

    `taste` is the family of looks this person likes (`story.taste` in the config, set once by their AI):
    `cute` (the default: warm, hand-drawn), `clean` (grown-up, no mascot antics), `scifi` (dark, glowing,
    animated) or `pixel` (the day replayed in a little pixel town). Within the family the day's content decides.

    The organizer (the user's AI) knows the day and the person best, so its `story.theme` wins over this.
    These rules are the fallback: each asks "what kind of day was it?", and the comic is the answer
    whenever the day is not clearly something else. Rules only name themes that are installed.
    """
    ids = [t["id"] for t in list_themes()]

    def first(*names: str) -> str:
        for n in names:
            if n in ids:
                return n
        return ids[0] if ids else DEFAULT_THEME

    if audience == "pro":
        return first(PRO_THEME, DEFAULT_THEME)
    panels = story.get("panels", [])
    scenes = [p.get("scene", "") for p in panels]
    n = len(scenes) or 1
    share = lambda group: sum(sc in group for sc in scenes) / n  # noqa: E731
    says = sum(1 for p in panels if p.get("say"))
    mood = str(story.get("mood") or "")

    quiet = bool(story.get("quiet_day")) or len(panels) <= 1
    heavy = is_hard(mood) or share(_HEAVY_SCENES) >= 0.5  # "不开心" counts, "不累" does not
    outing = share(_OUTING_SCENES) >= 0.5
    busy = len(panels) >= 7 or len(story.get("people", [])) >= 3

    if taste == "pixel":
        # one look so far: the town itself changes with the day (where you went, who was there, how late it got)
        return first("pixel", DEFAULT_THEME)
    if taste == "scifi":
        # one lone star in a big sky; a tired or gentle day under slow northern lights;
        # a day full of people and threads as a living network; otherwise the assistant's briefing
        if quiet:
            return first("starmap", "aurora", "jarvis", DEFAULT_THEME)
        if heavy or share(_CALM_SCENES) >= 0.6:
            return first("aurora", "starmap", "jarvis", DEFAULT_THEME)
        if busy:
            return first("neural", "jarvis", DEFAULT_THEME)
        return first("jarvis", "neural", DEFAULT_THEME)
    if taste == "clean":
        if quiet:
            return first("minimal", "picturebook", DEFAULT_THEME)
        if heavy:
            return first("film", "minimal", DEFAULT_THEME)
        if outing:
            return first("journal", "minimal", DEFAULT_THEME)
        if busy or len(story.get("decisions", [])) >= 3:
            return first("newspaper", "minimal", DEFAULT_THEME)
        return first("minimal", "newspaper", DEFAULT_THEME)

    # "cute" asked for by name stays inside the cute looks; nobody chose ("auto"): the calmer clean looks join in
    strict = taste == "cute"
    # almost nothing happened: one quiet picture reads best as a page from a picture book
    if quiet:
        return first("picturebook", DEFAULT_THEME) if strict else first("picturebook", "minimal", DEFAULT_THEME)
    # a hard or heavy day is not played for laughs: dim the lights (or, staying cute, the gentlest of the cute looks)
    if heavy:
        return first("picturebook", DEFAULT_THEME) if strict else first("film", DEFAULT_THEME)
    # out and about: tickets, snapshots, lots of small stops
    if outing:
        return first("journal", DEFAULT_THEME)
    # kids, pets, family and plenty of things people actually said
    if share(_CUTE_SCENES) >= 0.5 and says >= 2:
        return first("kawaii", "picturebook", DEFAULT_THEME)
    # a slow, gentle day
    if share(_CALM_SCENES) >= 0.6:
        return first("picturebook", DEFAULT_THEME)
    # a lot got decided with a lot of people: front page, scan the headlines
    if not strict and (len(panels) >= 9 or (len(story.get("decisions", [])) >= 3 and len(story.get("people", [])) >= 4)):
        return first("newspaper", DEFAULT_THEME)
    # two or three small notes and nobody else in them
    if len(panels) <= 3 and not story.get("people") and not says:
        return first("picturebook", DEFAULT_THEME) if strict else first("minimal", DEFAULT_THEME)
    return first(DEFAULT_THEME)


def theme_for_day(story: dict[str, Any]) -> str:
    cfg = load_config().get("story", {})
    ids = [t["id"] for t in list_themes()]
    wanted = str(story.get("theme") or "").strip()
    if story.get("theme_pinned") and wanted in ids:
        return wanted  # drawn with an explicit look (the sample week does this): it stays with the day
    fixed = configured_theme()
    if fixed != AUTO:
        return fixed
    if wanted in ids:
        return wanted
    taste = _taste_override or str(cfg.get("taste") or "auto")
    return choose_theme(story, str(cfg.get("audience") or "simple"), taste if taste in TASTES else "auto")


_taste_override: str | None = None


@contextmanager
def use_taste(taste: str | None):
    """Pretend the person's taste is `taste` for a while (the demo shows a whole week in one family)."""
    global _taste_override
    before = _taste_override
    _taste_override = taste if taste in FAMILIES else None
    try:
        yield
    finally:
        _taste_override = before


def taste_now() -> str:
    """The family of looks this person lives in (cute / clean / scifi / pixel), for the pages that are not one day:
    the album, the weekly look-back, the phone app's own skin.

    Stable on purpose: it follows what was chosen (a taste, or one fixed look), never a single day's automatic
    pick, so those pages do not change clothes from one day to the next.
    """
    if _taste_override:
        return _taste_override
    cfg = load_config().get("story", {})
    taste = str(cfg.get("taste") or AUTO)
    if taste in FAMILIES:
        return taste
    fixed = configured_theme()
    if fixed != AUTO:
        family = next((str(t.get("taste") or "") for t in list_themes() if t["id"] == fixed), "")
        if family in FAMILIES:
            return family
    return "clean" if str(cfg.get("audience") or "simple") == "pro" else "cute"


def current_theme() -> str:
    """What the status command reports: the fixed theme, or `auto`."""
    return configured_theme()


# ---------------------------------------------------------------------------------------
# Layout hints shared by every theme
# ---------------------------------------------------------------------------------------
def panel_sizes(n: int) -> list[str]:
    """Wide opener, then pairs: wide / half half / wide / half half ... never a lonely half."""
    sizes = [("wide" if i % 3 == 0 else "half") for i in range(n)]
    if n % 3 == 2:
        sizes[-1] = "wide"
    return sizes


def _is_dense(panel: dict[str, Any]) -> bool:
    """Too much to read in a half-width cell on a phone."""
    cap = len(panel.get("caption") or "")
    return cap > 45 or (bool(panel.get("say")) and cap > 30)


def dense_pairs(panels: list[dict[str, Any]], sizes: list[str]) -> list[bool]:
    """For each panel: is it part of a side-by-side pair in which at least one side is text-heavy?"""
    flags = [False] * len(panels)
    i = 0
    while i < len(panels):
        if sizes[i] == "half" and i + 1 < len(panels) and sizes[i + 1] == "half":
            if _is_dense(panels[i]) or _is_dense(panels[i + 1]):
                flags[i] = flags[i + 1] = True
            i += 2
        else:
            i += 1
    return flags


_NUM_GROUP = re.compile(r"(\d[\d,.:：]*\s?[%％\u4e00-\u9fff]?)")


def nowrap_numbers_html(text: str) -> str:
    """Escaped HTML in which a number and its unit ("3200 块", "12月") never break across lines."""
    out = []
    for piece in _NUM_GROUP.split(text or ""):
        if not piece:
            continue
        if _NUM_GROUP.fullmatch(piece):
            out.append(f'<span class="nb" style="white-space:nowrap">{html.escape(piece)}</span>')
        else:
            out.append(html.escape(piece))
    return "".join(out)


def no_orphan_html(text: str, keep: int = 4) -> str:
    """Escaped HTML whose last `keep` characters stay together, so a paragraph never ends on a lonely
    word or two ("…下周二下午 / 三点。"). Numbers keep their units as in `nowrap_numbers_html`."""
    text = text or ""
    if len(text) < keep * 2 + 2:
        return nowrap_numbers_html(text)
    cut = len(text) - keep
    while cut > 0 and (text[cut - 1].isascii() and text[cut - 1].isalnum()) and (text[cut].isascii() and text[cut].isalnum()):
        cut -= 1  # never split inside a number or a Latin word
    if cut <= 0:
        return nowrap_numbers_html(text)
    return nowrap_numbers_html(text[:cut]) + f'<span class="tail" style="white-space:nowrap">{html.escape(text[cut:])}</span>'


_CLAUSE = re.compile(r"([^，。！？；：、,.!?;:]+[，。！？；：、,.!?;:]*)")


def phrases_html(text: str, max_len: int = 12) -> str:
    """Escaped HTML in which short clauses stay on one line, so a centred sentence breaks at its commas."""
    out = []
    for piece in _CLAUSE.findall(text or "") or [text or ""]:
        esc = html.escape(piece)
        out.append(f'<span class="ph" style="white-space:nowrap">{esc}</span>' if len(piece.strip()) <= max_len else esc)
    return "".join(out)


def _minutes(hhmm: str) -> int | None:
    try:
        h, m = hhmm.strip().split(":")[:2]
        return max(0, min(24 * 60 - 1, int(h) * 60 + int(m)))
    except (ValueError, AttributeError):
        return None


def pack_for_theme(theme_id: str, default_pack: Pack) -> Pack:
    """A look may bring its own pictures (`"pack": "holo"` in theme.json): a hologram look should not
    show a cartoon cat. Falls back to the user's pack when that pack is not installed."""
    wanted = next((t.get("pack") for t in list_themes() if t["id"] == theme_id), "") or ""
    if not wanted or wanted == default_pack.id:
        return default_pack
    try:
        found = load_pack(wanted)
    except FileNotFoundError:
        return default_pack
    return found if found.id == wanted else default_pack


def _swap_pack_base(assets_base: str | None, pack_id: str) -> str | None:
    """`../assets/<other>` -> `../assets/<pack_id>`; None (embed as data URI) stays None."""
    if assets_base is None:
        return None
    head = assets_base.rsplit("/", 1)[0] if "/" in assets_base else ""
    return f"{head}/{pack_id}" if head else pack_id


def _img(pack: Pack, key: str, assets_base: str | None, thumb: bool = False, fallback: Pack | None = None) -> str:
    if key and pack.image_path(key, thumb=thumb) is None and fallback is not None:
        # this look's own pack has no such picture: borrow it from the user's pack rather than show a hole
        return _img(fallback, key, _swap_pack_base(assets_base, fallback.id), thumb)
    if not key or pack.image_path(key, thumb=thumb) is None:
        return ""
    if assets_base is None:
        return pack.data_uri(key, thumb=thumb)
    p = pack.image_path(key, thumb=thumb)
    rel = f"thumbs/{p.name}" if (thumb and p.parent.name == "thumbs") else p.name
    return f"{assets_base}/{rel}"


def build_context(
    story: dict[str, Any],
    pack: Pack,
    theme_id: str,
    assets_base: str | None,
    nav: dict[str, Any] | None = None,
    fallback: Pack | None = None,
) -> dict[str, Any]:
    """Everything a theme template may use. `assets_base=None` embeds pictures as data URIs.
    `fallback` is the pack to borrow a picture from when `pack` (the look's own) lacks a scene."""
    # today's new to-dos first, then (at most three) older promises that are still open, marked with their date
    todo_rows = [{"text": t, "carried": False} for t in story["todos"]]
    for c in story.get("carry_todos") or []:
        since = date_labels(c["since"])["date_cn"] if c.get("since") else ""
        todo_rows.append({"text": f"{c['text']}（{since}记的，还没做）" if since else c["text"], "carried": True})
    done_rows = [{"text": t, "n": i + 1} for i, t in enumerate(story.get("done_todos") or [])]
    panels = []
    sizes = panel_sizes(len(story["panels"]))
    dense = dense_pairs(story["panels"], sizes)
    for i, p in enumerate(story["panels"]):
        mins = _minutes(p.get("time", ""))
        panels.append({
            **p,
            "has_time": mins is not None,
            "day_pct": round(mins / (24 * 60) * 100, 2) if mins is not None else "",
            "img": _img(pack, p["scene"], assets_base, fallback=fallback),
            "thumb": _img(pack, p["scene"], assets_base, thumb=True, fallback=fallback),
            "focus": (pack if pack.has(p["scene"]) or fallback is None else fallback).focus(p["scene"]),
            "img_pack": (pack if pack.has(p["scene"]) or fallback is None else fallback).id,
            "size": sizes[i],
            "is_wide": sizes[i] == "wide",
            "dense": _is_dense(p),
            "dense_pair": dense[i],
            "side": "left" if i % 2 == 0 else "right",
            "tilt": TILTS[i % len(TILTS)],
            "is_first": i == 0,
            "is_last": i == len(story["panels"]) - 1,
            "speaker": p.get("who") or "",
            "caption_html": no_orphan_html(p.get("caption", "")),
            "say_html": no_orphan_html(p.get("say", ""), keep=5) if p.get("say") else "",
        })
    themes = [
        {"id": t["id"], "name": t["name"], "taste": str(t.get("taste") or "cute"), "active": t["id"] == theme_id, "href": (nav or {}).get("theme_hrefs", {}).get(t["id"], "")}
        for t in list_themes()
    ]
    # 固定顺序按口味分组排列，不再因切换样式而每次重排打乱肌肉记忆
    _fam_rank = {f: i for i, f in enumerate(("scifi", "cute", "clean", "pixel"))}
    themes.sort(key=lambda t: (_fam_rank.get(t["taste"], 99),))
    if (nav or {}).get("gallery_href"):
        themes.append({"id": "", "name": "全部画法 ›", "taste": "", "active": False, "href": nav["gallery_href"]})
    timed = [p for p in panels if p["has_time"]]
    ctx: dict[str, Any] = {
        **{k: v for k, v in story.items() if k != "panels"},
        "panels": panels,
        "panel_count": len(panels),
        "title_html": nowrap_numbers_html(story.get("title", "")),
        "closing_html": phrases_html(story.get("closing", "")),
        "highlight_html": phrases_html(story.get("highlight", "")),
        "todo_count": len(todo_rows),
        "done": done_rows,
        "has_done": bool(done_rows),
        "done_count": len(done_rows),
        "decision_count": len(story["decisions"]),
        "people_count": len(story["people"]),
        "first_time": timed[0]["time"] if timed else "",
        "last_time": timed[-1]["time"] if timed else "",
        "time_span": bool(timed) and timed[0]["time"] != timed[-1]["time"],   # false: nothing timed, or a single moment
        "has_timeline": bool(story.get("timeline")),
        "timeline": [{**row, "n": i + 1} for i, row in enumerate(story.get("timeline", []))],
        "todos": [{**row, "n": i + 1, "note_color": NOTE_COLORS[i % len(NOTE_COLORS)], "tilt": TILTS[i % len(TILTS)]} for i, row in enumerate(todo_rows)],
        "decisions": [{"text": t, "n": i + 1} for i, t in enumerate(story["decisions"])],
        "has_todos": bool(todo_rows),
        "has_decisions": bool(story["decisions"]),
        "has_people": bool(story["people"]),
        "has_stats": bool(story["stats"]),
        "protagonist": pack.protagonist,
        "pack_name": pack.name,
        "avatar_img": _img(pack, "avatar", assets_base, thumb=True, fallback=fallback),
        "cover_img": _img(pack, "cover", assets_base, fallback=fallback),
        "highlight_img": _img(pack, "highlight", assets_base, thumb=True, fallback=fallback),
        "todo_img": _img(pack, "todo", assets_base, thumb=True, fallback=fallback),
        "goodnight_img": _img(pack, "goodnight", assets_base, fallback=fallback),
        "goodnight_focus": pack.focus("goodnight"),
        "pack_id": pack.id,
        "themes": themes,
        "has_theme_switch": len([t for t in themes if t["href"]]) > 1,
        "theme_id": theme_id,
        "version": __version__,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
    }
    ctx.update({k: v for k, v in (nav or {}).items() if k != "theme_hrefs"})
    # a pack that carries a town map (the pixel look's): where each panel happens, and everything its engine plays
    town = _town.town_context(story, pack, assets_base)
    where = town.pop("town_places", {})
    for p in panels:
        p["place_name"] = where.get(p["n"], "")
    ctx.update(town)
    return ctx


MOTION_MODES = ("auto", "full", "calm", "off")


def motion_boot(mode: str | None = None) -> str:
    """A tiny script that goes first in <head> and sets <html data-motion="full|calm|off"> before anything paints.

    `auto` (the default) gives `full`, or `calm` when the system asks for reduced motion: slow ambient
    movement stays, but no opening sequence, no flicker, nothing sliding or zooming. `off` is completely still
    (used for exported long pictures; a user can ask for it too). Themes key their animations on this attribute."""
    if mode is None:
        mode = str(load_config().get("story", {}).get("motion", "auto"))
    if mode not in MOTION_MODES:
        mode = "auto"
    return (
        '<script>(function(){var d=document.documentElement,m="' + mode + '";'
        'if(m==="auto"){try{m=matchMedia("(prefers-reduced-motion: reduce)").matches?"calm":"full"}catch(e){m="full"}}'
        'd.setAttribute("data-motion",m)})()</script>'
        '<style>html[data-motion="off"] *,html[data-motion="off"] *::before,html[data-motion="off"] *::after'
        "{animation:none!important;transition:none!important}</style>"
    )


SHARE_CREDIT = "开源免费 · GitHub 搜 daily-pilot"


def share_credit() -> str:
    """One small line on things that leave the device (a long picture, a poster), so whoever sees it can find
    where it came from. `story.share_credit=false` in the config removes it."""
    return "" if load_config().get("story", {}).get("share_credit") is False else SHARE_CREDIT


def with_credit(page: str) -> str:
    """A page that is exported on its own ends with the credit line, whatever the look."""
    credit = share_credit()
    i = page.rfind("</body>")
    if not credit or i < 0:
        return page
    line = ('<p style="margin:0;padding:10px 16px 22px;text-align:center;font-size:12px;line-height:1.5;opacity:.62">'
            f"用 Daily Pilot 画的 · {html.escape(credit)}</p>")
    return page[:i] + line + page[i:]


def with_motion(page: str, mode: str | None = None) -> str:
    i = page.find("<head>")
    return page if i < 0 else page[: i + 6] + motion_boot(mode) + page[i + 6 :]


DARK_THEMES = frozenset({"neural", "jarvis", "aurora", "starmap", "film", "tech", "pixel"})
SHELL_GROUP_ORDER = (("scifi", "科幻"), ("cute", "可爱"), ("clean", "清爽"), ("pixel", "像素"))


def with_shell_nav(
    page: str,
    theme_id: str,
    date_cn: str,
    nav: dict[str, Any],
    plays_itself: bool = False,
) -> str:
    """Inject the unified mobile-first top navigation bar, non-blocking play/poster strip, and fixed-order style sheet."""
    m = re.search(r"<body\b[^>]*>", page, re.IGNORECASE)
    end = page.rfind("</body>")
    if not m or end < 0:
        return page
    tone = "dark" if theme_id in DARK_THEMES else "light"
    album_href = str(nav.get("album_href") or "")
    prev_href = str(nav.get("prev_href") or "")
    next_href = str(nav.get("next_href") or "")
    play_href = str(nav.get("play_href") or "")
    poster_href = str(nav.get("poster_href") or "")
    gallery_href = str(nav.get("gallery_href") or "")
    theme_hrefs = nav.get("theme_hrefs") or {}

    left_html = (
        f'<a class="dp-s-btn dp-s-left" href="{html.escape(album_href, quote=True)}">‹ 画册</a>'
        if album_href else '<span></span>'
    )
    prev_html = (
        f'<a class="dp-s-arrow" href="{html.escape(prev_href, quote=True)}" aria-label="前一天">‹</a>'
        if prev_href else '<span class="dp-s-arrow is-off" aria-hidden="true">‹</span>'
    )
    next_html = (
        f'<a class="dp-s-arrow" href="{html.escape(next_href, quote=True)}" aria-label="后一天">›</a>'
        if next_href else '<span class="dp-s-arrow is-off" aria-hidden="true">›</span>'
    )
    has_styles = len([h for h in theme_hrefs.values() if h]) > 1
    right_html = (
        '<button type="button" class="dp-s-btn dp-s-right" id="dp-open-styles" aria-haspopup="dialog">样式 ▾</button>'
        if has_styles else '<span></span>'
    )

    top_html = (
        f'<nav class="dp-shell-nav" id="dp-shell-nav" data-tone="{tone}" data-theme="{html.escape(theme_id, quote=True)}" aria-label="页面导航">'
        f'{left_html}<div class="dp-s-mid">{prev_html}<span class="dp-s-day">{html.escape(date_cn)}</span>{next_html}</div>{right_html}</nav>'
    )
    acts: list[str] = []
    if play_href:
        p_label = "▶ 故事放映" if plays_itself else "▶ 放映这一天"
        p_aria = "打开故事放映" if plays_itself else "把这一天放映一遍"
        acts.append(
            f'<a class="dp-act-pill is-pri" href="{html.escape(play_href, quote=True)}" '
            f'data-dp-from="{html.escape(theme_id, quote=True)}" aria-label="{p_aria}">{p_label}</a>'
        )
    if poster_href:
        acts.append(
            f'<a class="dp-act-pill" href="{html.escape(poster_href, quote=True)}" '
            f'data-dp-from="{html.escape(theme_id, quote=True)}" aria-label="生成今日海报">今日海报</a>'
        )
    if acts:
        top_html += f'<div class="dp-top-acts" data-tone="{tone}">{"".join(acts)}</div>'

    sheet_html = ""
    if has_styles:
        by_fam: dict[str, list[dict[str, Any]]] = {}
        for t in list_themes():
            href = theme_hrefs.get(t["id"], "")
            if not href:
                continue
            fam = str(t.get("taste") or "cute")
            by_fam.setdefault(fam if fam in TASTE_NAMES else "cute", []).append({
                "id": t["id"], "name": t["name"], "href": href, "active": t["id"] == theme_id,
            })
        groups_html = []
        for fam_key, fam_label in SHELL_GROUP_ORDER:
            items = by_fam.get(fam_key) or []
            if not items:
                continue
            links = "".join(
                f'<a class="dp-sg-item{" is-on" if it["active"] else ""}" href="{html.escape(it["href"], quote=True)}"'
                f'{" aria-current=\"page\"" if it["active"] else ""}>{html.escape(it["name"])}</a>'
                for it in items
            )
            groups_html.append(f'<div class="dp-sg"><div class="dp-sg-t">{fam_label}</div><div class="dp-sg-grid">{links}</div></div>')
        gal_html = (
            f'<a class="dp-gal-link" href="{html.escape(gallery_href, quote=True)}">全部画法对比 ›</a>'
            if gallery_href else ""
        )
        sheet_html = (
            f'<div class="dp-sheet-bg" id="dp-sheet-bg" data-tone="{tone}" aria-hidden="true">'
            '<div class="dp-sheet" role="dialog" aria-label="切换样式">'
            '<div class="dp-sheet-hd"><b>切换样式</b><button type="button" class="dp-sheet-x" id="dp-close-styles" aria-label="关闭">✕</button></div>'
            + "".join(groups_html)
            + f'<div class="dp-sheet-ft"><button type="button" class="dp-pin-btn" id="dp-pin-theme">记住并固定此风格</button>{gal_html}</div>'
            + '</div></div>'
        )

    shell_css = (SHARED_DIR / "shell.css").read_text(encoding="utf-8")
    shell_js = (SHARED_DIR / "shell.js").read_text(encoding="utf-8")
    insert_top = f"<style>{shell_css}</style>{top_html}"
    insert_bot = f"{sheet_html}<script>{shell_js}</script>"
    return page[: m.end()] + insert_top + page[m.end() : end] + insert_bot + page[end:]


def with_play_entry(page: str, href: str, poster_href: str = "") -> str:
    """Kept for backwards compatibility; day pages now use `with_shell_nav` (non-blocking top action strip)."""
    return page


SHARED_DIR = BUILTIN_THEMES_DIR / "_shared"


def with_reveal(page: str, selector: str) -> str:
    """A look that has no script of its own can still come alive: `"reveal": "<selectors>"` in its theme.json
    makes those blocks fade in and rise a little as they scroll into view (full motion only)."""
    i = page.rfind("</body>")
    if i < 0 or not selector.strip():
        return page
    css = (SHARED_DIR / "reveal.css").read_text(encoding="utf-8")
    js = (SHARED_DIR / "reveal.js").read_text(encoding="utf-8")
    return page[:i] + f'<style>{css}</style><script data-sel="{html.escape(selector, quote=True)}">{js}</script>' + page[i:]


def _theme_meta(tdir: Path) -> dict[str, Any]:
    try:
        return json.loads((tdir / "theme.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def render_day_html(
    story: dict[str, Any], pack: Pack, theme_id: str, assets_base: str | None, nav: dict[str, Any] | None = None, motion: str | None = None
) -> str:
    tdir = _theme_path(theme_id)
    own = pack_for_theme(theme_id, pack)
    if own.id != pack.id:
        ctx = build_context(story, own, theme_id, _swap_pack_base(assets_base, own.id), nav, fallback=pack)
    else:
        ctx = build_context(story, pack, theme_id, assets_base, nav)
    ctx["css"] = (tdir / "style.css").read_text(encoding="utf-8") if (tdir / "style.css").is_file() else ""
    ctx["js"] = (tdir / "script.js").read_text(encoding="utf-8") if (tdir / "script.js").is_file() else ""
    page = with_motion(mustache.render((tdir / "page.html").read_text(encoding="utf-8"), ctx), motion)
    meta = _theme_meta(tdir)
    page = with_reveal(page, str(meta.get("reveal") or ""))
    if (nav or {}).get("standalone"):
        return with_credit(page)
    return with_shell_nav(page, theme_id, str(ctx.get("date_cn") or story.get("date") or ""), nav or {}, plays_itself=bool(meta.get("plays_itself")))


# ---------------------------------------------------------------------------------------
# Vault output
# ---------------------------------------------------------------------------------------
def story_dir(root: Path) -> Path:
    return root / "story"


def _data_file(root: Path, day: str) -> Path:
    return story_dir(root) / "data" / f"{day}.json"


def list_days(root: Path) -> list[str]:
    d = story_dir(root) / "data"
    return sorted(p.stem for p in d.glob("????-??-??.json")) if d.is_dir() else []


def load_day(root: Path, day: str) -> dict[str, Any] | None:
    try:
        return json.loads(_data_file(root, day).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


RENDER_STAMP = ".drawn-with"


def _drawn_with(root: Path) -> str:
    try:
        return (story_dir(root) / RENDER_STAMP).read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _mark_drawn(root: Path) -> None:
    try:
        (story_dir(root) / RENDER_STAMP).write_text(__version__ + "\n", encoding="utf-8")
    except OSError:
        pass


def ensure_current(root: Path) -> bool:
    """Pages drawn by another version of this tool are redrawn once with the templates of this one, so a new look
    or a new kind of page (the weekly look-back, play mode, the poster) also reaches the days recorded before it.
    Cheap when nothing changed: one small file is read. True when it redrew."""
    if not list_days(root) or _drawn_with(root) == __version__:
        return False
    try:
        rebuild_all(root)
    except Exception:
        return False
    return True


def sync_assets(root: Path, pack: Pack) -> Path:
    """Copy the pack's pictures into the vault once (again only when the pack version changes)."""
    dest = story_dir(root) / "assets" / pack.id
    stamp = dest / ".pack-version"
    want = f"{pack.manifest.get('version', 1)}:{len(pack.scenes)}"
    if stamp.is_file() and stamp.read_text(encoding="utf-8").strip() == want:
        # Older wheels shipped this pack stamp without its nested map assets.
        town = dest / "town"
        if not dest.is_symlink() and not town.is_symlink():
            for name in ("day.png", "night.png", "pixel.woff2"):
                src, target = pack.root / "town" / name, town / name
                if src.is_file() and not target.exists() and not target.is_symlink():
                    town.mkdir(exist_ok=True)
                    shutil.copy2(src, target)
        return dest
    dest.mkdir(parents=True, exist_ok=True)
    for src in pack.root.rglob("*"):
        if src.is_file() and src.suffix.lower() in (".webp", ".png", ".jpg", ".jpeg", ".svg", ".woff2"):
            target = dest / src.relative_to(pack.root)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, target)
    stamp.write_text(want, encoding="utf-8")
    return dest


def _playable(root: Path, day: str) -> bool:
    from daily_pilot.story.play import playable

    return playable(load_day(root, day))


def _nav_for(root: Path, day: str, theme_id: str, in_theme_dir: bool) -> dict[str, Any]:
    """Relative links for one rendered file. Files in `story/<theme>/` sit one level deeper."""
    days = list_days(root)
    up = "../" if in_theme_dir else ""
    idx = days.index(day) if day in days else -1
    prev_day = days[idx - 1] if idx > 0 else ""
    next_day = days[idx + 1] if 0 <= idx < len(days) - 1 else ""

    def label(d: str) -> str:
        return date_labels(d)["date_cn"] if d else ""

    theme_hrefs = {t["id"]: f"{up}{t['id']}/{day}.html" for t in list_themes()}
    return {
        "issue_no": idx + 1 if idx >= 0 else 1,
        "total_days": len(days),
        "prev_href": f"{prev_day}.html" if prev_day else "",
        "prev_label": label(prev_day),
        "next_href": f"{next_day}.html" if next_day else "",
        "next_label": label(next_day),
        "album_href": f"{up}index.html",
        "gallery_href": f"{up}gallery.html",
        "play_href": f"{up}play/{day}.html" if _playable(root, day) else "",
        "poster_href": f"{up}poster/{day}.html" if _playable(root, day) else "",
        # "the full record" is the pro look of the same day; the pro page itself has nowhere deeper to go
        "detail_href": theme_hrefs.get(PRO_THEME, "") if theme_id != PRO_THEME else "",
        "theme_hrefs": theme_hrefs,
    }


def render_day_files(root: Path, day: str, pack: Pack, default_theme: str | None = None) -> dict[str, str]:
    story = load_day(root, day)
    if story is None:
        return {}
    default_theme = default_theme or theme_for_day(story)
    sdir = story_dir(root)
    written: dict[str, str] = {}
    errors: dict[str, str] = {}
    for t in list_themes():
        tid = t["id"]
        own = pack_for_theme(tid, pack)
        if own.id != pack.id:
            sync_assets(root, own)  # a look that brings its own pictures: make sure they are in the vault too
        out = sdir / tid / f"{day}.html"
        try:
            page = render_day_html(story, pack, tid, f"../assets/{pack.id}", _nav_for(root, day, tid, in_theme_dir=True))
        except Exception as exc:  # one broken (user) theme must never cost the user today's comic
            errors[tid] = f"{type(exc).__name__}: {exc}"
            continue
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(page, encoding="utf-8")
        written[tid] = str(out)
    if default_theme in errors or default_theme not in written:
        default_theme = DEFAULT_THEME if DEFAULT_THEME in written else next(iter(written), default_theme)
    top = sdir / f"{day}.html"
    top.write_text(
        render_day_html(story, pack, default_theme, f"assets/{pack.id}", _nav_for(root, day, default_theme, in_theme_dir=False)),
        encoding="utf-8",
    )
    written["default"] = str(top)
    written["default_theme"] = default_theme
    if errors:
        written["errors"] = json.dumps(errors, ensure_ascii=False)
    return written


def _open_now(root: Path, days: list[str]) -> tuple[str, list[dict[str, Any]]]:
    """Today (or the newest drawn day, whichever is later) and the promises that are still open on it."""
    ref_day = max(days[-1], datetime.now().strftime("%Y-%m-%d")) if days else datetime.now().strftime("%Y-%m-%d")
    try:
        from daily_pilot.record.followup import open_todos

        return ref_day, open_todos(root, ref_day)
    except Exception:
        return ref_day, []


def render_weeks(root: Path, pack: Pack, only_days: list[str] | None = None) -> list[str]:
    """(Re)draw the weekly look-backs under `story/week/`. With `only_days`, just the weeks those days belong to
    plus their neighbours and the current week (which carries the live "still to do" list)."""
    from daily_pilot.story import week as wk

    days = list_days(root)
    weeks = wk.list_weeks(days)
    keys = [w["key"] for w in weeks]
    out_dir = story_dir(root) / "week"
    if out_dir.is_dir():
        for stale in out_dir.glob("*.html"):
            if stale.stem not in keys:  # a week that no longer has enough days loses its page
                stale.unlink()
    if not weeks:
        return []
    wanted = set(keys)
    if only_days is not None:
        hit = {wk.week_key(d) for d in only_days}
        wanted = {keys[-1]}
        for i, k in enumerate(keys):
            if k in hit:
                wanted.update(keys[max(0, i - 1): i + 2])
    skin = wk.SKINS.get(taste_now(), "paper")
    own = wk.skin_pack(skin, pack)
    if own.id != pack.id:
        sync_assets(root, own)
    ref_day, open_items = _open_now(root, days)
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[str] = []
    for i, w in enumerate(weeks):
        if w["key"] not in wanted:
            continue
        stories = {d: st for d in w["days"] if (st := load_day(root, d))}
        ctx = wk.build_week_context(
            stories, w["key"], own, pack, skin,
            open_todos=open_items if i == len(weeks) - 1 else None,
            prev_key=keys[i - 1] if i > 0 else "",
            next_key=keys[i + 1] if i < len(keys) - 1 else "",
            today=ref_day,
            play_href=f"../play/{w['key']}.html",
            tag=wk.tag_of(w["key"], stories, days),
        )
        (out_dir / f"{w['key']}.html").write_text(with_motion(wk.render_week_html(ctx)), encoding="utf-8")
        written.append(w["key"])
    return written


def render_people(root: Path, pack: Pack) -> Path | None:
    """(Re)draw `story/people.html`: everyone who shows up in the drawn days. No people recorded, no page."""
    from daily_pilot.story import people as pp
    from daily_pilot.story import week as wk

    out = story_dir(root) / "people.html"
    days = list_days(root)
    stories = {d: st for d in days if (st := load_day(root, d))}
    if not pp.collect(stories):
        if out.is_file():
            out.unlink()
        return None
    skin = wk.SKINS.get(taste_now(), "paper")
    own = wk.skin_pack(skin, pack)
    if own.id != pack.id:
        sync_assets(root, own)
    ref_day, open_items = _open_now(root, days)
    ctx = pp.build_people_context(stories, own, pack, skin, open_todos=open_items, today=ref_day)
    out.write_text(with_motion(pp.render_people_html(ctx)), encoding="utf-8")
    return out


def render_months(root: Path, pack: Pack, only_days: list[str] | None = None) -> list[str]:
    """(Re)draw the monthly look-backs under `story/month/`. With `only_days`, just the months those days belong
    to plus their neighbours and the current month (which carries the live "still to do" list)."""
    from daily_pilot.story import month as mo
    from daily_pilot.story import week as wk

    days = list_days(root)
    months = mo.list_months(days)
    keys = [m["key"] for m in months]
    sdir = story_dir(root)
    out_dir = sdir / "month"
    if out_dir.is_dir():
        for stale in out_dir.glob("*.html"):
            if stale.stem not in keys:  # a month that no longer has enough days loses its page
                stale.unlink()
    if not months:
        return []
    wanted = set(keys)
    if only_days is not None:
        hit = {mo.month_key(d) for d in only_days}
        wanted = {keys[-1]}
        for i, k in enumerate(keys):
            if k in hit:
                wanted.update(keys[max(0, i - 1): i + 2])
    skin = wk.SKINS.get(taste_now(), "paper")
    own = wk.skin_pack(skin, pack)
    if own.id != pack.id:
        sync_assets(root, own)
    ref_day, open_items = _open_now(root, days)
    all_weeks = wk.list_weeks(days)
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[str] = []
    for i, m in enumerate(months):
        if m["key"] not in wanted:
            continue
        stories = {d: st for d in m["days"] if (st := load_day(root, d))}
        weeks: list[dict[str, Any]] = []
        for w in all_weeks:  # the weeks that have a day in this month and a page of their own
            monday = wk.week_monday(w["key"])
            if monday is None or not any(mo.month_key(d) == m["key"] for d in w["days"]) or not (sdir / "week" / f"{w['key']}.html").is_file():
                continue
            wk_stories = {d: st for d in w["days"] if (st := stories.get(d) or load_day(root, d))}
            weeks.append({"href": f"../week/{w['key']}.html", "label": f"第 {int(w['key'].split('-W')[1])} 周",
                          "range": wk.range_cn(monday), "tag": wk.tag_of(w["key"], wk_stories, days)})
        ctx = mo.build_month_context(
            stories, m["key"], own, pack, skin,
            open_todos=open_items if i == len(months) - 1 else None,
            weeks=weeks,
            prev_key=keys[i - 1] if i > 0 else "",
            next_key=keys[i + 1] if i < len(keys) - 1 else "",
            today=ref_day,
            tag=mo.tag_of(m["key"], stories, days),
            people_href="../people.html" if (sdir / "people.html").is_file() else "",
        )
        (out_dir / f"{m['key']}.html").write_text(with_motion(mo.render_month_html(ctx)), encoding="utf-8")
        written.append(m["key"])
    return written


def latest_month(root: Path, day: str = "") -> dict[str, Any]:
    """The monthly look-back to point at, for the "it is ready" note. Without `day`: the newest month that has a
    page. With `day` (the day just published): the month it belongs to, and `complete` says a month has just become
    whole, which is the moment worth telling the user about. That is when `day` is the last day of its month, or
    when `day` is the first recorded day after a month that ended without its last day being recorded (then that
    earlier month is the one returned). Only the newest day of the record can close a month: a day filled in
    afterwards says nothing new, so each month is announced once, in whatever order the days are drawn."""
    import calendar

    from daily_pilot.story import month as mo

    days = list_days(root)
    months = mo.list_months(days)
    if not months:
        return {}

    def last_day(key: str) -> str:
        first = mo.month_first(key)
        return first.replace(day=calendar.monthrange(first.year, first.month)[1]).isoformat() if first else ""

    pick, complete = months[-1], False
    key = mo.month_key(day) if day else ""
    if key:
        mine = next((x for x in months if x["key"] == key), None)
        before = [x for x in months if x["key"] < key]
        newest = bool(days) and day == days[-1]
        if newest and mine and day == last_day(key):
            pick, complete = mine, True
        elif (newest and before and last_day(before[-1]["key"]) not in days
              and not any(before[-1]["key"] < mo.month_key(d) < key or (mo.month_key(d) == key and d < day) for d in days)):
            pick, complete = before[-1], True      # nothing was recorded between the end of that month and this day
        elif mine:
            pick = mine
    if not (story_dir(root) / "month" / f"{pick['key']}.html").is_file():
        return {}
    first = mo.month_first(pick["key"])
    return {
        "href": f"month/{pick['key']}.html",
        "label": f"{first.year} 年 {first.month} 月" if first else pick["key"],
        "days": len(pick["days"]),
        "tag": mo.tag_of(pick["key"], {d: st for d in pick["days"] if (st := load_day(root, d))}, days),
        "complete": complete,
    }


def _poster_parts(root: Path, pack: Pack) -> tuple[str, Pack]:
    from daily_pilot.story import week as wk

    skin = wk.SKINS.get(taste_now(), "paper")
    own = wk.skin_pack(skin, pack)
    if own.id != pack.id:
        sync_assets(root, own)
    return skin, own


def render_posters(root: Path, pack: Pack, days: list[str] | None = None) -> list[str]:
    """One-screen posters under `story/poster/` (the phone app's share button opens them)."""
    from daily_pilot.story import poster as ps

    skin, own = _poster_parts(root, pack)
    out_dir = story_dir(root) / "poster"
    all_days = list_days(root)
    if out_dir.is_dir():
        for stale in out_dir.glob("*.html"):
            if stale.stem not in all_days:
                stale.unlink()
    written: list[str] = []
    for day in (all_days if days is None else days):
        story = load_day(root, day)
        if not story or not story.get("panels"):
            continue
        ctx = ps.build_poster_context(story, own, pack, skin, assets_base=f"../assets/{own.id}", back_href=f"../{day}.html")
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / f"{day}.html").write_text(ps.render_poster_html(ctx), encoding="utf-8")
        written.append(day)
    return written


def render_plays(root: Path, pack: Pack, days: list[str] | None = None) -> list[str]:
    """Play pages under `story/play/`: every day that has something to play, and every week that has a
    look-back. With `days`, only those days and the weeks they belong to (plus the current week)."""
    from daily_pilot.story import play as pl
    from daily_pilot.story import week as wk

    skin, own = _poster_parts(root, pack)
    out_dir = story_dir(root) / "play"
    all_days = list_days(root)
    weeks = wk.list_weeks(all_days)
    stories = {d: st for d in all_days if (st := load_day(root, d))}
    keep = {d for d, st in stories.items() if pl.playable(st)} | {w["key"] for w in weeks}
    if out_dir.is_dir():
        for stale in out_dir.glob("*.html"):
            if stale.stem not in keep:
                stale.unlink()
    base = f"../assets/{own.id}"
    written: list[str] = []
    for day in (all_days if days is None else days):
        story = stories.get(day)
        if not pl.playable(story):
            continue
        ctx = pl.build_play_context(
            "day", pl.build_day_deck(story, own, pack, base), own, pack, skin, base,
            back_href=f"../{day}.html",
            poster_href=f"../poster/{day}.html" if (story_dir(root) / "poster" / f"{day}.html").is_file() else "",
        )
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / f"{day}.html").write_text(with_motion(pl.render_play_html(ctx)), encoding="utf-8")
        written.append(day)
    wanted = None if days is None else ({wk.week_key(d) for d in days} | ({weeks[-1]["key"]} if weeks else set()))
    _, open_items = _open_now(root, all_days)
    for i, w in enumerate(weeks):
        if wanted is not None and w["key"] not in wanted:
            continue
        deck = pl.build_week_deck({d: stories[d] for d in w["days"] if d in stories}, w["key"], own, pack, base,
                                  open_todos=open_items if i == len(weeks) - 1 else None,
                                  tag=wk.tag_of(w["key"], stories, all_days))
        ctx = pl.build_play_context("week", deck, own, pack, skin, base, back_href=f"../week/{w['key']}.html")
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / f"{w['key']}.html").write_text(with_motion(pl.render_play_html(ctx)), encoding="utf-8")
        written.append(w["key"])
    return written


def export_poster_html(root: Path, day: str, pack_id: str | None = None) -> str:
    """The same poster as one self-contained file (pictures embedded, no buttons), ready to be photographed."""
    from daily_pilot.story import poster as ps

    story = load_day(root, day)
    if story is None:
        raise FileNotFoundError(day)
    pack = load_pack(pack_id or load_config().get("story", {}).get("pack"))
    skin, own = _poster_parts(root, pack)
    return ps.render_poster_html(ps.build_poster_context(story, own, pack, skin, assets_base=None, standalone=True))


def latest_week(root: Path) -> dict[str, Any]:
    """The newest weekly look-back, for the phone's own page and the "it is ready" note."""
    from daily_pilot.story import week as wk

    days = list_days(root)
    weeks = wk.list_weeks(days)
    if not weeks:
        return {}
    w = weeks[-1]
    monday = wk.week_monday(w["key"])
    page = story_dir(root) / "week" / f"{w['key']}.html"
    if monday is None or not page.is_file():
        return {}
    last = datetime.strptime(days[-1], "%Y-%m-%d").date()
    return {
        "href": f"week/{w['key']}.html",
        "range": wk.range_cn(monday),
        "days": len(w["days"]),
        "complete": w["days"][-1] == days[-1] and last.weekday() == 6,  # the week's Sunday is drawn
        "tag": wk.tag_of(w["key"], {d: st for d in w["days"] if (st := load_day(root, d))}, days),  # "先苦后甜的一周"
    }


GALLERY_TEMPLATE_DIR = BUILTIN_THEMES_DIR / "_gallery"
TASTE_NAMES = {
    "cute": ("可爱", "手绘、暖色，主角替你把一天演一遍"),
    "clean": ("清爽", "留白多、字好读，像一本安静的杂志"),
    "scifi": ("科幻", "深色、会动、有光，像电影里的全息屏"),
    "pixel": ("像素", "把这一天放进一座像素小镇里，从早到晚重演一遍"),
}


def render_gallery(root: Path) -> Path | None:
    """`story/gallery.html`: the newest day in every look at once, as small live screens. One tap to see all
    the ways a day can be drawn (and a good first page to show someone)."""
    from daily_pilot.story import week as wk

    days = list_days(root)
    story = load_day(root, days[-1]) if days else None
    if not story:
        return None
    day = days[-1]
    mine = taste_now()
    current = theme_for_day(story)
    by: dict[str, list[dict[str, Any]]] = {}
    for t in list_themes():
        if not (story_dir(root) / t["id"] / f"{day}.html").is_file():
            continue
        fam = str(t.get("taste") or "cute")
        by.setdefault(fam if fam in TASTE_NAMES else "cute", []).append({
            "href": f"{t['id']}/{day}.html", "name": t.get("name", t["id"]),
            "description": t.get("description", ""), "current": t["id"] == current,
        })
    order = [mine] + [k for k in TASTE_NAMES if k != mine]
    groups = [{"name": TASTE_NAMES[k][0], "note": TASTE_NAMES[k][1], "looks": by[k]} for k in order if by.get(k)]
    labels = date_labels(day)
    skin = wk.SKINS.get(mine, "paper")
    own = wk.skin_pack(skin, load_pack(load_config().get("story", {}).get("pack")))
    ctx = {
        "skin": skin,
        "skin_font": wk.skin_font(own, f"assets/{own.id}"),
        "groups": groups,
        "total": sum(len(g["looks"]) for g in groups),
        "title": story.get("title", ""),
        "date_cn": labels["date_cn"],
        "weekday": labels["weekday"],
        "css": (GALLERY_TEMPLATE_DIR / "style.css").read_text(encoding="utf-8"),
    }
    out = story_dir(root) / "gallery.html"
    out.write_text(mustache.render((GALLERY_TEMPLATE_DIR / "page.html").read_text(encoding="utf-8"), ctx), encoding="utf-8")
    return out


def render_album(root: Path, pack: Pack, *, demo: bool = False) -> Path:
    from daily_pilot.story import week as wk

    sdir = story_dir(root)
    skin = wk.SKINS.get(taste_now(), "paper")
    user_pack = pack
    pack = wk.skin_pack(skin, user_pack)  # the album wears the same clothes as the days
    if pack.id != user_pack.id:
        sync_assets(root, pack)
    months: list[dict[str, Any]] = []
    week_panels: dict[str, int] = {}
    loaded: dict[str, dict[str, Any]] = {}
    for day in reversed(list_days(root)):
        story = load_day(root, day)
        if not story:
            continue
        loaded[day] = story
        week_panels[wk.week_key(day)] = week_panels.get(wk.week_key(day), 0) + len(story.get("panels", []))
        labels = date_labels(day)
        month_key = f"{labels['year']}年{labels['month_cn']}"
        if not months or months[-1]["month"] != month_key:
            recap = sdir / "month" / f"{day[:7]}.html"
            months.append({"month": month_key, "days": [], "recap_href": f"month/{day[:7]}.html" if recap.is_file() else ""})
        first_scene = story["panels"][0]["scene"] if story.get("panels") else ""
        months[-1]["days"].append({
            "href": f"{day}.html",
            "date_cn": labels["date_cn"],
            "day_num": labels["day_num"],
            "weekday": labels["weekday"],
            "title": story.get("title", ""),
            "mood": story.get("mood", ""),
            "thumb": _img(pack, first_scene, f"assets/{pack.id}", thumb=True, fallback=user_pack),
            "panel_count": len(story.get("panels", [])),
        })
    total = sum(len(m["days"]) for m in months)
    weeks: list[dict[str, Any]] = []
    for w in reversed(wk.list_weeks(list_days(root))):
        monday = wk.week_monday(w["key"])
        if monday is None or not (sdir / "week" / f"{w['key']}.html").is_file():
            continue
        weeks.append({"href": f"week/{w['key']}.html", "range": wk.range_cn(monday), "days": len(w["days"]),
                      "panels": week_panels.get(w["key"], 0), "label": f"第 {int(w['key'].split('-W')[1])} 周",
                      "tag": wk.tag_of(w["key"], loaded, sorted(loaded))})
    try:
        gallery = render_gallery(root)
    except Exception:
        gallery = None
    # the newest day that can be played: the album's way into play mode
    play_day = next((d for d in sorted(loaded, reverse=True) if (sdir / "play" / f"{d}.html").is_file()), "")
    people_n = 0
    if (sdir / "people.html").is_file():
        from daily_pilot.story import people as pp

        people_n = len(pp.collect(loaded))
    latest_day = months[0]["days"][0] if months and months[0]["days"] else None
    latest_date = max(loaded, default="")
    if latest_day:
        raw = loaded[latest_date].get("highlight")
        highlight = raw.strip() if isinstance(raw, str) else ""
        if highlight and highlight != latest_day["title"]:
            latest_day["highlight"] = highlight

    from daily_pilot.story import recall

    # Only include days with a real destination. An empty rebuild clears the old snapshot.
    thumbs = {row["href"][:10]: row["thumb"] for month in months for row in month["days"]}

    def published(day: str) -> bool:
        page = sdir / f"{day}.html"
        src = sdir / "data" / f"{day}.json"
        return page.is_file() and not page.is_symlink() and not src.is_symlink()

    archive = recall.story_days(loaded, thumbs, published)
    recall_path = sdir / "recall.html"
    if archive or recall_path.is_file():
        recall.write_page(recall_path, recall.render(archive, sdir, skin=skin, demo=demo,
                          hero=_img(pack, "write", f"assets/{pack.id}", fallback=user_pack)))

    latest_month_href = next((m["recap_href"] for m in months if m.get("recap_href")), "")
    latest_week_href = weeks[0]["href"] if weeks else ""
    ctx = {
        "skin": skin,
        "people_href": "people.html" if people_n else "",
        "people_count": people_n,
        "play_href": f"play/{play_day}.html" if play_day else "",
        "play_label": date_labels(play_day)["date_cn"] if play_day else "",
        "play_latest": bool(play_day and play_day == latest_date),
        "total_panels": sum(week_panels.values()),
        "recall_href": "recall.html" if archive else "",
        "latest_day": latest_day,
        "has_latest_day": bool(latest_day),
        "latest_week_href": latest_week_href,
        "latest_month_href": latest_month_href,
        "look_count": len(list_themes()),
        "gallery_href": "gallery.html" if gallery else "",
        "weeks": weeks[:8],
        "has_weeks": bool(weeks),
        "months": months,
        "total_days": total,
        "has_days": total > 0,
        "protagonist": user_pack.protagonist,
        "intro": ("你的每一天，都被画成一篇连环画存在这里。" if pack.id != user_pack.id
                  else f"{user_pack.protagonist}每天把你的一天画成一篇连环画。"),
        "avatar_img": _img(pack, "avatar", f"assets/{pack.id}", thumb=True, fallback=user_pack),
        "cover_img": _img(pack, "cover", f"assets/{pack.id}", fallback=user_pack),
        "skin_font": wk.skin_font(pack, f"assets/{pack.id}"),
        "css": (ALBUM_TEMPLATE_DIR / "style.css").read_text(encoding="utf-8"),
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "version": __version__,
    }
    out = sdir / "index.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(mustache.render((ALBUM_TEMPLATE_DIR / "page.html").read_text(encoding="utf-8"), ctx), encoding="utf-8")
    return out


WELCOME_CAPTION = "今天，你把 Daily Pilot 装好了。从今天起，你的每一天都会被画下来。"
FIRST_PAGE_CAPTION = "这是你的第一篇连环画。从今天起，你的每一天都会被画下来。"  # set up on an earlier day, first drawn today


def _clock(hhmm: str) -> int:
    """Minutes since midnight for "8:05" or "21:30" (-1 when it is not a time): strings compare the wrong way."""
    try:
        h, m = str(hhmm).split(":")[:2]
        return int(h) * 60 + int(m)
    except ValueError:
        return -1


def _first_day_panel(root: Path, story: dict[str, Any], pack: Pack) -> None:
    """The day this record began gets one more panel that says so. A first page is made of an hour or two of
    material and would otherwise be thin; this is also the page people look back at later."""
    from daily_pilot.config import load_state, update_state

    day = story["date"]
    if any(d < day for d in list_days(root)):
        return
    seen = str(load_state().get("first_seen_at") or "")
    if not seen:
        if day != datetime.now().strftime("%Y-%m-%d"):
            return
        seen = datetime.now().isoformat(timespec="seconds")
        update_state(first_seen_at=seen)
    if any("Daily Pilot" in p.get("caption", "") or "第一篇连环画" in p.get("caption", "") for p in story["panels"]):
        return
    # Set up today: "today you set it up", placed at the minute it happened. Set up a day or two ago and first
    # drawn today (someone who started before midnight, or skipped a day): "this is your first page", at the end.
    # A day before the set-up (drawn afterwards from older material) is not where it began: nothing is added.
    same_day = seen[:10] == day
    try:
        gap = (datetime.strptime(day, "%Y-%m-%d") - datetime.strptime(seen[:10], "%Y-%m-%d")).days
    except ValueError:
        return
    if not same_day and not 1 <= gap <= 3:
        return
    panels = story["panels"]
    caption = WELCOME_CAPTION if same_day else FIRST_PAGE_CAPTION
    key = pack.resolve("celebrate", caption, avoid=[p["scene"] for p in panels])
    new = {"time": seen[11:16] if same_day else "", "scene": key, "scene_label": str(pack.scene(key).get("label", "")), "n": 0,
           "caption": caption, "say": "", "who": ""}
    if story.get("quiet_day"):
        panels[:] = [new]          # better than "今天没有留下多少记录" on the very first page
    else:
        timed = same_day and all(_clock(p.get("time", "")) >= 0 for p in panels)
        at = sum(1 for p in panels if _clock(p["time"]) <= _clock(new["time"])) if timed else len(panels)
        panels.insert(at, new)
        for st in story.get("stats", []):
            if st.get("label") == "个片段":
                st["value"] = str(len(panels))
    for i, p in enumerate(panels, start=1):
        p["n"] = i
    story["first_day"] = True


def publish_story(
    root: Path, payload: dict[str, Any], theme_id: str | None = None, pack_id: str | None = None, welcome: bool = False
) -> dict[str, Any]:
    """Build today's comic from an organized day and refresh neighbours + album.
    `welcome`: this is the user's own record (not a demo), so its first day may get the "it began today" panel."""
    cfg = load_config().get("story", {})
    pack = load_pack(pack_id or cfg.get("pack"))
    story = build_story(payload, pack)
    day = story["date"]
    if theme_id:  # an explicit look belongs to this day: it survives the neighbours being refreshed and a later redraw
        story["theme"], story["theme_pinned"] = theme_id, True
    if welcome:
        _first_day_panel(root, story, pack)
        # Only the publisher knows that this is an organized day from this ledger.
        # Preserve stable references before a later edit changes the wording.
        from daily_pilot.story.recall_tasks import TaskIndex

        try:
            links = TaskIndex(root).bindings(story)
        except (OSError, ValueError):
            links = {}
        # Keep previous associations when republishing the same old sentence
        # after a rename. A new sentence or date gets a different fingerprint.
        old_path = _data_file(root, day)
        if old_path.is_file() and not old_path.is_symlink():
            previous = load_day(root, day)
            if isinstance(previous, dict) and isinstance(previous.get("task_links"), dict):
                from daily_pilot.story.recall_tasks import retain_bindings

                links = retain_bindings(story, previous["task_links"], links)
        if links:
            story["task_links"] = links
    data_file = _data_file(root, day)
    data_file.parent.mkdir(parents=True, exist_ok=True)
    # A failed rewrite must leave the last complete day available for a later rebuild.
    from daily_pilot.story.recall import write_page

    write_page(data_file, json.dumps(story, ensure_ascii=False, indent=2))
    sync_assets(root, pack)

    days = list_days(root)
    idx = days.index(day)
    # the other days: normally just the two neighbours (their previous/next links changed); everything when the
    # pages on disk were drawn by another version of this tool (see `ensure_current`)
    fresh = _drawn_with(root) == __version__
    written = render_day_files(root, day, pack, theme_id)
    for other in (days[max(0, idx - 1): idx] + days[idx + 1: idx + 2]) if fresh else [d for d in days if d != day]:
        render_day_files(root, other, pack)  # each keeps its own look
    only = [day] if fresh else None
    try:
        render_weeks(root, pack, only_days=only)  # the weekly look-back: plain arithmetic over the days, never blocks a publish
        render_posters(root, pack, only)
        render_plays(root, pack, only)
    except Exception:
        pass
    for draw in (lambda: render_people(root, pack),                     # everyone in the record,
                 lambda: render_months(root, pack, only_days=only)):    # then the month (which links to both of the above)
        try:
            draw()                                 # each on its own: one failing does not take the other with it
        except Exception:
            pass
    album = render_album(root, pack)
    _mark_drawn(root)
    week = latest_week(root)
    month = latest_month(root, day)
    people_page = story_dir(root) / "people.html"
    return {
        "ok": True,
        "date": day,
        "story_html": written.get("default", ""),
        "album_html": str(album),
        "recall_html": str(story_dir(root) / "recall.html"),
        **({"week_html": str(story_dir(root) / week["href"]), "week_complete": week["complete"]} if week else {}),
        **({"month_html": str(story_dir(root) / month["href"]), "month_complete": month["complete"]} if month else {}),
        **({"people_html": str(people_page)} if people_page.is_file() else {}),
        **({"play_html": str(story_dir(root) / "play" / f"{day}.html")} if (story_dir(root) / "play" / f"{day}.html").is_file() else {}),
        "theme": written.get("default_theme", ""),
        "theme_mode": "fixed" if (theme_id or configured_theme() != AUTO) else "auto",
        "themes": [t["id"] for t in list_themes()],
        # the pictures this page is drawn with (a look may bring its own: sci-fi and the pixel town do)
        "pack": pack_for_theme(written.get("default_theme", ""), pack).id if written.get("default_theme") else pack.id,
        "panels": len(story["panels"]),
        **({"panels_dropped": story["panels_dropped"],
            "panels_note": f"一篇最多画 12 格：这一天有 {len(story['panels']) + story['panels_dropped']} 件事，按时间均匀留了 12 格（开头和结尾都在）。"
                           "想自己挑，就在 story.panels 里只写最值得画的 4 到 8 格。"} if story.get("panels_dropped") else {}),
        "auto_built": story["auto_built"],
        "title": story["title"],
        **({"theme_errors": json.loads(written["errors"])} if written.get("errors") else {}),
    }


def rebuild_all(root: Path, theme_id: str | None = None, pack_id: str | None = None) -> dict[str, Any]:
    cfg = load_config().get("story", {})
    pack = load_pack(pack_id or cfg.get("pack"))
    sync_assets(root, pack)
    days = list_days(root)
    for day in days:
        render_day_files(root, day, pack, theme_id)
    weeks = render_weeks(root, pack)
    render_posters(root, pack)
    render_plays(root, pack)
    months: list[str] = []
    try:                                           # the look-backs are extras: a day file they cannot read must not
        render_people(root, pack)                  # leave the whole vault marked as "not drawn by this version"
    except Exception:
        pass
    try:
        months = render_months(root, pack)
    except Exception:
        pass
    album = render_album(root, pack)
    _mark_drawn(root)
    return {"ok": True, "days": len(days), "weeks": len(weeks), "months": len(months), "theme": theme_id or configured_theme(), "pack": pack.id,
            "album_html": str(album)}


def export_day_html(root: Path, day: str, theme_id: str | None = None, pack_id: str | None = None, motion: str | None = None) -> str:
    """One self-contained file (pictures embedded) that can be sent to a phone or a friend.
    `motion="off"` gives a completely still page (what the long-picture export photographs)."""
    cfg = load_config().get("story", {})
    pack = load_pack(pack_id or cfg.get("pack"))
    story = load_day(root, day)
    if story is None:
        raise FileNotFoundError(f"{day} 还没有连环画（先整理并发布这一天）")
    days = list_days(root)
    # a page on its own has no neighbours to link to, but it still knows which day of the record it is
    nav = {"standalone": True, "issue_no": days.index(day) + 1 if day in days else 1, "total_days": len(days) or 1}
    return render_day_html(story, pack, theme_id or theme_for_day(story), None, nav, motion=motion)
