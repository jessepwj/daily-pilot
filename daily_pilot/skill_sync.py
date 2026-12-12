"""Install, detect, verify, and bulk-sync Daily Pilot skills across AI assistants."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from daily_pilot import REPO_ROOT, read_version
from daily_pilot.config import edit_state, home_dir, load_state

SKILL_NAMES = (
    "daily-pilot-setup",
    "daily-pilot-phone",
    "daily-pilot-wechat",
    "daily-pilot-record",
)
META_FILE = ".daily-pilot-skill.json"


def repo_skills_dir() -> Path:
    return REPO_ROOT / "skills"


def _dir_sha256(path: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(path.rglob("*")):
        rel = p.relative_to(path).as_posix().encode("utf-8")
        if p.is_symlink():
            h.update(b"\0link\0" + rel + b"\0" + os.fsencode(os.readlink(p)) + b"\0")
        elif p.is_dir() and not any(p.iterdir()):
            h.update(b"\0empty\0" + rel + b"\0")
        elif p.is_file() and p != path / META_FILE:
            h.update(rel)
            h.update(b"\0")
            h.update(p.read_bytes())
            h.update(b"\0")
    return h.hexdigest()


def discover_ai_skill_roots() -> list[dict[str, Any]]:
    """Detect common global AI assistant skill directories on the user's machine."""
    home = Path.home()
    candidates = [
        ("agents", home / ".agents" / "skills", home / ".agents"),
        ("codex", home / ".codex" / "skills", home / ".codex"),
        ("claude", home / ".claude" / "skills", home / ".claude"),
        ("antigravity", home / ".gemini" / "antigravity" / "skills", home / ".gemini"),
        ("cursor", home / ".cursor" / "skills", home / ".cursor"),
        ("opencode", home / ".config" / "opencode" / "skills", home / ".config" / "opencode"),
        ("windsurf", home / ".codeium" / "windsurf" / "skills", home / ".codeium" / "windsurf"),
    ]
    found: list[dict[str, Any]] = []
    for name, skill_dir, parent_dir in candidates:
        exists = skill_dir.exists() or parent_dir.exists()
        found.append({
            "assistant": name,
            "path": str(skill_dir),
            "detected": exists,
            "skill_dir_exists": skill_dir.exists(),
        })
    return found


def _backup_edits(dst: Path, digest: str) -> Path | None:
    """Preserve local additions and changes, not ordinary version-to-version replacements."""
    actual = _dir_sha256(dst)
    if actual == digest:
        return None
    try:
        marker = dst / META_FILE
        meta = None if marker.is_symlink() else json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        meta = None
    if isinstance(meta, dict) and meta.get("skill") == dst.name and meta.get("sha256") == actual:
        return None
    backups = home_dir() / "skill-backups"
    if backups.resolve().is_relative_to(dst.resolve()):
        raise ValueError("Skill backup directory must be outside the installed skill.")
    backups.mkdir(exist_ok=True)
    target = Path(tempfile.mkdtemp(dir=backups)) / dst.name
    try:
        shutil.copytree(dst, target, symlinks=True)
        if _dir_sha256(target) != actual or _dir_sha256(dst) != actual:
            raise OSError("Local skill changed during backup. Keeping the original.")
        return target
    except Exception:
        shutil.rmtree(target.parent, ignore_errors=True)
        raise


def _installed_entry(path: Path) -> tuple[str, str] | None:
    if path.is_symlink():
        return "symlink", os.readlink(path)
    if path.exists():
        return "copy", _dir_sha256(path)
    return None


@contextmanager
def _stage_skill(dst: Path, expected: tuple[str, str] | None):
    """Prepare a complete replacement on the same volume and restore the old entry if promotion fails."""
    tmp = Path(tempfile.mkdtemp(prefix=".daily-pilot-stage-", dir=dst.parent))
    previous = tmp / "previous"
    installed = False
    try:
        yield tmp / "next"
        if dst.is_symlink() or dst.exists():
            dst.rename(previous)
        try:
            # Installation and backups can take time. Protect edits made after the initial check.
            if _installed_entry(previous) != expected:
                raise OSError(f"Local skill changed during installation. Retry to back up the new edit: {dst}")
            (tmp / "next").rename(dst)
            installed = True
        except OSError:
            if previous.is_symlink() or previous.exists():
                if dst.is_symlink() or dst.exists():
                    raise OSError(f"A new skill appeared during installation. Previous copy kept at {previous}")
                previous.rename(dst)
            raise
    finally:
        # If restoration itself failed, leave the previous copy in place for recovery.
        if installed or not (previous.is_symlink() or previous.exists()):
            shutil.rmtree(tmp)


def _registered_roots(state: dict[str, Any]) -> list[str]:
    paths = state.get("installed_skill_roots", [])
    if not isinstance(paths, list) or not all(isinstance(p, str) and p.strip() for p in paths):
        raise ValueError("state.json 中的 installed_skill_roots 需要是目录列表，未覆盖已有记录。")
    return paths


