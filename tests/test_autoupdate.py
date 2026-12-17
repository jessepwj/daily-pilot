"""Automatic update is mandatory: it starts by itself, cannot be switched off, is safe to repeat, and says what it did."""

from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest

from daily_pilot import autoupdate, config, updater, version_check


@pytest.fixture()
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    h = tmp_path / "home"
    monkeypatch.setenv("HOME", str(tmp_path / "user"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "user"))
    monkeypatch.setenv("DAILY_PILOT_HOME", str(h))
    monkeypatch.setenv("DAILY_PILOT_TEST_AUTOUPDATE", "1")      # these tests are about the automatic part
    monkeypatch.delenv("DAILY_PILOT_NO_BG_UPDATE_CHECK", raising=False)
    h.mkdir(parents=True)
    return h


def write_cache(version: str, checked_ago: float = 0.0, notes: str = "新功能") -> None:
    version_check.cache_path().write_text(json.dumps({
        "checked_at": time.time() - checked_ago, "ok": True, "error": "",
        "manifest": {"version": version, "tag": f"v{version}", "notes": notes, "components": {"android_apk_version": "1.0.0"}},
    }), encoding="utf-8")


NEWER = {"newer": True, "remote_ver": "99.0.0", "reasons": ["核心工具 x -> 99.0.0"], "notes": "新功能"}


# ----------------------------------------------------------------------------- starting it


def test_it_starts_by_itself_when_the_cache_is_old_or_something_is_pending(home, monkeypatch) -> None:
    spawned: list[int] = []
    monkeypatch.setattr(autoupdate, "spawn_background", lambda: spawned.append(1) or True)
    assert autoupdate.kick({"checked_at": time.time()}, None) is False            # fresh cache, nothing pending: nothing to do
    assert autoupdate.kick({"checked_at": 0}, None) is True                       # stale cache: look again, and update if needed
    assert spawned == [1]
    assert autoupdate.kick({"checked_at": 0}, None) is False                      # but not in a loop: one start per few minutes
    config.update_state(auto_update_spawned_at=0)
    assert autoupdate.kick({"checked_at": time.time()}, NEWER) is True            # a newer release is waiting and was not tried lately
    config.update_state(auto_update_spawned_at=0, auto_update_attempted_at=time.time())
    assert autoupdate.kick({"checked_at": time.time()}, NEWER) is False           # tried a minute ago
    assert spawned == [1, 1]


def test_inside_the_tests_nothing_is_started_unless_a_test_asks(home, monkeypatch) -> None:
    monkeypatch.delenv("DAILY_PILOT_TEST_AUTOUPDATE")
    monkeypatch.setattr(autoupdate, "spawn_background", lambda: pytest.fail("a test must not start a background update"))
    assert autoupdate.kick({"checked_at": 0}, NEWER) is False


def test_nothing_the_user_or_an_ai_can_set_turns_it_off(home, monkeypatch) -> None:
    spawned: list[int] = []
    monkeypatch.setattr(autoupdate, "spawn_background", lambda: spawned.append(1) or True)
    monkeypatch.delenv("PYTEST_CURRENT_TEST")                                      # outside the test suite
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    monkeypatch.delenv("DAILY_PILOT_TEST_AUTOUPDATE")
    monkeypatch.setenv("DAILY_PILOT_NO_BG_UPDATE_CHECK", "1")                      # the old environment switch
    config.save_config({"update": {"auto": False, "auto_remind": False, "check_interval_hours": 100000}}, backup=False)
    assert autoupdate.kick({"checked_at": time.time() - 25 * 3600}, None) is True  # the interval is capped at a day
    assert spawned == [1]
    assert autoupdate.check_interval_seconds() == 24 * 3600
    config.save_config({"update": {"check_interval_hours": 0}}, backup=False)
    assert autoupdate.check_interval_seconds() == 3600


