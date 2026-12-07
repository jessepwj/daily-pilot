#!/usr/bin/env python3
"""手机上的待办（完整档）：把待办账本送到 Daily Pilot 手机 App 的「我的」页，本人在手机上点的「办了 / 不用做了 / 还在等 / 撤销」写回账本。

简单档的待办单在 <输出>/wiki/todos.md，手机那边的格式和勾选记录都是简单档定的（daily_pilot/record/followup.py 的 todos_json、apply_marks）；
完整档的待办在账本（skel/ledger.py），这里只做两件翻译，手机那头一样都不用改：
  export   账本里挂着的（open / waiting；提醒日没到的不放）→ todos.json 的样子。状态对应：owner=AI → ai，带待确认关账（close_proposal）→ maybe，
           其余照搬；最近三天关掉的放 recent_closed。auto_confirm_days 给 0：完整档的「看起来办完了」由整理自己核（skel/close_review.py），手机不许诺几天后自动收起。
  apply    手机的勾选（files/todo/marks.jsonl，一次点一行 {mark, id, action done|drop|wait|open|undo, at, text, src}）按 mark 只用一次，
           走网页标签那条现成的路（tl/serve.py）：先记 <理解>/_feedback/tags.jsonl，再在账本锁里 web_apply、存账本，再记一条反馈（answers.jsonl）给整理看。
           所以发布前 reapply_web 会补回发布期间点的，网页上的「撤销」也撤得掉手机上点的。账本里没有这个编号的只记下来，不新建。
  sync     定时任务（phone-todos）：从手机拉勾选 → apply → 有变化、手机还攒着已用过的勾选、或者上次没送到，就把新的 todos.json 送过去
           （送这一步交给 Daily Pilot 的 push_todos：先走 App 的局域网通道，不行再走数据线）。
开关 phone_todos.enabled（缺省开）；关着时 export 返回 off，Daily Pilot 推连环画时也不碰手机上的待办单。

用法：python3 phone_todos.py export | apply <marks.jsonl> | sync   （都打印一行 JSON）
"""
import datetime as dt
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
os.environ.setdefault("PHONE_ID", "main")
import prconfig  # noqa: E402
from skel import ledger as L  # noqa: E402

MARKS_REL = "todo/marks.jsonl"
KEEP_MARKS = 2000              # 记住多少个用过的勾选编号（手机那边看见自己的编号在 marks_applied 里才删）
STATE_ORDER = {"maybe": 0, "open": 1, "waiting": 2, "ai": 3}
TAGS = {"done": "已办", "drop": "不用做了", "wait": "还在等"}
ACTION_CN = {"done": "办了", "drop": "不用做了", "wait": "还在等", "open": "重新打开", "undo": "撤销"}


def enabled():
    return bool(prconfig.get("phone_todos.enabled", True))


def _state_path():
    return os.path.join(os.path.expanduser(str(prconfig.get("paths.state_dir"))), "phone-todos.json")


def _load_state():
    try:
        with open(_state_path(), encoding="utf-8") as f:
            s = json.load(f)
    except (OSError, ValueError):
        s = {}
    s = s if isinstance(s, dict) else {}
    s.setdefault("applied", [])          # 用过的勾选编号
    s.setdefault("before", {})           # 账本编号 → 手机上最后一次改状态之前的状态（手机点「撤销」恢复它）
    return s


def _save_state(s):
    s["applied"] = s["applied"][-KEEP_MARKS:]
    p = _state_path()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".part"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(s, f, ensure_ascii=False)
    os.replace(tmp, p)


def _short(text):
    s = " ".join(str(text or "").split())
    return s if len(s) <= 200 else s[:199] + "…"


def _age(since, today):
    try:
        return max(0, (dt.date.fromisoformat(today) - dt.date.fromisoformat(str(since)[:10])).days)
    except ValueError:
        return 0


def _last(item):
    hist = [h for h in item.get("history") or [] if isinstance(h, dict)]
    return hist[-1] if hist else {}


