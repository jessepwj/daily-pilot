"""product：完整档所在的 Daily Pilot 本身——版本号、更新缓存、给人看的命令名。

完整档不自己更新：它是 Daily Pilot 仓库里的 engine/，跟着 `daily-pilot update` 一起更新；更新完 Daily Pilot 会调
`full.py after-update` 对齐完整档的定时任务（只在这台机器的定时任务是完整档装的时候，见 prconfig.full_schedule_marker）。
这里只读文件，不联网、不 import daily_pilot（完整档的定时任务用的 python 不一定装了它的依赖）。
"""
from __future__ import annotations

import json
import os
import re

CLI = "daily-pilot full"          # 给人和 AI 看的命令写法；定时任务里实际调的是 <python> full.py


def root(repo: str) -> str:
    """Daily Pilot 仓库根：完整档的 repo 是 <仓库根>/engine。"""
    return os.path.dirname(os.path.abspath(repo))


def version(repo: str) -> str:
    try:
        with open(os.path.join(root(repo), "VERSION"), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def parse_ver(v: str):
    m = re.match(r"^v?(\d+)\.(\d+)\.(\d+)", str(v or "").strip())
    return tuple(int(x) for x in m.groups()) if m else None


def home(env=None) -> str:
    env = env if env is not None else os.environ
    h = str(env.get("DAILY_PILOT_HOME") or "").strip()
    return os.path.expanduser(h) if h else os.path.join(os.path.expanduser("~"), ".daily-pilot")


def cached_latest(env=None) -> str:
    """Daily Pilot 上次查更新时记下的最新版本号（update-cache.json）；没查过、查失败返回空。"""
    try:
        with open(os.path.join(home(env), "update-cache.json"), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return ""
    man = data.get("manifest") if isinstance(data, dict) else None
    return str((man or {}).get("version") or "") if isinstance(man, dict) else ""


def version_text(repo: str) -> str:
    v = version(repo)
    return f"Daily Pilot {v or '（读不到 VERSION）'}（完整档）"
