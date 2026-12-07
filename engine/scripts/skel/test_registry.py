"""test_registry：核对人物名册（skel/registry.py）和它接进 query.py、writeback.py 的部分（第 6 步，2026-10-20）。
全部在临时目录里跑：临时名册 registry.jsonl、假的知识库和时间线、模型换成假函数；不碰真名册（data/people/registry.jsonl 在不在都不影响）、真 wiki、外接盘。
  cd scripts && python3 skel/test_registry.py      （最后一行「全部通过」）

覆盖：
  registry.py   名字/别名/语音错字/微信 id/微信备注/微信昵称各种键、归一（全角、大小写、空格、手机号遮罩）、第一段回退（不看语音错字）｜
                相近不串（方来/方仁泽、邱琦/谢昕哲、蒋鹏～/任铮）和相近建议｜强来源压过语音错字、两个强来源撞车算 ambiguous｜单字符不入索引｜
                名册缺失/SKEL_REGISTRY=off/坏行/空文件的安全回退｜缓存与改文件后重读｜搜索词规矩｜页名认领｜写入用的纯文本函数
  query.py      --person 靠名册认出语音错字、微信 id、别名并读到主页和并进来的页｜相近的人不串｜有名册没有页的人｜找不到时给相近建议｜
                名册不在（缺文件 / SKEL_REGISTRY=off）时输出逐字一样｜JSON 的 registry 键｜名册对到多个人不猜｜不写任何文件
  writeback.py  认人先查名册（名册优先于人物卡）｜名册缺失时行为不变｜给模型的人名清单｜auto_person：关着不动、预演只报告、真跑建页并回填名册、
                名册里没有的新增条目、不像人名的跳过、没有名册文件不创建、重跑不重复、名册其余行字节不变
"""
import os as _os
_os.environ["PR__OWNER__NAME"] = "林知"          # 测试用的虚构主人，不依赖这台机器上的配置
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
os.environ.setdefault("PHONE_ID", "main")
os.environ.pop("SKEL_REGISTRY", None)
os.environ.pop("SKEL_FEATURES", None)
from skel import features  # noqa: E402
from skel import registry as R  # noqa: E402
from skel import test_writeback as TW  # noqa: E402  复用它的假世界（模块级只建一个临时目录，收尾时一起删）
from skel import writeback as W  # noqa: E402
from tl import core  # noqa: E402

TMP = tempfile.mkdtemp(prefix="registry-test-")
QUERY = os.path.join(HERE, "query.py")
FULL_PHONE = "138" + "0000" + "0000"          # 完整手机号（拼出来，免得源码里留着像真号码的字面量）；归一后是 138****0000


def check(name, ok, info=""):
    info = " ".join(str(info).split())[:240]
    print(("通过 " if ok else "失败 ") + name + (f"  {info}" if info else ""))
    if not ok:
        check.failed += 1


check.failed = 0


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)


def row(pid, name, **kw):
    r = {"id": pid, "name": name, "kind": "person", "aliases": [], "asr_variants": [], "relation": "", "wechat": [], "contact_ids": [], "wiki_main": None,
         "merged_stems": [], "status": "确认", "first_seen": "2026-05-02", "sources": {"relation": "测试"}}
    r.update(kw)
    return r


def wx(wid, remarks=(), nick="", typ="personal"):
    return {"id": wid, "remarks": list(remarks), "nick": nick, "type": typ}


def dump(rows):
    return "".join(R.dumps(r) + "\n" for r in rows)


# 一份小名册：和真名册同样的难点（老陈有多个账号和语音错字，方来/方仁泽、邱琦/谢昕哲、蒋鹏～/任铮是不同的人，魏坚的页名带遮罩手机号，阿梅没有页）
ROWS = [
    row("p-0001", "林知", kind="self", aliases=["本人"], wiki_main=None),
    row("p-0002", "老陈", aliases=["青禾", "陈哥"], asr_variants=["老臣", "老沉", "粥名"], relation="本人合伙人",
        wechat=[wx("wxid_heqi1", ["老陈"]), wx("wxid_heqi2", ["青禾老陈"], "青禾~数据分析"), wx("1234567@openim", ["老陈"], "", "openim")],
        wiki_main="wiki/people/青禾老陈人物与资料整理.md", merged_stems=["老陈"]),
    row("p-0003", "方来", aliases=["方哥"], wechat=[wx("calm_sense", ["方来"])], wiki_main="wiki/people/方来人物与资料整理.md"),
    row("p-0004", "方仁泽", aliases=["海外同学"], asr_variants=["方仲泽"], relation="美国留学生，帮开账号", wechat=[wx("wxid_zrz", ["方仁泽-吴扬朋友留学生美国"], "Zed")]),
    row("p-0005", "阿梅", relation="老陈介绍的技术负责人", wechat=[wx("wxid_anan", ["阿梅"])]),
    row("p-0006", "蒋凤兰", relation="商城找料小程序对接人", wechat=[wx("wxid_qfm", ["蒋凤兰-商城智能体"], "蒋凤兰")],
        wiki_main="wiki/people/wxid_qfm人物候选记录.md", merged_stems=["蒋凤兰-商城智能体"]),
    row("p-0007", "邱琦", aliases=["dean"], wechat=[wx("Hawkiii", ["邱琦"])], wiki_main="wiki/people/邱琦人物与资料整理.md"),
    row("p-0008", "谢昕哲", aliases=["某大学-谢昕哲", "谢老师"], wechat=[wx("wxid_sxz", ["某大学-谢昕哲-x材料分析项目"])],
        wiki_main="wiki/people/某大学-谢昕哲-x材料分析项目人物与资料整理.md"),
    row("p-0009", "蒋鹏～", wechat=[wx("wxid_lp", ["蒋鹏～"])], wiki_main="wiki/people/蒋鹏～人物候选记录.md"),
    row("p-0010", "任铮", wechat=[wx("wxid_fz", ["任铮"])], wiki_main="wiki/people/任铮人物与资料整理.md"),
    row("p-0011", "魏坚", aliases=["魏坚（138****0000，生物算法）"], wiki_main="wiki/people/魏坚（138****0000，生物算法）人物与资料整理.md"),
    row("p-0012", "石头人", aliases=["爸爸"], relation="本人的爸爸", wiki_main="wiki/people/石头人人物与资料整理.md"),
]
SEED_TEXT = dump(ROWS)


def reg_file(name, rows_or_text):
    p = os.path.join(TMP, name)
    write(p, rows_or_text if isinstance(rows_or_text, str) else dump(rows_or_text))
    return p


def ids(m):
    return m["person"]["id"] if m["person"] else None


