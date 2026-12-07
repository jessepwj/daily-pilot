"""Windows 真机验证（2026-10-21，真注册、真等触发再卸掉）发现的几处问题的回归测试：
任务计划里放不了环境变量（PR_CONFIG 得靠命令行带）、卸任务不结束正在跑的实例也不删空文件夹、卸载失败被说成「本来就没装」、
「上次结果」十进制数看着像报错、任务的用户没在桌面上登录时任务装得上却一次都不会跑（要在安装和体检里说清楚）。
全部用假的 schtasks，不碰真的任务计划。
  cd scripts && python3 -m sched.test_sched_winreal
"""
import os
import unittest
import xml.etree.ElementTree as ET
from unittest import mock

from . import doctor as D
from . import jobs as J
from . import plan as P
from . import scheduler, winsched
from .test_sched_render import NS, FakeRun
from .testkit import Tmp, mkcfg, mkctx

LINES = {"lines": {"phone": False, "app": False, "glasses": False, "pc": True, "wechat": False, "calls": False}}


def row(name, status="Ready", result="0"):
    return f'"PC","{name}","2026/10/22 8:33:00","{status}","Interactive only","2026/10/21 8:33:00","{result}","me","cmd","N/A"\n'


class Base(unittest.TestCase):
    def setUp(self):
        self.t = Tmp().__enter__()
        self.addCleanup(self.t.__exit__)
        self.cfg = mkcfg(self.t.path, LINES)
        self.by = {j.name: j for j in J.build_jobs(self.cfg)}
        self.ctx = mkctx(self.cfg, "windows")


class ConfigCarriedToTask(Base):
    def test_pr_config_is_on_the_command_line(self):
        """装的时候用 PR_CONFIG 指了另一份配置，任务计划里没有环境变量可放，只能写进命令行；不带的话任务读的是默认位置，数据会写到别处。"""
        cfg_path = self.ctx.env["PR_CONFIG"]
        for j in self.by.values():
            root = ET.fromstring(winsched.render(j, self.ctx))
            args = root.findtext("t:Actions/t:Exec/t:Arguments", namespaces=NS)
            self.assertIn("--config " + winsched.quote_arg(cfg_path), args, j.name)
            self.assertTrue(args.endswith(f"run {j.name}"), args)
            self.assertLess(args.index("--config"), args.index(" run "), "--config 是 full.py 的全局选项，要写在子命令 run 前面")

    def test_no_config_option_when_none_given(self):
        ctx = mkctx(self.cfg, "windows")
        ctx.env = {}
        args = ET.fromstring(winsched.render(self.by["dispatch"], ctx)).findtext("t:Actions/t:Exec/t:Arguments", namespaces=NS)
        self.assertNotIn("--config", args)

    def test_config_path_with_spaces_is_quoted(self):
        ctx = mkctx(self.cfg, "windows")
        ctx.env = {"PR_CONFIG": r"C:\Users\林 知\配置 文件.json"}
        args = ET.fromstring(winsched.render(self.by["dispatch"], ctx)).findtext("t:Actions/t:Exec/t:Arguments", namespaces=NS)
        self.assertIn('--config "C:\\Users\\林 知\\配置 文件.json" run dispatch', args)


class RemoveEndsRunningAndTidiesFolder(Base):
    def test_remove_ends_then_deletes_and_reports_failure(self):
        fake = FakeRun()
        ok, msg = winsched.remove(self.by["tl-serve"], self.ctx, run=fake)
        self.assertTrue(ok, msg)
        self.assertEqual([c[:2] for c in fake.calls], [["schtasks", "/End"], ["schtasks", "/Delete"]])
        bad = FakeRun({"schtasks /Delete": (1, "", "ERROR: Access is denied.")})
        ok, msg = winsched.remove(self.by["tl-serve"], self.ctx, run=bad)
        self.assertFalse(ok, "删不掉不能说成「本来就没装」")
        self.assertIn("Access is denied", msg)

    def test_empty_folder_deleted_but_not_one_with_tasks_or_when_query_fails(self):
        empty = FakeRun({"schtasks /Query": (0, row("\\Microsoft\\Windows\\Foo"), "")})
        self.assertIn("已删除", winsched.after_remove(self.ctx, run=empty))
        self.assertEqual(empty.calls[-1], ["schtasks", "/Delete", "/TN", "\\app.dailypilot.full", "/F"])
        busy = FakeRun({"schtasks /Query": (0, row("\\app.dailypilot.full\\someone-elses-task"), "")})
        self.assertEqual(winsched.after_remove(self.ctx, run=busy), "")
        self.assertEqual([c[1] for c in busy.calls], ["/Query"], "里面还有任务（哪怕不是 Daily Pilot 的）就不能删文件夹")
        broken = FakeRun({"schtasks /Query": (1, "", "ERROR")})
        self.assertEqual(winsched.after_remove(self.ctx, run=broken), "")
        self.assertEqual([c[1] for c in broken.calls], ["/Query"], "查不出来里面有什么，也不删")

    def test_scheduler_remove_cleans_folder_after_last_task(self):
        """全卸完后文件夹是空的就一起删；--only 卸一部分（剩下的还在）时不删。"""
        state = {"n": 0}

        def query(argv):
            state["n"] += 1
            return 0, (row("\\app.dailypilot.full\\dispatch") + row("\\app.dailypilot.full\\tl-serve") if state["n"] == 1 else ""), ""
        fake = FakeRun({"schtasks /Query": query})
        res = scheduler.remove(self.cfg, self.ctx, run=fake)
        self.assertEqual([r["action"] for r in res], ["remove", "remove", "cleanup"], res)
        self.assertTrue(all(r["ok"] for r in res))
        self.assertEqual(fake.calls[-1], ["schtasks", "/Delete", "/TN", "\\app.dailypilot.full", "/F"])
        left = FakeRun({"schtasks /Query": (0, row("\\app.dailypilot.full\\dispatch") + row("\\app.dailypilot.full\\tl-serve"), "")})
        res = scheduler.remove(self.cfg, self.ctx, only=["dispatch"], run=left)
        self.assertEqual([r["action"] for r in res], ["remove"])
        self.assertFalse(any(c[:3] == ["schtasks", "/Delete", "/TN"] and c[3] == "\\app.dailypilot.full" for c in left.calls))


