"""jobs：完整档全部定时任务的清单（名字、属于哪条线、时刻或间隔、实际命令、互相的先后）。

定时任务只调 `<python> full.py run <job>`（人手动跑写 `daily-pilot full run <job>`），这里的清单是唯一来源：
  - macOS 的 launchd plist、Windows 的任务计划 XML 都从它渲染（见 launchd.py、winsched.py）；
  - `daily-pilot full run <job>` 靠它找到要执行的脚本和参数；
  - `daily-pilot full jobs`、`daily-pilot full doctor` 靠它列任务、查先后关系。

时刻都从配置的 schedule 节读（缺省值 = 自用版现在的时刻，见 prconfig.DEFAULTS["schedule"]）。
任务按配置里启用了哪几条线（lines.*）开关；某条线在这个系统上还不能跑（platforms 里没有当前系统）也算没启用，页面上画灰。
间隔类任务的秒数设成 0、固定时刻类设成空字符串，就是关掉这一个任务。

先后关系（needs）：中午、凌晨两次整理开跑之前，各条线要先把东西交齐；整理没发布出去，才轮到重跑。
咬合检查（check_order）只检查，不改任何时刻：时刻互相咬合，随便改会让整理读到没交齐的数据。
"""
from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import dataclass
from typing import Optional

# 在哪些系统上能跑。电脑线 macOS、Windows 各有一套采样器（pcline/presence.py 按系统选）；微信线 wechat.mode=local 在开着 PC 微信的
# Windows 上跑，remote 在 Mac（或没开微信的 Windows）上经 SSH 读，所以两个系统都能装。Linux 没有这两条线。
ALL_OS = ("macos", "windows", "linux")      # linux 不是正式支持的系统，列在这里只是为了能在 Linux（比如 CI 的 ubuntu）上预览
PC_LINE_OS = ("macos", "windows")
WECHAT_LINE_OS = ("macos", "windows")

LINES = ("core", "web", "phone", "app", "glasses", "pc", "wechat")
PHONE_LINES = ("phone", "app", "glasses")        # 要有一台登记过的手机才有事可做的线
LINE_TITLE = {"core": "整理（中午/凌晨两次）", "web": "本地网页", "phone": "手机线", "app": "手机端 App 线", "glasses": "眼镜线",
              "pc": "电脑线", "wechat": "微信线"}
# 线名 → 配置里的开关键；core 和 web 没有开关，永远开着
LINE_FLAG = {"phone": "lines.phone", "app": "lines.app", "glasses": "lines.glasses", "pc": "lines.pc", "wechat": "lines.wechat"}


@dataclass(frozen=True)
class Trigger:
    """kind:
      calendar  每天这几个时刻（times 是 (时, 分) 元组）
      interval  每隔 seconds 秒一次（run_at_load=True 时登录/加载时先跑一次）
      hourly    每小时第 minute 分
      service   常驻：登录/加载时启动，退出后自动再拉起来
    """
    kind: str
    times: tuple = ()
    seconds: int = 0
    minute: int = 0
    run_at_load: bool = False


@dataclass(frozen=True)
class Job:
    name: str                         # 唯一名字，也是 `daily-pilot full run <name>` 的参数
    line: str                         # 属于哪条线（LINES）
    desc: str                         # 一句话说明
    script: str                       # 相对仓库根的脚本路径
    args: tuple = ()                  # 脚本参数
    trigger: Optional[Trigger] = None
    platforms: tuple = ALL_OS     # 能在哪些系统上跑
    net: bool = True                  # 需要联网（Windows 任务计划里据此写 RunOnlyIfNetworkAvailable）
    needs: tuple = ()                 # 这个任务开跑之前，这些任务要先跑完（先后关系，只用于检查和展示）
    role: str = ""                    # feed 把数据交给整理；watch 检查有没有交齐；pre 预跑；retry 补跑；main 整理本体；其它留空
    cycle: str = ""                   # noon / night：属于哪一次整理；空 = 不属于
    selfuse: str = ""                 # 自用版 launchd 标签里 <前缀>. 之后的名字（对照用）
    env: tuple = ()                   # 额外环境变量 ((键, 值), ...)
    service: bool = False             # 常驻（任务计划里不设时间上限）

    def argv(self) -> list:
        return [self.script, *self.args]


