# -*- coding: utf-8 -*-
"""微信线 · 本机端核心：路径、拉取（调 Windows 只读导出，local 直接起、remote 经 SSH）、语音转写。

数据盘布局（<数据盘> = paths.data_root；规划 §4）：
  <数据盘>/个人记录/微信/原料/<日期>/{chats/*.json, 语音/*.wav, 语音转写.json, manifest.json}
  <数据盘>/个人记录/微信/覆盖/<日期>.json
  <数据盘>/个人记录/微信/摘要/<日期>.md      （摘要/.parts/<日期>/ 放逐人中间产物）
  <数据盘>/个人记录/时间线/inbox/微信/<日期>.jsonl
这几个路径名在模块上按需算出（DISK、LINE、INBOX、VAULT、RETAIN_DAYS），读配置，不在 import 时固定。
"""
from __future__ import annotations

import base64
import concurrent.futures as cf
import datetime as dt
import hashlib
import json
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import fetch_stream  # noqa: E402
import wxl_config as wc  # noqa: E402
import wxl_filter  # noqa: E402
import prconfig  # noqa: E402  （wxl_config 已把 <仓库>/scripts 放进 sys.path 末尾）

CST = wc.CST


def __getattr__(name):
    """DISK / LINE / INBOX / VAULT / RETAIN_DAYS 读配置现算（换配置、测试里换目录都不用重新 import）。"""
    try:
        if name == "DISK":
            return wc.base_dir().parent
        if name == "LINE":
            return wc.line_dir()
        if name == "INBOX":
            return wc.inbox_dir()
        if name == "VAULT":
            return wc.vault_dir()
        if name == "RETAIN_DAYS":
            return wc.retention_days()
    except wc.NotConfigured as e:
        raise SystemExit(str(e))
    raise AttributeError(name)


def need_disk():
    try:
        root = wc.base_dir().parent
    except wc.NotConfigured as e:
        raise SystemExit(str(e))
    if wc.need_mount():
        if not os.path.ismount(root):
            raise SystemExit(f"外接硬盘没插：{root} 不在")
    else:
        root.mkdir(parents=True, exist_ok=True)


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


class RunLock:
    """同一时刻只跑一轮微信线：上一轮没跑完（比如 am-pre 拖到 am-final）就排队等。
    macOS/Linux 用 fcntl，Windows 用 msvcrt；锁文件放在 paths.state_dir 下（不用 /tmp：定时任务和手动跑的临时目录可能不是同一个）。"""

    def __init__(self, path=None):
        self.path = Path(path) if path else wc.state_dir() / "wxl-run.lock"
        self.fh = None

    def try_acquire(self) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fh = open(self.path, "a+b")
        try:
            if os.name == "nt":
                import msvcrt
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            fh.close()
            return False
        self.fh = fh
        return True

    def acquire(self, wait=600, deadline=None, nap=15) -> bool:
        waited = 0
        while not self.try_acquire():
            if waited >= wait or (deadline and time.time() > deadline):
                return False
            time.sleep(nap)
            waited += nap
        return True

    def release(self):
        if self.fh:
            self.fh.close()   # 关文件即放锁
            self.fh = None


def day_bounds(day: str, until: str | None = None):
    """day=YYYY-MM-DD；until=HH:MM（当天截止，缺省取整天）→ epoch 秒 [start, end)。"""
    d0 = dt.datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=CST)
    start = int(d0.timestamp())
    end = start + 86400
    if until:
        h, m = [int(x) for x in until.split(":")]
        end = min(end, int((d0 + dt.timedelta(hours=h, minutes=m)).timestamp()))
    return start, end


def raw_dir(day: str) -> Path:
    return wc.line_dir() / "原料" / day


def safe(s: str, n=40) -> str:
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f\s]+', "_", s or "").strip("._")
    return (s or "chat")[:n]


def chat_filename(username: str, name: str) -> str:
    return f"{safe(name)}__{hashlib.sha1(username.encode()).hexdigest()[:8]}.json"


def nfc(s: str) -> str:
    return unicodedata.normalize("NFC", s)


def unlink_nfc(p: Path) -> bool:
    """外接盘是 exFAT（fskit）：写进去的文件名是 NFC，列目录却返回 NFD（「й」拆成 и+U+0306），
    按列出来的名字 unlink 会 ENOENT，只有 NFC 名字删得掉（2026-10-18 上午四次没交付就是这个）。
    先试 NFC 名，再试原名；删不掉不抛错，返回 False。"""
    for q in (p.with_name(nfc(p.name)), p):
        try:
            q.unlink()
            return True
        except FileNotFoundError:
            continue
    return False


