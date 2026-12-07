#!/usr/bin/env python3
"""test_voiceslots：声纹槽泛化（2026-10-20 通用化第 7 步）的离线测试。全在临时目录和假数据里跑：不碰外接硬盘上的真数据、不调模型、不连手机；
voice.py 用假的 speaker_id（不用 torch），理解目录换成临时目录。

「别人」的名单来自配置 voice.others（prconfig.voice_slots()）。缺省没有别人（只有本人分）；配置里只有一个别人（老陈，标签「老」）时，所有输出必须和改前写死一个别人时逐字节相同（改前的原文写在测试里当黄金值）：
  一、prconfig：voice.others 的规整（缺省、写法、标签自动取与去重、写错的项只记问题不抛错、环境变量、缺省为空、show 打码）
  二、voiceslots：格式文字（格式说明、句子分、LEGEND 举例、skip 统计句）、voice_scores.json 的新旧格式
  三、material：LEGEND / SIDE_LEGEND / 句子行标签与改前的原文逐字节相同（一个别人）、两个别人和没有别人的样子、Day 里分数的读取（老格式文件、多人文件）
  四、voice.py：用假的 speaker_id 走完整流程（一个人时文件和老版一字不差、增删换序不重算、声纹文件变了只重算那一个人、缺声纹的处理）
  五、understand.py：block.md 的 {voice_fmt}、skip 段统计句、降级说明、step_voice 传给子进程的参数

  cd scripts && python3 -m skel.test_voiceslots
"""
import json
import os
import subprocess
import sys
import tempfile
import types

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
TMP = tempfile.mkdtemp(prefix="test_voiceslots_")
os.environ["SKEL_UNDERSTAND_ROOT"] = os.path.join(TMP, "理解")      # 必须在 import understand / material 之前
os.environ.setdefault("PHONE_ID", "main")

import prconfig  # noqa: E402
import understand as U  # noqa: E402
from skel import material as M  # noqa: E402
from skel import voiceslots as VS  # noqa: E402

FAILS = []
HE = prconfig.VoiceSlot("老陈", "老")
CAO = prconfig.VoiceSlot("赵工", "赵")


def check(name, ok, detail=""):
    print(("通过 " if ok else "失败 ") + name + (f"  {str(detail)[:300]}" if detail and not ok else ""))
    if not ok:
        FAILS.append(name)


def cfg(user=None, env=None):
    """干净的 Config：不读真实的 ~/.config 和仓库里的共享配置。"""
    home = tempfile.mkdtemp(prefix="home-", dir=TMP)
    kw = {"repo_config": os.path.join(TMP, "none-repo.json"), "user_config": os.path.join(TMP, "none-user.json")}
    if user is not None:
        p = os.path.join(home, "user.json")
        open(p, "w", encoding="utf-8").write(json.dumps(user, ensure_ascii=False))
        kw["user_config"] = p
    e = dict(env or {})
    return prconfig.Config(env=e, home=home, strict=True, **kw)


class Patched:
    """临时把配置里的声纹槽换成指定的（prconfig.voice_slots 是模块级函数，material、understand 经 voiceslots 每次现读）。"""

    def __init__(self, slots):
        self.slots = list(slots)

    def __enter__(self):
        self.old = prconfig.voice_slots
        prconfig.voice_slots = lambda: list(self.slots)

    def __exit__(self, *a):
        prconfig.voice_slots = self.old