@dataclass
class JobState:
    """一个任务在当前配置、当前系统下的状态。"""
    job: Job
    enabled: bool
    why_off: str = ""                 # 没启用的原因（启用时为空）


# ============================================================================ 从配置读时刻
def _hm(cfg, key) -> tuple:
    t = cfg.time(key)
    return (t.hour, t.minute)


def _hms(cfg, key) -> tuple:
    return tuple((t.hour, t.minute) for t in cfg.times(key))


def parse_hm(text, key="?") -> tuple:
    """"HH:MM" → (时, 分)；"24:00" 也认（次日 0 点）。写错抛 ValueError，消息带键名。"""
    m = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*", str(text))
    if not m or int(m.group(2)) > 59 or int(m.group(1)) > 24 or (int(m.group(1)) == 24 and m.group(2) != "00"):
        raise ValueError(f"{key} 不是 HH:MM 格式的时刻：{text!r}")
    return (int(m.group(1)), int(m.group(2)))


def _opt_time(cfg, key, default=None):
    """可关的固定时刻：空字符串 = 关；键不存在用 default（配置模块还没有这个键的老版本也能跑）。"""
    v = cfg.get(key, default)
    if v in (None, ""):
        return None
    return parse_hm(v, key)


def _opt_seconds(cfg, key, default=0) -> int:
    v = cfg.get(key, default)
    try:
        return int(v or 0)
    except (TypeError, ValueError):
        return 0


def _cal(*times) -> Trigger:
    return Trigger("calendar", times=tuple(times))


def _every(seconds, run_at_load=False) -> Trigger:
    return Trigger("interval", seconds=int(seconds), run_at_load=run_at_load)


