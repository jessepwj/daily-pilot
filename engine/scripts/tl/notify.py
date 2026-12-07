"""notify：通知原文（老来源 notifications/YYYY-MM-DD.jsonl，collect_hourly.py 每小时存的；加上手机 App 的 app/notif/，由 sources.py 合并）→ 事件。
纯规则分类（2026-10-15 本人定：MiniMax 只做转文字，通知不再让 MiniMax 去广告、打分；理解交给骨架的 claude -p）：
  规则只丢确定没用的（广告词、空内容、设备状态、购物娱乐类应用的非交易通知、本人自己机器人的汇报）；
  规则拿不准的一律保留，不丢：看得出是交易、预约、日历、真人消息的给 2（有用），其余给 1（弱，折叠起来但还在）。
  0 丢弃只记数；1 弱，折叠；2 有用。丢弃的规则（heuristic、is_own_bot）和 skel/material.py 的 classify_notifications 是同一套。
  旧的 notifications/labels.json（MiniMax 时期的标签缓存）不再读，文件留着没删。"""
import re

from . import core, sources
import prconfig
from .core import mk
from .apps import app_cat, app_name

PROMO = re.compile(r"退订|优惠|立减|领取|红包|限时|折扣|抢购|福利|大促|special offer|满\d+减|券|秒杀|拼团|新人|专享|热卖", re.I)
# 带金额的收支通知（2026-10-20 第 8 步）：支付宝的「你有一笔 53.62 元的支出，点击领取 20 个支付宝积分」带着「领取」「红包」这类广告词，PROMO 会把真实的支出吞掉
# （10-15 至 10-19 共 6 条因此不在任何材料里）。金额紧挨着 支出/收入/入账/到账/扣款/收款/付款/转入/转出/退款 的，一律保留，不被广告词吞掉；纯广告（没有金额，或金额不挨着这些词）照样过滤。
# 金额写法：「53.62元」「100块钱」「¥100」「￥1,000.00」。金额在前：「53.62元的支出」「100元已到账」；金额在后：「支出：53.62元」「到账100元」。
# 排除：到账户、支出补贴、收入券/奖励/返现这类词；月收入、日收入、年收入、平均收入、最高收入这类招聘贷款广告的「收入3000元」。拿不准的本来就保留（给 1），这里只是让确定是收支的升到 2。
AMT = r"(?:[¥￥]\s?\d[\d,]*(?:\.\d{1,2})?|\d[\d,]*(?:\.\d{1,2})?\s?(?:元|块钱))"
MONEY_VERB = r"(?:支出|收入|入账|到账|扣款|扣费|收款|付款|转入|转出|退款)(?![户补券奖返优减红码])"
MONEY_AD = re.compile(r"前有效|别错过|待处理|待领取|即将过期|立即使用|去使用|红包待")      # 「5.0元已到账，2026-10-20前有效，别错过哦」（京东红包）这种是优惠券到账，不是钱
MONEY_NOTICE = re.compile(AMT + r"\s?(?:的|已|共|笔|为|人民币)?\s?" + MONEY_VERB + r"|(?<![月日年周均高每赚达])" + MONEY_VERB + r"[:：\s]{0,2}(?:了|金额|共计|共|人民币|为)?[:：\s]{0,2}" + AMT)
CAMERA = re.compile(r"有人移动|画面变动|检测到|声音|宝宝")
SMARTHOME = "com.xiaomi.smarthome"


def is_money_notice(txt):
    """带金额的收支通知（支付宝「你有一笔 53.62 元的支出」、微信支付收款、银行卡到账……），不是优惠券、红包到账这类广告。"""
    return bool(MONEY_NOTICE.search(txt)) and not MONEY_AD.search(txt)


def load(base, day):
    """某天的通知行（老格式）。老来源 notifications/ 和手机 App 的 app/notif/ 合并去重，缺哪个都行；见 sources.py。"""
    return sources.load_notifications(base, day)


