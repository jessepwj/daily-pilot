"""Windows PC WeChat 4.x discovery, 3.x detection, dependency checks, and key extraction."""

from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from daily_pilot.config import apply_answers, home_dir, load_config
from daily_pilot.wechat.dpapi import key_store_path, load_keys, save_keys

KEYSCAN_DIR = Path(__file__).resolve().parent / "_keyscan"


def detect_wechat_installations() -> dict[str, Any]:
    """Scan standard Windows paths for WeChat 4.x (`xwechat_files`) and legacy 3.x (`WeChat Files`)."""
    v4_dirs: list[dict[str, str]] = []
    v3_dirs: list[str] = []

    docs = Path.home() / "Documents"
    candidates_v4 = [docs / "xwechat_files"]

    # Check Tencent xwechat config ini for custom storage path (handles both UTF-8 & GBK and root folders like D:\微信文件)
    appdata = os.environ.get("APPDATA", "")
    if appdata:
        ini_dir = Path(appdata) / "Tencent" / "xwechat" / "config"
        if ini_dir.is_dir():
            for ini in ini_dir.glob("*.ini"):
                raw_bytes = b""
                try:
                    raw_bytes = ini.read_bytes()
                except Exception:
                    continue
                txt = ""
                for enc in ("utf-8-sig", "utf-8", "gbk"):
                    try:
                        txt = raw_bytes.decode(enc)
                        break
                    except UnicodeDecodeError:
                        continue
                if not txt:
                    txt = raw_bytes.decode("utf-8", errors="ignore")
                for line in txt.splitlines():
                    line = line.strip()
                    if not line or ":" not in line:
                        continue
                    raw_path = line.split("=", 1)[-1].strip().strip('"') if "=" in line else line.strip('"')
                    for cand in (Path(raw_path), Path(raw_path) / "xwechat_files"):
                        try:
                            if cand.is_dir() and cand not in candidates_v4:
                                candidates_v4.append(cand)
                        except OSError:
                            pass

    # Also check common D:/E: root folders
    for drive in ("D:\\", "E:\\", "C:\\"):
        p = Path(drive) / "xwechat_files"
        if p.is_dir() and p not in candidates_v4:
            candidates_v4.append(p)

    seen: set[str] = set()
    for base in candidates_v4:
        if not base.is_dir():
            continue
        for child in sorted(base.iterdir()):
            db_dir = child / "db_storage"
            if db_dir.is_dir():
                key = str(db_dir.resolve())
                if key not in seen:
                    seen.add(key)
                    v4_dirs.append({
                        "account": child.name,
                        "account_dir": str(child.resolve()),
                        "db_dir": key,
                    })

    for v3_guess in (docs / "WeChat Files", Path("D:\\WeChat Files")):
        if v3_guess.is_dir():
            v3_dirs.append(str(v3_guess))

    weixin_running = False
    wechat3_running = False
    if platform.system() == "Windows":
        p = subprocess.run(["tasklist"], capture_output=True, text=True, errors="ignore", timeout=10)
        tl = p.stdout.lower()
        weixin_running = "weixin.exe" in tl
        wechat3_running = "wechat.exe" in tl

    return {
        "platform": platform.system(),
        "v4_accounts": v4_dirs,
        "v3_dirs": v3_dirs,
        "weixin4_running": weixin_running,
        "wechat3_running": wechat3_running,
    }


def check_wechat_deps() -> dict[str, Any]:
    missing: list[str] = []
    optional_missing: list[str] = []
    for mod, pkg in (("Crypto.Cipher.AES", "pycryptodome"), ("zstandard", "zstandard")):
        try:
            __import__(mod)
        except ImportError:
            missing.append(pkg)
    try:
        __import__("pysilk")
    except ImportError:
        optional_missing.append("silk-python")
    return {
        "ok": len(missing) == 0,
        "missing": missing,
        "optional_missing": optional_missing,
        "install_cmd": f"{sys.executable} -m pip install -r requirements-wechat.txt",
    }


