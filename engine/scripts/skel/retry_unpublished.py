#!/usr/bin/env python3
"""retry_unpublished：该次整理没发布出去，自动重跑（2026-10-17 加；同日改成每次整理最多重跑三次）。

  python3 scripts/skel/retry_unpublished.py --mode night|noon [--day YYYY-MM-DD] [--persist] [--dry-run] [--tl-root 目录]

定时任务：phone-understand-night-retry（每天 04:37、05:37、06:37）、phone-understand-noon-retry（每天 14:47、15:17、15:47；10-22 起这两个 plist 不再自己定时，见下面的 --persist），
时刻在配置 schedule.retry.night / noon（= run_understand.RETRY_AT，提醒文案里的「下一次几点」也从那里来；macOS 上 launchd 的 StartCalendarInterval 写成数组）。已发布的、正在跑的每一次都会跳过，所以前一次成功后面几次什么都不做。
以前 run_understand.py 失败时飞书写「早上 08:37 会手动重跑」，却没有任何任务去做这件事。

判断（按顺序）：
  1. 数据目录不可用（外接硬盘没插）：什么都不做（原来的整理已经因为这个发过提醒；盘插上后 phone_health 06:00 的兜底会再提醒）。
  2. 该次整理已发布（理解/<日期>/07_published_<mode>.json 在）：什么都不做，只写一行日志。
     日期：night = 昨天（凌晨整理昨天），noon = 今天（中午整理今天 0–13 点），和 run_understand.py 的默认一致。
  3. 有整理正在跑（进程里有 run_understand.py / understand.py / skel/publish.py，或 run_understand 的 flock 锁被占着）：跳过，不撞车。
  4. 其余：重跑一次 `run_understand.py --mode <mode> --day <日期> --retry`（参数同 plist；--retry = 失败的提醒由本脚本统一发），
     成功或失败都通知一句（run_understand.alert：走 notifier，带 idempotency key）；失败的那句带上停下的原因，并说下一次几点还会自动重跑（最后一次说「需要手动看」）。
     重跑成功但那次是降级发布（有时段没理解到），成功的那句里说一声缺了几段。
     降级发布也算「已发布」：后面的重跑不会再补那几段（补要手动 `run_understand.py --mode … --force`，成功的块有缓存，只重做缺的）。
  心跳会话跑法（方式 B，2026-10-17 加）：要重跑的那天、那个 mode 有 理解/<日期>/_agent/state.json 和 pending.json（说明上次是 run_understand.py --runner session 跑的、停在「等模型」，
     退出码 4，没发布），重跑命令改成 `run_understand.py --mode m --day d --retry --agent-resume --runner cli`，并给子进程环境加 SKEL_LLM_BACKEND=file 和 SKEL_AGENT_FALLBACK=claude：
     会话已经答了的请求直接用，没答的命令行（claude -p）补，从停下的那一步接着跑，不从头拉数据。（run_understand 在 --runner cli 时自己不加 SKEL_LLM_BACKEND，
     也不删外面传进来的，所以这两个环境变量能和 --runner cli 共存；learn、publish、dispatch、weekly 的子进程里它会去掉，只给 understand。）
     没有 state.json（或 state.json 记的是另一个 mode、或缺 pending.json）就是原来的整套重跑，不变。
预期内的等待（2026-11-10 加）：重跑失败、而且 understand 写的停下原因标着 wait=transcribe（这天有录音还没转写成文字：手机在外面没拉回来、转写没跑完、转写额度暂时用尽），
不算故障：只写日志、不发提醒，也不耗掉这次机会（窗口照 schedule.retry 的时刻数）；后面还有窗口就等下一个，最后一个窗口还不行才提醒，提醒里写清真正的原因
（还差哪些录音、转写额度的事、手机最后一次拉到录音是几点）。11-10 下午手机不在线、转写额度又用尽，14:21 和 14:47 各发了一条「停下了，没发布」的失败提醒，都是误报。
--persist（保底用）：整理会话主导以后（10-22），retry 的 plist 不再自己定时，14:47 / 04:37 只有保底 takeover_guard 起一次；这个进程不退出，
照 schedule.retry 的后续时刻（15:17、15:47 / 05:37、06:37）到点再看一次，发布了、不用重跑了、窗口用完了才退出，所以提醒里「15:17 会自动重跑」是真的。不加 --persist = 只看一次（原样）。
--dry-run：只判断、只打印会怎么做，不重跑、不发通知；日志写 understand_<mode>.dryrun.log，不追加正式日志。
--tl-root：测试用，把「时间线」目录换成临时目录（找 07_published 标记用）。

日志：追加到 <state_dir>/understand_<mode>.log（和 run_understand 同一个文件，一次整理的前后两次尝试在一起看；
phone_health.py 的 06:00 兜底看这个文件里有没有「提醒已发」，重跑的提醒发出后它就不会重复提醒）。launchd 自己的输出在 understand_<mode>_retry.launchd.log（不放在 ~/Documents 下，那样会以 78 退出）。
"""
import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
import asr_limit  # noqa: E402
import portable  # noqa: E402
import prconfig  # noqa: E402
import run_understand as RU  # noqa: E402

