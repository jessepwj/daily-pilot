"""基础手势和系统键（给 go 的扩展操作集和 ph.py 的 swipe/longpress/doubletap/key/notif 命令共用）。
所有函数返回 (成功?, 说明)。坐标是屏幕原始像素。不含电源键、关机、锁屏：锁屏会断远程控制，也不让 Jev 选。
用法见 ph.py 帮助；这里只做执行，不做判断。"""
import os, subprocess, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import phonelab as P

KEYS = {"HOME": "HOME", "BACK": "BACK", "RECENTS": "APP_SWITCH", "APP_SWITCH": "APP_SWITCH", "VOLUME_UP": "VOLUME_UP", "VOLUME_DOWN": "VOLUME_DOWN",
        "ENTER": "ENTER", "SEARCH": "SEARCH", "MENU": "MENU"}
KEYCODES = {"RECENTS": 187, "APP_SWITCH": 187, "SCREENSHOT": 120, "MUTE": 164, "ENTER": 66, "SEARCH": 84, "TAB": 61, "DEL": 67, "ESCAPE": 111,
            "PAGE_UP": 92, "PAGE_DOWN": 93, "MOVE_HOME": 122, "MOVE_END": 123, "COPY": 278, "PASTE": 279, "CUT": 277, "SELECT_ALL": 29}
NEVER = {"POWER", "SLEEP", "WAKEUP", "REBOOT", "SHUTDOWN"}  # 锁屏、关机会断远程控制，不提供


def _run(args):
    """P.run 返回 (用时, CompletedProcess)。"""
    return P.run(args)[1]


def _wh(W=None, H=None):
    """没给宽高就用真实屏幕尺寸（phonelab.screen_size：问手机的 wm size，换机不用改常量）。"""
    if W and H:
        return W, H
    w, h = P.screen_size()
    return W or w, H or h


def _adb(cmd, timeout=10):
    r = subprocess.run([P.ADB, "-s", P.DEV, "shell", cmd], capture_output=True, text=True, timeout=timeout)
    return r.returncode == 0, (r.stdout + r.stderr).strip()


def key(name):
    n = name.upper().replace("KEYCODE_", "")
    if n in NEVER:
        return False, f"不提供 {n}（锁屏、关机会断远程控制）"
    if n in ("HOME", "BACK", "VOLUME_UP", "VOLUME_DOWN"):
        r = _run(["io", "button", n])
        return r.returncode == 0, f"按了 {n}"
    code = KEYCODES.get(n)
    if code is None and n.isdigit():
        code = int(n)
    if code is None:
        r = _run(["io", "button", KEYS.get(n, n)])
        return r.returncode == 0, f"按了 {n}"
    ok, out = _adb(f"input keyevent {code}")
    return ok, f"按键 {n}({code}){'' if ok else '：' + out[:80]}"


def swipe(x1, y1, x2, y2, duration=300):
    r = _run(["io", "swipe", f"{int(x1)},{int(y1)},{int(x2)},{int(y2)}", "--duration", str(duration)])
    return r.returncode == 0, f"滑动 ({int(x1)},{int(y1)})→({int(x2)},{int(y2)}) {duration}ms"


def swipe_dir(direction, W=None, H=None, at=None, duration=300):
    """left：手指从右往左（下一页、露出右边被藏的项）；right：从左往右；up：从下往上（等于「向下滚」）；down：从上往下。
    at：沿着哪一行或列滑（left/right 给 y，up/down 给 x），默认屏幕正中。W、H 不给就问真实屏幕尺寸。"""
    W, H = _wh(W, H)
    d = direction.lower()
    if d == "left":
        y = at if at is not None else H // 2
        return swipe(W * 0.85, y, W * 0.15, y, duration)
    if d == "right":
        y = at if at is not None else H // 2
        return swipe(W * 0.15, y, W * 0.85, y, duration)
    x = at if at is not None else W // 2
    if d == "up":
        return swipe(x, H * 0.72, x, H * 0.30, duration)
    if d == "down":
        return swipe(x, H * 0.30, x, H * 0.72, duration)
    return False, f"不认识方向 {direction}"


def longpress(x, y, duration=900):
    r = _run(["io", "longpress", f"{int(x)},{int(y)}", "--duration", str(duration)])
    return r.returncode == 0, f"长按 ({int(x)},{int(y)}) {duration}ms"


def doubletap(x, y):
    """一条 shell 命令里连点两次（分两次调用间隔太长，超过系统双击间隔 300ms）。"""
    ok, out = _adb(f"input tap {int(x)} {int(y)}; input tap {int(x)} {int(y)}")
    return ok, f"双击 ({int(x)},{int(y)}){'' if ok else '：' + out[:80]}"


def pinch(direction, W=None, H=None, at=None, distance=250, duration=350):
    """双指捏合。direction：out 张开（放大）、in 合拢（缩小）；at：中心 (x, y)，默认内容区正中。
    distance 是每根手指移动的像素（按 1080 宽给，下面按真实屏宽换算）。放大缩小都可逆（反方向再捏一次）。
    双指捏合要靠 mobilecli（可选依赖，adb 做不了）：没装就返回 (False, 说明)，说明里带 mobilecli 没装的提示，不抛异常。"""
    W, H = _wh(W, H)
    distance = round(distance * W / P.REF_W)
    d = direction.lower()
    if d not in ("in", "out"):
        return False, f"不认识方向 {direction}（要 in 或 out）"
    x, y = at if at else (W // 2, int(H * 0.45))
    r = _run(["io", "pinch", f"{int(x)},{int(y)}", "--direction", d, "--distance", str(distance), "--duration", str(duration)])
    if r.returncode != 0:
        return False, "双指捏合没做成：" + ((r.stderr or r.stdout or "").strip()[:160] or f"退出码 {r.returncode}")
    return True, f"双指{'张开（放大）' if d == 'out' else '合拢（缩小）'} 中心 ({int(x)},{int(y)})"


def drag(x1, y1, x2, y2, duration=600, hold=False):
    """拖一下：从 (x1,y1) 按住滑到 (x2,y2) 放开。默认就是一次慢速滑动（滑块、进度条、拖动排序的手柄够用）；
    hold=True 用系统的 draganddrop（先长按再拖，桌面图标、列表项排序要这样）。滑块拖过头可以再拖回来，可逆。"""
    if hold:
        ok, out = _adb(f"input draganddrop {int(x1)} {int(y1)} {int(x2)} {int(y2)} {int(duration)}")
        return ok, f"按住拖拽 ({int(x1)},{int(y1)})→({int(x2)},{int(y2)}) {duration}ms{'' if ok else '：' + out[:80]}"
    ok, msg = swipe(x1, y1, x2, y2, duration)
    return ok, msg.replace("滑动", "拖动", 1)


def notifications(W=None, H=None):
    W, H = _wh(W, H)
    ok, out = _adb("cmd statusbar expand-notifications")
    if ok and "rror" not in out:
        return True, "下拉通知栏"
    return swipe(W // 2, 5, W // 2, int(H * 0.5), 400)


def quick_settings():
    ok, out = _adb("cmd statusbar expand-settings")
    return ok, "下拉快捷设置" if ok else out[:80]


def collapse_panels():
    ok, out = _adb("cmd statusbar collapse")
    return ok, "收起通知栏"


def screenshot_key():
    """系统截屏（存进相册，和人按电源加音量减一样）；要给模型看用 ph.py shot。"""
    return key("SCREENSHOT")