def extract_windows_keys(db_dir: str | None = None, force: bool = False) -> dict[str, Any]:
    """Run bundled Windows 4.x key scanner against live Weixin.exe and store keys with DPAPI."""
    if platform.system() != "Windows":
        return {
            "ok": False,
            "code": "ERR_NOT_WINDOWS",
            "title": "本地微信提取仅支持 Windows",
            "user_action": "如果在 macOS 上使用，可配 `wechat.mode=remote` 连接一台 Windows 电脑，或使用安卓伴侣 App 的微信通知记录。",
        }

    deps = check_wechat_deps()
    if not deps["ok"]:
        return {
            "ok": False,
            "code": "ERR_MISSING_WECHAT_DEPS",
            "title": f"缺少微信读取依赖：{', '.join(deps['missing'])}",
            "user_action": f"运行 `{deps['install_cmd']}` 安装依赖（若 silk-python 报错缺 DLL，请装 Microsoft Visual C++ Redistributable）。",
        }

    scan = detect_wechat_installations()
    if not scan["v4_accounts"]:
        if scan["v3_dirs"] or scan["wechat3_running"]:
            return {
                "ok": False,
                "code": "ERR_WECHAT_3X_UNSUPPORTED",
                "title": "检测到旧版微信 3.x（WeChat.exe），当前只支持 PC 微信 4.x（Weixin.exe）",
                "user_action": "请前往微信官网下载安装最新版 PC 微信 4.x 并登录（会自动迁移聊天记录），完成后再重新运行本命令。",
            }
        return {
            "ok": False,
            "code": "ERR_WECHAT_DATA_NOT_FOUND",
            "title": "未找到 PC 微信 4.x 数据目录（xwechat_files）",
            "user_action": "请确认已安装并登录 PC 微信 4.x；如修改了文件存储路径，请传入 `--db-dir <路径>\\db_storage`。",
        }

    if not scan["weixin4_running"]:
        return {
            "ok": False,
            "code": "ERR_WECHAT_NOT_RUNNING",
            "title": "PC 微信 4.x（Weixin.exe）当前未运行",
            "user_action": "请先打开电脑版微信并扫码登录，保持窗口打开后再重试。",
        }

    if not force and load_keys():
        return {
            "ok": True,
            "reused": True,
            "keys_path": str(key_store_path()),
            "key_count": len([k for k in load_keys() if not k.startswith("_")]),
        }

    chosen_db = db_dir or load_config().get("wechat", {}).get("account_dir") or scan["v4_accounts"][0]["db_dir"]
    if not chosen_db.endswith("db_storage") and (Path(chosen_db) / "db_storage").is_dir():
        chosen_db = str(Path(chosen_db) / "db_storage")

    with tempfile.TemporaryDirectory(prefix="dp-wxkey-") as td:
        td_path = Path(td)
        for fname in ("config.py", "key_scan_common.py", "find_all_keys_windows.py"):
            shutil.copy2(KEYSCAN_DIR / fname, td_path / fname)
        (td_path / "config.json").write_text(
            json.dumps({"db_dir": chosen_db, "keys_file": "all_keys.json"}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        proc = subprocess.run(
            [sys.executable, str(td_path / "find_all_keys_windows.py")],
            cwd=str(td_path),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=90,
        )
        out_file = td_path / "all_keys.json"
        if proc.returncode != 0 or not out_file.exists():
            combined = (proc.stdout + "\n" + proc.stderr).strip()
            low = combined.lower()
            if "access is denied" in low or "openprocess" in low or "privilege" in low or "管理员" in combined:
                return {
                    "ok": False,
                    "code": "ERR_NEED_ADMIN",
                    "title": "提取微信密钥需要管理员权限",
                    "user_action": "请右键以「管理员身份运行」终端/AI 助手，或在弹出的 UAC 窗口点「是」，然后重跑 `daily-pilot wechat setup`（密钥只需提取一次，后续读取无需管理员）。",
                    "raw": combined[-800:],
                }
            return {
                "ok": False,
                "code": "ERR_KEY_EXTRACT_FAILED",
                "title": "未能从微信进程提取到密钥",
                "user_action": "请确认：① PC 微信已登录且不是锁屏状态；② 安全软件（Defender/360/火绒）未拦截；③ 如刚升级过微信版本，请告知 AI 排查偏移变化。",
                "raw": combined[-800:],
            }
        keys = json.loads(out_file.read_text(encoding="utf-8"))
        saved = save_keys(keys)
        apply_answers({"wechat.enabled": True, "wechat.mode": "local", "wechat.account_dir": chosen_db})
        return {
            "ok": True,
            "db_dir": chosen_db,
            "keys_path": str(saved),
            "protected_with_dpapi": saved.suffix == ".dpapi",
            "key_count": len([k for k in keys if not k.startswith("_")]),
        }
