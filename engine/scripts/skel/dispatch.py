#!/usr/bin/env python3
"""dispatch：把学反馈得出的「要别人去做的事」送出去（本人 2026-10-15 定的网页反馈处理标准）。

  python3 skel/dispatch.py [--dry-run] [--force]        发队列里的转告 + 把到期的 AI 代办交给整理会话
  python3 skel/dispatch.py --close <账本编号> --note "…" [--status done|dropped]   整理会话办完 AI 代办后关条目
  python3 skel/dispatch.py --list                        看队列和 AI 代办

两类：
1. 转告（理解/_dispatch/queue.jsonl，skel/learn.py 的 relay 写进来）：本人在反馈里回答、拍板了别的 AI 会话在等的事（提交、发版、能不能做），
   或说「你自己决定」。按名字在电脑线记下的会话名单（电脑/原料/<近 3 天>/sessions.json）里找对方：
   Claude 会话用 scripts/claude_send.py（标题去掉 ⏰ 后缀），Codex 会话用 scripts/codex_thread.py send <会话 ID>；消息开头写明来自「个人记录整理」、是本人哪天在哪说的
   （在哪说的按队列条目的 source 去反馈记录里查：网页日页 / 总览页、手机 App、飞书回复、会话；查不到来源就写「本人反馈」，不编渠道）。
   认不出是哪个会话（最像的不够像，或两个差不多像）就不乱发，转给整理会话自己判断。
   00:00–08:00 不发（本人在睡觉，对方会话有问题也没人答；时段见 quiet.alerts），留到早上 08:33 的定时任务（schedule.dispatch.run_at）或中午整理时发。
   没配会话转告（bridge.organizer_session 为空，新用户缺省）：转告不发，队列里留着。
2. AI 代办（账本里 owner=AI 的条目，比如替本人给某人发微信跟进；做法是发消息，旧数据叫微信跟进）：日期到了（remind_on ≤ 今天；when=下午 的 13 点后、上午 的 9 点后）、今天还没交过，
   就用 claude_send 交给「个人记录整理」会话，由它起子智能体去办（本人 10-15：「到时候看你整理的时候顺带启动一个子智能体去操作」）；
   交不过去（会话不在，或没配 bridge.organizer_session）就把草稿通知本人（走 notifier），请他自己发。每次交接在条目 history 记一笔（mode=dispatch），同一天不重复交。
   AI 代办开着（skel/agent_todo.py，2026-10-20）：做法是 查资料 / 起草 / 准备 / 提醒 的条目（不对外）不走这里，由负责这一轮的会话用 agent_todo.py list 找到、起子智能体办；
   发消息的渠道不是微信（没有自动发送的办法）：把草稿通知本人，请他自己发，条目关掉。对外的发消息一定是本人点了同意才会有这样的条目（skel/learn.py 排的）。
"""
import argparse
import datetime as dt
import difflib
import glob
import json
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
os.environ.setdefault("PHONE_ID", "main")
from skel import agent_todo as A  # noqa: E402
from skel import features  # noqa: E402
from skel import ledger as L  # noqa: E402
from tl import core, status  # noqa: E402
import notifier  # noqa: E402
import prconfig  # noqa: E402
import portable  # noqa: E402  跨平台小工具（临时目录、文件锁）

QUEUE = os.environ.get("SKEL_DISPATCH_QUEUE") or os.path.join(core.understand_root(), "_dispatch", "queue.jsonl")   # 测试可换路径
ANSWERS = os.environ.get("SKEL_ANSWERS") or ""      # 反馈记录（answers.jsonl）；不给就用真的（tl/status.answers_path），测试可换
PC_RAW = os.path.join(os.path.dirname(core.TL_ROOT), "电脑", "原料")
ORGANIZER = prconfig.get("bridge.organizer_session")            # 起子智能体去办 AI 代办的会话（claude_send 认「原名」「原名⏰…」）；空 = 没配会话转告
FROM = prconfig.get("bridge.from_name")
CLAUDE_SEND = prconfig.path("bridge.claude_send")               # 空 = 没有
CODEX_THREAD = prconfig.path("bridge.codex_thread")
QUIET = (prconfig.time("quiet.alerts.start").hour, prconfig.time("quiet.alerts.end").hour)          # 这几个小时不发转告（缺省 0–8）
MORNING_FROM, AFTERNOON_FROM = prconfig.get("schedule.dispatch.morning_from"), prconfig.get("schedule.dispatch.afternoon_from")   # 「上午」「下午」的事几点以后才交
MATCH_MIN, MATCH_GAP = 0.75, 0.1        # 字面相似这一档只兜底：要很像才认，不然交给整理会话判断


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def read_jsonl(p):
    out = []
    try:
        for ln in open(p, encoding="utf-8"):
            try:
                out.append(json.loads(ln))
            except ValueError:
                pass
    except OSError:
        pass
    return out


