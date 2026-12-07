#!/usr/bin/env python3
"""test_retry：自动重跑（skel/retry_unpublished.py）、run_understand.py 的锁和失败文案、开跑前看微信线电脑线交齐没有（wait_for_lines）的离线测试。
全部在临时目录里：时间线、日志目录、线目录都换成临时的；不真触发重跑、不发飞书（alert、run 都换成记录用的假函数）、不动 launchd。

  cd scripts && python3 skel/test_retry.py
"""
import os as _os
_os.environ["PR__OWNER__NAME"] = "林知"          # 测试用的虚构主人，不依赖这台机器上的配置
import tempfile as _tf0
_os.environ.setdefault("PR__PATHS__DATA_ROOT", _tf0.mkdtemp(prefix="dpfull-test-data-"))      # 数据目录用临时的（直接跑这个测试时别在 ~ 下建目录）
import datetime as dt
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
sys.path.insert(0, SCRIPTS)
sys.path.insert(0, HERE)
TMP = tempfile.mkdtemp(prefix="test_retry_")
os.environ["SKEL_LEDGER"] = os.path.join(TMP, "_ledger.json")

import run_understand as RU  # noqa: E402
import retry_unpublished as RT  # noqa: E402

FAILS = []


def check(name, ok, detail=""):
    print(("通过 " if ok else "失败 ") + name + (f"  {detail}" if detail and not ok else ""))
    if not ok:
        FAILS.append(name)


RU.LOG_DIR = os.path.join(TMP, "state")
os.makedirs(RU.LOG_DIR, exist_ok=True)
TLR = os.path.join(TMP, "tl")
RU.TL_ROOT = TLR
DAY = "2026-10-16"
LOG = os.path.join(RU.LOG_DIR, "understand_night.log")


def put_marker(day, mode):
    p = os.path.join(TLR, "理解", day, f"07_published_{mode}.json")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    open(p, "w").write("{}")
    return p


def drop_marker(day, mode):
    p = os.path.join(TLR, "理解", day, f"07_published_{mode}.json")
    if os.path.exists(p):
        os.remove(p)


class Rec:
    def __init__(self, rc=0, write_marker=None, log_line=None, stop_why=None, stop_wait=False):
        self.calls, self.rc, self.write_marker, self.log_line, self.stop_why, self.stop_wait = [], rc, write_marker, log_line, stop_why, stop_wait

    def __call__(self, mode, day):
        self.calls.append((mode, day))
        if self.stop_why:          # understand.py 停下时写的 05_degraded.json（重跑期间写的才算这次的）
            p = os.path.join(TLR, "理解", day, "05_degraded.json")
            os.makedirs(os.path.dirname(p), exist_ok=True)
            json.dump({"stop": dict({"step": "block", "why": self.stop_why}, **({"premise": True, "wait": "transcribe"} if self.stop_wait else {}))}, open(p, "w", encoding="utf-8"), ensure_ascii=False)
        if self.log_line:
            RU.log(self.log_line)
        if self.write_marker:
            put_marker(day, mode)
        return self.rc, f"退出码 {self.rc}"


class Alerts:
    def __init__(self):
        self.sent = []

    def __call__(self, text, key):
        self.sent.append((text, key))
        return True


def run_main(argv, commands=None, locked=False, runner=None, disk_ok=True, now=None):
    al = Alerts()
    runner = runner or Rec()
    RU._logf = None
    rc = RT.main(argv, commands=[] if commands is None else commands, locked=locked, runner=runner, alerter=al, disk_ok=disk_ok, now=now)
    return rc, runner, al


PS_RUN = [(501, "/Users/linzhi/.local/bin/python3.13 /Users/linzhi/rizhi/scripts/run_understand.py --mode night"),
          (502, "/usr/bin/python3 -u /Users/linzhi/rizhi/scripts/understand.py 2026-10-16 --mode night"),
          (503, "python3 skel/publish.py 2026-10-16 --mode night"),
          (504, "python3 understand.py 2026-10-16 --publish")]
PS_QUIET = [(1, "/sbin/launchd"), (600, "vim /Users/linzhi/rizhi/scripts/run_understand.py"),
            (601, "tail -f /Users/linzhi/.local/state/phone-lab/understand_night.log"),
            (602, "/Users/linzhi/.local/bin/python3.13 /Users/linzhi/rizhi/scripts/skel/retry_unpublished.py --mode night"),
            (603, "/Users/linzhi/.local/bin/python3.13 /Users/linzhi/rizhi/scripts/daily_publish.py"),
            (604, "/Users/linzhi/.local/bin/python3.13 -m py_compile understand.py"),
            (605, "claude -p 整理 run_understand.py 的失败")]

# ---------------------------------------------------------------- 日期
today = dt.date(2026, 10, 17)
check("目标日期：night = 昨天，noon = 今天", RT.target_day("night", today) == "2026-10-16" and RT.target_day("noon", today) == "2026-10-17")

# ---------------------------------------------------------------- 在跑的进程识别
check("在跑：run_understand、understand、skel/publish 的 python 进程都认得（含相对路径）", RT.running_pids(PS_RUN, me=set()) == [501, 502, 503, 504], str(RT.running_pids(PS_RUN, me=set())))
check("在跑：vim/tail/重跑脚本自己/daily_publish/py_compile/claude 命令里带文件名都不算", RT.running_pids(PS_QUIET, me=set()) == [], str(RT.running_pids(PS_QUIET, me=set())))
check("在跑：自己的进程号不算", RT.running_pids(PS_RUN, me={501, 502}) == [503, 504])

# ---------------------------------------------------------------- 判断
check("判断：硬盘没插 → skip_disk", RT.decide("night", DAY, TLR, False, [], False)[0] == "skip_disk")
drop_marker(DAY, "night")
check("判断：没发布、没在跑 → retry", RT.decide("night", DAY, TLR, True, PS_QUIET, False)[0] == "retry")
check("判断：没发布、有进程在跑 → skip_running", RT.decide("night", DAY, TLR, True, PS_RUN, False)[0] == "skip_running")
check("判断：没发布、锁被占着 → skip_running", RT.decide("night", DAY, TLR, True, [], True)[0] == "skip_running")
put_marker(DAY, "night")
check("判断：已发布 → skip_published（即使有进程在跑也先看发布）", RT.decide("night", DAY, TLR, True, PS_RUN, False)[0] == "skip_published")
check("判断：night 的标记不算 noon 的", (drop_marker(DAY, "noon") or True) and RT.decide("noon", DAY, TLR, True, [], False)[0] == "retry")
drop_marker(DAY, "night")

# ---------------------------------------------------------------- main：已发布 → 不跑
put_marker(DAY, "night")
rc, rn, al = run_main(["--mode", "night", "--day", DAY])
check("main：已发布 → 不重跑、不发飞书、退出 0", rc == 0 and rn.calls == [] and al.sent == [])
drop_marker(DAY, "night")

# ---------------------------------------------------------------- main：未发布 → 重跑，成功
N = lambda h, m: dt.datetime(2026, 10, 17, h, m)
rn = Rec(rc=0, write_marker=True)
rc, rn, al = run_main(["--mode", "night", "--day", DAY], runner=rn, now=N(4, 40))
check("main：未发布 → 调用了一次重跑，参数是 (night, 日期)", rn.calls == [("night", DAY)], str(rn.calls))
check("main：重跑成功 → 发一条飞书，带 key understand-retry-ok-night-日期", rc == 0 and len(al.sent) == 1 and "发布成功" in al.sent[0][0] and al.sent[0][1] == f"understand-retry-ok-night-{DAY}", str(al.sent))
check("main：成功文案说清是 04:37 的自动重跑", "04:37" in al.sent[0][0] and "凌晨整理" in al.sent[0][0], al.sent[0][0])
drop_marker(DAY, "night")
rc, rn, al = run_main(["--mode", "night", "--day", DAY], runner=Rec(rc=0, write_marker=True), now=N(5, 41))
check("main：第二次（05:37 起）重跑成功 → 文案写 05:37", "05:37" in al.sent[0][0] and "04:37" not in al.sent[0][0], al.sent[0][0])
drop_marker(DAY, "night")
put_marker(DAY, "night")
open(os.path.join(TLR, "理解", DAY, "07_published_night.json"), "w").write(json.dumps({"missing_blocks": [{"start": "14:00", "end": "15:10", "why": "模型连续 2 次超时"}]}))
al2 = Alerts()
RT.main(["--mode", "night", "--day", DAY, "--no-alert"], commands=[], locked=False, runner=Rec(rc=0), alerter=al2, disk_ok=True, now=N(4, 40))      # 已发布 → 跳过，不发
check("main：已发布（哪怕是降级发布）→ 后面几次重跑都不动、不发飞书", al2.sent == [])
check("文案：重跑成功但那次是降级发布 → 说有几段没理解到", "有 1 段时间没理解到" in RT.messages("night", DAY, True, now=N(4, 40), missing=RT.published_missing(TLR, DAY, "night")),
      RT.messages("night", DAY, True, now=N(4, 40), missing=RT.published_missing(TLR, DAY, "night")))
