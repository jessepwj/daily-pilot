"""Automatic safe retention & cleanup for both Android companion and PC raw data.

Safety invariants (NEVER violated):
1. Permanent assets are NEVER deleted: Obsidian vault (`wiki/`), HTML timelines
   (`timeline/`), ASR transcripts (`phone/transcripts/`), voiceprint profiles,
   user config, and PC WeChat's own database (`xwechat_files`).
2. Phone-side deletion is NEVER blind `rm`: PC sends exact `(rel_path, size, sha256)`
   receipts via Companion `Ctl.confirm`, and on-device `Cleanup.java` verifies
   both file size AND SHA-256 before deleting completed files. Today's active
   append-only JSONL files and in-progress recordings are never confirmed early.
3. PC-side deletion of raw audio/logs/snapshots/bundles ONLY deletes items older
   than their configured retention days AND (by default) ONLY when that day's
   daily note (`wiki/daily/YYYY-MM-DD.md`) has already been published and audio
   files have saved transcripts or were verified as entirely silent by a full decode.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from daily_pilot.audio.silence import is_digital_silence, recording_identity
from daily_pilot.config import load_config, load_state, update_state
from daily_pilot.record.vault import get_vault_dir

AUDIO_EXTS = (".m4a", ".mp3", ".wav", ".aac", ".ogg", ".amr", ".opus")
_REC_CONF_RE = re.compile(r"^rec/\d{8}/rec_\d{8}_\d{6}\.m4a$")
_DAY_JSONL_YMD_RE = re.compile(r"^(timeline|notif|events)/(\d{8})\.jsonl$")
_DAY_JSONL_ISO_RE = re.compile(r"^(timeline|notif|events)/(\d{4}-\d{2}-\d{2})\.jsonl$")
_ISO_DATE_RE = re.compile(r"(20\d{2}-\d{2}-\d{2})")
_COMPACT_DATE_RE = re.compile(r"(20\d{2})(\d{2})(\d{2})")


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _extract_day(path: Path) -> date | None:
    """Infer YYYY-MM-DD from filename or parent directory name, falling back to mtime."""
    for text in (path.name, path.parent.name):
        m = _ISO_DATE_RE.search(text)
        if m:
            try:
                return date.fromisoformat(m.group(1))
            except ValueError:
                pass
        m2 = _COMPACT_DATE_RE.search(text)
        if m2:
            try:
                return date(int(m2.group(1)), int(m2.group(2)), int(m2.group(3)))
            except ValueError:
                pass
    try:
        return datetime.fromtimestamp(path.stat().st_mtime).date()
    except OSError:
        return None


def _dir_usage(path: Path) -> dict[str, Any]:
    files = 0
    total_bytes = 0
    if path.is_dir():
        for p in path.rglob("*"):
            if p.is_file():
                try:
                    total_bytes += p.stat().st_size
                    files += 1
                except OSError:
                    pass
    return {"files": files, "bytes": total_bytes, "mb": round(total_bytes / (1024 * 1024), 2)}


def _published_days(vault_dir: Path) -> set[str]:
    daily_dir = vault_dir / "wiki" / "daily"
    out: set[str] = set()
    if daily_dir.is_dir():
        for p in daily_dir.glob("*.md"):
            m = _ISO_DATE_RE.match(p.stem)
            if m and p.stat().st_size > 0:
                out.add(m.group(1))
    return out


def _has_transcript_for_audio(audio_file: Path, is_call_rec: bool, directory: Path) -> bool:
    """Only the collector's exact, completed transcript can release this recording."""
    kind = "rec"
    key = audio_file.stem
    try:
        if is_call_rec:
            kind = "app_call" if "app" in audio_file.parent.name.lower() else "call"
            day = datetime.fromtimestamp(audio_file.stat().st_mtime).strftime("%Y%m%d")
            key = f"{kind}_{day}_{key}"
        with (directory / f"{key}.json").open(encoding="utf-8-sig") as f:
            result = json.load(f)
        if not isinstance(result, dict) or result.get("ok") is not True:
            return False
        if result.get("source_kind", kind) != kind or result.get("provider") == "none":
            return False
        if result.get("file") and Path(result["file"]).resolve() != audio_file.resolve():
            return False
        if result.get("file_mtime") and result["file_mtime"] != datetime.fromtimestamp(audio_file.stat().st_mtime).isoformat():
            return False
        return isinstance(result.get("text"), str) and bool(result["text"].strip())
    except (OSError, ValueError, TypeError, RuntimeError, OverflowError):
        return False


