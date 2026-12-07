#!/usr/bin/env python3
"""capture_pull 的出错处理：一个文件拉失败不拦后面的（11-10 一个通话录音 adb pull 失败，整轮崩掉，全天录音一个没拉）、
App 录音先于录音机拉、连续失败停手、校验不一致不删手机上的、退出码和状态文件（不完整的一轮不算「拉过」）、陈旧 .pulling 清理。
全用假手机（拦住 capture_pull.sh 和 subprocess.run），在临时目录里跑，不连手机、不动真数据。python3 scripts/test_capture_pull_resilience.py"""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import capture_pull as CP  # noqa: E402

FAILS = []
NOW = int(time.time())


def check(name, ok, extra=""):
    print(("✓ " if ok else "✗ ") + name + (f"  {extra}" if extra and not ok else ""))
    if not ok:
        FAILS.append(name)


class FakePhone:
    """files：手机路径 → 内容(bytes)。modes：手机路径 → 每次 adb pull 的结果列表（ok / fail / timeout / corrupt），用完按最后一个。"""
    def __init__(self, files, modes=None):
        self.files, self.modes, self.pulls, self.removed, self.calls = dict(files), modes or {}, [], [], []

    def sh(self, cmd, binary=False):
        self.calls.append(cmd)
        if cmd.startswith("date +%s"):
            return f"{NOW}\n"
        if cmd.startswith("sha256sum '"):
            path = cmd[len("sha256sum '"):-1]
            if path not in self.files:
                raise RuntimeError("no such file")
            return hashlib.sha256(self.files[path]).hexdigest() + "  " + path + "\n"
        if cmd.startswith("rm '"):
            path = cmd[len("rm '"):-1]
            self.files.pop(path, None)
            self.removed.append(path)
            return ""
        if cmd.startswith("ls -1 '"):
            d = cmd[len("ls -1 '"):cmd.index("'", 8)]
            if d == CP.APP_REC_DIR:
                return "\n".join(sorted({p[len(d) + 1:].split("/")[0] for p in self.files if p.startswith(d + "/")}))
            return "\n".join(sorted(p[len(d) + 1:] for p in self.files if p.startswith(d + "/") and "/" not in p[len(d) + 1:]))
        if cmd.startswith("cd '") and "stat -c '%Y|%s|%n' *.m4a" in cmd:
            d = cmd[len("cd '"):cmd.index("'", 5)]
            return "\n".join(f"{NOW - 3600}|{len(b)}|{p[len(d) + 1:]}" for p, b in sorted(self.files.items()) if p.startswith(d + "/") and p.endswith(".m4a"))
        return ""

    def run(self, cmd, *a, **k):
        if len(cmd) > 5 and cmd[3] == "pull":
            remote, tmp = cmd[5], cmd[6]
            self.pulls.append(remote)
            seq = self.modes.get(remote, ["ok"])
            n = sum(1 for r in self.pulls if r == remote)
            mode = seq[min(n - 1, len(seq) - 1)]
            if mode == "fail":
                raise subprocess.CalledProcessError(1, cmd, output=b"", stderr=b"adb: error: failed to copy: remote object not found")
            if mode == "timeout":
                open(tmp, "wb").write(b"par")          # 超时前已经写了一部分
                raise subprocess.TimeoutExpired(cmd, 1800)
            open(tmp, "wb").write(self.files[remote] if mode == "ok" else b"corrupted")
            return subprocess.CompletedProcess(cmd, 0, b"", b"")
        if len(cmd) > 2 and str(cmd[1]).endswith("app.py"):
            return subprocess.CompletedProcess(cmd, 0, "ok", "")
        return subprocess.CompletedProcess(cmd, 0, "", "")


APP_DAY = CP.APP_REC_DIR + "/20261110"
CALL_DIR = CP.AUDIO_DIRS["app_call"]
CALL_FILE = CALL_DIR + "/微信录音 某某_20261110110410.aac"
APP_FILES = {f"{APP_DAY}/rec_20261110_{t}.m4a": f"app-audio-{t}".encode() * 50 for t in ("070000", "073000", "080000", "083000")}


def setup(files, modes=None, xm=True):
    base = tempfile.mkdtemp()
    ph = FakePhone(files, modes)
    CP.sh, CP.fetch = ph.sh, (lambda remote, part: (_ for _ in ()).throw(AssertionError("fetch 不该被调用")))
    CP.subprocess.run = ph.run
    CP.time.sleep = lambda s: None
    CP.PC.xiaomi_recorder = lambda: xm
    CP.recorder_busy = lambda: False
    CP.audio_since = lambda: 0
    CP.pull_rec_log = lambda b: None
    CP.AUDIO_DIRS = {"app_call": CALL_DIR}
    CP.PULLED, CP._consec = 0, 0
    CP.FAILED.clear()
    return base, ph


