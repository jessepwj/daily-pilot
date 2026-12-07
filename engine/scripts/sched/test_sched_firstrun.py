"""第一次安装的几处缺省行为（2026-10 验收修复）：不写称呼也能装、setup 顺手建本人人物卡并固定 python、占位不放过、整理停下等会话回答不记成失败。
全部在临时目录里跑：HOME、数据目录、配置文件都指到临时目录，不起真任务。
  cd scripts && python3 -m sched.test_sched_firstrun
"""
import io
import json
import os
import subprocess
import sys
import unittest

from . import answers as A
from . import jobs as J
from . import runner as R
from .testkit import RIZHI, Tmp, clean_env, mkcfg


def read_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


class SetupDefaults(unittest.TestCase):
    def setUp(self):
        self.t = Tmp().__enter__()
        self.addCleanup(self.t.__exit__)
        self.tmp = self.t.path
        home = os.path.join(self.tmp, "home")
        os.makedirs(home)
        self.env = clean_env(home, PR_CONFIG=os.path.join(self.tmp, "out", "config.json"), USER="linzhi")
        self.env.pop("USERNAME", None)
        self.data = os.path.join(self.tmp, "rizhi-data")
        self.answers = {"data_dir": self.data, "lines": ["pc"], "notify": {"kind": "file"}}

    def apply(self, answers=None, **kw):
        return A.apply(self.answers if answers is None else answers, env=self.env, **kw)

    def people(self):
        return read_json(os.path.join(self.data, "个人记录", "时间线", "people.json"))

    def test_no_owner_name_takes_system_user_and_says_so(self):
        res = self.apply()
        self.assertEqual(res["read_back_errors"], [])
        self.assertEqual(read_json(res["config_path"])["owner"]["name"], "linzhi")
        self.assertTrue(any("linzhi" in n and "系统用户名" in n for n in res["notes"]), res["notes"])

    def test_explicit_owner_name_wins_and_no_note(self):
        res = self.apply(dict(self.answers, owner_name="林知"))
        self.assertEqual(read_json(res["config_path"])["owner"]["name"], "林知")
        self.assertFalse(any("系统用户名" in n for n in res["notes"]))

    def test_existing_owner_name_is_kept_when_answers_omit_it(self):
        self.apply(dict(self.answers, owner_name="林知"))
        res = self.apply(dict(self.answers, notify={"kind": "none"}))
        self.assertEqual(read_json(res["config_path"])["owner"]["name"], "林知")

    def test_owner_card_is_created_once_and_other_cards_are_untouched(self):
        res = self.apply(dict(self.answers, owner_name="林知", owner_aliases=["小林"]))
        self.assertTrue(res["people_path"].endswith("people.json"))
        doc = self.people()
        owners = [c for c in doc["people"] if c.get("role") == "本人"]
        self.assertEqual([c["name"] for c in owners], ["林知"])
        self.assertEqual(owners[0]["aliases"], ["小林"])
        again = self.apply(dict(self.answers, owner_name="林知", owner_aliases=["小林"]))
        self.assertEqual(again["written"], [], "同一份答案再跑不该改任何文件")
        # 别人的卡：已经有本人卡就一个字不动；没有本人卡就补一张、别人的卡保留
        path = res["people_path"]
        doc["people"].append({"name": "老陈", "role": "朋友"})
        with open(path, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False)
        self.apply(dict(self.answers, owner_name="林知"))
        self.assertEqual([c["name"] for c in self.people()["people"]], ["林知", "老陈"])
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"people": [{"name": "老陈", "role": "朋友"}]}, f, ensure_ascii=False)
        self.apply(dict(self.answers, owner_name="林知"))
        self.assertEqual([c["name"] for c in self.people()["people"]], ["老陈", "林知"])
        self.assertTrue(os.path.isfile(path + ".bak"), "改已有的人物表之前留一份备份")

    def test_broken_people_file_is_not_overwritten(self):
        res = self.apply(dict(self.answers, owner_name="林知"))
        with open(res["people_path"], "w", encoding="utf-8") as f:
            f.write("{坏的")
        again = self.apply(dict(self.answers, owner_name="林知"))
        with open(again["people_path"], encoding="utf-8") as f:
            self.assertEqual(f.read(), "{坏的")
        self.assertTrue(any("people.json" in n for n in again["notes"]), again["notes"])

    def test_dry_run_names_the_people_file_and_writes_nothing(self):
        res = self.apply(dry_run=True)
        self.assertTrue(res["people_path"].startswith(self.data))
        self.assertFalse(os.path.exists(self.data))

    def test_tools_python_is_pinned_to_the_running_python(self):
        res = self.apply()
        self.assertEqual(read_json(res["config_path"])["tools"]["python"], sys.executable)

    def test_tools_python_user_choice_is_kept_but_a_missing_one_is_replaced(self):
        mine = os.path.join(self.tmp, "mypython")
        with open(mine, "w", encoding="utf-8") as f:
            f.write("#!/bin/sh\n")
        res = self.apply(dict(self.answers, python=mine))
        self.assertEqual(read_json(res["config_path"])["tools"]["python"], mine)
        res = self.apply()                                      # 现有配置里的路径还在 → 不动
        self.assertEqual(read_json(res["config_path"])["tools"]["python"], mine)
        os.remove(mine)                                         # 路径已经不存在（换了 python、重装了）→ 改回运行 setup 的这个
        res = self.apply()
        self.assertEqual(read_json(res["config_path"])["tools"]["python"], sys.executable)

    def test_placeholder_in_any_device_field_is_refused(self):
        dev = {"main": {"name": "我的手机", "label": "redmi-test", "usb": "ABC123", "ts_ip": "", "size": [1080, 2400]}}
        for field in ("name", "label", "usb"):
            bad = {"main": dict(dev["main"], **{field: "REPLACE_ME"})}
            with self.assertRaises(A.AnswersError) as cm:
                self.apply(dict(self.answers, lines=["phone"], devices=bad))
            self.assertIn("REPLACE_ME", "\n".join(cm.exception.problems), field)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "out", "config.json")), "不合格的答案一个字都不写")

    def test_pc_only_answers_need_no_key_and_no_devices(self):
        res = self.apply()
        cfg = read_json(res["config_path"])
        self.assertEqual([k for k, v in cfg["lines"].items() if v], ["pc"])
        self.assertEqual(res["secrets"], [])
        self.assertEqual(res["devices_path"], "")


