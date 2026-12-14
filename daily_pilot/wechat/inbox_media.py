"""Find original files that are already available in the current account's local storage."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from xml.etree.ElementTree import Element


@dataclass(frozen=True)
class MediaFile:
    path: Path
    name: str
    image_type: str = ""


def reference(kind: str, name: str, digest: str, size: str = "") -> dict:
    return {
        "kind": kind,
        "name": name or ("图片" if kind == "image" else "附件"),
        "md5": digest.lower() if re.fullmatch(r"[0-9a-fA-F]{32}", digest) else "",
        "size": int(size) if size.isascii() and size.isdecimal() and len(size) <= 16 else None,
    }


def references(kind: str, root: Element) -> list[dict]:
    if kind == "image":
        img = root if root.tag == "img" else root.find(".//img")
        if img is not None:
            return [reference("image", "", img.get("md5") or img.get("origmd5") or "", img.get("length") or "")]
    if kind == "file":
        app = root if root.tag == "appmsg" else root.find(".//appmsg")
        if app is not None:
            return [reference("file", app.findtext("title") or "",
                              app.findtext("md5") or app.findtext("appattach/md5") or "",
                              app.findtext("appattach/totallen") or "")]
    return []


def forwarded_references(record: Element) -> list[dict]:
    result = []
    for item in record.iter("dataitem"):
        kind = {"2": "image", "8": "file"}.get(item.get("datatype", ""))
        if kind:
            result.append(reference(kind, item.findtext("datatitle") or "",
                                    item.findtext("fullmd5") or "", item.findtext("datasize") or ""))
    return result


def image_type(path: Path) -> str:
    with path.open("rb") as source:
        head = source.read(12)
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if head[:4] == b"RIFF" and head[8:] == b"WEBP":
        return "image/webp"
    return ""


class MediaLibrary:
    def __init__(self, message_root: Path, saved_dir: Path):
        self.root = message_root.resolve()
        self.saved = saved_dir.resolve()
        self._digests: dict[tuple[Path, int, int], str] = {}
        self.refresh()

    def refresh(self) -> None:
        self._inventory: dict[tuple[Path, str], list[Path]] = {}

    def allowed(self, path: Path) -> bool:
        try:
            resolved = path.resolve(strict=True)
            return resolved == path and resolved.is_file() and (
                resolved.is_relative_to(self.root) or resolved.is_relative_to(self.saved))
        except (OSError, RuntimeError):
            return False

    def _files(self, root: Path, pattern: str) -> list[Path]:
        key = root, pattern
        if key in self._inventory:
            return self._inventory[key]
        paths = []
        for path in root.glob(pattern):
            try:
                resolved = path.resolve(strict=True)
                if resolved.is_relative_to(root.resolve()) and self.allowed(resolved):
                    paths.append(resolved)
            except (OSError, RuntimeError):
                continue
        self._inventory[key] = paths
        return paths

    def _matches(self, path: Path, ref: dict) -> bool:
        stat = path.stat()
        if ref["size"] and stat.st_size != ref["size"]:
            return False
        key = (path, stat.st_size, stat.st_mtime_ns)
        digest = self._digests.get(key)
        if digest is None:
            if len(self._digests) >= 4096:
                self._digests.clear()
            hasher = hashlib.md5(usedforsecurity=False)
            with path.open("rb") as source:
                for block in iter(lambda: source.read(1024 * 1024), b""):
                    hasher.update(block)
            digest = self._digests[key] = hasher.hexdigest()
        return digest == ref["md5"]

    def downloaded_files(self, month: str) -> list[MediaFile]:
        paths = self._files(self.root / "file" / month, "*")
        return [
            MediaFile(path, path.name)
            for path in sorted(paths, key=lambda p: p.name.casefold())
            if path.suffix.lower() not in {".tmp", ".part", ".crdownload", ".download"}
        ]

    def saved_images(self) -> list[MediaFile]:
        images = []
        for path in sorted(self._files(self.saved, "*"), key=lambda p: p.name.casefold()):
            try:
                mime = image_type(path)
            except OSError:
                continue
            if mime:
                images.append(MediaFile(path, path.name, mime))
        return images

    def resolve_all(self, username: str, ts: int, refs: list[dict]) -> list[tuple[dict, MediaFile | None]]:
        month = datetime.fromtimestamp(ts).strftime("%Y-%m")
        chat_id = hashlib.md5(username.encode("utf-8"), usedforsecurity=False).hexdigest()
        attach = self.root / "attach" / chat_id / month
        saved = self._files(self.saved, "*")
        result = []
        for ref in refs:
            if not ref["md5"]:
                result.append((ref, None))
                continue
            if ref["kind"] == "image":
                candidates = [*saved, *self._files(attach, "Img/*"), *self._files(attach, "Rec/*/Img/*")]
            else:
                candidates = [*self._files(attach, "Rec/*/F/*/*"),
                              *[item.path for item in self.downloaded_files(month)], *saved]
            result.append((ref, self._resolve(ref, candidates)))
        return result

    def _resolve(self, ref: dict, candidates: list[Path]) -> MediaFile | None:
        for path in dict.fromkeys(candidates):
            try:
                if ref["kind"] == "image":
                    mime = image_type(path) if not path.stem.endswith("_t") else ""
                    if not mime:
                        continue
                else:
                    mime = ""
                if self._matches(path, ref):
                    name = path.name + {"image/jpeg": ".jpg", "image/png": ".png", "image/gif": ".gif",
                                        "image/webp": ".webp"}.get(mime, "") if mime and not path.suffix else path.name
                    return MediaFile(path, name, mime)
            except OSError:
                continue
        return None
