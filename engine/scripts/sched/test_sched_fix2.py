"""第二轮验收修复（2026-10）的回归测试：手机没登记时任务只记「跳过」、登记时把登记前落在 手机/main 的反馈搬过去、
常驻服务被结束进程不记红、状态目录缺省换名但老机器继续用旧目录、语音环境体检会真跑一次声纹特征自检。
全部在临时目录里跑，不连手机、不调模型、不碰真实配置。
  cd scripts && python3 -m sched.test_sched_fix2
"""
import json
import os
import subprocess
import sys
import unittest

import prconfig
from . import answers as A
from . import doctor as D
from . import jobs as J
from . import runner as R
from .testkit import RIZHI, Tmp, clean_env, mkcfg, mkctx

NOPHONE = {"phone": True, "app": True, "calls": False, "glasses": False, "pc": False, "wechat": False}


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


class StateDirDefault(unittest.TestCase):
    """缺省状态目录换成 ~/.local/state/daily-pilot-full；老机器上已经有 ~/.local/state/phone-lab 的继续用旧的，不换地方。"""

    def setUp(self):
        self.t = Tmp().__enter__()
        self.addCleanup(self.t.__exit__)

    def test_fresh_machine_uses_new_name(self):
        cfg = mkcfg(self.t.path)
        self.assertEqual(os.path.normpath(cfg.path("paths.state_dir")), os.path.normpath(os.path.join(cfg.home, ".local", "state", "daily-pilot-full")))

    def test_old_directory_keeps_being_used_until_new_one_exists(self):
        cfg = mkcfg(self.t.path)
        old = os.path.join(cfg.home, ".local", "state", "phone-lab")
        os.makedirs(old)
        self.assertEqual(os.path.normpath(cfg.path("paths.state_dir")), os.path.normpath(old))
        os.makedirs(os.path.join(cfg.home, ".local", "state", "daily-pilot-full"))
        self.assertTrue(cfg.path("paths.state_dir").endswith("daily-pilot-full"), "两个都有：用新的")

    def test_explicit_state_dir_wins(self):
        mine = os.path.join(self.t.path, "my-state")
        cfg = mkcfg(self.t.path, {"paths": {"data_root": os.path.join(self.t.path, "data"), "state_dir": mine}})
        os.makedirs(os.path.join(cfg.home, ".local", "state", "phone-lab"))
        self.assertEqual(os.path.normpath(cfg.path("paths.state_dir")), os.path.normpath(mine))

    def test_no_author_project_name_in_defaults(self):
        self.assertNotIn("phone-lab", json.dumps(prconfig.DEFAULTS, ensure_ascii=False))
        with open(prconfig.EXAMPLE_CONFIG, encoding="utf-8") as f:
            self.assertNotIn("phone-lab", f.read().replace("~/.local/state/phone-lab 已经存在", ""), "样例配置里不留作者的项目名")


