"""runner：`daily-pilot full run <job>`——定时任务唯一调用的入口，手动也能跑。

做的事：找到任务 → 看它启用了没有 → 拿一把「同一个任务只跑一份」的锁 → 配好环境变量 → 起脚本 → 输出写进日志 →
记一笔运行记录（daily-pilot full status 看）→ 把脚本的退出码原样交回去。平台差异（Windows 不弹窗、UTF-8、PATH）都收在这里，
脚本本身不用关心是谁、怎么调起它的。

日志：<数据目录>/logs/<任务名>.log（追加，超过 5MB 滚成 .log.1）；运行记录：<数据目录>/logs/runs/<任务名>.jsonl（只留最近 100 条）。
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time

import portable
from . import jobs as J
from . import plan as P

LOG_MAX_BYTES = 5 * 1024 * 1024
RUNS_KEEP = 100
RUNS_TRIM_AT = 64 * 1024
AGENT_WAIT_RC = 4              # 整理脚本（run_understand.py）停下等心跳会话回答模型的退出码：不是失败


def now_text() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


# ============================================================================ 环境
def child_env(cfg, job: J.Job, base: dict | None = None, platform: str | None = None) -> dict:
    """子进程的环境变量：当前环境 + 配置里的 PATH 目录 + Daily Pilot 需要的几个固定变量。
    PYTHONUTF8 / PYTHONIOENCODING 让脚本在 Windows 上也用 UTF-8 读写文件和输出（脚本里很多 open() 没写 encoding）。"""
    env = dict(os.environ if base is None else base)
    env["PATH"] = P.build_path(cfg, base=env.get("PATH", ""))
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    if (platform or portable.platform_name()) != "windows":
        env.setdefault("LANG", str(cfg.get("locale.lang", "zh_CN.UTF-8") or "zh_CN.UTF-8"))
    if job.line in ("phone", "app", "glasses") or job.line == "core" or job.line == "web":
        dev = str(cfg.get("devices.default", "") or "")
        if dev:
            env.setdefault("PHONE_ID", dev)       # 已经设了（手动指定别的手机）就不覆盖
    for k, v in job.env:
        env.setdefault(k, v)
    env["RIZHI_JOB"] = job.name
    return env


def script_path(job: J.Job, repo: str) -> str:
    return os.path.join(repo, *job.script.split("/"))


def build_argv(job: J.Job, repo: str, extra: tuple = (), python: str | None = None) -> list:
    return [portable.console_python(python or sys.executable), script_path(job, repo), *job.args, *extra]


# ============================================================================ 日志与运行记录
def _rotate(path: str) -> None:
    try:
        if os.path.getsize(path) > LOG_MAX_BYTES:
            os.replace(path, path + ".1")
    except OSError:
        pass


def runs_path(log_dir: str, name: str) -> str:
    return os.path.join(log_dir, "runs", f"{name}.jsonl")


def record_run(log_dir: str, name: str, rec: dict) -> None:
    p = runs_path(log_dir, name)
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        if os.path.getsize(p) > RUNS_TRIM_AT:
            rows = read_runs(log_dir, name, RUNS_KEEP)
            portable.atomic_write(p, "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
    except OSError:
        pass                                   # 记不下来不影响任务本身


def read_runs(log_dir: str, name: str, limit: int = 20) -> list:
    """最近 limit 条运行记录，旧的在前。"""
    p = runs_path(log_dir, name)
    rows = []
    try:
        with open(p, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        rows.append(json.loads(line))
                    except ValueError:
                        continue
    except OSError:
        return []
    return rows[-limit:]


# ============================================================================ 执行
def run_job(cfg, job: J.Job, *, extra: tuple = (), dry_run: bool = False, force: bool = False, lock: bool = True,
            timeout: float | None = None, platform: str | None = None, out=None, repo: str | None = None) -> int:
    """跑一个任务，返回退出码。0 也可能是「没启用/上一次还在跑，跳过了」（记录里有 skipped 字段）。"""
    out = sys.stdout if out is None else out          # pythonw 下 sys.stdout 是 None，print(file=None) 什么也不做
    plat = platform or portable.platform_name()
    repo = os.path.abspath(repo or J.repo_root())
    log_dir = P.log_dir(cfg)
    st = J.job_state(cfg, job, plat)

    def say(msg):
        if out is not None:
            print(msg, file=out, flush=True)

    if not st.enabled and not force:
        say(f"跳过 {job.name}：{st.why_off}（要手动跑加 --force）")
        record_run(log_dir, job.name, {"job": job.name, "start": now_text(), "end": now_text(), "secs": 0, "rc": 0, "skipped": st.why_off})
        return 0
    if job.line in J.PHONE_LINES and not force and not dry_run and not J.phone_registered(cfg):
        # 手机线选了但手机还没登记：任务照装（登记后自己开始，不用重装），这期间每次直接跳过，status 写「跳过」而不是「成功」
        why = "手机还没登记（devices.file 里没有手机；登记后自动开始，不用重装定时任务）"
        say(f"跳过 {job.name}：{why}")
        record_run(log_dir, job.name, {"job": job.name, "start": now_text(), "end": now_text(), "secs": 0, "rc": 0, "skipped": why})
        return 0
    script = script_path(job, repo)
    argv = build_argv(job, repo, extra)
    if dry_run:
        env = child_env(cfg, job, platform=plat)
        say(f"[dry-run] 任务 {job.name}（{J.LINE_TITLE.get(job.line, job.line)}）")
        say(f"  命令：{' '.join(_q(a) for a in argv)}")
        say(f"  工作目录：{repo}")
        say(f"  日志：{os.path.join(log_dir, job.name + '.log')}")
        say(f"  环境：PHONE_ID={env.get('PHONE_ID', '(不设)')} PYTHONUTF8=1 RIZHI_JOB={job.name}")
        say(f"  脚本{'在' if os.path.exists(script) else '不存在！'}：{script}")
        return 0 if os.path.exists(script) else 2
    if not os.path.exists(script):
        say(f"错误：任务 {job.name} 的脚本不存在：{script}")
        return 2

    os.makedirs(log_dir, exist_ok=True)
    held = None
    if lock:
        held = portable.lock_file(os.path.join(log_dir, ".locks", f"{job.name}.lock"), write_pid=True)
        if held is None:
            say(f"跳过 {job.name}：上一次还在跑（锁被占着）")
            record_run(log_dir, job.name, {"job": job.name, "start": now_text(), "end": now_text(), "secs": 0, "rc": 0, "skipped": "上一次还在跑"})
            return 0
    if job.service:
        portable.children_die_with_me()        # Windows：任务计划程序的 /End 只结束这个进程，不放进作业对象的话，网页服务会变成占着端口的孤儿
    log_path = os.path.join(log_dir, f"{job.name}.log")
    _rotate(log_path)
    env = child_env(cfg, job, platform=plat)
    scheduled = bool(os.environ.get("RIZHI_SCHEDULED"))       # 定时任务调起来的：输出只写日志，不再往标准输出回显（launchd 会把它也写进同一个日志）
    echo = out is not None and not scheduled
    tty = echo and bool(getattr(out, "isatty", None) and out.isatty())
    kw = {} if tty else portable.no_window_kwargs()
    if not portable.IS_WINDOWS:
        kw["start_new_session"] = True            # 自成一个进程组，超时/被停时才能把脚本和它的孩子一起结束，又不误伤自己
    t0 = time.time()
    start = now_text()
    rc = 1
    timed_out = False
    try:
        with open(log_path, "a", encoding="utf-8", errors="replace") as lf:
            lf.write(f"\n=== {start} full run {job.name}：{' '.join(_q(a) for a in argv)} ===\n")
            lf.flush()
            proc = subprocess.Popen(argv, cwd=repo, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **kw)
            restore = _install_term_handler(proc)

            def pump():
                for raw in iter(proc.stdout.readline, b""):
                    line = raw.decode("utf-8", errors="replace").replace("\r\n", "\n")          # 脚本在 Windows 上输出 \r\n，日志是文本模式写入会再补一个 \r，不先去掉就成了 \r\r\n（空行）
                    lf.write(line)
                    lf.flush()
                    if echo:
                        try:
                            out.write(line)
                            out.flush()
                        except (OSError, ValueError):
                            pass

            th = threading.Thread(target=pump, daemon=True)
            th.start()
            try:
                rc = proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                timed_out = True
                portable.kill_tree(proc)
                try:
                    rc = proc.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    portable.kill_tree(proc, force=True)
                    rc = proc.wait()
            except KeyboardInterrupt:
                portable.kill_tree(proc)
                rc = 130
            finally_restore(restore)
            th.join(timeout=10)
            try:
                proc.stdout.close()
            except OSError:
                pass
            lf.write(f"=== {now_text()} 结束 rc={rc}，用时 {time.time() - t0:.0f} 秒" + ("（超时被结束）" if timed_out else "") + " ===\n")
    except OSError as e:
        say(f"错误：起不来 {job.name}：{e}")
        rc = 127
    except SystemExit as e:                    # launchd 停任务（SIGTERM）：记一笔再退出
        rc = e.code if isinstance(e.code, int) else 1
        raise
    finally:
        if held is not None:
            held.close()
        rec = {"job": job.name, "start": start, "end": now_text(), "secs": round(time.time() - t0, 1), "rc": rc}
        if timed_out:
            rec["timeout"] = True
        if job.service and rc in (-signal.SIGTERM, 128 + signal.SIGTERM, -signal.SIGINT, 128 + signal.SIGINT):      # 常驻服务被人停掉（结束进程、关机、登出）：不是它自己出的错
            rec["stopped"] = True
        if rc == AGENT_WAIT_RC and job.role == "main" and job.cycle:      # 整理停下等心跳会话回答模型（方式 B）：不是失败，status / doctor 别写成失败
            rec["waiting"] = True
        record_run(log_dir, job.name, rec)
    return rc


def _q(a: str) -> str:
    return f'"{a}"' if " " in a else a


def _install_term_handler(proc: subprocess.Popen):
    """launchd 停任务时发 SIGTERM：把它转给脚本，别留下孤儿进程。只在主线程里能设信号处理。返回原来的处理函数，用完要还回去。"""
    if portable.IS_WINDOWS or threading.current_thread() is not threading.main_thread():
        return None

    def handler(signum, frame):
        portable.kill_tree(proc)
        raise SystemExit(128 + signum)

    try:
        return signal.signal(signal.SIGTERM, handler)
    except (ValueError, OSError):
        return None


def finally_restore(old) -> None:
    if old is not None and not portable.IS_WINDOWS and threading.current_thread() is threading.main_thread():
        try:
            signal.signal(signal.SIGTERM, old)
        except (ValueError, OSError):
            pass
