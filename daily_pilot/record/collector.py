"""Unified single-tick collector (`daily-pilot collect --tick`), replacing 30 fragmented tasks."""

from __future__ import annotations

import json
import subprocess
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from daily_pilot.audio.transcribe import transcribe_audio
from daily_pilot.config import atomic_write_text, load_config, update_state
from daily_pilot.phone.companion import pull_companion_data
from daily_pilot.record.packer import pack_day_bundle
from daily_pilot.record.presence import record_presence_tick
from daily_pilot.wechat.exporter import pull_wechat


def _collection_config() -> dict[str, Any] | None:
    """An unreadable file must never re-enable the default collection sources."""
    try:
        cfg = load_config(strict=True)
        for section, keys in (("record", ("collect_pc_presence", "collect_phone", "collect_wechat")),
                              ("phone", ("enabled",)), ("wechat", ("enabled",))):
            if not isinstance(cfg[section], dict) or any(type(cfg[section].get(k)) is not bool for k in keys):
                return None
    except (ValueError, OSError, RecursionError):
        return None
    return cfg


def _invalid_config() -> dict[str, Any]:
    return {"ok": False, "code": "ERR_COLLECT_CONFIG", "error": "读取采集设置失败，本次未采集，请检查配置文件"}


def run_collect_tick() -> dict[str, Any]:
    from daily_pilot.autoupdate import kick_from_schedule
    from daily_pilot.tiers import full_active

    kick_from_schedule()          # the scheduled tick is what keeps an unused install up to date: starts the background update when due
    cfg = _collection_config()
    if full_active(cfg if cfg is not None else {}):
        # The full tier pulls the phone (and confirms its files for deletion), WeChat and the computer, and organizes
        # on its own schedule; a second puller would race it for the same files
        if cfg is not None:
            update_state(last_tick_at=datetime.now().isoformat())
        return {"ok": True, "skipped": "这台电脑用的是完整档：手机、电脑、微信和整理都由它管，简单档的后台收集不重复做（daily-pilot full status 看它的情况）"}
    if cfg is None:
        return _invalid_config()
    rec_cfg = cfg.get("record", {})
    data_dir = Path(cfg["paths"]["data_dir"]).expanduser()
    day = datetime.now().strftime("%Y-%m-%d")
    results: dict[str, Any] = {"ok": True, "date": day, "sources": {}}

    # 1. PC foreground presence
    if rec_cfg.get("collect_pc_presence", True):
        try:
            results["sources"]["pc"] = record_presence_tick()
        except Exception as exc:
            results["sources"]["pc"] = {"ok": False, "error": str(exc)}

    # 2. Phone companion data pull (if wireless 5555 dropped after reboot, try auto-restore first)
    if rec_cfg.get("collect_phone", True) and cfg.get("phone", {}).get("enabled", True):
        try:
            p_res = pull_companion_data()
            if not p_res.get("ok") and p_res.get("code") in ("ERR_WIRELESS_5555_LOST", "ERR_NO_DEVICE", "ERR_DEVICE_OFFLINE"):
                from daily_pilot.phone.control import restore_wireless_after_reboot

                rst = restore_wireless_after_reboot()
                if rst.get("ok"):
                    p_res = pull_companion_data()
                    p_res["auto_restored_wireless"] = True
                elif rst.get("code") == "ERR_ADB_LOCAL_NETWORK":
                    p_res = {**p_res, **rst}
            results["sources"]["phone"] = p_res
        except Exception as exc:
            results["sources"]["phone"] = {"ok": False, "error": str(exc)}
        # Some phones take the app's permissions back after a restart, and recording stops without a word:
        # whenever adb can reach the phone, check and grant again
        try:
            from daily_pilot.phone.companion import heal_permissions

            heal = heal_permissions()
            if heal.get("lost") or heal.get("error") or heal.get("left_alone_new"):
                results["sources"]["phone_permissions"] = heal
        except Exception as exc:
            results["sources"]["phone_permissions"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    # 2b. To-dos: apply what was ticked on the phone, put away what looked done and nobody answered, tell the phone
    try:
        phone_res = results["sources"].get("phone") or {}
        said_new = 0
        try:
            from daily_pilot.record import said

            got = said.take(data_dir) if phone_res.get("said") == "pulled" else {"new": 0, "held": 0}
            said_new = got["new"] + got["held"]       # either way the phone needs the list of what was taken
            if got["new"]:
                results["said"] = {"new": got["new"]}
        except Exception as exc:
            results["said"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        results["todos"] = sync_todos(data_dir, phone_res.get("todo_marks", ""), said_new=said_new)
    except Exception as exc:
        results["todos"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    # 3. Lightweight ASR on any newly pulled audio files (companion nested rec/YYYYMMDD/*.m4a + system call_rec/)
    rec_dir = data_dir / "phone" / "rec"
    call_rec_dir = data_dir / "phone" / "call_rec"
    trans_dir = data_dir / "phone" / "transcripts"
    audio_candidates: list[tuple[Path, str, str]] = []
    audio_exts = (".m4a", ".mp3", ".wav", ".aac", ".ogg", ".amr", ".opus")

    if rec_dir.is_dir():
        for audio_file in sorted(rec_dir.rglob("*")):
            if not audio_file.is_file() or audio_file.suffix.lower() not in audio_exts:
                continue
            if audio_file.stat().st_size < 2048:
                continue
            # Skip raw .aac if finished .m4a sibling already exists
            if audio_file.suffix.lower() == ".aac" and audio_file.with_suffix(".m4a").is_file():
                continue
            audio_candidates.append((audio_file, "rec", audio_file.stem))

    if call_rec_dir.is_dir():
        for audio_file in sorted(call_rec_dir.rglob("*")):
            if not audio_file.is_file() or audio_file.suffix.lower() not in audio_exts:
                continue
            if audio_file.stat().st_size < 2048:
                continue
            src_sub = audio_file.parent.name
            src_kind = "app_call" if "app" in src_sub.lower() else "call"
            mtime_day = datetime.fromtimestamp(audio_file.stat().st_mtime).strftime("%Y%m%d")
            safe_stem = f"{src_kind}_{mtime_day}_{audio_file.stem}"
            audio_candidates.append((audio_file, src_kind, safe_stem))

    if audio_candidates:
        trans_dir.mkdir(parents=True, exist_ok=True)
        transcribed = 0
        errors: list[str] = []
        for audio_file, src_kind, stem_key in audio_candidates:
            out_json = trans_dir / f"{stem_key}.json"
            if out_json.exists():
                continue
            try:
                tr = transcribe_audio(audio_file, source_kind=src_kind)
            except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
                errors.append(str(exc))
                break
            if tr.get("ok"):
                tr["file_mtime"] = datetime.fromtimestamp(audio_file.stat().st_mtime).isoformat()
                atomic_write_text(out_json, json.dumps(tr, ensure_ascii=False, indent=2))
                if tr.get("provider") != "none":
                    transcribed += 1
            else:
                errors.append(tr.get("title") or tr.get("error") or "unknown")
                if tr.get("code") in ("ERR_NO_MINIMAX_KEY", "ERR_MINIMAX_RATE_LIMIT", "ERR_NO_ASR_KEY"):
                    break
        results["sources"]["asr"] = {"ok": len(errors) == 0, "transcribed": transcribed, "errors": errors}

    # 4. WeChat incremental snapshot
    if rec_cfg.get("collect_wechat", False) and cfg.get("wechat", {}).get("enabled", False):
        try:
            wx_res = pull_wechat(date_str=day)
            if wx_res.get("ok"):
                wx_dir = data_dir / "wechat"
                wx_dir.mkdir(parents=True, exist_ok=True)
                atomic_write_text(wx_dir / f"{day}.json", json.dumps(wx_res, ensure_ascii=False, indent=2))
            results["sources"]["wechat"] = {
                "ok": wx_res.get("ok", False),
                "chat_count": wx_res.get("chat_count", 0),
                "message_count": wx_res.get("message_count", 0),
                "error": wx_res.get("error") or wx_res.get("title") or "",
            }
        except Exception as exc:
            results["sources"]["wechat"] = {"ok": False, "error": str(exc)}

    # 5. Once-daily fallback PC retention cleanup (only deletes expired raw files from already-published days)
    from daily_pilot.record.retention import run_pc_retention, should_run_tick_retention

    if should_run_tick_retention():
        try:
            results["retention"] = run_pc_retention(dry_run=False, data_dir=data_dir)
        except Exception as exc:
            results["retention"] = {"ok": False, "error": str(exc)}

    # 6. Organizing safety net: launch the user's AI when a daily slot is due, or remind once a day when overdue
    try:
        from daily_pilot.record.organize import maybe_start_due_organize

        results["organize"] = maybe_start_due_organize()
    except Exception as exc:
        results["organize"] = {"started": False, "reason": str(exc)}

    # 7. The comic that could not reach the phone earlier (phone was away / asleep): send it now
    try:
        from daily_pilot.record.vault import get_vault_dir
        from daily_pilot.story.push import push_if_pending

        pushed = push_if_pending(get_vault_dir())
        if not pushed.get("skipped"):
            results["story_on_phone"] = pushed
    except Exception as exc:
        results["story_on_phone"] = {"ok": False, "error": str(exc)}

    update_state(last_tick_at=datetime.now().isoformat())
    return results


def sync_todos(data_dir: Path, marks_pulled: str = "", said_new: int = 0) -> dict[str, Any]:
    """One tick of the to-do list: the phone's taps (`phone/todo/marks.jsonl`, just pulled) applied once each,
    "looks done" put away after `todos.auto_confirm_days`, and a fresh `todos.json` for the phone whenever
    something changed, the phone still holds taps it has not seen confirmed, or an earlier send did not get through."""
    from daily_pilot.config import load_state
    from daily_pilot.record import followup
    from daily_pilot.record.vault import get_vault_dir

    root = get_vault_dir()
    if not (root / "wiki" / "todos.md").is_file():
        if not said_new:
            return {"ok": True, "skipped": True}
        try:                                          # no to-do list here, but the phone still has to hear what was taken
            from daily_pilot.story.push import push_todos

            return {"ok": True, "skipped": True, "pushed": push_todos(root, allow_adb=True)}
        except Exception as exc:
            return {"ok": True, "skipped": True, "pushed": {"ok": False, "error": f"{type(exc).__name__}: {exc}"}}
    marks = followup.read_marks(data_dir / "phone" / "todo" / "marks.jsonl")
    applied = followup.apply_marks(root, marks) if marks else {"applied": [], "changed": [], "not_found": [], "already_known": 0}
    auto = followup.auto_confirm(root)
    out: dict[str, Any] = {"ok": True, "marks": len(marks), "applied": len(applied["applied"]), "changed": applied["changed"],
                           "not_found": applied["not_found"], "auto_closed": auto}
    phone_waits = marks_pulled == "pulled" and applied["already_known"] > 0
    if applied["applied"] or auto or phone_waits or said_new or load_state().get("todos_push_pending"):   # said_new: the phone lets go of what was taken
        try:
            from daily_pilot.story.push import push_todos

            out["pushed"] = push_todos(root, allow_adb=True)
        except Exception as exc:
            out["pushed"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    return out


def backfill_recent_days(days: int = 3) -> dict[str, Any]:
    """Pull & pack the last N days (default 3, max 7) for first-run Second Brain bootstrapping."""
    n = max(1, min(int(days), 7))
    cfg = _collection_config()
    if cfg is None:
        return _invalid_config()
    data_dir = Path(cfg["paths"]["data_dir"]).expanduser()
    wx_enabled = bool(cfg.get("wechat", {}).get("enabled", False))

    # First run a fresh tick for today (captures current PC presence + latest phone files)
    tick = run_collect_tick()
    if not tick.get("ok"):
        return tick

    today = datetime.now().date()
    day_list = [(today - timedelta(days=offset)).strftime("%Y-%m-%d") for offset in range(n - 1, -1, -1)]
    packed_days: list[dict[str, Any]] = []

    for day in day_list:
        wx_info: dict[str, Any] = {"skipped": not wx_enabled}
        if wx_enabled:
            try:
                wx_res = pull_wechat(date_str=day)
                if wx_res.get("ok"):
                    wx_dir = data_dir / "wechat"
                    wx_dir.mkdir(parents=True, exist_ok=True)
                    (wx_dir / f"{day}.json").write_text(
                        json.dumps(wx_res, ensure_ascii=False, indent=2),
                        encoding="utf-8",
                    )
                wx_info = {
                    "ok": bool(wx_res.get("ok")),
                    "chat_count": wx_res.get("chat_count", 0),
                    "message_count": wx_res.get("message_count", 0),
                    "error": wx_res.get("error") or wx_res.get("title") or "",
                }
            except Exception as exc:
                wx_info = {"ok": False, "error": str(exc)}

        packed = pack_day_bundle(day)
        cov = packed.get("coverage", {})
        packed_days.append({
            "date": day,
            "has_material": any(int(cov.get(k) or 0) > 0 for k in ("phone_transcripts", "wechat_chats", "phone_timeline", "phone_notifs", "pc_samples")),
            "wechat": wx_info,
            "coverage": cov,
            "bundle_md": packed.get("bundle_md", ""),
            "bundle_json": packed.get("bundle_json", ""),
        })

    worth = [d["date"] for d in packed_days if d["has_material"]]
    return {
        "ok": True,
        "days": n,
        "dates": day_list,
        "with_material": worth,
        "hint": ("只整理 with_material 里的日子：" + "、".join(worth) + "。别的日子没有素材，不要发布。") if worth
                else "这几天都没有素材（刚装好很正常），不用补。从今天开始每天会自动整理。",
        "bundles": packed_days,
        "next_step": "请由当前 AI 助手只对 with_material 里的日子，依次读取 bundle_md，提炼每天概览、时间线、待办、决定与人物后，分别调用 `daily-pilot record publish --input ...` 写入 Obsidian 第二大脑并向用户汇报；没有素材的日子跳过。",
    }
