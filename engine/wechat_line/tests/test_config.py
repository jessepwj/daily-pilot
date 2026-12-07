# -*- coding: utf-8 -*-
"""配置、体检、定时任务清单、截止时刻、运行锁、通知、目录约定。全部在隔离环境里，不读真实配置。"""
from __future__ import annotations

import contextlib
import datetime as dt
import io
import json
import os
import unittest
from unittest import mock

from common import DAY, REPO, Isolated

import jobs  # noqa: E402
import run_line  # noqa: E402
import wxl_config as wc  # noqa: E402
import wxl_core as core  # noqa: E402

CST = wc.CST


def at(h, m=0, day="2026-03-04"):
    return dt.datetime.strptime(day, "%Y-%m-%d").replace(hour=h, minute=m, tzinfo=CST)


class Args:
    def __init__(self, **kw):
        self.auto = self.date = self.until = self.deadline = None
        self.__dict__.update(kw)


class TestDefaults(unittest.TestCase):
    def test_not_installed_by_default(self):
        with Isolated():
            self.assertEqual(wc.mode(), "")
            self.assertFalse(wc.enabled())
            self.assertEqual(wc.self_ids(), [])
            self.assertEqual(wc.self_nick(), "")
            self.assertEqual(wc.retention_days(), 15)
            self.assertEqual(wc.group_rules()["mode"], "involved")
            self.assertEqual(wc.remote()["ssh"], "ssh")
            self.assertEqual(wc.decrypt_dir(), "")

    def test_unknown_mode_counts_as_not_installed(self):
        with Isolated(mode="cloud"):
            self.assertEqual(wc.mode(), "")
            self.assertEqual(wc.check()[0][0], wc.BAD)

    def test_values_from_environment(self):
        env = {"PR__OWNER__WECHAT__WXIDS": '["wxid_a", " "]', "PR__OWNER__WECHAT__NICK": " 阿林 ", "PR__RETENTION__WECHAT_DAYS": "7"}
        with Isolated(env=env, mode="Remote", ad_words_extra=["青铜礼包", ""], **{"group.exclude": ["吹水群"], "group.mode": "none", "remote.port": "2200"}):
            self.assertEqual(wc.mode(), "remote")
            self.assertEqual(wc.self_ids(), ["wxid_a"])
            self.assertEqual(wc.self_nick(), "阿林")
            self.assertEqual(wc.retention_days(), 7)
            self.assertEqual(wc.ad_words_extra(), ["青铜礼包"])
            self.assertEqual((wc.group_rules()["mode"], wc.group_rules()["exclude"]), ("none", ["吹水群"]))
            self.assertEqual(wc.remote()["port"], 2200)

    def test_bad_retention_is_caught_by_config_loader_and_by_accessor(self):
        import prconfig
        with Isolated(env={"PR__RETENTION__WECHAT_DAYS": "很多"}):
            with self.assertRaises(prconfig.ConfigError):       # 写错类型：加载配置时就报，不带病运行
                wc.retention_days()
        with Isolated():
            with mock.patch.object(wc.prconfig, "get", return_value="很多"):
                self.assertEqual(wc.retention_days(), 15)
            with mock.patch.object(wc.prconfig, "get", return_value=0):
                self.assertEqual(wc.retention_days(), 1)

    def test_local_defaults_are_under_localappdata(self):
        with Isolated(mode="local", env={"LOCALAPPDATA": r"D:\Users\x\AppData\Local"}):
            self.assertEqual(wc.decrypt_dir(), r"D:\Users\x\AppData\Local\DailyPilot\wechat-decrypt")
            self.assertTrue(wc.python_exe().endswith(r"\.venv\Scripts\python.exe"))

    def test_every_leaf_key_has_a_help_entry(self):
        import prconfig
        def leaves(d, pre=""):
            for k, v in d.items():
                if isinstance(v, dict) and v:
                    yield from leaves(v, pre + k + ".")
                else:
                    yield pre + k
        missing = [k for k in leaves(prconfig.DEFAULTS["wechat"], "wechat.") if k not in prconfig.HELP]
        self.assertEqual(missing, [])