def _prune_empty_subdirs(root: Path) -> int:
    removed = 0
    if not root.is_dir():
        return 0
    dirs = sorted([p for p in root.rglob("*") if p.is_dir()], key=lambda p: len(p.parts), reverse=True)
    for d in dirs:
        try:
            if not any(d.iterdir()):
                d.rmdir()
                removed += 1
        except OSError:
            pass
    return removed


def _load_confirmed_cache(base_dir: Path) -> dict[str, dict[str, Any]]:
    p = base_dir / ".confirmed_sent.json"
    if p.is_file():
        try:
            obj = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
    return {}


def _save_confirmed_cache(base_dir: Path, cache: dict[str, dict[str, Any]]) -> None:
    p = base_dir / ".confirmed_sent.json"
    # Cap cache entries to avoid unbounded growth while keeping recent confirmations
    if len(cache) > 8000:
        keys = sorted(cache.keys())[-6000:]
        cache = {k: cache[k] for k in keys}
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cache, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    tmp.replace(p)


def confirm_pulled_phone_files(
    base_dir: Path | None = None,
    serial: str | None = None,
    today: date | None = None,
    min_audio_age_sec: int = 180,
) -> dict[str, Any]:
    """Send `(rel_path, size, sha256)` confirm receipts to Companion `Ctl.confirm` (ADB or Wireless Bridge).

    On-device `Cleanup.java` verifies both size and SHA-256 before deleting each file,
    so incomplete or mismatched files are never deleted on the phone.
    """
    cfg = load_config()
    ret = cfg.get("retention", {})
    if not ret.get("phone_confirm_after_pull", True):
        return {"ok": True, "skipped": True, "reason": "phone_confirm_after_pull_disabled"}

    phone_dir = base_dir or (Path(cfg["paths"]["data_dir"]).expanduser() / "phone")
    if not phone_dir.is_dir():
        return {"ok": True, "confirmed_new": 0, "already_confirmed": 0, "skipped_active": 0}

    cur_day = today or date.today()
    today_ymd = cur_day.strftime("%Y%m%d")
    now_ts = time.time()
    cache = _load_confirmed_cache(phone_dir)

    candidates: list[tuple[str, int, str]] = []
    already = 0
    skipped_active = 0

    for sub in ("rec", "timeline", "notif", "events"):
        sub_dir = phone_dir / sub
        if not sub_dir.is_dir():
            continue
        for f in sorted(sub_dir.rglob("*")):
            if not f.is_file():
                continue
            rel = f.relative_to(phone_dir).as_posix()
            try:
                st = f.stat()
            except OSError:
                continue
            if st.st_size <= 0:
                continue

            eligible = False
            if _REC_CONF_RE.match(rel):
                if (now_ts - st.st_mtime) >= min_audio_age_sec:
                    eligible = True
                else:
                    skipped_active += 1
            else:
                m1 = _DAY_JSONL_YMD_RE.match(rel)
                m2 = _DAY_JSONL_ISO_RE.match(rel)
                if m1:
                    if m1.group(2) < today_ymd:
                        eligible = True
                    else:
                        skipped_active += 1
                elif m2:
                    if m2.group(2).replace("-", "") < today_ymd:
                        eligible = True
                    else:
                        skipped_active += 1

            if not eligible:
                continue

            cached = cache.get(rel)
            if isinstance(cached, dict) and int(cached.get("size", -1)) == st.st_size and cached.get("sha256"):
                already += 1
                continue

            sha = _sha256_file(f)
            candidates.append((rel, st.st_size, sha))

    if not candidates:
        return {
            "ok": True,
            "confirmed_new": 0,
            "already_confirmed": already,
            "skipped_active": skipped_active,
        }

    from daily_pilot.phone.companion import ctl_call

    confirmed_new = 0
    errors: list[str] = []
    batch_size = 500
    for i in range(0, len(candidates), batch_size):
        batch = candidates[i : i + batch_size]
        text = "\n".join(f"{rel}\t{size}\t{sha}" for rel, size, sha in batch) + "\n"
        b64 = base64.b64encode(text.encode("utf-8")).decode("ascii")
        res = ctl_call("confirm", raw_arg=f"b64:{b64}", serial=serial)
        if res.get("ok"):
            for rel, size, sha in batch:
                cache[rel] = {"size": size, "sha256": sha, "confirmed_at": datetime.now().isoformat()}
            confirmed_new += len(batch)
        else:
            errors.append(str(res.get("error") or "ctl confirm failed"))
            break

    if confirmed_new > 0:
        _save_confirmed_cache(phone_dir, cache)

    return {
        "ok": len(errors) == 0,
        "confirmed_new": confirmed_new,
        "already_confirmed": already,
        "skipped_active": skipped_active,
        "errors": errors,
    }


