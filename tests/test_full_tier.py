"""`daily-pilot full ...` reaches the full tier untouched, and an update realigns only the jobs the full tier installed."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from daily_pilot import cli, full_tier


def _isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("DAILY_PILOT_HOME", str(tmp_path / "dp_home"))
    monkeypatch.setenv("DAILY_PILOT_NO_BG_UPDATE_CHECK", "1")
    monkeypatch.setenv("PR_CONFIG", str(home / ".config" / "personal-record" / "config.json"))
    monkeypatch.setenv("PR_LEGACY", "0")
    monkeypatch.setenv("PR__PATHS__DATA_ROOT", str(tmp_path / "data"))
    return home


def test_full_passes_the_rest_of_the_line_through(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    def fake_call(cmd: list[str], **kw: Any) -> int:
        seen["cmd"], seen["cwd"] = cmd, kw.get("cwd")
        return 7

    monkeypatch.setattr(full_tier.subprocess, "call", fake_call)
    assert cli.main(["full", "jobs", "--json", "--enabled"]) == 7          # exit code comes back as is
    assert seen["cmd"][1:] == [str(full_tier.ENTRY), "jobs", "--json", "--enabled"]   # --json is not eaten by daily-pilot's own parser
    assert seen["cwd"] is None                                              # relative paths stay the caller's
    cli.main(["--json", "full", "jobs"])
    assert seen["cmd"][1:] == [str(full_tier.ENTRY), "jobs", "--json"]       # --json in front of `full` still reaches it


def test_full_says_what_to_do_when_the_engine_is_not_in_this_install(monkeypatch: pytest.MonkeyPatch,
                                                                    capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(full_tier, "ENTRY", Path("/nonexistent/full.py"))
    assert cli.main(["full", "doctor"]) == 2
    assert "git 克隆" in capsys.readouterr().err


def test_the_real_entry_lists_its_jobs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A real run of engine/full.py on an empty machine: the jobs come back as JSON, and the old self-update job is gone."""
    _isolated(tmp_path, monkeypatch)
    proc = subprocess.run([sys.executable, str(full_tier.ENTRY), "jobs", "--json"], capture_output=True, text=True,
                          encoding="utf-8", cwd=str(full_tier.ENGINE), timeout=120)
    assert proc.returncode == 0, proc.stderr
    jobs = {j["name"]: j for j in json.loads(proc.stdout)["jobs"]}
    assert "understand-noon" in jobs and "update" not in jobs
    assert jobs["understand-noon"]["command"].endswith("full.py run understand-noon")


def test_after_update_leaves_hand_made_jobs_alone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """No marker from `daily-pilot full schedule install` → nothing is installed, removed or restarted."""
    _isolated(tmp_path, monkeypatch)
    out = full_tier.after_update(timeout=120)
    assert out["ok"] is True and "不是完整档装的" in out["skipped"] and not out.get("aligned")


def test_update_asks_the_full_tier_to_realign_only_when_code_changed(monkeypatch: pytest.MonkeyPatch) -> None:
    from daily_pilot import updater

    calls: list[str] = []
    monkeypatch.setattr(updater, "fetch_remote_manifest", lambda **kw: {"version": "99.0.0", "tag": "v99.0.0"})
    monkeypatch.setattr(updater, "_is_git_repo", lambda p: True)
    monkeypatch.setattr(updater, "_update_code_git", lambda tag: {"ok": True, "changed": True, "head_before": "abc"})
    monkeypatch.setattr(updater, "_sync_python_deps", lambda include_wechat=False: {"ok": True})
    monkeypatch.setattr(updater, "_post_code_in_fresh_interpreter", lambda: {"ok": True})     # the real one installs the skills for this user
    monkeypatch.setattr(updater, "migrate_config", lambda: {"ok": True})
    monkeypatch.setattr(updater, "install_skills", lambda: {"ok": True})
    monkeypatch.setattr(updater, "_download_android_artifacts", lambda m: {})
    monkeypatch.setattr(updater, "refresh_cache", lambda **kw: {})
    monkeypatch.setattr(full_tier, "after_update", lambda timeout=600.0: calls.append("realign") or {"ok": True, "aligned": []})
    rep = updater.run_full_update(push_phone=False)
    assert rep["ok"] and calls == ["realign"] and rep["steps"]["full_tier"] == {"ok": True, "aligned": []}

    calls.clear()                                               # a release always lists its source tarball: a clone still uses git
    used: list[str] = []
    monkeypatch.setattr(updater, "fetch_remote_manifest", lambda **kw: {"version": "99.0.0", "tag": "v99.0.0",
                                                                       "artifacts": {"source_tarball": {"url": "https://x/t.tar.gz"}}})
    monkeypatch.setattr(updater, "_update_code_tarball", lambda url, sha="": used.append("tarball") or {"ok": True, "changed": True})
    monkeypatch.setattr(updater, "_update_code_git", lambda tag: used.append("git") or {"ok": True, "changed": True, "head_before": "abc"})
    updater.run_full_update(push_phone=False)
    assert used == ["git"] and calls == ["realign"]

    calls.clear()
    monkeypatch.setattr(updater, "_update_code_git", lambda tag: {"ok": True, "changed": False})
    updater.run_full_update(push_phone=False)
    assert calls == []