def build_jobs(cfg) -> list:
    """按配置生成全部任务（含没启用的；用 job_states 看哪些启用）。顺序 = 展示顺序。"""
    pc_s = "schedule.lines.pc."
    wx_s = "schedule.lines.wechat."
    ph_s = "schedule.phone."
    jobs: list = []
    add = jobs.append

    # ---------------------------------------------------------------- 整理本体：中午半天、凌晨整天，没发布出去就自动重跑
    add(Job("understand-noon", "core", "中午整理：整理今天 0 点到截止时刻（缺省 13:00）的内容并发布", "scripts/run_understand.py",
            ("--mode", "noon"), _cal(_hm(cfg, "schedule.noon.run_at")), role="main", cycle="noon", selfuse="phone-understand-noon",
            needs=("pc-midday", "pc-wd-midday", "wxl-am-final", "wxl-guard-am")))
    add(Job("understand-night", "core", "凌晨整理：整理昨天一整天并发布", "scripts/run_understand.py",
            ("--mode", "night"), _cal(_hm(cfg, "schedule.night.run_at")), role="main", cycle="night", selfuse="phone-understand-night",
            needs=("pc-night", "pc-wd-night", "wxl-night", "wxl-guard-night")))
    add(Job("understand-noon-retry", "core", "中午整理没发布出去时自动重跑（已发布、正在跑的会跳过）", "scripts/skel/retry_unpublished.py",
            ("--mode", "noon"), _cal(*_hms(cfg, "schedule.retry.noon")), role="retry", cycle="noon", selfuse="phone-understand-noon-retry",
            needs=("understand-noon",)))
    add(Job("understand-night-retry", "core", "凌晨整理没发布出去时自动重跑（已发布、正在跑的会跳过）", "scripts/skel/retry_unpublished.py",
            ("--mode", "night"), _cal(*_hms(cfg, "schedule.retry.night")), role="retry", cycle="night", selfuse="phone-understand-night-retry",
            needs=("understand-night",)))
    add(Job("dispatch", "core", "转告和 AI 代办：每天一次，夜里不打扰", "scripts/skel/dispatch.py", (),
            _cal(_hm(cfg, "schedule.dispatch.run_at")), selfuse="skel-dispatch"))
    qt = cfg.get("schedule.quick.times", []) or []          # 白天快报（skel/quick.py，开关 quick）：缺省空 = 不排；时刻列表，比如 ["09:05", "11:05"]（也认 "09:05,11:05"）
    if isinstance(qt, str):
        qt = [x for x in re.split(r"[,，\s]+", qt) if x]
    if qt:
        add(Job("quick", "core", "白天快报：看刚过去这一段，有新定下的事、新待办、办掉的就记账本、推一条短消息", "scripts/skel/quick.py", (),
                _cal(*(parse_hm(x, "schedule.quick.times") for x in qt)), selfuse="pr-quick"))

    ct = cfg.get("schedule.comic.times", []) or []          # 每日连环画（scripts/comic/run.py）：凌晨那轮发布以后画昨天；空 = 不画
    if isinstance(ct, str):
        ct = [x for x in re.split(r"[,，\s]+", ct) if x]
    if ct:
        add(Job("comic", "core", "每日连环画：把昨天整天那轮的整理画成连环画、送到手机（画过的不重画，整理还没发布就等下一次）",
                "scripts/comic/run.py", ("--scheduled",), _cal(*(parse_hm(x, "schedule.comic.times") for x in ct)), selfuse="daily-comic"))
    s = _opt_seconds(cfg, "schedule.phone_todos.seconds", 3600) if cfg.get("phone_todos.enabled", True) else 0
    if s:
        add(Job("phone-todos", "app", "手机上的待办：拉手机上点的勾选写回账本，账本有变化就把新的待办单送到手机", "scripts/phone_todos.py",
                ("sync",), _every(s), selfuse="phone-todos"))

    # ---------------------------------------------------------------- 本地网页（常驻）
    add(Job("tl-serve", "web", "本地网页服务（时间线、反馈）：常驻，退出后自动拉起", "scripts/tl/serve.py", (),
            Trigger("service", run_at_load=True), net=False, selfuse="tl-serve", env=(("PYTHONDONTWRITEBYTECODE", "1"),), service=True))

    # ---------------------------------------------------------------- 手机线
    s = _opt_seconds(cfg, ph_s + "wifi_pull_seconds", 7200)
    if s:
        add(Job("phone-wifi-pull", "phone", "白天拉录音定位、转写、重出今天的时间线（3 小时内拉过就不重复）", "scripts/midday.py", (),
                _every(s), selfuse="phone-main-wifi-pull"))
    add(Job("phone-collect", "phone", "每小时读手机的通知和步数", "scripts/collect_hourly.py", (),
            Trigger("hourly", minute=int(cfg.get(ph_s + "collect_minute", 55))), selfuse="phone-main-collect"))
    s = _opt_seconds(cfg, ph_s + "battery_log_seconds", 900)
    if s:
        add(Job("phone-battery-log", "phone", "读手机电量，追加到电量记录", "scripts/battery_log.py", (), _every(s),
                selfuse="phone-main-battery-log"))
    s = _opt_seconds(cfg, ph_s + "ts_watchdog_seconds", 180)
    if s:
        add(Job("phone-ts-watchdog", "phone", "盯到手机的 Tailscale 线路、adb 掉线自动重连，顺带查录音机健康", "scripts/ts_watchdog.py", (),
                _every(s, run_at_load=True), selfuse="phone-main-ts-watchdog"))
    s = _opt_seconds(cfg, ph_s + "rec_resume_seconds", 60)
    if s:
        add(Job("phone-rec-resume", "phone", "录音被中断（通话结束等）时重开录音", "scripts/phone_health.py", ("--resume",), _every(s),
                selfuse="phone-main-rec-resume"))
    t = _opt_time(cfg, ph_s + "rec_rotate", "04:03")
    if t:
        add(Job("phone-rec-rotate", "phone", "凌晨换一个新录音文件", "scripts/phone_health.py", ("--rotate",), _cal(t), selfuse="phone-main-rec-rotate"))
    t = _opt_time(cfg, ph_s + "rec_morning", "07:00")
    if t:
        add(Job("phone-rec-morning", "phone", "早上开新录音文件（先强停旧的）", "scripts/phone_health.py", ("--morning",), _cal(t),
                selfuse="phone-main-rec-morning"))
    t = _opt_time(cfg, ph_s + "retention", "04:50")
    if t:
        add(Job("phone-retention", "phone", "清理：手机上已拉走的文件，数据目录里超过保留天数的原始内容", "scripts/retention.py", (), _cal(t),
                selfuse="phone-retention"))

    # ---------------------------------------------------------------- 手机端 App 线、眼镜线
    s = _opt_seconds(cfg, ph_s + "app_pull_seconds", 3600)
    if s:
        add(Job("app-pull", "app", "拉手机端 App 攒的定位、通知、应用使用等", "scripts/app_pull.py", (), _every(s), selfuse="app-pull"))
    s = _opt_seconds(cfg, ph_s + "app_watch_seconds", 600)
    if s:
        add(Job("app-watch", "app", "看护手机端 App 运行状况，异常时通知", "scripts/app_watch.py", (), _every(s, run_at_load=True),
                selfuse="app-watch", env=(("PYTHONIOENCODING", "utf-8"),)))
    s = _opt_seconds(cfg, ph_s + "glasses_pull_seconds", 1800)
    if s:
        add(Job("glasses-pull", "glasses", "把手机上攒的眼镜照片拉到数据目录", "scripts/glasses_pull.py", (), _every(s), selfuse="glasses-pull"))

    # ---------------------------------------------------------------- 电脑线
    s = _opt_seconds(cfg, pc_s + "presence_seconds", 60)
    if s:
        add(Job("pc-presence", "pc", "每分钟采一次在不在电脑前", "pcline/presence.py", (), _every(s, run_at_load=True), platforms=PC_LINE_OS,
                net=False, selfuse="pc-presence"))
    add(Job("pc-midday", "pc", "电脑线午间跑批：覆盖到启动时刻，赶在中午整理前交齐", "pcline/run.py", ("midday",),
            _cal(_hm(cfg, pc_s + "midday")), platforms=PC_LINE_OS, role="feed", cycle="noon", selfuse="pc-line-midday"))
    add(Job("pc-night", "pc", "电脑线凌晨跑批：昨天全天，赶在凌晨整理前交齐", "pcline/run.py", ("night",),
            _cal(_hm(cfg, pc_s + "night")), platforms=PC_LINE_OS, role="feed", cycle="night", selfuse="pc-line-night"))
    add(Job("pc-wd-midday", "pc", "电脑线午间看门狗：缺了补跑，补不上通知", "pcline/run.py", ("watchdog", "midday"),
            _cal(_hm(cfg, pc_s + "watchdog_midday")), platforms=PC_LINE_OS, role="watch", cycle="noon", needs=("pc-midday",),
            selfuse="pc-line-wd-midday"))
    add(Job("pc-wd-night", "pc", "电脑线凌晨看门狗：缺了补跑，补不上通知", "pcline/run.py", ("watchdog", "night"),
            _cal(_hm(cfg, pc_s + "watchdog_night")), platforms=PC_LINE_OS, role="watch", cycle="night", needs=("pc-night",),
            selfuse="pc-line-wd-night"))

    # ---------------------------------------------------------------- 微信线
    add(Job("wxl-am-pre", "wechat", "微信线上午预跑", "wechat_line/run_line.py", ("--auto", "am-pre"), _cal(_hm(cfg, wx_s + "am_pre")),
            platforms=WECHAT_LINE_OS, role="pre", cycle="noon", selfuse="wxl-am-pre"))
    add(Job("wxl-am-final", "wechat", "微信线上午定稿，赶在中午整理前交齐", "wechat_line/run_line.py", ("--auto", "am-final"),
            _cal(_hm(cfg, wx_s + "am_final")), platforms=WECHAT_LINE_OS, role="feed", cycle="noon", needs=("wxl-am-pre",), selfuse="wxl-am-final"))
    add(Job("wxl-guard-am", "wechat", "微信线上午检查有没有交齐", "wechat_line/run_line.py", ("--auto", "guard-am"),
            _cal(_hm(cfg, wx_s + "guard_am")), platforms=WECHAT_LINE_OS, role="watch", cycle="noon", needs=("wxl-am-final",), selfuse="wxl-guard-am"))
    add(Job("wxl-am-retry", "wechat", "微信线上午没交齐的补跑（避开中午整理的读取窗口）", "wechat_line/run_line.py", ("--auto", "am-retry"),
            _cal(_hm(cfg, wx_s + "am_retry")), platforms=WECHAT_LINE_OS, role="retry", cycle="noon", needs=("wxl-guard-am",), selfuse="wxl-am-retry"))
    add(Job("wxl-night", "wechat", "微信线凌晨跑：昨天全天，赶在凌晨整理前交齐", "wechat_line/run_line.py", ("--auto", "night"),
            _cal(_hm(cfg, wx_s + "night")), platforms=WECHAT_LINE_OS, role="feed", cycle="night", selfuse="wxl-night"))
    add(Job("wxl-night-retry", "wechat", "微信线夜里补跑（昨天没交齐才真跑，交齐了一行日志就退出）", "wechat_line/run_line.py", ("--auto", "night-retry"),
            _cal(*_hms(cfg, wx_s + "night_retry")), platforms=WECHAT_LINE_OS, role="retry", cycle="night", needs=("wxl-night",),
            selfuse="wxl-night-retry"))
    add(Job("wxl-guard-night", "wechat", "微信线凌晨检查有没有交齐", "wechat_line/run_line.py", ("--auto", "guard-night"),
            _cal(_hm(cfg, wx_s + "guard_night")), platforms=WECHAT_LINE_OS, role="watch", cycle="night", needs=("wxl-night",),
            selfuse="wxl-guard-night"))

    # 完整档不自己更新：它是 Daily Pilot 的一部分，跟着 daily-pilot update 一起更新（更新完会对齐这里的定时任务，见 full.py after-update）
    return jobs


