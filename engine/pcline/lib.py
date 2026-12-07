"""电脑线共用：路径、时间窗口、读写 jsonl 的小工具。

时间一律按本机时区。一天的窗口 = [当天 0 点, 次日 0 点)，午间那次用 until 截到某个钟点。
路径和开关都从 prconfig 取（paths.*、pc.*、features.vault_digest）；这里只做「配置没写时按平台找默认位置」。
"""
import datetime as dt
import json
import os
import re
import sys

HOME = os.path.expanduser("~")
PCLINE = os.path.dirname(os.path.abspath(__file__))
# prconfig（集中配置）在 scripts。放在 sys.path 末尾：scripts 里有同名的 understand.py 等，不能盖掉电脑线自己的
sys.path.append(os.path.join(os.path.dirname(PCLINE), "scripts"))
import prconfig  # noqa: E402,F401
import plat  # noqa: E402

for _s in (sys.stdout, sys.stderr):   # Windows 控制台/重定向默认不是 UTF-8，中文日志会乱码或报错
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def pc(key):
    """pc.* 配置（prconfig DEFAULTS 的 pc 节）。"""
    return prconfig.get("pc." + key)


def _feature(name):
    try:
        return bool(prconfig.get("features." + name))
    except KeyError:
        return False


# 数据根目录：没配 paths.data_root 时用设计约定的 ~/DailyPilotData/full（普通目录，不要求是外接硬盘挂载点）
DATA_ROOT = prconfig.path("paths.data_root") or os.path.join(HOME, "DailyPilotData", "full")
DISK = DATA_ROOT      # 旧名（看门狗等老代码还在用）
_BASE_DIR = prconfig.get("paths.base_dir_name")
# 试跑时用环境变量把输出挪到别处（不写数据盘）：PCLINE_BASE 换原料/覆盖/摘要的根，PCLINE_INBOX 换清单目录（prconfig 里 paths.pc_base / pc_inbox 认这两个旧变量名）
PC_BASE = prconfig.path("paths.pc_base") or os.path.join(DATA_ROOT, _BASE_DIR, "电脑")                       # 原料/覆盖/摘要
INBOX = prconfig.path("paths.pc_inbox") or os.path.join(DATA_ROOT, _BASE_DIR, "时间线", "inbox", "电脑")      # 按时间的清单
STATE = prconfig.path("paths.pc_state_dir") or os.path.join(HOME, ".local", "state", "pc-line")             # 本机状态（采样器、日志、缓存）
PRESENCE_DIR = os.path.join(STATE, "presence")
# 知识库：可选，缺省关（features.vault_digest 和 paths.vault 都有才读）。VAULT 是路径（没配是空串），VAULT_ON 才是「要不要读」
VAULT = prconfig.path("paths.vault")
VAULT_ON = bool(VAULT) and _feature("vault_digest") and os.path.isdir(VAULT)


def _under_home(*parts):
    return os.path.join(HOME, *parts)


def _env_dir(name, *parts):
    base = os.environ.get(name)
    return os.path.join(base, *parts) if base else None


# Claude Code 会话记录：配置 > CLAUDE_CONFIG_DIR > ~/.claude（Windows 同样是 %USERPROFILE%\.claude\projects）
def _claude_projects():
    p = (pc("claude.projects_dir") or "").strip()
    if p:
        return os.path.expanduser(p)
    cd = os.environ.get("CLAUDE_CONFIG_DIR", "").strip()
    return os.path.join(os.path.expanduser(cd), "projects") if cd else _under_home(".claude", "projects")


def claude_app_session_dirs():
    """桌面 App 的会话登记目录（标题、目录）。配置 > 按平台猜（找不到也没关系：标题改取转录里的 custom-title）。"""
    cfg = [os.path.expanduser(p) for p in (pc("claude.app_sessions_dirs") or []) if p]
    if cfg:
        return cfg
    if plat.is_win():
        roots = [_env_dir("APPDATA") or _under_home("AppData", "Roaming")]
        return [os.path.join(r, n, "claude-code-sessions") for r in roots for n in ("Claude", "Claude-3p")]
    return [_under_home("Library", "Application Support", n, "claude-code-sessions") for n in ("Claude", "Claude-3p")]


