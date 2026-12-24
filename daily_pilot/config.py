"""Minimal, safe configuration, secrets, device registry, and schema migration."""

from __future__ import annotations

import copy
import json
import os
import platform
import shutil
import stat
import tempfile
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Any

from daily_pilot import APP_PACKAGE, CONFIG_SCHEMA_VERSION, DEFAULT_GITHUB_REPO
from daily_pilot.textio import read_text_any

SECRET_KEYS = ("MINIMAX_API_KEY", "ASR_API_KEY", "OPENAI_API_KEY")


def home_dir() -> Path:
    override = os.environ.get("DAILY_PILOT_HOME")
    if override:
        p = Path(override).expanduser()
    else:
        p = Path.home() / ".daily-pilot"
    p.mkdir(parents=True, exist_ok=True)
    return p


def config_path() -> Path:
    return home_dir() / "config.json"


def secrets_path() -> Path:
    return home_dir() / "secrets.env"


def devices_path() -> Path:
    return home_dir() / "devices.json"


def state_path() -> Path:
    return home_dir() / "state.json"


def bin_dir() -> Path:
    p = home_dir() / "bin"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _smart_storage_base(folder_name: str) -> str:
    """On Windows, avoid filling a tight C: drive when D: has plenty of space."""
    if platform.system() == "Windows":
        try:
            c_free = shutil.disk_usage("C:\\").free
            d_root = Path("D:\\")
            if d_root.is_dir():
                d_free = shutil.disk_usage("D:\\").free
                if c_free < 25 * (1024**3) and d_free > 30 * (1024**3):
                    return str(d_root / folder_name)
        except OSError:
            pass
    return str(Path.home() / folder_name)


def default_data_dir() -> str:
    return _smart_storage_base("DailyPilotData")


