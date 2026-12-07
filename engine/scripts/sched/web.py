"""web：本地网页服务（tl/serve.py）端口上跑的是不是自己这份 Daily Pilot。

`daily-pilot full status`、`page`、`doctor` 共用。只发一个 GET /api/health（服务自己回 app 和数据目录指纹），不写任何东西。
状态：down 没人听这个端口；mine 是这份数据的 Daily Pilot 网页服务；other 端口被占了但不是（别的程序，或另一份数据目录的 Daily Pilot）。
"""
from __future__ import annotations

import http.client
import json
import socket

import prconfig


def probe(host: str, port: int, data_root: str, timeout: float = 2.0) -> tuple:
    """返回 (状态, 说明)。说明只在 other 时有内容（说清占端口的是什么）。"""
    try:
        conn = http.client.HTTPConnection(host, port, timeout=timeout)
        conn.request("GET", "/api/health")
        resp = conn.getresponse()
        body = resp.read(4096)
        conn.close()
    except (ConnectionRefusedError, socket.timeout, TimeoutError):
        return "down", ""
    except OSError as e:
        # 连不上（拒绝、不可达）算没人听；连上了却半路断开/回了不是 HTTP 的东西，算被别的程序占了
        if isinstance(e, (ConnectionResetError, BrokenPipeError)):
            return "other", f"{host}:{port} 上有程序在听，但它不是 Daily Pilot 的网页服务（连接被它掐断）"
        return "down", ""
    except http.client.HTTPException:
        return "other", f"{host}:{port} 上有程序在听，但它回的不是 HTTP，不是 Daily Pilot 的网页服务"
    try:
        d = json.loads(body.decode("utf-8", "replace"))
    except ValueError:
        d = None
    if not isinstance(d, dict) or d.get("app") != "rizhi-tl":
        return "other", (f"{host}:{port} 被别的程序占着了（它对 /api/health 的回答不是 Daily Pilot 网页服务的，HTTP {resp.status}；旧版 Daily Pilot 的网页服务也会这样）")
    if d.get("root") != prconfig.data_root_id(data_root):
        return "other", f"{host}:{port} 上是另一份 Daily Pilot 的网页服务（数据目录和这份配置的不一样）"
    return "mine", ""