def write_jsonl(p, rows):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    os.replace(tmp, p)


# ---------------------------------------------------------------- 找会话
def base_title(t):
    return re.split(r"[⏰｜]", str(t or ""))[0].strip()


def norm(s):
    return re.sub(r"[\W_]+", "", str(s or "")).lower()


def sessions(days=3):
    """电脑线记下的近几天有标题的会话：[{title, tool, session_id}]，同标题取最近一天的。"""
    seen = {}
    today = dt.date.today()
    for k in range(days):
        p = os.path.join(PC_RAW, (today - dt.timedelta(days=k)).isoformat(), "sessions.json")
        try:
            d = json.load(open(p, encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for s in (d.values() if isinstance(d, dict) else d):
            t = str(s.get("title") or "")
            if t and t != "None" and t not in seen and not t.startswith("值班 "):
                seen[t] = {"title": t, "tool": s.get("tool"), "session_id": s.get("session_id") or s.get("thread_id")}      # Codex 会话记的是 thread_id（2026-11-13 之前只认 session_id，发给 Codex 会话的转告一直崩在 None 上）
    return list(seen.values())


def resolve(name, cands=None):
    """名字 → 会话；认不准返回 (None, 说明)。learn 的提示词里给了会话名单，正常 to 就是完整标题；
    不是的：先找标题（去掉 ⏰ 后缀）相同的，再找互相包含的（只有一个才算），最后按字面相似（够像、且比第二像的明显更像）。"""
    cands = sessions() if cands is None else cands
    n = norm(name)
    if not n:
        return None, "没写转告给谁"
    for c in cands:
        if norm(c["title"]) == n or norm(base_title(c["title"])) == norm(base_title(name)):
            return c, ""
    sub = [c for c in cands if n in norm(base_title(c["title"])) or norm(base_title(c["title"])) in n]
    if len(sub) == 1:
        return sub[0], ""
    if len(sub) > 1:
        return None, f"「{name}」像好几个会话：" + "、".join(c["title"] for c in sub[:4])
    ranked = sorted(((difflib.SequenceMatcher(None, n, norm(base_title(c["title"]))).ratio(), c) for c in cands), key=lambda x: -x[0])
    if ranked and ranked[0][0] >= MATCH_MIN and (len(ranked) == 1 or ranked[0][0] - ranked[1][0] >= MATCH_GAP):
        return ranked[0][1], ""
    return None, f"会话名单里找不到像「{name}」的（最像的：{ranked[0][1]['title'] if ranked else '无'}）"


def send_claude(title, msg):
    if not (ORGANIZER and CLAUDE_SEND and os.path.isfile(CLAUDE_SEND)):
        return False, "没配会话转告（bridge.organizer_session / bridge.claude_send）"
    r = subprocess.run([sys.executable, CLAUDE_SEND, base_title(title), msg, "--from", FROM],
                       capture_output=True, text=True, timeout=180)
    out = (r.stdout + r.stderr).strip()
    return r.returncode == 0 and "发送成功" in out, out[-300:]


def send_codex(session_id, msg):
    if not (ORGANIZER and CODEX_THREAD and os.path.isfile(CODEX_THREAD)):
        return False, "没配会话转告（bridge.organizer_session / bridge.codex_thread）"
    r = subprocess.run([sys.executable, CODEX_THREAD, "send", session_id, msg, "--from", FROM],
                       capture_output=True, text=True, timeout=120)
    out = (r.stdout + r.stderr).strip()
    return r.returncode == 0 and ("Queued" in out or "已发" in out or "排" in out), out[-300:]


def feishu(text, key):
    """通知本人（名字是老的，走 notifier：notify.kind = none | file | lark）。"""
    try:
        return bool(notifier.send(text, key, timeout=60).get("ok"))
    except Exception:  # noqa: BLE001
        return False


# ---------------------------------------------------------------- 转告
def feedback_record(mid):
    """队列条目的 source（反馈编号）对应的反馈记录（answers.jsonl 里 message_id 相同的那条）；找不到返回 None。"""
    if not mid:
        return None
    for a in status.read_jsonl(ANSWERS or status.answers_path()):
        if a.get("message_id") == mid:
            return a
    return None


def relay_text(r):
    """本人哪天在哪说的：渠道按反馈记录的来源写（网页日页 / 总览页、手机 App、飞书回复、会话）；来源查不到写「本人反馈」，不写具体渠道。"""
    where = status.source_phrase(feedback_record(r.get("source")))
    head = (f"本人 {r.get('date', '')} 在{where}说的" if where else f"本人反馈（{r.get('date', '')}）") + (f"（关于：{r['about']}）" if r.get("about") else "")
    return f"{head}：{r['message']}\n不用回我。"


def send_relays(dry=False, force=False):
    rows = read_jsonl(QUEUE)
    pend = [r for r in rows if r.get("kind") == "relay" and r.get("status") == "pending"]
    if not pend:
        return []
    if not ORGANIZER:
        log(f"转告 {len(pend)} 条：没配会话转告（bridge.organizer_session 为空），留在队列里不发")
        return []
    if not force and QUIET[0] <= time.localtime().tm_hour < QUIET[1]:
        log(f"转告 {len(pend)} 条：现在是夜里，留到 8 点后再发")
        return []
    cands = sessions()
    done = []
    for r in pend:
        target, why = resolve(r["to"], cands)
        if target is None:          # 认不准不乱发：交给整理会话判断
            msg = f"【转告对象认不准】{why}。原本要转告「{r['to']}」：{relay_text(r)}\n请判断该转给哪个会话并转过去（队列编号 {r['id']}）。"
            ok, out = (True, "dry-run") if dry else send_claude(ORGANIZER, msg)
            r.update(status="sent_to_organizer" if ok else "failed", note=why, result=out, sent_at=time.strftime("%Y-%m-%dT%H:%M:%S"))
        else:
            msg = relay_text(r)
            if dry:
                ok, out = True, "dry-run"
            else:
                try:
                    if target["tool"] == "codex":
                        ok, out = send_codex(target["session_id"], msg) if target.get("session_id") else (False, "名单里没有这个 Codex 会话的 ID")
                    else:
                        ok, out = send_claude(target["title"], msg)
                except Exception as e:          # noqa: BLE001  一条发不出去不拖垮整批：记 failed 和原因，别的照发、队列照存
                    ok, out = False, f"发送出错：{type(e).__name__}: {e}"
            r.update(status="sent" if ok else "failed", target=target["title"], tool=target["tool"], result=out, sent_at=time.strftime("%Y-%m-%dT%H:%M:%S"))
        log(f"转告 {r['id']} → {r.get('target') or ORGANIZER}：{r['status']}")
        done.append(dict(r))
    if not dry:
        write_jsonl(QUEUE, rows)
    return done


# ---------------------------------------------------------------- AI 代办
def action_text(item):
    a = item.get("action") or {}
    lines = [f"【AI 代办到期】{item['id']}：{item['text']}",
             f"做法：{a.get('kind') or '微信跟进'}；对象：{a.get('to', '')}" + (f"；渠道：{a['channel']}" if a.get("channel") else "") + f"；时间：{item.get('remind_on', '')} {a.get('when', '')}".rstrip()]
    if a.get("message"):
        lines.append(f"草稿：{a['message']}")
    if a.get("skip_if"):
        lines.append(f"不用发的情况：{a['skip_if']}（先查微信线原料里本人和对方从 {item.get('since', '')} 起的聊天）")
    lines += ["要发的话（草稿可按查到的新情况改，改了在 --note 里说）：把要发的文字写进一个文件，在 Daily Pilot 仓库目录后台运行 "
              f"python3 scripts/phone_task.py send --chat \"{a.get('to', '')}\" --text-file 文件 --id {item['id']}-$(date +%m%d%H%M) --wait-screen-off 240"
              "（haiku 自己找会话、等熄屏、只经发送闸门发，发完回桌面熄屏；结果看 stdout 最后一行 JSON）。"
              "status=ok 才算发出；screen_wait_timeout 是本人一直在用手机，晚点再跑；sent_unverified 可能已发出，别重发，看 scratch/phone_tasks/<id>.sent.jpg 再定。",
              f"办完运行 python3 scripts/skel/dispatch.py --close {item['id']} --note \"发了什么或为什么没发\"，再告诉本人结果。"]
    return "\n".join(lines)


def due_now(item, now):
    when = str((item.get("action") or {}).get("when") or "")
    h = now.hour
    return not (("下午" in when and h < AFTERNOON_FROM) or ("上午" in when and h < MORNING_FROM) or h < QUIET[1])


def hand_over(dry=False):
    now = dt.datetime.now()
    today = now.date().isoformat()
    out = []
    with L.file_lock():
        led = L.load()
        for x in L.due_actions(led, today):
            if any(h.get("mode") == "dispatch" and h.get("day") == today for h in x.get("history") or []):
                continue
            if A.is_direct((x.get("action") or {}).get("kind")):          # 不对外的 AI 代办（查资料、起草、准备、提醒）由负责这一轮的会话用 agent_todo.py list 找，不在这里交
                continue
            if not due_now(x, now):
                continue
            if str((x.get("action") or {}).get("channel") or "微信") != "微信":          # 没有自动发送的办法：草稿飞书发给本人，请他自己发，条目关掉（不然明天又发一遍）
                a = x["action"]
                if not dry:
                    feishu(f"【个人记录整理】今天该替你给「{a.get('to', '')}」发{a['channel']}消息，但{a['channel']}没有自动发送的办法。草稿：\n{a.get('message', '')}\n请你自己发一下。", f"dispatch-{x['id']}-{today}")
                    x["status"], x["closed"] = "done", today
                x.setdefault("history", []).append({"day": today, "mode": "dispatch", "change": "done", "note": f"渠道是{a['channel']}，草稿已通知本人", "status": x["status"]})
                out.append({"id": x["id"], "ok": True, "note": "渠道不是微信，草稿通知本人"})
                log(f"AI 代办 {x['id']}：渠道不是微信，草稿通知本人")
                continue
            msg = action_text(x)
            ok, res = (True, "dry-run") if dry else send_claude(ORGANIZER, msg)
            note = "交给整理会话起子智能体去办" if ok else "整理会话不在（或没配会话转告），把草稿通知本人"
            if not ok and not dry:
                a = x.get("action") or {}
                feishu(f"【个人记录整理】今天该替你给「{a.get('to', '')}」发跟进，但没能自动发（整理会话不在或没配）。草稿：\n{a.get('message', '')}\n要发的话请你自己发一下。",
                       f"dispatch-{x['id']}-{today}")
            x.setdefault("history", []).append({"day": today, "mode": "dispatch", "change": "progress", "note": note, "status": x["status"], "result": res[-200:]})
            out.append({"id": x["id"], "ok": ok, "note": note})
            log(f"AI 代办 {x['id']}：{note}")
        if out and not dry:
            L.save(led)
    return out


def close(item_id, note, status="done"):
    with L.file_lock():
        led = L.load()
        x = L.find_item(led, item_id)
        if x is None:
            sys.exit(f"账本里没有 {item_id}")
        x["status"] = status
        x["closed"] = time.strftime("%Y-%m-%d")
        x.setdefault("history", []).append({"day": x["closed"], "mode": "dispatch", "change": status, "note": note, "status": status})
        L.save(led)
    print(f"{item_id} → {status}：{note}")


def main():
    ap = argparse.ArgumentParser(description="把学反馈得出的转告和到期的 AI 代办送出去")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--force", action="store_true", help="夜里也发转告")
    ap.add_argument("--close")
    ap.add_argument("--note", default="")
    ap.add_argument("--status", default="done", choices=["done", "dropped"])
    ap.add_argument("--list", action="store_true")
    a = ap.parse_args()
    core.need_disk()
    if a.close:
        return close(a.close, a.note or "整理会话办完", a.status)
    if a.list:
        for r in read_jsonl(QUEUE):
            print(f"{r.get('id')}｜{r.get('status')}｜→ {r.get('target') or r.get('to')}｜{r.get('message', '')[:60]}")
        for x in L.load().get("items", []):
            if x.get("owner") == "AI":
                print(f"{x['id']}｜{x['status']}｜{x.get('remind_on', '')}｜{x['text'][:60]}")
        return
    if features.agent_todo_on():          # 夜里点的「同意建议」留到早上：先把同意了的排成待办（不调模型），下面再派发（网页点同意的白天快路径见 agent_todo.fast_send）
        from skel import learn as LN
        LN.run_votes(a.dry_run)
    r = send_relays(a.dry_run, a.force)
    h = hand_over(a.dry_run)
    print(json.dumps({"relays": r, "actions": h}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