class MigrateUnregistered(unittest.TestCase):
    """手机还没登记时落在 手机/main/ 的东西（网页反馈、标签、声纹），登记时搬到 手机/<label>/。"""

    def setUp(self):
        self.t = Tmp().__enter__()
        self.addCleanup(self.t.__exit__)
        self.tmp = self.t.path
        home = os.path.join(self.tmp, "home")
        os.makedirs(home, exist_ok=True)
        self.env = clean_env(home, PR_CONFIG=os.path.join(self.tmp, "out", "config.json"))
        self.data = os.path.join(self.tmp, "rizhi-data")
        self.phones = os.path.join(self.data, "个人记录", "手机")
        self.answers = {"owner_name": "林知", "data_dir": self.data, "lines": ["phone", "app"], "notify": {"kind": "file"}}
        self.devs = {"main": {"name": "我的手机", "label": "redmi-test", "usb": "ABC123", "ts_ip": "", "size": [1080, 2400]}}

    def put_old(self):
        write(os.path.join(self.phones, "main", "reports", "answers.jsonl"), '{"text":"第一条反馈"}\n')
        write(os.path.join(self.phones, "main", "voiceprint", "本人.json"), "{}")

    def test_registering_moves_old_files_and_merges_jsonl(self):
        self.put_old()
        write(os.path.join(self.phones, "redmi-test", "reports", "answers.jsonl"), '{"text":"手机上的"}')       # 没有结尾换行
        write(os.path.join(self.phones, "redmi-test", "voiceprint", "本人.json"), '{"keep":1}')
        res = A.apply({**self.answers, "devices": self.devs}, env=self.env)
        self.assertIn("reports/answers.jsonl", [x.replace(os.sep, "/") for x in res["migrated"]])
        merged = read(os.path.join(self.phones, "redmi-test", "reports", "answers.jsonl")).splitlines()
        self.assertEqual(merged, ['{"text":"手机上的"}', '{"text":"第一条反馈"}'], "两边的行都在，原来最后一行没换行也不会粘在一起")
        self.assertEqual(read(os.path.join(self.phones, "redmi-test", "voiceprint", "本人.json")), '{"keep":1}', "别的同名文件不覆盖")
        self.assertTrue(os.path.exists(os.path.join(self.phones, "main", "voiceprint", "本人.json")), "没覆盖的留在原处")
        self.assertTrue(any("没覆盖" in n for n in res["notes"]))
        self.assertFalse(os.path.exists(os.path.join(self.phones, "main", "reports")), "搬空的目录收掉")

    def test_dry_run_only_reports(self):
        self.put_old()
        res = A.apply({**self.answers, "devices": self.devs}, env=self.env, dry_run=True)
        self.assertTrue(any("会搬到" in n for n in res["notes"]), res["notes"])
        self.assertTrue(os.path.exists(os.path.join(self.phones, "main", "reports", "answers.jsonl")), "试运行不动文件")
        self.assertFalse(os.path.exists(os.path.join(self.phones, "redmi-test")))

    def test_nothing_to_move_without_devices_or_old_files(self):
        res = A.apply(self.answers, env=self.env)
        self.assertNotIn("migrated", res)
        res2 = A.apply({**self.answers, "devices": self.devs}, env=self.env)
        self.assertNotIn("migrated", res2)

    def test_label_main_is_left_alone(self):
        self.put_old()
        devs = {"main": {**self.devs["main"], "label": "main"}}
        res = A.apply({**self.answers, "devices": devs}, env=self.env)
        self.assertNotIn("migrated", res)
        self.assertTrue(os.path.exists(os.path.join(self.phones, "main", "reports", "answers.jsonl")))


class DoctorAndStatusRows(unittest.TestCase):
    """跳过、被停掉的记录在 doctor / status 里怎么显示。"""

    def setUp(self):
        self.t = Tmp().__enter__()
        self.addCleanup(self.t.__exit__)
        self.cfg = mkcfg(self.t.path, {"lines": NOPHONE, "web": {"port": 18799}, "devices": {"file": os.path.join(self.t.path, "no-devices.json")}})
        self.ctx = mkctx(self.cfg, "macos")

    def states(self, line):
        return [s for s in J.job_states(self.cfg, "macos") if s.job.line == line and s.enabled]

    def rows(self):
        rep = D.Report()
        D._lines(rep, self.cfg, "macos", self.ctx)
        return [(lv, t) for g, lv, t in rep.items if g == "各条线运行"]

    def test_phone_jobs_skipping_is_a_yellow_row_not_green_and_not_red(self):
        sts = self.states("phone")
        self.assertTrue(sts)
        for s in sts:
            R.record_run(self.ctx.log_dir, s.job.name, {"job": s.job.name, "start": "t", "end": "t", "secs": 0, "rc": 0, "skipped": "手机还没登记（devices.file 里没有手机；登记后自动开始，不用重装定时任务）"})
        rows = [(lv, t) for lv, t in self.rows() if "手机" in t and "跳过" in t]
        self.assertEqual([lv for lv, _ in rows], ["warn"], self.rows())
        self.assertIn("不用重装", rows[0][1])

    def test_service_stopped_by_signal_is_not_red(self):
        sts = [s for s in J.job_states(self.cfg, "macos") if s.job.name == "tl-serve" and s.enabled]
        self.assertTrue(sts, "tl-serve 在任务清单里")
        name, line = sts[0].job.name, sts[0].job.line
        R.record_run(self.ctx.log_dir, name, {"job": name, "start": "t", "end": "2026-10-21 06:00:00", "secs": 1, "rc": -15, "stopped": True})
        text = " ".join(t for lv, t in self.rows())
        self.assertIn("被停掉了", text)
        self.assertFalse([1 for lv, t in self.rows() if lv == "bad" and name in t], "被结束进程不是出错")
        R.record_run(self.ctx.log_dir, name, {"job": name, "start": "t", "end": "2026-10-21 06:01:00", "secs": 1, "rc": -15})       # 没标 stopped 的（旧记录）仍按失败
        self.assertTrue([1 for lv, t in self.rows() if lv == "bad" and name in t])

    def test_status_shows_skipped_and_stopped_apart_from_success(self):
        phone = self.states("phone")[0].job.name
        R.record_run(self.ctx.log_dir, phone, {"job": phone, "start": "t", "end": "t", "secs": 0, "rc": 0, "skipped": "手机还没登记（测试）"})
        R.record_run(self.ctx.log_dir, "tl-serve", {"job": "tl-serve", "start": "t", "end": "2026-10-21 06:00:00", "secs": 1, "rc": -15, "stopped": True})
        cfg_path = os.path.join(self.t.path, "config.json")
        env = clean_env(self.cfg.home, PR_CONFIG=cfg_path)
        out = subprocess.run([sys.executable, RIZHI, "status"], capture_output=True, text=True, env=env, timeout=60, stdin=subprocess.DEVNULL).stdout
        line = next(ln for ln in out.splitlines() if ln.startswith(phone + " "))
        self.assertIn("跳过：手机还没登记（测试）", line)
        self.assertNotIn("成功", line)
        svc = next(ln for ln in out.splitlines() if ln.startswith("tl-serve "))
        self.assertIn("被停掉了", svc)
        self.assertNotIn("失败 rc", svc)


