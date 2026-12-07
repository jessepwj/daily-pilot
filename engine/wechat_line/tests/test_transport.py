# -*- coding: utf-8 -*-
"""命令拼装（桩）：local 模式（直接起 venv 的 python）和 remote 模式（ssh + PowerShell 启动脚本）。
subprocess.run 换成桩，不起任何进程、不连任何机器。"""
from __future__ import annotations

import base64
import json
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from common import FAKE_EXPORT, Isolated

import fetch_stream  # noqa: E402
import remote_py as rp  # noqa: E402

WIN_DIR = r"C:\Users\linzhi\AppData\Local\DailyPilot\wechat-decrypt"
WIN_PY = WIN_DIR + r"\.venv\Scripts\python.exe"
REMOTE = {"mode": "remote", "decrypt_dir": WIN_DIR, "remote.host": "pc.example.invalid", "remote.user": "linzhi"}
ARGS = {"mode": "export", "start": 1, "end": 2, "voice": True, "self_ids": ["wxid_linzhi"], "note": "中文参数"}


def decode_boot(cmd: str) -> str:
    """还原 -EncodedCommand 里的 PowerShell 启动脚本（UTF-16LE 的 base64）。"""
    b64 = cmd.rsplit("-EncodedCommand ", 1)[1].strip()
    return base64.b64decode(b64).decode("utf-16le")


class Stub:
    """记下被调用的参数，返回预设的结果。"""

    def __init__(self, rc=0, out=b"", err=b""):
        self.calls, self.rc, self.out, self.err = [], rc, out, err

    def __call__(self, argv, **kw):
        self.calls.append((argv, kw))
        return subprocess.CompletedProcess(argv, self.rc, self.out, self.err)


class TestRemoteBuild(unittest.TestCase):
    def test_argv_shape(self):
        with Isolated(**REMOTE):
            b = rp.build_remote(FAKE_EXPORT, ARGS)
        argv = b["argv"]
        self.assertEqual(argv[0], "ssh")
        self.assertEqual(argv[-2], "pc.example.invalid")
        self.assertEqual(argv[argv.index("-l") + 1], "linzhi")
        self.assertIn("BatchMode=yes", argv)
        self.assertIn("ConnectTimeout=8", argv)
        self.assertNotIn("-p", argv)
        self.assertNotIn("-i", argv)
        self.assertTrue(argv[-1].startswith("powershell.exe -NoLogo -NoProfile -NonInteractive"))
        self.assertIn("-ExecutionPolicy Bypass -EncodedCommand ", argv[-1])

    def test_boot_script_carries_paths_and_args(self):
        with Isolated(**REMOTE):
            b = rp.build_remote(FAKE_EXPORT, ARGS)
        boot = decode_boot(b["argv"][-1])
        self.assertIn(f"$env:WXL_SRC='{WIN_DIR}'", boot)
        self.assertIn(f"$py='{WIN_PY}'", boot)                      # 缺省的 python = <目录>\.venv\Scripts\python.exe
        b64 = boot.split("FromBase64String('", 1)[1].split("'", 1)[0]
        self.assertEqual(json.loads(base64.b64decode(b64).decode("utf-8")), ARGS)   # 参数（含中文）原样过去

    def test_script_goes_through_stdin_not_argv(self):
        with Isolated(**REMOTE):
            b = rp.build_remote(FAKE_EXPORT, ARGS)
        self.assertEqual(base64.b64decode(b["input"]), Path(FAKE_EXPORT).read_bytes())
        self.assertNotIn(b"WXL1", b"".join(a.encode() for a in b["argv"]))

    def test_optional_port_key_and_ssh_path(self):
        with Isolated(**REMOTE, **{"remote.port": 2222, "remote.key": "~/.ssh/rizhi_ed25519", "remote.ssh": "/usr/local/bin/ssh"}):
            argv = rp.build_remote(FAKE_EXPORT, ARGS)["argv"]
        self.assertEqual(argv[0], "/usr/local/bin/ssh")
        self.assertEqual(argv[argv.index("-p") + 1], "2222")
        self.assertTrue(argv[argv.index("-i") + 1].endswith("/.ssh/rizhi_ed25519"))
        self.assertFalse(argv[argv.index("-i") + 1].startswith("~"))        # 不能是没展开的 ~/…（路径中间可以有 ~：Windows 的短路径 RUNNER~1）

    def test_user_may_be_left_to_ssh_config(self):
        with Isolated(mode="remote", decrypt_dir=WIN_DIR, **{"remote.host": "winpc"}):
            argv = rp.build_remote(FAKE_EXPORT, {})["argv"]
        self.assertNotIn("-l", argv)
        self.assertEqual(argv[-2], "winpc")

    def test_single_quote_in_paths_is_escaped_for_powershell(self):
        with Isolated(**REMOTE):
            b = rp.build_remote(FAKE_EXPORT, {}, src=r"C:\Users\o'neil\w", py=r"C:\Users\o'neil\w\py.exe")
        boot = decode_boot(b["argv"][-1])
        self.assertIn(r"$env:WXL_SRC='C:\Users\o''neil\w'", boot)
        self.assertIn(r"$py='C:\Users\o''neil\w\py.exe'", boot)

    def test_bad_hosts_are_refused(self):
        for host, user in (("", "u"), ("-oProxyCommand=x", "u"), ("a b", "u"), ("pc", "-x"), ("pc", "a b")):
            with Isolated(mode="remote", decrypt_dir=WIN_DIR, **{"remote.host": host, "remote.user": user}):
                with self.assertRaises(rp.TransportError, msg=(host, user)):
                    rp.build_remote(FAKE_EXPORT, {})

    def test_missing_decrypt_dir_is_reported(self):
        with Isolated(mode="remote", **{"remote.host": "pc"}):
            with self.assertRaises(rp.TransportError) as cm:
                rp.build_remote(FAKE_EXPORT, {})
            self.assertIn("decrypt_dir", str(cm.exception))


