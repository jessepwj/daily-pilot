#!/usr/bin/env python3
"""ocrd：常驻文字识别进程（macOS/Linux，unix socket；Windows 不用）。

为什么有它（2026-10-30 实测）：`bin/ocr` 每次是新进程，启动加 Vision 初始化就要约 0.14 秒（64 像素的图也要 0.143 秒，整屏图 0.254 秒）；
常驻的 `bin/ocr --serve` 整屏图只要约 0.11 秒。读屏每步至少一次 OCR，ph.py 每条命令又是新进程，所以放在一个跨进程常驻的守护里（和 jevd 一个思路）。
协议：一行进「fast|accurate<TAB>图片路径」，一行出（识别结果的 JSON 数组，或 {"error":"..."}）。权限 600；空闲 30 分钟自动退出；识别子进程卡住超过 12 秒就杀掉重起。
imgtools.run("ocr", ...) 会自动用它，连不上或出错就退回每次起新进程的老办法（PHONELAB_NO_OCRD=1 强制用老办法）。"""
import json, os, select, socket, socketserver, subprocess, sys, tempfile, threading, time

HERE = os.path.dirname(os.path.abspath(__file__))
BIN = os.path.join(HERE, "bin", "ocr")
SOCK = os.path.join(tempfile.gettempdir(), f"ocrd-{os.getuid()}.sock")
IDLE_EXIT = 1800
CALL_TIMEOUT = 12

lock = threading.Lock()
child = None
last_use = time.time()


def _start():
    global child
    child = subprocess.Popen([BIN, "--serve"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1)


def ask(line):
    global child
    with lock:
        if child is None or child.poll() is not None:
            _start()
        try:
            child.stdin.write(line + "\n")
            child.stdin.flush()
            r, _, _ = select.select([child.stdout], [], [], CALL_TIMEOUT)
            out = child.stdout.readline() if r else ""
        except Exception:
            out = ""
        if not out:
            try:
                child.kill()
            except Exception:
                pass
            child = None
            return json.dumps({"error": "ocr child failed"})
        return out.rstrip("\n")


class H(socketserver.StreamRequestHandler):
    def handle(self):
        global last_use
        try:
            line = self.rfile.readline().decode("utf-8").rstrip("\n")
        except Exception:
            return
        last_use = time.time()
        if line == "ping":
            out = "pong"
        elif "\t" not in line:
            out = json.dumps({"error": "bad request"})
        else:
            out = ask(line)
        try:
            self.wfile.write((out + "\n").encode("utf-8"))
        except Exception:
            pass


class S(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True


def idle_watch():
    while True:
        time.sleep(30)
        if time.time() - last_use > IDLE_EXIT:
            os._exit(0)


if __name__ == "__main__":
    if not os.path.isfile(BIN) or not hasattr(socket, "AF_UNIX"):
        sys.exit(1)
    try:  # 已经有一个在跑就退出
        c = socket.socket(socket.AF_UNIX); c.settimeout(1); c.connect(SOCK); c.close(); sys.exit(0)
    except OSError:
        pass
    if os.path.exists(SOCK):
        os.unlink(SOCK)
    srv = S(SOCK, H)
    os.chmod(SOCK, 0o600)
    threading.Thread(target=idle_watch, daemon=True).start()
    srv.serve_forever()
