"""交付四样（原料 / 清单 / 覆盖说明 / 摘要）的格式测试：同一组检查，macOS 和 Windows 两种采样形状各跑一遍，格式必须一致；
再各自检查平台差异（Windows 没有 knowledgeC 不算降级、能力缺口写进覆盖说明）和可选功能（浏览历史、知识库）的开关。
整条流水（采集 → 清单 → 覆盖 → 理解 → 引文核对 → 清单 → 覆盖）用 run.run_day 真跑，只把模型调用换成假的。
运行：python3 pcline/test_formats.py
"""
import testkit  # noqa: F401  必须最先 import

import json
import os
import subprocess
import unittest

import collect
import coverage
import events
import lib
import plat
import presence_day
import run
import understand as U

DAY = testkit.DAY
RAW_FILES = {"human.jsonl", "replies.jsonl", "machine.jsonl", "bg-replies.jsonl", "pending-questions.json", "sessions.json", "ai-spans.json", "ego-visits.jsonl",
             "ego-windows.json", "presence.jsonl", "presence.json", "appusage.jsonl", "vault.json", "checks.json", "manifest.json"}
MANIFEST_KEYS = {"version", "day", "window", "collected_at", "elapsed_s", "counts", "presence_sampler", "platform", "capabilities", "sources", "errors", "retried",
                 "appusage_source", "appusage_sources", "appusage_knowledgeC", "files"}
COVERAGE_KEYS = {"line", "date", "version", "generated_at", "status", "errors", "window", "covered", "gaps", "quiet", "sources", "summary", "notes"}
SOURCE_KEYS = {"claude_human", "codex_human", "ai_replies", "background_replies", "machine_triggers", "ego_history", "presence", "app_usage", "vault_changes"}
EVENT_KEYS = {"lane", "kind", "title", "s", "e", "imp"}


def fake_kc_rows(start, end):
    return [{"s": testkit.at("09:00:00"), "e": testkit.at("09:50:00"), "bundle": "com.google.Chrome", "name": "Chrome"},
            {"s": testkit.at("09:50:00"), "e": testkit.at("10:50:00"), "bundle": "com.microsoft.VSCode", "name": "VS Code"}]


class World:
    """一个平台的一天：造好会话、采样，把 lib 的路径指到它自己的临时目录。"""

    def __init__(self, platform_name):
        self.p = platform_name
        self.d = testkit.fresh_dir("world-" + platform_name)
        self.claude = os.path.join(self.d, "claude")
        self.codex = os.path.join(self.d, "codex")
        self.pc_base = os.path.join(self.d, "data", "电脑")
        self.inbox = os.path.join(self.d, "data", "inbox", "电脑")
        self.state = os.path.join(self.d, "state")
        testkit.claude_session(self.claude, "11111111-aaaa-bbbb-cccc-000000000001")
        testkit.codex_db(self.codex)
        self.patches = [testkit.patched(lib, CLAUDE_PROJECTS=self.claude, CODEX_HOME=self.codex, PC_BASE=self.pc_base, INBOX=self.inbox, STATE=self.state,
                                        PRESENCE_DIR=os.path.join(self.state, "presence")),
                        testkit.patched(U, WORK=os.path.join(self.state, "work")),
                        testkit.patched(run, LOCK=os.path.join(self.state, "run.lock"), TRIAL=False, DRY=False),
                        testkit.patched(U, run_llm=testkit.fake_llm)]
        if platform_name == "mac":        # 健康的 Mac：knowledgeC 读得到
            self.patches.append(testkit.patched(presence_day, appusage=lambda s, e, info=None: ((info or {}).update(via="live"), fake_kc_rows(s, e))[1]))
        self.platform_ctx = testkit.platform(platform_name)

    def __enter__(self):
        self.platform_ctx.__enter__()
        for p in self.patches:
            p.__enter__()
        testkit.write_presence(testkit.presence_rows(self.p, "00:00", 1440, lock=(570, 580)))      # 全天每分钟都有；09:30–09:40 锁屏
        return self

    def __exit__(self, *a):
        for p in reversed(self.patches):
            p.__exit__(*a)
        self.platform_ctx.__exit__(*a)

    def path(self, *parts):
        return os.path.join(self.pc_base, *parts)


