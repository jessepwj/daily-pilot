# -*- coding: utf-8 -*-
"""微信线 · 一次完整运行：拉取 → 转写语音 → 逐人摘要 → 串联 → 交四样（原料、清单、覆盖说明、摘要）。

  run_line.py --date 2026-10-14                    整天
  run_line.py --date 2026-10-15 --until 12:20      当天到某时刻
  run_line.py --auto am-pre|am-final|night         launchd 用：自己算日期、截止时刻、要不要补跑
  run_line.py --auto night-retry                   只在昨天的交付没交齐（或有会话没摘要出来）时才跑；夜里 01:10、03:10、06:10 各一次
  run_line.py --auto am-retry                      13:55：上午那次没交齐才跑
  run_line.py --raw-only --date D --until HH:MM   只拉原料、转语音（白天快报 skel/quick.py 用）：不出摘要、不写覆盖说明、不发提醒
  run_line.py --dry-run [同上的参数]               只说明这一轮会做什么（不连 Windows、不调模型、不写盘）；没装微信线时给「未启用」的覆盖说明
  run_line.py --check [--live]                     体检：配置、工具、（--live）连 Windows 探一下；退出码 1 = 有红

退出码：0 交齐（complete）；1 交了但有缺（partial）；2 没拿到（blocked）；3 上一轮没跑完，本轮放弃。
没装微信线（wechat.mode 留空）时真跑也只是说一声「未启用」就退出 0，不碰数据目录。
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import wxl_config as wc  # noqa: E402
import wxl_core as core  # noqa: E402
import wxl_summary as summ  # noqa: E402
import prconfig  # noqa: E402  （wxl_config 已把 <仓库>/scripts 放进 sys.path 末尾）

LARK = prconfig.tool("lark_cli")


def notify(text: str, key: str):
    """出了要本人知道的问题才发。按 notify.kind：lark 发飞书（bot）、file 写到 <state_dir>/outbox、none 只写日志。发不出去也不影响主流程。"""
    core.log(f"通知：{text}")
    kind = str(prconfig.get("notify.kind", "none") or "none")
    try:
        if kind == "lark":
            profile = str(prconfig.get("notify.lark.profile", "") or "")
            cmd = [LARK] + (["--profile", profile] if profile else []) + [
                "im", "+messages-send", "--as", str(prconfig.get("notify.lark.as", "bot") or "bot"),
                "--user-id", prconfig.require("notify.lark.owner_open_id"), "--markdown", text, "--idempotency-key", key]
            env = dict(os.environ) if os.name == "nt" else {"HOME": os.path.expanduser("~"), "PATH": "/usr/bin:/bin:/usr/sbin:/sbin"}
            subprocess.run(cmd, cwd=tempfile.gettempdir(), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, env=env)
        elif kind == "file":
            box = wc.state_dir() / "outbox"
            box.mkdir(parents=True, exist_ok=True)
            fn = f"{dt.datetime.now().strftime('%Y%m%d-%H%M%S')}-{core.safe(key, 60)}.md"
            (box / fn).write_text(text + "\n", encoding="utf-8", newline="\n")
    except Exception as e:  # noqa: BLE001
        core.log(f"通知发送失败：{e}")


def sod(ts, day0):
    return max(0, min(86400, int(ts - day0)))


def build_coverage(day: str, until: str | None, fetch_res: dict, asr_stats: dict | None, items: list, link: dict | None, errors: list, t_start: float) -> dict:
    start, end = core.day_bounds(day, until)
    day0 = start
    now = time.time()
    cov = {"line": "微信", "date": day, "generated_at": dt.datetime.now(core.CST).isoformat(timespec="seconds"),
           "window": {"start": dt.datetime.fromtimestamp(start, core.CST).isoformat(timespec="seconds"), "end": dt.datetime.fromtimestamp(end, core.CST).isoformat(timespec="seconds")},
           "gaps": [], "notes": [], "errors": errors}
    if not fetch_res.get("ok"):
        cov["status"] = "blocked"
        cov["covered"] = []
        cov["gaps"].append({"s": 0, "e": 86400, "reason": f"没拿到：{json.dumps(fetch_res.get('reason'), ensure_ascii=False)[:200]}"})
        cov["covered_until"] = "00:00"
        return cov
    m = fetch_res["manifest"]
    fresh = m["freshness"]
    fetched_at = dt.datetime.fromisoformat(m["fetched_at"]).timestamp()
    covered_end = min(end, fetched_at)
    cov["covered"] = [[0, sod(covered_end, day0)]]
    cov["covered_until"] = dt.datetime.fromtimestamp(covered_end, core.CST).strftime("%H:%M") if covered_end < start + 86400 else "24:00"
    if covered_end < start + 86400:
        cov["gaps"].append({"s": sod(covered_end, day0), "e": 86400, "reason": f"导出时刻 {cov['covered_until']} 之后的还没有（这条线只导到导出那一刻）"})
    # 源机问题
    rc = m["coverage"]
    if fresh.get("weixin_running") is False:
        last_w = fresh.get("latest_db_write") or 0
        s0 = sod(max(start, last_w), day0)
        cov["gaps"].append({"s": s0, "e": sod(covered_end, day0), "reason": "导出时 PC 微信进程没在运行，最后一次写库之后的消息可能没同步到 PC"})
    host = fresh.get("host") or {}
    wstart = host.get("weixin_start")
    if wstart and wstart > start:
        cov["gaps"].append({"s": 0, "e": sod(min(wstart, covered_end), day0), "reason": f"PC 微信这个进程 {dt.datetime.fromtimestamp(wstart, core.CST).strftime('%H:%M')} 才启动，之前的消息靠登录时同步，可能不全"})
    pw = sorted(host.get("power") or [], key=lambda x: x["t"])
    sleeps, cur = [], None
    for ev in pw:
        if ev["id"] == 42:
            cur = ev["t"]
        elif ev["id"] == 107 and cur is not None:
            if ev["t"] > start and cur < end:
                sleeps.append([cur, ev["t"]])
            cur = None
    if cur is not None and cur < end:
        sleeps.append([cur, min(end, time.time())])
    for a, b in sleeps:
        cov["notes"].append(f"PC 休眠 {dt.datetime.fromtimestamp(a, core.CST).strftime('%H:%M')}–{dt.datetime.fromtimestamp(b, core.CST).strftime('%H:%M')}（醒来后微信会补同步这段时间的消息，补不补得全无法验证）")
    cov["source_host"] = {"weixin_started": dt.datetime.fromtimestamp(wstart, core.CST).isoformat(timespec="seconds") if wstart else None,
                          "pc_booted": dt.datetime.fromtimestamp(host["boot"], core.CST).isoformat(timespec="seconds") if host.get("boot") else None, "sleeps": sleeps}
    # ---- 电脑端微信有没有在线、在同步（手机上收发的消息，电脑端不在线时可能缺，不能当成「没聊天」）
    running = fresh.get("weixin_running")
    since = wstart or 0
    online_from = max(start, since)
    sleep_txt = "；".join(f"{dt.datetime.fromtimestamp(a, core.CST).strftime('%H:%M')}–{dt.datetime.fromtimestamp(b, core.CST).strftime('%H:%M')}" for a, b in sleeps)
    if running is None:
        verdict, basis = "无法判断", "导出时没能查到 Weixin 进程"
    elif not running:
        verdict, basis = "不在线", "导出时 Weixin 进程不存在"
    elif since and since > start:
        verdict, basis = "部分在线", f"进程 {dt.datetime.fromtimestamp(since, core.CST).strftime('%H:%M')} 才启动，之前靠登录时同步"
    elif sleeps:
        verdict, basis = "在线但有休眠", f"进程整段在跑，PC 休眠 {sleep_txt}"
    else:
        verdict, basis = "在线", f"进程自 {dt.datetime.fromtimestamp(since, core.CST).strftime('%m-%d %H:%M') if since else '?'} 起连续运行，窗口内无休眠记录"
    gap_min = round((fetched_at - (fresh.get("session_latest_ts") or 0)) / 60) if fresh.get("session_latest_ts") else None
    cov["pc_wechat"] = {
        "verdict": verdict, "basis": basis,
        "last_message_seen_at": dt.datetime.fromtimestamp(fresh["session_latest_ts"], core.CST).isoformat(timespec="seconds") if fresh.get("session_latest_ts") else None,
        "minutes_since_last_message_at_export": gap_min,
        "risk": "只能证明电脑端进程在跑、本地库有写入，不能直接证明服务器已把全部消息推给电脑端；电脑端不在线或断网的那段，手机上收发的消息电脑端可能缺（登录后只补一部分），空窗不等于没聊天。",
        "how_judged": "Weixin 进程是否在跑及启动时间、Windows 开机时间、窗口内休眠/唤醒事件（Kernel-Power 42/107）、库里最新一条消息的时间",
    }
    for sh in rc.get("missing_key_shards", []):
        if sh.get("mtime") is None or sh["mtime"] >= start - 14400:
            cov["gaps"].append({"s": 0, "e": sod(covered_end, day0), "reason": f"消息库 {sh['file']} 没有密钥，窗口内的消息可能读不到"})
    if rc.get("unresolved_tables"):
        cov["notes"].append(f"有 {len(rc['unresolved_tables'])} 张消息表对不上任何用户名（共 {sum(t['n'] for t in rc['unresolved_tables'])} 条），没收：{[t['table'][:12] for t in rc['unresolved_tables'][:5]]}")
    if rc.get("errors"):
        cov["errors"] += rc["errors"]
    cov["source"] = {"machine": f"Windows PC 微信 4.x 本地库（只读，{'本机' if wc.mode() == 'local' else '经 SSH'}）", "mode": wc.mode(), "weixin_running": fresh.get("weixin_running"), "latest_db_write": dt.datetime.fromtimestamp(fresh["latest_db_write"], core.CST).isoformat(timespec="seconds") if fresh.get("latest_db_write") else None,
                     "shards": [{"rel": s["rel"], "loaded": bool(s.get("loaded")), "skipped": s.get("skipped"), "error": s.get("error")} for s in rc.get("shards", [])],
                     "remote_secs": m.get("remote_secs"), "total_fetch_secs": m.get("total_secs")}
    cov["collected"] = {"chats": m["chats"], "messages": m["messages"], "by_type": m.get("by_kind", {})}
    cov["excluded"] = {"公众号/服务号": rc["excluded"].get("official", 0), "系统号": rc["excluded"].get("system", 0), "群聊本人没参与": rc["excluded"].get("group_no_involve", 0),
                       "群里@所有人(别人发的,不收)": rc["excluded"].get("group_at_all", 0), "群机器人(不收)": rc["excluded"].get("group_bot", 0), "群聊(按配置不收)": rc["excluded"].get("group_excluded", 0),
                       "说明": "排除的会话只记名字和条数（excluded_names），不收内容；图片只留 [图片] 占位，不收图。广告/推送是例外：原料里照留（chats 文件里 ad=true），只是不进摘要和清单"}
    cov["excluded_names"] = rc.get("excluded_names", {})
    # 群里 @所有人 不收，但带要求/期限措辞的把那条的前 100 字留在这一列，整理侧自己判断要不要回头看（2026-10-23）
    cov["excluded_names"]["群@所有人带要求"] = [{"name": r[0], "n": r[1], "gist": r[2]} for r in cov["excluded_names"].get("group_at_all", []) if len(r) > 2]
    ads = m.get("ad_excluded", [])
    if items:
        _n, susp, drop = summ.split_ads(items)
        for it in drop:
            ads.append({"name": it["name"], "n": it["n"], "gist": it["result"].get("what", "")[:150], "reason": "模型判为广告/推送，本人未回应", **({"history": it["result"]["history"]} if it["result"].get("history") else {})})   # 150 字：整理侧靠这一句判断要不要回头看原文，60 字会把截止时间切掉（2026-10-23）
        cov["excluded"]["疑似广告(进摘要拿不准，不入清单)"] = len(susp)
    cov["excluded"]["广告/推送(不收)"] = len(ads)
    cov["excluded_names"]["广告推送"] = ads
    v = m["voice"]
    cov["voice"] = {**v, "asr": asr_stats or {}}
    if m.get("voice_off"):
        cov["notes"].append(f"语音没取：{m['voice_off']}（聊天里的语音只留 [语音] 占位）")
    if items:
        fb = [i["name"] for i in items if i["result"].get("fallback")]
        to = [i["name"] for i in items if i["result"].get("timed_out")]
        if to:
            cov["notes"].append(f"{len(to)} 个会话超时未摘要（只有规则版，原料在，下一轮会补）：{'、'.join(to[:8])}{'…' if len(to) > 8 else ''}")
        cov["summary"] = {"persons": len(items), "llm_done": len(items) - len(fb), "fallback": fb, "timed_out": to, "reused": sum(1 for i in items if i.get("reused")),
                          "cost_usd": round(sum((i.get("cost") or 0) for i in items) + ((link or {}).get("cost") or 0), 4),
                          "link": "failed" if (link or {}).get("fallback") else "ok"}
    bad_voice = (v.get("missing", 0) + v.get("decode_error", 0)) + (asr_stats or {}).get("error", 0)
    degraded = bool(cov["summary"]["fallback"]) if items else False
    only_future_gap = all(g["reason"].startswith("导出时刻") for g in cov["gaps"])
    if cov["errors"] or bad_voice or degraded or not only_future_gap or (link or {}).get("fallback"):
        cov["status"] = "partial"
        if bad_voice:
            cov["notes"].append(f"语音 {bad_voice} 条没转写出来")
    else:
        cov["status"] = "complete"
    return cov


def cleanup_raw(today: str):
    """原料保留 15 天；那天的摘要没交齐就不删（经验教训 E16）。"""
    root = core.LINE / "原料"
    if not root.exists():
        return
    cut = (dt.datetime.strptime(today, "%Y-%m-%d") - dt.timedelta(days=core.RETAIN_DAYS)).strftime("%Y-%m-%d")
    for d in sorted(root.iterdir()):
        if d.is_dir() and d.name < cut and (core.LINE / "摘要" / f"{d.name}.md").exists():
            core.rmtree_nfc(d)
            core.rmtree_nfc(core.LINE / "摘要" / ".parts" / d.name)
            core.log(f"清理 {d.name} 的原料")


def crash_coverage(day: str, e: Exception):
    """脚本自己崩了：这天之前交过的覆盖说明不能被空的 blocked 盖掉（原料、摘要、清单还在，覆盖说明却说没数据，骨架会当灰色）。
    之前完整交付（到 24:00）的原样保留；交过一部分的保留并把「之后」记成缺口、改 partial；从没交过才写 blocked。"""
    path = core.LINE / "覆盖" / f"{day}.json"
    now_iso = dt.datetime.now(core.CST).isoformat(timespec="seconds")
    err = {"stage": "run", "reason": str(e)[:200]}
    prior = core.read_json(path)
    if prior and prior.get("status") in ("complete", "partial") and prior.get("covered"):
        if not (prior.get("status") == "complete" and prior.get("covered_until") == "24:00"):
            now_s = sod(time.time(), core.day_bounds(day)[0])
            end_s = prior["covered"][-1][1]
            prior["gaps"] = [g for g in prior.get("gaps", []) if not g["reason"].startswith("导出时刻")] + [
                {"s": end_s, "e": min(86400, now_s) if now_s > end_s else 86400, "reason": f"{dt.datetime.now(core.CST).strftime('%H:%M')} 这一轮脚本出错：{str(e)[:120]}"}]
            prior["status"] = "partial"
            prior["generated_at"] = now_iso
        prior.setdefault("errors", []).append(err)
        core.write_json(path, prior, indent=1)
        return
    core.write_json(path, {"line": "微信", "date": day, "status": "blocked", "covered": [], "covered_until": "00:00", "generated_at": now_iso,
                           "gaps": [{"s": 0, "e": 86400, "reason": f"微信线脚本出错：{str(e)[:150]}"}], "errors": [err]}, indent=1)


def run(day: str, until: str | None, deadline: float | None, label: str, force=False) -> int:
    t0 = time.time()
    core.need_disk()
    errors, asr_stats, items, link = [], None, [], None
    core.log(f"[{label}] {day} 到 {until or '24:00'}，截止 {dt.datetime.fromtimestamp(deadline).strftime('%H:%M') if deadline else '无'}")
    fetch_res = {"ok": False, "reason": "未执行"}
    for attempt in range(4):
        fetch_res = core.fetch_day(day, until, voice=True, deadline=deadline)
        if fetch_res["ok"]:
            break
        core.log(f"拉取失败（第 {attempt + 1} 次）：{fetch_res.get('reason')}")
        if deadline and time.time() + 90 > deadline:
            break
        time.sleep(60)
    if fetch_res["ok"]:
        m = fetch_res["manifest"]
        core.log(f"拉取完成：{m['chats']} 个会话、{m['messages']} 条消息，语音 {m['voice']}")
        try:
            asr_stats = core.transcribe_pending(day, deadline=deadline)
            core.log(f"语音转写：{asr_stats}")
            core.attach_transcripts(day)
        except Exception as e:  # noqa: BLE001
            errors.append({"stage": "asr", "reason": str(e)[:200]})
        try:
            r = summ.run_summaries(day, workers=5, deadline=deadline, force=force)
            items = r["items"]
            normal, _susp, _drop = summ.split_ads(items)
            link = summ.link_step(day, normal, deadline)
        except Exception as e:  # noqa: BLE001
            errors.append({"stage": "summary", "reason": str(e)[:300]})
            core.log(f"摘要出错：{e}")
    cov = build_coverage(day, until, fetch_res, asr_stats, items, link, errors, t0)
    prior = core.read_json(core.LINE / "覆盖" / f"{day}.json")
    if cov["status"] == "blocked" and prior and prior.get("status") == "complete" and prior.get("covered_until") == "24:00":
        core.log("这一轮没拿到，但这天之前已经完整交付，保留原交付")
        cov = prior
    elif cov["status"] == "blocked" and prior and prior.get("status") in ("complete", "partial") and prior.get("covered"):
        # 这一轮没拿到，但之前已经交过：保留之前的交付，只把「之后的没拿到」补进缺口
        now_s = sod(time.time(), core.day_bounds(day)[0])
        prior["gaps"] = [g for g in prior.get("gaps", []) if not g["reason"].startswith("导出时刻")] + [
            {"s": prior["covered"][-1][1], "e": min(86400, now_s) if now_s > prior["covered"][-1][1] else 86400,
             "reason": f"{dt.datetime.now(core.CST).strftime('%H:%M')} 这一轮没拿到：{cov['gaps'][0]['reason'][:120]}"}]
        prior["status"] = "partial"
        prior["generated_at"] = cov["generated_at"]
        prior.setdefault("errors", []).extend(cov.get("errors", []))
        cov = prior
    core.write_json(core.LINE / "覆盖" / f"{day}.json", cov, indent=1)
    if items:
        out = summ.write_outputs(day, items, link or {}, cov)
        core.log(f"交付：{out}")
    elif fetch_res["ok"] and not items and not errors:
        # 没有任何需要整理的会话也要留一份摘要和空清单，骨架才知道「看过了，没有」
        out = summ.write_outputs(day, [], {"overview": "这段时间没有需要整理的微信内容。", "threads": []}, cov)
    rec = {"label": label, "day": day, "until": until, "status": cov["status"], "secs": round(time.time() - t0), "at": dt.datetime.now(core.CST).isoformat(timespec="seconds"),
           "summary": cov.get("summary"), "errors": cov["errors"][:5]}
    (core.LINE / "运行记录").mkdir(parents=True, exist_ok=True)
    with open(core.LINE / "运行记录" / f"{day}.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    cleanup_raw(day)
    if cov["status"] == "blocked" and label != "am-pre":
        notify(f"【微信线】{day} 没拿到微信数据：{cov['gaps'][0]['reason']}。骨架会按灰色处理，我会在下次运行时重试。", f"wxl-blocked-{day}-{label}-{dt.datetime.now().strftime('%H')}")
    elif cov["status"] == "partial" and label in ("am-final", "night", "night-retry"):
        why = "；".join([g["reason"] for g in cov["gaps"] if not g["reason"].startswith("导出时刻")][:2] + cov["notes"][:2] + ([f"{len(cov['summary']['fallback'])} 个会话没理解" ] if cov.get("summary", {}).get("fallback") else []))
        if why:
            notify(f"【微信线】{day} 交付有缺口：{why}", f"wxl-partial-{day}-{label}")
    core.log(f"[{label}] 完成 status={cov['status']} 用时 {rec['secs']}s")
    return {"complete": 0, "partial": 1, "blocked": 2}[cov["status"]]


def raw_only(day: str, until: str | None) -> int:
    """只拉原料、转语音，给白天快报读（skel/quick.py）：不出摘要、不写覆盖说明、不记运行记录、不发提醒。
    和别的轮次共用一把锁：别的轮次正在跑就等最多 2 分钟，等不到退出 3（快报用硬盘上已有的）。没拿到退出 2。
    总时长不超过约 11 分钟（等锁 2 + 拉取 5 + 转写 4），免得拿着锁拖住微信线自己的轮次。"""
    core.need_disk()
    lock = core.RunLock()
    if not lock.acquire(wait=120):
        core.log("只拉原料：别的轮次正在跑，这次放弃，用硬盘上已有的")
        return 3
    try:
        res = core.fetch_day(day, until, voice=True, timeout=300)
        if not res["ok"]:
            core.log(f"只拉原料：没拿到（{str(res.get('reason'))[:200]}）")
            return 2
        m = res["manifest"]
        core.log(f"只拉原料：{day} 到 {until or '24:00'}，{m['chats']} 个会话、{m['messages']} 条消息，语音 {m['voice']}")
        try:
            core.log(f"语音转写：{core.transcribe_pending(day, deadline=time.time() + 240)}")
            core.attach_transcripts(day)
        except Exception as e:  # noqa: BLE001
            core.log(f"语音转写出错（文字照常可读）：{str(e)[:200]}")
        return 0
    finally:
        lock.release()


def needs_retry(cov, want_until="24:00") -> bool:
    """这份交付还值得再跑一次吗：没拿到、没覆盖到该到的时刻、有会话没摘要出来（失败或超时）、串联失败、语音没转出来、有错误。
    只是源机的缺口（PC 休眠、微信晚启动）不算——再跑也补不上。"""
    if not cov or cov.get("status") == "blocked":
        return True
    if want_until and cov.get("covered_until") != want_until:
        return True
    sm, v = cov.get("summary") or {}, cov.get("voice") or {}
    if cov.get("errors") or sm.get("fallback") or sm.get("link") == "failed":
        return True
    return bool(v.get("missing") or v.get("decode_error") or (v.get("asr") or {}).get("error"))


# ----------------------------------------------------------------- 各任务的截止时刻（相对 schedule.lines.wechat 里配的开跑时刻；缺省值下和原来的 12:05 / 12:43 / 01:35 / 12:25 / 00:30 一样）
PRE_BUDGET, FINAL_BUDGET, NIGHT_BUDGET = 15, 13, 55    # 开跑后多少分钟收工（分钟）
FINAL_GUARD_BEFORE, NIGHT_GUARD_BEFORE = 5, 10         # 看门认「这次的交付」：覆盖说明和摘要要比开跑时刻早这么多分钟之后才写的


def _day_at(now: dt.datetime, minutes: int) -> dt.datetime:
    return now.replace(hour=0, minute=0, second=0, microsecond=0) + dt.timedelta(minutes=minutes)


def guard_after(kind: str, now: dt.datetime) -> dt.datetime:
    """看门要的交付得是这个时刻之后写的。"""
    if kind == "guard-am":
        return _day_at(now, wc.sched_minutes("am_final") - FINAL_GUARD_BEFORE)
    return _day_at(now, wc.sched_minutes("night") - NIGHT_GUARD_BEFORE)


def guard(kind: str) -> int:
    """看门：定时任务自己没起来或半路死了，不会有人知道；到点检查交付在不在，不在就通知本人。"""
    now = dt.datetime.now(core.CST)
    need_after = guard_after(kind, now)
    day = now.strftime("%Y-%m-%d") if kind == "guard-am" else (now - dt.timedelta(days=1)).strftime("%Y-%m-%d")
    c = core.read_json(core.LINE / "覆盖" / f"{day}.json")
    ok = bool(c) and dt.datetime.fromisoformat(c["generated_at"]) >= need_after and (core.LINE / "摘要" / f"{day}.md").exists() and (core.LINE / "摘要" / f"{day}.md").stat().st_mtime >= need_after.timestamp()
    if kind == "guard-night" and ok and c.get("covered_until") != "24:00":
        ok = False
    core.log(f"[{kind}] {day} 交付{'在' if ok else '不在'}（覆盖状态 {c.get('status') if c else '无'}）")
    if not ok:
        notify(f"【微信线】{day} 的{'上午' if kind == 'guard-am' else '全天'}交付到点了还没交齐（覆盖说明{'没有' if not c else '时间不对'}）。可能是任务没起来或半路挂了，日志在 {wc.log_dir()}。", f"wxl-{kind}-{day}")
        return 2
    return 0


def resolve(a, now: dt.datetime) -> dict:
    """把命令行参数翻成这一轮要做的事：{action: guard | run | skip, label, day, until, deadline(epoch 或 None), reason}。不连任何东西、不写盘。"""
    label = a.auto or "manual"
    if a.auto in ("guard-am", "guard-night"):
        return {"action": "guard", "label": label, "day": None, "until": None, "deadline": None}
    deadline = None
    if a.auto == "am-retry":
        # 上午那次（12:30）没交齐、或交了但有会话没摘要出来：下午接着补，不等晚上 00:40。读取窗口 12:45–13:50 之后才跑。
        day, until = now.strftime("%Y-%m-%d"), now.strftime("%H:%M")
        c = _cov_or_none(day)
        fresh = bool(c) and dt.datetime.fromisoformat(c["generated_at"]) >= guard_after("guard-am", now)
        if fresh and not needs_retry(c, want_until=None):
            return {"action": "skip", "label": label, "day": day, "until": until, "deadline": None, "reason": "上午已交齐，不补跑"}
        deadline = time.time() + 1800
    elif a.auto:
        if a.auto in ("am-pre", "am-final"):
            day = now.strftime("%Y-%m-%d")
            until = now.strftime("%H:%M")
            deadline = _day_at(now, wc.sched_minutes("am_pre") + PRE_BUDGET if a.auto == "am-pre" else wc.sched_minutes("am_final") + FINAL_BUDGET).timestamp()
            if deadline < time.time():   # 不是定时触发的（比如手动验收），截止顺延，别让摘要全退回规则版
                deadline = time.time() + 1800
        else:
            day = a.date or (now - dt.timedelta(days=1)).strftime("%Y-%m-%d")   # --date 只给验收用：隔天后「昨天」已不是要验的那天；定时任务不带它
            until = None
            deadline = _day_at(now, wc.sched_minutes("night") + NIGHT_BUDGET).timestamp()
            if deadline < time.time():   # 白天手动验收时，凌晨的截止早过了，顺延 1 小时
                deadline = time.time() + 3600
            if a.auto == "night-retry":
                c = _cov_or_none(day)
                if c and not needs_retry(c) and _summary_exists(day):
                    return {"action": "skip", "label": label, "day": day, "until": None, "deadline": None, "reason": "昨天已交齐，不补跑"}
    else:
        day, until = a.date or now.strftime("%Y-%m-%d"), a.until
        if a.deadline:
            h, m = [int(x) for x in a.deadline.split(":")]
            deadline = now.replace(hour=h, minute=m, second=0, microsecond=0).timestamp()
    return {"action": "run", "label": label, "day": day, "until": until, "deadline": deadline}


def _cov_or_none(day):
    try:
        return core.read_json(core.LINE / "覆盖" / f"{day}.json")
    except SystemExit:   # 数据目录没配
        return None


def _summary_exists(day) -> bool:
    try:
        return (core.LINE / "摘要" / f"{day}.md").exists()
    except SystemExit:
        return False


def _hhmm(ts):
    return dt.datetime.fromtimestamp(ts, core.CST).strftime("%H:%M") if ts else None


def dry_run(a, now: dt.datetime) -> int:
    """只说明这一轮会做什么：不连 Windows、不调模型、不写盘。没装微信线时给「未启用」的覆盖说明（整理据此把微信画灰），不算错。"""
    plan = resolve(a, now)
    day = plan["day"] or (now - dt.timedelta(days=1)).strftime("%Y-%m-%d")
    if not wc.enabled():
        raw = str(wc.cfg("mode", "") or "").strip()
        out = {"line": "微信", "enabled": False, "mode": "",
               "message": "微信线未启用（wechat.mode 留空）：这一轮什么都不做；整理里这条线画灰。要用就照 wechat_line/README.md 装。" if not raw else
               f"wechat.mode={raw!r} 不认识（只能是 local、remote，或留空表示没装），按未启用处理。",
               "coverage": wc.disabled_coverage(day)}
        print(json.dumps(out, ensure_ascii=False, indent=1))
        return 0
    out = {"line": "微信", "enabled": True, "mode": wc.mode(), "action": plan["action"], "label": plan["label"], "day": plan["day"], "until": plan["until"],
           "deadline": _hhmm(plan["deadline"]), "reason": plan.get("reason")}
    checks = wc.check()
    out["checks"] = [list(c) for c in checks]
    try:
        out["paths"] = {"原料": str(core.raw_dir(day)), "覆盖": str(wc.line_dir() / "覆盖" / f"{day}.json"), "摘要": str(wc.line_dir() / "摘要" / f"{day}.md"),
                        "清单": str(wc.inbox_dir() / f"{day}.jsonl")}
    except wc.NotConfigured as e:
        out["paths"] = {"错误": str(e)}
    if plan["action"] == "run":
        import remote_py
        start, end = core.day_bounds(day, plan["until"])
        try:
            out["export"] = remote_py.describe(core.fetch_stream.REMOTE_EXPORT, {"mode": "export", "start": start, "end": end, "voice": wc.voice_wanted()[0], "voice_skip": [],
                                                                               "self_ids": wc.self_ids(), "group": wc.group_rules()})
        except remote_py.TransportError as e:
            out["export"] = {"错误": str(e)}
        out["steps"] = ["连 Windows 只读导出这一段的聊天（和语音）", "语音转文字", "逐人摘要（claude -p）→ 微信内串联", "写原料、清单、覆盖说明、摘要", "清理超过保留天数的原料"]
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 1 if any(c[0] == wc.BAD for c in checks) else 0


def live_check() -> list:
    """连 Windows 探一下（mode=probe：只数联系人、密钥、库文件和微信进程，不读聊天内容）。"""
    items = []
    res = core.fetch_stream.run({"mode": "probe"}, timeout=180)
    kinds = {}
    for k, o in res["records"]:
        kinds.setdefault(k, []).append(o)
    if res["rc"] != 0 or kinds.get("error") or "end" not in kinds:
        why = (kinds.get("error") or [{}])[0].get("error") or res.get("ssh_err") or f"rc={res['rc']}"
        return [(wc.BAD, f"连 Windows 探测失败：{why}")]
    p = kinds["end"][0].get("probe", {})
    items.append((wc.OK, f"连上了（{res['secs']} 秒）"))
    items.append((wc.OK if p.get("weixin_running") else wc.BAD, "PC 微信在运行" if p.get("weixin_running") else "PC 微信没在运行：先登录并保持开着"))
    items.append((wc.OK if p.get("contacts") else wc.BAD, f"联系人表能读（{p.get('contacts', 0)} 个）" if p.get("contacts") else "联系人表读不出来：密钥可能过期（微信升级、换号或重新登录后要重新取密钥）"))
    miss = p.get("message_dbs_without_key") or []
    items.append((wc.OK, f"消息库 {p.get('message_dbs', 0)} 个，都有密钥") if not miss else (wc.WARN, f"消息库缺密钥：{', '.join(miss[:5])}（窗口内的消息可能读不到）"))
    if p.get("latest_db_write"):
        age = (time.time() - p["latest_db_write"]) / 3600
        items.append((wc.OK if age < 24 else wc.WARN, f"消息库最近一次写入在 {age:.1f} 小时前"))
    return items


def check_cmd(live: bool) -> int:
    items = wc.check()
    if live and wc.enabled():
        items += live_check()
    mark = {wc.OK: "[绿]", wc.WARN: "[黄]", wc.BAD: "[红]", wc.SKIP: "[略]"}
    for lv, txt in items:
        print(f"{mark.get(lv, '[?]')} {txt}")
    return 1 if any(i[0] == wc.BAD for i in items) else 0


def main():
    for st in (sys.stdout, sys.stderr):   # Windows 控制台默认 GBK，遇到输出不了的字符不要崩
        try:
            st.reconfigure(errors="replace")
        except Exception:  # noqa: BLE001
            pass
    ap = argparse.ArgumentParser()
    ap.add_argument("--date")
    ap.add_argument("--until")
    ap.add_argument("--deadline", help="HH:MM，当天（或第二天凌晨）的硬截止")
    ap.add_argument("--auto", choices=["am-pre", "am-final", "am-retry", "night", "night-retry", "guard-am", "guard-night"])
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--dry-run", action="store_true", help="只说明这一轮会做什么，不连 Windows、不调模型、不写盘")
    ap.add_argument("--check", action="store_true", help="体检（配合 --live 连 Windows 探一下）")
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--raw-only", action="store_true", help="只拉原料、转语音（配 --date、--until）：不出摘要、不写覆盖说明")
    a = ap.parse_args()
    now = dt.datetime.now(core.CST)
    if a.check:
        return check_cmd(a.live)
    if a.dry_run:
        return dry_run(a, now)
    if not wc.enabled():
        core.log("微信线未启用（wechat.mode 留空），不跑。要用就照 wechat_line/README.md 装。")
        return 0
    if a.raw_only:
        try:
            return raw_only(a.date or now.strftime("%Y-%m-%d"), a.until)
        except SystemExit as e:   # 数据目录没法用
            core.log(f"只拉原料：{e}")
            return 2
    plan = resolve(a, now)
    label, day, until, deadline = plan["label"], plan["day"], plan["until"], plan["deadline"]
    if plan["action"] == "guard":
        try:
            core.need_disk()
        except SystemExit as e:
            notify(f"【微信线】{e}", f"wxl-nodisk-{now.strftime('%Y%m%d%H')}")
            return 2
        return guard(a.auto)
    if plan["action"] == "skip":
        core.log(plan["reason"])
        return 0
    # 同一时刻只跑一个：上一轮还没跑完（比如 am-pre 拖到 am-final）就排队等，等不到截止就放弃本轮
    lock = core.RunLock()
    if not lock.acquire(wait=600, deadline=deadline):
        core.log("上一轮还没跑完，本轮放弃")
        return 3
    try:
        return run(day, until, deadline, label, force=a.force)
    except SystemExit as e:   # 数据目录没法用（盘没插、目录没配）
        notify(f"【微信线】{e}。{day} 的微信线没法写盘，处理好后下一轮会补。", f"wxl-nodisk-{now.strftime('%Y%m%d%H')}")
        return 2
    except Exception as e:  # noqa: BLE001
        import traceback
        core.log("未预料的错误：" + traceback.format_exc()[-800:])
        try:
            crash_coverage(day, e)
        except Exception:  # noqa: BLE001
            pass
        notify(f"【微信线】{day} 运行出错：{str(e)[:150]}", f"wxl-crash-{day}-{label}")
        return 2
    finally:
        lock.release()


if __name__ == "__main__":
    sys.exit(main())
