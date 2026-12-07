"""winsched：Windows 任务计划程序的渲染器和安装器（schtasks /Create /XML）。

每个任务一份任务 XML，写清：
  触发器      每天固定时刻 → CalendarTrigger（每个时刻一个）；每隔 N 分钟、每小时、常驻 → 重复触发的 TimeTrigger。
              常驻（本地网页）靠「每 5 分钟触发一次 + 已在跑就忽略」保证挂了会被拉起来，不用 LogonTrigger（普通用户装登录触发器常被拒绝）。
  动作        pythonw.exe（没有就 python.exe）daily-pilot full run <任务名>，WorkingDirectory = 仓库根。
  联网        需要联网的任务写 RunOnlyIfNetworkAvailable；错过的时刻 StartWhenAvailable（开机/醒来后补跑）。
  电池        用电池时也跑：不因为没插电拒绝启动，也不因为拔了电源中途停掉。
  身份        当前用户、「只在登录时运行」（InteractiveToken）、最低权限——不要管理员，也不用存密码；
              代价是没登录（锁屏没关系，注销/关机不行）时不跑，和 macOS 的用户级 launchd 任务一致。
文件按 UTF-16 写（schtasks /XML 认的编码）。任务放在 \\<前缀>\\ 文件夹下，便于一次列出或删掉。

真机验证（2026-10-21，Windows 10，SSH 登录的账号和桌面上登录的账号不是同一个；真注册、真等触发、再卸载）得到的几条，改这里之前先看：
  - schtasks /Create /XML 吃得下这里生成的全部 XML，路径含中文和空格也行；间隔重复（每分钟）和每天固定时刻都按点触发、退出码和日志、运行记录都对。
    桌面账号下的真实执行也验了（主人同意后用管理员替桌面账号注册 pc-presence 一个任务，约 4 分钟）：InteractiveToken、最低权限，
    pythonw 在桌面会话（session 1）里起来，上次结果 0，4 个样本都读到了前台应用，没有 desktop_unknown。
    没验到的：睡眠唤醒后 StartWhenAvailable 补跑、锁屏时的行为。
  - 「只在用户登录时运行」的字面意思是：这个用户在桌面（控制台或远程桌面）上有登录会话。只靠 SSH 登录的账号没有，
    这样装的任务状态是「Ready」、`schtasks /run` 也回「SUCCESS」，但一次都不会执行，没有任何报错。所以 install / status / doctor 要先查有没有人登录（session_problem）。
  - 删任务不会结束它正在跑的实例（常驻的 tl-serve 会变成孤儿进程，一直占着端口），所以 remove 先 /End 再 /Delete；而 /End 只结束任务的主进程
    （pythonw 的 runner），它起的 serve.py 照样活着，所以常驻任务的 runner 要先把自己放进「句柄关闭就结束全部进程」的作业对象（portable.children_die_with_me）。
    全删光后文件夹 \\<前缀>\\ 还留着，要再删一次（只在里面真的一个任务都没有时删）。
  - 任务计划里放不了环境变量：安装时用 PR_CONFIG 指了另一份配置的，靠命令行 --config 带进任务。
  - 常驻任务每 5 分钟被重新触发一次，已在跑就忽略，这时「上次结果」是 0x800710E0，是正常现象，不是出错（describe_result）。
  - 采样器（pc-presence）在没有桌面会话的账号下读不到前台软件和锁屏（样本里 warn=desktop_unknown），必须装在登录着桌面的账号下。

安装、卸载、查询通过 run 参数调 schtasks，测试时换成假的。这个模块在 macOS/Linux 上只能测到渲染和拼命令，
schtasks 是否接受这份 XML、任务是否真的按点触发，只能在 Windows 上验。
"""
from __future__ import annotations

import csv
import io
import math
import os
import subprocess
import tempfile
from xml.sax.saxutils import escape

import portable
from . import plan as P
from .jobs import Job

NS = "http://schemas.microsoft.com/windows/2004/02/mit/task"
ANCHOR_DAY = "2026-01-01"            # 触发器的起点日期：写个过去的日期，重复触发就从这个起点按间隔往后排
SERVICE_RETRIGGER_MIN = 5            # 常驻任务：每几分钟触发一次（已经在跑的会被忽略）