def test_an_unchanged_phone_app_is_not_reinstalled(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A release that does not change the app must not reinstall it (some phones ask again and take permissions back)."""
    from daily_pilot import updater
    from daily_pilot.config import update_state
    from daily_pilot.phone import adb, companion

    _isolated(tmp_path, monkeypatch)
    apk = tmp_path / "app.apk"
    apk.write_bytes(b"apk")
    monkeypatch.setattr(updater, "fetch_remote_manifest", lambda **kw: {"version": "1.7.0"})
    monkeypatch.setattr(updater, "_sync_python_deps", lambda include_wechat=False: {"ok": True})
    monkeypatch.setattr(updater, "migrate_config", lambda: {"ok": True})
    monkeypatch.setattr(updater, "install_skills", lambda: {"ok": True})
    monkeypatch.setattr(updater, "refresh_cache", lambda **kw: {})
    monkeypatch.setattr(updater, "_download_android_artifacts",
                        lambda m: {"companion_apk": {"path": str(apk), "version": "1.6.1", "sha256": "x"}})
    installs: list[str] = []
    monkeypatch.setattr(companion, "install_apk", lambda path, serial=None: installs.append(serial) or {"ok": True})
    monkeypatch.setattr(adb, "list_connected_devices", lambda: [{"serial": "S1", "state": "device"}])
    monkeypatch.setattr(adb, "connected_registered_serial", lambda: "S1")

    update_state(installed_apk_version="1.6.1")
    rep = updater.run_full_update(skip_code=True)
    assert installs == [] and rep["steps"]["phone_apk"]["skipped"]           # the state already says so

    update_state(installed_apk_version="")
    monkeypatch.setattr(companion, "installed_app_version", lambda serial: "1.6.1")
    updater.run_full_update(skip_code=True)
    assert installs == []                                                       # the phone says so

    monkeypatch.setattr(companion, "installed_app_version", lambda serial: "1.6.0")
    update_state(installed_apk_version="1.6.0")
    updater.run_full_update(skip_code=True)
    assert installs == ["S1"]                                                   # an older app is updated


def test_on_a_full_tier_computer_the_phone_gets_the_ledger_or_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The phone's to-do list is the full tier's ledger there; switched off or unreadable, nothing is sent (the comic's
    push used to replace the phone's list with the simple tier's empty one)."""
    from daily_pilot import tiers
    from daily_pilot.story import push

    monkeypatch.setattr(tiers, "full_active", lambda cfg=None: True)
    doc = {"schema": 1, "rev": "abc", "items": [{"id": "L1", "text": "报价", "state": "open"}]}
    monkeypatch.setattr(full_tier, "todos_doc", lambda timeout=60.0: doc)
    f = push._todos_file(tmp_path, tmp_path)
    assert f is not None and json.loads(f.read_text(encoding="utf-8"))["items"][0]["id"] == "L1"
    monkeypatch.setattr(full_tier, "todos_doc", lambda timeout=60.0: None)
    (tmp_path / push.TODOS_FILE).unlink()
    assert push._todos_file(tmp_path, tmp_path) is None and not (tmp_path / push.TODOS_FILE).exists()


def test_the_real_export_answers_off_when_switched_off(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = _isolated(tmp_path, monkeypatch)
    cfg = home / ".config" / "personal-record" / "config.json"
    cfg.parent.mkdir(parents=True)
    cfg.write_text(json.dumps({"phone_todos": {"enabled": False}}), encoding="utf-8")
    assert full_tier.todos_doc() is None


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True, check=True,
                          env={**__import__("os").environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                               "GIT_COMMITTER_EMAIL": "t@t"}).stdout.strip()


def test_a_clone_left_behind_by_the_old_tarball_update_moves_on_with_git(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Up to 1.6.1 a git clone was updated from the release tarball: its files at the new release, git still on the
    old commit. The next update (with git) must recognise that and move on, but stop at anything the person changed."""
    from daily_pilot import updater

    origin, clone = tmp_path / "origin", tmp_path / "clone"
    origin.mkdir()
    _git(origin, "init", "-q", "-b", "main")
    (origin / "a.py").write_text("one\n")
    _git(origin, "add", "-A"); _git(origin, "commit", "-qm", "1.6.1"); _git(origin, "tag", "v1.6.1")
    (origin / "a.py").write_text("two\n"); (origin / "new.py").write_text("new\n")
    _git(origin, "add", "-A"); _git(origin, "commit", "-qm", "1.7.0"); _git(origin, "tag", "v1.7.0")
    (origin / "a.py").write_text("three\n")
    _git(origin, "add", "-A"); _git(origin, "commit", "-qm", "1.7.1"); _git(origin, "tag", "v1.7.1")
    _git(tmp_path, "clone", "-q", str(origin), str(clone))
    _git(clone, "checkout", "-q", "v1.6.1")
    (clone / "a.py").write_text("two\n"); (clone / "new.py").write_text("new\n")       # what the tarball update to 1.7.0 left

    orig = updater._run_git
    monkeypatch.setattr(updater, "_run_git", lambda args, cwd=clone, timeout=60: orig(args, cwd=clone, timeout=timeout))
    monkeypatch.setattr(updater, "REPO_ROOT", clone)
    monkeypatch.setattr(updater, "__version__", "1.7.0")
    (clone / "mine.txt").write_text("my own note\n")
    assert updater._update_code_git("v1.7.1").get("blocked")                            # something of the person's: stop
    (clone / "mine.txt").unlink()
    _git(clone, "rm", "-q", "--cached", "a.py")                                        # a deletion the person staged: not ours to undo
    assert updater._update_code_git("v1.7.1").get("blocked") and (clone / "new.py").is_file()
    _git(clone, "reset", "-q", "--", "a.py")
    res = updater._update_code_git("v9.9.9")                                          # a release that is not there: nothing touched
    assert not res["ok"] and (clone / "new.py").is_file() and (clone / "a.py").read_text() == "two\n"
    res = updater._update_code_git("v1.7.1")
    assert res["ok"] and res["changed"] and (clone / "a.py").read_text() == "three\n"
    assert _git(clone, "status", "--porcelain") == ""
    res = updater._update_code_git("v1.7.0")                                          # already past it: fine, nothing to do
    assert res["ok"] and not res["changed"]
    (clone / "b.py").write_text("mine\n")
    _git(clone, "add", "b.py"); _git(clone, "commit", "-qm", "my own")
    _git(origin, "commit", "-q", "--allow-empty", "-m", "1.7.2"); _git(origin, "tag", "v1.7.2")
    res = updater._update_code_git("v1.7.2")                                          # own commits on top: stop, touch nothing
    assert res.get("blocked") and (clone / "b.py").read_text() == "mine\n"


def test_when_github_cannot_be_reached_the_release_comes_through_a_mirror(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """GitHub unreachable: the target tag (and the running release's, to recognise what an old tarball update left)
    come through the mirror without overwriting local tags; afterwards the tag is there and no helper ref is left."""
    from daily_pilot import updater

    origin, clone = tmp_path / "origin", tmp_path / "clone"
    origin.mkdir()
    _git(origin, "init", "-q", "-b", "main")
    (origin / "a.py").write_text("one\n"); (origin / "old.py").write_text("old\n")
    _git(origin, "add", "-A"); _git(origin, "commit", "-qm", "1.6.1"); _git(origin, "tag", "v1.6.1")
    (origin / "a.py").write_text("two\n"); (origin / "old.py").unlink()
    _git(origin, "add", "-A"); _git(origin, "commit", "-qm", "1.7.0"); _git(origin, "tag", "v1.7.0")
    (origin / "a.py").write_text("three\n")
    _git(origin, "add", "-A"); _git(origin, "commit", "-qm", "1.7.1"); _git(origin, "tag", "v1.7.1")
    _git(tmp_path, "clone", "-q", "--no-tags", str(origin), str(clone))
    _git(clone, "checkout", "-q", _git(origin, "rev-parse", "v1.6.1"))
    _git(clone, "tag", "v1.6.1")
    (clone / "a.py").write_text("two\n"); (clone / "old.py").unlink()                 # what the tarball update to 1.7.0 left
    gh = "https://github.com/someone/daily-pilot.git"
    _git(clone, "remote", "set-url", "origin", gh)
    _git(clone, "config", "http.proxy", "http://127.0.0.1:9")                        # GitHub: nothing answers
    _git(clone, "config", f"url.{origin}.insteadOf", "https://mirror.example/" + gh)  # the mirror: the local repository
    monkeypatch.setenv("DAILY_PILOT_GITHUB_MIRROR", "https://mirror.example/")

    orig = updater._run_git
    monkeypatch.setattr(updater, "_run_git", lambda args, cwd=clone, timeout=300: orig(args, cwd=clone, timeout=min(timeout, 20)))
    monkeypatch.setattr(updater, "REPO_ROOT", clone)
    monkeypatch.setattr(updater, "__version__", "1.7.0")
    res = updater._update_code_git("v1.7.1")
    assert res["ok"] and res["changed"] and (clone / "a.py").read_text() == "three\n", res
    assert not (clone / "old.py").exists() and _git(clone, "status", "--porcelain") == ""
    assert _git(clone, "rev-parse", "v1.7.1^{commit}") == _git(origin, "rev-parse", "v1.7.1^{commit}")
    assert "refs/daily-pilot/" not in _git(clone, "for-each-ref")