LABEL_VER = 2
NOISY_CATS = {"购物和支付", "刷视频和娱乐"}   # 京东、淘宝、拼多多、抖音、小红书……的通知绝大多数是推广，默认噪音
KEEP = re.compile(r"订单|已签收|已送达|派送|取件|快递|支付成功|付款成功|扣款|退款|余额|到账|发货|预约|行程|航班|车票|账单|还款|转账|红包已|你的.{0,6}(私信|评论|关注)")
EMPTY = re.compile(r"^(\[?(图片|语音|视频|表情|文件|动画表情)\]?|你有一条新消息|收到一(条|张)[^，。]{0,6}|新消息|GroupSummary|\d*条新消息)$")
# 本人自己的机器人、脚本发来的告警和汇报：说明机器在跑，不是本人做的事
def _own_bot():
    """配置 bots.own_regex（正则列表）合成一个；没配 = 永不匹配。"""
    pats = [p for p in (prconfig.get("bots.own_regex", []) or []) if isinstance(p, str) and p.strip()]
    return re.compile("|".join(f"(?:{p})" for p in pats)) if pats else re.compile(r"(?!x)x")


OWN_BOT = _own_bot()
DEVICE_STATE = re.compile(r"已连接|已断开|录音已完成|通话录音已完成|个通话录音|正在运行|正在录音|电量|充电中|已充满|截图已保存|下载完成|有人移动|画面变动")
DROP_PKGS = {"com.miui.audiomonitor", "com.android.providers.downloads", "com.android.vending"}
BOT_PKG = "com.ss.android.lark"


def heuristic(r):
    """确定没用的直接丢（i=0）；其余先标 i=1（拿不准，保留），再由 classify 里的规则往上提。"""
    txt = f"{r['title']} {r['text']}"
    body = (r["text"] or "").strip()
    if r["pkg"] in DROP_PKGS or "GroupSummary" in txt:
        return {"i": 0, "s": "", "ver": LABEL_VER}
    if EMPTY.match(body) and (not r["title"] or EMPTY.match(r["title"].strip()) or r["title"].strip() in (app_name(r["pkg"]), "新消息", "飞书")):
        return {"i": 0, "s": "", "ver": LABEL_VER}
    if r["pkg"] == "com.teslamotors.tesla" and re.search(r"已连接|正在连接", txt):     # 钥匙连上车：只当「在车上」的证据（build 里用），不进事件；「正在连接」是 App 逐次记才看得到的中间态，一样当证据。「断开连接」照旧留着（下车的线索）
        return {"i": 0, "s": "", "ver": LABEL_VER}
    if DEVICE_STATE.search(txt) and r["pkg"] != BOT_PKG:
        return {"i": 0, "s": "", "ver": LABEL_VER}
    if is_money_notice(txt):                           # 带金额的收支通知：广告词再多也留，不看应用类别（支付宝在「购物和支付」里）
        return {"i": 1, "s": "", "ver": LABEL_VER}
    if PROMO.search(txt):
        return {"i": 0, "s": "", "ver": LABEL_VER}
    if app_cat(r["pkg"]) in NOISY_CATS and not KEEP.search(txt):
        return {"i": 0, "s": "", "ver": LABEL_VER}
    return {"i": 1, "s": "", "ver": LABEL_VER}


# 只给时间线用的两条（不放进 heuristic：heuristic 同时是 skel/material.py 的规则，那边要让 AI 看到更多）
STATUS_NOISE = re.compile(r"运行中|未连接|拍照运行")                                   # 本人自己的 App、系统服务的状态（眼镜拍照运行中、全场景音乐服务运行中……）
SOFT_PROMO = re.compile(r"点击查看|立即查看|点击领取|升级|版本|联合发布|推荐|额外费用|新功能|体验|邀请|来看看|看看大家怎么说|立即开通|马上开通|去开通|热度飙升")   # 像推广但没到确定的地步：只降成「弱」，不丢


def is_own_bot(r):
    return r["pkg"] == BOT_PKG and bool(OWN_BOT.search(f"{r['title']} {r['text']}"))


