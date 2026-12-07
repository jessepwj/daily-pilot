# -*- coding: utf-8 -*-
"""微信线 · 配置读取、路径、体检。配置在 prconfig 的 wechat 节（scripts/prconfig.py 的 DEFAULTS）；
wechat.mode 留空 = 没装微信线：run_line.py 的 --dry-run 给「未启用」的覆盖说明，整理里这条线画灰，不报错。

本模块只读配置、不连 Windows、不调模型、不写盘；体检里的 live 探测才会真去连（在 run_line.py --check --live 里）。
"""
from __future__ import annotations

import datetime as dt
import ntpath
import os
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
# prconfig（集中配置）所在的 scripts 目录：Daily Pilot 仓库里是 <仓库>/scripts；作者的知识库里微信线在 <知识库>/scripts/wechat_line（REPO 是 <知识库>/scripts），prconfig 在 <知识库>/phone-lab/scripts。
# 放在 sys.path 末尾：scripts 里有同名的 understand.py 等，不能盖掉本线自己的模块
SCRIPTS = next((p for p in (REPO / "scripts", REPO.parent / "phone-lab" / "scripts") if (p / "prconfig.py").is_file()), REPO / "scripts")
sys.path.append(str(SCRIPTS))
import prconfig  # noqa: E402

CST = dt.timezone(dt.timedelta(hours=8))
MODES = ("local", "remote")
LINE_NAME = "微信"   # 交付目录名和 lane 名，整理（tl/collect.py、tl/coverage.py）按这个名字读，不能改


# ----------------------------------------------------------------- 取值
def cfg(key: str, default=None):
    """wechat 节里的一个键（点号分层，如 "group.mode"）。"""
    return prconfig.get("wechat." + key, default)


def is_windows() -> bool:
    """本机是不是 Windows（单独成函数，测试里好模拟「不是 Windows」：直接改 os.name 会让 Windows 上的 pathlib 用不了）。"""
    return os.name == "nt"


def mode() -> str:
    """local | remote | ""（没装）。写错的值也当没装，体检里会指出。"""
    m = str(cfg("mode", "") or "").strip().lower()
    return m if m in MODES else ""


def enabled() -> bool:
    return bool(mode())


def self_ids() -> list:
    return [str(x).strip() for x in (prconfig.get("owner.wechat.wxids", []) or []) if str(x).strip()]


def self_nick() -> str:
    return str(prconfig.get("owner.wechat.nick", "") or "").strip()


def retention_days() -> int:
    try:
        return max(1, int(prconfig.get("retention.wechat_days", 15)))
    except (TypeError, ValueError):
        return 15


def group_rules() -> dict:
    """群聊规则（原样交给 Windows 端的导出脚本，缺的键由它补缺省）。"""
    g = dict(cfg("group", {}) or {})
    g["exclude"] = [str(x) for x in (g.get("exclude") or []) if str(x).strip()]
    return g


def ad_words_extra() -> list:
    return [str(x) for x in (cfg("ad_words_extra", []) or []) if str(x).strip()]


def remote() -> dict:
    r = dict(cfg("remote", {}) or {})
    return {"host": str(r.get("host") or "").strip(), "user": str(r.get("user") or "").strip(), "port": int(r.get("port") or 0),
            "key": str(r.get("key") or "").strip(), "ssh": str(r.get("ssh") or "ssh").strip() or "ssh"}


def decrypt_dir() -> str:
    """Windows 上放 config.json、all_keys.json 的目录（Windows 路径，不论 Mac 还是 Windows 上都按 Windows 写法返回）。"""
    d = str(cfg("decrypt_dir", "") or "").strip()
    if d:
        return d
    if mode() == "local":
        base = os.environ.get("LOCALAPPDATA") or ntpath.join(os.path.expanduser("~"), "AppData", "Local")
        return ntpath.join(base, "DailyPilot", "wechat-decrypt")
    return ""