class InteractiveWithoutAKeyboard(unittest.TestCase):
    def test_closed_stdin_gives_a_clear_message_not_a_traceback(self):
        with Tmp() as t:
            home = os.path.join(t.path, "home")
            os.makedirs(home)
            env = clean_env(home, PR_CONFIG=os.path.join(t.path, "c.json"), USER="linzhi")
            r = subprocess.run([sys.executable, RIZHI, "setup", "--interactive", "--dry-run"], stdin=subprocess.DEVNULL, capture_output=True,
                               text=True, encoding="utf-8", errors="replace", env=env, timeout=60)
        out = r.stdout + r.stderr
        self.assertEqual(r.returncode, 2, out)
        self.assertNotIn("Traceback", out)
        self.assertIn("--answers", out)
        self.assertIn("linzhi", out, "第一问的缺省值是系统用户名")


class WaitingIsNotFailure(unittest.TestCase):
    """整理脚本退出码 4 = 停下等开着的会话回答模型（方式 B）。只有整理本体（role=main、属于某一次整理）记成「等会话」；别的任务退出码 4 仍是失败。"""

    SCRIPT = "import sys\nsys.exit(int(sys.argv[1]))\n"

    def setUp(self):
        self.t = Tmp().__enter__()
        self.addCleanup(self.t.__exit__)
        self.repo = os.path.join(self.t.path, "repo")
        os.makedirs(os.path.join(self.repo, "scripts"))
        with open(os.path.join(self.repo, "scripts", "exit_with.py"), "w", encoding="utf-8") as f:
            f.write(self.SCRIPT)
        self.cfg = mkcfg(self.t.path, {"lines": {"pc": True}})
        self.log_dir = os.path.join(self.t.path, "data", "logs")
        os.environ.pop("RIZHI_SCHEDULED", None)

    def run_job(self, name, rc, **kw):
        job = J.Job(name, "pc", "测试", "scripts/exit_with.py", (str(rc),), J.Trigger("calendar", times=((1, 0),)), **kw)
        out = io.StringIO()
        got = R.run_job(self.cfg, job, out=out, repo=self.repo, platform="macos")
        return got, R.read_runs(self.log_dir, name, 5)[-1]

    def test_main_job_with_rc4_is_waiting(self):
        rc, rec = self.run_job("t-main", 4, role="main", cycle="night")
        self.assertEqual(rc, 4)
        self.assertTrue(rec.get("waiting"), rec)

    def test_other_jobs_with_rc4_are_still_failures(self):
        for name, kw in (("t-feed", dict(role="feed")), ("t-nocycle", dict(role="main"))):
            rc, rec = self.run_job(name, 4, **kw)
            self.assertEqual(rc, 4)
            self.assertFalse(rec.get("waiting"), (name, rec))

    def test_main_job_with_real_failure_is_not_waiting(self):
        rc, rec = self.run_job("t-main2", 1, role="main", cycle="noon")
        self.assertNotIn("waiting", rec)


if __name__ == "__main__":
    unittest.main()
