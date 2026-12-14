"""Serve a read-only WeChat inbox in the current user's browser."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
from collections import OrderedDict
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

from daily_pilot.config import home_dir, load_config
from daily_pilot.wechat.inbox_media import MediaFile, MediaLibrary

ASSETS = Path(__file__).with_name("inbox_assets")
BROWSER_IDLE_SECONDS = 300


class Inbox:
    def __init__(self, reader, media: MediaLibrary):
        self.reader = reader
        self.media = media
        self.lock = threading.Lock()
        self.token = secrets.token_urlsafe(24)
        self.last_request = time.monotonic()
        self.files: OrderedDict[str, MediaFile] = OrderedDict()
        self.last_query = None
        self.last_result = None
        self.last_read = 0.0

    def register(self, item: MediaFile) -> str:
        identity = f"{self.token}\0{item.path}\0{item.image_type}"
        key = hashlib.sha256(os.fsencode(identity)).hexdigest()
        self.files[key] = item
        self.files.move_to_end(key)
        if len(self.files) > 10_000:
            self.files.popitem(last=False)
        return f"./media/{key}"

    def _fingerprint(self) -> tuple:
        db_paths = sorted((self.reader.db_dir / "message").glob("message_*.db*"))
        fingerprints = []
        for path in db_paths:
            try:
                stat = path.stat()
            except FileNotFoundError:
                continue
            fingerprints.append((path.name, stat.st_ino, stat.st_mtime_ns, stat.st_size))
        return tuple(fingerprints)

    def messages(self, day: date) -> dict:
        with self.lock:
            start = int(datetime.combine(day, datetime.min.time()).timestamp())
            end = int(datetime.combine(day + timedelta(days=1), datetime.min.time()).timestamp())
            query = day, self._fingerprint()
            # Let a partial result recover at the next ordinary poll even if no DB file changed.
            refresh_partial = bool(self.last_result and self.last_result.get("missing_key_shards")
                                   and time.monotonic() - self.last_read >= 15)
            refresh = self.last_query != query or refresh_partial
            if refresh:
                result = self.reader.pull_messages(start_ts=start, end_ts=end, include_media=True)
                if not result.get("ok"):
                    return {"ok": False, "error": result.get("title") or result.get("error") or "暂时读不到微信消息。"}
            else:
                result = self.last_result
            self.media.refresh()
            chats = []
            for chat in result["chats"]:
                messages = []
                for raw in chat["messages"]:
                    message = {key: raw[key] for key in ("id", "ts", "time", "from_me", "sender", "kind", "text")}
                    refs = raw.get("media_refs", [])
                    if not refs and raw["kind"] in {"image", "file"}:
                        refs = [{"kind": raw["kind"], "name": raw["text"], "md5": "", "size": None}]
                    message["media"] = [
                        {"kind": ref["kind"], "name": ref["name"], "url": self.register(item) if item else None}
                        for ref, item in self.media.resolve_all(chat["username"], raw["ts"], refs)
                    ] if refs else []
                    messages.append(message)
                chats.append({**chat, "messages": messages})
            # Only cache a result after all required fields were read successfully.
            if refresh:
                self.last_query = query
                self.last_result = result
                self.last_read = time.monotonic()
            return {"ok": True, "date": day.isoformat(), "chats": chats,
                    "partial": bool(result.get("missing_key_shards"))}

    def downloads(self, day: date) -> dict:
        with self.lock:
            self.media.refresh()
            files = self.media.downloaded_files(day.strftime("%Y-%m"))
            images = self.media.saved_images()
            return {"ok": True, "saved_dir": str(self.media.saved),
                    "files": [{"name": item.name, "url": self.register(item)} for item in files],
                    "images": [{"name": item.name, "url": self.register(item)} for item in images]}


class InboxServer(ThreadingHTTPServer):
    def __init__(self, inbox: Inbox):
        self.inbox = inbox
        super().__init__(("127.0.0.1", 0), InboxHandler)

    @property
    def host(self) -> str:
        return f"127.0.0.1:{self.server_port}"

    @property
    def url(self) -> str:
        return f"http://{self.host}/{self.inbox.token}/"


class InboxHandler(BaseHTTPRequestHandler):
    server: InboxServer

    def log_message(self, *args) -> None:
        pass

    def send_headers(self, content_type: str, length: int, status: int = 200, attachment: str = "") -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self'; "
                         "img-src 'self'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'")
        if attachment:
            self.send_header("Content-Disposition", "attachment; filename*=UTF-8''" + quote(attachment, safe=""))
        self.end_headers()

    def write_data(self, body: bytes, content_type: str, status: int = 200) -> None:
        self.send_headers(content_type, len(body), status)
        self.wfile.write(body)

    def write_json(self, result: dict, status: int = 200) -> None:
        self.write_data(json.dumps(result, ensure_ascii=False).encode(), "application/json; charset=utf-8", status)

    def do_GET(self) -> None:
        inbox = self.server.inbox
        url = urlsplit(self.path)
        prefix = f"/{inbox.token}/"
        if self.headers.get("Host") != self.server.host or not url.path.startswith(prefix):
            self.write_data(b"Not found", "text/plain", 404)
            return
        inbox.last_request = time.monotonic()
        route = url.path[len(prefix):]
        assets = {"": ("index.html", "text/html"), "app.js": ("app.js", "text/javascript"),
                  "style.css": ("style.css", "text/css")}
        if route in assets:
            name, mime = assets[route]
            self.write_data((ASSETS / name).read_bytes(), f"{mime}; charset=utf-8")
            return
        if route in ("api/messages", "api/files"):
            try:
                requested = parse_qs(url.query).get("date", [date.today().isoformat()])[0]
                day = date.fromisoformat(requested)
                if day >= date.max:
                    raise ValueError
            except ValueError:
                self.write_json({"ok": False, "error": "日期无效。"}, 400)
                return
            try:
                result = inbox.messages(day) if route == "api/messages" else inbox.downloads(day)
            except Exception:
                self.write_json({"ok": False, "error": "暂时读不到微信本机数据，请稍后再刷新。"}, 503)
                return
            self.write_json(result, 200 if result["ok"] else 503)
            return
        if route.startswith("media/"):
            with inbox.lock:
                item = inbox.files.get(route.split("/", 1)[1])
            if item and self.send_file(item):
                return
        self.write_data(b"Not found", "text/plain", 404)

    def send_file(self, item: MediaFile) -> bool:
        if not self.server.inbox.media.allowed(item.path):
            return False
        try:
            file = item.path.open("rb")
        except OSError:
            return False
        with file:
            self.send_headers(item.image_type or "application/octet-stream", os.fstat(file.fileno()).st_size,
                         attachment="" if item.image_type else item.name)
            try:
                shutil.copyfileobj(file, self.wfile)
            except (ConnectionError, OSError):
                pass
        return True


def serve(ready_file: Path, saved_dir: Path) -> None:
    from daily_pilot.wechat.exporter import LocalWeChatReader

    reader = LocalWeChatReader()
    library = MediaLibrary(reader.db_dir.parent / "msg", saved_dir)
    with InboxServer(Inbox(reader, library)) as server:
        server.timeout = 1
        temporary = ready_file.with_suffix(".tmp")
        temporary.write_text(server.url, encoding="ascii")
        temporary.replace(ready_file)
        while time.monotonic() - server.inbox.last_request < BROWSER_IDLE_SECONDS:
            server.handle_request()


def open_inbox(first_run: bool = False, saved_dir: str = "") -> dict:
    cfg = load_config().get("wechat", {})
    if platform.system() != "Windows" or cfg.get("mode", "local") != "local" or not cfg.get("account_dir"):
        return {"ok": False, "error": "请在已接好电脑微信的 Windows 上打开微信消息页。"}
    home = home_dir()
    marker = home / "wechat-inbox-shown"
    if first_run:
        try:
            marker.touch(exist_ok=False)
        except FileExistsError:
            return {"ok": True, "opened": False, "reason": "already_shown"}
    opened = False
    try:
        media_dir = Path(saved_dir).expanduser().resolve() if saved_dir else home / "wechat-exports"
        media_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="daily-pilot-wechat-") as temp:
            ready_file = Path(temp) / "ready"
            process = subprocess.Popen(
                [sys.executable, "-m", "daily_pilot.wechat.inbox", str(ready_file), str(media_dir)],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            deadline = time.monotonic() + 8
            while not ready_file.is_file() and process.poll() is None and time.monotonic() < deadline:
                time.sleep(0.05)
            if not ready_file.is_file():
                if process.poll() is None:
                    process.terminate()
                    process.wait(timeout=2)
                return {"ok": False, "error": "微信消息页启动超时，请重试。"}
            url = ready_file.read_text(encoding="ascii")
        opened = webbrowser.open(url, new=2)
        return {"ok": True, "opened": opened, "url": url, "saved_dir": str(media_dir)}
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "error": f"微信消息页启动失败。{exc}"}
    finally:
        if first_run and not opened:
            marker.unlink(missing_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("ready_file", type=Path)
    parser.add_argument("saved_dir", type=Path)
    args = parser.parse_args()
    serve(args.ready_file, args.saved_dir)