class TestLocalBuild(unittest.TestCase):
    def test_argv_env_cwd(self):
        with Isolated(mode="local", decrypt_dir="{src}", python="/venv/bin/python") as e:
            b = rp.build_local(FAKE_EXPORT, ARGS)
            self.assertEqual(b["argv"], ["/venv/bin/python", str(FAKE_EXPORT)])
            self.assertEqual(b["env"]["WXL_SRC"], str(e.src))
            self.assertEqual(json.loads(b["env"]["WXL_ARGS"]), ARGS)
            self.assertEqual((b["env"]["PYTHONUTF8"], b["env"]["PYTHONIOENCODING"]), ("1", "utf-8"))
            self.assertEqual(b["cwd"], str(e.src))                  # 目录存在才当工作目录

    def test_missing_dir_means_no_cwd(self):
        with Isolated(mode="local", decrypt_dir="/no/such/dir", python="py"):
            self.assertIsNone(rp.build_local(FAKE_EXPORT, {})["cwd"])

    def test_defaults_come_from_localappdata(self):
        with Isolated(mode="local", env={"LOCALAPPDATA": r"C:\Users\linzhi\AppData\Local"}):
            self.assertEqual(rp.wc.decrypt_dir(), r"C:\Users\linzhi\AppData\Local\DailyPilot\wechat-decrypt")
            self.assertEqual(rp.wc.python_exe(), r"C:\Users\linzhi\AppData\Local\DailyPilot\wechat-decrypt\.venv\Scripts\python.exe")