check("published_missing：读不出、没有字段都是 0", RT.published_missing(TLR, "2099-01-01", "night") == 0)
drop_marker(DAY, "night")

# ---------------------------------------------------------------- 重跑失败：原因取日志里的 ✗✗
rn = Rec(rc=1, log_line=f"✗✗ {DAY} 昨天整理 失败，理解（understand.py）：退出码 1；停下的原因：13 块里 8 块没理解成功（超过一半）")
rc, rn, al = run_main(["--mode", "night", "--day", DAY], runner=rn, now=N(4, 50))
check("main：重跑失败 → 发一条飞书，key understand-retry-fail-night-日期，退出 1", rc == 1 and len(al.sent) == 1 and al.sent[0][1] == f"understand-retry-fail-night-{DAY}", str(al.sent))
check("main：第一次重跑（04:37）失败 → 文案带日志里的失败原因（含停下的原因），说下一次 05:37 还会自动重跑、之后还有 06:37",
      "停下的原因：13 块里 8 块没理解成功" in al.sent[0][0] and "04:37 自动重跑也没成功" in al.sent[0][0] and "05:37 会自动重跑（之后还有 06:37" in al.sent[0][0], al.sent[0][0])
rn = Rec(rc=1, log_line=f"✗✗ {DAY} 昨天整理 失败，理解（understand.py）：退出码 1；停下的原因：旧的日志原因", stop_why="13 块里 8 块没理解成功（超过一半，模型连续 2 次超时），剩下的内容不到一半，做出来会漏掉大半天，没有意义")
rc, rn, al = run_main(["--mode", "night", "--day", DAY], runner=rn, now=N(4, 50))
check("main：重跑失败时优先用 05_degraded.json 里这次写的停下原因（一句人话），不用日志里的退出码行", "13 块里 8 块没理解成功（超过一半" in al.sent[0][0] and "退出码" not in al.sent[0][0] and "旧的日志原因" not in al.sent[0][0], al.sent[0][0])
os.utime(os.path.join(TLR, "理解", DAY, "05_degraded.json"), (1, 1))        # 变成「重跑之前写的旧文件」
rn = Rec(rc=1, log_line=f"✗✗ {DAY} 昨天整理 失败，理解（understand.py）：退出码 1")
rc, rn, al = run_main(["--mode", "night", "--day", DAY], runner=rn, now=N(4, 50))
check("main：05_degraded.json 是重跑之前写的（这次 understand 没跑起来）→ 旧的停下原因不算，退回日志里的失败行", "13 块里 8 块" not in al.sent[0][0] and "退出码 1" in al.sent[0][0], al.sent[0][0])
os.remove(os.path.join(TLR, "理解", DAY, "05_degraded.json"))
rn = Rec(rc=1, log_line=f"✗✗ {DAY} 昨天整理 失败，理解（understand.py）：退出码 1")
rc, rn, al = run_main(["--mode", "night", "--day", DAY], runner=rn, now=N(6, 50))
check("main：最后一次（06:37）失败 → 文案说这是最后一次、需要手动看，不再许诺别的时刻", "06:37 自动重跑也没成功" in al.sent[0][0] and "最后一次自动重跑" in al.sent[0][0] and "需要手动看" in al.sent[0][0] and "会自动重跑（" not in al.sent[0][0], al.sent[0][0])

# ---------------------------------------------------------------- 重跑退出 0 但没发布标记 → 也算失败
rn = Rec(rc=0)
rc, rn, al = run_main(["--mode", "night", "--day", DAY], runner=rn)
check("main：退出 0 但没写发布标记 → 按失败发提醒", rc == 1 and len(al.sent) == 1 and "没成功" in al.sent[0][0] and "没写发布标记" in al.sent[0][0], str(al.sent))

# ---------------------------------------------------------------- 在跑 / 锁 / 硬盘 / 试运行 / 抢锁撞上
rn = Rec(rc=0, write_marker=True)
rc, rn, al = run_main(["--mode", "night", "--day", DAY], commands=PS_RUN, runner=rn)
check("main：有整理在跑 → 跳过，不重跑、不发提醒", rc == 0 and rn.calls == [] and al.sent == [])
drop_marker(DAY, "night")
rc, rn, al = run_main(["--mode", "night", "--day", DAY], locked=True, runner=Rec(rc=0, write_marker=True))
check("main：锁被占着 → 跳过，不重跑、不发提醒", rc == 0 and rn.calls == [] and al.sent == [])
rc, rn, al = run_main(["--mode", "night", "--day", DAY], disk_ok=False, runner=Rec())
check("main：硬盘没插 → 不重跑、不发提醒", rc == 0 and rn.calls == [] and al.sent == [])
rc, rn, al = run_main(["--mode", "night", "--day", DAY, "--dry-run"], runner=Rec(rc=0, write_marker=True))
check("main：--dry-run 判断出该重跑也不真跑、不发飞书", rc == 0 and rn.calls == [] and al.sent == [] and not os.path.exists(os.path.join(TLR, "理解", DAY, "07_published_night.json")))
rc, rn, al = run_main(["--mode", "night", "--day", DAY], runner=Rec(rc=RU.BUSY_RC))
check("main：重跑时撞上别的整理（退出码 3）→ 不算重跑、不发提醒", rc == 0 and len(rn.calls) == 1 and al.sent == [])
rc, rn, al = run_main(["--mode", "noon", "--day", "2026-10-17"], runner=Rec(rc=0, write_marker=True), now=N(14, 50))
check("main：noon 的标记看 07_published_noon.json、文案是 14:47 的上午整理", rc == 0 and rn.calls == [("noon", "2026-10-17")] and "14:47" in al.sent[0][0] and "上午整理" in al.sent[0][0] and al.sent[0][1].startswith("understand-retry-ok-noon-"), str(al.sent))

# ---------------------------------------------------------------- 真实的 flock 锁
d_lock = os.path.join(TMP, "lock")
f1 = RU.acquire_lock("night", d_lock)
f2 = RU.acquire_lock("night", d_lock)
check("锁：第一个拿到，同 mode 第二个拿不到", f1 is not None and f2 is None)
check("锁：别的 mode 互不影响", (RU.acquire_lock("noon", d_lock) is not None))
check("锁：lock_busy 探测到被占", RT.lock_busy("night", d_lock) is True)
f1.close()
check("锁：释放后可以再拿，探测也不再占着", RT.lock_busy("night", d_lock) is False and (RU.acquire_lock("night", d_lock) is not None))

# ---------------------------------------------------------------- 用假命令验证 run_retry 真的会按参数调用 run_understand.py --retry
RU._logf = open(LOG, "a", encoding="utf-8")
before = os.path.getsize(LOG)
FAKE_PY = "/bin/echo"
if os.name == "nt":          # Windows 没有 /bin/echo：用一个只回显参数的 .cmd 代替
    FAKE_PY = os.path.join(TMP, "echo.cmd")
    open(FAKE_PY, "w").write("@echo %*\r\n")