def python_exe() -> str:
    p = str(cfg("python", "") or "").strip()
    if p:
        return p
    d = decrypt_dir()
    return ntpath.join(d, ".venv", "Scripts", "python.exe") if d else ""


def voice_wanted() -> tuple[bool, str]:
    """要不要取语音：配置开着、而且转写 key 在。返回（要不要，不要的原因）。"""
    if not cfg("voice", True):
        return False, "wechat.voice 关着"
    name = prconfig.get("asr.env_key", "MINIMAX_API_KEY")
    if not prconfig.secret(name):
        return False, f"没配转写 key（{name}），语音不取、不转写"
    return True, ""


# ----------------------------------------------------------------- 路径（和整理读的位置一致：<数据盘>/个人记录/微信/…）
class NotConfigured(RuntimeError):
    pass


def base_dir() -> Path:
    root = prconfig.path("paths.data_root")
    if not root:
        raise NotConfigured("数据目录没配（paths.data_root）。写进 ~/.config/personal-record/config.json，或设环境变量 PR__PATHS__DATA_ROOT=…")
    return Path(root) / str(prconfig.get("paths.base_dir_name", "个人记录"))


def line_dir() -> Path:
    return base_dir() / LINE_NAME


def tl_root() -> Path:
    p = prconfig.path("paths.tl_root")
    return Path(p) if p else base_dir() / "时间线"


def inbox_dir() -> Path:
    return tl_root() / "inbox" / LINE_NAME


def vault_dir() -> Path | None:
    v = prconfig.path("paths.vault")
    return Path(v) if v else None


def state_dir() -> Path:
    p = prconfig.path("paths.state_dir")
    if p:
        return Path(p)
    import tempfile
    return Path(tempfile.gettempdir()) / "daily-pilot-full-state"


def log_dir() -> Path:
    """定时任务的日志放这里（<state_dir>/wechat-line/logs/<任务名>.log）。"""
    return state_dir() / "wechat-line" / "logs"


def need_mount() -> bool:
    """数据盘要不要是挂载点：paths.require_mount 显式配了按它；没配（None）时只有放在 /Volumes/ 下才要求。"""
    rm = prconfig.get("paths.require_mount", None)
    if rm is None:
        return str(prconfig.path("paths.data_root")).startswith("/Volumes/")
    return bool(rm)


# ----------------------------------------------------------------- 定时任务的时刻（读 schedule.lines.wechat，缺了用缺省）
SCHED_DEFAULT = {"am_pre": "11:50", "am_final": "12:30", "guard_am": "12:46", "am_retry": "13:55",
                 "night": "00:40", "night_retry": ["01:10", "03:10", "06:10"], "guard_night": "01:40"}


def sched(name: str):
    """schedule.lines.wechat.<name> 的值（HH:MM 或列表）；配置里没有就用缺省。"""
    return prconfig.get("schedule.lines.wechat." + name, SCHED_DEFAULT[name])


def sched_minutes(name: str) -> int:
    """HH:MM → 当天第几分钟。写错的值退回缺省。"""
    try:
        return _hm(str(sched(name)).strip())
    except (ValueError, TypeError):
        return _hm(SCHED_DEFAULT[name])


def _hm(text: str) -> int:
    h, m = text.split(":")
    return int(h) * 60 + int(m)


# ----------------------------------------------------------------- 没装时给整理的覆盖说明
def disabled_coverage(day: str) -> dict:
    """微信线没装：整理据此把这一天的微信画灰。只在 --dry-run 里打印，真跑不会往数据目录写它（没装的线不该留交付文件）。"""
    return {"line": LINE_NAME, "date": day, "status": "disabled", "enabled": False,
            "generated_at": dt.datetime.now(CST).isoformat(timespec="seconds"),
            "covered": [], "covered_until": "00:00",
            "gaps": [{"s": 0, "e": 86400, "reason": "微信线未启用（没装；要用就照 wechat_line/README.md 配置 wechat.mode）"}],
            "notes": [], "errors": []}


