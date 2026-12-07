# -*- coding: utf-8 -*-
"""Windows 端导出脚本里的纯函数（消息解析、机器人和 @ 判断、群聊上下文挑选）。
只 import、不跑 main：没有解密库时用空壳顶替 Crypto 和 zstandard；不读任何微信库、不解密。"""
from __future__ import annotations

import importlib
import os
import sys
import types
import unittest

from common import LINE

sys.path.insert(0, str(LINE))


def load_exporter():
    os.environ.setdefault("WXL_SRC", str(LINE))
    fake = []
    try:
        import Crypto.Cipher  # noqa: F401
    except ImportError:
        crypto, cipher = types.ModuleType("Crypto"), types.ModuleType("Crypto.Cipher")
        cipher.AES = object()
        crypto.Cipher = cipher
        sys.modules.update({"Crypto": crypto, "Crypto.Cipher": cipher})
        fake += ["Crypto", "Crypto.Cipher"]
    try:
        import zstandard  # noqa: F401
    except ImportError:
        z = types.ModuleType("zstandard")
        z.ZstdDecompressor = lambda: types.SimpleNamespace(decompress=lambda b: b)
        sys.modules["zstandard"] = z
        fake.append("zstandard")
    try:
        return importlib.import_module("remote_export")
    finally:
        for m in fake:
            sys.modules.pop(m, None)


rx = load_exporter()


def msg(ts, who="别人", **kw):
    return {"ts": ts, "from": who, "svr": kw.pop("svr", ts), "text": kw.pop("text", "x"), **kw}


class TestParseMessage(unittest.TestCase):
    def parse(self, t, content, group=False):
        return rx.parse_message(t, content, group, {})

    def test_text_and_group_prefix(self):
        self.assertEqual(self.parse(1, "你好")[:2], ("text", "你好"))
        k, text, extra = self.parse(1, "wxid_a:\n大家好", group=True)
        self.assertEqual((k, text, extra["prefix"]), ("text", "大家好", "wxid_a"))
        self.assertEqual(self.parse(1, "wxid_a:\n大家好", group=False)[1], "wxid_a:\n大家好")

    def test_simple_kinds(self):
        for t, kind in ((3, "image"), (47, "sticker"), (10002, "recall"), (999, "other")):
            self.assertEqual(self.parse(t, "")[0], kind)

    def test_voice_length(self):
        k, text, extra = self.parse(34, '<msg><voicemsg voicelength="3400" /></msg>')
        self.assertEqual((k, text, extra["voice_ms"]), ("voice", "[语音 3s]", 3400))
        self.assertEqual(self.parse(34, "乱码")[1], "[语音]")

    def test_high_bits_of_type_are_the_subtype(self):
        self.assertEqual(rx.split_type((57 << 32) | 49), (49, 57))
        self.assertEqual(rx.split_type("1"), (1, 0))
        self.assertEqual(rx.split_type("x"), (0, 0))

    def test_transfer(self):
        xml = ("<msg><appmsg><type>2000</type><wcpayinfo><feedesc>¥88.00</feedesc><pay_memo>AA 门票</pay_memo><paysubtype>1</paysubtype></wcpayinfo></appmsg></msg>")
        k, text, extra = self.parse(49, xml)
        self.assertEqual(k, "transfer")
        self.assertEqual(extra["pay"], {"kind": "transfer", "amount": "¥88.00", "memo": "AA 门票", "state": "发起转账"})
        self.assertIn("¥88.00", text)

    def test_quote_keeps_referenced_text(self):
        xml = ("<msg><appmsg><title>好的</title><type>57</type><refermsg><svrid>5001</svrid><chatusr>wxid_a</chatusr>"
               "<displayname>小周</displayname><content>下午三点开会</content></refermsg></appmsg></msg>")
        k, text, extra = self.parse(49, xml)
        self.assertEqual((k, text), ("quote", "好的"))
        self.assertEqual((extra["ref"]["svrid"], extra["ref"]["text"], extra["ref"]["name"]), ("5001", "下午三点开会", "小周"))

    def test_link_drops_query_string(self):
        xml = "<msg><appmsg><title>一篇文章</title><des>摘要</des><type>5</type><url>https://example.com/a?token=SECRET#x</url></appmsg></msg>"
        k, text, extra = self.parse(49, xml)
        self.assertEqual(k, "link")
        self.assertNotIn("SECRET", text + str(extra))
        self.assertEqual(extra["url"], "https://example.com/a")

    def test_dangerous_xml_is_not_parsed(self):
        evil = '<!DOCTYPE x [<!ENTITY a "boom">]><msg><appmsg><title>&a;</title><type>5</type></appmsg></msg>'
        self.assertEqual(self.parse(49, evil)[:2], ("link", "[链接/文件]"))
        self.assertIsNone(rx.xml_root("<a>" + "x" * 300000 + "</a>"))

    def test_system_message_text_is_stripped_of_tags(self):
        k, text, _ = self.parse(10000, "<sysmsg type='x'><content><![CDATA[你邀请了<a href=\"u\">小周</a>加入群聊]]></content></sysmsg>")
        self.assertEqual((k, text), ("system", "[系统] 你邀请了小周加入群聊"))