rc, how = RT.run_retry("night", DAY, py=FAKE_PY, timeout=30)
RU._logf.flush()
tail = open(LOG, "rb").read()[before:].decode("utf-8", "ignore")
check("run_retry：命令是 <python> run_understand.py --mode night --day 日期 --retry", rc == 0 and f"run_understand.py --mode night --day {DAY} --retry" in tail, tail[-300:])
rc, how = RT.run_retry("night", DAY, py="/nonexistent/python", timeout=30)
check("run_retry：起不来返回 127 不抛异常", rc == 127, how)
RU._logf = None

# ---------------------------------------------------------------- failure_reason
lp = os.path.join(TMP, "x.log")
open(lp, "w", encoding="utf-8").write("旧的 ✗✗ 别的失败，旧原因\n")
off = os.path.getsize(lp)
open(lp, "a", encoding="utf-8").write("2026-10-17 04:40:00 ✗✗ 2026-10-16 昨天整理 失败，理解（understand.py）：退出码 1\n")
check("failure_reason：只取重跑之后的那条", RT.failure_reason(lp, off) == "理解（understand.py）：退出码 1", RT.failure_reason(lp, off))
check("failure_reason：没有 ✗✗ 返回空", RT.failure_reason(lp, os.path.getsize(lp)) == "")

# ---------------------------------------------------------------- 失败文案：重跑时刻
n = lambda h, m: dt.datetime(2026, 10, 17, h, m)
check("重跑时刻：night 04:37、05:37、06:37，noon 14:47、15:17、15:47", RU.RETRY_AT == {"night": ["04:37", "05:37", "06:37"], "noon": ["14:47", "15:17", "15:47"]}, str(RU.RETRY_AT))
check("文案：night 03:00 失败 → 04:37 会自动重跑，之后还有 05:37、06:37", RU.retry_note("night", n(3, 0)) == "04:37 会自动重跑（之后还有 05:37、06:37，最多再试 3 次）", RU.retry_note("night", n(3, 0)))
check("文案：night 05:10 失败（已过 04:37）→ 下一次 05:37，之后还有 06:37", RU.retry_note("night", n(5, 10)) == "05:37 会自动重跑（之后还有 06:37，最多再试 2 次）", RU.retry_note("night", n(5, 10)))
check("文案：night 06:10 失败 → 06:37 是最后一次", RU.retry_note("night", n(6, 10)) == "06:37 会自动重跑（这是最后一次）")
check("文案：night 07:00 失败（都过了）→ 不许诺自动重跑，需要手动重跑", "不会再自动重跑" in RU.retry_note("night", n(7, 0)) and "04:37、05:37、06:37" in RU.retry_note("night", n(7, 0)) and "会自动重跑（" not in RU.retry_note("night", n(7, 0)))
check("文案：noon 13:40 失败 → 14:47 会自动重跑，之后还有 15:17、15:47", RU.retry_note("noon", n(13, 40)) == "14:47 会自动重跑（之后还有 15:17、15:47，最多再试 3 次）", RU.retry_note("noon", n(13, 40)))
check("文案：noon 15:00 失败 → 下一次 15:17", RU.retry_note("noon", n(15, 0)).startswith("15:17 会自动重跑"))
check("文案：noon 16:00 失败 → 都过了", "不会再自动重跑" in RU.retry_note("noon", n(16, 0)))
check("文案：手动指定了别的日期 → 不许诺自动重跑", "手动指定" in RU.retry_note("night", n(3, 0), day="2026-10-10") and "会自动重跑（" not in RU.retry_note("night", n(3, 0), day="2026-10-10"))
check("文案：指定的日期就是默认日期 → 照常", RU.retry_note("night", n(3, 0), day="2026-10-16") == RU.retry_note("night", n(3, 0)) and RU.retry_note("noon", n(13, 40), day="2026-10-17") == RU.retry_note("noon", n(13, 40)))
check("retry_slot：04:40 → 04:37，05:41 → 05:37，06:59 → 06:37，03:00（还没到）→ 04:37；noon 15:20 → 15:17", [RU.retry_slot("night", n(4, 40)), RU.retry_slot("night", n(5, 41)), RU.retry_slot("night", n(6, 59)), RU.retry_slot("night", n(3, 0)),
      RU.retry_slot("noon", n(15, 20))] == ["04:37", "05:37", "06:37", "04:37", "15:17"])
src = open(os.path.join(SCRIPTS, "run_understand.py"), encoding="utf-8").read()
check("run_understand：不再有「早上 08:37 会手动重跑」", "08:37 会手动重跑" not in src.split('"""', 2)[2])


# ---------------------------------------------------------------- run_understand.main 的失败提醒、--retry、锁
RAN = []         # drive_main 里每一步实际要跑的 (步骤名, 命令)


def drive_main(argv, understand_rc=1, pre=None, on_understand=None, audio_rc=0):
    """跑 RU.main，让 understand 步骤返回 understand_rc，其余步骤全跳过；返回 (退出码, 发出的提醒, 执行过的步骤名, publish 命令)。"""
    sent, steps, pubs = [], [], []
    old = dict(run=RU.run, alert=RU.alert, ismount=os.path.ismount, argv=sys.argv, wait=RU.wait_for_lines, idle=RU.wait_idle, configured=RU.devices.configured)
    RU.wait_idle, RU.devices.configured = (lambda *a, **k: None), (lambda: True)

    def fake_run(name, cmd, env=None, timeout=None):
        steps.append(name)
        RAN.append((name, list(cmd)))
        if name == "understand" and on_understand:
            on_understand()
        if name == "publish":
            pubs.append(cmd)
        if name == "audio":
            return audio_rc, f"退出码 {audio_rc}"
        return (understand_rc, f"退出码 {understand_rc}") if name == "understand" else (0, "退出码 0")

    RU.run, RU.alert = fake_run, (lambda text, key: sent.append((text, key)) or True)
    os.path.ismount = lambda p: True
    sys.argv = ["run_understand.py"] + argv
    RU._logf = None
    try:
        if pre:
            pre()
        rc = RU.main()
    finally:
        RU.run, RU.alert, os.path.ismount, sys.argv = old["run"], old["alert"], old["ismount"], old["argv"]
        RU.wait_idle, RU.devices.configured = old["idle"], old["configured"]
        if RU._logf:
            RU._logf.close()
            RU._logf = None
    return rc, sent, steps, pubs


SKIP = "glasses,pull,audio,lines,events,learn,dispatch,weekly"
rc, sent, steps, _ = drive_main(["--mode", "night", "--day", DAY, "--skip", SKIP])
check("run_understand：night 理解失败 → 退出 1、发一条提醒、不发布", rc == 1 and len(sent) == 1 and "publish" not in steps and sent[0][1].startswith("understand-fail-night-"), str((rc, sent, steps)))
check("run_understand：失败提醒里是自动重跑的实际情况，不再写 08:37 手动重跑", "08:37" not in sent[0][0] and "自动重跑" in sent[0][0], sent[0][0])
rc, sent, steps, _ = drive_main(["--mode", "noon", "--day", DAY, "--skip", SKIP])
check("run_understand：noon 失败文案也说自动重跑", rc == 1 and len(sent) == 1 and "自动重跑" in sent[0][0] and ("14:47" in sent[0][0]), str(sent))
rc, sent, steps, _ = drive_main(["--mode", "night", "--day", DAY, "--skip", SKIP, "--retry"])
check("run_understand --retry：失败不自己发提醒（由重跑脚本统一发），退出 1", rc == 1 and sent == [], str(sent))
rc, sent, steps, _ = drive_main(["--mode", "night", "--day", DAY, "--skip", SKIP], understand_rc=0)
check("run_understand：理解成功 → 走发布、没提醒、退出 0", rc == 0 and "publish" in steps and sent == [])
held = RU.acquire_lock("night")
rc, sent, steps, _ = drive_main(["--mode", "night", "--day", DAY, "--skip", SKIP])
check("run_understand：同 mode 已有一个在跑（锁被占）→ 退出码 3、什么步骤都不跑、不发提醒", rc == RU.BUSY_RC and steps == [] and sent == [], str((rc, steps, sent)))
rc, sent, steps, _ = drive_main(["--mode", "night", "--day", DAY, "--skip", SKIP, "--dry-run"])
check("run_understand --dry-run：不拿锁（锁被占时试运行照样能跑），失败也不发提醒", rc == 1 and sent == [] and "understand" in steps, str((rc, steps, sent)))
held.close()

