"""Art packs for the daily comic: pre-drawn scene illustrations picked by key.

A pack is a folder with `manifest.json` plus one image per scene (`<key>.<ext>`) and optional
small versions under `thumbs/`. Nobody needs an image model at render time: the AI organizer only
chooses a scene key, and anyone can swap in a different pack by dropping a folder into
`~/.daily-pilot/story_packs/<id>/`.
"""

from __future__ import annotations

import base64
import json
import mimetypes
from functools import lru_cache
from pathlib import Path
from typing import Any

from daily_pilot.config import home_dir

BUILTIN_PACKS_DIR = Path(__file__).resolve().parent / "packs"
DEFAULT_PACK = "xiaohang"

# Used in turn when nothing in the text hints at a scene, so auto-built comics do not repeat one picture.
NEUTRAL_SCENES = ("think", "walk", "computer", "coffee", "chat", "write")


def user_packs_dir() -> Path:
    return home_dir() / "story_packs"


class Pack:
    def __init__(self, root: Path, manifest: dict[str, Any]):
        self.root = root
        self.manifest = manifest
        self.id: str = str(manifest.get("id") or root.name)
        self.name: str = str(manifest.get("name") or self.id)
        self.protagonist: str = str(manifest.get("protagonist") or "")
        self.ext: str = str(manifest.get("image_ext") or "webp")
        self.scenes: list[dict[str, Any]] = [s for s in manifest.get("scenes", []) if isinstance(s, dict) and s.get("key")]
        self._by_key = {str(s["key"]): s for s in self.scenes}

    # ---- lookup -------------------------------------------------------------------------
    def has(self, key: str) -> bool:
        return key in self._by_key and self.image_path(key) is not None

    def scene(self, key: str) -> dict[str, Any]:
        return self._by_key.get(key, {})

    def image_path(self, key: str, thumb: bool = False) -> Path | None:
        candidates = []
        if thumb:
            candidates.append(self.root / "thumbs" / f"{key}.{self.ext}")
        candidates.append(self.root / f"{key}.{self.ext}")
        for p in candidates:
            if p.is_file():
                return p
        return None

    def data_uri(self, key: str, thumb: bool = False) -> str:
        p = self.image_path(key, thumb=thumb)
        return _file_data_uri(str(p)) if p else ""

    def focus(self, key: str) -> str:
        """CSS object-position so square crops keep the main character in frame."""
        fx, fy = (self.scene(key).get("focus") or [50, 45])[:2]
        return f"{fx}% {fy}%"

    # ---- catalog for the AI organizer ---------------------------------------------------
    def catalog(self) -> list[dict[str, str]]:
        return [
            {"key": str(s["key"]), "label": str(s.get("label", "")), "desc": str(s.get("desc", ""))}
            for s in self.scenes
            if s.get("role", "event") == "event" and self.has(str(s["key"]))
        ]

    # ---- keyword matching (used when the organizer gave no scene or an unknown one) -----
    def match(self, text: str, avoid: list[str] | None = None) -> str:
        avoid = avoid or []
        best_key, best_score = "", 0
        for s in self.scenes:
            key = str(s["key"])
            if s.get("role", "event") != "event" or not self.has(key):
                continue
            score = sum(len(kw) for kw in s.get("keywords", []) if kw and kw in text)
            if score and key in avoid[-1:]:
                score -= 1  # prefer not to show the same picture twice in a row
            if score > best_score:
                best_key, best_score = key, score
        if best_key:
            return best_key
        for key in NEUTRAL_SCENES:
            if self.has(key) and key not in avoid:
                return key
        for key in NEUTRAL_SCENES:
            if self.has(key):
                return key
        return str(self.scenes[0]["key"]) if self.scenes else ""

    def resolve(self, wanted: str, text: str, avoid: list[str] | None = None) -> str:
        wanted = (wanted or "").strip()
        if wanted and self.has(wanted):
            return wanted
        return self.match(f"{wanted} {text}", avoid=avoid)


@lru_cache(maxsize=256)
def _file_data_uri(path: str) -> str:
    p = Path(path)
    mime = mimetypes.guess_type(p.name)[0] or ("image/webp" if p.suffix == ".webp" else "application/octet-stream")
    return f"data:{mime};base64," + base64.b64encode(p.read_bytes()).decode("ascii")


def _pack_dirs() -> list[Path]:
    dirs: list[Path] = []
    for base in (user_packs_dir(), BUILTIN_PACKS_DIR):
        if base.is_dir():
            dirs += sorted(d for d in base.iterdir() if (d / "manifest.json").is_file())
    return dirs


def list_packs() -> list[dict[str, Any]]:
    out, seen = [], set()
    for d in _pack_dirs():
        try:
            m = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        pid = str(m.get("id") or d.name)
        if pid in seen:
            continue
        seen.add(pid)
        out.append({
            "id": pid,
            "name": m.get("name", pid),
            "description": m.get("description", ""),
            "scenes": len(m.get("scenes", [])),
            "path": str(d),
            "builtin": BUILTIN_PACKS_DIR in d.parents,
        })
    return out


def load_pack(pack_id: str | None = None) -> Pack:
    wanted = (pack_id or DEFAULT_PACK).strip() or DEFAULT_PACK
    fallback: Pack | None = None
    for d in _pack_dirs():
        try:
            m = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        pack = Pack(d, m)
        if pack.id == wanted:
            return pack
        if pack.id == DEFAULT_PACK and fallback is None:
            fallback = pack
    if fallback is not None:
        return fallback
    raise FileNotFoundError(f"找不到连环画画面包：{wanted}（内置目录 {BUILTIN_PACKS_DIR}）")