class FormatTest(unittest.TestCase):
    PLATFORMS = ("mac", "win")

    @classmethod
    def setUpClass(cls):
        cls.out = {}
        for name in cls.PLATFORMS:
            with World(name) as w:
                rec = run.run_day(DAY, None, workers=1)
                cls.out[name] = {
                    "rec": rec,
                    "manifest": json.load(open(w.path("原料", DAY, "manifest.json"), encoding="utf-8")),
                    "raw_files": set(os.listdir(w.path("原料", DAY))),
                    "coverage": json.load(open(w.path("覆盖", DAY + ".json"), encoding="utf-8")),
                    "events": [json.loads(x) for x in open(os.path.join(w.inbox, DAY + ".jsonl"), encoding="utf-8")],
                    "summary": open(w.path("摘要", DAY + ".md"), encoding="utf-8").read(),
                    "presence": json.load(open(w.path("原料", DAY, "presence.json"), encoding="utf-8")),
                    "appusage": [json.loads(x) for x in open(w.path("原料", DAY, "appusage.jsonl"), encoding="utf-8")],
                    "deliver": run.deliverables(DAY, "night"),
                    "quality": run.quality(DAY),
                }

    def each(self):
        for name in self.PLATFORMS:
            with self.subTest(platform=name):
                yield name, self.out[name]

    # ---- 两个平台同一组格式检查 ----
    def test_run_ok_and_all_four_delivered(self):
        for name, o in self.each():
            self.assertTrue(o["rec"]["ok"], o["rec"])
            self.assertEqual(o["deliver"], {"原料": True, "清单": True, "覆盖": True, "摘要": True})
            self.assertEqual(o["quality"], [])

    def test_raw_files_and_manifest_shape(self):
        for name, o in self.each():
            self.assertEqual(o["raw_files"], RAW_FILES)
            self.assertEqual(set(o["manifest"]), MANIFEST_KEYS)
            self.assertEqual(o["manifest"]["platform"], name)
            self.assertEqual(o["manifest"]["counts"]["human"], {"claude": {"prompt": 1, "queued": 1, "command": 1}, "codex": {"prompt": 1}})

    def test_coverage_shape(self):
        for name, o in self.each():
            c = o["coverage"]
            self.assertEqual(set(c), COVERAGE_KEYS)
            self.assertEqual(set(c["sources"]), SOURCE_KEYS)
            self.assertEqual((c["line"], c["date"]), ("电脑", DAY))
            for item in c["covered"]:
                self.assertLessEqual({"from", "to", "what", "completeness"}, set(item))
            for g in c["gaps"]:
                self.assertLessEqual({"from", "to", "what", "why"}, set(g))
            self.assertEqual(c["summary"]["status"], "ok")
            self.assertIn("cost_usd", c["summary"])
            self.assertEqual((c["status"], c["errors"]), ("complete", []))      # 整理的 line_status 只认顶层 status/errors

    def test_events_shape(self):
        for name, o in self.each():
            evs = o["events"]
            self.assertTrue(evs)
            self.assertLessEqual(len(evs), 40)
            for e in evs:
                self.assertLessEqual(EVENT_KEYS, set(e))
                self.assertEqual(e["lane"], "电脑")
                self.assertIn(e["kind"], {"work", "present", "ai_bg"})
                self.assertTrue(0 <= e["s"] < 86400 and e["e"] >= e["s"])
            self.assertIn("work", {e["kind"] for e in evs})
            self.assertIn("present", {e["kind"] for e in evs})

    def test_summary_shape(self):
        for name, o in self.each():
            s = o["summary"]
            self.assertTrue(s.startswith(f"---\ntype: summary\nline: 电脑\ndate: {DAY}\n"), s[:80])
            for part in ("## 总览", "## 候选决定汇总", "## 候选待办和提醒汇总", "### 本人要做的", "# 各工作段", "# AI 在后台"):
                self.assertIn(part, s)

    def test_presence_json_shape(self):
        for name, o in self.each():
            self.assertLessEqual({"blocks", "gaps", "usage_blocks", "lock_spans", "thresholds"}, set(o["presence"]))
            self.assertEqual(len(o["presence"]["lock_spans"]), 1)
            self.assertEqual(len(o["presence"]["blocks"]), 2)

    def test_appusage_rows_shape(self):
        for name, o in self.each():
            self.assertTrue(o["appusage"])
            for r in o["appusage"]:
                self.assertLessEqual({"s", "e", "bundle", "name"}, set(r))

    # ---- 平台差异 ----
    def test_windows_is_not_degraded_without_knowledgec(self):
        o = self.out["win"]
        self.assertEqual(o["manifest"]["appusage_knowledgeC"]["status"], "n/a")
        self.assertEqual(o["manifest"]["appusage_source"], "sampler")
        au = o["coverage"]["sources"]["app_usage"]
        self.assertFalse(au["degraded"])
        self.assertIn("没有 knowledgeC", au["note"])
        self.assertTrue(any("采样器" in c["what"] for c in o["coverage"]["covered"]))
        self.assertEqual(o["coverage"]["gaps"], [])

    def test_windows_limits_are_written_not_raised(self):
        c = self.out["win"]["coverage"]
        text = "\n".join(c["notes"])
        self.assertIn("分不出", text)
        self.assertIn("显示器休眠", text)
        self.assertEqual(c["sources"]["presence"]["platform"], "win")
        self.assertFalse(c["sources"]["presence"]["capabilities"]["ai_control_detect"])
        self.assertTrue(c["sources"]["presence"]["limits"])
        self.assertEqual(c["sources"]["presence"]["lock_spans"], 1)

    def test_windows_titles_kept_in_raw_only(self):
        o = self.out["win"]
        self.assertTrue(any(r.get("titles") for r in o["appusage"]))
        self.assertNotIn("Visual Studio Code", o["summary"])
        self.assertNotIn("Visual Studio Code", json.dumps(o["events"], ensure_ascii=False))

    def test_mac_keeps_knowledgec(self):
        o = self.out["mac"]
        self.assertEqual(o["manifest"]["appusage_knowledgeC"]["status"], "ok")
        self.assertEqual(o["manifest"]["appusage_source"], "knowledgeC+sampler")
        self.assertEqual(o["coverage"]["sources"]["presence"]["limits"], [])
        self.assertFalse(any("分不出" in n for n in o["coverage"]["notes"]))

    def test_optional_sources_off_by_default(self):
        for name, o in self.each():
            c = o["coverage"]
            self.assertEqual(c["sources"]["ego_history"]["status"], "off")
            self.assertEqual(c["sources"]["vault_changes"]["status"], "off")
            self.assertFalse(any("知识库" in x["what"] for x in c["covered"]))
            self.assertFalse(o["manifest"]["sources"]["browser"]["enabled"])
            self.assertFalse(o["manifest"]["sources"]["vault"]["enabled"])


