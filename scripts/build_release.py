#!/usr/bin/env python3
"""Generate release-manifest.json with component versions and SHA256 checksums."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default="jessepwj/daily-pilot")
    ap.add_argument("--dist-dir", default=str(REPO_ROOT / "dist"))
    ap.add_argument("--out", default=str(REPO_ROOT / "dist" / "release-manifest.json"))
    ap.add_argument("--notes", default="", help="一句话中文版本亮点（用于更新提醒展示给用户）")
    args = ap.parse_args()

    sys.path.insert(0, str(REPO_ROOT))
    from daily_pilot import CONFIG_SCHEMA_VERSION

    version = (REPO_ROOT / "VERSION").read_text(encoding="utf-8").strip()
    # The phone app has its own version (it does not change in every release): the one in its manifest
    import re

    m = re.search(r'android:versionName="([^"]+)"', (REPO_ROOT / "apps" / "android-companion" / "AndroidManifest.xml").read_text(encoding="utf-8"))
    app_version = m.group(1) if m else version
    tag = f"v{version}"
    base_url = f"https://github.com/{args.repo}/releases/download/{tag}"
    dist = Path(args.dist_dir)

    artifacts: dict[str, dict[str, str]] = {
        "source_tarball": {
            "version": version,
            "filename": f"{tag}.tar.gz",
            "url": f"https://github.com/{args.repo}/archive/refs/tags/{tag}.tar.gz",
            "sha256": "",
        }
    }
    apk = dist / "daily-pilot-companion.apk"
    if apk.is_file():
        artifacts["companion_apk"] = {
            "version": app_version,
            "filename": apk.name,
            "url": f"{base_url}/{apk.name}",
            "sha256": sha256_file(apk),
        }
    plfd = dist / "plfd.jar"
    if plfd.is_file():
        artifacts["plfd_jar"] = {
            "version": app_version,
            "filename": plfd.name,
            "url": f"{base_url}/{plfd.name}",
            "sha256": sha256_file(plfd),
        }

    manifest = {
        "schema": 1,
        "version": version,
        "tag": tag,
        "published_at": datetime.now(timezone.utc).isoformat(),
        "repo": args.repo,
        "notes": args.notes.strip(),
        "components": {
            "cli_version": version,
            "skills_version": version,
            "android_apk_version": app_version,
            "plfd_jar_version": app_version,
            "config_schema_version": CONFIG_SCHEMA_VERSION,
        },
        "artifacts": artifacts,
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
