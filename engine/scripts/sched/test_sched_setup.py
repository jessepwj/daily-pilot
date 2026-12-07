"""setup 测试：答案写出的配置能被 prconfig 读回；密钥只进 secrets.env；重复跑不变；不合格的答案一个字都不写。
  cd scripts && python3 -m sched.test_sched_setup
"""
import json
import os
import unittest

import prconfig
from . import answers as A
from .testkit import Tmp, clean_env


def env_for(tmp):
    home = os.path.join(tmp, "home")
    os.makedirs(home, exist_ok=True)
    return clean_env(home, PR_CONFIG=os.path.join(tmp, "out", "config.json"))


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


class SetupTest(unittest.TestCase):
    def setUp(self):
        self.t = Tmp().__enter__()
        self.addCleanup(self.t.__exit__)
        self.tmp = self.t.path
        self.env = env_for(self.tmp)
        self.answers = {
            "owner_name": "林知", "owner_aliases": ["小林"], "owner_address": "林老师", "data_dir": os.path.join(self.tmp, "rizhi-data"),
            "lines": ["phone", "app", "calls"], "notify": {"kind": "file"}, "asr_api_key": "sk-test-SECRET-123", "llm_auth": "login",
            "devices": {"main": {"name": "我的手机", "label": "redmi-test", "usb": "ABC123", "ts_ip": "", "size": [1080, 2400]}},
            "web_remote": False, "vault": "",
        }

    def apply(self, answers=None, **kw):
        return A.apply(self.answers if answers is None else answers, env=self.env, **kw)

    def test_written_config_is_read_back_by_prconfig(self):
        res = self.apply()
        self.assertEqual(res["read_back_errors"], [])
        self.assertEqual(res["unknown_keys"], [])
        cfg = prconfig.Config(env=self.env, home=self.env["HOME"], repo_config=os.path.join(self.tmp, "none"),
                              user_config=os.path.join(self.tmp, "none2"), strict=True)     # strict：读不出来就抛
        self.assertEqual(cfg.get("owner.name"), "林知")
        self.assertEqual(cfg.get("owner.aliases"), ["小林"])
        self.assertEqual(cfg.get("owner.address"), "林老师")
        self.assertEqual(cfg.path("paths.data_root"), self.answers["data_dir"])
        self.assertEqual(cfg.get("notify.kind"), "file")
        self.assertEqual([k for k in ("phone", "app", "glasses", "pc", "wechat", "calls") if cfg.get("lines." + k)], ["phone", "app", "calls"])
        self.assertEqual(cfg.get("devices.default"), "main")
        self.assertEqual(cfg.get("llm.auth_source"), "login")
        self.assertEqual(cfg.owner_name(), "林知")
        self.assertTrue(os.path.isdir(os.path.join(self.answers["data_dir"], "logs")), "数据目录要建好")

    def test_secret_goes_to_secrets_env_only(self):
        res = self.apply()
        self.assertNotIn("SECRET", read(res["config_path"]), "密钥不能进 config.json")
        self.assertNotIn("SECRET", json.dumps({k: v for k, v in res.items() if k != "config"}, ensure_ascii=False), "结果摘要里不能带密钥值")
        self.assertIn("MINIMAX_API_KEY=sk-test-SECRET-123", read(res["secrets_path"]))
        self.assertTrue(res["secrets_path"].startswith(self.env["HOME"]), "测试里密钥文件必须在临时 HOME 下")
        if os.name != "nt":
            self.assertEqual(os.stat(res["secrets_path"]).st_mode & 0o777, 0o600)
            self.assertEqual(os.stat(res["config_path"]).st_mode & 0o777, 0o600)
        cfg = prconfig.Config(env=self.env, home=self.env["HOME"], strict=False)
        self.assertEqual(cfg.secret("MINIMAX_API_KEY"), "sk-test-SECRET-123", "prconfig.secret 能读到")

    def test_devices_file_written_and_pointed_to(self):
        res = self.apply()
        dev = json.loads(read(res["devices_path"]))
        self.assertEqual(dev["main"]["suffix"], "_main")
        self.assertEqual(dev["main"]["label"], "redmi-test")
        cfg = prconfig.Config(env=self.env, home=self.env["HOME"], strict=False)
        self.assertEqual(os.path.normpath(cfg.path("devices.file")), os.path.normpath(res["devices_path"]))

    def test_idempotent_and_merges(self):
        r1 = self.apply()
        text1 = read(r1["config_path"])
        r2 = self.apply()
        self.assertEqual(r2["written"], [], "同一份答案重复跑不该改任何文件")
        self.assertEqual(read(r2["config_path"]), text1)
        # 只补一个答案：别的键保持原样，旧文件留 .bak
        r3 = self.apply({"owner_address": "林总"})
        cfg = json.loads(read(r3["config_path"]))
        self.assertEqual(cfg["owner"]["address"], "林总")
        self.assertEqual(cfg["owner"]["name"], "林知")
        self.assertEqual(cfg["lines"]["phone"], True)
        self.assertTrue(os.path.isfile(r3["config_path"] + ".bak"))
        # 密钥合并：原有的别的行和注释保留
        with open(r3["secrets_path"], "a", encoding="utf-8") as f:
            f.write("# 备注\nOTHER_KEY=keep\n")
        self.apply({"asr_api_key": "sk-new"})
        env_text = read(r3["secrets_path"])
        self.assertIn("MINIMAX_API_KEY=sk-new", env_text)
        self.assertIn("OTHER_KEY=keep", env_text)
        self.assertIn("# 备注", env_text)

    def test_dry_run_writes_nothing(self):
        res = self.apply(dry_run=True)
        self.assertTrue(res["dry_run"])
        self.assertFalse(os.path.exists(res["config_path"]))
        self.assertFalse(os.path.exists(res["secrets_path"]))
        self.assertFalse(os.path.exists(self.answers["data_dir"]))

    def test_bad_answers_write_nothing(self):
        bad = dict(self.answers, owner_name="", lines=["phone", "fax"], notify={"kind": "carrier-pigeon"}, llm_auth="magic",
                   schedule={"noon": {"run_at": "25:00"}, "nope": 1}, bogus_field=1)
        with self.assertRaises(A.AnswersError) as cm:
            self.apply(bad)
        text = "\n".join(cm.exception.problems)
        for frag in ("owner_name", "fax", "carrier-pigeon", "magic", "HH:MM", "nope", "bogus_field"):
            self.assertIn(frag, text)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "out", "config.json")))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "rizhi-data")))

    def test_lark_requires_ids(self):
        with self.assertRaises(A.AnswersError) as cm:
            self.apply(dict(self.answers, notify={"kind": "lark", "lark": {"profile": "x"}}))
        self.assertIn("chat_id", "\n".join(cm.exception.problems))
        ok = self.apply(dict(self.answers, notify={"kind": "lark", "lark": {"profile": "default", "chat_id": "oc_demo", "owner_open_id": "ou_demo"}}))
        cfg = json.loads(read(ok["config_path"]))
        self.assertEqual(cfg["notify"]["lark"]["chat_id"], "oc_demo")

    def test_schedule_and_config_escape_hatch(self):
        res = self.apply(dict(self.answers, schedule={"noon": {"run_at": "12:50"}, "phone.collect_minute": 30}, config={"web.port": 9001, "retention": {"work_days": 20}},
                              python="python3", label_prefix="org.example.rz"))
        cfg = json.loads(read(res["config_path"]))
        self.assertEqual(cfg["schedule"]["noon"]["run_at"], "12:50")
        self.assertEqual(cfg["schedule"]["phone"]["collect_minute"], 30)
        self.assertEqual(cfg["web"]["port"], 9001)
        self.assertEqual(cfg["retention"]["work_days"], 20)
        self.assertEqual(cfg["launchd"]["label_prefix"], "org.example.rz")
        self.assertEqual(res["unknown_keys"], [])

    def test_answers_without_owner_are_allowed_when_updating(self):
        self.apply()
        r = self.apply({"notify": {"kind": "none"}})
        self.assertEqual(json.loads(read(r["config_path"]))["owner"]["name"], "林知")

    def test_interactive_collects_answers(self):
        scripted = iter(["林知", "", "phone, app", "lark", "default", "oc_demo", "ou_demo"])
        ans = A.interactive(ask=lambda prompt: next(scripted), ask_secret=lambda prompt: "sk-typed")
        self.assertEqual(ans["owner_name"], "林知")
        self.assertEqual(ans["data_dir"], "~/DailyPilotData/full")
        self.assertEqual(ans["lines"], ["phone", "app"])
        self.assertEqual(ans["notify"]["lark"]["chat_id"], "oc_demo")
        self.assertEqual(ans["asr_api_key"], "sk-typed")

    def test_example_is_valid(self):
        """config/answers.example.json 本身能通过校验（占位符除外）。"""
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "config", "answers.example.json")
        with open(path, encoding="utf-8") as f:
            ex = json.load(f)
        self.assertEqual({k: v for k, v in ex.items() if k != "_说明"}, {k: v for k, v in A.EXAMPLE.items() if k != "_说明"},
                         "config/answers.example.json 要和 daily-pilot full setup --print-example 一致（改 answers.py 的 EXAMPLE 后重新生成）")
        ex = {k: v for k, v in ex.items() if k != "_说明"}
        ex["asr_api_key"] = "sk-x"
        ex["devices"]["main"]["label"] = "demo-phone"
        ex["devices"]["main"]["usb"] = "X"
        ex["data_dir"] = os.path.join(self.tmp, "d")
        self.apply(ex)

    def test_help_mentions_every_field(self):
        h = A.help_text()
        for name, *_ in A.FIELDS:
            self.assertIn(name, h)


if __name__ == "__main__":
    unittest.main()
