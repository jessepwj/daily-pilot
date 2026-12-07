"""任务清单测试：缺省配置下和自用版逐项一致、脚本都存在、线开关、先后关系、关掉单个任务。
  cd scripts && python3 -m sched.test_sched_jobs
"""
import json
import os
import unittest

from . import jobs as J
from .testkit import REPO, Tmp, mkcfg

BASELINE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "selfuse_baseline.json")
RIZHI_ONLY = {"phone-todos"}          # 完整档才有、自用版没有的任务：手机上的待办（本人那台等本人点头再开）。以前的自动更新 update 已去掉：跟着 Daily Pilot 更新


def trig_sig(tr):
    """触发条件的可比较形式，和 selfuse_baseline.json 里的字段对应。"""
    if tr.kind == "calendar":
        return {"calendar": [list(t) for t in tr.times]}
    if tr.kind == "interval":
        return {"interval": tr.seconds, **({"run_at_load": True} if tr.run_at_load else {})}
    if tr.kind == "hourly":
        return {"calendar": [[None, tr.minute]]}
    if tr.kind == "service":
        return {"keep_alive": True, "run_at_load": True}
    raise AssertionError(tr.kind)


def base_sig(e):
    """基线条目里的触发部分。"""
    sig = {}
    for k in ("calendar", "interval", "keep_alive"):
        if k in e:
            sig[k] = e[k]
    if e.get("run_at_load"):
        sig["run_at_load"] = True
    return sig