# ================================================================ 一、prconfig：voice.others
def test_prconfig():
    c = cfg()
    check("缺省：没有别人（空列表），不报问题", c.voice_slots() == [] and c.voice_problems() == [] and c.get("voice.others") == [], c.voice_slots())
    check("缺省值是空列表（新用户没有别人，名单只来自配置；配置里每项是 {name, label}）", prconfig.DEFAULTS["voice"]["others"] == [])
    check("voice.others 是个人类键、show 里打码", "voice.others" in prconfig.PERSONAL and "voice.others" in prconfig.MASK_ON_SHOW)
    check("show 打码：看不到名字", "老陈" not in json.dumps(cfg({"voice": {"others": ["老陈"]}}).masked(), ensure_ascii=False))
    check("module 级 voice_slots() / voice_problems() 在（和 Config 同一个结果）", callable(prconfig.voice_slots) and callable(prconfig.voice_problems))

    ns = prconfig.norm_voice_slots
    check("写法：姓名字符串 = 只有 name；标签取第一个字", ns(["赵工"])[0] == [CAO])
    check("写法：{name, label} 的标签原样保留（可以是别的字）", ns([{"name": "赵工", "label": "工"}])[0] == [prconfig.VoiceSlot("赵工", "工")])
    check("写法：字符串和字典可以混着写，顺序不变（顺序决定句子行里分数的先后）", ns(["老陈", {"name": "赵工"}, "阿梅"])[0] == [HE, CAO, prconfig.VoiceSlot("阿梅", "阿")])
    check("标签重了：先到先得，后面的取更长的前缀（加人不会改前面人的标签）", ns(["老陈", "老周"])[0] == [HE, prconfig.VoiceSlot("老周", "老周")])
    check("标签不能占用「本」：本田 → 本田", ns(["本田"])[0] == [prconfig.VoiceSlot("本田", "本田")])
    check("明确写了的标签优先于别人自动取的：后面的人写了「老」，前面没写标签的人让出来", ns(["老周", {"name": "老陈", "label": "老"}])[0] == [prconfig.VoiceSlot("老周", "老周"), HE])
    check("空 / None / 空列表 / 空串 = 没有别人，不报问题", all(ns(v) == ([], []) for v in ([], None, "")))
    for bad, why in ((["a/b"], "路径分隔符"), ([".hidden"], "点开头"), (["本人"], "本人"), ([{"name": ""}], "空名字"), ([{"label": "x"}], "没有 name"),
                     (["REPLACE_ME"], "占位"), ([42], "不是字符串也不是字典")):
        got, probs = ns(bad)
        check(f"写错的项（{why}）：跳过，记一条问题，不抛错", got == [] and len(probs) == 1, (got, probs))
    got, probs = ns(["老陈", "老陈"])
    check("同一个人写两次：后面的忽略并记问题", got == [HE] and len(probs) == 1, probs)
    got, probs = ns([{"name": "赵工", "label": "3"}, {"name": "阿梅", "label": "a/b"}, {"name": "王姐", "label": "本"}])
    check("标签写得不合规（数字、斜杠、和「本」重）：忽略写的、改用自动取的，并记问题", [s.label for s in got] == ["赵", "阿", "王"] and len(probs) == 3, (got, probs))
    got, probs = ns([{"name": "甲", "label": "x"}, {"name": "乙", "label": "x"}])
    check("两个人写了同一个标签：后面那个改用自动取的", [s.label for s in got] == ["x", "乙"] and len(probs) == 1, (got, probs))
    got, probs = ns("老陈")
    check("整体不是列表：没有别人 + 一条问题", got == [] and len(probs) == 1)
    got, probs = ns(["潘某"], owner_names=["潘某"])
    check("名字就是本人（owner.name）：不当别人", got == [] and len(probs) == 1, probs)
    check("取不出不重复的标签（名字只有一个字且已被占）：这一项忽略并提醒手写", ns([{"name": "老", "label": "老"}, "老"])[1] != [], ns([{"name": "老", "label": "老"}, "老"]))

    c2 = cfg({"voice": {"others": [{"name": "赵工", "label": "赵"}, "老陈"]}})
    check("本机配置文件覆盖缺省（整个列表替换，不是追加）", c2.voice_slots() == [CAO, HE], c2.voice_slots())
    c3 = cfg(env={"PR__VOICE__OTHERS": '[{"name": "赵工"}, {"name": "老陈", "label": "老"}]'})
    check("环境变量 PR__VOICE__OTHERS 写 JSON 列表", c3.voice_slots() == [CAO, HE], c3.voice_slots())
    c4 = cfg(env={"PR__VOICE__OTHERS": "赵工, 老陈"})
    check("环境变量 PR__VOICE__OTHERS 写逗号分隔的名字", c4.voice_slots() == [CAO, HE], c4.voice_slots())
    c5 = cfg({"voice": {"others": []}})
    check("配置里写空列表 = 明确不要别人", c5.voice_slots() == [])
    c6 = cfg({"voice": {"others": ["老陈", "a/b"]}})
    check("配置里有写错的项：好的照用，问题可查", c6.voice_slots() == [HE] and len(c6.voice_problems()) == 1)
    check("配置里 owner.name 同名的项被拒（本人不算别人）", cfg({"owner": {"name": "老陈"}, "voice": {"others": ["老陈", "赵工"]}}).voice_slots() == [CAO])

    # doctor 报告里有声纹槽这一项，问题也报出来
    root = os.path.join(TMP, "doc-root")
    os.makedirs(os.path.join(root, "个人记录", "手机", "PhoneX", "voiceprint"))
    open(os.path.join(root, "个人记录", "手机", "PhoneX", "voiceprint", "赵工.npy"), "w").write("x")
    devs = os.path.join(TMP, "doc-devices.json")
    json.dump({"main": {"label": "PhoneX"}}, open(devs, "w"))
    cd = cfg({"paths": {"data_root": root, "require_mount": False}, "devices": {"file": devs}, "lines": {"phone": False},
              "voice": {"others": ["赵工", "阿梅", "a/b"]}})
    rep = prconfig.doctor(cd, skip=("adb",))
    rows = [(lv, t) for ln, lv, t in rep.items if ln == "录音转写" and ("声纹" in t or "voice.others" in t)]
    txt = "\n".join(t for _, t in rows)
    check("doctor：列出声纹槽和格式", "别人的声纹槽 赵工（标签 赵）、阿梅（标签 阿）" in txt and "本0.40/赵0.30/阿0.30" in txt, txt)
    check("doctor：有声纹文件的绿、没有的黄并说怎么建", any(lv == "ok" and "声纹 赵工 在" in t for lv, t in rows) and any(lv == "warn" and "声纹 阿梅 还没有" in t and "enroll --name 阿梅" in t for lv, t in rows), txt)
    check("doctor：写错的项报黄", any(lv == "warn" and t.startswith("voice.others：") and "a/b" in t for lv, t in rows), txt)
    cd2 = cfg({"paths": {"data_root": root, "require_mount": False}, "devices": {"file": devs}, "lines": {"phone": False}, "voice": {"others": []}})
    txt2 = "\n".join(t for ln, lv, t in prconfig.doctor(cd2, skip=("adb",)).items if ln == "录音转写")
    check("doctor：没有别人时说明「只有本人分、声纹打分跳过」", "voice.others 为空" in txt2, txt2)