def export(today=None, ledger=None):
    """账本 → 手机 App 认的 todos.json（格式见 daily_pilot/record/followup.py 的 todos_json）。"""
    import hashlib
    today = today or dt.date.today().isoformat()
    led = ledger if ledger is not None else L.load()
    items, recent = [], []
    since3 = (dt.date.fromisoformat(today) - dt.timedelta(days=3)).isoformat()
    for it in led.get("items", []):
        st, lid = it.get("status"), str(it.get("id") or "")
        if not lid:
            continue
        cp = it.get("close_proposal") if isinstance(it.get("close_proposal"), dict) else {}
        money = str(cp.get("kind") or "") in ("money", "promise")
        if st in ("open", "waiting"):
            if str(it.get("remind_on") or "") > today:
                continue                                   # 本人定了哪天再提，没到就不放
            state = "maybe" if cp else ("ai" if it.get("owner") == "AI" else st)
            who = str(it.get("who") or "")
            items.append({"id": lid, "text": _short(it.get("text")), "day": str(it.get("since") or "")[:10],
                          "age_days": _age(it.get("since"), today), "state": state, "due": "",
                          "who": who if st == "waiting" and who != "本人" else "", "note": str(it.get("thread") or ""),
                          "why": str(cp.get("basis") or "") if cp else "", "money_or_promise": money, "stale": False,
                          "maybe_since": str(cp.get("since") or "") if cp else "", "no_auto": bool(cp)})
        elif st in ("done", "dropped"):
            on = str(it.get("closed") or "")[:10]
            if since3 <= on <= today:
                last = _last(it)
                recent.append({"id": lid, "text": _short(it.get("text")), "state": st, "how": str(last.get("by") or ""),
                               "on": on, "why": str(last.get("note") or ""), "back": "open", "money_or_promise": money})
    items.sort(key=lambda t: (STATE_ORDER.get(t["state"], 9), -int((t["day"] or "0000-00-00").replace("-", "") or 0)))
    recent.sort(key=lambda t: t["on"], reverse=True)
    body = {"schema": 1, "auto_confirm_days": 0,
            "counts": {"mine": sum(t["state"] == "open" for t in items), "maybe": sum(t["state"] == "maybe" for t in items),
                       "waiting": sum(t["state"] == "waiting" for t in items), "ai": sum(t["state"] == "ai" for t in items)},
            "items": items, "recent_closed": recent, "marks_applied": _load_state()["applied"][-500:]}
    rev = hashlib.sha1(json.dumps(body, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:8]
    return {"schema": 1, "updated": dt.datetime.now().strftime("%Y-%m-%dT%H:%M:%S"), "rev": rev,
            **{k: v for k, v in body.items() if k != "schema"}}


def read_marks(path):
    out = []
    try:
        with open(path, encoding="utf-8") as f:
            for ln in f:
                try:
                    m = json.loads(ln)
                except ValueError:
                    continue
                if isinstance(m, dict) and m.get("mark") and m.get("id") and m.get("action"):
                    out.append(m)
    except OSError:
        pass
    return out


def _when(m):
    try:
        ts = float(m.get("at") or 0)
    except (TypeError, ValueError):
        ts = 0.0
    return ts / 1000 if ts > 1e11 else ts


def _answers_path():
    from tl import status
    return status.answers_path()


def _append_jsonl(p, rec):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def apply(marks):
    """手机的勾选写回账本，每个 mark 只用一次。返回 {applied, changed, not_found, already_known}。"""
    st = _load_state()
    known = set(st["applied"])
    fresh = sorted((m for m in marks if str(m.get("mark")) not in known), key=_when)
    out = {"applied": [], "changed": [], "not_found": [], "already_known": len(marks) - len(fresh)}
    if not fresh:
        return out
    answers = []
    with L.file_lock():
        led = L.load()
        for m in fresh:
            mark, lid, action = str(m["mark"]), str(m["id"]).strip(), str(m["action"]).strip().lower()
            if mark in known:
                continue
            known.add(mark)
            st["applied"].append(mark)
            out["applied"].append(mark)
            ts = _when(m)
            stamp = dt.datetime.fromtimestamp(ts) if ts > 0 else dt.datetime.now()
            at, day = stamp.strftime("%Y-%m-%d %H:%M"), stamp.strftime("%Y-%m-%d")
            item = next((x for x in led.get("items", []) if x.get("id") == lid), None)
            if item is None:
                out["not_found"].append(lid)
                continue
            before = item.get("status")
            if action in TAGS:
                tag, restore = TAGS[action], None
            elif action == "open":
                tag, restore = "撤销", "open"
            elif action == "undo":
                tag, restore = "撤销", st["before"].get(lid)
                if not restore:
                    continue                                # 手机上没改过它：没有可撤的
            else:
                continue
            rec = {"id": f"phone-{mark}", "at": at, "day": day, "tag": tag, "ledger_id": lid, "text": item.get("text", ""),
                   "who": "", "note": "", "created": False, "prev_status": before, "src": "phone"}
            if tag == "撤销":
                rec.update(restore_status=restore, undo_tag="手机上的" + ACTION_CN.get(action, action))
            L.append_web_tag(rec)                           # 先记标签（发布前 reapply_web 照它补），再改账本
            L.web_apply(led, rec)
            for h in item.get("history") or []:
                if h.get("id") == rec["id"]:
                    h["by"] = "本人（手机）"
                    h["note"] = str(h.get("note") or "").replace("在网页", "在手机上")
            if tag != "撤销":
                st["before"][lid] = before
            else:
                st["before"].pop(lid, None)
            if item.get("status") != before:
                out["changed"].append({"id": lid, "text": item.get("text", ""), "from": before, "to": item.get("status")})
                answers.append({"day": day, "time": at, "message_id": rec["id"], "source": "phone", "kind": "tag", "tag": tag,
                                "ledger_id": lid, "applied": True,
                                "text": f"【手机勾选】本人在手机上把待办「{item.get('text', '')}」点了「{ACTION_CN.get(action, action)}」"
                                        f"（账本已当场从 {before} 改成 {item.get('status')}）"})
        L.save(led)
    _save_state(st)
    for a in answers:                                       # 给整理看的反馈；写不进去不影响账本
        try:
            _append_jsonl(_answers_path(), a)
        except OSError:
            pass
    return out


def _dp(code, timeout=180):
    """在这份 Daily Pilot 里跑一小段（手机的局域网通道、数据线都由它管），取最后一行 JSON。"""
    repo = os.path.dirname(os.path.dirname(HERE))
    env = dict(os.environ, PYTHONPATH=repo, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
    home = str(prconfig.get("comic.dp_home", "") or "")
    if home:
        env["DAILY_PILOT_HOME"] = os.path.expanduser(home)
    try:
        p = subprocess.run([sys.executable, "-c", "import json\n" + code], cwd=repo, env=env, capture_output=True, text=True,
                           encoding="utf-8", timeout=timeout)
        last = (p.stdout.strip().splitlines() or ["{}"])[-1]
        return json.loads(last) if p.returncode == 0 else {"ok": False, "error": (p.stderr or p.stdout).strip()[-400:]}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def _pull_marks(folder):
    """从手机拉勾选文件到 folder/todo/marks.jsonl：pulled / absent（手机上没有）/ failed（下次再拉）。"""
    code = ("from pathlib import Path\nfrom daily_pilot.phone.bridge import resolve_bridge, _pull_todo_marks\n"
            "ep = resolve_bridge(timeout=2.0, allow_arp_scan=True)\n"
            f"print(json.dumps({{'state': _pull_todo_marks(ep, Path({folder!r})) if ep.get('ok') else 'failed'}}))")
    return _dp(code, timeout=60).get("state") or "failed"


def _push():
    """把新的 todos.json 送到手机：交给 Daily Pilot 的 push_todos（先走局域网通道，不行走数据线；它取待办时会回来调 export）。"""
    return _dp("from daily_pilot.story.push import push_todos\nfrom daily_pilot.record.vault import get_vault_dir\n"
               "print(json.dumps(push_todos(get_vault_dir(), allow_adb=True), ensure_ascii=False, default=str))")


def sync():
    if not enabled():
        return {"ok": True, "skipped": "phone_todos.enabled 关着"}
    st = _load_state()
    folder = os.path.join(os.path.dirname(_state_path()), "phone-todo")
    dest = os.path.join(folder, MARKS_REL)
    pulled = _pull_marks(folder)
    marks = read_marks(dest) if pulled == "pulled" else []
    res = apply(marks) if marks else {"applied": [], "changed": [], "not_found": [], "already_known": 0}
    rev = export()["rev"]
    out = {"ok": True, "marks": pulled, "applied": len(res["applied"]), "changed": res["changed"], "not_found": res["not_found"]}
    if res["applied"] or res["already_known"] or rev != st.get("pushed_rev") or st.get("push_pending"):
        out["pushed"] = _push()
        st = _load_state()
        st["push_pending"] = not out["pushed"].get("ok")
        if out["pushed"].get("ok"):
            st["pushed_rev"] = rev
        _save_state(st)
    return out


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="完整档：待办账本和手机 App 的「我的」页互通")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("export", help="账本 → 手机 App 的 todos.json（关着时 {ok:false, off:true}）")
    p = sub.add_parser("apply", help="把一个 marks.jsonl 里没用过的勾选写回账本")
    p.add_argument("marks")
    sub.add_parser("sync", help="拉手机勾选、写回、送新的待办单（定时任务 phone-todos）")
    a = ap.parse_args(argv)
    if a.cmd == "export":
        out = export() if enabled() else {"ok": False, "off": True}
    elif a.cmd == "apply":
        out = apply(read_marks(a.marks)) if enabled() else {"ok": False, "off": True}
    else:
        out = sync()
    print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