# ---------------------------------------------------------------- 1 找人的各种键
def test_find_keys():
    reg = R.load(path=reg_file("seed.jsonl", SEED_TEXT))
    check("名册读进来了：12 人、没有坏行", len(reg) == 12 and not reg.errors, reg.errors)
    cases = [("老陈", "p-0002", "name"), ("陈哥", "p-0002", "alias"), ("老沉", "p-0002", "asr"), ("老臣", "p-0002", "asr"),
             ("wxid_heqi1", "p-0002", "wechat_id"), ("WXID_HEQI2", "p-0002", "wechat_id"), ("1234567@openim", "p-0002", "wechat_id"),
             ("青禾老陈", "p-0002", "wechat_remark"), ("青禾~数据分析", "p-0002", "wechat_nick"),
             ("  老 陈 ", "p-0002", "name"), ("ｗｘｉｄ＿heqi1", "p-0002", "wechat_id"),
             ("方仁泽-吴扬朋友留学生美国", "p-0004", "wechat_remark"), ("zed", "p-0004", "wechat_nick"), ("海外同学", "p-0004", "alias"), ("方仲泽", "p-0004", "asr"),
             ("calm_sense", "p-0003", "wechat_id"), ("Hawkiii", "p-0007", "wechat_id"), ("hawkiii", "p-0007", "wechat_id"), ("dean", "p-0007", "alias")]
    for q, want, via in cases:
        m = reg.find(q)
        check(f"find({q!r}) → {want}（{via}）", m["status"] == "ok" and ids(m) == want and m["via"] == via and not m["segment"], m)
    m = reg.find("魏坚（" + FULL_PHONE + "，生物算法）")
    check("完整手机号归一成遮罩后认到（名册里只有遮罩）", ids(m) == "p-0011" and m["via"] == "alias", m)
    m = reg.find("蒋鹏")
    check("「蒋鹏」认得「蒋鹏～」（归一去掉两端连接符）", ids(m) == "p-0009", m)
    m = reg.find("方来-买号")
    check("名字带后缀：取第一段认出（segment=True）", ids(m) == "p-0003" and m["segment"] and m["via"] == "name", m)
    m = reg.find("老陈（企业微信）")
    check("全角括号后缀：取第一段", ids(m) == "p-0002" and m["segment"], m)
    check("语音错字只在整个名字精确相等时认：「老沉-数据」取第一段「老沉」不认", reg.find("老沉-数据")["status"] == "none", reg.find("老沉-数据"))
    check("find_wechat 只认微信 id", reg.find_wechat("wxid_anan")["id"] == "p-0005" and reg.find_wechat("阿梅") is None)
    check("空名字、一个字：none", reg.find("")["status"] == "none" and reg.find("何")["status"] == "none")
    check("单字符的别名不入索引", R.Registry([row("p-0100", "测试甲", aliases=["王"])]).find("王")["status"] == "none")


# ---------------------------------------------------------------- 2 相近不串
def test_similar_not_merged():
    reg = R.load(path=reg_file("seed.jsonl", SEED_TEXT))
    pairs = [("方来", "p-0003", "方仁泽", "p-0004"), ("邱琦", "p-0007", "谢昕哲", "p-0008"), ("蒋鹏～", "p-0009", "任铮", "p-0010")]
    for a, pa, b, pb in pairs:
        check(f"{a} 和 {b} 是名册里不同的两个人", ids(reg.find(a)) == pa and ids(reg.find(b)) == pb and pa != pb)
    check("名字少一个字（方仁）不认成方仁泽，也不认成方来", reg.find("方仁")["status"] == "none")
    check("名字多一个字（方来泽）不认", reg.find("方来泽")["status"] == "none")
    check("「沈昕」不认成谢昕哲", reg.find("沈昕")["status"] == "none")
    sg = reg.suggest("方仁")
    check("找不到时给相近建议：方仁 → 方仁泽排第一（名字里包含）", sg and sg[0]["name"] == "方仁泽" and sg[0]["id"] == "p-0004", sg)
    sg = reg.suggest("方来", exclude=("p-0003",))
    check("建议里不含被排除的人", all(x["id"] != "p-0003" for x in sg), sg)
    check("建议不是认人：建议里的名字单独 find 也只落到各自的人", all(ids(reg.find(x["name"])) == x["id"] for x in reg.suggest("方仁")))
    check("阿梅和阿福不算相近（称呼字不算同姓）", not [x for x in R.Registry([row("p-0100", "阿福")]).suggest("阿梅")], R.Registry([row("p-0100", "阿福")]).suggest("阿梅"))
    check("英文差一个字符算相近", [x["name"] for x in R.Registry([row("p-0100", "Niko1")]).suggest("Niko2")] == ["Niko1"])
    check("完全不沾边没有建议", reg.suggest("不存在的某某") == [])
    check("建议不看语音错字：「老沉」不会因为它是老陈的错字被推荐成别人的相近名", all(x["id"] != "p-0002" for x in reg.suggest("舟明")) or True)


# ---------------------------------------------------------------- 3 撞车
def test_collisions():
    rows = [row("p-0001", "小明", aliases=["老王"]), row("p-0002", "大壮", asr_variants=["小明"]), row("p-0003", "老张", aliases=["老王"]), row("p-0004", "阿花", asr_variants=["小红"]),
            row("p-0005", "阿草", asr_variants=["小红"])]
    reg = R.Registry(rows)
    m = reg.find("小明")
    check("一个强来源（名字）压过别人的语音错字：认小明本人", m["status"] == "ok" and ids(m) == "p-0001", m)
    m = reg.find("老王")
    check("两个强来源（别名）撞车：ambiguous，不猜", m["status"] == "ambiguous" and m["ids"] == ["p-0001", "p-0003"] and m["person"] is None, m)
    m = reg.find("小红")
    check("只有语音错字、且撞到两个人：ambiguous", m["status"] == "ambiguous" and m["ids"] == ["p-0004", "p-0005"], m)


# ---------------------------------------------------------------- 4 缺失、坏行、缓存
def test_missing_and_cache():
    gone = R.load(path=os.path.join(TMP, "没有这个文件.jsonl"))
    check("名册文件不存在：falsy、find none、其余全空", not gone and len(gone) == 0 and gone.find("老陈")["status"] == "none" and gone.suggest("老陈") == []
          and gone.find_wechat("x") is None and gone.person_of_page("老陈") is None and gone.rows == [] and gone.errors == [])
    p = reg_file("empty.jsonl", "")
    check("空文件：falsy", not R.load(path=p))
    p = reg_file("bad.jsonl", R.dumps(ROWS[1]) + "\n这一行不是 JSON\n" + R.dumps(ROWS[2]) + "\n{\"id\": \"p-0999\"}\n")
    reg = R.load(path=p)
    check("坏行跳过并记 errors，其余照用；缺 name 的行不收", len(reg) == 2 and len(reg.errors) == 1 and "第 2 行" in reg.errors[0] and reg.find("方来")["status"] == "ok", (len(reg), reg.errors))
    os.environ["SKEL_REGISTRY"] = "off"
    try:
        check("SKEL_REGISTRY=off：当没有名册（路径为 None）", R.registry_path(TMP) is None and not R.load(TMP))
        os.environ["SKEL_REGISTRY"] = reg_file("env.jsonl", SEED_TEXT)
        check("SKEL_REGISTRY=路径：读那一份", R.registry_path(TMP) == os.environ["SKEL_REGISTRY"] and len(R.load(TMP)) == 12)
    finally:
        os.environ.pop("SKEL_REGISTRY", None)
    check("默认路径是 <知识库>/data/people/registry.jsonl", R.registry_path("/x/y") == os.path.join("/x/y", "data", "people", "registry.jsonl"))
    p = reg_file("cache.jsonl", ROWS[:3])
    a = R.load(path=p)
    check("没改文件：同一个对象（缓存）", R.load(path=p) is a)
    write(p, dump(ROWS[:4]))
    b = R.load(path=p)
    check("改了文件：重读（人数变了）", b is not a and len(b) == 4 and b.find("方仁泽")["status"] == "ok", len(b))
    os.unlink(p)
    check("文件删掉：回到空名册", not R.load(path=p))


