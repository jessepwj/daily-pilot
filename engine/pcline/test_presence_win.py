"""Windows 采样器（presence_win.py）和相关逻辑的测试：在 Mac / Linux / Windows 上都能跑。
真正的 ctypes 调用换成假的（FakeApi 直接给读数；ShimDll 连 ctypes.WinDLL 一起换，用来走一遍 Win32Api 里的 ctypes 用法）。
真 Windows 上才能验的（读数真不真、计划任务怎么触发）见报告。
运行：python3 pcline/test_presence_win.py
"""
import testkit  # noqa: F401  必须最先 import

import ctypes
import json
import os
import unittest

import lib
import plat
import presence
import presence_day
import presence_win


class FakeApi:
    def __init__(self, idle=5.0, fg=None, desk="ok", console=True):
        self.idle, self.fg, self.desk, self.console_ = idle, fg, desk, console

    def idle_seconds(self):
        return self.idle

    def foreground(self):
        return self.fg

    def input_desktop(self):
        return self.desk

    def console(self):
        return self.console_


CHROME = {"exe": r"C:\Program Files\Google\Chrome\Application\Chrome.exe", "title": "项目周报 - Google Chrome"}


class SampleTest(unittest.TestCase):
    def test_active(self):
        r = presence_win.sample(FakeApi(idle=3.26, fg=CHROME), now=1_700_000_000.9)
        self.assertEqual(r, {"t": 1_700_000_000, "hid": 3.3, "ses": 3.3, "lock": 0, "con": 1, "plat": "win", "app": "chrome.exe", "name": "Chrome", "title": "项目周报 - Google Chrome"})

    def test_locked_has_no_app_and_no_title(self):
        r = presence_win.sample(FakeApi(idle=900, fg=CHROME, desk="locked"), now=1.0)
        self.assertEqual((r["lock"], r["app"], r["name"]), (1, "", ""))
        self.assertNotIn("title", r)

    def test_desktop_unknown_is_flagged_not_locked(self):
        r = presence_win.sample(FakeApi(desk="unknown", fg=CHROME), now=1.0)
        self.assertEqual((r["lock"], r.get("warn")), (0, "desktop_unknown"))

    def test_no_foreground_window(self):
        r = presence_win.sample(FakeApi(fg=None), now=1.0)
        self.assertEqual((r["app"], r["name"]), ("", ""))

    def test_title_off_and_skip_apps(self):
        self.assertNotIn("title", presence_win.sample(FakeApi(fg=CHROME), now=1.0, want_title=False))
        pw = {"exe": r"C:\Program Files\KeePass Password Safe 2\KeePass.exe", "title": "数据库.kdbx - KeePass"}
        r = presence_win.sample(FakeApi(fg=pw), now=1.0, skip_apps=["keepass"])
        self.assertEqual(r["app"], "keepass.exe")
        self.assertNotIn("title", r)

    def test_title_is_capped(self):
        r = presence_win.sample(FakeApi(fg={"exe": "C:/x/a.exe", "title": "长" * 500}), now=1.0)
        self.assertEqual(len(r["title"]), presence_win.SKIP_TITLE_CAP)

    def test_idle_unreadable_raises(self):
        with self.assertRaises(presence_win.SampleError):
            presence_win.sample(FakeApi(idle=None), now=1.0)

    def test_not_console(self):
        self.assertEqual(presence_win.sample(FakeApi(console=False, fg=CHROME), now=1.0)["con"], 0)

    def test_exe_name_variants(self):
        self.assertEqual(presence_win.exe_name(r"C:\Windows\System32\cmd.EXE"), "cmd.exe")
        self.assertEqual(presence_win.exe_name("C:/a/b/Code.exe"), "code.exe")
        self.assertEqual(presence_win.exe_name(""), "")

    def test_unknown_exe_gets_stem_as_name(self):
        r = presence_win.sample(FakeApi(fg={"exe": r"D:\tools\MyEditor.exe", "title": ""}), now=1.0)
        self.assertEqual((r["app"], r["name"]), ("myeditor.exe", "myeditor"))


class ShimDll:
    """假的 ctypes.WinDLL：每个函数都是 Python 实现，能接受 argtypes / restype 赋值，参数按 ctypes 的 byref / 缓冲区约定处理。"""

    def __init__(self, name, use_last_error=False):
        self.name = name
        self._fns = {}

    def __getattr__(self, fname):
        if fname.startswith("_"):
            raise AttributeError(fname)
        return self._fns.setdefault(fname, ShimFn(self, fname))


