"""plan：渲染定时任务要用的「上下文」——仓库在哪、用哪个 python、标签前缀、日志写哪、PATH 是什么。

渲染器（launchd.py、winsched.py、cron.py）和 `daily-pilot full run`（runner.py）都从这里取同一份，免得安装时一套、运行时又一套。
"""
from __future__ import annotations

import os
import shutil
import sys
from dataclasses import dataclass, field

import portable

DEFAULT_LABEL_PREFIX = "app.dailypilot.full"
SYSTEM_DIRS_MAC = ("/usr/bin", "/bin", "/usr/sbin", "/sbin")


@dataclass
class Context:
    platform: str                       # macos / windows / linux
    repo: str                           # 仓库根（绝对路径）
    entry: str                          # 入口 full.py 的绝对路径
    python: str                         # 定时任务里调用的解释器
    prefix: str                         # 标签前缀（缺省 app.dailypilot.full）
    log_dir: str                        # 日志和运行记录目录（在数据目录下）
    agents_dir: str = ""                # macOS：plist 安装目录
    path_env: str = ""                  # macOS：烤进 plist 的 PATH（launchd 默认的 PATH 很短，找不到 node、claude）
    lang: str = "zh_CN.UTF-8"
    user: str = ""                      # Windows：任务以谁的身份跑（域\用户名），空 = 不写
    env: dict = field(default_factory=dict)   # 要烤进计划的额外环境变量（比如 PR_CONFIG）


def explicitly_set(cfg, key: str) -> bool:
    """这个键是不是被配置文件或环境变量显式设过（缺省值不算）。"""
    return key in (getattr(cfg, "origin", None) or {})


def label_prefix(cfg) -> str:
    """标签前缀：显式配了 launchd.label_prefix 才用，否则 app.dailypilot.full。
    不直接用配置里的缺省值：自用版的缺省前缀会和作者本机已装的任务撞名，装/卸时会误碰它们。"""
    if explicitly_set(cfg, "launchd.label_prefix"):
        v = str(cfg.get("launchd.label_prefix", "") or "").strip().strip(".")
        if v:
            return v
    return DEFAULT_LABEL_PREFIX


def pick_python(cfg) -> str:
    """定时任务调用的解释器：显式配了 tools.python 且存在就用它，否则用当前正在跑 full.py 的解释器（sys.executable）。"""
    if explicitly_set(cfg, "tools.python"):
        p = cfg.path("tools.python")
        if p and os.path.exists(p):
            return p
    return sys.executable


def log_dir(cfg) -> str:
    """日志写在数据目录下：<data_root>/logs。数据目录没配时退到 state_dir，再退到 ~/DailyPilotData/full。"""
    root = cfg.path("paths.data_root") or ""
    if not root or "REPLACE_ME" in root:
        st = cfg.path("paths.state_dir") or ""
        return os.path.join(st, "logs") if st else os.path.join(portable.home_dir(cfg.env), "DailyPilotData", "full", "logs")
    return os.path.join(root, "logs")


def _which_dir(name: str, env_path: str) -> str:
    p = shutil.which(name, path=env_path)
    return os.path.dirname(p) if p else ""


def build_path(cfg, base: str = "", *, extra_tools=("claude", "codex", "adb", "ffmpeg", "ffprobe", "lark_cli", "tailscale")) -> str:
    """给定时任务和子进程用的 PATH：配置里的 tools.path_dirs（~ 已展开），加上已找到的各工具所在目录、node 所在目录，
    最后接上 base（当前 PATH）。只放存在的目录，去重，顺序保持。"""
    dirs = []
    if hasattr(cfg, "child_path"):
        dirs += [d for d in cfg.child_path().split(os.pathsep) if d]
    for t in extra_tools:
        try:
            p = cfg.tool(t)
        except KeyError:
            continue
        if p and os.path.exists(p):
            dirs.append(os.path.dirname(p))
    node_dir = _which_dir("node", os.pathsep.join(dirs + [base or os.environ.get("PATH", "")]))
    if node_dir:
        dirs.append(node_dir)
    dirs += [d for d in (base or "").split(os.pathsep) if d]
    seen, out = set(), []
    for d in dirs:
        key = os.path.normcase(d)
        if key in seen:
            continue
        seen.add(key)
        if os.path.isdir(d):
            out.append(d)
    return os.pathsep.join(out)


def mac_path(cfg) -> str:
    """macOS plist 里的 PATH：build_path 的结果加上系统目录兜底。"""
    p = build_path(cfg, base=os.pathsep.join(SYSTEM_DIRS_MAC))
    parts = p.split(os.pathsep) if p else []
    for d in SYSTEM_DIRS_MAC:
        if d not in parts:
            parts.append(d)
    return os.pathsep.join(parts)


def windows_user() -> str:
    """任务计划里写的「域\\用户」。先问系统（GetUserNameExW 的 SAM 兼容名）：在 SSH 等非桌面会话里环境变量 USERDOMAIN 可能是别的值（实测 WORKGROUP，
    而机器名/真实域是 DESKTOP-xxx），写进任务 XML 会注册失败；系统问不到才退回环境变量。"""
    import getpass
    try:
        import ctypes
        buf, n = ctypes.create_unicode_buffer(256), ctypes.c_ulong(256)
        if ctypes.windll.secur32.GetUserNameExW(2, buf, ctypes.byref(n)) and "\\" in buf.value:       # 2 = NameSamCompatible
            return buf.value
    except (AttributeError, OSError, ValueError):
        pass
    name = os.environ.get("USERNAME") or getpass.getuser()
    dom = os.environ.get("USERDOMAIN") or ""
    return f"{dom}\\{name}" if dom else name


def make_context(cfg, *, platform: str | None = None, python: str | None = None, repo: str | None = None,
                 user: str | None = None) -> Context:
    from . import jobs as _jobs
    plat = platform or portable.platform_name()
    repo = os.path.abspath(repo or _jobs.repo_root())
    env = {}
    pc = str((getattr(cfg, "env", None) or os.environ).get("PR_CONFIG") or "").strip()
    if pc:
        env["PR_CONFIG"] = os.path.abspath(os.path.expanduser(pc))      # 安装时指定了另一份配置，定时任务也要读它
    ctx = Context(
        platform=plat, repo=repo, entry=os.path.join(repo, "full.py"), python=python or pick_python(cfg),
        prefix=label_prefix(cfg), log_dir=log_dir(cfg), env=env,
        lang=str(cfg.get("locale.lang", "zh_CN.UTF-8") or "zh_CN.UTF-8"),
    )
    if plat == "macos":
        ctx.agents_dir = cfg.path("launchd.agents_dir") or os.path.join(portable.home_dir(cfg.env), "Library", "LaunchAgents")
        ctx.path_env = mac_path(cfg)
    if plat == "windows":
        ctx.user = user if user is not None else (windows_user() if portable.IS_WINDOWS else "")
    return ctx


def label(job, ctx: Context) -> str:
    return f"{ctx.prefix}.{job.name}"


def job_log(job, ctx: Context) -> str:
    return os.path.join(ctx.log_dir, f"{job.name}.log")