class SourceSwitchTest(unittest.TestCase):
    def test_browser_on_reads_history_and_coverage_says_so(self):
        with World("win") as w:
            hist = os.path.join(w.d, "Edge", "Default", "History")
            testkit.chromium_history(hist, [("https://docs.example.com/x", "接口文档", testkit.at("10:00:00"), 1, 3)])
            with testkit.pc_config(**{"sources.browser": True, "browser.auto": [], "browser.history_files": [hist]}):
                run.run_day(DAY, None, workers=1)
            c = json.load(open(w.path("覆盖", DAY + ".json"), encoding="utf-8"))
            self.assertEqual(c["sources"]["ego_history"]["status"], "ok")
            self.assertEqual(c["sources"]["ego_history"]["visits"], 1)
            vis = [json.loads(x) for x in open(w.path("原料", DAY, "ego-visits.jsonl"), encoding="utf-8")]
            self.assertEqual([v["domain"] for v in vis], ["docs.example.com"])
            self.assertIn("浏览历史", " ".join(x["what"] for x in c["covered"]))

    def test_locked_browser_is_an_error_gap_not_a_crash(self):
        import ego
        with World("win") as w:
            hist = os.path.join(w.d, "Chrome", "Default", "History")
            testkit.chromium_history(hist, [("https://a.example.com/", "x", testkit.at("10:00:00"), 1, 3)])
            with testkit.pc_config(**{"sources.browser": True, "browser.auto": [], "browser.history_files": [hist]}), \
                    testkit.patched(ego, _copy_db=lambda p: (_ for _ in ()).throw(PermissionError("文件正被另一个进程使用"))), \
                    testkit.patched(collect.time, sleep=lambda s: None):
                rec = run.run_day(DAY, None, workers=1)
            c = json.load(open(w.path("覆盖", DAY + ".json"), encoding="utf-8"))
            self.assertEqual(c["sources"]["ego_history"]["status"], "error")
            self.assertTrue(any(g["what"] == "来源「ego」" for g in c["gaps"]))
            self.assertEqual(c["status"], "partial")      # 来源读失败：顶层 status 要是 partial，整理才会报「电脑线交了但不全」
            self.assertTrue(any("ego" in e for e in c["errors"]))
            self.assertFalse(rec["ok"])      # 有来源读失败不能写 ok（看门狗据此补跑）
            self.assertTrue(os.path.exists(w.path("摘要", DAY + ".md")))     # 其余三样照常交

    def test_claude_off_and_codex_missing(self):
        with World("mac") as w:
            with testkit.pc_config(**{"sources.claude": False}), testkit.patched(lib, CODEX_HOME=os.path.join(w.d, "没有codex")):
                run.run_day(DAY, None, workers=1)
            c = json.load(open(w.path("覆盖", DAY + ".json"), encoding="utf-8"))
            self.assertEqual((c["sources"]["claude_human"]["status"], c["sources"]["codex_human"]["status"]), ("off", "absent"))
            self.assertEqual(c["covered"][0]["completeness"], "none")
            self.assertFalse(any("Claude Code" in g["what"] or "claude" in g["what"] for g in c["gaps"]))     # 关着/没装不是缺口

    def test_codex_rollout_fallback_is_visible_in_coverage(self):
        with World("win") as w:
            home = os.path.join(w.d, "codex-roll")
            testkit.codex_rollout(home, style="event")
            with testkit.patched(lib, CODEX_HOME=home):
                run.run_day(DAY, None, workers=1)
            c = json.load(open(w.path("覆盖", DAY + ".json"), encoding="utf-8"))
            self.assertEqual(c["sources"]["codex_human"]["via"], "rollout")
            self.assertIn("退回直接解析 rollout", c["sources"]["codex_human"]["note"])
            self.assertEqual(c["sources"]["codex_human"]["count"], 2)