# ================================================================ 二、voiceslots：格式文字、缓存文件格式
def test_voiceslots():
    check("格式说明：一个别人 = 本人分/老陈分（block.md 的 {voice_fmt}，和改前写死的一字不差）", VS.fmt([HE]) == "本人分/老陈分")
    check("格式说明：两个别人接着往后写；没有别人只有本人分", VS.fmt([HE, CAO]) == "本人分/老陈分/赵工分" and VS.fmt([]) == "本人分")
    check("句子分：本人和别人都有 → 本0.40/老0.30", VS.score_text(0.4, {"老陈": 0.3}, [HE]) == "本0.40/老0.30")
    check("句子分：哪个没有就只写其余的，都没有是空串", VS.score_text(0.4, {"老陈": None}, [HE]) == "本0.40" and VS.score_text(None, {"老陈": 0.3}, [HE]) == "老0.30"
          and VS.score_text(None, {}, [HE]) == "" and VS.score_text(None, None, [HE]) == "")
    check("句子分：0 分也写（0.0 不是没有）", VS.score_text(0.0, {"老陈": 0.0}, [HE]) == "本0.00/老0.00")
    check("句子分：两个别人，顺序是配置里的顺序，缺哪个跳哪个", VS.score_text(0.4, {"老陈": 0.3, "赵工": 0.12}, [HE, CAO]) == "本0.40/老0.30/赵0.12"
          and VS.score_text(0.4, {"赵工": 0.12}, [HE, CAO]) == "本0.40/赵0.12" and VS.score_text(0.4, {"老陈": 0.3, "赵工": 0.12}, [CAO, HE]) == "本0.40/赵0.12/老0.30")
    check("句子分：配置里没有的人（文件里还留着）不显示", VS.score_text(0.4, {"老陈": 0.3, "阿梅": 0.9}, [HE]) == "本0.40/老0.30" and VS.score_text(0.4, {"老陈": 0.3}, []) == "本0.40")
    check("LEGEND 举例：一个别人和改前一字不差", VS.legend_examples([HE]) == "`本0.31`=像本人的程度，`老0.72`=像老陈的程度")
    check("LEGEND 举例：两个别人分数举例依次换、超过四个循环；没有别人只有本人",
          VS.legend_examples([HE, CAO]) == "`本0.31`=像本人的程度，`老0.72`=像老陈的程度，`赵0.18`=像赵工的程度" and VS.legend_examples([]) == "`本0.31`=像本人的程度"
          and VS.legend_examples([HE] * 5).count("0.72") == 2)
    check("SIDE_LEGEND 举例：「，比如老陈」；两个人用顿号；没有别人就不举", VS.side_example([HE]) == "，比如老陈" and VS.side_example([HE, CAO]) == "，比如老陈、赵工" and VS.side_example([]) == "")
    sents = [{"vs": {"老陈": 0.7, "赵工": 0.1}}, {"vs": {"老陈": 0.6, "赵工": 0.9}}, {"vs": {"老陈": 0.59}}, {"vs": {"老陈": None}}, {}]
    check("skip 统计句：一个别人和改前的写法一字不差（阈值 0.60 含等号）", VS.hit_counts_text(sents, [HE]) == "，像老陈（老分≥0.60）2 句")
    check("skip 统计句：两个别人各算各的；没有别人是空串", VS.hit_counts_text(sents, [HE, CAO]) == "，像老陈（老分≥0.60）2 句，像赵工（赵分≥0.60）1 句" and VS.hit_counts_text(sents, []) == "")

    old = {"name": "老陈", "day": "2026-10-14", "voiceprint_sig": "1664-1", "model": "m", "n_rows": 3, "n_scored": 1, "updated": "t", "scores": {"1.000": 0.5, "2.000": None}}
    check("缓存文件：老格式（一个人）读成 {姓名: {句子键: 分}}", VS.scores_by_name(old) == {"老陈": {"1.000": 0.5, "2.000": None}})
    new = dict(old, others={"赵工": {"voiceprint_sig": "9-9", "n_scored": 1, "scores": {"1.000": 0.1}}})
    check("缓存文件：多人格式两个人都读出来，签名也在", VS.scores_by_name(new) == {"老陈": {"1.000": 0.5, "2.000": None}, "赵工": {"1.000": 0.1}}
          and VS.entries(new)["赵工"]["voiceprint_sig"] == "9-9" and VS.entries(new)["老陈"]["voiceprint_sig"] == "1664-1")
    check("缓存文件：读不懂的（不是字典、没有 name、scores 不是字典、others 里有坏项）当没有，不抛错",
          VS.scores_by_name(None) == {} and VS.scores_by_name([]) == {} and VS.scores_by_name({"scores": {"1.0": 1}}) == {} and VS.scores_by_name({"name": "老陈"}) == {"老陈": {}}
          and VS.scores_by_name({"name": "老陈", "others": {"赵工": "坏", 3: {"scores": {}}}}) == {"老陈": {}})
    built = VS.build_doc("2026-10-14", [("老陈", "1664-1", {"1.000": 0.5, "2.000": None})], "m", 3, "t")
    check("写缓存：一个人时和老版 voice.py 写的一字不差（键的顺序也一样，没有 others）", json.dumps(built, ensure_ascii=False) == json.dumps(old, ensure_ascii=False), built)
    two = VS.build_doc("2026-10-14", [("老陈", "1664-1", {"1.000": 0.5, "2.000": None}), ("赵工", "9-9", {"1.000": 0.1})], "m", 3, "t")
    check("写缓存：第二个人起放进 others，各有签名和打了分的句数", two["name"] == "老陈" and list(two["others"]) == ["赵工"] and two["others"]["赵工"] == {"voiceprint_sig": "9-9", "n_scored": 1, "scores": {"1.000": 0.1}}
          and {k: v for k, v in two.items() if k != "others"} == old)
    try:
        VS.build_doc("d", [], "m", 0, "t")
        check("写缓存：没有人不能写", False)
    except ValueError:
        check("写缓存：没有人不能写", True)