class TestWhoIsWho(unittest.TestCase):
    def test_bots(self):
        for uid, name in (("gh_123", ""), ("x@app", ""), ("u", "群管家"), ("u", "入群欢迎"), ("u", "Helper Bot")):
            self.assertTrue(rx.is_bot_sender(uid, name), (uid, name))
        for uid, name in (("wxid_a", "小周"), ("wxid_b", "")):
            self.assertFalse(rx.is_bot_sender(uid, name), (uid, name))

    def test_at_flags(self):
        src = "<msgsource><atuserlist>wxid_me,wxid_b</atuserlist></msgsource>"
        self.assertEqual(rx.at_flags(src, {"wxid_me"}), {"at_me": True, "at_all": False})
        self.assertEqual(rx.at_flags(src, {"wxid_other"}), {"at_me": False, "at_all": False})
        self.assertEqual(rx.at_flags("<atuserlist>notify@all</atuserlist>", {"wxid_me"}), {"at_me": False, "at_all": True})
        self.assertEqual(rx.at_flags(None, set()), {"at_me": False, "at_all": False})

    def test_person_chat(self):
        for u in ("wxid_a", "xx@openim", "abc123"):
            self.assertTrue(rx.is_person_chat(u, {}), u)
        for u in ("gh_abc", "weixin", "filehelper_x@app", "service_x", "brand_x", "1@chatroom", "x@opencustomerservicemsg"):
            self.assertFalse(rx.is_person_chat(u, {}), u)
        self.assertFalse(rx.is_person_chat("wxid_a", {"verify_flag": 8}))

    def test_group_excluded(self):
        rules = {"exclude": ["同学群", "99@chatroom"]}
        self.assertTrue(rx.group_excluded(rules, "1@chatroom", "高中同学群2班"))
        self.assertTrue(rx.group_excluded(rules, "99@chatroom", ""))
        self.assertFalse(rx.group_excluded(rules, "2@chatroom", "项目群"))
        self.assertFalse(rx.group_excluded({"exclude": [""]}, "2@chatroom", "项目群"))
        self.assertFalse(rx.group_excluded({}, "2@chatroom", "项目群"))


