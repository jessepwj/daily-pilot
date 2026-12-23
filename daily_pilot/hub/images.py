"""The pictures a person sent to an AI, as small previews for the phone.

A message only names its pictures ("<id of the message>:<n>", key `image_refs`). The phone asks for one when it scrolls
into view; it is read from the AI app's own record then, shrunk once, and kept in the cache folder."""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import mmap
import os
import platform
import re
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from daily_pilot.config import home_dir
from daily_pilot.hub import ui_bridge

SMALL, LARGE = 360, 2000          # pixels: the shorter side in the conversation (a square cut-out), the longer one opened
MAX_SOURCE = 40 * 1024 * 1024
MARK = "[已附图片]"                 # stays in the text: an older phone app shows this instead of the picture
_ID_RE = re.compile(r"[0-9A-Za-z_-]{1,80}")
_LOCK = threading.Lock()


def detect_image_type(raw: bytes) -> tuple[str, str] | None:
    """Return (ext, mime) if bytes start with a valid image magic header."""
    if len(raw) >= 3 and raw[:3] == b"\xff\xd8\xff":
        return "jpg", "image/jpeg"
    if len(raw) >= 8 and raw[:8] == b"\x89PNG\r\n\x1a\n":
        return "png", "image/png"
    if len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "webp", "image/webp"
    if len(raw) >= 6 and raw[:6] in (b"GIF87a", b"GIF89a"):
        return "gif", "image/gif"
    return None


def is_image(block: Any) -> bool:
    return isinstance(block, dict) and block.get("type") in ("image", "localImage")


def _pictures(blocks: Any) -> list[dict[str, Any]]:
    return [b for b in blocks if is_image(b)] if isinstance(blocks, list) else []


def refs(message_id: Any, blocks: Any) -> list[str]:
    return [f"{message_id}:{i}" for i in range(len(_pictures(blocks)))] if message_id not in (None, "") else []


def marked(text: str, blocks: Any) -> str:
    return f"{MARK} {text}".strip() if _pictures(blocks) and not text.startswith(MARK) else text


def split_ref(ref: str) -> tuple[str, int] | None:
    mid, _, n = str(ref or "").rpartition(":")
    return (mid, int(n)) if _ID_RE.fullmatch(mid) and n.isdigit() and len(n) < 4 else None


def from_file(path: str) -> bytes | None:
    try:
        p = Path(path)
        return p.read_bytes() if p.is_file() and p.stat().st_size <= MAX_SOURCE else None
    except OSError:
        return None


def nth(blocks: Any, n: int) -> bytes | None:
    """The n-th picture among the parts of a message, in the shapes Claude and Codex write."""
    found = _pictures(blocks)
    if n >= len(found):
        return None
    b = found[n]
    if b["type"] == "localImage":
        return from_file(str(b.get("path") or ""))
    src = b.get("source") if isinstance(b.get("source"), dict) else {}
    data = str(src.get("data") or "") or str(b.get("url") or "").partition(";base64,")[2]
    try:
        return base64.b64decode(data, validate=True) if data and len(data) <= MAX_SOURCE * 4 // 3 else None
    except (binascii.Error, ValueError):
        return None


def jsonl_row(path: Path, uuid: str) -> dict[str, Any]:
    """The line of a Claude transcript with this uuid. These files grow to hundreds of MB, so only that line is parsed."""
    try:
        with path.open("rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as mm:
            at = mm.find(f'"uuid":"{uuid}"'.encode())
            if at < 0:
                return {}
            end = mm.find(b"\n", at)
            row = json.loads(mm[mm.rfind(b"\n", 0, at) + 1 : end if end >= 0 else len(mm)])
            return row if isinstance(row, dict) else {}
    except (OSError, ValueError):
        return {}


def _shrink(raw: bytes, ext: str, side: int) -> bytes | None:
    """A JPEG of that size, never larger than the original, made by what the computer comes with."""
    with tempfile.TemporaryDirectory(prefix="dp-img-") as d:
        src, dst = Path(d) / f"in.{ext}", Path(d) / "out.jpg"
        src.write_bytes(raw)
        try:
            if platform.system() == "Windows":
                ui_bridge.run("picture", "--in", str(src), "--out", str(dst), "--edge", str(side), *([] if side == LARGE else ["--short", "1200"]))
                return dst.read_bytes() if dst.is_file() and dst.stat().st_size else None
            size = subprocess.run(["sips", "-g", "pixelWidth", "-g", "pixelHeight", str(src)], capture_output=True, text=True, timeout=10)
            short, long = sorted(int(x) for x in re.findall(r"pixel(?:Width|Height): (\d+)", size.stdout))
            edge = side if side == LARGE else min(1200, side * long // max(1, short))
            cmd = ["sips", "-s", "format", "jpeg", "-s", "formatOptions", "72", "-Z", str(min(edge, long)), str(src), "--out", str(dst)]
            subprocess.run(cmd, capture_output=True, timeout=15)
            return dst.read_bytes() if dst.is_file() and dst.stat().st_size else None
        except (OSError, ValueError, subprocess.SubprocessError):
            return None


def _folder() -> Path:
    d = home_dir() / "cache" / "hub" / "previews"
    d.mkdir(parents=True, exist_ok=True)
    return d


def uploads_dir() -> Path:
    """Where the pictures that come from the phone are put."""
    d = home_dir() / "cache" / "hub" / "uploads"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _trim(folder: Path, keep: int = 600) -> None:
    def used(p: Path) -> float:
        try:
            return p.stat().st_mtime
        except OSError:        # another request just removed it
            return 0.0

    for p in sorted(folder.glob("*.jpg"), key=used, reverse=True)[keep:]:
        p.unlink(missing_ok=True)


def preview(key: str, side: int, load: Callable[[], bytes | None]) -> dict[str, Any]:
    side = LARGE if side > 720 else SMALL
    name = hashlib.sha256(f"{key}|{side}".encode()).hexdigest()[:32] + ".jpg"
    cached = _folder() / name
    data = from_file(str(cached))
    mime = "image/jpeg"
    if data:
        os.utime(cached)
    else:
        raw = load()
        kind = detect_image_type(raw or b"")
        if not raw or not kind:
            return {"ok": False, "code": "image_gone", "error": "这张图已经不在电脑上了"}
        with _LOCK:                    # one at a time: a conversation full of screenshots must not take every core
            data = _shrink(raw, kind[0], side)
        if data:
            tmp = cached.with_suffix(f".{os.getpid()}-{time.monotonic_ns()}")
            tmp.write_bytes(data)
            tmp.replace(cached)
            _trim(cached.parent)
        elif len(raw) <= 2 * 1024 * 1024:
            data, mime = raw, kind[1]
        else:
            return {"ok": False, "code": "image_unsupported", "error": "这台电脑没法缩小这张图"}
    return {"ok": True, "data_url": f"data:{mime};base64," + base64.b64encode(data).decode("ascii")}
