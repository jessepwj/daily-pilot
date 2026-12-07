#!/usr/bin/env python3
"""portable：跨平台小工具——Windows / macOS / Linux 的差异收在这里（只用标准库；import 不读文件、不碰网络）。

脚本里不要直接写 fcntl、/tmp、os.getuid()、open/osascript，改用这里的：
  portable.fcntl                 和标准库 fcntl.flock 同一个写法（flock / LOCK_EX / LOCK_NB / LOCK_UN）。
                                 macOS/Linux 上它就是标准库的 fcntl 模块；Windows 上是用 msvcrt 实现的等价物
                                 （锁文件末尾很远处的 1 个字节，不挡别人读写文件内容；拿不到时抛 BlockingIOError，同 POSIX）
  portable.lock_file(path)       打开并锁住一个锁文件，返回文件对象（要一直拿着直到退出）；别人占着返回 None
  portable.tmpdir()              临时目录（tempfile.gettempdir()）；tmp_path("a.png") 拼路径
  portable.user_id()             当前用户的标识（POSIX 是 uid，Windows 是用户名），拼 socket/锁文件名用
  portable.platform_name()       "macos" / "windows" / "linux"
  portable.open_target(x)        用系统默认方式打开网址或文件
  portable.spawn_detached(...)   启动一个脱离当前进程、不弹窗的后台进程
  portable.console_python(exe)   pythonw.exe → 同目录的 python.exe（子进程要有控制台，孙进程才不会一个个弹黑窗）
  portable.atomic_write(path, data)   先写临时文件再 os.replace，不留半截文件
  portable.replace(src, dst)     os.replace；Windows 上目标/源被杀毒软件、索引、备份软件暂时占着时（PermissionError）等一下再试
  portable.children_die_with_me()  Windows：本进程被结束（任务计划程序 /End、任务管理器、崩溃）时，它起的子孙进程跟着结束；常驻任务用
  portable.list_processes()      系统里所有进程的 [(pid, 命令行)]（POSIX 用 ps，Windows 用 PowerShell 的 Win32_Process）；查不出来返回空表
  portable.bash_path(p)          放进「给 Claude Code 的 Bash 工具的命令」里的路径：Windows 上反斜杠换成正斜杠（git-bash 里反斜杠会被吃掉），别的系统原样
  portable.win_system_env()      Windows 上起「干净环境」子进程（比如 claude、node）必须带上的系统变量（SystemRoot、USERPROFILE、APPDATA、TEMP…）；别的系统返回空
  portable.secure_chmod(path, 0o600)  Windows 上什么也不做
"""
from __future__ import annotations

import contextlib
import errno
import getpass
import os
import subprocess
import sys
import tempfile
import time

IS_WINDOWS = sys.platform.startswith("win")
IS_MACOS = sys.platform == "darwin"


def platform_name() -> str:
    """"macos" / "windows" / "linux"（别的 Unix 也归 linux）。"""
    if IS_WINDOWS:
        return "windows"
    if IS_MACOS:
        return "macos"
    return "linux"


# ============================================================================ 路径与用户
def tmpdir() -> str:
    """临时目录（不写死 /tmp）。"""
    return tempfile.gettempdir()


def tmp_path(*parts: str) -> str:
    return os.path.join(tmpdir(), *parts)


def home_dir(env=None) -> str:
    """家目录。优先认环境变量 HOME（和 prconfig 同一个口径，测试把 HOME 指到临时目录就生效），其次 USERPROFILE，最后 expanduser。"""
    e = os.environ if env is None else env
    return (e.get("HOME") or e.get("USERPROFILE") or os.path.expanduser("~")).rstrip("/\\") or "/"


# Windows 上起子进程若只给 PATH/HOME 这几个，Python 会 Fatal error（缺 SystemRoot 拿不到随机数），node 找不到用户目录和登录信息（缺 USERPROFILE/APPDATA）
WIN_ENV_KEEP = ("SystemRoot", "SystemDrive", "windir", "ComSpec", "PATHEXT", "USERPROFILE", "USERNAME", "USERDOMAIN", "APPDATA", "LOCALAPPDATA",
                "TEMP", "TMP", "ProgramData", "ProgramFiles", "ProgramFiles(x86)", "CommonProgramFiles", "ALLUSERSPROFILE", "PUBLIC",
                "HOMEDRIVE", "HOMEPATH", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "OS")


def win_system_env(environ=None, *, force: bool = False) -> dict:
    """要给「干净环境」子进程带上的 Windows 系统变量（名字不分大小写）；不在 Windows 上返回空表（force=True 给测试用）。"""
    if not (IS_WINDOWS or force):
        return {}
    keep = {k.upper() for k in WIN_ENV_KEEP}
    return {k: v for k, v in (os.environ if environ is None else environ).items() if k.upper() in keep}