def _decode(b):
    """schtasks 等命令行工具往管道里写的是控制台（OEM）代码页：中文 Windows 是 GBK，不是 UTF-8。先试 UTF-8（英文系统或已是 UTF-8 的），不行再按 OEM 代码页解，免得错误信息成乱码。"""
    if not isinstance(b, (bytes, bytearray)):
        return b or ""
    try:
        return b.decode("utf-8")
    except UnicodeDecodeError:
        pass
    if portable.IS_WINDOWS:
        try:
            import ctypes
            return b.decode(f"cp{ctypes.windll.kernel32.GetOEMCP()}", errors="replace")
        except (LookupError, AttributeError, OSError):
            pass
    return b.decode("utf-8", errors="replace")


def run_cmd(argv, timeout=60):
    try:
        kw = portable.no_window_kwargs()
        r = subprocess.run(list(argv), capture_output=True, timeout=timeout, **kw)
        return r.returncode, _decode(r.stdout), _decode(r.stderr)
    except (OSError, subprocess.TimeoutExpired) as e:
        return 127, "", f"{type(e).__name__}: {e}"


def task_name(job: Job, ctx: P.Context) -> str:
    return f"\\{ctx.prefix}\\{job.name}"


def folder(ctx: P.Context) -> str:
    return f"\\{ctx.prefix}\\"


def interval_minutes(seconds: int) -> int:
    return max(1, int(math.ceil(seconds / 60.0)))


def iso_duration(minutes: int) -> str:
    """分钟数 → ISO 8601 时长：PT10M、PT2H、PT1H30M。"""
    h, m = divmod(int(minutes), 60)
    return "PT" + (f"{h}H" if h else "") + (f"{m}M" if m or not h else "")


def _start(h: int, m: int) -> str:
    return f"{ANCHOR_DAY}T{h:02d}:{m:02d}:00"


def _calendar_trigger(h: int, m: int) -> str:
    return ("    <CalendarTrigger>\n"
            f"      <StartBoundary>{_start(h, m)}</StartBoundary>\n"
            "      <Enabled>true</Enabled>\n"
            "      <ScheduleByDay><DaysInterval>1</DaysInterval></ScheduleByDay>\n"
            "    </CalendarTrigger>\n")


def _repeat_trigger(minutes: int, h: int = 0, m: int = 0) -> str:
    return ("    <TimeTrigger>\n"
            f"      <Repetition><Interval>{iso_duration(minutes)}</Interval><StopAtDurationEnd>false</StopAtDurationEnd></Repetition>\n"
            f"      <StartBoundary>{_start(h, m)}</StartBoundary>\n"
            "      <Enabled>true</Enabled>\n"
            "    </TimeTrigger>\n")


def triggers_xml(job: Job) -> str:
    tr = job.trigger
    if tr is None:
        raise ValueError(f"任务 {job.name} 没有触发条件")
    if tr.kind == "calendar":
        return "".join(_calendar_trigger(h, m) for h, m in tr.times)
    if tr.kind == "hourly":
        return _repeat_trigger(60, 0, tr.minute)
    if tr.kind == "interval":
        return _repeat_trigger(interval_minutes(tr.seconds))
    if tr.kind == "service":
        return _repeat_trigger(SERVICE_RETRIGGER_MIN)
    raise ValueError(f"不认识的触发类型：{tr.kind}")


def quote_arg(a: str) -> str:
    """命令行里的一个参数：含空格或引号就加双引号（路径里有空格很常见，比如用户名带空格）。"""
    if a and not any(c in a for c in ' \t"'):
        return a
    return '"' + a.replace('"', '\\"') + '"'


