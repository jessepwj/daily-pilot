"""渲染器测试：launchd plist 能被 plistlib 读、字段对；Windows 任务 XML 结构对、能被 XML 解析器读；crontab 行；
install / remove / status 的流程用假的 run 函数走一遍（不碰真的 launchd / 任务计划）。
  cd scripts && python3 -m sched.test_sched_render
"""
import os
import plistlib
import unittest
import xml.etree.ElementTree as ET

from . import cron, launchd, scheduler, winsched
from . import jobs as J
from .testkit import Tmp, mkcfg, mkctx

NS = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}


class FakeRun:
    """记录命令的假 run；handlers：argv 前缀 → (rc, out, err)。"""

    def __init__(self, handlers=None):
        self.calls = []
        self.handlers = handlers or {}

    def __call__(self, argv, timeout=60):
        self.calls.append(list(argv))
        for pre, ret in self.handlers.items():
            if " ".join(argv).startswith(pre):
                return ret(argv) if callable(ret) else ret
        return 0, "", ""


class Base(unittest.TestCase):
    def setUp(self):
        self.t = Tmp().__enter__()
        self.addCleanup(self.t.__exit__)
        self.cfg = mkcfg(self.t.path, {"lines": {"phone": True, "app": True, "glasses": True, "pc": True, "wechat": True}})
        self.by = {j.name: j for j in J.build_jobs(self.cfg)}


class LaunchdTest(Base):
    def ctx(self):
        return mkctx(self.cfg, "macos")

    def test_all_plists_parse(self):
        ctx = self.ctx()
        for j in self.by.values():
            d = plistlib.loads(launchd.render(j, ctx))
            self.assertEqual(d["Label"], f"app.dailypilot.full.{j.name}")
            self.assertEqual(d["ProgramArguments"], [ctx.python, ctx.entry, "run", j.name], "定时任务只能调 daily-pilot full run <job>")
            self.assertEqual(d["WorkingDirectory"], ctx.repo)
            self.assertTrue(d["StandardOutPath"].startswith(os.path.join(self.t.path, "data", "logs")), "日志要写在数据目录下")
            self.assertEqual(d["StandardOutPath"], d["StandardErrorPath"])
            self.assertEqual(d["EnvironmentVariables"]["RIZHI_SCHEDULED"], "1")
            self.assertIn("PATH", d["EnvironmentVariables"])
            self.assertFalse(d["ProgramArguments"][0].endswith("bash") or d["ProgramArguments"][0].endswith("/sh"), "不能经 /bin/bash（隐私保护）")

    def test_triggers(self):
        ctx = self.ctx()
        d = lambda n: plistlib.loads(launchd.render(self.by[n], ctx))   # noqa: E731
        self.assertEqual(d("understand-noon")["StartCalendarInterval"], {"Hour": 13, "Minute": 0})
        self.assertEqual(d("understand-noon-retry")["StartCalendarInterval"],
                         [{"Hour": 14, "Minute": 47}, {"Hour": 15, "Minute": 17}, {"Hour": 15, "Minute": 47}])
        self.assertEqual(d("phone-collect")["StartCalendarInterval"], {"Minute": 55})
        self.assertEqual(d("app-pull")["StartInterval"], 3600)
        self.assertNotIn("RunAtLoad", d("app-pull"))
        self.assertTrue(d("app-watch")["RunAtLoad"])
        tl = d("tl-serve")
        self.assertTrue(tl["KeepAlive"] and tl["RunAtLoad"])
        self.assertEqual(tl["ThrottleInterval"], 10)

    def test_label_prefix_configurable(self):
        cfg = mkcfg(self.t.path, {"launchd": {"label_prefix": "org.example.rz"}})
        ctx = mkctx(cfg, "macos")
        self.assertEqual(plistlib.loads(launchd.render(self.by["dispatch"], ctx))["Label"], "org.example.rz.dispatch")
        # 没显式配时一律用 app.dailypilot.full，不管配置模块的缺省值是什么（免得和别的项目已装的任务撞名）
        self.assertEqual(mkctx(self.cfg, "macos").prefix, "app.dailypilot.full")

    def test_render_is_deterministic(self):
        ctx = self.ctx()
        self.assertEqual(launchd.render(self.by["dispatch"], ctx), launchd.render(self.by["dispatch"], ctx))

    def test_pr_config_baked_into_plist(self):
        ctx = self.ctx()
        self.assertIn("PR_CONFIG", ctx.env, "测试里 PR_CONFIG 指向了临时配置；plist 也要带上，定时任务才读同一份")

    def test_install_remove_status_flow(self):
        ctx = self.ctx()
        ctx.agents_dir = os.path.join(self.t.path, "LaunchAgents")
        fake = FakeRun({"launchctl list": (0, "PID\tStatus\tLabel\n-\t0\tapp.dailypilot.full.dispatch\n123\t-\tapp.dailypilot.full.tl-serve\n", "")})
        j = self.by["dispatch"]
        ok, msg = launchd.install(j, ctx, run=fake, uid=501)
        self.assertTrue(ok, msg)
        path = launchd.plist_path(j, ctx)
        self.assertTrue(os.path.isfile(path))
        verbs = [c[:2] for c in fake.calls]
        self.assertEqual(verbs, [["plutil", "-lint"], ["launchctl", "bootout"], ["launchctl", "enable"], ["launchctl", "bootstrap"]],
                         "先 bootout 再 bootstrap，分成两条命令")
        self.assertEqual(fake.calls[1][2], "gui/501/app.dailypilot.full.dispatch")
        st = launchd.status([j, self.by["tl-serve"], self.by["app-pull"]], ctx, run=fake)
        self.assertTrue(st["dispatch"]["installed"] and st["dispatch"]["loaded"] and st["dispatch"]["current"])
        self.assertEqual(st["dispatch"]["last_exit"], "0")
        self.assertFalse(st["tl-serve"]["installed"])
        self.assertEqual(st["tl-serve"]["pid"], "123")
        self.assertFalse(st["app-pull"]["loaded"])
        with open(path, "ab") as f:                                     # 手改过 → current=False
            f.write(b"\n")
        self.assertFalse(launchd.status([j], ctx, run=fake)["dispatch"]["current"])
        ok, msg = launchd.remove(j, ctx, run=fake, uid=501)
        self.assertTrue(ok)
        self.assertFalse(os.path.exists(path))

    def test_bootstrap_failure_reported(self):
        ctx = self.ctx()
        ctx.agents_dir = os.path.join(self.t.path, "LaunchAgents")
        fake = FakeRun({"launchctl bootstrap": (5, "", "Bootstrap failed: 5: Input/output error")})
        ok, msg = launchd.install(self.by["dispatch"], ctx, run=fake, uid=501)
        self.assertFalse(ok)
        self.assertIn("bootstrap", msg)

    def test_plutil_lint_failure_stops_before_launchctl(self):
        ctx = self.ctx()
        ctx.agents_dir = os.path.join(self.t.path, "LaunchAgents")
        fake = FakeRun({"plutil": (1, "", "bad")})
        ok, _ = launchd.install(self.by["dispatch"], ctx, run=fake, uid=501)
        self.assertFalse(ok)
        self.assertEqual([c[0] for c in fake.calls], ["plutil"])