# ================================================================ 三、material：改前的原文、两个别人、没有别人
OLD_LEGEND = ("格式：`时:分:秒 [说话人号·谁·本人分/老陈分·时长·标记] 文字`。说话人号 S1、S2 是转写分出的声音编号（同一段里编号一致，跨段不一定）；"
              "谁=本人/他人/不确定（声纹判的，仅供参考）；声纹分是这句话和已登记声纹的余弦相似度，`本0.31`=像本人的程度，`老0.72`=像老陈的程度，分越高越像，"
              "哪个没算出来（句子太短、对不上音频）就不写；通话信道没有登记样本，通话里的分不要套当面的阈值；"
              "时长只在单句 20 秒以上才写（很长的一句往往是连续播放或朗读）；media=转写管线判为视频、外放声音；drop:xx=被丢弃的原因（正常不会出现）。"
              "`──` 开头是同时段手机、位置、通话、电脑上本人发出的消息的变化，只在变化时写；`══` 是语音段边界。")
OLD_SIDE_LEGEND = ("微信通话的句子按原录音的左右声道分好了，标在方括号开头：对方=电话那头说的；本方=本人这边的麦克风（本人，或者坐在旁边一起听的人，比如老陈），"
                   "后面的谁和声纹分用来分本人和旁边的人；双方=一句里两边都有声音，多半是转写把两个人的话并成了一句，或者两边同时说话，按内容分。"
                   "这个分法按声音来，比说话人号和声纹分可靠，所以这些句子不再写说话人号。")
OLD_BLOCK_LINE = "下面是这一块的逐句转写，格式 `HH:MM:SS [说话人号·声纹判定·本人分/老陈分] 文本`，中间穿插同时段的手机、位置、通话变化（以 ── 开头），以及电脑线交来的本人在电脑上发出的原文（如有）。"


def row(spk="S1", who="他人", score=None, vs=None, t=0.0, e=2.0, side="", media=False, drop=""):
    return {"t": t, "e": e, "spk": spk, "who": who, "score": score, "vs": vs if vs is not None else {}, "text": "x", "file": "", "src": "", "media": media, "drop": drop, "chunk": "", "i": 0, "side": side}


