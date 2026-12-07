#!/usr/bin/env python3
"""电脑线·采集（不调 AI）：把一天（或午间截到某个钟点）的原料落到外接硬盘 <硬盘>/个人记录/电脑/原料/日期/。

用法：
  python3 collect.py 2026-10-14                      # 全天
  python3 collect.py 2026-10-15 --until 12:28        # 午间：只到启动时刻（如 12:28）
  python3 collect.py 2026-10-14 --dest /tmp/x        # 试跑，换个目录（不写硬盘）

落下的文件（时间一律北京时间；ts 是 epoch 秒，hhmmss 是当天时分秒，方便人看）：
  human.jsonl        本人发给 AI 的每一句（Claude + Codex）。长期留。
  bg-replies.jsonl   机器触发（心跳/定时/会话间/任务通知）引出的那轮最后回复，查「后台里有没有要本人处理的事」
  pending-questions.json  AI 用 AskUserQuestion/ExitPlanMode 提了问、到窗口尾本人还没答的
  replies.jsonl      AI 每轮最后一条回复（短版）。长期留。
  machine.jsonl      不是本人发的触发（心跳、定时、会话间消息、任务通知、claude -p）：只记时间和短标签
  sessions.json      会话登记（标题、目录、来源）
  ai-spans.json      每个会话里 AI 在干活的时间段
  ego-visits.jsonl   浏览历史（标题+域名+时间，ai_window_detect 里的浏览器分本人/AI 窗口；文件名沿用旧名）。原件留 15 天。缺省不读（pc.sources.browser）
  ego-windows.json   窗口分类依据
  presence.jsonl     在不在电脑前的每分钟采样（采样器开始记之后才有）
  presence.json      在电脑前的块、没采到的缺口、锁屏时段（lock_spans）、前台软件块
  appusage.jsonl     前台软件区间（macOS：knowledgeC 精确记录为主，读不了或最后一段还没落盘才用采样器补；Windows：只有采样器；
                     各来源实际覆盖的时段记在 manifest 的 appusage_sources，knowledgeC 状态在 appusage_knowledgeC，Windows 上写 n/a）
  vault.json         知识库当天的变化（log.md 条目、提交、新增/改动页面、账本新增行、未提交改动）。可选功能，缺省关（lib.VAULT_ON），关着时是空结构
  checks.json        查漏数字（排队记录对不上的、Codex rollout 与数据库条数）
  manifest.json      这次采集的时间、窗口、各文件条数和校验和；platform、capabilities（这个平台能做什么）、sources（各来源开没开、在不在、走的哪条路）
"""
import argparse
import datetime as dt
import hashlib
import json
import os
import time
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import chat  # noqa: E402
import ego  # noqa: E402
import lib  # noqa: E402
import plat  # noqa: E402
import presence_day  # noqa: E402
import vault  # noqa: E402

VERSION = "pcline-collect-1"


def _decorate(rows):
    for r in rows:
        r["hhmmss"] = lib.hhmmss(r["ts"])
    return rows


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()[:16]


