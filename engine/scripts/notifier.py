#!/usr/bin/env python3
"""notifier：Daily Pilot 的统一消息出口（配置 notify.kind：none | file | lark）。所有往外发消息的脚本都走这里，不再各自拼 lark-cli 命令。

  none   不发，只在 <state_dir>/notify.log 记一行（告警会无声，不推荐）。
  file   缺省。消息追加写进数据目录 <paths.outbox>/<日期>.jsonl，同时重画网页 <时间线>/html/messages.html（网页服务里打开 /messages.html 就能看到）；不外发。
  lark   发飞书（lark-cli，bot 身份）：notify.lark.chat_id（单聊）优先，没配用 notify.lark.owner_open_id；profile 空就不带 --profile。

用法（别的脚本里）：
  import notifier
  res = notifier.send(text, key)                     # 发一条；key = 幂等键（同一个 key 在 file 里不重复写，在 lark 里由飞书去重）。返回 lark 风格的 dict：
                                                     #   {"ok": 成功与否, "kind": "file", "data": {"message_id": …}, "error": 失败原因, "note": 一句话说明（可直接写日志）}
  ok, note = notifier.alert(text, key)               # 告警：key 后面自动加分钟戳；返回 (成功与否, 一句话说明)
  res = notifier.send(text, key, files=[path, …])    # 带附件（lark 发文件消息；file 把文件拷进 outbox 并在页面里列出）
  notifier.lark(*args, profile=…)                    # 低层：直接调 lark-cli（读飞书消息用），只在 kind=lark 时有意义；返回解析好的 JSON dict
  notifier.kind()                                    # 当前通道名

命令行：python3 notifier.py --dry-run "文字"   只打印会怎么发（lark 打印命令行，不发）；python3 notifier.py "文字"  真发一条测试消息。
"""
import argparse
import datetime as dt
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import prconfig  # noqa: E402

KINDS = ("none", "file", "lark")
_UNSET = object()
KEEP_PAGE = 300                  # messages.html 里最多放多少条（最新的在最上面）
READ_DAYS = 60                   # 画页面时往回读多少天的 outbox


def kind():
    k = str(prconfig.get("notify.kind") or "file").strip().lower()
    return k if k in KINDS else "file"


def _state_dir():
    return prconfig.path("paths.state_dir")


def outbox():
    return prconfig.path("paths.outbox")


def page_path():
    return os.path.join(prconfig.path("paths.tl_root"), "html", "messages.html")


def _log(msg):
    """none 通道和各通道出错时的记录：<state_dir>/notify.log（写不进去就算了，不能因为记日志把主流程搞崩）。"""
    try:
        d = _state_dir()
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "notify.log"), "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")
    except OSError:
        pass


# ---------------------------------------------------------------- lark
def lark_argv(*args, profile=_UNSET):
    """lark-cli 的命令行。profile 不给 = 配置里的 notify.lark.profile（空就不带 --profile）；显式传 None / "" = 不带。"""
    prof = prconfig.get("notify.lark.profile") if profile is _UNSET else profile
    return [prconfig.tool("lark_cli"), *(["--profile", prof] if prof else []), *args]


def lark(*args, profile=_UNSET, timeout=120):
    """调 lark-cli，返回解析好的 JSON；起不来或输出不是 JSON 返回 {"ok": False, "error": …}。cwd 用临时目录（附件只认 cwd 相对路径）。"""
    try:
        r = subprocess.run(lark_argv(*args, profile=profile), cwd=tempfile.gettempdir(), capture_output=True, text=True, timeout=timeout)
    except (subprocess.TimeoutExpired, OSError) as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}
    try:
        return json.loads(r.stdout)
    except json.JSONDecodeError:
        return {"ok": False, "error": (r.stdout + r.stderr)[:300]}


def lark_target():
    """发给谁：["--chat-id", …] 或 ["--user-id", …]；都没配返回 []。"""
    chat = (prconfig.get("notify.lark.chat_id") or "").strip()
    if chat and prconfig.PLACEHOLDER not in chat:
        return ["--chat-id", chat]
    uid = (prconfig.get("notify.lark.owner_open_id") or "").strip()
    if uid and prconfig.PLACEHOLDER not in uid:
        return ["--user-id", uid]
    return []


