"""Two tiers, one product.

simple  the default. Daily Pilot collects in the background and the person's own AI assistant organizes the day
        from a packed bundle (daily-pilot record ...). Works with whatever this computer has.
full    the engine under engine/ (daily-pilot full ...): all-day recording and places, computer, WeChat and calls
        organized twice a day with no one in the loop, written back into the vault. Needs more (an AI command line it
        can run unattended, a phone, speech-to-text, a computer that stays on) and costs model time every day.

Which tier runs here: `tier` in the config (auto / simple / full). auto means full once the full tier has been set up
on this computer (its config file exists), simple otherwise. On a full-tier computer the simple tier's background
collector stands aside, so the phone is pulled, and its files confirmed for deletion, by one side only.
"""

from __future__ import annotations

import os
import platform
import shutil
import sys
from pathlib import Path
from typing import Any

from daily_pilot import full_tier
from daily_pilot.config import apply_answers, load_config, load_devices, load_secrets

SETTINGS = ("auto", "simple", "full")


def full_config_path() -> Path:
    """The full tier's own config (the engine reads PR_CONFIG, else this file)."""
    pc = os.environ.get("PR_CONFIG", "").strip()
    return Path(pc).expanduser() if pc else Path.home() / ".config" / "personal-record" / "config.json"


def setting(cfg: dict[str, Any] | None = None) -> str:
    v = str((cfg if cfg is not None else load_config()).get("tier", "auto") or "auto").lower()
    return v if v in SETTINGS else "auto"


def full_active(cfg: dict[str, Any] | None = None) -> bool:
    """Full only where it can run: the engine is here and has been set up (its config exists), and simple was not chosen."""
    return setting(cfg) != "simple" and full_tier.available() and full_config_path().is_file()


def _ai_cli() -> str:
    extra = [Path.home() / ".local" / "bin", Path.home() / ".claude" / "local", Path("/opt/homebrew/bin"), Path("/usr/local/bin"),
             Path.home() / ".npm-global" / "bin"] + ([Path(os.environ["APPDATA"]) / "npm"] if os.environ.get("APPDATA") else [])
    path = os.pathsep.join([os.environ.get("PATH", "")] + [str(p) for p in extra if str(p)])
    for name in ("claude", "codex"):
        if shutil.which(name, path=path):
            return name
    return ""


def _asr_ok(cfg: dict[str, Any]) -> bool:
    asr = cfg.get("asr", {}) or {}
    provider = str(asr.get("provider", "minimax")).lower()
    if provider == "none":
        return False
    if provider == "local":
        try:
            __import__("faster_whisper")
            return True
        except ImportError:
            return False
    sec = load_secrets()
    if provider == "openai_compat":
        return bool(sec.get("ASR_API_KEY") or sec.get("OPENAI_API_KEY"))
    return bool(sec.get("MINIMAX_API_KEY"))


def assess() -> dict[str, Any]:
    """What this computer has, which tier runs now, and whether the full tier would work here."""
    cfg = load_config()
    has: list[str] = []
    missing: list[dict[str, str]] = []

    def need(ok: bool, what: str, why: str, fix: str) -> None:
        if ok:
            has.append(what)
        else:
            missing.append({"what": what, "why": why, "fix": fix})

    need(full_tier.available(), "完整档的程序", "这份 Daily Pilot 不带 engine/（不是 git 克隆装的）", "用 git clone 重新装一份 Daily Pilot")
    need(platform.system() in ("Darwin", "Windows"), "macOS 或 Windows", "完整档的定时任务只在这两个系统上装", "换一台 Mac 或 Windows 电脑")
    need(sys.version_info >= (3, 10), "Python 3.10 以上", "完整档的脚本要 3.10 以上", "装新版 Python")
    cli = _ai_cli()
    need(bool(cli), "能无人值守调用的 AI 命令行（claude 或 codex）", "完整档每天两次自己整理，不等人打开对话",
         "装 Claude Code 或 Codex 命令行并登录一次")
    current = "full" if full_active(cfg) else "simple"
    if current == "simple":      # on a full-tier computer the phone and speech-to-text live in the full tier's own config: its doctor judges them
        need(bool((load_devices().get("devices") or {})), "接好的安卓手机", "完整档的大头是手机全天录音、定位和通知", "daily-pilot phone setup")
        need(_asr_ok(cfg), "语音转写", "全天录音要先转成文字才能整理", "配一个转写服务的密钥，或装本地转写（见 daily-pilot doctor 的 asr 一项）")
    ready = not missing
    if current == "full":
        advice = ("这台电脑在用完整档，各条线的情况看 `daily-pilot full doctor`。" if ready
                  else "这台电脑在用完整档，但缺：" + "、".join(m["what"] for m in missing) + "，完整档跑不起来。")
    elif ready:
        advice = ("完整档能用：手机、电脑、微信、通话每天中午和凌晨自动整理两次，写回知识库；电脑要常开，每天会用一些模型额度。"
                  "要这么细就 `daily-pilot full setup`，不需要就留在简单档。")
    else:
        advice = "用简单档就好（后台收集，整理交给你平时用的 AI）。想上完整档还缺：" + "、".join(m["what"] for m in missing) + "。"
    return {"ok": True, "current": current, "setting": setting(cfg), "full_ready": ready, "ai_cli": cli,
            "has": has, "missing_for_full": missing, "advice": advice,
            "full_config": str(full_config_path()) if full_config_path().is_file() else ""}


def full_jobs_installed() -> bool:
    """The full tier's scheduled jobs are on this computer: asked of the full tier itself (`status --json` reports the
    marker its `schedule install` leaves, wherever its config puts the state folder); a guess at the default place
    only when it cannot answer."""
    import json
    import subprocess

    if full_tier.available():
        try:
            proc = subprocess.run([sys.executable, str(full_tier.ENTRY), "status", "--json"], capture_output=True, text=True,
                                  encoding="utf-8", errors="replace", timeout=60, env=dict(os.environ, PYTHONUTF8="1"))
            got = json.loads(proc.stdout).get("products", {}).get("schedule_by_full")
            if isinstance(got, bool):
                return got
        except (OSError, ValueError, subprocess.TimeoutExpired, AttributeError):
            pass
    try:
        cfg = json.loads(full_config_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cfg = {}
    sd = ((cfg.get("paths") or {}) if isinstance(cfg, dict) else {}).get("state_dir") or "~/.local/state/daily-pilot-full"
    return (Path(os.path.expanduser(str(sd))) / "full-schedule.json").is_file()


def set_tier(value: str) -> dict[str, Any]:
    value = value.lower()
    if value not in SETTINGS:
        return {"ok": False, "error": f"tier 只能是 {' / '.join(SETTINGS)}"}
    if value == "full" and not full_tier.available():
        return {"ok": False, "error": full_tier.NOT_HERE}
    if value == "full" and not full_config_path().is_file():
        # the simple tier's collector would stop and nothing would collect until the full tier is set up
        return {"ok": False, "error": "完整档还没设置：先 `daily-pilot full setup`、再 `daily-pilot full schedule install`，设好以后 auto 就会用它。"
                                      "现在切过去，简单档的后台收集会停，什么都不收。"}
    if value == "simple" and full_jobs_installed():
        # both tiers would pull the phone and confirm its files for deletion
        return {"ok": False, "error": "完整档的定时任务还装着，它还会按时拉手机、整理。要退回简单档，先 `daily-pilot full schedule remove`，"
                                      "再切；不然两边一起拉手机。完整档已经整理好的东西都还在。"}
    apply_answers({"tier": value})
    out = assess()
    out["set"] = value
    return out
