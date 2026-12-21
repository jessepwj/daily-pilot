#!/usr/bin/env python3
"""按需起的快截图 + 点击通道（plfd）。设计要点：能省资源就省，出一点问题就退回 mobilecli。

手机上不常驻任何东西：第一次要截图或点击时，用 adb 把 12KB 的 jar 推上去、用 app_process 以 shell 身份起一个小进程，
只听手机本机 127.0.0.1 的随机端口，第一帧必须是随机口令；只认 ping/info/screenshot/tap/swipe/key/quit 七个命令；
空闲 90 秒自己退出（--idle），也可以 `fastdev.py stop` 立刻停。不连 UiAutomation（所以不和别的工具抢那一个名额），不开视频流。
截图走 VirtualDisplay 镜像（来自 Handsets，MIT），点击走 InputManager.injectInputEvent。
源码和构建：android/plfd/（build.sh）。开关：PHONELAB_FASTDEV=0 关闭，全部走 mobilecli。

  fastdev.py status | ping | shot [文件] [q] | stop | bench [次数]

编程用：fastdev.shot(path, quality=90) / tap(x, y) / swipe(...) / key("BACK")；出错抛 FastdevError，调用方退回老办法。
"""
import os, secrets, socket, struct, subprocess, sys, threading, time, json, hashlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import phonelab as P  # noqa: E402

ENABLED = os.environ.get("PHONELAB_FASTDEV", "1") != "0"
JAR = os.path.join(P.ROOT, "android", "plfd", "out", "plfd.jar")
STATE = os.path.join(P.SCRATCH, "fastdev_state.json")
REMOTE_DIR = "/data/local/tmp"
IDLE_S = int(os.environ.get("PHONELAB_FASTDEV_IDLE", "90"))
OP_TIMEOUT = 4.0
BLANK_BYTES = 16000     # 整屏 JPEG q90 小于这个字节数 = 几乎纯黑（全黑图约 12KB，真实页面一般 60KB 以上）：不信，退回 mobilecli
FAIL_FILE = os.path.join(P.SCRATCH, "fastdev_fail.json")
FAIL_COOLDOWN = 120    # 起不来或出错后这段时间内不再试，直接走 mobilecli


class FastdevError(RuntimeError):
    pass


class StartError(FastdevError):
    """起不来或连不上（和「手机没画面可截」这类单次失败区分开：这种要冷却一阵子，别每次都白试）。"""




def _adb(*a, timeout=15):
    return subprocess.run([P.ADB, "-s", P.DEV, *a], capture_output=True, text=True, timeout=timeout)


_SHA = []


def _sha8():
    if not _SHA:
        _SHA.append(hashlib.sha256(open(JAR, "rb").read()).hexdigest()[:8])
    return _SHA[0]


def _frame(sock, payload: bytes):
    sock.sendall(struct.pack(">I", len(payload)) + payload)


def _read(sock, n):
    buf = b""
    while len(buf) < n:
        c = sock.recv(n - len(buf))
        if not c:
            raise FastdevError("连接断开")
        buf += c
    return buf


def _recv_frame(sock):
    n = struct.unpack(">I", _read(sock, 4))[0]
    if n > 64 * 1024 * 1024:
        raise FastdevError("响应过大")
    return _read(sock, n)


def _load():
    try:
        return json.load(open(STATE, encoding="utf-8"))
    except Exception:
        return {}


def _connect(st):
    s = socket.create_connection(("127.0.0.1", st["local"]), timeout=OP_TIMEOUT)
    s.settimeout(OP_TIMEOUT)
    s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    _frame(s, st["token"].encode())
    if _recv_frame(s) != b"ok":
        s.close()
        raise StartError("口令不对")
    return s