def _codex_home():
    p = (pc("codex.home") or "").strip()
    if p:
        return os.path.expanduser(p)
    ch = os.environ.get("CODEX_HOME", "").strip()
    return os.path.expanduser(ch) if ch else _under_home(".codex")


CLAUDE_PROJECTS = _claude_projects()
CLAUDE_APP_SESSIONS = (claude_app_session_dirs() or [""])[0]       # 旧名：第一个候选
CODEX_HOME = _codex_home()
KNOWLEDGE_C = os.path.join(HOME, "Library", "Application Support", "Knowledge", "knowledgeC.db")   # 只有 macOS 有

# 已知的 Chromium 系浏览器：名字 → {平台: 默认用户资料里 History 的位置（相对基准目录）}。只认 Default 资料，别的资料用 pc.browser.history_files 写全路径
_BROWSERS = {
    "chrome": {"mac": ("~/Library/Application Support", "Google/Chrome/Default/History"),
               "win": ("LOCALAPPDATA", "Google/Chrome/User Data/Default/History")},
    "edge": {"mac": ("~/Library/Application Support", "Microsoft Edge/Default/History"),
             "win": ("LOCALAPPDATA", "Microsoft/Edge/User Data/Default/History")},
    "brave": {"mac": ("~/Library/Application Support", "BraveSoftware/Brave-Browser/Default/History"),
              "win": ("LOCALAPPDATA", "BraveSoftware/Brave-Browser/User Data/Default/History")},
    "ego": {"mac": ("~/Library/Application Support", "Citro Labs/ego lite/Default/History")},
}


def browser_histories():
    """要读的浏览历史库 [{name, path, ai_detect}]：pc.browser.history_files（写全路径，名字取文件所在目录名）+ pc.browser.auto 里的已知浏览器（按平台找默认位置）。
    ai_detect = 这个浏览器要不要按「窗口号 + 跳转方式」分本人/AI 窗口（pc.browser.ai_window_detect 里列的名字）。路径不存在的也列出来，由 collect 记成「没找到」。"""
    ai = {n.lower() for n in (pc("browser.ai_window_detect") or [])}
    out = []
    for p in pc("browser.history_files") or []:
        p = os.path.expanduser(p)
        out.append({"name": os.path.basename(os.path.dirname(p)) or "browser", "path": p, "ai_detect": False})
    for name in pc("browser.auto") or []:
        spec = _BROWSERS.get(name.lower(), {}).get(plat.current())
        if not spec:
            continue
        base, rel = spec
        base = os.path.expanduser(base) if base.startswith("~") or os.path.isabs(base) else (os.environ.get(base) or _under_home("AppData", "Local"))     # 基准目录：~ 开头 / 绝对路径 / 环境变量名
        out.append({"name": name.lower(), "path": os.path.normpath(os.path.join(base, *rel.split("/"))), "ai_detect": name.lower() in ai})
    return out


def source_on(name):
    """pc.sources.<name>：claude / codex / browser 要不要读。"""
    return bool(pc("sources." + name))


def tilde(path):
    """路径里的家目录写成 ~（写进 manifest 等交付物，不带本机用户名）。"""
    if path and HOME and (path == HOME or path.startswith(HOME + os.sep)):
        return "~" + path[len(HOME):].replace(os.sep, "/")
    return path


def window(day, until=None):
    """('2026-10-14', '12:30') → (起点 epoch, 终点 epoch)。until 为空取到次日 0 点。"""
    d0 = dt.datetime.strptime(day, "%Y-%m-%d")
    start = d0.timestamp()
    if until:
        hh, mm = until.split(":")
        end = d0.replace(hour=int(hh), minute=int(mm)).timestamp()
    else:
        end = (d0 + dt.timedelta(days=1)).timestamp()
    return start, end


def hhmmss(epoch):
    return dt.datetime.fromtimestamp(epoch).strftime("%H:%M:%S")


def iso(epoch):
    return dt.datetime.fromtimestamp(epoch).astimezone().isoformat(timespec="seconds")


def parse_utc(ts):
    """'2026-10-14T03:06:25.892Z' → epoch 秒（浮点）。"""
    return dt.datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()


TS_RE = re.compile(rb'"timestamp":"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?)Z"')


