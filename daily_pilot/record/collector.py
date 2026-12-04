"""Unified single-tick collector (`daily-pilot collect --tick`), replacing 30 fragmented tasks."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from daily_pilot.audio.transcribe import transcribe_audio
from daily_pilot.config import load_config, update_state
from daily_pilot.phone.companion import pull_companion_data
from daily_pilot.record.packer import pack_day_bundle
from daily_pilot.record.presence import record_presence_tick
from daily_pilot.wechat.exporter import pull_wechat


def run_collect_tick() -> dict[str, Any]:
    cfg = load_config()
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
            results["sources"]["phone"] = p_res
        except Exception as exc:
            results["sources"]["phone"] = {"ok": False, "error": str(exc)}

    # 3. Lightweight ASR on any newly pulled audio files
    rec_dir = data_dir / "phone" / "rec"
    trans_dir = data_dir / "phone" / "transcripts"
    if rec_dir.is_dir():
        trans_dir.mkdir(parents=True, exist_ok=True)
        transcribed = 0
        errors: list[str] = []
        for audio_file in sorted(rec_dir.glob("*")):
            if audio_file.suffix.lower() not in (".m4a", ".mp3", ".wav", ".aac", ".ogg", ".amr"):
                continue
            out_json = trans_dir / f"{audio_file.stem}.json"
            if out_json.exists():
                continue
            tr = transcribe_audio(audio_file)
            if tr.get("ok"):
                out_json.write_text(json.dumps(tr, ensure_ascii=False, indent=2), encoding="utf-8")
                transcribed += 1
            else:
                errors.append(tr.get("title") or tr.get("error") or "unknown")
                if tr.get("code") in ("ERR_NO_MINIMAX_KEY", "ERR_MINIMAX_RATE_LIMIT"):
                    break
        results["sources"]["asr"] = {"ok": len(errors) == 0, "transcribed": transcribed, "errors": errors}

    # 4. WeChat incremental snapshot
    if rec_cfg.get("collect_wechat", False) and cfg.get("wechat", {}).get("enabled", False):
        try:
            wx_res = pull_wechat(date_str=day)
            if wx_res.get("ok"):
                wx_dir = data_dir / "wechat"
                wx_dir.mkdir(parents=True, exist_ok=True)
                (wx_dir / f"{day}.json").write_text(
                    json.dumps(wx_res, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
            results["sources"]["wechat"] = {
                "ok": wx_res.get("ok", False),
                "chat_count": wx_res.get("chat_count", 0),
                "message_count": wx_res.get("message_count", 0),
                "error": wx_res.get("error") or wx_res.get("title") or "",
            }
        except Exception as exc:
            results["sources"]["wechat"] = {"ok": False, "error": str(exc)}

    update_state(last_tick_at=datetime.now().isoformat())
    return results


def backfill_recent_days(days: int = 3) -> dict[str, Any]:
    """Pull & pack the last N days (default 3, max 7) for first-run Second Brain bootstrapping."""
    n = max(1, min(int(days), 7))
    cfg = load_config()
    data_dir = Path(cfg["paths"]["data_dir"]).expanduser()
    wx_enabled = bool(cfg.get("wechat", {}).get("enabled", False))

    # First run a fresh tick for today (captures current PC presence + latest phone files)
    run_collect_tick()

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
        packed_days.append({
            "date": day,
            "wechat": wx_info,
            "coverage": packed.get("coverage", {}),
            "bundle_md": packed.get("bundle_md", ""),
            "bundle_json": packed.get("bundle_json", ""),
        })

    return {
        "ok": True,
        "days": n,
        "dates": day_list,
        "bundles": packed_days,
        "next_step": "请由当前 AI 助手依次读取每个 bundle_md，提炼每天概览、时间线、待办、决定与人物后，分别调用 `daily-pilot record publish --input ...` 写入 Obsidian 第二大脑并向用户汇报。",
    }