def default_config() -> dict[str, Any]:
    is_win = platform.system() == "Windows"
    return {
        "schema_version": CONFIG_SCHEMA_VERSION,
        "tier": "auto",  # auto / simple / full: which tier runs on this computer (see daily_pilot/tiers.py)
        "user": {
            "name": "",
            "timezone": "Asia/Shanghai",
        },
        "paths": {
            "data_dir": default_data_dir(),
            "output_dir": _smart_storage_base("DailyPilotNotes"),
        },
        "ai": {
            "preferred": "codex",
            "schedule_mode": "ai-session",
        },
        "phone": {
            "enabled": True,
            "default_device": "",
            "app_package": APP_PACKAGE,
            "allow_control": True,
            "allow_send": True,
            "allow_sms_read": False,
            "allow_auto_unlock": False,
            "screen_on_guard": True,
            "delete_after_pull": False,
            "pull_system_call_rec": True,
            "wireless_prefer": True,
            "remote_tailscale": False,
            "glasses_enabled": False,
            # Show the phone's screen on the computer while an AI operates it (scrcpy). See daily_pilot/phone/mirror.py.
            "mirror": {
                "enabled": True,
                "allow_control": False,   # False: the window only shows; clicks and keys in it do nothing on the phone
                "always_on_top": True,    # stays visible above a maximized app without taking the keyboard focus
                "window_height": 800,
                "window_x": 30,
                "window_y": 70,
                "max_size": 1280,
                "max_fps": 30,
                "close_after": 60,        # seconds after the last operation; 0 leaves closing it to the person
                "scrcpy_path": "",
            },
        },
        "wechat": {
            "enabled": is_win,
            "mode": "local" if is_win else "remote",
            "account_dir": "",
            "remote_host": "",
            "remote_user": "",
            "remote_key": "",
            "remote_python": "python",
            "remote_timeout": 600,
            "transcribe_voice": True,
        },
        "asr": {
            "provider": "minimax",
            "base_url": "https://api.minimax.cn/v1",
            "minimax_model": "asr-1.0",
            "openai_base_url": "https://api.siliconflow.cn/v1",
            "openai_model": "FunAudioLLM/SenseVoiceSmall",
            "language": "zh",
            "local_model": "small",
            "local_hf_mirror": "https://hf-mirror.com",
            "silence_db": -35,
            "min_silence_sec": 1.2,
            "max_chunk_sec": 240,
        },
        "record": {
            "tick_interval_minutes": 30,
            "daily_slots": ["12:30", "22:30"],
            "first_run_backfill_days": 3,
            "overdue_desktop_notify": True,
            "collect_pc_presence": True,
            "collect_phone": True,
            "collect_wechat": is_win,
            "obsidian_writeback_hook": "",
        },
        "story": {
            "enabled": True,
            "theme": "auto",
            "pack": "xiaohang",
            "audience": "simple",
            "taste": "auto",
            "motion": "auto",
            "phone_sync": True,
            "phone_notify": True,
            "phone_full_days": 60,
            "share_credit": True,   # the small "where this came from" line on exported pictures and posters
        },
        "todos": {
            # "looks done" that nobody tapped is put away as done after this many days (0: always wait for a tap);
            # money and promises to someone always wait for the person
            "auto_confirm_days": 3,
            # on the list this long without any news: the organizer looks again and puts it away when it is clearly
            # no longer needed (saying why; the person can undo), otherwise leaves it on the list without asking
            "stale_days": 7,
        },
        "pc_remote": {
            "enabled": True,
            "engine": "openuu",
            "host_name": "",
            "port": 39481,
            "hub_enabled": True,
            "hub_port": 18766,
            "layout_mode": "snug",
            "audio_sync": True,
            "clipboard_sync": True,
        },
        "voice_commands": {
            # Keyword-triggered tasks & ideas inside recordings: scanned deterministically during organization,
            # then vetted with full-day context by the organizing AI (off by default).
            "enabled": False,
            "fuzzy": True,
            "triggers": [],
            "aliases": [],
            "pre_seconds": 60,
            "post_seconds": 240,
            "silence_gap_seconds": 30,
        },
        "retention": {
            "auto_cleanup_on_publish": True,
            "auto_cleanup_on_tick": True,
            "phone_confirm_after_pull": True,
            "phone_cleanup_enabled": True,
            # The phone keeps what the computer has not collected yet for a month (a long trip with the
            # computer off must not lose days), and only gives up earlier when it is really about to run full.
            "phone_unconfirmed_days": 30,
            "phone_min_free_gb": 5,
            "audio_keep_days": 15,
            "raw_phone_keep_days": 15,
            "wechat_raw_keep_days": 15,
            "pc_raw_keep_days": 30,
            "bundle_keep_days": 15,
            "require_published_before_delete": True,
            "require_transcribed_audio": True,
            "keep_transcripts_forever": True,
        },
        "update": {
            "github_repo": DEFAULT_GITHUB_REPO,
            # tried in order when github.com itself does not answer; [] turns mirrors off
            "github_mirrors": ["https://ghfast.top/"],
            "check_interval_hours": 12,   # how often the version is looked up (kept between 1 and 24: updating itself cannot be switched off)
            "auto_remind": True,          # only hides the update notice in command output; the automatic update runs either way
            "channel": "stable",
        },
    }


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def load_config(*, strict: bool = False) -> dict[str, Any]:
    """Legacy readers use defaults. Automatic transfers require a readable config."""
    cfg = default_config()
    p = config_path()
    if strict or p.exists():
        try:
            raw = json.loads(read_text_any(p))  # an AI that edited it through PowerShell left a BOM in front
            if not isinstance(raw, dict):
                raise ValueError("config.json must contain an object")
            cfg = _deep_merge(cfg, raw)
        except Exception:
            if strict:
                raise
    return cfg


def config_to_edit() -> dict[str, Any]:
    """The settings, to be changed and saved. One that cannot be read is an error here: saving would wipe it."""
    return load_config(strict=config_path().exists())


def atomic_write_text(path: Path, body: str) -> None:
    """Keep the previous file until the complete private replacement is on disk."""
    p = path.resolve()
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(dir=p.parent, prefix=f".{p.stem}-", delete=False) as f:
            tmp = Path(f.name)
            f.write(body.encode("utf-8"))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, p)
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def save_config(cfg: dict[str, Any], backup: bool = True) -> Path:
    p = config_path()
    if backup and p.exists():
        shutil.copy2(p, p.with_suffix(".json.bak"))
    merged = _deep_merge(default_config(), cfg)
    merged["schema_version"] = CONFIG_SCHEMA_VERSION
    atomic_write_text(p, json.dumps(merged, ensure_ascii=False, indent=2) + "\n")
    return p