class TestRunRemote(unittest.TestCase):
    def test_local_uses_run_without_stdin(self):
        stub = Stub(out=b"WXL1 x y\n")
        with Isolated(mode="local", decrypt_dir="{src}", python="/venv/bin/python"), mock.patch.object(rp, "_run", stub):
            rc, out, err = rp.run_remote(FAKE_EXPORT, ARGS, timeout=77)
        argv, kw = stub.calls[0]
        self.assertEqual((rc, out, err), (0, b"WXL1 x y\n", b""))
        self.assertEqual(argv[0], "/venv/bin/python")
        self.assertEqual(kw["timeout"], 77)
        self.assertNotIn("input", kw)
        self.assertIn("WXL_ARGS", kw["env"])

    def test_remote_sends_script_on_stdin(self):
        stub = Stub()
        with Isolated(**REMOTE), mock.patch.object(rp, "_run", stub):
            rp.run_remote(FAKE_EXPORT, ARGS, timeout=5)
        argv, kw = stub.calls[0]
        self.assertEqual(argv[0], "ssh")
        self.assertEqual(base64.b64decode(kw["input"]), Path(FAKE_EXPORT).read_bytes())
        self.assertEqual(kw["timeout"], 5)

    def test_disabled_refuses(self):
        with Isolated(), self.assertRaises(rp.TransportError):
            rp.run_remote(FAKE_EXPORT, {})

    def test_describe_does_not_leak_script_body(self):
        with Isolated(**REMOTE):
            d = rp.describe(FAKE_EXPORT, ARGS)
        self.assertEqual(d["mode"], "remote")
        self.assertIn("<启动脚本", d["argv"][-1])
        self.assertNotIn("EncodedCommand ", d["argv"][-1].split("…")[0])
        with Isolated(mode="local", decrypt_dir="{src}", python="py") as e:
            d = rp.describe(FAKE_EXPORT, ARGS)
            self.assertEqual((d["mode"], d["cwd"]), ("local", str(e.src)))
            self.assertEqual(d["env"]["WXL_ARGS"], ARGS)


class TestFetchStreamFailures(unittest.TestCase):
    """起不来、超时都不往上抛：当作这一次没拿到，调用方重试并写覆盖说明。"""

    def test_timeout_is_rc_124(self):
        def boom(argv, **kw):
            raise subprocess.TimeoutExpired(argv, kw.get("timeout", 1))
        with Isolated(mode="local", decrypt_dir="{src}", python="py"), mock.patch.object(rp, "_run", boom):
            r = fetch_stream.run({"mode": "export"}, timeout=3)
        self.assertEqual((r["rc"], r["records"]), (124, []))
        self.assertIn("超时", r["ssh_err"])

    def test_missing_binary_is_rc_127(self):
        def boom(argv, **kw):
            raise FileNotFoundError(2, "No such file", argv[0])
        with Isolated(**REMOTE), mock.patch.object(rp, "_run", boom):
            r = fetch_stream.run({"mode": "export"})
        self.assertEqual(r["rc"], 127)
        self.assertIn("没能起导出", r["ssh_err"])

    def test_not_configured_is_rc_127(self):
        with Isolated():
            r = fetch_stream.run({"mode": "export"})
        self.assertEqual(r["rc"], 127)
        self.assertIn("没装", r["ssh_err"])

    def test_ssh_noise_goes_to_ssh_err_and_progress_to_stderr(self):
        err = "Warning: Permanently added 'x'\n[1.0s] 读库\n[2.0s] 完\n".encode()
        with Isolated(**REMOTE), mock.patch.object(rp, "_run", Stub(rc=255, err=err)):
            r = fetch_stream.run({"mode": "export"})
        self.assertEqual(r["rc"], 255)
        self.assertIn("Permanently added", r["ssh_err"])
        self.assertNotIn("读库", r["ssh_err"])
        self.assertIn("读库", r["stderr"])

    def test_parse_stream_skips_garbage(self):
        import base64 as b
        import zlib
        good = "WXL1 end " + b.b64encode(zlib.compress(json.dumps({"ok": True}).encode())).decode()
        recs, bad = fetch_stream.parse_stream(("noise\n" + good + "\nWXL1 chat !!!notbase64\n").encode())
        self.assertEqual(recs, [("end", {"ok": True})])
        self.assertEqual(bad, 1)


class TestRealSubprocessLocal(unittest.TestCase):
    """local 模式不用桩跑一次：真的起 python（测试替身脚本），验证环境变量和 stdout 解码这一段。"""

    def test_probe_roundtrip(self):
        with Isolated(mode="local", decrypt_dir="{src}", python=sys.executable), mock.patch.object(fetch_stream, "REMOTE_EXPORT", FAKE_EXPORT):
            r = fetch_stream.run({"mode": "probe"}, timeout=60)
        self.assertEqual(r["rc"], 0, r)
        self.assertEqual([k for k, _ in r["records"]], ["end"])
        self.assertTrue(r["records"][0][1]["probe"]["weixin_running"])


if __name__ == "__main__":
    unittest.main()
