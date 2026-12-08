"""Tests for full-tier voice_cmd integration: quick, ledger_gate, ledger, agent_todo."""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

from skel import agent_todo as A  # noqa: E402
from skel import ledger as L  # noqa: E402
from skel import ledger_gate as LG  # noqa: E402
from skel import quick as Q  # noqa: E402
from skel import voice_cmd as VC  # noqa: E402


class TestVoiceCmdFullTier(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.u_root = os.path.join(self.tmp.name, "理解")
        os.makedirs(self.u_root, exist_ok=True)
        self.led_path = os.path.join(self.u_root, "_ledger.json")
        self.env = mock.patch.dict(
            os.environ,
            {
                "SKEL_UNDERSTAND_ROOT": self.u_root,
                "SKEL_LEDGER": self.led_path,
                "SKEL_TODOS": "off",
                "VOICE_CMD": "on",
                "PR__OWNER__NAME": "测试用户",
            },
        )
        self.env.start()
        import prconfig
        prconfig.reload()
        L.save({"items": []})

    def tearDown(self):
        self.env.stop()
        import prconfig
        prconfig.reload()
        self.tmp.cleanup()

    def test_quick_accept_wake_and_cross_round_dedup(self):
        cand = {
            "cmd_id": "VC-1207-1430-abcd",
            "day": "2026-12-07",
            "hit_sec": 52200.0,
            "at": "14:30:00",
            "hm": "14:30",
            "trigger": "助理派活",
            "matched": "助理派活",
            "match_type": "exact",
            "hit_who": "本人",
            "hit_media": False,
            "hit_text": "助理派活，帮我调研一下轻量离线关键词识别方案",
            "snippet": "14:30:00 [S1·本人·本0.80] 助理派活，帮我调研一下轻量离线关键词识别方案 ◀命中",
            "anchors": ["手机前台应用：浏览器"],
            "state": "pending",
        }
        woken = []
        pushed = []

        def fake_judge(prompt):
            self.assertIn("VC-1207-1430-abcd", prompt)
            self.assertIn("语音关键词预扫", prompt)
            return (
                {
                    "decisions": [],
                    "todos": [],
                    "ledger": [],
                    "voice_commands": [
                        {
                            "cmd_id": "VC-1207-1430-abcd",
                            "verdict": "accept",
                            "text": "调研轻量离线关键词识别方案",
                            "what": "对比安卓端低功耗离线 KWS 方案及耗电和包体积",
                            "quote": "助理派活，帮我调研一下轻量离线关键词识别方案",
                        }
                    ],
                },
                {"cost": 0.01},
            )

        doc = Q.run(
            at="2026-12-07 15:05",
            dry=False,
            pull=False,
            say=lambda *_: None,
            busy_fn=lambda: "",
            rec_fn=lambda a, b: [],
            pc_fn=lambda a, b: [],
            wx_fn=lambda a, b: [],
            ans_fn=lambda a, b: [],
            vc_fn=lambda day, s, e, led: [cand],
            judge_fn=fake_judge,
            wake_fn=lambda target, msg: woken.append((target, msg)) or True,
            send_fn=lambda msg, key: pushed.append(msg) or {"ok": True},
        )
        self.assertIsNotNone(doc)
        self.assertEqual(len(doc["added"]), 1)
        it = doc["added"][0]
        self.assertEqual(it["owner"], "AI")
        self.assertEqual(it["kind"], "语音指令")
        self.assertEqual(it["voice_cmd_id"], "VC-1207-1430-abcd")
        self.assertFalse(it["owner_decides"])
        self.assertEqual(len(woken), 1)
        self.assertIn("语音关键词任务", pushed[0])

        # agent_todo list surfaces the voice_cmd item with flexible-execution guidance
        listed = A.collect("2026-12-07")
        self.assertEqual(len(listed["pending"]), 1)
        self.assertEqual(listed["pending"][0]["kind"], "语音指令")
        rendered = A.render_list(listed)
        self.assertIn("新开独立会话", rendered)

        # Completing via agent_todo.cmd_done writes summary back to voice_cmd cross-round state
        res_file = os.path.join(self.tmp.name, "report.md")
        with open(res_file, "w", encoding="utf-8") as f:
            f.write("# KWS 调研结论\n推荐方案 A。\n")
        A.cmd_done(it["id"], res_file, "已完成 KWS 对比并推荐方案 A")
        st = VC.load_state()
        self.assertEqual(st["commands"]["VC-1207-1430-abcd"]["status"], "done")
        self.assertIn("推荐方案 A", st["commands"]["VC-1207-1430-abcd"]["summary"])

        # Re-annotating the same candidate in a later round shows it already handled with result summary
        from daily_pilot.record import voice_commands as VC_CORE
        ann = VC_CORE.annotate_candidates([cand], state=st, ledger_items=L.load()["items"])
        self.assertEqual(ann[0]["state"], "handled")
        self.assertIn("推荐方案 A", ann[0]["result_summary"])

    def test_risky_voice_cmd_marks_owner_decides(self):
        it = VC.build_ledger_item(
            [],
            day="2026-12-07",
            cmd_id="VC-1207-1600-1122",
            text="帮我把新版本发布上线并付款续费服务器",
            what="发布生产并续费 500 元",
            quote="助理派活，帮我把新版本发布上线并付款续费服务器",
            at_hm="16:00",
        )
        self.assertTrue(it["owner_decides"])

    def test_ledger_gate_allows_voice_cmd_and_dedups(self):
        edit = {
            "threads": [{"id": "T1", "title": "语音任务"}],
            "todos": [
                {
                    "text": "调研某开源框架",
                    "thread": "T1",
                    "who": "AI",
                    "kind": "语音指令",
                    "src": "录音 14:30 VC-1207-1430-9999",
                    "quote": "助理派活帮我调研一下这个开源框架",
                    "status": "未办",
                    "show": True,
                }
            ],
            "ledger": [
                {
                    "ledger_id": "",
                    "text": "调研某开源框架",
                    "who": "AI",
                    "status": "open",
                    "change": "new",
                    "kind": "语音指令",
                    "src": "录音 14:30 VC-1207-1430-9999",
                    "quote": "助理派活帮我调研一下这个开源框架",
                    "note": "录音 14:30",
                    "show": True,
                }
            ],
            "misc": [],
        }
        # First round: passes ledger_gate and plan_update creates owner=AI voice_cmd entry
        stat = LG.vet(edit, {"items": []}, "2026-12-07", "night", check_quote=lambda q: {"status": "exact"})
        self.assertEqual(stat["counts"].get("create"), 1)
        gate = edit["ledger"][0]["gate"]
        self.assertEqual(gate["kind"], "voice_cmd")
        self.assertEqual(gate["action"], "create")

        after, changes = L.plan_update({"items": []}, edit, "2026-12-07", "night")
        self.assertEqual(len(after["items"]), 1)
        item = after["items"][0]
        self.assertEqual(item["owner"], "AI")
        self.assertEqual(item["kind"], "语音指令")
        self.assertEqual(item["voice_cmd_id"], "VC-1207-1430-9999")

        # Second round with different wording but same VC id already in ledger -> ledger_gate catches by cmd_id and merges
        edit2 = json.loads(json.dumps(edit, ensure_ascii=False))
        edit2["ledger"][0].pop("gate", None)
        edit2["todos"][0].pop("gate", None)
        edit2["ledger"][0]["text"] = "换个完全不同的说法查一下那个新库"
        edit2["todos"][0]["text"] = "换个完全不同的说法查一下那个新库"
        stat2 = LG.vet(edit2, after, "2026-12-07", "night", check_quote=lambda q: {"status": "exact"})
        self.assertEqual(stat2["counts"].get("merge"), 1)


class TestVoiceCmdThroughSymlink(unittest.TestCase):
    def test_imports_daily_pilot_when_scripts_is_reached_through_a_symlink(self):
        # An older install runs the engine as <old place>/scripts/skel/quick.py with scripts -> engine/scripts.
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            link = os.path.join(tmp, "old-place", "scripts")
            os.makedirs(os.path.dirname(link))
            os.symlink(SCRIPTS, link)
            env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
            code = ("import sys; sys.path.insert(0, %r)\n"
                    "from skel import voice_cmd\n"
                    "import daily_pilot.record.voice_commands\n"
                    "print(voice_cmd.SCRIPTS)\n") % link
            r = subprocess.run([sys.executable, "-c", code], cwd=tmp, env=env, capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr[-2000:])
            self.assertEqual(r.stdout.strip(), link)    # the scripts path stays the one it was reached by


if __name__ == "__main__":
    unittest.main()