class ShimFn:
    STATE = {"tick": 1_000_000, "last_input": 1_000_000 - 4200, "pid": 4321, "title": "报告.docx - Word", "exe": r"C:\Program Files\Microsoft Office\root\Office16\WINWORD.EXE",
             "desk_ok": True, "last_error": 5, "my_sid": 1, "console_sid": 1, "remote": 0}

    def __init__(self, dll, name):
        self.argtypes = None
        self.restype = None
        self.name = name

    def __call__(self, *a):
        S = self.STATE
        n = self.name
        if n == "GetTickCount":
            return S["tick"]
        if n == "GetLastInputInfo":
            a[0]._obj.dwTime = S["last_input"]
            assert a[0]._obj.cbSize == ctypes.sizeof(a[0]._obj), "cbSize 没设"
            return 1
        if n == "GetForegroundWindow":
            return 0x1234
        if n == "GetWindowThreadProcessId":
            a[1]._obj.value = S["pid"]
            return 99
        if n == "OpenProcess":
            return 0x77 if a[2] == S["pid"] else None
        if n == "QueryFullProcessImageNameW":
            buf, size = a[2], a[3]._obj
            buf.value = S["exe"]
            size.value = len(S["exe"])
            return 1
        if n == "CloseHandle":
            return 1
        if n == "GetWindowTextLengthW":
            return len(S["title"])
        if n == "GetWindowTextW":
            a[1].value = S["title"]
            return len(S["title"])
        if n == "OpenInputDesktop":
            return 0x55 if S["desk_ok"] else None
        if n == "CloseDesktop":
            return 1
        if n == "GetSystemMetrics":
            return S["remote"]
        if n == "WTSGetActiveConsoleSessionId":
            return S["console_sid"]
        if n == "ProcessIdToSessionId":
            a[1]._obj.value = S["my_sid"]
            return 1
        if n == "GetCurrentProcessId":
            return 1
        raise AssertionError("没想到会调 " + n)


class Win32ApiShimTest(unittest.TestCase):
    """走一遍 Win32Api 里的 ctypes 用法（结构体、byref、缓冲区、GetLastError），读数是假的。"""

    def setUp(self):
        self._old = (getattr(ctypes, "WinDLL", None), getattr(ctypes, "get_last_error", None))
        ctypes.WinDLL = ShimDll
        ctypes.get_last_error = lambda: ShimFn.STATE["last_error"]
        ShimFn.STATE.update(desk_ok=True, my_sid=1, console_sid=1, remote=0, last_input=1_000_000 - 4200, tick=1_000_000)
        self.api = presence_win.Win32Api()

    def tearDown(self):
        for name, old in zip(("WinDLL", "get_last_error"), self._old):
            if old is None:
                delattr(ctypes, name)
            else:
                setattr(ctypes, name, old)

    def test_idle_seconds(self):
        self.assertAlmostEqual(self.api.idle_seconds(), 4.2)

    def test_idle_tick_wraparound(self):
        ShimFn.STATE.update(tick=100, last_input=0xFFFFFF00)       # GetTickCount 回绕后
        self.assertAlmostEqual(self.api.idle_seconds(), (100 + 0x100) / 1000.0)

    def test_foreground(self):
        fg = self.api.foreground()
        self.assertTrue(fg["exe"].endswith("WINWORD.EXE"))
        self.assertEqual(fg["title"], "报告.docx - Word")

    def test_input_desktop_states(self):
        self.assertEqual(self.api.input_desktop(), "ok")
        ShimFn.STATE["desk_ok"] = False
        self.assertEqual(self.api.input_desktop(), "locked")          # 拒绝访问
        ShimFn.STATE["last_error"] = 87
        self.assertEqual(self.api.input_desktop(), "unknown")

    def test_console(self):
        self.assertTrue(self.api.console())
        ShimFn.STATE.update(console_sid=2)
        self.assertFalse(self.api.console())
        ShimFn.STATE["remote"] = 1                                     # 远程桌面里的会话：活动的就算
        self.assertTrue(self.api.console())

    def test_full_sample_through_shim(self):
        r = presence_win.sample(self.api, now=5.0)
        self.assertEqual((r["app"], r["name"], r["hid"], r["lock"]), ("winword.exe", "Word", 4.2, 0))