class TestVoice(unittest.TestCase):
    def test_needs_switch_and_key(self):
        with Isolated(env={"MINIMAX_API_KEY": "k"}):
            self.assertEqual(wc.voice_wanted(), (True, ""))
        with Isolated(env={"MINIMAX_API_KEY": "k"}, voice=False):
            ok, why = wc.voice_wanted()
            self.assertFalse(ok)
            self.assertIn("关着", why)
        with Isolated():
            ok, why = wc.voice_wanted()
            self.assertFalse(ok)
            self.assertIn("MINIMAX_API_KEY", why)


class TestPaths(unittest.TestCase):
    def test_delivery_layout_matches_what_the_organizer_reads(self):
        with Isolated() as e:
            self.assertEqual(wc.line_dir(), e.data / "个人记录" / "微信")
            self.assertEqual(wc.inbox_dir(), e.data / "个人记录" / "时间线" / "inbox" / "微信")
            self.assertEqual(core.raw_dir(DAY), e.data / "个人记录" / "微信" / "原料" / DAY)
            self.assertEqual(core.LINE, wc.line_dir())          # 模块级的 LINE / INBOX 现算，随配置走
            self.assertEqual(core.INBOX, wc.inbox_dir())
            self.assertIsNone(core.VAULT)

    def test_no_data_root_is_a_clear_error(self):
        with Isolated():
            os.environ["PR__PATHS__DATA_ROOT"] = ""
            import prconfig
            prconfig.reload()
            with self.assertRaises(wc.NotConfigured):
                wc.base_dir()
            with self.assertRaises(SystemExit):
                core.LINE

    def test_mount_only_required_under_volumes(self):
        with Isolated():
            os.environ.pop("PR__PATHS__REQUIRE_MOUNT")
            import prconfig
            prconfig.reload()
            self.assertFalse(wc.need_mount())
            os.environ["PR__PATHS__DATA_ROOT"] = "/Volumes/nodisk-xyz"
            prconfig.reload()
            self.assertTrue(wc.need_mount())
            with self.assertRaises(SystemExit) as cm:
                core.need_disk()
            self.assertIn("没插", str(cm.exception))

    def test_need_disk_creates_data_root(self):
        with Isolated() as e:
            os.environ["PR__PATHS__DATA_ROOT"] = str(e.tmp / "新建的盘")
            import prconfig
            prconfig.reload()
            core.need_disk()
            self.assertTrue((e.tmp / "新建的盘").is_dir())

    def test_write_json_uses_lf(self):
        with Isolated() as e:
            p = e.tmp / "x.json"
            core.write_json(p, {"a": ["中文"]}, indent=1)
            self.assertNotIn(b"\r", p.read_bytes())
            self.assertEqual(json.loads(p.read_text(encoding="utf-8")), {"a": ["中文"]})


class TestCheck(unittest.TestCase):
    def levels(self):
        return [lv for lv, _ in wc.check()]

    def test_disabled_is_a_single_skip(self):
        with Isolated():
            self.assertEqual(wc.check(), [(wc.SKIP, wc.check()[0][1])])
            self.assertIn("没装", wc.check()[0][1])

    def test_remote_without_host_is_red(self):
        with Isolated(mode="remote"):
            items = wc.check()
            self.assertTrue(any(lv == wc.BAD and "remote.host" in t for lv, t in items))
            self.assertTrue(any(lv == wc.BAD and "decrypt_dir" in t for lv, t in items))

    def test_remote_complete_has_no_static_red(self):
        with Isolated(mode="remote", decrypt_dir=r"C:\w", **{"remote.host": "winpc"}), mock.patch("shutil.which", return_value="/usr/bin/ssh"):
            items = wc.check()
            self.assertTrue(any(lv == wc.OK and "winpc" in t for lv, t in items))
            self.assertFalse([t for lv, t in items if lv == wc.BAD and ("host" in t or "decrypt_dir" in t or "ssh" in t)])
            self.assertTrue(any(lv == wc.WARN and "--live" in t for lv, t in items))

    def test_missing_ssh_binary_is_red(self):
        with Isolated(mode="remote", decrypt_dir=r"C:\w", **{"remote.host": "winpc"}), mock.patch("shutil.which", return_value=None):
            self.assertTrue(any(lv == wc.BAD and "OpenSSH" in t for lv, t in wc.check()))

    def test_local_on_non_windows_is_red(self):
        with Isolated(mode="local"), mock.patch.object(wc, "is_windows", return_value=False):
            self.assertTrue(any(lv == wc.BAD and "Windows" in t for lv, t in wc.check()))

    def test_check_command_exit_codes(self):
        with Isolated(mode="remote"), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(run_line.check_cmd(False), 1)
        with Isolated(), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(run_line.check_cmd(False), 0)


