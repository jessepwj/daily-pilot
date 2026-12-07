"""体检按装了哪几条线来查（2026-10 验收修复）：只装电脑线、微信线的人不被录音转写（ffmpeg、语音环境、转文字 key）拖累；
node 只有 claude 真是 node 脚本时才要求；电脑线的检查并进 doctor 一份；端口被别的程序占了会标红。
全部在临时目录里跑，不调模型、不碰真实配置。
  cd scripts && python3 -m sched.test_sched_doctor_lines
"""
import os
import socket
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

import prconfig
from . import doctor as D
from . import plan as P
from .testkit import Tmp, mkcfg

ALL_OFF = {"phone": False, "app": False, "calls": False, "glasses": False, "pc": False, "wechat": False}
REC_LINES = ("phone", "app", "calls", "glasses")


def lines(**on):
    return {"lines": {**ALL_OFF, **on}}


def group(rep, name):
    return [(lv, t) for g, lv, t in rep.items if g == name]


class RecordingCheckFollowsLines(unittest.TestCase):
    def setUp(self):
        self.t = Tmp().__enter__()
        self.addCleanup(self.t.__exit__)

    def doctor(self, **on):
        cfg = mkcfg(os.path.join(self.t.path, "-".join(sorted(on)) or "none"), lines(**on))
        return prconfig.doctor(cfg, skip=("adb",))

    def test_lines_without_recordings_skip_the_whole_block(self):
        for line in ("pc", "wechat"):
            with self.subTest(line=line):
                rows = group(self.doctor(**{line: True}), "录音转写")
                self.assertTrue(rows)
                self.assertEqual({lv for lv, _ in rows}, {"skip"}, rows)
                text = " ".join(t for _, t in rows)
                self.assertIn("不需要转写", text)

    def test_every_recording_line_turns_the_block_on_and_missing_things_are_yellow_not_red(self):
        for line in REC_LINES:
            with self.subTest(line=line):
                rows = group(self.doctor(**{line: True}), "录音转写")
                self.assertFalse(any(lv == "skip" and "不需要转写" in t for lv, t in rows), rows)
                joined = "\n".join(t for _, t in rows)
                self.assertIn("ffmpeg", joined)
                self.assertIn("ASR 密钥", joined)
                self.assertNotIn("bad", {lv for lv, _ in rows}, "刚装好缺 ffmpeg、语音环境、key 只是黄色，不是红")

    def fake_claude(self):
        """自己放一个假的 claude（不依赖这台机器装没装 Claude Code）：体检只看文件在不在，不真跑它。"""
        p = os.path.join(self.t.path, "fake-claude")
        with open(p, "w", encoding="utf-8") as f:
            f.write("#!/bin/sh\nexit 0\n")
        os.chmod(p, 0o755)
        return p

    def test_no_phone_line_means_no_phone_block_noise(self):
        cfg = mkcfg(os.path.join(self.t.path, "pc-only"), {**lines(pc=True), "tools": {"claude": self.fake_claude()}})
        rep = prconfig.doctor(cfg, skip=("adb",))
        self.assertEqual({lv for lv, _ in group(rep, "手机线")}, {"skip"})
        self.assertFalse([t for g, lv, t in rep.items if lv == "bad"], "只装电脑线、没有任何红")

    def test_fresh_install_has_no_red_for_missing_state_dirs_and_profile(self):
        cfg = mkcfg(os.path.join(self.t.path, "fresh"), lines(pc=True))
        rep = prconfig.doctor(cfg, skip=("adb",))
        for lv, text in group(rep, "数据目录"):
            self.assertNotEqual(lv, "bad", text)
            if "profile.json" in text or "state_dir" in text or "总目录" in text:
                self.assertEqual(lv, "ok", text)