class ResultText(Base):
    def test_describe_result(self):
        d = winsched.describe_result
        self.assertEqual(d("0"), "成功")
        self.assertIn("还没跑过", d("267011"))
        self.assertIn("正在运行", d("267009"))
        self.assertIn("被忽略", d("-2147020576"), "常驻任务每 5 分钟被重新触发一次，已在跑就忽略，上次结果是 0x800710E0，是正常的")
        self.assertIn("被忽略", d("2147946720"))
        self.assertEqual(d("1"), "退出码 1")
        self.assertEqual(d("N/A"), "N/A")
        self.assertEqual(d(""), "")

    def test_status_marks_running(self):
        fake = FakeRun({"schtasks /Query": (0, row("\\app.dailypilot.full\\tl-serve", "Running", "267009") + row("\\app.dailypilot.full\\dispatch"), "")})
        st = winsched.status([self.by["tl-serve"], self.by["dispatch"]], self.ctx, run=fake)
        self.assertTrue(st["tl-serve"]["running"])
        self.assertFalse(st["dispatch"]["running"])


class DesktopSession(Base):
    def test_session_problem(self):
        p = winsched.session_problem
        self.assertEqual(p(self.ctx, users=["PC\\林知"]), "")
        self.assertEqual(p(self.ctx, users=["pc\\林知", "PC\\小周"]), "", "用户名不分大小写，多人登录着也行")
        msg = p(self.ctx, users=["PC\\小周"])
        self.assertIn("PC\\林知", msg)
        self.assertIn("PC\\小周", msg)
        self.assertIn("SSH", msg)
        self.assertIn("一次都不会执行", msg)
        self.assertIn("没有人", p(self.ctx, users=[]))

    def test_unknown_or_skipped_is_not_a_problem(self):
        with mock.patch.object(winsched, "logged_on_users", return_value=None), mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("RIZHI_SKIP_SESSION_CHECK", None)
            self.assertEqual(winsched.session_problem(self.ctx), "", "查不出来不吓人")
        with mock.patch.object(winsched, "logged_on_users", return_value=["PC\\小周"]):
            with mock.patch.dict(os.environ, {"RIZHI_SKIP_SESSION_CHECK": "1"}):
                self.assertEqual(winsched.session_problem(self.ctx), "", "设了跳过就不现查")
            with mock.patch.dict(os.environ):
                os.environ.pop("RIZHI_SKIP_SESSION_CHECK", None)
                self.assertTrue(winsched.session_problem(self.ctx))
        ctx = mkctx(self.cfg, "windows", user="")
        self.assertEqual(winsched.session_problem(ctx, users=["PC\\小周"]), "", "任务没写用户（不该发生）就没法比")

    def test_logged_on_users_is_none_off_windows(self):
        with mock.patch.object(winsched.portable, "IS_WINDOWS", False):
            self.assertIsNone(winsched.logged_on_users())

    def test_doctor_is_red_when_task_user_is_not_at_the_desktop(self):
        rep = D.run_doctor(self.cfg, platform="windows", ctx=self.ctx, run=FakeRun({"schtasks /Query": (0, "", "")}), users=["PC\\小周"])
        reds = [t for g, lv, t in rep.items if g == "定时任务" and lv == "bad"]
        self.assertTrue(any("只在用户登录时运行" in t and "PC\\小周" in t and "一次都不会执行" in t for t in reds), reds)
        rep = D.run_doctor(self.cfg, platform="windows", ctx=self.ctx, run=FakeRun({"schtasks /Query": (0, "", "")}), users=["PC\\林知"])
        oks = [t for g, lv, t in rep.items if g == "定时任务" and lv == "ok"]
        self.assertTrue(any("仅登录时运行" in t for t in oks), oks)
        self.assertFalse(any("一次都不会执行" in t for g, lv, t in rep.items))


if __name__ == "__main__":
    unittest.main()
