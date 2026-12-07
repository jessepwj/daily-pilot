# -*- coding: utf-8 -*-
"""整条线端到端（虚构数据）：local 模式起测试替身导出脚本 → 写原料 → 转写（桩）→ 逐人摘要（桩）→ 交四样。
不连任何机器、不调模型、不解密；全部在临时目录里。另有没装微信线时的命令行冒烟（--dry-run / --check / --auto）。"""
from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import unittest
from unittest import mock

from common import DAY, FAKE_EXPORT, LINE, Isolated

import fetch_stream  # noqa: E402
import llm  # noqa: E402
import run_line  # noqa: E402
import wxl_core as core  # noqa: E402

CALLS: list = []


def canned_ask(prompt, system, model="sonnet", **kw):
    """代替 llm.ask：按提示词里的会话名返回写好的 JSON。"""
    CALLS.append({"model": model, "prompt": prompt, "system": system})
    if "做微信内的串联" in system:
        return {"ok": True, "text": json.dumps({"overview": "小周约了评审会，老陈约了周六爬山。", "threads": [], "cross_leads": [], "to_confirm": []}, ensure_ascii=False), "cost": 0.01}
    name = prompt.split("名称：", 1)[1].split("（", 1)[0]
    res = {
        "小周": {"ad": "否", "noise": False, "span": ["09:12", "17:45"], "what": "小周把评审会改到四点，本人答应下班前发预算表；晚上语音催了一次。小周留的电话 13800138000。",
                "events": [{"s": "09:12:03", "e": "09:15:10", "title": "评审会改到四点，本人答应下班前发预算表", "imp": 2, "detail": "", "ids": [101, 102, 103, 104]},
                           {"s": "17:40:00", "e": "17:45:12", "title": "小周语音催预算表，本人说马上发", "imp": 1, "detail": "", "ids": [110, 111]}],
                "decisions": [{"text": "本人定了四点到会议室参加评审会", "quote": "可以，四点我到会议室。", "at": "09:13:20", "ids": [102]}],
                "todos": [{"who": "我", "what": "下班前把预算表发给小周", "when": "今天下班前", "kind": "承诺", "quote": "今天下班前我把预算表发你", "at": "09:15:10", "ids": [104]}],
                "people": [{"name": "小周", "basis": "备注", "conf": "确定"}], "uncertain": [], "leads": ["四点评审会"]},
        "老陈": {"ad": "否", "noise": False, "span": ["12:05", "12:09"], "what": "约周六爬山，老陈发起 88 元 AA 转账。",
                "events": [{"s": "12:05:00", "e": "12:09:40", "title": "约周六爬山，AA 门票 88 元", "imp": 2, "detail": "", "ids": [201, 202, 203, 204]}],
                "decisions": [{"text": "本人定了周六早上八点公园门口爬山", "quote": "去，早上八点公园门口见。", "at": "12:07:30", "ids": [202]},
                              {"text": "本人决定门票 AA", "quote": "这句话聊天里根本没有", "at": "12:10:00", "ids": [204]}],
                "todos": [], "people": [], "uncertain": [], "leads": []},
        "项目群": {"ad": "否", "noise": False, "span": ["10:00", "10:06"], "what": "王姐 @本人签报销单。",
                "events": [{"s": "10:02:40", "e": "10:05:00", "title": "王姐请本人签报销单", "imp": 1, "detail": "", "ids": [302, 303]}],
                "decisions": [], "todos": [{"who": "本人", "what": "下午签报销单", "when": "下午", "kind": "承诺", "quote": "好，我下午签。", "at": "10:05:00", "ids": [303]}],
                "people": [], "uncertain": [], "leads": []},
        "文件传输助手": {"ad": "否", "noise": False, "span": ["20:10", "20:10"], "what": "本人提醒自己周日买蛋糕。",
                  "events": [{"s": "20:10:00", "e": "20:10:00", "title": "提醒周日给阿梅买生日蛋糕", "imp": 1, "detail": "", "ids": [501]}],
                  "decisions": [], "todos": [{"who": "本人", "what": "周日给阿梅买生日蛋糕", "when": "周日", "kind": "提醒", "quote": "周日记得给阿梅买生日蛋糕。", "at": "20:10:00", "ids": [501]}],
                  "people": [], "uncertain": [], "leads": []},
    }[name]
    return {"ok": True, "text": json.dumps(res, ensure_ascii=False), "cost": 0.01, "secs": 1}


