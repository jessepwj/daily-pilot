"""Hand messages to the Codex desktop app through Codex's own shared message queue.

`codex app-server` speaks a documented JSON protocol; `thread/queue/add` stores a message for a thread in
~/.codex/queue_*.sqlite and whichever Codex has that thread loaded (the desktop app) picks it up as a normal user
message. The app's own link codex://threads/wake/<id> makes it load a thread that has something queued, without showing
or switching a window. Our own short-lived app-server only writes the queue entry: it never runs a turn, so the work
still happens in the desktop app.
"""

from __future__ import annotations

import contextlib
import json
import os
import platform
import queue
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

_BUNDLED = "Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex"


class CodexQueueError(RuntimeError):
    pass


class CodexNoAnswer(CodexQueueError):
    """The request went out but nothing came back, so it may have been carried out."""


def codex_binary() -> str:
    """Prefer the command line that ships inside the desktop app, so both speak the same version."""
    if platform.system() == "Darwin":
        for app in ("/Applications/ChatGPT.app", "/Applications/Codex.app", str(Path.home() / "Applications/ChatGPT.app")):
            p = Path(app) / _BUNDLED
            if p.is_file() and os.access(p, os.X_OK):
                return str(p)
    return shutil.which("codex") or ""


class _AppServer:
    def __init__(self, binary: str, codex_home: Path, timeout: float = 12.0) -> None:
        env = dict(os.environ)
        env["CODEX_HOME"] = str(codex_home)
        self.deadline = time.monotonic() + timeout
        self.proc = subprocess.Popen(
            [binary, "app-server"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            cwd=tempfile.gettempdir(),
            env=env,
        )
        self._n = 0
        self._lines: queue.Queue[str | None] = queue.Queue()
        threading.Thread(target=self._pump, daemon=True, name="codex-queue-read").start()

    def _pump(self) -> None:
        try:
            for line in self.proc.stdout:  # type: ignore[union-attr]
                self._lines.put(line)
        except (OSError, ValueError):
            pass
        self._lines.put(None)

    def _write(self, obj: dict[str, Any]) -> None:
        try:
            self.proc.stdin.write(json.dumps(obj, ensure_ascii=False) + "\n")  # type: ignore[union-attr]
            self.proc.stdin.flush()  # type: ignore[union-attr]
        except (OSError, ValueError) as exc:
            raise CodexQueueError(f"Codex 本地服务已退出：{exc}") from exc

    def call(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        self._n += 1
        me = self._n
        self._write({"id": me, "method": method, "params": params})
        while True:
            left = self.deadline - time.monotonic()
            if left <= 0:
                raise CodexNoAnswer(f"Codex 本地服务超时：{method}")
            try:
                line = self._lines.get(timeout=left)
            except queue.Empty:
                raise CodexNoAnswer(f"Codex 本地服务超时：{method}") from None
            if line is None:
                raise CodexNoAnswer("Codex 本地服务已退出")
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            if obj.get("id") != me or "method" in obj:
                continue
            if obj.get("error"):
                raise CodexQueueError(str((obj["error"] or {}).get("message") or obj["error"])[:240])
            return obj.get("result") or {}

    def close(self) -> None:
        with contextlib.suppress(OSError, ValueError):
            self.proc.stdin.close()  # type: ignore[union-attr]
        try:
            self.proc.wait(timeout=1.5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=2)
        with contextlib.suppress(OSError, ValueError):
            self.proc.stdout.close()  # type: ignore[union-attr]


@contextlib.contextmanager
def app_server(codex_home: Path, timeout: float = 12.0):
    binary = codex_binary()
    if not binary:
        raise CodexQueueError("没找到 Codex 命令行")
    srv = _AppServer(binary, codex_home, timeout=timeout)
    try:
        try:
            srv.call(
                "initialize",
                {
                    "clientInfo": {"name": "daily_pilot", "title": "Daily Pilot", "version": "1"},
                    "capabilities": {"experimentalApi": True},
                },
            )
        except CodexNoAnswer as exc:
            raise CodexQueueError(str(exc)) from exc
        srv._write({"method": "initialized"})
        yield srv
    finally:
        srv.close()


def add(codex_home: Path, thread_id: str, text: str, images: list[str] | None, client_id: str) -> str:
    """Queue one message and return its queue id."""
    items: list[dict[str, Any]] = []
    if text:
        items.append({"type": "text", "text": text, "text_elements": []})
    for p in images or []:
        items.append({"type": "localImage", "path": str(p)})
    with app_server(codex_home) as srv:
        res = srv.call("thread/queue/add", {"threadId": thread_id, "input": items, "clientUserMessageId": client_id})
    qid = str((res.get("queuedSubmission") or {}).get("id") or "")
    if not qid:
        raise CodexQueueError("Codex 没有返回排队编号")
    return qid


def start_thread(codex_home: Path, name: str, cwd: str, settings: dict[str, Any]) -> str:
    """Create an empty thread the desktop app can load, and return its id."""
    with app_server(codex_home) as srv:
        tid = str((srv.call("thread/start", {"cwd": cwd, "threadSource": "user"}).get("thread") or {}).get("id") or "")
        if not tid:
            raise CodexQueueError("Codex 没有返回会话编号")
        # Naming is what writes the thread to disk; settings given any earlier are lost with this process.
        srv.call("thread/name/set", {"threadId": tid, "name": name})
        if settings:
            srv.call("thread/settings/update", {"threadId": tid, **settings})
    return tid


def wake(thread_id: str) -> None:
    """Ask the desktop app to load a thread with something in its queue. Its windows stay as they are."""
    if platform.system() == "Darwin":
        subprocess.run(["open", "-g", f"codex://threads/wake/{thread_id}"], capture_output=True, timeout=8)
    elif platform.system() == "Windows":
        import winreg

        with contextlib.suppress(OSError):  # no app for such links: nothing to wake, and nothing to ask the user about
            winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, r"codex\shell\open\command"))
            os.startfile(f"codex://threads/wake/{thread_id}")  # type: ignore[attr-defined]