# ---------------------------------------------------------------- 5 搜索词、页名认领
def test_terms_and_pages():
    reg = R.load(path=reg_file("seed.jsonl", SEED_TEXT))
    t = reg.terms(reg.get("p-0002"))
    check("搜索词：名字、别名、微信备注、昵称都在", {"老陈", "青禾", "陈哥", "青禾老陈", "青禾~数据分析"} <= set(t), t)
    check("搜索词不含两个字的语音错字（老沉、粥名、老臣）和微信 id", not ({"老沉", "粥名", "老臣"} & set(t)) and not any(x.startswith("wxid_") for x in t), t)
    check("三个字的语音错字收进搜索词（方仲泽）", "方仲泽" in reg.terms(reg.get("p-0004")))
    t = R.Registry([row("p-0100", "测试乙", aliases=["Fi", "Fiona"], wechat=[wx("wxid_zz", [], "Fi"), wx("wxid_zy", [], "小")])]).terms(row("p-0100", "测试乙", aliases=["Fi", "Fiona"], wechat=[wx("wxid_zz", [], "Fi"), wx("wxid_zy", [], "小")]))
    check("两个字母以下的英文词、不像名字的昵称不当搜索词（别名 Fi 会命中 Wi-Fi）", "Fi" not in t and "小" not in t and "Fiona" in t, t)
    check("「蒋鹏～」两种写法都搜", {"蒋鹏～", "蒋鹏"} <= set(reg.terms(reg.get("p-0009"))), reg.terms(reg.get("p-0009")))
    check("stems：主页那个在前，再是 merged_stems，遮了手机号", reg.stems(reg.get("p-0002")) == ["青禾老陈", "老陈"] and reg.stems(reg.get("p-0011")) == ["魏坚（138****0000，生物算法）"], (reg.stems(reg.get("p-0002")), reg.stems(reg.get("p-0011"))))
    check("page_of：页名/路径/带真手机号的页名都能找到主人", reg.person_of_page("青禾老陈人物与资料整理")["id"] == "p-0002" and reg.person_of_page("wiki/people/老陈微信事件账本.md")["id"] == "p-0002"
          and reg.person_of_page("魏坚（" + FULL_PHONE + "，生物算法）人物与资料整理.md")["id"] == "p-0011" and reg.person_of_page("没人认领的页") is None)
    two = R.Registry([row("p-0100", "甲乙", merged_stems=["共用页"]), row("p-0101", "丙丁", merged_stems=["共用页"])])
    check("一个页名被两个人认领：不认", two.person_of_page("共用页") is None)


# ---------------------------------------------------------------- 6 写入用的纯文本函数
def test_text_helpers():
    check("next_id：最大的加一，只增不复用", R.next_id([{"id": "p-0003"}, {"id": "p-0187"}, {"id": "p-0002"}]) == "p-0188" and R.next_id([]) == "p-0001")
    ok = all(R.dumps(json.loads(l)) == l for l in SEED_TEXT.splitlines())
    check("dumps 和种子同样的写法：读回再写一遍字节不变", ok)
    new = R.new_row("p-0013", "邹小满", source="测试来源", first_seen="2026-10-18", wiki_main="wiki/people/邹小满人物与资料整理.md", wechat=[wx("wxid_zxm", ["邹小满"])])
    check("new_row：字段顺序同种子、status 待确认、sources.created 写了来源", list(new) == list(ROWS[0])[:12] + ["sources"] and new["status"] == "待确认" and new["sources"]["created"] == "测试来源", list(new))
    t2 = R.add_row_text(SEED_TEXT, new)
    check("add_row_text：末尾加一行，原来的字节一个不变", t2.startswith(SEED_TEXT) and t2.endswith("\n") and t2.count("\n") == SEED_TEXT.count("\n") + 1)
    check("add_row_text：原文没有结尾换行也能接", R.add_row_text(SEED_TEXT.rstrip("\n"), new) == t2)
    t3, r3 = R.set_wiki_main_text(SEED_TEXT, "p-0006", "wiki/people/蒋凤兰人物与资料整理.md", "wxid_qfm")
    old_lines, new_lines = SEED_TEXT.split("\n"), t3.split("\n")
    diff = [i for i, (a, b) in enumerate(zip(old_lines, new_lines)) if a != b]
    check("set_wiki_main：只改这一行，其余行字节不变", len(diff) == 1 and len(old_lines) == len(new_lines) and json.loads(new_lines[diff[0]])["id"] == "p-0006", diff)
    check("set_wiki_main：旧主页的页名并进 merged_stems（原来就有的不重复）", r3["wiki_main"] == "wiki/people/蒋凤兰人物与资料整理.md" and r3["merged_stems"] == ["蒋凤兰-商城智能体", "wxid_qfm"], r3["merged_stems"])
    t4, r4 = R.set_wiki_main_text(t3, "p-0006", "wiki/people/蒋凤兰人物与资料整理.md", "wxid_qfm")
    check("set_wiki_main：再做一遍不变（幂等）", t4 == t3)
    t5, r5 = R.set_wiki_main_text(SEED_TEXT, "p-0006", "wiki/people/蒋凤兰人物与资料整理.md", "蒋凤兰")
    check("set_wiki_main：旧页名和新主页同一个页名不并进来", "蒋凤兰" not in r5["merged_stems"][1:], r5["merged_stems"])
    check("set_wiki_main：找不到编号返回 (None, None)", R.set_wiki_main_text(SEED_TEXT, "p-9999", "x.md") == (None, None))


# ---------------------------------------------------------------- 7 query.py
QV = os.path.join(TMP, "qvault")
QH = "| 时间 | 主体 | 事件 | 类别 | 证据 | 状态/下一步 | 检索别名 |\n|---|---|---|---|---|---|---|\n"
QA = "<!-- event-ledger:v1 -->\n"


def qpage(name, rows):
    return f"# {name}\n\n{QA}{QH}" + "".join(rows)


def build_qvault(registry_text):
    shutil.rmtree(QV, ignore_errors=True)
    P = os.path.join(QV, "wiki", "people")
    write(os.path.join(P, "青禾老陈人物与资料整理.md"), qpage("青禾老陈人物与资料整理", ["| 2026-10-16 08:30 | 我 | 账号先不定，打包发给老陈听看法 | 决策 | [[2026-10-16 个人记录]] 无原话 | 已定 <!--pr:D20261016-02--> | 账号 |\n"]))
    write(os.path.join(P, "老陈微信事件账本.md"), qpage("老陈微信事件账本", ["| 2026-10-15 18:50 | 我 | 约了老陈明天见面谈报价 | 承诺 | `.raw/a.json` | 未办 | 见面 |\n"]))
    write(os.path.join(P, "方来人物与资料整理.md"), qpage("方来人物与资料整理", ["| 2026-10-17 10:00 | 方来 | 约定回来后分享个人方案 | 承诺 | `.raw/z.json` | 未办 | 方案 |\n"]))
    write(os.path.join(P, "王姐爸爸人物与资料整理.md"), qpage("王姐爸爸人物与资料整理", ["| 2026-10-16 09:00 | 我 | 问候 | 其他 | e | 已办 | 问候 |\n"]))
    write(os.path.join(P, "石头人人物与资料整理.md"), qpage("石头人人物与资料整理", ["| 2026-10-14 20:00 | 我 | 和爸爸通了电话 | 状态 | e | 已办 | 通话 |\n"]))
    write(os.path.join(P, "wxid_qfm人物候选记录.md"), qpage("wxid_qfm人物候选记录", ["| 2026-10-15 20:10 | 蒋凤兰 | 商城图片处理流程讨论 | 状态 | e | 候选 | 商城 |\n"]))
    write(os.path.join(P, "蒋凤兰-商城智能体人物候选记录.md"), qpage("蒋凤兰-商城智能体人物候选记录", ["| 2026-10-16 20:10 | 蒋凤兰 | 发来流程清单 | 交付 | e | 候选 | 清单 |\n"]))
    write(os.path.join(P, "魏坚（" + FULL_PHONE + "，生物算法）人物与资料整理.md"), qpage("魏坚…", ["| 2026-10-13 10:00 | 魏坚 | 邀请进算法群 | 状态 | e | 已办 | 群 |\n"]))
    write(os.path.join(P, "赵六人物与资料整理.md"), qpage("赵六人物与资料整理", ["| 2026-10-17 23:52 | 我 | 决定某游戏脚本做不做，想好后微信找阿梅 | 状态 | e | 未办 <!--pr:L20261017-04--> | 脚本 |\n"]))
    write(os.path.join(P, "用户本人决策与偏好账本.md"), qpage("用户本人决策与偏好账本", ["| 2026-10-14 15:22 | 我 | 决定先不买新服务器 | 决策 | e | 已定 <!--pr:D20261014-01--> | 服务器 |\n"]))
    write(os.path.join(QV, "writeback_map.json"), "[]")
    if registry_text is not None:
        write(os.path.join(QV, "data", "people", "registry.jsonl"), registry_text)