def classify(r):
    """一条通知的标签 {i, s, ver}：0 丢弃（只记数）；1 弱，折叠但保留；2 有用。纯规则，规则拿不准的保留（给 1），不丢。"""
    h = heuristic(r)
    if h["i"] == 0:
        return h
    txt = f"{r['title']} {r['text']}"
    chat = app_cat(r["pkg"]) == "聊天"
    if is_own_bot(r) or STATUS_NOISE.search(txt):      # 本人自己的机器人汇报、App 状态：说明机器在跑，不是本人做的事（机器人汇报和 skel/material.py 一致）
        return {"i": 0, "s": "", "ver": LABEL_VER}
    if is_money_notice(txt):                           # 带金额的收支（「你有一笔 53.62 元的支出，点击领取 20 个支付宝积分」）：有用，不因为「点击领取」降成弱
        return {"i": 2, "s": "", "ver": LABEL_VER}
    if SOFT_PROMO.search(txt) and not chat:            # 订单、扣款这类词出现在推广里（「开通自动缴费，扣款有提醒，来看看>>」）：降成弱，不丢
        return {"i": 1, "s": "", "ver": LABEL_VER}
    if KEEP.search(txt) or r["pkg"] in ("com.android.calendar", "com.miui.calendar"):
        return {"i": 2, "s": "", "ver": LABEL_VER}
    if chat and (r["title"] or "").strip() and len((r["text"] or "").strip()) >= 4:
        return {"i": 2, "s": "", "ver": LABEL_VER}
    return {"i": 1, "s": "", "ver": LABEL_VER}         # 其余规则拿不准的：弱，折叠但保留


def events(base, day, rows, labels, sms_present):
    """labels：早年 AI 标签的参数，不再用（传 {} 即可）；分类一律走 classify()。"""
    d0 = core.day0(day)
    evs, noise, cams, todos = [], 0, {}, []
    for r in rows:
        if not r["when"]:
            continue
        t = r["when"] / 1000 - d0
        if not (0 <= t <= 86400):
            continue
        if r["pkg"] == "com.android.mms" and sms_present:   # 短信在「通话短信」泳道里有了
            continue
        txt = f"{r['title']} {r['text']}"
        if r["pkg"] == SMARTHOME and CAMERA.search(txt):
            h = int(t // 3600)
            c = cams.setdefault(h, {"n": 0, "first": t, "last": t, "rooms": set()})
            c["n"] += 1
            c["first"], c["last"] = min(c["first"], t), max(c["last"], t)
            m = re.search(r"【([^】]+)】", r["text"])
            if m:
                c["rooms"].add(re.sub(r"[-\d]+$", "", m.group(1))[:16])
            continue
        lab = classify(r)
        if lab.get("t"):
            todos.append({"time": core.hhmm(t), "app": app_name(r["pkg"]), "text": str(lab["t"])[:40], "s": t})
        if lab["i"] == 0:
            noise += 1
            continue
        name = app_name(r["pkg"])
        ws = lambda s: re.sub(r"\s+", " ", s or "").strip()
        title = f"{name}：{lab['s'] or ws(r['title'] if ws(r['title']) not in ('', name, '新消息') else r['text'])[:28]}"
        evs.append(mk("通知", "notify", title, t, t, imp=max(0, lab["i"] - 1), detail=f"{ws(r['title'])}\n{ws(r['text'])}".strip()[:300],
                      meta={"pkg": r["pkg"]}))
    # 同一应用同一标题 30 分钟内反复出现的（特斯拉钥匙反复「已连接」、飞书同一机器人连发）并成一条，标次数
    evs.sort(key=lambda e: e["s"])
    merged = []
    for e in evs:
        prev = next((m for m in reversed(merged) if m["title"].split(" ×")[0] == e["title"] and e["s"] - m["e"] <= 1800), None)
        if prev:
            prev["e"] = e["e"]
            n = prev.setdefault("meta", {}).get("repeat", 1) + 1
            prev["meta"]["repeat"] = n
            prev["title"] = f"{e['title']} ×{n}"
            prev["imp"] = max(prev["imp"], e["imp"])
        else:
            merged.append(e)
    evs = merged
    for h, c in sorted(cams.items()):
        evs.append(mk("通知", "notify", f"米家摄像头：{c['n']} 次有人移动或画面变动", c["first"], c["last"], imp=0,
                      detail="、".join(sorted(c["rooms"])) or "家里的摄像头", meta={"pkg": SMARTHOME, "count": c["n"]}))
    return evs, {"notify_kept": len([e for e in evs if e["imp"] >= 1]), "notify_weak": len([e for e in evs if e["imp"] == 0]),
                 "notify_noise": noise, "notify_todos": todos}
