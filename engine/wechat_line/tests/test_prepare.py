# -*- coding: utf-8 -*-
"""windows/prepare.py：找数据目录、写 config.json、数密钥、复制上游文件、主流程的各条出口。
venv、pip、取密钥、probe 全部换成桩；不在 Windows 上跑任何东西，不碰真实微信数据。"""
from __future__ import annotations

import base64
import contextlib
import io
import json
import os
import sys
import tempfile
import time
import unittest
import zlib
from pathlib import Path
from unittest import mock

from common import LINE, REPO

sys.path.insert(0, str(LINE / "windows"))
import prepare as p  # noqa: E402

FAKE_KEY = "00" * 32          # 假的十六进制串，只用来占位


def tree(root: Path, account="wxid_demo_1234", message_dbs=("message_0.db",), mtime=None):
    """造一个微信账号目录 root/xwechat_files/<account>/db_storage/message/*.db。"""
    db = root / "xwechat_files" / account / "db_storage"
    (db / "message").mkdir(parents=True)
    for fn in message_dbs:
        f = db / "message" / fn
        f.write_bytes(b"x")
        if mtime:
            os.utime(f, (mtime, mtime))
    return db


def run_main(argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = p.main(argv)
    return rc, buf.getvalue()


class Tmp(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory(prefix="wxl-prep-")
        self.addCleanup(self._t.cleanup)
        self.tmp = Path(self._t.name)


class TestFindDb(Tmp):
    def test_documents_default_location(self):
        home = self.tmp / "home"
        db = tree(home / "Documents")
        got = p.find_db_candidates(appdata="", home=str(home))
        self.assertEqual([c["path"] for c in got], [str(db)])
        self.assertEqual(got[0]["account"], "wxid_demo_1234")

    def test_ini_points_to_custom_root_and_newest_comes_first(self):
        appdata, custom = self.tmp / "AppData", self.tmp / "D_wechat"
        (appdata / "Tencent" / "xwechat" / "config").mkdir(parents=True)
        (appdata / "Tencent" / "xwechat" / "config" / "a.ini").write_text(str(custom), encoding="utf-8")
        old = tree(custom, "wxid_old", mtime=time.time() - 86400 * 30)
        new = tree(custom, "wxid_new", mtime=time.time())
        got = p.find_db_candidates(appdata=str(appdata), home=str(self.tmp / "nohome"))
        self.assertEqual([c["path"] for c in got], [str(new), str(old)])

    def test_same_dir_found_twice_is_listed_once(self):
        home = self.tmp / "home"
        tree(home / "Documents")
        got = p.find_db_candidates(appdata="", home=str(home), extra_roots=[str(home / "Documents")])
        self.assertEqual(len(got), 1)

    def test_nothing_found(self):
        self.assertEqual(p.find_db_candidates(appdata="", home=str(self.tmp)), [])

    def test_ini_reading_tolerates_gbk_and_garbage(self):
        f = self.tmp / "g.ini"
        f.write_bytes("D:\\微信文件".encode("gbk"))
        self.assertEqual(p._read_ini_path(str(f)), "D:\\微信文件")
        f.write_text("a\nb", encoding="utf-8")
        self.assertIsNone(p._read_ini_path(str(f)))
        self.assertIsNone(p._read_ini_path(str(self.tmp / "none.ini")))


class TestConfigFile(Tmp):
    def test_write_then_keep_then_force(self):
        wrote, cur = p.write_config(str(self.tmp), r"C:\a\db_storage")
        self.assertEqual((wrote, cur), (True, r"C:\a\db_storage"))
        raw = (self.tmp / "config.json").read_bytes()
        self.assertNotIn(b"\r\n", raw)
        self.assertEqual(json.loads(raw)["keys_file"], "all_keys.json")
        wrote, cur = p.write_config(str(self.tmp), r"C:\b\db_storage")
        self.assertEqual((wrote, cur), (False, r"C:\a\db_storage"), "已有的不覆盖")
        wrote, cur = p.write_config(str(self.tmp), r"C:\b\db_storage", force=True)
        self.assertEqual((wrote, cur), (True, r"C:\b\db_storage"))

    def test_broken_config_is_rewritten(self):
        (self.tmp / "config.json").write_text("{坏的", encoding="utf-8")
        self.assertTrue(p.write_config(str(self.tmp), "x")[0])


class TestKeys(Tmp):
    def setup_dirs(self, keyed, files=("message_0.db", "message_1.db"), extra=True):
        db = tree(self.tmp / "wx", message_dbs=files)
        run = self.tmp / "run"
        run.mkdir()
        p.write_config(str(run), str(db))
        keys = {f"message/{f}": FAKE_KEY for f in keyed}
        if extra:
            keys.update({"contact/contact.db": FAKE_KEY, "session/session.db": FAKE_KEY})
        (run / "all_keys.json").write_text(json.dumps({"_note": "x", **keys}), encoding="utf-8")
        return run

    def test_complete(self):
        rep = p.keys_report(str(self.setup_dirs(["message_0.db", "message_1.db"])))
        self.assertTrue(p.keys_complete(rep))
        self.assertEqual((rep["keys"], rep["message_missing"]), (4, []))

    def test_missing_message_key_is_reported(self):
        rep = p.keys_report(str(self.setup_dirs(["message_0.db"])))
        self.assertFalse(p.keys_complete(rep))
        self.assertEqual(rep["message_missing"], ["message_1.db"])

    def test_windows_style_keys_names(self):
        run = self.setup_dirs([], extra=False)
        (run / "all_keys.json").write_text(json.dumps({"contact\\contact.db": FAKE_KEY, "session\\session.db": FAKE_KEY, "message\\message_0.db": FAKE_KEY, "message\\message_1.db": FAKE_KEY}), encoding="utf-8")
        self.assertTrue(p.keys_complete(p.keys_report(str(run))))

    def test_no_file(self):
        rep = p.keys_report(str(self.tmp))
        self.assertFalse(rep["exists"])
        self.assertFalse(p.keys_complete(rep))

    def test_report_never_contains_key_material(self):
        rep = p.keys_report(str(self.setup_dirs(["message_0.db", "message_1.db"])))
        self.assertNotIn(FAKE_KEY, json.dumps(rep))


class TestProbeParsing(unittest.TestCase):
    def line(self, kind, obj):
        return f"WXL1 {kind} " + base64.b64encode(zlib.compress(json.dumps(obj).encode())).decode()

    def test_parse_wxl1(self):
        data = ("noise\n" + self.line("end", {"ok": True, "probe": {"contacts": 3}}) + "\nWXL1 bad !!!\n").encode()
        self.assertEqual(p.parse_wxl1(data), [("end", {"ok": True, "probe": {"contacts": 3}})])

    def test_probe_returns_probe_or_error(self):
        def fake(out, rc=0):
            return mock.patch.object(p.subprocess, "run", return_value=mock.Mock(stdout=out.encode(), stderr=b"", returncode=rc))
        with fake(self.line("end", {"probe": {"contacts": 7, "weixin_running": True}})):
            self.assertEqual(p.probe("d", "py")["contacts"], 7)
        with fake(self.line("error", {"error": "读不了联系人"}), rc=1):
            self.assertEqual(p.probe("d", "py"), {"error": "读不了联系人"})
        with fake("", rc=1):
            self.assertIn("没拿到探测结果", p.probe("d", "py")["error"])

    def test_probe_runs_exporter_in_probe_mode_with_src_env(self):
        with mock.patch.object(p.subprocess, "run", return_value=mock.Mock(stdout=b"", stderr=b"", returncode=0)) as run:
            p.probe("D:\\run", "py.exe")
        argv, kw = run.call_args[0][0], run.call_args[1]
        self.assertEqual(argv, ["py.exe", str(p.EXPORTER)])
        self.assertEqual(kw["env"]["WXL_SRC"], "D:\\run")
        self.assertEqual(json.loads(kw["env"]["WXL_ARGS"]), {"mode": "probe"})


class TestHelpers(Tmp):
    def test_default_dir_uses_localappdata(self):
        self.assertEqual(p.default_dir({"LOCALAPPDATA": r"C:\Users\a\AppData\Local"}), r"C:\Users\a\AppData\Local\DailyPilot\wechat-decrypt")

    def test_venv_python_by_style(self):
        self.assertEqual(p.venv_python(r"C:\x\y"), r"C:\x\y\.venv\Scripts\python.exe")

    def test_copy_upstream_copies_three_files_and_is_idempotent(self):
        dst = self.tmp / "run"
        self.assertEqual(sorted(p.copy_upstream(str(dst))), sorted(p.NEEDED_FILES))
        self.assertEqual(p.copy_upstream(str(dst)), [])
        for fn in p.NEEDED_FILES:
            self.assertEqual((dst / fn).read_bytes(), (p.UPSTREAM / fn).read_bytes())
        self.assertEqual(sorted(x.name for x in dst.iterdir()), sorted(p.NEEDED_FILES))   # 只多不了别的：没有 main.py、monitor 等常驻服务

    def test_copy_upstream_tells_what_to_copy_when_missing(self):
        with self.assertRaises(FileNotFoundError) as cm:
            p.copy_upstream(str(self.tmp / "run"), src=self.tmp / "none")
        self.assertIn("third_party", str(cm.exception))

    def test_snippets(self):
        loc = json.loads(p.config_snippet(p.default_dir(), remote=False))
        self.assertEqual(loc, {"wechat": {"mode": "local"}})
        rem = json.loads(p.config_snippet(r"D:\wx", remote=True))
        self.assertEqual((rem["wechat"]["mode"], rem["wechat"]["decrypt_dir"]), ("remote", r"D:\wx"))
        self.assertIn("host", rem["wechat"]["remote"])

    def test_requirements_are_the_three_packages(self):
        names = [l.split(">")[0].split("<")[0].strip().lower() for l in p.REQUIREMENTS.read_text(encoding="utf-8").splitlines() if l.strip() and not l.startswith("#")]
        self.assertEqual(sorted(names), ["pycryptodome", "silk-python", "zstandard"])


class TestMain(Tmp):
    def patched(self, **over):
        defaults = dict(ensure_venv=lambda dst, idx=None, req=None: os.path.join(dst, "py"), check_imports=lambda py: [],
                        weixin_running=lambda: True, is_admin=lambda: False, probe=lambda dst, py, exporter=None: {"contacts": 5, "sessions": 4, "message_dbs": 1, "weixin_running": True})
        defaults.update(over)
        stack = contextlib.ExitStack()
        for k, v in defaults.items():
            stack.enter_context(mock.patch.object(p, k, v))
        return stack

    def scan_ok(self, db):
        def scan(dst, py):
            keys = {"contact/contact.db": FAKE_KEY, "session/session.db": FAKE_KEY, "message/message_0.db": FAKE_KEY}
            Path(dst, "all_keys.json").write_text(json.dumps(keys), encoding="utf-8")
            return 0
        return scan

    def test_refuses_off_windows(self):
        with mock.patch.object(p, "is_windows", return_value=False):      # 在 Windows 上跑测试时也模拟「不是 Windows」
            rc, out = run_main([])
        self.assertEqual(rc, 2)
        self.assertIn("不是 Windows", out)

    def test_happy_path(self):
        db = tree(self.tmp / "wx")
        run = self.tmp / "run"
        with self.patched(run_key_scan=self.scan_ok(db)):
            rc, out = run_main(["--allow-non-windows", "--dir", str(run), "--db-dir", str(db), "--remote"])
        self.assertEqual(rc, 0, out)
        self.assertIn("自检通过", out)
        self.assertIn('"mode": "remote"', out)
        self.assertNotIn(FAKE_KEY, out)
        self.assertTrue((run / "config.json").is_file() and (run / "all_keys.json").is_file())
        self.assertEqual(sorted(x for x in os.listdir(run) if x in p.NEEDED_FILES), sorted(p.NEEDED_FILES))

    def test_second_run_does_not_rescan_keys(self):
        db = tree(self.tmp / "wx")
        run = self.tmp / "run"
        scan = mock.Mock(side_effect=self.scan_ok(db))
        with self.patched(run_key_scan=scan):
            run_main(["--allow-non-windows", "--dir", str(run), "--db-dir", str(db)])
            rc, out = run_main(["--allow-non-windows", "--dir", str(run), "--db-dir", str(db)])
            self.assertEqual((rc, scan.call_count), (0, 1))
            self.assertIn("不重取", out)
            run_main(["--allow-non-windows", "--dir", str(run), "--db-dir", str(db), "--force-keys"])
            self.assertEqual(scan.call_count, 2)

    def test_weixin_not_running_stops_before_scan(self):
        db = tree(self.tmp / "wx")
        scan = mock.Mock(return_value=0)
        with self.patched(run_key_scan=scan, weixin_running=lambda: False):
            rc, out = run_main(["--allow-non-windows", "--dir", str(self.tmp / "run"), "--db-dir", str(db)])
        self.assertEqual((rc, scan.call_count), (2, 0))
        self.assertIn("没在运行", out)

    def test_blocked_scan_asks_for_admin_window(self):
        db = tree(self.tmp / "wx")
        with self.patched(run_key_scan=lambda dst, py: 1, is_admin=lambda: False):
            rc, out = run_main(["--allow-non-windows", "--dir", str(self.tmp / "run"), "--db-dir", str(db)])
        self.assertEqual(rc, 3)
        self.assertIn("以管理员身份运行", out)
        self.assertIn("--force-keys", out)

    def test_incomplete_keys_as_admin_does_not_ask_again(self):
        db = tree(self.tmp / "wx", message_dbs=("message_0.db", "message_1.db"))

        def scan(dst, py):
            Path(dst, "all_keys.json").write_text(json.dumps({"contact/contact.db": FAKE_KEY, "session/session.db": FAKE_KEY, "message/message_0.db": FAKE_KEY}), encoding="utf-8")
            return 0
        with self.patched(run_key_scan=scan, is_admin=lambda: True):
            rc, out = run_main(["--allow-non-windows", "--dir", str(self.tmp / "run"), "--db-dir", str(db)])
        self.assertEqual(rc, 3)
        self.assertIn("message_1.db", out)
        self.assertNotIn("右键 PowerShell", out)

    def test_probe_failure_is_exit_3(self):
        db = tree(self.tmp / "wx")
        with self.patched(run_key_scan=self.scan_ok(db), probe=lambda dst, py, exporter=None: {"error": "联系人表读不出来"}):
            rc, out = run_main(["--allow-non-windows", "--dir", str(self.tmp / "run"), "--db-dir", str(db)])
        self.assertEqual(rc, 3)
        self.assertIn("联系人表读不出来", out)

    def test_several_accounts_must_be_chosen(self):
        home = self.tmp / "home"
        tree(home / "Documents", "wxid_a")
        tree(home / "Documents", "wxid_b")
        with self.patched(), mock.patch.dict(os.environ, {"APPDATA": "", "HOME": str(home), "USERPROFILE": str(home)}):
            rc, out = run_main(["--allow-non-windows", "--dir", str(self.tmp / "run")])
        self.assertEqual(rc, 2)
        self.assertIn("--db-dir", out)
        self.assertIn("wxid_a", out)

    def test_no_account_found(self):
        home = self.tmp / "home"
        home.mkdir()
        with self.patched(), mock.patch.dict(os.environ, {"APPDATA": "", "HOME": str(home), "USERPROFILE": str(home)}):
            rc, out = run_main(["--allow-non-windows", "--dir", str(self.tmp / "run")])
        self.assertEqual(rc, 2)
        self.assertIn("找不到微信的数据目录", out)

    def test_missing_imports_stop_with_hint(self):
        db = tree(self.tmp / "wx")
        with self.patched(check_imports=lambda py: ["pysilk"]):
            rc, out = run_main(["--allow-non-windows", "--dir", str(self.tmp / "run"), "--db-dir", str(db)])
        self.assertEqual(rc, 2)
        self.assertIn("Visual C++", out)

    def test_check_mode_changes_nothing(self):
        run = self.tmp / "run"
        with mock.patch.object(p.subprocess, "run", side_effect=AssertionError("--check 不起进程")):
            rc, out = run_main(["--allow-non-windows", "--check", "--dir", str(run)])
        self.assertEqual(rc, 3)
        self.assertIn("[红]", out)
        self.assertFalse(run.exists())


class TestSourceHygiene(unittest.TestCase):
    def test_no_invalid_escapes(self):
        import warnings
        for f in (LINE / "windows" / "prepare.py", *LINE.glob("*.py")):
            with warnings.catch_warnings():
                warnings.simplefilter("error")
                compile(f.read_text(encoding="utf-8"), str(f), "exec")


if __name__ == "__main__":
    unittest.main()