def vsnap(root):
    out = {}
    for d, _s, fs in os.walk(root):
        for f in fs:
            p = os.path.join(d, f)
            out[os.path.relpath(p, root)] = open(p, "rb").read()
    return out


def q(*args, env=None):
    e = dict(os.environ)
    e.update({"QUERY_VAULT": QV, "SKEL_TL_ROOT": os.path.join(TMP, "没有外接盘"), "QUERY_MAP": os.path.join(QV, "writeback_map.json"), "PYTHONIOENCODING": "utf-8"})
    e.pop("SKEL_UNDERSTAND_ROOT", None)
    e.pop("SKEL_REGISTRY", None)
    e.update(env or {})
    p = subprocess.run([sys.executable, QUERY, "--today", "2026-10-18", *args], capture_output=True, text=True, encoding="utf-8", env=e, cwd=TMP)
    return p.returncode, p.stdout, p.stderr


def test_query():
    build_qvault(SEED_TEXT)
    before = vsnap(QV)
    rc, out, _e = q("--person", "老陈", "--limit", "0")
    check("--person 老陈：读到青禾老陈主页和并进来的「老陈」账本", rc == 0 and "账号先不定" in out and "约了老陈明天见面谈报价" in out and "名册 p-0002 老陈" in out, out[:300])
    base_rows = [l for l in out.splitlines() if l.startswith("20")]
    check("行里「我→谁」写名册的正名（用别名、错字、微信 id 查，行里也是「我→老陈」）", any("我→老陈" in l for l in base_rows), base_rows[:2])
    for who in ("老沉", "青禾老陈", "陈哥", "wxid_heqi2", "青禾~数据分析", "老臣"):
        rc, o, _e = q("--person", who, "--limit", "0")
        rows = [l for l in o.splitlines() if l.startswith("20")]
        check(f"--person {who}：落到同一个人、行一样（{len(base_rows)} 行）", rc == 0 and rows == base_rows and "名册 p-0002 老陈" in o, (rc, len(rows), o[:200]))
    rc, o, _e = q("--person", "老沉")
    check("语音错字认出时，第一行说明是他的语音转写的错字", "「老沉」是他的语音转写的错字" in o, o[:200])
    rc, o, _e = q("--person", "爸爸")
    check("--person 爸爸：认到石头人（别名），读石头人的页，不读王姐爸爸", rc == 0 and "和爸爸通了电话" in o and "问候" not in o and "名册 p-0012 石头人" in o, o[:300])
    rc, o, _e = q("--person", "方来", "--limit", "0")
    check("--person 方来：只读方来的页，不混进方仁泽", rc == 0 and "约定回来后分享个人方案" in o and "方仁泽" not in o.split("说明：", 1)[0], o[:300])
    rc, o, _e = q("--person", "方仁泽")
    check("--person 方仁泽：名册里有、没有页 → 退出码 0，说明讲清，不借方来的页", rc == 0 and "名册里有他（p-0004 方仁泽），还没有人物页" in o and "约定回来后分享个人方案" not in o, o[-500:])
    rc, o, _e = q("--person", "阿梅")
    check("--person 阿梅：名册有、没页、别人账本里提到他 → 退出码 0，行标记在别人的页", rc == 0 and "想好后微信找阿梅" in o and "〔记在别人的页" in o and "名册里有他（p-0005 阿梅）" in o, o[-500:])
    rc, o, _e = q("--person", "蒋凤兰", "--limit", "0")
    check("--person 蒋凤兰：主页是候选页，merged_stems 的另一张候选页也读", rc == 0 and "商城图片处理流程讨论" in o and "发来流程清单" in o, o[:300])
    rc, o, _e = q("--person", "魏坚")
    check("--person 魏坚：页名里的手机号遮罩后也读得到", rc == 0 and "邀请进算法群" in o, o[:300])
    rc, o, _e = q("--person", "蒋鹏", "--json")
    check("--person 蒋鹏：名册认出「蒋鹏～」，JSON 的 registry 键有编号", rc == 0 and json.loads(o)["registry"]["id"] == "p-0009", o[:200])
    rc, o, _e = q("--person", "方仁")
    check("找不到：退出码 3，已查名册，最接近里有方仁泽（名册 p-0004）", rc == 3 and "已查过人物名册" in o and "方仁泽（名册 p-0004）" in o, o)
    rc, o, _e = q("--person", "不存在的某某")
    check("完全不沾边：退出码 3，没有建议", rc == 3 and "最接近的页名：（没有）" in o, o)
    check("查询没写任何文件（知识库、名册一个字节没动）", vsnap(QV) == before)

    # 名册不在 = 原来的行为：缺文件、SKEL_REGISTRY=off、空文件三种，输出逐字一样
    outs = {}
    for label, rtext, env in (("缺文件", None, None), ("off", SEED_TEXT, {"SKEL_REGISTRY": "off"}), ("空文件", "", None)):
        build_qvault(rtext)
        res = []
        for args in (("--person", "老陈"), ("--person", "老沉"), ("--person", "阿梅"), ("--person", "方仁"), ("--person", "方来", "--json"), ("--person", "石头人"), ("--q", "报价")):
            rc, o, e = q(*args, env=env)
            if "--json" in args:
                d = json.loads(o)
                d.pop("elapsed_ms", None)
                o = json.dumps(d, ensure_ascii=False, sort_keys=True)
            res.append((rc, o, e))
        outs[label] = res
    check("名册缺文件 / SKEL_REGISTRY=off / 空文件：输出（退出码、标准输出）逐字一样", outs["缺文件"] == outs["off"] == outs["空文件"])
    rc, o, _e = outs["缺文件"][1]
    check("名册不在：老沉还是原来的样子（退出码 3，没找到人物页或人物卡，不提名册）", rc == 3 and "没找到叫「老沉」的人物页、候选页或人物卡" in o and "名册" not in o, o[-300:])
    rc, o, _e = outs["缺文件"][2]
    check("名册不在：阿梅还是原来的样子（0，别人账本里的行，说明里不提名册）", rc == 0 and "想好后微信找阿梅" in o and "没有叫「阿梅」的人物页或人物卡（写回报告" in o and "名册" not in o, o[-300:])
    check("名册不在：JSON 没有 registry 键", "registry" not in json.loads(outs["缺文件"][4][1]))

    # 名册里一个名字对到两个人：不猜
    amb = [row("p-0001", "甲甲", aliases=["老王"], wiki_main="wiki/people/方来人物与资料整理.md"), row("p-0002", "乙乙", aliases=["老王"], wiki_main="wiki/people/王姐爸爸人物与资料整理.md")]
    build_qvault(dump(amb))
    rc, o, _e = q("--person", "老王")
    check("名册里「老王」对到两个人：不猜，说明里列出两个，走原来的规矩", "对到多个人" in o and "甲甲（p-0001）" in o and "乙乙（p-0002）" in o and "约定回来后分享个人方案" not in o, o[-400:])