class TestSchedule(unittest.TestCase):
    def test_default_times(self):
        with Isolated():
            self.assertEqual([wc.sched_minutes(k) for k in ("am_pre", "am_final", "guard_am", "am_retry", "night", "guard_night")],
                             [11 * 60 + 50, 12 * 60 + 30, 12 * 60 + 46, 13 * 60 + 55, 40, 100])
            self.assertEqual(wc.sched("night_retry"), ["01:10", "03:10", "06:10"])

    def test_bad_value_falls_back(self):
        with Isolated(env={"PR__SCHEDULE__LINES__WECHAT__NIGHT": "半夜"}):
            self.assertEqual(wc.sched_minutes("night"), 40)

    def test_deadlines_with_default_times_equal_the_original_constants(self):
        with Isolated():
            now = at(12)
            self.assertEqual(run_line.guard_after("guard-am", now), at(12, 25))
            self.assertEqual(run_line.guard_after("guard-night", now), at(0, 30))
            for auto, expect in (("am-pre", at(12, 5)), ("am-final", at(12, 43)), ("night", at(1, 35))):
                with mock.patch("time.time", return_value=expect.timestamp() - 3600):
                    plan = run_line.resolve(Args(auto=auto), now)
                self.assertEqual(dt.datetime.fromtimestamp(plan["deadline"], CST), expect, auto)

    def test_deadlines_follow_configured_times(self):
        with Isolated(env={"PR__SCHEDULE__LINES__WECHAT__NIGHT": "02:00", "PR__SCHEDULE__LINES__WECHAT__AM_FINAL": "11:00"}):
            now = at(5)
            self.assertEqual(run_line.guard_after("guard-night", now), at(1, 50))
            self.assertEqual(run_line.guard_after("guard-am", now), at(10, 55))
            with mock.patch("time.time", return_value=at(0).timestamp()):
                plan = run_line.resolve(Args(auto="night"), now)
            self.assertEqual(dt.datetime.fromtimestamp(plan["deadline"], CST), at(2, 55))

    def test_resolve_dates(self):
        with Isolated():
            now = at(0, 41)
            plan = run_line.resolve(Args(auto="night"), now)
            self.assertEqual((plan["action"], plan["day"], plan["until"]), ("run", "2026-03-03", None))
            plan = run_line.resolve(Args(auto="am-final"), at(12, 30))
            self.assertEqual((plan["day"], plan["until"]), ("2026-03-04", "12:30"))
            plan = run_line.resolve(Args(auto="guard-am"), now)
            self.assertEqual(plan["action"], "guard")
            plan = run_line.resolve(Args(date="2026-02-01", until="09:30", deadline="10:00"), now)
            self.assertEqual((plan["label"], plan["day"], plan["until"]), ("manual", "2026-02-01", "09:30"))
            self.assertEqual(dt.datetime.fromtimestamp(plan["deadline"], CST), at(10, 0))

    def test_night_retry_skips_when_yesterday_is_delivered(self):
        with Isolated() as e:
            day = "2026-03-03"
            (e.line / "覆盖").mkdir(parents=True)
            (e.line / "摘要").mkdir()
            cov = {"status": "complete", "covered_until": "24:00", "generated_at": "2026-03-04T00:50:00+08:00", "errors": [], "summary": {"fallback": []}, "voice": {}}
            (e.line / "覆盖" / f"{day}.json").write_text(json.dumps(cov), encoding="utf-8")
            plan = run_line.resolve(Args(auto="night-retry"), at(1, 10))
            self.assertEqual(plan["action"], "run", "有覆盖说明但没有摘要文件：不算交齐")
            (e.line / "摘要" / f"{day}.md").write_text("x", encoding="utf-8")
            plan = run_line.resolve(Args(auto="night-retry"), at(1, 10))
            self.assertEqual(plan["action"], "skip")
            cov["summary"]["fallback"] = ["小周"]
            (e.line / "覆盖" / f"{day}.json").write_text(json.dumps(cov), encoding="utf-8")
            self.assertEqual(run_line.resolve(Args(auto="night-retry"), at(1, 10))["action"], "run")

    def test_needs_retry(self):
        ok = {"status": "complete", "covered_until": "24:00", "errors": [], "summary": {}, "voice": {}}
        self.assertFalse(run_line.needs_retry(ok))
        self.assertTrue(run_line.needs_retry(None))
        self.assertTrue(run_line.needs_retry({**ok, "status": "blocked"}))
        self.assertTrue(run_line.needs_retry({**ok, "covered_until": "12:00"}))
        self.assertFalse(run_line.needs_retry({**ok, "covered_until": "12:00"}, want_until=None))
        self.assertTrue(run_line.needs_retry({**ok, "errors": [{"stage": "asr"}]}))
        self.assertTrue(run_line.needs_retry({**ok, "voice": {"missing": 1}}))
        self.assertTrue(run_line.needs_retry({**ok, "summary": {"link": "failed"}}))