# ============================================================================ 启用与否
def job_state(cfg, job: Job, platform: str) -> JobState:
    flag = LINE_FLAG.get(job.line)
    if flag and not cfg.get(flag, False):
        return JobState(job, False, f"{flag} 没开")
    if platform not in job.platforms:
        return JobState(job, False, f"{LINE_TITLE.get(job.line, job.line)}暂时不能在 {platform} 上跑（页面上画灰）")
    return JobState(job, True)


def job_states(cfg, platform: str, jobs=None) -> list:
    return [job_state(cfg, j, platform) for j in (jobs if jobs is not None else build_jobs(cfg))]


def enabled_jobs(cfg, platform: str) -> list:
    return [s.job for s in job_states(cfg, platform) if s.enabled]


def find_job(cfg, name: str) -> Optional[Job]:
    for j in build_jobs(cfg):
        if j.name == name:
            return j
    return None


# ============================================================================ 展示
def fmt_hm(t) -> str:
    return f"{t[0]:02d}:{t[1]:02d}"


def _every_text(seconds: int) -> str:
    if seconds == 3600:
        return "每小时"
    if seconds == 60:
        return "每分钟"
    if seconds % 3600 == 0:
        return f"每 {seconds // 3600} 小时"
    if seconds % 60 == 0:
        return f"每 {seconds // 60} 分钟"
    return f"每 {seconds} 秒"


