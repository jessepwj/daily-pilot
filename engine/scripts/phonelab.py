#!/usr/bin/env python3
"""phone-lab 实测脚本：只调用 mobilecli，测读取能力、耗时、token 估算。

  phonelab.py probe <标签>            对当前画面做一次读取体检（界面树加截图）
  phonelab.py bench                   各个基本动作的耗时（每个重复几次取中位数）
  phonelab.py survey <包名> [...]     依次启动 App，等几秒后体检，最后回桌面

输出同时追加到 scratch/probe.jsonl；截图存 scratch/<标签>.png（会带通知栏内容，不外传）。
token 是估算：ASCII 约 3.2 字符一个，中文约 1 字一个；图片按 宽×高/750，误差大概三成。
"""
import json, os, re, statistics, struct, subprocess, sys, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import devices  # noqa: E402  按 PHONE_ID 选手机（默认 main），机型写在设备清单里（devices.file）
import prconfig  # noqa: E402
import phone_conf as PC  # noqa: E402
_D = PC.device(required=False)    # 没配手机时是占位（_D["configured"] 为 False），读屏和单元测试照样能 import；真动手机的入口先 PC.need_phone()
NO_PHONE = not _D["configured"]
USB_SERIAL = _D["usb"]
REMOTE = _D["remote"]  # 私网地址:端口（兼容旧名；选哪条通道看 PC.adb_target，顺序由 phone.connect.order 定）


def resolve_device():
    """选设备：环境变量 MOBILECLI_DEVICE 优先；否则按 phone.connect.order（缺省 USB、局域网；可加 tailscale）依次找在线的，
    网络地址先 adb connect。结果写回环境变量，子进程（shot.sh、mobilecli）跟着用同一台。没配手机返回 ""。"""
    env = os.environ.get("MOBILECLI_DEVICE")
    if env:
        return env
    if NO_PHONE:
        return ""
    dev = PC.adb_target(_D) or USB_SERIAL
    os.environ["MOBILECLI_DEVICE"] = dev
    dev = _explain_if_unreachable(dev)
    return dev


def _explain_if_unreachable(dev):
    """选出来的通道不在线：往 stderr 说一句人话原因（不在私网 / 5555 被拒 / 链路差…，由 adb_ensure 判断，陈旧条目它顺手重连），免得后面只看到 `device not found`。
    返回要用的通道（ensure 另找到在线的就换成它，否则原样），不拦后面的命令；出任何错都不影响 import。"""
    try:
        if not dev or any(s == dev and st == "device" for s, st in PC.adb_list()):
            return dev
        import adb_ensure
        r = adb_ensure.ensure(_D)
        if r.ok:
            os.environ["MOBILECLI_DEVICE"] = r.serial
            return r.serial
        print(f"[adb] 手机连不上（{dev}）：{r.reason}", file=sys.stderr, flush=True)
    except Exception:
        pass
    return dev


DEV = resolve_device()
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRATCH = os.path.join(ROOT, "scratch")
os.makedirs(SCRATCH, exist_ok=True)


ADB = prconfig.tool("adb")
STUCK_FILE = os.path.join(SCRATCH, "agent_stuck.json")
STUCK_WINDOW = 12  # 秒：读树失败后，设备端服务还要忙约 12 秒，期间经它的命令都排队


def mark_stuck():
    try:
        json.dump({"t": time.time()}, open(STUCK_FILE, "w", encoding="utf-8"))
    except Exception:
        pass


def stuck():
    try:
        return time.time() - json.load(open(STUCK_FILE, encoding="utf-8")).get("t", 0) < STUCK_WINDOW
    except Exception:
        return False


def _ok(msg):
    return '{"status": "ok", "data": {"message": "%s"}}' % msg


