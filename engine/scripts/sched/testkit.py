"""testkit：sched 测试共用的小工具（不是测试）。测试一律在临时目录里跑：HOME、USERPROFILE、PR_CONFIG、数据目录都指向临时目录，
不碰 ~/.config/personal-record/，不碰 ~/Library/LaunchAgents，不真的调 launchctl / schtasks（用假的 run 函数）。"""
from __future__ import annotations

import json
import os
import sys
import tempfile

import prconfig
from . import jobs as J
from . import plan as P

os.environ.setdefault("RIZHI_SKIP_SESSION_CHECK", "1")        # 同上；进程内直接调体检的测试读的是这里
REPO = J.repo_root()
RIZHI = os.path.join(REPO, "full.py")


def clean_env(home: str, **extra) -> dict:
    """子进程用的环境：继承系统环境（Windows 要 SYSTEMROOT 等），去掉所有 PR_* / PHONE_ID，再指到临时目录。"""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PR_", "PR__", "SKEL_", "PCLINE_", "WXL_", "QUERY_")) and k != "PHONE_ID"}
    env.update(HOME=home, USERPROFILE=home, PR_LEGACY="0", PYTHONUTF8="1", RIZHI_SKIP_SESSION_CHECK="1")     # 测试机（CI、SSH）上不一定有人登录桌面，不查「任务的用户在不在桌面上」
    env.update(extra)
    return env


def mkcfg(tmp: str, config: dict | None = None, env: dict | None = None):
    """在 tmp 下建一份配置并返回 prconfig.Config（新主机口径，数据目录 tmp/data）。"""
    home = os.path.join(tmp, "home")
    os.makedirs(home, exist_ok=True)
    cfg_path = os.path.join(tmp, "config.json")
    base = {"paths": {"data_root": os.path.join(tmp, "data")}, "owner": {"name": "林知"}}
    if config:
        for k, v in config.items():
            if isinstance(v, dict) and isinstance(base.get(k), dict):
                base[k].update(v)
            else:
                base[k] = v
    with open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(base, f, ensure_ascii=False)
    e = clean_env(home, PR_CONFIG=cfg_path)
    e.update(env or {})
    return prconfig.Config(env=e, home=home, repo_config=os.path.join(tmp, "no-repo-config.json"),
                           user_config=os.path.join(home, ".config", "personal-record", "config.json"), strict=False)


def mkctx(cfg, platform: str, **kw) -> P.Context:
    kw.setdefault("python", sys.executable if platform != "windows" else r"C:\Python313\python.exe")
    if platform == "windows":
        kw.setdefault("user", r"PC\林知")
    return P.make_context(cfg, platform=platform, **kw)


class Tmp:
    """with Tmp() as t: t.path ——临时目录，用完删掉（Windows 上忽略删不掉的情况）。"""

    def __enter__(self):
        self._d = tempfile.TemporaryDirectory(prefix="dpfull-test-", ignore_cleanup_errors=True) if sys.version_info >= (3, 10) else tempfile.TemporaryDirectory(prefix="dpfull-test-")
        self.path = os.path.realpath(self._d.name)
        return self

    def __exit__(self, *a):
        self._d.cleanup()
