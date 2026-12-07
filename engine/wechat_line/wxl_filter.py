# -*- coding: utf-8 -*-
"""微信线 · 规则层：广告、推送、机器人群发不收（规划 §6.1）。

只在「本人从没回应过」的私聊里判；本人回应过、有具体往来的一律不当广告。
- 确定（命中广告词 >= 3，且本人 0 条）：不进摘要和清单，只在覆盖说明里记名字、条数和一句话；原料里照留（chats 文件带 ad=true），误伤了还找得回来。
- 拿不准（命中 1–2 个）：留给逐人那一步由模型判（ad 字段）；判成「疑似」的进摘要的「拿不准」，不进清单。
"""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import wxl_config as wc  # noqa: E402

AD_WORDS = [
    "推广", "优惠", "红包", "补贴", "限时", "立减", "折扣", "抽奖", "返现", "返利", "免费领", "领取", "点击蓝色", "点击链接", "立即", "下单", "秒杀",
    "福利", "加盟", "招商", "代运营", "GEO", "引流", "询盘", "尾款", "包年", "特价", "满减", "优惠券", "热销", "限量", "拼团", "开团", "霸王餐",
    "办理证书", "证书", "咨询总价", "详情敬请咨询", "私信领取", "扫码领", "外卖节", "叠加券", "新购补贴", "试用", "代理", "批发", "团购",
]
SHORTENERS = re.compile(r"sourl\.co|dwz\.cn|t\.cn/|url\.cn|suo\.im|tb\.cn|mp://", re.I)


def _others_text(chat: dict) -> str:
    return "\n".join(m["text"] for m in chat["messages"] if m["from"] != "me" and m["kind"] in ("text", "link", "miniprogram", "channels", "quote", "voice", "forward", "file"))


def ad_hits(chat: dict) -> int:
    t = _others_text(chat)
    n = sum(1 for w in AD_WORDS + wc.ad_words_extra() if w.lower() in t.lower())   # 词表之外，配置里 wechat.ad_words_extra 可以追加
    if SHORTENERS.search(t):
        n += 2
    return n


# 要本人做事、带期限的措辞：会长、老师、活动方这类认识的人群发的通知常有，不是广告（2026-10-23「个人记录整理」转来：10-22 TGO 成都会长要本人交公司 logo 和介绍、截止次日中午，被当广告漏了）。
# 措辞收得很窄（用 10-18 到 10-22 的 34 个本人没回应的私聊试过，只中这一条），中了就不在规则层丢，交给逐人那一步判。
ASK_CUES = re.compile(r"请(?:务必|尽快|及时)?(?:发|回复|回|填|确认|提供|提交|补|于|在.{0,10}前)|烦请|麻烦(?:你|您|各位)?(?:发|回|填|确认|提供)|务必|最晚|截止时间"
                      r"|(?:报名|提交|回复|发送|填写|确认).{0,14}(?:截止|之前|以前)|(?:截止|之前|以前).{0,6}(?:报名|提交|回复|发送|填写|确认)")


def asks_something(chat: dict) -> bool:
    return bool(ASK_CUES.search(_others_text(chat)))


def is_definite_ad(chat: dict) -> bool:
    """对方的话里有要本人做事/带期限的措辞，不在规则层当确定广告丢掉（备注和名册不能当「认识的人」：抖音上加的推销号也有备注，助教号也在名册里）。"""
    return chat["type"] == "private" and chat["n_me"] == 0 and ad_hits(chat) >= 3 and not asks_something(chat)


def gist(chat: dict, n=60) -> str:
    for m in chat["messages"]:
        if m["from"] != "me" and m["kind"] in ("text", "link", "miniprogram", "channels", "voice"):
            return re.sub(r"\s+", " ", m["text"])[:n]
    return ""
