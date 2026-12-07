# -*- coding: utf-8 -*-
"""规则层：哪些私聊算「确定的广告」。用虚构样例，不调模型。"""
from __future__ import annotations

import unittest

from common import Isolated, load_chats

import wxl_filter as f  # noqa: E402


def chat(texts, n_me=0, type_="private", kinds=None):
    msgs = [{"id": i, "ts": 1000 + i, "from": "对方", "kind": (kinds or {}).get(i, "text"), "text": t} for i, t in enumerate(texts)]
    msgs += [{"id": 100 + i, "ts": 2000 + i, "from": "me", "kind": "text", "text": "好的"} for i in range(n_me)]
    return {"type": type_, "n": len(msgs), "n_me": n_me, "name": "某号", "username": "x", "messages": msgs}


class TestAdRules(unittest.TestCase):
    def test_fixture_ad_chat_is_definite_and_people_are_not(self):
        with Isolated():
            by = {c["name"]: c for c in load_chats()}
            self.assertTrue(f.is_definite_ad(by["优惠推送号"]))
            self.assertGreaterEqual(f.ad_hits(by["优惠推送号"]), 3)
            for name in ("小周", "老陈", "项目群", "文件传输助手"):
                self.assertFalse(f.is_definite_ad(by[name]), name)

    def test_owner_replied_is_never_ad(self):
        with Isolated():
            c = chat(["限时优惠", "立即下单领取红包", "福利补贴"], n_me=1)
            self.assertGreaterEqual(f.ad_hits(c), 3)
            self.assertFalse(f.is_definite_ad(c))

    def test_groups_are_never_definite_ad(self):
        with Isolated():
            self.assertFalse(f.is_definite_ad(chat(["限时优惠", "立即下单领取红包", "福利补贴"], type_="group")))

    def test_one_or_two_hits_left_to_the_model(self):
        with Isolated():
            c = chat(["周末有个优惠活动你要不要看看"])
            self.assertEqual(f.ad_hits(c), 1)
            self.assertFalse(f.is_definite_ad(c))

    def test_shortener_counts_double(self):
        with Isolated():
            self.assertEqual(f.ad_hits(chat(["看这个 https://dwz.cn/abc"])), 2)

    def test_owner_messages_do_not_count_as_hits(self):
        with Isolated():
            c = chat(["在吗"], n_me=0)
            c["messages"].append({"id": 9, "ts": 3000, "from": "me", "kind": "text", "text": "限时优惠 立即下单 红包 补贴"})
            self.assertEqual(f.ad_hits(c), 0)

    def test_only_text_like_kinds_are_read(self):
        with Isolated():
            c = chat(["限时优惠 立即下单 红包 补贴"], kinds={0: "image"})
            self.assertEqual(f.ad_hits(c), 0)

    def test_extra_words_from_config(self):
        c = chat(["贵宾专享青铜礼包", "青铜礼包限量", "青铜礼包"])
        with Isolated():
            self.assertEqual(f.ad_hits(c), 1)                       # 只有「限量」在内置词表里
        with Isolated(ad_words_extra=["青铜礼包", "贵宾专享"]):
            self.assertEqual(f.ad_hits(c), 3)
            self.assertTrue(f.is_definite_ad(c))

    def test_gist_skips_owner_and_non_text(self):
        with Isolated():
            c = chat(["", "第一句   有   空格"], kinds={0: "image"})
            self.assertEqual(f.gist(c), "第一句 有 空格")
            self.assertEqual(f.gist(chat(["很长" * 50]), n=10), "很长很长很长很长很长")


if __name__ == "__main__":
    unittest.main()
