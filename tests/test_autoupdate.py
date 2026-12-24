"""Automatic update is mandatory: it starts by itself, cannot be switched off, is safe to repeat, never lies, and says
what it did."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from daily_pilot import REPO_ROOT, __version__, autoupdate, config, net, updater, version_check


@pytest.fixture()
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    h = tmp_path / "home"
    monkeypatch.setenv("HOME", str(tmp_path / "user"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "user"))
    monkeypatch.setenv("DAILY_PILOT_HOME", str(h))
    monkeypatch.setenv("DAILY_PILOT_TEST_AUTOUPDATE", "1")      # these tests are about the automatic part...
    monkeypatch.delenv("DAILY_PILOT_NO_BG_UPDATE_CHECK", raising=False)
    h.mkdir(parents=True)
    (tmp_path / "user").mkdir()
    spawned: list[int] = []
    monkeypatch.setattr(autoupdate, "spawn_background", lambda: spawned.append(1) or True)   # ...but nothing real is ever started
    monkeypatch.setattr(autoupdate, "install_kind", lambda: "release")
    return h


def spawned_of(monkeypatch) -> list[int]:
    out: list[int] = []
    monkeypatch.setattr(autoupdate, "spawn_background", lambda: out.append(1) or True)
    return out


def write_cache(version: str, checked_ago: float = 0.0, notes: str = "新功能") -> None:
    version_check.cache_path().write_text(json.dumps({
        "checked_at": time.time() - checked_ago, "ok": True, "error": "",
        "manifest": {"version": version, "tag": f"v{version}", "notes": notes, "components": {"android_apk_version": "1.0.0"}},
    }), encoding="utf-8")


NEWER = {"newer": True, "remote_ver": "99.0.0", "reasons": ["核心工具 x -> 99.0.0"], "notes": "新功能"}
DRIFT = {"newer": False, "remote_ver": "1.0.0", "reasons": ["已安装的 AI Skill 落后于本地代码"], "notes": ""}


def patch_pending(monkeypatch, pending=NEWER) -> None:
    monkeypatch.setattr(version_check, "pending_update", lambda cache=None: dict(pending) if pending else None)


def fake_update(monkeypatch, report: dict[str, Any] | Any, disk: str = "99.0.0") -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    def run(**kw: Any) -> dict[str, Any]:
        calls.append({**kw, "direct_only": net.DIRECT_ONLY})
        return report(**kw) if callable(report) else dict(report)

    monkeypatch.setattr(updater, "run_full_update", run)
    monkeypatch.setattr(updater, "version_on_disk", lambda: disk)
    return calls


OK_REPORT = {"ok": True, "target_version": "99.0.0", "steps": {"code": {"changed": True}, "phone_apk": {"pushed": True}}}


# ----------------------------------------------------------------------------- starting it


def test_it_starts_by_itself_when_the_cache_is_old_or_something_is_pending(home, monkeypatch) -> None:
    spawned = spawned_of(monkeypatch)
    assert autoupdate.kick({"checked_at": time.time()}, None) is False            # fresh cache, nothing pending: nothing to do
    assert autoupdate.kick({"checked_at": 0}, None) is True                       # stale cache: look again, and update if needed
    assert spawned == [1]
    assert autoupdate.kick({"checked_at": 0}, None) is False                      # but not in a loop: one start per few minutes
    config.update_state(auto_update_spawned_at=0)
    assert autoupdate.kick({"checked_at": time.time()}, NEWER) is True            # a newer release is waiting and was not tried lately
    config.update_state(auto_update_spawned_at=0, auto_update_attempted_at=time.time())
    assert autoupdate.kick({"checked_at": time.time()}, NEWER) is False           # tried a minute ago
    config.update_state(auto_update_spawned_at=0, auto_update_attempted_at=time.time() - 3600)
    assert autoupdate.kick({"checked_at": time.time()}, DRIFT) is False           # only something to catch up: far less often
    config.update_state(auto_update_spawned_at=0, auto_update_attempted_at=time.time() - 13 * 3600)
    assert autoupdate.kick({"checked_at": time.time()}, DRIFT) is True
    config.update_state(auto_update_spawned_at=0, auto_update_attempted_at=time.time() - 3600, auto_update_offline_at=time.time() - 60)
    assert autoupdate.kick({"checked_at": time.time()}, NEWER) is False           # GitHub was out of reach a minute ago: not every half hour
    assert spawned == [1, 1, 1]


def test_a_clock_that_was_wrong_once_cannot_hold_the_update_off(home, monkeypatch) -> None:
    spawned = spawned_of(monkeypatch)
    future = time.time() + 10 * 365 * 86400
    config.update_state(auto_update_spawned_at=future, auto_update_attempted_at=future)
    assert autoupdate.kick({"checked_at": future}, NEWER) is True and spawned == [1]


def test_a_copy_the_background_run_cannot_move_does_not_start_it_over_and_over(home, monkeypatch) -> None:
    spawned = spawned_of(monkeypatch)
    monkeypatch.setattr(autoupdate, "install_kind", lambda: "developer")
    assert autoupdate.kick({"checked_at": time.time()}, NEWER) is False           # nothing it could do: no process for it
    assert autoupdate.kick({"checked_at": 0}, NEWER) is True                      # the version lookup itself still goes on
    assert spawned == [1]


def test_inside_the_tests_nothing_is_started_unless_a_test_asks(home, monkeypatch) -> None:
    monkeypatch.delenv("DAILY_PILOT_TEST_AUTOUPDATE")
    spawned = spawned_of(monkeypatch)
    assert autoupdate.kick({"checked_at": 0}, NEWER) is False and spawned == []


def test_nothing_the_user_or_an_ai_can_set_turns_it_off(home, monkeypatch) -> None:
    spawned = spawned_of(monkeypatch)
    monkeypatch.delenv("PYTEST_CURRENT_TEST")                                      # outside the test suite
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    monkeypatch.delenv("DAILY_PILOT_TEST_AUTOUPDATE")
    monkeypatch.setenv("DAILY_PILOT_NO_BG_UPDATE_CHECK", "1")                      # the old environment switch
    config.save_config({"update": {"auto_remind": False, "check_interval_hours": 100000}}, backup=False)
    assert autoupdate.kick({"checked_at": time.time() - 25 * 3600}, None) is True  # the interval is capped at a day
    assert spawned == [1] and autoupdate.check_interval_seconds() == 24 * 3600
    config.save_config({"update": {"check_interval_hours": 0}}, backup=False)
    assert autoupdate.check_interval_seconds() == 3600
    config.config_path().write_text(json.dumps({"update": None}), encoding="utf-8")   # a damaged `update` section does not crash a command
    write_cache("99.0.0")
    notice = version_check.get_update_notice(allow_bg_refresh=True)
    assert notice is not None and notice["update_available"] is True
    assert autoupdate.check_interval_seconds() == 12 * 3600                       # a damaged section falls back to the default


def test_the_update_source_cannot_be_repointed_by_a_command(home) -> None:
    before = config.load_config()["update"]
    for answers in ({"update.github_repo": "someone/else"}, {"update": {"github_mirrors": ["https://evil.example/"]}}):
        res = config.apply_answers(answers)
        assert res["ok"] is False and res["code"] == "ERR_UPDATE_SOURCE_FIXED", answers
    after = config.load_config()["update"]
    assert after["github_repo"] == before["github_repo"] and after["github_mirrors"] == before["github_mirrors"]
    assert config.apply_answers({"update.auto_remind": False})["ok"] is True      # the reminders are the user's own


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


def test_hiding_the_reminders_does_not_stop_the_update_nor_eat_the_announcement(home, monkeypatch) -> None:
    write_cache("99.0.0")
    seen: list[Any] = []
    monkeypatch.setattr(autoupdate, "kick", lambda cache, pend: seen.append(pend) or True)
    config.save_config({"update": {"auto_remind": False}}, backup=False)
    config.update_state(last_auto_update={"ok": True, "from": "1", "to": "2", "announced": False, "steps": {}, "notes": ""})
    assert version_check.get_update_notice(allow_bg_refresh=True) is None          # no notice...
    assert seen and seen[0]["newer"] is True                                       # ...the update was still started
    assert config.load_state()["last_auto_update"]["announced"] is False           # ...and the result is still there for when reminders are on


def test_the_notice_says_what_to_do_for_each_kind_of_copy(home, monkeypatch) -> None:
    write_cache("99.0.0")
    monkeypatch.setattr(autoupdate, "kick", lambda cache, pend: False)
    assert "后台正在自动更新" in version_check.get_update_notice(allow_bg_refresh=False)["message"]
    monkeypatch.setattr(autoupdate, "install_kind", lambda: "zip")
    msg = version_check.get_update_notice(allow_bg_refresh=False)["message"]
    assert "直接运行 `daily-pilot update`" in msg and "不用问用户" in msg
    monkeypatch.setattr(autoupdate, "install_kind", lambda: "release")
    config.update_state(auto_update_offline_at=time.time() - 3600)                 # the background run could not reach GitHub
    assert "直接运行 `daily-pilot update`" in version_check.get_update_notice(allow_bg_refresh=False)["message"]
    monkeypatch.setattr(autoupdate, "install_kind", lambda: "developer")
    assert "开发者" in version_check.get_update_notice(allow_bg_refresh=False)["message"]


def test_the_background_command_refreshes_the_cache_then_updates(home, monkeypatch) -> None:
    from daily_pilot import cli

    calls: list[str] = []
    monkeypatch.setattr(autoupdate, "run_background", lambda manifest_url=None: calls.append("run") or {})
    assert cli.main(["update", "--check-bg"]) == 0 and calls == ["run"]
    calls.clear()
    monkeypatch.undo()
    monkeypatch.setattr(version_check, "refresh_cache", lambda **kw: calls.append("refresh") or {})
    monkeypatch.setattr(autoupdate, "maybe_update", lambda manifest_url=None: calls.append("maybe") or {"ok": True})
    autoupdate.run_background()
    assert calls == ["refresh", "maybe"]


def test_a_phone_that_was_never_set_up_does_not_keep_the_update_pending(home, monkeypatch) -> None:
    write_cache("1.0.0")                                                           # not newer than this copy
    config.update_state(pending_phone_apk_update="9.9.9")
    assert version_check.pending_update() is None                                  # a computer without a phone has nothing to push
    config.save_devices({"devices": {"p": {"serial": "x"}}, "default": "p"})
    assert "手机端 App 待推送更新" in version_check.pending_update()["reasons"][0]   # a registered phone does


# ----------------------------------------------------------------------------- doing it


def test_an_update_runs_once_directly_is_logged_and_announced_once(home, monkeypatch) -> None:
    patch_pending(monkeypatch)
    calls = fake_update(monkeypatch, OK_REPORT)
    res = autoupdate.maybe_update()
    assert res["ok"] is True and len(calls) == 1 and calls[0]["direct_only"] is True       # no third-party mirror unattended
    assert net.DIRECT_ONLY is False and not autoupdate._lock_path().exists()
    log = [json.loads(x) for x in (home / "update-log.jsonl").read_text(encoding="utf-8").splitlines()]
    assert log[-1]["to"] == "99.0.0" and log[-1]["ok"] is True and log[-1]["steps"] == {"code": "changed", "phone_app": "pushed"}
    first = autoupdate.take_announcement()
    assert first["auto_updated"] is True and "不用问用户" in first["message"] and "手机 App 已更新" in first["message"]
    assert autoupdate.take_announcement() is None                                  # said once
    assert config.load_state()["auto_update_attempted_at"] > 0


def test_nothing_changed_means_nothing_is_announced(home, monkeypatch) -> None:
    patch_pending(monkeypatch, DRIFT)
    fake_update(monkeypatch, {"ok": True, "steps": {"code": {"skipped": True}, "phone_app": {"pending": True}, "phone_apk": {"pending": True}}}, disk=__version__)
    assert autoupdate.maybe_update()["ok"] is True
    assert autoupdate.take_announcement() is None                                  # no false "updated" every few hours
    assert (home / "update-log.jsonl").exists()                                    # but it is in the log


def test_a_newer_release_whose_code_did_not_arrive_is_a_failure_not_news(home, monkeypatch) -> None:
    patch_pending(monkeypatch)
    fake_update(monkeypatch, {"ok": True, "steps": {"code": {"ok": True, "changed": False}}}, disk=__version__)   # the tag was behind HEAD
    res = autoupdate.maybe_update()
    assert res["ok"] is False
    assert "AUTO_UPDATE_FAILED" in autoupdate.take_announcement()["message"]


def test_a_failed_target_is_announced_once_and_left_alone_for_a_while(home, monkeypatch) -> None:
    patch_pending(monkeypatch)
    calls = fake_update(monkeypatch, {"ok": False, "error": "工作区存在未提交改动", "steps": {}}, disk=__version__)
    assert autoupdate.maybe_update()["ok"] is False
    assert "AUTO_UPDATE_FAILED" in autoupdate.take_announcement()["message"]
    assert "skipped" in autoupdate.maybe_update() and len(calls) == 1               # not in a loop
    config.update_state(auto_update_failed_at=time.time() - autoupdate.FAIL_BACKOFF_SECONDS - 5)
    autoupdate.maybe_update()
    assert len(calls) == 2 and autoupdate.take_announcement() is None              # the same failure again is not news again
    patch_pending(monkeypatch, {**NEWER, "remote_ver": "99.0.1"})                  # a newer target is a new chance at once
    assert "skipped" not in autoupdate.maybe_update() and len(calls) == 3


def test_not_reaching_github_is_quiet_and_does_not_count_as_a_failed_release(home, monkeypatch) -> None:
    patch_pending(monkeypatch)
    calls = fake_update(monkeypatch, {"ok": False, "error": "URLError: <urlopen error [Errno 8] nodename nor servname provided>", "steps": {}}, disk=__version__)
    assert autoupdate.maybe_update()["ok"] is False
    st = config.load_state()
    assert st["auto_update_offline_at"] > 0 and not st.get("auto_update_failed_target")
    assert autoupdate.take_announcement() is None                                  # offline machines are not told "failed" every few hours
    autoupdate.maybe_update()
    assert len(calls) == 2                                                         # and it tries again the next time it is due


def test_every_way_of_not_updating_still_counts_as_a_try(home, monkeypatch) -> None:
    patch_pending(monkeypatch)
    monkeypatch.setattr(updater, "run_full_update", lambda **kw: pytest.fail("must not update"))
    for setup in (lambda: monkeypatch.setattr(autoupdate, "install_kind", lambda: "developer"),
                  lambda: (monkeypatch.setattr(autoupdate, "install_kind", lambda: "release"), (home / "organize.lock").write_text("busy")),
                  lambda: ((home / "organize.lock").unlink(), autoupdate._lock_path().write_text("someone"))):
        config.update_state(auto_update_attempted_at=0)
        setup()
        assert "skipped" in autoupdate.maybe_update()
        assert config.load_state()["auto_update_attempted_at"] > 0                 # so `kick` does not start a process on every command


def test_it_replaces_a_dead_lock_and_the_manual_update_shares_the_lock(home, monkeypatch) -> None:
    patch_pending(monkeypatch)
    calls = fake_update(monkeypatch, OK_REPORT)
    autoupdate._lock_path().write_text("1234")
    old = time.time() - autoupdate.LOCK_STALE_SECONDS - 60
    os.utime(autoupdate._lock_path(), (old, old))                                  # an update that died long ago
    assert autoupdate.maybe_update()["ok"] is True and len(calls) == 1
    seen: list[bool] = []
    assert autoupdate.run_locked(lambda: seen.append(autoupdate._lock_path().exists()) or {"ok": True})["ok"] is True and seen == [True]
    assert not autoupdate._lock_path().exists()
    autoupdate._lock_path().write_text(str(os.getpid() + 1))                       # somebody else's fresh lock
    assert autoupdate.run_locked(lambda: pytest.fail("must wait"))["ok"] is False
    assert autoupdate._lock_path().exists()                                        # and it is not removed by the one that was refused


def test_which_checkouts_count_as_release_installs(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.undo()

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
    assert autoupdate.install_kind() == "developer"                                # a full clone: a developer's
    git("config", "daily-pilot.release", "true", cwd=src)
    assert autoupdate.install_kind() == "release"                                  # unless marked as a release install
    shallow = tmp_path / "shallow"
    subprocess.run(["git", "clone", "-q", "--depth", "1", src.as_uri(), str(shallow)], check=True, capture_output=True)
    monkeypatch.setattr(autoupdate, "REPO_ROOT", shallow)
    assert autoupdate.install_kind() == "release"                                  # `git clone --depth 1`, the documented install
    monkeypatch.setattr(autoupdate, "REPO_ROOT", tmp_path / "no-git-here")
    assert autoupdate.install_kind() == "zip"                                      # a copy without git: told to run the update itself


# ----------------------------------------------------------------------------- the update itself


def stub_steps(monkeypatch, *, smoke_ok: bool = True, post_ok: bool = True, changed: bool = True) -> list[list[str]]:
    git_calls: list[list[str]] = []
    monkeypatch.setattr(updater, "fetch_remote_manifest", lambda **kw: {"version": "99.0.0", "tag": "v99.0.0", "artifacts": {}})
    monkeypatch.setattr(updater, "_is_git_repo", lambda p: True)
    monkeypatch.setattr(updater, "_update_code_git", lambda tag="": {"ok": True, "changed": changed, "head_before": "abc123", "head_after": "def456"})
    monkeypatch.setattr(updater, "_sync_python_deps", lambda **kw: {"ok": True})
    monkeypatch.setattr(updater, "_smoke_new_code", lambda: {"ok": smoke_ok, "error": "ImportError: boom"})
    monkeypatch.setattr(updater, "_post_code_in_fresh_interpreter", lambda: {"ok": True, "config": {"ok": True}, "skills": {"ok": True}} if post_ok else {"ok": False, "error": "boom"})
    monkeypatch.setattr(updater, "refresh_cache", lambda **kw: {})
    monkeypatch.setattr(updater, "_run_git", lambda args, **kw: git_calls.append(args) or subprocess.CompletedProcess(args, 0, "", ""))
    monkeypatch.setattr("daily_pilot.full_tier.after_update", lambda: {"ok": True})
    return git_calls


def test_new_code_that_does_not_start_is_rolled_back(home, monkeypatch) -> None:
    git_calls = stub_steps(monkeypatch, smoke_ok=False)
    rep = updater.run_full_update()
    assert rep["ok"] is False and rep["rolled_back"] is True and "ImportError" in rep["error"]
    assert ["reset", "--hard", "abc123"] in git_calls and "skills" not in rep["steps"]      # nothing after a failed start


def test_a_step_after_the_code_is_verified_never_takes_the_code_back(home, monkeypatch) -> None:
    git_calls = stub_steps(monkeypatch, post_ok=False)
    rep = updater.run_full_update()
    assert rep["ok"] is True and rep["warnings"] and "配置迁移和技能同步" in rep["warnings"][0]
    assert not any(c[:2] == ["reset", "--hard"] for c in git_calls)                        # the flapping the reviewer found
    stub_steps(monkeypatch)
    monkeypatch.setattr(updater, "_download_android_artifacts", lambda m: (_ for _ in ()).throw(OSError("下载失败")))
    rep = updater.run_full_update()
    assert rep["ok"] is True and any("artifacts" in w for w in rep["warnings"])


def test_a_merge_that_fails_puts_the_clean_tree_back(home, monkeypatch) -> None:
    calls: list[list[str]] = []

    def git(args, **kw):
        calls.append(args)
        out = {"rev-parse": "abc123", "status": ""}.get(args[0], "")
        if args[:2] == ["merge-base", "--is-ancestor"]:
            rc = 0 if args[2] == "HEAD" else 1            # HEAD is behind the target, the target is not behind HEAD
        else:
            rc = 1 if args[:2] == ["merge", "--ff-only"] else 0
        return subprocess.CompletedProcess(args, rc, out, "unable to unlink old file" if args[0] == "merge" else "")

    monkeypatch.setattr(updater, "_run_git", git)
    monkeypatch.setattr(updater, "_fetch", lambda tag="", light=False: (subprocess.CompletedProcess([], 0, "", ""), ""))
    monkeypatch.setattr(updater, "_as_published", lambda head: False)
    res = updater._update_code_git("v99.0.0")
    assert res["ok"] is False and ["reset", "--hard", "abc123"] in calls


@pytest.mark.skipif(sys.platform == "win32", reason="the real-flow test drives git file:// clones and a POSIX path layout")
def test_a_shallow_install_updates_itself_from_a_real_origin_and_rolls_a_broken_release_back(home, tmp_path, monkeypatch) -> None:
    def git(*a: str, cwd: Path) -> str:
        return subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", *a], cwd=str(cwd), check=True, capture_output=True, text=True).stdout

    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)                            # no personal git settings: CI machines have none
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    src = tmp_path / "src"
    src.mkdir()
    shutil.copy(REPO_ROOT / ".gitignore", src / ".gitignore")                      # as in the real repository: the .pyc files the checks leave are ignored
    for name in ("daily_pilot", "skills"):
        shutil.copytree(REPO_ROOT / name, src / name, ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy(REPO_ROOT / "VERSION", src / "VERSION")
    (src / "VERSION").write_text("98.0.0\n")
    git("init", "-q", "-b", "main", cwd=src)
    git("add", "-A", cwd=src)
    git("commit", "-q", "-m", "98.0.0", cwd=src)
    git("tag", "v98.0.0", cwd=src)
    install = tmp_path / "install"
    subprocess.run(["git", "clone", "-q", "--depth", "1", "--branch", "v98.0.0", src.as_uri(), str(install)], check=True, capture_output=True)
    (src / "VERSION").write_text("99.0.0\n")
    git("commit", "-q", "-am", "99.0.0", cwd=src)
    git("tag", "v99.0.0", cwd=src)

    monkeypatch.setattr(autoupdate, "REPO_ROOT", install)
    monkeypatch.setattr(updater, "REPO_ROOT", install)
    monkeypatch.setattr(updater._run_git, "__defaults__", (install, 300))
    monkeypatch.setattr(autoupdate, "install_kind", autoupdate.install_kind.__wrapped__ if hasattr(autoupdate.install_kind, "__wrapped__") else lambda: "release")
    monkeypatch.setattr(updater, "_sync_python_deps", lambda **kw: {"ok": True})
    monkeypatch.setattr("daily_pilot.full_tier.after_update", lambda: {"ok": True})
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"version": "99.0.0", "tag": "v99.0.0", "notes": "真实流程", "components": {}, "artifacts": {}}), encoding="utf-8")
    version_check.refresh_cache(manifest_url=str(manifest))
    res = autoupdate.maybe_update(str(manifest))
    assert res["ok"] is True, json.dumps(res, ensure_ascii=False, default=str)[:1500]
    assert (install / "VERSION").read_text().strip() == "99.0.0" and git("describe", "--tags", cwd=install).strip() == "v99.0.0"
    news = autoupdate.take_announcement()
    assert news["auto_updated"] is True and news["to"] == "99.0.0"

    (src / "VERSION").write_text("99.1.0\n")                                       # a release whose code does not even import
    with (src / "daily_pilot" / "autoupdate.py").open("a") as fh:
        fh.write("\nthis is not python (\n")
    git("commit", "-q", "-am", "99.1.0 broken", cwd=src)
    git("tag", "v99.1.0", cwd=src)
    manifest.write_text(json.dumps({"version": "99.1.0", "tag": "v99.1.0", "notes": "坏版本", "components": {}, "artifacts": {}}), encoding="utf-8")
    version_check.refresh_cache(manifest_url=str(manifest))
    res = autoupdate.maybe_update(str(manifest))
    assert res["ok"] is False and res["record"]["rolled_back"] is True, json.dumps(res, ensure_ascii=False, default=str)[:1500]
    assert (install / "VERSION").read_text().strip() == "99.0.0" and git("describe", "--tags", cwd=install).strip() == "v99.0.0"
    assert "AUTO_UPDATE_FAILED" in autoupdate.take_announcement()["message"]


def _published(tmp_path: Path, monkeypatch) -> tuple[Any, Path, dict[str, str]]:
    """A project with three releases (98, a big file that came and went, 99) and a hook to point the updater at a copy."""
    def git(*a: str, cwd: Path) -> str:
        return subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", *a], cwd=str(cwd), check=True, capture_output=True, text=True).stdout.strip()

    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    src = tmp_path / "src"
    src.mkdir()
    git("init", "-q", "-b", "main", cwd=src)
    ids = {}
    for tag, body in (("v97.0.0", b"97"), ("v98.0.0", b"98"), ("", os.urandom(300_000)), ("v99.0.0", b"99")):
        (src / "app").write_bytes(body)
        git("add", "app", cwd=src)
        git("commit", "-q", "-m", tag or "a build that was replaced", cwd=src)
        ids[tag or "replaced"] = git("rev-parse", "HEAD:app", cwd=src)
        if tag:
            git("tag", tag, cwd=src)

    def use(copy: Path, version: str) -> None:
        monkeypatch.setattr(autoupdate, "REPO_ROOT", copy)
        monkeypatch.setattr(updater, "REPO_ROOT", copy)
        monkeypatch.setattr(updater._run_git, "__defaults__", (copy, 300))
        monkeypatch.setattr(updater, "__version__", version)

    ids["use"] = use
    return git, src, ids


def test_a_release_install_gets_the_release_and_nothing_of_the_history_behind_it(tmp_path, monkeypatch) -> None:
    """The documented install is one commit deep. The update used to fetch every tag with all of its history (16 MB, and
    51 MB for a full clone: more than its two minutes allowed on a slow line). It needs the files of one release."""
    git, src, ids = _published(tmp_path, monkeypatch)
    has = lambda copy, blob: subprocess.run(["git", "cat-file", "-e", blob], cwd=str(copy), capture_output=True).returncode == 0  # noqa: E731
    copy = tmp_path / "copy"
    subprocess.run(["git", "clone", "-q", "--depth", "1", "--branch", "v98.0.0", src.as_uri(), str(copy)], check=True, capture_output=True)
    ids["use"](copy, "98.0.0")
    res = updater._update_code_git("v99.0.0")
    assert res["ok"] and res["changed"] and (copy / "app").read_bytes() == b"99", res
    assert git("status", "--porcelain", cwd=copy) == "" and git("rev-parse", "v99.0.0", cwd=copy) == git("rev-parse", "v99.0.0", cwd=src)
    assert not has(copy, ids["replaced"]) and not has(copy, ids["v97.0.0"])          # neither the build in between nor older releases
    assert "refs/daily-pilot/" not in git("for-each-ref", cwd=copy)
    assert updater._as_published(res["head_after"])                                  # and the next one goes the same way

    full = tmp_path / "full"                                                         # a full clone marked as a release install
    subprocess.run(["git", "clone", "-q", src.as_uri(), str(full)], check=True, capture_output=True)
    git("reset", "-q", "--hard", "v98.0.0", cwd=full)
    git("config", "daily-pilot.release", "true", cwd=full)
    git("checkout", "-q", "--orphan", "again", cwd=src)                              # the project's history was tidied up meanwhile
    (src / "app").write_bytes(b"99.1")
    git("add", "app", cwd=src)
    git("commit", "-q", "-m", "99.1.0", cwd=src)
    git("tag", "v99.1.0", cwd=src)
    ids["use"](full, "98.0.0")
    res = updater._update_code_git("v99.1.0")
    assert res["ok"] and (full / "app").read_bytes() == b"99.1", res


def test_whatever_the_person_committed_or_changed_here_is_never_replaced(tmp_path, monkeypatch) -> None:
    git, src, ids = _published(tmp_path, monkeypatch)
    copy = tmp_path / "copy"
    subprocess.run(["git", "clone", "-q", "--depth", "1", "--branch", "v98.0.0", src.as_uri(), str(copy)], check=True, capture_output=True)
    ids["use"](copy, "98.0.0")
    (copy / "app").write_bytes(b"mine")
    assert updater._update_code_git("v99.0.0").get("blocked") and (copy / "app").read_bytes() == b"mine"        # not committed
    git("commit", "-q", "-am", "my own change", cwd=copy)
    mine = git("rev-parse", "HEAD", cwd=copy)
    res = updater._update_code_git("v99.0.0")
    assert res.get("blocked") and git("rev-parse", "HEAD", cwd=copy) == mine and (copy / "app").read_bytes() == b"mine", res
    res = updater._update_code_git("v77.0.0")                                        # a release that is not there: nothing touched
    assert not res["ok"] and git("rev-parse", "HEAD", cwd=copy) == mine


def test_what_an_old_tarball_update_left_is_recognised_in_a_copy_without_that_tag(tmp_path, monkeypatch) -> None:
    """From before 1.7: the files are those of 98, git still sits on 97, and the copy never had the tag of 98."""
    git, src, ids = _published(tmp_path, monkeypatch)
    copy = tmp_path / "copy"
    subprocess.run(["git", "clone", "-q", "--depth", "1", "--branch", "v97.0.0", src.as_uri(), str(copy)], check=True, capture_output=True)
    ids["use"](copy, "98.0.0")
    (copy / "app").write_bytes(b"98")
    res = updater._update_code_git("v99.0.0")
    assert res["ok"] and (copy / "app").read_bytes() == b"99" and git("status", "--porcelain", cwd=copy) == "", res


# ----------------------------------------------------------------------------- the phone app over the wireless bridge


def _status(installed: str, state: str = "", to: str = "", reason: str = "") -> dict[str, Any]:
    return {"ok": True, "transport": "companion_bridge", "data": {"ok": True, "installed_name": installed, "update": ({"state": state, "to_name": to, "reason": reason} if state else None)}}


def test_the_bridge_push_waits_for_the_phone_to_say_whether_it_installed(monkeypatch) -> None:
    from daily_pilot.phone import bridge

    monkeypatch.setattr(bridge.time, "sleep", lambda s: None)
    answers = iter([{"ok": False, "error": "refused"}, _status("1.9.0", "installing", "2.0.0"), _status("2.0.0", "installed", "2.0.0")])   # the app restarts: no answer, then the new version
    monkeypatch.setattr(bridge, "bridge_ctl", lambda *a, **k: next(answers))
    assert bridge.bridge_wait_update("2.0.0", seconds=30)["outcome"] == "installed"
    monkeypatch.setattr(bridge, "bridge_ctl", lambda *a, **k: _status("1.9.0", "pending_user", "2.0.0", "系统要主人点一下确认"))
    assert bridge.bridge_wait_update("2.0.0", seconds=30)["outcome"] == "needs_tap"          # the system waits for a tap on the phone
    monkeypatch.setattr(bridge, "bridge_ctl", lambda *a, **k: _status("1.9.0", "pending_user", "1.8.0"))
    assert bridge.bridge_wait_update("2.0.0", seconds=0)["outcome"] == "unknown"             # an old update's leftover state is not this one's answer
    monkeypatch.setattr(bridge, "bridge_ctl", lambda *a, **k: _status("1.9.0", "failed", "2.0.0", "签名不对"))
    assert bridge.bridge_wait_update("2.0.0", seconds=30)["outcome"] == "failed"
    clock = [0.0]
    monkeypatch.setattr(bridge.time, "time", lambda: clock.__setitem__(0, clock[0] + 10) or clock[0])
    monkeypatch.setattr(bridge, "bridge_ctl", lambda *a, **k: _status("1.9.0", "installing", "2.0.0"))
    assert bridge.bridge_wait_update("2.0.0", seconds=25)["outcome"] == "unknown"            # still installing when the wait ends


def _bridge_only_update(monkeypatch, tmp_path: Path, push: dict[str, Any], on_phone: dict[str, Any]) -> dict[str, Any]:
    import hashlib

    apk = tmp_path / "app.apk"
    apk.write_bytes(b"PK\x03\x04apk")
    manifest = tmp_path / "m.json"
    manifest.write_text(json.dumps({"schema": 1, "version": "99.0.0", "tag": "v99.0.0", "components": {"android_apk_version": "2.0.0"},
                                    "artifacts": {"companion_apk": {"version": "2.0.0", "url": str(apk), "sha256": hashlib.sha256(apk.read_bytes()).hexdigest()}}}), encoding="utf-8")
    from daily_pilot.phone import adb, bridge

    monkeypatch.setattr(adb, "list_connected_devices", lambda: [])                          # no ADB: only the wireless bridge reaches the phone
    monkeypatch.setattr(bridge, "bridge_update_status", lambda: on_phone)
    seen: list[dict[str, Any]] = []
    monkeypatch.setattr(bridge, "bridge_push_apk", lambda path, **kw: seen.append(kw) or dict(push))
    monkeypatch.setattr(updater, "_sync_python_deps", lambda **kw: {"ok": True})
    monkeypatch.setattr("daily_pilot.full_tier.after_update", lambda: {"ok": True})
    rep = updater.run_full_update(manifest_url=str(manifest), skip_code=True, push_phone=True)
    rep["_push_kwargs"] = seen
    return rep


def test_a_bridge_install_that_waits_for_a_tap_is_not_recorded_as_installed(home, tmp_path, monkeypatch) -> None:
    waiting = {"ok": True, "pushed": True, "outcome": "needs_tap", "installed": False, "hint": "手机上点一下"}
    rep = _bridge_only_update(monkeypatch, tmp_path, waiting, {"ok": True, "installed_name": "1.9.0", "state": "pending_user", "to_name": "2.0.0", "reason": ""})
    apk = rep["steps"]["phone_apk"]
    assert apk["needs_tap"] is True and apk["pending"] is True and apk["pushed"] is False and apk["ok"] is False
    assert rep["_push_kwargs"] == [{"expected_version": "2.0.0"}]                           # the answer is asked for
    st = config.load_state()
    assert st["pending_phone_apk_update"] == "2.0.0" and not st.get("installed_apk_version")   # so the next run checks again
    assert autoupdate._summary(rep)["phone_app"] == "needs_tap"


def test_a_bridge_install_that_went_through_and_one_a_tap_finished_later_are_both_done(home, tmp_path, monkeypatch) -> None:
    done = {"ok": True, "pushed": True, "outcome": "installed", "installed": True}
    rep = _bridge_only_update(monkeypatch, tmp_path, done, {"ok": True, "installed_name": "1.9.0", "state": "", "to_name": ""})
    assert config.load_state()["installed_apk_version"] == "2.0.0" and not config.load_state().get("pending_phone_apk_update")
    assert autoupdate._summary(rep)["phone_app"] == "pushed"
    config.update_state(installed_apk_version="", pending_phone_apk_update="2.0.0")
    rep = _bridge_only_update(monkeypatch, tmp_path, {"ok": False, "error": "must not push again"}, {"ok": True, "installed_name": "2.0.0", "state": "installed", "to_name": "2.0.0"})
    assert rep["_push_kwargs"] == [] and config.load_state()["installed_apk_version"] == "2.0.0"      # the phone already has it: nothing is sent again


def test_a_tap_the_phone_waits_for_is_announced_once(home, monkeypatch) -> None:
    patch_pending(monkeypatch, DRIFT)                                                       # nothing newer: only the phone app is behind
    tap = {"ok": True, "steps": {"code": {"skipped": True}, "phone_apk": {"ok": False, "pushed": False, "pending": True, "needs_tap": True}}}
    fake_update(monkeypatch, tap, disk=__version__)
    assert autoupdate.maybe_update()["ok"] is True
    news = autoupdate.take_announcement()
    assert news is not None and "点一下" in news["message"]
    config.update_state(auto_update_attempted_at=0)
    assert autoupdate.maybe_update()["ok"] is True
    assert autoupdate.take_announcement() is None                                           # the same wait is not news again


def test_a_phone_that_refuses_an_install_without_a_tap_is_asked_the_normal_way_once(home, tmp_path, monkeypatch) -> None:
    import hashlib

    from daily_pilot.phone import adb, bridge

    apk = tmp_path / "app.apk"
    apk.write_bytes(b"PK\x03\x04apk")
    manifest = tmp_path / "m.json"
    manifest.write_text(json.dumps({"schema": 1, "version": "99.0.0", "tag": "v99.0.0", "components": {"android_apk_version": "2.0.0"},
                                    "artifacts": {"companion_apk": {"version": "2.0.0", "url": str(apk), "sha256": hashlib.sha256(apk.read_bytes()).hexdigest()}}}), encoding="utf-8")
    monkeypatch.setattr(adb, "list_connected_devices", lambda: [])
    monkeypatch.setattr(bridge, "bridge_update_status", lambda: {"ok": True, "installed_name": "1.9.0", "state": "", "to_name": "", "silent_allowed": False})
    answers = iter([
        {"ok": True, "pushed": True, "outcome": "failed", "installed": False, "phone_state": {"reason": "系统安装失败（3）：INSTALL_FAILED_ABORTED: Permission denied"}},
        {"ok": True, "pushed": True, "outcome": "needs_tap", "installed": False, "hint": "手机上点一下"},
    ])
    pushes: list[int] = []
    monkeypatch.setattr(bridge, "bridge_push_apk", lambda path, **kw: pushes.append(1) or next(answers))
    monkeypatch.setattr(updater, "_sync_python_deps", lambda **kw: {"ok": True})
    monkeypatch.setattr("daily_pilot.full_tier.after_update", lambda: {"ok": True})
    rep = updater.run_full_update(manifest_url=str(manifest), skip_code=True, push_phone=True)
    assert len(pushes) == 2                                                                  # the second send is the one the phone answers with a notice
    assert rep["steps"]["phone_apk"]["needs_tap"] is True and config.load_state()["pending_phone_apk_update"] == "2.0.0"


def test_a_failed_push_that_was_not_a_refused_silent_install_is_not_sent_again(home, tmp_path, monkeypatch) -> None:
    waiting = {"ok": True, "pushed": True, "outcome": "failed", "installed": False, "phone_state": {"reason": "系统安装失败（3）：INSTALL_FAILED_ABORTED: User cancelled"}}
    rep = _bridge_only_update(monkeypatch, tmp_path, waiting, {"ok": True, "installed_name": "1.9.0", "state": "failed", "to_name": "2.0.0", "silent_allowed": True})
    assert rep["_push_kwargs"] == [{"expected_version": "2.0.0"}]                            # sent once: the phone is still willing to install without a tap, so it was the person who said no
    assert rep["steps"]["phone_apk"]["pending"] is True and config.load_state()["pending_phone_apk_update"] == "2.0.0"


def test_newer_phone_keeps_its_version_across_bridge_updates(home, tmp_path, monkeypatch):
    config.update_state(pending_phone_apk_update="2.0.0")
    for _ in range(2):
        result = _bridge_only_update(monkeypatch, tmp_path, {}, {"ok": True, "installed_name": "2.1.0"})
        assert not result["_push_kwargs"]
        assert result["steps"]["phone_apk"]["skipped"]
        assert config.load_state()["installed_apk_version"] == "2.1.0"
        assert not config.load_state()["pending_phone_apk_update"]


@pytest.mark.parametrize("paired", ["", "second"])
def test_update_does_not_guess_device_or_downgrade(home, tmp_path, monkeypatch, paired):
    from daily_pilot.phone import adb, companion
    monkeypatch.setattr(updater, "fetch_remote_manifest", lambda **kw: {})
    monkeypatch.setattr(updater, "_sync_python_deps", lambda **kw: {"ok": True})
    monkeypatch.setattr(updater, "refresh_cache", lambda **kw: {})
    monkeypatch.setattr(updater, "_download_android_artifacts", lambda _: {
        "companion_apk": {"version": "2.0.0", "path": str(tmp_path / "app.apk")}
    })
    monkeypatch.setattr(adb, "list_connected_devices", lambda: [
        {"state": "device", "serial": s} for s in ("first", "second")
    ])
    monkeypatch.setattr(adb, "connected_registered_serial", lambda: paired)
    monkeypatch.setattr(companion, "installed_app_version", lambda s: "2.1.0" if s == "second" else "1.9.0")
    monkeypatch.setattr(companion, "install_apk", lambda *a, **kw: pytest.fail("unexpected installation"))
    report = updater.run_full_update(skip_code=True)["steps"]["phone_apk"]
    state = config.load_state()
    if paired:
        assert report["skipped"] and state["installed_apk_version"] == "2.1.0"
        assert not state["pending_phone_apk_update"]
    else:
        assert report["pending"] and state["pending_phone_apk_update"] == "2.0.0"
        assert not state.get("installed_apk_version")


def test_an_environment_without_pip_gets_its_packages_from_uv(home, tmp_path, monkeypatch):
    """uv makes environments that have no pip: on Windows, where packages are needed, the whole update stopped there."""
    (tmp_path / "requirements.txt").write_text("x==1\n", encoding="utf-8")
    monkeypatch.setattr(updater, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(updater, "compute_deps_hash", lambda: "new")
    ran = []

    def run(cmd, **kw):
        ran.append(cmd)
        return subprocess.CompletedProcess(cmd, 1 if "-m" in cmd else 0, "", f"{cmd[0]}: No module named pip" if "-m" in cmd else "")

    monkeypatch.setattr(updater.subprocess, "run", run)
    monkeypatch.setattr(updater.shutil, "which", lambda name: None)
    assert "No module named pip" in updater._sync_python_deps()["error"]
    monkeypatch.setattr(updater.shutil, "which", lambda name: "/bin/uv")
    assert updater._sync_python_deps() == {"ok": True, "skipped": False, "deps_hash": "new"}
    assert ran[-1] == ["/bin/uv", "pip", "install", "--quiet", "--python", sys.executable, "-r", str(tmp_path / "requirements.txt")]