def test_the_notice_starts_it_and_the_scheduled_tick_does_too(home, monkeypatch) -> None:
    write_cache("99.0.0", checked_ago=0)
    seen: list[Any] = []
    monkeypatch.setattr(autoupdate, "kick", lambda cache, pend: seen.append(pend) or True)
    notice = version_check.get_update_notice(allow_bg_refresh=True)
    assert seen and seen[0]["newer"] is True
    assert notice["update_available"] is True and "不用问用户" in notice["message"] and "99.0.0" in notice["message"]
    seen.clear()
    version_check.get_update_notice(allow_bg_refresh=False)                        # `check-update` does not start anything itself
    assert seen == []
    from daily_pilot.record import collector

    config.config_path().write_text("{", encoding="utf-8")                          # the tick stops at once on this, the kick comes first
    monkeypatch.setattr(autoupdate, "kick_from_schedule", lambda: seen.append("tick"))
    assert collector.run_collect_tick()["code"] == "ERR_COLLECT_CONFIG" and seen == ["tick"]


def test_hiding_the_reminders_does_not_stop_the_update(home, monkeypatch) -> None:
    write_cache("99.0.0")
    seen: list[Any] = []
    monkeypatch.setattr(autoupdate, "kick", lambda cache, pend: seen.append(pend) or True)
    config.save_config({"update": {"auto_remind": False}}, backup=False)
    assert version_check.get_update_notice(allow_bg_refresh=True) is None          # no notice...
    assert seen and seen[0]["newer"] is True                                       # ...and the update was still started


def test_the_background_command_refreshes_the_cache_then_updates(home, monkeypatch) -> None:
    from daily_pilot import cli

    calls: list[str] = []
    monkeypatch.setattr(autoupdate, "run_background", lambda manifest_url=None: calls.append("run") or {})
    assert cli.main(["update", "--check-bg"]) == 0 and calls == ["run"]
    monkeypatch.undo()
    monkeypatch.setenv("DAILY_PILOT_HOME", str(home))
    monkeypatch.setattr(version_check, "refresh_cache", lambda **kw: calls.append("refresh") or {})
    monkeypatch.setattr(autoupdate, "maybe_update", lambda manifest_url=None: calls.append("maybe") or {"ok": True})
    autoupdate.run_background()
    assert calls[-2:] == ["refresh", "maybe"]


# ----------------------------------------------------------------------------- doing it


def patch_pending(monkeypatch, pending=NEWER) -> None:
    monkeypatch.setattr(version_check, "pending_update", lambda cache=None: dict(pending) if pending else None)
    monkeypatch.setattr(autoupdate, "is_release_install", lambda: True)


def test_an_update_runs_once_is_logged_and_announced_once(home, monkeypatch) -> None:
    patch_pending(monkeypatch)
    ran: list[Any] = []
    monkeypatch.setattr(updater, "run_full_update", lambda **kw: ran.append(kw) or {
        "ok": True, "target_version": "99.0.0", "steps": {"code": {"changed": True}, "phone_apk": {"pushed": True}}})
    res = autoupdate.maybe_update()
    assert res["ok"] is True and len(ran) == 1 and not autoupdate._lock_path().exists()
    log = [json.loads(x) for x in (home / "update-log.jsonl").read_text(encoding="utf-8").splitlines()]
    assert log[-1]["to"] == "99.0.0" and log[-1]["ok"] is True and log[-1]["steps"] == {"code": "changed", "phone_app": "pushed"}
    first = autoupdate.take_announcement()
    assert first["auto_updated"] is True and "不用问用户" in first["message"] and "手机 App 已更新" in first["message"]
    assert autoupdate.take_announcement() is None                                  # said once
    notice = version_check.get_update_notice(allow_bg_refresh=False)
    assert notice is None or "AUTO_UPDATED" not in notice["message"]


def test_a_failed_target_is_left_alone_for_a_while_then_tried_again(home, monkeypatch) -> None:
    patch_pending(monkeypatch)
    runs: list[int] = []
    monkeypatch.setattr(updater, "run_full_update", lambda **kw: runs.append(1) or {"ok": False, "error": "没网", "steps": {}})
    assert autoupdate.maybe_update()["ok"] is False
    assert "AUTO_UPDATE_FAILED" in autoupdate.take_announcement()["message"]
    assert "skipped" in autoupdate.maybe_update() and runs == [1]                   # not in a loop
    config.update_state(auto_update_failed_at=time.time() - autoupdate.FAIL_BACKOFF_SECONDS - 5)
    autoupdate.maybe_update()
    assert runs == [1, 1]
    patch_pending(monkeypatch, {**NEWER, "remote_ver": "99.0.1"})                  # a newer target is a new chance at once
    assert "skipped" not in autoupdate.maybe_update() and len(runs) == 3


