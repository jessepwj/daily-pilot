"""cron：Linux 的预览渲染（不是正式支持的系统，不自动安装）。

Daily Pilot 正式支持 macOS 和 Windows。Linux 上 `daily-pilot full schedule install --dry-run` 照样能跑（CI 的 ubuntu 靠它做冒烟），
输出的是可以手动加进 `crontab -e` 的行；真安装请自己加。
"""
from __future__ import annotations

import shlex

from . import plan as P
from .jobs import Job
from .winsched import interval_minutes


def _cmd(job: Job, ctx: P.Context) -> str:
    log = P.job_log(job, ctx)
    return (f"cd {shlex.quote(ctx.repo)} && {shlex.quote(ctx.python)} {shlex.quote(ctx.entry)} run {job.name} "
            f">> {shlex.quote(log)} 2>&1")


def render(job: Job, ctx: P.Context) -> str:
    """这个任务的 crontab 行（可能多行）。"""
    tr = job.trigger
    cmd = _cmd(job, ctx)
    if tr.kind == "calendar":
        return "\n".join(f"{m} {h % 24} * * * {cmd}" for h, m in tr.times) + "\n"
    if tr.kind == "hourly":
        return f"{tr.minute} * * * * {cmd}\n"
    if tr.kind == "interval":
        n = interval_minutes(tr.seconds)
        if n >= 60 and n % 60 == 0:
            return f"0 */{n // 60} * * * {cmd}\n"
        return (f"*/{n} * * * * {cmd}\n" if n > 1 else f"* * * * * {cmd}\n")
    if tr.kind == "service":
        return f"@reboot {cmd}\n"
    raise ValueError(f"不认识的触发类型：{tr.kind}")


def render_text(job: Job, ctx: P.Context) -> str:
    return render(job, ctx)


def render_file(job: Job, ctx: P.Context) -> bytes:
    return render(job, ctx).encode("utf-8")


def filename(job: Job, ctx: P.Context) -> str:
    return f"{job.name}.cron"


def target(job: Job, ctx: P.Context) -> str:
    return "crontab（手动添加）"


def commands(job: Job, ctx: P.Context, action: str) -> list:
    return ["把上面的行加进 `crontab -e`"] if action == "install" else ["从 crontab 里删掉对应的行"]
