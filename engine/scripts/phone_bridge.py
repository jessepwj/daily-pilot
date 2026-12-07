#!/usr/bin/env python3
"""phone_bridge：电脑端访问手机伴侣 App PcBridge（18765 端口）的通用无线桥接模块。

当 ADB 5555 端口不可用（如出门在外纯 5G + Tailscale 下重启）时，通过本模块继续：
- 调用 App 的 Ctl 控制接口（status / health / rec / confirm / files / ...）
- 拉取 App files/ 下的录音（rec/）、时间线/通知/定位（timeline/notif/events/...）
- 写入确认元数据（confirmed/app_pull.txt、mac_seen.json）

令牌存放在 ~/.config/personal-record/bridge_tokens.json（权限 0600），不进代码仓库。
"""
import concurrent.futures
import json
import os
import re
import secrets
import stat
import subprocess
import urllib.error
import urllib.parse
import urllib.request

import phone_conf as PC
import prconfig

DEFAULT_PORT = 18765
TOKENS_FILE = os.path.expanduser("~/.config/personal-record/bridge_tokens.json")


def _phone_id(phone_id=None):
    return phone_id or os.environ.get("PHONE_ID") or "main"


def _load_all():
    if not os.path.exists(TOKENS_FILE):
        return {}
    try:
        with open(TOKENS_FILE, encoding="utf-8") as f:
            d = json.load(f)
            return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _save_all(data):
    os.makedirs(os.path.dirname(TOKENS_FILE), exist_ok=True)
    tmp = TOKENS_FILE + f".{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    try:
        os.chmod(tmp, stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        pass
    os.replace(tmp, TOKENS_FILE)


def get_entry(phone_id=None):
    pid = _phone_id(phone_id)
    e = _load_all().get(pid)
    return e if isinstance(e, dict) else {}


def has_token(phone_id=None):
    return len(str(get_entry(phone_id).get("token", "")).strip()) >= 16


def _http_json(host, port, token, path, method="GET", body=None, timeout=8.0):
    url = f"http://{host}:{port}{path}"
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    headers = {"X-Bridge-Token": token}
    if data is not None:
        headers["Content-Type"] = "application/json; charset=utf-8"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
        obj = json.loads(raw)
        return obj if isinstance(obj, dict) else {"ok": True, "data": obj}


def _probe_host(host, port, token, timeout=1.8):
    try:
        res = _http_json(host, port, token, "/ping", method="GET", timeout=timeout)
        if res.get("ok") and res.get("bridge"):
            return res
    except Exception:
        pass
    return None


def _arp_lan_candidates():
    try:
        r = subprocess.run(["arp", "-a"], capture_output=True, text=True, timeout=4)
        ips = re.findall(r"\b(?:192\.168\.\d+\.\d+|10\.\d+\.\d+\.\d+|172\.(?:1[6-9]|2\d|3[01])\.\d+\.\d+)\b", r.stdout)
        seen, out = set(), []
        for ip in ips:
            if ip.endswith(".255") or ip.endswith(".0") or ip in seen:
                continue
            seen.add(ip)
            out.append(ip)
        return out[:48]
    except Exception:
        return []


def resolve(phone_id=None, timeout=2.0, allow_arp=True):
    """查找当前可达的 PcBridge 端点，返回 {ok, host, port, token, ping}。"""
    pid = _phone_id(phone_id)
    entry = get_entry(pid)
    token = str(entry.get("token", "")).strip()
    port = int(entry.get("port") or DEFAULT_PORT)
    if len(token) < 16:
        return {"ok": False, "error": f"设备 {pid} 尚未配对 bridge_token（请先在 ADB 在线时运行 app.py bridge pair）"}

    d = PC.device(required=False) or {}
    candidates = []
    lan_cfg = str(d.get("lan") or "").split(":")[0].strip()
    for h in (lan_cfg, str(entry.get("lan_ip") or "").strip(), str(d.get("ts_ip") or "").strip()):
        if h and h not in candidates:
            candidates.append(h)

    for h in candidates:
        ping = _probe_host(h, port, token, timeout=timeout)
        if ping:
            return {"ok": True, "host": h, "port": port, "token": token, "ping": ping}

    if allow_arp:
        arp_ips = [ip for ip in _arp_lan_candidates() if ip not in candidates]
        if arp_ips:
            with concurrent.futures.ThreadPoolExecutor(max_workers=min(16, len(arp_ips))) as ex:
                futs = {ex.submit(_probe_host, ip, port, token, 1.0): ip for ip in arp_ips}
                for fut in concurrent.futures.as_completed(futs):
                    ping = fut.result()
                    if ping:
                        ip = futs[fut]
                        all_d = _load_all()
                        cur = dict(all_d.get(pid) or {})
                        cur["lan_ip"] = ip
                        all_d[pid] = cur
                        _save_all(all_d)
                        return {"ok": True, "host": ip, "port": port, "token": token, "ping": ping}

    return {"ok": False, "error": f"设备 {pid} 的 PcBridge 不可达（尝试过 {candidates}）"}


def ctl(method, arg=None, phone_id=None, timeout=15.0):
    ep = resolve(phone_id=phone_id)
    if not ep.get("ok"):
        raise RuntimeError(ep.get("error", "bridge unreachable"))
    body = {"method": method}
    if arg is not None:
        body["arg"] = arg
    return _http_json(ep["host"], ep["port"], ep["token"], "/ctl", method="POST", body=body, timeout=timeout)


def list_files(rel_dir="", need_sha=False, phone_id=None, timeout=60.0):
    ep = resolve(phone_id=phone_id)
    if not ep.get("ok"):
        raise RuntimeError(ep.get("error", "bridge unreachable"))
    q = urllib.parse.urlencode({"dir": rel_dir, "sha": "1" if need_sha else "0"})
    res = _http_json(ep["host"], ep["port"], ep["token"], f"/files?{q}", method="GET", timeout=timeout)
    if not res.get("ok"):
        raise RuntimeError(res.get("error", "list_files failed"))
    return res


def pull_file(rel_path, local_path, offset=0, phone_id=None, timeout=600.0):
    ep = resolve(phone_id=phone_id)
    if not ep.get("ok"):
        return False, ep.get("error", "bridge unreachable")
    q = urllib.parse.urlencode({"path": rel_path, "offset": str(max(0, int(offset)))})
    url = f"http://{ep['host']}:{ep['port']}/file?{q}"
    req = urllib.request.Request(url, headers={"X-Bridge-Token": ep["token"]}, method="GET")
    os.makedirs(os.path.dirname(os.path.abspath(local_path)), exist_ok=True)
    tmp = local_path + f".{os.getpid()}.part"
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(req, timeout=timeout) as resp, open(tmp, "wb") as out:
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                out.write(chunk)
        os.replace(tmp, local_path)
        return True, ""
    except Exception as e:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
        return False, str(e)


def write_meta(rel_path, content, phone_id=None, timeout=20.0):
    ep = resolve(phone_id=phone_id)
    if not ep.get("ok"):
        raise RuntimeError(ep.get("error", "bridge unreachable"))
    res = _http_json(
        ep["host"],
        ep["port"],
        ep["token"],
        "/write-meta",
        method="POST",
        body={"path": rel_path, "content": content},
        timeout=timeout,
    )
    if not res.get("ok"):
        raise RuntimeError(res.get("error", "write_meta failed"))
    return res


def pair(dev, phone_id=None, port=DEFAULT_PORT):
    """通过在线 ADB 生成并写入 32 位随机口令，保存本机并验证 18765 端口连通。"""
    import base64

    pid = _phone_id(phone_id)
    adb = prconfig.tool("adb")
    auth = PC.app_authority()
    entry = get_entry(pid)
    token = str(entry.get("token") or "").strip()
    if len(token) < 16:
        token = secrets.token_hex(16)

    patch = json.dumps({"bridge_token": token, "bridge_port": int(port)}, ensure_ascii=False)
    cmd = f"content call --uri content://{auth} --method set_config --arg '{patch}'"
    r = subprocess.run([adb, "-s", dev, "shell", cmd], capture_output=True, text=True, timeout=20)
    out = (r.stdout or "") + (r.stderr or "")
    m = re.search(r"b64=([A-Za-z0-9+/=]+)", out)
    if not m:
        raise RuntimeError(f"写入 bridge_token 失败：{out.strip()[:200]}")
    obj = json.loads(base64.b64decode(m.group(1)).decode("utf-8"))
    if not obj.get("ok"):
        raise RuntimeError(f"set_config 返回失败：{obj}")

    lan_ip = ""
    try:
        ri = subprocess.run([adb, "-s", dev, "shell", "ip -4 addr show wlan0"], capture_output=True, text=True, timeout=8)
        mi = re.search(r"inet\s+(\d+\.\d+\.\d+\.\d+)/", ri.stdout or "")
        if mi:
            lan_ip = mi.group(1)
    except Exception:
        pass

    all_d = _load_all()
    entry_new = {"token": token, "port": int(port)}
    if lan_ip:
        entry_new["lan_ip"] = lan_ip
    all_d[pid] = entry_new
    _save_all(all_d)

    ep = resolve(phone_id=pid, timeout=3.0)
    if not ep.get("ok"):
        raise RuntimeError(f"已写入口令但无线桥接未连通：{ep.get('error')}")
    return ep
