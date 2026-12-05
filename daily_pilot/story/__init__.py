"""The daily comic ("连环画"): a picture-story page ordinary people actually want to read.

`record publish` builds it automatically from the organized day. Pictures come from a pre-drawn,
swappable art pack and layouts from plain HTML/CSS themes, so no image model, no network and no
per-day code is ever needed.
"""

from daily_pilot.story.model import build_story
from daily_pilot.story.packs import list_packs, load_pack
from daily_pilot.story.render import (
    current_theme,
    export_day_html,
    list_days,
    list_themes,
    publish_story,
    rebuild_all,
    render_day_html,
    story_dir,
)

__all__ = [
    "build_story",
    "current_theme",
    "export_day_html",
    "list_days",
    "list_packs",
    "list_themes",
    "load_pack",
    "publish_story",
    "rebuild_all",
    "render_day_html",
    "story_dir",
]