def user_id() -> str:
    """当前用户的标识：POSIX 是 uid（字符串），Windows 是用户名。"""
    getuid = getattr(os, "getuid", None)
    return str(getuid()) if getuid else getpass.getuser()


def secure_chmod(path: str, mode: int = 0o600) -> None:
    """收紧权限（密钥文件用）；Windows 的权限模型不同，什么也不做。"""
    if IS_WINDOWS:
        return
    try:
        os.chmod(path, mode)
    except OSError:
        pass


def replace(src: str, dst: str, *, tries: int = 8, delay: float = 0.05, copy_fallback: bool = False) -> None:
    """os.replace。Windows 上刚写完的文件常被杀毒软件（Defender）、索引服务、云盘同步临时占着，这时改名会 PermissionError
    （WinError 5 / 32），过几十毫秒就好。这里最多等约 3 秒（间隔翻倍）再试；别的系统原样抛。
    等满了还不行：copy_fallback=True 时改成「复制过去再删掉源文件」（不再是原子的，所以只给整份重建的临时库这类没人同时在读的文件用），
    复制也不行，就抛一个写清现场（源/目标在不在、文件属性）的 PermissionError，方便在别人的机器上查。"""
    last = None
    for i in range(tries):
        try:
            os.replace(src, dst)
            return
        except PermissionError as e:
            if not IS_WINDOWS:
                raise
            last = e
            if i < tries - 1:
                time.sleep(delay * (2 ** i))

    def _attr(p):
        try:
            st = os.stat(p)
            return f"在，{st.st_size} 字节，属性 {getattr(st, 'st_file_attributes', '?')}"
        except OSError as ex:
            return f"不在或读不了（{ex}）"
    if copy_fallback:
        try:
            import shutil
            shutil.copyfile(src, dst)
            with contextlib.suppress(OSError):
                os.unlink(src)
            return
        except OSError as e2:
            last = e2
    raise PermissionError(getattr(last, "errno", 13), f"{last}；改名重试了 {tries} 次还是被拒。源 {src}：{_attr(src)}；目标 {dst}：{_attr(dst)}") from last


def atomic_write(path: str, data, *, mode: int | None = None) -> str:
    """原子写：同目录写临时文件再 os.replace（Windows 上 os.replace 也能覆盖已有文件）。data 是 str（utf-8）或 bytes。"""
    path = os.path.abspath(path)
    d = os.path.dirname(path)
    os.makedirs(d, exist_ok=True)
    raw = data.encode("utf-8") if isinstance(data, str) else data
    fd, tmp = tempfile.mkstemp(prefix=os.path.basename(path) + ".", suffix=".tmp", dir=d)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(raw)
            f.flush()
            try:
                os.fsync(f.fileno())
            except OSError:
                pass
        if mode is not None:
            secure_chmod(tmp, mode)
        replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise
    return path


# ============================================================================ 文件锁
class WinFlock:
    """用 msvcrt 在 Windows 上模拟 fcntl.flock 的写法（LOCK_EX / LOCK_NB / LOCK_UN；LOCK_SH 按独占处理）。

    锁的是文件末尾很远处（偏移 1GiB）的 1 个字节：锁在文件内容之外，别的进程照常读写这个文件，只是拿不到「锁」。
    同一个进程里两个不同的文件对象锁同一个文件，第二个会被挡住，和 POSIX 的 flock 一致。进程退出、文件关闭时锁自动放。
    msvcrt 作为参数传进来，是为了在别的系统上用假的 msvcrt 测这段逻辑。"""

    LOCK_SH = 1
    LOCK_EX = 2
    LOCK_NB = 4
    LOCK_UN = 8
    OFFSET = 0x40000000

    def __init__(self, msvcrt_module):
        self._m = msvcrt_module

    @staticmethod
    def _fd(f) -> int:
        return f if isinstance(f, int) else f.fileno()

    def _locking(self, fd: int, mode: int) -> None:
        pos = os.lseek(fd, 0, os.SEEK_CUR)
        try:
            os.lseek(fd, self.OFFSET, os.SEEK_SET)
            self._m.locking(fd, mode, 1)
        finally:
            os.lseek(fd, pos, os.SEEK_SET)

    def flock(self, f, op: int) -> None:
        fd = self._fd(f)
        if op & self.LOCK_UN:
            with contextlib.suppress(OSError):        # 没锁过就放锁，POSIX 上是空操作
                self._locking(fd, self._m.LK_UNLCK)
            return
        while True:
            try:
                self._locking(fd, self._m.LK_NBLCK)
                return
            except OSError as e:
                if op & self.LOCK_NB:
                    raise BlockingIOError(errno.EAGAIN, "文件被别的进程锁着") from e
                time.sleep(0.05)                       # 阻塞版：自己轮询，直到拿到