# ---------------------------------------------------------------- 试运行的隔离（2026-10-17 验收：dry-run 日志夹进正式日志；learn.py --collect --dry-run 还会往正式 answers.jsonl 追加）
SKIP_L = "glasses,pull,audio,lines,events,dispatch,weekly"          # 不跳 learn
old_feat = os.environ.get("SKEL_FEATURES")
log_formal, log_dry = os.path.join(RU.LOG_DIR, "understand_noon.log"), os.path.join(RU.LOG_DIR, "understand_noon.dryrun.log")
drop_marker(DAY, "noon")
formal_before = open(log_formal, "rb").read() if os.path.exists(log_formal) else b""
if os.path.exists(log_dry):
    os.remove(log_dry)
del RAN[:]
rc, sent, steps, _ = drive_main(["--mode", "noon", "--day", DAY, "--skip", SKIP_L, "--dry-run", "--features", "learn"], understand_rc=0)
check("run_understand --dry-run：不跑 learn（学反馈会往 answers.jsonl、_learn/runs.jsonl 追加），理解、发布照跑", rc == 0 and "learn" not in steps and "understand" in steps and "publish" in steps, str(steps))
dry_txt = open(log_dry, encoding="utf-8").read() if os.path.exists(log_dry) else ""
check("run_understand --dry-run：日志写 understand_noon.dryrun.log，里面有「试运行不学反馈」，也有开始和完成两行", "试运行不学反馈" in dry_txt and "（试运行）" in dry_txt and "完成 noon 整理" in dry_txt, dry_txt[:200])
check("run_understand --dry-run：正式的 understand_noon.log 一个字节没追加", (open(log_formal, "rb").read() if os.path.exists(log_formal) else b"") == formal_before)
check("run_understand --dry-run：LOG_PATH 指向 .dryrun.log", RU.LOG_PATH == log_dry, RU.LOG_PATH)
del RAN[:]
rc, sent, steps, _ = drive_main(["--mode", "noon", "--day", DAY, "--skip", SKIP_L, "--features", "learn"], understand_rc=0)
learn_cmds = [c for n, c in RAN if n == "learn"]
formal_after = open(log_formal, "rb").read() if os.path.exists(log_formal) else b""
check("对照：正式跑（不带 --dry-run）照常跑 learn，命令是 learn.py --collect，不带 --dry-run", rc == 0 and len(learn_cmds) == 1 and learn_cmds[0][-1] == "--collect" and "--dry-run" not in learn_cmds[0], str(learn_cmds))
check("对照：正式跑的日志写进 understand_noon.log（追加），不写 .dryrun.log", len(formal_after) > len(formal_before) and formal_after.startswith(formal_before) and "完成 noon 整理" in formal_after[len(formal_before):].decode("utf-8")
      and RU.LOG_PATH == log_formal and "试运行不学反馈" not in formal_after.decode("utf-8"), RU.LOG_PATH)
drop_marker(DAY, "noon")
if old_feat is None:
    os.environ.pop("SKEL_FEATURES", None)
else:
    os.environ["SKEL_FEATURES"] = old_feat
put_marker(DAY, "night")
rc, sent, steps, _ = drive_main(["--mode", "night", "--day", DAY, "--skip", SKIP])
check("run_understand：已发布 → 直接退出 0，不跑步骤", rc == 0 and steps == [] and sent == [])
drop_marker(DAY, "night")

# ---------------------------------------------------------------- 停下的原因进飞书（understand.py 写在 05_degraded.json 的 stop）+ 下一次重跑几点
def put_stop(day, why):
    p = os.path.join(TLR, "理解", day, "05_degraded.json")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    json.dump({"day": day, "mode": "night", "stop": {"step": "block", "why": why} if why else None}, open(p, "w", encoding="utf-8"), ensure_ascii=False)


REASON = "13 块里 8 块没理解成功（超过一半，模型连续 2 次超时），剩下的内容不到一半，做出来会漏掉大半天，没有意义"
old_now = RU._now
RU._now = lambda: dt.datetime(2026, 10, 17, 2, 30)
rc, sent, steps, _ = drive_main(["--mode", "night", "--day", DAY, "--skip", SKIP], on_understand=lambda: put_stop(DAY, REASON))
check("停下的飞书：说清为什么停（块过半失败的那句原因）、没发布、后面步骤没跑", rc == 1 and len(sent) == 1 and REASON in sent[0][0] and "没发布" in sent[0][0] and "后面的步骤没跑" in sent[0][0] and "publish" not in steps, str(sent))
check("停下的飞书：说下一次自动重跑几点（04:37），还有 05:37、06:37", "04:37 会自动重跑（之后还有 05:37、06:37" in sent[0][0], sent[0][0])
check("停下的飞书：标题是「凌晨整理停下了」，key understand-fail-night-日期", sent[0][0].startswith(f"【个人记录整理】{DAY} 凌晨整理停下了") and sent[0][1] == f"understand-fail-night-{DAY}", sent[0][0][:60])
print("   （飞书文案）" + sent[0][0])
RU._now = lambda: dt.datetime(2026, 10, 17, 6, 10)
rc, sent, steps, _ = drive_main(["--mode", "night", "--day", DAY, "--skip", SKIP], on_understand=lambda: put_stop(DAY, REASON))
check("停下的飞书：06:10 停的 → 说 06:37 是最后一次", "06:37 会自动重跑（这是最后一次）" in sent[0][0], sent[0][0])
RU._now = lambda: dt.datetime(2026, 10, 17, 2, 30)
rc, sent, steps, _ = drive_main(["--mode", "night", "--day", DAY, "--skip", SKIP], on_understand=lambda: put_stop(DAY, ""))
check("没有停下原因（stop 是 null，比如外壳自己的问题）：照旧只写退出码，仍说下一次几点重跑", "停下" not in sent[0][0] and "退出码 1" in sent[0][0] and "04:37 会自动重跑" in sent[0][0] and "整理失败" in sent[0][0], sent[0][0])
put_stop(DAY, REASON)
os.utime(os.path.join(TLR, "理解", DAY, "05_degraded.json"), (1, 1))
rc, sent, steps, _ = drive_main(["--mode", "night", "--day", DAY, "--skip", SKIP])
check("05_degraded.json 是这次 understand 之前写的旧文件（understand 没跑起来）→ 旧原因不算", REASON not in sent[0][0] and "退出码 1" in sent[0][0], sent[0][0])
os.remove(os.path.join(TLR, "理解", DAY, "05_degraded.json"))
rc, sent, steps, _ = drive_main(["--mode", "night", "--day", DAY, "--skip", SKIP])
check("没有 05_degraded.json 也不出错", rc == 1 and len(sent) == 1 and "停下了" not in sent[0][0])
RU._now = lambda: dt.datetime(2026, 10, 17, 13, 40)
drop_marker("2026-10-17", "noon")
rc, sent, steps, _ = drive_main(["--mode", "noon", "--day", "2026-10-17", "--skip", SKIP], on_understand=lambda: put_stop("2026-10-17", "这天没有可整理的材料：没有录音文字，定位、通知、短信通话、步数、手机使用、画面、各线摘要也都是空的"))
check("noon 停下：说 14:47 会自动重跑，之后还有 15:17、15:47；标题是上午整理", rc == 1 and "上午整理（到 13:00）停下了" in sent[0][0] and "没有可整理的材料" in sent[0][0] and "14:47 会自动重跑（之后还有 15:17、15:47" in sent[0][0], str(sent))
RU._now = old_now
check("stop_reason：读不到返回空串", RU.stop_reason("2099-01-01") == "")