ALL = {**APP_FILES, CALL_FILE: b"call-audio" * 100}

# 1. 全部顺利
base, ph = setup(ALL)
CP.pull_audio(base)
rc = CP.finish_round(base)
check("全部顺利：退出码 0，5 个都拉到并校验", rc == 0 and CP.PULLED == 5 and not CP.FAILED, (rc, CP.PULLED, CP.FAILED))
st = json.load(open(os.path.join(base, ".audio_last_pull.json")))
check("状态文件 complete=true，last 有值", st["complete"] is True and st["last"] and st["pulled"] == 5, st)
check("通话录音校验后删了手机上的；App 录音手机上不直接删（交 app.py confirm）", CALL_FILE in ph.removed and not any(p in ph.removed for p in APP_FILES), ph.removed)
check("没有 .pulling 残留", not [f for d, _, fs in os.walk(base) for f in fs if f.endswith(".pulling")])
check("完整的一轮之后 --throttle 会跳过（0.1 天内）", CP.audio_days_since(base) < 3 / 24)

# 2. 11-10 的场景：通话录音 adb pull 一直失败，App 录音一个也不能耽误；半成品要清
base, ph = setup(ALL, {CALL_FILE: ["fail"]})
CP.pull_audio(base)
rc = CP.finish_round(base)
check("通话录音失败：退出码 3（不完整）", rc == CP.INCOMPLETE_EXIT, rc)
check("App 录音 4 个照样拉到（全天主录不受通话录音拖累）", all(os.path.exists(os.path.join(base, "audio", "apprec", os.path.basename(p))) for p in APP_FILES), os.listdir(os.path.join(base, "audio")))
check("App 录音先拉、通话录音后拉", ph.pulls.index(CALL_FILE) > max(ph.pulls.index(p) for p in APP_FILES), ph.pulls)
check("通话录音：试了两次（链路抖一下常能过）", ph.pulls.count(CALL_FILE) == 2, ph.pulls)
check("通话录音：手机上的没删，本地没有残缺文件", CALL_FILE not in ph.removed and not os.path.exists(os.path.join(base, "audio", "app_call", os.path.basename(CALL_FILE))))
check("没有 .pulling 残留", not [f for d, _, fs in os.walk(base) for f in fs if f.endswith(".pulling")])
check("失败原因记下了（含 adb 的 stderr）", len(CP.FAILED) == 1 and "app_call/" in CP.FAILED[0] and "failed to copy" in CP.FAILED[0], CP.FAILED)
st = json.load(open(os.path.join(base, ".audio_last_pull.json")))
check("状态文件 complete=false，pulled=4，failed 有一条", st["complete"] is False and st["pulled"] == 4 and len(st["failed"]) == 1, st)
check("不完整的一轮没有 last：--throttle 不会跳过（下次定时任务照常重拉）", CP.audio_days_since(base) > 3 / 24, CP.audio_days_since(base))

# 3. 不完整的一轮沿用上一次完整的 last，不推进
base, ph = setup(ALL)
open(os.path.join(base, ".audio_last_pull.json"), "w").write(json.dumps({"last": "2026-11-10T08:00:00"}))
CP.PULLED = 0
CP.FAILED.append("x：y")
CP.write_audio_state(base, False)
st = json.load(open(os.path.join(base, ".audio_last_pull.json")))
check("不完整的一轮：last 还是上一次完整拉完的时刻", st["last"] == "2026-11-10T08:00:00" and st["attempt"] != st["last"], st)

# 4. 第一次失败、第二次好：算成功，不进失败账
base, ph = setup(ALL, {CALL_FILE: ["fail", "ok"]})
CP.pull_audio(base)
check("第一次 adb 报错、重试成功：不算失败", CP.finish_round(base) == 0 and not CP.FAILED and CALL_FILE in ph.removed, CP.FAILED)

# 5. 超时：不重试，半成品清掉
base, ph = setup(ALL, {CALL_FILE: ["timeout"]})
CP.pull_audio(base)
check("超时：不重试，记失败，半成品清掉", ph.pulls.count(CALL_FILE) == 1 and len(CP.FAILED) == 1 and "超时" in CP.FAILED[0]
      and not [f for d, _, fs in os.walk(base) for f in fs if f.endswith(".pulling")], (ph.pulls, CP.FAILED))

# 6. 校验不一致：不删手机上的，不留坏文件
base, ph = setup(ALL, {CALL_FILE: ["corrupt"]})
CP.pull_audio(base)
check("校验不一致：记失败，手机上的不删，本地没有坏文件", len(CP.FAILED) == 1 and "校验不一致" in CP.FAILED[0] and CALL_FILE not in ph.removed
      and not os.path.exists(os.path.join(base, "audio", "app_call", os.path.basename(CALL_FILE))), CP.FAILED)
