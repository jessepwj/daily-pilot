"""launchd：macOS 的定时任务渲染器和安装器。

每个任务生成一个 plist：直接调用 python 解释器（不经 /bin/bash——launchd 用 /bin/bash 跑「文稿」「桌面」「下载」目录里的脚本，
会被 macOS 隐私保护静默拦下；python 本身已经授权过就没事），ProgramArguments 是 [python, rizhi.py, run, <任务名>]。
装法沿用自用版的经验：先 bootout 再 bootstrap，分成两条命令；手动跑通不算数，要用 launchctl kickstart 走同一条路径验证（本模块不替你 kickstart）。

安装、卸载、查询都通过 run 参数（一个 argv → (rc, 标准输出, 标准错误) 的函数）调系统命令，测试时换成假的，不会真碰 launchd。
"""
from __future__ import annotations

import os
import plistlib
import subprocess

import portable
from . import plan as P
from .jobs import Job, Trigger


def run_cmd(argv, timeout=60):
    """真的执行一条系统命令；返回 (rc, 标准输出, 标准错误)。"""
    try:
        r = subprocess.run(list(argv), capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout or "", r.stderr or ""
    except (OSError, subprocess.TimeoutExpired) as e:
        return 127, "", f"{type(e).__name__}: {e}"


def plist_name(job: Job, ctx: P.Context) -> str:
    return P.label(job, ctx) + ".plist"


def plist_path(job: Job, ctx: P.Context) -> str:
    return os.path.join(ctx.agents_dir, plist_name(job, ctx))


def _calendar(t) -> dict:
    return {"Hour": t[0], "Minute": t[1]}


def plist_dict(job: Job, ctx: P.Context) -> dict:
    log = P.job_log(job, ctx)
    env = {"PATH": ctx.path_env, "PYTHONUNBUFFERED": "1", "LANG": ctx.lang, "RIZHI_SCHEDULED": "1"}
    env.update(ctx.env)
    d: dict = {
        "Label": P.label(job, ctx),
        "ProgramArguments": [ctx.python, ctx.rizhi, "run", job.name],
        "WorkingDirectory": ctx.repo,
        "EnvironmentVariables": env,
        "ProcessType": "Background",
        "StandardOutPath": log,
        "StandardErrorPath": log,
    }
    tr: Trigger = job.trigger
    if tr is None:
        raise ValueError(f"任务 {job.name} 没有触发条件")
    if tr.kind == "calendar":
        cal = [_calendar(t) for t in tr.times]
        d["StartCalendarInterval"] = cal[0] if len(cal) == 1 else cal
    elif tr.kind == "hourly":
        d["StartCalendarInterval"] = {"Minute": tr.minute}
    elif tr.kind == "interval":
        d["StartInterval"] = int(tr.seconds)
        if tr.run_at_load:
            d["RunAtLoad"] = True
    elif tr.kind == "service":
        d["RunAtLoad"] = True
        d["KeepAlive"] = True
        d["ThrottleInterval"] = 10
    else:
        raise ValueError(f"不认识的触发类型：{tr.kind}")
    return d


def render(job: Job, ctx: P.Context) -> bytes:
    """渲染出 plist 文件内容（XML 格式，sort_keys 让重复渲染结果逐字节相同，便于比对已装的）。"""
    return plistlib.dumps(plist_dict(job, ctx), fmt=plistlib.FMT_XML, sort_keys=True)


def render_file(job: Job, ctx: P.Context) -> bytes:
    return render(job, ctx)


def render_text(job: Job, ctx: P.Context) -> str:
    return render(job, ctx).decode("utf-8")


def filename(job: Job, ctx: P.Context) -> str:
    return plist_name(job, ctx)


def target(job: Job, ctx: P.Context) -> str:
    return plist_path(job, ctx)


def commands(job: Job, ctx: P.Context, action: str, uid=None) -> list:
    """装/卸时会执行的命令（给 --dry-run 展示用；不执行）。"""
    gui, lab, path = _gui(uid), P.label(job, ctx), plist_path(job, ctx)
    if action == "install":
        return [f"plutil -lint {path}", f"launchctl bootout {gui}/{lab}", f"launchctl enable {gui}/{lab}", f"launchctl bootstrap {gui} {path}"]
    return [f"launchctl bootout {gui}/{lab}", f"删除 {path}"]


# ============================================================================ 安装 / 卸载 / 查询
def _gui(uid=None) -> str:
    return f"gui/{uid if uid is not None else portable.user_id()}"


def install(job: Job, ctx: P.Context, run=run_cmd, uid=None) -> tuple:
    """写 plist → plutil -lint → bootout（旧的，失败不要紧）→ enable → bootstrap。返回 (ok, 说明)。"""
    path = plist_path(job, ctx)
    os.makedirs(ctx.agents_dir, exist_ok=True)
    os.makedirs(ctx.log_dir, exist_ok=True)
    portable.atomic_write(path, render(job, ctx))
    rc, out, err = run(["plutil", "-lint", path])
    if rc != 0:
        return False, f"plist 没通过 plutil -lint：{(out + err).strip()[:200]}"
    target = f"{_gui(uid)}/{P.label(job, ctx)}"
    run(["launchctl", "bootout", target])                 # 分开两条命令，不合在一起（自用版经验教训）
    run(["launchctl", "enable", target])                  # 以前被 disable 过的标签，bootstrap 会报 Input/output error
    rc, out, err = run(["launchctl", "bootstrap", _gui(uid), path])
    if rc != 0:
        return False, f"launchctl bootstrap 失败 rc={rc}：{(err or out).strip()[:200]}"
    return True, "已装并加载"


def refresh(job: Job, ctx: P.Context, run=run_cmd, uid=None) -> tuple:
    """只换 plist 文件、不重新加载。给「正在跑的就是这个任务」用（自动更新里的 update）：install 的 bootout 会把正在跑的自己停掉。
    launchd 手里还是旧的定义，下次登录或重启时才读新文件；update 任务的内容基本只跟配置有关，旧定义照样能用。"""
    path = plist_path(job, ctx)
    os.makedirs(ctx.agents_dir, exist_ok=True)
    portable.atomic_write(path, render(job, ctx))
    rc, out, err = run(["plutil", "-lint", path])
    if rc != 0:
        return False, f"plist 没通过 plutil -lint：{(out + err).strip()[:200]}"
    return True, "只换了 plist 文件，没有重新加载（它正在跑，重新加载会把自己停掉）；下次登录或重启后生效"


def restart(job: Job, ctx: P.Context, run=run_cmd, uid=None) -> tuple:
    """kickstart -k：把在跑的杀掉重起（常驻服务用）。"""
    rc, out, err = run(["launchctl", "kickstart", "-k", f"{_gui(uid)}/{P.label(job, ctx)}"])
    return (True, "已重启") if rc == 0 else (False, f"launchctl kickstart 失败 rc={rc}：{(err or out).strip()[:200]}")


def remove(job: Job, ctx: P.Context, run=run_cmd, uid=None) -> tuple:
    path = plist_path(job, ctx)
    rc, out, err = run(["launchctl", "bootout", f"{_gui(uid)}/{P.label(job, ctx)}"])
    existed = os.path.exists(path)
    if existed:
        os.unlink(path)
    if rc != 0 and not existed:
        return True, "本来就没装"
    return True, "已卸载" + ("并删除 plist" if existed else "")


def loaded_labels(run=run_cmd) -> dict:
    """launchctl list 里的 {标签: (pid 或 '-', 上次退出码)}。"""
    rc, out, err = run(["launchctl", "list"])
    res = {}
    if rc != 0:
        return res
    for line in out.splitlines()[1:]:
        parts = line.split("\t")
        if len(parts) >= 3:
            res[parts[2].strip()] = (parts[0].strip(), parts[1].strip())
    return res


def status(jobs, ctx: P.Context, run=run_cmd) -> dict:
    """{任务名: {installed, loaded, current, pid, last_exit}}。current = 已装的 plist 和现在渲染的内容一致。"""
    # 一个 plist 都没装就不用问 launchctl（没有可对照的）；这样在空机器、沙箱里跑体检根本不会碰 launchd
    loaded = loaded_labels(run) if any(os.path.exists(plist_path(j, ctx)) for j in jobs) else {}
    res = {}
    for j in jobs:
        path = plist_path(j, ctx)
        info = {"installed": os.path.exists(path), "loaded": False, "current": False, "pid": "", "last_exit": "", "path": path}
        if info["installed"]:
            try:
                with open(path, "rb") as f:
                    info["current"] = f.read() == render(j, ctx)
            except OSError:
                pass
        lab = P.label(j, ctx)
        if lab in loaded:
            info["loaded"] = True
            info["pid"], info["last_exit"] = loaded[lab]
        res[j.name] = info
    return res