# ---------------------------------------------------------------- 预期内的等待（2026-11-10）：录音还没转写成文字不是故障，不吓人
import asr_limit  # noqa: E402
asr_limit.path = lambda: os.path.join(TMP, "asr_limited.json")
WAIT_WHY = "这天有 6 个录音文件没转写成文字（rec_20261017_070013.m4a、rec_20261017_073000.m4a 等），一句录音文字都没有；照做会把「没说话」当成事实，所以不整理，等转写补上再做"


def put_wait_stop(day, mode="noon", wait=True):
    p = os.path.join(TLR, "理解", day, "05_degraded.json")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    json.dump({"day": day, "mode": mode, "stop": dict({"step": "material", "why": WAIT_WHY, "premise": True}, **({"wait": "transcribe"} if wait else {}))}, open(p, "w", encoding="utf-8"), ensure_ascii=False)


check("stop_waiting：读到 stop.wait；没写 wait、没有文件都是空串", (put_wait_stop("2026-10-17") or RU.stop_waiting("2026-10-17") == "transcribe") and (put_wait_stop("2026-10-17", wait=False) or RU.stop_waiting("2026-10-17") == "") and RU.stop_waiting("2099-01-01") == "")
check("stop_reason / stop_next / stop_waiting 共用 _read_stop：同一个文件读出同样的原因", (put_wait_stop("2026-10-17") or RU.stop_reason("2026-10-17") == WAIT_WHY))
os.remove(os.path.join(TLR, "理解", "2026-10-17", "05_degraded.json"))
DAYN = "2026-10-17"
drop_marker(DAYN, "noon")
# 第一次整理（13:20 开跑、14:21 停）：后面还有重跑窗口 → 只写日志不发提醒
RU._now = lambda: dt.datetime(2026, 10, 17, 13, 40)
rc, sent, steps, _ = drive_main(["--mode", "noon", "--day", DAYN, "--skip", SKIP], on_understand=lambda: put_wait_stop(DAYN))
check("第一次整理因为录音没转写停下、后面还有窗口 → 退出 1，但不发失败提醒（预期内的等待）", rc == 1 and sent == [] and "publish" not in steps, str((rc, sent, steps)))
log_txt = open(os.path.join(RU.LOG_DIR, "understand_noon.log"), encoding="utf-8").read()
check("预期内的等待：日志里写明「预期内的等待，不发提醒」和原因、下一次几点", "预期内的等待，不发提醒" in log_txt and "6 个录音文件没转写成文字" in log_txt and "14:47 会自动重跑" in log_txt, log_txt[-400:])
RU._now = lambda: dt.datetime(2026, 10, 17, 16, 0)
rc, sent, steps, _ = drive_main(["--mode", "noon", "--day", DAYN, "--skip", SKIP], on_understand=lambda: put_wait_stop(DAYN))
check("窗口都过了（16:00）还因为录音没转写停下 → 照常提醒，带原因", rc == 1 and len(sent) == 1 and "没转写成文字" in sent[0][0] and "不会再自动重跑" in sent[0][0], str(sent))
RU._now = lambda: dt.datetime(2026, 10, 17, 13, 40)
rc, sent, steps, _ = drive_main(["--mode", "noon", "--day", "2026-10-10", "--skip", SKIP], on_understand=lambda: put_wait_stop("2026-10-10"))
check("手动指定了别的日期（自动重跑不会看它）→ 不静默，照常提醒", rc == 1 and len(sent) == 1 and "手动指定" in sent[0][0], str(sent))
rc, sent, steps, _ = drive_main(["--mode", "noon", "--day", DAYN, "--skip", SKIP], on_understand=lambda: put_wait_stop(DAYN, wait=False))
check("停下但原因不是在等转写（没有 wait 标记）→ 照常提醒", rc == 1 and len(sent) == 1, str(sent))
RU._now = old_now

# audio_proc 限流熔断（退出码 75）：不是整理失败，只往问题里写一句
SKIP_A = "glasses,pull,lines,events,learn,dispatch,weekly"
RU._now = lambda: dt.datetime(2026, 10, 17, 13, 40)
rc, sent, steps, pubs = drive_main(["--mode", "noon", "--day", DAYN, "--skip", SKIP_A], understand_rc=0, audio_rc=75)
pub_txt = " ".join(pubs[0]) if pubs else ""
check("audio 退出码 75（转写额度暂时用尽）：整理照常往下做、发布，问题里写「转写额度暂时用尽」，不发失败提醒，也不写成「录音转写没跑完」",
      rc == 0 and "publish" in steps and sent == [] and "转写额度暂时用尽" in pub_txt and "没跑完" not in pub_txt, str((rc, sent, pub_txt[-200:])))
drop_marker(DAYN, "noon")
rc, sent, steps, pubs = drive_main(["--mode", "noon", "--day", DAYN, "--skip", SKIP_A], understand_rc=0, audio_rc=1)
check("对照：audio 别的非 0 退出码 → 还是原来的「录音转写没跑完」问题", " ".join(pubs[0]).count("录音转写没跑完") == 1 and "转写额度暂时用尽" not in " ".join(pubs[0]), str(pubs))
RU._now = old_now
drop_marker(DAYN, "noon")

# 重跑脚本：在等转写 → 静默顺延；最后一个窗口才提醒
N = lambda h, m: dt.datetime(2026, 10, 17, h, m)
rn = Rec(rc=1, stop_why=WAIT_WHY, stop_wait=True)
rc, rn, al = run_main(["--mode", "noon", "--day", DAYN], runner=rn, now=N(14, 50))
check("重跑：因为录音没转写停下、后面还有窗口（15:17、15:47）→ 退出 0、不发提醒（顺延，不耗掉这次机会）", rc == 0 and len(rn.calls) == 1 and al.sent == [], str((rc, al.sent)))
log_txt = open(os.path.join(RU.LOG_DIR, "understand_noon.log"), encoding="utf-8").read()
check("重跑：日志写「预期内的等待，不发提醒」和下一个窗口", "预期内的等待，不发提醒" in log_txt and "15:17 会自动重跑" in log_txt, log_txt[-300:])
RU.last_phone_pull = lambda: dt.datetime(2026, 10, 17, 11, 20).timestamp()
asr_limit.trip("HTTP 429 已达到 Token Plan 用量上限 (2056)", now=dt.datetime(2026, 10, 17, 9, 36))
rn = Rec(rc=1, stop_why=WAIT_WHY, stop_wait=True)
rc, rn, al = run_main(["--mode", "noon", "--day", DAYN], runner=rn, now=N(15, 50))
txt = al.sent[0][0] if al.sent else ""
check("重跑：最后一个窗口（15:47）也还没转写完 → 提醒一条，说清真正的原因：还差哪些录音、不是整理本身出错、转写额度、手机最后一次拉到录音是几点（已多久）",
      rc == 1 and len(al.sent) == 1 and "6 个录音文件没转写成文字" in txt and "这不是整理本身出错" in txt and "转写额度暂时用尽" in txt and "10-17 09:36 起" in txt
      and "手机最后一次成功拉到录音是 10-17 11:20（已 4 小时 30 分）" in txt and "手机多半不在线" in txt and "最后一次自动重跑" in txt and al.sent[0][1] == f"understand-retry-fail-noon-{DAYN}", txt)
print("   （最后窗口提醒）" + txt)
asr_limit.clear()
rc, rn, al = run_main(["--mode", "noon", "--day", DAYN], runner=Rec(rc=1, stop_why="块都失败了", stop_wait=False), now=N(14, 50))
check("重跑：不是在等转写的失败（没有 wait 标记）→ 照旧立刻提醒，带「15:17 会自动重跑」", rc == 1 and len(al.sent) == 1 and "15:17 会自动重跑" in al.sent[0][0], str(al.sent))


class Seq:
    """依次返回每个 Rec 的结果，记录总共被调用几次。"""
    def __init__(self, recs):
        self.recs, self.calls = list(recs), []

    def __call__(self, mode, day):
        self.calls.append((mode, day))
        return self.recs[min(len(self.calls), len(self.recs)) - 1](mode, day)