class WindowsTest(Base):
    def ctx(self):
        return mkctx(self.cfg, "windows")

    def parse(self, job):
        return ET.fromstring(winsched.render(job, self.ctx()))

    def test_all_xml_parse_and_structure(self):
        for j in self.by.values():
            xml = winsched.render(j, self.ctx())
            root = ET.fromstring(xml)
            self.assertEqual(root.tag, "{%s}Task" % NS["t"])
            ctxt = self.ctx()
            ex = root.find("t:Actions/t:Exec", NS)
            self.assertEqual(ex.findtext("t:Command", namespaces=NS), ctxt.python)
            args = ex.findtext("t:Arguments", namespaces=NS)
            self.assertTrue(args.endswith(f"run {j.name}"), args)
            self.assertIn("full.py", args)
            self.assertEqual(ex.findtext("t:WorkingDirectory", namespaces=NS), ctxt.repo, "要写清工作目录")
            st = root.find("t:Settings", NS)
            self.assertEqual(st.findtext("t:DisallowStartIfOnBatteries", namespaces=NS), "false", "电池时也要跑")
            self.assertEqual(st.findtext("t:StopIfGoingOnBatteries", namespaces=NS), "false")
            self.assertEqual(st.findtext("t:RunOnlyIfNetworkAvailable", namespaces=NS), "true" if j.net else "false")
            self.assertEqual(st.findtext("t:StartWhenAvailable", namespaces=NS), "true")
            self.assertEqual(st.findtext("t:MultipleInstancesPolicy", namespaces=NS), "IgnoreNew")
            self.assertEqual(root.findtext("t:RegistrationInfo/t:URI", namespaces=NS), f"\\app.dailypilot.full\\{j.name}")
            pr = root.find("t:Principals/t:Principal", NS)
            self.assertEqual(pr.findtext("t:LogonType", namespaces=NS), "InteractiveToken")
            self.assertEqual(pr.findtext("t:RunLevel", namespaces=NS), "LeastPrivilege", "不要管理员权限")
            self.assertTrue(len(root.find("t:Triggers", NS)) >= 1)
            # 编码：schtasks /XML 认 UTF-16，带 BOM
            raw = winsched.xml_bytes(xml)
            self.assertTrue(raw[:2] in (b"\xff\xfe", b"\xfe\xff"))
            self.assertEqual(ET.fromstring(raw).tag, root.tag)

    def test_triggers(self):
        def trig(n):
            return self.parse(self.by[n]).find("t:Triggers", NS)
        cal = trig("understand-noon-retry")
        self.assertEqual([c.findtext("t:StartBoundary", namespaces=NS)[-8:-3] for c in cal.findall("t:CalendarTrigger", NS)], ["14:47", "15:17", "15:47"])
        self.assertEqual(cal.find("t:CalendarTrigger/t:ScheduleByDay/t:DaysInterval", NS).text, "1")
        one = trig("understand-noon").find("t:CalendarTrigger", NS)
        self.assertEqual(one.findtext("t:StartBoundary", namespaces=NS)[-8:-3], "13:00")
        rep = trig("app-watch").find("t:TimeTrigger/t:Repetition", NS)
        self.assertEqual(rep.findtext("t:Interval", namespaces=NS), "PT10M")
        self.assertEqual(rep.findtext("t:StopAtDurationEnd", namespaces=NS), "false")
        self.assertEqual(trig("app-pull").find("t:TimeTrigger/t:Repetition/t:Interval", NS).text, "PT1H")
        self.assertEqual(trig("phone-wifi-pull").find("t:TimeTrigger/t:Repetition/t:Interval", NS).text, "PT2H")
        hourly = trig("phone-collect").find("t:TimeTrigger", NS)
        self.assertEqual(hourly.findtext("t:Repetition/t:Interval", namespaces=NS), "PT1H")
        self.assertEqual(hourly.findtext("t:StartBoundary", namespaces=NS)[-8:-3], "00:55")
        self.assertEqual(trig("phone-rec-resume").find("t:TimeTrigger/t:Repetition/t:Interval", NS).text, "PT1M")
        self.assertEqual(trig("tl-serve").find("t:TimeTrigger/t:Repetition/t:Interval", NS).text, "PT5M")
        for n in self.by:           # 不用 LogonTrigger（普通用户装登录触发器常被拒绝）
            self.assertIsNone(trig(n).find("t:LogonTrigger", NS), n)

    def test_service_has_no_time_limit(self):
        self.assertEqual(self.parse(self.by["tl-serve"]).findtext("t:Settings/t:ExecutionTimeLimit", namespaces=NS), "PT0S")
        self.assertEqual(self.parse(self.by["dispatch"]).findtext("t:Settings/t:ExecutionTimeLimit", namespaces=NS), "PT72H")

    def test_iso_duration_and_minutes(self):
        self.assertEqual(winsched.iso_duration(1), "PT1M")
        self.assertEqual(winsched.iso_duration(60), "PT1H")
        self.assertEqual(winsched.iso_duration(90), "PT1H30M")
        self.assertEqual(winsched.iso_duration(120), "PT2H")
        self.assertEqual(winsched.interval_minutes(30), 1)
        self.assertEqual(winsched.interval_minutes(180), 3)
        self.assertEqual(winsched.interval_minutes(61), 2)

    def test_decode_command_output(self):
        """schtasks 的输出：UTF-8 / 纯英文 / 空都不乱；非 UTF-8（中文 Windows 的 GBK）在 Windows 上按 OEM 代码页解，别处至少不抛。"""
        self.assertEqual(winsched._decode("错误：拒绝访问".encode("utf-8")), "错误：拒绝访问")
        self.assertEqual(winsched._decode(b"ERROR: access denied"), "ERROR: access denied")
        self.assertEqual(winsched._decode(None), "")
        self.assertEqual(winsched._decode(b""), "")
        self.assertIsInstance(winsched._decode("拒绝访问".encode("gbk")), str)

    def test_paths_with_spaces_and_xml_escape(self):
        ctx = mkctx(self.cfg, "windows", repo=os.path.join(self.t.path, "My & Repo <x>"), python=r"C:\Program Files\Python313\python.exe")
        root = ET.fromstring(winsched.render(self.by["dispatch"], ctx))
        ex = root.find("t:Actions/t:Exec", NS)
        self.assertEqual(ex.findtext("t:Command", namespaces=NS), r"C:\Program Files\Python313\python.exe")
        self.assertTrue(ex.findtext("t:Arguments", namespaces=NS).startswith('"'), "含空格的路径要加引号")
        self.assertIn("My & Repo <x>", ex.findtext("t:WorkingDirectory", namespaces=NS))

    def test_pythonw_preferred(self):
        d = os.path.join(self.t.path, "py")
        os.makedirs(d)
        for n in ("python.exe", "pythonw.exe"):
            with open(os.path.join(d, n), "w"):
                pass
        ctx = mkctx(self.cfg, "windows", python=os.path.join(d, "python.exe"))
        root = ET.fromstring(winsched.render(self.by["dispatch"], ctx))
        self.assertTrue(root.findtext("t:Actions/t:Exec/t:Command", namespaces=NS).endswith("pythonw.exe"), "任务计划用 pythonw 起，不弹黑窗")

    def test_install_remove_commands(self):
        ctx = self.ctx()
        fake = FakeRun()
        ok, _ = winsched.install(self.by["tl-serve"], ctx, run=fake)
        self.assertTrue(ok)
        create = fake.calls[0]
        self.assertEqual(create[:5], ["schtasks", "/Create", "/TN", "\\app.dailypilot.full\\tl-serve", "/XML"])
        self.assertEqual(create[-1], "/F")
        self.assertEqual(fake.calls[1][:2], ["schtasks", "/Run"], "常驻任务装完立刻拉起来")
        fake2 = FakeRun()
        winsched.install(self.by["dispatch"], ctx, run=fake2)
        self.assertEqual(len(fake2.calls), 1)
        fake3 = FakeRun({"schtasks /Create": (1, "", "ERROR: Access is denied.")})
        ok, msg = winsched.install(self.by["dispatch"], ctx, run=fake3)
        self.assertFalse(ok)
        self.assertIn("Access is denied", msg)
        fake4 = FakeRun()
        ok, _ = winsched.remove(self.by["dispatch"], ctx, run=fake4)
        self.assertTrue(ok)
        self.assertEqual(fake4.calls[0], ["schtasks", "/End", "/TN", "\\app.dailypilot.full\\dispatch"], "先结束正在跑的实例，不然删了任务它还在（常驻网页服务会变成孤儿进程）")
        self.assertEqual(fake4.calls[1], ["schtasks", "/Delete", "/TN", "\\app.dailypilot.full\\dispatch", "/F"])

    def test_parse_query_csv(self):
        ctx = self.ctx()
        csv_text = ('"PC","\\app.dailypilot.full\\dispatch","2026/10/22 8:33:00","Ready","Interactive only","2026/10/21 8:33:00","0","me","cmd","N/A"\n'
                    '"PC","\\Microsoft\\Windows\\Foo","N/A","Ready","x","N/A","0","me","cmd","N/A"\n'
                    '"PC","\\app.dailypilot.full\\tl-serve","N/A","Running","Interactive only","2026/10/21 8:30:00","267009","me","cmd","N/A"\n')
        q = winsched.parse_query_csv(csv_text, ctx)
        self.assertEqual(set(q), {"dispatch", "tl-serve"}, "只认 \\app.dailypilot.full\\ 文件夹下的")
        self.assertEqual(q["dispatch"]["last_result"], "0")
        self.assertEqual(q["tl-serve"]["status"], "Running")
        fake = FakeRun({"schtasks /Query": (0, csv_text, "")})
        st = winsched.status([self.by["dispatch"], self.by["app-pull"]], ctx, run=fake)
        self.assertTrue(st["dispatch"]["installed"])
        self.assertFalse(st["app-pull"]["installed"])


