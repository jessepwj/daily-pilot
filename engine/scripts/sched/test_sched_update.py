"""自动更新测试。分几块：
  定时任务 update（三种渲染、update.auto 关掉、时刻来自配置）
  schedule install --changed / restart（只重装有变化的、自己正在跑的不 bootout）
  rizhi.py update（用本地的「假发布仓库」当 origin：没有新版、有新版、工作区脏、体检不过退回、拉取失败、tag 格式、App）
全部在临时目录里跑：HOME、PR_CONFIG、数据目录都在临时目录，不装任何真定时任务，不连手机，不发消息，不调模型。
  cd scripts && python3 -m sched.test_sched_update
"""
import datetime as dt
import io
import json
import os
import plistlib
import shutil
import subprocess
import sys
import unittest
import xml.etree.ElementTree as ET
from unittest import mock

import portable
from . import cron, launchd, scheduler, winsched
from . import doctor as D
from . import jobs as J
from . import runner as R
from . import update as U
from .testkit import REPO, RIZHI, Tmp, clean_env, mkcfg, mkctx

NS = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}


class UpdateJobTest(unittest.TestCase):
    def setUp(self):
        self.t = Tmp().__enter__()
        self.addCleanup(self.t.__exit__)
        self.cfg = mkcfg(self.t.path)
        self.job = {j.name: j for j in J.build_jobs(self.cfg)}["update"]

    def test_job_definition(self):
        j = self.job
        self.assertEqual((j.script, j.args, j.line), ("rizhi.py", ("update", "--scheduled"), "update"))
        self.assertEqual(j.trigger.kind, "calendar")
        self.assertEqual(j.trigger.times, ((10, 41),), "缺省 10:41：避开 13:00 和 02:07 两轮整理")
        self.assertTrue(j.net, "更新要联网：Windows 任务计划里写 RunOnlyIfNetworkAvailable")
        self.assertIn("update", J.LINES)
        self.assertEqual(J.describe_trigger(j.trigger), "每天 10:41")

    def test_time_far_from_understand_rounds(self):
        """update 的时刻离两轮整理（含各线交付、补跑）都远：缺省 10:41 不在 02:07 和 13:00 前后一小时内。"""
        mins = 10 * 60 + 41
        for name in ("understand-noon", "understand-night"):
            m = J.first_minutes({j.name: j for j in J.build_jobs(self.cfg)}[name])
            self.assertGreater(abs(m - mins), 60, name)

    def test_time_from_config(self):
        cfg = mkcfg(self.t.path, {"update": {"time": "09:05"}})
        j = {x.name: x for x in J.build_jobs(cfg)}["update"]
        self.assertEqual(j.trigger.times, ((9, 5),))

    def test_enabled_by_default_on_all_platforms(self):
        for plat in ("macos", "windows", "linux"):
            st = {s.job.name: s for s in J.job_states(self.cfg, plat)}["update"]
            self.assertTrue(st.enabled, plat)

    def test_auto_off_disables_job(self):
        cfg = mkcfg(self.t.path, {"update": {"auto": False}})
        for plat in ("macos", "windows"):
            st = {s.job.name: s for s in J.job_states(cfg, plat)}["update"]
            self.assertFalse(st.enabled)
            self.assertIn("update.auto", st.why_off)
        self.assertNotIn("update", {j.name for j in J.enabled_jobs(cfg, "macos")})

    def test_renders_launchd(self):
        ctx = mkctx(self.cfg, "macos")
        d = plistlib.loads(launchd.render(self.job, ctx))
        self.assertEqual(d["Label"], "app.rizhi.update")
        self.assertEqual(d["ProgramArguments"], [ctx.python, ctx.rizhi, "run", "update"], "定时任务只调 rizhi.py run update")
        self.assertEqual(d["StartCalendarInterval"], {"Hour": 10, "Minute": 41})
        self.assertNotIn("KeepAlive", d)

    def test_renders_windows(self):
        ctx = mkctx(self.cfg, "windows")
        xml = winsched.render(self.job, ctx)
        root = ET.fromstring(xml.split("?>", 1)[1])
        starts = [e.text for e in root.findall(".//t:CalendarTrigger/t:StartBoundary", NS)]
        self.assertEqual(starts, ["2026-01-01T10:41:00"])
        self.assertEqual(root.find(".//t:RunOnlyIfNetworkAvailable", NS).text, "true")
        self.assertEqual(root.find(".//t:Exec/t:Arguments", NS).text.split()[-2:], ["run", "update"])
        self.assertEqual(root.find(".//t:ExecutionTimeLimit", NS).text, "PT72H")

    def test_renders_cron(self):
        ctx = mkctx(self.cfg, "linux")
        line = cron.render(self.job, ctx)
        self.assertTrue(line.startswith("41 10 * * * "), line)
        self.assertRegex(line, r"rizhi\.py'? run update")   # Windows 上路径带反斜杠会被引号包起来：…rizhi.py' run update

    def test_run_update_skips_when_auto_off(self):
        """关了 update.auto 但定时任务还装着（没重跑 schedule install）：rizhi.py run update 也只记一笔「跳过」，不去更新。"""
        repo = os.path.join(self.t.path, "repo")
        os.makedirs(repo)
        with open(os.path.join(repo, "rizhi.py"), "w", encoding="utf-8") as f:
            f.write("import sys\nprint('ARGV', sys.argv[1:])\n")
        out = io.StringIO()
        rc = R.run_job(self.cfg, self.job, out=out, repo=repo, platform="macos")
        self.assertEqual(rc, 0)
        self.assertIn("ARGV ['update', '--scheduled']", out.getvalue(), "启用时调 rizhi.py update --scheduled")
        off = mkcfg(self.t.path, {"update": {"auto": False}})
        job = {j.name: j for j in J.build_jobs(off)}["update"]
        out = io.StringIO()
        rc = R.run_job(off, job, out=out, repo=repo, platform="macos")
        self.assertEqual(rc, 0)
        self.assertIn("跳过 update", out.getvalue())
        self.assertNotIn("ARGV", out.getvalue())


class FakeRun:
    """假的 run（launchctl / plutil / schtasks）：记录每条命令；launchctl list / schtasks /Query 的输出按「现在装着哪些任务」生成。"""

    def __init__(self, names=(), platform="macos", fail=()):
        self.calls = []
        self.names = set(names)
        self.platform = platform
        self.fail = fail

    def __call__(self, argv, timeout=60):
        self.calls.append(list(argv))
        line = " ".join(argv)
        for f in self.fail:
            if line.startswith(f):
                return 1, "", "假的失败"
        if argv[:2] == ["launchctl", "list"]:
            return 0, "PID\tStatus\tLabel\n" + "".join(f"-\t0\tapp.rizhi.{n}\n" for n in sorted(self.names)), ""
        if argv[:2] == ["schtasks", "/Query"]:
            return 0, "".join(f'"PC","\\app.rizhi\\{n}","N/A","Ready","x","N/A","0","me","cmd","N/A"\n' for n in sorted(self.names)), ""
        return 0, "", ""

    def verbs(self, *start):
        return [c for c in self.calls if c[:len(start)] == list(start)]