def _adb_fallback(args, t0):
    """点击和截图的备用路：走 adb（不经 mobilecli 的设备端服务）。服务卡住时（读树刚失败）它们会排队等约 12 秒，实测 mobilecli 截图 12.7 秒、adb screencap 2.5 秒。
    点击：adb shell input tap；截图：adb exec-out screencap -p，按需缩放、转 jpeg、裁剪（imgtools.convert：macOS 用 sips，别处用 Pillow）。"""
    if args[:2] == ["io", "tap"]:
        if args[2].startswith("@"):  # 按元素引用点（tap-text 用的）没有坐标可走 adb；超时时点击常常已经生效，别盲目补点
            return time.time() - t0, subprocess.CompletedProcess(args, 124, "", "ref 点击超时（mobilecli 3 秒没回）。点击可能已经生效，没有补点；先 ph.py look 确认当前页，再决定要不要重点。")
        x, y = args[2].split(",")[:2]
        r = subprocess.run([ADB, "-s", DEV, "shell", "input", "tap", x, y], capture_output=True, text=True, timeout=10)
        return time.time() - t0, subprocess.CompletedProcess(args, r.returncode, _ok(f"Tapped via adb at ({x},{y})"), r.stderr)
    if args[0] == "screenshot":
        a = list(args)
        out_path = a[a.index("--output") + 1] if "--output" in a else os.path.join(SCRATCH, "screenshot.png")
        r = subprocess.run([ADB, "-s", DEV, "exec-out", "screencap", "-p"], capture_output=True, timeout=20)
        if r.returncode != 0 or len(r.stdout) < 500:
            err_msg = r.stderr.decode("utf-8", errors="ignore").strip() or "screencap 失败或输出为空"
            return time.time() - t0, _err(args, err_msg, rc=1)
        png = out_path if out_path.endswith(".png") else out_path + ".tmp.png"
        with open(png, "wb") as _f:
            _f.write(r.stdout)
        crop = tuple(int(v) for v in a[a.index("--clip") + 1].split(",")) if "--clip" in a else None
        if crop or not out_path.endswith(".png"):   # 裁剪、缩放、转 jpeg：macOS 用 sips，别处用 Pillow（imgtools.convert）
            import imgtools
            tmp_out = out_path if not out_path.endswith(".png") else png + ".crop.png"
            ok_conv = imgtools.convert(png, tmp_out, crop=crop, max_size=a[a.index("--max-size") + 1] if ("--max-size" in a and not out_path.endswith(".png")) else None)
            if ok_conv is False or not os.path.isfile(tmp_out) or os.path.getsize(tmp_out) < 200:
                if png != out_path:
                    try:
                        os.remove(png)
                    except OSError:
                        pass
                return time.time() - t0, _err(args, "截图转换失败", rc=1)
            if tmp_out != out_path:
                os.replace(tmp_out, out_path)
            if png != out_path:
                try:
                    os.remove(png)
                except OSError:
                    pass
        return time.time() - t0, subprocess.CompletedProcess(args, 0, _ok("Screenshot via adb"), "")
    raise ValueError("no fallback")


_MOBILECLI = PC.mobilecli()    # 可选依赖（FSL 许可，不随仓库发）；没装时 run() 能用 adb 的用 adb，读界面树这类做不了的明说
_KEYCODES = {"HOME": 3, "BACK": 4, "POWER": 26, "VOLUME_UP": 24, "VOLUME_DOWN": 25, "BACKSPACE": 67, "ENTER": 66, "APP_SWITCH": 187, "MENU": 82, "SEARCH": 84,
             "DPAD_UP": 19, "DPAD_DOWN": 20, "DPAD_LEFT": 21, "DPAD_RIGHT": 22, "TAB": 61, "ESCAPE": 111}


def _err(args, msg, rc=127):
    return subprocess.CompletedProcess(args, rc, '{"status": "error", "error": "%s"}' % msg.replace('"', "'"), msg)