def render(job: Job, ctx: P.Context) -> str:
    """渲染任务 XML（str，声明为 UTF-16；写文件时用 xml_bytes）。"""
    exe = portable.windowless_python(ctx.python)
    cfg_arg = ("--config", ctx.env["PR_CONFIG"]) if ctx.env.get("PR_CONFIG") else ()        # 任务计划里放不了环境变量，安装时指定的配置靠命令行带上（launchd 是写进 plist 的环境变量）
    args = " ".join(quote_arg(a) for a in (ctx.entry, *cfg_arg, "run", job.name))
    desc = f"Daily Pilot · {job.desc}（命令 daily-pilot full run {job.name}；由 daily-pilot full schedule install 生成，请勿手改）"
    principal = "      <UserId>" + escape(ctx.user) + "</UserId>\n" if ctx.user else ""
    limit = "PT0S" if job.service else "PT72H"
    net = "true" if job.net else "false"
    return (
        '<?xml version="1.0" encoding="UTF-16"?>\n'
        f'<Task version="1.2" xmlns="{NS}">\n'
        "  <RegistrationInfo>\n"
        f"    <Description>{escape(desc)}</Description>\n"
        f"    <URI>{escape(task_name(job, ctx))}</URI>\n"
        "  </RegistrationInfo>\n"
        "  <Triggers>\n"
        f"{triggers_xml(job)}"
        "  </Triggers>\n"
        '  <Principals>\n    <Principal id="Author">\n'
        f"{principal}"
        "      <LogonType>InteractiveToken</LogonType>\n"
        "      <RunLevel>LeastPrivilege</RunLevel>\n"
        "    </Principal>\n  </Principals>\n"
        "  <Settings>\n"
        "    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>\n"
        "    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>\n"
        "    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>\n"
        "    <AllowHardTerminate>true</AllowHardTerminate>\n"
        "    <StartWhenAvailable>true</StartWhenAvailable>\n"
        f"    <RunOnlyIfNetworkAvailable>{net}</RunOnlyIfNetworkAvailable>\n"
        "    <IdleSettings><StopOnIdleEnd>false</StopOnIdleEnd><RestartOnIdle>false</RestartOnIdle></IdleSettings>\n"
        "    <AllowStartOnDemand>true</AllowStartOnDemand>\n"
        "    <Enabled>true</Enabled>\n"
        "    <Hidden>false</Hidden>\n"
        "    <RunOnlyIfIdle>false</RunOnlyIfIdle>\n"
        "    <WakeToRun>false</WakeToRun>\n"
        f"    <ExecutionTimeLimit>{limit}</ExecutionTimeLimit>\n"
        "    <Priority>7</Priority>\n"
        "  </Settings>\n"
        '  <Actions Context="Author">\n'
        "    <Exec>\n"
        f"      <Command>{escape(exe)}</Command>\n"
        f"      <Arguments>{escape(args)}</Arguments>\n"
        f"      <WorkingDirectory>{escape(ctx.repo)}</WorkingDirectory>\n"
        "    </Exec>\n"
        "  </Actions>\n"
        "</Task>\n"
    )


def xml_bytes(xml_text: str) -> bytes:
    """schtasks /XML 认 UTF-16（带 BOM）。"""
    return xml_text.encode("utf-16")


def render_text(job: Job, ctx: P.Context) -> str:
    return render(job, ctx)


def render_file(job: Job, ctx: P.Context) -> bytes:
    return xml_bytes(render(job, ctx))


def filename(job: Job, ctx: P.Context) -> str:
    return f"{job.name}.xml"


def target(job: Job, ctx: P.Context) -> str:
    return task_name(job, ctx)


def commands(job: Job, ctx: P.Context, action: str) -> list:
    if action == "install":
        cmds = [f'schtasks /Create /TN "{task_name(job, ctx)}" /XML <上面的 XML，UTF-16> /F']
        if job.service:
            cmds.append(f'schtasks /Run /TN "{task_name(job, ctx)}"')
        return cmds
    return [f'schtasks /Delete /TN "{task_name(job, ctx)}" /F']


# ============================================================================ 安装 / 卸载 / 查询
def install(job: Job, ctx: P.Context, run=run_cmd) -> tuple:
    os.makedirs(ctx.log_dir, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f"dpfull-{job.name}-", suffix=".xml")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(xml_bytes(render(job, ctx)))
        rc, out, err = run(["schtasks", "/Create", "/TN", task_name(job, ctx), "/XML", tmp, "/F"])
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass
    if rc != 0:
        return False, f"schtasks /Create 失败 rc={rc}：{(err or out).strip()[:300]}"
    if job.service:        # 常驻的现在就拉起来，不等下一个 5 分钟
        run(["schtasks", "/Run", "/TN", task_name(job, ctx)])
    return True, "已创建（覆盖同名旧任务）"


