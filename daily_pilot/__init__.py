"""Daily Pilot: AI-assisted Android control, local WeChat reader, and lightweight daily recorder."""

from __future__ import annotations

from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
REPO_ROOT = PACKAGE_DIR.parent
DEFAULT_GITHUB_REPO = "jessepwj/daily-pilot"
APP_PACKAGE = "app.dailypilot.companion"
APP_PROVIDER_AUTHORITY = "app.dailypilot.companion.ctl"
CONFIG_SCHEMA_VERSION = 1


def read_version() -> str:
    vf = REPO_ROOT / "VERSION"
    if vf.exists():
        return vf.read_text(encoding="utf-8").strip()
    return "1.0.0"


__version__ = read_version()
