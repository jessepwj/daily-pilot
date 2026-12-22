"""What Claude's desktop app writes down about messages, read from its own log.

Three things are nowhere else: which conversation the app really handed a message to, when it closed a turn, and which
messages it has taken but the model has not read yet. (Sent while a turn runs, a message is held until the model's next step, or until the end of
the turn when it was queued for later; the conversation's record gets it only then.) The log has no text, only length
and time. It is a convenience: with no log, or one that says other things, there is simply nothing to report.
"""

from __future__ import annotations

import os
import re
import threading
import time
from pathlib import Path
from typing import Any

_FIRST_READ = 3_000_000
_LINE_RE = re.compile(
    r"^(?P<at>\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) .*?(?:"
    r"LocalSessions\.sendMessage: sessionId=(?P<sent>[\w-]+), messageLength=(?P<size>\d+)(?:.*?imageCount=(?P<images>\d+))?(?:.*?priority=(?P<how>[\w()]+))?"
    r"|flushed held steers \((?P<read>\d+) .*? for (?P<read_by>[\w-]+)"
    r"|drained (?P<started>\d+) deferred send.* for (?P<started_in>[\w-]+)"
    r"|healthy cycle for (?P<over>[\w-]+) \("
    r"|LocalSessions\.cancelQueuedMessage: sessionId=(?P<cancelled>[\w-]+)"
    r"|LocalSessions\.promoteQueuedMessage: sessionId=(?P<promoted>[\w-]+)"
    r"|(?P<restart>Loaded \d+ persisted sessions)"
    r")",
    re.M,
)


class ClaudeLog:
    def __init__(self, paths: list[Path]) -> None:
        self.paths = [Path(p) for p in paths]
        self._lock = threading.Lock()
        self._at: dict[Path, tuple[int, int]] = {}  # file -> (inode, read up to)
        self._sent: list[dict[str, Any]] = []
        self._waiting: dict[str, list[dict[str, Any]]] = {}
        self._acting_on: dict[str, tuple[int, int]] = {}
        self._unsure: set[str] = set()
        self._over: dict[str, int] = {}

    def _update(self) -> None:
        for path in self.paths:
            try:
                st = path.stat()
                ino, pos = self._at.get(path, (st.st_ino, max(0, st.st_size - _FIRST_READ)))
                if ino != st.st_ino or st.st_size < pos:
                    pos = 0  # a new file took its place
                if st.st_size == pos:
                    continue
                with open(path, "rb") as f:
                    f.seek(pos)
                    raw = f.read()
            except OSError:
                continue
            raw = raw[: raw.rfind(b"\n") + 1]
            self._at[path] = (st.st_ino, pos + len(raw))
            for m in _LINE_RE.finditer(raw.decode("utf-8", "replace")):
                self._take(m)

    def _take(self, m: re.Match[str]) -> None:
        at_ms = int(time.mktime(time.strptime(m["at"], "%Y-%m-%d %H:%M:%S")) * 1000)
        if m["over"]:
            self._over[m["over"]] = at_ms
        elif m["sent"]:
            row = {
                "session": m["sent"],
                "at_ms": at_ms,
                "size": int(m["size"]),
                "images": int(m["images"] or 0),
                "how": m["how"] or "",
            }
            self._sent = [*self._sent[-199:], row]
            if row["how"] in ("next", "later"):
                self._waiting.setdefault(m["sent"], []).append(row)
            elif row["how"]:
                self._waiting.pop(m["sent"], None)  # it was idle: nothing held is left from before
        elif m["restart"]:
            self._waiting.clear()
        elif m["promoted"] or m["cancelled"]:
            # The line names the message by an id nothing else here has. We know which one when we pressed the button;
            # when somebody at the computer did, the list in the window has to tell.
            session = m["promoted"] or m["cancelled"]
            rows, ours = self._waiting.get(session, []), self._acting_on.pop(session, None)
            queued = [r for r in rows if r["how"] == "later"] or rows
            row = next((r for r in queued if (r["at_ms"], r["size"]) == ours), None)
            if row is None and len(queued) > 1:
                self._unsure.add(session)
            row = row or (queued[0 if m["promoted"] else -1] if queued else None)
            if row and m["cancelled"]:
                rows.remove(row)
            elif row:
                row["how"] = "next"
        else:
            # Either way the held ones are out; at the end of a turn that many queued ones start along with them.
            session, started = m["read_by"] or m["started_in"], int(m["started"] or 0)
            rows = [r for r in self._waiting.get(session, []) if r["how"] == "later"]
            self._waiting[session] = rows[started:]
            if not self._waiting[session]:
                self._unsure.discard(session)

    def sent(self, since_ms: int) -> list[dict[str, Any]]:
        """Messages the app handed to a conversation since then: session, at_ms, size (UTF-16 units), images, how."""
        with self._lock:
            self._update()
            return [dict(r) for r in self._sent if r["at_ms"] >= since_ms - 1000]

    def over(self, session: str) -> int:
        """When the app last closed a turn of this conversation (finished, stopped or failed); 0 when it is not known."""
        with self._lock:
            self._update()
            return self._over.get(session, 0)

    def waiting(self, session: str) -> list[dict[str, Any]]:
        """Messages held for the model's next step ("next") or the end of the turn ("later"), oldest first."""
        with self._lock:
            self._update()
            return [dict(r) for r in self._waiting.get(session, [])]

    def acting_on(self, session: str, at_ms: int, size: int) -> None:
        """The next message sent now or removed in this conversation is this one."""
        with self._lock:
            self._acting_on[session] = (at_ms, size)

    def unsure(self, session: str) -> bool:
        with self._lock:
            return session in self._unsure

    def settle(self, session: str, sizes: list[int]) -> list[dict[str, Any]]:
        """Given what the window lists as queued, drop what is gone. Returns the queued ones in the window's order."""
        with self._lock:
            self._update()
            rows = self._waiting.get(session, [])
            queued = [r for r in rows if r["how"] == "later"]
            if len(queued) != len(sizes):
                kept = []
                for size in sizes:
                    hit = next((r for r in queued if r["size"] == size and r not in kept), None)
                    kept += [hit] if hit else []
                queued = kept
            else:
                # The same number: only the order may differ.
                queued = sorted(queued, key=lambda r: sizes.index(r["size"]) if r["size"] in sizes else len(sizes))
            self._waiting[session] = [r for r in rows if r["how"] != "later"] + queued
            self._unsure.discard(session)
            return [dict(r) for r in queued]


def size_of(text: str) -> int:
    """Length the way the app counts it."""
    return len(text.encode("utf-16-le")) // 2


def app_dirs(home: Path, windows: bool) -> list[Path]:
    """Where the desktop app keeps its conversations. The one from the Microsoft Store sees a folder of its own instead
    of the usual one."""
    names = ("Claude", "Claude-3p")
    if not windows:
        return [home / "Library" / "Application Support" / n for n in names]
    roaming = Path(os.environ.get("APPDATA") or home / "AppData" / "Roaming")
    local = Path(os.environ.get("LOCALAPPDATA") or home / "AppData" / "Local")
    bases = [roaming, local, *(p / "LocalCache" / kind for p in sorted((local / "Packages").glob("*Claude*")) for kind in ("Roaming", "Local"))]
    return [b / n for b in bases for n in names]


def default_logs(home: Path, windows: bool) -> list[Path]:
    if windows:
        return [d / "logs" / "main.log" for d in app_dirs(home, True)]
    return [home / "Library" / "Logs" / n / "main.log" for n in ("Claude", "Claude-3p")]