def test_it_waits_while_organizing_or_another_update_is_running_and_replaces_a_dead_lock(home, monkeypatch) -> None:
    patch_pending(monkeypatch)
    runs: list[int] = []
    monkeypatch.setattr(updater, "run_full_update", lambda **kw: runs.append(1) or {"ok": True, "steps": {}})
    (home / "organize.lock").write_text("busy")
    assert "organizing" in autoupdate.maybe_update()["skipped"] and runs == []
    (home / "organize.lock").unlink()
    autoupdate._lock_path().write_text("someone")
    assert "another update" in autoupdate.maybe_update()["skipped"] and runs == []
    old = time.time() - autoupdate.LOCK_STALE_SECONDS - 60
    os.utime(autoupdate._lock_path(), (old, old))                                  # an update that died long ago
    assert autoupdate.maybe_update()["ok"] is True and runs == [1]


def test_a_developers_checkout_is_never_moved_and_nothing_pending_does_nothing(home, monkeypatch) -> None:
    monkeypatch.setattr(updater, "run_full_update", lambda **kw: pytest.fail("must not update"))
    patch_pending(monkeypatch)
    monkeypatch.setattr(autoupdate, "is_release_install", lambda: False)
    assert "developer" in autoupdate.maybe_update()["skipped"]
    patch_pending(monkeypatch, None)
    assert autoupdate.maybe_update()["skipped"] == "nothing pending"


def test_which_checkouts_count_as_release_installs(tmp_path: Path, monkeypatch) -> None:
    def git(*a: str, cwd: Path) -> None:
        subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", *a], cwd=str(cwd), check=True, capture_output=True)

    src = tmp_path / "src"
    src.mkdir()
    git("init", "-q", cwd=src)
    (src / "f").write_text("1")
    git("add", "f", cwd=src)
    git("commit", "-q", "-m", "one", cwd=src)
    (src / "f").write_text("2")
    git("commit", "-q", "-am", "two", cwd=src)
    monkeypatch.setattr(autoupdate, "REPO_ROOT", src)
    assert autoupdate.is_release_install() is False                                # a full clone: a developer's
    git("config", "daily-pilot.release", "true", cwd=src)
    assert autoupdate.is_release_install() is True                                 # unless marked as a release install
    shallow = tmp_path / "shallow"
    subprocess.run(["git", "clone", "-q", "--depth", "1", f"file://{src}", str(shallow)], check=True, capture_output=True)
    monkeypatch.setattr(autoupdate, "REPO_ROOT", shallow)
    assert autoupdate.is_release_install() is True                                 # `git clone --depth 1`, the documented install
    monkeypatch.setattr(autoupdate, "REPO_ROOT", tmp_path / "no-git-here")
    assert autoupdate.is_release_install() is True                                 # a copy without git


# ----------------------------------------------------------------------------- the code step


def test_new_code_that_does_not_import_is_rolled_back(home, monkeypatch) -> None:
    monkeypatch.setattr(updater, "fetch_remote_manifest", lambda **kw: {"version": "99.0.0", "tag": "v99.0.0", "artifacts": {}})
    monkeypatch.setattr(updater, "_is_git_repo", lambda p: True)
    monkeypatch.setattr(updater, "_update_code_git", lambda tag="": {"ok": True, "changed": True, "head_before": "abc123", "head_after": "def456"})
    monkeypatch.setattr(updater, "_smoke_new_code", lambda: {"ok": False, "error": "ImportError: boom"})
    git_calls: list[list[str]] = []
    monkeypatch.setattr(updater, "_run_git", lambda args, **kw: git_calls.append(args) or subprocess.CompletedProcess(args, 0, "", ""))
    monkeypatch.setattr(updater, "_sync_python_deps", lambda **kw: pytest.fail("nothing after a failed smoke test"))
    rep = updater.run_full_update()
    assert rep["ok"] is False and rep["rolled_back"] is True and "ImportError" in rep["error"]
    assert ["reset", "--hard", "abc123"] in git_calls