if IS_WINDOWS:
    import msvcrt

    fcntl = WinFlock(msvcrt)
else:
    import fcntl  # noqa: F401  POSIX：就是标准库的那个


def lock_file(path: str, *, block: bool = False, write_pid: bool = False, timeout: float | None = None):
    """打开（不存在就建）并锁住 path，返回文件对象——调用方要一直拿着它，进程结束或 close() 时锁自动放；别人占着返回 None。
    block=True 时等到拿到（timeout 秒后放弃返回 None）。write_pid=True 在锁文件里写「pid 时间」方便人看。"""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    f = open(path, "a+", encoding="utf-8")
    deadline = None if timeout is None else time.time() + timeout
    while True:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except OSError:
            if not block or (deadline is not None and time.time() > deadline):
                f.close()
                return None
            time.sleep(0.2)
    if write_pid:
        f.seek(0)
        f.truncate()
        f.write(f"{os.getpid()} {time.strftime('%Y-%m-%d %H:%M:%S')}\n")
        f.flush()
    return f


@contextlib.contextmanager
def locked(path: str, *, block: bool = False, timeout: float | None = None):
    """with portable.locked(p) as got: ... ——got 为 True 表示拿到了锁（块结束自动放），False 表示别人占着。"""
    f = lock_file(path, block=block, timeout=timeout)
    try:
        yield f is not None
    finally:
        if f is not None:
            with contextlib.suppress(OSError):
                fcntl.flock(f, fcntl.LOCK_UN)
            f.close()


# ============================================================================ 子进程
def no_window_kwargs() -> dict:
    """subprocess 的额外参数：Windows 上不弹控制台窗口，其它系统是空。"""
    if IS_WINDOWS:
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
    return {}


def console_python(exe: str | None = None) -> str:
    """给定 python 路径（默认 sys.executable）；如果是 pythonw.exe 且同目录有 python.exe，换成后者。
    任务计划里用 pythonw 起 full.py（不弹窗），但 full.py 再起的子进程要有控制台（用 CREATE_NO_WINDOW 隐藏），孙进程（adb、ffmpeg）才不会一个个弹黑窗。"""
    exe = exe or sys.executable
    base = os.path.basename(exe).lower()
    if base == "pythonw.exe":
        cand = os.path.join(os.path.dirname(exe), "python.exe")
        if os.path.exists(cand):
            return cand
    return exe


def windowless_python(exe: str | None = None) -> str:
    """反过来：python.exe → 同目录的 pythonw.exe（任务计划用，没有就原样返回）。"""
    exe = exe or sys.executable
    if os.path.basename(exe).lower() == "python.exe":
        cand = os.path.join(os.path.dirname(exe), "pythonw.exe")
        if os.path.exists(cand):
            return cand
    return exe


def spawn_detached(argv, *, log_path: str | None = None, cwd: str | None = None, env=None) -> subprocess.Popen:
    """启动一个脱离当前进程的后台进程（当前进程退出它也继续）；输出写到 log_path（追加），没给就丢掉。"""
    out = subprocess.DEVNULL
    if log_path:
        os.makedirs(os.path.dirname(os.path.abspath(log_path)), exist_ok=True)
        out = open(log_path, "ab")
    kw: dict = {"stdin": subprocess.DEVNULL, "stdout": out, "stderr": subprocess.STDOUT if log_path else subprocess.DEVNULL,
                "cwd": cwd, "env": env}
    if IS_WINDOWS:
        kw["creationflags"] = (getattr(subprocess, "DETACHED_PROCESS", 0x00000008) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
                               | getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000))
    else:
        kw["start_new_session"] = True
    try:
        return subprocess.Popen(list(argv), **kw)
    finally:
        if log_path:
            out.close()


def kill_tree(proc: subprocess.Popen, *, force: bool = False) -> None:
    """结束一个子进程和它的孩子。POSIX 上按进程组发信号（要求启动时用了 start_new_session=True），Windows 上用 taskkill /T。"""
    if proc.poll() is not None:
        return
    if IS_WINDOWS:
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, **no_window_kwargs())
        return
    import signal
    sig = signal.SIGKILL if force else signal.SIGTERM
    try:
        os.killpg(os.getpgid(proc.pid), sig)
    except (ProcessLookupError, PermissionError):
        with contextlib.suppress(OSError):
            proc.send_signal(sig)


