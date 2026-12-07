"""test_material：核对 material.py。短信类（test_fin_sms）用造出来的数据，哪里都能跑；
其余用作者 2026-10-14 的真实数据核对，只在有那份数据的机器上跑（没有就跳过并说明）。只读数据，块材料写到临时目录，不碰正式产物。
  cd scripts && PHONE_ID=main python3 -m skel.test_material [日期]
"""
import os as _os
_os.environ["PR__OWNER__NAME"] = "林知"          # 测试用的虚构主人，不依赖这台机器上的配置
import os
import re
import sys
import tempfile

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
from skel import material as m  # noqa: E402
from tl import collect, core  # noqa: E402


def raw_sentences(day):
    base = core.phone_base(os.environ.get("PHONE_ID", "main"))
    d0 = core.day0(day)
    rows = collect._jsonl(os.path.join(base, "transcripts", f"{day}.jsonl"))
    return [(r["t"] - d0, r) for r in rows if not r.get("drop")]


def check(name, ok, info=""):
    print(("通过 " if ok else "失败 ") + name + (f"  {info}" if info else ""))
    if not ok:
        check.failed += 1


check.failed = 0


def sms_ev(addr, body, dir_="收", s=7 * 3600 + 44 * 60):
    """和 tl/collect.calls_sms 对一条短信的处理一模一样地造一个事件（验证码、营销、账务/通知、本人发出的）。"""
    who = collect._sender(addr, body)
    if dir_ == "发":
        title, imp, detail = f"发短信给 {who}：{body[:30]}", 2, body
    elif collect.CODE_RE.search(body):
        title, imp, detail = f"验证码短信：{who}", 0, "验证码短信，内容不记"
    elif collect.PROMO_RE.search(body):
        title, imp, detail = f"营销短信：{who}", 0, body[:80]
    else:
        tag = "账务" if collect.MONEY_RE.search(body) else ("快递" if collect.EXPRESS_RE.search(body) else "通知")
        clean = re.sub(r"^【[^】]*】\s*", "", body).replace("\n", " ")
        title, imp, detail = f"短信（{tag}）{who}：{collect._mask(clean)[:36]}", 1, body
    return core.mk("通话短信", "sms", title, s, s, imp=imp, detail=detail, meta={"addr": addr, "dir": dir_})


PHONE = "182" + "1234" + "5678"                                  # 测试用的完整手机号、卡号现拼，不以整串字面量写在文件里
PHONE_FRIEND = "138" + "0013" + "8000"
CARD = "".join(["6222", "0212", "3456", "7890", "123"])


