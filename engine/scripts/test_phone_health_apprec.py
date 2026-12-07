#!/usr/bin/env python3
"""phone_health 的 App 录音体检和提醒状态机：App 主录时只看 App 的录音状态（小米录音机不在录不再触发提醒）；读不到手机不算故障、也不算「恢复正常」；
提醒去重（数字不参与比较、连续两次才提醒、连续两次没了才恢复、免打扰时段不发）。
全用假读数（拦住 phone_health.sh / app_ctl），不连手机、不发消息。python3 scripts/test_phone_health_apprec.py"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import phone_health as PH  # noqa: E402

FAILS = []
NOW = 1_794_300_000          # 手机现在（秒）
NOW_MS = NOW * 1000


def check(name, ok, extra=""):
    print(("✓ " if ok else "✗ ") + name + (f"  {extra}" if extra and not ok else ""))
    if not ok:
        FAILS.append(name)


# ---------- judge_app_rec：只有 App 真没在录才是问题 ----------
J = PH.judge_app_rec
REC = {"enabled": True, "should_record": True, "svc_alive": True, "state": "recording", "state_reason": "录音中", "down_ms": 0, "today_rec_ms": 33_460_282, "file": "rec_20261110_163030.m4a"}
p, t = J(REC, NOW_MS, 3)
check("在录、文件 3 秒前还在长：没问题，信息写着今天已录多久", p == [] and "9.3 小时" in t and "录音中" in t, (p, t))
check("在录、不知道文件新旧（读不到）：不当问题", J(REC, NOW_MS, None)[0] == [])
check("说在录、文件 10 分钟没长：问题", len(J(REC, NOW_MS, 600)[0]) == 1 and "10 分钟没长" in J(REC, NOW_MS, 600)[0][0])
check("说在录、文件 4 分钟没长：还不算", J(REC, NOW_MS, 240)[0] == [])
check("说在录、服务心跳断了：问题", len(J(dict(REC, svc_alive=False), NOW_MS, 3)[0]) == 1)
check("night（夜间在家按规则不录）：不是问题", J({"enabled": True, "state": "night", "state_reason": "夜里在家，按规则不录", "should_record": False}, NOW_MS)[0] == [])
check("stopped（人工停）：不是问题", J({"enabled": True, "state": "stopped", "state_reason": "人工停止中"}, NOW_MS)[0] == [])
check("starting：不是问题", J({"enabled": True, "state": "starting"}, NOW_MS)[0] == [])
check("paused 5 分钟（来电、微信通话）：不是问题", J({"enabled": True, "state": "paused", "pause_since_ms": NOW_MS - 5 * 60_000, "pause_reason": "call"}, NOW_MS)[0] == [])
pp = J({"enabled": True, "state": "paused", "pause_since_ms": NOW_MS - 90 * 60_000, "pause_reason": "voip"}, NOW_MS)[0]
check("paused 90 分钟：问题，写明多久和原因", len(pp) == 1 and "90 分钟" in pp[0] and "voip" in pp[0], pp)
check("down 5 分钟：先不算（App 自己会拉起）", J({"enabled": True, "should_record": True, "state": "down", "down_ms": 5 * 60_000}, NOW_MS)[0] == [])
dp = J({"enabled": True, "should_record": True, "state": "down", "state_reason": "该录但录音服务不在", "down_ms": 15 * 60_000}, NOW_MS)[0]
check("down 15 分钟：问题", len(dp) == 1 and "15 分钟" in dp[0], dp)
check("error 15 分钟但这会儿本来就不该录：不是问题", J({"enabled": True, "should_record": False, "state": "error", "down_ms": 15 * 60_000}, NOW_MS)[0] == [])
check("模块关着（state=off）：问题", len(J({"enabled": False, "state": "off"}, NOW_MS)[0]) == 1)

# ---------- check()：App 主录标记在，小米录音机没在录 = 11-10 的误报场景，现在不报 ----------
tmp = tempfile.mkdtemp()
marker = os.path.join(tmp, "app_rec_primary_main")
PH.APP_PRIMARY = marker
PH.GPS_RETIRED = os.path.join(tmp, "gpslogger_retired")
PH.PC.xiaomi_recorder = lambda: True
PH.PC.gpslogger = lambda: False
open(PH.GPS_RETIRED, "w").close()
open(marker, "w").close()          # App 主录标记在


class Phone:
    """假手机：按命令片段回话。"""
    def __init__(self, rec=None, rec_fail=False, adb_ok=True, file_age=3, xiaomi_fg=False, state_json=None, loc_age=240):
        self.rec, self.rec_fail, self.adb_ok, self.file_age, self.xiaomi_fg, self.state_json, self.loc_age = rec, rec_fail, adb_ok, file_age, xiaomi_fg, state_json, loc_age

    def sh(self, dev, cmd, timeout=30):
        if not self.adb_ok:
            raise PH.subprocess.TimeoutExpired(cmd, timeout)
        if cmd.startswith("date +%s"):
            return f"{NOW}\n"
        if cmd == "echo ok":
            return "ok\n"
        if "com.android.soundrecorder" in cmd and "dumpsys" in cmd:
            return "isForeground=true" if self.xiaomi_fg else "no services"
        if "stat -c %Y rec_" in cmd or ("stat -c %Y" in cmd and "rec_" in cmd):
            return "" if self.file_age is None else f"{NOW - self.file_age}\n"
        if "state.json" in cmd:
            return self.state_json or ""
        if cmd.startswith("df "):
            return "/dev/x 1 1 180000000 1% /sdcard"
        if "dumpsys battery" in cmd:
            return "level: 80\nAC powered: false\nUSB powered: false\n"
        return ""

    def app_ctl(self, dev, method, arg=None, timeout=30):
        if not self.adb_ok:
            raise PH.subprocess.TimeoutExpired(method, timeout)
        if method == "rec":
            if self.rec_fail:
                raise RuntimeError("App 没回包")
            return dict(self.rec), NOW
        if method == "timeline":
            return {"lines": [{"source": "loc", "kind": "fix", "ts": (NOW - self.loc_age) * 1000, "data": {"lat": 30.0, "lon": 104.0, "acc": 20}}]}, NOW
        raise RuntimeError("unexpected " + method)


def run_check(phone):
    PH.sh, PH.app_ctl = phone.sh, phone.app_ctl
    return PH.check("DEV")


pr, info, _ = run_check(Phone(rec=REC))
check("App 在录、小米录音机没在录：没有任何问题（不再报「录音机没在录」）", pr == [], pr)
check("信息里小米录音机只是兜底说明", "兜底" in info.get("小米录音机", "") and "App" in info.get("录音", ""), info)
pr, info, _ = run_check(Phone(rec=dict(REC, state="down", state_reason="该录但录音服务不在", down_ms=20 * 60_000, svc_alive=False), xiaomi_fg=True))
check("App 掉了 20 分钟：报 App 录音停了（哪怕小米录音机在录）", len(pr) == 1 and "App 录音停了 20 分钟" in pr[0], pr)
pr, info, _ = run_check(Phone(rec=REC, file_age=900))
check("App 说在录但文件 15 分钟没长：报", len(pr) == 1 and "没长" in pr[0], pr)
pr, info, _ = run_check(Phone(rec_fail=True, state_json='{"state":"recording","last_beat_ms": %d,"file":"rec_20261110_163030.m4a"}' % (NOW_MS - 5000)))
check("App 命令接口没回包但 rec/state.json 心跳新鲜：照样判得出，不当问题", pr == [] and "录音" in info, (pr, info))
pr, info, _ = run_check(Phone(rec_fail=True, state_json='{"state":"recording","last_beat_ms": %d}' % (NOW_MS - 3_600_000)))
check("App 没回包、state.json 心跳停了 1 小时：服务已经没了，报 App 录音停了", len(pr) == 1 and "App 录音停了" in pr[0], pr)
pr, info, _ = run_check(Phone(rec_fail=True, state_json=""))
check("App 没回包、state.json 也读不到、adb 通：报「读不出」", len(pr) == 1 and "读不出" in pr[0], pr)
pr, info, _ = run_check(Phone(adb_ok=False))
check("adb 不通（手机在外面、链路差）：不是问题，信息里标「读不到」", pr == [] and PH.UNREADABLE in info, (pr, info))
os.remove(marker)
pr, info, _ = run_check(Phone(rec=REC, xiaomi_fg=False))
check("没有 App 主录标记（老办法）：小米录音机没在录照旧报", any("录音机没在录" in x for x in pr), pr)
open(marker, "w").close()

# ---------- step_alerts：去重和恢复 ----------
A = "录音机没在录（要在手机上打开录音机点开始）"
st = {}
r1 = PH.step_alerts(st, [A])
r2 = PH.step_alerts(st, [A])
r3 = PH.step_alerts(st, [A])
check("连续两次都在才提醒（第一次不提醒，第二次提醒，第三次不重复）", r1 == ([], []) and r2 == ([A], []) and r3 == ([], []), (r1, r2, r3))
r4 = PH.step_alerts(st, [])
check("已提醒的问题只漏看一次：不发「恢复正常」", r4 == ([], []), r4)
r5 = PH.step_alerts(st, [A])
r6 = PH.step_alerts(st, [])
r7 = PH.step_alerts(st, [])
check("又出现后清零；再连续两次没了才发「恢复正常」，且不重复提醒", r5 == ([], []) and r6 == ([], []) and r7 == ([], [A]), (r5, r6, r7))
st = {}
L1, L2, L3 = "定位没在记（App 定位最新点 40 分钟前）", "定位没在记（App 定位最新点 55 分钟前）", "定位没在记（App 定位最新点 70 分钟前）"
PH.step_alerts(st, [L1])
check("问题文字里数字变了还是同一个问题：第二次就提醒", PH.step_alerts(st, [L2]) == ([L2], []))
check("数字再变：不算新问题，不重复提醒", PH.step_alerts(st, [L3]) == ([], []))
PH.step_alerts(st, [])
check("恢复时用的是最后一次的原文", PH.step_alerts(st, []) == ([], [L3]), st)
st = {}
PH.step_alerts(st, [A], quiet=True)
check("免打扰时段：第二次也不提醒", PH.step_alerts(st, [A], quiet=True) == ([], []))
check("时段过了问题还在：马上提醒", PH.step_alerts(st, [A], quiet=False) == ([A], []))
st = {"seen": [A], "alerted": [A], "texts": {A: A}, "clear": {}}
PH.step_alerts(st, [], quiet=True)
PH.step_alerts(st, [], quiet=True)
check("免打扰时段里好了：先不发「恢复正常」，过了时段补发", PH.step_alerts(st, [], quiet=False) == ([], [A]))

# ---------- watch()：读不到手机时提醒状态原样不动、不发任何消息 ----------
sent = []
PH.notify = lambda text, key: sent.append((text, key))
PH.STATE = os.path.join(tmp, "health_state_main.json")
PH.report_missing = lambda s: None
PH.resume_guarded = lambda dev, state, force=None: None
PH.alerts_quiet_now = lambda: False
PH.save_state({"seen": [A], "alerted": [A], "texts": {A: A}, "clear": {}, "last": 0})
PH.check = lambda dev: ([], {PH.UNREADABLE: "连不上手机（adb 不通）"}, [])
PH.watch("DEV")
s2 = PH.load_state()
check("读不到手机：不发消息", sent == [], sent)
check("读不到手机：seen / alerted 原样保留（不算「恢复」）", s2.get("alerted") == [A] and s2.get("seen") == [A] and s2.get("unreadable"), s2)
PH.save_state({"seen": [A], "alerted": [], "last": 0})
PH.check = lambda dev: ([A], {"录音": "x"}, [])
PH.watch("DEV")
check("正常读到、问题连续第二次在：发一条提醒", len(sent) == 1 and A in sent[0][0], sent)
s3 = PH.load_state()
check("正常读到后清掉「读不到」标记", "unreadable" not in s3, s3)

print(f"\n{'全部通过' if not FAILS else '有失败：' + '；'.join(FAILS)}")
sys.exit(1 if FAILS else 0)