def build_usage(start, end, end_eff, samples, safe):
    """前台软件区间。主力是 knowledgeC（系统自己记的精确记录，python3.13 有完全磁盘访问就能直接读）；
    读不了就退回本机缓存和采样器，状态写进 kc_state，覆盖说明据此标「退回采样器」。
    返回 (区间, 来源名, 各来源实际覆盖的时段, knowledgeC 状态)。"""
    kc_state = {"status": "ok"}

    def _kc():
        if not plat.is_mac():   # 没有 knowledgeC：前台软件只有采样器这一个来源，是设计如此，不算降级
            kc_state.update(status="n/a", note=f"{plat.label()} 没有 knowledgeC，前台软件由采样器每分钟记录")
            return []
        info = {}
        try:
            rows = presence_day.appusage(start, end, info)
        except PermissionError as e:
            kc_state.update(status="denied_sampler" if samples else "denied", error=f"{type(e).__name__}: {e}"[:200])
            if not samples:
                raise
            return []
        if info.get("via") == "cache":
            kc_state.update(status="cache", note="knowledgeC 读不了（没有完全磁盘访问？uv 升级会换 python 路径），用的本机缓存")
        elif info.get("via") == "missing":
            kc_state.update(status="missing", note="knowledgeC 数据库文件不存在")
        return rows
    usage = safe("knowledgeC", _kc, [])
    usage_src = "knowledgeC" if plat.is_mac() else "sampler"
    kc_rows = len(usage)
    usage_sources = []   # 每个来源实际覆盖的时段，覆盖说明据此写，不写死来源
    if samples:   # 采样器每分钟记前台软件：knowledgeC 没覆盖到的尾巴（最后一段还没落盘，或缓存之后的时段）用它补
        tail_from = max((u["e"] for u in usage), default=start)
        extra = [u for u in presence_day.usage_from_samples(samples, start, end) if u["s"] >= tail_from - 1]
        if extra:
            usage = usage + extra
            usage_src = "knowledgeC+sampler" if kc_rows else "sampler"
            if kc_rows:
                usage_sources.append({"source": "knowledgeC", "rows": kc_rows, "from": lib.iso(start), "to": lib.iso(tail_from)})
            usage_sources.append({"source": "sampler", "rows": len(extra), "from": lib.iso(max(tail_from, samples[0]["t"]) if kc_rows else samples[0]["t"]),
                                  "to": lib.iso(min(end_eff, samples[-1]["t"] + 60))})
    if kc_rows and not usage_sources:
        usage_sources.append({"source": "knowledgeC", "rows": kc_rows, "from": lib.iso(start), "to": lib.iso(end_eff)})
    return usage, usage_src, usage_sources, kc_state


