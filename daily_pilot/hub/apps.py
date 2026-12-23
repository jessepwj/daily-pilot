"""The AI apps on this computer, and what is known about each.

known_agents.json                      names, so that AI apps show up by themselves
agents/<app>.json                      a profile: corrections for one app, shipped with Daily Pilot
~/.daily-pilot/hub/agents/<app>.json   the same, made on this computer; wins over the shipped one

A profile is only needed where the general rules (uimap.py) are wrong. docs/ANY_AGENT.md explains how to write one.
"""

from __future__ import annotations

import hashlib
import json
import platform
import plistlib
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from daily_pilot.config import atomic_write_text, config_to_edit, home_dir, load_config, save_config
from daily_pilot.hub import ui_bridge

_HERE = Path(__file__).parent
SHIPPED = _HERE / "agents"
# Apps with an adapter of their own (their records on disk are better than their windows).
OWN_ADAPTER = {
    "com.anthropic.claudefordesktop": "claude",
    "com.openai.codex": "codex",
    "com.google.geminimacos": "gemini",
    "com.google.antigravity": "antigravity",
}
_OWN_NAMES = {"claude": "claude", "chatgpt": "codex", "codex": "codex", "antigravity": "antigravity"}  # Windows process names
LABELS = {"claude": "Claude", "codex": "Codex", "gemini": "Gemini", "antigravity": "Antigravity"}


@dataclass(frozen=True)
class App:
    slug: str
    name: str
    bundle: str  # bundle id on macOS, process name on Windows
    path: str = ""


@lru_cache(maxsize=1)
def _known() -> dict[str, Any]:
    return json.loads((_HERE / "known_agents.json").read_text(encoding="utf-8"))


def _has_word(text: str, word: str) -> bool:
    if not word.isascii():
        return word in text
    return re.search(rf"(?<![a-z0-9]){re.escape(word)}(?![a-z])", text) is not None


def _said(name: str, bundle: str) -> str:
    """Name and id in one lower-case string, words apart: "CherryStudio" reads "cherry studio" too."""
    split = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", f"{name} {bundle.split('.')[-1] if '.' in bundle else bundle}")
    return f"{name} {bundle} {split}".lower()


def talks_to_people(name: str, bundle: str) -> bool:
    """Chat apps with real people in them: never a place for messages meant for an AI."""
    said = _said(name, bundle)
    return any(_has_word(said, w) for w in _known()["never"])


def is_known(name: str, bundle: str) -> bool:
    said = _said(name, bundle)
    return any(_has_word(said, w) for w in _known()["names"])


_SAYS_NOTHING = {"app", "desktop", "client", "mac", "macos", "osx", "win", "windows", "pc", "electron", "main", "com", "cn", "net", "org", "io", "ai"}


def slug_of(name: str, bundle: str) -> str:
    """A short id for paths and the phone: from the name, or from the bundle id when the name has no Latin letters."""
    def latin(s: str) -> str:
        return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")

    s = latin(name)
    if len(s) < 2:  # com.linghu.app: "app" says nothing, and the next one may be called so too
        s = next((p for x in reversed(bundle.split(".")) if len(p := latin(x)) > 1 and p not in _SAYS_NOTHING), "")
    s = s[:40] or "app-" + hashlib.sha1(f"{name} {bundle}".encode()).hexdigest()[:6]
    return f"{s}-app" if s in {"claude", "codex", "gemini", "antigravity", "chatgpt"} else s


def own_ids() -> dict[str, str]:
    """Program -> the adapter it has of its own, on this kind of computer."""
    return _OWN_NAMES if platform.system() == "Windows" else OWN_ADAPTER


def own_app(tool: str) -> App | None:
    """One of the four as a window like any other, when it is open."""
    ids = own_ids()
    a = next((a for a in ui_bridge.apps() if ids.get(str(a["bundle"]).lower()) == tool), None)
    return App(tool, LABELS.get(tool, tool), str(a["bundle"]), str(a.get("path") or "")) if a else None


def settings() -> dict[str, set[str]]:
    """What the user chose on the phone: programs to show though their name says nothing, and apps not to show."""
    raw = (load_config().get("pc_remote") or {}).get("agents")
    raw = raw if isinstance(raw, dict) else {}
    return {k: {str(b).lower() for b in raw.get(k) or []} for k in ("add", "hide")}