def sync_phone_cleanup_config(serial: str | None = None) -> dict[str, Any]:
    """Push PC `retention.phone_*` settings to Android Companion `mod_cleanup` (ADB or Bridge)."""
    cfg = load_config()
    ret = cfg.get("retention", {})
    enabled = bool(ret.get("phone_cleanup_enabled", True))
    unconf_days = max(1, min(365, int(ret.get("phone_unconfirmed_days", 30))))
    min_free_gb = max(1.0, float(ret.get("phone_min_free_gb", 5)))
    # Remind after a week without the computer, a week before anything would be dropped, and the day before.
    remind_days = sorted({d for d in (7, unconf_days - 7, unconf_days - 1) if 1 <= d < unconf_days}) or [max(1, unconf_days - 1)]

    payload = {
        "mod_cleanup": True,
        "mod_cleanup_cfg.dry_run": not enabled,
        "mod_cleanup_cfg.unconfirmed_days": unconf_days,
        "mod_cleanup_cfg.remind_days": remind_days,
        "mod_cleanup_cfg.pressure_min_age_days": min(7, unconf_days),
        "mod_cleanup_cfg.min_free_gb": min_free_gb,
        "mod_cleanup_cfg.dirs": ["raw", "timeline", "notif", "events", "shots", "glasscam.log.1", "rec"],
    }
    from daily_pilot.phone.companion import ctl_call

    res = ctl_call("set_config", payload=payload, serial=serial)  # the companion's method is set_config ("set" was never understood)
    return {
        "ok": bool(res.get("ok")),
        "applied": payload if res.get("ok") else {},
        "phone_response": res,
    }