def line_epoch(line):
    """不解析整行 JSON，只用正则从原始字节里取时间戳（大文件提速）。取不到返回 None。"""
    m = TS_RE.search(line)
    if not m:
        return None
    s = m.group(1).decode()
    return dt.datetime.fromisoformat(s + "+00:00").timestamp()


def write_jsonl(path, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")
    os.replace(tmp, path)


def write_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def read_jsonl(path):
    out = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


def shorten(text, head=1000, tail=450):
    """AI 回复留短版：超长时留头尾，中间标明省略了多少字。"""
    if text is None or len(text) <= head + tail + 60:
        return text
    return text[:head] + f"\n…[中间省略 {len(text) - head - tail} 字]…\n" + text[-tail:]


def disk_problem():
    """数据盘有没有问题：没问题返回 ""，有问题返回人话。paths.require_mount 为空（自动）时，数据根在 /Volumes/ 下才要求它是挂载点（盘没插就停）；
    其他位置（普通目录、Windows 盘符）只在整个盘符不在时报，目录不在就建出来。"""
    rm = prconfig.get("paths.require_mount")
    must = rm if rm is not None else DATA_ROOT.startswith("/Volumes/")
    if must:
        return "" if os.path.ismount(DATA_ROOT) else f"外接硬盘没插：{DATA_ROOT} 不在"
    if os.name == "nt":
        drive = os.path.splitdrive(DATA_ROOT)[0]
        if drive and not os.path.exists(drive + os.sep):
            return f"数据盘不在：{drive}"
    return ""


def need_disk():
    if os.environ.get("PCLINE_BASE"):
        return
    why = disk_problem()
    if why:
        sys.exit(why)


# ───────────── 前台软件的来源：按实际读到的写 ─────────────

APPUSAGE_LABEL = {"knowledgeC": "系统 knowledgeC 记录", "sampler": "采样器每分钟记，锁屏不算在用"}


def _hm_on(iso_s, day):
    """ISO 时间 → 当天的 HH:MM；跨到次日 0 点以后写 24:00。"""
    t = dt.datetime.fromisoformat(iso_s)
    return "24:00" if t.date() > dt.datetime.strptime(day, "%Y-%m-%d").date() else t.strftime("%H:%M")


def appusage_spans(man):
    """前台软件各来源实际覆盖的时段 [{source, rows, from, to, approx?}]，from/to 是 HH:MM。
    采集时记在 manifest 的 appusage_sources；旧原料没有这一项时按 appusage_source 和采样器范围推（标 approx）。"""
    day = man["day"]
    src = man.get("appusage_sources")
    if src is not None:
        return [{"source": s["source"], "rows": s["rows"], "from": _hm_on(s["from"], day), "to": _hm_on(s["to"], day)} for s in src]
    w, ps = man["window"], man.get("presence_sampler") or {}
    rows = man["counts"].get("appusage_rows") or 0
    if not rows:
        return []
    s0, s1 = _hm_on(w["from"], day), _hm_on(w["effective_to"], day)
    kind = man.get("appusage_source")
    if kind == "knowledgeC":
        return [{"source": "knowledgeC", "rows": rows, "from": s0, "to": s1}]
    p0 = _hm_on(ps["first"], day) if ps.get("first") else s0
    p1 = min(_hm_on(_iso_plus(ps["last"], 60), day), s1) if ps.get("last") else s1
    if kind == "sampler":
        return [{"source": "sampler", "rows": rows, "from": p0, "to": p1}]
    return [{"source": "knowledgeC", "rows": rows, "from": s0, "to": p0, "approx": True},
            {"source": "sampler", "rows": None, "from": p0, "to": p1, "approx": True}]


def _iso_plus(iso_s, sec):
    return (dt.datetime.fromisoformat(iso_s) + dt.timedelta(seconds=sec)).isoformat(timespec="seconds")


def appusage_text(man, spans=None):
    """一句话说前台软件的来源（给摘要概览和覆盖说明用）。"""
    sp = appusage_spans(man) if spans is None else spans
    if not sp:
        return "没有前台软件记录"
    return "；".join(f"{APPUSAGE_LABEL[s['source']]} {s['from']}–{s['to']}" + ("（分界是估的）" if s.get("approx") else "") for s in sp)