class LoopTest(unittest.TestCase):
    def setUp(self):
        self.old_factory = presence_win.API_FACTORY
        presence_win.API_FACTORY = lambda: FakeApi(idle=2.0, fg=CHROME)
        self.d = testkit.fresh_dir("loop")
        self.patch = testkit.patched(lib, STATE=self.d)
        self.patch.__enter__()
        self.patch2 = testkit.patched(presence, OUT=os.path.join(self.d, "presence"))
        self.patch2.__enter__()

    def tearDown(self):
        self.patch2.__exit__(None, None, None)
        self.patch.__exit__(None, None, None)
        presence_win.API_FACTORY = self.old_factory

    def rows(self):
        out = []
        for f in os.listdir(presence.OUT):
            with open(os.path.join(presence.OUT, f), encoding="utf-8") as fh:
                out += [json.loads(x) for x in fh]
        return out

    def test_loop_samples_each_minute_and_aligns_to_the_minute(self):
        sleeps, clock = [], iter([100.0, 160.0, 220.0, 280.0])
        with testkit.platform("win"):
            presence.loop(max_samples=3, sleep=sleeps.append, clock=lambda: next(clock))
        self.assertEqual(len(self.rows()), 3)
        self.assertEqual(sleeps, [20.0, 20.0, 20.0])          # 100 → 下一个整分钟 120 ；160 → 180 ；220 → 240
        self.assertTrue(all(r["plat"] == "win" and r["title"] for r in self.rows()))

    def test_loop_survives_a_failing_sample(self):
        calls = {"n": 0}

        class Flaky(FakeApi):
            def idle_seconds(self):
                calls["n"] += 1
                return None if calls["n"] == 2 else 1.0
        presence_win.API_FACTORY = lambda: Flaky(fg=CHROME)
        with testkit.platform("win"):
            presence.loop(max_samples=3, sleep=lambda s: None, clock=lambda: 0.0)
        self.assertEqual(len(self.rows()), 2)                  # 出错那分钟没有行，不是「不在」
        with open(os.path.join(lib.STATE, "presence.err"), encoding="utf-8") as fh:
            self.assertIn("GetLastInputInfo", fh.read())

    def test_second_loop_exits_when_one_is_running(self):
        held = plat.try_lock(os.path.join(lib.STATE, "presence.lock"))
        try:
            with testkit.platform("win"):
                self.assertEqual(presence.loop(max_samples=2, sleep=lambda s: None), 0)
            self.assertFalse(os.path.exists(presence.OUT) and os.listdir(presence.OUT))
        finally:
            plat.unlock(held)

    def test_lock_released_after_loop(self):
        with testkit.platform("win"):
            presence.loop(max_samples=1, sleep=lambda s: None, clock=lambda: 0.0)
        again = plat.try_lock(os.path.join(lib.STATE, "presence.lock"))
        self.assertIsNotNone(again)
        plat.unlock(again)

    def test_once_writes_one_row(self):
        with testkit.platform("win"):
            self.assertEqual(presence.once(), 0)
        self.assertEqual(len(self.rows()), 1)

    def test_linux_has_no_sampler(self):
        with testkit.platform("linux"):
            self.assertEqual(presence.once(), 3)


class DayLogicTest(unittest.TestCase):
    """采样 → 块 / 前台软件 / 锁屏时段：Windows 形状的采样（hid == ses、exe 名、带标题）。"""

    def rows(self):
        return testkit.presence_rows("win", "09:00", 60, lock=(30, 40))

    def test_state_never_ai_ctrl_on_windows(self):
        self.assertNotIn("ai_ctrl", {presence_day.state_of(r) for r in self.rows()})

    def test_lock_spans(self):
        s, e = testkit.at("00:00"), testkit.at("23:59")
        spans = presence_day.lock_spans(self.rows(), s, e)
        self.assertEqual(len(spans), 1)
        self.assertEqual((spans[0]["s"], spans[0]["e"]), (testkit.at("09:30"), testkit.at("09:40")))

    def test_blocks_break_at_lock(self):
        s, e = testkit.at("00:00"), testkit.at("23:59")
        blocks, gaps = presence_day.presence_blocks(self.rows(), s, e)
        self.assertEqual(len(blocks), 2)
        self.assertEqual(gaps, [])
        self.assertIn("Chrome", blocks[0]["apps"])

    def test_usage_from_samples_keeps_titles_and_skips_locked(self):
        s, e = testkit.at("00:00"), testkit.at("23:59")
        use = presence_day.usage_from_samples(self.rows(), s, e)
        names = {u["name"] for u in use}
        self.assertEqual(names, {"Chrome", "VS Code"})
        self.assertTrue(all(u["titles"] for u in use))
        locked = [u for u in use if u["s"] >= testkit.at("09:30") and u["e"] <= testkit.at("09:40")]
        self.assertEqual(locked, [])

    def test_extra_app_names_from_config(self):
        presence_day._EXTRA = None
        with testkit.pc_config(app_names=["notepad++.exe=Notepad++", "com.foo.Bar=酒吧"]):
            self.assertEqual(presence_day.app_name("Notepad++.exe"), "Notepad++")
            self.assertEqual(presence_day.app_name("com.foo.Bar"), "酒吧")
        presence_day._EXTRA = None


if __name__ == "__main__":
    try:
        unittest.main(verbosity=1, warnings="ignore")
    finally:
        testkit.cleanup()
