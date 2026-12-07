"""The full tier: the engine under engine/ that organizes everything (all-day phone recording and places, computer,
WeChat, calls) twice a day. `daily-pilot full <command>` hands the rest of the command line to engine/full.py.

The engine keeps its own command line (setup, schedule, run, jobs, status, doctor, page) and its own config
(~/.config/personal-record/config.json); it does not update itself: it is part of this repository and moves with
`daily-pilot update`, which afterwards asks it to realign the scheduled jobs it installed (see after_update).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from typing import Any

from daily_pilot import REPO_ROOT

ENGINE = REPO_ROOT / "engine"
ENTRY = ENGINE / "full.py"
NOT_HERE = ("这份 Daily Pilot 用不了完整档：完整档要用 git 克隆装的 Daily Pilot（压缩包装的只更新简单档的程序，完整档那份 engine/ 跟不上）。"
            "简单档照常能用；要完整档，按 README「两档」一节用 git clone 重新装一份。")


def available() -> bool:
    """Only in a git clone: a zip install's update replaces only the simple tier's folders, so engine/ would fall
    behind the rest (and the full tier keeps files of its own there that a wholesale replace would wipe)."""
    return ENTRY.is_file() and (REPO_ROOT / ".git").exists()


def _env() -> dict[str, str]:
    env = dict(os.environ)
    env.setdefault("PYTHONUTF8", "1")
    return env


def run_cli(args: list[str]) -> int:
    """Run `full.py <args>` with this Python, passing its output and exit code straight through (full.py finds itself by
    its own path; the working directory stays the caller's so `--answers answers.json` means the file they are next to)."""
    if not available():
        print(NOT_HERE, file=sys.stderr)
        return 2
    try:
        return subprocess.call([sys.executable, str(ENTRY), *args], env=_env())     # the caller's directory: relative paths in args stay right
    except KeyboardInterrupt:
        return 130


def after_update(timeout: float = 600.0) -> dict[str, Any]:
    """After new code is in place: realign the full tier's scheduled jobs, but only where the full tier installed them.

    The engine decides that (a marker it writes on `schedule install`); hand-made launchd jobs are never touched.
    """
    if not available():
        return {"ok": True, "skipped": "no full tier in this install"}
    try:
        proc = subprocess.run([sys.executable, str(ENTRY), "after-update"], cwd=str(ENGINE), env=_env(),
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"ok": False, "error": f"full tier realign did not finish: {exc}"}
    lines = [x for x in (proc.stdout or "").splitlines() if x.strip()]
    try:
        out = json.loads(lines[-1]) if lines else {}
    except ValueError:
        out = {}
    if not isinstance(out, dict) or not out:
        return {"ok": proc.returncode == 0, "rc": proc.returncode, "error": (proc.stderr or proc.stdout or "")[-800:]}
    out.setdefault("ok", proc.returncode == 0)
    return out


def todos_doc(timeout: float = 60.0) -> dict[str, Any] | None:
    """The full tier's to-do ledger in the shape of the phone's todos.json (engine/scripts/phone_todos.py export).

    None when the full tier's phone to-dos are switched off (phone_todos.enabled) or the ledger cannot be read:
    then nothing is sent and the list on the phone stays as it is, rather than being replaced by an empty one.
    """
    script = ENGINE / "scripts" / "phone_todos.py"
    if not script.is_file():
        return None
    try:
        proc = subprocess.run([sys.executable, str(script), "export"], cwd=str(ENGINE), env=_env(),
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return None
    lines = [x for x in (proc.stdout or "").splitlines() if x.strip()]
    try:
        doc = json.loads(lines[-1]) if proc.returncode == 0 and lines else None
    except ValueError:
        return None
    return doc if isinstance(doc, dict) and doc.get("schema") == 1 and isinstance(doc.get("items"), list) else None