sq = Seq([Rec(rc=1, stop_why=WAIT_WHY, stop_wait=True)])
rc, rn, al = run_main(["--mode", "noon", "--day", DAYN, "--persist"], runner=sq, now=N(14, 50))
check("--persist：一直在等转写 → 14:50、15:17、15:47 各看一次共 3 次，前两次不提醒，最后一次提醒一条，退出 1", rc == 1 and len(sq.calls) == 3 and len(al.sent) == 1 and "最后一次自动重跑" in al.sent[0][0], str((rc, len(sq.calls), al.sent)))
drop_marker(DAYN, "noon")
sq = Seq([Rec(rc=1, stop_why=WAIT_WHY, stop_wait=True), Rec(rc=0, write_marker=True)])
rc, rn, al = run_main(["--mode", "noon", "--day", DAYN, "--persist"], runner=sq, now=N(14, 50))
check("--persist：第二个窗口（15:17）补齐了、整理发布 → 共 2 次，只发一条成功提醒（写 15:17），第三个窗口不再看，退出 0",
      rc == 0 and len(sq.calls) == 2 and len(al.sent) == 1 and "发布成功" in al.sent[0][0] and "15:17" in al.sent[0][0], str((rc, len(sq.calls), al.sent)))
drop_marker(DAYN, "noon")
sq = Seq([Rec(rc=1, stop_why="块都失败了")])
rc, rn, al = run_main(["--mode", "noon", "--day", DAYN, "--persist"], runner=sq, now=N(14, 50))
check("--persist：别的失败（不是在等转写）→ 每个窗口失败都提醒，一共 3 次，和原来三个定时窗口一样", rc == 1 and len(sq.calls) == 3 and len(al.sent) == 3, str((len(sq.calls), len(al.sent))))
sq = Seq([Rec(rc=1, stop_why=WAIT_WHY, stop_wait=True)])
rc, rn, al = run_main(["--mode", "noon", "--day", DAYN], runner=sq, now=N(14, 50))
check("不加 --persist：只看一次（原样），不往后等", len(sq.calls) == 1)
sq = Seq([Rec(rc=1, stop_why=WAIT_WHY, stop_wait=True)])
rc, rn, al = run_main(["--mode", "noon", "--day", DAYN, "--persist", "--dry-run"], runner=sq, now=N(14, 50))
check("--persist --dry-run：只判断一次，不重跑", len(sq.calls) == 0 and al.sent == [])
put_marker(DAYN, "noon")
sq = Seq([Rec(rc=1)])
rc, rn, al = run_main(["--mode", "noon", "--day", DAYN, "--persist"], runner=sq, now=N(14, 50))
check("--persist：已发布 → 一次判断就退出，不等后面的窗口", len(sq.calls) == 0 and rc == 0)
drop_marker(DAYN, "noon")
sq = Seq([Rec(rc=0)])
rc, rn, al = run_main(["--mode", "noon", "--day", DAYN, "--persist"], runner=sq, commands=PS_RUN, now=N(14, 50))
check("--persist：每个窗口看到有整理在跑 → 跳过，不重跑、不提醒，也不提前退出（等后面的窗口再看）", len(sq.calls) == 0 and al.sent == [] and rc == 0)

# wait_until：每次最多睡 60 秒，按钟走，到点返回；已经过了点立刻返回
fake_now = [dt.datetime(2026, 10, 17, 14, 50, 30)]
naps = []
RT.wait_until("15:17", sleep=lambda sec: (naps.append(sec), fake_now.__setitem__(0, fake_now[0] + dt.timedelta(seconds=sec))), clock=lambda: fake_now[0])
check("wait_until：睡到 15:17（每次 ≤ 60 秒，睡的总时长 = 26 分 30 秒），到点返回", max(naps) <= 60 and abs(sum(naps) - (26 * 60 + 30)) < 1 and fake_now[0] >= dt.datetime(2026, 10, 17, 15, 17), (len(naps), sum(naps)))
naps.clear()
RT.wait_until("15:17", sleep=lambda sec: naps.append(sec), clock=lambda: dt.datetime(2026, 10, 17, 16, 0))
check("wait_until：已经过了那个点 → 不睡", naps == [])
check("fmt_gap：40 分 / 1 小时 5 分", RT.fmt_gap(dt.timedelta(minutes=40)) == "40 分" and RT.fmt_gap(dt.timedelta(minutes=65)) == "1 小时 5 分")
RU.last_phone_pull = lambda: dt.datetime(2026, 10, 17, 14, 30).timestamp()
check("wait_detail：手机 20 分钟前才拉过 → 不说手机不在线；没有熔断记号 → 不提转写额度", "手机多半不在线" not in RT.wait_detail(N(14, 50)) and "转写额度" not in RT.wait_detail(N(14, 50)), RT.wait_detail(N(14, 50)))
pb = os.path.join(TMP, "phone_pull")
for sub, name in (("app_call", "微信录音 某人_20261017110410.aac.pulling"), ("apprec", "rec_20261017_070013.m4a"), ("apprec", "rec_20261016_070013.m4a.pulling"), ("recorder", "2026年10月17日 09点05分.mp3.pulling")):
    os.makedirs(os.path.join(pb, "audio", sub), exist_ok=True)
    open(os.path.join(pb, "audio", sub, name), "w").write("x")
check("pulling_names：只认这天的 .pulling 半成品（两种文件名格式都认），已拉完的、别的日子的不算", RT.pulling_names("2026-10-17", pb) == ["app_call/微信录音 某人_20261017110410.aac.pulling", "recorder/2026年10月17日 09点05分.mp3.pulling"], str(RT.pulling_names("2026-10-17", pb)))
check("pulling_names：目录不在 → 空", RT.pulling_names("2026-10-17", os.path.join(TMP, "没有")) == [])
d_ = RT.wait_detail(N(14, 50), "2026-10-17", pb)
check("wait_detail：有录音没从手机拉完 → 提醒里点名（几个、文件名、手机连上后补）", "有 2 个录音还没从手机拉完" in d_ and "微信录音 某人_20261017110410.aac.pulling" in d_ and "下一次拉取会补" in d_, d_)
RU.last_phone_pull = lambda: None
check("wait_detail：读不到手机最后一次拉取 → 如实说读不到", "没读到手机最后一次拉取录音的时刻" in RT.wait_detail(N(14, 50)))

# ---------------------------------------------------------------- launchd plist：时刻和 RETRY_AT 一致（备份副本、本机实际装的都看）
import plistlib  # noqa: E402


def plist_times(path):
    d = plistlib.load(open(path, "rb"))
    if "StartCalendarInterval" not in d:          # 10-22 起重跑由整理会话按需调，plist 不再定时
        return None, d
    sci = d["StartCalendarInterval"]
    sci = sci if isinstance(sci, list) else [sci]
    return [f"{x['Hour']:02d}:{x['Minute']:02d}" for x in sci], d


for mode in ("night", "noon"):
    name = f"app.dailypilot.full.phone-understand-{mode}-retry.plist"
    for where, path in (("scripts/launchd 备份副本", os.path.join(SCRIPTS, "launchd", name)), ("~/Library/LaunchAgents", os.path.expanduser(f"~/Library/LaunchAgents/{name}"))):
        if os.path.exists(path):
            times, d = plist_times(path)
            check(f"plist（{where}）{mode}：不定时（会话按需调），或时刻 = RETRY_AT {RU.RETRY_AT[mode]}", times is None or times == RU.RETRY_AT[mode], str(times))
            check(f"plist（{where}）{mode}：Label、参数没变（--mode {mode}）", d["Label"] == name[:-6] and d["ProgramArguments"][-2:] == ["--mode", mode], str(d["ProgramArguments"]))

# ---------------------------------------------------------------- 开跑前看微信线、电脑线交齐没有
LR = os.path.join(TMP, "lines")