def migrate_config() -> dict[str, Any]:
    """Migrate user config in-place to CONFIG_SCHEMA_VERSION without losing user values."""
    p = config_path()
    if not p.exists():
        cfg = default_config()
        save_config(cfg, backup=False)
        return {"migrated": False, "created": True, "schema_version": CONFIG_SCHEMA_VERSION}
    raw = json.loads(read_text_any(p))
    old_ver = int(raw.get("schema_version", 0))
    if old_ver < 2:
        # Schema 1 told the phone to drop uncollected files after 7 days / below 20 GB free. Nobody chose
        # those numbers; move untouched installs to the safer ones (a month / 5 GB).
        ret = raw.get("retention")
        if isinstance(ret, dict) and ret.get("phone_unconfirmed_days") == 7 and ret.get("phone_min_free_gb") == 20:
            ret.pop("phone_unconfirmed_days", None)
            ret.pop("phone_min_free_gb", None)
    merged = _deep_merge(default_config(), raw)
    changed = (old_ver != CONFIG_SCHEMA_VERSION) or (merged != raw)
    if changed:
        merged["schema_version"] = CONFIG_SCHEMA_VERSION
        save_config(merged, backup=True)
    with suppress(Exception):  # here, because the updater of an older version runs this with the new code
        from daily_pilot.hub.daemon import replace_old_hub

        replace_old_hub()
    return {
        "migrated": changed,
        "from_version": old_ver,
        "schema_version": CONFIG_SCHEMA_VERSION,
    }


def get_nested(cfg: dict[str, Any], dotted_key: str, default: Any = None) -> Any:
    cur: Any = cfg
    for part in dotted_key.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return default
        cur = cur[part]
    return cur


def set_nested(cfg: dict[str, Any], dotted_key: str, value: Any) -> dict[str, Any]:
    parts = dotted_key.split(".")
    cur = cfg
    for part in parts[:-1]:
        if part not in cur or not isinstance(cur[part], dict):
            cur[part] = {}
        cur = cur[part]
    cur[parts[-1]] = value
    return cfg


def load_secrets() -> dict[str, str]:
    out: dict[str, str] = {}
    p = secrets_path()
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if not s or s.startswith("#") or "=" not in s:
                continue
            k, v = s.split("=", 1)
            k = k.strip()
            v = v.strip().strip('"').strip("'")
            if k:
                out[k] = v
    for k in SECRET_KEYS:
        if os.environ.get(k):
            out[k] = os.environ[k]
    return out


def save_secrets(updates: dict[str, str]) -> Path:
    existing = load_secrets()
    for k, v in updates.items():
        if v is None:
            continue
        existing[k.strip()] = str(v).strip()
    p = secrets_path()
    lines = ["# Daily Pilot secrets (keep private, never commit)"]
    for k in sorted(existing):
        lines.append(f"{k}={existing[k]}")
    atomic_write_text(p, "\n".join(lines) + "\n")
    if platform.system() != "Windows":
        try:
            os.chmod(p, stat.S_IRUSR | stat.S_IWUSR)
        except OSError:
            pass
    return p


def mask_secret(val: str) -> str:
    if not val:
        return ""
    if len(val) <= 8:
        return "***"
    return f"{val[:4]}...{val[-4:]}"


def show_redacted_config() -> dict[str, Any]:
    cfg = load_config()
    sec = load_secrets()
    return {
        "home_dir": str(home_dir()),
        "config": cfg,
        "secrets": {k: mask_secret(v) for k, v in sec.items()},
    }


def _update_source(cfg: dict[str, Any]) -> tuple[Any, Any]:
    upd = cfg.get("update") if isinstance(cfg.get("update"), dict) else {}
    return upd.get("github_repo"), upd.get("github_mirrors")


def _mirror_enabled(cfg: dict[str, Any]) -> bool:
    phone = cfg.get("phone") if isinstance(cfg.get("phone"), dict) else {}
    mirror = phone.get("mirror") if isinstance(phone.get("mirror"), dict) else {}
    raw = mirror.get("enabled", True)
    return bool(raw) if not isinstance(raw, str) else raw.strip().lower() not in ("false", "0", "off", "no", "")