def quiet(fn, *a, **kw):
    with contextlib.redirect_stdout(io.StringIO()):
        return fn(*a, **kw)


class PipelineBase(unittest.TestCase):
    CFG = dict(mode="local", decrypt_dir="{src}", python=sys.executable)
    OWNER = {"PR__OWNER__WECHAT__WXIDS": '["wxid_linzhi"]', "PR__OWNER__WECHAT__NICK": "林知"}      # 本人的微信号和昵称走通用的 owner.wechat.*
    ENV = {**OWNER, "MINIMAX_API_KEY": "fake-key-for-test"}

    def setUp(self):
        CALLS.clear()
        self.env = Isolated(env=self.ENV, **self.CFG)
        self.e = self.env.__enter__()
        self.addCleanup(self.env.__exit__, None, None, None)
        for p in (mock.patch.object(fetch_stream, "REMOTE_EXPORT", FAKE_EXPORT),
                  mock.patch.object(llm, "ask", canned_ask),
                  mock.patch.object(core, "asr_wav", lambda path, **kw: {"text": "预算表发了没有", "language": "zh"}),
                  mock.patch("time.sleep", lambda s: None)):
            p.start()
            self.addCleanup(p.stop)

    def read(self, rel):
        return json.loads((self.e.line / rel).read_text(encoding="utf-8"))