def collect(day, until=None, dest=None):
    start, end = lib.window(day, until)
    now = dt.datetime.now().timestamp()
    end_eff = min(end, now) if now > start else end   # 今天的窗口不超过现在
    t0 = dt.datetime.now()
    errors = {}

    retried = {}

    def safe(name, fn, default):
        """每个来源单独兜住：一个读不了不拖垮其他，错误记进 manifest 和覆盖说明。
        文件读不了（OSError）偶发过一次（2026-10-17 00:20 读 wiki/log.md 报 PermissionError，几小时后同一路径又读得了），所以隔几秒重试，
        重试几次才读到的记进 manifest.retried，仍读不了才算这个来源出错。"""
        for attempt in range(3):
            try:
                out = fn()
                if attempt:
                    retried[name] = f"第 {attempt + 1} 次读到（前面报：{last}）"
                return out
            except OSError as e:
                last = f"{type(e).__name__}: {e}"[:200]
                if attempt < 2:
                    time.sleep(5)
                else:
                    errors[name] = last
            except Exception as e:  # noqa: BLE001
                errors[name] = f"{type(e).__name__}: {e}"
                break
        return default

    on = {n: lib.source_on(n) for n in ("claude", "codex", "browser")}      # 配置里开了哪些来源
    empty_chat = {"human": [], "machine": [], "replies": [], "bg_replies": [], "pending_q": [], "spans": {}, "unmatched": [], "sessions": {}, "stats": {}, "script_calls": []}
    empty_cx = {**empty_chat, "threads_all": {}, "item_ids": set()}
    cl = safe("claude", lambda: chat.collect_claude(start, end), empty_chat) if on["claude"] else empty_chat
    cx = safe("codex", lambda: chat.collect_codex_any(start, end), empty_cx) if on["codex"] else empty_cx
    # rollout 与数据库交叉核对：只有走数据库这条路才有意义（退回 rollout 时两边是同一份数据）
    cc = (safe("codex_rollout_check", lambda: chat.crosscheck_codex(start, end, cx["item_ids"]), {"rollout_user_messages": None, "missing_in_db": [], "zst_files_touching_window": None})
          if cx.get("via") == "db" else {"rollout_user_messages": None, "missing_in_db": [], "zst_files_touching_window": None})
    eg = (safe("ego", lambda: ego.collect_ego(start, end), {"visits": [], "windows": {}, "stats": {"error": "读取失败", "visits": 0}})
          if on["browser"] else {"visits": [], "windows": {}, "stats": {"visits": 0, "browsers": [], "note": "pc.sources.browser 没开，没读浏览历史"}})
    samples = [r for r in presence_day.load_samples(day) if start <= r["t"] < end]
    pblocks, pgaps = presence_day.presence_blocks(samples, start, end)
    usage, usage_src, usage_sources, kc_state = build_usage(start, end, end_eff, samples, safe)
    ublocks = presence_day.usage_blocks(usage)
    empty_vault = {"day": day, "log_entries": [], "commits": [], "bulk_commits": [], "pages": [], "uncommitted": [],
                   "stats": {"commits": 0, "bulk": 0, "pages_touched": 0, "new_pages": 0, "uncommitted": 0, "log_entries": 0}}
    vc = safe("vault", lambda: vault.collect_vault(day, start, end), empty_vault) if lib.VAULT_ON else {**empty_vault, "enabled": False}
    vc["stats"]["log_entries"] = len(vc["log_entries"])

    human = sorted(cl["human"] + cx["human"], key=lambda r: r["ts"])
    replies = sorted(cl["replies"] + cx["replies"], key=lambda r: r["ts"])
    machine = sorted(cl["machine"] + cx["machine"], key=lambda r: r["ts"])
    bg_replies = sorted(cl["bg_replies"] + cx["bg_replies"], key=lambda r: r["ts"])
    sessions = {}
    for sid, info in cl["sessions"].items():
        sessions["claude:" + sid] = info
    used = {h["session_id"] for h in human} | {m["session_id"] for m in machine}
    for tid, th in cx["threads_all"].items():   # AI 自己跑的子智能体、exec 脚本线程不登记，免得名单里全是它们
        if tid in used or (tid in cx["spans"] and th.get("thread_source") not in ("subagent",) and th.get("source") not in ("exec", "subagent")):
            sessions["codex:" + tid] = th
    spans = {("claude:" + k): v for k, v in cl["spans"].items()}
    spans.update({("codex:" + k): v for k, v in cx["spans"].items() if ("codex:" + k) in sessions})

    base = dest or os.path.join(lib.PC_BASE, "原料", day)
    if not dest:
        lib.need_disk()
    os.makedirs(base, exist_ok=True)
    files = {}

    def put_jsonl(name, rows):
        p = os.path.join(base, name)
        lib.write_jsonl(p, rows)
        files[name] = {"rows": len(rows), "sha": sha256(p)}

    def put_json(name, obj):
        p = os.path.join(base, name)
        lib.write_json(p, obj)
        files[name] = {"sha": sha256(p)}

    put_jsonl("human.jsonl", _decorate(human))
    put_jsonl("replies.jsonl", _decorate(replies))
    put_jsonl("machine.jsonl", _decorate(machine))
    put_jsonl("bg-replies.jsonl", _decorate(bg_replies))
    put_json("pending-questions.json", cl["pending_q"])
    put_json("sessions.json", dict(sorted(sessions.items())))   # 键按名排序，同样内容每次得到同样的文件
    put_json("ai-spans.json", spans)
    put_jsonl("ego-visits.jsonl", _decorate(eg["visits"]))
    put_json("ego-windows.json", eg["windows"])
    put_jsonl("presence.jsonl", samples)
    put_json("presence.json", {"blocks": pblocks, "gaps": pgaps, "usage_blocks": ublocks, "lock_spans": presence_day.lock_spans(samples, start, end),
                               "thresholds": {"active_s": presence_day.ACTIVE_S, "idle_s": presence_day.IDLE_S, "ai_ctrl_hid_s": presence_day.AI_CTRL_S}})
    put_jsonl("appusage.jsonl", usage)
    put_json("vault.json", vc)
    checks = {"claude_unmatched_enqueue": cl["unmatched"], "codex_crosscheck": cc,
              "claude_low_confidence": [h for h in cl["human"] if h.get("low_confidence")]}
    put_json("checks.json", checks)

    kinds = {}
    for h in human:
        kinds.setdefault(h["tool"], {}).setdefault(h["kind"], 0)
        kinds[h["tool"]][h["kind"]] += 1
    manifest = {
        "version": VERSION, "day": day, "window": {"from": lib.iso(start), "to": lib.iso(end), "effective_to": lib.iso(end_eff), "until": until},
        "collected_at": lib.iso(dt.datetime.now().timestamp()), "elapsed_s": round((dt.datetime.now() - t0).total_seconds(), 1),
        "counts": {"human": kinds, "replies": len(replies), "machine": len(machine), "bg_replies": len(bg_replies), "pending_questions": len(cl["pending_q"]), "sessions": len(sessions),
                   "script_calls": {"sessions": len(cl.get("script_calls", [])), "dropped_bg_replies": sum(x["dropped_bg_replies"] for x in cl.get("script_calls", [])),
                                    "dropped_pending_q": sum(x["dropped_pending_q"] for x in cl.get("script_calls", []))},
                   "ego_visits": eg["stats"], "presence_samples": len(samples), "appusage_rows": len(usage),
                   "vault": vc["stats"]},
        "presence_sampler": presence_day.sampler_coverage(day, start, end),
        "platform": plat.current(), "capabilities": plat.caps(),
        "sources": {"claude": {"enabled": on["claude"], "available": cl.get("available", True), "root": lib.tilde(lib.CLAUDE_PROJECTS)},
                    "codex": {"enabled": on["codex"], "available": cx.get("available", True), "via": cx.get("via"), "db_error": cx.get("db_error"), "root": lib.tilde(lib.CODEX_HOME)},
                    "browser": {"enabled": on["browser"], "browsers": eg["stats"].get("browsers", [])},
                    "vault": {"enabled": lib.VAULT_ON}},
        "errors": errors, "retried": retried, "appusage_source": usage_src, "appusage_sources": usage_sources, "appusage_knowledgeC": kc_state,
        "files": files,
    }
    lib.write_json(os.path.join(base, "manifest.json"), manifest)
    return manifest