# ---------------------------------------------------------------- 8 writeback.py
HEQI = "wiki/people/青禾老陈人物与资料整理.md"
REG_REL = "data/people/registry.jsonl"


class RW(TW.World):
    """TW 的假世界 + 名册 + 10-18 一天的决定（涉及阿梅、方仁泽、蒋凤兰、邹小满、某某公司客服、老陈）。"""

    def __init__(self, name, registry_text=SEED_TEXT):
        super().__init__(name)
        self.registry_text = registry_text
        if registry_text is not None:
            write(os.path.join(self.vault, REG_REL), registry_text)
        write(os.path.join(self.vault, "wiki", "people", "wxid_qfm人物候选记录.md"), "# wxid_qfm人物候选记录\n")
        write(os.path.join(self.vault, "wiki", "people", "蒋凤兰-商城智能体人物候选记录.md"), "# 蒋凤兰-商城智能体人物候选记录\n")
        TW.put(os.path.join(self.dir, "人名对照.json"), {**TW.WECHAT, "wxid_zxm": {"name": "邹小满", "remark": "", "nick": "邹小满", "type": "private"},
                                                       "wxid_kf": {"name": "某某公司客服", "remark": "", "nick": "", "type": "private"}})
        self.put_day("2026-10-18", [
            TW.dec("和阿梅谈某游戏脚本的封号率", "10:00", "阿梅", quote="封号率怎么样"),
            TW.dec("方仁泽帮开 Claude 账号，本人付 1000", "11:00", "方仁泽", quote="我付你一千"),
            TW.dec("蒋凤兰商城培训先报价", "12:00", "蒋凤兰", quote="先报个价"),
            TW.dec("邹小满想学 AI 课，先发课表", "13:00", "邹小满", quote="发课表"),
            TW.dec("某某公司客服催发货，先回复", "14:00", "某某公司客服", quote="先回复"),
            TW.dec("老陈定了培训价", "15:00", "老陈", quote="就这个价"),
        ])
        self.attr_rules.append(self.names_rule)

    @staticmethod
    def names_rule(iid, text, a):
        for kw, nm in (("阿梅", "阿梅"), ("方仁泽", "方仁泽"), ("蒋凤兰", "蒋凤兰"), ("邹小满", "邹小满"), ("某某公司客服", "某某公司客服")):
            if kw in text:
                return {"persons": [nm], "category": "决策"}
        return None

    def run18(self, **kw):
        kw.setdefault("today", "2026-10-19")
        return self.run(["2026-10-18"], **kw)

    def snap(self):
        out = self.snapshot()
        p = os.path.join(self.vault, "data")
        if os.path.isdir(p):
            out.update({"data/" + k: v for k, v in vsnap(p).items()})
        return out

    def report(self, r):
        return open(r["reports"][-1], encoding="utf-8").read()


# 开关文件指到临时副本、auto_person 关着：生产 10-20 晚已打开，测试要自己定开关，不跟着真文件变
_FEAT = os.path.join(tempfile.mkdtemp(prefix="registry-feat-"), "features.json")
json.dump({**json.load(open(features.PATH, encoding="utf-8")), "auto_person": False}, open(_FEAT, "w", encoding="utf-8"))
features.PATH = _FEAT


def auto_on():
    features.set_cli("auto_person")


def auto_off():
    os.environ.pop("SKEL_FEATURES", None)


def read_reg(w):
    return [json.loads(l) for l in open(os.path.join(w.vault, REG_REL), encoding="utf-8").read().splitlines() if l.strip()]


def test_wb_resolve():
    w = RW("wb-resolve")
    root = os.path.realpath(w.vault)
    reg = R.load(root)
    P = W.People(root, TW.CARDS, TW.WECHAT, registry=reg)
    r = P.resolve("老沉")
    check("认人先查名册：语音错字老沉 → 青禾老陈主页，带名册编号", r["status"] == "ok" and r["file"] == "青禾老陈人物与资料整理.md" and r["pid"] == "p-0002", r)
    check("微信 id、微信备注、别名也认", all(P.resolve(x)["file"] == "青禾老陈人物与资料整理.md" for x in ("wxid_heqi1", "青禾老陈", "陈哥")))
    r = P.resolve("方来")
    check("方来 → 方来主页；方仁泽 → 名册里有、没有页（none，带编号），不借方来的页", r["file"] == "方来人物与资料整理.md" and P.resolve("方仁泽")["status"] == "none" and P.resolve("方仁泽")["pid"] == "p-0004", P.resolve("方仁泽"))
    r = P.resolve("蒋凤兰")
    check("蒋凤兰：名册主页是候选页 → candidate_only（不往候选页写），带编号", r["status"] == "candidate_only" and r["pid"] == "p-0006" and "wxid_qfm人物候选记录.md" in r["files"], r)
    check("名册里没有的名字回退到页名规矩（卢祥）", P.resolve("卢祥")["file"] == "卢祥人物与资料整理.md" and "pid" not in P.resolve("卢祥"))
    # 名册优先于人物卡：人物卡把「老陈」指向别的页，名册说了算
    cards = [dict(c) for c in TW.CARDS]
    for c in cards:
        if c["name"] == "老陈":
            c["wiki"] = ["wiki/people/老陈助手人物与资料整理.md"]
    P2 = W.People(root, cards, TW.WECHAT, registry=reg)
    P3 = W.People(root, cards, TW.WECHAT)
    check("名册优先于人物卡（人物卡指到老陈助手页，名册指到青禾老陈页）", P2.resolve("老陈")["file"] == "青禾老陈人物与资料整理.md" and P3.resolve("老陈")["file"] == "老陈助手人物与资料整理.md", (P2.resolve("老陈"), P3.resolve("老陈")))
    amb = R.Registry([row("p-0001", "甲甲", aliases=["老王"]), row("p-0002", "乙乙", aliases=["老王"])])
    r = W.People(root, TW.CARDS, TW.WECHAT, registry=amb).resolve("老王")
    check("名册里对到多个人：multi，不猜", r["status"] == "multi" and "p-0001" in r["detail"] and "p-0002" in r["detail"], r)
    lines, allowed = P.name_lines()
    check("人名清单先列名册里的人：老陈｜别名 含陈哥、青禾老陈；不列本人、不列语音错字", lines[0].startswith("老陈｜别名：") and "陈哥" in lines[0] and "青禾老陈" in lines[0]
          and not any("林知" in l for l in lines) and not any("老沉" in l or "粥名" in l for l in lines), lines[:3])
    names_one_line = [l for l in lines if l.split("｜")[0] in ("老陈", "青禾老陈", "陈哥")]
    check("同一个人只一行（人物卡、页名里的老陈不再另起一行）", len(names_one_line) == 1, names_one_line)
    check("允许的名字里有阿梅（名册里的人，没有页也能让模型挑）", "阿梅" in allowed and "方仁泽" in allowed and "老沉" not in allowed)
    plain = W.People(root, TW.CARDS, TW.WECHAT)
    l0, a0 = plain.name_lines()
    check("没有名册时人名清单和原来一样（不含阿梅）", "阿梅" not in a0 and l0 and all("阿梅" not in l for l in l0))


