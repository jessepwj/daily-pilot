"""Automatic update. It is mandatory: there is no setting, command-line flag or environment variable that turns it off
(the one hook that skips it is for the test suite and CI, and only works there).

Every installed copy keeps itself, its AI skills and the phone app up to date without anybody being asked:

* Triggers: any `daily-pilot` command (through the update notice), and the scheduled collector tick. Both only start a
  detached background process (`daily-pilot update --check-bg`), which refreshes the version cache and, when a newer
  release (or something that has not caught up with the code, such as the skills or the phone app) is waiting, runs the
  same full update as `daily-pilot update`: code, dependencies, config migration, skills, phone app and helper jar.
* Safe by construction: one update at a time (a lock), never while the daily organizing run is going, a code step that
  is checked by importing the new code and rolled back when that fails (`updater.run_full_update`), and a failed target
  version is not tried again for a few hours.
* Never silent: the result is written to `update-log.jsonl` and announced once, in the next command's `update_notice`,
  so the AI tells the person what happened.
* Developer checkouts (a full clone or a worktree that is not a release install) are left alone, so that working
  trees with the maintainers' own commits are never moved. A release install is a copy without git, a shallow clone
  (`git clone --depth 1`, the documented way) or a checkout that was marked with `git config daily-pilot.release true`.

Only the phone app cannot be updated without the phone: it is pushed when the phone is reachable (ADB or the wireless
bridge) and kept pending until then (`pending_phone_apk_update`), and retried by the next background run.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from daily_pilot import REPO_ROOT, __version__
from daily_pilot.config import home_dir, load_config, load_state, update_state

RECHECK_SECONDS_NEWER = 1800        # a newer release is waiting: try again at most this often
RECHECK_SECONDS_DRIFT = 21600       # only something that has not caught up (skills, phone app): this often
FAIL_BACKOFF_SECONDS = 21600        # the same target failed: leave it alone for this long
SPAWN_GAP_SECONDS = 300             # never start the background process more often than this
LOCK_STALE_SECONDS = 1800
ORGANIZE_BUSY_SECONDS = 7200
MIN_CHECK_HOURS, MAX_CHECK_HOURS = 1.0, 24.0   # `update.check_interval_hours` cannot be used to push the checks out of reach


def test_mode() -> bool:
    return bool(os.environ.get("PYTEST_CURRENT_TEST") or os.environ.get("GITHUB_ACTIONS"))


def off_for_tests() -> bool:
    """The only way to skip it, and only inside the test suite or CI: there nothing is started in the background
    (the tests of this module switch it on again with DAILY_PILOT_TEST_AUTOUPDATE=1). Anywhere else this is False."""
    return test_mode() and os.environ.get("DAILY_PILOT_TEST_AUTOUPDATE") != "1"


def check_interval_seconds(cfg: dict[str, Any] | None = None) -> float:
    cfg = cfg if cfg is not None else load_config()
    try:
        hours = float((cfg.get("update") or {}).get("check_interval_hours", 12))
    except (TypeError, ValueError):
        hours = 12.0
    return min(max(hours, MIN_CHECK_HOURS), MAX_CHECK_HOURS) * 3600.0


# ----------------------------------------------------------------------------- what may be updated here


def _git(args: list[str]) -> str | None:
    try:
        out = subprocess.run(["git", *args], cwd=str(REPO_ROOT), capture_output=True, text=True, timeout=10)
        return out.stdout.strip() if out.returncode == 0 else None
    except Exception:
        return None


def is_release_install() -> bool:
    """A copy that is only ever moved forward to releases: no git, a shallow clone, or a checkout marked as one."""
    if not (REPO_ROOT / ".git").exists():
        return True
    if _git(["rev-parse", "--is-shallow-repository"]) == "true":
        return True
    return (_git(["config", "--get", "daily-pilot.release"]) or "").lower() == "true"


# ----------------------------------------------------------------------------- starting it


def spawn_background() -> bool:
    try:
        kwargs: dict[str, Any] = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "stdin": subprocess.DEVNULL}
        if os.name == "nt":
            kwargs["creationflags"] = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        else:
            kwargs["start_new_session"] = True
        subprocess.Popen([sys.executable, "-m", "daily_pilot", "update", "--check-bg"], **kwargs)
        return True
    except Exception:
        return False


def kick(cache: dict[str, Any], pending: dict[str, Any] | None) -> bool:
    """Start the background update when it is due. Never raises, never waits. `cache` is update-cache.json."""
    try:
        if off_for_tests():
            return False
        now = time.time()
        stale = now - float(cache.get("checked_at", 0) or 0) > check_interval_seconds()
        st = load_state()
        gap = RECHECK_SECONDS_NEWER if (pending and pending.get("newer")) else RECHECK_SECONDS_DRIFT
        retry = bool(pending) and now - float(st.get("auto_update_attempted_at") or 0) > gap
        if not (stale or retry):
            return False
        if now - float(st.get("auto_update_spawned_at") or 0) < SPAWN_GAP_SECONDS:
            return False
        update_state(auto_update_spawned_at=now)
        return spawn_background()
    except Exception:
        return False


def kick_from_schedule() -> bool:
    """For the scheduled collector tick: the same, reading the cache and the pending list itself."""
    try:
        from daily_pilot.version_check import _read_cache, pending_update

        cache = _read_cache()
        return kick(cache, pending_update(cache))
    except Exception:
        return False


# ----------------------------------------------------------------------------- doing it


def _lock_path() -> Path:
    return home_dir() / "update.lock"


def _take_lock() -> bool:
    p = _lock_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    for _ in range(2):
        try:
            fd = os.open(str(p), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, f"{os.getpid()} {time.time()}".encode())
            os.close(fd)
            return True
        except FileExistsError:
            try:
                if time.time() - p.stat().st_mtime > LOCK_STALE_SECONDS:
                    p.unlink()
                    continue
            except OSError:
                pass
            return False
        except OSError:
            return False
    return False


def _release_lock() -> None:
    try:
        _lock_path().unlink()
    except OSError:
        pass


def organizing_now() -> bool:
    try:
        p = home_dir() / "organize.lock"
        return p.exists() and time.time() - p.stat().st_mtime < ORGANIZE_BUSY_SECONDS
    except OSError:
        return False


def _log(entry: dict[str, Any]) -> None:
    try:
        with (home_dir() / "update-log.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _summary(report: dict[str, Any]) -> dict[str, Any]:
    steps = report.get("steps") or {}
    out: dict[str, Any] = {}
    code = steps.get("code") or {}
    if code:
        out["code"] = "changed" if code.get("changed") else ("skipped" if code.get("skipped") else "same")
    apk = steps.get("phone_apk") or {}
    if apk:
        out["phone_app"] = "pushed" if apk.get("ok") or apk.get("pushed") else ("pending" if apk.get("pending") else ("already" if apk.get("skipped") else "not_pushed"))
    return out


def maybe_update(manifest_url: str | None = None) -> dict[str, Any]:
    """Run the full update when something is pending and nothing is in the way. Returns what happened."""
    from daily_pilot.updater import run_full_update
    from daily_pilot.version_check import _read_cache, pending_update

    pend = pending_update(_read_cache())
    if not pend:
        return {"ok": True, "skipped": "nothing pending"}
    if not is_release_install():
        return {"ok": True, "skipped": "developer checkout: not moved automatically"}
    st = load_state()
    target = str(pend["remote_ver"]) if pend["newer"] else f"{__version__}+sync"
    now = time.time()
    if st.get("auto_update_failed_target") == target and now - float(st.get("auto_update_failed_at") or 0) < FAIL_BACKOFF_SECONDS:
        return {"ok": True, "skipped": f"{target} failed a moment ago; will be tried again later"}
    if organizing_now():
        return {"ok": True, "skipped": "the daily organizing run is going; will be tried again later"}
    if not _take_lock():
        return {"ok": True, "skipped": "another update is running"}
    started = datetime.now().isoformat(timespec="seconds")
    try:
        update_state(auto_update_attempted_at=now)
        try:
            report = run_full_update(manifest_url=manifest_url)
        except Exception as exc:     # the network, a full disk: a failed update, not a crash
            report = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        ok = bool(report.get("ok"))
        record = {
            "at": started, "from": __version__, "to": str(report.get("target_version") or target), "ok": ok,
            "error": str(report.get("error") or (report.get("steps", {}).get("code") or {}).get("error") or "") if not ok else "",
            "rolled_back": bool(report.get("rolled_back")), "steps": _summary(report),
            "notes": str((pend.get("notes") or ""))[:140], "announced": False,
        }
        _log({k: v for k, v in record.items() if k != "announced"})
        if ok:
            update_state(last_auto_update=record, auto_update_failed_target="", auto_update_failed_at=0)
        else:
            update_state(last_auto_update=record, auto_update_failed_target=target, auto_update_failed_at=time.time())
        return {"ok": ok, "target": target, "record": record}
    finally:
        _release_lock()


def run_background(manifest_url: str | None = None) -> dict[str, Any]:
    """What the detached `daily-pilot update --check-bg` process does: refresh the version cache, then update."""
    from daily_pilot.version_check import refresh_cache

    refresh_cache(manifest_url=manifest_url, timeout=8.0)
    try:
        return maybe_update(manifest_url)
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


# ----------------------------------------------------------------------------- telling the person


def take_announcement(mark: bool = True) -> dict[str, Any] | None:
    """The result of the latest automatic update, once (the next command's `update_notice`)."""
    rec = load_state().get("last_auto_update")
    if not isinstance(rec, dict) or rec.get("announced"):
        return None
    if mark:
        update_state(last_auto_update={**rec, "announced": True})
    notes = str(rec.get("notes") or "").strip()
    suffix = f" 亮点：{notes}" if notes else ""
    app = {"pushed": "手机 App 已更新", "pending": "手机 App 等手机连上电脑后更新", "already": "手机 App 没变"}.get((rec.get("steps") or {}).get("phone_app", ""), "")
    app = f"；{app}" if app else ""
    if rec.get("ok"):
        message = (f"[daily-pilot:update] [AUTO_UPDATED] 已自动更新：v{rec.get('from')} -> v{rec.get('to')}{app}。{suffix} "
                   "更新是自动的、强制的，不用问用户；在回复末尾告诉用户一声就行。")
        return {"update_available": False, "auto_updated": True, "from": rec.get("from"), "to": rec.get("to"), "notes": notes,
                "user_decision_rule": "不用问用户，回复末尾告诉他一句已自动更新到新版和亮点。", "message": message}
    why = str(rec.get("error") or "原因没有记录")[:200]
    rolled = "已退回原来的版本，" if rec.get("rolled_back") else ""
    message = (f"[daily-pilot:update] [AUTO_UPDATE_FAILED] 自动更新到 v{rec.get('to')} 没成功（{why}），{rolled}几个小时后会自动再试。"
               "回复末尾告诉用户一声；想马上再试可以运行 `daily-pilot update`，仍不行就把这条原因告诉用户。")
    return {"update_available": True, "auto_updated": False, "failed": True, "to": rec.get("to"), "error": why,
            "user_decision_rule": "不用问用户要不要更新；只需告诉他这次自动更新没成功和原因。", "message": message}