class TestJobs(unittest.TestCase):
    def test_nine_jobs_with_default_times(self):
        with Isolated(mode="remote"):
            js = jobs.jobs()
        self.assertEqual([(j["name"], j["at"]) for j in js],
                         [("am-pre", "11:50"), ("am-final", "12:30"), ("guard-am", "12:46"), ("night", "00:40"), ("night-retry", "01:10"),
                          ("night-retry2", "03:10"), ("night-retry3", "06:10"), ("am-retry", "13:55"), ("guard-night", "01:40")])
        self.assertTrue(all(j["enabled"] and j["line"] == "微信" and j["argv"][0] == "--auto" for j in js))
        self.assertEqual({j["argv"][1] for j in js}, {"am-pre", "am-final", "guard-am", "night", "night-retry", "am-retry", "guard-night"})

    def test_all_disabled_when_not_installed(self):
        with Isolated():
            self.assertFalse(any(j["enabled"] for j in jobs.jobs()))

    def test_argv_values_are_accepted_by_run_line(self):
        import argparse
        choices = {"am-pre", "am-final", "am-retry", "night", "night-retry", "guard-am", "guard-night"}
        with Isolated(mode="local"):
            self.assertLessEqual({j["argv"][1] for j in jobs.jobs()}, choices)

    def test_ordering_against_the_organizer(self):
        """微信线的任务要排在整理读取它之前：中午的交付 12:45 前、夜里的 01:45 前要齐（整理读取窗口见 jobs.py 文件头）。"""
        with Isolated(mode="remote"):
            t = {j["name"]: j["at"] for j in jobs.jobs()}
        self.assertLess(t["am-pre"], t["am-final"])
        self.assertLess(t["am-final"], t["guard-am"])
        self.assertLess(t["night"], t["guard-night"])
        self.assertLess(t["night-retry"], t["night-retry2"])
        self.assertLess(t["night-retry2"], t["night-retry3"])

    def test_custom_retry_list_may_be_shorter(self):
        with Isolated(mode="remote", env={"PR__SCHEDULE__LINES__WECHAT__NIGHT_RETRY": '["02:00"]'}):
            names = [j["name"] for j in jobs.jobs()]
        self.assertIn("night-retry", names)
        self.assertNotIn("night-retry2", names)