_JOB_KEEP: list = []        # 作业对象的句柄要一直拿着，直到本进程退出


def children_die_with_me() -> bool:
    """Windows：把当前进程放进一个「最后一个句柄关掉就结束里面全部进程」的作业对象，之后它起的子孙进程自动在里面。
    本进程被任务计划程序 /End、被人在任务管理器里结束、崩溃时，系统会关掉这个句柄，子孙进程跟着结束，不留下占着端口的孤儿
    （任务计划程序的 /End 只结束任务的主进程：真机上常驻的网页服务因此在 daily-pilot full schedule remove 之后还活着）。
    只给常驻的任务用：这样起的后台进程（比如 adb 服务）也会随之结束，普通任务不要用。
    成功返回 True；不是 Windows、或系统不让（已在一个不允许嵌套的作业里）返回 False，什么也不改变。POSIX 上有进程组和 SIGTERM 处理，用不着。"""
    if not IS_WINDOWS:
        return False
    if _JOB_KEEP:
        return True
    try:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)

        class Basic(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64), ("LimitFlags", wintypes.DWORD),
                        ("MinimumWorkingSetSize", ctypes.c_size_t), ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD)]

        class IoCounters(ctypes.Structure):
            _fields_ = [(n, ctypes.c_uint64) for n in ("ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                                                       "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

        class Extended(ctypes.Structure):
            _fields_ = [("BasicLimitInformation", Basic), ("IoInfo", IoCounters), ("ProcessMemoryLimit", ctypes.c_size_t),
                        ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

        k32.CreateJobObjectW.restype = wintypes.HANDLE
        k32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
        k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
        k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        job = k32.CreateJobObjectW(None, None)
        if not job:
            return False
        info = Extended()
        info.BasicLimitInformation.LimitFlags = 0x2000          # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)) or not k32.AssignProcessToJobObject(job, k32.GetCurrentProcess()):
            k32.CloseHandle(job)
            return False
        _JOB_KEEP.append(job)
        return True
    except (AttributeError, OSError, ValueError):
        return False


def list_processes() -> list:
    """系统里所有进程的 [(pid, 命令行)]（不含取进程表用的那个 powershell 自己）。要找「有没有某个脚本在跑」时用，不要在业务代码里直接写 ps / pgrep。
    POSIX：ps -axo pid=,command=；Windows：PowerShell 的 Get-CimInstance Win32_Process（没有命令行的系统进程略过）。查不出来返回空表（按没有算）。"""
    import re
    try:
        if IS_WINDOWS:
            ps = ("[Console]::OutputEncoding=[System.Text.Encoding]::UTF8; "
                  "Get-CimInstance Win32_Process | Where-Object { $_.ProcessId -ne $PID -and $_.CommandLine } | "
                  "ForEach-Object { '{0} {1}' -f $_.ProcessId, $_.CommandLine }")
            out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True, text=True,
                                 encoding="utf-8", errors="replace", timeout=60, **no_window_kwargs()).stdout
        else:
            out = subprocess.run(["ps", "-axo", "pid=,command="], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    rows = []
    for ln in out.splitlines():
        m = re.match(r"\s*(\d+)\s+(.*)", ln)
        if m:
            rows.append((int(m.group(1)), m.group(2)))
    return rows


def bash_path(p: str) -> str:
    """放进命令文字里的路径（给 Claude Code 的 Bash 工具跑的命令、Bash(前缀:*) 授权规则）：Windows 上的 Claude Code 用 git-bash 跑命令，
    路径里的反斜杠会被当转义吃掉，所以统一写正斜杠（Python 认；授权规则和命令里要用同一种写法才对得上）。别的系统原样返回。"""
    return p.replace("\\", "/") if IS_WINDOWS else p


# ============================================================================ 打开网页/文件
def open_target(target: str) -> bool:
    """用系统默认方式打开网址或文件；返回有没有成功交给系统（不保证用户真的看到了）。"""
    try:
        if target.startswith(("http://", "https://", "file://")):
            import webbrowser
            return bool(webbrowser.open(target))
        if IS_WINDOWS:
            os.startfile(target)  # type: ignore[attr-defined]
            return True
        cmd = ["open", target] if IS_MACOS else ["xdg-open", target]
        return subprocess.run(cmd, capture_output=True, timeout=20).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


if __name__ == "__main__":
    print(f"平台 {platform_name()}；临时目录 {tmpdir()}；用户 {user_id()}；家目录 {home_dir()}；python {sys.executable}")
