"""电脑线·平台判断和跨平台小工具（单实例锁、各平台能做什么的清单）。

current() 按 sys.platform 判断：mac / win / linux。环境变量 PCLINE_PLATFORM=mac|win|linux 可以强制成另一个平台——
只用来测试和演示「按另一个平台的逻辑走一遍」（采集、覆盖说明怎么写），不会让 Windows 的系统调用跑在 Mac 上；
真正碰操作系统的地方（锁文件、ctypes）看 os.name / sys.platform，不看这个。
"""
import os
import sys

LABELS = {"mac": "macOS", "win": "Windows", "linux": "Linux"}


def current():
    forced = os.environ.get("PCLINE_PLATFORM", "").strip().lower()
    if forced in LABELS:
        return forced
    p = sys.platform
    if p == "darwin":
        return "mac"
    if p.startswith(("win", "cygwin", "msys")):
        return "win"
    return "linux"


def is_mac():
    return current() == "mac"


def is_win():
    return current() == "win"


def label():
    return LABELS[current()]


# 各平台这条线能做到什么。覆盖说明据此写「没做到的」，不报错；键是能力名，值 True 能 / False 不能。
CAPS = {
    "mac": {"foreground_app": True, "window_title": False, "idle_hid": True, "idle_session": True, "ai_control_detect": True,
            "lock": True, "console": True, "display_sleep": True, "app_usage_exact": True, "sampler_resident": False},
    "win": {"foreground_app": True, "window_title": True, "idle_hid": False, "idle_session": True, "ai_control_detect": False,
            "lock": True, "console": True, "display_sleep": False, "app_usage_exact": False, "sampler_resident": True},
    "linux": {"foreground_app": False, "window_title": False, "idle_hid": False, "idle_session": False, "ai_control_detect": False,
              "lock": False, "console": False, "display_sleep": False, "app_usage_exact": False, "sampler_resident": False},
}

# 能力缺口的人话说明（写进覆盖说明的 notes 和 sources.presence.limits）
LIMITS = {
    "win": [
        "Windows 的键鼠闲置只有一个读数（GetLastInputInfo，会话层），AI 或远程桌面的合成输入也会让它归零，所以分不出「软件在替人操作」（macOS 能分）",
        "Windows 没有显示器休眠状态的采样；睡眠、关机的时段表现为没有采样",
        "Windows 的前台软件来自采样器每分钟一次的记录，不是系统的精确起止记录（macOS 有 knowledgeC），一分钟内的来回切换看不到",
        "锁屏判断用「输入桌面能不能打开」，UAC 弹窗期间也会被记成锁屏（通常不到一分钟）；UWP 应用的前台窗口会显示成 ApplicationFrameHost",
    ],
    "linux": ["Linux 没有实现在不在电脑前的采样和前台软件记录；Claude Code、Codex 会话记录仍可读"],
    "mac": [],
}


def caps():
    return dict(CAPS[current()])


def limits():
    return list(LIMITS[current()])


# ───────────── 单实例锁（Windows 用 msvcrt，其余用 fcntl）─────────────

def try_lock(path):
    """拿文件锁，拿不到（别的进程占着）返回 None；拿到返回句柄，用完交给 unlock。进程退出时系统自动释放。"""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    f = open(path, "a+b")
    try:
        if os.name == "nt":
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    return f


def unlock(f):
    if f is None:
        return
    try:
        if os.name == "nt":
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_UN)
    except OSError:
        pass
    finally:
        f.close()
