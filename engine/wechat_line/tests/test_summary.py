# -*- coding: utf-8 -*-
"""摘要层的纯函数：原话核对、脱敏、广告分流、时间换算、规则版兜底、提示词拼装、渲染。用虚构样例，不调模型。"""
from __future__ import annotations

import datetime as dt
import json
import os
import unittest

from common import DAY, Isolated, load_chats

import wxl_summary as s  # noqa: E402


def by_name(name):
    return [c for c in load_chats() if c["name"] == name][0]


class TestTime(unittest.TestCase):
    def test_hms_to_sec(self):
        self.assertEqual(s.hms_to_sec("09:12:03"), 9 * 3600 + 12 * 60 + 3)
        self.assertEqual(s.hms_to_sec("9:05"), 9 * 3600 + 300)
        self.assertEqual(s.hms_to_sec(" 24:00 "), 86400)
        for bad in ("", None, "九点", "9点05", "12:5", "1:2:3:4"):
            self.assertIsNone(s.hms_to_sec(bad), bad)
        self.assertEqual(s.hms_to_sec("x", default=7), 7)


class TestParseJson(unittest.TestCase):
    def test_strips_code_fence_and_chatter(self):
        self.assertEqual(s.parse_json('```json\n{"a": 1}\n```'), {"a": 1})
        self.assertEqual(s.parse_json('好的，结果如下：{"a": {"b": 2}} 以上'), {"a": {"b": 2}})

    def test_no_object_raises(self):
        with self.assertRaises(ValueError):
            s.parse_json("没有 JSON")


class TestQuotes(unittest.TestCase):
    def chat(self):
        return by_name("老陈")

    def check(self, quote, chat=None):
        chat = chat or self.chat()
        res = {"decisions": [{"quote": quote}], "todos": []}
        s.verify_quotes(res, chat)
        return res["decisions"][0]["quote_ok"]

    def test_exact_quote(self):
        self.assertTrue(self.check("去，早上八点公园门口见。"))

    def test_whitespace_and_trailing_punct_ignored(self):
        self.assertTrue(self.check("去， 早上八点公园门口见"))

    def test_joined_with_slash_across_messages(self):
        self.assertTrue(self.check("周六去爬山吗？ / 去，早上八点公园门口见。"))
        self.assertTrue(self.check("周六去爬山吗？；去，早上八点公园门口见。"))

    def test_invented_quote_fails(self):
        self.assertFalse(self.check("这句话聊天里根本没有"))
        self.assertFalse(self.check(""))

    def test_one_part_missing_fails(self):
        self.assertFalse(self.check("周六去爬山吗？ / 我不去了"))

    def test_parts_too_far_apart_fail(self):
        c = self.chat()
        c["messages"][0]["ts"] -= s.QUOTE_WINDOW + 600           # 第一句挪到很早以前
        self.assertFalse(self.check("周六去爬山吗？ / 去，早上八点公园门口见。", c))

    def test_quote_may_include_quoted_message_text(self):
        c = self.chat()
        c["messages"][1]["ref"] = {"text": "搬家用的纸箱"}
        self.assertTrue(self.check("搬家用的纸箱", c))

    def test_todos_are_checked_too(self):
        res = {"decisions": [], "todos": [{"quote": "行，我带水。"}, {"quote": "瞎编的"}]}
        s.verify_quotes(res, self.chat())
        self.assertEqual([t["quote_ok"] for t in res["todos"]], [True, False])


ID_NO = "51010419900101" + "1234"            # 造出来的身份证号和银行卡号，现拼，不以整串写在文件里
CARD_NO = "6222" + "0212" + "3456" + "7890" + "123"


