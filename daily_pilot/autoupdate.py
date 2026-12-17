"""Automatic update. It is mandatory: there is no setting, command-line flag or environment variable that turns it off
(the one hook that skips it is for the test suite and CI, and only works there).

Every installed copy keeps itself, its AI skills and the phone app up to date without anybody being asked:

* Triggers: any `daily-pilot` command (through the update notice), and the scheduled collector tick. Both only start a
  detached background process (`daily-pilot update --check-bg`), which refreshes the version cache and, when a newer
  release (or something that has not caught up with the code, such as the skills or the phone app) is waiting, runs the
  same full update as `daily-pilot update`: code, dependencies, config migration, skills, phone app and helper jar.
* Safe by construction: one update at a time (a lock the manual `daily-pilot update` takes too), never while the daily
  organizing run is going, the new code must start (checked in a fresh interpreter) or the old code is put back, a
  failed target version is not tried again for a few hours, and a run that could not reach GitHub is not a failure.
* Unattended means direct: the background run talks to github.com only. The third-party download mirrors (for places
  where GitHub is slow or blocked) are used by the manual `daily-pilot update` only, because a mirror that can hand
  an unattended install its code would be a way into every machine. When GitHub cannot be reached the notice tells the
  AI to run `daily-pilot update` itself (no question to the user).
* Never silent: the result is written to `update-log.jsonl` and announced once, in the next command's `update_notice`,
  so the AI tells the person what happened. Nothing is announced when nothing changed.
* Only release installs are moved by the background run: a shallow clone (`git clone --depth 1`, the documented way)
  or a checkout marked with `git config daily-pilot.release true`. A copy without git (a downloaded ZIP) is not
  replaced unattended (the files cannot be verified or put back); its notice tells the AI to run `daily-pilot update`.
  A full clone or worktree (a developer's, with their own commits) is never moved.

The phone app cannot be updated without the phone: it is pushed when the phone is reachable (ADB or the wireless
bridge) and kept pending until then (`pending_phone_apk_update`), and retried by a later background run.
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
from daily_pilot.config import edit_state, home_dir, load_config, load_state, update_state

RECHECK_SECONDS_NEWER = 1800        # a newer release is waiting: try again at most this often
RECHECK_SECONDS_DRIFT = 43200       # only something that has not caught up (skills, phone app): this often
RECHECK_SECONDS_OFFLINE = 21600     # GitHub could not be reached: look again after this long
FAIL_BACKOFF_SECONDS = 21600        # the same target failed: leave it alone for this long
SPAWN_GAP_SECONDS = 300             # never start the background process more often than this
LOCK_STALE_SECONDS = 1800
ORGANIZE_BUSY_SECONDS = 7200
MIN_CHECK_HOURS, MAX_CHECK_HOURS = 1.0, 24.0   # `update.check_interval_hours` cannot be used to push the checks out of reach

_OFFLINE_WORDS = ("could not resolve host", "failed to connect", "could not connect", "timed out", "没完成", "connection reset",
                  "connection refused", "connection closed", "recv failure", "ssl_error_syscall", "early eof", "operation too slow",
                  "urlopen error", "network is unreachable", "name or service not known", "getaddrinfo", "nodename nor servname",
                  "取不到")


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


def _past(value: Any, now: float | None = None) -> float:
    """A timestamp from the state file as "when it happened": one that lies in the future (a clock that was wrong
    once) counts as never, so it cannot hold the update off for ever."""
    now = time.time() if now is None else now
    try:
        v = float(value or 0)
    except (TypeError, ValueError):
        return 0.0
    return v if v <= now else 0.0


def looks_offline(text: str) -> bool:
    t = (text or "").lower()
    return any(w in t for w in _OFFLINE_WORDS)


# ----------------------------------------------------------------------------- what may be updated here


def _git(args: list[str]) -> str | None:
    try:
        out = subprocess.run(["git", *args], cwd=str(REPO_ROOT), capture_output=True, text=True, timeout=10)
        return out.stdout.strip() if out.returncode == 0 else None
    except Exception:
        return None


def install_kind() -> str:
    """"release" (moved by the background update), "zip" (no git: told to run `daily-pilot update`), "developer"."""
    if not (REPO_ROOT / ".git").exists():
        return "zip"
    if _git(["rev-parse", "--is-shallow-repository"]) == "true":
        return "release"
    if (_git(["config", "--get", "daily-pilot.release"]) or "").lower() == "true":
        return "release"
    return "developer"


def is_release_install() -> bool:
    return install_kind() == "release"


# ----------------------------------------------------------------------------- starting it


def spawn_background() -> bool:
    try:
        kwargs: dict[str, Any] = {
            "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "stdin": subprocess.DEVNULL,
            "cwd": str(Path.home()),                                  # `-m` must not pick the code up from wherever the caller stands
            "env": {**os.environ, "PYTHONPATH": str(REPO_ROOT)},
        }
        if os.name == "nt":
            kwargs["creationflags"] = 0x08000000 | 0x00000200         # CREATE_NO_WINDOW (also for what it starts) | CREATE_NEW_PROCESS_GROUP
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
        st = load_state()
        stale = now - _past(cache.get("checked_at"), now) > check_interval_seconds()
        if pending and install_kind() != "release":
            pending = None                    # a background run cannot do anything for this copy: do not start one for it
        offline = now - _past(st.get("auto_update_offline_at"), now) < RECHECK_SECONDS_OFFLINE
        gap = RECHECK_SECONDS_OFFLINE if offline else (RECHECK_SECONDS_NEWER if (pending and pending.get("newer")) else RECHECK_SECONDS_DRIFT)
        retry = bool(pending) and now - _past(st.get("auto_update_attempted_at"), now) > gap
        if not (stale or retry):
            return False
        if now - _past(st.get("auto_update_spawned_at"), now) < SPAWN_GAP_SECONDS:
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
            os.write(fd, f"{os.getpid()}".encode())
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
    p = _lock_path()
    try:
        if p.read_text(encoding="utf-8").strip() == str(os.getpid()):      # never remove somebody else's
            p.unlink()
    except OSError:
        pass


def run_locked(fn: Any) -> dict[str, Any]:
    """Run `fn` (an update) while holding the update lock: the manual `daily-pilot update` and the background run
    never work on the same checkout at once."""
    if not _take_lock():
        return {"ok": False, "error": "另一个更新正在进行（update.lock），稍后再试。"}
    try:
        return fn()
    finally:
        _release_lock()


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
        out["phone_app"] = ("needs_tap" if apk.get("needs_tap") else "pushed" if apk.get("ok") or apk.get("pushed")
                            else ("pending" if apk.get("pending") else ("already" if apk.get("skipped") else "not_pushed")))
    return out


def maybe_update(manifest_url: str | None = None) -> dict[str, Any]:
    """Run the full update when something is pending and nothing is in the way. Returns what happened."""
    from daily_pilot import net
    from daily_pilot.updater import run_full_update, version_on_disk
    from daily_pilot.version_check import _read_cache, pending_update

    pend = pending_update(_read_cache())
    if not pend:
        return {"ok": True, "skipped": "nothing pending"}
    now = time.time()
    update_state(auto_update_attempted_at=now)             # whatever happens below counts as a try: no start-up on every command
    kind = install_kind()
    if kind != "release":
        return {"ok": True, "skipped": f"{kind} install: the background update does not move it"}
    st = load_state()
    target = str(pend["remote_ver"]) if pend["newer"] else f"{__version__}+sync"
    if st.get("auto_update_failed_target") == target and now - _past(st.get("auto_update_failed_at"), now) < FAIL_BACKOFF_SECONDS:
        return {"ok": True, "skipped": f"{target} failed a moment ago; will be tried again later"}
    if organizing_now():
        return {"ok": True, "skipped": "the daily organizing run is going; will be tried again later"}
    if not _take_lock():
        return {"ok": True, "skipped": "another update is running"}
    started = datetime.now().isoformat(timespec="seconds")
    try:
        net.DIRECT_ONLY = True                             # unattended: github.com only, no third-party mirror
        try:
            report = run_full_update(manifest_url=manifest_url)
        except Exception as exc:                           # the network, a full disk: a failed update, not a crash
            report = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        finally:
            net.DIRECT_ONLY = False
        ok = bool(report.get("ok"))
        error = "" if ok else str(report.get("error") or (report.get("steps", {}).get("code") or {}).get("error") or "")
        disk = version_on_disk()
        if ok and pend["newer"] and disk and disk != str(pend["remote_ver"]):
            ok, error = False, f"代码没能更新到 v{pend['remote_ver']}（停在 v{disk}，新版的标签没取到或比这份旧）"
        summary = _summary(report)
        prev = st.get("last_auto_update") if isinstance(st.get("last_auto_update"), dict) else {}
        tap_said = (prev.get("steps") or {}).get("phone_app") == "needs_tap" and bool(prev.get("announced"))    # the same wait for a tap is said once
        changed = bool(disk and disk != __version__) or summary.get("phone_app") == "pushed" or (summary.get("phone_app") == "needs_tap" and not tap_said)
        offline = (not ok) and looks_offline(error)
        to = disk or str(pend["remote_ver"])
        repeat = (not ok) and prev.get("to") == to and prev.get("ok") is False and bool(prev.get("announced"))
        record = {
            "at": started, "from": __version__, "to": to, "ok": ok, "error": error,
            "rolled_back": bool(report.get("rolled_back")), "steps": summary, "warnings": list(report.get("warnings") or []),
            "notes": str((pend.get("notes") or ""))[:140],
            "announced": bool((ok and not changed) or offline or repeat),      # nothing changed / could not reach GitHub / the same failure again: no news
        }
        _log({k: v for k, v in record.items() if k != "announced"} | ({"offline": True} if offline else {}))
        if ok:
            update_state(last_auto_update=record, auto_update_failed_target="", auto_update_failed_at=0, auto_update_offline_at=0)
        elif offline:
            update_state(auto_update_offline_at=time.time())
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
    try:
        if mark:
            with edit_state() as st:                     # read and mark in one step: a result written meanwhile is not lost
                rec = st.get("last_auto_update")
                if not isinstance(rec, dict) or rec.get("announced"):
                    return None
                st["last_auto_update"] = {**rec, "announced": True}
        else:
            rec = load_state().get("last_auto_update")
            if not isinstance(rec, dict) or rec.get("announced"):
                return None
    except Exception:
        return None
    notes = str(rec.get("notes") or "").strip()
    suffix = f" 亮点：{notes}" if notes else ""
    app = {"pushed": "手机 App 已更新", "pending": "手机 App 等手机连上电脑后更新", "already": "手机 App 没变",
           "needs_tap": "手机 App 的新版已发到手机，但要在手机上点一下通知「Daily Pilot 新版已准备好」里的安装（或系统确认框）才装上，请告诉用户，或用 daily-pilot phone look / tap 帮他点"}.get((rec.get("steps") or {}).get("phone_app", ""), "")
    app = f"；{app}" if app else ""
    warn = ("；有一步没做完（" + "；".join(str(w) for w in rec.get("warnings") or [])[:160] + "），下次会自动补") if rec.get("warnings") else ""
    if rec.get("ok"):
        message = (f"[daily-pilot:update] [AUTO_UPDATED] 已自动更新：v{rec.get('from')} -> v{rec.get('to')}{app}{warn}。{suffix} "
                   "更新是自动的、强制的，不用问用户；在回复末尾告诉用户一声就行。")
        return {"update_available": False, "auto_updated": True, "from": rec.get("from"), "to": rec.get("to"), "notes": notes,
                "user_decision_rule": "不用问用户，回复末尾告诉他一句已自动更新到新版和亮点。", "message": message}
    why = str(rec.get("error") or "原因没有记录")[:200]
    rolled = "已退回原来的版本，" if rec.get("rolled_back") else ""
    message = (f"[daily-pilot:update] [AUTO_UPDATE_FAILED] 自动更新到 v{rec.get('to')} 没成功（{why}），{rolled}几个小时后会自动再试。"
               "回复末尾告诉用户一声；想马上再试可以运行 `daily-pilot update`，仍不行就把这条原因告诉用户。")
    return {"update_available": True, "auto_updated": False, "failed": True, "to": rec.get("to"), "error": why,
            "user_decision_rule": "不用问用户要不要更新；只需告诉他这次自动更新没成功和原因。", "message": message}