def test_material():
    with Patched([HE]):
        check("LEGEND：一个别人（老陈）时和改前的原文逐字节相同", M.legend() == OLD_LEGEND, M.legend())
        check("SIDE_LEGEND：一个别人时和改前的原文逐字节相同", M.side_legend() == OLD_SIDE_LEGEND, M.side_legend())
        check("旧名字 M.LEGEND / M.SIDE_LEGEND 还能用（读配置现算）", M.LEGEND == OLD_LEGEND and M.SIDE_LEGEND == OLD_SIDE_LEGEND)
        want = {  # 改前 sent_tag 的输出，一个别人时逐条一样
            "有本人分有老分": (row(score=0.4, vs={"老陈": 0.3}), "[S1·他人·本0.40/老0.30]"),
            "只有本人分": (row(score=0.4, vs={"老陈": None}), "[S1·他人·本0.40]"),
            "只有老分": (row(vs={"老陈": 0.3}), "[S1·他人·老0.30]"),
            "都没有": (row(), "[S1·他人]"),
            "没说话人号": (row(spk="", who="不确定", score=0.1, vs={"老陈": 0.2}), "[S?·不确定·本0.10/老0.20]"),
            "单句 20 秒 + media + drop": (row(score=0.4, vs={"老陈": 0.3}, e=25.0, media=True, drop="播报"), "[S1·他人·本0.40/老0.30·25秒·media·drop:播报]"),
            "本方带分": (row(who="本人", score=0.8, vs={"老陈": 0.1}, side="本方"), "[本方·本人·本0.80/老0.10]"),
            "本方没分": (row(who="不确定", side="本方"), "[本方·不确定]"),
            "对方不写分": (row(score=0.9, vs={"老陈": 0.9}, side="对方"), "[对方]"),
            "双方不写分": (row(score=0.9, vs={"老陈": 0.9}, side="双方"), "[双方]"),
        }
        for name, (r, exp) in want.items():
            check(f"句子行标签（一个别人）：{name} = {exp}", M.sent_tag(r) == exp, M.sent_tag(r))
        check("sent_tag 旧调法 sent_tag(r) 不传 slots 也行（取配置）", M.sent_tag(row(score=0.4, vs={"老陈": 0.3})) == "[S1·他人·本0.40/老0.30]")
    two = [HE, CAO]
    r = row(score=0.4, vs={"老陈": 0.3, "赵工": 0.12})
    check("句子行标签（两个别人）：本0.40/老0.30/赵0.12", M.sent_tag(r, two) == "[S1·他人·本0.40/老0.30/赵0.12]", M.sent_tag(r, two))
    check("句子行标签（两个别人）：缺的跳过", M.sent_tag(row(score=0.4, vs={"赵工": 0.12}), two) == "[S1·他人·本0.40/赵0.12]" and M.sent_tag(row(vs={"老陈": 0.3}), two) == "[S1·他人·老0.30]")
    check("句子行标签（两个别人）：本方带分", M.sent_tag(row(who="本人", score=0.8, vs={"赵工": 0.1}, side="本方"), two) == "[本方·本人·本0.80/赵0.10]")
    lg = M.legend(two)
    check("LEGEND（两个别人）：格式说明、举例都带两个人，不再只有老陈", "[说话人号·谁·本人分/老陈分/赵工分·时长·标记]" in lg and "`老0.72`=像老陈的程度，`赵0.18`=像赵工的程度，分越高越像" in lg, lg[:200])
    check("LEGEND（两个别人）：除了格式说明和举例两处，其余和改前逐字相同", lg.replace("/赵工分", "").replace("，`赵0.18`=像赵工的程度", "") == OLD_LEGEND)
    check("SIDE_LEGEND（两个别人）：旁边的人举例两个人", "（本人，或者坐在旁边一起听的人，比如老陈、赵工）" in M.side_legend(two))
    one_caomin = [CAO]
    check("换一个人用（别人只有赵工）：LEGEND、句子标签里不再有「老」", "老" not in M.legend(one_caomin) and "老" not in M.side_legend(one_caomin)
          and M.sent_tag(row(score=0.4, vs={"赵工": 0.2}), one_caomin) == "[S1·他人·本0.40/赵0.20]" and "[说话人号·谁·本人分/赵工分·时长·标记]" in M.legend(one_caomin))
    lg0, sd0 = M.legend([]), M.side_legend([])
    check("没有别人：LEGEND 只有本人分、没有任何人名；SIDE_LEGEND 不举例", "[说话人号·谁·本人分·时长·标记]" in lg0 and "老陈" not in lg0 and "老陈" not in sd0 and "（本人，或者坐在旁边一起听的人），" in sd0
          and M.sent_tag(row(score=0.4, vs={"老陈": 0.3}), []) == "[S1·他人·本0.40]")

    # Day 里读分数：老格式文件（一个人）、多人文件、没有文件
    day = "2026-10-14"
    out = os.path.join(os.environ["SKEL_UNDERSTAND_ROOT"], day)
    os.makedirs(out, exist_ok=True)
    rows = [{"t": 100.5, "end": 103.0, "spk": "S1", "who": "他人", "me": 0.4, "text": "甲"},
            {"t": 110.25, "end": 112.0, "spk": "S2", "who": "本人", "me": 0.8, "text": "乙"},
            {"t": 120.0, "end": 121.0, "spk": "S1", "who": "他人", "text": "丙"}]

    def make_day():
        d = M.Day.__new__(M.Day)
        d.day, d.base, d.d0 = day, "unused", 0.0
        return d

    real_jsonl = M.collect._jsonl
    M.collect._jsonl = lambda path: [dict(r) for r in rows]
    try:
        vp = os.path.join(out, "voice_scores.json")
        old_doc = {"name": "老陈", "day": day, "voiceprint_sig": "s", "model": "m", "n_rows": 3, "n_scored": 2, "updated": "t", "scores": {"100.500": 0.3, "110.250": 0.7, "120.000": None}}
        json.dump(old_doc, open(vp, "w", encoding="utf-8"), ensure_ascii=False)
        with Patched([HE]):
            ss = make_day().all_sents
            check("Day：老格式的 voice_scores.json（只有老陈）读出来是 vs={'老陈': 分}", [x["vs"] for x in ss] == [{"老陈": 0.3}, {"老陈": 0.7}, {"老陈": None}], [x["vs"] for x in ss])
            check("Day：句子行标签和改前一样", [M.sent_tag(x) for x in ss] == ["[S1·他人·本0.40/老0.30]", "[S2·本人·本0.80/老0.70]", "[S1·他人]"], [M.sent_tag(x) for x in ss])
        two_doc = dict(old_doc, others={"赵工": {"voiceprint_sig": "s2", "n_scored": 2, "scores": {"100.500": 0.11, "110.250": None}}})
        json.dump(two_doc, open(vp, "w", encoding="utf-8"), ensure_ascii=False)
        with Patched(two):
            ss = make_day().all_sents
            check("Day：多人文件两个人的分都读出来，缺的是 None", [x["vs"] for x in ss] == [{"老陈": 0.3, "赵工": 0.11}, {"老陈": 0.7, "赵工": None}, {"老陈": None, "赵工": None}], [x["vs"] for x in ss])
            check("Day：多人文件的句子行标签", [M.sent_tag(x, two) for x in ss] == ["[S1·他人·本0.40/老0.30/赵0.11]", "[S2·本人·本0.80/老0.70]", "[S1·他人]"], [M.sent_tag(x, two) for x in ss])
        with Patched([HE]):
            ss = make_day().all_sents
            check("Day：配置里只剩老陈时，文件里多出来的赵工不显示", [M.sent_tag(x) for x in ss][0] == "[S1·他人·本0.40/老0.30]")
        with Patched([CAO]):
            ss = make_day().all_sents
            check("Day：换成只有赵工时，文件里的老陈分不显示（也不会把老陈的分当成赵工的）", [M.sent_tag(x) for x in ss] == ["[S1·他人·本0.40/赵0.11]", "[S2·本人·本0.80]", "[S1·他人]"], [M.sent_tag(x) for x in ss])
        with Patched([HE, CAO]):
            json.dump(old_doc, open(vp, "w", encoding="utf-8"), ensure_ascii=False)
            ss = make_day().all_sents
            check("Day：配置两个人但文件里只有老陈（赵工还没算）：赵工那一项是 None，句子行只写已有的", [M.sent_tag(x, two) for x in ss][0] == "[S1·他人·本0.40/老0.30]" and ss[0]["vs"]["赵工"] is None)
        os.remove(vp)
        with Patched([HE]):
            ss = make_day().all_sents
            check("Day：没有 voice_scores.json：句子行只有本人分", [M.sent_tag(x) for x in ss] == ["[S1·他人·本0.40]", "[S2·本人·本0.80]", "[S1·他人]"], [M.sent_tag(x) for x in ss])
    finally:
        M.collect._jsonl = real_jsonl
    n = M.norm_sentence({"t": 5, "end": 6, "me": 0.5}, 0)
    check("norm_sentence：字段 vs 是空字典，不再有 he", n["vs"] == {} and "he" not in n)

    # 环境变量走到底：子进程里 PR__VOICE__OTHERS → material.legend()
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PR__", "SKEL_"))}
    env["PR__VOICE__OTHERS"] = '[{"name": "赵工"}, {"name": "阿梅"}]'
    r = subprocess.run([sys.executable, "-I", "-X", "utf8", "-c", f"import sys; sys.path.insert(0, {SCRIPTS!r}); from skel import material as M; print(M.legend()[:60]); print(M.side_legend()[-120:-80])"],
                       capture_output=True, text=True, env=env, cwd=TMP)
    check("环境变量 PR__VOICE__OTHERS 在子进程里生效（LEGEND 里是赵工、阿梅）", "本人分/赵工分/阿梅分" in r.stdout, r.stdout + r.stderr[-300:])


