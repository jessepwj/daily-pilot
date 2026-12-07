#!/usr/bin/env python3
"""midday 拿到 capture_pull 的结果后怎么办：完整拉完照常转写、重出时间线；不完整但拉到了新录音，先处理拉到的；不完整且没拉到，只记原因、不转写（下次定时任务再拉）；
被节流跳过只记一行；同一台手机已有 midday 在跑就直接退出（免得起两个转写）。全用假的 capture_pull / audio_proc，不连手机。python3 scripts/test_midday_outcome.py"""
import json
import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import phone_conf as PC  # noqa: E402

PC.need_phone = lambda what="": {"key": "main", "suffix": "_unittest", "label": "Phone", "name": "test"}
import midday as M  # noqa: E402

FAILS = []


def check(name, ok, extra=""):
    print(("✓ " if ok else "✗ ") + name + (f"  {extra}" if extra and not ok else ""))
    if not ok:
        FAILS.append(name)


BASE = tempfile.mkdtemp()
STATE = os.path.join(BASE, ".audio_last_pull.json")
LOGS, RAN = [], []
M.PC.need_disk = lambda: None
M.PC.phone_base = lambda c: BASE
M.log = lambda m: LOGS.append(m)
M.rebuild_today = lambda: RAN.append("rebuild")
M.asr_limit.read = lambda: None      # 转写限流熔断记号（别的会话加的）：测试里当没有


def scenario(rc, state=None):
    """假 capture_pull：退出码 rc，写（或不写）状态文件。其余命令（audio_proc、phone_extra）只记下来。"""
    LOGS.clear()
    RAN.clear()
    if os.path.exists(STATE):
        os.remove(STATE)
    open(STATE, "w").write("{}")
    os.utime(STATE, (1, 1))          # 旧的

    def run(cmd, *a, **k):
        name = next((os.path.basename(str(c)) for c in cmd if str(c).endswith(".py")), str(cmd[0]))
        RAN.append(name)
        if name == "capture_pull.py":
            if state is not None:
                json.dump(state, open(STATE, "w"))
            return subprocess.CompletedProcess(cmd, rc, "", "")
        return subprocess.CompletedProcess(cmd, 0, "ok", "")
    M.subprocess.run = run
    return M.main()


scenario(0, None)
check("被节流跳过（状态没动、退出码 0）：只记一行，不转写", "audio_proc.py" not in RAN and "rebuild" not in RAN and any("节流" in x for x in LOGS), (RAN, LOGS))
scenario(3, None)
check("capture_pull 没跑完（退出码 3、状态没动）：不转写，写明「不算拉过」", "audio_proc.py" not in RAN and any("不算「拉过」" in x for x in LOGS), (RAN, LOGS))
scenario(3, {"last": "", "attempt": "t", "complete": False, "pulled": 0, "failed": ["手机：连不上：手机不在私网"]})
check("不完整、没拉到新录音：不转写，日志带原因", "audio_proc.py" not in RAN and any("不在私网" in x for x in LOGS), (RAN, LOGS))
scenario(3, {"last": "", "attempt": "t", "complete": False, "pulled": 4, "failed": ["app_call/x：超时"]})
check("不完整但拉到了 4 个：先转写、查通话短信、重出时间线", "audio_proc.py" in RAN and "phone_extra.py" in RAN and "rebuild" in RAN, RAN)
check("日志写明拉到几个、没拉成几件", any("拉到 4 个" in x and "没拉成 1 件" in x for x in LOGS), LOGS)
scenario(0, {"last": "t", "attempt": "t", "complete": True, "pulled": 2, "failed": []})
check("完整拉完：照常转写、重出时间线", "audio_proc.py" in RAN and "rebuild" in RAN and not any("不完整" in x for x in LOGS), (RAN, LOGS))

# 同一台手机已有 midday 在跑
lock = PC.try_lock(os.path.join(M.ROOT, "scratch", "remote", f"midday{M.C['suffix']}.lock"))
LOGS.clear()
RAN.clear()
rc = M.main()
check("已有 midday 在跑（锁被占）：直接退出，不起 capture_pull", rc == 0 and RAN == [] and any("别的 midday 在跑" in x for x in LOGS), (RAN, LOGS))
lock.close()
try:
    os.remove(os.path.join(M.ROOT, "scratch", "remote", f"midday{M.C['suffix']}.lock"))
except OSError:
    pass

print(f"\n{'全部通过' if not FAILS else '有失败：' + '；'.join(FAILS)}")
sys.exit(1 if FAILS else 0)
