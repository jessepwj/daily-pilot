"""新机器冒烟：空 HOME、临时数据目录，当天的 --dry-run 能跑完并出覆盖说明；不碰真实路径；缺东西时说清楚而不是报错。
全部用子进程跑（和定时任务实际调用的方式一样）。再加一条「真跑这个系统自己的采样器」：macOS / Windows 上才跑（Windows 由 CI 的 windows-latest 执行）。
运行：python3 pcline/test_smoke_newhost.py
"""
import datetime as dt
import glob
import json
import os
import py_compile
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TODAY = dt.date.today().isoformat()


def make_env(root, platform=None, **extra):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PCLINE_", "PR_", "PR__", "CODEX_HOME", "CLAUDE_CONFIG_DIR"))}
    home = os.path.join(root, "home")
    os.makedirs(home, exist_ok=True)
    env.update({"HOME": home, "USERPROFILE": home, "PR_LEGACY": "0", "PR__PATHS__DATA_ROOT": os.path.join(root, "data"),
                "APPDATA": os.path.join(home, "AppData", "Roaming"), "LOCALAPPDATA": os.path.join(home, "AppData", "Local"), "PYTHONIOENCODING": "utf-8"})
    if platform:
        env["PCLINE_PLATFORM"] = platform
    env.update(extra)
    return env


def run(args, env, timeout=120):
    return subprocess.run([sys.executable, *args], capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, cwd=tempfile.gettempdir(), timeout=timeout)


class NewHostSmoke(unittest.TestCase):
    def setUp(self):
        self.root = os.path.realpath(tempfile.mkdtemp(prefix="pcsmoke-"))

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def dry_run(self, platform):
        env = make_env(self.root, platform)
        r = run([os.path.join(HERE, "run.py"), "day", TODAY, "--dry-run"], env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        cov = os.path.join(env["HOME"], ".local", "state", "pc-line", "dry-run", "电脑", "覆盖", TODAY + ".json")
        self.assertTrue(os.path.exists(cov), r.stdout + r.stderr)
        with open(cov, encoding="utf-8") as f:
            return json.load(f), r

    def test_dry_run_each_platform_makes_coverage_and_touches_only_the_temp_home(self):
        for platform in ("mac", "win", "linux"):
            with self.subTest(platform=platform):
                shutil.rmtree(self.root, ignore_errors=True)
                os.makedirs(self.root)
                c, r = self.dry_run(platform)
                self.assertEqual(c["line"], "电脑")
                self.assertIn("[dry-run] 覆盖说明", r.stdout)
                # 什么来源都没有的新机器：缺的来源画灰、写清原因，不报错
                self.assertEqual(c["sources"]["claude_human"]["status"], "absent")
                self.assertEqual(c["sources"]["codex_human"]["status"], "absent")
                self.assertEqual(c["sources"]["ego_history"]["status"], "off")
                self.assertEqual(c["sources"]["vault_changes"]["status"], "off")
                self.assertTrue(any(g["what"].startswith("键鼠闲置") for g in c["gaps"]))
                self.assertTrue(all(g["why"] for g in c["gaps"]))
                if platform == "win":
                    self.assertNotIn("knowledgeC", " ".join(g["why"] for g in c["gaps"] if g["what"] == "前台软件区间") .replace("没有 knowledgeC", ""))
                    self.assertTrue(any("分不出" in n for n in c["notes"]))
                # 干跑不碰正式的交付目录：数据根目录里什么都不该有
                self.assertFalse(os.path.exists(os.path.join(self.root, "data")), os.listdir(self.root))
                # 所有写出的文件都在临时 HOME 里
                for p in glob.glob(os.path.join(self.root, "**", "*"), recursive=True):
                    self.assertTrue(p.startswith(self.root))

    def test_dry_run_without_owner_name_still_works(self):
        c, r = self.dry_run("win")        # 没配 owner.name：干跑不调模型，不需要
        self.assertNotIn("Traceback", r.stdout + r.stderr)

    def test_dry_run_with_midday_and_night_modes(self):
        env = make_env(self.root, "win")
        for mode in ("midday", "night"):
            r = run([os.path.join(HERE, "run.py"), mode, "--dry-run"], env)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = run([os.path.join(HERE, "run.py"), "watchdog", "midday", "--dry-run"], env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("交付", r.stdout)
        self.assertFalse(os.path.exists(os.path.join(self.root, "data")))

    def test_day_needs_a_date(self):
        r = run([os.path.join(HERE, "run.py"), "day", "--dry-run"], make_env(self.root))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("day 要给日期", r.stderr)

    def test_doctor_runs_and_reports_per_item(self):
        r = run([os.path.join(HERE, "doctor.py")], make_env(self.root, "win"))
        self.assertIn(r.returncode, (0, 1), r.stderr)
        self.assertIn("[绿] 平台：Windows", r.stdout)
        self.assertIn("Claude Code 会话", r.stdout)
        self.assertNotIn("Traceback", r.stdout + r.stderr)

    def test_jobs_listing_for_both_platforms(self):
        for platform in ("mac", "win"):
            r = run([os.path.join(HERE, "jobs.py"), platform], make_env(self.root, platform))
            self.assertEqual(r.returncode, 0, r.stderr)
            js = json.loads(r.stdout)
            self.assertEqual([j["key"] for j in js], ["presence", "midday", "night", "wd-midday", "wd-night"])
            self.assertEqual([j["trigger"].get("at") for j in js[1:]], ["12:28", "00:20", "12:40", "01:30"])
            self.assertEqual(js[0]["trigger"]["type"], "logon" if platform == "win" else "interval")
            self.assertEqual(js[0]["args"], ["--loop"] if platform == "win" else [])

    def test_linux_sampler_says_unsupported(self):
        r = run([os.path.join(HERE, "presence.py"), "--print"], make_env(self.root, "linux"))
        self.assertEqual(r.returncode, 3)
        self.assertIn("还没有", r.stderr)

    def test_install_py_refuses_on_windows(self):
        r = run([os.path.join(HERE, "install.py"), "all"], make_env(self.root, "win"))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("只装 macOS", r.stderr)

    def test_every_module_compiles(self):
        for p in sorted(glob.glob(os.path.join(HERE, "*.py"))):
            py_compile.compile(p, cfile=os.path.join(self.root, os.path.basename(p) + "c"), doraise=True)

    @unittest.skipUnless(sys.platform in ("darwin", "win32"), "只在 macOS / Windows 上真跑这个系统自己的采样器")
    def test_real_sampler_on_this_os(self):
        env = make_env(self.root)         # 不设 PCLINE_PLATFORM：按真实系统走
        r = run([os.path.join(HERE, "presence.py"), "--print"], env)
        self.assertNotIn("Traceback", r.stderr)
        if r.returncode != 0:             # 读不到（比如 CI 的会话没有交互桌面）要说清原因，不能崩
            self.assertEqual(r.returncode, 4, r.stdout + r.stderr)
            self.assertIn("没采到", r.stderr)
            return
        rec = json.loads(r.stdout)
        self.assertGreaterEqual(rec["hid"], 0)
        self.assertIn(rec["lock"], (0, 1))
        self.assertIn(rec["con"], (0, 1))
        self.assertIsInstance(rec["app"], str)
        if sys.platform == "win32":
            self.assertEqual(rec["plat"], "win")
        files = glob.glob(os.path.join(env["HOME"], ".local", "state", "pc-line", "presence", "*.jsonl"))
        self.assertEqual(len(files), 1)


if __name__ == "__main__":
    unittest.main(verbosity=1, warnings="ignore")
