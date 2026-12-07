"""各数据来源的解析测试（Claude Code 会话、Codex 数据库 / rollout、Chromium 系浏览历史、转进来的话的识别）：用造出来的假数据，在任何平台都能跑。
运行：python3 pcline/test_sources.py
"""
import testkit  # noqa: F401  必须最先 import

import os
import unittest

import chat
import ego
import lib
import plat

S, E = lib.window(testkit.DAY)


class ClaudeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = testkit.fresh_dir("claude")
        testkit.claude_session(cls.d, "11111111-aaaa-bbbb-cccc-000000000001")
        with testkit.patched(lib, CLAUDE_PROJECTS=cls.d):
            cls.out = chat.collect_claude(S, E)

    def test_three_ways_of_human_speech(self):
        kinds = [(h["kind"], h["text"][:12]) for h in self.out["human"]]
        self.assertIn(("prompt", "帮我看看这个登录报错是什"), kinds)
        self.assertIn(("queued", "好，补上测试，另外日志也"), kinds)
        self.assertTrue(any(k == "command" and t.startswith("/clear") for k, t in kinds))
        self.assertEqual(len(self.out["human"]), 3)

    def test_scheduled_is_machine_not_human(self):
        self.assertEqual([m["kind"] for m in self.out["machine"]], ["scheduled"])

    def test_replies_and_title_and_spans(self):
        self.assertTrue(any("token 过期" in r["text"] for r in self.out["replies"]))
        self.assertEqual({h["session_title"] for h in self.out["human"]}, {"调试登录"})
        self.assertEqual(len(self.out["spans"]["11111111-aaaa-bbbb-cccc-000000000001"]) >= 1, True)

    def test_missing_dir_is_unavailable_not_error(self):
        with testkit.patched(lib, CLAUDE_PROJECTS=os.path.join(self.d, "不存在")):
            out = chat.collect_claude(S, E)
        self.assertFalse(out["available"])
        self.assertEqual(out["human"], [])

    def test_script_call_in_temp_dir_is_recognised_on_any_platform(self):
        import tempfile
        info = {"entrypoint": "sdk-cli", "cwd": os.path.join(tempfile.gettempdir(), "xx"), "n_tool_uses": 5}
        r = {"info": info, "machine": [{"kind": "sdk"}], "human": []}
        self.assertTrue(chat.is_script_call(r))
        r["info"] = {**info, "cwd": "/home/linzhi/work"}
        self.assertFalse(chat.is_script_call(r))


class ForwardedTest(unittest.TestCase):
    def test_default_has_no_forward_rules(self):
        chat._FORWARD = None
        self.assertEqual(chat.forward_res(), [])

    def test_configured_pattern_with_owner_placeholder(self):
        chat._FORWARD = None
        try:
            with testkit.pc_config(**{"chat.forward_patterns": [r"\s*机器人「[^」]{1,10}」转来，{owner}说：\s*(.*)"]}), \
                    testkit.patched(chat.prconfig, get=lambda k, *a: {"owner.name": "林知", "owner.aliases": ["知知"]}.get(k, "")):
                rs = chat.forward_res()
                self.assertEqual(len(rs), 1)
                self.assertEqual(rs[0].match("机器人「小助手」转来，知知说：明天提醒我交报告").group(1), "明天提醒我交报告")
                self.assertIsNone(rs[0].match("路人说：明天提醒我交报告"))
        finally:
            chat._FORWARD = None

    def test_bad_regex_is_ignored(self):
        chat._FORWARD = None
        try:
            with testkit.pc_config(**{"chat.forward_patterns": ["(没闭合", r"ok(.*)"]}):
                self.assertEqual(len(chat.forward_res()), 1)
        finally:
            chat._FORWARD = None