def _send_lark(text, key, files, timeout):
    tgt = lark_target()
    if not tgt:
        err = "notify.kind=lark，但 notify.lark.chat_id 和 notify.lark.owner_open_id 都没配；在 ~/.config/personal-record/config.json 里配其中一个（chat_id 优先），或把 notify.kind 改成 file"
        return {"ok": False, "kind": "lark", "error": err, "note": "飞书消息没发出去：" + err}
    cmd = ["im", "+messages-send", "--as", prconfig.get("notify.lark.as") or "bot", *tgt, "--markdown", text]
    if key:
        cmd += ["--idempotency-key", key]
    res = lark(*cmd, timeout=timeout)
    res["kind"] = "lark"
    mid = (res.get("data") or {}).get("message_id")
    res["ok"] = bool(mid) and res.get("ok", True) is not False
    for path in files or ():          # 附件：复制到临时目录，用 ./文件名 发（lark-cli 只认 cwd 相对路径）
        with tempfile.TemporaryDirectory(prefix="notifier-") as td:
            name = os.path.basename(path)
            shutil.copyfile(path, os.path.join(td, name))
            r2 = subprocess.run(lark_argv("im", "+messages-send", "--as", prconfig.get("notify.lark.as") or "bot", *tgt, "--file", "./" + name,
                                          *(["--idempotency-key", key + "-file"] if key else [])), cwd=td, capture_output=True, text=True, timeout=timeout)
            try:
                res.setdefault("files", []).append(bool((json.loads(r2.stdout).get("data") or {}).get("message_id")))
            except (ValueError, AttributeError):
                res.setdefault("files", []).append(False)
    res["note"] = "飞书消息已发" if res["ok"] else f"飞书消息没发出去：{str(res.get('error') or res)[:200]}"
    if not res["ok"]:
        res.setdefault("error", res["note"])
        _log(res["note"])
    return res


# ---------------------------------------------------------------- file
def _read_day(path):
    out = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    pass
    except OSError:
        pass
    return out


def messages(days=READ_DAYS, limit=KEEP_PAGE):
    """outbox 里最近的消息，新的在前。"""
    box = outbox()
    if not box or not os.path.isdir(box):
        return []
    names = sorted((n for n in os.listdir(box) if re.fullmatch(r"\d{4}-\d{2}-\d{2}\.jsonl", n)), reverse=True)[:days]
    out = []
    for n in names:
        out += reversed(_read_day(os.path.join(box, n)))
        if len(out) >= limit:
            break
    return out[:limit]


_URL = re.compile(r"(https?://[^\s<>）)」]+)")


def _md_line(line):
    s = html.escape(line)
    s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
    s = _URL.sub(lambda m: f'<a href="{m.group(1)}">{m.group(1)}</a>', s)
    return s


def render_page(msgs):
    """messages.html 的内容（单文件，不引外部资源）。"""
    cards = []
    for m in msgs:
        body = "<br>\n".join(_md_line(l) for l in str(m.get("text", "")).splitlines())
        files = "".join(f'<div class="f">附件：{html.escape(f.get("name", ""))}（{html.escape(f.get("path", ""))}）</div>' for f in m.get("files", []) if isinstance(f, dict))
        cards.append(f'<div class="m"><div class="t">{html.escape(str(m.get("time", ""))[:19].replace("T", " "))}</div><div class="b">{body}</div>{files}</div>')
    empty = '<p class="e">还没有消息。</p>' if not cards else ""
    return ("<!doctype html><html lang=\"zh\"><head><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
            "<title>消息</title><style>body{font:15px/1.6 -apple-system,\"PingFang SC\",sans-serif;max-width:760px;margin:0 auto;padding:16px;background:#f6f6f4;color:#222}"
            "h1{font-size:18px}.n{color:#777;font-size:13px;margin-bottom:12px}.m{background:#fff;border-radius:8px;padding:10px 14px;margin:10px 0;box-shadow:0 1px 2px #0001}"
            ".t{color:#888;font-size:12px}.b{margin-top:4px;word-break:break-word}.f{margin-top:6px;font-size:13px}.e{color:#888}a{color:#2b6cb0}</style></head><body>"
            "<h1>消息</h1><div class=\"n\">notify.kind=file：Daily Pilot 想告诉你的话都落在这里（没有外发）。最新的在最上面。<a href=\"index.html\">回总览</a></div>"
            + "\n".join(cards) + empty + "</body></html>\n")


