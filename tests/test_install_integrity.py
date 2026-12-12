"""Offline regressions for the source installer and installed distribution."""
from __future__ import annotations

import importlib.metadata
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

import daily_pilot


def test_wheel_uses_its_own_metadata(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    site = tmp_path / "site-packages"
    site.mkdir()
    monkeypatch.setattr(daily_pilot, "REPO_ROOT", site)
    monkeypatch.setattr(importlib.metadata, "version", lambda name: {"daily-pilot": "1.7.8"}[name])
    assert daily_pilot.read_version() == "1.7.8"
    (site / "VERSION").write_text("another-package", encoding="utf-8")
    assert daily_pilot.read_version() == "1.7.8"


def test_checkout_version_wins(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    (tmp_path / "VERSION").write_text("1.7.9\n", encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text("[project]\n", encoding="utf-8")
    monkeypatch.setattr(daily_pilot, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(importlib.metadata, "version", lambda name: "1.7.8")
    assert daily_pilot.read_version() == "1.7.9"


@pytest.mark.skipif(os.name == "nt" or not shutil.which("bash"), reason="POSIX source installer")
def test_installer_uses_one_shell_profile_with_spaces(tmp_path: Path):
    root = tmp_path / "source tree"
    scripts = root / "scripts"
    scripts.mkdir(parents=True)
    home = tmp_path / "演示 home [1]"
    home.mkdir()
    profile = home / ".zshrc"
    profile.write_text("# custom\n", encoding="utf-8")
    shutil.copyfile(daily_pilot.REPO_ROOT / "scripts/install.sh", scripts / "install.sh")
    # Exercise the real shell code without pip, network, or a real skill installation.
    (root / "daily_pilot.py").write_text("# stub\n", encoding="utf-8")
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(root / ".venv")], check=True)
    env = {"HOME": str(home), "SHELL": "/bin/zsh", "PATH": os.path.dirname(sys.executable) + os.pathsep + os.defpath}
    for _ in range(2):
        subprocess.run(["bash", "scripts/install.sh"], cwd=root, env=env, check=True, capture_output=True)
    assert profile.read_text(encoding="utf-8") == '# custom\n\n# Daily Pilot\nexport PATH="$HOME/.local/bin:$PATH"\n'
    assert not (tmp_path / "演示").exists()


@pytest.fixture()
def installed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from daily_pilot import skill_sync as sync

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("DAILY_PILOT_HOME", str(tmp_path / "pilot"))
    root = tmp_path / "local skills"
    name = sync.SKILL_NAMES[0]
    monkeypatch.setattr(sync, "SKILL_NAMES", (name,))
    sync.install_skills([str(root)])
    return sync, root / name


def test_preserve_local_edits_once(installed, tmp_path: Path):
    sync, dst = installed
    (dst / "SKILL.md").write_text("custom text", encoding="utf-8")
    (dst / "空文件夹").mkdir()
    (dst / "private").mkdir()
    (dst / "private" / sync.META_FILE).write_text("other notes", encoding="utf-8")
    result = sync.install_skills([str(dst.parent)])
    backup = Path(result["installed"][0]["backup"])
    assert backup.is_relative_to(tmp_path / "pilot" / "skill-backups")
    assert (backup / "SKILL.md").read_text(encoding="utf-8") == "custom text"
    assert (backup / "空文件夹").is_dir()
    assert (backup / "private" / sync.META_FILE).read_text(encoding="utf-8") == "other notes"
    assert "backup" not in sync.install_skills([str(dst.parent)])["installed"][0]
    assert not sync.check_skills_status()["outdated"]


@pytest.mark.skipif(os.name == "nt", reason="Local symlink creation needs privileges on Windows.")
def test_retain_unrelated_links(installed, tmp_path: Path):
    sync, dst = installed
    outside = tmp_path / "user"
    outside.mkdir()
    (dst / "link").symlink_to(outside / "absent")
    result = sync.install_skills([str(dst.parent)])
    assert (Path(result["installed"][0]["backup"]) / "link").is_symlink()
    dst.rename(tmp_path / "original")
    dst.symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError, match="symlink"):
        sync.install_skills([str(dst.parent)])
    assert dst.is_symlink() and dst.resolve() == outside


def test_copy_failure_does_not_remove_current_install(installed, monkeypatch: pytest.MonkeyPatch):
    sync, dst = installed
    local = dst / "SKILL.md"
    local.write_text("keep edits", encoding="utf-8")
    original = shutil.copytree

    def fail_copy(src, target, *args, **kwargs):
        if Path(src) == sync.repo_skills_dir() / dst.name:
            raise OSError("copy interrupted")
        return original(src, target, *args, **kwargs)

    monkeypatch.setattr(shutil, "copytree", fail_copy)
    with pytest.raises(OSError, match="copy interrupted"):
        sync.install_skills([str(dst.parent)])
    assert local.read_text(encoding="utf-8") == "keep edits"


def test_rename_failure_rolls_back(installed, monkeypatch: pytest.MonkeyPatch):
    sync, dst = installed
    local = dst / "SKILL.md"
    local.write_text("keep this too", encoding="utf-8")
    rename = Path.rename

    def fail_promotion(src, target):
        if src.name == "next" and target == dst:
            raise OSError("promotion interrupted")
        return rename(src, target)

    monkeypatch.setattr(Path, "rename", fail_promotion)
    with pytest.raises(OSError, match="promotion interrupted"):
        sync.install_skills([str(dst.parent)])
    assert local.read_text(encoding="utf-8") == "keep this too"


def test_versions_across_in_process_upgrade(installed, monkeypatch: pytest.MonkeyPatch):
    import json

    sync, dst = installed
    monkeypatch.setattr(sync, "read_version", lambda: "9.9.0")
    sync.install_skills([str(dst.parent)])
    marker = dst / sync.META_FILE
    meta = json.loads(marker.read_text(encoding="utf-8"))
    assert meta["version"] == "9.9.0"
    assert not sync.check_skills_status()["outdated"]
    for version, stale in (("1.0.0", False), ("broken", True), ("9.9.1", True)):
        marker.write_text(json.dumps(dict(meta, version=version)), encoding="utf-8")
        assert bool(sync.check_skills_status()["outdated"]) == stale
    marker.write_text(json.dumps(dict(meta, version="1.0.0", sha256="stale")), encoding="utf-8")
    assert sync.check_skills_status()["outdated"]


def test_old_pack_stamp_does_not_hide_missing_town_assets(tmp_path, monkeypatch):
    from daily_pilot.story.packs import load_pack
    from daily_pilot.story.render import sync_assets

    monkeypatch.setenv("DAILY_PILOT_HOME", str(tmp_path / "pilot"))
    pack = load_pack("town")
    assert pack.id == "town"
    assets = sync_assets(tmp_path, pack)
    for name in ("day.png", "night.png", "pixel.woff2"):
        (assets / "town" / name).unlink()
    other = assets / "town" / "readme.txt"
    other.write_text("keep", encoding="utf-8")
    sync_assets(tmp_path, pack)
    for name in ("day.png", "night.png", "pixel.woff2"):
        assert (assets / "town" / name).read_bytes() == (pack.root / "town" / name).read_bytes()
    (assets / "town" / "day.png").write_bytes(b"custom")
    sync_assets(tmp_path, pack)
    assert (assets / "town" / "day.png").read_bytes() == b"custom"
    assert other.read_text(encoding="utf-8") == "keep"


def test_release_uses_current_config_schema(tmp_path):
    import json

    out = tmp_path / "release-manifest.json"
    subprocess.run([sys.executable, str(daily_pilot.REPO_ROOT / "scripts" / "build_release.py"),
                    "--dist-dir", str(tmp_path), "--out", str(out)], cwd=tmp_path, check=True)
    manifest = json.loads(out.read_text(encoding="utf-8"))
    assert manifest["components"]["config_schema_version"] == daily_pilot.CONFIG_SCHEMA_VERSION
    assert manifest["schema"] == 1


@pytest.mark.parametrize("missing", ["all", "one"])
def test_incomplete_skill_source_fails_before_replacing_any_copy(installed, tmp_path, monkeypatch, missing):
    sync, dst = installed
    local = dst / "SKILL.md"
    local.write_text("keep this copy", encoding="utf-8")
    mock_repo = tmp_path / "partial"
    if missing == "one":
        shutil.copytree(sync.repo_skills_dir() / dst.name, mock_repo / dst.name)
    monkeypatch.setattr(sync, "SKILL_NAMES", (dst.name, "another-required-skill"))
    monkeypatch.setattr(sync, "repo_skills_dir", lambda: mock_repo)
    with pytest.raises(FileNotFoundError, match="SKILL.md"):
        sync.install_skills([str(dst.parent)])
    assert local.read_text(encoding="utf-8") == "keep this copy"
    status = sync.check_skills_status()
    assert status["missing"]
    assert not status["synced"]


@pytest.mark.parametrize("had_notes", [True, False])
def test_edit_after_snapshot_survives_promotion(installed, monkeypatch, had_notes):
    sync, dst = installed
    if had_notes:
        (dst / "notes.md").write_text("before backup", encoding="utf-8")
    original = sync._backup_edits

    def pause_after_backup(target, digest):
        backup = original(target, digest)
        (target / "notes.md").write_text("last edit", encoding="utf-8")
        return backup

    with monkeypatch.context() as patch:
        patch.setattr(sync, "_backup_edits", pause_after_backup)
        with pytest.raises(OSError, match="changed"):
            sync.install_skills([str(dst.parent)])
    assert (dst / "notes.md").read_text(encoding="utf-8") == "last edit"
    assert (dst / "SKILL.md").is_file()
    assert not list(dst.parent.glob(".daily-pilot-stage-*"))
    retry = sync.install_skills([str(dst.parent)])
    saved = Path(retry["installed"][0]["backup"])
    assert (saved / "notes.md").read_text(encoding="utf-8") == "last edit"


def test_registration_during_copy_is_retained(installed, monkeypatch, tmp_path):
    from daily_pilot import config

    sync, dst = installed
    other = str((tmp_path / "other assistant").resolve())
    original = sync._backup_edits

    def register_during_backup(target, digest):
        config.update_state(installed_skill_roots=[other], concurrent_marker=123)
        return original(target, digest)

    with monkeypatch.context() as patch:
        patch.setattr(sync, "_backup_edits", register_during_backup)
        sync.install_skills([str(dst.parent)])
    after = config.load_state()
    assert after["concurrent_marker"] == 123
    assert set(after["installed_skill_roots"]) == {str(dst.parent.resolve()), other}
    assert len(sync.install_skills([str(dst.parent)])["installed"]) == 2


@pytest.mark.parametrize("bad_roots", ["not-a-list", [""], [None], {"not": "paths"}])
def test_invalid_registry_stops_before_installing_anything(tmp_path, monkeypatch, bad_roots):
    from daily_pilot import config, skill_sync

    monkeypatch.setenv("DAILY_PILOT_HOME", str(tmp_path / "pilot"))
    target = tmp_path / "untouched"
    config.update_state(installed_skill_roots=bad_roots)
    before = config.state_path().read_bytes()
    with pytest.raises(ValueError, match="installed_skill_roots"):
        skill_sync.install_skills([str(target)])
    assert config.state_path().read_bytes() == before
    assert not target.exists()