class ChangedScheduleTest(unittest.TestCase):
    """schedule install --changed 的核心：只动有变化的；update 自己正在跑时在 macOS 上不 bootout。"""

    def setUp(self):
        self.t = Tmp().__enter__()
        self.addCleanup(self.t.__exit__)
        self.cfg = mkcfg(self.t.path, {"lines": {"phone": True, "app": True}})

    def mac(self, cfg=None):
        ctx = mkctx(cfg or self.cfg, "macos")
        ctx.agents_dir = os.path.join(self.t.path, "LaunchAgents")
        return ctx

    def install_all(self, platform="macos"):
        ctx = self.mac() if platform == "macos" else mkctx(self.cfg, "windows")
        names = [s.job.name for s in J.job_states(self.cfg, platform) if s.enabled]
        run = FakeRun(names, platform)
        res = scheduler.install(self.cfg, ctx, run=run)
        self.assertTrue(all(r["ok"] for r in res), res)
        return ctx, run

    def test_install_records_fingerprints(self):
        ctx, _ = self.install_all()
        rec = scheduler.load_recorded(self.cfg, ctx)
        self.assertIn("update", rec)
        self.assertEqual(rec, scheduler.fingerprints(self.cfg, ctx))
        self.assertTrue(os.path.isfile(scheduler.fp_path(self.cfg)))

    def test_nothing_changed_nothing_to_do(self):
        ctx, run = self.install_all()
        plan = scheduler.plan_changes(self.cfg, ctx, run=run)
        self.assertEqual((plan["install"], plan["remove"], plan["orphans"]), ([], [], []))
        self.assertIn("update", plan["same"])

    def test_nothing_installed_nothing_recorded_is_left_alone(self):
        """从没装过定时任务（或装在别处）的机器：--changed 不替人把全部任务装上。"""
        ctx = self.mac()
        run = FakeRun()
        plan = scheduler.plan_changes(self.cfg, ctx, run=run)
        self.assertEqual((plan["install"], plan["remove"], plan["orphans"]), ([], [], []))
        self.assertEqual(run.calls, [], "一个 plist 都没装，不用问 launchctl")

    def test_changed_time_reinstalls_only_that_job_and_update_is_not_bootout(self):
        ctx, run = self.install_all()
        cfg2 = mkcfg(self.t.path, {"lines": {"phone": True, "app": True}, "update": {"time": "09:05"}, "schedule": {"dispatch": {"run_at": "08:50"}}})
        names = list(run.names)
        run2 = FakeRun(names)
        plan = scheduler.plan_changes(cfg2, self.mac(cfg2), run=run2)
        self.assertEqual(sorted(n for n, _ in plan["install"]), ["dispatch", "update"], plan)
        run3 = FakeRun(names)
        res = scheduler.install(cfg2, self.mac(cfg2), only=["dispatch", "update"], run=run3, self_job="update")
        self.assertTrue(all(r["ok"] for r in res), res)
        boots = [c[-1] for c in run3.verbs("launchctl", "bootout")]
        self.assertEqual(boots, ["gui/%s/app.rizhi.dispatch" % scheduler.portable.user_id()], "dispatch 照常 bootout 再 bootstrap；update 正在跑，不能 bootout")
        self.assertEqual(len(run3.verbs("launchctl", "bootstrap")), 1)
        with open(os.path.join(ctx.agents_dir, "app.rizhi.update.plist"), "rb") as f:
            d = plistlib.load(f)
        self.assertEqual(d["StartCalendarInterval"], {"Hour": 9, "Minute": 5}, "update 的 plist 文件换成新的了")
        self.assertIn("没有重新加载", [r for r in res if r["name"] == "update"][0]["message"])
        plan2 = scheduler.plan_changes(cfg2, self.mac(cfg2), run=FakeRun(names))
        self.assertEqual(plan2["install"], [], "换完以后没有要动的了")

    def test_update_not_running_as_itself_is_fully_reinstalled(self):
        ctx, run = self.install_all()
        cfg2 = mkcfg(self.t.path, {"lines": {"phone": True, "app": True}, "update": {"time": "09:05"}})
        run3 = FakeRun(list(run.names))
        scheduler.install(cfg2, self.mac(cfg2), only=["update"], run=run3)
        self.assertEqual([c[-1].split(".")[-1] for c in run3.verbs("launchctl", "bootout")], ["update"], "手动更新时 update 没在跑，按老办法 bootout 再 bootstrap")

    def test_new_job_in_new_version_is_installed(self):
        ctx, run = self.install_all()
        with open(scheduler.fp_path(self.cfg), encoding="utf-8") as f:
            data = json.load(f)
        data["jobs"].pop("update")                        # 装的时候清单里还没有 update（老版本）
        data["known"].remove("update")
        with open(scheduler.fp_path(self.cfg), "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.unlink(os.path.join(ctx.agents_dir, "app.rizhi.update.plist"))
        names = [n for n in run.names if n != "update"]
        plan = scheduler.plan_changes(self.cfg, ctx, run=FakeRun(names))
        self.assertEqual(plan["install"], [("update", "新增的任务")])
        self.assertEqual(plan["orphans"], [])

    def test_known_but_not_installed_jobs_are_left_alone(self):
        """清单里早就有、只是没装的（线没开、用户卸掉的、只装了一部分的）：新版本更新后也不替人装上。"""
        cfg_few = mkcfg(self.t.path, {"lines": {"phone": False, "app": False}})
        ctx = self.mac(cfg_few)
        names = [s.job.name for s in J.job_states(cfg_few, "macos") if s.enabled]
        run = FakeRun(names)
        scheduler.install(cfg_few, ctx, only=["update"], run=run)                       # 只装了 update 一个
        plan = scheduler.plan_changes(cfg_few, ctx, run=FakeRun(["update"]))
        self.assertEqual((plan["install"], plan["remove"], plan["orphans"]), ([], [], []))
        self.assertEqual(plan["same"].count("update"), 1)

    def test_disabled_job_is_removed_and_orphans_too(self):
        ctx, run = self.install_all()
        cfg2 = mkcfg(self.t.path, {"lines": {"phone": True, "app": True}, "update": {"auto": False}})
        with open(scheduler.fp_path(self.cfg), encoding="utf-8") as f:
            data = json.load(f)
        data["jobs"]["old-job"] = "x"                     # 新版清单里已经没有的老任务
        data["known"].append("old-job")
        with open(scheduler.fp_path(self.cfg), "w", encoding="utf-8") as f:
            json.dump(data, f)
        plan = scheduler.plan_changes(cfg2, self.mac(cfg2), run=FakeRun(list(run.names)))
        self.assertEqual([n for n, _ in plan["remove"]], ["update"])
        self.assertIn("update.auto", plan["remove"][0][1])
        self.assertEqual(plan["orphans"], ["old-job"])
        run2 = FakeRun(list(run.names))
        res = scheduler.install(cfg2, self.mac(cfg2), only=["update"], run=run2)
        res += scheduler.remove_orphans(cfg2, self.mac(cfg2), plan["orphans"], run=run2)
        self.assertFalse(os.path.exists(os.path.join(ctx.agents_dir, "app.rizhi.update.plist")))
        self.assertTrue(any(c[-1].endswith("app.rizhi.old-job") for c in run2.verbs("launchctl", "bootout")))
        rec2 = scheduler.load_recorded(cfg2, self.mac(cfg2))
        self.assertNotIn("update", rec2)
        self.assertNotIn("old-job", rec2)

    def test_installed_but_not_loaded_is_reinstalled(self):
        ctx, run = self.install_all()
        names = [n for n in run.names if n != "dispatch"]
        plan = scheduler.plan_changes(self.cfg, ctx, run=FakeRun(names))
        self.assertEqual(plan["install"], [("dispatch", "装了但没加载")])

    def test_windows_uses_recorded_fingerprints(self):
        ctx, run = self.install_all("windows")
        plan = scheduler.plan_changes(self.cfg, ctx, run=FakeRun(list(run.names), "windows"))
        self.assertEqual((plan["install"], plan["remove"]), ([], []))
        cfg2 = mkcfg(self.t.path, {"lines": {"phone": True, "app": True}, "update": {"time": "09:05"}})
        plan = scheduler.plan_changes(cfg2, mkctx(cfg2, "windows"), run=FakeRun(list(run.names), "windows"))
        self.assertEqual(plan["install"], [("update", "日程内容变了")])
        # 记录没了（老版本装的）：Windows 没法直接比较已装的，当作不确定，装一次
        os.unlink(scheduler.fp_path(self.cfg))
        plan = scheduler.plan_changes(self.cfg, ctx, run=FakeRun(list(run.names), "windows"))
        self.assertEqual(len(plan["install"]), len(run.names))
        self.assertTrue(all("不确定" in why for _, why in plan["install"]))

    def test_windows_self_job_is_reinstalled_normally(self):
        """Windows 的 schtasks /Create /F 覆盖同名任务不会停正在跑的那一份，所以 update 自己也照常重装。"""
        ctx, run = self.install_all("windows")
        cfg2 = mkcfg(self.t.path, {"lines": {"phone": True, "app": True}, "update": {"time": "09:05"}})
        run2 = FakeRun(list(run.names), "windows")
        scheduler.install(cfg2, mkctx(cfg2, "windows"), only=["update"], run=run2, self_job="update")
        self.assertEqual(len(run2.verbs("schtasks", "/Create")), 1)

    def test_linux_has_nothing_to_align(self):
        plan = scheduler.plan_changes(self.cfg, mkctx(self.cfg, "linux"))
        self.assertEqual((plan["install"], plan["remove"], plan["orphans"]), ([], [], []))

    def test_restart_services(self):
        ctx, run = self.install_all()
        run2 = FakeRun(list(run.names))
        res = scheduler.restart_services(self.cfg, ctx, run=run2)
        self.assertEqual([r["name"] for r in res], ["tl-serve"])
        k = run2.verbs("launchctl", "kickstart")
        self.assertEqual(len(k), 1)
        self.assertEqual(k[0][:3], ["launchctl", "kickstart", "-k"])
        self.assertTrue(k[0][-1].endswith("/app.rizhi.tl-serve"))
        # 没在跑（launchctl list 里没有）就不动它
        run3 = FakeRun([n for n in run.names if n != "tl-serve"])
        self.assertEqual(scheduler.restart_services(self.cfg, ctx, run=run3), [])
        self.assertEqual(run3.verbs("launchctl", "kickstart"), [])
        # 失败如实报
        run4 = FakeRun(list(run.names), fail=("launchctl kickstart",))
        self.assertFalse(scheduler.restart_services(self.cfg, ctx, run=run4)[0]["ok"])

    def test_restart_services_windows(self):
        ctx, run = self.install_all("windows")
        run2 = FakeRun(list(run.names), "windows")
        res = scheduler.restart_services(self.cfg, ctx, run=run2)
        self.assertEqual([c[1] for c in run2.calls if c[0] == "schtasks" and c[1] in ("/End", "/Run")], ["/End", "/Run"])
        self.assertTrue(res and res[0]["ok"])

    def test_cli_changed_and_restart_dry_run_on_empty_machine(self):
        """空 HOME 上 schedule install --changed / restart --dry-run 能跑完，不碰 launchd。"""
        home = os.path.join(self.t.path, "h")
        os.makedirs(home)
        env = clean_env(home, PR__PATHS__DATA_ROOT=os.path.join(self.t.path, "d"))
        for args in (["schedule", "install", "--changed", "--dry-run"], ["schedule", "install", "--changed", "--dry-run", "--json"],
                     ["schedule", "restart", "--dry-run"]):
            r = subprocess.run([sys.executable, RIZHI, *args], capture_output=True, text=True, encoding="utf-8", env=env, timeout=120)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = subprocess.run([sys.executable, RIZHI, "schedule", "install", "--changed", "--dry-run", "--json"], capture_output=True, text=True,
                           encoding="utf-8", env=env, timeout=120)
        d = json.loads(r.stdout)
        self.assertEqual(d["plan"]["install"], [])
        self.assertFalse(os.path.exists(os.path.join(home, "Library", "LaunchAgents")))


# ============================================================================ rizhi.py update
FAKE_RIZHI = r'''
import json, os, sys
here = os.path.dirname(os.path.abspath(__file__))
args = sys.argv[1:]
has = lambda n: os.path.exists(os.path.join(here, n))
with open(os.path.join(here, "VERSION"), encoding="utf-8") as f:
    ver = f.read().strip()
if os.environ.get("FAKE_LOG"):
    with open(os.environ["FAKE_LOG"], "a", encoding="utf-8") as f:
        f.write("rizhi " + " ".join(args) + " ver=" + ver + "\n")
if args[0] == "doctor":
    items = [{"group": "配置", "level": "ok", "text": "配置正常"}]
    if has("PRE_RED"):
        items.append({"group": "外部工具", "level": "bad", "text": "claude 不存在（这台机器本来就没装）"})
    if has("DOCTOR_RED"):
        items.append({"group": "配置", "level": "bad", "text": "新版本读不了你的配置"})
    if has("RUN_RED"):
        items.append({"group": "各条线运行", "level": "bad", "text": "update 上次失败 rc=1"})
    print(json.dumps({"summary": {}, "items": items}, ensure_ascii=False))
    sys.exit(1 if any(i["level"] == "bad" for i in items) else 0)
if args[:3] == ["schedule", "install", "--changed"]:
    if has("SCHEDULE_FAIL"):
        print(json.dumps({"results": [{"name": "update", "action": "install", "ok": False, "message": "假的失败"}]}, ensure_ascii=False))
        sys.exit(1)
    res = [{"name": "dispatch", "action": "install", "ok": True, "message": "ok"}] if has("SCHEDULE_CHANGE") else []
    print(json.dumps({"plan": {}, "results": res}))
    sys.exit(0)
if args[0] == "jobs":
    if has("JOBS_FAIL"):
        print("配置读不了", file=sys.stderr)
        sys.exit(2)
    print(json.dumps({"jobs": []}))
    sys.exit(0)
if args[:2] == ["schedule", "restart"]:
    sys.exit(1 if has("RESTART_FAIL") else 0)
sys.exit(3)
'''
FAKE_SMOKE = "import os, sys\nsys.exit(1 if os.path.exists(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'SMOKE_FAIL')) else 0)\n"


def git_env(home: str) -> dict:
    """测试里的 git 不读本机的全局配置（签名、默认分支、模板……）。"""
    env = dict(os.environ)
    for k in U.GIT_ENV_DROP:
        env.pop(k, None)
    cfgfile = os.path.join(home, "gitconfig")
    open(cfgfile, "a").close()
    env.update(GIT_CONFIG_GLOBAL=cfgfile, GIT_CONFIG_NOSYSTEM="1", GIT_AUTHOR_NAME="作者", GIT_AUTHOR_EMAIL="a@example.com",
               GIT_COMMITTER_NAME="作者", GIT_COMMITTER_EMAIL="a@example.com", GIT_TERMINAL_PROMPT="0")
    return env


class FakeRelease:
    """假的发布仓库：本地的 bare 仓库当 origin；author 是「作者」，用来提交、打标签、推送；friend 是朋友克隆下来的那份日知。"""

    def __init__(self, root: str, env: dict):
        self.root, self.env = root, env
        self.origin, self.author, self.friend = (os.path.join(root, n) for n in ("origin.git", "author", "friend"))
        self.sections = []                                   # CHANGELOG 里已有的节，新的在前
        self.git(root, "init", "-q", "--bare", "-b", "main", self.origin)
        self.git(root, "init", "-q", "-b", "main", self.author)
        self.git(self.author, "remote", "add", "origin", self.origin)

    def git(self, cwd, *args, check=True):
        r = subprocess.run(["git", *args], cwd=cwd, env=self.env, capture_output=True, text=True, encoding="utf-8")
        if check and r.returncode != 0:
            raise AssertionError(f"git {' '.join(args)} 失败：{r.stdout}{r.stderr}")
        return r.stdout.strip()

    def write(self, base, rel, text):
        p = os.path.join(base, *rel.split("/"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)

    def release(self, version, notes="", files=None, remove=(), tag=None, push=True):
        """作者发一版：改 VERSION、CHANGELOG 加一节、带上 files（路径→内容）、删掉 remove，提交，打 vX.Y.Z 标签（tag 给了就用它当标签名），推到 origin。"""
        a = self.author
        self.write(a, "VERSION", version + "\n")
        self.write(a, "rizhi.py", FAKE_RIZHI)
        self.write(a, "scripts/sched/smoke.py", FAKE_SMOKE)
        self.write(a, "scripts/foo.py", f"print('foo {version}')\n")
        self.write(a, "scripts/app.py", "# 假的 app.py：测试里 app.py 的调用都被假的 runner 接走，不会真执行\n")
        self.sections.insert(0, f"## {version}（2026-10-2{len(self.sections)}）\n\n{notes or '改了一些小东西。'}\n\n要你做什么：不用做什么。")
        self.write(a, "CHANGELOG.md", "# 日知更新说明\n\n" + "\n\n".join(self.sections) + "\n")
        for rel, text in (files or {}).items():
            self.write(a, rel, text)
        for rel in remove:
            os.unlink(os.path.join(a, *rel.split("/")))
        self.git(a, "add", "-A")
        self.git(a, "commit", "-q", "-m", f"发布 {version}")
        name = tag or f"v{version}"
        self.git(a, "tag", "-a", "-m", f"发布 {version}", name)
        if push:
            self.git(a, "push", "-q", "origin", "main")
            self.git(a, "push", "-q", "origin", name)
        return self.git(a, "rev-parse", "HEAD")

    def clone(self):
        self.git(self.root, "clone", "-q", self.origin, self.friend)
        self.git(self.friend, "config", "core.autocrlf", "false")

    def head(self):
        return self.git(self.friend, "rev-parse", "HEAD")

    def tag_sha(self, name):
        return self.git(self.friend, "rev-parse", f"{name}^{{commit}}")


class UpdaterBase(unittest.TestCase):
    def setUp(self):
        self.t = Tmp().__enter__()
        self.addCleanup(self.t.__exit__)
        self.cfg = mkcfg(self.t.path)
        self.env = git_env(self.t.path)
        self.log = os.path.join(self.t.path, "fake.log")
        home = os.path.join(self.t.path, "home")
        # 更新后的检查会起子进程跑仓库里的 rizhi.py：它们看到的环境必须是临时的，不能读到真实的配置、不能碰真实的定时任务
        p = mock.patch.dict(os.environ, dict(self.env, FAKE_LOG=self.log, HOME=home, USERPROFILE=home, PR_LEGACY="0",
                                             PR_CONFIG=os.path.join(self.t.path, "config.json"), PR__PATHS__DATA_ROOT=os.path.join(self.t.path, "data")))
        p.start()
        self.addCleanup(p.stop)
        for k in ("RIZHI_JOB", "RIZHI_SCHEDULED", "PHONE_ID"):
            os.environ.pop(k, None)
        root = os.path.join(self.t.path, "rel")
        os.makedirs(root)
        self.rel = FakeRelease(root, self.env)
        self.sent = []
        self.now = dt.datetime(2026, 10, 21, 10, 41, 0)

    # ---- 辅助
    def notify(self, text, key):
        self.sent.append((text, key))
        return True

    def updater(self, **kw):
        kw.setdefault("repo", self.rel.friend)
        kw.setdefault("notify", self.notify)
        kw.setdefault("clock", lambda: self.now)
        kw.setdefault("busy_wait", 0)
        kw.setdefault("skip_app", True)
        kw.setdefault("out", io.StringIO())
        kw.setdefault("python", sys.executable)
        return U.Updater(self.cfg, **kw)

    def run_update(self, **kw):
        up = self.updater(**kw)
        return up.run()

    def state(self):
        return U.load_state(self.cfg)

    def log_lines(self):
        try:
            with open(self.log, encoding="utf-8") as f:
                return f.read().splitlines()
        except OSError:
            return []

    def setup_friend_at(self, version="0.1.0", **kw):
        self.rel.release(version, **kw)
        self.rel.clone()

    def lock_dir(self):
        return os.path.join(self.t.path, "data", "logs", ".locks")


class VersionHelpersTest(unittest.TestCase):
    def test_parse_tag_only_strict_release_tags(self):
        self.assertEqual(U.parse_tag("v0.1.0"), (0, 1, 0))
        self.assertEqual(U.parse_tag("v10.20.30"), (10, 20, 30))
        for bad in ("v0.3", "v0.3.0-beta", "v1.2.3.4", "0.9.9", "V1.2.3", "release-9.9.9", "v01.2.3", "v1.2.x", "", "v", "main"):
            self.assertIsNone(U.parse_tag(bad), bad)

    def test_version_order_is_numeric_not_text(self):
        self.assertGreater(U.parse_tag("v0.10.0"), U.parse_tag("v0.9.0"))
        self.assertGreater(U.parse_tag("v1.0.0"), U.parse_tag("v0.99.99"))

    def test_changelog_sections_and_new_notes(self):
        text = "# 日知更新说明\n\n说明。\n\n## 0.3.0（2026-10-30）\n\n第三版。\n\n## 0.2.0（2026-10-25）\n\n第二版。\n- 要做：无\n\n## v0.1.0\n\n第一版。\n"
        self.assertEqual([v for v, _ in U.changelog_sections(text)], [(0, 3, 0), (0, 2, 0), (0, 1, 0)])
        got = U.new_notes(text, (0, 1, 0), (0, 3, 0))
        self.assertIn("第三版", got)
        self.assertIn("第二版", got)
        self.assertNotIn("第一版", got, "只给比当前新的几节")
        self.assertTrue(got.index("0.3.0") < got.index("0.2.0"), "新的在上")
        self.assertEqual(U.new_notes(text, (0, 3, 0), (0, 3, 0)), "")
        self.assertIn("第二版", U.new_notes(text, (0, 1, 0), (0, 2, 0)))
        self.assertNotIn("第三版", U.new_notes(text, (0, 1, 0), (0, 2, 0)), "不超过要更新到的版本")

    def test_clip_notes(self):
        long = "\n".join(f"- 第 {i} 条说明说明说明" for i in range(400))
        out = U.clip_notes(long, 500)
        self.assertLessEqual(len(out), 600)
        self.assertIn("全文见", out)
        self.assertEqual(U.clip_notes("短的", 500), "短的")

    def test_fetch_hint(self):
        self.assertIn("gh auth login", U.fetch_hint("fatal: could not read Username for 'https://github.com': terminal prompts disabled"))
        self.assertIn("gh auth login", U.fetch_hint("remote: Repository not found."))
        self.assertIn("没网", U.fetch_hint("fatal: unable to access 'https://github.com/x/y.git/': Could not resolve host: github.com"))
        self.assertEqual(U.fetch_hint("fatal: something else"), "")


class UpdateFlowTest(UpdaterBase):
    def test_no_new_version(self):
        self.setup_friend_at("0.1.0")
        head = self.rel.head()
        oc = self.run_update()
        self.assertEqual((oc.result, oc.exit_code), ("up-to-date", 0))
        self.assertIn("已是最新", oc.message)
        self.assertEqual(self.rel.head(), head)
        self.assertEqual(self.sent, [], "没有新版不打扰主人")
        self.assertEqual(self.log_lines(), [], "没有更新就不跑体检、冒烟")
        st = self.state()
        self.assertEqual((st["current"], st["latest"], st["last_result"]), ("0.1.0", "0.1.0", "up-to-date"))
        self.assertEqual(st["last_check"], "2026-10-21 10:41:00")

    def test_fast_forward_success_sends_new_changelog_sections(self):
        self.setup_friend_at("0.1.0", notes="第一版的说明。")
        self.rel.release("0.1.1", notes="修了一个小问题。")
        self.rel.release("0.2.0", notes="新增了自动更新的提示。")
        oc = self.run_update()
        self.assertEqual((oc.result, oc.exit_code), ("updated", 0), oc.message)
        self.assertEqual(self.rel.head(), self.rel.tag_sha("v0.2.0"), "快进到最高的 v0.2.0，不是 v0.1.1")
        with open(os.path.join(self.rel.friend, "VERSION"), encoding="utf-8") as f:
            self.assertEqual(f.read().strip(), "0.2.0")
        self.assertEqual(len(self.sent), 1)
        text, key = self.sent[0]
        self.assertIn("日知已更新：0.1.0 → 0.2.0", text)
        self.assertIn("新增了自动更新的提示", text)
        self.assertIn("修了一个小问题", text, "中间那一版的说明也要给（新增的几节）")
        self.assertNotIn("第一版的说明", text, "旧的不重复发")
        self.assertIn("update --to v0.1.0", text, "告诉主人怎么退回")
        self.assertEqual(key, "rizhi-update-ok-0.2.0-2026-10-21")
        calls = [ln.split(" ver=")[0] for ln in self.log_lines()]
        self.assertEqual(calls[0], "rizhi doctor --json --skip adb", "先用老代码跑一遍体检记下已有的红")
        self.assertIn("rizhi schedule install --changed --json", calls)
        self.assertIn("rizhi jobs --json", calls)
        self.assertEqual(calls[-1], "rizhi schedule restart", "最后重启本地网页")
        vers = [ln.split(" ver=")[1] for ln in self.log_lines()]
        self.assertEqual(vers[0], "0.1.0")
        self.assertTrue(all(v == "0.2.0" for v in vers[1:]), "更新后的检查都用新代码")
        st = self.state()
        self.assertEqual((st["current"], st["updated"]["from"], st["updated"]["to"]), ("0.2.0", "0.1.0", "0.2.0"))
        self.assertNotIn("failed", st)

    def test_only_newest_tag_is_considered_and_bad_tags_are_ignored(self):
        self.setup_friend_at("0.1.0")
        self.rel.release("0.2.0", notes="可以更新到这一版。")
        for bad in ("v0.3", "v0.3.0-beta", "0.9.9", "release-9.9.9", "v9.9.9.1", "V9.9.9"):
            self.rel.release("0.2.0", notes="不该更新到的。", tag=bad)         # 同一份内容再发一个格式不对的标签
        self.rel.git(self.rel.author, "push", "-q", "origin", "main")
        oc = self.run_update(check=True)
        self.assertEqual(oc.data["latest"], "0.2.0")
        self.assertEqual(oc.data["target"], "0.2.0")
        oc = self.run_update()
        self.assertEqual(oc.result, "updated")
        self.assertEqual(self.state()["current"], "0.2.0")

    def test_only_bad_tags_means_nothing_to_do(self):
        self.setup_friend_at("0.1.0")
        self.rel.release("0.5.0", tag="v0.5")
        self.rel.release("0.6.0", tag="0.6.0")
        head = self.rel.head()
        oc = self.run_update()
        self.assertEqual(oc.result, "up-to-date")
        self.assertEqual(self.rel.head(), head)

    def test_check_changes_nothing(self):
        self.setup_friend_at("0.1.0")
        self.rel.release("0.2.0", notes="看一眼就行。")
        head = self.rel.head()
        oc = self.run_update(check=True)
        self.assertEqual((oc.result, oc.exit_code), ("available", 0))
        self.assertIn("有新版 0.2.0", oc.message)
        self.assertIn("看一眼就行", oc.message)
        self.assertEqual(self.rel.head(), head)
        self.assertEqual(self.sent, [])
        self.assertEqual(self.log_lines(), [])
        self.assertFalse(os.path.exists(os.path.join(self.lock_dir(), "dispatch.lock")), "只检查不拿任务锁")

    def test_ignores_untracked_files(self):
        """未跟踪的文件不算「改过」：新版照常更新。"""
        self.setup_friend_at("0.1.0")
        self.rel.release("0.2.0")
        with open(os.path.join(self.rel.friend, "my-notes.txt"), "w", encoding="utf-8") as f:
            f.write("我自己的笔记\n")
        oc = self.run_update()
        self.assertEqual(oc.result, "updated", oc.message)
        self.assertTrue(os.path.exists(os.path.join(self.rel.friend, "my-notes.txt")))

    def test_dirty_worktree_is_left_alone(self):
        self.setup_friend_at("0.1.0")
        self.rel.release("0.2.0", notes="新版说明。")
        mine = os.path.join(self.rel.friend, "scripts", "foo.py")
        with open(mine, "w", encoding="utf-8") as f:
            f.write("print('我自己改的')\n")
        head = self.rel.head()
        oc = self.run_update()
        self.assertEqual((oc.result, oc.exit_code), ("blocked", 1))
        self.assertEqual(self.rel.head(), head)
        with open(mine, encoding="utf-8") as f:
            self.assertEqual(f.read(), "print('我自己改的')\n", "主人的改动原样留着")
        self.assertEqual(self.log_lines(), [], "没动手，就没有体检")
        self.assertEqual(len(self.sent), 1)
        text = self.sent[0][0]
        self.assertIn("自动更新先停", text)
        self.assertIn("scripts/foo.py", text, "告诉主人改过哪些文件")
        self.assertIn("你或你的 AI", text)
        self.assertIn("让你的 AI 处理", text)
        self.assertEqual(self.state()["blocked"]["files"], ["scripts/foo.py"])

    def test_blocked_notice_is_not_repeated_daily_and_scheduled_exit_is_zero(self):
        self.setup_friend_at("0.1.0")
        self.rel.release("0.2.0")
        with open(os.path.join(self.rel.friend, "scripts", "foo.py"), "a", encoding="utf-8") as f:
            f.write("# 改一下\n")
        oc = self.run_update(scheduled=True)
        self.assertEqual((oc.result, oc.exit_code), ("blocked", 0), "定时任务里已经通知过了，退出码 0，别被记成任务失败")
        self.assertEqual(len(self.sent), 1)
        self.now += dt.timedelta(days=1)
        self.run_update(scheduled=True)
        self.assertEqual(len(self.sent), 1, "同一个版本一直被挡着，不天天通知")
        self.now += dt.timedelta(days=U.BLOCK_REMIND_DAYS)
        self.run_update(scheduled=True)
        self.assertEqual(len(self.sent), 2, "过了一周再提醒一次")

    def test_stale_blocked_state_is_cleared_once_up_to_date(self):
        self.setup_friend_at("0.1.0")
        self.rel.release("0.2.0")
        with open(os.path.join(self.rel.friend, "scripts", "foo.py"), "a", encoding="utf-8") as f:
            f.write("# 改过\n")
        self.assertEqual(self.run_update().result, "blocked")
        self.assertIn("blocked", self.state())
        self.rel.git(self.rel.friend, "checkout", "--", "scripts/foo.py")                  # 主人的 AI 把仓库弄干净，自己合并到了新版
        self.rel.git(self.rel.friend, "merge", "--ff-only", "v0.2.0")
        self.assertEqual(self.run_update().result, "up-to-date")
        self.assertNotIn("blocked", self.state())

    def test_staged_change_counts_as_dirty(self):
        self.setup_friend_at("0.1.0")
        self.rel.release("0.2.0")
        with open(os.path.join(self.rel.friend, "scripts", "foo.py"), "a", encoding="utf-8") as f:
            f.write("# 改一下\n")
        self.rel.git(self.rel.friend, "add", "scripts/foo.py")
        self.assertEqual(self.run_update().result, "blocked")

    def test_local_commit_diverges_and_is_reported(self):
        self.setup_friend_at("0.1.0")
        self.rel.release("0.2.0")
        self.rel.write(self.rel.friend, "scripts/mine.py", "print('我的')\n")
        self.rel.git(self.rel.friend, "add", "-A")
        self.rel.git(self.rel.friend, "commit", "-q", "-m", "我加的")
        head = self.rel.head()
        oc = self.run_update()
        self.assertEqual(oc.result, "blocked")
        self.assertEqual(oc.data["kind"], "diverged")
        self.assertIn("scripts/mine.py", self.sent[0][0])
        self.assertIn("本地提交", self.sent[0][0])
        self.assertEqual(self.rel.head(), head)

    def test_untracked_file_in_the_way_blocks_without_touching_anything(self):
        self.setup_friend_at("0.1.0")
        self.rel.release("0.2.0", files={"newfile.txt": "新版新增的文件\n"})
        with open(os.path.join(self.rel.friend, "newfile.txt"), "w", encoding="utf-8") as f:
            f.write("我自己的同名文件\n")
        head = self.rel.head()
        oc = self.run_update()
        self.assertEqual((oc.result, oc.data["kind"]), ("blocked", "untracked"))
        self.assertIn("newfile.txt", self.sent[0][0])
        self.assertEqual(self.rel.head(), head)
        with open(os.path.join(self.rel.friend, "newfile.txt"), encoding="utf-8") as f:
            self.assertEqual(f.read(), "我自己的同名文件\n")

    def test_merge_in_progress_blocks(self):
        self.setup_friend_at("0.1.0")
        self.rel.release("0.2.0")
        git_dir = self.rel.git(self.rel.friend, "rev-parse", "--absolute-git-dir")
        with open(os.path.join(git_dir, "MERGE_HEAD"), "w") as f:
            f.write(self.rel.head() + "\n")
        oc = self.run_update()
        self.assertEqual((oc.result, oc.data["kind"]), ("blocked", "in-progress"))

    def test_post_check_new_red_rolls_back(self):
        self.setup_friend_at("0.1.0")
        orig = self.rel.head()
        self.rel.release("0.2.0", files={"DOCTOR_RED": ""})
        oc = self.run_update()
        self.assertEqual((oc.result, oc.exit_code), ("failed", 1), oc.message)
        self.assertEqual(self.rel.head(), orig, "退回原提交")
        self.assertFalse(os.path.exists(os.path.join(self.rel.friend, "DOCTOR_RED")))
        with open(os.path.join(self.rel.friend, "VERSION"), encoding="utf-8") as f:
            self.assertEqual(f.read().strip(), "0.1.0")
        self.assertEqual(len(self.sent), 1)
        self.assertIn("没成功", self.sent[0][0])
        self.assertIn("已经自动退回 0.1.0", self.sent[0][0])
        self.assertIn("新版本读不了你的配置", self.sent[0][0])
        calls = [ln.split(" ver=")[0] for ln in self.log_lines()]
        self.assertEqual(calls.count("rizhi schedule install --changed --json"), 2, "退回后日程也对齐回去（老代码）")
        self.assertEqual(self.log_lines()[-1].split(" ver=")[1], "0.1.0")
        self.assertNotIn("rizhi schedule restart", calls, "没成功就不重启网页")
        st = self.state()
        self.assertEqual(st["failed"]["target"], "0.2.0")

    def test_failed_target_is_not_retried_by_schedule_but_manual_retries(self):
        self.setup_friend_at("0.1.0")
        self.rel.release("0.2.0", files={"DOCTOR_RED": ""})
        self.assertEqual(self.run_update(scheduled=True).result, "failed")
        n = len(self.log_lines())
        self.now += dt.timedelta(days=1)
        oc = self.run_update(scheduled=True)
        self.assertEqual((oc.result, oc.exit_code), ("skipped-failed", 0))
        self.assertEqual(len(self.log_lines()), n, "定时任务不重复折腾同一个失败的版本")
        self.assertEqual(len(self.sent), 1, "也不重复通知")
        self.assertEqual(self.run_update().result, "failed", "手动 update 会再试一次")
        # 作者发了修好的新版：定时任务会去更新
        self.rel.release("0.2.1", remove=["DOCTOR_RED"], notes="修好了。")
        self.now += dt.timedelta(days=1)
        oc = self.run_update(scheduled=True)
        self.assertEqual(oc.result, "updated", oc.message)
        self.assertNotIn("failed", self.state())

    def test_preexisting_red_does_not_block_update(self):
        """这台机器本来就有红（比如没装 claude）：更新只看有没有新增的红。"""
        self.setup_friend_at("0.1.0", files={"PRE_RED": ""})
        self.rel.release("0.2.0")
        oc = self.run_update()
        self.assertEqual(oc.result, "updated", oc.message)

    def test_run_history_red_is_not_a_regression(self):
        """「各条线运行」是历史记录，不是代码的事，更新前后的红不比较它。"""
        self.setup_friend_at("0.1.0")
        self.rel.release("0.2.0", files={"RUN_RED": ""})
        self.assertEqual(self.run_update().result, "updated")

    def test_smoke_failure_rolls_back(self):
        self.setup_friend_at("0.1.0")
        orig = self.rel.head()
        self.rel.release("0.2.0", files={"SMOKE_FAIL": ""})
        oc = self.run_update()
        self.assertEqual(oc.result, "failed")
        self.assertIn("冒烟没过", oc.message)
        self.assertEqual(self.rel.head(), orig)

    def test_schedule_realign_failure_rolls_back(self):
        self.setup_friend_at("0.1.0")
        orig = self.rel.head()
        self.rel.release("0.2.0", files={"SCHEDULE_FAIL": ""})
        oc = self.run_update()
        self.assertEqual(oc.result, "failed")
        self.assertIn("重装有变化的定时任务没成功", oc.message)
        self.assertIn("假的失败", oc.message)
        self.assertEqual(self.rel.head(), orig)

    def test_jobs_failure_rolls_back(self):
        self.setup_friend_at("0.1.0")
        orig = self.rel.head()
        self.rel.release("0.2.0", files={"JOBS_FAIL": ""})
        oc = self.run_update()
        self.assertEqual(oc.result, "failed")
        self.assertIn("读不了配置或任务清单", oc.message)
        self.assertEqual(self.rel.head(), orig)

    def test_schedule_changes_are_reported(self):
        self.setup_friend_at("0.1.0")
        self.rel.release("0.2.0", files={"SCHEDULE_CHANGE": ""})
        out = io.StringIO()
        oc = self.run_update(out=out)
        self.assertEqual(oc.result, "updated")
        self.assertIn("日程有变化，已对齐：dispatch（install）", out.getvalue())

    def test_restart_failure_does_not_fail_the_update(self):
        self.setup_friend_at("0.1.0")
        self.rel.release("0.2.0", files={"RESTART_FAIL": ""})
        out = io.StringIO()
        oc = self.run_update(out=out)
        self.assertEqual(oc.result, "updated")
        self.assertIn("没能自动重启", out.getvalue())

    def test_no_rollback_when_worktree_changed_during_update(self):
        """更新期间工作区又被改了：reset --hard 会丢掉那些改动，所以不退，通知里说清楚怎么办。"""
        self.setup_friend_at("0.1.0")
        self.rel.release("0.2.0", files={"DOCTOR_RED": ""})

        def runner(argv, cwd=None, env=None, timeout=None):
            if argv[1:3] == [os.path.join(self.rel.friend, "rizhi.py"), "doctor"] and self.rel.head() == self.rel.tag_sha("v0.2.0"):
                with open(os.path.join(self.rel.friend, "scripts", "foo.py"), "a", encoding="utf-8") as f:
                    f.write("# 更新期间有人改了\n")
            return U.run_proc(argv, cwd=cwd, env=env, timeout=timeout)
        oc = self.run_update(runner=runner)
        self.assertEqual((oc.result, oc.exit_code), ("failed-no-rollback", 1), oc.message)
        self.assertIn("没能自动退回", self.sent[0][0])
        self.assertIn("git reset --hard", self.sent[0][0])
        self.assertEqual(self.rel.head(), self.rel.tag_sha("v0.2.0"))

    def test_fetch_failure_is_recorded_not_an_error(self):
        self.setup_friend_at("0.1.0")
        self.rel.release("0.2.0")
        moved = self.rel.origin + ".gone"
        os.rename(self.rel.origin, moved)
        head = self.rel.head()
        oc = self.run_update(scheduled=True)
        self.assertEqual((oc.result, oc.exit_code), ("fetch-failed", 0))
        self.assertIn("没连上更新源", oc.message)
        self.assertEqual(self.sent, [], "拉不到不打扰主人")
        self.assertEqual(self.rel.head(), head)
        ff = self.state()["fetch_fail"]
        self.assertEqual(ff["days"], ["2026-10-21"])
        self.assertTrue(ff["reason"])
        self.run_update(scheduled=True)
        self.assertEqual(self.state()["fetch_fail"]["days"], ["2026-10-21"], "同一天多次只算一天")
        for _ in range(2):
            self.now += dt.timedelta(days=1)
            oc = self.run_update(scheduled=True)
        self.assertEqual(self.state()["fetch_fail"]["days"], ["2026-10-21", "2026-10-22", "2026-10-23"])
        self.assertIn("连续 3 天", oc.message)
        # 网回来了：照常更新，失败记录清掉
        os.rename(moved, self.rel.origin)
        self.now += dt.timedelta(days=1)
        self.assertEqual(self.run_update(scheduled=True).result, "updated")
        self.assertNotIn("fetch_fail", self.state())

    def test_fetch_failure_manual_exit_zero_and_clear_message(self):
        self.setup_friend_at("0.1.0")
        os.rename(self.rel.origin, self.rel.origin + ".gone")
        oc = self.run_update()
        self.assertEqual((oc.result, oc.exit_code), ("fetch-failed", 0))

    def test_busy_job_skips_update(self):
        self.setup_friend_at("0.1.0")
        self.rel.release("0.2.0")
        held = portable.lock_file(os.path.join(self.lock_dir(), "dispatch.lock"))
        self.assertIsNotNone(held)
        try:
            head = self.rel.head()
            oc = self.run_update()
            self.assertEqual((oc.result, oc.exit_code), ("busy", 0))
            self.assertIn("dispatch", oc.message)
            self.assertEqual(self.rel.head(), head)
            self.assertEqual(self.log_lines(), [])
            self.assertEqual(self.state()["busy_skips"], 1)
        finally:
            held.close()
        self.assertEqual(self.run_update().result, "updated", "任务跑完以后可以更新；更新完所有锁都放掉了")
        for n in ("dispatch", "understand-noon", "pc-presence"):
            f = portable.lock_file(os.path.join(self.lock_dir(), f"{n}.lock"))
            self.assertIsNotNone(f, n)
            f.close()

    def test_service_job_does_not_count_as_busy_and_waits_then_proceeds(self):
        """常驻的本地网页一直占着自己的锁，不算「别的任务在跑」；别的任务跑完了，等一会儿就能更新。"""
        self.setup_friend_at("0.1.0")
        self.rel.release("0.2.0")
        web = portable.lock_file(os.path.join(self.lock_dir(), "tl-serve.lock"))
        busy = portable.lock_file(os.path.join(self.lock_dir(), "app-pull.lock"))
        naps = []

        def nap(sec):
            naps.append(sec)
            busy.close()                                   # 等了一轮，它跑完了
        try:
            oc = self.run_update(busy_wait=60, busy_poll=5, sleep=nap)
        finally:
            web.close()
        self.assertEqual(oc.result, "updated", oc.message)
        self.assertEqual(naps, [5])

    def test_locks_are_held_while_updating(self):
        """更新期间别的任务起不来（runner 拿不到锁会跳过），不会读到换了一半的代码。"""
        self.setup_friend_at("0.1.0")
        self.rel.release("0.2.0")
        seen = []

        def runner(argv, cwd=None, env=None, timeout=None):
            if argv[1:3] == [os.path.join(self.rel.friend, "rizhi.py"), "jobs"]:
                f = portable.lock_file(os.path.join(self.lock_dir(), "dispatch.lock"))
                seen.append(f is None)
                if f is not None:
                    f.close()
            return U.run_proc(argv, cwd=cwd, env=env, timeout=timeout)
        self.assertEqual(self.run_update(runner=runner).result, "updated")
        self.assertEqual(seen, [True])

    def test_second_manual_update_cannot_run_alongside(self):
        self.setup_friend_at("0.1.0")
        self.rel.release("0.2.0")
        other = portable.lock_file(os.path.join(self.lock_dir(), "update.lock"))
        try:
            oc = self.run_update()
        finally:
            other.close()
        self.assertEqual(oc.result, "busy")
        self.assertIn("另一个更新", oc.message)

    def test_scheduled_run_does_not_take_its_own_lock_again(self):
        """定时任务里 runner 已经拿着 update 的锁：update 自己不能再去拿（会拿不到）。"""
        self.setup_friend_at("0.1.0")
        self.rel.release("0.2.0")
        runner_lock = portable.lock_file(os.path.join(self.lock_dir(), "update.lock"), write_pid=True)
        try:
            with mock.patch.dict(os.environ, {"RIZHI_JOB": "update"}):
                oc = self.run_update(scheduled=True)
        finally:
            runner_lock.close()
        self.assertEqual(oc.result, "updated", oc.message)

    def test_not_a_git_clone(self):
        plain = os.path.join(self.t.path, "unzipped")
        os.makedirs(plain)
        with open(os.path.join(plain, "VERSION"), "w") as f:
            f.write("0.1.0\n")
        oc = self.run_update(repo=plain)
        self.assertEqual((oc.result, oc.exit_code), ("skipped", 1))
        self.assertIn("不是 git 克隆", oc.message)
        oc = self.run_update(repo=plain, scheduled=True)
        self.assertEqual(oc.exit_code, 0)

    def test_no_origin(self):
        self.rel.release("0.1.0")
        self.rel.git(self.rel.author, "remote", "remove", "origin")
        oc = self.run_update(repo=self.rel.author)
        self.assertEqual(oc.result, "skipped")
        self.assertIn("origin", oc.message)

    def test_to_specific_version_and_back(self):
        self.setup_friend_at("0.1.0")
        self.rel.release("0.2.0", notes="第二版。")
        self.rel.release("0.3.0", notes="第三版。")
        v1 = self.rel.head()                                  # 朋友现在在 v0.1.0
        # 手动指定 0.2.0（不是最新的）：换过去，并且自动更新暂停
        oc = self.run_update(to="v0.2.0")
        self.assertEqual(oc.result, "updated", oc.message)
        self.assertEqual(self.rel.head(), self.rel.tag_sha("v0.2.0"))
        self.assertEqual(self.state()["pinned"]["tag"], "v0.2.0")
        oc = self.run_update(scheduled=True)
        self.assertEqual((oc.result, oc.exit_code), ("pinned", 0))
        self.assertEqual(self.rel.head(), self.rel.tag_sha("v0.2.0"), "定时任务不把它更新回去")
        # 退回 0.1.0
        oc = self.run_update(to="v0.1.0")
        self.assertEqual(oc.result, "updated")
        self.assertEqual(self.rel.head(), v1)
        self.assertIn("日知已退回：0.2.0 → 0.1.0", self.sent[-1][0])
        self.assertIn("自动更新已暂停", self.sent[-1][0])
        with open(os.path.join(self.rel.friend, "VERSION"), encoding="utf-8") as f:
            self.assertEqual(f.read().strip(), "0.1.0")
        # 手动不带 --to：恢复，更新到最新，解除暂停
        oc = self.run_update()
        self.assertEqual(oc.result, "updated", oc.message)
        self.assertEqual(self.rel.head(), self.rel.tag_sha("v0.3.0"))
        self.assertNotIn("pinned", self.state())
        # 手动指定的就是最新版：不暂停
        self.run_update(to="v0.2.0")
        self.run_update(to="v0.3.0")
        self.assertNotIn("pinned", self.state())

    def test_to_accepts_number_without_v_and_rejects_bad_or_missing(self):
        self.setup_friend_at("0.1.0")
        self.rel.release("0.2.0")
        oc = self.run_update(to="0.2.0")
        self.assertEqual(oc.result, "updated")
        for bad in ("v9.9.9", "v0.2", "latest", "main"):
            oc = self.run_update(to=bad)
            self.assertEqual((oc.result, oc.exit_code), ("bad-target", 1), bad)
        self.assertIn("可用", self.run_update(to="v9.9.9").message.replace("仓库里有的版本", "可用"))

    def test_to_current_version_is_noop(self):
        self.setup_friend_at("0.1.0")
        oc = self.run_update(to="v0.1.0")
        self.assertEqual(oc.result, "up-to-date")
        self.assertEqual(self.log_lines(), [])

    def test_to_back_refuses_when_local_commits_would_be_lost(self):
        self.setup_friend_at("0.1.0")
        self.rel.release("0.2.0")
        self.assertEqual(self.run_update().result, "updated")
        self.rel.write(self.rel.friend, "scripts/mine.py", "print('我的')\n")
        self.rel.git(self.rel.friend, "add", "-A")
        self.rel.git(self.rel.friend, "commit", "-q", "-m", "我加的")
        head = self.rel.head()
        oc = self.run_update(to="v0.1.0")
        self.assertEqual((oc.result, oc.data["kind"]), ("blocked", "diverged"))
        self.assertEqual(self.rel.head(), head)

    def test_to_works_offline_if_tag_is_local(self):
        self.setup_friend_at("0.1.0")
        self.rel.release("0.2.0")
        self.assertEqual(self.run_update().result, "updated")
        os.rename(self.rel.origin, self.rel.origin + ".gone")
        oc = self.run_update(to="v0.1.0")
        self.assertEqual(oc.result, "updated", oc.message)

    def test_json_output(self):
        self.setup_friend_at("0.1.0")
        self.rel.release("0.2.0", notes="json 说明。")
        buf = io.StringIO()
        with mock.patch("sys.stdout", buf):
            rc = U.run_cli(self.cfg, check=True, as_json=True, repo=self.rel.friend, out=io.StringIO(), skip_app=True, notify=self.notify, clock=lambda: self.now)
        d = json.loads(buf.getvalue())
        self.assertEqual((rc, d["result"], d["current"], d["target"]), (0, "available", "0.1.0", "0.2.0"))
        self.assertIn("json 说明", d["notes"])

    def test_state_file_is_valid_json_and_keeps_short_history(self):
        self.setup_friend_at("0.1.0")
        for _ in range(14):
            self.run_update()
        hist = self.state()["history"]
        self.assertEqual(len(hist), 10)
        self.assertTrue(all(h["result"] == "up-to-date" for h in hist))

    def test_unexpected_exception_is_recorded(self):
        self.setup_friend_at("0.1.0")
        up = self.updater()
        with mock.patch.object(U.Updater, "_fetch", side_effect=RuntimeError("炸了")):
            with self.assertRaises(RuntimeError):
                up.run()
        self.assertEqual(self.state()["last_result"], "error")
        self.assertIn("炸了", self.state()["last_message"])


class Scripted:
    """假的外部命令：按 (关键词们, 返回) 规则匹配；gh / app.py 走它，别的（体检、冒烟、日程）转给真的子进程。没预料到的 gh / app.py 调用直接报错。"""

    def __init__(self, *rules, passthrough=True):
        self.rules, self.calls, self.passthrough = list(rules), [], passthrough

    def __call__(self, argv, cwd=None, env=None, timeout=None):
        line = " ".join(argv)
        fake = os.path.basename(argv[0]).startswith("gh") or "app.py" in line
        if fake or not self.passthrough:
            self.calls.append((list(argv), dict(env or {})))
            for words, resp in self.rules:
                if all(w in line for w in words):
                    return resp(argv) if callable(resp) else resp
            raise AssertionError(f"没预料到的外部命令：{argv}")
        return U.run_proc(argv, cwd=cwd, env=env, timeout=timeout)

    def seen(self, *words):
        return [a for a, _ in self.calls if all(w in " ".join(a) for w in words)]


def assets(*names):
    return 0, json.dumps({"assets": [{"name": n, "size": 1000} for n in names]}), ""


class AppUpdateTest(UpdaterBase):
    """手机线开着、Release 里的 App 比手机上装的新：gh release download → scripts/app.py update --apk。"""

    def setUp(self):
        super().setUp()
        self.devices = os.path.join(self.t.path, "devices.json")
        with open(self.devices, "w", encoding="utf-8") as f:
            json.dump({"main": {"name": "测试机", "label": "test-phone", "usb": "ABC123", "ts_ip": "", "lan": None, "size": [1080, 2400]}}, f)
        self.cfg = mkcfg(self.t.path, {"lines": {"app": True}, "devices": {"default": "main", "file": self.devices}})
        self.phone = ["0.1.0", 1]
        self.installed_with = []

    def phone_version(self):
        return None if self.phone is None else tuple(self.phone)

    def download(self, argv):
        d = argv[argv.index("--dir") + 1]
        with open(os.path.join(d, "rizhi-recorder-0.2.0.apk"), "wb") as f:
            f.write(b"PK-fake-apk")
        return 0, "", ""

    def install(self, argv):
        apk = argv[argv.index("--apk") + 1]
        self.installed_with.append((apk, os.path.isfile(apk) and os.path.getsize(apk)))
        self.phone = ["0.2.0", 2]
        return 0, "{}", ""

    def rules(self, *, supported=True, install=None, view=None):
        return [(["release", "view"], view or assets("rizhi-recorder-0.2.0.apk", "notes.txt")),
                (["release", "download"], self.download),
                (["app.py", "update", "--help"], (0, "usage: app.py update", "") if supported else (2, "", "invalid choice: 'update'")),
                (["app.py", "update", "--apk"], install or self.install)]

    def app_run(self, rules=None, **kw):
        sc = Scripted(*(rules if rules is not None else self.rules()))
        kw.setdefault("skip_app", False)
        kw.setdefault("gh", "gh")
        oc = self.run_update(runner=sc, phone_version=self.phone_version, **kw)
        return oc, sc

    def test_newer_apk_is_downloaded_and_installed(self):
        self.setup_friend_at("0.1.0")
        oc, sc = self.app_run()
        self.assertEqual(oc.result, "up-to-date")
        self.assertIn("手机上的 App 已更新到 0.2.0（原来是 0.1.0）", oc.message)
        view = sc.seen("release", "view")
        self.assertEqual(view[0][:4], ["gh", "release", "view", "v0.1.0"], "取的是当前代码这一版（标签）的 Release")
        dl = sc.seen("release", "download")[0]
        self.assertEqual(dl[:4], ["gh", "release", "download", "v0.1.0"])
        self.assertIn("rizhi-recorder-*.apk", dl)
        self.assertIn("--clobber", dl)
        self.assertEqual(len(self.installed_with), 1)
        apk, size = self.installed_with[0]
        self.assertTrue(apk.endswith("rizhi-recorder-0.2.0.apk"))
        self.assertEqual(size, len(b"PK-fake-apk"), "调 app.py update 的时候安装包已经在缓存目录里")
        self.assertFalse(os.path.exists(apk), "装完把缓存里的安装包删掉")
        install_env = [e for a, e in sc.calls if "--apk" in a][0]
        self.assertEqual(install_env.get("PHONE_ID"), "main", "按配置的默认手机装")
        self.assertEqual(len(self.sent), 1)
        self.assertTrue(self.sent[0][1].startswith("rizhi-update-app-0.2.0"))
        self.assertEqual(self.state()["app"]["phone"], "0.2.0")

    def test_phone_already_has_it_nothing_downloaded(self):
        self.setup_friend_at("0.1.0")
        self.phone = ["0.2.0", 2]
        oc, sc = self.app_run()
        self.assertEqual(sc.seen("release", "download"), [])
        self.assertEqual(self.sent, [])
        self.assertNotIn("App", oc.message)
        self.phone = ["0.3.0", 3]                         # 手机上的比 Release 里的还新（作者自己装了更新的）：不降级
        oc, sc = self.app_run()
        self.assertEqual(sc.seen("release", "download"), [])

    def test_app_update_command_missing_says_so_once(self):
        """scripts/app.py 还没有 update 子命令（App 那块没做完）：不下载、不装，说一句「下次更新时再装」，同一个版本只通知一次。"""
        self.setup_friend_at("0.1.0")
        oc, sc = self.app_run(self.rules(supported=False))
        self.assertEqual(oc.result, "up-to-date")
        self.assertIn("App 有新版 0.2.0", oc.message)
        self.assertIn("下次更新时再装", oc.message)
        self.assertEqual(sc.seen("release", "download"), [])
        self.assertEqual(len(self.sent), 1)
        self.assertIn("下次更新时再装", self.sent[0][0])
        self.now += dt.timedelta(days=1)
        self.app_run(self.rules(supported=False))
        self.assertEqual(len(self.sent), 1, "第二天不重复说")

    def test_install_failure_is_reported_and_does_not_fail_update(self):
        self.setup_friend_at("0.1.0")
        oc, sc = self.app_run(self.rules(install=(1, "", "adb: device offline")))
        self.assertEqual((oc.result, oc.exit_code), ("up-to-date", 0))
        self.assertIn("这次没装成", oc.message)
        self.assertIn("device offline", oc.message)
        self.assertEqual(len(self.sent), 1)
        self.assertIn("没装成", self.state()["app"]["note"])
        self.assertFalse(os.path.exists(os.path.join(self.cfg.path("paths.state_dir"), "update-cache", "v0.1.0")), "缓存清掉")

    def test_exit_10_means_pushed_waiting_for_a_tap(self):
        """app.py update 退出 10：已推到手机、要主人在手机上点一下。通知里说「手机上点一下安装」，不算失败；隔天不重复推；点过之后清掉。"""
        self.setup_friend_at("0.1.0")
        oc, sc = self.app_run(self.rules(install=(10, "{}", "")))
        self.assertEqual((oc.result, oc.exit_code), ("up-to-date", 0))
        self.assertIn("手机上点一下安装", oc.message)
        self.assertNotIn("没装成", oc.message)
        self.assertEqual(len(self.sent), 1)
        self.assertIn("手机上点一下安装", self.sent[0][0])
        st = self.state()["app"]
        self.assertEqual(st["pending"]["version"], "0.2.0")
        self.assertIn("点一下安装", st["note"], "体检里看得到它在等主人点")
        # 隔天：手机上还是老的，但刚推过——不重新下载、不再推、不再通知
        self.now += dt.timedelta(days=1)
        oc, sc = self.app_run(self.rules(install=(10, "{}", "")))
        self.assertEqual(sc.seen("release", "download"), [])
        self.assertEqual(len(self.sent), 1)
        # 只检查：说一句已经推到手机
        oc, sc = self.app_run(check=True)
        self.assertIn("已经推到手机，手机上点一下安装", oc.message)
        # 主人点了：手机上变成新版，pending 清掉，不再说什么
        self.phone = ["0.2.0", 2]
        oc, sc = self.app_run()
        self.assertNotIn("pending", self.state()["app"])
        self.assertEqual(sc.seen("release", "download"), [])
        self.assertEqual(len(self.sent), 1)

    def test_exit_10_is_pushed_again_after_a_few_days_but_not_forever(self):
        self.setup_friend_at("0.1.0")
        ten = self.rules(install=(10, "{}", ""))
        self.app_run(ten)
        for _ in range(8):                                # 一直没人点，每次隔 3 天
            self.now += dt.timedelta(days=3)
            self.app_run(ten)
        self.assertEqual(len(self.sent), 3, "同一个版本最多推并通知 3 次")
        self.assertEqual(self.state()["app"]["pending"]["n"], 3)

    def test_installed_version_must_read_back(self):
        """app.py 说成功了，读回来手机上的版本不对：不当成功。"""
        self.setup_friend_at("0.1.0")
        oc, sc = self.app_run(self.rules(install=(0, "{}", "")))
        self.assertIn("装完读回来手机上的版本是 0.1.0", oc.message)
        self.assertNotIn("已更新到", oc.message)

    def test_download_failure(self):
        self.setup_friend_at("0.1.0")
        rules = self.rules()
        rules[1] = (["release", "download"], (1, "", "HTTP 404: Not Found"))
        oc, sc = self.app_run(rules)
        self.assertIn("安装包没下载成功", oc.message)
        self.assertEqual(self.installed_with, [])

    def test_phone_unreachable_is_quiet(self):
        self.setup_friend_at("0.1.0")
        self.phone = None
        oc, sc = self.app_run()
        self.assertEqual(sc.seen("release", "download"), [])
        self.assertEqual(self.sent, [])
        self.assertIn("手机没连上", self.state()["app"]["note"])
        self.assertEqual(oc.result, "up-to-date")

    def test_release_without_apk_or_gh_failure_is_quiet(self):
        self.setup_friend_at("0.1.0")
        oc, sc = self.app_run(self.rules(view=assets("notes.txt", "rizhi-recorder-debug.apk")))
        self.assertEqual(self.sent, [])
        self.assertIn("没有 App 安装包", self.state()["app"]["note"])
        oc, sc = self.app_run(self.rules(view=(1, "", "gh: HTTP 404")))
        self.assertIn("读不到 Release", self.state()["app"]["note"])
        self.assertEqual(oc.result, "up-to-date")

    def test_picks_highest_apk_when_several(self):
        self.setup_friend_at("0.1.0")
        oc, sc = self.app_run(self.rules(view=assets("rizhi-recorder-0.2.0.apk", "rizhi-recorder-0.10.0.apk", "rizhi-recorder-0.9.0.apk")))
        self.assertEqual(self.state()["app"]["release"], "0.10.0")

    def test_gh_missing_is_quiet(self):
        self.setup_friend_at("0.1.0")
        real_which = shutil.which
        with mock.patch.object(U.shutil, "which", side_effect=lambda name, path=None: "" if name == "gh" else real_which(name, path=path)):
            oc, sc = self.app_run(gh=None)
        self.assertEqual(sc.calls, [])
        self.assertIn("没找到 gh", self.state()["app"]["note"])
        self.assertEqual(oc.result, "up-to-date")

    def test_not_wanted_means_no_gh_and_no_adb_calls(self):
        self.setup_friend_at("0.1.0")
        for label, cfg, kw in (("lines.app 关着", mkcfg(self.t.path, {"lines": {"app": False}, "devices": {"default": "main", "file": self.devices}}), {}),
                               ("没登记手机", mkcfg(self.t.path, {"lines": {"app": True}, "devices": {"file": os.path.join(self.t.path, "none.json")}}), {}),
                               ("--skip-app", self.cfg, {"skip_app": True})):
            self.cfg = cfg
            oc, sc = self.app_run([], **kw)                 # 没有任何规则：碰一下 gh / app.py 都会报错
            self.assertEqual(sc.calls, [], label)
            self.assertEqual(oc.result, "up-to-date", label)

    def test_update_success_message_carries_app_line_in_one_notification(self):
        self.setup_friend_at("0.1.0")
        self.rel.release("0.2.0", notes="新版说明。")
        oc, sc = self.app_run()
        self.assertEqual(oc.result, "updated", oc.message)
        self.assertEqual(len(self.sent), 1, "更新说明和 App 的一句话放在同一条通知里")
        self.assertIn("新版说明", self.sent[0][0])
        self.assertIn("手机上的 App 已更新到 0.2.0", self.sent[0][0])
        self.assertEqual(sc.seen("release", "view")[0][3], "v0.2.0", "取的是刚更新到的那一版的 Release")
        self.assertEqual(sc.seen("release", "download")[0][3], "v0.2.0")

    def test_check_only_mentions_app(self):
        self.setup_friend_at("0.1.0")
        self.rel.release("0.2.0")
        oc, sc = self.app_run(check=True)
        self.assertEqual(oc.result, "available")
        self.assertIn("手机上的 App 有新版 0.2.0（手机上是 0.1.0），更新时会自动装", oc.message)
        self.assertEqual(sc.seen("release", "download"), [])
        self.assertEqual(self.installed_with, [])
        self.assertEqual(self.sent, [])

    def test_blocked_update_does_not_touch_app(self):
        self.setup_friend_at("0.1.0")
        self.rel.release("0.2.0")
        with open(os.path.join(self.rel.friend, "scripts", "foo.py"), "a", encoding="utf-8") as f:
            f.write("# 改过\n")
        oc, sc = self.app_run([])
        self.assertEqual(oc.result, "blocked")
        self.assertEqual(sc.calls, [])

    def test_going_back_does_not_downgrade_app(self):
        self.setup_friend_at("0.1.0")
        self.rel.release("0.2.0")
        self.assertEqual(self.run_update().result, "updated")
        self.phone = ["0.2.0", 2]
        oc, sc = self.app_run([], to="v0.1.0")
        self.assertEqual(oc.result, "updated")
        self.assertEqual(sc.calls, [])


class PhoneVersionParseTest(unittest.TestCase):
    def test_reads_dumpsys_output(self):
        t = Tmp().__enter__()
        self.addCleanup(t.__exit__)
        devices = os.path.join(t.path, "devices.json")
        with open(devices, "w", encoding="utf-8") as f:
            json.dump({"main": {"name": "测试机", "label": "p", "usb": "ABC123", "ts_ip": "", "lan": None, "size": [1080, 2400]}}, f)
        cfg = mkcfg(t.path, {"lines": {"app": True}, "devices": {"default": "main", "file": devices}})
        dump = "    versionCode=7 minSdk=29 targetSdk=34\n    versionName=0.3.1\n"
        calls = []

        def runner(argv, cwd=None, env=None, timeout=None):
            calls.append(argv)
            return 0, dump, ""
        up = U.Updater(cfg, repo=t.path, runner=runner, out=io.StringIO())
        fake_pc = mock.MagicMock()
        fake_pc.device.return_value = {"configured": True}
        fake_pc.adb_target.return_value = "ABC123"
        fake_pc.app_package.return_value = "app.rizhi.recorder"
        with mock.patch.dict(sys.modules, {"phone_conf": fake_pc}):
            self.assertEqual(up.phone_version(), ("0.3.1", 7))
            self.assertEqual(calls[0][1:3], ["-s", "ABC123"])
            self.assertIn("dumpsys package app.rizhi.recorder", calls[0][-1])
            self.assertEqual([c for c in calls[0] if c == "install"], [], "只读")
            fake_pc.adb_target.return_value = ""
            self.assertIsNone(up.phone_version(), "没有可用的连接就是读不到")
        runner2 = lambda argv, cwd=None, env=None, timeout=None: (1, "", "error: device offline")      # noqa: E731
        up2 = U.Updater(cfg, repo=t.path, runner=runner2, out=io.StringIO())
        fake_pc.adb_target.return_value = "ABC123"
        with mock.patch.dict(sys.modules, {"phone_conf": fake_pc}):
            self.assertIsNone(up2.phone_version())


class DoctorUpdateTest(UpdaterBase):
    """体检里「自动更新」一节：只读本地状态，不联网（update.auto 关着时才用 ls-remote 问一下有没有新版）。"""

    def lines(self, cfg=None, repo=None):
        cfg = cfg or self.cfg
        ctx = mkctx(cfg, "macos", repo=repo or self.rel.friend)
        rep = D.Report()
        D._update(rep, cfg, ctx)
        return rep.items

    def levels(self, **kw):
        return [(lv, t) for g, lv, t in self.lines(**kw) if g == "自动更新"]

    def find(self, items, word):
        return [(lv, t) for lv, t in items if word in t]

    def test_fresh_install_is_green_with_version(self):
        self.setup_friend_at("0.1.0")
        items = self.levels()
        self.assertEqual(items[0][0], "ok")
        self.assertIn("日知 0.1.0", items[0][1])
        self.assertIn("每天 10:41", items[0][1])
        self.assertIn("还没检查过", items[0][1])
        self.assertEqual([lv for lv, _ in items if lv != "ok"], [])

    def test_after_a_check_shows_last_result(self):
        self.setup_friend_at("0.1.0")
        self.run_update()
        items = self.levels()
        self.assertIn("上次检查 2026-10-21 10:41:00", items[0][1])
        self.assertIn("已是最新", items[0][1])

    def test_not_a_clone_is_warned(self):
        plain = os.path.join(self.t.path, "unzipped")
        os.makedirs(plain)
        items = self.levels(repo=plain)
        self.assertTrue(self.find(items, "不是 git 克隆"))
        self.assertEqual(self.find(items, "不是 git 克隆")[0][0], "warn")

    def test_fetch_failures_yellow_only_after_three_days(self):
        self.setup_friend_at("0.1.0")
        U.save_state(self.cfg, {"fetch_fail": {"days": ["2026-10-20", "2026-10-21"], "reason": "没网", "last": "x"}})
        self.assertFalse(self.find(self.levels(), "没连上更新源"))
        U.save_state(self.cfg, {"fetch_fail": {"days": ["2026-10-19", "2026-10-20", "2026-10-21"], "reason": "登录凭据过期", "last": "2026-10-21 10:41:00"}})
        got = self.find(self.levels(), "没连上更新源")
        self.assertEqual(got[0][0], "warn")
        self.assertIn("连续 3 天", got[0][1])
        self.assertIn("登录凭据过期", got[0][1])

    def test_blocked_failed_and_pinned_are_warned(self):
        self.setup_friend_at("0.1.0")
        U.save_state(self.cfg, {"blocked": {"target": "0.2.0", "kind": "dirty", "files": ["scripts/foo.py"], "detail": ""},
                                "failed": {"target": "0.3.0", "at": "2026-10-21 10:50:00", "reason": "冒烟没过", "rolled_back": True},
                                "pinned": {"tag": "v0.1.0", "at": "x"}, "busy_skips": 4})
        items = self.levels()
        self.assertTrue(self.find(items, "scripts/foo.py"))
        self.assertTrue(self.find(items, "让你的 AI"))
        self.assertTrue(self.find(items, "冒烟没过"))
        self.assertTrue(self.find(items, "已退回"))
        self.assertTrue(self.find(items, "手动停在 v0.1.0"))
        self.assertTrue(self.find(items, "连续 4 次因为别的任务"))
        self.assertTrue(all(lv in ("ok", "warn") for lv, _ in items), "只黄不红：更新的事不该把体检弄红")

    def test_known_newer_version_not_installed_yet(self):
        self.setup_friend_at("0.1.0")
        U.save_state(self.cfg, {"latest": "0.2.0", "last_check": "2026-10-21 10:41:00", "last_result": "busy"})
        self.assertTrue(self.find(self.levels(), "更新源上有新版 0.2.0"))

    def test_https_without_credential_helper_is_warned(self):
        self.setup_friend_at("0.1.0")
        self.rel.git(self.rel.friend, "remote", "set-url", "origin", "https://example.invalid/x/rizhi.git")
        got = self.find(self.levels(), "凭据助手")
        self.assertTrue(got)
        self.assertIn("gh auth setup-git", got[0][1])
        self.rel.git(self.rel.friend, "config", "credential.helper", "store")
        self.assertFalse(self.find(self.levels(), "凭据助手"))

    def test_auto_off_checks_remote_and_hints_new_version(self):
        self.setup_friend_at("0.1.0")
        cfg = mkcfg(self.t.path, {"update": {"auto": False}})
        items = self.levels(cfg=cfg)
        self.assertIn("自动更新关着", items[0][1])
        self.assertTrue(self.find(items, "已是最新"))
        self.rel.release("0.2.0")
        items = self.levels(cfg=cfg)
        got = self.find(items, "有新版 v0.2.0")
        self.assertEqual(got[0][0], "warn")
        self.assertIn("rizhi.py update", got[0][1])

    def test_auto_on_never_touches_the_network(self):
        self.setup_friend_at("0.1.0")
        os.rename(self.rel.origin, self.rel.origin + ".gone")             # 更新源没了：auto 开着时体检不该去问它
        with mock.patch.object(U, "remote_latest_tag", side_effect=AssertionError("体检不该联网")):
            self.levels()

    def test_gh_missing_when_app_line_on(self):
        self.setup_friend_at("0.1.0")
        devices = os.path.join(self.t.path, "devices.json")
        with open(devices, "w", encoding="utf-8") as f:
            json.dump({"main": {"name": "测试机", "label": "p", "usb": "ABC123", "ts_ip": "", "lan": None, "size": [1080, 2400]}}, f)
        cfg = mkcfg(self.t.path, {"lines": {"app": True}, "devices": {"default": "main", "file": devices}})
        real_which = shutil.which
        with mock.patch("shutil.which", side_effect=lambda name, path=None: "" if name == "gh" else real_which(name, path=path)):
            self.assertTrue(self.find(self.levels(cfg=cfg), "没找到 gh"))

    def test_full_doctor_has_the_group_and_does_not_crash(self):
        self.setup_friend_at("0.1.0")
        rep = D.run_doctor(self.cfg, platform="macos", skip=("adb",), ctx=mkctx(self.cfg, "macos", repo=self.rel.friend))
        groups = [g for g, _, _ in rep.items]
        self.assertIn("自动更新", groups)
        self.assertIn("自动更新", rep.render())
        self.assertLess(D.ORDER.index("自动更新"), D.ORDER.index("定时任务"))


class RealRepoUpdateTest(UpdaterBase):
    """用真的日知代码（本仓库当前的文件）当「发布仓库」的内容，走一遍真的 rizhi.py：更新后的日程对齐、体检、冒烟、网页重启都是真代码在子进程里跑
    （环境是临时的：临时 HOME、临时配置、临时数据目录，没有任何真的定时任务）。"""

    def tracked_files(self):
        r = subprocess.run(["git", "ls-files", "-z"], cwd=REPO, capture_output=True, text=True, encoding="utf-8")
        files = [f for f in r.stdout.split("\0") if f] if r.returncode == 0 else []
        if files:
            return files
        # 不是 git 仓库（下载的压缩包、发布脚本解出来的快照）：整个目录都算，跳过缓存和运行时目录
        out = []
        for d, dirs, names in os.walk(REPO):
            dirs[:] = [x for x in dirs if x not in (".git", "__pycache__", "node_modules", ".venv")]
            out += [os.path.relpath(os.path.join(d, n), REPO).replace(os.sep, "/") for n in names if not n.endswith(".pyc")]
        return out

    def real_release(self, version, notes, patch=None):
        a = self.rel.author
        for rel in self.tracked_files():
            src = os.path.join(REPO, *rel.split("/"))
            if os.path.isfile(src):
                dst = os.path.join(a, *rel.split("/"))
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copyfile(src, dst)
        self.rel.write(a, "VERSION", version + "\n")
        self.rel.sections.insert(0, f"## {version}（2026-10-2{len(self.rel.sections)}）\n\n{notes}\n\n要你做什么：不用做什么。")
        self.rel.write(a, "CHANGELOG.md", "# 日知更新说明\n\n" + "\n\n".join(self.rel.sections) + "\n")
        if patch:
            patch(a)
        self.rel.git(a, "add", "-A")
        self.rel.git(a, "commit", "-q", "-m", f"发布 {version}")
        self.rel.git(a, "tag", "-a", "-m", version, f"v{version}")
        self.rel.git(a, "push", "-q", "origin", "main", f"v{version}")

    def test_real_code_update_end_to_end(self):
        self.real_release("0.1.0", "第一版。")
        self.rel.clone()
        self.real_release("0.2.0", "真代码更新的测试说明。")
        out = io.StringIO()
        oc = self.run_update(out=out)
        self.assertEqual((oc.result, oc.exit_code), ("updated", 0), out.getvalue() + oc.message)
        self.assertEqual(self.rel.head(), self.rel.tag_sha("v0.2.0"))
        self.assertIn("真代码更新的测试说明", self.sent[0][0])
        r = subprocess.run([sys.executable, os.path.join(self.rel.friend, "rizhi.py"), "--version"], capture_output=True, text=True, encoding="utf-8",
                           env=dict(os.environ), cwd=self.rel.friend)
        self.assertIn("日知 0.2.0", r.stdout)

    def test_real_code_broken_new_version_is_rolled_back(self):
        self.real_release("0.1.0", "第一版。")
        self.rel.clone()
        orig = self.rel.head()
        self.real_release("0.2.0", "这一版是坏的。", patch=lambda a: self.rel.write(a, "scripts/sched/jobs.py", "这不是 Python ((\n"))
        out = io.StringIO()
        oc = self.run_update(out=out)
        self.assertEqual(oc.result, "failed", oc.message)
        self.assertEqual(self.rel.head(), orig, "退回原提交")
        self.assertIn("已经自动退回 0.1.0", self.sent[0][0])
        r = subprocess.run([sys.executable, os.path.join(self.rel.friend, "rizhi.py"), "jobs", "--json"], capture_output=True, text=True, encoding="utf-8",
                           env=dict(os.environ), cwd=self.rel.friend)
        self.assertEqual(r.returncode, 0, "退回之后 rizhi.py 又能跑了")

    def test_real_cli_check_and_update(self):
        """命令行入口本身：rizhi.py update --check --json / rizhi.py update，在临时环境里对着假的发布仓库。"""
        self.real_release("0.1.0", "第一版。")
        self.rel.clone()
        self.real_release("0.2.0", "命令行测试说明。")
        env = dict(os.environ)
        py, rz = sys.executable, os.path.join(self.rel.friend, "rizhi.py")
        r = subprocess.run([py, rz, "update", "--check", "--json"], capture_output=True, text=True, encoding="utf-8", env=env, cwd=self.rel.friend)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        d = json.loads(r.stdout)
        self.assertEqual((d["result"], d["current"], d["target"]), ("available", "0.1.0", "0.2.0"))
        self.assertEqual(self.rel.head(), self.rel.tag_sha("v0.1.0"), "--check 不改任何东西")
        r = subprocess.run([py, rz, "update", "--skip-app"], capture_output=True, text=True, encoding="utf-8", env=env, cwd=self.rel.friend)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("日知已更新：0.1.0 → 0.2.0", r.stdout)
        self.assertEqual(self.rel.head(), self.rel.tag_sha("v0.2.0"))
        outbox = os.path.join(self.t.path, "data", "个人记录", "时间线", "outbox")          # 通知走配置的 notify.kind（缺省 file：写进数据目录）
        texts = []
        for fn in os.listdir(outbox):
            if fn.endswith(".jsonl"):
                with open(os.path.join(outbox, fn), encoding="utf-8") as f:
                    texts += f.read().splitlines()
        self.assertTrue(any("命令行测试说明" in m for m in texts), texts)
        r = subprocess.run([py, rz, "update"], capture_output=True, text=True, encoding="utf-8", env=env, cwd=self.rel.friend)
        self.assertEqual(r.returncode, 0)
        self.assertIn("已是最新", r.stdout)
        r = subprocess.run([py, rz, "update", "--to", "v9.9.9"], capture_output=True, text=True, encoding="utf-8", env=env, cwd=self.rel.friend)
        self.assertEqual(r.returncode, 1)
        self.assertIn("没有 v9.9.9", r.stdout)


if __name__ == "__main__":
    unittest.main()
