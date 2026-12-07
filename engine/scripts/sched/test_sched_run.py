"""run 测试：用一个假的小脚本验证执行入口——退出码原样交回、输出进日志、运行记录、同一任务只跑一份、没启用就跳过、超时、环境变量。
不会跑任何真实任务（假仓库里只有一个 hello.py）。
  cd scripts && python3 -m sched.test_sched_run
"""
import io
import json
import os
import signal
import unittest

import portable
from . import jobs as J
from . import runner as R
from .testkit import Tmp, mkcfg

HELLO = r'''
import os, sys, time
print("参数:", sys.argv[1:])
print("PHONE_ID=" + os.environ.get("PHONE_ID", "(无)"), "UTF8=" + os.environ.get("PYTHONUTF8", ""), "JOB=" + os.environ.get("RIZHI_JOB", ""))
print("cwd=" + os.getcwd())
mode = sys.argv[1] if len(sys.argv) > 1 else ""
if mode == "sleep":
    time.sleep(60)
if mode == "crlf":
    sys.stdout.buffer.write(b"line1\r\nline2\r\n")
    sys.stdout.flush()
if mode == "sigterm":
    import signal
    os.kill(os.getpid(), signal.SIGTERM)
    time.sleep(5)
if mode == "fail":
    print("出错了", file=sys.stderr)
    sys.exit(3)
'''