def describe_trigger(tr: Trigger) -> str:
    if tr.kind == "calendar":
        return "每天 " + "、".join(fmt_hm(t) for t in tr.times)
    if tr.kind == "interval":
        return _every_text(tr.seconds) + ("（加载时先跑一次）" if tr.run_at_load else "")
    if tr.kind == "hourly":
        return f"每小时第 {tr.minute} 分"
    if tr.kind == "service":
        return "常驻（退出后自动拉起）"
    return tr.kind


def cli_python() -> str:
    """给人（和 AI）看的命令里的解释器名：Windows 用 py -3，别的系统用 python3（macOS 上没有 python 这个命令）。"""
    return "py -3" if sys.platform == "win32" else "python3"


def command_text(job: Job, shown_python: str = "") -> str:
    """定时任务实际调用的命令，以及它最终执行的脚本命令。"""
    return f"{shown_python or cli_python()} full.py run {job.name}"


def script_command_text(job: Job, shown_python: str = "") -> str:
    return " ".join([shown_python or cli_python(), *job.argv()])


def first_minutes(job: Job) -> Optional[int]:
    """一天里最早的一次是几点（分钟数）；间隔、常驻类返回 None。"""
    tr = job.trigger
    if tr and tr.kind == "calendar" and tr.times:
        return min(h * 60 + m for h, m in tr.times)
    return None