def rmtree_nfc(d: Path):
    """shutil.rmtree 同理会漏掉名字带组合字符的文件；这里逐个按 NFC 名删，删不掉的留着不报错。"""
    for root, dirs, files in os.walk(d, topdown=False):
        for f in files:
            unlink_nfc(Path(root) / f)
        for sub in dirs:
            try:
                os.rmdir(Path(root) / nfc(sub))
            except OSError:
                try:
                    os.rmdir(Path(root) / sub)
                except OSError:
                    pass
    try:
        os.rmdir(d)
    except OSError:
        pass


def write_json(p: Path, obj, indent=None):
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=indent), encoding="utf-8", newline="\n")
    os.replace(tmp, p)


def read_json(p: Path, default=None):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


# ----------------------------------------------------------------- 语音转文字（和录音线同一个接口；key、地址、模型走 prconfig 的 asr 节）
def asr_wav(path: Path, retries=3, deadline=None) -> dict:
    key_name = prconfig.get("asr.env_key", "MINIMAX_API_KEY")
    key = prconfig.secret(key_name)
    if not key:
        raise RuntimeError(f"{key_name} 没配置（环境变量，或 ~/.config/personal-record/secrets.env）")
    base = prconfig.get("asr.base_url", "https://api.minimax.cn/v1")
    b = "----wxl-asr-3c1f"
    fields = {"model": prconfig.get("asr.model", "asr-1.0"), "response_format": "json", "language": prconfig.get("asr.language", "zh")}
    parts = [f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode() for k, v in fields.items()]
    parts.append(f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="{path.name}"\r\nContent-Type: application/octet-stream\r\n\r\n'.encode())
    parts += [path.read_bytes(), f"\r\n--{b}--\r\n".encode()]
    body = b"".join(parts)
    err = ""
    for i in range(retries):
        tmo = 180
        if deadline:
            left = deadline - time.time()
            if left < 20:
                raise RuntimeError("deadline：转写时间预算用完")
            tmo = min(tmo, left)
        req = urllib.request.Request(f"{base}/speech_to_text", data=body, method="POST",
                                     headers={"Authorization": f"Bearer {key}", "Content-Type": f"multipart/form-data; boundary={b}"})
        try:
            with urllib.request.urlopen(req, timeout=tmo) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            err = f"HTTP {e.code} {e.read().decode(errors='replace')[:200]}"
            if e.code < 500 and e.code != 429:
                raise RuntimeError(err)
        except (urllib.error.URLError, TimeoutError) as e:
            err = str(e)
        time.sleep(5 * (i + 1))
    raise RuntimeError(err)


def vkey(username, local_id, ts):
    return f"{username}|{local_id}|{ts}"


# ----------------------------------------------------------------- 拉取一天（或一天的一段）
# ----------------------------------------------------------------- 往来历史（判断「这个人跟本人有没有来往」）
# 聊天很多的人明显不是广告号，可以从历史推理。历史在 Windows 的微信库里（全部消息分片），
# 用 remote_history.py 只读数一遍（给定几个人，约 30 秒），结果缓存在 rel_file()（paths.state_dir 下）：来往多的人 30 天内不再查，来往少的 3 天后再查。
def rel_file() -> Path:
    return wc.state_dir() / "wechat-line" / "relations.json"


REL_STRONG_ME = 6          # 本人发过这么多条（历史上累计），就算「有来往」，不是广告号
REL_AGE_STRONG = 30 * 86400
REL_AGE_WEAK = 3 * 86400


def rel_strong(h) -> bool:
    return bool(h) and int(h.get("me") or 0) >= REL_STRONG_ME


def relations(usernames, deadline=None, timeout=150) -> dict:
    """{username: {total, me, days, first, last, at}}。缓存没有或过期的，一次调 Windows 只读统计；失败不抛，有什么给什么。"""
    users = sorted({u for u in usernames if u})
    cache = read_json(rel_file(), {}) or {}
    now = time.time()
    need = [u for u in users if u not in cache or now - cache[u].get("at", 0) > (REL_AGE_STRONG if rel_strong(cache[u]) else REL_AGE_WEAK)]
    if need and (deadline is None or deadline - now > timeout + 120):
        try:
            import remote_py
            rc, out, _err = remote_py.run_remote(HERE / "remote_history.py", {"users": need}, timeout=timeout)
            recs, _bad = fetch_stream.parse_stream(out)
            for k, o in recs:
                if k == "hist":
                    for u, st in (o.get("stats") or {}).items():
                        cache[u] = {**st, "at": now}
            if any(k == "hist" for k, _ in recs):
                write_json(rel_file(), cache, indent=1)
            else:
                log(f"往来历史没取到（rc={rc}），这次不用")
        except Exception as e:  # noqa: BLE001
            log(f"往来历史没取到：{type(e).__name__}: {str(e)[:120]}，这次不用")
    return {u: cache[u] for u in users if u in cache}


def fetch_day(day: str, until: str | None = None, voice=True, timeout=1500, deadline=None) -> dict:
    """调 Windows 只读导出 → 写原料；返回 {ok, manifest}。幂等：同一窗口重跑会覆盖 chats/，语音和转写增量。
    deadline（epoch 秒，可空）：拉取的超时取 min(timeout, 离 deadline 前 5 分钟的剩余)，至少留 120 秒，免得挂住的拉取吃掉后面所有步骤的时间。"""
    need_disk()
    if deadline:
        timeout = int(max(120, min(timeout, deadline - 300 - time.time())))
    want_voice, voice_off = wc.voice_wanted()
    voice_off = voice_off if (voice and not want_voice) else ""
    voice = bool(voice) and want_voice
    start, end = day_bounds(day, until)
    rd = raw_dir(day)
    asr_store = read_json(rd / "语音转写.json", {}) or {}
    skip = []
    for k, v in asr_store.items():
        if v.get("status") == "ok" and v.get("wav_kept") is not False:
            u, i, t = k.rsplit("|", 2)
            skip.append([u, int(i), int(t)])
    res = fetch_stream.run({"mode": "export", "start": start, "end": end, "voice": voice, "voice_skip": skip,
                            "self_ids": wc.self_ids(), "group": wc.group_rules()}, timeout=timeout)
    kinds = {}
    for k, o in res["records"]:
        kinds.setdefault(k, []).append(o)
    if res["rc"] != 0 or "end" not in kinds or kinds.get("error"):
        return {"ok": False, "reason": (kinds.get("error") or [{"error": f"rc={res['rc']} 无 end 记录 {res.get('ssh_err', '')}".strip()}])[0], "stderr": res["stderr"], "secs": res["secs"]}
    end_rec = kinds["end"][0]
    chats_dir = rd / "chats"
    chats_dir.mkdir(parents=True, exist_ok=True)
    keep = set()
    ad_excluded = []
    ad_chats = []
    cand = [c["username"] for c in kinds.get("chat", []) if wxl_filter.is_definite_ad(c)]
    hist = relations(cand, deadline) if cand else {}     # 规则层要丢之前先看往来历史：本人发过不少条的人不是广告号
    for c in list(kinds.get("chat", [])):
        if wxl_filter.is_definite_ad(c) and not rel_strong(hist.get(c["username"])):      # 规则层：确定的广告/推送不进摘要和清单，覆盖说明里记名字、条数和一句话；
            hits = wxl_filter.ad_hits(c)      # 原料里照留（ad=true），万一误伤真人私聊还找得回来（2026-10-17「个人记录整理」定）
            c["ad"], c["ad_hits"] = True, hits
            ad_excluded.append({"name": c["name"], "n": c["n"], "hits": hits, "gist": wxl_filter.gist(c), "reason": "规则：本人未回应且命中多个广告词",
                                "raw": chat_filename(c["username"], c["name"])})
            ad_chats.append(c)
            kinds["chat"].remove(c)           # 从「收下的会话」里拿掉：manifest 的会话数、条数、消息类型不含它们
    for c in kinds.get("chat", []) + ad_chats:
        fn = chat_filename(c["username"], c["name"])
        keep.add(nfc(fn))
        c = {**c, "day": day, "window": [start, end]}
        write_json(chats_dir / fn, c)
    for old in chats_dir.glob("*.json"):   # 窗口重导后不再有的会话（比如上次是误收）清掉；名字按 NFC 比、按 NFC 删，删不掉也不拦交付
        if nfc(old.name) not in keep and not unlink_nfc(old):
            log(f"旧会话文件没删掉（不影响交付）：{old.name}")
    vdir = rd / "语音"
    vdir.mkdir(parents=True, exist_ok=True)
    nv = 0
    for v in kinds.get("voice", []):
        if v.get("selftest"):
            continue
        fn = f"{hashlib.sha1(v['username'].encode()).hexdigest()[:8]}_{v['local_id']}.wav"
        (vdir / fn).write_bytes(base64.b64decode(v["b64"]))
        asr_store.setdefault(vkey(v["username"], v["local_id"], v["ts"]), {}).update(
            {"wav": fn, "secs": v.get("secs"), "status": asr_store.get(vkey(v["username"], v["local_id"], v["ts"]), {}).get("status", "pending")})
        nv += 1
    write_json(rd / "语音转写.json", asr_store, indent=1)
    manifest = {
        "line": "微信", "day": day, "window": [start, end], "fetched_at": dt.datetime.now(CST).isoformat(timespec="seconds"),
        "chats": len(kinds.get("chat", [])), "messages": sum(c["n"] for c in kinds.get("chat", [])), "ad_excluded": ad_excluded, "ad_chats_in_raw": len(ad_chats), "ad_messages_in_raw": sum(c["n"] for c in ad_chats), "voice": end_rec["voice"], "voice_off": voice_off,
        "mode": wc.mode(),
        "coverage": end_rec["coverage"], "freshness": end_rec["freshness"], "self": end_rec["self"],
        "by_kind": {k: sum(1 for c in kinds.get("chat", []) for m in c["messages"] if m["kind"] == k) for k in sorted({m["kind"] for c in kinds.get("chat", []) for m in c["messages"]})},
        "people": end_rec["people"], "remote_secs": end_rec["elapsed"], "total_secs": res["secs"], "new_wav": nv,
    }
    write_json(rd / "manifest.json", manifest, indent=1)
    update_name_map(day, kinds.get("chat", []))
    return {"ok": True, "manifest": manifest}


def update_name_map(day: str, chats: list):
    """会话ID → 备注/昵称/显示名 对照表（供别的线把 wxid 换成人能读的名字）。只增不删，记最近一次见到的日期。"""
    p = wc.line_dir() / "人名对照.json"
    cur = read_json(p, {}) or {}
    for c in chats:
        cur[c["username"]] = {"name": c["name"], "remark": c.get("remark", ""), "nick": c.get("nick", ""), "type": c["type"], "last_seen": day}
    write_json(p, dict(sorted(cur.items())), indent=1)


ASR_RESERVE = 480   # 给逐人摘要和串联留的秒数：转写比 deadline 早这么久收工，没转完的留到下一轮（记 error）


def transcribe_pending(day: str, workers=4, deadline=None) -> dict:
    rd = raw_dir(day)
    store = read_json(rd / "语音转写.json", {}) or {}
    asr_cut = None
    if deadline:   # 转写最晚到 deadline 前 ASR_RESERVE 秒；预算紧（比如晚起的补跑）时最多让出一半，不能一条都不转
        asr_cut = deadline - min(ASR_RESERVE, max(0, deadline - time.time()) * 0.5)
    todo = [(k, v) for k, v in store.items() if v.get("status") != "ok" and v.get("wav") and (rd / "语音" / v["wav"]).exists()]
    stats = {"total": len(store), "todo": len(todo), "ok": 0, "empty": 0, "error": 0}

    def one(item):
        k, v = item
        try:
            r = asr_wav(rd / "语音" / v["wav"], deadline=asr_cut)
            text = (r.get("text") or "").strip()
            return k, {"status": "ok", "text": text, "language": r.get("language")}
        except Exception as e:
            return k, {"status": "error", "error": str(e)[:200]}

    with cf.ThreadPoolExecutor(workers) as ex:
        for k, res in ex.map(one, todo):
            store[k].update(res)
            if res["status"] == "ok":
                stats["ok" if res["text"] else "empty"] += 1
            else:
                stats["error"] += 1
    write_json(rd / "语音转写.json", store, indent=1)
    stats["done_total"] = sum(1 for v in store.values() if v.get("status") == "ok")
    return stats


def attach_transcripts(day: str) -> dict:
    """把转写写回每个会话文件里语音消息的 text 字段（只加字段，不动别的）。"""
    rd = raw_dir(day)
    store = read_json(rd / "语音转写.json", {}) or {}
    n = 0
    for p in (rd / "chats").glob("*.json"):
        c = read_json(p)
        changed = False
        for m in c.get("messages", []):
            if m.get("kind") == "voice":
                t = store.get(vkey(c["username"], m["id"], m["ts"]))
                if t and t.get("status") == "ok":
                    new = f"[语音 {m.get('voice_ms', 0) // 1000}s] {t['text']}" if t.get("text") else f"[语音 {m.get('voice_ms', 0) // 1000}s·转写为空]"
                    if m.get("text") != new:
                        m["text"] = new
                        m["asr"] = True
                        changed = True
                        n += 1
        if changed:
            write_json(p, c)
    return {"attached": n}


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["fetch", "asr", "attach"])
    ap.add_argument("--date", required=True)
    ap.add_argument("--until")
    ap.add_argument("--no-voice", action="store_true")
    a = ap.parse_args()
    if a.cmd == "fetch":
        r = fetch_day(a.date, a.until, voice=not a.no_voice)
        print(json.dumps({k: v for k, v in r.items() if k != "manifest"} | ({"manifest": {kk: vv for kk, vv in r["manifest"].items() if kk not in ("people", "coverage")}} if r.get("ok") else {}), ensure_ascii=False, indent=1))
    elif a.cmd == "asr":
        print(json.dumps(transcribe_pending(a.date), ensure_ascii=False))
    else:
        print(json.dumps(attach_transcripts(a.date), ensure_ascii=False))
