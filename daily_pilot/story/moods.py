"""How a day felt, read from the short mood line its organizer wrote ("累，但扛下来了", "不太舒服", "开心").

Plain word lists, no model. Two things they must get right, because the answer ends up printed in large type on
pages people show to others (the weekly verdict, the look a day is drawn in):

  * the word "不": "不开心", "不太舒服", "没那么顺" are not good days;
  * weight: being tired is an ordinary hard day; being ill, crying, a break-up is a heavy one, and a week that
    had one is never summed up with a cheerful line.
"""

from __future__ import annotations

import re

# a real blow: illness, grief, a fight. Never played for laughs, never bragged over.
HEAVY = (
    "难受", "伤心", "哭", "病", "发烧", "住院", "手术", "急诊", "崩溃", "绝望", "痛苦", "心碎", "分手", "离婚",
    "吵架", "大吵", "去世", "葬礼", "噩耗", "受伤", "车祸", "被裁", "失业", "撑不住", "扛不住", "熬不下去", "难熬",
    "抑郁", "恐慌", "悲", "心如刀",
)
# an ordinary hard day: tired, annoyed, anxious
HARD = (
    "累", "疲", "丧", "低落", "难过", "焦虑", "烦", "崩", "委屈", "失落", "emo", "压抑", "心疼", "紧张", "糟", "郁闷",
    "辛苦", "疼", "痛", "吵", "生气", "气死", "气人", "来气", "窝火", "火大", "憋", "愁", "慌", "怕", "乱", "懵", "无语",
    "无聊", "无力", "后悔", "内疚", "自责", "失眠", "困", "晕", "想吐", "堵", "倒霉", "沮丧", "孤单", "孤独", "寂寞",
    "不安", "担心", "尴尬", "丢人", "失望", "不甘", "苦笑", "哭笑不得", "强颜欢笑", "心酸", "熬", "撑着", "硬撑",
    "不好", "不太好", "不大好", "不怎么好", "不行", "不妙", "差劲", "很差", "太差", "艰难", "难顶", "难搞", "一团糟",
    "老毛病", "压力", "心塞", "没劲", "太难", "好难", "麻了", "破防", "头大", "抓狂",
)
BRIGHT = (
    "开心", "高兴", "满足", "兴奋", "轻松", "顺", "充实", "踏实", "期待", "暖", "松了", "值得", "痛快", "舒服", "惊喜",
    "骄傲", "安心", "愉快", "幸福", "爽", "快乐", "喜", "笑", "甜", "棒", "赞", "感动", "自豪", "得意", "解脱", "释然",
    "圆满", "有成就", "有奔头", "有希望", "激动", "欣慰", "治愈", "放松", "惬意", "自在", "畅快", "过瘾", "带劲", "好玩",
    "有趣", "温馨", "感恩", "庆祝", "笑哭", "美滋滋", "欢乐", "乐呵", "乐观", "松快", "舒坦", "敞亮", "有劲", "来劲",
    "不错", "不赖", "挺好", "很好", "真好", "太好", "美好", "好心情", "心情好", "好极", "心安",
)
# everyday words that merely contain one of the single characters above and say nothing about the day:
# "有点小毛病" is not an illness, "恐怕" is not fear, "顺便" is not a day that went well
NEUTRAL = ("毛病", "恐怕", "哪怕", "顺便", "顺路", "顺带", "顺道", "顺手")
# longest first, so "痛快" is read before "痛", "苦笑" before "笑", "笑哭" before "哭", "老毛病" before "毛病" before "病"
_WORDS = sorted(
    [(w, "heavy") for w in HEAVY] + [(w, "hard") for w in HARD] + [(w, "bright") for w in BRIGHT] + [(w, "") for w in NEUTRAL],
    key=lambda p: -len(p[0]),
)
# "不", "没那么", "不是很", "不怎么" … right before the word
_NEG = re.compile(r"(?:不|没|别|未|毫无)(?:有|是|算|够|太|大|很|怎么|那么|什么)*$")


def mood_kind(mood: str) -> str:
    """"heavy", "hard", "bright" or "" (nothing said, or nothing these lists know)."""
    text = str(mood or "").strip().lower()
    found: set[str] = set()
    i = 0
    while i < len(text):
        for word, kind in _WORDS:
            if text.startswith(word, i):
                if not kind:
                    pass
                elif _NEG.search(text[:i]):
                    if kind == "bright":
                        found.add("hard")  # "不开心" is a hard day; "不累" says nothing either way
                else:
                    found.add(kind)
                i += len(word)
                break
        else:
            i += 1
    for kind in ("heavy", "hard", "bright"):
        if kind in found:
            return kind
    return ""


def is_hard(mood: str) -> bool:
    """A day that is not played for laughs (hard or heavy)."""
    return mood_kind(mood) in ("heavy", "hard")