class AsrDoctorRunsFeatureCheck(unittest.TestCase):
    """语音环境的包齐全还不够：体检要真跑一次 speaker_id.py check（缺 fbank 后端时登记声纹才报 ImportError）。"""

    def setUp(self):
        self.t = Tmp().__enter__()
        self.addCleanup(self.t.__exit__)

    def stub_python(self, check_ok):
        p = os.path.join(self.t.path, "asr-python")
        write(p, "#!/bin/sh\n" + 'if [ "$1" = "-c" ]; then echo ""; exit 0; fi\n'
              + ("echo 'ok 特征提取能跑'; exit 0\n" if check_ok else "echo 'ImportError: torchaudio is not installed and neither is kaldi-native-fbank' >&2; exit 1\n"))
        os.chmod(p, 0o755)
        return p

    def doctor_rows(self, check_ok):
        cfg = mkcfg(os.path.join(self.t.path, "ok" if check_ok else "bad"), {"lines": NOPHONE, "tools": {"asr_python": self.stub_python(check_ok)}})
        rep = prconfig.doctor(cfg, skip=("adb",))
        return [(lv, t) for g, lv, t in rep.items if g == "录音转写"]

    @unittest.skipIf(os.name == "nt", "桩是 sh 脚本")
    def test_missing_fbank_backend_is_red_with_the_fix(self):
        rows = self.doctor_rows(False)
        bad = [t for lv, t in rows if lv == "bad" and "kaldi-native-fbank" in t]
        self.assertTrue(bad, rows)
        self.assertIn("pip install kaldi-native-fbank", bad[0])
        self.assertTrue(any(lv == "ok" and "包齐全" in t for lv, t in rows), "包齐全那一行仍在，红的是特征自检")

    @unittest.skipIf(os.name == "nt", "桩是 sh 脚本")
    def test_feature_check_passing_is_green(self):
        rows = self.doctor_rows(True)
        self.assertTrue(any(lv == "ok" and "自检通过" in t for lv, t in rows), rows)
        self.assertFalse([1 for lv, _ in rows if lv == "bad"])

    def test_requirements_and_hints_mention_the_backend_and_mirror(self):
        with open(os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "requirements-asr.txt"), encoding="utf-8") as f:
            req = f.read()
        self.assertIn("kaldi-native-fbank", req)
        self.assertIn("funasr>=", req, "funasr 写版本范围")
        self.assertTrue(all("mirrors.aliyun.com" in h and "speaker_id.py check" in h for h in D.TOOL_HINTS["asr_python"]), "两个系统的建环境提示都带镜像和自检")


if __name__ == "__main__":
    unittest.main()