# ================================================================ 四、voice.py：假的 speaker_id 走完整流程
def test_voice_py():
    from skel import voice as V
    base = os.path.join(TMP, "phone")
    vpdir = os.path.join(base, "voiceprint")
    os.makedirs(vpdir, exist_ok=True)

    def put_vp(name, size=10):
        open(os.path.join(vpdir, name + ".npy"), "wb").write(b"x" * size)

    put_vp("老陈")
    put_vp("赵工")
    day = "2026-10-14"
    rows = [{"t": 100.0 + i, "chunk": "c1" if i < 3 else "c2"} for i in range(5)]
    rows.append({"t": 200.0, "chunk": "c3"})
    calls = []
    bias = {"老陈": 0.5, "赵工": 0.2, "阿梅": 0.1}

    def score_rows(b, d, todo, name=None):
        calls.append((name, len(todo)))
        return [None if r["t"] == 104.0 else 0.1 + (r["t"] - 100.0) / 1000 + bias[name] for r in todo]

    fake = types.SimpleNamespace(BASE=base, MODEL_ID="fake-model", read_rows=lambda b, d: [dict(r) for r in rows], score_rows=score_rows)
    sys.modules["speaker_id"] = fake
    V.LOCK = os.path.join(TMP, "voice.lock")
    V.log = lambda msg: None
    out = os.path.join(TMP, "voice-out")
    path = os.path.join(out, "voice_scores.json")

    def load():
        return json.load(open(path, encoding="utf-8"))

    def clear():
        calls.clear()

    try:
        res = V.run(day, ["老陈"], out)
        d1 = load()
        sig_he = V.vp_sig(base, "老陈")
        expect_scores = {f"{r['t']:.3f}": (None if r["t"] == 104.0 else round(0.1 + (r["t"] - 100.0) / 1000 + 0.5, 3)) for r in rows}
        old_style = {"name": "老陈", "day": day, "voiceprint_sig": sig_he, "model": "fake-model", "n_rows": 6, "n_scored": 5, "updated": d1["updated"], "scores": expect_scores}
        check("voice.py 一个人：写出的文件和老版 voice.py 的格式一字不差（键顺序、n_scored、没有 others）", json.dumps(d1, ensure_ascii=False) == json.dumps(old_style, ensure_ascii=False), d1)
        check("voice.py 一个人：返回值和老版一样（day、n_rows、computed、n_scored、seconds）", set(res) == {"day", "n_rows", "computed", "n_scored", "seconds"} and res["computed"] == 6 and res["n_scored"] == 5, res)
        check("voice.py 一个人：按块整块算，调了一次 score_rows", calls == [("老陈", 6)], calls)
        clear()
        before = open(path, "rb").read()
        res = V.run(day, ["老陈"], out)
        check("再跑一遍：全部缓存，不调 score_rows、不重写文件，返回值和老版一样", calls == [] and open(path, "rb").read() == before and res == {"day": day, "n_rows": 6, "computed": 0}, (calls, res))
        with Patched([HE]):
            res = V.run(day, None, out)
        check("name=None = 配置里的全部人（这里是老陈），已缓存也不重算", calls == [] and res["computed"] == 0, (calls, res))

        # 加第二个人
        res = V.run(day, ["老陈", "赵工"], out)
        d2 = load()
        check("加第二个人：只算赵工，老陈的分原样不动", calls == [("赵工", 6)] and d2["scores"] == expect_scores, calls)
        check("加第二个人：赵工放进 others，最外层仍是老陈（老读法能读）", d2["name"] == "老陈" and list(d2["others"]) == ["赵工"] and d2["others"]["赵工"]["n_scored"] == 5
              and d2["others"]["赵工"]["voiceprint_sig"] == V.vp_sig(base, "赵工"), d2.get("others"))
        check("加第二个人：返回值多了每个人打了多少句", res["n_scored_by_name"] == {"老陈": 5, "赵工": 5} and res["computed"] == 6, res)
        check("加第二个人：material 的读法能读出两个人", VS.scores_by_name(d2).keys() == {"老陈", "赵工"})
        clear()
        before = open(path, "rb").read()
        V.run(day, ["老陈", "赵工"], out)
        check("两个人都已缓存：不重算、不重写", calls == [] and open(path, "rb").read() == before)

        # 换顺序、去掉一个人
        clear()
        V.run(day, ["赵工", "老陈"], out)
        check("换顺序：不重算（缓存按姓名找，不按位置）", calls == [])
        V.run(day, ["赵工"], out, force=False)
        check("只算赵工：不重算", calls == [])
        # 声纹文件变了：只重算那个人
        put_vp("赵工", size=20)
        V.run(day, ["老陈", "赵工"], out)
        d3 = load()
        check("赵工的声纹文件变了：只重算赵工、老陈不动", calls == [("赵工", 6)] and d3["others"]["赵工"]["voiceprint_sig"] == V.vp_sig(base, "赵工") and d3["scores"] == expect_scores, calls)
        clear()
        V.run(day, ["老陈", "赵工"], out, force=True)
        check("--force：每个人都重算", sorted(calls) == [("老陈", 6), ("赵工", 6)], calls)
        # 缺块：新增一句来自新块
        rows.append({"t": 300.0, "chunk": "c4"})
        clear()
        V.run(day, ["老陈", "赵工"], out)
        check("文字稿多了一个块：每个人只重算缺的那个块（1 句）", sorted(calls) == [("老陈", 1), ("赵工", 1)], calls)
        check("多出来的句子两个人都有分", load()["scores"]["300.000"] is not None and load()["others"]["赵工"]["scores"]["300.000"] is not None)

        # 缺声纹
        clear()
        out2 = os.path.join(TMP, "voice-out2")
        res = V.run(day, ["老陈", "阿梅"], out2)
        d4 = json.load(open(os.path.join(out2, "voice_scores.json"), encoding="utf-8"))
        check("两个人其中一个还没建声纹：跳过他、照算另一个，结果里写出 missing", calls == [("老陈", 7)] and res.get("missing") == ["阿梅"] and d4["name"] == "老陈" and "others" not in d4, (calls, res))
        clear()
        res = V.run(day, ["老陈", "阿梅"], out2)
        check("缺声纹的人在已缓存时也提醒 missing，不写文件", calls == [] and res == {"day": day, "n_rows": 7, "computed": 0, "missing": ["阿梅"]}, res)
        try:
            V.run(day, ["阿梅"], os.path.join(TMP, "voice-out3"))
            check("只有一个人且没有声纹：和以前一样报错（这一步失败，降级说明会出现）", False)
        except FileNotFoundError:
            check("只有一个人且没有声纹：和以前一样报错（这一步失败，降级说明会出现）", True)
        try:
            V.run(day, ["阿梅", "王姐"], os.path.join(TMP, "voice-out3"))
            check("几个人都没有声纹：报错", False)
        except FileNotFoundError as e:
            check("几个人都没有声纹：报错并列出名字", "阿梅" in str(e) and "王姐" in str(e), e)
        check("没写任何文件到失败的输出目录", not os.path.exists(os.path.join(TMP, "voice-out3")))
        clear()
        res = V.run(day, [], os.path.join(TMP, "voice-out4"))
        check("名单是空的：不算、不读音频、不写文件", calls == [] and res["names"] == [] and not os.path.exists(os.path.join(TMP, "voice-out4")), res)
        with Patched([]):
            res = V.run(day, None, os.path.join(TMP, "voice-out4"))
            check("name=None 且配置里没有别人：同上", calls == [] and not os.path.exists(os.path.join(TMP, "voice-out4")), res)
        with Patched([CAO, HE]):
            clear()
            V.run(day, None, out)
            check("name=None 读配置（赵工、老陈）：都已缓存，不重算", calls == [])
        # 老格式文件（以前 voice.py 写的）原样被新版认：不重算
        out5 = os.path.join(TMP, "voice-out5")
        os.makedirs(out5)
        legacy = dict(old_style, n_rows=7)
        legacy["scores"] = dict(expect_scores, **{"300.000": 0.6})
        legacy["voiceprint_sig"] = V.vp_sig(base, "老陈")
        json.dump(legacy, open(os.path.join(out5, "voice_scores.json"), "w", encoding="utf-8"), ensure_ascii=False)
        before = open(os.path.join(out5, "voice_scores.json"), "rb").read()
        clear()
        V.run(day, ["老陈"], out5)
        check("盘上已有的老格式缓存文件：新版认得，不重算、不改文件", calls == [] and open(os.path.join(out5, "voice_scores.json"), "rb").read() == before, calls)
        # 老文件是别人的名字（name 不一致）→ 重算
        legacy2 = dict(legacy, name="某某")
        json.dump(legacy2, open(os.path.join(out5, "voice_scores.json"), "w", encoding="utf-8"), ensure_ascii=False)
        clear()
        V.run(day, ["老陈"], out5)
        check("老文件里是别的人的分：不能当成老陈的，重算并覆盖", calls == [("老陈", 7)] and json.load(open(os.path.join(out5, "voice_scores.json"), encoding="utf-8"))["name"] == "老陈", calls)
    finally:
        sys.modules.pop("speaker_id", None)
    # 命令行参数
    import argparse  # noqa: F401
    src = open(os.path.join(HERE, "voice.py"), encoding="utf-8").read()
    check("命令行 --name 可重复给，不给就用配置", 'action="append"' in src and "name=None" in src)


