#!/usr/bin/env python3
"""Standalone lightweight update checker for Daily Pilot (inspired by Ego Lite).

Usage:
  python scripts/check_update.py            # fast cached check (~0ms) + async refresh if stale
  python scripts/check_update.py --force    # force live check against GitHub Release manifest
  python scripts/check_update.py --json     # structured JSON output for AI agents

Design:
  - Never auto-updates without user approval.
  - Emits `[daily-pilot:update]` when an update or local Skill/APK drift is detected so
    any AI assistant knows to finish the current task first and ask the user whether to run
    `daily-pilot update`.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from daily_pilot import __version__
from daily_pilot.textio import utf8_stdio
from daily_pilot.version_check import get_update_notice, refresh_cache


def main(argv: list[str] | None = None) -> int:
    utf8_stdio()
    ap = argparse.ArgumentParser(description="检查 Daily Pilot（代码/Skill/依赖/手机 App）是否有新版本")
    ap.add_argument("--force", action="store_true", help="立即联网检查最新版本（忽略 12 小时缓存）")
    ap.add_argument("--json", action="store_true", dest="as_json", help="输出结构化 JSON")
    ap.add_argument("--manifest-url", default=None, help="自定义 release-manifest.json URL 或路径")
    args = ap.parse_args(argv)

    refreshed = None
    if args.force:
        refreshed = refresh_cache(manifest_url=args.manifest_url, timeout=6.0)
        notice = get_update_notice(allow_bg_refresh=False)
    else:
        notice = get_update_notice(allow_bg_refresh=True)

    payload = {
        "ok": True if (refreshed is None or refreshed.get("ok", False)) else False,
        "current_version": __version__,
        "update_available": bool(notice),
        "update_notice": notice,
    }
    if refreshed is not None and not refreshed.get("ok"):
        payload["error"] = refreshed.get("error", "")

    if args.as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        if notice:
            print(notice["message"])
        else:
            print(f"[daily-pilot:ok] 当前版本 v{__version__} 已是最新（含 Skill 与组件）。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