RETRY_TIMEOUT = 4 * 3600          # 重跑最长 4 小时（understand 单步上限 2 小时）
# 正在跑的整理：python 命令行里带这些脚本（别的进程里恰好出现文件名，比如 vim、tail，不算）
RUNNING_PATTERNS = [r"python\S*\s+(?:-\S+\s+)*(?:\S*[\\/])?run_understand\.py\b",
                    r"python\S*\s+(?:-\S+\s+)*(?:\S*[\\/])?understand\.py\b",
                    r"python\S*\s+(?:-\S+\s+)*(?:\S*[\\/])?skel[\\/]publish\.py\b"]       # 路径分隔符 / 和 \ 都认（Windows 的命令行里是反斜杠）


def target_day(mode, today=None):
    today = today or dt.date.today()
    return (today - dt.timedelta(days=1 if mode == "night" else 0)).isoformat()


def list_commands():
    """系统里所有进程的 (pid, 命令行)。（POSIX 用 ps，Windows 用 PowerShell，见 portable.list_processes）"""
    return portable.list_processes()


def running_pids(commands, me=None):
    """commands（list_commands 的结果）里正在跑整理的进程号；不算自己（和自己的父进程，免得 launchd 外壳误伤）。"""
    me = {os.getpid(), os.getppid()} if me is None else me
    return [pid for pid, cmd in commands if pid not in me and any(re.search(p, cmd) for p in RUNNING_PATTERNS)]


def lock_busy(mode, lock_dir=None):
    """run_understand 的 flock 锁是不是被占着（有别的进程正在跑这个 mode）。"""
    f = RU.acquire_lock(mode, lock_dir, write_pid=False)
    if f is None:
        return True
    f.close()
    return False


def decide(mode, day, tl_root, disk_ok, commands, locked):
    """返回 (动作, 原因)。动作：skip_disk / skip_published / skip_running / retry。"""
    if not disk_ok:
        return "skip_disk", f"数据目录不可用（外接硬盘没插？{RU.DISK} 不在），查不了发布标记；原来的整理已经发过提醒"
    marker = os.path.join(tl_root, "理解", day, f"07_published_{mode}.json")
    if os.path.exists(marker):
        return "skip_published", f"{marker} 在，该次整理已发布，不用重跑"
    pids = running_pids(commands)
    if pids:
        return "skip_running", f"有整理正在跑（进程 {','.join(map(str, pids))}），不撞车，跳过"
    if locked:
        return "skip_running", f"run_understand 的锁（understand_{mode}.lock）被占着，有整理正在跑，跳过"
    return "retry", f"{marker} 不在、没有整理在跑：重跑一次"


def failure_reason(log_path, offset):
    """重跑期间追加到日志里的内容里，最后一条「✗✗ …失败，原因」。找不到返回空串。"""
    try:
        with open(log_path, "rb") as f:
            f.seek(offset)
            lines = [x for x in f.read().decode("utf-8", "ignore").splitlines() if "✗✗" in x]
    except OSError:
        return ""
    return re.sub(r"^.*?失败，", "", lines[-1]).strip() if lines else ""


