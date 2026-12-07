"""portable 测试：文件锁（真的 fcntl / msvcrt 都测）、临时目录、原子写、pythonw 切换。
  cd scripts && python3 -m sched.test_portable
Windows 的 msvcrt 逻辑在任何系统上都用假的 msvcrt 测一遍；真 msvcrt 只在 Windows 的 CI 上跑。
"""
import errno
import os
import sys
import tempfile
import unittest

import portable
from .testkit import Tmp


class FakeMsvcrt:
    """假的 msvcrt：记录 locking 调用，并按「同一个字节同时只能被一个文件描述符锁」模拟冲突。"""
    LK_UNLCK, LK_LOCK, LK_NBLCK = 0, 1, 2

    def __init__(self):
        self.calls = []
        self.held = {}          # (path 无法取，用 fd 对应的 inode 代替)

    def locking(self, fd, mode, nbytes):
        pos = os.lseek(fd, 0, os.SEEK_CUR)
        st = os.fstat(fd)
        key = (st.st_dev, st.st_ino, pos)
        self.calls.append((mode, nbytes, pos))
        if mode == self.LK_UNLCK:
            if self.held.get(key) != fd:
                raise OSError(errno.EACCES, "没锁过")
            del self.held[key]
            return
        if key in self.held and self.held[key] != fd:
            raise OSError(errno.EACCES, "被占着")
        self.held[key] = fd


class FlockTest(unittest.TestCase):
    def setUp(self):
        self.t = Tmp().__enter__()
        self.addCleanup(self.t.__exit__)
        self.p = os.path.join(self.t.path, "x.lock")

    def _exercise(self, fc):
        f1 = open(self.p, "a+")
        f2 = open(self.p, "a+")
        self.addCleanup(f1.close)
        self.addCleanup(f2.close)
        fc.flock(f1, fc.LOCK_EX | fc.LOCK_NB)
        with self.assertRaises(OSError):                       # 同一个文件，第二个文件对象要被挡住
            fc.flock(f2, fc.LOCK_EX | fc.LOCK_NB)
        fc.flock(f1, fc.LOCK_UN)
        fc.flock(f2, fc.LOCK_EX | fc.LOCK_NB)                  # 放了以后第二个能拿到
        fc.flock(f2, fc.LOCK_UN)
        fc.flock(f2, fc.LOCK_UN)                               # 重复放锁不报错

    def test_real_fcntl_or_msvcrt(self):
        """真实平台：POSIX 是标准库 fcntl，Windows 是 msvcrt 实现。"""
        self._exercise(portable.fcntl)

    def test_win_shim_with_fake_msvcrt(self):
        fm = FakeMsvcrt()
        shim = portable.WinFlock(fm)
        self._exercise(shim)
        self.assertTrue(all(c[1] == 1 and c[2] == portable.WinFlock.OFFSET for c in fm.calls), "锁文件末尾很远处的 1 个字节，不挡别人读写内容")
        self.assertTrue(any(c[0] == fm.LK_NBLCK for c in fm.calls))

    def test_win_shim_nonblocking_error_is_blockingioerror(self):
        fm = FakeMsvcrt()
        shim = portable.WinFlock(fm)
        with open(self.p, "a+") as a, open(self.p, "a+") as b:
            shim.flock(a, shim.LOCK_EX | shim.LOCK_NB)
            with self.assertRaises(BlockingIOError):
                shim.flock(b, shim.LOCK_EX | shim.LOCK_NB)

    def test_win_shim_accepts_fd_and_keeps_position(self):
        fm = FakeMsvcrt()
        shim = portable.WinFlock(fm)
        fd = os.open(self.p, os.O_CREAT | os.O_RDWR)
        try:
            os.write(fd, b"hello")
            shim.flock(fd, shim.LOCK_EX)
            self.assertEqual(os.lseek(fd, 0, os.SEEK_CUR), 5, "加锁不能挪动文件读写位置")
            shim.flock(fd, shim.LOCK_UN)
            self.assertEqual(os.lseek(fd, 0, os.SEEK_CUR), 5)
        finally:
            os.close(fd)

    def test_win_shim_blocking_waits_until_released(self):
        import threading
        import time
        fm = FakeMsvcrt()
        shim = portable.WinFlock(fm)
        a = open(self.p, "a+")
        b = open(self.p, "a+")
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        shim.flock(a, shim.LOCK_EX | shim.LOCK_NB)
        threading.Timer(0.3, lambda: shim.flock(a, shim.LOCK_UN)).start()
        t0 = time.time()
        shim.flock(b, shim.LOCK_EX)                           # 阻塞版：等 a 放了才拿到
        self.assertGreaterEqual(time.time() - t0, 0.2)

    def test_lock_file_and_locked(self):
        f = portable.lock_file(self.p, write_pid=True)
        self.assertIsNotNone(f)
        self.assertIsNone(portable.lock_file(self.p), "别人占着返回 None")
        with portable.locked(self.p) as got:
            self.assertFalse(got)
        f.close()
        with portable.locked(self.p) as got:
            self.assertTrue(got)
        with portable.locked(self.p) as got:                  # 上一个块结束已经放了
            self.assertTrue(got)

    def test_lock_file_block_with_timeout(self):
        f = portable.lock_file(self.p)
        self.addCleanup(f.close)
        self.assertIsNone(portable.lock_file(self.p, block=True, timeout=0.5))