def put_line(line, day, gen_iso, summary=True, mtime=None, extra=None):
    """写一条线的覆盖/摘要。gen_iso: generated_at，只取里面的钟点当作「本机时间」，再按本机时区补上偏移
    （产品里电脑线、微信线写的就是本机偏移；测试不能写死 +08:00，不然在 UTC 的机器上 12:30 变成 04:30，全算成旧版）。
    summary 的修改时间取 mtime（默认等于 gen）；extra 并进覆盖说明（status、notes…）。"""
    if gen_iso:
        p = os.path.join(LR, line, "覆盖", f"{day}.json")
        os.makedirs(os.path.dirname(p), exist_ok=True)
        local_iso = dt.datetime.fromisoformat(gen_iso).replace(tzinfo=None).astimezone().isoformat()
        with open(p, "w", encoding="utf-8") as f:
            json.dump({"line": line, "date": day, "generated_at": local_iso, **(extra or {})}, f, ensure_ascii=False)
    if summary:
        p = os.path.join(LR, line, "摘要", f"{day}.md")
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write("摘要正文")
        t = (mtime or dt.datetime.fromisoformat(gen_iso).replace(tzinfo=None)).timestamp()
        os.utime(p, (t, t))


def reset_lines():
    import shutil
    shutil.rmtree(LR, ignore_errors=True)


class Clock:
    def __init__(self, t):
        self.t, self.sleeps = t, 0

    def now(self):
        return self.t

    def sleep(self, s):
        self.sleeps += 1
        self.t += dt.timedelta(seconds=s)
        if getattr(self, "on_sleep", None):
            self.on_sleep(self.sleeps)


D = "2026-10-17"
RU.log_lines = []

# 只等开着的线（2026-10-21 验收：只装电脑线的人每轮白等微信线 15 分钟，还在推送里写假警告）：enabled_check_lines 看配置，不看线的目录
real_enabled = RU.enabled_check_lines
real_plat = RU.portable.platform_name
RU.portable.platform_name = lambda: "macos"
try:
    for env_lines, want in (({}, ()), ({"PR__LINES__PC": "true"}, ("电脑",)), ({"PR__LINES__WECHAT": "true"}, ("微信",)), ({"PR__LINES__PC": "true", "PR__LINES__WECHAT": "true"}, ("微信", "电脑"))):
        old_env = {k: os.environ.get(k) for k in ("PR__LINES__PC", "PR__LINES__WECHAT")}
        for k in old_env:
            os.environ.pop(k, None)
        os.environ.update(env_lines)
        RU.prconfig.reload()
        got = real_enabled()
        for k, v in old_env.items():
            os.environ.pop(k, None)
            if v is not None:
                os.environ[k] = v
        RU.prconfig.reload()
        check(f"只等开着的线：配置 {env_lines or '都没开'} → {want or '谁也不等'}", got == want, str(got))
finally:
    RU.portable.platform_name = real_plat
reset_lines()
c = Clock(dt.datetime(2026, 10, 17, 13, 5))
probs = RU.wait_for_lines("noon", D, root=LR, now_fn=c.now, sleep=c.sleep, lines=())
check("没有开着的线：不等、不报缺交（即使线的目录里什么都没有）", probs == [] and c.sleeps == 0, str(probs))
c = Clock(dt.datetime(2026, 10, 17, 13, 5))
probs = RU.wait_for_lines("noon", D, root=LR, now_fn=c.now, sleep=c.sleep, lines=("电脑",), max_min=1)
check("只开电脑线：只看电脑线，缺了只报电脑线", len(probs) == 1 and probs[0].startswith("电脑线"), str(probs))

RU.enabled_check_lines = lambda: RU.CHECK_LINES          # 下面这些老用例测的是两条线都开着时的等和报
reset_lines()
put_line("微信", D, "2026-10-17T12:30:40+08:00")
put_line("电脑", D, "2026-10-17T12:28:10+08:00")
c = Clock(dt.datetime(2026, 10, 17, 13, 5))
probs = RU.wait_for_lines("noon", D, root=LR, now_fn=c.now, sleep=c.sleep)
check("交齐：noon 两条线 12:00 之后交的 → 没有问题、一次都不等", probs == [] and c.sleeps == 0, str(probs))

reset_lines()
put_line("微信", D, "2026-10-17T11:51:05+08:00")        # 旧版：11:51 的（am-pre）
put_line("电脑", D, "2026-10-17T12:28:10+08:00")
c = Clock(dt.datetime(2026, 10, 17, 13, 5))
probs = RU.wait_for_lines("noon", D, root=LR, now_fn=c.now, sleep=c.sleep)
check("没交到：微信线只有 11:51 的旧版 → 等满 15 次（每次 60 秒），然后记一条问题", c.sleeps == 15 and len(probs) == 1, f"sleeps={c.sleeps} {probs}")
check("问题文案：微信线 10-17 12 点该交的没交到，用的是 10-17 11:51 时的旧版", probs and probs[0] == "微信线 10-17 12 点该交的没交到，用的是 10-17 11:51 时的旧版", str(probs))

reset_lines()
put_line("微信", D, "2026-10-17T11:51:05+08:00")
put_line("电脑", D, "2026-10-17T12:28:10+08:00")
c = Clock(dt.datetime(2026, 10, 17, 13, 5))
c.on_sleep = lambda k: put_line("微信", D, "2026-10-17T13:08:00+08:00") if k == 3 else None
probs = RU.wait_for_lines("noon", D, root=LR, now_fn=c.now, sleep=c.sleep)
check("等到了：第 3 次等完微信线交了 → 不再等、没有问题", probs == [] and c.sleeps == 3, f"sleeps={c.sleeps} {probs}")

reset_lines()
put_line("微信", D, "2026-10-17T12:30:40+08:00")
c = Clock(dt.datetime(2026, 10, 17, 13, 5))
probs = RU.wait_for_lines("noon", D, root=LR, now_fn=c.now, sleep=c.sleep)
check("电脑线什么都没有 → 问题写「没有可用的」", len(probs) == 1 and probs[0] == "电脑线 10-17 12 点该交的没交到，没有可用的（摘要和覆盖说明都不在）", str(probs))

reset_lines()
put_line("微信", D, "2026-10-17T12:30:40+08:00")
put_line("电脑", D, "2026-10-17T12:28:10+08:00", summary=False)
c = Clock(dt.datetime(2026, 10, 17, 13, 5))
probs = RU.wait_for_lines("noon", D, root=LR, now_fn=c.now, sleep=c.sleep, max_min=2)
check("电脑线覆盖在、摘要没有 → 问题写「缺摘要」", len(probs) == 1 and "缺摘要" in probs[0] and "旧版" not in probs[0], str(probs))

reset_lines()
put_line("微信", D, "2026-10-17T12:30:40+08:00", mtime=dt.datetime(2026, 10, 17, 11, 0))      # 覆盖是新的，摘要文件是旧的
put_line("电脑", D, "2026-10-17T12:28:10+08:00")
c = Clock(dt.datetime(2026, 10, 17, 13, 5))
probs = RU.wait_for_lines("noon", D, root=LR, now_fn=c.now, sleep=c.sleep, max_min=1)
check("摘要文件是旧的（修改时间在截止前）也算没交到", len(probs) == 1 and "微信线" in probs[0] and "旧版" in probs[0], str(probs))

reset_lines()
put_line("微信", D, "2026-10-17T12:30:40+08:00", extra={"status": "partial", "notes": ["逐人摘要模型超时，只交了规则版"]})
put_line("电脑", D, "2026-10-17T12:28:10+08:00")
c = Clock(dt.datetime(2026, 10, 17, 13, 5))
probs = RU.wait_for_lines("noon", D, root=LR, now_fn=c.now, sleep=c.sleep)
check("按时交了但覆盖说明写 partial → 不等，问题写「微信线交了但不全（partial：…）」", c.sleeps == 0 and probs == ["微信线交了但不全（partial：逐人摘要模型超时，只交了规则版）"], str(probs))
reset_lines()
put_line("微信", D, "2026-10-17T12:30:40+08:00", extra={"status": "complete", "notes": []})
put_line("电脑", D, "2026-10-17T12:28:10+08:00")
check("status=complete 照旧不报", RU.wait_for_lines("noon", D, root=LR, now_fn=Clock(dt.datetime(2026, 10, 17, 13, 5)).now, sleep=lambda s: None) == [])