base, ph = setup(ALL, {k: ["corrupt"] for k in APP_FILES})
CP.pull_audio(base)
check("App 录音校验不一致：不进本地、也没有「已确认」", len(CP.FAILED) >= 3 and not os.path.exists(os.path.join(base, "audio", "apprec", ".confirmed")), CP.FAILED)

# 7. 连续失败停手：手机多半走远了，别每个文件都等超时
base, ph = setup(ALL, {k: ["fail"] for k in ALL})
CP.pull_audio(base)
stop = [x for x in CP.FAILED if x.startswith("(停手)")]
check("连续 3 个失败后停手（没有试第 4 个文件）", len(stop) == 1 and sum(1 for x in CP.FAILED if not x.startswith("(停手)")) == 3 and len(set(ph.pulls)) == 3, (CP.FAILED, ph.pulls))
check("停手后录音机那边不再试", CALL_FILE not in ph.pulls, ph.pulls)

# 8. 中间一个失败、前后的都拉到（不是整批夭折）
mid = f"{APP_DAY}/rec_20261110_073000.m4a"
base, ph = setup(ALL, {mid: ["fail"]})
CP.pull_audio(base)
got = set(os.listdir(os.path.join(base, "audio", "apprec")))
check("App 录音中间一个失败：前后的照样拉到，只有它没拉成", {os.path.basename(p) for p in APP_FILES if p != mid} <= got and os.path.basename(mid) not in got and len(CP.FAILED) == 1, (got, CP.FAILED))
confirmed = open(os.path.join(base, "audio", "apprec", ".confirmed")).read().split()
check("拉到的 3 个都交了确认，没拉成的没有", len(confirmed) == 3 and os.path.basename(mid) not in confirmed, confirmed)

# 9. 陈旧 .pulling 清理
base, ph = setup(ALL)
d = os.path.join(base, "audio", "app_call")
os.makedirs(d)
old, fresh = os.path.join(d, "a.aac.pulling"), os.path.join(d, "b.aac.pulling")
open(old, "w").write("x")
open(fresh, "w").write("y")
os.utime(old, (NOW - 3600, NOW - 3600))
CP.other_capture_running = lambda: True
n1 = CP.clean_stale_pulling(base)
check("别的 capture_pull 在跑：一个都不清", n1 == 0 and os.path.exists(old) and os.path.exists(fresh))
CP.other_capture_running = lambda: False
n2 = CP.clean_stale_pulling(base)
check("没人在跑：清掉 1 小时没动的陈旧 .pulling，刚写的留着", n2 == 1 and not os.path.exists(old) and os.path.exists(fresh), n2)
CP.DRY = True
os.utime(fresh, (NOW - 3600, NOW - 3600))
n3 = CP.clean_stale_pulling(base)
CP.DRY = False
check("试运行：只数不删", n3 == 1 and os.path.exists(fresh))

# 10. main() 全流程：手机连不上 → 记「这一轮没拉成」，退出码 3，不碰录音
base, ph = setup(ALL)
CP.PC.need_phone = lambda what="": {}
CP.PC.need_disk = lambda: None
CP.PC.phones_root = lambda: base
CP.device_label = lambda: "Phone"
os.makedirs(os.path.join(base, "Phone"))
CP.pull_usage = lambda b: None
CP.on_wifi = lambda: True
CP.PC.gpslogger = lambda: False
CP.phone_reachable = lambda: (False, "手机不在私网（Tailscale ping 不通）")
sys.argv = ["capture_pull.py", "--throttle"]
rc = CP.main()
st = json.load(open(os.path.join(base, "Phone", ".audio_last_pull.json")))
check("手机连不上：退出码 3，状态里写明原因，没动录音", rc == 3 and st["complete"] is False and "不在私网" in st["failed"][0] and not ph.pulls, (rc, st))
# 11. main() 全流程：顺利
base, ph = setup(ALL)
CP.PC.phones_root = lambda: base
os.makedirs(os.path.join(base, "Phone"))
CP.phone_reachable = lambda: (True, "")
rc = CP.main()
check("main 全流程顺利：退出码 0，5 个到位", rc == 0 and CP.PULLED == 5, (rc, CP.PULLED))
rc2 = CP.main()
check("紧接着再跑 --throttle：3 小时内拉过，跳过，退出码 0", rc2 == 0 and CP.PULLED == 5, (rc2, CP.PULLED))

print(f"\n{'全部通过' if not FAILS else '有失败：' + '；'.join(FAILS)}")
sys.exit(1 if FAILS else 0)
