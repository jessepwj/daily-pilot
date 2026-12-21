"""On-demand 14KB fastdev (`plfd.jar`) screenshot & input acceleration over 127.0.0.1.

Protocol matches `apps/android-plfd/src/pl/fastdev/{Main,Server}.java`:
- Launch: `CLASSPATH=/data/local/tmp/plfd.jar app_process / pl.fastdev.Main --port=N --token=<16+ chars> --idle=SEC`
- Framing: 4-byte big-endian unsigned length prefix + raw bytes.
- Auth: client sends token frame -> server replies `ok` frame.
- Commands: `ping`, `info`, `screenshot q=75 fmt=jpeg`, `tap x=X y=Y`, `swipe x1=.. y1=.. x2=.. y2=.. dur=..`, `key <name>`.
"""

from __future__ import annotations

import secrets
import socket
import struct
import subprocess
import time
import urllib.request
from pathlib import Path
from typing import Any

from daily_pilot import REPO_ROOT, __version__
from daily_pilot.config import bin_dir, load_config
from daily_pilot.phone.adb import find_adb, run_adb

REMOTE_JAR = "/data/local/tmp/plfd.jar"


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


def push_plfd(serial: str) -> bool:
    jar = find_or_download_plfd()
    if not jar:
        return False
    p = run_adb(["push", str(jar), REMOTE_JAR], serial=serial, timeout=20)
    return p.returncode == 0


def _run_plfd_command(serial: str, command: str, port: int = 27841, idle_sec: int = 20) -> bytes | None:
    adb = find_adb()
    if not adb:
        return None
    chk = run_adb(["shell", "test", "-f", REMOTE_JAR, "&&", "echo", "ok"], serial=serial, timeout=5)
    if "ok" not in chk.stdout:
        if not push_plfd(serial):
            return None

    token = secrets.token_hex(12)  # 24 chars (>= 16 required by Main.java)
    proc = subprocess.Popen(
        [
            adb, "-s", serial, "shell",
            f"CLASSPATH={REMOTE_JAR} app_process / pl.fastdev.Main --port={port} --token={token} --idle={idle_sec}",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        errors="replace",
    )
    try:
        run_adb(["forward", f"tcp:{port}", f"tcp:{port}"], serial=serial, timeout=5)
        # Wait briefly for plfd server socket to bind (adb forward accepts TCP before ART binds -> EOFError!)
        for _ in range(18):
            if proc.poll() is not None:
                return None
            time.sleep(0.12)
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=4.0) as sock:
                    sock.settimeout(6.0)
                    send_frame(sock, token.encode("utf-8"))
                    auth_reply = recv_frame(sock)
                    if auth_reply != b"ok":
                        return None
                    send_frame(sock, command.encode("utf-8"))
                    return recv_frame(sock)
            except (OSError, EOFError, ValueError):
                continue
        return None
    except Exception:
        return None
    finally:
        try:
            proc.terminate()
            proc.wait(timeout=2)
        except Exception:
            proc.kill()
        try:
            run_adb(["forward", "--remove", f"tcp:{port}"], serial=serial, timeout=4)
        except Exception:
            pass


def fast_screenshot(serial: str, out_path: Path, quality: int = 80) -> bool:
    """Take a fast JPEG screenshot via plfd; returns False so callers can cleanly fall back to screencap."""
    data = _run_plfd_command(serial, f"screenshot q={quality} fmt=jpeg")
    if not data or data.startswith(b"ERR:") or len(data) < 1000:
        return False
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(data)
    return True
