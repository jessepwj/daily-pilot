"""test_takeover_guard：保底叫醒（takeover_guard.py guard）「送到不等于接手」（2026-10-23 加）。
  cd scripts && python3 -m skel.test_takeover_guard      （最后一行「全部通过」）

覆盖：
  1 没记号、消息送到、会话随后写了记号 → 不保底开跑
  2 没记号、消息送到、一直没记号（会话卡在别的回合里）→ 保底用命令行开跑、飞书提醒、再给会话留一句
  3 第二个时刻（04:37）还没记号 → 不再送消息干等，直接保底开跑
  4 停在等会话回答、第二个时刻、送到后答题没进展 → 命令行从停下的那一步接着跑
  5 start：上一轮是保底代跑的（会话当时不在）→ 提醒先补查那一轮（10-24 加）
  6 start 真开跑：有 full.py 且定时任务是完整档装的（有标记）走 full.py run，否则（手工装的 launchd、只带了 scripts/ 的拷贝）直接起 run_understand.py；开跑后打印不报错（10-27 加：只带 scripts/ 的拷贝里 start 找不到 full.py、又因 LABEL 没定义崩掉）
全部在临时目录里跑；送消息、开跑、飞书、launchctl 都换成假的，不碰真会话和真时间线。
"""
import datetime as dt
import io
import os
import shutil
import sys
import tempfile
from contextlib import redirect_stdout

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
import takeover_guard as G  # noqa: E402

FAILED = []


def check(name, ok, info=""):
    print(("通过 " if ok else "失败 ") + name + ("" if ok else f"：{info}"))
    if not ok:
        FAILED.append(name)


class FakeClock:
    def __init__(self, hour):
        self.t, self.hour = 0.0, hour

    def time(self):
        return self.t

    def sleep(self, s):
        self.t += s