class TestPipelineLocal(PipelineBase):
    def test_full_run_delivers_four_things(self):
        rc = quiet(run_line.run, DAY, None, None, "manual")
        self.assertEqual(rc, 0, "整天、语音和摘要都成功，应该是 complete")
        cov = self.read(f"覆盖/{DAY}.json")
        self.assertEqual((cov["status"], cov["covered_until"], cov["line"]), ("complete", "24:00", "微信"))
        self.assertEqual(cov["covered"], [[0, 86400]])
        self.assertEqual(cov["source"]["mode"], "local")
        self.assertEqual(cov["collected"]["chats"], 4)          # 小周、老陈、项目群、文件传输助手；广告号不算
        self.assertEqual(cov["excluded"]["广告/推送(不收)"], 1)
        self.assertEqual([x["name"] for x in cov["excluded_names"]["广告推送"]], ["优惠推送号"])
        self.assertEqual(cov["summary"]["persons"], 4)
        self.assertEqual(cov["summary"]["fallback"], [])
        # 原料：5 个会话文件都在，广告号带 ad=true；人名对照里没有广告号
        files = sorted((self.e.line / "原料" / DAY / "chats").glob("*.json"))
        self.assertEqual(len(files), 5)
        ad = [json.loads(p.read_text(encoding="utf-8")) for p in files if "优惠推送号" in p.name][0]
        self.assertTrue(ad["ad"])
        man = self.read(f"原料/{DAY}/manifest.json")
        self.assertEqual((man["mode"], man["voice_off"], man["chats"], man["ad_chats_in_raw"]), ("local", "", 4, 1))
        names = self.read("人名对照.json")
        self.assertIn("wxid_zhou01", names)
        self.assertNotIn("wxid_promo09", names)

    def test_voice_goes_through_asr_before_summary(self):
        quiet(run_line.run, DAY, None, None, "manual")
        store = self.read(f"原料/{DAY}/语音转写.json")
        self.assertEqual([v["status"] for v in store.values()], ["ok"])
        zhou = [c for c in CALLS if "名称：小周" in c["prompt"]][0]["prompt"]
        self.assertIn("预算表发了没有", zhou, "转写要先写回聊天，再交给摘要")
        self.assertIn("本人的微信昵称：林知", zhou)

    def test_summary_and_inbox_formats(self):
        quiet(run_line.run, DAY, None, None, "manual")
        raw = (self.e.line / "摘要" / f"{DAY}.md").read_bytes()
        self.assertNotIn(b"\r\n", raw, "交付文件一律 LF，Windows 上也一样")
        md = raw.decode("utf-8")
        self.assertTrue(md.startswith("---\nline: 微信\n"))
        for needle in ("covered_until: \"24:00\"", "status: complete", "### 小周（私聊", "### 项目群（群聊", "### 文件传输助手"):
            self.assertIn(needle, md)
        self.assertNotIn("优惠推送号", md)                       # 确定的广告不进摘要
        self.assertIn("13800138000", md)                          # 手机号不遮（身份证号、卡号、验证码、密钥才遮）
        self.assertIn("[本人] 下班前把预算表发给小周", md)         # who=我 → 本人
        self.assertIn("原话在原文里没对上", md)                     # 编出来的原话要被标出来
        self.assertEqual(md.count("原话在原文里没对上"), 1)        # 真有的原话不被误标
        rows = [json.loads(l) for l in (self.e.inbox / f"{DAY}.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertTrue(rows)
        self.assertTrue(all(r["lane"] == "微信" and r["kind"] == "wechat" and 0 <= r["s"] <= r["e"] <= 86400 for r in rows))
        self.assertEqual(rows, sorted(rows, key=lambda r: (r["s"], r["e"])))
        self.assertFalse([r for r in rows if "优惠" in r["title"]])
        types = {r["meta"].get("type") for r in rows}
        self.assertTrue({"decision", "todo"} <= types)

    def test_second_run_reuses_per_person_results(self):
        quiet(run_line.run, DAY, None, None, "manual")
        n = len([c for c in CALLS if "做微信内的串联" not in c["system"]])
        self.assertEqual(n, 4)
        quiet(run_line.run, DAY, None, None, "manual")
        self.assertEqual(len([c for c in CALLS if "做微信内的串联" not in c["system"]]), 4, "同样的聊天不重复调模型")
        lines = (self.e.line / "运行记录" / f"{DAY}.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 2)

    def test_group_rules_are_passed_to_exporter(self):
        seen = {}
        real = fetch_stream.run

        def spy(args, timeout=1500):
            seen.update(args)
            return real(args, timeout=timeout)
        with mock.patch.object(fetch_stream, "run", spy):
            quiet(run_line.run, DAY, None, None, "manual")
        self.assertEqual(seen["self_ids"], ["wxid_linzhi"])
        self.assertEqual(seen["group"]["mode"], "involved")
        self.assertTrue(seen["group"]["drop_at_all"] and seen["group"]["drop_bots"])


class TestPipelineNoVoiceKey(PipelineBase):
    ENV = PipelineBase.OWNER

    def test_voice_off_is_explained_not_failed(self):
        rc = quiet(run_line.run, DAY, None, None, "manual")
        self.assertEqual(rc, 0)
        man = self.read(f"原料/{DAY}/manifest.json")
        self.assertIn("没配转写 key", man["voice_off"])
        cov = self.read(f"覆盖/{DAY}.json")
        self.assertTrue(any("语音没取" in n for n in cov["notes"]))
        self.assertEqual(cov["status"], "complete")
        self.assertEqual(self.read(f"原料/{DAY}/语音转写.json"), {})


class TestPipelineExporterFails(PipelineBase):
    def test_blocked_coverage_and_notice(self):
        os.environ["FAKE_EXPORT_FAIL"] = "1"
        rc = quiet(run_line.run, DAY, None, None, "manual")
        self.assertEqual(rc, 2)
        cov = self.read(f"覆盖/{DAY}.json")
        self.assertEqual((cov["status"], cov["covered_until"], cov["covered"]), ("blocked", "00:00", []))
        self.assertIn("没拿到", cov["gaps"][0]["reason"])
        self.assertFalse((self.e.line / "摘要" / f"{DAY}.md").exists())
        self.assertFalse(CALLS)
        notes = list((self.e.state / "outbox").glob("*.md"))     # notify.kind=file：通知落到 state_dir/outbox
        self.assertEqual(len(notes), 1)
        self.assertIn("没拿到微信数据", notes[0].read_text(encoding="utf-8"))
        self.assertTrue(run_line.needs_retry(cov))


class TestNotConfiguredDataDir(unittest.TestCase):
    def test_no_data_root_exits_with_message(self):
        with Isolated(mode="local") as e:
            os.environ["PR__PATHS__DATA_ROOT"] = ""
            import prconfig
            prconfig.reload()
            with self.assertRaises(SystemExit) as cm:
                core.need_disk()
            self.assertIn("数据目录没配", str(cm.exception))


class TestDisabledSmoke(unittest.TestCase):
    """新机器、没配微信线：命令行都得正常退出，覆盖说明写明「未启用」，不碰数据目录。"""

    def run_cli(self, *argv):
        r = subprocess.run([sys.executable, str(LINE / "run_line.py"), *argv], capture_output=True, text=True, encoding="utf-8", env=dict(os.environ), timeout=60)
        return r

    def test_dry_run_reports_disabled(self):
        with Isolated() as e:
            r = self.run_cli("--dry-run")
            self.assertEqual(r.returncode, 0, r.stderr)
            out = json.loads(r.stdout)
            self.assertFalse(out["enabled"])
            self.assertIn("未启用", out["message"])
            cov = out["coverage"]
            self.assertEqual((cov["line"], cov["status"], cov["covered"], cov["covered_until"]), ("微信", "disabled", [], "00:00"))
            self.assertIn("未启用", cov["gaps"][0]["reason"])
            self.assertEqual(list(e.data.iterdir()), [], "dry-run 不写数据目录")

    def test_dry_run_with_auto_and_date_still_ok(self):
        with Isolated():
            for argv in (["--dry-run", "--auto", "night"], ["--dry-run", "--auto", "am-final"], ["--dry-run", "--date", "2026-01-02"]):
                r = self.run_cli(*argv)
                self.assertEqual(r.returncode, 0, (argv, r.stderr))
                self.assertFalse(json.loads(r.stdout)["enabled"])

    def test_check_says_not_installed(self):
        with Isolated():
            r = self.run_cli("--check")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("没装", r.stdout)
            self.assertNotIn("[红]", r.stdout)

    def test_scheduled_run_does_nothing(self):
        with Isolated() as e:
            for label in ("am-pre", "night", "night-retry", "guard-night"):
                r = self.run_cli("--auto", label)
                self.assertEqual(r.returncode, 0, (label, r.stderr))
                self.assertIn("未启用", r.stdout)
            self.assertEqual(list(e.data.iterdir()), [])
            self.assertEqual(list(e.state.iterdir()), [])

    def test_bad_mode_is_treated_as_disabled(self):
        with Isolated(mode="cloud"):
            r = self.run_cli("--dry-run")
            self.assertEqual(r.returncode, 0, r.stderr)
            out = json.loads(r.stdout)
            self.assertFalse(out["enabled"])
            self.assertIn("cloud", out["message"])


class TestDryRunEnabled(unittest.TestCase):
    def test_remote_dry_run_prints_plan_without_connecting(self):
        with Isolated(mode="remote", decrypt_dir=r"C:\DailyPilot\wechat-decrypt", **{"remote.host": "pc.example.invalid", "remote.user": "linzhi"}):
            with mock.patch("subprocess.run", side_effect=AssertionError("dry-run 不能起任何进程")):
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    rc = run_line.dry_run(_Args(), run_line.dt.datetime.now(core.CST))
            out = json.loads(buf.getvalue())
            self.assertIn(rc, (0, 1))
            self.assertTrue(out["enabled"])
            self.assertEqual((out["mode"], out["action"]), ("remote", "run"))
            self.assertEqual(out["export"]["mode"], "remote")
            self.assertEqual(out["export"]["argv"][0], "ssh")
            self.assertIn("pc.example.invalid", out["export"]["argv"])
            self.assertIn("-EncodedCommand", out["export"]["argv"][-1])
            self.assertNotIn("all_keys", json.dumps(out, ensure_ascii=False))


class _Args:
    auto = None
    date = None
    until = None
    deadline = None


if __name__ == "__main__":
    unittest.main()