# ================================================================ 五、understand.py：提示词、统计句、降级说明、传给子进程的参数
def test_understand():
    raw = open(os.path.join(U.PROMPTS, "block.md"), encoding="utf-8").read()
    check("block.md 模板里是 {voice_fmt} 占位符（不再写死老陈）", "[说话人号·声纹判定·{voice_fmt}]" in raw and "本人分/老陈分" not in raw)
    with Patched([HE]):
        filled = U.read_prompt(os.path.join(U.PROMPTS, "block.md"))
        line = filled.splitlines()[4]
        check("block.md 填好后（一个别人）第 5 行和改前的文件原文逐字节相同", line == OLD_BLOCK_LINE, line)
        check("block.md 填好后没有留下占位符，别的行没动", "{voice_fmt}" not in filled and filled.replace(line, "X") == raw.replace(raw.splitlines()[4], "X"))
    with Patched([HE, CAO]):
        check("block.md（两个别人）：本人分/老陈分/赵工分", "[说话人号·声纹判定·本人分/老陈分/赵工分]" in U.read_prompt(os.path.join(U.PROMPTS, "block.md")))
    with Patched([]):
        check("block.md（没有别人）：只有本人分", "[说话人号·声纹判定·本人分]" in U.read_prompt(os.path.join(U.PROMPTS, "block.md")))
    others = [p for p in os.listdir(U.PROMPTS) if p.endswith(".md") and p != "block.md" and "{voice_fmt}" in open(os.path.join(U.PROMPTS, p), encoding="utf-8").read()]
    check("别的提示词里没有 {voice_fmt}", others == [], others)

    # skip 段统计句
    sents = [{"t": 100.0, "text": "甲", "score": 0.7, "vs": {"老陈": 0.2, "赵工": 0.8}}, {"t": 110.0, "text": "乙", "score": 0.1, "vs": {"老陈": 0.65, "赵工": 0.1}},
             {"t": 120.0, "text": "丙", "score": None, "vs": {"老陈": None, "赵工": None}}]
    ctx = types.SimpleNamespace(sents=sents, segs=[])
    run = types.SimpleNamespace(ctx=lambda: ctx)
    plan = {"skip": [{"ranges": [["00:01:00", "00:03:00"]], "n": 3, "chars": 3, "why": "外放"}]}
    with Patched([HE]):
        t1 = U.skip_text(run, plan)
    check("skip 段统计句（一个别人）：和改前的写法一字不差", t1.endswith("声纹像本人（本分≥0.60）1 句，像老陈（老分≥0.60）1 句；像本人的有：00:01:40「甲」"), t1)
    with Patched([HE, CAO]):
        t2 = U.skip_text(run, plan)
    check("skip 段统计句（两个别人）：每个人各一段", "声纹像本人（本分≥0.60）1 句，像老陈（老分≥0.60）1 句，像赵工（赵分≥0.60）1 句；像本人的有：" in t2, t2)
    with Patched([]):
        t0 = U.skip_text(run, plan)
    check("skip 段统计句（没有别人）：只有本人", "声纹像本人（本分≥0.60）1 句；像本人的有：" in t0 and "像老陈" not in t0, t0)

    # 降级说明
    with Patched([HE]):
        s1 = U.STEP_SENTENCE["voice"].format(why="W", who="、".join(VS.names()) or "别人")
    check("降级说明（一个别人）：和改前一字不差", s1 == "声纹打分这步没成功（W），说话人是不是老陈只能靠转写和上下文判断，可能不准", s1)
    with Patched([HE, CAO]):
        s2 = U.STEP_SENTENCE["voice"].format(why="W", who="、".join(VS.names()) or "别人")
    check("降级说明（两个别人）：说话人是不是老陈、赵工", "说话人是不是老陈、赵工只能靠" in s2, s2)
    check("别的步骤的降级说明不受影响（format 多传一个 who 参数不报错）", all("{" not in v.format(why="W", who="X") for k, v in U.STEP_SENTENCE.items()))

    # step_voice：传给子进程的参数
    captured = []

    def fake_run(cmd, **kw):
        captured.append(cmd)
        return types.SimpleNamespace(returncode=0, stderr="", stdout="{}")

    real_run = U.subprocess.run
    U.subprocess.run = fake_run
    r = types.SimpleNamespace(day="2026-10-14", out="/tmp/o", force=False, phone="main", ctx=lambda: types.SimpleNamespace(sents=[{"t": 100.0, "text": "甲"}]))
    try:
        with Patched([HE]):
            U.step_voice(r)
        check("step_voice（一个别人）：--name 老陈 逐个传给子进程", captured and captured[-1][1:] == [captured[-1][1], "2026-10-14", "--out", "/tmp/o", "--name", "老陈"] and os.path.normpath(captured[-1][1]).endswith(os.path.join("skel", "voice.py")), captured)
        with Patched([HE, CAO]):
            r.force = True
            U.step_voice(r)
        check("step_voice（两个别人 + --force）：--name 老陈 --name 赵工 --force", captured[-1][-5:] == ["--name", "老陈", "--name", "赵工", "--force"], captured[-1])
        n = len(captured)
        with Patched([]):
            U.step_voice(r)
        check("step_voice（没有别人）：不起子进程，直接跳过", len(captured) == n)
        r_quiet = types.SimpleNamespace(day="2026-10-14", out="/tmp/o", force=False, phone="main", ctx=lambda: types.SimpleNamespace(sents=[]))
        with Patched([HE]):
            U.step_voice(r_quiet)
        check("step_voice（有别人但这天没有手机语音）：不起子进程，直接跳过（不算问题、不降级）", len(captured) == n)
    finally:
        U.subprocess.run = real_run
    check("understand.py 里不再有写死的 x['he']", '["he"]' not in open(os.path.join(SCRIPTS, "understand.py"), encoding="utf-8").read() and "'he'" not in open(os.path.join(SCRIPTS, "skel", "material.py"), encoding="utf-8").read())


if __name__ == "__main__":
    for fn in (test_prconfig, test_voiceslots, test_material, test_voice_py, test_understand):
        print(f"\n== {fn.__name__}")
        fn()
    print("\n失败 %d 项：%s" % (len(FAILS), "；".join(FAILS)) if FAILS else "\n全部通过")
    sys.exit(1 if FAILS else 0)