class RunTest(unittest.TestCase):
    def setUp(self):
        self.t = Tmp().__enter__()
        self.addCleanup(self.t.__exit__)
        self.repo = os.path.join(self.t.path, "repo")
        os.makedirs(os.path.join(self.repo, "scripts"))
        with open(os.path.join(self.repo, "scripts", "hello.py"), "w", encoding="utf-8") as f:
            f.write(HELLO)
        self.devices_file = os.path.join(self.t.path, "devices.json")
        with open(self.devices_file, "w", encoding="utf-8") as f:       # 登记过一台手机（手机线的任务手机没登记时会跳过）
            json.dump({"main": {"name": "测试机", "label": "test-phone", "usb": "ABC123", "ts_ip": "", "lan": None, "size": [1080, 2400]}}, f)
        self.cfg = mkcfg(self.t.path, {"lines": {"phone": True}, "devices": {"default": "main", "file": self.devices_file}})
        self.log_dir = os.path.join(self.t.path, "data", "logs")
        os.environ.pop("RIZHI_SCHEDULED", None)

    def job(self, name="t-hello", line="phone", args=(), **kw):
        return J.Job(name, line, "测试任务", "scripts/hello.py", tuple(args), J.Trigger("calendar", times=((1, 0),)), **kw)

    def run_job(self, job, **kw):
        out = io.StringIO()
        rc = R.run_job(self.cfg, job, out=out, repo=self.repo, platform=kw.pop("platform", "macos"), **kw)
        return rc, out.getvalue()

    def log_text(self, name="t-hello"):
        with open(os.path.join(self.log_dir, f"{name}.log"), encoding="utf-8") as f:
            return f.read()

    def test_success_logs_and_records(self):
        rc, out = self.run_job(self.job(args=("a", "b")))
        self.assertEqual(rc, 0)
        self.assertIn("参数: ['a', 'b']", out, "手动跑时输出回显到终端")
        log = self.log_text()
        self.assertIn("参数: ['a', 'b']", log)
        self.assertIn("rizhi run t-hello", log)
        self.assertIn("结束 rc=0", log)
        self.assertIn("PHONE_ID=main", log, "设备来自配置 devices.default")
        self.assertIn("UTF8=1", log)
        self.assertIn("JOB=t-hello", log)
        cwd = log.split("cwd=")[1].split("\n")[0].strip()
        self.assertEqual(os.path.realpath(cwd), os.path.realpath(self.repo), "工作目录是仓库根")
        runs = R.read_runs(self.log_dir, "t-hello")
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0]["rc"], 0)
        self.assertEqual(runs[0]["job"], "t-hello")

    def test_exit_code_passed_through(self):
        rc, out = self.run_job(self.job(args=("fail",)))
        self.assertEqual(rc, 3)
        self.assertIn("出错了", self.log_text(), "标准错误也进日志")
        self.assertEqual(R.read_runs(self.log_dir, "t-hello")[-1]["rc"], 3)

    def test_crlf_output_is_not_doubled_in_log(self):
        """脚本输出 \\r\\n（Windows 上 print 就是）：日志里不能变成 \\r\\r\\n，读出来也不能多出空行。"""
        rc, out = self.run_job(self.job(args=("crlf",)))
        self.assertEqual(rc, 0)
        with open(os.path.join(self.log_dir, "t-hello.log"), "rb") as f:
            raw = f.read()
        self.assertNotIn(b"\r\r\n", raw)
        self.assertIn("line1\nline2\n", self.log_text(), "两行紧挨着，中间没有空行")

    def test_extra_args_appended(self):
        rc, out = self.run_job(self.job(args=("x",)), extra=("--force", "--day", "2026-10-20"))
        self.assertIn("['x', '--force', '--day', '2026-10-20']", out)

    def test_disabled_line_is_skipped_unless_forced(self):
        j = self.job(line="glasses")
        rc, out = self.run_job(j)
        self.assertEqual(rc, 0)
        self.assertIn("跳过", out)
        self.assertNotIn("参数:", out)
        rec = R.read_runs(self.log_dir, "t-hello")[-1]
        self.assertTrue(rec.get("skipped"))
        rc, out = self.run_job(j, force=True)
        self.assertIn("参数:", out)

    def test_phone_line_without_registered_phone_skips_and_is_not_success(self):
        """选了手机线但手机清单里没有手机：任务每次只记一笔「跳过」，不空转、不算成功；登记后自己开始；--force 和试运行不受影响。"""
        cfg = mkcfg(self.t.path, {"lines": {"phone": True}, "devices": {"default": "main", "file": os.path.join(self.t.path, "none.json")}})
        out = io.StringIO()
        rc = R.run_job(cfg, self.job(), out=out, repo=self.repo, platform="macos")
        self.assertEqual(rc, 0)
        self.assertIn("手机还没登记", out.getvalue())
        self.assertNotIn("参数:", out.getvalue())
        rec = R.read_runs(self.log_dir, "t-hello")[-1]
        self.assertIn("手机还没登记", rec.get("skipped", ""), "运行记录里是「跳过」，不是成功")
        out2 = io.StringIO()
        R.run_job(cfg, self.job(), out=out2, repo=self.repo, platform="macos", force=True)
        self.assertIn("参数:", out2.getvalue(), "--force 照跑")
        out3 = io.StringIO()
        R.run_job(cfg, self.job(), out=out3, repo=self.repo, platform="macos", dry_run=True)
        self.assertIn("[dry-run]", out3.getvalue(), "试运行照常显示命令")
        rc, out5 = self.run_job(self.job())
        self.assertIn("参数:", out5, "手机登记了就正常跑")

    @unittest.skipIf(portable.IS_WINDOWS, "Windows 上没有 SIGTERM 退出码约定")
    def test_service_stopped_by_sigterm_is_marked_stopped_not_failure(self):
        """常驻服务被人结束进程（rc=-15 / 143）：记录里标 stopped，status / doctor 不当失败；普通任务同样的退出码仍是失败。"""
        j = self.job(name="t-svc", line="phone", args=("sigterm",), service=True)
        rc, _ = self.run_job(j)
        rec = R.read_runs(self.log_dir, "t-svc")[-1]
        self.assertIn(rc, (-signal.SIGTERM, 128 + signal.SIGTERM))
        self.assertTrue(rec.get("stopped"))
        rc2, _ = self.run_job(self.job(name="t-job", args=("sigterm",)))
        self.assertFalse(R.read_runs(self.log_dir, "t-job")[-1].get("stopped"), "普通任务被 SIGTERM 结束仍算失败")

    def test_only_services_ask_children_to_die_with_runner(self):
        """常驻任务（本地网页）的 runner 被任务计划程序 /End 结束时，要带走它起的服务进程，不然 schedule remove 之后端口还被占着；
        普通任务不这样（它们起的后台进程，比如 adb 服务，要活得比任务久）。"""
        from unittest import mock
        with mock.patch.object(portable, "children_die_with_me") as m:
            self.run_job(self.job(name="t-plain"))
            self.assertFalse(m.called)
            self.run_job(self.job(name="t-svc2", service=True))
            self.assertTrue(m.called)

    def test_platform_unsupported_is_skipped(self):
        rc, out = self.run_job(self.job(platforms=("windows",)), platform="macos")
        self.assertIn("跳过", out)

    def test_second_instance_skips_while_first_holds_lock(self):
        j = self.job()
        held = portable.lock_file(os.path.join(self.log_dir, ".locks", "t-hello.lock"))
        self.assertIsNotNone(held)
        try:
            rc, out = self.run_job(j)
            self.assertEqual(rc, 0)
            self.assertIn("还在跑", out)
            self.assertNotIn("参数:", out)
        finally:
            held.close()
        rc, out = self.run_job(j)
        self.assertIn("参数:", out, "锁放了以后能正常跑")

    def test_timeout_kills_script(self):
        rc, out = self.run_job(self.job(args=("sleep",)), timeout=1.5)
        self.assertNotEqual(rc, 0)
        self.assertTrue(R.read_runs(self.log_dir, "t-hello")[-1].get("timeout"))
        self.assertIn("超时", self.log_text())

    def test_dry_run_executes_nothing(self):
        rc, out = self.run_job(self.job(args=("a",)), dry_run=True)
        self.assertEqual(rc, 0)
        self.assertIn("[dry-run]", out)
        self.assertIn("hello.py", out)
        self.assertFalse(os.path.exists(os.path.join(self.log_dir, "t-hello.log")))

    def test_missing_script_is_error(self):
        j = J.Job("t-missing", "phone", "x", "scripts/nope.py", (), J.Trigger("calendar", times=((1, 0),)))
        rc, out = self.run_job(j)
        self.assertEqual(rc, 2)
        self.assertIn("不存在", out)

    def test_scheduled_run_does_not_echo(self):
        os.environ["RIZHI_SCHEDULED"] = "1"
        try:
            rc, out = self.run_job(self.job())
        finally:
            os.environ.pop("RIZHI_SCHEDULED")
        self.assertEqual(rc, 0)
        self.assertNotIn("参数:", out, "定时任务调起来时输出只进日志（launchd 会把标准输出写进同一个日志，回显会重复）")
        self.assertIn("参数:", self.log_text())

    def test_log_rotation_and_runs_trim(self):
        os.makedirs(self.log_dir, exist_ok=True)
        lp = os.path.join(self.log_dir, "t-hello.log")
        with open(lp, "wb") as f:
            f.write(b"x" * (R.LOG_MAX_BYTES + 10))
        self.run_job(self.job())
        self.assertTrue(os.path.exists(lp + ".1"))
        self.assertLess(os.path.getsize(lp), 10000)
        for i in range(R.RUNS_KEEP + 400):
            R.record_run(self.log_dir, "trim", {"job": "trim", "i": i, "pad": "x" * 200, "rc": 0})
        rows = R.read_runs(self.log_dir, "trim", 10000)
        self.assertLessEqual(len(rows), R.RUNS_KEEP + 400)
        self.assertEqual(rows[-1]["i"], R.RUNS_KEEP + 399)
        self.assertLess(os.path.getsize(R.runs_path(self.log_dir, "trim")), R.RUNS_TRIM_AT + 400, "运行记录要修剪，不能无限涨")

    def test_child_env(self):
        env = R.child_env(self.cfg, self.job(), base={"PATH": os.pathsep.join(["/opt/x"])}, platform="macos")
        self.assertEqual(env["PYTHONUTF8"], "1")
        self.assertEqual(env["PYTHONUNBUFFERED"], "1")
        self.assertEqual(env["PHONE_ID"], "main")
        self.assertEqual(env["RIZHI_JOB"], "t-hello")
        self.assertIn("LANG", env)
        env2 = R.child_env(self.cfg, self.job(), base={"PATH": "", "PHONE_ID": "spare"}, platform="windows")
        self.assertEqual(env2["PHONE_ID"], "spare", "手动指定的设备不覆盖")
        self.assertNotIn("LANG", env2)
        env3 = R.child_env(self.cfg, self.job(line="pc"), base={"PATH": ""}, platform="macos")
        self.assertNotIn("PHONE_ID", env3, "电脑线、微信线不需要手机")
        env4 = R.child_env(self.cfg, self.job(env=(("PYTHONIOENCODING", "gbk"), ("FOO", "bar"))), base={"PATH": ""}, platform="macos")
        self.assertEqual(env4["FOO"], "bar")

    def test_real_job_commands_point_to_real_scripts(self):
        """真实任务清单里每个任务拼出的命令，脚本都在仓库里（不执行）。"""
        for j in J.build_jobs(self.cfg):
            argv = R.build_argv(j, J.repo_root())
            self.assertTrue(os.path.isfile(argv[1]), f"{j.name}: {argv[1]}")


if __name__ == "__main__":
    unittest.main()