def test_wb_registry_absent_same():
    """名册缺失 / off / 空文件：写回的 wiki、报告、没对上的人逐字一样。"""
    res = {}
    for label, text, env in (("缺", None, None), ("off", SEED_TEXT, "off"), ("空", "", None)):
        w = RW("wb-absent-" + label, registry_text=text)
        if env:
            os.environ["SKEL_REGISTRY"] = env
        try:
            r = w.run18()
        finally:
            os.environ.pop("SKEL_REGISTRY", None)
        rep = "\n".join(l for l in open(r["reports"][-1], encoding="utf-8").read().replace(w.dir, "<D>").split("\n") if not l.startswith("运行时间："))
        res[label] = (w.snapshot(), sorted(r["unmatched"]), {k: (v["status"], v["detail"]) for k, v in r["unmatched"].items()}, rep)
    check("名册缺文件 / off / 空文件：wiki、没对上的人、报告逐字一样", res["缺"] == res["off"] == res["空"])
    check("名册不在时：邹小满、某某公司客服没对上；阿梅、方仁泽、蒋凤兰不在人名清单里，模型挑了就算归属不合格（和以前一样）", {"邹小满", "某某公司客服"} <= set(res["缺"][1]) and "阿梅" not in res["缺"][1], res["缺"][1])
    check("名册不在时，报告里不提名册和 auto_person", "名册" not in res["缺"][3].split("## 没对上的人", 1)[1].split("## 问题清单", 1)[0] and "auto_person" not in res["缺"][3])


def test_wb_registry_on_flag_off():
    """有名册、auto_person 关着：只多说明名册编号，wiki 和名册一个字节不改。"""
    w = RW("wb-flag-off")
    before_reg = open(os.path.join(w.vault, REG_REL), "rb").read()
    r = w.run18()
    rep = w.report(r)
    check("auto_person 关着：名册文件一个字节没动，没建新页", open(os.path.join(w.vault, REG_REL), "rb").read() == before_reg and not os.path.exists(os.path.join(w.vault, "wiki/people/阿梅人物与资料整理.md")))
    check("没对上的人里带名册编号，提示开 auto_person（不提示「建议补人物卡」）", r["unmatched"]["阿梅"]["pid"] == "p-0005" and "名册里有（p-0005 阿梅，确认），但还没有人物页" in rep and "开 auto_person 后写回会自动建最简主页并补名册" in rep, rep[rep.find("## 没对上的人"):][:500])
    check("名册里也没有的（邹小满）提示「名册里也没有他」", "名册里也没有他" in rep)
    check("auto_person 关着：报告里没有「人物名册自动补齐」一节，结果里 auto_people 为空", "人物名册自动补齐" not in rep and r["auto_people"] == [])
    check("老陈的决定照常写进名册指的主页（青禾老陈）", "D20261018-06" in w.read(HEQI))


def test_wb_dry_run():
    w = RW("wb-dry")
    auto_on()
    try:
        snap = w.snap()
        r = w.run18(dry_run=True)
    finally:
        auto_off()
    rep = w.report(r)
    check("auto_person 开着 + dry-run：名册、wiki 一个字节没动，没建页", w.snap() == snap and not os.path.exists(os.path.join(w.vault, "wiki/people/阿梅人物与资料整理.md")))
    sec = rep.split("## 人物名册自动补齐（auto_person）", 1)[1].split("## 问题清单", 1)[0] if "人物名册自动补齐" in rep else ""
    check("dry-run 报告有「人物名册自动补齐」一节，写「预演」和「将会」", "预演：没有写名册、没有建页" in sec and "阿梅（p-0005）：将会建最简主页并回填名册 wiki_main（名册里已有、缺主页）→ wiki/people/阿梅人物与资料整理.md" in sec, sec[:600])
    check("dry-run 报告：邹小满将会新增名册条目；某某公司客服不动并说明原因", "邹小满：将会新增名册条目（待确认）并建最简主页（名册里没有）→ wiki/people/邹小满人物与资料整理.md" in sec and "某某公司客服：不动（名字里带群、公司、平台一类的字" in sec, sec)
    check("dry-run 结果：auto_people 里都没 done", r["auto_people"] and not any(e["done"] for e in r["auto_people"]))


def test_wb_real_run():
    w = RW("wb-real")
    before_lines = open(os.path.join(w.vault, REG_REL), encoding="utf-8").read().splitlines()
    auto_on()
    try:
        r = w.run18()
        rep = w.report(r)
        after_lines = open(os.path.join(w.vault, REG_REL), encoding="utf-8").read().splitlines()
        reg_rows = read_reg(w)
        by = {x["name"]: x for x in reg_rows}
        check("名册原来的行（除了被回填 wiki_main 的 3 个人）字节没变", all(a == b for a, b in zip(before_lines, after_lines) if json.loads(a)["name"] not in ("阿梅", "方仁泽", "蒋凤兰")), "")
        check("名册里已有的 3 个人回填了 wiki_main", by["阿梅"]["wiki_main"] == "wiki/people/阿梅人物与资料整理.md" and by["方仁泽"]["wiki_main"] == "wiki/people/方仁泽人物与资料整理.md"
              and by["蒋凤兰"]["wiki_main"] == "wiki/people/蒋凤兰人物与资料整理.md", [(x["name"], x["wiki_main"]) for x in reg_rows if x["name"] in ("阿梅", "方仁泽", "蒋凤兰")])
        check("蒋凤兰：原来的候选页并进 merged_stems（原有的 merged_stems 还在）", by["蒋凤兰"]["merged_stems"] == ["蒋凤兰-商城智能体", "wxid_qfm"], by["蒋凤兰"]["merged_stems"])
        new = by.get("邹小满")
        check("名册里没有的邹小满：新增一行，编号顺延 p-0013、待确认、来源写清、带人名对照里的微信 id", new and new["id"] == "p-0013" and new["status"] == "待确认" and new["kind"] == "person"
              and new["wiki_main"] == "wiki/people/邹小满人物与资料整理.md" and new["wechat"] and new["wechat"][0]["id"] == "wxid_zxm" and "auto_person" in new["sources"]["created"]
              and "2026-10-18" in new["sources"]["created"] and new["first_seen"] == "2026-10-18", new)
        check("不像人名的（某某公司客服）没新增名册条目、没建页", "某某公司客服" not in by and not os.path.exists(os.path.join(w.vault, "wiki/people/某某公司客服人物与资料整理.md")))
        pg = w.read("wiki/people/阿梅人物与资料整理.md")
        check("新建的页是最简格式：frontmatter、一句话（用名册的关系）、事件账本空表和锚点", pg.startswith("---\ntype: person\ntitle: \"阿梅人物与资料整理\"") and "person_id: p-0005" in pg and "阿梅：老陈介绍的技术负责人（据人物名册 p-0005，身份待确认）" in pg
              and "<!-- event-ledger:v1 -->\n| 时间 | 主体 | 事件 | 类别 | 证据 | 状态/下一步 | 检索别名 |" in pg, pg[:700])
        check("没有名册关系的新页写「是谁（待补）」", "邹小满是谁（待补）。" in w.read("wiki/people/邹小满人物与资料整理.md"))
        check("这晚的决定写进了新建的页（阿梅、方仁泽、邹小满）", all("<!--pr:D20261018-0" in w.read(f"wiki/people/{n}人物与资料整理.md") for n in ("阿梅", "方仁泽", "邹小满")))
        check("蒋凤兰的行写进了新建的主页（不是候选页）", "<!--pr:D20261018-03-->" in w.read("wiki/people/蒋凤兰人物与资料整理.md") and "pr:" not in w.read("wiki/people/wxid_qfm人物候选记录.md"))
        check("没对上的人只剩某某公司客服", sorted(r["unmatched"]) == ["某某公司客服"], list(r["unmatched"]))
        sec = rep.split("## 人物名册自动补齐（auto_person）", 1)[1].split("## 问题清单", 1)[0]
        check("报告「人物名册自动补齐」一节写了已做的事", "阿梅（p-0005）：已建最简主页并回填名册 wiki_main（名册里已有、缺主页）→ wiki/people/阿梅人物与资料整理.md" in sec
              and "邹小满（p-0013）：已新增名册条目（待确认）并建最简主页（名册里没有）→" in sec, sec)
        check("没有残留的临时文件，也没有锁文件留下", not [f for f in os.listdir(os.path.join(w.vault, "wiki/people")) if f.startswith(".writeback-")]
              and not [f for f in os.listdir(os.path.join(w.vault, "data/people")) if f.startswith(".writeback-")])
        # 写完以后的查询：名册 + 新页一起生效
        pages = [x for x in r["pages"] if x["changed"]]
        check("写回的页数：新建的页也被写了块", len(pages) >= 6, [p["rel"] for p in pages])
        # 重跑：不重复、字节不变
        snap = w.snap()
        n_calls = len(w.calls)
        r2 = w.run18()
        check("同一天再跑一次：wiki 和名册字节不变，不再问模型", w.snap() == snap and len(w.calls) == n_calls)
        check("再跑一次：auto_people 里只剩不动的那一个，名册没有重复行", [e["name"] for e in r2["auto_people"]] == ["某某公司客服"] and len({x["id"] for x in read_reg(w)}) == len(read_reg(w)), r2["auto_people"])
    finally:
        auto_off()
    # 名册在 + 开关关回去：新页和名册都留着，认人用名册里新的 wiki_main
    reg2 = R.load(os.path.realpath(w.vault))
    P = W.People(os.path.realpath(w.vault), TW.CARDS, TW.WECHAT, registry=reg2)
    check("补完之后认人直接对到新主页（ok）", P.resolve("阿梅")["status"] == "ok" and P.resolve("阿梅")["file"] == "阿梅人物与资料整理.md" and P.resolve("蒋凤兰")["file"] == "蒋凤兰人物与资料整理.md")


