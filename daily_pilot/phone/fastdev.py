"""On-demand 14KB fastdev (`plfd.jar`) screenshot & input acceleration over 127.0.0.1."""

from __future__ import annotations

import secrets
import socket
import subprocess
import time
import urllib.request
from pathlib import Path
from typing import Any

from daily_pilot import REPO_ROOT, __version__
from daily_pilot.config import bin_dir, load_config
from daily_pilot.phone.adb import find_adb, run_adb

REMOTE_JAR = "/data/local/tmp/plfd.jar"


def find_or_download_plfd() -> Path | None:
    for cand in (
        bin_dir() / "plfd.jar",
        REPO_ROOT / "dist" / "plfd.jar",
        REPO_ROOT / "apps" / "android-plfd" / "out" / "plfd.jar",
    ):
        if cand.is_file():
            return cand
    cfg = load_config()
    repo = cfg.get("update", {}).get("github_repo", "jessepwj/daily-pilot")
    url = f"https://github.com/{repo}/releases/latest/download/plfd.jar"
    dest = bin_dir() / "plfd.jar"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": f"daily-pilot/{__version__}"})
        with urllib.request.urlopen(req, timeout=30) as resp, dest.open("wb") as out:
            out.write(resp.read())
        return dest
    except Exception:
        return None


def push_plfd(serial: str) -> bool:
    jar = find_or_download_plfd()
    if not jar:
        return False
    p = run_adb(["push", str(jar), REMOTE_JAR], serial=serial, timeout=20)
    return p.returncode == 0


def fast_screenshot(serial: str, out_path: Path, quality: int = 75) -> bool:
    """Take a fast JPEG screenshot via plfd; returns False so callers can cleanly fall back to screencap."""
    adb = find_adb()
    if not adb:
        return False
    chk = run_adb(["shell", "test", "-f", REMOTE_JAR, "&&", "echo", "ok"], serial=serial, timeout=5)
    if "ok" not in chk.stdout:
        if not push_plfd(serial):
            return False

    token = secrets.token_hex(8)
    port = 27841
    proc = subprocess.Popen(
        [
            adb, "-s", serial, "shell",
            f"CLASSPATH={REMOTE_JAR} app_process / pl.fastdev.Main {port} {token} 15",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        run_adb(["forward", f"tcp:{port}", f"tcp:{port}"], serial=serial, timeout=5)
        time.sleep(0.35)
        with socket.create_connection(("127.0.0.1", port), timeout=4.0) as sock:
            sock.sendall(f"{token}\nSHOT {quality}\nQUIT\n".encode("ascii"))
            header = b""
            while b"\n" not in header:
                chunk = sock.recv(256)
                if not chunk:
                    return False
                header += chunk
            line, rest = header.split(b"\n", 1)
            parts = line.decode("ascii", errors="ignore").split()
            if len(parts) < 2 or parts[0] != "OK":
                return False
            size = int(parts[1])
            buf = bytearray(rest)
            while len(buf) < size:
                chunk = sock.recv(min(65536, size - len(buf)))
                if not chunk:
                    break
                buf.extend(chunk)
            if len(buf) >= size and size > 1000:
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_bytes(bytes(buf[:size]))
                return True
        return False
    except Exception:
        return False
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
