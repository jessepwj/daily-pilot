"""电脑线·在不在电脑前（Windows 版采样）：一次采样 = 一行，字段和 macOS 版 presence.py 一致，多两个：
  title  前台窗口标题（pc.presence.window_title 关了或软件在 pc.presence.title_skip_apps 里就不记）
  plat   固定 "win"
全部用标准库 ctypes 调 user32 / kernel32，不需要管理员权限，不装第三方包，不截屏：
  hid / ses  GetLastInputInfo 的闲置秒数。Windows 只有这一个（会话层）读数，所以 hid == ses，AI / 远程桌面的合成输入也会让它归零，
             分不出「软件在替人操作」（presence_day.state_of 里 ai_ctrl 在 Windows 上不会出现，覆盖说明里写明）
  lock       屏幕锁定：OpenInputDesktop 打不开（拒绝访问）= 当前输入桌面是安全桌面（锁屏、登录、UAC）。不要求管理员权限
  con        本会话是不是控制台会话（快速切换用户、断开远程时为 0）
  app/name   前台窗口所属进程的 exe 名（小写，如 chrome.exe）和显示名；锁屏时为空
没有 dsl（显示器休眠）：Windows 没有不开窗口就能取的读数。

调用都包在 Win32Api 里，测试时换成假的（见 test_presence_win.py）；真正的 ctypes 只在 Windows 上才会被碰到。
计划任务必须以「只在用户登录时运行」的方式跑：会话 0（不管用户是否登录都运行）没有交互桌面，什么都读不到。
"""
import os
import time

SKIP_TITLE_CAP = 160


class SampleError(Exception):
    """这一分钟采不到（不写这一行，不要当成「不在」）。"""