def refresh_appusage(day, why):
    """只补采前台软件这一项，原料里别的文件一概不动（本人的话、AI 回复、浏览、知识库都留原样）。
    用在前台软件来源变准了以后：2026-10-17 python3.13 拿到完全磁盘访问，launchd 下 knowledgeC 可读，
    之前靠采样器顶的日子（10-15 下午起、10-16 全天）用精确记录重做。manifest 里记 appusage_refreshed，说明改过什么。"""
    base = os.path.join(lib.PC_BASE, "原料", day)
    mp = os.path.join(base, "manifest.json")
    man = json.load(open(mp, encoding="utf-8"))
    start, end = lib.window(day, man["window"].get("until"))
    end_eff = dt.datetime.fromisoformat(man["window"]["effective_to"]).timestamp()
    samples = [r for r in presence_day.load_samples(day) if start <= r["t"] < end]
    errors = {}

    def safe(name, fn, default):
        try:
            return fn()
        except Exception as e:  # noqa: BLE001
            errors[name] = f"{type(e).__name__}: {e}"
            return default
    usage, src, sources, kc_state = build_usage(start, end, end_eff, samples, safe)
    before = {"appusage_source": man.get("appusage_source"), "appusage_rows": man["counts"].get("appusage_rows")}
    up = os.path.join(base, "appusage.jsonl")
    lib.write_jsonl(up, usage)
    man["files"]["appusage.jsonl"] = {"rows": len(usage), "sha": sha256(up)}
    pp = os.path.join(base, "presence.json")
    pres = json.load(open(pp, encoding="utf-8"))
    pres["usage_blocks"] = presence_day.usage_blocks(usage)
    lib.write_json(pp, pres)
    man["files"]["presence.json"] = {"sha": sha256(pp)}
    man["counts"]["appusage_rows"] = len(usage)
    man["appusage_source"], man["appusage_sources"], man["appusage_knowledgeC"] = src, sources, kc_state
    if errors:
        man.setdefault("errors", {}).update(errors)
    else:
        (man.get("errors") or {}).pop("knowledgeC", None)
    man.pop("appusage_sources_backfilled", None)
    man["appusage_refreshed"] = {"at": lib.iso(dt.datetime.now().timestamp()), "why": why, "before": before}
    lib.write_json(mp, man)
    return man


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("day")
    ap.add_argument("--until", help="HH:MM，午间那次截到这个钟点")
    ap.add_argument("--dest", help="试跑：把原料写到这个目录，不写硬盘")
    ap.add_argument("--refresh-appusage", metavar="原因", help="只补采前台软件（原料其余文件不动），原因写进 manifest")
    a = ap.parse_args()
    if a.refresh_appusage:
        m = refresh_appusage(a.day, a.refresh_appusage)
        print(m["appusage_source"], json.dumps(m["appusage_sources"], ensure_ascii=False), m["appusage_knowledgeC"])
        return
    m = collect(a.day, a.until, a.dest)
    print(json.dumps(m["counts"], ensure_ascii=False))


if __name__ == "__main__":
    main()