class TestRunLock(unittest.TestCase):
    def test_second_holder_is_refused_until_release(self):
        with Isolated() as e:
            a, b = core.RunLock(), core.RunLock()
            self.assertEqual(a.path, e.state / "wxl-run.lock")
            self.assertTrue(a.try_acquire())
            self.assertFalse(b.try_acquire())
            self.assertFalse(b.acquire(wait=0, nap=0))
            a.release()
            self.assertTrue(b.try_acquire())
            b.release()

    def test_acquire_gives_up_at_deadline(self):
        import time
        with Isolated():
            a, b = core.RunLock(), core.RunLock()
            a.try_acquire()
            with mock.patch("time.sleep", lambda s: None):
                self.assertFalse(b.acquire(wait=600, deadline=time.time() - 1))
            a.release()


class TestNotify(unittest.TestCase):
    def test_file_kind_writes_outbox(self):
        with Isolated() as e, contextlib.redirect_stdout(io.StringIO()):
            run_line.notify("【微信线】出事了", "key-1")
            files = list((e.state / "outbox").glob("*.md"))
            self.assertEqual(len(files), 1)
            self.assertEqual(files[0].read_text(encoding="utf-8"), "【微信线】出事了\n")

    def test_none_kind_sends_nothing(self):
        with Isolated() as e, contextlib.redirect_stdout(io.StringIO()):
            os.environ["PR__NOTIFY__KIND"] = "none"
            import prconfig
            prconfig.reload()
            with mock.patch("subprocess.run", side_effect=AssertionError("不该起进程")):
                run_line.notify("x", "k")
            self.assertFalse((e.state / "outbox").exists())

    def test_lark_kind_without_target_does_not_crash(self):
        with Isolated() as e, contextlib.redirect_stdout(io.StringIO()):
            os.environ["PR__NOTIFY__KIND"] = "lark"
            import prconfig
            prconfig.reload()
            with mock.patch("subprocess.run", side_effect=AssertionError("没配收件人就不该发")):
                run_line.notify("x", "k")


class TestGuard(unittest.TestCase):
    def test_guard_reports_missing_delivery(self):
        with Isolated() as e, contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(run_line.guard("guard-night"), 2)
            self.assertEqual(len(list((e.state / "outbox").glob("*.md"))), 1)

    def test_guard_accepts_fresh_complete_delivery(self):
        with Isolated(), contextlib.redirect_stdout(io.StringIO()) as out:
            now = dt.datetime.now(CST)
            day = (now - dt.timedelta(days=1)).strftime("%Y-%m-%d")
            (core.LINE / "覆盖").mkdir(parents=True)
            (core.LINE / "摘要").mkdir(parents=True)
            (core.LINE / "覆盖" / f"{day}.json").write_text(json.dumps({"status": "complete", "covered_until": "24:00", "generated_at": now.isoformat(timespec="seconds")}), encoding="utf-8")
            (core.LINE / "摘要" / f"{day}.md").write_text("x", encoding="utf-8")
            with mock.patch.object(run_line, "guard_after", return_value=now - dt.timedelta(hours=1)):
                self.assertEqual(run_line.guard("guard-night"), 0)


class TestNoPersonalData(unittest.TestCase):
    """代码和样例里不能留作者自己的标识（词表在仓库外，这里只验几个通用的形状）。"""

    def test_no_hardcoded_hosts_or_wxids_in_sources(self):
        import re
        pat = re.compile(r"wxid_[a-z0-9]{10,}|ou_[0-9a-f]{32}|\b(?:\d{1,3}\.){3}\d{1,3}\b|/Users/(?!x\b)[a-z]+/|C:\\\\?Users\\\\?(?!x\b|linzhi\b|a\b)[A-Za-z]+")
        hits = []
        for f in list((REPO / "wechat_line").rglob("*.py")) + list((REPO / "wechat_line").rglob("*.json")):
            if "tests" in f.parts and f.name.startswith("test_"):
                continue
            for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
                if pat.search(line):
                    hits.append(f"{f.relative_to(REPO)}:{n}: {line.strip()[:100]}")
        self.assertEqual(hits, [])


if __name__ == "__main__":
    unittest.main()