def agent_waiting(tl_root, day, mode):
    """这天这个 mode 是不是「心跳会话跑法停在等模型」：理解/<日期>/_agent/ 里 state.json（记的 mode 对得上）和 pending.json 都在。
    和 run_understand 的 --agent-resume 要的是同一批文件；缺 pending.json 时接不了，那就走原来的整套重跑（比报错退出强）。"""
    d = os.path.join(tl_root, "理解", day, RU.AGENT_DIR_NAME)
    try:
        with open(os.path.join(d, "state.json"), encoding="utf-8") as f:
            st = json.load(f)
    except (OSError, ValueError):
        return False
    return isinstance(st, dict) and st.get("mode") == mode and os.path.exists(os.path.join(d, "pending.json"))


def retry_command(mode, day, py=None, resume=False):
    """重跑的命令行和要额外加的环境变量，返回 (命令, 额外环境)。resume（心跳会话跑法停在等模型）：加 --agent-resume --runner cli，环境加 file 后端和 claude 兜底。"""
    cmd = [py or sys.executable, os.path.join(SCRIPTS, "run_understand.py"), "--mode", mode, "--day", day, "--retry"]
    if resume:
        return cmd + ["--agent-resume", "--runner", "cli"], {"SKEL_LLM_BACKEND": "file", "SKEL_AGENT_FALLBACK": "claude"}
    return cmd, {}


def run_retry(mode, day, py=None, timeout=RETRY_TIMEOUT, tl_root=None):
    """起 run_understand.py --retry，输出追加到同一个日志。返回 (退出码, 说明)。tl_root 给了就用它找 _agent/（默认 run_understand 的 TL_ROOT）。"""
    resume = agent_waiting(tl_root or RU.TL_ROOT, day, mode)
    cmd, extra = retry_command(mode, day, py, resume)
    RU.log(f"[重跑] ▶ {' '.join(cmd)}" + (f"（这天上次是心跳会话跑法、停在等模型：会话答了的直接用，没答的命令行补；环境 {extra}）" if resume else ""))
    try:
        p = subprocess.run(cmd, cwd=RU.ROOT, stdout=RU._logf, stderr=subprocess.STDOUT, env=dict(os.environ, PHONE_ID=os.environ.get("PHONE_ID", "main"), **extra), timeout=timeout)
        return p.returncode, (f"退出码 {p.returncode}" if p.returncode != RU.AGENT_WAIT_RC else f"退出码 {p.returncode}（understand 仍停在等心跳会话回答，重跑本该带命令行兜底，没带上，看日志）")
    except subprocess.TimeoutExpired:
        return 124, f"超时（{timeout // 60} 分钟）被终止"
    except OSError as e:
        return 127, f"起不来：{type(e).__name__}: {e}"


def published_missing(tl_root, day, mode):
    """已发布标记里 missing_blocks 有几段（读不出、没有这个字段都是 0）。"""
    try:
        with open(os.path.join(tl_root, "理解", day, f"07_published_{mode}.json"), encoding="utf-8") as f:
            d = json.load(f)
        return len(d.get("missing_blocks") or []) if isinstance(d, dict) else 0
    except (OSError, ValueError):
        return 0


def messages(mode, day, ok, reason="", log_path="", now=None, missing=0):
    """重跑结果的提醒文案。slot = 这一次对应的重跑时刻（04:37 / 05:37 / 06:37）；失败时说下一次几点还会自动重跑，最后一次说需要手动看。"""
    what = f"{day} 凌晨整理" if mode == "night" else f"{day} 上午整理（到 13:00）"
    slot = RU.retry_slot(mode, now)
    if ok:
        gap = f"（其中有 {missing} 段时间没理解到，已在日报的「⚠️」里写明）" if missing else ""
        return f"【个人记录整理】{what}之前没发布出去，{slot} 已自动重跑，这次发布成功了{gap}。日志：{log_path}"
    tail = RU.retry_note(mode, now) if RU.retry_times_left(mode, now) else "这是最后一次自动重跑，后面不会再自动重跑，需要手动看"
    return f"【个人记录整理】{what}之前没发布，{slot} 自动重跑也没成功：{reason or '原因见日志'}。{tail}。日志：{log_path}"


DONE, RUNNING, DEFERRED, FAILED = "done", "running", "deferred", "failed"      # _once 的结果：RUNNING/DEFERRED/FAILED 在 --persist 时会等下一个窗口再看