class CronAndSchedulerTest(Base):
    def test_cron_lines(self):
        ctx = mkctx(self.cfg, "linux")
        self.assertTrue(cron.render(self.by["understand-noon"], ctx).startswith("0 13 * * * "))
        self.assertEqual(len(cron.render(self.by["understand-noon-retry"], ctx).splitlines()), 3)
        self.assertTrue(cron.render(self.by["phone-collect"], ctx).startswith("55 * * * * "))
        self.assertTrue(cron.render(self.by["app-watch"], ctx).startswith("*/10 * * * * "))
        self.assertTrue(cron.render(self.by["phone-rec-resume"], ctx).startswith("* * * * * "))
        self.assertTrue(cron.render(self.by["phone-wifi-pull"], ctx).startswith("0 */2 * * * "))
        self.assertTrue(cron.render(self.by["tl-serve"], ctx).startswith("@reboot "))

    def test_preview_writes_nothing_by_default(self):
        ctx = mkctx(self.cfg, "macos")
        ctx.agents_dir = os.path.join(self.t.path, "LaunchAgents")
        rows = scheduler.preview(self.cfg, ctx)
        self.assertFalse(os.path.exists(ctx.agents_dir))
        self.assertTrue(any(r["action"] == "install" for r in rows))
        out = os.path.join(self.t.path, "out")
        rows = scheduler.preview(self.cfg, ctx, only=["dispatch"], out_dir=out)
        self.assertEqual(os.listdir(out), ["app.dailypilot.full.dispatch.plist"])
        with open(os.path.join(out, "app.dailypilot.full.dispatch.plist"), "rb") as f:
            plistlib.loads(f.read())

    def test_preview_all_platforms_cover_enabled_jobs(self):
        for plat in ("macos", "windows", "linux"):
            ctx = mkctx(self.cfg, plat)
            rows = scheduler.preview(self.cfg, ctx)
            on = [s.job.name for s in J.job_states(self.cfg, plat) if s.enabled]
            self.assertEqual([r["name"] for r in rows if r["action"] == "install"], on)
            self.assertGreater(len(on), 10, plat)

    def test_install_reconciles_disabled_lines(self):
        ctx = mkctx(self.cfg, "macos")
        ctx.agents_dir = os.path.join(self.t.path, "LaunchAgents")
        fake = FakeRun({"launchctl list": (0, "", "")})
        res = scheduler.install(self.cfg, ctx, run=fake)
        self.assertTrue(all(r["ok"] for r in res), res)
        self.assertTrue(os.path.isfile(os.path.join(ctx.agents_dir, "app.dailypilot.full.pc-midday.plist")))
        # 把电脑线关掉再装：它的 plist 要被卸掉
        cfg2 = mkcfg(self.t.path, {"lines": {"phone": True, "app": True, "pc": False}})
        res2 = scheduler.install(cfg2, ctx, run=fake)
        self.assertFalse(os.path.exists(os.path.join(ctx.agents_dir, "app.dailypilot.full.pc-midday.plist")))
        self.assertTrue(any(r["name"] == "pc-midday" and r["action"] == "remove" for r in res2))
        rows = scheduler.status(cfg2, ctx, run=fake)
        self.assertTrue(all(r["state"] != "未装" for r in rows if r["enabled"] and r["name"] != "glasses-pull"), rows)

    def test_only_unknown_job_is_error(self):
        ctx = mkctx(self.cfg, "macos")
        with self.assertRaises(ValueError):
            scheduler.preview(self.cfg, ctx, only=["nope"])

    def test_linux_install_refused(self):
        with self.assertRaises(ValueError):
            scheduler.install(self.cfg, mkctx(self.cfg, "linux"))

    def test_only_touches_own_prefix(self):
        """remove 只处理清单里的任务名，别人的（比如自用版的 com.* 标签）不看不碰。"""
        ctx = mkctx(self.cfg, "macos")
        ctx.agents_dir = os.path.join(self.t.path, "LaunchAgents")
        os.makedirs(ctx.agents_dir)
        foreign = os.path.join(ctx.agents_dir, "com.example.other-job.plist")
        with open(foreign, "w") as f:
            f.write("x")
        fake = FakeRun({"launchctl list": (0, "", "")})
        scheduler.install(self.cfg, ctx, run=fake)
        scheduler.remove(self.cfg, ctx, run=fake)
        self.assertTrue(os.path.exists(foreign))
        self.assertEqual([n for n in os.listdir(ctx.agents_dir) if n.startswith("app.dailypilot.full.")], [])
        self.assertTrue(all(not " ".join(c).startswith("launchctl bootout") or "app.dailypilot.full." in " ".join(c) for c in fake.calls))


if __name__ == "__main__":
    unittest.main()
