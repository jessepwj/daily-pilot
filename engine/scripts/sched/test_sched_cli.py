"""full.py 命令行冒烟（新机器口径）：HOME、数据目录都在临时目录，PR_LEGACY=0；
只测 --dry-run、doctor、setup、jobs 这些不碰系统调度器的入口，不装任何定时任务。
  cd scripts && python3 -m sched.test_sched_cli
"""
import json
import os
import plistlib
import socket
import subprocess
import sys
import threading
import unittest
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, HTTPServer

import prconfig
from . import jobs as J
from .testkit import RIZHI, Tmp, clean_env


class Cli(unittest.TestCase):
    def setUp(self):
        self.t = Tmp().__enter__()
        self.addCleanup(self.t.__exit__)
        self.home = os.path.join(self.t.path, "home")
        self.data = os.path.join(self.t.path, "data")
        os.makedirs(self.home)
        os.makedirs(self.data)
        self.env = clean_env(self.home, PR__PATHS__DATA_ROOT=self.data)

    def rz(self, *args, env=None, stdin=None, ok=(0,)):
        r = subprocess.run([sys.executable, RIZHI, *args], capture_output=True, text=True, encoding="utf-8", errors="replace",
                           env=env or self.env, input=stdin, timeout=180, cwd=self.t.path)
        self.assertIn(r.returncode, ok, f"full.py {' '.join(args)} 退出码 {r.returncode}\n{r.stdout}\n{r.stderr}")
        return r

    def test_help_lists_all_subcommands(self):
        out = self.rz("--help").stdout
        for sub in ("doctor", "setup", "schedule", "run", "jobs", "status", "page"):
            self.assertIn(sub, out)
        h = self.rz("setup", "--help").stdout
        for f in ("owner_name", "data_dir", "lines", "notify", "asr_api_key", "devices"):
            self.assertIn(f, h)

    def test_jobs_json(self):
        d = json.loads(self.rz("jobs", "--json").stdout)
        names = [j["name"] for j in d["jobs"]]
        self.assertGreaterEqual(len(names), 29)
        self.assertEqual(len(names), len(set(names)))
        by = {j["name"]: j for j in d["jobs"]}
        self.assertEqual(by["understand-noon"]["command"], J.cli_python() + " full.py run understand-noon")
        self.assertTrue(all("selfuse" not in j for j in d["jobs"]), "jobs --json 里不能带作者自用版的任务名")
        self.assertIn("run_understand.py --mode noon", by["understand-noon"]["script_command"])
        self.assertTrue(by["understand-noon"]["enabled"])
        self.assertFalse(by["pc-midday"]["enabled"], "新机器默认不开电脑线")
        self.assertIn("lines.pc", by["pc-midday"]["why_off"])
        self.rz("jobs")
        self.rz("jobs", "--enabled")

    def test_config_option_equals_pr_config(self):
        """Windows 的任务计划没地方放环境变量，安装时指定的配置靠命令行 --config 带进去：它和设 PR_CONFIG 等效。"""
        cfg = os.path.join(self.t.path, "elsewhere.json")
        with open(cfg, "w", encoding="utf-8") as f:
            json.dump({"lines": {"pc": True}}, f)
        by = {j["name"]: j for j in json.loads(self.rz("jobs", "--json").stdout)["jobs"]}
        self.assertIn("lines.pc", by["pc-midday"]["why_off"], "没给配置：电脑线没开")
        by = {j["name"]: j for j in json.loads(self.rz("--config", cfg, "jobs", "--json").stdout)["jobs"]}
        self.assertNotIn("lines.pc", by["pc-midday"]["why_off"], "给了 --config：读到了那份配置")
        r = self.rz("--config", os.path.join(self.t.path, "不存在.json"), "schedule", "install", "--dry-run", ok=(2,))
        self.assertIn("不存在", r.stderr, "指定的配置不存在要报错，不能悄悄退回缺省")

    def test_doctor_runs_on_empty_machine_and_does_not_touch_author_paths(self):
        r = self.rz("doctor", "--skip", "adb", "--json", ok=(0, 1))
        d = json.loads(r.stdout)
        self.assertEqual(set(d["summary"]), {"ok", "warn", "bad", "skip"})
        text = json.dumps(d, ensure_ascii=False)
        self.assertNotIn("/Volumes/", text)
        reds = [i["text"] for i in d["items"] if i["level"] == "bad"]
        self.assertTrue(any("owner.name" in x for x in reds), "没配本人姓名要报红，并说明怎么配：" + str(reds))
        if sys.platform.startswith("linux"):       # Linux 不自动装任务（只预览 crontab 行），所以不是红，而是黄：说清自己加 crontab
            warns = [i["text"] for i in d["items"] if i["level"] == "warn"]
            self.assertTrue(any("crontab" in x and "schedule install --dry-run" in x for x in warns), "Linux：说明不自动安装并给出预览命令：" + str(warns))
        else:
            self.assertTrue(any("schedule install" in x for x in reds), "定时任务没装要报红并给出命令")
        txt = self.rz("doctor", "--skip", "adb", ok=(0, 1)).stdout
        self.assertIn("合计：红", txt)
        self.assertIn("== 定时任务", txt)

    def test_doctor_uses_pc_and_wechat_own_checks_when_lines_on(self):
        """电脑线、微信线开着：体检用各线自己的检查（有「平台」「跑法」这些条目），不再出现只认 macOS 的老提示。"""
        env = dict(self.env, PR__LINES__PC="true", PR__LINES__WECHAT="true", PR__WECHAT__MODE="local")
        d = json.loads(self.rz("doctor", "--skip", "adb", "--json", env=env, ok=(0, 1)).stdout)
        pc = [i["text"] for i in d["items"] if i["group"] == "电脑线"]
        wx = [i["text"] for i in d["items"] if i["group"] == "微信线"]
        self.assertTrue(any(t.startswith("平台：") for t in pc), pc)
        self.assertTrue(any(t.startswith("跑法：") for t in wx), wx)
        self.assertFalse(any("它只能在 macOS 上用" in t or "基本不可照搬" in t for t in pc + wx), pc + wx)

    def test_dry_run_windows_installs_pc_and_wechat_lines_when_on(self):
        env = dict(self.env, PR__LINES__PC="true", PR__LINES__WECHAT="true", PR__WECHAT__MODE="local")
        out = os.path.join(self.t.path, "winout")
        d = json.loads(self.rz("schedule", "install", "--dry-run", "--platform", "windows", "--out", out, "--json", env=env).stdout)
        names = {t["name"] for t in d["tasks"]}
        for n in ("pc-presence", "pc-midday", "wxl-night"):
            self.assertIn(n, names)

    @unittest.skipUnless(sys.platform == "darwin", "只有 macOS 的 launchd 会和手工装的任务撞名")
    def test_install_and_remove_stop_at_hand_made_jobs_with_the_same_names(self):
        """12-07：标签前缀撞上手工装的 launchd（作者自用的那套就是这样）时，装、卸都先停下，不换掉、不停掉别人的任务；
        Daily Pilot 更新后的 after-update 没有「完整档装的」标记，什么都不动。"""
        agents = os.path.join(self.t.path, "agents")
        os.makedirs(agents)
        env = dict(self.env, PR__LAUNCHD__AGENTS_DIR=agents, PR__LAUNCHD__LABEL_PREFIX="com.someone")
        mine = os.path.join(agents, "com.someone.tl-serve.plist")
        with open(mine, "wb") as f:
            plistlib.dump({"Label": "com.someone.tl-serve", "ProgramArguments": ["/usr/bin/python3", "/x/scripts/tl/serve.py"]}, f)
        before = open(mine, "rb").read()
        for args in (("schedule", "install"), ("schedule", "install", "--changed"), ("schedule", "remove")):
            r = self.rz(*args, env=env, ok=(2,))
            self.assertIn("不是完整档装的", r.stderr)
            self.assertIn("com.someone.tl-serve.plist", r.stderr)
        self.assertEqual(open(mine, "rb").read(), before)
        out = json.loads(self.rz("after-update", env=env).stdout.strip().splitlines()[-1])
        self.assertTrue(out["ok"])
        self.assertIn("不是完整档装的", out["skipped"])

    @unittest.skipUnless(sys.platform == "darwin", "只有 macOS 的 launchd 会和手工装的任务撞名")
    def test_a_marker_does_not_let_hand_made_jobs_through(self):
        """复核 12-07：「装过」的标记不能替现在的 plist 担保（换过前缀、别的目录装的）；做同一件事的手工任务（孪生）也算撞上；
        after-update 遇到标记是别处装的（repo 不同）不动。"""
        agents, state = os.path.join(self.t.path, "agents3"), os.path.join(self.t.path, "state3")
        os.makedirs(agents)
        os.makedirs(state)
        env = dict(self.env, PR__LAUNCHD__AGENTS_DIR=agents, PR__LAUNCHD__LABEL_PREFIX="com.someone", PR__PATHS__STATE_DIR=state)
        with open(os.path.join(state, "full-schedule.json"), "w") as f:
            json.dump({"platform": "macos", "prefix": "com.someone", "repo": "/elsewhere", "jobs": []}, f)
        from . import jobs as J
        from .testkit import mkcfg
        sel = next(j.selfuse for j in J.build_jobs(mkcfg(self.t.path, {})) if j.name == "understand-noon")
        twin = os.path.join(agents, f"com.someone.{sel}.plist")
        with open(twin, "wb") as f:
            plistlib.dump({"Label": f"com.someone.{sel}", "ProgramArguments": ["/usr/bin/python3", "/x/scripts/run_understand.py"]}, f)
        r = self.rz("schedule", "install", env=env, ok=(2,))
        self.assertIn(os.path.basename(twin), r.stderr)
        self.assertEqual(os.listdir(agents), [os.path.basename(twin)])
        out = json.loads(self.rz("after-update", env=env).stdout.strip().splitlines()[-1])
        self.assertIn("别处装的", out["skipped"])
        self.assertEqual(os.listdir(agents), [os.path.basename(twin)])

    def test_own_plists_are_not_foreign(self):
        from . import plan as P, scheduler as S
        from .testkit import mkcfg
        agents = os.path.join(self.t.path, "agents2")
        os.makedirs(agents)
        cfg = mkcfg(self.t.path, {"launchd": {"agents_dir": agents, "label_prefix": "com.someone"}})
        ctx = P.make_context(cfg, platform="macos")
        for name, prog in (("tl-serve", ["/py", "/r/engine/full.py", "run", "tl-serve"]), ("app-pull", ["/py", "/old/rizhi/rizhi.py", "run", "app-pull"]),
                           ("app-watch", ["/py", "/x/scripts/app_watch.py"])):
            with open(os.path.join(agents, f"com.someone.{name}.plist"), "wb") as f:
                plistlib.dump({"Label": f"com.someone.{name}", "ProgramArguments": prog}, f)
        self.assertEqual([os.path.basename(p) for p in S.foreign(cfg, ctx)], ["com.someone.app-watch.plist"])

    def test_full_forces_utf8_env_for_its_children(self):
        """中文 Windows 的默认编码是 GBK：full.py 起的 Python 子进程必须是 UTF-8 模式（用户自己设的 PYTHONUTF8=0 / PYTHONIOENCODING=cp936 也要盖掉）。"""
        sys.path.insert(0, os.path.dirname(RIZHI))
        import full
        keys = ("PYTHONUTF8", "PYTHONIOENCODING")
        saved = {k: os.environ.get(k) for k in keys}
        try:
            os.environ["PYTHONUTF8"], os.environ["PYTHONIOENCODING"] = "0", "cp936"
            full._utf8_env()
            self.assertEqual((os.environ["PYTHONUTF8"], os.environ["PYTHONIOENCODING"]), ("1", "utf-8"))
        finally:
            for k, v in saved.items():
                os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)

    def test_setup_then_doctor_has_no_config_reds(self):
        ans = {"owner_name": "林知", "data_dir": self.data, "lines": ["phone", "calls"], "notify": {"kind": "file"}, "asr_api_key": "sk-test-xyz"}
        r = self.rz("setup", "--answers", "-", stdin=json.dumps(ans, ensure_ascii=False))
        self.assertNotIn("sk-test-xyz", r.stdout + r.stderr)
        self.assertTrue(os.path.isfile(os.path.join(self.home, ".config", "personal-record", "config.json")))
        env = dict(self.env)
        env.pop("PR__PATHS__DATA_ROOT")
        d = json.loads(self.rz("doctor", "--skip", "adb", "--json", env=env, ok=(0, 1)).stdout)
        bad = [i for i in d["items"] if i["level"] == "bad" and i["group"] in ("配置", "个人类键", "数据盘")]
        self.assertEqual(bad, [], bad)
        # 干净退出：HOME 之外什么也没写（配置、密钥、数据目录都在临时目录里）
        self.assertTrue(os.path.isdir(os.path.join(self.data, "logs")))

    def test_setup_bad_answers_exit_2_and_write_nothing(self):
        r = self.rz("setup", "--answers", json.dumps({"lines": ["fax"]}), ok=(2,))
        self.assertIn("fax", r.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.home, ".config")))
        self.rz("setup", "--answers", "{not json", ok=(2,))
        self.rz("setup", ok=(2,))

    def test_setup_print_example(self):
        d = json.loads(self.rz("setup", "--print-example").stdout)
        self.assertEqual(d["owner_name"], "林知")

    def test_dry_run_each_platform(self):
        outdir = os.path.join(self.t.path, "out")
        for plat in ("macos", "windows", "linux"):
            r = self.rz("schedule", "install", "--dry-run", "--platform", plat, "--out", outdir + "-" + plat)
            self.assertIn("[dry-run]", r.stdout)
            self.assertIn("没有写任何系统位置", r.stdout)
        mac = os.listdir(outdir + "-macos")
        self.assertGreater(len(mac), 10)
        for fn in mac:
            with open(os.path.join(outdir + "-macos", fn), "rb") as f:
                d = plistlib.loads(f.read())
            self.assertTrue(d["Label"].startswith("app.dailypilot.full."))
        for fn in os.listdir(outdir + "-windows"):
            with open(os.path.join(outdir + "-windows", fn), "rb") as f:
                ET.fromstring(f.read())
        self.assertFalse(os.path.exists(os.path.join(self.home, "Library")), "dry-run 不能在 HOME 下建 LaunchAgents")
        r = self.rz("schedule", "install", "--dry-run", "--json")
        d = json.loads(r.stdout)
        self.assertTrue(d["tasks"])
        self.rz("schedule", "install", "--dry-run", "--only", "dispatch,tl-serve", "--verbose")
        self.rz("schedule", "install", "--dry-run", "--only", "nope", ok=(2,))

    def test_platform_flag_only_with_dry_run(self):
        other = "windows" if sys.platform != "win32" else "macos"
        r = self.rz("schedule", "install", "--platform", other, ok=(1,))      # SystemExit(字符串) → 退出码 1
        self.assertIn("--dry-run", r.stderr)

    def test_run_dry_run_and_unknown_job(self):
        r = self.rz("run", "--dry-run", "understand-noon")
        self.assertIn("run_understand.py", r.stdout)
        self.assertIn("--mode noon", r.stdout)
        r = self.rz("run", "no-such-job", ok=(2,))
        self.assertIn("没有这个任务", r.stderr)
        r = self.rz("run", "pc-midday")                    # 电脑线没开：跳过，退出 0
        self.assertIn("跳过", r.stdout)

    def test_status_json(self):
        d = json.loads(self.rz("status", "--json").stdout)
        self.assertIn("jobs", d)
        self.assertIn("products", d)
        self.rz("status")

    def test_page_with_and_without_server(self):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        env = dict(self.env, PR__WEB__PORT=str(port))
        r = self.rz("page", "--no-start", "--no-open", env=env, ok=(1,))
        self.assertIn("没起", r.stderr)

        mine = {"ok": True, "app": "rizhi-tl", "root": prconfig.data_root_id(self.data)}

        def serve(payload):
            class H(BaseHTTPRequestHandler):
                def do_GET(self):
                    body = json.dumps(payload).encode() if payload is not None else b"hello"
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)

                def log_message(self, *a):
                    pass

            srv = HTTPServer(("127.0.0.1", port), H)
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            return srv

        srv = serve(mine)
        try:
            r = self.rz("page", "--no-start", "--no-open", env=env)
            self.assertIn(f"http://127.0.0.1:{port}/index.html", r.stdout)
            st = json.loads(self.rz("status", "--json", env=env).stdout)["products"]
            self.assertEqual((st["web_state"], st["web_up"]), ("mine", True))
        finally:
            srv.shutdown()
            srv.server_close()
        # 端口被别的程序占了（回的不是 Daily Pilot 网页服务的健康检查）：page 不能把它当成自己的服务，status 要说清
        for other in (None, {"ok": True, "app": "rizhi-tl", "root": "另一份数据"}, {"ok": True}):
            srv = serve(other)
            try:
                r = self.rz("page", "--no-start", "--no-open", env=env, ok=(1,))
                self.assertIn("web.port", r.stderr)
                self.assertNotIn("index.html", r.stdout)
                st = json.loads(self.rz("status", "--json", env=env).stdout)["products"]
                self.assertEqual((st["web_state"], st["web_up"]), ("other", False))
                self.assertIn("不是你这份 Daily Pilot 的", self.rz("status", env=env).stdout)
                dr = self.rz("doctor", "--json", env=env, ok=(0, 1))
                web = [i for i in json.loads(dr.stdout)["items"] if i["group"] == "网页"]
                self.assertTrue(any(i["level"] == "bad" and "web.port" in i["text"] for i in web), web)
            finally:
                srv.shutdown()
                srv.server_close()


if __name__ == "__main__":
    unittest.main()