def fmt_gap(gap):
    """timedelta → 「5 小时 30 分」「40 分」。"""
    m = int(gap.total_seconds() // 60)
    return f"{m // 60} 小时 {m % 60} 分" if m >= 60 else f"{m} 分"


def pulling_names(day, base=None):
    """这天还没从手机拉完的录音：audio/*/ 下的 .pulling 半成品（capture_pull 拉到一半断线会留下，下次拉取开跑前才清）。返回文件名列表。"""
    if base is None:
        try:
            base = os.path.join(RU.DISK, prconfig.get("paths.base_dir_name"), "手机", RU.devices.all_devices()[os.environ["PHONE_ID"]]["label"])
        except (OSError, KeyError, ValueError):
            return []
    y, m, d = day.split("-")
    keys = (day.replace("-", ""), f"{y}年{int(m)}月{int(d)}日")
    out = []
    try:
        for sub in sorted(os.listdir(os.path.join(base, "audio"))):
            dp = os.path.join(base, "audio", sub)
            if os.path.isdir(dp):
                out += [f"{sub}/{n}" for n in sorted(os.listdir(dp)) if n.endswith(".pulling") and any(k in n for k in keys)]
    except OSError:
        pass
    return out


def wait_detail(now=None, day=None, base=None):
    """窗口都用完了、录音还是没转写完：写进提醒的真实原因（转写额度的事、还有录音没从手机拉完、手机多久没拉到录音）。"""
    now = now or dt.datetime.now()
    parts = ["这不是整理本身出错，是在等录音转写"]
    pulling = pulling_names(day, base) if day else []
    if pulling:
        parts.append(f"有 {len(pulling)} 个录音还没从手机拉完（{'、'.join(os.path.basename(x) for x in pulling[:3])}{' 等' if len(pulling) > 3 else ''}），手机连上后下一次拉取会补")
    lim = asr_limit.read()
    if lim:
        parts.append(asr_limit.describe(lim) + "，恢复后会自动接着转")
    last = RU.last_phone_pull()
    if last is None:
        parts.append("没读到手机最后一次拉取录音的时刻")
    else:
        t = dt.datetime.fromtimestamp(last)
        gap = now - t
        parts.append(f"手机最后一次成功拉到录音是 {t:%m-%d %H:%M}（已 {fmt_gap(gap)}）" + ("，手机多半不在线或不在 Wi-Fi 范围内，连上后会自动拉" if gap > dt.timedelta(hours=2) else ""))
    return "；".join(parts)


def wait_until(hm, sleep=None, clock=None):
    """睡到今天的 hm（HH:MM）。每次最多睡 60 秒再看钟（电脑休眠醒来后按真实时间接着算，不会睡过头）。"""
    sleep, clock = sleep or time.sleep, clock or dt.datetime.now
    h, m = (int(x) for x in hm.split(":"))
    while True:
        n = clock()
        target = n.replace(hour=h, minute=m, second=0, microsecond=0)
        if n >= target:
            return
        sleep(min(60, (target - n).total_seconds()))


def _once(a, mode, day, tl_root, log_path, commands, locked, runner, alerter, disk_ok, now):
    """判断一次、该重跑就重跑一次。返回 DONE / RUNNING / DEFERRED / FAILED。"""
    RU.log(f"[重跑] ===== 检查 {mode} 整理 {day} 发布了没有{'（只判断，不重跑）' if a.dry_run else ''} =====")
    action, why = decide(mode, day, tl_root, (not prconfig.disk_problem(RU.DISK)) if disk_ok is None else disk_ok,
                         list_commands() if commands is None else commands,
                         lock_busy(mode) if locked is None else locked)
    RU.log(f"[重跑] {action}：{why}")
    if action == "skip_running":
        return RUNNING
    if action != "retry":
        return DONE
    if a.dry_run:
        RU.log(f"[重跑] 试运行：会执行 run_understand.py --mode {mode} --day {day} --retry，成功或失败都发通知")
        return DONE
    offset = os.path.getsize(log_path)
    t_retry = time.time()
    try:
        rc, how = (runner or (lambda m, d: run_retry(m, d, py=a.py, tl_root=tl_root)))(mode, day)
    except Exception as e:  # noqa: BLE001  重跑本身出岔子也要告诉本人
        rc, how = 1, f"重跑脚本出错：{type(e).__name__}: {e}"
    if rc == RU.BUSY_RC:      # 抢锁撞上了：别的整理刚好起来，它自己会收尾，不发提醒
        RU.log("[重跑] run_understand 说另一个整理正在跑（锁被占用），这次不算重跑，不发提醒")
        return RUNNING
    published = os.path.exists(os.path.join(tl_root, "理解", day, f"07_published_{mode}.json"))
    if rc == 0 and published:
        RU.log(f"[重跑] 成功：{day} {mode} 已发布")
        alerter(messages(mode, day, True, log_path=log_path, now=now, missing=published_missing(tl_root, day, mode)), f"understand-retry-ok-{mode}-{day}")
        return DONE
    reason = RU.stop_reason(day, tl_root, since=t_retry) or failure_reason(log_path, offset) or (how if rc else "跑完了但没写发布标记")      # 优先用 understand.py 写的停下原因（一句人话）
    if RU.stop_waiting(day, tl_root, since=t_retry) == "transcribe":      # 在等录音转写：预期内的等待，不是故障
        if RU.retry_times_left(mode, now):
            RU.log(f"[重跑] ⏳ 预期内的等待，不发提醒：{reason}。{RU.retry_note(mode, now)}")
            return DEFERRED
        reason += "；" + wait_detail(now, day)          # 最后一个窗口也不行：提醒，写清真正的原因
    RU.log(f"[重跑] 失败：{reason}")
    alerter(messages(mode, day, False, reason, log_path, now=now), f"understand-retry-fail-{mode}-{day}")
    return FAILED


def main(argv=None, commands=None, locked=None, runner=None, alerter=None, disk_ok=None, now=None, sleep=None):
    ap = argparse.ArgumentParser(description="该次整理没发布就自动重跑一次")
    ap.add_argument("--mode", choices=["night", "noon"], required=True)
    ap.add_argument("--day", help="日期（不给：night=昨天，noon=今天）")
    ap.add_argument("--dry-run", action="store_true", help="只判断，不重跑、不发通知")
    ap.add_argument("--persist", action="store_true", help="保底用：不退出，照 schedule.retry 的后续时刻（比如 15:17、15:47）到点再看一次，直到发布、不用重跑或窗口用完")
    ap.add_argument("--tl-root", help="测试用：把时间线目录换成这个")
    ap.add_argument("--log-dir", help="测试用：日志和锁文件放这个目录，不碰正式的 state_dir")
    ap.add_argument("--py", help="测试用：重跑时用这个命令代替 python（比如 /bin/echo，看命令行对不对）")
    ap.add_argument("--no-alert", action="store_true", help="测试用：不发通知，只写日志")
    a = ap.parse_args(argv)
    if a.log_dir:
        RU.LOG_DIR = a.log_dir
    mode = a.mode
    day = a.day or target_day(mode)
    tl_root = a.tl_root or RU.TL_ROOT
    os.makedirs(RU.LOG_DIR, exist_ok=True)
    # 只判断（--dry-run）写 understand_<mode>.dryrun.log，跟 run_understand 的试运行一样，不往正式日志里追加（10-17 验收）
    log_path = os.path.join(RU.LOG_DIR, f"understand_{mode}.dryrun.log" if a.dry_run else f"understand_{mode}.log")
    if RU._logf is None:
        RU._logf = open(log_path, "a", encoding="utf-8")
    RU.LOG_PATH = log_path
    alerter = alerter or ((lambda text, key: RU.log(f"[重跑] （--no-alert，没发通知）{key}：{text}") or True) if a.no_alert else RU.alert)
    args = (a, mode, day, tl_root, log_path, commands, locked, runner, alerter, disk_ok)
    status = _once(*args, now)
    if a.persist and not a.dry_run and status in (RUNNING, DEFERRED, FAILED):
        # 后面还有窗口：不退出，到点再看一次（保底 14:47 / 04:37 只起这一个进程）。测试给了 now 就不真睡，按后面的时刻依次当成「现在」
        for slot in RU.retry_times_left(mode, now):
            if now is None:
                wait_until(slot, sleep)
            status = _once(*args, None if now is None else dt.datetime.combine(now.date(), dt.time.fromisoformat(slot)))
            if status == DONE:
                break
    return 1 if status == FAILED else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except BaseException as e:  # noqa: BLE001  脚本自己崩了也要让本人知道
        try:
            RU.alert(f"【个人记录整理】自动重跑脚本崩了：{type(e).__name__}: {str(e)[:200]}（skel/retry_unpublished.py）", "understand-retry-crash")
        finally:
            sys.exit(1)