class TestRedact(unittest.TestCase):
    def test_rules(self):
        cases = {
            "验证码 123456 请勿告诉别人": "验证码[已略]",
            "我的号码13800138000，邮箱a@example.com": "我的号码13800138000，邮箱a@example.com",     # 手机号、邮箱不遮
            "身份证 " + ID_NO: "身份证号[已略]",
            "卡 " + CARD_NO: "卡号(尾号0123)",
            "密码：abc12345": "密码[已略]",
            "key sk-abcdefghijklmnopqrstuvwx": "[密钥已略]",
            "https://example.com/p?token=abc&x=1": "https://example.com/p",
            "token=" + "A" * 40: "[长串已略]",
        }
        for src, expect in cases.items():
            out = s.redact(src)
            self.assertIn(expect, out, src)
        self.assertNotIn("123456", s.redact("验证码 123456"))
        self.assertEqual(s.redact("13800138000"), "13800138000")
        self.assertNotIn(ID_NO, s.redact(ID_NO))
        self.assertNotIn(CARD_NO, s.redact(CARD_NO))
        self.assertNotIn("abc12345", s.redact("密码：abc12345"))

    def test_plain_text_and_short_numbers_untouched(self):
        self.assertEqual(s.redact("下午三点，预算 8800 元，订单 20261018"), "下午三点，预算 8800 元，订单 20261018")

    def test_redact_obj_walks_containers(self):
        o = {"a": [CARD_NO, {"b": "验证码：654321"}], "n": 5}
        out = s.redact_obj(o)
        self.assertEqual(out["n"], 5)
        self.assertIn("尾号0123", out["a"][0])
        self.assertNotIn("654321", json.dumps(out, ensure_ascii=False))


class TestAds(unittest.TestCase):
    def item(self, ad="否", type_="private", n_me=0, **res):
        return {"type": type_, "n_me": n_me, "name": "x", "result": {"ad": ad, **res}}

    def test_ad_kind_only_trusted_when_owner_never_replied(self):
        self.assertEqual(s.ad_kind(self.item("是")), "是")
        self.assertEqual(s.ad_kind(self.item("疑似")), "疑似")
        self.assertEqual(s.ad_kind(self.item("是", n_me=1)), "否")
        self.assertEqual(s.ad_kind(self.item("是", type_="group")), "否")
        self.assertEqual(s.ad_kind(self.item("是", todos=[{"what": "x"}])), "否")
        self.assertEqual(s.ad_kind(self.item("乱写")), "否")

    def test_split_ads(self):
        items = [self.item("否"), self.item("是"), self.item("疑似"), self.item("是", n_me=2)]
        normal, suspected, dropped = s.split_ads(items)
        self.assertEqual((len(normal), len(suspected), len(dropped)), (2, 1, 1))


class TestFallback(unittest.TestCase):
    def test_rule_version_splits_on_long_silence(self):
        c = by_name("小周")         # 09:12–09:15 一段，17:40–17:45 一段
        r = s.fallback_result(c, DAY, "模型没出结果")
        self.assertTrue(r["fallback"])
        self.assertFalse(r["timed_out"])
        self.assertEqual(len(r["events"]), 2)
        self.assertEqual(r["span"], ["09:12", "17:45"])
        self.assertEqual(r["events"][0]["ids"], [101, 102, 103, 104])
        self.assertTrue(all(e["_sec"] and 0 <= e["s"] <= e["e"] <= 86400 for e in r["events"]))

    def test_timeout_reason_is_flagged(self):
        r = s.fallback_result(by_name("小周"), DAY, "超时未摘要")
        self.assertTrue(r["timed_out"])
        self.assertIn("超时未摘要", r["what"])

    def test_money_message_raises_importance(self):
        r = s.fallback_result(by_name("老陈"), DAY, "x")
        self.assertEqual(r["events"][0]["imp"], 2)