def write_page():
    """重画 messages.html；写不进去（时间线目录不可写）不抛错，返回路径或 ""。"""
    p = page_path()
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(render_page(messages()))
        os.replace(tmp, p)
        return p
    except OSError as e:
        _log(f"messages.html 没写成：{e}")
        return ""


def _send_file(text, key, files):
    box = outbox()
    if not box:
        return {"ok": False, "kind": "file", "error": "数据目录没配（paths.data_root）", "note": "消息没写成：数据目录没配（paths.data_root）"}
    now = dt.datetime.now()
    path = os.path.join(box, f"{now:%Y-%m-%d}.jsonl")
    try:
        os.makedirs(box, exist_ok=True)
        if key:         # 同一个幂等键今天已经写过就不重复写（重试、重跑时和飞书一样去重）
            for m in _read_day(path):
                if m.get("key") == key:
                    return {"ok": True, "kind": "file", "data": {"message_id": m.get("id")}, "dedup": True, "note": f"这条消息（{key}）已经写过，不重复写"}
        mid = f"file-{int(time.time() * 1000)}"
        att = []
        for fp in files or ():
            d = os.path.join(box, "files", mid)
            os.makedirs(d, exist_ok=True)
            name = os.path.basename(fp)
            shutil.copyfile(fp, os.path.join(d, name))
            att.append({"name": name, "path": os.path.join(d, name)})
        rec = {"id": mid, "key": key or "", "time": now.isoformat(timespec="seconds"), "text": text, "files": att}
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except OSError as e:
        return {"ok": False, "kind": "file", "error": f"{type(e).__name__}: {e}", "note": f"消息没写成：{type(e).__name__}: {e}"}
    page = write_page()
    return {"ok": True, "kind": "file", "data": {"message_id": mid}, "note": f"消息已写入 {path}" + (f"，网页 {os.path.basename(page)} 已更新" if page else "")}


# ---------------------------------------------------------------- 统一入口
def send(text, key=None, files=(), timeout=120):
    k = kind()
    if k == "lark":
        return _send_lark(text, key, files, timeout)
    if k == "none":
        _log(f"[none] {key or ''} {text[:200]!r}")
        return {"ok": True, "kind": "none", "data": {}, "note": "notify.kind=none，消息没有发出，只记了日志"}
    return _send_file(text, key, files)


def alert(text, key):
    """告警：幂等键后面加分钟戳（同一分钟的重复告警会被去重）。返回 (成功与否, 一句话说明)，说明可直接写日志。"""
    res = send(text, f"{key}-{time.strftime('%Y%m%d%H%M')}", timeout=60)
    ok, detail = bool(res.get("ok")), str(res.get("note") or "")
    if ok:         # 日志里固定写「飞书提醒已发」（lark）/「提醒已发」（别的通道）：phone_health 的早上兜底靠这句判断有没有发过，不要改字
        return True, "飞书提醒已发" if res.get("kind") == "lark" else f"提醒已发（notify.kind={res.get('kind')}）：{detail}"
    return False, ("飞书提醒没发出去：" + detail.split("：", 1)[-1]) if res.get("kind") == "lark" else f"提醒没发出去：{detail}"


def message_id(res):
    return ((res or {}).get("data") or {}).get("message_id")


def _cli(argv):
    ap = argparse.ArgumentParser(description="发一条测试消息（走配置的 notify.kind）")
    ap.add_argument("text", nargs="?", default="Daily Pilot 测试消息")
    ap.add_argument("--dry-run", action="store_true", help="只打印会怎么发，不发")
    a = ap.parse_args(argv)
    k = kind()
    if a.dry_run:
        if k == "lark":
            print("会执行：", lark_argv("im", "+messages-send", "--as", prconfig.get("notify.lark.as") or "bot", *(lark_target() or ["(没配收件人)"]), "--markdown", a.text))
        else:
            print(f"notify.kind={k}：" + (f"会写入 {outbox()} 并更新 {page_path()}" if k == "file" else "只记日志"))
        return 0
    res = send(a.text, f"notifier-test-{time.strftime('%Y%m%d%H%M%S')}")
    print(res.get("note"))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    sys.exit(_cli(sys.argv[1:]))