class VaultOptionalTest(unittest.TestCase):
    def test_vault_on_reads_git_log_and_page_changes(self):
        import vault
        repo = testkit.fresh_dir("vault")
        env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com",
               "GIT_AUTHOR_DATE": f"{DAY}T12:00:00", "GIT_COMMITTER_DATE": f"{DAY}T12:00:00"}
        os.makedirs(os.path.join(repo, "wiki"))
        with open(os.path.join(repo, "wiki", "log.md"), "w", encoding="utf-8") as f:
            f.write(f"- {DAY}。定了端口改成 8080。\n")
        with open(os.path.join(repo, "wiki", "端口.md"), "w", encoding="utf-8") as f:
            f.write('---\ntitle: "端口约定"\n---\n端口 8080\n')
        for cmd in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "记端口"]):
            subprocess.run(["git", "-C", repo, *cmd], check=True, env=env, capture_output=True)
        with testkit.patched(lib, VAULT=repo, VAULT_ON=True):
            s, e = lib.window(DAY)
            v = vault.collect_vault(DAY, s, e)
        self.assertEqual(v["stats"]["commits"], 1)
        self.assertEqual(v["stats"]["log_entries"] if v["stats"]["log_entries"] else len(v["log_entries"]), 1)
        self.assertEqual(v["pages"][0]["title"], "端口约定")

    def test_vault_on_flows_into_coverage(self):
        repo = testkit.fresh_dir("vault2")
        os.makedirs(os.path.join(repo, "wiki"))
        with World("mac") as w, testkit.patched(lib, VAULT=repo, VAULT_ON=True):
            run.run_day(DAY, None, workers=1)
            c = json.load(open(w.path("覆盖", DAY + ".json"), encoding="utf-8"))
            self.assertIn(c["sources"]["vault_changes"]["status"], ("ok", "error"))
            self.assertTrue(any("知识库" in x["what"] for x in c["covered"]))


if __name__ == "__main__":
    try:
        unittest.main(verbosity=1, warnings="ignore")
    finally:
        testkit.cleanup()