class MiscTest(unittest.TestCase):
    def setUp(self):
        self.t = Tmp().__enter__()
        self.addCleanup(self.t.__exit__)

    def test_tmp_and_platform(self):
        self.assertEqual(portable.tmpdir(), tempfile.gettempdir())
        self.assertEqual(portable.tmp_path("a", "b.png"), os.path.join(tempfile.gettempdir(), "a", "b.png"))
        self.assertIn(portable.platform_name(), ("macos", "windows", "linux"))
        self.assertTrue(portable.user_id())

    def test_home_dir_prefers_HOME(self):
        self.assertEqual(portable.home_dir({"HOME": "/x/y/", "USERPROFILE": "C:\\u"}), "/x/y")
        self.assertEqual(portable.home_dir({"USERPROFILE": "C:\\u"}), "C:\\u")

    def test_atomic_write(self):
        p = os.path.join(self.t.path, "d", "f.txt")
        portable.atomic_write(p, "第一版")
        portable.atomic_write(p, "第二版", mode=0o600)
        with open(p, encoding="utf-8") as f:
            self.assertEqual(f.read(), "第二版")
        self.assertEqual(os.listdir(os.path.dirname(p)), ["f.txt"], "不留临时文件")
        if os.name != "nt":
            self.assertEqual(os.stat(p).st_mode & 0o777, 0o600)

    def test_replace_retries_on_windows_when_file_is_briefly_held(self):
        """杀毒软件暂时占着刚写完的文件时，Windows 上改名会 PermissionError；等一下再试就好。别的系统不吞这个错。"""
        src, dst = os.path.join(self.t.path, "a.tmp"), os.path.join(self.t.path, "a.db")
        with open(src, "w", encoding="utf-8") as f:
            f.write("x")
        real_replace, real_win, calls = os.replace, portable.IS_WINDOWS, []

        def flaky(a, b):
            calls.append(1)
            if len(calls) < 3:
                raise PermissionError(5, "Access is denied")
            return real_replace(a, b)
        try:
            os.replace, portable.IS_WINDOWS = flaky, True
            portable.replace(src, dst, delay=0.001)
            self.assertEqual(len(calls), 3)
            self.assertTrue(os.path.exists(dst))
            calls.clear()
            os.replace = lambda a, b: (_ for _ in ()).throw(PermissionError(5, "always"))      # 一直占着：等满次数后原样抛
            with self.assertRaises(PermissionError):
                portable.replace(src, dst, tries=3, delay=0.001)
            portable.IS_WINDOWS = False
            n = []
            os.replace = lambda a, b: (n.append(1), (_ for _ in ()).throw(PermissionError(13, "mac")))[1]
            with self.assertRaises(PermissionError):
                portable.replace(src, dst, tries=5, delay=0.001)
            self.assertEqual(len(n), 1, "非 Windows 不重试")
        finally:
            os.replace, portable.IS_WINDOWS = real_replace, real_win

    def test_replace_copy_fallback_and_diagnostics_when_rename_stays_denied(self):
        src, dst = os.path.join(self.t.path, "b.tmp"), os.path.join(self.t.path, "b.db")
        with open(src, "w", encoding="utf-8") as f:
            f.write("库内容")
        real_replace, real_win = os.replace, portable.IS_WINDOWS
        try:
            os.replace, portable.IS_WINDOWS = (lambda a, b: (_ for _ in ()).throw(PermissionError(5, "Access is denied"))), True
            with self.assertRaises(PermissionError) as cm:               # 不给复制兜底：原样抛，并写清现场
                portable.replace(src, dst, tries=2, delay=0.001)
            self.assertIn("改名重试了 2 次", str(cm.exception))
            self.assertIn(src, str(cm.exception))
            portable.replace(src, dst, tries=2, delay=0.001, copy_fallback=True)     # 兜底：复制过去再删掉源文件
            with open(dst, encoding="utf-8") as f:
                self.assertEqual(f.read(), "库内容")
            self.assertFalse(os.path.exists(src))
        finally:
            os.replace, portable.IS_WINDOWS = real_replace, real_win

    def test_win_system_env_picks_only_system_variables_case_insensitively(self):
        env = {"PATH": "x", "SystemRoot": "C:\\Windows", "userprofile": "C:\\u", "HOME": "h", "APPDATA": "a", "ANTHROPIC_API_KEY": "k"}
        self.assertEqual(portable.win_system_env(env, force=True), {"SystemRoot": "C:\\Windows", "userprofile": "C:\\u", "APPDATA": "a"})
        if not portable.IS_WINDOWS:
            self.assertEqual(portable.win_system_env(env), {}, "不在 Windows 上不带")

    def test_console_and_windowless_python(self):
        d = self.t.path
        for n in ("python.exe", "pythonw.exe"):
            with open(os.path.join(d, n), "w"):
                pass
        self.assertEqual(portable.console_python(os.path.join(d, "pythonw.exe")), os.path.join(d, "python.exe"))
        self.assertEqual(portable.windowless_python(os.path.join(d, "python.exe")), os.path.join(d, "pythonw.exe"))
        self.assertEqual(portable.console_python(os.path.join(d, "python.exe")), os.path.join(d, "python.exe"))
        self.assertEqual(portable.windowless_python("/usr/bin/python3"), "/usr/bin/python3")

    def test_spawn_detached_runs_and_logs(self):
        log = os.path.join(self.t.path, "spawn.log")
        proc = portable.spawn_detached([sys.executable, "-c", "print('hi from child')"], log_path=log)
        proc.wait(timeout=30)
        with open(log, encoding="utf-8") as f:
            self.assertIn("hi from child", f.read())

    def test_kill_tree(self):
        kw = {} if portable.IS_WINDOWS else {"start_new_session": True}
        import subprocess
        p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], **kw)
        portable.kill_tree(p)
        p.wait(timeout=20)
        self.assertIsNotNone(p.poll())

    def test_children_die_with_me(self):
        """Windows：父进程被硬结束（任务计划程序的 /End 就是这样结束任务主进程的）后，放进作业对象的孙进程也结束，不留占着端口的孤儿。
        别的系统这个函数什么也不做、返回 False。"""
        if not portable.IS_WINDOWS:
            self.assertFalse(portable.children_die_with_me())
            return
        import subprocess
        import time
        pidfile = os.path.join(self.t.path, "child.pid")
        code = ("import sys, subprocess, time; sys.path.insert(0, sys.argv[1]); import portable; ok = portable.children_die_with_me(); "
                "c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
                "open(sys.argv[2] + '.tmp', 'w').write(f'{int(ok)} {c.pid}'); import os; os.replace(sys.argv[2] + '.tmp', sys.argv[2]); time.sleep(60)")
        parent = subprocess.Popen([sys.executable, "-c", code, os.path.dirname(os.path.dirname(os.path.abspath(__file__))), pidfile])
        pid = ""

        def alive(n):
            out = subprocess.run(["tasklist", "/FI", f"PID eq {n}", "/NH"], capture_output=True, text=True, errors="replace", **portable.no_window_kwargs()).stdout
            return str(n) in out
        try:
            for _ in range(200):
                if os.path.exists(pidfile):
                    break
                time.sleep(0.1)
            with open(pidfile) as f:
                ok, pid = f.read().split()
            if ok != "1":
                self.skipTest("系统不让建作业对象（外面已有一个不允许嵌套的作业）")
            self.assertTrue(alive(pid))
            parent.kill()
            parent.wait(timeout=20)
            for _ in range(100):
                if not alive(pid):
                    break
                time.sleep(0.1)
            self.assertFalse(alive(pid), "父进程被结束后，作业对象里的孙进程也要结束")
        finally:
            if parent.poll() is None:
                parent.kill()
            if pid and alive(pid):
                subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True, **portable.no_window_kwargs())

    def test_no_window_kwargs(self):
        kw = portable.no_window_kwargs()
        self.assertEqual(bool(kw), portable.IS_WINDOWS)


if __name__ == "__main__":
    unittest.main()
