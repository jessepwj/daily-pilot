#!/usr/bin/env python3
"""Privacy & hardcode linter: ensures no personal paths, private IPs, keys, or names leak into repo."""

from __future__ import annotations

import gzip
import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

# Made-up people the tests and docs use on purpose (the engine's tests live as "linzhi"); a path under one of these is not anyone's
PLACEHOLDER_USERS = ("linzhi", "yourname", "you", "user", "a")
# Secret-looking strings that are obviously fake, kept in the tests of the scrubbers that must hide real ones
FAKE_SECRET_MARKERS = ("abcdefghijklmnopqrstuvwx", "ABCDEFGHIJKLMNOPQRSTUVWX", "Sup3rSecretPw", "hunter2")
SECRET_REASONS = {"Possible API secret key", "Possible GitHub token"}

FORBIDDEN_PATTERNS = [
    (r"/Users/(?!(?:%s)/)[a-zA-Z0-9._-]+/" % "|".join(PLACEHOLDER_USERS), "Hardcoded macOS user path"),
    (r"C:\\Users\\(?!(?:%s)\\)[a-zA-Z0-9._-]+\\" % "|".join(PLACEHOLDER_USERS), "Hardcoded Windows user path"),
    (r"com\.panwejie\.", "Legacy personal Android package name"),
    (r"panwejie", "Personal username reference"),
    (r"30\.68203|104\.17519", "Hardcoded personal coordinates"),
    (r"EA:26:08:28:10:D0", "Hardcoded personal Bluetooth MAC"),
    (r"100\.74\.169\.42|100\.65\.16\.66|100\.109\.196\.104", "Hardcoded personal Tailscale IP"),
    (r"ou_[a-f0-9]{24,}", "Hardcoded Feishu open_id"),
    (r"sk-[A-Za-z0-9]{20,}", "Possible API secret key"),
    (r"ghp_[A-Za-z0-9]{20,}|gho_[A-Za-z0-9]{20,}", "Possible GitHub token"),
]

SKIP_DIRS = {".git", "__pycache__", "dist", "out", ".pytest_cache", ".venv", "venv"}
TEXT_EXTS = {".py", ".java", ".xml", ".md", ".json", ".yml", ".yaml", ".toml", ".txt", ".ps1", ".sh", ".html", ".js", ".cjs", ".swift", ".cs", ".gz"}


def _files() -> list[Path]:
    """What the repo ships: the files git tracks (and new ones not yet added, so a forgotten `git add` is still
    checked), never ignored local files such as the links next to the engine that point at someone's own data.
    Outside a git checkout (an unpacked release), every file under the folder."""
    try:
        out = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], cwd=REPO_ROOT,
                             capture_output=True, timeout=60)
        if out.returncode == 0:
            return sorted(REPO_ROOT / x for x in out.stdout.decode("utf-8", "replace").split("\0") if x)
    except (OSError, subprocess.SubprocessError):
        pass
    return sorted(REPO_ROOT.rglob("*"))


def _is_test(rel: Path) -> bool:
    return rel.name.startswith("test_") or "tests" in rel.parts


def main() -> int:
    hits: list[str] = []
    self_path = Path(__file__).resolve()
    for p in _files():
        if any(part in SKIP_DIRS for part in p.parts):
            continue
        if not p.is_file() or p.resolve() == self_path:
            continue
        if p.suffix.lower() not in TEXT_EXTS and p.name not in ("VERSION", "LICENSE"):
            continue
        try:
            data = p.read_bytes()
            text = (gzip.decompress(data) if p.suffix.lower() == ".gz" else data).decode("utf-8", errors="ignore")
        except OSError:
            continue
        rel = p.relative_to(REPO_ROOT)
        for lineno, line in enumerate(text.splitlines(), start=1):
            for pat, reason in FORBIDDEN_PATTERNS:
                if re.search(pat, line):
                    if reason in SECRET_REASONS and _is_test(rel) and any(m in line for m in FAKE_SECRET_MARKERS):
                        continue
                    hits.append(f"{rel}:{lineno}: [{reason}] {line.strip()[:120]}")

    if hits:
        print("PRIVACY LINT FAILED:")
        for h in hits:
            print("  " + h)
        return 1
    print("PRIVACY LINT PASSED: zero personal hardcodes or secrets found.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