# ============================================================================ 咬合检查（只查，不改）
def check_order(cfg, platform: str) -> list:
    """返回 [(级别 ok|bad|warn, 说明)]。各条线先交齐、整理再开跑、没发布才重跑，这个先后顺序在当前配置下成不成立。
    只检查启用的任务；不改任何时刻。"""
    states = job_states(cfg, platform)
    on = {s.job.name: s.job for s in states if s.enabled}
    out = []
    try:
        due_noon = cfg.time("schedule.lines_due.noon").minutes
        cutoff = cfg.time("schedule.noon.cutoff").minutes
        run_noon = cfg.time("schedule.noon.run_at").minutes
    except Exception as e:  # 时刻读不出来，配置的问题，交给 doctor 的配置段报
        return [("bad", f"读不出时刻：{e}")]
    if cutoff > run_noon:
        out.append(("bad", f"中午整理的截止时刻 {cutoff // 60:02d}:{cutoff % 60:02d} 晚于它的起跑时刻 {run_noon // 60:02d}:{run_noon % 60:02d}"))
    bad = 0
    for name, job in on.items():
        mine = first_minutes(job)
        if mine is None:
            continue
        for need in job.needs:
            up = on.get(need)
            if up is None:
                continue
            theirs = first_minutes(up)
            if theirs is None:
                continue
            if theirs >= mine:
                bad += 1
                out.append(("bad", f"先后对不上：{need}（{describe_trigger(up.trigger)}）应在 {name}（{describe_trigger(job.trigger)}）之前"))
        if job.role == "feed" and job.cycle == "noon" and mine < due_noon:
            bad += 1
            out.append(("bad", f"{name} 在 {fmt_hm((mine // 60, mine % 60))} 就交了，早于中午要的线必须晚于 lines_due.noon（{due_noon // 60:02d}:{due_noon % 60:02d}）"
                               "——这之前写的文件整理不认"))
    checked = sum(1 for j in on.values() if j.needs)
    if not bad:
        out.append(("ok", f"先后关系成立：各条线的交付在整理开跑之前，重跑在整理之后（检查了 {checked} 条先后）"))
    return out


# ============================================================================ 给 `daily-pilot full jobs` 用的字典
def job_record(st: JobState, shown_python: str = "") -> dict:
    j = st.job
    return {
        "name": j.name, "line": j.line, "desc": j.desc, "enabled": st.enabled, "why_off": st.why_off,
        "schedule": describe_trigger(j.trigger) if j.trigger else "", "trigger": j.trigger.kind if j.trigger else "",
        "command": command_text(j, shown_python), "script_command": script_command_text(j, shown_python),
        "needs": list(j.needs), "platforms": list(j.platforms), "net": j.net,
    }


def repo_root() -> str:
    """仓库根：scripts/sched/jobs.py 往上三层。"""
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def phone_registered(cfg) -> bool:
    """手机清单（devices.file）里有没有至少一台登记了连接方式（usb / ts_ip / lan 任一非空、不是 REPLACE_ME 占位）的手机。"""
    try:
        with open(cfg.path("devices.file"), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError, TypeError):
        return False
    if not isinstance(data, dict):
        return False
    return any(isinstance(v, dict) and any(v.get(k) and "REPLACE_ME" not in str(v.get(k)) for k in ("usb", "ts_ip", "lan"))
               for k, v in data.items() if not str(k).startswith("_"))