def test_fin_sms():
    """银行、缴费类短信保留全文、国网户号不掩码；验证码类照旧不进；卡号全号照旧遮，手机号不遮（2026-10-20 第 8 步；10-21 本人定手机号不用遮）。全是造出来的数据，不碰外接盘。"""
    from types import SimpleNamespace
    grid = "【国网四川电力】尊敬的客户(户号5101234567890)，您于10月09日23：16成功购电100元，当前可用余额128.09元，请注意用电安全，如有疑问请联系95598，用网上国网APP可以随时查询历史购电记录和电量电费明细。"
    old = "【国网四川电力】尊敬的*某(户号5101098765432)，截至09月07日电费余额49.72元，请充值，以免影响正常用电。"
    bank = "【中国工商银行】您尾号8740卡10月15日08:37支出(充值财付通-微信转账)860元，余额1234.56元。如非本人操作请联系银行客服处理，谢谢您的支持与配合，祝您生活愉快。"
    bank_code = "【中国工商银行】您的验证码为704219，用于转账确认，请勿泄露给任何人。"
    carrier = f"【中国移动】尊敬的客户，您的手机号{PHONE}话费余额不足10元，请及时缴费；您绑定的银行卡{CARD}本月扣费成功。"
    plain = "【某某超市】您的订单号是888，欢迎光临本店，祝您购物愉快，期待您的再次光临，谢谢惠顾，本店营业时间为每天早上九点到晚上十点，节假日不休息，期待与您相见，再次感谢您的支持与厚爱，我们会继续努力做得更好。"
    friend = "晚上一起吃饭吗？我在科华路这边，大概七点到，你方便的话早点来，我们顺便聊聊下周的安排，顺便把上次说的那个方案也带上，我想当面看一下，晚上我请客不要客气，吃完饭还可以去旁边的咖啡馆坐一会儿，把没聊完的事情继续聊下去，反正明天周末不用赶早起来。"
    evs = [sms_ev("95598", grid), sms_ev("95598", old), sms_ev("95588", bank), sms_ev("95588", bank_code), sms_ev("10086", carrier), sms_ev("10690000", plain),
           sms_ev(PHONE_FRIEND, friend), sms_ev("1069012345", "【某某银行】您尾号1234的卡收入300元，余额不足请及时存入以免影响扣款。"), sms_ev("95588", "我回你一条", dir_="发")]
    ctx = SimpleNamespace(raw_tel={}, tel_evs=evs, d0=0, cut=86400)
    lines = [ln for ln in m.other_tel(ctx, []) if ln.startswith("- ")]
    by = {i: ln for i, ln in enumerate(lines)}
    check("is_fin_sms：95598、95588、10086、签名是银行的 106 号算；验证码、超市、朋友、本人发出的不算",
          [m.is_fin_sms(e) for e in evs] == [True, True, True, False, True, False, False, True, False], str([m.is_fin_sms(e) for e in evs]))
    check("国网短信：全文保留（超过 80 字也不截），户号 13 位原样（5101234567890）", grid in by[0] and len(grid) > 80 and "5101234567890" in by[0] and "（95598）" in by[0], by[0][:120])
    check("另一个户号的国网短信：同样全文、户号原样（5101098765432）", old in by[1] and "5101098765432" in by[1])
    check("工行扣款短信：全文保留，尾号 8740 在", bank in by[2] and "尾号8740" in by[2] and "（95588）" in by[2])
    check("工行验证码短信：照旧不进正文（只有标题，没有 704219）", "704219" not in "\n".join(lines) and by[3].endswith("验证码短信：中国工商银行"), by[3])
    check("移动短信：全文保留，11 位手机号原样（本人 2026-10-21），19 位卡号全号照旧遮中间（62…23）", PHONE in by[4] and "18…78" not in by[4] and "62…23" in by[4] and CARD not in by[4] and "话费余额不足10元，请及时缴费" in by[4], by[4])
    check("非银行类短信：走原来的规则（正文仍只留前 80 字）", by[5].startswith("- 07:44 短信（通知）某某超市：") and plain[:80] in by[5] and plain[:100] not in by[5]
          and by[6].startswith(f"- 07:44 短信（通知）{PHONE_FRIEND}：") and friend[:80] in by[6] and friend[:100] not in by[6] and len(plain) > 100 and len(friend) > 100, (by[5], by[6]))
    check("106 网关发的、签名是银行：算银行类，全文保留", "收入300元，余额不足请及时存入以免影响扣款" in by[7] and "（1069012345）" in by[7], by[7])
    check("本人发出的短信：不当银行类（没有全文）", by[8].startswith("- 07:44 发短信给 95588"), by[8])
    check("mask_keep_acct：510 开头 13 位放行、手机号放行；非 510 的 13 位、卡号照遮；验证码里的数字不在这里处理（调用方已排除）",
          m.mask_keep_acct(f"户号5101234567890 订单1234567890123 手机{PHONE} 卡{CARD} 尾号8740") == f"户号5101234567890 订单12…23 手机{PHONE} 卡62…23 尾号8740", m.mask_keep_acct(f"户号5101234567890 订单1234567890123 手机{PHONE} 卡{CARD} 尾号8740"))
    n12, n14 = "510" + "123456789", "510" + "12345678901"
    check("510 开头但不是 13 位（12 位、14 位）不放行", m.mask_keep_acct(f"号{n12} {n14}") == "号51…89 51…01", m.mask_keep_acct(f"号{n12} {n14}"))
    long_body = "【中国工商银行】" + "账单明细说明，" * 300
    check("全文有保险上限 FIN_MAX，防异常长的文本", len(m.fin_sms_line(sms_ev("95588", long_body))) < m.FIN_MAX + 60)


