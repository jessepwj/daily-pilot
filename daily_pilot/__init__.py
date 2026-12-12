"""Daily Pilot: AI-assisted Android control, local WeChat reader, and lightweight daily recorder."""

from __future__ import annotations

from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
REPO_ROOT = PACKAGE_DIR.parent
DEFAULT_GITHUB_REPO = "jessepwj/daily-pilot"
APP_PACKAGE = "app.dailypilot.companion"
APP_PROVIDER_AUTHORITY = "app.dailypilot.companion.ctl"
CONFIG_SCHEMA_VERSION = 2


def read_version() -> str:
    vf = REPO_ROOT / "VERSION"
    # In a wheel the parent is a shared directory, where VERSION may belong to another package.
    if vf.is_file() and (REPO_ROOT / "pyproject.toml").is_file():
        return vf.read_text(encoding="utf-8").strip()
    # An installed wheel has distribution metadata instead of a repository VERSION file.
    from importlib.metadata import PackageNotFoundError, version

    try:
        return version("daily-pilot")
    except PackageNotFoundError:
        return "1.0.0"


__version__ = read_version()
