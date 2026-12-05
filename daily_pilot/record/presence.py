"""Cross-platform PC foreground activity presence sampler (Windows Win32 / macOS AppleScript)."""

from __future__ import annotations

import json
import platform
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any

from daily_pilot.config import load_config


def sample_foreground() -> dict[str, Any]:
    system = platform.system()
    now = datetime.now()
    app = ""
    title = ""

    if system == "Windows":
        try:
            import ctypes

            user32 = ctypes.windll.user32
            hwnd = user32.GetForegroundWindow()
            length = user32.GetWindowTextLengthW(hwnd)
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value.strip()
            app = title.split(" - ")[-1].strip() if " - " in title else title[:40]
        except Exception:
            pass
    elif system == "Darwin":
        try:
            p = subprocess.run(
                [
                    "osascript", "-e",
                    'tell application "System Events" to get name of first application process whose frontmost is true',
                ],
                capture_output=True,
                text=True,
                errors="replace",
                timeout=4,
            )
            if p.returncode == 0:
                app = p.stdout.strip()
        except Exception:
            pass

    return {
        "ts": int(now.timestamp()),
        "time": now.strftime("%H:%M:%S"),
        "app": app or "unknown",
        "title": title[:160],
        "platform": system,
    }


def record_presence_tick() -> dict[str, Any]:
    cfg = load_config()
    day = datetime.now().strftime("%Y-%m-%d")
    out_dir = Path(cfg["paths"]["data_dir"]).expanduser() / "pc"
    out_dir.mkdir(parents=True, exist_ok=True)
    fp = out_dir / f"{day}.jsonl"
    sample = sample_foreground()
    with fp.open("a", encoding="utf-8") as f:
        f.write(json.dumps(sample, ensure_ascii=False) + "\n")
    return {"ok": True, "file": str(fp), "sample": sample}