class TestPrompt(unittest.TestCase):
    def prompt(self, name, **env):
        with Isolated(env=env):
            c = by_name(name)
            return s.build_prompt(c, DAY, s.kb_context(c))

    def test_private_prompt_has_chat_and_schema(self):
        p = self.prompt("小周")
        for needle in ("名称：小周", "类型：私聊", f"日期：{DAY}", "#101", "评审会改到四点", "输出 JSON 结构", "知识库里没有找到这个人的页面"):
            self.assertIn(needle, p)

    def test_self_nick_only_when_configured(self):
        self.assertNotIn("本人的微信昵称", self.prompt("小周"))
        self.assertIn("本人的微信昵称：林知", self.prompt("小周", PR__OWNER__WECHAT__NICK="林知"))

    def test_filehelper_wording_is_generic(self):
        p = self.prompt("文件传输助手")
        self.assertIn("自动化测试或演练", p)
        self.assertNotIn("phone-lab", p)

    def test_ad_hint_for_unanswered_private_chat(self):
        self.assertIn("命中", self.prompt("优惠推送号"))
        self.assertNotIn("规则提示", self.prompt("小周"))

    def test_no_personal_names_in_system_prompt(self):
        for bad in ("phone-lab", "潘"):
            self.assertNotIn(bad, s.SYSTEM + s.SCHEMA + s.LINK_SYSTEM)

    def test_prompt_version_changes_hash_basis(self):
        self.assertTrue(s.PV.startswith("v"))


class TestKnowledgeBase(unittest.TestCase):
    def test_no_vault_means_no_people_dir(self):
        with Isolated():
            self.assertIsNone(s.people_dir())
            self.assertEqual(s.people_cards(), [])
            kb = s.kb_context(by_name("小周"))
            self.assertFalse(kb["profile"])
            self.assertFalse(kb["ledger_tail"])

    def test_people_cards_read_from_timeline_root(self):
        with Isolated() as e:
            tl = e.data / "个人记录" / "时间线"
            tl.mkdir(parents=True)
            (tl / "people.json").write_text(json.dumps({"people": [{"name": "小周", "aliases": ["周周"], "note": "同事"}]}, ensure_ascii=False), encoding="utf-8")
            self.assertEqual(s.people_cards()[0]["name"], "小周")


class TestRegistryFirst(unittest.TestCase):
    """人物名册（<知识库>/data/people/registry.jsonl）优先于旧人物卡；没配知识库、没有名册时和以前一样。"""

    def reg_vault(self, e):
        v = e.tmp / "vault"
        (v / "data" / "people").mkdir(parents=True)
        (v / "wiki" / "people").mkdir(parents=True)
        row = {"id": "p-0001", "name": "小周", "kind": "person", "aliases": ["周周"], "asr_variants": [], "relation": "同事", "wechat": [{"id": "wxid_zhou01", "remarks": ["小周同事"], "nick": "周", "type": "personal"}],
               "contact_ids": [], "wiki_main": "小周.md", "merged_stems": [], "status": "确认", "first_seen": "2026-05-02", "sources": {"relation": "测试"}}
        (v / "data" / "people" / "registry.jsonl").write_text(json.dumps(row, ensure_ascii=False) + "\n", encoding="utf-8")
        (v / "wiki" / "people" / "小周.md").write_text("---\n---\n小周是同事。", encoding="utf-8")
        return v

    def test_mask_unifies_three_phone_spellings(self):
        for t in ("138" + "1234" + "5678", "138****5678", "138xxxx5678"):     # 完整号码拼出来写，免得源码里出现整号
            self.assertEqual(s._mask("备注" + t), "备注138****5678")
        self.assertEqual(s._mask("小周"), "小周")

    def test_no_vault_means_no_registry(self):
        with Isolated():
            s._REG.clear()
            self.assertIsNone(s._registry())
            self.assertIsNone(s.registry_person({"type": "private", "username": "wxid_zhou01", "name": "小周"}))
            s._REG.clear()

    def test_registry_person_wins_over_legacy_card(self):
        with Isolated() as e:
            v = self.reg_vault(e)
            os.environ["PR__PATHS__VAULT"] = str(v)
            import prconfig
            prconfig.reload()
            s._REG.clear()
            chat = {"type": "private", "username": "wxid_zhou01", "name": "小周同事", "remark": "小周同事", "nick": "周"}
            text, stems = s.people_card(chat)
            self.assertIn("小周", text)
            self.assertEqual(stems, ["小周"])
            self.assertIn("周周", s.card_names(chat))
            kb = s.kb_context(chat)
            self.assertEqual(kb["profile_file"], "小周.md")
            self.assertIn("小周是同事", kb["profile"])
            group = dict(chat, type="group")
            self.assertEqual(s.people_card(group), ("", []))
            s._REG.clear()


