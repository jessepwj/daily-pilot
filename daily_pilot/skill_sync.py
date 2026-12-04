"""Install, detect, verify, and bulk-sync Daily Pilot skills across AI assistants."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from pathlib import Path
from typing import Any

from daily_pilot import REPO_ROOT, __version__
from daily_pilot.config import load_state, update_state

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
        if p.is_file() and p.name != META_FILE and "__pycache__" not in p.parts:
            rel = p.relative_to(path).as_posix().encode("utf-8")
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


def install_skills(
    targets: list[str] | None = None,
    prefer_symlink: bool = False,
) -> dict[str, Any]:
    """Install or update all Daily Pilot skills into global target AI skill roots."""
    src_root = repo_skills_dir()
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
    st = load_state()
    prev_roots = list(st.get("installed_skill_roots", []))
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
            if not src.exists():
                continue
            dst = root / skill
            digest = _dir_sha256(src)
            method = "copy"

            if dst.is_symlink():
                dst.unlink()
            elif dst.exists():
                shutil.rmtree(dst)

            if prefer_symlink:
                try:
                    os.symlink(src, dst, target_is_directory=True)
                    method = "symlink"
                except OSError:
                    shutil.copytree(src, dst)
                    method = "copy"
            else:
                shutil.copytree(src, dst)

            if method == "copy":
                meta = {
                    "skill": skill,
                    "version": __version__,
                    "sha256": digest,
                    "source_repo": str(REPO_ROOT),
                }
                (dst / META_FILE).write_text(
                    json.dumps(meta, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8",
                )
            results.append({
                "root": str(root),
                "skill": skill,
                "version": __version__,
                "method": method,
                "sha256": digest[:12],
            })

    update_state(installed_skill_roots=all_roots, skills_version=__version__)
    return {
        "ok": True,
        "version": __version__,
        "roots": all_roots,
        "installed": results,
    }


def check_skills_status() -> dict[str, Any]:
    """Compare installed skills against current repo skills to detect drift/staleness."""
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
            if not src.exists():
                continue
            expected_hash = _dir_sha256(src)
            dst = root / skill
            if not dst.exists():
                missing.append(f"{root}/{skill}")
                continue
            if dst.is_symlink():
                if dst.resolve() == src.resolve():
                    synced.append({"root": root_str, "skill": skill, "version": __version__})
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
            if meta_file.exists():
                try:
                    meta = json.loads(meta_file.read_text(encoding="utf-8"))
                    inst_ver = meta.get("version", "unknown")
                except Exception:
                    pass
            if inst_hash != expected_hash or inst_ver != __version__:
                outdated.append({
                    "root": root_str,
                    "skill": skill,
                    "installed_version": inst_ver,
                    "expected_version": __version__,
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
