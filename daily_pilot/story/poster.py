"""One day on one screen: the poster ("海报").

A 9:16 card made from a day that is already drawn: the title, the picture that best matches the day's
highlight, one sentence, three small moments, a few numbers. It is what people actually post, so it carries
one quiet line saying where it came from.

Like the album and the weekly look-back it is not a theme: one template, three skins that follow the
person's taste (paper = cute, clean, holo = sci-fi).

    <vault>/story/poster/<date>.html      opened from the phone app's share button
    daily-pilot story export --format poster   ->  a 1080x1920 picture
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from daily_pilot import __version__
from daily_pilot.story import mustache
from daily_pilot.story.model import clean_text
from daily_pilot.story.packs import Pack

POSTER_TEMPLATE_DIR = Path(__file__).resolve().parent / "themes" / "_poster"
POSTER_W, POSTER_H = 360, 640  # CSS pixels; exported at 3x = 1080x1920
_HEAVY_SCENES = {"overtime", "stuck", "bad_news", "argue", "doctor", "rain", "wait"}


def _bigrams(text: str) -> set[str]:
    t = "".join(ch for ch in clean_text(text) if ch.isalnum())
    return {t[i: i + 2] for i in range(len(t) - 1)}


def pick_hero(story: dict[str, Any]) -> int:
    """The panel that shows the day's highlight best (shared words), else the first one that has a line of
    dialogue, else the first."""
    panels = story.get("panels") or []
    if not panels:
        return -1
    want = _bigrams(str(story.get("highlight") or "")) | _bigrams(str(story.get("title") or ""))
    best, best_score = 0, 0.0
    for i, p in enumerate(panels):
        have = _bigrams(str(p.get("caption") or "") + str(p.get("say") or ""))
        score = len(want & have) / (len(have) ** 0.5 + 1) if have else 0.0
        if str(p.get("scene") or "") in _HEAVY_SCENES:
            score *= 0.6  # the highlight is usually how it turned out, not how hard it was on the way
        if score > best_score:
            best, best_score = i, score
    if best_score > 0:
        return best
    return next((i for i, p in enumerate(panels) if p.get("say")), 0)


def _spread(indices: list[int], n: int) -> list[int]:
    if len(indices) <= n:
        return indices
    step = (len(indices) - 1) / (n - 1)
    return [indices[round(i * step)] for i in range(n)]


def build_poster_context(
    story: dict[str, Any],
    pack: Pack,
    default_pack: Pack,
    skin: str = "paper",
    assets_base: str | None = None,
    standalone: bool = False,
    back_href: str = "",
) -> dict[str, Any]:
    """`assets_base=None` embeds the pictures (a file that can be screenshotted or sent on its own)."""
    from daily_pilot.story.render import _img, no_orphan_html, phrases_html, share_credit  # late: render imports us
    from daily_pilot.story.week import skin_font as _skin_font

    panels = story.get("panels") or []
    hero = pick_hero(story)

    def owner(scene: str) -> Pack:
        return pack if pack.has(scene) else default_pack

    def pic(scene: str, thumb: bool) -> str:
        return _img(pack, scene, assets_base, thumb=thumb, fallback=default_pack)

    hero_panel = panels[hero] if hero >= 0 else {}
    others = [i for i in range(len(panels)) if i != hero]
    moments = [
        {"img": pic(panels[i]["scene"], True), "time": str(panels[i].get("time") or ""), "focus": owner(panels[i]["scene"]).focus(panels[i]["scene"])}
        for i in _spread(others, 3)
    ]
    moments = [m for m in moments if m["img"]]

    highlight = clean_text(str(story.get("highlight") or ""))
    closing = clean_text(str(story.get("closing") or ""))
    quote = highlight or closing
    stats = [s for s in (story.get("stats") or []) if isinstance(s, dict) and str(s.get("value", "")).strip()][:3]
    title = str(story.get("title") or story.get("date_cn") or "")

    return {
        "skin": skin,
        "date": story.get("date", ""),
        "date_cn": story.get("date_cn", ""),
        "year": story.get("year", ""),
        "month_num": story.get("month_num", ""),
        "day_num": story.get("day_num", ""),
        "weekday": story.get("weekday", ""),
        "mood": story.get("mood", "") or "",
        "title": title,
        "title_html": phrases_html(title),   # short clauses stay whole: breaks fall at the commas
        "title_long": len(title) > 14,
        "hero_img": pic(hero_panel.get("scene", ""), False) if hero_panel else "",
        "hero_focus": owner(hero_panel["scene"]).focus(hero_panel["scene"]) if hero_panel else "50% 45%",
        "hero_time": str(hero_panel.get("time") or "") if hero_panel else "",
        "quote": quote,
        "quote_html": no_orphan_html(quote, keep=5) if quote else "",
        "quote_long": len(quote) > 34,
        "moments": moments,
        "has_moments": len(moments) >= 2,   # a lone thumbnail looks like a mistake
        "stats": stats,
        "has_stats": bool(stats),
        "avatar_img": _img(pack, "avatar", assets_base, thumb=True, fallback=default_pack),
        "standalone": standalone,
        "share_credit": share_credit(),
        "back_href": back_href,
        "skin_font": _skin_font(pack, assets_base),
        "css": (POSTER_TEMPLATE_DIR / "style.css").read_text(encoding="utf-8"),
        "js": (POSTER_TEMPLATE_DIR / "script.js").read_text(encoding="utf-8"),
        "version": __version__,
    }


def render_poster_html(ctx: dict[str, Any]) -> str:
    return mustache.render((POSTER_TEMPLATE_DIR / "page.html").read_text(encoding="utf-8"), ctx)