class CodexTest(unittest.TestCase):
    def test_database_route(self):
        home = testkit.fresh_dir("codex-db")
        tid = testkit.codex_db(home)
        with testkit.patched(lib, CODEX_HOME=home):
            out = chat.collect_codex_any(S, E)
        self.assertEqual(out["via"], "db")
        self.assertEqual([h["text"] for h in out["human"]], ["把部署脚本里的端口改成 8080"])
        self.assertEqual(out["human"][0]["session_title"], "改端口")
        self.assertEqual(out["replies"][0]["text"], "已经改成 8080。")
        self.assertEqual([m["kind"] for m in out["machine"]], ["heartbeat"])
        self.assertIn(tid, out["sessions"])

    def test_database_version_number_is_probed(self):
        home = testkit.fresh_dir("codex-v2")
        testkit.codex_db(home)
        os.rename(os.path.join(home, "thread_history_1.sqlite"), os.path.join(home, "thread_history_2.sqlite"))
        os.rename(os.path.join(home, "state_5.sqlite"), os.path.join(home, "state_9.sqlite"))
        with testkit.patched(lib, CODEX_HOME=home):
            out = chat.collect_codex_any(S, E)
        self.assertEqual(out["via"], "db")
        self.assertEqual(len(out["human"]), 1)

    def test_rollout_fallback_when_no_database(self):
        home = testkit.fresh_dir("codex-rollout")
        tid = testkit.codex_rollout(home, style="both")
        with testkit.patched(lib, CODEX_HOME=home):
            out = chat.collect_codex_any(S, E)
        self.assertEqual(out["via"], "rollout")
        self.assertEqual([h["text"] for h in out["human"]], ["给脚本加个 --dry-run 参数", "再把帮助文字写清楚"])    # 两种写法的同一句只记一次
        self.assertEqual(out["replies"][0]["text"], "加好了，默认不执行。")
        self.assertEqual(out["human"][0]["session_id"], tid)
        self.assertEqual(out["human"][0]["cwd"], "/work/other")
        self.assertIn(tid, out["spans"])

    def test_rollout_fallback_each_style_alone(self):
        for style in ("item", "event"):
            home = testkit.fresh_dir("codex-rollout-" + style)
            testkit.codex_rollout(home, style=style)
            with testkit.patched(lib, CODEX_HOME=home):
                out = chat.collect_codex_any(S, E)
            self.assertGreaterEqual(len(out["human"]), 1, style)
            self.assertIn("--dry-run", out["human"][0]["text"], style)

    def test_broken_database_falls_back_and_records_the_reason(self):
        home = testkit.fresh_dir("codex-broken")
        testkit.codex_rollout(home, style="event")
        with open(os.path.join(home, "thread_history_1.sqlite"), "wb") as f:
            f.write(b"not a database")
        with testkit.patched(lib, CODEX_HOME=home):
            out = chat.collect_codex_any(S, E)
        self.assertEqual(out["via"], "rollout")
        self.assertTrue(out["db_error"])

    def test_no_codex_home_is_unavailable(self):
        with testkit.patched(lib, CODEX_HOME=os.path.join(testkit.ROOT, "没有codex")):
            out = chat.collect_codex_any(S, E)
        self.assertFalse(out["available"])
        self.assertEqual(out["human"], [])

    def test_ro_uri_handles_spaces_and_non_ascii(self):
        home = testkit.fresh_dir("codex 路径 有空格")
        testkit.codex_db(home)
        with testkit.patched(lib, CODEX_HOME=home):
            con = chat._ro("thread_history")
            self.assertEqual(con.execute("select count(*) from thread_items").fetchone()[0], 3)
            con.close()