def test_phone_not_masked():
    """手机号、邮箱不遮（本人 2026-10-21）；卡号、身份证号、验证码、7 位以上其他长数字照旧遮。"""
    idno = "510101" + "19900101" + "123" + "4"
    n12 = "1" + "23456789012"                                     # 12 位：不是手机号
    p86 = "86" + PHONE                                             # 带 86 前缀的手机号（整串 13 位连续数字）
    check("collect._mask：11 位手机号原样；12 位、卡号、身份证号照旧遮成 前2位…后2位", collect._mask(f"电话{PHONE} 单号{n12} 卡{CARD} 证{idno}") == f"电话{PHONE} 单号12…12 卡62…23 证51…34", collect._mask(f"电话{PHONE} 单号{n12} 卡{CARD} 证{idno}"))
    check("collect._mask：86 开头的手机号原样；非 1[3-9] 开头的 11 位（座机、服务号）照遮；邮箱原样", collect._mask(f"{p86} 02812345678 联系 who.am_i@example.com") == f"{p86} 02…78 联系 who.am_i@example.com", collect._mask(f"{p86} 02812345678 联系 who.am_i@example.com"))
    check("material.mask：手机号、邮箱原样；验证码类里的 4–8 位数字照旧打码，同条里的卡号照旧遮",
          m.mask(f"验证码 704219，客服{PHONE}，邮箱 a@example.cn，卡{CARD}") == f"验证码 ****，客服{PHONE}，邮箱 a@example.cn，卡62…23", m.mask(f"验证码 704219，客服{PHONE}，邮箱 a@example.cn，卡{CARD}"))
    check("collect._tail：没存联系人的手机号写完整号码（不再只写尾号）；座机、服务号、短号照旧", collect._tail(PHONE) == PHONE and collect._tail("+" + p86) == "+" + p86 and collect._tail("02812345678") == "尾号5678" and collect._tail("10086") == "尾号0086" and collect._tail("") == "陌生号码",
          [collect._tail(x) for x in (PHONE, "+" + p86, "02812345678", "10086", "")])
    from tl import export
    check("tl.export._clean（飞书、知识库页的文字）：手机号原样，卡号、身份证号、订单号换成「…」", export._clean(f"电话{PHONE}，卡{CARD}，证{idno}，单{n12}") == f"电话{PHONE}，卡…，证…，单…", export._clean(f"电话{PHONE}，卡{CARD}，证{idno}，单{n12}"))


def test_prompt_rules():
    """提示词里的敏感值规矩（本人 2026-10-21）：不再说「完整手机号不写 / 手机号打码」；验证码、密码、密钥、身份证号、银行卡号照旧不写（没有被一起放宽）。"""
    pdir = os.path.join(os.path.dirname(m.__file__), "prompts")
    rd = lambda f: open(os.path.join(pdir, f), encoding="utf-8").read()
    must = {"common.md": ("验证码", "密钥", "密码", "身份证号", "银行卡号"), "weekly.md": ("验证码", "密钥", "密码", "身份证号", "银行卡号"), "selfcheck.md": ("验证码", "密钥", "密码", "身份证号", "银行卡号"),
            "writeback.md": ("验证码", "密钥", "密码", "身份证号", "卡号"), "money_for.md": ("验证码", "密码", "卡号", "身份证号"),
            "photos.md": ("验证码", "身份证号", "银行卡号", "密码"), "photo_manual.md": ("验证码", "密码", "银行卡号", "身份证号")}
    for f, words in must.items():
        t = rd(f)
        check(f"提示词 {f}：没有「完整手机号」「手机号只留」「手机号打码」的说法，邮箱不禁；{'、'.join(words)} 照旧不写", "完整手机号" not in t and "手机号只留" not in t and "打码" not in t
              and all(w in t for w in words) and not re.search(r"邮箱[^。\n]{0,6}(?:不能|不要|不写)", t), [w for w in words if w not in t])
    src = open(os.path.join(os.path.dirname(os.path.dirname(m.__file__)), "call_summary.py"), encoding="utf-8").read()
    check("通话总结提示词（call_summary.py）：不再禁手机号，验证码、密码、身份证号、银行卡号照旧不写", "完整手机号" not in src and "不要写验证码、密码、身份证号、银行卡号" in src)
    ll = open(m.__file__.replace("material.py", "llm.py"), encoding="utf-8").read()
    check("子智能体通用提示（llm.py 的自查尾巴）：不再禁手机号，验证码、密钥、密码、身份证号、银行卡号照旧不写", "完整手机号" not in ll and "验证码、密钥、密码、身份证号、银行卡号不写（手机号、邮箱可以写）" in ll)


