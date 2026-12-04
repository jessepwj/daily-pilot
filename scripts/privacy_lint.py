#!/usr/bin/env python3
"""Privacy & hardcode linter: ensures no personal paths, private IPs, keys, or names leak into repo."""

from __future__ import annotations

import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

FORBIDDEN_PATTERNS = [
    (r"/Users/[a-zA-Z0-9._-]+/", "Hardcoded macOS user path"),
    (r"C:\\Users\\[a-zA-Z0-9._-]+\\", "Hardcoded Windows user path"),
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
TEXT_EXTS = {".py", ".java", ".xml", ".md", ".json", ".yml", ".yaml", ".toml", ".txt", ".ps1", ".sh"}


def main() -> int:
    hits: list[str] = []
    self_path = Path(__file__).resolve()
    for p in sorted(REPO_ROOT.rglob("*")):
        if any(part in SKIP_DIRS for part in p.parts):
            continue
        if not p.is_file() or p.resolve() == self_path:
            continue
        if p.suffix.lower() not in TEXT_EXTS and p.name not in ("VERSION", "LICENSE"):
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        rel = p.relative_to(REPO_ROOT)
        for lineno, line in enumerate(text.splitlines(), start=1):
            for pat, reason in FORBIDDEN_PATTERNS:
                if re.search(pat, line):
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
