"""link：事件之间的联系，规则版（时间、地点、同一个人）。叙述层的 LLM 另外补「因果、同一件事」这类规则看不出来的。
每条联系：{a, b, rel, why, by}，a 是原因或包含者，b 是结果或被包含者。"""
import re

REL = {"in": "发生在", "note2app": "点开通知", "call2talk": "同一通电话", "route": "途中用到", "walk2move": "走的路", "wx2talk": "微信和当面是同一件事",
       "photo": "拍于", "talk2call": "通话内容"}


def overlap(a, b, pad=0):
    return min(a["e"], b["e"]) - max(a["s"], b["s"]) + pad


def build(events):
    by_kind = {}
    for e in events:
        by_kind.setdefault(e["kind"], []).append(e)
    links, seen = [], set()

    def add(a, b, rel, why):
        k = (a["id"], b["id"], rel)
        if k not in seen and a["id"] != b["id"]:
            seen.add(k)
            links.append({"a": a["id"], "b": b["id"], "rel": rel, "why": why, "by": "规则"})

    stays, moves = by_kind.get("stay", []), by_kind.get("move", [])
    # 对话、照片、通话发生在哪个地点
    for kind in ("talk", "photo", "call"):
        for ev in by_kind.get(kind, []):
            best = max(stays, key=lambda s: overlap(s, ev, 60), default=None)
            if best and overlap(best, ev, 60) > 0:
                add(best, ev, "in", f"{ev['title'][:14]} 发生在 {best['title']}")
    # 通话 ↔ 通话里的对话
    for call in by_kind.get("call", []):
        for talk in by_kind.get("talk", []):
            if talk.get("meta", {}).get("mode", "").find("电话") >= 0 and overlap(call, talk, 120) > 0:
                add(call, talk, "call2talk", "同一时段的电话")
    # 通知 → 点开通知对应的应用（10 分钟内）
    apps = by_kind.get("app", [])
    for n in by_kind.get("notify", []):
        pkg = n.get("meta", {}).get("pkg")
        for a in apps:
            if a.get("meta", {}).get("pkg") == pkg and 0 <= a["s"] - n["s"] <= 600:
                add(n, a, "note2app", f"通知后 {(a['s'] - n['s']) // 60} 分钟打开了{a['title']}")
                break
    # 路上用到的出行类应用；路上走的步
    for m in moves:
        for a in apps:
            if a.get("cat") == "出行" and overlap(m, a) > 0:
                add(m, a, "route", f"路上用了{a['title']}")
        for w in by_kind.get("walk", []):
            if overlap(m, w) > 0:
                add(m, w, "walk2move", f"路上走了 {w['meta'].get('steps', 0)} 步")
    # 微信 ↔ 当面对话：时间相近（前后 60 分钟）并且人名对得上
    for wx in by_kind.get("wechat", []):
        who = wx.get("meta", {}).get("who", "")
        for talk in by_kind.get("talk", []):
            near = talk["s"] - 3600 <= wx["s"] <= talk["e"] + 3600
            if near and who and (who in talk["title"] or who in talk.get("detail", "")):
                add(wx, talk, "wx2talk", f"微信里的「{who}」和这场对话对得上")
    return links