def main(day):
    test_fin_sms()
    test_phone_not_masked()
    test_prompt_rules()
    raw = raw_sentences(day)
    if not raw:
        print(f"跳过按真实数据核对的部分（没有 {day} 的转写文字稿；这一组只在有作者那份数据的机器上跑）")
        print(f"\n{check.failed} 项失败" if check.failed else "\n全部通过")
        return check.failed
    # 1. 语音段总句数 = 文字稿非 drop 句数（整天、13:00 截止各一次）
    segs = m.segments(day)
    check("整天：语音段总句数 = 非 drop 句数", sum(s["n"] for s in segs) == len(raw), f"{sum(s['n'] for s in segs)} / {len(raw)}")
    cut = [s for s in m.segments(day, "13:00")]
    n13 = sum(1 for t, _ in raw if t < 13 * 3600)
    check("13:00 截止：语音段总句数 = 13:00 前非 drop 句数", sum(s["n"] for s in cut) == n13, f"{sum(s['n'] for s in cut)} / {n13}")
    check("13:00 截止：没有段从 13:00 之后开始", all(s["s"] < 13 * 3600 for s in cut))
    # 2. 「韩立有小绿瓶」那句所在的段，播放迹象里要有听抖音
    t_han = next(t for t, r in raw if "韩立有小绿瓶" in r["text"])
    seg_han = next(s for s in segs if s["s"] <= t_han <= s["e"] and s["kind"] == "ambient")
    labels = [p["label"] for p in seg_han["playback"]]
    check("韩立有小绿瓶所在段有听抖音迹象", "听抖音" in labels, f"{seg_han['id']} {seg_han['start']}–{seg_han['end']} {seg_han['playback_text']}")
    # 3. 14:53 那通微信电话单独成段、联系人对
    call = [s for s in segs if s["kind"] == "call" and s["start"] == "14:53"]
    check("14:53 通话单独成段", len(call) == 1, str([s["id"] for s in call]))
    if call:
        check("联系人有名字，类型 = 微信通话", bool(call[0]["contact"]) and call[0]["call_type"] == "微信通话", f"{call[0]['contact']} / {call[0]['call_type']}")
        n_file = sum(1 for _, r in raw if r["file"] == call[0]["files"][0])
        check("通话段句数 = 该录音文件的非 drop 句数", call[0]["n"] == n_file, f"{call[0]['n']} / {n_file}")
    check("通话录音的句子没混进环境录音段", not any(f.startswith("微信录音") for s in segs if s["kind"] == "ambient" for f in s["files"]))
    check("段 id 不重复", len({s["id"] for s in segs}) == len(segs))
    # 4. 10:24–12:33 的段渲染成一块
    lo, hi = 10 * 3600 + 24 * 60, 12 * 3600 + 33 * 60
    pick = [s["id"] for s in segs if s["s"] < hi and s["e"] > lo]
    out = tempfile.mkdtemp(prefix="test_material_")      # 不写正式的理解目录（10-17 验收：以前写 <理解>/<日期>/_test，每次跑都往正式目录写一遍）
    text = m.block_material(day, pick, "T1024", out=out)
    path = os.path.join(out, "blocks", "T1024.material.md")
    lines = text.splitlines()
    n_lines = sum(1 for ln in lines if ln[:2].isdigit() and ln[2] == ":")
    want = sum(s["n"] for s in segs if s["id"] in pick)
    check("块材料：逐句行数 = 所选段句数", n_lines == want, f"{n_lines} / {want}（段 {pick}）")
    check("块材料：有手机、位置变化行", any(ln.startswith("── ") and "手机：" in ln for ln in lines) and any("位置：" in ln for ln in lines))
    check("块材料：已写出文件", os.path.exists(path), f"{path}  {len(text)} 字")
    # 5. 按时间范围渲染：范围内的句子数对得上；通话和同时的环境录音都进来
    a, b = 11 * 3600 + 40 * 60, 11 * 3600 + 46 * 60
    t2 = m.block_material(day, [["11:40:00", "11:46:00"]], "T_range")
    n2 = sum(1 for ln in t2.splitlines() if ln[:2].isdigit() and ln[2] == ":")
    want2 = sum(1 for t, _ in raw if a <= t < b)
    check("按范围渲染：逐句行数 = 范围内非 drop 句数", n2 == want2, f"{n2} / {want2}")
    t3 = m.block_material(day, [["14:29:00", "14:43:00"]], "T_call")
    # 10-15 时间校正后：通话占麦时录音机暂停，通话时段里本来就没有环境录音段（旧断言的 S1434 是错时间轴的产物）
    check("通话块：通话段进来，且通话时段里没有环境录音段", "══ 段 S1429 " in t3 and "环境录音" not in "".join(ln for ln in t3.splitlines() if ln.startswith("══ 段")), t3.splitlines()[3] if len(t3.splitlines()) > 3 else "")
    # 6. 声纹分两种
    has_voice = os.path.exists(os.path.join(m.default_out(day), "voice_scores.json"))
    check("句子行显示 [说话人·谁·本x/何y]", (re.search(r"\[S\d+·[^·\]]+·本\d\.\d\d/何\d\.\d\d", t2) is not None) if has_voice else True,
          "" if has_voice else "没有 voice_scores.json，跳过")
    # 7. 可切点：大段才有，每个停顿 ≥ 40 秒
    big = [s for s in m.get_day(day).segs if s["chars"] > m.BIG_SEG_CHARS]
    cps = [c for s in big for c in m.cut_points(s)]
    check("大段有可切点且停顿都 ≥ 40 秒", bool(big) and bool(cps) and all(c["gap"] >= m.CUT_PAUSE for c in cps), f"{len(big)} 个大段 {len(cps)} 个可切点")
    skel = m.skeleton_md(day)
    check("骨架里有「事件链」和「可切点」两节（切块规则，见 skel/chunk.py）", "## 事件链" in skel and "## 可切点" in skel)
    check("语音段表有「块大小」一列", "块大小" in skel)
    # 8. 归属：每一句恰好分给一个块（含 skip），没有漏、没有重
    ctx = m.get_day(day)
    blocks = [{"id": "A", "kind": "ambient", "ranges": [["00:00:00", "12:00:00"]]}, {"id": "C", "kind": "call", "ranges": [["14:29:00", "14:43:00"]]},
              {"id": "B", "kind": "ambient", "ranges": [["12:00:00", "18:00:00"]]}]
    own, skips, orphan = m.assign_sentences(ctx, blocks, [{"ranges": [["22:00:00", "24:00:00"]]}])
    got = [i for v in list(own.values()) + skips for i in v]
    check("归属：每一句恰好分给一个块或 skip", sorted(got) == sorted(r["i"] for r in ctx.sents), f"{len(got)} / {len(ctx.sents)}，并进最近块 {orphan} 句")
    check("归属：通话块先认领（通话和同时的环境录音都在 C 里）", all(r["i"] in own["C"] for r in ctx.sents if 14 * 3600 + 29 * 60 <= r["t"] < 14 * 3600 + 43 * 60))
    # 9. 电脑线本人消息（有 human.jsonl 才查）
    if os.path.exists(os.path.join(m.PC_ROOT, day, "human.jsonl")):
        t4 = m.block_material(day, [["08:25:00", "08:46:30"]], "T_pc")
        check("电脑线：块时间内的本人消息穿插进材料", "电脑：本人发给「" in t4)
    print(f"\n{check.failed} 项失败" if check.failed else "\n全部通过")
    return check.failed


if __name__ == "__main__":
    sys.exit(1 if main(sys.argv[1] if len(sys.argv) > 1 else "2026-10-14") else 0)