class NodeOnlyWhenClaudeIsANodeScript(unittest.TestCase):
    def setUp(self):
        self.t = Tmp().__enter__()
        self.addCleanup(self.t.__exit__)

    def script(self, name, text, mode=0o755):
        p = os.path.join(self.t.path, name)
        with open(p, "wb") as f:
            f.write(text)
        os.chmod(p, mode)
        return p

    def test_native_binary_does_not_need_node(self):
        self.assertFalse(D.claude_needs_node(self.script("claude-native", b"\xcf\xfa\xed\xfe\x07\x00\x00\x01 binary")))

    def test_shell_wrapper_does_not_need_node(self):
        self.assertFalse(D.claude_needs_node(self.script("claude-sh", b"#!/bin/sh\nexec something\n")))

    def test_node_script_needs_node(self):
        self.assertTrue(D.claude_needs_node(self.script("claude-node", b"#!/usr/bin/env node\nconsole.log(1)\n")))

    def test_windows_cmd_shim_needs_node(self):
        self.assertTrue(D.claude_needs_node(self.script("claude.cmd", b"@echo off\r\nnode cli.js %*\r\n")))

    def test_unreadable_or_missing_is_unknown(self):
        self.assertIsNone(D.claude_needs_node(""))
        self.assertIsNone(D.claude_needs_node(os.path.join(self.t.path, "不存在")))

    def test_doctor_row_follows(self):
        cfg = mkcfg(os.path.join(self.t.path, "c"), lines(pc=True))
        rep = D.Report()
        old_which, old_needs = D.shutil.which, D.claude_needs_node
        try:
            D.shutil.which = lambda name, path=None: None if name == "node" else old_which(name, path=path)
            D.claude_needs_node = lambda path: False
            D._tools(rep, cfg, "macos")
            self.assertEqual(group(rep, "外部工具")[0][0], "ok")
            rep = D.Report()
            D.claude_needs_node = lambda path: True
            D._tools(rep, cfg, "macos")
            self.assertEqual(group(rep, "外部工具")[0][0], "warn")
            rep = D.Report()
            D.claude_needs_node = lambda path: None
            D._tools(rep, cfg, "macos")
            self.assertEqual(group(rep, "外部工具")[0][0], "skip")
        finally:
            D.shutil.which, D.claude_needs_node = old_which, old_needs


class PcLineIsMergedIntoDoctor(unittest.TestCase):
    def setUp(self):
        self.t = Tmp().__enter__()
        self.addCleanup(self.t.__exit__)

    def run_doctor(self, **on):
        cfg = mkcfg(os.path.join(self.t.path, "-".join(sorted(on)) or "none"), lines(**on))
        ctx = P.make_context(cfg, platform="macos")
        return D.run_doctor(cfg, platform="macos", skip=("adb",), ctx=ctx)

    def test_pc_on_gets_the_pcline_checks_once(self):
        rep = self.run_doctor(pc=True)
        pc = group(rep, "电脑线")
        self.assertTrue(pc)
        self.assertTrue(any("Claude Code" in t or "Codex" in t or "平台" in t for _, t in pc), pc)
        self.assertFalse(any("pcline/doctor.py" in t and "单独" in t for _, t in pc), "不再只丢一句「另外跑 pcline/doctor.py」")

    def test_pc_off_has_no_pcline_rows_besides_the_skip(self):
        rep = self.run_doctor(wechat=True)
        self.assertEqual({lv for lv, _ in group(rep, "电脑线")} - {"skip"}, set())


class ChildGetsEmptyStdin(unittest.TestCase):
    def test_doctor_children_do_not_wait_on_our_stdin(self):
        """doctor --live 起 claude -p：AI 工具里我们的标准输入多半是一根不关的管道，命令行模型会等它读完，体检白等 120 秒。子进程的标准输入必须是空设备。"""
        rfd, wfd = os.pipe()                     # 一根没人写、也不关的管道，当作「别人给我们的标准输入」
        saved = os.dup(0)
        os.dup2(rfd, 0)
        try:
            rc, out, err = prconfig._run([sys.executable, "-c", "import sys; print(repr(sys.stdin.read()))"], timeout=20)
        finally:
            os.dup2(saved, 0)
            for fd in (rfd, wfd, saved):
                os.close(fd)
        self.assertEqual((rc, out.strip()), (0, "''"), (rc, out, err))


class _Foreign(BaseHTTPRequestHandler):
    def do_GET(self):
        body = b'{"ok": true}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


class WebPortTakenByOthers(unittest.TestCase):
    def setUp(self):
        self.t = Tmp().__enter__()
        self.addCleanup(self.t.__exit__)

    def test_foreign_server_on_the_port_is_red_and_a_free_port_is_not(self):
        srv = HTTPServer(("127.0.0.1", 0), _Foreign)
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        self.addCleanup(lambda: (srv.shutdown(), srv.server_close()))
        taken = srv.server_address[1]
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        free = s.getsockname()[1]
        s.close()
        for port, want in ((taken, "bad"), (free, "ok")):
            cfg = mkcfg(os.path.join(self.t.path, str(port)), {**lines(pc=True), "web": {"port": port}})
            rep = D.Report()
            D._web(rep, cfg)
            levels = {lv for lv, _ in group(rep, "网页")}
            self.assertIn(want, levels, (port, group(rep, "网页")))
            if want == "bad":
                self.assertIn("web.port", " ".join(t for _, t in group(rep, "网页")))


if __name__ == "__main__":
    unittest.main()
