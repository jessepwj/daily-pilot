"""Zero-latency version check & update notice appended after every CLI tool run."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from daily_pilot import REPO_ROOT, __version__
from daily_pilot.config import home_dir, load_config, load_state
from daily_pilot.skill_sync import check_skills_status


def cache_path() -> Path:
    return home_dir() / "update-cache.json"


def parse_semver(ver: str) -> tuple[int, ...]:
    clean = ver.strip().lstrip("vV").split("-", 1)[0]
    parts: list[int] = []
    for p in clean.split("."):
        try:
            parts.append(int(p))
        except ValueError:
            parts.append(0)
    return tuple(parts) or (0,)


def is_newer(remote_ver: str, local_ver: str) -> bool:
    return parse_semver(remote_ver) > parse_semver(local_ver)


def compute_deps_hash() -> str:
    h = hashlib.sha256()
    for fname in ("requirements.txt", "requirements-wechat.txt"):
        p = REPO_ROOT / fname
        if p.exists():
            h.update(fname.encode("utf-8"))
            h.update(p.read_bytes())
    return h.hexdigest()[:16]


def fetch_remote_manifest(
    github_repo: str | None = None,
    manifest_url: str | None = None,
    timeout: float = 4.0,
) -> dict[str, Any]:
    """Fetch release-manifest.json from GitHub Releases (or explicit URL/file for testing)."""
    cfg = load_config()
    repo = github_repo or cfg.get("update", {}).get("github_repo", "jessepwj/daily-pilot")

    if manifest_url:
        if manifest_url.startswith(("http://", "https://")):
            req = urllib.request.Request(
                manifest_url,
                headers={"User-Agent": f"daily-pilot/{__version__}"},
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        p = Path(manifest_url).expanduser()
        return json.loads(p.read_text(encoding="utf-8"))

    # Public GitHub Release latest asset direct URL (no gh CLI or auth token required!)
    direct_url = (
        f"https://github.com/{repo}/releases/latest/download/release-manifest.json"
    )
    try:
        from daily_pilot.net import open_url

        with open_url(direct_url, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception:
        # Fallback to GitHub REST API latest release metadata
        api_url = f"https://api.github.com/repos/{repo}/releases/latest"
        api_req = urllib.request.Request(
            api_url,
            headers={
                "User-Agent": f"daily-pilot/{__version__}",
                "Accept": "application/vnd.github+json",
            },
        )
        with urllib.request.urlopen(api_req, timeout=timeout) as resp:
            rel = json.loads(resp.read().decode("utf-8"))
        tag = str(rel.get("tag_name", "")).lstrip("vV")
        assets = {a["name"]: a["browser_download_url"] for a in rel.get("assets", [])}
        if "release-manifest.json" in assets:
            from daily_pilot.net import open_url

            with open_url(assets["release-manifest.json"], timeout=timeout) as mresp:
                return json.loads(mresp.read().decode("utf-8"))
        return {
            "version": tag or __version__,
            "tag": rel.get("tag_name", f"v{__version__}"),
            "assets": assets,
            "notes": rel.get("body", ""),
        }


def refresh_cache(manifest_url: str | None = None, timeout: float = 4.0) -> dict[str, Any]:
    """Fetch remote manifest and write update-cache.json."""
    now = time.time()
    try:
        manifest = fetch_remote_manifest(manifest_url=manifest_url, timeout=timeout)
        payload = {
            "checked_at": now,
            "ok": True,
            "manifest": manifest,
            "error": "",
        }
    except Exception as exc:
        existing = _read_cache()
        payload = {
            "checked_at": now,
            "ok": False,
            "manifest": existing.get("manifest"),
            "error": str(exc),
        }
    cache_path().write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return payload


def _read_cache() -> dict[str, Any]:
    p = cache_path()
    if p.exists():
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {}


def _spawn_background_refresh() -> None:
    if os.environ.get("DAILY_PILOT_NO_BG_UPDATE_CHECK") == "1":
        return
    try:
        kwargs: dict[str, Any] = {
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
            "stdin": subprocess.DEVNULL,
        }
        if os.name == "nt":
            kwargs["creationflags"] = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        else:
            kwargs["start_new_session"] = True
        subprocess.Popen(
            [sys.executable, "-m", "daily_pilot", "update", "--check-bg"],
            **kwargs,
        )
    except Exception:
        pass


def get_update_notice(allow_bg_refresh: bool = True) -> dict[str, Any] | None:
    """Return structured update notice in ~0ms from cache + local component comparison."""
    cfg = load_config()
    if not cfg.get("update", {}).get("auto_remind", True):
        return None

    cache = _read_cache()
    interval_sec = float(cfg.get("update", {}).get("check_interval_hours", 12)) * 3600.0
    checked_at = float(cache.get("checked_at", 0) or 0)
    if allow_bg_refresh and (time.time() - checked_at) > interval_sec:
        _spawn_background_refresh()

    reasons: list[str] = []
    manifest = cache.get("manifest") or {}
    remote_ver = str(manifest.get("version", "")).strip()

    if remote_ver and is_newer(remote_ver, __version__):
        reasons.append(f"核心工具 {__version__} -> {remote_ver}")
        comp = manifest.get("components", {})
        if comp.get("skills_version") and is_newer(str(comp["skills_version"]), __version__):
            reasons.append(f"Skills -> {comp['skills_version']}")
        apk_v = comp.get("android_apk_version")
        if apk_v:
            st = load_state()
            local_apk = str(st.get("installed_apk_version", ""))
            if not local_apk or is_newer(str(apk_v), local_apk):
                reasons.append(f"安卓伴侣 App -> {apk_v}")

    # Also detect local drift (e.g. repo updated but AI skills or phone APK not synced yet)
    sk = check_skills_status()
    if sk["installed"] and (sk["outdated"] or sk["missing"]):
        reasons.append("已安装的 AI Skill 落后于本地代码")

    st = load_state()
    if st.get("pending_phone_apk_update"):
        reasons.append(f"手机端 App 待推送更新（{st['pending_phone_apk_update']}）")

    if not reasons:
        return None

    newer = bool(remote_ver and is_newer(remote_ver, __version__))
    target_ver = remote_ver if newer else __version__
    notes = str(manifest.get("notes") or manifest.get("changelog") or "").strip()
    notes_preview = notes.splitlines()[0][:140] if notes else ""
    summary_suffix = f" 亮点：{notes_preview}" if notes_preview else ""
    if not newer:
        # Nothing new was released: the program is current, parts of this machine just have not caught up with it
        # (the skills in the AI's folders, the app on the phone). Saying "发现新版本 v1.4.0（当前 v1.4.0）" helps nobody.
        return {
            "update_available": True,
            "current_version": __version__,
            "latest_version": target_ver,
            "items": reasons,
            "notes": "",
            "command": "daily-pilot update",
            "user_decision_rule": "这不是新版本，只是把这台电脑上还没跟上的部分补齐。做完手头的事直接运行 `daily-pilot update`，做完跟用户说一声就行。",
            "message": (
                f"[daily-pilot:update] [UPDATE_AVAILABLE] 程序已是最新（v{__version__}），但还有没同步完的：{'、'.join(reasons)}。"
                " 做完手头的事运行 `daily-pilot update` 补齐即可（不是新版本，不用专门问用户）。"
            ),
        }
    return {
        "update_available": True,
        "current_version": __version__,
        "latest_version": target_ver,
        "items": reasons,
        "notes": notes_preview,
        "command": "daily-pilot update",
        "user_decision_rule": "请先完成当前手头任务，再向用户说明新版本号与亮点，由用户自己决定是否更新；仅在用户同意后运行 `daily-pilot update`。",
        "message": (
            f"[daily-pilot:update] [UPDATE_AVAILABLE] 发现新版本 v{target_ver}（当前 v{__version__}；待更新：{'、'.join(reasons)}）。"
            f"{summary_suffix} 请先完成当前任务，再询问用户是否运行 `daily-pilot update` 整体更新（由用户决定）。"
        ),
    }
