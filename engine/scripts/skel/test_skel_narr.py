"""test_skel_narr：核对 tl/skel_narr.py 的事件编号映射和保护判断（纯函数，不读硬盘、不调模型）。
  cd scripts && python3 -m skel.test_skel_narr
用例来自 2026-10-14 的真实情况：同一个编号 rec1025 重建后指到别的事件；转写时间校正让录音事件整体后移 40 分钟；对话被拆碎；微信线重出后编号后缀变了。
"""
import os as _os
_os.environ["PR__OWNER__NAME"] = "林知"          # 测试用的虚构主人，不依赖这台机器上的配置
import os
import sys

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
from tl import skel_narr as S  # noqa: E402


def ev(id, lane, s_min, e_min, title, kind=None):
    return {"id": id, "lane": lane, "kind": kind or {"录音": "speech", "微信": "wechat", "对话": "talk", "手机": "app"}.get(lane, "x"),
            "s": s_min * 60, "e": e_min * 60, "title": title}


def check(name, ok, info=""):
    print(("通过 " if ok else "失败 ") + name + (f"  {info}" if info else ""))
    if not ok:
        check.failed += 1


check.failed = 0


def main():
    # 1. 同一个编号指到别的事件：不能因为「编号还在」就认
    old = [ev("rec1025", "录音", 625, 748, "人声 100 分钟")]
    new = [ev("rec1025", "录音", 625, 702, "外放或杂音 1 分钟"), ev("rec1026", "录音", 626, 749, "人声 100 分钟")]
    m = S.match_events(old, new)
    check("同编号不同事件：对到标题一致的 rec1026", m["rec1025"] and m["rec1025"][0] == "rec1026", str(m))

    # 2. 转写时间校正，录音事件整体后移 41 分钟（同标题、时长一样）
    old = [ev("rec1602", "录音", 962, 1017, "人声 41 分钟"), ev("rec1703", "录音", 1023, 1068, "身边有人说话（非本人声纹） 35 分钟")]
    new = [ev("rec1643", "录音", 1003, 1060, "人声 41 分钟"), ev("rec1744", "录音", 1064, 1109, "身边有人说话（非本人声纹） 35 分钟")]
    m = S.match_events(old, new)
    check("时间后移 41 分钟：按标题和时长对上", m["rec1602"][0] == "rec1643" and m["rec1703"][0] == "rec1744", str(m))

    # 3. 通用标题（手机泳道的「抖音」）不能被对到半小时外的另一个
    old = [ev("app1000", "手机", 600, 610, "抖音")]
    new = [ev("app1040", "手机", 640, 650, "抖音")]
    m = S.match_events(old, new)
    check("手机泳道通用标题差 40 分钟：不乱对（丢掉）", m["app1000"] is None, str(m))

    # 4. 标题只差数字（时长变了）、开始差 1 分钟
    old = [ev("rec1428", "录音", 868, 883, "通话录音 15 分钟")]
    new = [ev("rec1429", "录音", 869, 880, "通话录音 11 分钟")]
    check("标题只差数字：对上", S.match_events(old, new)["rec1428"][0] == "rec1429")

    # 4b. 对话泳道：标题是成稿 core 的标题，换一版成稿就换说法；时间对得上就认（10-16 凌晨「整理方案敲定」→「个人记录系统改造」被丢）
    old = [ev("talk1025", "对话", 625, 682, "整理方案敲定"), ev("talk2119", "对话", 1279, 1302, "晚间开车同车人")]
    new = [ev("talk1025", "对话", 625, 682, "个人记录系统改造"), ev("talk2119", "对话", 1279, 1302, "晚间接王姐")]
    m = S.match_events(old, new)
    check("对话泳道换了标题、时间一样：对上", m["talk1025"][0] == "talk1025" and m["talk2119"][0] == "talk2119", str(m))
    old = [ev("app1000", "手机", 600, 660, "抖音")]
    new = [ev("app1000", "手机", 600, 660, "微信")]
    check("别的泳道换了标题（不像）：仍不认", S.match_events(old, new)["app1000"] is None)

    # 5. 长事件被拆成碎片：不对到里面的一小段
    old = [ev("rec1933", "录音", 1173, 1245, "本人说话（多半是语音输入或自言自语） 72 分钟")]
    new = [ev("rec1940", "录音", 1180, 1184, "本人说话（多半是语音输入或自言自语） 4 分钟")]
    check("72 分钟被拆成 4 分钟碎片：不对（丢掉）", S.match_events(old, new)["rec1933"] is None)

    # 6. 微信线重出，同一分钟的两条事件编号后缀换了，要按标题对
    old = [ev("wx1922", "微信", 1162, 1162, "赵工：发送转账"), ev("wx1922a", "微信", 1162, 1162, "老陈：7900 元转账")]
    new = [ev("wx1922", "微信", 1162, 1162, "老陈：7900 元转账"), ev("wx1922a", "微信", 1162, 1162, "赵工：发送转账")]
    m = S.match_events(old, new)
    check("编号后缀互换：按标题对", m["wx1922"][0] == "wx1922a" and m["wx1922a"][0] == "wx1922", str(m))

    # 7. 一对一：两个旧事件不能认领同一个新事件
    old = [ev("rec0900", "录音", 540, 543, "身边有人说话（非本人声纹） 3 分钟"), ev("rec0903", "录音", 543, 546, "身边有人说话（非本人声纹） 3 分钟")]
    new = [ev("rec0901", "录音", 541, 544, "身边有人说话（非本人声纹） 3 分钟")]
    m = S.match_events(old, new)
    got = [v[0] for v in m.values() if v]
    check("一对一：只有一个新事件，只有一个旧事件认到", len(got) == 1 and len(set(got)) == 1, str(m))

    # 8. remap：条目保留、编号换新、对不上的从 ids 去掉；联系两头缺一头就丢
    orig = S.clean_payload({"decisions": [{"text": "定了 A", "ids": ["rec1025", "gone1"]}], "todos": [{"text": "做 B", "ids": ["gone2"], "when": "未定"}],
                            "core": [{"title": "C", "time": "10:00–11:00", "summary": "s", "ids": ["rec1025"], "imp": "3"}],
                            "links": [{"a": "rec1025", "b": "gone1", "rel": "导致"}, {"a": "rec1025", "b": "rec1025", "rel": "跟进"}],
                            "hours": {"9": "九点"}, "questions": ["问一个"], "people": [{"who": "老陈", "when": "10:00"}], "misc": ["杂"]})
    basis = {"rec1025": {"lane": "录音", "kind": "speech", "s": 625 * 60, "e": 748 * 60, "title": "人声 100 分钟"},
             "gone1": {"lane": "手机", "kind": "app", "s": 100, "e": 200, "title": "微信"}, "gone2": {"lane": "手机", "kind": "app", "s": 300, "e": 400, "title": "抖音"}}
    new = [ev("rec1025", "录音", 625, 702, "外放或杂音 1 分钟"), ev("rec1026", "录音", 626, 749, "人声 100 分钟")]
    res, stat = S.remap("2099-01-01", orig, basis, new)
    check("remap：决定的编号换成 rec1026 并去掉对不上的", res["decisions"][0]["ids"] == ["rec1026"] and res["decisions"][0]["text"] == "定了 A", str(res["decisions"]))
    check("remap：待办条目保留、编号为空、「未定」清成空", res["todos"][0]["ids"] == [] and res["todos"][0]["when"] == "", str(res["todos"]))
    check("remap：核心事件编号换新、imp 取整", res["core"][0]["ids"] == ["rec1026"] and res["core"][0]["imp"] == 3, str(res["core"]))
    check("remap：联系两头缺一头丢、自己连自己丢", res["links"] == [], str(res["links"]))
    check("remap：统计丢掉 2 个（gone1、gone2）", sorted(d["id"] for d in stat["dropped"]) == ["gone1", "gone2"], str(stat))
    check("remap：hours 的键补成两位", list(res["hours"]) == ["09"], str(res["hours"]))

    # 9. 保护判断
    check("is_skel：骨架叙述", S.is_skel({"narrated_by": "骨架（凌晨，整天）"}) and not S.is_skel({"narrated_by": "AI"}) and not S.is_skel(None))
    os.environ.pop("SKEL_ALLOW_LLM_OVER_NOON", None)
    check("allow_override：没设环境变量一律不让盖", not S.allow_override({"skel": {"mode": "noon"}}))
    os.environ["SKEL_ALLOW_LLM_OVER_NOON"] = "1"
    check("allow_override：设了也只让盖中午的半天叙述，凌晨整天的不让盖", S.allow_override({"skel": {"mode": "noon"}}) and not S.allow_override({"skel": {"mode": "night"}}))
    os.environ.pop("SKEL_ALLOW_LLM_OVER_NOON")
    check("label：模式和截止", S.label("noon", "13:00") == "骨架（中午，到 13:00）" and S.label("night", None) == "骨架（凌晨，整天）")

    print(f"\n{'全部通过' if not check.failed else str(check.failed) + ' 项失败'}")
    return 1 if check.failed else 0


if __name__ == "__main__":
    sys.exit(main())