class TestGroupContext(unittest.TestCase):
    def thread(self):
        # 0..9 每分钟一条别人说的话，第 5 条本人说话（锚点）
        ms = [msg(1000 + i * 60, svr=i + 1) for i in range(10)]
        ms[5]["from"] = "me"
        return ms

    def sel(self, ms, rules=None, start=0, end=10 ** 9):
        return rx.select_group_context(ms, start, end, rules)

    def test_no_anchor_no_output(self):
        self.assertEqual(self.sel([msg(1000), msg(1060)]), [])

    def test_default_window_around_owner_message(self):
        out = self.sel(self.thread())
        roles = {m["svr"]: m["role"] for m in out}
        self.assertEqual(roles[6], "anchor")
        self.assertEqual(sorted(roles), [1, 2, 3, 4, 5, 6, 7, 8, 9])   # 前面最多 8 条（20 分钟内）；后面 3 分钟内最多 4 条 → 7、8、9
        self.assertEqual(roles[3], "context")

    def test_rules_shrink_context(self):
        out = self.sel(self.thread(), {"before_n": 1, "after_n": 0})
        self.assertEqual(sorted(m["svr"] for m in out), [5, 6])

    def test_after_secs_limits_follow_up(self):
        out = self.sel(self.thread(), {"before_n": 0, "after_n": 4, "after_secs": 60})
        self.assertEqual(sorted(m["svr"] for m in out), [6, 7])

    def test_at_me_and_reply_to_me_are_anchors(self):
        ms = [msg(1000, svr=1), msg(1060, svr=2, at_me=True), msg(5000, svr=3, reply_to_me=True)]
        out = self.sel(ms, {"before_n": 0})
        self.assertEqual({m["svr"]: m["role"] for m in out}, {2: "anchor", 3: "anchor"})

    def test_quoted_message_is_pulled_in(self):
        ms = [msg(1000, svr=11), msg(9000, svr=12, who="me", ref={"svrid": "11"})]
        out = self.sel(ms, {"before_n": 0, "after_n": 0})
        self.assertEqual(sorted(m["svr"] for m in out), [11, 12])

    def test_nothing_after_window_end(self):
        out = self.sel(self.thread(), end=1000 + 5 * 60 + 30)
        self.assertTrue(all(m["ts"] < 1000 + 5 * 60 + 30 for m in out))


class TestProtocol(unittest.TestCase):
    def test_emit_is_ascii_one_line_roundtrip(self):
        import base64
        import io
        import json
        import contextlib
        import zlib
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rx.emit("chat", {"text": "中文\n换行"})
        line = buf.getvalue()
        self.assertEqual(line.count("\n"), 1)
        line.encode("ascii")
        _, kind, b64 = line.strip().split(" ", 2)
        self.assertEqual(kind, "chat")
        self.assertEqual(json.loads(zlib.decompress(base64.b64decode(b64)).decode("utf-8")), {"text": "中文\n换行"})


class TestChatPickOptions(unittest.TestCase):
    """2026-11-18 加的三个只给人工查证用的选项；日常导出不传，行为不变。"""

    def test_chat_wanted(self):
        self.assertTrue(rx.chat_wanted([], "1@chatroom", "项目群"))
        self.assertTrue(rx.chat_wanted(None, "1@chatroom", "项目群"))
        self.assertTrue(rx.chat_wanted(["1@chatroom"], "1@chatroom", "项目群"))
        self.assertTrue(rx.chat_wanted(["项目"], "1@chatroom", "项目群"))
        self.assertFalse(rx.chat_wanted(["别的"], "1@chatroom", "项目群"))
        self.assertFalse(rx.chat_wanted([""], "1@chatroom", "项目群"))

    def test_pick_group_msgs_all_keeps_whole_window(self):
        ms = [msg(1000 + i * 60, svr=i + 1) for i in range(6)]   # 没有本人发言：默认规则一条都不取
        self.assertEqual(rx.pick_group_msgs(ms, 0, 10 ** 9, {"mode": "involved"}), [])
        got = rx.pick_group_msgs(ms, 1060, 1240, {"mode": "all"})
        self.assertEqual([m["svr"] for m in got], [2, 3, 4])     # 窗口 [1060, 1240) 内全部，不加 role

    def test_pick_group_msgs_default_unchanged(self):
        ms = [msg(1000 + i * 60, svr=i + 1) for i in range(10)]
        ms[5]["from"] = "me"
        self.assertEqual(rx.pick_group_msgs(ms, 0, 10 ** 9, {}), rx.select_group_context(ms, 0, 10 ** 9, {}))


if __name__ == "__main__":
    unittest.main()
