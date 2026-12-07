"""voiceslots：声纹槽（除本人外要打分的「别人」）的格式和缓存读写（2026-10-20 通用化第 7 步）。

以前只有一个别人「老陈」，名字和标签「老」写死在 voice.py、material.py、understand.py、block.md 里。现在别人的名单来自配置 voice.others
（prconfig.voice_slots()，每项 name + label；缺省是 []，没有别人），一个别人时所有输出和以前逐字节相同，多个别人按同一格式往后接：
  句子行   [S1·他人·本0.40/老0.30/赵0.12·12秒]      本人分在前，别人按配置顺序，没算出来的那个不写
  格式说明 本人分/老陈分/赵工分                      （block.md 的 {voice_fmt}、LEGEND 里都用它）

voice_scores.json（skel/voice.py 写、material.py 读）的格式向后兼容：
  老格式（一个人）  {"name": "老陈", "day":…, "voiceprint_sig":…, "model":…, "n_rows":…, "n_scored":…, "updated":…, "scores": {句子键: 分}}
  新格式（多个人）  同上，多一个 "others": {"赵工": {"voiceprint_sig":…, "n_scored":…, "scores": {句子键: 分}}}；配置里只有一个人时写出来和老格式一字不差
只用标准库（voice.py 在 asr/.venv 的 Python 里跑，material.py 不带 torch），不 import 本包别的模块。
"""
import os
import sys

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
import prconfig  # noqa: E402

OWNER_LABEL = prconfig.VOICE_OWNER_LABEL          # 本人分的标签「本」
EXAMPLE_SCORES = ("0.72", "0.18", "0.45", "0.09")  # LEGEND 里给第 1、2、3… 个别人举例用的分数（第 1 个 0.72 是以前就有的）
THRESHOLD = 0.6                                   # 「像谁」的阈值（skip 段的统计用；和 audio_proc.ME_YES 同一个口径，算法常量不放进配置）


def slots():
    """配置里的声纹槽 [VoiceSlot(name, label)]。"""
    return prconfig.voice_slots()


def names(sl=None):
    return [s.name for s in (slots() if sl is None else sl)]


# ---------------------------------------------------------------- 给模型看的文字
def fmt(sl=None):
    """格式说明里分数那一段：本人分/老陈分（多个别人就继续往后接）。block.md 的 {voice_fmt}。"""
    return "/".join(["本人分"] + [f"{n}分" for n in names(sl)])


def score_text(owner_score, vs, sl=None):
    """一句话的声纹分：本0.40/老0.30。哪个没有就只写其余的（都没有是空串）。vs = {别人姓名: 分}。"""
    parts = []
    if owner_score is not None:
        parts.append(f"{OWNER_LABEL}{owner_score:.2f}")
    vs = vs or {}
    for s in (slots() if sl is None else sl):
        v = vs.get(s.name)
        if v is not None:
            parts.append(f"{s.label}{v:.2f}")
    return "/".join(parts)


def legend_examples(sl=None):
    """LEGEND 里的举例：`本0.31`=像本人的程度，`老0.72`=像老陈的程度（多个别人接着写，分数举例依次换）。"""
    items = ["`" + OWNER_LABEL + "0.31`=像本人的程度"]
    for i, s in enumerate(slots() if sl is None else sl):
        items.append(f"`{s.label}{EXAMPLE_SCORES[i % len(EXAMPLE_SCORES)]}`=像{s.name}的程度")
    return "，".join(items)


def side_example(sl=None):
    """SIDE_LEGEND 里举「坐在旁边一起听的人」的例子：「，比如老陈」；没有别人就不举。"""
    ns = names(sl)
    return ("，比如" + "、".join(ns)) if ns else ""


def hit_counts_text(sents, sl=None, thr=THRESHOLD):
    """skip 段的声纹统计里别人那几段：「，像老陈（老分≥0.60）3 句」（多个别人接着写）。sents 是句子字典，别人的分在 s["vs"][姓名]。"""
    out = ""
    for s in (slots() if sl is None else sl):
        n = sum(1 for x in sents if ((x.get("vs") or {}).get(s.name) or 0) >= thr)
        out += f"，像{s.name}（{s.label}分≥{thr:.2f}）{n} 句"
    return out


# ---------------------------------------------------------------- voice_scores.json
def entries(doc):
    """缓存文件 → {姓名: {"voiceprint_sig": 声纹签名, "scores": {句子键: 分}}}。老格式和新格式都认；读不懂的当没有。"""
    out = {}
    if not isinstance(doc, dict):
        return out
    if isinstance(doc.get("name"), str) and doc["name"]:
        out[doc["name"]] = {"voiceprint_sig": doc.get("voiceprint_sig"), "scores": doc["scores"] if isinstance(doc.get("scores"), dict) else {}}
    others = doc.get("others")
    if isinstance(others, dict):
        for n, v in others.items():
            if isinstance(n, str) and isinstance(v, dict) and n not in out:
                out[n] = {"voiceprint_sig": v.get("voiceprint_sig"), "scores": v["scores"] if isinstance(v.get("scores"), dict) else {}}
    return out


def scores_by_name(doc):
    """缓存文件 → {姓名: {句子键: 分}}（material.py 读）。"""
    return {n: e["scores"] for n, e in entries(doc).items()}


def build_doc(day, per, model, n_rows, updated):
    """写缓存文件：per = [(姓名, 声纹签名, {句子键: 分})]，按配置顺序，第一个放在最外层（和老格式一样），其余放 others。
    只有一个人时返回的字典和老版 voice.py 写的一字不差（键的顺序也一样）。"""
    if not per:
        raise ValueError("没有可写的人")
    n0, sig0, sc0 = per[0]
    doc = {"name": n0, "day": day, "voiceprint_sig": sig0, "model": model, "n_rows": n_rows,
           "n_scored": sum(v is not None for v in sc0.values()), "updated": updated, "scores": sc0}
    if len(per) > 1:
        doc["others"] = {n: {"voiceprint_sig": sig, "n_scored": sum(v is not None for v in sc.values()), "scores": sc} for n, sig, sc in per[1:]}
    return doc