def _no_mobilecli(args, t0):
    """没装 mobilecli：io button/tap/swipe/longpress/text、apps launch/foreground、screenshot 用 adb 做；snapshot、dump ui、pinch 做不了，返回错误（读屏会退回 OCR）。"""
    adb = lambda *c: subprocess.run([ADB, "-s", DEV, "shell", *c], capture_output=True, text=True, timeout=15)
    try:
        if args[0] == "screenshot":
            return _adb_fallback(args, t0)
        if args[:2] == ["io", "tap"] and not args[2].startswith("@"):
            return _adb_fallback(args, t0)
        if args[:2] == ["io", "button"]:
            code = _KEYCODES.get(args[2].upper(), "KEYCODE_" + args[2].upper())
            r = adb("input", "keyevent", str(code))
        elif args[:2] == ["io", "swipe"] or args[:2] == ["io", "longpress"]:
            x = args[2].split(",")
            dur = args[args.index("--duration") + 1] if "--duration" in args else ("900" if args[1] == "longpress" else "300")
            x = x + [x[0], x[1]] if args[1] == "longpress" else x
            r = adb("input", "swipe", *x[:4], dur)
        elif args[:2] == ["io", "text"]:
            import shlex
            if not args[2].isascii():
                return time.time() - t0, _err(args, "没装 mobilecli：adb 的 input text 只能输入 ASCII，中文请用 ph.py type（剪贴板粘贴）")
            r = adb(f"input text {shlex.quote(args[2].replace(' ', '%s'))}")
        elif args[:2] == ["apps", "launch"]:
            r = adb("monkey", "-p", args[2], "-c", "android.intent.category.LAUNCHER", "1")
        elif args[:2] == ["apps", "foreground"]:
            pkg = fg_pkg_adb()
            return time.time() - t0, subprocess.CompletedProcess(args, 0 if pkg != "?" else 1, '{"status": "ok", "data": {"packageName": "%s"}}' % pkg, "")
        else:
            return time.time() - t0, _err(args, PC.MOBILECLI_HINT)
        return time.time() - t0, subprocess.CompletedProcess(args, r.returncode, _ok("via adb"), r.stderr)
    except Exception as e:
        return time.time() - t0, _err(args, f"adb 执行出错 {type(e).__name__}: {e}", 1)


def _kill_group(proc):
    import signal
    try:
        if os.name == "nt":
            proc.kill()
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except Exception:
        pass


def _fastdev_try(args, t0):
    """快通道（fastdev.py，手机上按需起的小助手）：只接整屏 JPEG 截图、io tap x,y、io button（BACK/HOME/APP_SWITCH/ENTER）、io swipe；
    其他命令、助手没在跑或还在起、任何出错，都返回 None，由 mobilecli 照旧做。起不来的会冷却 2 分钟再试。PHONELAB_FASTDEV=0 关闭。"""
    try:
        import fastdev as FD
    except Exception:
        return None
    if not FD.available():
        return None
    a = args
    try:
        if a[0] == "screenshot" and "--output" in a and "--format" in a and a[a.index("--format") + 1] == "jpeg" \
                and not any(x in a for x in ("--clip", "--scale")):
            max_edge = int(a[a.index("--max-size") + 1]) if "--max-size" in a else 0
            FD.shot(a[a.index("--output") + 1], int(a[a.index("--quality") + 1]) if "--quality" in a else 80, max_edge=max_edge)
            return time.time() - t0, subprocess.CompletedProcess(args, 0, _ok("Screenshot via fastdev"), "")
        if a[:2] == ["io", "tap"] and not a[2].startswith("@"):
            x, y = a[2].split(",")[:2]
            FD.tap(x, y)
            return time.time() - t0, subprocess.CompletedProcess(args, 0, _ok(f"Tapped via fastdev at ({x},{y})"), "")
        if a[:2] == ["io", "button"] and a[2].upper() in ("BACK", "HOME", "APP_SWITCH", "ENTER"):
            FD.key(a[2].upper())
            return time.time() - t0, subprocess.CompletedProcess(args, 0, _ok("Button via fastdev"), "")
        if a[:2] == ["io", "swipe"] and a[2].count(",") == 3:
            x1, y1, x2, y2 = a[2].split(",")
            FD.swipe(x1, y1, x2, y2, int(a[a.index("--duration") + 1]) if "--duration" in a else 300)
            return time.time() - t0, subprocess.CompletedProcess(args, 0, _ok("Swiped via fastdev"), "")
    except FD.StartError:
        FD.mark_failed()
    except FD.FastdevError:
        pass
    except Exception:
        FD.mark_failed()
    return None


