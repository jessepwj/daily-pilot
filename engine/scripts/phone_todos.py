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
  说一句   看连环画时在手机上点「说一句」说的话（files/say/notes.jsonl）也在 sync 里一起取走，照网页反馈框交的样子记进 answers.jsonl
           （source=web、via=phone、kind=feedback、页面写成「/连环画/<日>.html」），下一次整理的 learn 照着改；取走的编号列在 said_received 里，手机据此删掉。
开关 phone_todos.enabled（缺省开）；关着时 export 返回 off，Daily Pilot 推连环画时也不碰手机上的待办单。

用法：python3 phone_todos.py export | apply <marks.jsonl> | sync   （都打印一行 JSON）
"""
import datetime as dt
import json
import os
import re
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
ACTION_CN = {"done": "办了", "drop": "不用做了", "wait": "还在等", "open": "还没 / 放回单子", "undo": "撤销"}


def enabled():
    return bool(prconfig.get("phone_todos.enabled", True))


def _state_path():
    return os.path.join(prconfig.path("paths.state_dir"), "phone-todos.json")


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


HOW = {m: "user" for m in ("web", "learn", "manual")}
HOW["close_review"] = "auto"


def _how(h):
    """手机上「刚帮你勾掉的」写谁关的：本人（user）、过几天没回自动收起（auto）、整理按证据（ai）。"""
    if not h:
        return ""
    return HOW.get(str(h.get("mode") or ""), "user" if str(h.get("by") or "").startswith("本人") else "ai")


def _closing(item):
    """关成现在这样的那笔历史：末尾连着的、和最后一行同一个状态的那几行里最早的一行（后面追加的说明不算谁关的；
    先关成已办、后来改成不用做了，算后来那一下）；和关之前是什么状态（撤销回到它；没有记录就当 open）。"""
    hist = [h for h in item.get("history") or [] if isinstance(h, dict)]
    final = item.get("status")
    k = len(hist)
    while k and not hist[k - 1].get("status"):          # 末尾没写状态的说明行跳过
        k -= 1
    i = k
    while i and hist[i - 1].get("status") == final:
        i -= 1
    last = hist[i] if i < k else (hist[k - 1] if k else (hist[-1] if hist else {}))
    before = next((h["status"] for h in reversed(hist[:i]) if h.get("status") in ("open", "waiting")), "open")
    return last, before


def _day_key(day):
    try:
        return -int(dt.date.fromisoformat(str(day)[:10]).strftime("%Y%m%d"))
    except ValueError:
        return 0


class LedgerUnreadable(Exception):
    pass


def _load_ledger():
    """读账本；没有、读不出、或者读出来是空的但文件明明有东西（坏了、盘没挂上读到了别的），都不往下做：
    导出一份空单会把手机上的单子清空，空账本存回去会把账本清空。"""
    try:
        p = L.store_path()
    except Exception as e:  # noqa: BLE001
        raise LedgerUnreadable(f"找不到账本：{e}")
    if not os.path.isfile(p):
        raise LedgerUnreadable(f"账本还没有（{p}）")
    try:
        led = L.load()
    except Exception as e:  # noqa: BLE001
        raise LedgerUnreadable(f"账本读不出来：{type(e).__name__}: {e}")
    if not led.get("items") and not _really_empty(p):
        raise LedgerUnreadable(f"账本读出来是空的，文件里却不是一本空账（{p}，坏了？），先不动")
    return led


def _really_empty(p):
    """读出来没有条目时，看文件本身：旧格式是一个带 items 列表的 JSON，新格式（.jsonl）除了第一行 _meta 没有别的行。"""
    try:
        text = open(p, encoding="utf-8").read()
    except OSError:
        return False
    if p.endswith(".jsonl"):
        rows = [ln for ln in text.splitlines() if ln.strip()]
        try:
            return all("_meta" in json.loads(ln) for ln in rows)
        except (ValueError, TypeError):
            return False
    try:
        d = json.loads(text)
    except ValueError:
        return False
    return isinstance(d, dict) and d.get("items") == []


def export(today=None, ledger=None):
    """账本 → 手机 App 认的 todos.json（格式见 daily_pilot/record/followup.py 的 todos_json）。账本读不出抛 LedgerUnreadable。"""
    import hashlib
    from skel import close_review as CR
    today = today or dt.date.today().isoformat()
    led = ledger if ledger is not None else _load_ledger()
    items, recent = [], []
    since3 = (dt.date.fromisoformat(today) - dt.timedelta(days=3)).isoformat()
    for it in led.get("items", []):
        st, lid = it.get("status"), str(it.get("id") or "")
        if not lid:
            continue
        cp = it.get("close_proposal") if isinstance(it.get("close_proposal"), dict) else {}
        if cp and CR.acted_after(it, cp):
            cp = {}                                        # 提出之后本人已经表过态（网页、手机上点过）：不再算「看起来办完了」
        money = str(cp.get("kind") or "") in ("money", "promise", "account")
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
                last, before = _closing(it)
                recent.append({"id": lid, "text": _short(it.get("text")), "state": st, "how": _how(last),
                               "on": on, "why": str(last.get("note") or ""), "back": before, "money_or_promise": money})
    items.sort(key=lambda t: (STATE_ORDER.get(t["state"], 9), _day_key(t["day"])))
    recent.sort(key=lambda t: t["on"], reverse=True)
    body = {"schema": 1, "auto_confirm_days": 0,
            "counts": {"mine": sum(t["state"] == "open" for t in items), "maybe": sum(t["state"] == "maybe" for t in items),
                       "waiting": sum(t["state"] == "waiting" for t in items), "ai": sum(t["state"] == "ai" for t in items)},
            "items": items, "recent_closed": recent, "marks_applied": _load_state()["applied"][-500:],
            "said_received": _load_state().get("said", [])[-500:]}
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
    """追加一行（上锁；文件末尾没换行先补一个），和网页服务写同一个文件的方式一样。"""
    from portable import fcntl
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "a+b") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            f.seek(0, os.SEEK_END)
            if f.tell() > 0:
                f.seek(-1, os.SEEK_END)
                if f.read(1) != b"\n":
                    f.write(b"\n")
            f.write((json.dumps(rec, ensure_ascii=False) + "\n").encode("utf-8"))
            f.flush()
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def _plan(item, action, before_by_phone):
    """这一下点在账本上是什么：(标签, 恢复成的状态, 备注)；None = 什么都不用做。"""
    from skel import close_review as CR
    st = item.get("status")
    closed = st in ("done", "dropped")
    if before_by_phone == st:
        before_by_phone = None                              # 记下的「之前」就是现在：没有可撤的
    if action in TAGS:
        return TAGS[action], None, ""
    if action == "undo":
        if closed:
            last, before = _closing(item)
            if before_by_phone and str(last.get("id") or "").startswith("phone-"):
                before = before_by_phone                   # 是手机上关的：回到手机上点之前
            return "撤销", before, ""                        # 谁关的都行：手机上「撤销」= 放回单子
        return ("撤销", before_by_phone, "") if before_by_phone and before_by_phone != st else None
    if action == "open":
        cp = item.get("close_proposal")
        if not closed and isinstance(cp, dict) and not CR.acted_after(item, cp):
            return "写一句", None, "还没办完"                 # 「看起来办完了」本人说还没（在等别人的照样在等）
        if closed or st == "waiting":
            return "撤销", "open", ""                        # 放回单子；「在等别人」点错了撤回 = 回到我要做
        return None
    return None


def apply(marks):
    """手机的勾选写回账本，每个 mark 只用一次。返回 {applied, changed, not_found, already_known}；账本读不出时 {ok: false}，勾选留着下次再用。"""
    from skel import close_review as CR
    answers = []
    with L.file_lock():
        st = _load_state()
        known = set(st["applied"])
        fresh = sorted((m for m in marks if str(m.get("mark")) not in known), key=_when)
        out = {"applied": [], "changed": [], "not_found": [], "already_known": len(marks) - len(fresh)}
        if not fresh:
            return out
        try:
            led = _load_ledger()
        except LedgerUnreadable as e:
            return {**out, "ok": False, "error": str(e)}
        touched = False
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
            plan = _plan(item, action, st["before"].get(lid))
            if not plan:
                continue
            tag, restore, note = plan
            rec = {"id": f"phone-{mark}", "at": at, "day": day, "tag": tag, "ledger_id": lid, "text": item.get("text", ""),
                   "who": "", "note": note, "created": False, "prev_status": before, "src": "phone"}
            if tag == "撤销":
                rec.update(restore_status=restore, undo_tag="已办" if before == "done" else "不用做了" if before == "dropped" else "还在等" if before == "waiting" else "")
            L.append_web_tag(rec)                           # 先记标签（发布前 reapply_web 照它补），再改账本
            L.web_apply(led, rec)
            if tag == "写一句" and isinstance(item.get("close_proposal"), dict):
                CR.clear_proposal(item, day, "本人在手机上点了「还没」", decline=True, source="phone")
            touched = True
            for h in item.get("history") or []:
                if h.get("id") == rec["id"]:
                    h["by"] = "本人（手机）"
                    h["note"] = str(h.get("note") or "").replace("在网页", "在手机上")
            if tag == "撤销":
                st["before"].pop(lid, None)
            elif tag in L.WEB_TAGS and item.get("status") != before:      # 状态真变了才记「之前」（重复点同一个不算）
                st["before"][lid] = before
            if item.get("status") != before or tag == "写一句":
                out["changed"].append({"id": lid, "text": item.get("text", ""), "from": before, "to": item.get("status")})
                answers.append({"day": day, "time": at, "message_id": rec["id"], "source": "web", "via": "phone", "kind": "tag",
                                "tag": tag, "ledger_id": lid, "applied": True,
                                "text": f"【手机勾选】本人在手机上把待办「{item.get('text', '')}」点了「{ACTION_CN.get(action, action)}」"
                                        f"（账本已当场改好：{before} → {item.get('status')}）"})
        if touched:
            L.save(led)
        _save_state(st)                                     # 在锁里：和账本一起算数
    for a in answers:                                       # 给整理看的反馈（网页标签同款：learn 认 source=web 的标签不再调模型）
        try:
            _append_jsonl(_answers_path(), a)
        except OSError:
            pass
    return out


def _dp(code, timeout=180):
    """在这份 Daily Pilot 里跑一小段（手机的局域网通道、数据线都由它管），取最后一行 JSON。"""
    # 和连环画用同一份 Daily Pilot（comic.dp_app，可以钉在发布版上）；没配就用完整档所在的这一份
    repo = os.path.expanduser(str(prconfig.get("comic.dp_app", "") or os.path.dirname(os.path.dirname(HERE))))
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


def _pull_marks(folder, rel=MARKS_REL):
    """从手机拉一个小文件到 folder/<rel>（勾选 todo/marks.jsonl、说的话 say/notes.jsonl）：pulled / absent（手机上没有）/ failed（下次再拉）。
    老一点的 Daily Pilot 没有 pull_phone_file，只拉得了勾选。"""
    code = ("from pathlib import Path\nfrom daily_pilot.phone import bridge as B\n"
            f"rel, folder = {rel!r}, Path({folder!r})\n"
            "f = getattr(B, 'pull_phone_file', None)\n"
            "if f:\n    state = f(rel, folder)\n"
            "elif rel == 'todo/marks.jsonl':\n"
            "    ep = B.resolve_bridge(timeout=2.0, allow_arp_scan=True)\n"
            "    state = B._pull_todo_marks(ep, folder) if ep.get('ok') else 'failed'\n"
            "else:\n    state = 'failed'\n"
            "print(json.dumps({'state': state}))")
    return _dp(code, timeout=60).get("state") or "failed"


SAID_REL = "say/notes.jsonl"


def read_said(path):
    out = []
    try:
        with open(path, encoding="utf-8") as f:
            for ln in f:
                try:
                    o = json.loads(ln)
                except ValueError:
                    continue
                if isinstance(o, dict) and str(o.get("id") or "").strip() and str(o.get("text") or "").strip():
                    out.append(o)
    except OSError:
        pass
    return out


def take_said(notes):
    """看连环画时在手机上「说一句」说的：每句只收一次，照网页反馈框交的那样记进 answers.jsonl（下一次整理的 learn 照着改）。返回收了几句。"""
    rows = []
    with L.file_lock():
        st = _load_state()
        seen = set(st.setdefault("said", []))
        ids, taken = set(), set()
        try:
            with open(_answers_path(), encoding="utf-8") as f:
                for ln in f:
                    try:
                        a = json.loads(ln)
                    except ValueError:
                        continue                         # 一行坏了不连累别的行
                    if isinstance(a, dict):
                        ids.add(a.get("message_id"))
                        if a.get("said_id"):
                            taken.add(str(a["said_id"]))
        except OSError:
            pass
        for n in sorted(notes, key=_when):
            sid = str(n["id"])
            if sid in seen or sid in taken:              # 上次写进去了、状态没来得及存：也不再写
                if sid not in seen:
                    seen.add(sid)
                    st["said"].append(sid)
                continue
            seen.add(sid)
            st["said"].append(sid)
            ts = _when(n)
            stamp = dt.datetime.fromtimestamp(ts) if ts > 0 else dt.datetime.now()
            day = str(n.get("day") or "")
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
                day = ""
            ms = int(stamp.timestamp() * 1000)
            while f"web-{ms}" in ids:                  # 编号和网页交的同一个样式（网页那边会按它算先后），撞了往后挪一毫秒
                ms += 1
            ids.add(f"web-{ms}")
            rows.append({"day": day or stamp.strftime("%Y-%m-%d"), "time": stamp.strftime("%Y-%m-%d %H:%M"), "message_id": f"web-{ms}",
                         "text": str(n["text"]).strip()[:20000], "source": "web", "via": "phone", "kind": "feedback",
                         "page": {"type": "other", "path": f"/连环画/{day}.html" if day else "/连环画/", "day": day, "hash": "", "open": [],
                                  "view": "手机上的连环画（说「第几格」是连环画里的第几格）", "via": "app"},
                         "page_type": "other", "said_id": sid})
        for r in rows:
            _append_jsonl(_answers_path(), r)
        st["said"] = st["said"][-KEEP_MARKS:]
        _save_state(st)
    return len(rows)


def _push():
    """把新的 todos.json 送到手机：交给 Daily Pilot 的 push_todos（先走局域网通道，不行走数据线；它取待办时会回来调 export）。"""
    # story.phone_sync 管的是整理完自动推连环画（本人那台由连环画脚本自己推、把它关了）；待办单的开关是 phone_todos.enabled，这里不受它管
    return _dp("from daily_pilot.story import push as P\nfrom daily_pilot.record.vault import get_vault_dir\n"
               "_cfg = P.load_config\n"
               "P.load_config = lambda *a, **kw: {**(c := _cfg(*a, **kw)), 'story': {**(c.get('story') or {}), 'phone_sync': True}}\n"
               "print(json.dumps(P.push_todos(get_vault_dir(), allow_adb=True), ensure_ascii=False, default=str))")


def _adb_device():
    """有没有一部手机挂在 adb 上（数据线或无线调试）：局域网通道不通时，送待办还能走它。用 Daily Pilot 自己找的 adb（多半不在 PATH 里）。"""
    code = ("from daily_pilot.phone.adb import list_connected_devices\n"
            "print(json.dumps({'n': sum(1 for d in list_connected_devices() if d.get('state') == 'device')}))")
    return bool(_dp(code, timeout=30).get("n"))


def sync():
    if not enabled():
        return {"ok": True, "skipped": "phone_todos.enabled 关着"}
    try:
        rev = export()["rev"]
    except LedgerUnreadable as e:
        return {"ok": False, "error": str(e)}
    st = _load_state()
    folder = os.path.join(os.path.dirname(_state_path()), "phone-todo")
    dest = os.path.join(folder, MARKS_REL)
    pulled = _pull_marks(folder)
    marks = read_marks(dest) if pulled == "pulled" else []
    res = apply(marks) if marks else {"applied": [], "changed": [], "not_found": [], "already_known": 0}
    if res.get("ok") is False:
        return {"ok": False, "marks": pulled, "error": res.get("error")}
    said_state = _pull_marks(folder, SAID_REL)
    said_new = take_said(read_said(os.path.join(folder, SAID_REL))) if said_state == "pulled" else 0
    if res["applied"] or said_new:
        rev = export()["rev"]
    out = {"ok": True, "marks": pulled, "applied": len(res["applied"]), "changed": res["changed"], "not_found": res["not_found"],
           "said": said_state, "said_new": said_new}
    if pulled == "failed" and not res["applied"] and not said_new and not _adb_device():
        out["pushed"] = {"ok": False, "skipped": "手机这会儿连不上，下次再送"}     # 局域网通道和数据线都没有：不白试一遍送
        return out
    if res["applied"] or res["already_known"] or said_new or rev != st.get("pushed_rev") or st.get("push_pending"):
        out["pushed"] = _push()
        with L.file_lock():
            st = _load_state()
            st["push_pending"] = not out["pushed"].get("ok")
            if out["pushed"].get("ok"):
                st["pushed_rev"] = rev
            _save_state(st)
    return out


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="完整档：待办账本和手机 App 的「我的」页互通；也取走看连环画时「说一句」说的话")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("export", help="账本 → 手机 App 的 todos.json（关着时 {ok:false, off:true}）")
    p = sub.add_parser("apply", help="把一个 marks.jsonl 里没用过的勾选写回账本")
    p.add_argument("marks")
    sub.add_parser("sync", help="拉手机勾选、写回、送新的待办单（定时任务 phone-todos）")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "export":
            out = export() if enabled() else {"ok": False, "off": True}
        elif a.cmd == "apply":
            out = apply(read_marks(a.marks)) if enabled() else {"ok": False, "off": True}
        else:
            out = sync()
    except LedgerUnreadable as e:
        out = {"ok": False, "error": str(e)}
    print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
