"""doctor：`rizhi.py doctor`——包住 prconfig 的体检，再加上安装相关的几项，输出绿/黄/红，红的写清怎么修。

prconfig.doctor 管：配置、个人类键、数据盘、各条线要的外部工具和密钥、大模型、通知、知识库。
这里补：Python 版本和系统、仓库放的位置（macOS 的隐私保护）、node 和调度命令、定时任务装了没有（装了几个、有没有漂移）、
时刻的先后咬合、日志目录、各条线最近一次运行的结果。
体检只读：不装任务、不写文件、不发消息；加 --live 才真调一次 claude -p（用一点额度）。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field

import portable
from . import jobs as J
from . import plan as P
from . import runner, scheduler, winsched
from . import update as U
from . import web as W

PY = J.cli_python()          # 提示里的解释器名：macOS 写 python3（没有 python 命令），Windows 写 py -3

LEVELS = {"ok": "绿", "warn": "黄", "bad": "红", "skip": "略"}
ORDER = ["运行环境", "配置", "个人类键", "数据盘", "手机线", "录音转写", "大模型", "消息通知", "网页", "知识库", "电脑线", "微信线", "眼镜线", "通话线",
         "外部工具", "自动更新", "定时任务", "各条线运行"]

# 各外部工具在 macOS 和 Windows 上怎么装（doctor 发现缺了就把这一行贴出来）
TOOL_HINTS = {
    "adb": ("brew install --cask android-platform-tools", "winget install Google.PlatformTools（或下载 Android platform-tools 解压，把目录加进 PATH）"),
    "ffmpeg": ("brew install ffmpeg", "winget install Gyan.FFmpeg"),
    "ffprobe": ("brew install ffmpeg（ffprobe 随 ffmpeg 一起装）", "winget install Gyan.FFmpeg（ffprobe 随 ffmpeg 一起装）"),
    "claude": ("curl -fsSL https://claude.ai/install.sh | bash（或 brew install --cask claude-code），然后运行 claude 登录一次",
               "irm https://claude.ai/install.ps1 | iex（PowerShell；或 winget install Anthropic.ClaudeCode），然后运行 claude 登录一次"),
    "codex": ("npm install -g @openai/codex", "npm install -g @openai/codex"),
    "lark_cli": ("npm install -g @larksuite/cli，再 lark-cli auth login", "npm install -g @larksuite/cli，再 lark-cli auth login"),
    "tailscale": ("从 https://tailscale.com/download 装 Tailscale", "winget install Tailscale.Tailscale"),
    "node": ("brew install node", "winget install OpenJS.NodeJS.LTS"),
    "asr_python": ("python3 -m venv asr/.venv，再 asr/.venv/bin/python -m pip install -r requirements-asr.txt（体积大；在国内默认源很慢，直接加 -i https://mirrors.aliyun.com/pypi/simple/）；装完跑 asr/.venv/bin/python scripts/speaker_id.py check",
                   "py -m venv asr\\.venv，再 asr\\.venv\\Scripts\\python -m pip install -r requirements-asr.txt（在国内加 -i https://mirrors.aliyun.com/pypi/simple/）；装完跑 asr\\.venv\\Scripts\\python scripts\\speaker_id.py check"),
}
TOOL_RE = re.compile(r"^(adb|ffmpeg|ffprobe|asr_python|claude|codex|lark_cli|tailscale) 不存在")
PROTECTED_MAC_DIRS = ("Documents", "Desktop", "Downloads")


@dataclass
class Report:
    items: list = field(default_factory=list)       # [(组, 级别, 文字)]

    def add(self, group: str, level: str, text: str) -> None:
        self.items.append((group, level, text))

    def counts(self) -> dict:
        c = {"ok": 0, "warn": 0, "bad": 0, "skip": 0}
        for _, lv, _t in self.items:
            c[lv] = c.get(lv, 0) + 1
        return c

    def render(self, color: bool = False) -> str:
        paint = {"ok": "\033[32m", "warn": "\033[33m", "bad": "\033[31m", "skip": "\033[90m"} if color else {}
        reset = "\033[0m" if color else ""
        groups = [g for g in ORDER if any(i[0] == g for i in self.items)]
        groups += [g for g in dict.fromkeys(i[0] for i in self.items) if g not in groups]
        lines = []
        for g in groups:
            rows = [(lv, t) for gg, lv, t in self.items if gg == g]
            worst = "bad" if any(lv == "bad" for lv, _ in rows) else "warn" if any(lv == "warn" for lv, _ in rows) else \
                "ok" if any(lv == "ok" for lv, _ in rows) else "skip"
            lines.append(f"{paint.get(worst, '')}== {g} ({LEVELS[worst]}){reset}")
            for lv, t in rows:
                lines.append(f"  {paint.get(lv, '')}[{LEVELS[lv]}]{reset} {t}")
        c = self.counts()
        lines.append("")
        lines.append(f"合计：红 {c['bad']}、黄 {c['warn']}、绿 {c['ok']}、略过 {c['skip']}")
        if c["bad"]:
            lines.append(f"有红：按上面每条红的说明修好，再跑一遍 {PY} rizhi.py doctor。")
        return "\n".join(lines)

    def to_json(self, platform: str) -> dict:
        return {"platform": platform, "summary": self.counts(),
                "items": [{"group": g, "level": lv, "text": t} for g, lv, t in self.items]}


def hint(tool: str, platform: str) -> str:
    h = TOOL_HINTS.get(tool)
    if not h:
        return ""
    mine, other = (h[0], h[1]) if platform != "windows" else (h[1], h[0])
    first, second = ("macOS", "Windows") if platform != "windows" else ("Windows", "macOS")
    return f"安装：{first}：{mine}" + ("" if mine == other else f"；{second}：{other}")


def _enrich(text: str, platform: str) -> str:
    m = TOOL_RE.match(text)
    if not m:
        return text
    h = hint(m.group(1), platform)
    return text + ("。" + h if h else "")


# ============================================================================ 各段
def _env(rep: Report, cfg, platform: str, ctx: P.Context) -> None:
    g = "运行环境"
    v = sys.version_info
    rep.add(g, "ok" if v >= (3, 10) else "bad", f"Python {v.major}.{v.minor}.{v.micro}（{sys.executable}）" +
            ("" if v >= (3, 10) else "：日知要 Python 3.10 以上，请装新版并用它运行 rizhi.py"))
    if platform in ("macos", "windows"):
        rep.add(g, "ok", f"系统：{platform}（正式支持）")
    else:
        rep.add(g, "warn", f"系统：{platform}——日知正式支持 macOS 和 Windows；这里只能体检和预览定时任务（schedule install --dry-run）")
    repo = ctx.repo
    home = portable.home_dir(cfg.env)
    if platform == "macos":
        bad = next((d for d in PROTECTED_MAC_DIRS if repo.startswith(os.path.join(home, d) + os.sep)), "")
        if bad:
            rep.add(g, "warn", f"仓库放在「{bad}」目录里（{repo}）：macOS 的隐私保护会静默拦下定时任务读这个目录里的脚本。"
                               f"请把仓库挪到别处（例如 ~/rizhi），再重新 schedule install")
        elif "Mobile Documents" in repo or "CloudStorage" in repo:
            rep.add(g, "warn", f"仓库在云盘同步目录里（{repo}）：同步可能锁文件或延迟，建议挪到 ~/rizhi")
        else:
            rep.add(g, "ok", f"仓库位置 {repo}（不在文稿、桌面、下载目录里）")
    elif platform == "windows":
        if "onedrive" in repo.lower():
            rep.add(g, "warn", f"仓库在 OneDrive 目录里（{repo}）：同步可能锁文件，建议放 C:\\rizhi 之类的本地目录")
        else:
            rep.add(g, "ok", f"仓库位置 {repo}")
    rp = os.path.join(repo, "rizhi.py")
    rep.add(g, "ok" if os.path.isfile(rp) else "bad", f"rizhi.py {'在' if os.path.isfile(rp) else '不在'}：{rp}")


def claude_needs_node(path: str):
    """claude 命令行是不是要 node 才能跑：npm 装的是 node 脚本（首行 #!…node，Windows 是 .cmd 垫片），官方安装脚本、brew cask 装的是原生程序，不需要。
    读不出来（没找到、读不了）返回 None。"""
    if not path:
        return None
    try:
        with open(path, "rb") as f:
            head = f.read(200)
    except OSError:
        return None
    if head.startswith(b"#!"):
        return b"node" in head.split(b"\n", 1)[0]
    return path.lower().endswith((".cmd", ".bat", ".ps1"))


def _tools(rep: Report, cfg, platform: str) -> None:
    g = "外部工具"
    node = shutil.which("node", path=P.build_path(cfg, base=os.environ.get("PATH", "")))
    needs = claude_needs_node(cfg.tool("claude"))
    if node:
        rep.add(g, "ok", f"node：{node}（npm 装的 claude 命令行是 node 程序，定时任务的 PATH 里要有它所在的目录；rizhi.py 会自动带上）")
    elif needs is False:
        rep.add(g, "ok", "node 不在 PATH 里，但这台机器上的 claude 是原生程序，不需要 node")
    elif needs is None:
        rep.add(g, "skip", "node 不在 PATH 里；claude 还没找到，找到后再看它要不要 node（npm 装的 claude 需要 node）")
    else:
        rep.add(g, "warn", "node 不在 PATH 里：这台机器上的 claude 是 node 程序，没有 node 整理的每一步都会失败。" + hint("node", platform))
    if platform == "macos":
        for exe in ("launchctl", "plutil"):
            p = shutil.which(exe)
            rep.add(g, "ok" if p else "bad", f"{exe}：{p or '找不到——这不像是 macOS'}")
    elif platform == "windows":
        p = shutil.which("schtasks")
        miss = "找不到——任务计划命令行是 Windows 自带的，检查 PATH 里有没有 C:\\Windows\\System32"
        rep.add(g, "ok" if p else "bad", f"schtasks：{p or miss}")
    if platform == "windows":
        pyw = portable.windowless_python()
        if os.path.basename(pyw).lower() == "pythonw.exe":
            rep.add(g, "ok", f"pythonw.exe：{pyw}（定时任务用它启动，不弹黑窗）")
        else:
            rep.add(g, "warn", "没找到 pythonw.exe：定时任务会用 python.exe，每次运行会弹一个控制台窗口。装 python.org 的标准版 Python 就有")


def _update(rep: Report, cfg, ctx: P.Context) -> None:
    """自动更新一节：版本、定时任务开没开、有没有新版、有没有被挡住 / 失败 / 连续拉不到。只读本地状态（update 每次跑完记的），不联网；
    只有 update.auto 关着时才用 git ls-remote 问一下有没有新版（没有定时任务替你查，这是体检里唯一提示新版的办法）。"""
    g = "自动更新"
    ver = U.read_version(ctx.repo) or "（VERSION 文件不在）"
    auto = bool(cfg.get("update.auto", True))
    st = U.load_state(cfg)
    git = U.Git(ctx.repo)
    top = git.out("rev-parse", "--show-toplevel")
    is_clone = bool(top) and os.path.realpath(top) == os.path.realpath(ctx.repo)
    last = f"上次检查 {st['last_check']}（{st.get('last_message') or st.get('last_result', '')}）" if st.get("last_check") else "还没检查过（刚装好是正常的，到点自动跑；想马上看：" + f"{PY} rizhi.py update --check）"
    if auto:
        t = cfg.get("update.time", "")
        rep.add(g, "ok", f"日知 {ver}；自动更新开着：每天 {t} 检查，有新版就更新；{last}")
    else:
        rep.add(g, "ok", f"日知 {ver}；自动更新关着（update.auto=false，不会自己更新）；{last}")
    if not is_clone:
        if auto:
            rep.add(g, "warn", "这份日知不是 git 克隆（压缩包解开的？），不能自动更新。改用 git clone 取一份，数据和配置不在仓库里，不受影响")
        return
    origin = git.out("remote", "get-url", "origin") or ""
    if not origin:
        rep.add(g, "warn", "仓库没有 origin 远程，不知道去哪拉新版。git remote add origin <日知私有仓库的地址>")
    elif origin.startswith("https://") and not git.out("config", "--get-regexp", "credential.*helper"):
        rep.add(g, "warn", "git 还没配凭据助手：私有仓库拉不动，自动更新会一直失败。运行 gh auth login（没登录的话），再 gh auth setup-git")
    ff = st.get("fetch_fail") or {}
    if len(ff.get("days") or []) >= U.FAIL_DAYS_WARN:
        rep.add(g, "warn", f"已经连续 {len(ff['days'])} 天没连上更新源（最近一次 {ff.get('last', '')}）：{ff.get('reason', '')}")
    bl = st.get("blocked") or {}
    if bl:
        files = "、".join((bl.get("files") or [])[:5])
        why = {"dirty": f"代码被改过（{files}）", "diverged": f"有本地提交（{bl.get('detail', '')}；{files}）", "in-progress": f"仓库停在{bl.get('detail', '')}的半路上",
               "untracked": f"同名的未跟踪文件挡着（{files}）"}.get(bl.get("kind"), "被挡住了")
        rep.add(g, "warn", f"新版 {bl.get('target')} 没法自动更新：{why}。让你的 AI 把仓库弄干净（保住要的改动），再运行 {PY} rizhi.py update")
    fl = st.get("failed") or {}
    if fl:
        rep.add(g, "warn", f"上次更新到 {fl.get('target')} 没成功（{fl.get('at', '')}）" + ("，已退回" if fl.get("rolled_back") else "，而且没能退回，请让你的 AI 检查仓库状态") + f"：{fl.get('reason', '')}")
    pin = st.get("pinned") or {}
    if pin:
        rep.add(g, "warn", f"手动停在 {pin.get('tag')}，自动更新暂停。想恢复：{PY} rizhi.py update")
    if int(st.get("busy_skips") or 0) >= 3:
        rep.add(g, "warn", f"连续 {st['busy_skips']} 次因为别的任务一直在跑没能更新（自动更新要等没有任务在跑的时候换代码）")
    if st.get("last_result") == "error":
        rep.add(g, "warn", f"上次更新出错了：{st.get('last_message', '')}。看 {os.path.join(ctx.log_dir, 'update.log')}")
    if not auto:
        try:
            latest = U.remote_latest_tag(ctx.repo)
            cur = (U.parse_ver(ver) or (0, 0, 0))
            if latest and latest[0] > cur:
                rep.add(g, "warn", f"有新版 {latest[1]}（现在是 {ver}）。更新：{PY} rizhi.py update；看更新说明：{PY} rizhi.py update --check")
            elif latest:
                rep.add(g, "ok", f"已是最新（更新源最高是 {latest[1]}）")
        except Exception:      # noqa: BLE001  问不到（没网、没凭据）就不提示，体检不联网也不该因此变慢或报错
            pass
    elif st.get("latest") and (U.parse_ver(st["latest"]) or (0,)) > (U.parse_ver(ver) or (0, 0, 0)) and not (bl or fl or pin):
        rep.add(g, "warn", f"更新源上有新版 {st['latest']}，还没更新上（现在 {ver}）：下次定时任务会更新，想马上更新：{PY} rizhi.py update")
    if cfg.get("lines.app", False) and J.phone_registered(cfg) and not shutil.which("gh", path=P.build_path(cfg, base=os.environ.get("PATH", ""))):
        rep.add(g, "warn", "没找到 gh：自动更新没法取手机 App 的新安装包。安装：macOS brew install gh；Windows winget install GitHub.cli")
    app = st.get("app") or {}
    if app.get("note") and app.get("release"):
        rep.add(g, "ok", f"手机 App：Release 里是 {app['release']}，手机上是 {app.get('phone') or '没核对到'}；{app['note']}")


def _python(rep: Report, cfg, ctx: P.Context) -> None:
    """定时任务用哪个 python：和 setup 写进配置的、电脑线给模型的允许命令用的是不是同一个，版本够不够。"""
    g = "运行环境"
    cfgd = cfg.tool("python")
    if P.explicitly_set(cfg, "tools.python"):
        if not cfgd or not os.path.exists(cfgd):
            rep.add(g, "bad", f"tools.python 指向的 {cfgd} 不存在，定时任务会改用当前这个 python（{ctx.python}）。重新跑 {PY} rizhi.py setup（会把运行它的 python 写进配置），再 schedule install")
        elif os.path.realpath(cfgd) != os.path.realpath(ctx.python):
            rep.add(g, "warn", f"tools.python 是 {cfgd}，但定时任务用的是 {ctx.python}（两个不一样，重装定时任务会对齐）")
        else:
            rep.add(g, "ok", f"定时任务用的 python：{ctx.python}（配置 tools.python；定时任务、电脑线给模型的允许命令、体检都用它）")
    else:
        rep.add(g, "warn", f"配置里还没有 tools.python：定时任务先用当前这个 python（{ctx.python}）。{PY} rizhi.py setup 会把它写进配置固定下来，换了 python 也不会悄悄变")
    if os.path.realpath(ctx.python) != os.path.realpath(sys.executable):
        try:
            r = subprocess.run([ctx.python, "-c", "import sys;print(sys.version_info[0]*100+sys.version_info[1])"], capture_output=True, text=True, timeout=20)
            ver = int(r.stdout.strip() or 0)
        except (OSError, ValueError, subprocess.SubprocessError):
            ver = 0
        if ver < 310:
            rep.add(g, "bad", f"定时任务的 python（{ctx.python}）读不出版本或低于 3.10：日知要 Python 3.10 以上，装新版后重新跑 setup")


def _web(rep: Report, cfg) -> None:
    """网页端口：被别的程序占了，status / page 会打开别人的页面，定时任务拉起的服务也起不来。"""
    g = "网页"
    host, port = cfg.get("web.loopback", "127.0.0.1"), int(cfg.get("web.port", 8765))
    state, why = W.probe(host, port, cfg.path("paths.data_root"))
    if state == "other":
        rep.add(g, "bad", f"{why}。在配置里把 web.port 改成别的空闲端口（~/.config/personal-record/config.json 里写 \"web\": {{\"port\": 18765}}），"
                          f"改完重跑 {PY} rizhi.py schedule install")
    elif state == "mine":
        rep.add(g, "ok", f"本地网页服务在跑：http://{host}:{port}/")
    else:
        rep.add(g, "ok", f"端口 {host}:{port} 空闲（服务没起，{PY} rizhi.py page 会拉起来；装了定时任务它会自己常驻）")


PC_DUP_ITEMS = ("数据目录", "本人姓名", "claude 命令行")        # pcline/doctor.py 里和上面基础体检重复的项（数据目录、个人类键、大模型各有一条），不重复列


def _pcline(rep: Report, cfg, ctx: P.Context) -> None:
    """电脑线一节：并入 pcline/doctor.py 的检查（各来源读不读得到、采样器在不在跑、前台软件权限）。用定时任务那个 python 在子进程里跑，环境和本次体检一致。"""
    g = "电脑线"
    script = os.path.join(ctx.repo, "pcline", "doctor.py")
    if not os.path.isfile(script):
        rep.add(g, "warn", f"{script} 不在，电脑线没法体检")
        return
    py = ctx.python if os.path.exists(ctx.python) else sys.executable
    env = dict(cfg.env, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    try:
        r = subprocess.run([py, script, "--json"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90, env=env, cwd=ctx.repo)
        items = json.loads(r.stdout)
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        rep.add(g, "bad", f"电脑线体检（{PY} pcline/doctor.py）跑不起来：{type(e).__name__}: {e}")
        return
    level = {"ok": "ok", "warn": "warn", "red": "bad", "skip": "skip"}
    for it in items:
        if it["item"] in PC_DUP_ITEMS:
            continue            # 基础体检里已经有同一条（数据目录、个人类键、大模型各一条），红的黄的都不在这里重复
        rep.add(g, level.get(it["status"], "warn"), f"{it['item']}：{it['detail']}" + (f"。怎么修：{it['fix']}" if it.get("fix") else ""))
    if sys.platform == "darwin":
        real = os.path.realpath(ctx.python)
        rep.add(g, "ok", f"提醒：完全磁盘访问（系统设置 → 隐私与安全性）要加的是运行定时任务的那个 python，实际文件是 {real}"
                         + (f"（{ctx.python} 是指向它的链接，加这个实际路径）" if real != ctx.python else "")
                         + "；终端里手跑读得到，不等于定时任务里读得到。装好定时任务后用 "
                         f"launchctl kickstart gui/$(id -u)/{ctx.prefix}.pc-night 跑一次，再看 电脑/覆盖/<日期>.json 里有没有 degraded")


def _schedule(rep: Report, cfg, platform: str, ctx: P.Context, run, users=None) -> None:
    g = "定时任务"
    states = J.job_states(cfg, platform)
    on = [s for s in states if s.enabled]
    rep.add(g, "ok", f"按当前配置共 {len(on)} 个任务启用（{len(states) - len(on)} 个没启用：线没开或这个系统上还不能跑）；标签前缀 {ctx.prefix}")
    for lv, text in J.check_order(cfg, platform):
        rep.add(g, lv, text)
    ld = ctx.log_dir
    if ld.startswith("/Volumes/"):
        rep.add(g, "warn", f"日志目录 {ld} 在外接盘上：盘没插时定时任务连日志都打不开，会直接起不来。建议数据放本机目录，或接受盘没插时整理本来就跑不了")
    if platform not in scheduler.REAL_INSTALL:
        rep.add(g, "warn", f"{platform} 不自动安装定时任务；`schedule install --dry-run` 会打印 crontab 行，自己加进 crontab -e")
        return
    try:
        rows = scheduler.status(cfg, ctx, run=run)
    except Exception as e:      # 读调度器状态出错不拦体检
        rep.add(g, "warn", f"读不出调度器的状态：{type(e).__name__}: {e}")
        return
    want = [r for r in rows if r["enabled"]]
    installed = [r for r in want if r.get("installed")]
    missing = [r["name"] for r in want if not r.get("installed")]
    stale = [r["name"] for r in rows if not r["enabled"] and r.get("installed")]
    drift = [r["name"] for r in want if r.get("installed") and r.get("current") is False]
    unloaded = [r["name"] for r in want if r.get("installed") and not r.get("loaded")]
    if not want:
        rep.add(g, "warn", "没有任何启用的任务（lines 都关了？）")
    elif not installed:
        rep.add(g, "bad", f"定时任务还没装（需要 {len(want)} 个）。装：{PY} rizhi.py schedule install")
    else:
        rep.add(g, "ok" if len(installed) == len(want) else "bad", f"已装 {len(installed)}/{len(want)} 个启用的任务")
        if missing:
            rep.add(g, "bad", f"还没装：{', '.join(missing[:8])}{' 等' if len(missing) > 8 else ''}。装：{PY} rizhi.py schedule install")
        if unloaded:
            rep.add(g, "bad", f"装了文件但没加载（launchd/任务计划里查不到）：{', '.join(unloaded[:8])}。重装：{PY} rizhi.py schedule install")
        if drift:
            rep.add(g, "warn", f"这些任务装的内容和按现在配置渲染出来的不一致（配置改过、仓库挪过位置、换过 python？）：{', '.join(drift[:8])}。重装：{PY} rizhi.py schedule install")
    if stale:
        rep.add(g, "warn", f"这些任务现在没启用却还装着：{', '.join(stale)}。{PY} rizhi.py schedule install 会把它们卸掉")
    if platform == "windows":
        problem = winsched.session_problem(ctx, users)
        if problem:
            rep.add(g, "bad", problem)
        else:
            rep.add(g, "ok", "Windows 任务计划以当前用户、仅登录时运行（不需要管理员，不存密码）：没登录（注销、关机）的时段不跑，登录后会补跑错过的")
    if platform == "macos":
        rep.add(g, "ok", "macOS 用户级 launchd：要登录着才跑；睡眠期间错过的时刻会在醒来后补跑一次")


# 开着时由各线自己的体检说话（prconfig 里那两条只懂 macOS 的老提示不再用）：组名 → 开关键
OWN_CHECK = {"电脑线": "lines.pc", "微信线": "lines.wechat"}   # 这两条线开着时，prconfig 基础体检里它们那一行由各线自己的体检取代（电脑线 _pcline，微信线 _own_checks）
_PC_LEVEL = {"ok": "ok", "warn": "warn", "red": "bad", "skip": "skip"}


def _import_from(folder: str, module: str):
    """从仓库的 folder 目录导入 module。这两个目录里的模块互相按短名导入（import lib、import plat），所以临时把目录放进 sys.path。"""
    import importlib
    where = os.path.join(J.repo_root(), folder)
    if where not in sys.path:
        sys.path.insert(0, where)
    return importlib.import_module(module)


def _own_checks(rep: Report, cfg) -> None:
    """微信线开着时，跑它自己的体检（只读：不连 Windows、不调模型、不写盘），按条并入体检结果。电脑线由 _pcline 在子进程里跑 pcline/doctor.py。"""
    if cfg.get("lines.wechat", False):
        try:
            for lv, text in _import_from("wechat_line", "wxl_config").check():
                rep.add("微信线", lv if lv in LEVELS else "warn", text)
        except Exception as e:      # noqa: BLE001
            rep.add("微信线", "warn", f"微信线体检没跑成：{type(e).__name__}: {e}（单独跑 python wechat_line/run_line.py --check 看详情）")


def _lines(rep: Report, cfg, platform: str, ctx: P.Context) -> None:
    g = "各条线运行"
    states = J.job_states(cfg, platform)
    for line in J.LINES:
        mine = [s for s in states if s.job.line == line]
        if not mine:
            continue
        title = J.LINE_TITLE.get(line, line)
        on = [s for s in mine if s.enabled]
        if not on:
            why = mine[0].why_off
            rep.add(g, "skip", f"{title}：没启用——{why}")
            continue
        fails, last_ok, never, waits, skipping = [], [], 0, [], []
        for s in on:
            all_runs = runner.read_runs(ctx.log_dir, s.job.name, 10)
            runs = [r for r in all_runs if not r.get("skipped")]
            if not runs:
                never += 1
                if all_runs and "手机还没登记" in str(all_runs[-1].get("skipped", "")):
                    skipping.append(s.job.name)
                continue
            last = runs[-1]
            if last.get("rc") == 0:
                last_ok.append((last["end"], s.job.name))
            elif last.get("stopped"):         # 常驻服务被人停掉（SIGTERM / Ctrl-C）：不是它自己出的错，不记红
                waits.append(f"{s.job.name} 被停掉了（rc={last.get('rc')}，是被结束进程，不是出错；{PY} rizhi.py page 或下次登录会重新拉起来）")
            elif last.get("waiting"):         # 心跳会话跑法停在「等模型回答」（退出码 4）：不是失败
                waits.append(f"{s.job.name} 在等心跳会话回答模型的那一步（rc=4，不是失败；会话答完用 skel/agent_step.py resume 接着做，自动重跑也会接）")
            else:
                fails.append(f"{s.job.name} 上次失败 rc={last.get('rc')}（{last.get('end', '')}，日志 {os.path.join(ctx.log_dir, s.job.name + '.log')}）")
        if fails:
            hint = f"。这几条线都要调模型，失败最常见的原因是定时任务里 claude 没登录或认证不对：{PY} rizhi.py doctor --live 试一次" if any(s.job.line in ("core", "pc", "wechat") for s in on) else ""
            rep.add(g, "bad", f"{title}：" + "；".join(fails[:3]) + hint)
        elif waits:
            rep.add(g, "warn", f"{title}：" + "；".join(waits[:3]))
        elif last_ok:
            newest = max(last_ok)
            rep.add(g, "ok", f"{title}：{len(on)} 个任务；最近成功的是 {newest[1]}（{newest[0]}）" + (f"；{never} 个还没跑过" if never else ""))
        elif skipping:
            rep.add(g, "warn", f"{title}：{len(on)} 个任务启用，其中 {len(skipping)} 个一直在跳过——手机还没登记（登记手机后它们自己开始，不用重装定时任务；"
                               f"登记：docs/安装.md 第 5 节，或没手机就把 lines.phone / lines.app 关掉）")
        else:
            rep.add(g, "ok", f"{title}：{len(on)} 个任务启用，都还没跑过（刚装好是正常的）")
    if cfg.get("lines.calls", False):
        rep.add(g, "ok", "通话线：随中午/凌晨两次整理一起处理，没有单独的定时任务")


def run_doctor(cfg, *, platform: str | None = None, live: bool = False, skip=(), run=None, ctx: P.Context | None = None, users=None) -> Report:
    """跑完整体检，返回 Report。"""
    platform = platform or portable.platform_name()
    ctx = ctx or P.make_context(cfg, platform=platform)
    rep = Report()
    try:
        import prconfig
        base = prconfig.doctor(cfg, live=live, skip=tuple(skip))
        for g, lv, t in base.items:
            if g == "定时任务":        # prconfig 里这一段只懂 launchd，由下面的定时任务段取代
                continue
            if g in OWN_CHECK and cfg.get(OWN_CHECK[g], False):    # 电脑线、微信线开着：用各线自己的体检（_own_checks）
                continue
            rep.add(g, lv, _enrich(t, platform))
    except Exception as e:              # prconfig 体检本身出错也不能拦住后面的
        rep.add("配置", "bad", f"配置体检出错了：{type(e).__name__}: {e}")
    _env(rep, cfg, platform, ctx)
    _python(rep, cfg, ctx)
    _web(rep, cfg)
    if cfg.get("lines.pc"):
        _pcline(rep, cfg, ctx)
    _tools(rep, cfg, platform)
    try:
        _update(rep, cfg, ctx)
    except Exception as e:      # noqa: BLE001  更新一节出错不能拦住后面的
        rep.add("自动更新", "warn", f"自动更新一节没查成：{type(e).__name__}: {e}")
    _schedule(rep, cfg, platform, ctx, run, users)
    _own_checks(rep, cfg)
    _lines(rep, cfg, platform, ctx)
    return rep