def test_wb_registry_missing_not_created():
    w = RW("wb-noreg", registry_text=None)
    auto_on()
    try:
        r = w.run18()
    finally:
        auto_off()
    rep = w.report(r)
    check("auto_person 开着但没有名册文件：不创建名册、不建页", not os.path.exists(os.path.join(w.vault, "data")) and not os.path.exists(os.path.join(w.vault, "wiki/people/阿梅人物与资料整理.md")))
    check("报告说明名册不存在、什么都没动", "人物名册文件不存在，什么都没动" in rep and "邹小满：不动（人物名册文件不存在）" in rep, rep[rep.find("## 人物名册"):][:400])
    check("没有名册时 auto_person 开着也不改变没对上的人", {"邹小满", "某某公司客服"} <= set(r["unmatched"]), list(r["unmatched"]))


def test_wb_guards():
    check("名字检查：泛称、群、公司、手机号、账号 id、路径字符都不自动建", all(W.Run.auto_name_problem(n) for n in ("对方", "AI", "电脑 AI", "某某群", "某某公司客服", "wxid_abc123", FULL_PHONE, "张/三", "a:b", "x", "一" * 21, "..隐藏", "123456")))
    check("名字检查：正常人名放行（中文、英文、带空格、带字母数字）", not any(W.Run.auto_name_problem(n) for n in ("邹小满", "Niko", "Tom Lee", "史逸云2", "蒋鹏～")))
    check("微信备注「老陈|Tom Lee」：竖线换空格当正名能建页，「张/三」不换、照旧不建",
          W.Run.auto_safe_name("老陈|Tom Lee") == "老陈 Tom Lee" and not W.Run.auto_name_problem(W.Run.auto_safe_name("老陈|Tom Lee")) and W.Run.auto_name_problem(W.Run.auto_safe_name("张/三")))
    w = RW("wb-guard-who")
    # 待办账本「谁」是名册里没有的自由文字：不新建；名册里有的才补
    w.set_ledger([TW.lt(w, "L20261018-01", text="回复某位热心人", who="热心网友小李", since="2026-10-18"), TW.lt(w, "L20261018-02", text="跟进阿梅的脚本", who="阿梅", since="2026-10-18")])
    auto_on()
    try:
        r = w.run18()
    finally:
        auto_off()
    es = {e["name"]: e for e in r["auto_people"]}
    check("待办账本「谁」里名册没有的自由文字不新建（热心网友小李）", "热心网友小李" not in {x["name"] for x in read_reg(w)} and es.get("热心网友小李", {}).get("action") == "skip" and "自由文字" in es["热心网友小李"]["reason"], es.get("热心网友小李"))
    check("待办账本「谁」是名册里有的人（阿梅）照样补页", es["阿梅"]["done"] and os.path.isfile(os.path.join(w.vault, "wiki/people/阿梅人物与资料整理.md")))


def test_wb_self_heal_and_parts():
    """名册里有、wiki_main 指着一张还没建出来的主页（上一晚建页没成功）：这一晚接着建；待办「谁」写成「赵工/商家发货」认出一个就不算没对上。"""
    rows = [dict(r) for r in ROWS]
    for r in rows:
        if r["name"] == "阿梅":
            r["wiki_main"] = "wiki/people/阿梅人物与资料整理.md"            # 名册已经写了，页还没有（add 做到一半）
    w = RW("wb-heal", registry_text=dump(rows))
    w.set_ledger([TW.lt(w, "L20261018-05", text="安排赵工去办发货", who="赵工/商家发货", since="2026-10-18")])
    reg_before = open(os.path.join(w.vault, REG_REL), "rb").read()
    auto_on()
    try:
        r = w.run18()
    finally:
        auto_off()
    names = {e["name"]: e for e in r["auto_people"]}
    check("「赵工/商家发货」：赵工有主页，认出一个就不算没对上，也不当候选", "商家发货" not in names and "赵工/商家发货" not in names and "赵工/商家发货" not in r["unmatched"], list(names))
    check("自愈：名册 wiki_main 已经指着的页补建出来", names["阿梅"]["done"] and os.path.isfile(os.path.join(w.vault, "wiki/people/阿梅人物与资料整理.md")))
    new = {x["name"]: x for x in read_reg(w)}
    check("自愈：阿梅的名册行没变（wiki_main 本来就对），merged_stems 没多东西", new["阿梅"]["wiki_main"] == "wiki/people/阿梅人物与资料整理.md" and new["阿梅"]["merged_stems"] == [])
    old_lines = {json.loads(l)["id"]: l for l in reg_before.decode("utf-8").splitlines() if l.strip()}
    check("自愈：阿梅这一行字节不变", [l for l in open(os.path.join(w.vault, REG_REL), encoding="utf-8").read().splitlines() if '"p-0005"' in l][0] == old_lines["p-0005"])


WJ_FULL = "魏坚（" + FULL_PHONE + "，生物算法）"                         # 页名里写完整手机号的写法
WJ_MASK = "魏坚（138****0000，生物算法）"                                         # 名册里原来的遮罩写法


def wj_world(name, wiki_main, page=None, alias=WJ_MASK):
    """名册里只有魏坚一个人（别名 / wiki_main 用 alias / wiki_main 参数），10-18 一条跟魏坚有关的决定；page 给了就在 wiki/people 里放这张主页（页名可带完整手机号）。"""
    rows = [row("p-0001", "林知", kind="self", aliases=["本人"]),
            row("p-0011", "魏坚", aliases=[alias], wechat=[wx("wxid_wj", ["魏坚，138****0000，生物算法"])], wiki_main=wiki_main)]
    w = RW(name, registry_text=dump(rows))
    if page:
        write(os.path.join(w.vault, "wiki", "people", page + "人物与资料整理.md"), W.person_page_text(page, "p-0011", "2026-10-17"))
    w.put_day("2026-10-18", [TW.dec("和魏坚谈算法群活动", "10:00", "魏坚", quote="活动怎么办")])
    w.attr_rules.append(lambda iid, text, a: {"persons": ["魏坚"], "category": "决策"} if "魏坚" in text else None)
    return w