def run_guard(tmp, hour, *, has_mark=False, waiting=False, mark_after=None, progress_after=None):
    """跑一次 cmd_guard。mark_after：送消息后第几秒会话写记号（None = 一直不写）；progress_after：同理，方式 B 答题有进展。"""
    day, mode = "2026-10-22", "night"
    calls = {"send": [], "start_cli": 0, "retry": 0, "alert": 0}
    clock = FakeClock(hour)
    G.TL_ROOT = tmp
    os.makedirs(os.path.join(tmp, "理解", day, "_agent"), exist_ok=True)
    if has_mark:
        G.write_mark(day, mode, "session")

    def fake_send(msg):
        calls["send"].append((clock.t, msg))
        return True, "发送成功"

    def fake_sleep(s):
        clock.sleep(s)
        sent = [t for t, m in calls["send"] if "保底叫醒" in m]
        if sent and mark_after is not None and clock.t - sent[0] >= mark_after and not os.path.exists(G.mark_path(day, mode)):
            G.write_mark(day, mode, "session")
        if sent and progress_after is not None and clock.t - sent[0] >= progress_after:
            p = os.path.join(tmp, "理解", day, "_agent", "pending.json")
            open(p, "w").write("{}")
            os.utime(p, (1e9 + clock.t, 1e9 + clock.t))

    class FakeDT(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return dt.datetime(2026, 10, 23, hour, 37)

    saved = (G.send_session, G.running, G.published, G.agent_waiting, G.start_cli, G.RU.alert, G.time.time, G.time.sleep, G.dt.datetime, G.subprocess.Popen)
    G.send_session = fake_send
    G.running = lambda mode: False
    G.published = lambda day, mode: False
    G.agent_waiting = lambda day, mode: waiting
    G.start_cli = lambda mode, day: (calls.__setitem__("start_cli", calls["start_cli"] + 1), (True, ""))[1]
    G.RU.alert = lambda text, key: calls.__setitem__("alert", calls["alert"] + 1)
    G.time.time, G.time.sleep = clock.time, fake_sleep
    G.dt.datetime = FakeDT
    G.subprocess.Popen = lambda *a, **k: (calls.__setitem__("retry", calls["retry"] + 1), calls.setdefault("popen", []).append(list(a[0]) if a else []))
    try:
        rc = G.cmd_guard(day, mode, False)
    finally:
        (G.send_session, G.running, G.published, G.agent_waiting, G.start_cli, G.RU.alert, G.time.time, G.time.sleep, G.dt.datetime, G.subprocess.Popen) = saved
    return rc, calls


def main():
    tmp = tempfile.mkdtemp(prefix="tg-")
    try:
        print("\n== 1 送到、会话接手")
        rc, c = run_guard(os.path.join(tmp, "a"), 2, mark_after=90)
        check("没记号、送到、90 秒后会话写了记号：不保底开跑、不飞书", rc == 0 and c["start_cli"] == 0 and c["alert"] == 0 and len(c["send"]) == 1, c)

        print("\n== 2 送到、没人接")
        rc, c = run_guard(os.path.join(tmp, "b"), 2, mark_after=None)
        check("一直没记号：等满 TAKEOVER_WAIT 后保底开跑、飞书", rc == 1 and c["start_cli"] == 1 and c["alert"] == 1, c)
        check("保底开跑后给会话留一句「保底已接管」", any("保底已接管" in m for _, m in c["send"]), c["send"])
        check("等的时间不超过 TAKEOVER_WAIT 再多一轮", c["send"][-1][0] <= G.TAKEOVER_WAIT + 30, c["send"][-1][0])

        print("\n== 3 第二个时刻还没记号")
        rc, c = run_guard(os.path.join(tmp, "c"), 4, mark_after=None)
        check("04:37 还没记号：不送「保底叫醒」干等，直接保底开跑", rc == 1 and c["start_cli"] == 1 and not any("保底叫醒" in m for _, m in c["send"]), c)

        print("\n== 4 停在等回答")
        rc, c = run_guard(os.path.join(tmp, "d"), 4, has_mark=True, waiting=True, progress_after=None)
        check("04:37 停在等回答、送到后没进展：命令行接着跑", rc == 1 and c["retry"] == 1, c)
        rc, c = run_guard(os.path.join(tmp, "e"), 4, has_mark=True, waiting=True, progress_after=60)
        check("04:37 停在等回答、送到后会话在答：不接管", rc == 0 and c["retry"] == 0, c)
        rc, c = run_guard(os.path.join(tmp, "f"), 2, has_mark=True, waiting=True)
        check("02:35 停在等回答：还早，不催", rc == 0 and not c["send"], c)

        print("\n== 4b 已接手、没发布、没在跑（11-10 加：14:47 会话叫不到时只提醒、没有任何东西去重跑）")
        rc, c = run_guard(os.path.join(tmp, "h"), 4, has_mark=True, waiting=False)
        argv = c["popen"][0] if c.get("popen") else []
        check("04:37 已接手、没发布、没在跑、会话叫不到：起命令行重跑 retry_unpublished.py --mode night --persist（不退出，守后面的窗口）",
              rc == 1 and c["retry"] == 1 and any(a.endswith("retry_unpublished.py") for a in argv) and "--persist" in argv and argv[argv.index("--mode") + 1] == "night", c)
        check("04:37 同上：飞书一条，说已改用命令行重跑、等待类不再提醒，不再叫本人「打开会话说一句接手」", c["alert"] == 1 and c["start_cli"] == 0, c)
        rc, c = run_guard(os.path.join(tmp, "i"), 2, has_mark=True, waiting=False)
        check("02:35 同样情形（第一个时刻）：不起命令行重跑，只提醒（原样）", rc == 1 and c["retry"] == 0 and c["alert"] == 1, c)
        rc, c = run_guard(os.path.join(tmp, "j"), 4, has_mark=True, waiting=False, progress_after=None)
        check("04:37 同上：先送消息给会话，会话没接手才起命令行", any("保底叫醒" in m for _, m in c["send"]) and c["retry"] == 1, c)

        print("\n== 5 start 看上一轮是不是保底代跑的")
        G.TL_ROOT = os.path.join(tmp, "g")
        check("noon(10-24) 的上一轮是 night(10-23)，night(10-23) 的上一轮是 noon(10-23)",
              G.prev_round("2026-10-24", "noon") == ("2026-10-23", "night") and G.prev_round("2026-10-23", "night") == ("2026-10-23", "noon"))
        check("上一轮没记号：不提醒", G.prev_by_guard("2026-10-24", "noon") is None)
        G.write_mark("2026-10-23", "night", "session")
        check("上一轮是会话接手的：不提醒", G.prev_by_guard("2026-10-24", "noon") is None)
        G.write_mark("2026-10-23", "night", "guard")
        check("上一轮是保底代跑的：提醒（日期、轮）", G.prev_by_guard("2026-10-24", "noon") == ("2026-10-23", "night"))
        # 11-25 加：连续多轮保底代跑（App 重启后会话进程不在，10 轮没人查、本人连收 10 条同一句没动）
        check("连续数：上一轮是保底、再上一轮是会话 → 只数 1 轮", G.guard_streak("2026-10-24", "noon") == [("2026-10-23", "night")], G.guard_streak("2026-10-24", "noon"))
        G.write_mark("2026-10-23", "noon", "guard")
        G.write_mark("2026-10-22", "night", "guard")
        G.write_mark("2026-10-22", "noon", "session")
        want = [("2026-10-23", "night"), ("2026-10-23", "noon"), ("2026-10-22", "night")]
        check("连续数：往前连着的保底轮都数，遇到会话接手的那一轮就停（最近的在前）", G.guard_streak("2026-10-24", "noon") == want, G.guard_streak("2026-10-24", "noon"))
        check("连续数：从中间某一轮看，只数它之前的", G.guard_streak("2026-10-23", "noon") == [("2026-10-22", "night")] and G.guard_streak("2026-10-23", "night") == [("2026-10-23", "noon"), ("2026-10-22", "night")], (G.guard_streak("2026-10-23", "noon"), G.guard_streak("2026-10-23", "night")))
        check("prev_by_guard 仍只看上一轮", G.prev_by_guard("2026-10-24", "noon") == ("2026-10-23", "night"))
        saved_s = G.SESSION
        G.SESSION = "整理会话"
        a1, a3, a0 = G.ask_takeover(1), G.ask_takeover(3), G.ask_takeover()
        G.SESSION = saved_s
        check("飞书叫人：只有 1 轮时还是那句「说一句接手」，不吓人", a1 == a0 == "请打开「整理会话」会话说一句「接手」。", (a1, a0))
        check("飞书叫人：连续 3 轮要写清轮数、原因（App 重启后会话不会自动回来）、后果（查修办待办没人做）、怎么做（打开会话说一个字）",
              "连续 3 轮" in a3 and "重启" in a3 and "没人做" in a3 and "整理会话" in a3 and "一个字" in a3, a3)
        saved = (G.published, G.running, G.kickstart)
        G.published, G.running, G.kickstart = (lambda d, m: True), (lambda m: False), (lambda m: (True, ""))
        buf = io.StringIO()
        try:
            with redirect_stdout(buf):
                rc = G.cmd_start("2026-10-24", "noon")
        finally:
            G.published, G.running, G.kickstart = saved
        out = buf.getvalue()
        check("start 打印提醒、照常写这一轮的接手记号", rc == 0 and "上一轮 2026-10-23 night 是保底代跑的" in out and os.path.exists(G.mark_path("2026-10-24", "noon")), out)
        check("start 连续多轮保底代跑时多打一行：连续几轮、要逐轮补查、agent_todo 积压要对照最新状态", "连续 3 轮都是保底代跑的" in out and "agent_todo" in out, out)
        saved = (G.published, G.running, G.REPO, G.portable.spawn_detached, G.prconfig.full_schedule_marker)
        cmds = []
        G.published, G.running = (lambda d, m: False), (lambda m: False)
        G.portable.spawn_detached = lambda cmd, **kw: cmds.append(cmd)
        try:
            # 12-07：有 full.py 还不够，定时任务得是完整档装的（有标记）才走 full.py run；手工装 launchd 的机器照旧直接起 run_understand.py
            for has_entry, has_mark in ((True, True), (True, False), (False, False)):
                repo = os.path.join(tmp, f"repo{int(has_entry)}{int(has_mark)}")
                os.makedirs(repo, exist_ok=True)
                if has_entry:
                    open(os.path.join(repo, "full.py"), "w").close()
                mark = os.path.join(repo, "full-schedule.json")
                if has_mark:
                    open(mark, "w").close()
                G.prconfig.full_schedule_marker = lambda cfg=None, m=mark: m
                G.REPO = repo
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = G.cmd_start("2026-10-25", "noon")
                want = "full.py" if has_entry and has_mark else "run_understand.py"
                check(f"start 开跑：{'有' if has_entry else '没有'} full.py、{'有' if has_mark else '没有'}完整档装任务的标记 → 起 {want}",
                      rc == 0 and cmds and os.path.basename(cmds[-1][1]) == want and "已开跑" in buf.getvalue(), (cmds[-1:], buf.getvalue()))
        finally:
            G.published, G.running, G.REPO, G.portable.spawn_detached, G.prconfig.full_schedule_marker = saved

        print("\n== 7 送消息超时（10-31 加：会话被停时 claude_send 挂满 180 秒，guard 崩掉、02:35 没保底开跑）")
        saved = (G.SEND, G.SESSION, G.subprocess.run)
        G.SEND, G.SESSION = "/x/claude_send.py", "会话"

        def hang(*a, **k):
            raise G.subprocess.TimeoutExpired(a[0], k.get("timeout"))
        G.subprocess.run = hang
        try:
            ok, out = G.send_session("hi")
        except Exception as e:
            ok, out = None, repr(e)
        finally:
            G.SEND, G.SESSION, G.subprocess.run = saved
        check("送消息超时：当叫不到返回 False，不抛异常", ok is False and "超时" in out, (ok, out))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("\n全部通过" if not FAILED else f"\n有 {len(FAILED)} 项失败：{FAILED}")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
