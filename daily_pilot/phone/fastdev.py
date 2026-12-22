"""On-demand fastdev (`plfd.jar`): screenshots, taps and "has the screen settled" over 127.0.0.1, in milliseconds.

Protocol matches `apps/android-plfd/src/pl/fastdev/{Main,Server}.java`:
- Launch: `CLASSPATH=<jar> app_process / pl.fastdev.Main --port=N --token=<16+ chars> --idle=SEC`
- Framing: 4-byte big-endian unsigned length prefix + raw bytes.
- Auth: client sends token frame -> server replies `ok` frame.
- Commands: `ping`, `info`, `screenshot max=1 q=75 fmt=jpeg` (without `max=1` the picture is scaled down to 768 pixels),
  `tap x=X y=Y`, `swipe x1=.. y1=.. x2=.. y2=.. dur=..`, `key <name>` (these three answer `ok <frame number>`),
  `idle seq=N first=MS idle=MS timeout=MS` (waits on the phone until the picture stops changing).

Starting it costs about a second, so one that was started serves the commands that follow, also from other `daily-pilot`
runs: the address and token are kept in a file only this user can read, and it leaves the phone after 60 idle seconds.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import socket
import struct
import time
from pathlib import Path
from typing import Any

from daily_pilot.config import bin_dir, home_dir, load_config
from daily_pilot.phone.adb import find_adb, run_adb

REMOTE_DIR = "/data/local/tmp"
IDLE_SECONDS = 60
BLANK_BYTES = 16000        # a full-size JPEG below this is a black picture (screen off, protected window): let screencap decide


def send_frame(sock: socket.socket, payload: bytes) -> None:
    sock.sendall(struct.pack(">I", len(payload)) + payload)


def recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise EOFError("plfd connection closed")
        buf.extend(chunk)
    return bytes(buf)


def recv_frame(sock: socket.socket) -> bytes:
    header = recv_exact(sock, 4)
    (length,) = struct.unpack(">I", header)
    if length <= 0 or length > 32 * 1024 * 1024:
        raise ValueError(f"invalid plfd frame length: {length}")
    return recv_exact(sock, length)


def find_or_download_plfd() -> Path | None:
    from daily_pilot.phone.companion import find_bundled_artifact

    found = find_bundled_artifact("plfd.jar", "apps/android-plfd/out", "downloaded_plfd_version")
    if found:
        return found[0]
    cfg = load_config()
    repo = cfg.get("update", {}).get("github_repo", "jessepwj/daily-pilot")
    url = f"https://github.com/{repo}/releases/latest/download/plfd.jar"
    dest = bin_dir() / "plfd.jar"
    try:
        from daily_pilot.net import download

        download(url, dest, timeout=30)
        return dest
    except Exception:
        return None


def _state_file(serial: str) -> Path:
    return home_dir() / "cache" / "plfd" / (hashlib.sha256(serial.encode()).hexdigest()[:12] + ".json")


def _load(serial: str) -> dict[str, Any]:
    try:
        st = json.loads(_state_file(serial).read_text(encoding="utf-8"))
        return st if isinstance(st, dict) and st.get("local") and st.get("token") else {}
    except (OSError, ValueError):
        return {}


def _forget(serial: str, st: dict[str, Any]) -> None:
    try:
        run_adb(["forward", "--remove", f"tcp:{st['local']}"], serial=serial, timeout=4)
    except Exception:
        pass
    _state_file(serial).unlink(missing_ok=True)


def _open(st: dict[str, Any], timeout: float) -> socket.socket:
    sock = socket.create_connection(("127.0.0.1", int(st["local"])), timeout=timeout)
    try:
        sock.settimeout(timeout)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        send_frame(sock, str(st["token"]).encode("utf-8"))
        if recv_frame(sock) != b"ok":
            raise ValueError("plfd refused the token")
        return sock
    except Exception:
        sock.close()
        raise


def _start(serial: str) -> tuple[socket.socket, dict[str, Any]] | None:
    """Put the jar on the phone (once per version), start it detached, and connect."""
    jar = find_or_download_plfd()
    if not jar:
        return None
    remote = f"{REMOTE_DIR}/plfd-{hashlib.sha256(jar.read_bytes()).hexdigest()[:8]}.jar"
    if "ok" not in run_adb(["shell", f"test -f {remote} && echo ok"], serial=serial, timeout=6).stdout:
        if run_adb(["push", str(jar), remote], serial=serial, timeout=20).returncode != 0:
            return None
    token, port = secrets.token_hex(12), 30000 + secrets.randbelow(30000)
    run_adb(["shell", f"CLASSPATH={remote} nohup app_process / pl.fastdev.Main --port={port} --token={token} "
                      f"--idle={IDLE_SECONDS} >/dev/null 2>&1 &"], serial=serial, timeout=8)
    made = run_adb(["forward", "tcp:0", f"tcp:{port}"], serial=serial, timeout=5)
    if made.returncode != 0 or not made.stdout.strip().isdigit():
        return None
    st = {"local": int(made.stdout.strip()), "token": token, "at": time.time()}
    for _ in range(30):        # adb accepts the connection before the server listens, so a refused token frame means "not yet"
        time.sleep(0.1)
        try:
            sock = _open(st, 4.0)
        except (OSError, EOFError, ValueError):
            continue
        f = _state_file(serial)
        f.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(f, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(st, fh)
        return sock, st
    _forget(serial, st)
    return None


class LostReply(Exception):
    """A tap, swipe or key went out to the phone and no answer came back: it may or may not have happened."""


class Channel:
    """One connection to plfd on the phone. `start=False` only uses one that is already running."""

    def __init__(self, serial: str, start: bool = True) -> None:
        self.serial, self.sock, self.start, self.used = serial, None, start, time.monotonic()
        self._connect()

    def _connect(self) -> None:
        serial = self.serial
        if not find_adb():
            return
        st = _load(serial)
        if st:
            try:
                self.sock = _open(st, 4.0)
                self.used = time.monotonic() - IDLE_SECONDS      # it may have been waiting for long already: ask before relying on it
                return
            except (OSError, EOFError, ValueError):
                _forget(serial, st)
        if self.start:
            got = _start(serial)
            self.sock = got[0] if got else None

    def __enter__(self) -> "Channel":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def close(self) -> None:
        if self.sock is not None:
            self.sock.close()
            self.sock = None

    def call(self, command: str, timeout: float = 8.0, once: bool = False) -> bytes | None:
        """The answer, or None when the channel is gone or refused the command (the caller then uses plain adb).
        `once`: the command does something that must not be done twice, so a lost answer raises LostReply instead."""
        if self.sock is None:
            return None
        sent = False
        try:
            self.sock.settimeout(timeout)
            send_frame(self.sock, command.encode("utf-8"))
            sent = True
            out = recv_frame(self.sock)
            self.used = time.monotonic()
        except (OSError, EOFError, ValueError) as exc:
            self.close()
            if once and sent:
                raise LostReply(str(exc) or type(exc).__name__) from exc
            return None
        return None if out.startswith(b"ERR:") else out

    def act(self, command: str, takes_ms: int = 0) -> int | None:
        """tap / swipe / key. The number of the last frame before it (-1: unknown), or None when it was not done.
        Raises LostReply when it went out but no answer came back: doing it again by another way could send twice."""
        if self.sock is not None and time.monotonic() - self.used > IDLE_SECONDS - 15 and self.call("ping") is None:
            self._connect()          # the phone's side closes when nothing is asked for a while: that is not a lost answer
        out = self.call(command, timeout=8 + takes_ms / 1000, once=True)
        if out is None or not out.startswith(b"ok"):
            return None
        parts = out.split()
        return int(parts[1]) if len(parts) > 1 else -1

    def settle(self, seq: int, first_ms: int = 700, idle_ms: int = 200, timeout_ms: int = 3000) -> str:
        """Wait until the picture changed after frame `seq` and then stood still. "" when the phone cannot tell."""
        out = self.call(f"idle seq={seq} first={first_ms} idle={idle_ms} timeout={timeout_ms}", timeout=timeout_ms / 1000 + 3) if seq >= 0 else None
        word = out.split()[0].decode() if out else ""
        return word if word != "nomirror" else ""

    def screenshot(self, out_path: Path, quality: int = 80) -> bool:
        data = self.call(f"screenshot max=1 q={quality} fmt=jpeg", timeout=15)
        if not data or len(data) < BLANK_BYTES:
            return False
        out_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = out_path.with_name(out_path.name + ".part")
        tmp.write_bytes(data)
        tmp.replace(out_path)
        return True


def fast_screenshot(serial: str, out_path: Path, quality: int = 80) -> bool:
    """A full-size JPEG screenshot via plfd; returns False so callers can cleanly fall back to screencap."""
    try:
        with Channel(serial) as ch:
            return ch.screenshot(out_path, quality)
    except Exception:
        return False