def run(args, timeout=90):
    """调 mobilecli。超时要连它的子进程一起杀：mobilecli 读树失败时会派出子进程重试约 12 秒，
    只杀主进程的话 subprocess.run 会等管道关闭，设了 4 秒超时实际也要等 12 秒（实测）。所以放进独立进程组，超时整组 SIGKILL。
    点击和截图额外有备用路（见 _adb_fallback）：读树刚失败的 12 秒内直接走 adb；mobilecli 超过 3 秒没回也改走 adb。"""
    t = time.time()
    if not DEV:     # 没配手机：不碰 adb 和 mobilecli
        return 0.0, _err(args, PC.NO_PHONE_MSG)
    import phone_mirror     # 强制：手机画面没投到电脑上，这次操作就不做（见 phone_mirror.py）
    _res, _why = phone_mirror.require(DEV, ADB)
    if _why:
        return 0.0, _err(args, _why, rc=phone_mirror.REFUSED_EXIT)
    r = _fastdev_try(args, t)
    if r is not None:
        return r
    if not _MOBILECLI:
        return _no_mobilecli(args, t)
    is_tap = args[:2] == ["io", "tap"]
    is_shot = args[0] == "screenshot"
    fast = is_tap or is_shot
    is_ref = is_tap and args[2].startswith("@")
    if fast and stuck() and not is_ref:
        return _adb_fallback(args, t)
    proc = subprocess.Popen([_MOBILECLI, *args, "--device", DEV], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=(os.name != "nt"))
    try:
        # 5G Tailscale DERP screenshots routinely take 4-9s; keep 3s cap only for taps
        eff_timeout = min(timeout, 12) if is_shot else (min(timeout, 3) if is_tap else timeout)
        out, err = proc.communicate(timeout=eff_timeout)
    except subprocess.TimeoutExpired:
        _kill_group(proc)
        try:
            proc.communicate(timeout=2)
        except Exception:
            pass
        if fast:
            mark_stuck()
            return _adb_fallback(args, t)
        raise
    return time.time() - t, subprocess.CompletedProcess(proc.args, proc.returncode, out, err)


# ---------- 屏幕尺寸（换机不用再改常量） ----------
# 所有控制脚本（ph.py、wx.py、nav.py、gestures.py、uiread.py、debugrun.py）里的坐标都先按 1080x2400（测试机）写成基准，
# 用 sx()/sy() 按真实屏幕换算。真实屏幕优先问手机（wm size），问不到才用 devices.json 里登记的 size。
REF_W, REF_H = 1080, 2400
_SIZE = [None]
SIZE_CACHE_SEC = 6 * 3600


def screen_size(refresh=False):
    """真实屏幕像素 (W, H)，竖屏。顺序：进程内缓存 → 环境变量 PHONE_SIZE=WxH → 文件缓存（6 小时，scratch/screen_size_<机>.json）
    → adb shell wm size（有 Override size 取 Override，那才是实际渲染的）→ devices.json 的 size。"""
    if _SIZE[0] and not refresh:
        return _SIZE[0]
    env = os.environ.get("PHONE_SIZE", "")
    m = re.fullmatch(r"(\d+)x(\d+)", env.strip())
    if m:
        _SIZE[0] = (int(m.group(1)), int(m.group(2)))
        return _SIZE[0]
    cache = os.path.join(SCRATCH, f"screen_size_{_D['key']}.json")
    if not refresh:
        try:
            c = json.load(open(cache, encoding="utf-8"))
            if time.time() - c["t"] < SIZE_CACHE_SEC and c.get("dev") == DEV:
                _SIZE[0] = (int(c["size"][0]), int(c["size"][1]))
                return _SIZE[0]
        except Exception:
            pass
    try:
        out = subprocess.run([ADB, "-s", DEV, "shell", "wm size"], capture_output=True, text=True, timeout=8).stdout
        found = re.findall(r"(Physical|Override) size: (\d+)x(\d+)", out)
        pick = next((f for f in found if f[0] == "Override"), None) or next((f for f in found if f[0] == "Physical"), None)
        if pick:
            w, h = int(pick[1]), int(pick[2])
            _SIZE[0] = (min(w, h), max(w, h))
            try:
                json.dump({"t": time.time(), "dev": DEV, "size": list(_SIZE[0])}, open(cache, "w", encoding="utf-8"))
            except Exception:
                pass
            return _SIZE[0]
    except Exception:
        pass
    _SIZE[0] = (int(_D["size"][0]), int(_D["size"][1]))
    return _SIZE[0]


def sx(v):
    """基准（1080 宽）下的横向像素 → 真实屏幕。"""
    return round(v * screen_size()[0] / REF_W)