def start():
    """推 jar（版本不同才推）→ 起进程 → adb forward → 认证。返回连好的 socket。"""
    if not os.path.exists(JAR):
        raise StartError("没有 plfd.jar（先到 android/plfd 里 ./build.sh）")
    sha = _sha8()
    remote = f"{REMOTE_DIR}/plfd-{sha}.jar"
    if _adb("shell", f"ls {remote}").returncode != 0:
        r = _adb("push", JAR, remote, timeout=30)
        if r.returncode != 0:
            raise StartError("推 jar 失败: " + (r.stderr or r.stdout)[-200:])
        _adb("shell", f"chmod 644 {remote}; ls {REMOTE_DIR}/plfd-*.jar | grep -v {sha} | xargs rm -f")
    old = _load()
    if old.get("local"):                      # 上一个助手早退了，它留下的转发清掉，别越攒越多
        _adb("forward", "--remove", f"tcp:{old['local']}")
    token = secrets.token_hex(12)
    port = 30000 + secrets.randbelow(30000)
    dbg = "PLFD_DEBUG=1 " if os.environ.get("PHONELAB_FASTDEV_DEBUG") == "1" else ""
    cmd = (f"{dbg}CLASSPATH={remote} nohup app_process /system/bin --nice-name=plfd pl.fastdev.Main "
           f"--port={port} --token={token} --idle={IDLE_S} >{REMOTE_DIR}/plfd.log 2>&1 &")
    _adb("shell", cmd)
    r = _adb("forward", "tcp:0", f"tcp:{port}")
    if r.returncode != 0 or not r.stdout.strip().isdigit():
        raise StartError("adb forward 失败: " + (r.stderr or r.stdout)[-200:])
    st = {"local": int(r.stdout.strip()), "remote": port, "token": token, "t": time.time(), "jar": sha}
    json.dump(st, open(STATE, "w", encoding="utf-8"))
    os.chmod(STATE, 0o600)
    last = None
    for _ in range(40):                      # 最多等约 4 秒起来
        try:
            return _connect(st)
        except Exception as e:
            last = e
            time.sleep(0.1)
    log = _adb("shell", f"tail -5 {REMOTE_DIR}/plfd.log").stdout.strip()
    raise StartError(f"起不来: {last} | {log[-300:]}")


_session = False      # go 这类连续操作开头置位：允许现起；否则只用已经在跑的（单条命令不值得为它起一个）
_tl = threading.local()      # 每个线程一条连接：后台复核读和主读的截图能同时发给手机，不排队
_start_lock = threading.Lock()


def session_begin():
    """连续操作（go）开头调用：此后第一次截图或点击会按需把助手起起来。起动放后台线程，和预检、读屏并行。"""
    global _session
    _session = True
    if available():
        threading.Thread(target=_warm_bg, daemon=True).start()


def _alive():
    st = _load()
    return bool(st.get("local")) and time.time() - st.get("t", 0) < 86400 and st.get("jar") == _sha8()


def _warm_bg():
    """后台线程：没在跑就起（推 jar、起进程、转发、认证），再让它先建好镜像。前台调用从不等起动，没好就先走 mobilecli。"""
    try:
        with _start_lock:
            if not _alive() or not _try_connect(_load()):
                if _load().get("local") and _load().get("jar") != _sha8():
                    stop()        # 旧版本的助手还活着：让它退出，再起新的
                _tl.sock = start()
        call("warm")
    except StartError:
        mark_failed()
    except Exception:
        pass


def _try_connect(st):
    try:
        _tl.sock = _connect(st)
        return True
    except StartError:
        raise
    except Exception:
        if time.time() - st.get("t", 0) > 6:      # 刚起的头几秒连不上是还没起好；之后连不上就是它已经空闲退出了，状态文件作废
            try:
                os.remove(STATE)
            except OSError:
                pass
        return False


def _sock_get():
    s = getattr(_tl, "sock", None)
    if s is not None:
        return s
    if _alive() and _try_connect(_load()):
        return _tl.sock
    raise FastdevError("助手没在跑或还在起（前台不等它，走老办法）")


def _blocked():
    try:
        return time.time() - json.load(open(FAIL_FILE, encoding="utf-8"))["t"] < FAIL_COOLDOWN
    except Exception:
        return False


def mark_failed():
    try:
        json.dump({"t": time.time()}, open(FAIL_FILE, "w"))
    except Exception:
        pass


def available():
    return ENABLED and bool(P.DEV) and os.path.exists(JAR) and not _blocked()


def _drop():
    s = getattr(_tl, "sock", None)
    _tl.sock = None
    try:
        if s:
            s.close()
    except Exception:
        pass


def call(cmd: str) -> bytes:
    for attempt in (0, 1):
        try:
            s = _sock_get()
            _frame(s, cmd.encode())
            out = _recv_frame(s)
            if out.startswith(b"ERR:") and len(out) < 300:
                raise FastdevError(out.decode(errors="replace"))
            return out
        except StartError:
            raise
        except FastdevError as e:
            if "连接断开" not in str(e):
                raise
            _drop()
            if attempt:
                raise
        except Exception as e:
            _drop()
            if attempt:
                raise FastdevError(f"{type(e).__name__}: {e}")
    raise FastdevError("未知")


def ping():
    return call("ping") == b"pong"