class JobsTest(unittest.TestCase):
    def setUp(self):
        self.t = Tmp().__enter__()
        self.addCleanup(self.t.__exit__)
        self.cfg = mkcfg(self.t.path, {"lines": {"phone": True, "app": True, "glasses": True, "pc": True, "wechat": True, "calls": True}})
        self.jobs = J.build_jobs(self.cfg)

    def test_names_unique_and_scripts_exist(self):
        names = [j.name for j in self.jobs]
        self.assertEqual(len(names), len(set(names)), "任务名有重复")
        for j in self.jobs:
            self.assertTrue(os.path.isfile(os.path.join(REPO, *j.script.split("/"))), f"{j.name} 的脚本不存在：{j.script}")
            self.assertIn(j.line, J.LINES)
            self.assertIsNotNone(j.trigger, j.name)
            for need in j.needs:
                self.assertIn(need, names, f"{j.name} 的 needs 里有不存在的任务 {need}")

    def test_defaults_match_selfuse(self):
        """缺省配置 = 自用版现在的时刻：每个自用版任务都能在清单里找到，脚本、参数、触发条件逐项相同。"""
        with open(BASELINE, encoding="utf-8") as f:
            base = json.load(f)["tasks"]
        by_selfuse = {j.selfuse: j for j in self.jobs if j.selfuse}
        covered = set()
        problems = []
        for name, e in base.items():
            j = by_selfuse.get(name)
            if j is None and name in ("wxl-night-retry2", "wxl-night-retry3"):
                j = by_selfuse["wxl-night-retry"]            # 自用版三个补跑合成了一个任务（三个时刻）
            if j is None:
                problems.append(f"自用版任务 {name} 在 jobs.py 里没有对应")
                continue
            covered.add(j.name)
            if j.script != e["script"] or list(j.args) != e["args"]:
                problems.append(f"{name}: 命令不同 自用版 {e['script']} {e['args']} / Daily Pilot {j.script} {list(j.args)}")
            sig = trig_sig(j.trigger)
            want = base_sig(e)
            if name.startswith("wxl-night-retry"):                  # 自用版三个补跑（各一个时刻）合成了一个任务
                if e["calendar"][0] not in sig["calendar"]:
                    problems.append(f"{name}: 时刻 {e['calendar']} 不在合并后的任务 {sig}")
                continue
            if j.trigger.kind == "hourly":                   # 自用版写成 {Minute: 55}（Hour 缺省）
                want = {"calendar": [[None, e["calendar"][0][1]]]}
            if j.trigger.kind == "service":
                want = {"keep_alive": True, "run_at_load": True}
            if sig != want:
                problems.append(f"{name}: 触发不同 自用版 {want} / Daily Pilot {sig}")
        extra = [j.name for j in self.jobs if j.name not in covered and j.name not in RIZHI_ONLY]
        self.assertEqual(problems, [], "\n".join(problems))
        self.assertEqual(extra, [], f"这些任务自用版没有（要么是新增的，要么基线过期）：{extra}")

    def test_line_flags_and_platform(self):
        by_line = {}
        for s in J.job_states(self.cfg, "macos"):
            by_line.setdefault(s.job.line, []).append(s)
        self.assertTrue(all(s.enabled for s in by_line["pc"]))
        off = mkcfg(self.t.path, {"lines": {"pc": False, "wechat": False, "glasses": False}})
        names_on = {j.name for j in J.enabled_jobs(off, "macos")}
        self.assertNotIn("pc-midday", names_on)
        self.assertNotIn("wxl-night", names_on)
        self.assertNotIn("glasses-pull", names_on)
        self.assertIn("understand-noon", names_on)          # core 和 web 不看开关
        self.assertIn("tl-serve", names_on)
        win = {j.name for j in J.enabled_jobs(self.cfg, "windows")}
        self.assertIn("pc-midday", win, "电脑线有 Windows 采样器，Windows 上能装")
        self.assertIn("wxl-night", win, "微信线 local 模式就跑在 Windows 上")
        self.assertIn("phone-collect", win)
        lin = {j.name for j in J.enabled_jobs(self.cfg, "linux")}
        self.assertNotIn("pc-midday", lin, "Linux 没有电脑线")
        self.assertNotIn("wxl-night", lin)
        st = [s for s in J.job_states(self.cfg, "linux") if s.job.name == "pc-midday"][0]
        self.assertIn("linux", st.why_off)

    def test_times_come_from_config(self):
        cfg = mkcfg(self.t.path, {"schedule": {"noon": {"run_at": "12:55", "cutoff": "12:55"}, "dispatch": {"run_at": "09:15"},
                                               "retry": {"noon": ["14:00"]}, "phone": {"collect_minute": 20, "app_watch_seconds": 300}}})
        by = {j.name: j for j in J.build_jobs(cfg)}
        self.assertEqual(by["understand-noon"].trigger.times, ((12, 55),))
        self.assertEqual(by["dispatch"].trigger.times, ((9, 15),))
        self.assertEqual(by["understand-noon-retry"].trigger.times, ((14, 0),))
        self.assertEqual(by["phone-collect"].trigger.minute, 20)
        self.assertEqual(by["app-watch"].trigger.seconds, 300)

    def test_single_job_can_be_turned_off(self):
        cfg = mkcfg(self.t.path, {"schedule": {"phone": {"battery_log_seconds": 0, "rec_rotate": ""}}})
        names = {j.name for j in J.build_jobs(cfg)}
        self.assertNotIn("phone-battery-log", names)
        self.assertNotIn("phone-rec-rotate", names)
        self.assertIn("phone-rec-morning", names)

    def test_order_check(self):
        ok = J.check_order(self.cfg, "macos")
        self.assertTrue(all(lv == "ok" for lv, _ in ok), ok)
        on = {"pc": True}
        # 电脑线中午跑批挪到 13:10，晚于整理起跑 13:00：必须报红
        bad_cfg = mkcfg(self.t.path, {"lines": on, "schedule": {"lines": {"pc": {"midday": "13:10", "watchdog_midday": "13:20"}}}})
        res = J.check_order(bad_cfg, "macos")
        self.assertTrue(any(lv == "bad" and "pc-midday" in t for lv, t in res), res)
        # 线交付早于 lines_due.noon（12:00）：也要报
        early = mkcfg(self.t.path, {"lines": on, "schedule": {"lines": {"pc": {"midday": "11:30", "watchdog_midday": "11:40"}}}})
        res = J.check_order(early, "macos")
        self.assertTrue(any(lv == "bad" and "lines_due" in t for lv, t in res), res)
        # 线没开就不检查它
        off = mkcfg(self.t.path, {"lines": {"pc": False}, "schedule": {"lines": {"pc": {"midday": "13:10"}}}})
        self.assertTrue(all(lv == "ok" for lv, _ in J.check_order(off, "macos")))

    def test_describe(self):
        d = {j.name: J.describe_trigger(j.trigger) for j in self.jobs}
        self.assertEqual(d["understand-noon"], "每天 13:00")
        self.assertEqual(d["understand-noon-retry"], "每天 14:47、15:17、15:47")
        self.assertEqual(d["phone-collect"], "每小时第 55 分")
        self.assertEqual(d["phone-rec-resume"], "每分钟")
        self.assertIn("常驻", d["tl-serve"])

    def test_parse_hm(self):
        self.assertEqual(J.parse_hm("07:00"), (7, 0))
        self.assertEqual(J.parse_hm("24:00"), (24, 0))
        for bad in ("7", "25:00", "12:60", "24:30", "abc"):
            with self.assertRaises(ValueError):
                J.parse_hm(bad)


if __name__ == "__main__":
    unittest.main()