def sy(v):
    """基准（2400 高）下的纵向像素 → 真实屏幕。"""
    return round(v * screen_size()[1] / REF_H)


def shot_scale():
    """压缩截图（--max-size 800，长边 800 像素）→ 真实像素的倍数：测试机 3.0，主力机 3.39。"""
    return screen_size()[1] / 800.0


def fg_pkg_adb():
    """只问 adb 的前台包名（mFocusedApp，0.1 秒，弹窗时也有所属 App）；屏幕熄着不信 adb（返回 "?"，让调用方去唤醒）。"""
    try:   # 同一条命令刚做完解锁检查（unlock.state 顺带读了 mFocusedApp）：直接用，省一次往返
        import unlock
        _pr = unlock.fresh_probe(DEV)
        _m = re.search(r"mFocusedApp=.*? u\d+ ([\w.]+)/", _pr) if _pr else None
        if _m:
            return _m.group(1)
    except Exception:
        pass
    try:
        r = subprocess.run([ADB, "-s", DEV, "shell", "dumpsys power | grep mWakefulness=; dumpsys window | grep mFocusedApp="],
                           capture_output=True, text=True, timeout=5)
        if "Awake" in r.stdout:
            m = re.search(r"mFocusedApp=.*? u\d+ ([\w.]+)/", r.stdout)
            if m:
                return m.group(1)
    except Exception:
        pass
    return "?"


def fg_pkg():
    """前台包名，读不到返回 "?"。先问 mobilecli（正常 0.3 秒）；弹窗菜单（PopupWindow，比如微信的加号菜单）在前台时它要等 5 秒才报
    「could not determine foreground app」，之后 ensure_awake 还会再等 3 秒，一条 back 就要 13 秒（2026-10-10 回归里量到）。
    所以只给它 2 秒，失败后屏幕亮着就问 adb 的 mFocusedApp（0.1 秒，弹窗时也有所属 App）；屏幕熄着不信 adb（让调用方去唤醒）。没装 mobilecli 直接问 adb。"""
    if os.environ.get("PHONELAB_FG_MOBILECLI") != "1":
        # 2026-10-31：mobilecli apps foreground 今天实测 0.8 秒（Tailscale 往返加它自己的进程），adb 的 mFocusedApp 一次 0.1 到 0.2 秒、弹窗时也有所属 App；
        # 先问 adb，屏幕熄着或读不到（返回 "?"）才走下面 mobilecli 的老办法。PHONELAB_FG_MOBILECLI=1 回老顺序（事后归因用）。
        p = fg_pkg_adb()
        if p != "?":
            return p
    if _MOBILECLI:
        try:
            _, p = run(["apps", "foreground"], timeout=2.0)
            m = re.search(r'"packageName": "([^"]+)"', p.stdout)
            if m:
                return m.group(1)
        except subprocess.TimeoutExpired:
            pass
    return fg_pkg_adb()


def est_tokens(s):
    ascii_n = sum(1 for c in s if ord(c) < 128)
    return round(ascii_n / 3.2 + (len(s) - ascii_n) * 1.0)


def png_size(path):
    with open(path, "rb") as f:
        head = f.read(24)
    return struct.unpack(">II", head[16:24])