def choose(bundle: str, show: bool) -> None:
    """Show an app on the phone from now on, or do not."""
    low = bundle.lower()
    now = settings()
    now["hide"].discard(low) if show else now["hide"].add(low)
    if not show:
        now["add"].discard(low)
    elif low not in own_ids():
        now["add"].add(low)
    cfg = config_to_edit()
    cfg.setdefault("pc_remote", {})["agents"] = {k: sorted(v) for k, v in now.items()}
    save_config(cfg)


own_open: set[str] | None = None  # those with an adapter of their own that were open when find_apps() last looked


def find_apps() -> list[App]:
    """AI apps that are open now and have no adapter of their own."""
    global own_open
    chosen = settings()
    out: dict[str, App] = {}
    programs = ui_bridge.apps()
    if programs:  # none at all: they could not be listed
        own_open = {own_ids()[b] for a in programs if (b := str(a["bundle"]).lower()) in own_ids()}
    for a in programs:
        bundle, name = str(a["bundle"]), str(a.get("name") or a["bundle"])
        low = bundle.lower()
        if low in own_ids() or low in chosen["hide"] or talks_to_people(name, bundle):
            continue
        slug = slug_of(name, bundle)
        if low in chosen["add"] or is_known(name, bundle) or profile_paths(slug):
            out.setdefault(slug, App(slug, name, bundle, str(a.get("path") or "")))
    return sorted(out.values(), key=lambda a: a.name.lower())


def other_apps() -> list[dict[str, str]]:
    """Open programs the user could add by hand: not AI by name, and no place where real people read along."""
    mine = {a.bundle for a in find_apps()}
    hidden = settings()["hide"]
    skip = re.compile(r"finder|explorer|system ?(?:settings|preferences)|daily ?pilot|textinputhost|applicationframehost", re.I)
    out = []
    for a in ui_bridge.apps():
        bundle, name = str(a["bundle"]), str(a.get("name") or a["bundle"])
        if bundle in mine or bundle.lower() in hidden or bundle.lower() in own_ids() or skip.search(f"{name} {bundle}") or talks_to_people(name, bundle):
            continue
        out.append({"bundle": bundle, "name": name})
    return sorted(out, key=lambda a: a["name"].lower())


def hidden_apps() -> list[dict[str, str]]:
    """What the user took off the phone, to bring it back."""
    names = {str(a["bundle"]).lower(): str(a.get("name") or "") for a in ui_bridge.apps()}
    own = own_ids()
    return [{"bundle": b, "tool": own.get(b, ""), "name": LABELS.get(own.get(b, "")) or names.get(b) or b.split(".")[-1]} for b in sorted(settings()["hide"])]


def version_of(path: str) -> str:
    try:
        if path.endswith(".app"):
            with (Path(path) / "Contents" / "Info.plist").open("rb") as f:
                return str(plistlib.load(f).get("CFBundleShortVersionString") or "")
    except (OSError, plistlib.InvalidFileException):
        pass
    return ""


# ---- profiles

def local_dir() -> Path:
    return home_dir() / "hub" / "agents"


def profile_paths(slug: str) -> list[Path]:
    """Shipped first, then this computer's own."""
    return [p for p in (SHIPPED / f"{slug}.json", local_dir() / f"{slug}.json") if p.is_file()]


def _read(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def merge_profiles(base: dict[str, Any], over: dict[str, Any]) -> dict[str, Any]:
    out = {**base, **over}
    for key in ("pick", "words"):
        if isinstance(base.get(key), dict) or isinstance(over.get(key), dict):
            out[key] = {**(base.get(key) or {}), **(over.get(key) or {})}
    return out


def load_profile(slug: str) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for p in profile_paths(slug):
        out = merge_profiles(out, _read(p))
    return out


def save_profile(slug: str, change: dict[str, Any]) -> Path:
    """Write a correction to this computer's own profile. A part set to None goes back to the general rules."""
    path = local_dir() / f"{slug}.json"
    data = merge_profiles(_read(path), change)
    for key in ("pick", "words"):
        if isinstance(data.get(key), dict):
            data[key] = {k: v for k, v in data[key].items() if v}
            if not data[key]:
                data.pop(key)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    return path


def stamp(slug: str) -> tuple:
    """Changes whenever a profile file does, so that a running Hub picks a correction up at once."""
    return tuple((str(p), p.stat().st_mtime_ns) for p in profile_paths(slug))