class TestRender(unittest.TestCase):
    def test_person_block_lists_seven_parts_and_marks_unverified_quotes(self):
        item = {"type": "private", "name": "老陈", "remark": "老陈", "nick": "陈哥", "uid": "wxid_chen02", "n": 4, "n_me": 1, "chat": "老陈__x.json",
                "result": {"span": ["12:05", "12:09"], "what": "约爬山", "decisions": [{"text": "周六爬山", "quote": "编的", "quote_ok": False, "at": "12:07:30", "ids": [202]}],
                           "todos": [{"who": "我", "what": "带水", "when": "", "kind": "待办", "quote": "行", "quote_ok": True, "at": "12:08:00", "ids": [203]}],
                           "people": [], "uncertain": ["金额原文为 88"], "leads": []}}
        md = s.render_person(DAY, item)
        for n in ("**1. 时间和对象**", "**2. 发生了什么**", "**3. 候选决定**", "**4. 候选待办和提醒**", "**5. 出现的人**", "**6. 拿不准的地方**", "**7. 可能和别的线有关的线索**"):
            self.assertIn(n, md)
        self.assertIn("⚠️原话在原文里没对上", md)
        self.assertIn("[本人] 带水", md)
        self.assertIn("时间未说", md)
        self.assertIn(f"微信/原料/{DAY}/chats/老陈__x.json#202", md)

    def test_fallback_person_is_flagged(self):
        r = s.fallback_result(by_name("老陈"), DAY, "模型没出结果")
        item = {"type": "private", "name": "老陈", "remark": "", "nick": "", "uid": "u", "n": 4, "n_me": 1, "chat": "a.json", "result": r}
        self.assertIn("这个人没有被理解", s.render_person(DAY, item))


class TestWriteOutputs(unittest.TestCase):
    def test_empty_day_still_leaves_summary_and_empty_inbox(self):
        with Isolated() as e:
            cov = {"status": "complete", "covered_until": "24:00"}
            out = s.write_outputs(DAY, [], {"overview": "这段时间没有需要整理的微信内容。", "threads": []}, cov)
            self.assertEqual((out["events"], out["decisions"], out["todos"]), (0, 0, 0))
            md = (e.line / "摘要" / f"{DAY}.md").read_text(encoding="utf-8")
            self.assertIn("persons: 0", md)
            self.assertEqual((e.inbox / f"{DAY}.jsonl").read_text(encoding="utf-8"), "")

    def test_dropped_ads_are_mentioned_once(self):
        with Isolated() as e:
            ad = {"type": "private", "name": "某推送", "n": 1, "n_me": 0, "chat": "a.json", "uid": "u", "remark": "", "nick": "",
                  "result": {"ad": "是", "what": "优惠", "span": ["08:00", "08:00"], "events": [{"s": "08:00:00", "e": "08:00:00", "title": "推送", "imp": 1}]}}
            s.write_outputs(DAY, [ad], {"overview": "", "threads": []}, {"status": "complete", "covered_until": "24:00"})
            md = (e.line / "摘要" / f"{DAY}.md").read_text(encoding="utf-8")
            self.assertIn("另有 1 个广告/推送会话已按规范不收", md)
            self.assertNotIn("某推送", md)
            self.assertEqual((e.inbox / f"{DAY}.jsonl").read_text(encoding="utf-8"), "")

    def test_noise_events_get_importance_zero(self):
        with Isolated() as e:
            it = {"type": "private", "name": "闲聊", "n": 2, "n_me": 1, "chat": "a.json", "uid": "u", "remark": "", "nick": "",
                  "result": {"ad": "否", "noise": True, "what": "寒暄", "span": ["10:00", "10:01"], "events": [{"s": "10:00:00", "e": "10:01:00", "title": "寒暄", "imp": 2}]}}
            s.write_outputs(DAY, [it], {"overview": "", "threads": []}, {"status": "partial", "covered_until": "12:00"})
            rows = [json.loads(l) for l in (e.inbox / f"{DAY}.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertEqual([r["imp"] for r in rows], [0])
            self.assertIn('covered_until: "12:00"', (e.line / "摘要" / f"{DAY}.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