def run_pc_retention(
    dry_run: bool = False,
    data_dir: Path | None = None,
    vault_dir: Path | None = None,
    today: date | None = None,
) -> dict[str, Any]:
    """Safely prune expired raw/intermediate files on PC while strictly protecting organized assets."""
    try:
        cfg = load_config(strict=True)
        ret = cfg["retention"]
        if not isinstance(ret, dict) or any(type(ret.get(k)) is not bool for k in (
            "require_published_before_delete", "require_transcribed_audio"
        )):
            raise ValueError("invalid retention policy")
        audio_days = int(ret.get("audio_keep_days", 15))
        raw_phone_days = int(ret.get("raw_phone_keep_days", 15))
        wechat_days = int(ret.get("wechat_raw_keep_days", 15))
        pc_days = int(ret.get("pc_raw_keep_days", 30))
        bundle_days = int(ret.get("bundle_keep_days", 15))
    except (OSError, KeyError, ValueError, TypeError, RecursionError, OverflowError):
        return {"ok": False, "dry_run": dry_run, "deleted_files": 0, "freed_bytes": 0,
                "error": "无法确认清理配置，已保留原始文件"}
    root_data = data_dir or Path(cfg["paths"]["data_dir"]).expanduser()
    root_vault = vault_dir or get_vault_dir()
    cur_day = today or date.today()

    req_published = bool(ret.get("require_published_before_delete", True))
    req_transcribed = bool(ret.get("require_transcribed_audio", True))

    published = _published_days(root_vault)
    transcripts = root_data / "phone" / "transcripts"

    deleted_files = 0
    freed_bytes = 0
    by_category: dict[str, dict[str, Any]] = {}
    kept_back: dict[str, list[str]] = {
        "untranscribed_audio": [],
        "unpublished_days": [],
    }
    unpublished_set: set[str] = set()

    def _record_del(cat: str, path: Path, size: int) -> None:
        nonlocal deleted_files, freed_bytes
        if not dry_run:
            try:
                path.unlink()
            except OSError:
                return
        deleted_files += 1
        freed_bytes += size
        entry = by_category.setdefault(cat, {"files": 0, "bytes": 0, "sample": []})
        entry["files"] += 1
        entry["bytes"] += size
        if len(entry["sample"]) < 5:
            try:
                entry["sample"].append(path.relative_to(root_data).as_posix())
            except ValueError:
                entry["sample"].append(path.name)

    # 1. Raw audio (`phone/rec/**` and `phone/call_rec/**`)
    if audio_days > 0:
        cut_audio = cur_day - timedelta(days=audio_days)
        for cat, sub, is_call in (
            ("phone_rec_audio", root_data / "phone" / "rec", False),
            ("phone_call_audio", root_data / "phone" / "call_rec", True),
        ):
            if not sub.is_dir():
                continue
            for f in sorted(sub.rglob("*")):
                if not f.is_file() or f.suffix.lower() not in AUDIO_EXTS:
                    continue
                fday = _extract_day(f)
                if fday is None or fday >= cut_audio:
                    continue
                day_iso = fday.isoformat()
                if req_published and day_iso not in published:
                    unpublished_set.add(day_iso)
                    continue
                before = recording_identity(f)
                if not before:
                    continue
                # A missing/empty transcript never proves silence. Only the original
                # waveform can qualify for this exception to the transcript guard.
                if req_transcribed and not _has_transcript_for_audio(f, is_call, transcripts):
                    if not is_digital_silence(f):
                        if len(kept_back["untranscribed_audio"]) < 20:
                            kept_back["untranscribed_audio"].append(f.name)
                        continue
                if recording_identity(f) == before:
                    _record_del(cat, f, before.size)
            if not dry_run:
                _prune_empty_subdirs(sub)

    # 2. Raw phone JSONL (`phone/notif`, `phone/events`, `phone/timeline`, `phone/health`)
    if raw_phone_days > 0:
        cut_phone = cur_day - timedelta(days=raw_phone_days)
        for sub_name in ("notif", "events", "timeline", "health"):
            sub = root_data / "phone" / sub_name
            if not sub.is_dir():
                continue
            for f in sorted(sub.rglob("*")):
                if not f.is_file() or f.name.startswith("."):
                    continue
                fday = _extract_day(f)
                if fday is None or fday >= cut_phone:
                    continue
                day_iso = fday.isoformat()
                if req_published and day_iso not in published:
                    unpublished_set.add(day_iso)
                    continue
                try:
                    sz = f.stat().st_size
                except OSError:
                    continue
                _record_del("phone_raw_logs", f, sz)

    # 3. Exported WeChat daily JSON snapshots (`DailyPilotData/wechat/YYYY-MM-DD.json` ONLY, never PC WeChat DB)
    if wechat_days > 0:
        cut_wx = cur_day - timedelta(days=wechat_days)
        wx_dir = root_data / "wechat"
        if wx_dir.is_dir():
            for f in sorted(wx_dir.glob("*.json")):
                if not f.is_file():
                    continue
                fday = _extract_day(f)
                if fday is None or fday >= cut_wx:
                    continue
                day_iso = fday.isoformat()
                if req_published and day_iso not in published:
                    unpublished_set.add(day_iso)
                    continue
                try:
                    sz = f.stat().st_size
                except OSError:
                    continue
                _record_del("wechat_raw_snapshots", f, sz)

    # 4. PC foreground presence logs (`pc/YYYY-MM-DD.jsonl`)
    if pc_days > 0:
        cut_pc = cur_day - timedelta(days=pc_days)
        pc_dir = root_data / "pc"
        if pc_dir.is_dir():
            for f in sorted(pc_dir.glob("*.jsonl")):
                if not f.is_file():
                    continue
                fday = _extract_day(f)
                if fday is None or fday >= cut_pc:
                    continue
                day_iso = fday.isoformat()
                if req_published and day_iso not in published:
                    unpublished_set.add(day_iso)
                    continue
                try:
                    sz = f.stat().st_size
                except OSError:
                    continue
                _record_del("pc_raw_presence", f, sz)

    # 5. Intermediate daily bundles (`bundles/YYYY-MM-DD.*`)
    if bundle_days > 0:
        cut_bundle = cur_day - timedelta(days=bundle_days)
        b_dir = root_data / "bundles"
        if b_dir.is_dir():
            for f in sorted(b_dir.iterdir()):
                if not f.is_file():
                    continue
                fday = _extract_day(f)
                if fday is None or fday >= cut_bundle:
                    continue
                day_iso = fday.isoformat()
                if req_published and day_iso not in published:
                    unpublished_set.add(day_iso)
                    continue
                try:
                    sz = f.stat().st_size
                except OSError:
                    continue
                _record_del("record_bundles", f, sz)

    # 6. Stale temporary files (`*.part`, `*.tmp` older than 24h)
    now_ts = time.time()
    # Walk once and skip permanent stores, including when the vault lives under data/.
    protected = {root_data / "wiki", root_data / "timeline", root_data / "phone" / "transcripts",
                 root_data / "voiceprint", root_data / "xwechat_files", root_vault / "wiki"}
    for base, dirs, files in os.walk(root_data):
        directory = Path(base)
        dirs[:] = [name for name in dirs if directory / name not in protected]
        for name in files:
            if not name.endswith((".part", ".tmp")):
                continue
            f = directory / name
            try:
                st = f.stat()
                if f.is_file() and now_ts - st.st_mtime >= 86400:
                    _record_del("stale_temp", f, st.st_size)
            except OSError:
                continue

    kept_back["unpublished_days"] = sorted(unpublished_set)[:30]
    freed_mb = round(freed_bytes / (1024 * 1024), 2)

    result = {
        "ok": True,
        "dry_run": dry_run,
        "data_dir": str(root_data),
        "vault_dir": str(root_vault),
        "deleted_files": deleted_files,
        "freed_bytes": freed_bytes,
        "freed_mb": freed_mb,
        "by_category": by_category,
        "kept_back": kept_back,
        "rules": {
            "audio_keep_days": audio_days,
            "raw_phone_keep_days": raw_phone_days,
            "wechat_raw_keep_days": wechat_days,
            "pc_raw_keep_days": pc_days,
            "bundle_keep_days": bundle_days,
            "require_published_before_delete": req_published,
            "require_transcribed_audio": req_transcribed,
        },
        "protected_forever": ["wiki/", "timeline/", "phone/transcripts/", "voiceprint/"],
    }

    if not dry_run:
        update_state(
            last_retention_at=datetime.now().isoformat(),
            last_retention_deleted=deleted_files,
            last_retention_freed_mb=freed_mb,
        )
    return result


