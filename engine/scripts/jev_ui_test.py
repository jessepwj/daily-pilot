#!/usr/bin/env python3
"""实验：让 Jev 当“该点哪个元素”的快速裁判。只读，不点击任何东西。
对几个真实页面：取压缩后的元素列表，每个元素当一个选项，问 Jev『为了完成目标，下一步该点哪个』，
和我预先写好的正确答案比，记准确率、耗时、用量。页面都是公开内容（设置、小红书首页、桌面），不碰私信和聊天。
"""
import json, os, re, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import phonelab as P
import ph
import jev

LINE = re.compile(r'^(@e\d+) (\S+) "(.*?)"')


def page_options(limit=70):
    text, t = ph.snap(10)
    if text is None:
        return None, t
    kept, raw = ph.compact(text, limit)
    opts = []
    for l in kept:
        m = LINE.match(l)
        if m and m.group(3).strip():
            opts.append((m.group(1)[1:], m.group(2), m.group(3)))
    return opts[:limit], t


def ask_pick(app, goal_en, opts):
    criteria = {ref: f"{typ}: {txt[:50]}" for ref, typ, txt in opts}
    q = {"pick": {"type": "choice", "criteria": criteria, "instructions":
         f"Goal: {goal_en}. Which on-screen element should be tapped next to make progress on this goal? "
         "Choose the single control whose label best matches the goal; prefer buttons, tabs and list entries over decorative text."}}
    state = {"app": app, "goal": goal_en, "screen_elements": len(opts)}
    t = time.time()
    r = jev._post(state, q)
    dt = time.time() - t
    a = r.get("answers", {}).get("pick", {})
    return a.get("choice"), a.get("confidence", 0), dt, r.get("usage", {})


CASES = [
    # (页面准备, app 名, 目标(英文), 正确答案的文字规则)
    ("launcher", "launcher", "open the Settings app", lambda t: t == "设置"),
    ("settings", "settings", "open the WLAN settings", lambda t: t == "WLAN" or t.startswith("WLAN")),
    ("settings", "settings", "find a setting by searching", lambda t: "搜索" in t),
    ("xhs", "Xiaohongshu", "open the search page", lambda t: t == "搜索"),
    ("xhs", "Xiaohongshu", "go to my own profile page", lambda t: t == "我"),
    ("xhs", "Xiaohongshu", "open the messages tab", lambda t: t.startswith("消息")),
    ("xhs", "Xiaohongshu", "open the 'following' feed", lambda t: t == "关注"),
]


def prepare(kind):
    P.run(["io", "button", "HOME"]); time.sleep(1.2)
    if kind == "settings":
        P.run(["apps", "launch", "com.android.settings"]); time.sleep(2.5)
    elif kind == "xhs":
        P.run(["apps", "launch", "com.xingin.xhs"]); time.sleep(6); ph.do_clear()


def main():
    why = jev.unavailable()      # Jev 是可选功能（缺省关）：没开、没装、没密钥就说清楚后退出，不联网
    if why:
        print(f"[跳过] {os.path.basename(__file__)}：{why}")
        return
    rows, last = [], None
    for kind, app, goal, ok in CASES:
        if kind != last:
            prepare(kind); last = kind
        opts, t_read = page_options()
        if not opts:
            rows.append((goal, "读页面失败", "", 0, 0, 0)); continue
        gold = [o for o in opts if ok(o[2])]
        if not gold:
            rows.append((goal, "页面里没有标准答案(页面状态不对,不计分)", "", 0, 0, len(opts))); continue
        pick, conf, dt, usage = ask_pick(app, goal, opts)
        chosen = next((o for o in opts if o[0] == pick), None)
        hit = bool(chosen and ok(chosen[2]))
        rows.append((goal, "对" if hit else "错", (chosen[2][:24] if chosen else str(pick)), round(conf, 2), round(dt, 1), len(opts), usage))
    P.run(["io", "button", "HOME"])
    print(f"{'目标':<34}{'结果':<8}{'Jev 选的':<26}{'信心':>5}{'耗时s':>7}{'选项数':>6}")
    scored = [r for r in rows if r[1] in ("对", "错")]
    for r in rows:
        print(f"{r[0]:<34}{r[1][:8]:<8}{r[2]:<26}{r[3]:>5}{r[4]:>7}{r[5]:>6}")
    if scored:
        print(f"\n计分 {len(scored)} 个，对 {sum(1 for r in scored if r[1]=='对')} 个；平均耗时 {sum(r[4] for r in scored)/len(scored):.1f}s")
        u = [r[6] for r in scored if len(r) > 6 and r[6]]
        if u:
            print("用量样例(最后一次):", json.dumps(u[-1], ensure_ascii=False)[:200])


if __name__ == "__main__":
    main()