class BrowserTest(unittest.TestCase):
    def setUp(self):
        self.d = testkit.fresh_dir("browser")
        self.chrome = os.path.join(self.d, "Chrome", "Default", "History")
        self.egodb = os.path.join(self.d, "ego", "Default", "History")
        t = testkit.at
        testkit.chromium_history(self.chrome, [("https://docs.example.com/a?x=1", "接口文档", t("10:00:00"), 1, 7),
                                               ("https://news.example.org/b", "新闻", t("10:05:00"), 0, 7),
                                               ("https://docs.example.com/outside", "前一天", t("00:00:00") - 3600, 0, 7)])
        testkit.chromium_history(self.egodb, [("https://a.example.com/", "人在逛", t("10:00:00"), 1 | 0x02000000, 1),
                                              ("https://b.example.com/", "AI 在查", t("10:01:00"), 0 | 0x08000000, 2),
                                              ("https://b.example.com/2", "AI 在查 2", t("10:02:00"), 0, 2)])

    def cfg(self, **kw):
        base = {"browser.auto": [], "browser.history_files": [self.chrome], "browser.ai_window_detect": []}
        return testkit.pc_config(**{**base, **kw})

    def test_chrome_like_visits_are_all_human_and_have_no_full_url(self):
        with self.cfg():
            out = ego.collect_ego(S, E)
        self.assertEqual([v["domain"] for v in out["visits"]], ["docs.example.com", "news.example.org"])
        self.assertTrue(all(v["who"] == "human" and v["window"] is None for v in out["visits"]))
        self.assertNotIn("x=1", str(out))
        self.assertEqual(out["visits"][0]["title"], "接口文档")
        self.assertEqual(out["stats"]["human"], 2)

    def test_ai_window_detect_only_for_listed_browsers(self):
        with self.cfg(**{"browser.history_files": [], "browser.auto": ["ego"], "browser.ai_window_detect": ["ego"]}), \
                testkit.patched(lib, _BROWSERS={"ego": {plat.current(): (self.d, "ego/Default/History")}}):
            out = ego.collect_ego(S, E)
        who = {v["title"]: v["who"] for v in out["visits"]}
        self.assertEqual(who, {"人在逛": "human", "AI 在查": "ai", "AI 在查 2": "ai"})     # 窗口 2 出现过 FROM_API，整个窗口算 AI

    def test_missing_history_is_not_an_error(self):
        with self.cfg(**{"browser.history_files": [os.path.join(self.d, "没有", "History")]}):
            out = ego.collect_ego(S, E)
        self.assertEqual(out["visits"], [])
        self.assertFalse(out["stats"]["browsers"][0]["found"])

    def test_locked_database_raises_so_collect_can_record_the_error(self):
        with self.cfg(), testkit.patched(ego, _copy_db=lambda p: (_ for _ in ()).throw(PermissionError("文件正被另一个进程使用"))):
            with self.assertRaises(PermissionError):
                ego.collect_ego(S, E)

    def test_one_broken_browser_does_not_hide_the_other(self):
        bad = os.path.join(self.d, "Bad", "History")
        os.makedirs(os.path.dirname(bad))
        with open(bad, "wb") as f:
            f.write(b"garbage")
        with self.cfg(**{"browser.history_files": [bad, self.chrome]}):
            out = ego.collect_ego(S, E)
        self.assertEqual(len(out["visits"]), 2)
        self.assertEqual(len(out["stats"]["errors"]), 1)

    def test_old_schema_without_context_annotations(self):
        old = os.path.join(self.d, "Old", "Default", "History")
        testkit.chromium_history(old, [("https://x.example.com/", "老版本", testkit.at("09:00:00"), 0, 1)], with_context=False)
        with self.cfg(**{"browser.history_files": [old]}):
            out = ego.collect_ego(S, E)
        self.assertEqual([v["title"] for v in out["visits"]], ["老版本"])

    def test_known_browser_paths_per_platform(self):
        with self.cfg(**{"browser.history_files": [], "browser.auto": ["chrome", "edge", "ego"]}):
            with testkit.platform("win"):
                p = {b["name"]: b["path"] for b in lib.browser_histories()}
            self.assertEqual(set(p), {"chrome", "edge"})                 # ego 只有 macOS
            self.assertTrue(p["chrome"].replace("\\", "/").endswith("Google/Chrome/User Data/Default/History"))
            with testkit.platform("mac"):
                p = {b["name"]: b["path"] for b in lib.browser_histories()}
            self.assertEqual(set(p), {"chrome", "edge", "ego"})

    def test_blocks_group_non_ai_visits_together(self):
        with self.cfg():
            out = ego.collect_ego(S, E)
        bs = ego.blocks(out["visits"])
        self.assertEqual(len(bs), 1)
        self.assertEqual(set(bs[0]["domains"]), {"docs.example.com", "news.example.org"})


if __name__ == "__main__":
    try:
        unittest.main(verbosity=1, warnings="ignore")
    finally:
        testkit.cleanup()