# ----------------------------------------------------------------- 体检
OK, WARN, BAD, SKIP = "ok", "warn", "bad", "skip"


def check() -> list:
    """静态体检（不连 Windows、不调模型）。返回 [(级别, 说明)]，级别 ok / warn / bad / skip。
    没装（mode 为空）只返回一条 skip；写错的 mode 返回 bad。"""
    out = []
    raw = str(cfg("mode", "") or "").strip()
    if not raw:
        return [(SKIP, "微信线没装（wechat.mode 留空）：整理里这条线画灰。要装就照 wechat_line/README.md")]
    if raw.lower() not in MODES:
        return [(BAD, f"wechat.mode={raw!r} 不认识：只能是 local、remote，或留空表示没装")]
    m = mode()
    out.append((OK, f"跑法：{'本机（Windows）' if m == 'local' else '经 SSH 读另一台 Windows'}"))
    try:
        d = base_dir()
        out.append((OK, f"交付目录：{d / LINE_NAME}"))
    except NotConfigured as e:
        out.append((BAD, str(e)))
    if m == "local":
        if not is_windows():
            out.append((BAD, "wechat.mode=local 要求本机是 Windows；这台不是。电脑是 Mac 就用 remote，并另备一台开着 PC 微信的 Windows"))
    else:
        r = remote()
        if not r["host"]:
            out.append((BAD, "wechat.remote.host 没配：写 Windows 的主机名/地址，或 ~/.ssh/config 里的别名"))
        elif r["host"].startswith("-") or any(c.isspace() for c in r["host"] + r["user"]):
            out.append((BAD, "wechat.remote.host / user 里有空格或以 - 开头，不合法"))
        else:
            out.append((OK, f"SSH 目标：{(r['user'] + '@') if r['user'] else ''}{r['host']}" + (f":{r['port']}" if r["port"] else "")))
        if not shutil.which(r["ssh"]):
            out.append((BAD, f"找不到 {r['ssh']} 命令：先装 OpenSSH 客户端（macOS 自带；Windows 在「可选功能」里装）"))
        if not decrypt_dir():
            out.append((BAD, "wechat.decrypt_dir 没配：写 Windows 上 prepare.py 准备出来的目录（里面有 config.json 和 all_keys.json）"))
    if m == "local" and is_windows():
        d = decrypt_dir()
        for fn in ("config.json", "all_keys.json"):
            if not os.path.isfile(os.path.join(d, fn)):
                out.append((BAD, f"{os.path.join(d, fn)} 不存在：先在 Windows 上跑 python wechat_line\\windows\\prepare.py"))
        py = python_exe()
        if not os.path.isfile(py):
            out.append((BAD, f"{py} 不存在：先在 Windows 上跑 python wechat_line\\windows\\prepare.py"))
    elif m == "remote":
        out.append((WARN, "remote 模式下 Windows 上的环境（decrypt_dir、python、密钥）要连上去才能查：python3 wechat_line/run_line.py --check --live"))
    # 理解这一步要的东西
    try:
        prconfig.owner_name()
        out.append((OK, "owner.name 已配（进提示词里的「本人」）"))
    except Exception:  # noqa: BLE001
        out.append((BAD, "owner.name 没配：摘要提示词要写「本人」是谁"))
    claude = prconfig.tool("claude")
    out.append((OK, f"摘要用的 claude：{claude}") if claude and os.path.exists(claude) else (BAD, "找不到 claude 命令（摘要要用它）：装 Claude Code 并登录"))
    want, why = voice_wanted()
    out.append((OK, "语音：取，并用转写服务转文字") if want else (WARN, f"语音不转写：{why}"))
    if self_nick() == "" and not self_ids():
        out.append((OK, "owner.wechat.wxids / nick 没配（可选）：本人微信号从账号目录名推出"))
    return out