def probe(label, shot=True):
    t_snap, p = run(["snapshot"])
    out = p.stdout
    failed = p.returncode != 0 or '"status": "error"' in out
    lines = [l for l in out.splitlines() if re.match(r"\s*@e\d+ ", l)]
    quoted = [l for l in lines if re.search(r'\] "', l)]
    content = [l for l in quoted if "systemui" not in l and not re.search(r'\[text\] ".*通知："', l)]
    r = {
        "label": label,
        "snapshot_s": round(t_snap, 1),
        "failed": failed,
        "nodes": len(lines),
        "text_nodes": len(quoted),
        "content_text_nodes": len(content),
        "snapshot_bytes": len(out.encode()),
        "snapshot_tokens": 0 if failed else est_tokens(out),
    }
    if failed:
        m = re.search(r'"error": "([^"]{0,90})', out + p.stderr)
        r["error"] = m.group(1) if m else "unknown"
    _, fgp = run(["apps", "foreground"])
    m2 = re.search(r'"packageName": "([^"]+)"', fgp.stdout)
    r["foreground"] = m2.group(1) if m2 else "?"
    if shot:
        path = os.path.join(SCRATCH, re.sub(r"[^\w.-]", "_", label) + ".png")
        t_shot, q = run(["screenshot", "--scale", "0.4", "--output", path])
        if os.path.exists(path):
            w, h = png_size(path)
            r.update(shot_s=round(t_shot, 1), shot_px=f"{w}x{h}", shot_tokens=round(w * h / 750))
    n = r["content_text_nodes"]
    r["verdict"] = "读取失败" if failed else ("树可用" if n >= 10 else ("稀疏" if n >= 1 else "树是空的，必须截图"))
    with open(os.path.join(SCRATCH, "probe.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(json.dumps(r, ensure_ascii=False))
    return r


def tap_text(*labels):
    """按 skill 的做法：读界面树，找文字完全匹配的节点，点它的 ref。找不到返回 False。"""
    _, p = run(["snapshot"])
    for lab in labels:
        m = re.search(r'(@e\d+) \[[^\]]+\] "' + re.escape(lab) + r'"', p.stdout)
        if m:
            run(["io", "tap", m.group(1)])
            return lab
    return False


def med(xs):
    return round(statistics.median(xs), 2)


def timed(name, args, n, store, gap=0.0):
    ts = []
    for _ in range(n):
        t, p = run(args)
        ts.append(t)
        time.sleep(gap)
    store[name] = {"n": n, "median_s": med(ts), "min_s": round(min(ts), 2), "max_s": round(max(ts), 2)}
    print(name, store[name])


def bench():
    res = {}
    timed("按键 HOME", ["io", "button", "HOME"], 5, res, 0.5)
    W, H = screen_size()
    if _D["key"] == "test":   # 「桌面空白处」只在测试机的桌面布局上成立；主力机同一位置（x 中线、y 75%）是「手机管家」图标，会打开它（2026-10-14 审计）
        timed("点击（桌面空白处）", ["io", "tap", f"{W // 2},{round(H * 0.75)}"], 5, res, 0.3)
    else:
        print(f"[bench] {_D['name']}的桌面布局和测试机不同，不做「点击桌面空白处」这一项（会点到图标）。")
    timed("启动 App（设置）", ["apps", "launch", "com.android.settings"], 3, res, 1.5)
    time.sleep(2)
    timed("读界面树（设置首页）", ["snapshot"], 3, res)
    timed("截图 0.4 倍", ["screenshot", "--scale", "0.4", "--output", f"{SCRATCH}/b1.png"], 3, res)
    timed("截图 原尺寸", ["screenshot", "--output", f"{SCRATCH}/b2.png"], 2, res)
    timed("上滑", ["io", "swipe", f"{W // 2},{round(H * 0.708)},{W // 2},{round(H * 0.417)}"], 3, res, 0.6)
    timed("下滑", ["io", "swipe", f"{W // 2},{round(H * 0.417)},{W // 2},{round(H * 0.708)}"], 3, res, 0.6)
    # 中文输入：点设置搜索框再输入
    t, p = run(["snapshot"])
    m = re.search(r'(@e\d+) \[[^\]]+\] "搜索" #android:id/input', p.stdout)
    if m:
        run(["io", "tap", m.group(1)])
        time.sleep(1.2)
        timed("输入中文 5 个字", ["io", "text", "小红书抖音"], 2, res, 0.5)
        timed("删除键", ["io", "button", "BACKSPACE"], 5, res, 0.2)
    run(["io", "button", "BACK"]); time.sleep(0.6)
    run(["io", "button", "BACK"]); time.sleep(0.6)
    run(["io", "button", "HOME"])
    json.dump(res, open(os.path.join(SCRATCH, "bench.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)


def survey(pkgs, wait=7):
    for pkg in pkgs:
        run(["io", "button", "HOME"]); time.sleep(1.0)
        t, p = run(["apps", "launch", pkg])
        time.sleep(wait)
        probe("app_" + pkg)
    run(["io", "button", "HOME"])


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "probe":
        probe(sys.argv[2] if len(sys.argv) > 2 else "page")
    elif cmd == "bench":
        bench()
    elif cmd == "survey":
        survey(sys.argv[2:])
    else:
        print(__doc__)
