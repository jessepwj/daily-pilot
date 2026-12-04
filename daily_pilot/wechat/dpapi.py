"""Protected local storage for WeChat DB keys (Windows DPAPI CryptProtectData, 0600 fallback elsewhere)."""

from __future__ import annotations

import json
import os
import platform
import stat
from pathlib import Path
from typing import Any

from daily_pilot.config import home_dir


def key_store_path() -> Path:
    d = home_dir() / "wechat"
    d.mkdir(parents=True, exist_ok=True)
    return d / ("all_keys.dpapi" if platform.system() == "Windows" else "all_keys.json")


def _dpapi_protect(raw: bytes) -> bytes:
    import ctypes
    from ctypes import wintypes

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    in_blob = DATA_BLOB(len(raw), ctypes.create_string_buffer(raw, len(raw)))
    out_blob = DATA_BLOB()
    # CRYPTPROTECT_UI_FORBIDDEN = 0x01
    if not crypt32.CryptProtectData(
        ctypes.byref(in_blob), "DailyPilotWeChatKeys", None, None, None, 0x01, ctypes.byref(out_blob)
    ):
        raise OSError("CryptProtectData failed")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)


def _dpapi_unprotect(blob: bytes) -> bytes:
    import ctypes
    from ctypes import wintypes

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    in_blob = DATA_BLOB(len(blob), ctypes.create_string_buffer(blob, len(blob)))
    out_blob = DATA_BLOB()
    if not crypt32.CryptUnprotectData(
        ctypes.byref(in_blob), None, None, None, None, 0x01, ctypes.byref(out_blob)
    ):
        raise OSError("CryptUnprotectData failed")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)


def save_keys(keys: dict[str, Any], path: Path | None = None) -> Path:
    dest = path or key_store_path()
    dest.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(keys, ensure_ascii=False, indent=2).encode("utf-8")
    if platform.system() == "Windows" and dest.suffix == ".dpapi":
        try:
            dest.write_bytes(_dpapi_protect(raw))
            return dest
        except Exception:
            pass
    dest.write_bytes(raw)
    if platform.system() != "Windows":
        try:
            os.chmod(dest, stat.S_IRUSR | stat.S_IWUSR)
        except OSError:
            pass
    return dest


def load_keys(path: Path | None = None) -> dict[str, Any]:
    dest = path or key_store_path()
    if not dest.exists():
        # Fallback: check plain json sibling
        alt = dest.with_suffix(".json")
        if alt.exists():
            dest = alt
        else:
            return {}
    raw = dest.read_bytes()
    if platform.system() == "Windows" and dest.suffix == ".dpapi":
        try:
            raw = _dpapi_unprotect(raw)
        except Exception:
            # Might be plain JSON from migration/testing
            pass
    data = json.loads(raw.decode("utf-8"))
    return data if isinstance(data, dict) else {}