def install_skills(
    targets: list[str] | None = None,
    prefer_symlink: bool = False,
) -> dict[str, Any]:
    """Install or update all Daily Pilot skills into global target AI skill roots."""
    # The updater can replace the checkout after importing this module.
    installed_version = read_version()
    src_root = repo_skills_dir()
    # A wheel may have Python code without the repository's separate skills directory.
    # Check the entire source before replacing the first installed directory.
    missing = [skill for skill in SKILL_NAMES if not (src_root / skill / "SKILL.md").is_file()]
    if missing:
        raise FileNotFoundError(
            f"缺少技能源文件 SKILL.md（{', '.join(missing)}）。请从完整的 Daily Pilot 源码目录运行安装脚本。"
        )
    if not targets:
        home = Path.home()
        # Install globally into universal + major AI agent roots so EVERY AI on the machine
        # (Codex, Claude Code, Antigravity, Cursor, OpenCode, Windsurf, etc.) shares Daily Pilot & the Second Brain
        always = [
            str(home / ".agents" / "skills"),
            str(home / ".codex" / "skills"),
            str(home / ".claude" / "skills"),
        ]
        detected = [d["path"] for d in discover_ai_skill_roots() if d["detected"]]
        targets = list(dict.fromkeys(always + detected))

    # Merge with previously registered install roots so updates never leave stale copies
    st = load_state(strict=True)
    prev_roots = _registered_roots(st)
    all_roots: list[str] = []
    for t in list(targets) + prev_roots:
        norm = str(Path(t).expanduser().resolve())
        if norm not in all_roots:
            all_roots.append(norm)

    results: list[dict[str, Any]] = []
    for root_str in all_roots:
        root = Path(root_str)
        root.mkdir(parents=True, exist_ok=True)
        for skill in SKILL_NAMES:
            src = src_root / skill
            dst = root / skill
            digest = _dir_sha256(src)
            method = "copy"

            backup = None
            expected = _installed_entry(dst)
            if dst.is_symlink():
                if dst.resolve() != src.resolve():
                    raise ValueError(f"Refusing to replace an unrelated skill symlink: {dst}")
            elif dst.exists():
                if dst.resolve() == src.resolve():
                    raise ValueError("Cannot install a skill over its own source.")
                backup = _backup_edits(dst, digest)

            with _stage_skill(dst, expected) as staged:
                if prefer_symlink:
                    try:
                        os.symlink(src, staged, target_is_directory=True)
                        method = "symlink"
                    except OSError:
                        shutil.copytree(src, staged)
                        method = "copy"
                else:
                    shutil.copytree(src, staged)

                if method == "copy":
                    if _dir_sha256(staged) != digest:
                        raise OSError("Skill copy did not match its source. Keeping the original.")
                    meta = {
                        "skill": skill,
                        "version": installed_version,
                        "sha256": digest,
                        "source_repo": str(REPO_ROOT),
                    }
                    (staged / META_FILE).write_text(
                        json.dumps(meta, ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8",
                    )
            results.append({
                "root": str(root),
                "skill": skill,
                "version": installed_version,
                "method": method,
                "sha256": digest[:12],
                **({"backup": str(backup)} if backup else {}),
            })

    # Another installation may have registered a different assistant while we copied our files.
    with edit_state() as latest:
        prior = [str(Path(p).expanduser().resolve()) for p in _registered_roots(latest)]
        roots = list(dict.fromkeys(all_roots + prior))
        latest.update(installed_skill_roots=roots, skills_version=installed_version)
    return {
        "ok": True,
        "version": installed_version,
        "roots": all_roots,
        "installed": results,
    }


def check_skills_status() -> dict[str, Any]:
    """Compare installed skills against current repo skills to detect drift/staleness."""
    expected_version = read_version()
    src_root = repo_skills_dir()
    st = load_state()
    roots = list(st.get("installed_skill_roots", []))
    if not roots:
        # Also scan existing assistant dirs in case user copied manually
        for d in discover_ai_skill_roots():
            p = Path(d["path"])
            if p.exists() and any((p / s).exists() for s in SKILL_NAMES):
                roots.append(str(p))

    outdated: list[dict[str, Any]] = []
    synced: list[dict[str, Any]] = []
    missing: list[str] = []

    if not roots:
        return {
            "installed": False,
            "roots": [],
            "synced": [],
            "outdated": [],
            "missing": list(SKILL_NAMES),
        }

    for root_str in roots:
        root = Path(root_str)
        for skill in SKILL_NAMES:
            src = src_root / skill
            if not (src / "SKILL.md").is_file():
                missing.append(str(src / "SKILL.md"))
                continue
            expected_hash = _dir_sha256(src)
            dst = root / skill
            if not dst.exists():
                missing.append(f"{root}/{skill}")
                continue
            if dst.is_symlink():
                if dst.resolve() == src.resolve():
                    synced.append({"root": root_str, "skill": skill, "version": expected_version})
                else:
                    outdated.append({
                        "root": root_str,
                        "skill": skill,
                        "reason": "symlink_target_mismatch",
                    })
                continue
            meta_file = dst / META_FILE
            inst_ver = "unknown"
            inst_hash = _dir_sha256(dst)
            verified_copy = False
            if not meta_file.is_symlink() and meta_file.exists():
                try:
                    meta = json.loads(meta_file.read_text(encoding="utf-8"))
                    inst_ver = meta.get("version", "unknown") if isinstance(meta, dict) else "unknown"
                    # Older updaters stamped the previous version on the new files.
                    verified_copy = (
                        isinstance(meta, dict)
                        and meta.get("skill") == skill and meta.get("sha256") == expected_hash
                        and isinstance(inst_ver, str) and len(inst_ver.split(".")) == 3
                        and all(part.isdecimal() for part in inst_ver.split("."))
                        and tuple(map(int, inst_ver.split("."))) < tuple(map(int, expected_version.split(".")))
                    )
                except (OSError, ValueError):
                    pass
            if inst_hash != expected_hash or (inst_ver != expected_version and not verified_copy):
                outdated.append({
                    "root": root_str,
                    "skill": skill,
                    "installed_version": inst_ver,
                    "expected_version": expected_version,
                })
            else:
                synced.append({"root": root_str, "skill": skill, "version": inst_ver})

    return {
        "installed": True,
        "roots": roots,
        "synced": synced,
        "outdated": outdated,
        "missing": missing,
    }