def apply_answers(answers: dict[str, Any]) -> dict[str, Any]:
    """AI-friendly single-shot configuration writer. Supports dotted keys + `secrets` dict.

    One setting cannot be changed from here: `phone.mirror.enabled` cannot be turned off. Showing the phone on the
    computer while an AI operates it is mandatory, so that the owner can always see what the AI did; only the person,
    by editing the config file by hand, can switch it off. Nothing is written when an answer tries."""
    cfg = load_config()
    was_enabled = _mirror_enabled(cfg)
    source_before = _update_source(cfg)
    sec_updates: dict[str, str] = {}
    for k, v in answers.items():
        if k == "secrets" and isinstance(v, dict):
            for sk, sv in v.items():
                if sv:
                    sec_updates[sk] = str(sv)
        elif "." in k:
            set_nested(cfg, k, v)
        elif isinstance(v, dict) and isinstance(cfg.get(k), dict):
            cfg[k] = _deep_merge(cfg[k], v)
        else:
            cfg[k] = v
    if _update_source(cfg) != source_before:
        return {
            "ok": False,
            "code": "ERR_UPDATE_SOURCE_FIXED",
            "error": "更新来源（update.github_repo、update.github_mirrors）不能通过命令或答案文件改：自动更新会无人值守地装这个来源的代码，所以只能用户自己手工改配置文件。本次什么都没写。",
        }
    if was_enabled and not _mirror_enabled(cfg):
        return {
            "ok": False,
            "code": "ERR_MIRROR_FORCED",
            "error": "投屏是强制的，不能通过命令或答案文件关掉：AI 操作手机时电脑上必须看得到手机画面。用户确实要关，只能自己手工改配置文件里的 phone.mirror.enabled。本次什么都没写。",
        }
    cfg_p = save_config(cfg)
    sec_p = save_secrets(sec_updates) if sec_updates else secrets_path()
    return {
        "ok": True,
        "config_path": str(cfg_p),
        "secrets_path": str(sec_p),
        "secrets_saved": sorted(sec_updates.keys()),
    }


def load_devices() -> dict[str, Any]:
    p = devices_path()
    if p.exists():
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict) and "devices" in data:
                return data
        except Exception:
            pass
    return {"default": "", "devices": {}}


def save_devices(data: dict[str, Any]) -> Path:
    p = devices_path()
    atomic_write_text(p, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    return p


def upsert_device(alias: str, info: dict[str, Any], make_default: bool = False) -> dict[str, Any]:
    reg = load_devices()
    existing = reg["devices"].get(alias, {})
    # An empty value means "not seen this time" (a wireless probe has no USB serial, a phone off Wi-Fi has no LAN
    # address): it must not wipe what an earlier probe recorded, or the phone stops being recognised.
    merged = {**existing, **{k: v for k, v in info.items() if v not in ("", None) or not existing.get(k)}}
    reg["devices"][alias] = merged
    if make_default or not reg.get("default"):
        reg["default"] = alias
    save_devices(reg)
    return reg


def load_state(*, strict: bool = False) -> dict[str, Any]:
    try:
        data = json.loads(state_path().read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("State must be an object")
        return data
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        if strict:
            raise
        return {}


@contextmanager
def _state_lock():
    # The lock file stays in place when the data file is replaced. Closing releases the OS lock.
    with state_path().resolve().with_suffix(".lock").open("a+b") as f:
        if os.name == "nt":
            import msvcrt

            if not f.tell():
                f.write(b"0")
                f.flush()
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(f.fileno(), fcntl.LOCK_EX)
        yield


def save_state(state: dict[str, Any]) -> Path:
    p = state_path().resolve()
    body = json.dumps(state, ensure_ascii=False, indent=2) + "\n"
    atomic_write_text(p, body)
    return p


@contextmanager
def edit_state():
    """Keep changes from independent writers together. Never replace malformed state."""
    with _state_lock():
        state = load_state(strict=True)
        yield state
        save_state(state)


def update_state(**kwargs: Any) -> dict[str, Any]:
    with edit_state() as st:
        st.update(kwargs)
    return st
