#!/usr/bin/env python3
"""测 Jev 单次决策的耗时：新建连接 vs 复用连接，27 个真实选项 vs 70 个选项（后者用编造的填充项）。
读的是事先存好的桌面界面树（scratch/raw_launcher.json），不碰手机。Jev 收到的是桌面上的应用名，不含聊天内容。
用法：python3 scripts/jev_speed.py [重复次数，默认6]
"""
import os, statistics, sys, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import jev, uiread


def timed(label, n, fn):
    ts = []
    for _ in range(n):
        t = time.time()
        r = fn()
        ts.append(time.time() - t)
    ts_sorted = sorted(ts)
    print(f"{label:<34} 中位 {statistics.median(ts):.2f}s  最快 {ts_sorted[0]:.2f}s  最慢 {ts_sorted[-1]:.2f}s  （{n} 次）  最后一次选：{r['op']}/{r['target']} 信心 {r['op_conf']:.2f}/{r['target_conf']:.2f}")
    return statistics.median(ts)


def main():
    why = jev.unavailable()      # Jev 是可选功能（缺省关）：没开、没装、没密钥就说清楚后退出，不联网
    if why:
        print(f"[跳过] {os.path.basename(__file__)}：{why}")
        return
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 6
    # 用事先存好的桌面读取结果（scratch/raw_launcher.json），不依赖手机此刻在哪个页面，也不碰手机
    import json
    raw = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scratch", "raw_launcher.json"), encoding="utf-8"))
    nodes = uiread.flatten(json.loads(raw["data"]["rawData"])["hierarchy"])
    cands, W, H, _ = uiread.candidates(nodes)
    big = list(cands)
    filler = ["设置项", "更多", "我的", "发现", "附近", "热门", "推荐", "分类", "历史", "收藏夹", "下载", "主题", "壁纸", "语言", "声音", "显示", "电池", "存储", "隐私", "安全"]
    k = 0
    while len(big) < 70:
        big.append({"key": f"e{len(big)+1}", "kind": "button", "name": f"{filler[k % len(filler)]}{k // len(filler) + 1}", "pos": "中部 横50%", "cx": 0, "cy": 0})
        k += 1
    goal, app = "open the Settings app", "launcher"
    print(f"真实候选 {len(cands)} 个，放大对照 {len(big)} 个；目标：{goal}；先打一次空调用把连接建好之外的缓存热起来\n")
    jev.decide(goal, app, cands, [])
    a = timed("A 每次新建连接 · 真实选项", n, lambda: jev.decide(goal, app, cands, [], fresh=True))
    b = timed("B 复用连接   · 真实选项", n, lambda: jev.decide(goal, app, cands, []))
    c = timed("C 复用连接   · 70 个选项", n, lambda: jev.decide(goal, app, big, []))
    print(f"\n新建连接比复用多花约 {a - b:.2f}s；选项从 {len(cands)} 加到 70，多花约 {c - b:.2f}s")


if __name__ == "__main__":
    main()
