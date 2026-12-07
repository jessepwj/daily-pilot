#!/usr/bin/env python3
"""test_fix2_texts：第二轮验收修复里和「文字写给谁看」有关的几处——
  1. 发给模型的提示词里不带作者的话、日期、验收经过（新主人的机器上它们会变成「林知说过的话」）；
  2. 材料全空时的停止原因是人话（进推送给主人看），命令另放在 lines_cmds（只进日志）；手机没登记时不说「看看手机连上没有」；
  3. 总览页顶部：选了手机线但手机没登记，不写一个不存在的「main 手机」；
  4. 提示里的命令按平台写 python3（macOS 没有 python），样例答案的说明两处一致；
  5. 整理日志在哪的提示跟着 paths.state_dir 走，不写死目录名。
全部在临时目录里，不调模型。
  cd scripts && python3 -m skel.test_fix2_texts
"""
import os as _os
import tempfile as _tempfile

_TMP = _os.path.realpath(_tempfile.mkdtemp(prefix="rizhi-fix2-texts-"))
_DEV = _os.path.join(_TMP, "devices.json")
_os.environ.update({"PR__OWNER__NAME": "林知", "PR__LINES__PC": "true", "PR__LINES__WECHAT": "true", "PR__LINES__PHONE": "true",
                    "PR__DEVICES__FILE": _DEV, "PR__PATHS__STATE_DIR": _os.path.join(_TMP, "state")})
import glob
import json
import re
import shutil
import sys
import unittest

SCRIPTS = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
REPO = _os.path.dirname(SCRIPTS)
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
import prconfig  # noqa: E402
import understand as U  # noqa: E402
from skel import agent_step  # noqa: E402
from sched import answers as A  # noqa: E402
from tl import view  # noqa: E402

# 作者的话、日期、验收经过的写法：本人 2026-10-20 / （本人 10-16：…） / 10-17 验收 / 验收时 / 本人说「…」带日期的引语
AUTHOR_TRACES = [re.compile(p) for p in (r"本人 ?20\d\d", r"（本人 ?\d{1,2}-\d{1,2}", r"\d{1,2}-\d{1,2} ?验收", r"验收时", r"验收发现", r"（本人 ?\d{4}")]


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


class PromptsAreNeutral(unittest.TestCase):
    def test_no_author_traces_in_prompt_files(self):
        bad = []
        for p in sorted(glob.glob(_os.path.join(SCRIPTS, "skel", "prompts", "*.md"))):
            for n, line in enumerate(read(p).splitlines(), 1):
                for rx in AUTHOR_TRACES:
                    if rx.search(line):
                        bad.append(f"{_os.path.basename(p)}:{n}: {line[:60]}")
        self.assertEqual(bad, [], "提示词里不留作者的话和验收经过；规矩写成中性的规则句")

    def test_request_delivery_requirement_has_no_history(self):
        from skel import llm
        src = read(_os.path.join(SCRIPTS, "skel", "llm.py"))
        start = src.index("def request_text")
        body = src[start:src.index("\ndef ", start + 10)]
        for rx in AUTHOR_TRACES:
            self.assertIsNone(rx.search(body), rx.pattern)
        self.assertTrue(hasattr(llm, "request_text"))


class NoMaterialHints(unittest.TestCase):
    def test_hint_is_plain_words_and_commands_are_separate(self):
        hint = U.lines_hint("2026-10-20")
        self.assertIn("电脑线 2026-10-20 的摘要还没出", hint)
        self.assertNotIn("python", hint)
        self.assertNotIn("pcline/run.py", hint, "停下的原因会进推送给主人看，不放命令")
        cmds = U.lines_cmds("2026-10-20")
        self.assertIn("pcline/run.py day 2026-10-20", cmds)
        self.assertTrue(cmds.startswith("电脑线先交"), cmds)

    def test_unregistered_phone_is_said_plainly(self):
        self.assertFalse(_os.path.exists(_DEV))
        self.assertIn("手机还没登记", U.lines_hint("2026-10-20"))
        with open(_DEV, "w", encoding="utf-8") as f:
            json.dump({"main": {"name": "测试机", "label": "demo", "usb": "ABC123", "ts_ip": "", "lan": None, "size": [1080, 2400]}}, f)
        try:
            self.assertIn("看看手机连上没有", U.lines_hint("2026-10-20"))
            self.assertNotIn("手机还没登记", U.lines_hint("2026-10-20"))
        finally:
            _os.remove(_DEV)


class OverviewPhoneNote(unittest.TestCase):
    def test_unregistered_phone_has_no_main_phone_label(self):
        self.assertFalse(_os.path.exists(_DEV))
        note = view._phone_source_note([{"day": "2026-10-20", "phone": "main"}])
        self.assertIn("手机还没登记", note)
        self.assertNotIn("main", note)

    def test_registered_phone_shows_its_label(self):
        with open(_DEV, "w", encoding="utf-8") as f:
            json.dump({"main": {"name": "测试机", "label": "demo-phone", "usb": "ABC123", "ts_ip": "", "lan": None, "size": [1080, 2400]}}, f)
        try:
            note = view._phone_source_note([{"day": "2026-10-20", "phone": "main"}])
            self.assertIn("demo-phone", note)
        finally:
            _os.remove(_DEV)


class CommandsAndPaths(unittest.TestCase):
    def test_example_answers_say_python3_and_agree(self):
        ex = json.loads(read(_os.path.join(REPO, "config", "answers.example.json")))
        self.assertEqual(ex["_说明"], A.EXAMPLE["_说明"], "config/answers.example.json 和 setup --print-example 的说明保持一致")
        self.assertNotRegex(ex["_说明"], r"(?<![\w-])python rizhi\.py")
        self.assertIn("daily-pilot full setup --help", ex["_说明"])

    def test_pcline_doctor_hint_uses_python3_or_py(self):
        src = read(_os.path.join(REPO, "pcline", "doctor.py"))
        self.assertNotRegex(src, r"(?<![\w-])python rizhi\.py")

    def test_log_hint_follows_state_dir(self):
        self.assertEqual(agent_step.state_hint(), prconfig.path("paths.state_dir"))
        self.assertTrue(agent_step.state_hint().startswith(_TMP))


def tearDownModule():
    shutil.rmtree(_TMP, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