def restart(job: Job, ctx: P.Context, run=run_cmd) -> tuple:
    """先结束再启动（常驻服务用）。"""
    run(["schtasks", "/End", "/TN", task_name(job, ctx)])
    rc, out, err = run(["schtasks", "/Run", "/TN", task_name(job, ctx)])
    return (True, "已重启") if rc == 0 else (False, f"schtasks /Run 失败 rc={rc}：{(err or out).strip()[:200]}")


def remove(job: Job, ctx: P.Context, run=run_cmd) -> tuple:
    run(["schtasks", "/End", "/TN", task_name(job, ctx)])          # 删任务不会结束它正在跑的实例（常驻的网页服务会变成孤儿进程占着端口）；没在跑时这条报错，忽略
    rc, out, err = run(["schtasks", "/Delete", "/TN", task_name(job, ctx), "/F"])
    if rc != 0:
        return False, f"schtasks /Delete 失败 rc={rc}：{(err or out).strip()[:300]}"
    return True, "已卸载"


def after_remove(ctx: P.Context, run=run_cmd) -> str:
    """任务全卸完后，把空的任务文件夹 \\<前缀>\\ 也删掉（schtasks 删任务不删文件夹）。里面还有任务（别的程序放的、--only 只卸了一部分）或查不出来，就不动。
    返回一句说明，没做什么返回空串。"""
    rc, out, err = run(["schtasks", "/Query", "/FO", "CSV", "/V", "/NH"], timeout=120)
    if rc != 0 or parse_query_csv(out, ctx):
        return ""
    rc, out, err = run(["schtasks", "/Delete", "/TN", folder(ctx).rstrip("\\"), "/F"])
    return f"空的任务文件夹 {folder(ctx)} 已删除" if rc == 0 else ""


# schtasks /Query /FO CSV /V /NH 的列顺序（各语言的 Windows 都一样，只有列名本地化，所以按位置取）
COL_TASKNAME, COL_NEXT_RUN, COL_STATUS, COL_LAST_RUN, COL_LAST_RESULT = 1, 2, 3, 5, 6


# 任务计划程序常见的「上次结果」（HRESULT）。写在任务清单旁边是因为 schtasks 只给一个十进制数，看着像报错其实常是正常的。
RESULT_TEXT = {
    0x00000000: "成功",
    0x00041300: "等着下次触发",
    0x00041301: "正在运行",
    0x00041302: "任务被禁用",
    0x00041303: "还没跑过",
    0x00041306: "被人结束了（不是出错）",
    0x00041307: "没有有效的触发时间",
    0x800710E0: "触发时上一次还在跑，这次被忽略了（常驻任务每 5 分钟被触发一次，这是正常的）",
    0x8004131F: "触发时上一次还在跑，这次被忽略了",
    0xC000013A: "被 Ctrl+C 或关机结束",
}


def describe_result(text) -> str:
    """schtasks /Query 里的「上次结果」（十进制，可能是负数）→ 人话；认不出的原样写成 0x…，小的数字（1、2…）是脚本自己的退出码。"""
    try:
        n = int(str(text).strip()) & 0xFFFFFFFF
    except ValueError:
        return str(text or "").strip()
    if n in RESULT_TEXT:
        return f"{RESULT_TEXT[n]}（0x{n:X}）" if n else RESULT_TEXT[n]
    return f"退出码 {n}" if n < 0x10000 else f"0x{n:X}"


def parse_query_csv(text: str, ctx: P.Context) -> dict:
    """{任务名: {next_run, status, last_run, last_result}}，只取 \\<前缀>\\ 文件夹下的。"""
    res = {}
    pre = folder(ctx).lower()
    for row in csv.reader(io.StringIO(text)):
        if len(row) <= COL_LAST_RESULT:
            continue
        name = row[COL_TASKNAME].strip()
        if not name.lower().startswith(pre):
            continue
        res[name[len(pre):]] = {"next_run": row[COL_NEXT_RUN], "status": row[COL_STATUS], "last_run": row[COL_LAST_RUN],
                                "last_result": row[COL_LAST_RESULT]}
    return res