def shot(path, quality=90, fmt="jpeg", max_edge=None):
    """整屏截图存成 path，返回字节数；同时把这张图对应的帧号记在 last_seq（线程内）。"""
    if fmt == "jpeg" and not max_edge:
        data = call(f"shot2 max=1 q={quality}")
        if data.startswith(b"ERR:"):
            raise FastdevError(data.decode(errors="replace"))
        _tl.last_seq = struct.unpack(">q", data[:8])[0]
        data = data[8:]
    else:
        cmd = f"screenshot max=1 q={quality} fmt={fmt}" if not max_edge else f"screenshot size={max_edge} q={quality} fmt={fmt}"
        data = call(cmd)
        _tl.last_seq = None
    min_bytes = 2500 if max_edge else BLANK_BYTES
    if len(data) < min_bytes and fmt == "jpeg":
        raise FastdevError(f"截图只有 {len(data)} 字节（画面几乎全黑或没有帧：灭屏、安全窗口），交给 mobilecli 截")
    tmp = path + ".part"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, path)
    return len(data)


def take_tap_seq(max_age=3.0):
    """取走（只能用一次）最近一次点击/滑动/按键前的帧号；没有、太久以前、镜像没开都返回 -1。"""
    sq, t = getattr(_tl, "tap_seq", -1), getattr(_tl, "tap_t", 0)
    _tl.tap_seq = -1
    return sq if sq >= 0 and time.time() - t <= max_age else -1


def last_shot_seq():
    return getattr(_tl, "last_seq", None)


def reset_shot_seq():
    _tl.last_seq = None


def _seq_of(out):
    parts = out.split()
    return int(parts[1]) if len(parts) > 1 and parts[1].lstrip("-").isdigit() else -1


def tap(x, y):
    """点击。返回点之前的帧号（-1 = 镜像没开，没法按画面判稳定）。"""
    _tl.tap_seq, _tl.tap_t = _seq_of(call(f"tap x={int(x)} y={int(y)}").decode()), time.time()
    return _tl.tap_seq


def swipe(x1, y1, x2, y2, dur=300):
    _tl.tap_seq, _tl.tap_t = _seq_of(call(f"swipe x1={int(x1)} y1={int(y1)} x2={int(x2)} y2={int(y2)} dur={int(dur)}").decode()), time.time()
    return _tl.tap_seq


def key(name):
    _tl.tap_seq, _tl.tap_t = _seq_of(call(f"key {name}").decode()), time.time()
    return _tl.tap_seq


def seq():
    """当前帧号（屏幕上有东西变了才会有新帧）；-1 = 镜像没开。"""
    return int(call("seq"))


def wait_idle(seq0, first_ms=700, idle_ms=150, timeout_ms=3000):
    """在手机上等：帧号超过 seq0（屏幕变过）后又连续 idle_ms 没有新帧 = 画面停了。返回 (状态, 已等毫秒, 当前帧号)；
    状态 stable / nochange（first_ms 内一帧新画面都没有）/ timeout / nomirror。"""
    st, el, fr = call(f"idle seq={int(seq0)} first={int(first_ms)} idle={int(idle_ms)} timeout={int(timeout_ms)}").decode().split()
    return st, int(el), int(fr)


def stop():
    if not _load() and getattr(_tl, "sock", None) is None:
        return
    try:
        call("quit")
    except Exception:
        pass
    _drop()
    st = _load()
    if st.get("local"):
        _adb("forward", "--remove", f"tcp:{st['local']}")
    try:
        os.remove(STATE)
    except OSError:
        pass


def main():
    a = sys.argv[1:] or ["status"]
    if a[0] == "status":
        st = _load()
        print(json.dumps({k: v for k, v in st.items() if k != "token"}), "enabled" if ENABLED else "disabled")
    elif a[0] == "ping":
        t = time.time(); ok = ping(); print(ok, f"{time.time() - t:.3f}s")
    elif a[0] == "shot":
        p = a[1] if len(a) > 1 else os.path.join(P.SCRATCH, "fastdev_shot.jpg")
        t = time.time(); n = shot(p, int(a[2]) if len(a) > 2 else 90); print(p, n, f"{time.time() - t:.3f}s")
    elif a[0] == "stop":
        stop(); print("stopped")
    else:
        print(__doc__)


if __name__ == "__main__":
    import phone_mirror
    phone_mirror.guard(P.DEV, P.ADB)     # 强制投屏：命令行入口（shot 等）也要先过闸门
    main()