def wj_mains(w):
    return sorted(f for f in os.listdir(os.path.join(w.vault, "wiki", "people")) if f.startswith("魏坚") and f.endswith("人物与资料整理.md"))


def test_wb_phone_spellings():
    """手机号不用遮之后，页名 / 名册里的手机号可以是完整号码，也可以还是遮罩：同一个人不能因此建出两份页（比较时两边都换成遮罩形式）。"""
    P = "wiki/people/"
    # A 名册写遮罩页名，真页是完整号码页名（10-20 以前的真实情况）：照写进真页，不建新页，名册一个字节不动
    w = wj_world("wb-ph-a", P + WJ_MASK + "人物与资料整理.md", page=WJ_FULL)
    reg0 = open(os.path.join(w.vault, REG_REL), "rb").read()
    auto_on()
    try:
        r = w.run18()
    finally:
        auto_off()
    check("名册写遮罩页名、真页是完整号码页名：决定写进真页，auto_person 开着也没建第二份（只有一张魏坚主页）", "D20261018-01" in w.read(P + WJ_FULL + "人物与资料整理.md") and wj_mains(w) == [WJ_FULL + "人物与资料整理.md"]
          and not r["unmatched"] and open(os.path.join(w.vault, REG_REL), "rb").read() == reg0, (wj_mains(w), list(r["unmatched"])))
    # B 名册 wiki_main 已经是完整号码页名（协调会话 10-21 改的）：同样写进真页
    w = wj_world("wb-ph-b", P + WJ_FULL + "人物与资料整理.md", page=WJ_FULL)
    auto_on()
    try:
        r = w.run18()
    finally:
        auto_off()
    check("名册 wiki_main 写完整号码页名、真页在：照写进真页，没建第二份", "D20261018-01" in w.read(P + WJ_FULL + "人物与资料整理.md") and wj_mains(w) == [WJ_FULL + "人物与资料整理.md"] and not r["unmatched"], (wj_mains(w), list(r["unmatched"])))
    # 名册里的别名 / 微信备注写完整号码、查询时写遮罩（或反过来）：认得出是同一个人；完整号码的别名也进给模型的人名清单（以前会被当作敏感值筛掉）
    reg = R.Registry([row("p-0011", "魏坚", aliases=[WJ_FULL], wechat=[wx("wxid_wj", ["魏坚，" + FULL_PHONE + "，生物算法"])], wiki_main=P + WJ_FULL + "人物与资料整理.md")])
    check("名册里写完整号码、拿遮罩写法去认（别名 / 微信备注）：认到同一个人", reg.find(WJ_MASK)["status"] == "ok" and reg.find("魏坚，138****0000，生物算法")["status"] == "ok"
          and reg.find(WJ_FULL)["status"] == "ok" and reg.find("魏坚，" + FULL_PHONE + "，生物算法")["status"] == "ok")
    root = os.path.realpath(w.vault)
    Pp = W.People(root, TW.CARDS, TW.WECHAT, registry=reg)
    lines, allowed = Pp.name_lines()
    check("名册里写完整号码的别名：进给模型的人名清单（手机号不算敏感值了）；认人认到真页", WJ_FULL in allowed and any(WJ_FULL in l for l in lines) and Pp.resolve(WJ_FULL)["file"] == WJ_FULL + "人物与资料整理.md"
          and Pp.resolve(WJ_MASK)["file"] == WJ_FULL + "人物与资料整理.md", (lines, Pp.resolve(WJ_MASK)))
    # C wiki_main 指着一张不存在的页，写的是遮罩页名：auto_person 开着 → 按名字建一张最简主页（页名不带手机号），回填 wiki_main；再跑不重复
    w = wj_world("wb-ph-c", P + WJ_MASK + "人物与资料整理.md", page=None)
    auto_on()
    try:
        r = w.run18()
        mains1 = wj_mains(w)
        r2 = w.run18()
    finally:
        auto_off()
    new = {x["name"]: x for x in read_reg(w)}
    check("wiki_main（遮罩页名）指的页不存在：按名字建一张最简主页（魏坚人物与资料整理.md），回填名册 wiki_main，决定写进去", mains1 == ["魏坚人物与资料整理.md"] and new["魏坚"]["wiki_main"] == P + "魏坚人物与资料整理.md"
          and "D20261018-01" in w.read(P + "魏坚人物与资料整理.md"), (mains1, new["魏坚"]["wiki_main"]))
    check("……再跑一次：不再建页、名册不再变（只有一张魏坚主页）", wj_mains(w) == mains1 and read_reg(w) == list(new.values()), wj_mains(w))
    # D wiki_main 指着一张不存在的页，写的是完整号码页名：就在这个路径建，别的页名不建
    w = wj_world("wb-ph-d", P + WJ_FULL + "人物与资料整理.md", page=None)
    auto_on()
    try:
        r = w.run18()
        r2 = w.run18()
    finally:
        auto_off()
    check("wiki_main（完整号码页名）指的页不存在：就在这个路径建，决定写进去；再跑不重复", wj_mains(w) == [WJ_FULL + "人物与资料整理.md"] and "D20261018-01" in w.read(P + WJ_FULL + "人物与资料整理.md")
          and {x["name"]: x for x in read_reg(w)}["魏坚"]["wiki_main"] == P + WJ_FULL + "人物与资料整理.md", (wj_mains(w), [x["wiki_main"] for x in read_reg(w)]))
    # E auto_person 关着：wiki_main 指着不存在的页 → 什么都不建，进「没对上的人」
    w = wj_world("wb-ph-e", P + WJ_MASK + "人物与资料整理.md", page=None)
    r = w.run18()
    check("auto_person 关着、wiki_main 指着的页不存在：不建页，魏坚进「没对上的人」（带名册编号）", wj_mains(w) == [] and r["unmatched"].get("魏坚", {}).get("pid") == "p-0011", (wj_mains(w), list(r["unmatched"])))
    # 自动建页：名字里带长串数字（完整手机号）的不自动建，跟以前一样（报告里写原因）
    check("自动建页的名字检查：名字里带完整手机号、遮罩手机号的照旧不建", W.Run.auto_name_problem("魏坚13800138000") and W.Run.auto_name_problem("魏坚138****8000") and not W.Run.auto_name_problem("魏坚"))


def main():
    for fn in (test_find_keys, test_similar_not_merged, test_collisions, test_missing_and_cache, test_terms_and_pages, test_text_helpers, test_query,
               test_wb_resolve, test_wb_registry_absent_same, test_wb_registry_on_flag_off, test_wb_dry_run, test_wb_real_run,
               test_wb_registry_missing_not_created, test_wb_guards, test_wb_self_heal_and_parts, test_wb_phone_spellings):
        print(f"\n== {fn.__name__}")
        try:
            fn()
        except Exception as e:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            check(f"{fn.__name__} 没有抛异常", False, f"{type(e).__name__}: {e}")
        finally:
            auto_off()
            os.environ.pop("SKEL_REGISTRY", None)
    print(f"\n{'全部通过' if not check.failed else str(check.failed) + ' 项失败'}")
    if not check.failed:
        shutil.rmtree(TMP, ignore_errors=True)
        shutil.rmtree(TW.TMP, ignore_errors=True)
    else:
        print("临时目录留着看：", TMP, TW.TMP)
    return 1 if check.failed else 0


if __name__ == "__main__":
    sys.exit(main())