def query(ctx: P.Context, run=run_cmd) -> dict:
    rc, out, err = run(["schtasks", "/Query", "/FO", "CSV", "/V", "/NH"], timeout=120)
    return parse_query_csv(out, ctx) if rc == 0 else {}


def status(jobs, ctx: P.Context, run=run_cmd) -> dict:
    q = query(ctx, run)
    res = {}
    for j in jobs:
        info = q.get(j.name)
        res[j.name] = {"installed": info is not None, "loaded": info is not None, "current": None,
                       "pid": "", "last_exit": (info or {}).get("last_result", ""), "path": task_name(j, ctx),
                       "next_run": (info or {}).get("next_run", ""), "last_run": (info or {}).get("last_run", ""),
                       "running": (info or {}).get("status", "").strip().lower() == "running"}
    return res


# ============================================================================ 有没有人登录桌面
def logged_on_users() -> list | None:
    """这台电脑的桌面（控制台、远程桌面）上登录着的用户，["域\\用户", ...]；锁屏和断开的也算（任务照跑），注销了不算。只靠 SSH 登录的没有桌面会话，不在里面。
    查不出来（不是 Windows、接口出错）返回 None。"""
    if not portable.IS_WINDOWS:
        return None
    import ctypes
    from ctypes import wintypes

    class SessionInfo(ctypes.Structure):
        _fields_ = [("SessionId", wintypes.DWORD), ("WinStationName", wintypes.LPWSTR), ("State", ctypes.c_int)]

    try:
        wts = ctypes.windll.wtsapi32
        pinfo, count = ctypes.POINTER(SessionInfo)(), wintypes.DWORD(0)
        if not wts.WTSEnumerateSessionsW(None, 0, 1, ctypes.byref(pinfo), ctypes.byref(count)):
            return None
        users = []
        try:
            for i in range(count.value):
                si = pinfo[i]
                if si.SessionId == 0 or si.State not in (0, 4):         # 0 号是服务会话；只要「活动」(0) 和「已断开」(4)
                    continue
                parts = []
                for cls in (7, 5):                                      # WTSDomainName、WTSUserName
                    buf, n = ctypes.c_void_p(), wintypes.DWORD(0)
                    if wts.WTSQuerySessionInformationW(None, si.SessionId, cls, ctypes.byref(buf), ctypes.byref(n)):
                        parts.append(ctypes.wstring_at(buf.value))
                        wts.WTSFreeMemory(buf)
                    else:
                        parts.append("")
                if parts[1]:
                    users.append(f"{parts[0]}\\{parts[1]}" if parts[0] else parts[1])
        finally:
            wts.WTSFreeMemory(pinfo)
        return users
    except (AttributeError, OSError, ValueError):
        return None


def session_problem(ctx: P.Context, users=None) -> str:
    """任务是「只在用户登录时运行」装的：任务里写的这个用户（ctx.user）要在桌面上有登录会话，任务才会真的执行。
    没有就返回一段话（谁登录着、怎么办），有或者查不出来返回空串。users 给了就用它（测试用），否则现查；
    环境变量 RIZHI_SKIP_SESSION_CHECK=1 跳过现查（自己把任务改成别的登录方式的人，或测试）。"""
    if not ctx.user:
        return ""
    if users is None:
        if os.environ.get("RIZHI_SKIP_SESSION_CHECK"):
            return ""
        users = logged_on_users()
    if users is None:
        return ""
    mine = ctx.user.rsplit("\\", 1)[-1].lower()
    if any(u.rsplit("\\", 1)[-1].lower() == mine for u in users):
        return ""
    who = "、".join(users) if users else "现在没有人"
    return (f"Daily Pilot 的 Windows 任务以 {ctx.user} 的身份、「只在用户登录时运行」安装，但这台电脑的桌面上登录着的是：{who}，{ctx.user} 不在其中（比如它只是被 SSH 连着）。"
            "这样装上的任务状态显示「已装」、手动运行也回「成功」，到点却一次都不会执行，也没有任何报错。"
            "请换到平时登录桌面的那个账号，在它自己的终端里装（daily-pilot full schedule install），装好后让它保持登录（锁屏没关系，注销、关机不行）。")