def should_run_tick_retention(min_interval_hours: float = 20.0) -> bool:
    """Throttle automatic retention inside 30-min collect ticks to at most once per day."""
    cfg = load_config()
    if not cfg.get("retention", {}).get("auto_cleanup_on_tick", True):
        return False
    last = load_state().get("last_retention_at", "")
    if not last:
        return True
    try:
        elapsed = (datetime.now() - datetime.fromisoformat(last)).total_seconds()
        return elapsed >= min_interval_hours * 3600.0
    except ValueError:
        return True


def run_full_retention(
    dry_run: bool = False,
    include_phone: bool = True,
    serial: str | None = None,
) -> dict[str, Any]:
    """Run phone confirm + PC retention together."""
    pc_res = run_pc_retention(dry_run=dry_run)
    phone_res: dict[str, Any] = {"skipped": not include_phone or not pc_res.get("ok")}
    if include_phone and pc_res.get("ok"):
        if dry_run:
            phone_res = {"dry_run": True, "note": "预览模式未向手机发送 confirm 回执"}
        else:
            phone_res = confirm_pulled_phone_files(serial=serial)
    return {
        "ok": bool(pc_res.get("ok")),
        "dry_run": dry_run,
        "pc": pc_res,
        "phone": phone_res,
    }


def retention_status(include_phone: bool = True, serial: str | None = None) -> dict[str, Any]:
    """Inspect current retention policy, raw disk usage, preview cleanup, and phone Cleanup status."""
    cfg = load_config()
    ret = cfg.get("retention", {})
    data_dir = Path(cfg["paths"]["data_dir"]).expanduser()
    vault_dir = get_vault_dir()
    st = load_state()

    logs = [_dir_usage(data_dir / "phone" / name) for name in ("notif", "events", "timeline", "health")]
    disk_usage = {
        "phone_rec_audio": _dir_usage(data_dir / "phone" / "rec"),
        "phone_call_audio": _dir_usage(data_dir / "phone" / "call_rec"),
        "phone_transcripts_protected": _dir_usage(data_dir / "phone" / "transcripts"),
        "phone_raw_logs": {
            "files": sum(entry["files"] for entry in logs),
            "mb": round(sum(entry["bytes"] for entry in logs) / (1024 * 1024), 2),
        },
        "wechat_raw_snapshots": _dir_usage(data_dir / "wechat"),
        "pc_raw_presence": _dir_usage(data_dir / "pc"),
        "record_bundles": _dir_usage(data_dir / "bundles"),
        "vault_wiki_protected": _dir_usage(vault_dir / "wiki"),
    }

    preview = run_pc_retention(dry_run=True, data_dir=data_dir, vault_dir=vault_dir)
    phone_cleanup: dict[str, Any] = {"checked": False}
    if include_phone and cfg.get("phone", {}).get("enabled", True):
        try:
            from daily_pilot.phone.companion import ctl_call

            res = ctl_call("status", serial=serial)
            if res.get("ok"):
                data = res.get("data") or {}
                mods = data.get("mods") or {}
                phone_cleanup = {
                    "checked": True,
                    "connected": True,
                    "cleanup_module": mods.get("cleanup", {}),
                }
            else:
                phone_cleanup = {"checked": True, "connected": False, "reason": res.get("error", "")}
        except Exception as exc:
            phone_cleanup = {"checked": True, "connected": False, "reason": str(exc)}

    return {
        "ok": True,
        "policy": ret,
        "last_retention": {
            "at": st.get("last_retention_at", ""),
            "deleted_files": st.get("last_retention_deleted", 0),
            "freed_mb": st.get("last_retention_freed_mb", 0.0),
        },
        "disk_usage": disk_usage,
        "preview": preview,
        "phone_cleanup": phone_cleanup,
    }