reset_lines()
put_line("微信", "2026-10-16", "2026-10-17T00:41:30+08:00")
put_line("电脑", "2026-10-16", "2026-10-17T00:22:04+08:00")
c = Clock(dt.datetime(2026, 10, 17, 2, 8))
probs = RU.wait_for_lines("night", "2026-10-16", root=LR, now_fn=c.now, sleep=c.sleep)
check("night：次日 0 点后交的（00:41、00:22）→ 齐了", probs == [] and c.sleeps == 0, str(probs))
reset_lines()
put_line("微信", "2026-10-16", "2026-10-16T12:30:40+08:00")
put_line("电脑", "2026-10-16", "2026-10-17T00:22:04+08:00")
c = Clock(dt.datetime(2026, 10, 17, 2, 8))
probs = RU.wait_for_lines("night", "2026-10-16", root=LR, now_fn=c.now, sleep=c.sleep, max_min=1)
check("night：微信线只有昨天中午的版本 → 问题「微信线 10-17 0 点该交的没交到，用的是 10-16 12:30 时的旧版」", probs == ["微信线 10-17 0 点该交的没交到，用的是 10-16 12:30 时的旧版"], str(probs))

c = Clock(dt.datetime(2026, 10, 17, 9, 0))
probs = RU.wait_for_lines("noon", D, root=LR, now_fn=c.now, sleep=c.sleep)
check("还没到该交的时刻（手动提前跑 noon）→ 不等不报", probs == [] and c.sleeps == 0)
reset_lines()
c = Clock(dt.datetime(2026, 10, 17, 13, 5))
probs = RU.wait_for_lines("noon", D, dry=True, root=LR, now_fn=c.now, sleep=c.sleep)
check("试运行：缺了也不等，照样报两条", c.sleeps == 0 and len(probs) == 2, f"{c.sleeps} {probs}")
reset_lines()
put_line("微信", D, "2026-10-17T12:30:40+08:00")
put_line("电脑", D, "2026-10-17T12:28:10+08:00")
check("眼镜线不看：没有眼镜线的任何文件也不报", RU.wait_for_lines("noon", D, root=LR, now_fn=Clock(dt.datetime(2026, 10, 17, 13, 5)).now, sleep=lambda s: None) == [] and "眼镜" not in RU.CHECK_LINES)
reset_lines()
os.makedirs(os.path.join(LR, "微信", "覆盖"), exist_ok=True)
open(os.path.join(LR, "微信", "覆盖", f"{D}.json"), "w").write("{坏的")
put_line("电脑", D, "2026-10-17T12:28:10+08:00")
st = RU.line_status("微信", D, dt.datetime.now() - dt.timedelta(hours=1), LR)
check("覆盖文件坏了读不出 generated_at：退回文件修改时间，不抛异常", st["missing"] == ["摘要"] and st["stale_at"] == "" and isinstance(st["ok"], bool), str(st))
# 电脑线的覆盖说明（pcline/coverage.py）顶层 status / errors：来源读失败 → 报「交了但不全」；complete 不报（2026-12-07 补，以前电脑线没有顶层 status，读失败也不会被报）
reset_lines()
put_line("电脑", D, "2026-10-17T12:28:10+08:00", extra={"status": "partial", "errors": ["来源「ego」读取失败：数据库被锁"], "covered": [{"what": "浏览历史", "completeness": "none"}]})
st = RU.line_status("电脑", D, dt.datetime(2026, 10, 17, 12, 0), LR)
check("电脑线覆盖说明 status=partial、errors 头一条当原因 → partial 写进状态", st["ok"] and st["partial"].startswith("partial：来源「ego」读取失败"), str(st))
put_line("电脑", D, "2026-10-17T12:28:10+08:00", extra={"status": "complete", "errors": [], "gaps": [{"what": "键鼠闲置、锁屏", "why": "电脑睡眠"}]})
st = RU.line_status("电脑", D, dt.datetime(2026, 10, 17, 12, 0), LR)
check("电脑线 status=complete（gaps 里只有电脑睡眠）→ 不报不全", st["ok"] and st["partial"] == "", str(st))

# main 里：缺的问题进 publish 的 --problem，日志里有一行
reset_lines()
put_line("微信", D, "2026-10-17T11:51:05+08:00")
put_line("电脑", D, "2026-10-17T12:28:10+08:00")
real_wait = RU.wait_for_lines
RU.LINE_ROOT = LR


def fast_wait(mode, day, dry=False, root=None, now_fn=None, sleep=None, max_min=None, cutoff=None):
    c2 = Clock(dt.datetime(2026, 10, 17, 16, 5) if cutoff else dt.datetime(2026, 10, 17, 13, 5))
    return real_wait(mode, day, dry, root, now_fn=c2.now, sleep=c2.sleep, max_min=max_min, cutoff=cutoff)


RU.wait_for_lines = fast_wait
drop_marker(D, "noon")
skip2 = "glasses,pull,audio,events,learn,dispatch,weekly"
rc, sent, steps, pubs = drive_main(["--mode", "noon", "--day", D, "--skip", skip2], understand_rc=0)
RU.wait_for_lines = real_wait
check("main：线没交齐 → 照跑（理解、发布都执行），发布命令带 --problem 微信线…旧版", rc == 0 and "publish" in steps and any(
    pubs[0][i] == "--problem" and "微信线 10-17 12 点该交的没交到" in pubs[0][i + 1] for i in range(len(pubs[0]) - 1)), str(pubs))
log_txt = open(os.path.join(RU.LOG_DIR, "understand_noon.log"), encoding="utf-8").read()
check("main：日志里写了一行 ⚠️ 微信线…没交到", "⚠️ 微信线 10-17 12 点该交的没交到" in log_txt)

# ---- 白天加跑（--cutoff，10-24 本人要「今天每 3 个小时整理一下」）
import datetime as _dt  # noqa: E402
check("line_deadline：noon 不给截止 / 13:00 → 12:00；16:00 → 15:00；night 不受影响",
      RU.line_deadline("noon", D) == _dt.datetime(2026, 10, 17, 12, 0) and RU.line_deadline("noon", D, "13:00") == _dt.datetime(2026, 10, 17, 12, 0)
      and RU.line_deadline("noon", D, "16:00") == _dt.datetime(2026, 10, 17, 15, 0) and RU.line_deadline("night", D, "16:00") == _dt.datetime(2026, 10, 18, 0, 0))
check("line_problem：16:00 截止说「15 点该交的没交到」",
      "微信线 10-17 15 点该交的没交到" in RU.line_problem({"line": "微信", "nothing": False, "missing": [], "stale_at": "10-17 12:30"}, "noon", D, "16:00"))
from skel import publish as _P  # noqa: E402
check("飞书标题：13:00 叫上午整理，16:00 叫今天整理", _P.mode_title("noon", "13:00") == "上午整理（到 13:00）" and _P.mode_title("noon", "16:00") == "今天整理（到 16:00）" and _P.mode_title("night", None) == "昨天整理")
RU.wait_for_lines = fast_wait
drop_marker(D, "noon")
rc, sent, steps, pubs = drive_main(["--mode", "noon", "--day", D, "--cutoff", "16:00", "--skip", skip2], understand_rc=0)
RU.wait_for_lines = real_wait
und = [c for n, c in RAN if n == "understand"][-1]
check("main --cutoff 16:00：照跑理解和发布，understand 带 --cutoff 16:00", rc == 0 and "publish" in steps and und[und.index("--cutoff") + 1] == "16:00", str(und))
drop_marker(D, "noon")
rc, sent, steps, pubs = drive_main(["--mode", "noon", "--day", D, "--cutoff", "16:00", "--skip", skip2 + ",lines"], understand_rc=1)
check("main --cutoff 16:00 失败：提醒标题是「今天整理（到 16:00）」", rc == 1 and sent and "今天整理（到 16:00）" in sent[0][0], str(sent))

import shutil  # noqa: E402
shutil.rmtree(TMP, ignore_errors=True)
print(f"\n{len(FAILS)} 项失败" if FAILS else "\n全部通过")
sys.exit(1 if FAILS else 0)