class Win32Api:
    """ctypes 薄封装。构造时才加载 DLL，所以 import 本模块在别的系统上也安全。"""

    DESKTOP_SWITCHDESKTOP = 0x0100
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    ERROR_ACCESS_DENIED = 5
    SM_REMOTESESSION = 0x1000

    def __init__(self):
        import ctypes
        from ctypes import wintypes
        self.ct, self.wt = ctypes, wintypes

        class LASTINPUTINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]
        self.LASTINPUTINFO = LASTINPUTINFO
        u = self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        k = self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        u.GetLastInputInfo.argtypes = [ctypes.POINTER(LASTINPUTINFO)]
        u.GetLastInputInfo.restype = wintypes.BOOL
        k.GetTickCount.restype = wintypes.DWORD
        u.GetForegroundWindow.restype = wintypes.HWND
        u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        u.GetWindowThreadProcessId.restype = wintypes.DWORD
        u.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        u.GetWindowTextLengthW.restype = ctypes.c_int
        u.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        u.GetWindowTextW.restype = ctypes.c_int
        k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k.OpenProcess.restype = wintypes.HANDLE
        k.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
        k.QueryFullProcessImageNameW.restype = wintypes.BOOL
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        k.CloseHandle.restype = wintypes.BOOL
        u.OpenInputDesktop.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        u.OpenInputDesktop.restype = wintypes.HANDLE
        u.CloseDesktop.argtypes = [wintypes.HANDLE]
        u.CloseDesktop.restype = wintypes.BOOL
        u.GetSystemMetrics.argtypes = [ctypes.c_int]
        u.GetSystemMetrics.restype = ctypes.c_int
        k.WTSGetActiveConsoleSessionId.restype = wintypes.DWORD
        k.ProcessIdToSessionId.argtypes = [wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
        k.ProcessIdToSessionId.restype = wintypes.BOOL
        k.GetCurrentProcessId.restype = wintypes.DWORD

    def idle_seconds(self):
        """距上一次键鼠输入多少秒（会话层）；读不到返回 None。dwTime 是 32 位毫秒计数，按模 2^32 相减。"""
        li = self.LASTINPUTINFO()
        li.cbSize = self.ct.sizeof(self.LASTINPUTINFO)
        if not self.user32.GetLastInputInfo(self.ct.byref(li)):
            return None
        return ((self.kernel32.GetTickCount() - li.dwTime) & 0xFFFFFFFF) / 1000.0

    def foreground(self):
        """前台窗口 → {"exe": 进程完整路径, "title": 窗口标题}；没有前台窗口（锁屏、桌面刚切换）返回 None。"""
        ct, wt = self.ct, self.wt
        hwnd = self.user32.GetForegroundWindow()
        if not hwnd:
            return None
        pid = wt.DWORD(0)
        self.user32.GetWindowThreadProcessId(hwnd, ct.byref(pid))
        exe = ""
        if pid.value:
            h = self.kernel32.OpenProcess(self.PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
            if h:
                try:
                    buf = ct.create_unicode_buffer(1024)
                    size = wt.DWORD(len(buf))
                    if self.kernel32.QueryFullProcessImageNameW(h, 0, buf, ct.byref(size)):
                        exe = buf.value
                finally:
                    self.kernel32.CloseHandle(h)
        n = self.user32.GetWindowTextLengthW(hwnd)
        title = ""
        if n > 0:
            tb = ct.create_unicode_buffer(n + 1)
            self.user32.GetWindowTextW(hwnd, tb, n + 1)
            title = tb.value
        return {"exe": exe, "title": title}

    def input_desktop(self):
        """输入桌面能不能打开：'ok' / 'locked'（拒绝访问 = 安全桌面：锁屏、登录窗口、UAC）/ 'unknown'（别的原因，比如不在交互会话里）。"""
        h = self.user32.OpenInputDesktop(0, False, self.DESKTOP_SWITCHDESKTOP)
        if h:
            self.user32.CloseDesktop(h)
            return "ok"
        return "locked" if self.ct.get_last_error() == self.ERROR_ACCESS_DENIED else "unknown"

    def console(self):
        """本会话是不是控制台会话（或远程会话里的活动桌面）：快速切换用户到别人那边、断开时为 False。"""
        sid = self.wt.DWORD(0)
        if not self.kernel32.ProcessIdToSessionId(self.kernel32.GetCurrentProcessId(), self.ct.byref(sid)):
            return True
        if self.user32.GetSystemMetrics(self.SM_REMOTESESSION):
            return True
        return sid.value == self.kernel32.WTSGetActiveConsoleSessionId()


API_FACTORY = Win32Api     # 测试里换成假的：presence_win.API_FACTORY = FakeApi


def exe_name(path):
    """进程完整路径 → 小写 exe 名（Windows 路径不分大小写；用 \\ 或 / 切都行，测试在别的系统上也能跑）。"""
    return (path or "").replace("\\", "/").rsplit("/", 1)[-1].lower()


def sample(api=None, now=None, want_title=True, skip_apps=()):
    """采一次 → 一行 dict。读不到闲置秒数（系统调用失败）抛 SampleError。"""
    api = api or API_FACTORY()
    t = time.time() if now is None else now
    idle = api.idle_seconds()
    if idle is None:
        raise SampleError("GetLastInputInfo 失败")
    desk = api.input_desktop()
    locked = 1 if desk == "locked" else 0
    rec = {"t": int(t), "hid": round(idle, 1), "ses": round(idle, 1), "lock": locked, "con": 1 if api.console() else 0, "plat": "win"}
    if desk == "unknown":
        rec["warn"] = "desktop_unknown"    # 不在交互会话里（计划任务设成了「不管用户是否登录都运行」？）：锁屏判断不可信
    app, name, title = "", "", ""
    if not locked:
        fg = api.foreground()
        if fg:
            app = exe_name(fg["exe"])
            name = display_name(app)
            title = fg.get("title") or ""
    rec["app"], rec["name"] = app, name
    if want_title and title and not any(s and s.lower() in app for s in skip_apps):
        rec["title"] = title[:SKIP_TITLE_CAP]
    return rec


def display_name(app):
    """exe 名 → 显示名。映射表在 presence_day.app_name（含 pc.app_names 补充）；这里只做延迟导入，避免循环依赖。"""
    import presence_day
    return presence_day.app_name(app)