def delete(codex_home: Path, thread_id: str, queue_id: str) -> bool:
    """Take a message back. False when Codex already picked it up."""
    if not is_pending(codex_home, queue_id):
        return False
    with app_server(codex_home) as srv:
        srv.call("thread/queue/delete", {"threadId": thread_id, "queuedSubmissionId": queue_id})
    return True


def models(codex_home: Path) -> list[tuple[str, str]]:
    """[(name shown in the app, id)]"""
    with app_server(codex_home, timeout=10.0) as srv:
        res = srv.call("model/list", {})
    rows = [(str(m.get("displayName") or m.get("id") or ""), str(m.get("model") or m.get("id") or "")) for m in res.get("data") or [] if not m.get("hidden")]
    return [r for r in rows if r[0] and r[1]]


def _queue_db(codex_home: Path) -> Path | None:
    hits = sorted(codex_home.glob("queue_*.sqlite"), key=lambda p: p.name, reverse=True)
    return hits[0] if hits else None


def is_pending(codex_home: Path, queue_id: str) -> bool:
    """Still waiting for the desktop app? Read straight from the queue: cheap enough to poll."""
    db = _queue_db(codex_home)
    if not db:
        return False
    with contextlib.closing(sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=1.5)) as con:
        return con.execute("SELECT 1 FROM queued_items WHERE id=?", (queue_id,)).fetchone() is not None


def pending(codex_home: Path, thread_id: str) -> list[dict[str, Any]]:
    """What waits in this thread's queue, sent from the phone or typed in the app."""
    db = _queue_db(codex_home)
    if not db:
        return []
    out = []
    with contextlib.closing(sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=1.5)) as con:
        rows = con.execute(
            "SELECT id, payload_json, created_at_ms FROM queued_items WHERE thread_id=? ORDER BY queue_order, created_at_ms LIMIT 20", (thread_id,)
        ).fetchall()
    for qid, payload, at in rows:
        try:
            parts = ((json.loads(payload) or {}).get("UserInput") or {}).get("content") or []
        except (json.JSONDecodeError, AttributeError):
            parts = []
        text = "\n".join(str(p.get("text") or "") for p in parts if isinstance(p, dict) and p.get("type") == "text").strip()
        out.append({"id": str(qid), "text": text, "images": sum(1 for p in parts if "mage" in str((p or {}).get("type"))), "at_ms": int(at or 0)})
    return out


def wait_taken(codex_home: Path, queue_id: str, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while True:
        if not is_pending(codex_home, queue_id):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.1)
