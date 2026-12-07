#!/usr/bin/env python3
"""jevd：常驻的 Jev 连接保温进程（用 jev-ultrafast/.venv 的 python 跑，要 httpx[http2]）。

为什么要有它（2026-10-10 实测，见知识库《手机自动化实测边界与数据》第 16 节）：
  - ph.py 每条命令是一个新进程，每次都要重新建「代理隧道 + TLS」（0.4 到 1.2 秒）；
  - 即使连接还在，空闲几秒后下一个请求也会慢 0.7 到 1.2 秒（间隔 6 秒发请求：中位 1.0 到 1.5 秒，p90 近 2 秒）；
  - 常驻一个 HTTP/2 连接、活跃期间每 2 秒打一个心跳（GET /，只到 Cloudflare 边缘，不碰模型）后，同样间隔中位 0.29 秒。
连接方式照 browser-use/jev-ultrafast 的 model.py：模块级 httpx.Client(http2=True)。

协议：unix socket（<临时目录>/jevd-<uid>.sock，权限 600；Windows 没有 unix socket，不用本进程），一行 JSON 进、一行 JSON 出：
  {"op":"post","body":{...}}  → 代发到 https://api.typesafe.ai/v1/systemone，回 {"status":200,"json":{...}} 或 {"error":"..."}
  {"op":"warm"}               → 立刻建连并开始心跳
  {"op":"stat"}               → 回 {"pings":..,"posts":..,"up_s":..}
密钥只在本进程内存里用（prconfig.secret("TYPESAFE_API_KEY")：环境变量或 secrets.env），不打印、不写文件、不回给客户端。
只往固定网址转发。空闲 30 分钟自动退出；活跃判定：最近 10 分钟内有 post 或 warm 才打心跳。
"""
import json, os, socket, socketserver, sys, tempfile, threading, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import prconfig  # noqa: E402

if not hasattr(socket, "AF_UNIX") or not hasattr(os, "getuid"):  # Windows：没有 unix socket，jev.py 那边会直接自己建连接
    sys.exit("jevd 只在 macOS/Linux 上用（需要 unix socket）。")

import httpx  # noqa: E402

SOCK = os.path.join(tempfile.gettempdir(), f"jevd-{os.getuid()}.sock")  # 和 jev.py 的 DAEMON_SOCK 同一个
URL = "https://api.typesafe.ai/v1/systemone"
PING = "https://api.typesafe.ai/"
BEAT = 2.0          # 心跳间隔（秒）
ACTIVE = 600        # 最近多少秒内有使用才打心跳
IDLE_EXIT = 1800    # 空闲多少秒后进程自己退出

CLIENT = httpx.Client(http2=True, timeout=40)   # 代理走环境变量 HTTPS_PROXY（httpx 默认读）
# 带图的请求（上传 80 到 160 KB）改走 HTTP/1.1 长连接：同一条链路上 HTTP/2 的发送窗口小（约 64KB），上传要等好几次窗口更新，
# 实测同一张 119KB 的图 HTTP/2 中位 2.06 秒、HTTP/1.1 直连 0.55 秒（2026-10-30，见知识库 Jev-Omni 页）；文字请求很小，仍走上面的 HTTP/2
CLIENT_IMG = httpx.Client(http2=False, timeout=40)
T0 = time.time()
last_use = time.time()
stats = {"pings": 0, "posts": 0, "ping_fail": 0}


def key():
    return prconfig.secret("TYPESAFE_API_KEY")


KEY = key()


def beat():
    while True:
        time.sleep(BEAT)
        if time.time() - last_use > IDLE_EXIT:
            os._exit(0)
        if time.time() - last_use > ACTIVE:
            continue
        try:
            CLIENT.get(PING, timeout=10)
            CLIENT_IMG.get(PING, timeout=10)   # 两条连接都保温
            stats["pings"] += 1
        except Exception:
            stats["ping_fail"] += 1


class H(socketserver.StreamRequestHandler):
    def handle(self):
        global last_use
        try:
            req = json.loads(self.rfile.readline())
        except Exception:
            return
        op = req.get("op")
        last_use = time.time()
        if op == "warm":
            try:
                CLIENT.get(PING, timeout=15)
                CLIENT_IMG.get(PING, timeout=15)
                out = {"ok": True}
            except Exception as e:
                out = {"error": type(e).__name__}
        elif op == "stat":
            out = {**stats, "up_s": round(time.time() - T0)}
        elif op == "post":
            try:
                hdr = {"Authorization": f"Bearer {KEY}"}
                if req.get("images"):  # 带图的请求（assets）要这个请求头，只转发这一个，别的头不收
                    hdr["TypeSafe-Danger-Zone-Images"] = "true"
                r = (CLIENT_IMG if req.get("images") else CLIENT).post(URL, json=req["body"], headers=hdr)
                stats["posts"] += 1
                try:
                    out = {"status": r.status_code, "json": r.json()}
                except Exception:
                    out = {"status": r.status_code, "text": r.text[:300].replace(KEY, "[REDACTED]")}
            except Exception as e:
                out = {"error": type(e).__name__}
        else:
            out = {"error": "bad op"}
        try:
            self.wfile.write((json.dumps(out, ensure_ascii=False) + "\n").encode())
        except Exception:
            pass


class S(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True


if __name__ == "__main__":
    if not KEY:
        sys.exit("没找到 TYPESAFE_API_KEY")
    try:  # 已经有一个在跑就退出
        c = socket.socket(socket.AF_UNIX); c.settimeout(1); c.connect(SOCK); c.close(); sys.exit(0)
    except OSError:
        pass
    if os.path.exists(SOCK):
        os.unlink(SOCK)
    srv = S(SOCK, H)
    os.chmod(SOCK, 0o600)
    threading.Thread(target=beat, daemon=True).start()
    srv.serve_forever()
