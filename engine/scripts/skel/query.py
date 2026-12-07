#!/usr/bin/env python3
"""query：查「本人最近跟谁、跟哪件事定了什么，谁欠谁什么，还挂着什么」的一条命令入口（个人记录整理第 4 层的后一半）。

为什么要有它：
  个人记录整理每晚把已经放到本人面前的决定、待办写进 wiki（人物页、项目页、本人决策账本，写的是 skel/writeback.py）。
  别的会话（生活导师、助理、内容项目、老陈相关的会话）开工前想知道「他最近跟老陈定了什么、报价那件事谁欠谁什么」，
  不该各自去翻几十页，也不该去读外接硬盘上的原始整理产物。这里一条命令、3 秒内给出答案。
  所以它主要读 wiki 里的文字：外接硬盘没插、在 Windows 的知识库副本上也能用；只有「今天中午还没写回」的那一小块需要外接盘，盘不在就安静跳过。
  只读：绝不写任何文件（不写缓存、不写日志）；只用标准库，不 import tl、skel 里别的模块（它们有的会在没挂盘时直接退出）；
  唯一的例外是同目录的 registry.py（人物名册）、money.py（钱和账户表，第 8 步加）和 todos.py（待办账本，第 8 步后半加）；都只用标准库、没有副作用，按文件路径加载，加载不了就当没有。

用法（在知识库根目录，或任何地方都行，路径从本文件位置推出来）：
  python3 scripts/skel/query.py --person 老陈          这个人：先打印那个人的「现在」块原文，再列他相关的行
  python3 scripts/skel/query.py --project 内容项目     项目（key 或 title 都认，对照表在 skel/writeback_map.json）
  python3 scripts/skel/query.py --q 报价               关键词（事件、检索别名、证据、主体、状态里搜）。空格隔开的多个词：不要求在同一行，
                                                                 同一行 > 相邻几行 > 同一节 > 同一页的不同处，越近越靠前，不在同一行的行末标「命中：…」
  python3 scripts/skel/query.py --q "某游戏 APK" --days 0   事实类的问题（有没有、定过没有）用 --days 0；默认只看 30 天
  不给 --person / --project / --q：查全库（比如只加 --open：现在整个库里还挂着什么）
    --days 14        只看最近 N 天（默认 30；--days 0 不限；含 N 天前的那一天）
    --on 10-16       只看某一天（2026-10-16 或 10-16 都行；给了就不看 --days）
    --kind 决定,待办  只看决定 / 待办（行编号 D / L 开头判断；没编号的行按类别：决策、否决、偏好 算决定，承诺 算待办）
    --cat 承诺       只看某些类别（逗号隔开，决策、承诺、付款、风险……；「10-16 我答应了谁什么」用 --on 10-16 --kind 待办 或 --cat 承诺）
    --open           只看没办完的（状态以「未办」「在等」开头）
    --source pr|all  默认 all；pr 只看个人记录整理写的（带 pr 编号的行、项目页的最近 7 天块、今天还没写回的）
    --wide           自由格式页也扫 wiki/projects 里默认跳过的两棵大子树和全库其他目录（慢一点，约 1 秒多）
    --limit 20       默认 20 行；0 不限
    --json           给机器读（一个 JSON 对象：rows、now_blocks、pages_read、notes、total、shown）
    --intent history 连归档也查：wiki/meta/archives/ledgers/personal-record/<页名>/YYYY-MM.md（写回按月把 90 天前的行挪到那里）、
                     本人决策账本的旧月归档，并把人物页的「往期摘要」打出来
  退出码：0 正常（查到 0 条也是 0）；2 参数不对；3 认不出人 / 项目（会列出最接近的几个让人自己选，不自作主张猜一个）。

钱和账户（2026-10-20 第 8 步加）：两张表 <知识库>/data/money/money.jsonl（转账和约定，编号 M日期-序号）、data/accounts/accounts.jsonl（电费户号、卡尾号、Claude 号、订阅、中转站，编号 A…，renew 是续期日）是正本，
  有命中就在账本行后面多一节「== 钱和账户 ==」，一行一条，行首是 M / A 编号（日期开头的是账本行，编号开头的是这两张表）：
    --person X   名册认出这个人以后（没认出、没有名册就没有这一节）：钱表里 from / to 是他的行，账户表里 owner / user / payer 是他的行
    --q 词       两张表所有字符串字段里找（证据、说明也搜；金额按 7900、7,900.00 几种写法都认）。多个词：钱的行要求每个词都在同一行，退一步是都在同一件事（event）的几行里，标「命中：…」；账户只认同一行
    --open       钱只列 待付 / 未定 / 约定，账户只列有续期日的（renew）；不给人也不给词、只给 --open 时，列整个库里的（谁欠谁什么、哪些要续期）
    --days N     钱里已办完的（已付、已退）只列近 N 天，没办完的永远列；账户不受天数管；--days 0 不限；--on 某天 只列那天的钱（账户不列）；--intent history 不限天数
    --limit      钱和账户各自按这个数截
    --kind / --cat / --project 给了就不出这一节（那是账本行的筛法）。--json：多 money、accounts 两个列表（每条带 line 一行文字和主要字段，不带证据）和 money_total、accounts_total、money_notes
  表不在、读不出、一行都没有，或环境变量 SKEL_MONEY=off（也认 0 / none / no / false）：这一节安静地不出，输出和没接这块时逐字一样。SKEL_MONEY_DIR=某目录（里面放 money.jsonl 和 accounts.jsonl）换表的位置，测试用。
  显示前 11 位以上的连续数字再遮一遍（13 位、510 开头的国网户号放行）。不写任何文件。

待办账本（2026-10-20 第 8 步后半加）：正本是 <知识库>/data/todos/todos.jsonl（原来只在外接盘 _ledger.json；一条一行，编号 L日期-序号，skel/todos.py 讲格式）。读它不需要外接盘。
  wiki 里的待办行只写「已经放到本人面前」的，账本里还没报过的（比如「约 10-26 告诉小周升级套餐」）这里才看得到。有命中就在钱和账户那一节之后多一节「== 待办账本 ==」，一行一条，行首是 L 编号：
    --person X   这个人相关的条目：who_id / owner_id 是名册里他的编号，或者名册认出的他的任何名字出现在这条的文字里（正文、谁、所属、AI 代办的对象、出处原话、历史备注）；
                 名册没认出他（没有名册、不在名册里）时只按名字搜。who 是「本人」的条目只要正文里提到他也算。
    --q 词       所有词都出现在同一条里（编号、正文、谁、所属、历史备注、出处原话）；和 --person 一起给就是两个条件都要。
    --open       状态不是 done / dropped（即未办、在等）的；不给人也不给词、只给 --open 时，列整个库里没办完的。
    --days N     办完 / 不用做了的只列最近动静在近 N 天内的；没办完的永远列；--days 0 / --intent history 不限；--on 某天 只列那天有动静的（建立、关闭或历史里有那天）。
    --limit      按它截，说明里讲还有多少。--project / --cat 给了，或 --kind 里没有「待办」，不出这一节。--kind 待办 照常出（账本里全是待办一类）。
                 只给 --on（或只给 --kind）不给人、词、--open 时不出这一节（同钱和账户那一节）；--source pr 不影响它（待办账本本来就是个人记录整理写的）。
    --person X 只在账本里出现（wiki、名册、人物卡里都没有）也查得到：有命中就照常出这一节、退出码 0，没命中才是「没找到」（退出码 3）。
  正本文件有毛病（坏行被跳过、编号重复、条数和头信息对不上）：照读读得出的，说明里讲一句「有 N 处不对，下面的行可能不全或有重复」。
  每行：L编号｜状态（未办 / 在等 / 已办 / 不用做了，AI 代办的加「·AI代办」）｜建立日期 起（办完的补「，日期 关闭」）｜正文｜谁：…｜提醒 日期｜所属：…｜最近：最后一条 history 的日期、change 和备注。
  wiki 里同编号的待办行已经在上面列了的，这一行末尾提一句。--json：多 todos 列表（每条有 id、text、who、who_id、status、since、remind_on、last_history、line 等）、todos_total、todos_notes 三个键。
  正本不在、读不出、一条都没有，或环境变量 SKEL_TODOS=off（也认 0 / none / no / false）：这一节安静地不出，输出和没接这块时逐字一样。SKEL_TODOS_FILE=某文件 换正本的位置，测试用。
  显示前每个字段单独遮一遍（skel/todos.py 的 safe）：密钥、口令 / 验证码赋值、分段卡号、身份证号，11 位以上的连续数字（卡号）遮中间；手机号、邮箱不遮（本人 2026-10-21）；不会越过「｜」把后面的字段吞掉。不写任何文件。

它读哪些东西（格式由写回写进 wiki；这里按标记认，不按标题认）：
  1. 人物页 wiki/people/*人物与资料整理.md 里的两块：
       <!-- personal-record:now:start --> … :end -->     「现在」：还挂着的、最近 7 天定的、更早记录的链接。--person 时原文打印（最多 15 行）
       <!-- personal-record:ledger:start --> … :end -->  事件账本（七列：时间 主体 事件 类别 证据 状态/下一步 检索别名；
                                                          「往期摘要」那行也在这块里）。状态列末尾的 <!--pr:D20261016-01--> 是行编号：D 决定，L 待办，F 别人的近况（person_facts，状态词「近况」，kind 记为其他）
  2. 同一个人别的事件账本表（Codex 以前写的，锚点同样是 <!-- event-ledger:v1 -->，七列，没有 pr 编号）：在人物页里的，
     以及「<名字>微信事件账本.md」那几页。标「旧账本」，排在我们的行后面；--source pr 时不看。人物候选记录、微信时间线不读（那是候选，不是定了的事）。
  3. 项目页页尾 <!-- personal-record:recent7:start --> … :end --> 一块的列表行（"- 10-16 11:28 决定：……（[[2026-10-16 个人记录]]）<!--pr:D…-->"、"- 待办：……，未办，10-19 提醒（[[…]]）<!--pr:L…-->"，
     待办行没写日期，日期取括号里日页链接的）。项目清单是 skel/writeback_map.json（写回在用的那份：key、title、page、about；list、{projects: [...]}、{key: {...}} 三种形状都认；
     不在或读不出就用内置样例，对照表里没有的项目再按页名到 wiki/projects 下找带这一块的页）。
  4. wiki/people/用户本人决策与偏好账本.md：多张表，主体「我」；带 pr 编号的是我们写的，别的行是别处整理的，都读。
  以下是 2026-10-20 第 7 步加的（都标来源、排在我们的行后面、同样只读）：
  6. 没有 <!-- event-ledger:v1 --> 锚点的旧格式账本表（首列是日期/时间，有「事件」之类的列，表头下一行是分隔行）：七列「日期 时间 类别 事件 证据 知识意义 下一步」
     或「日期 事件 账本判断」「时间 事件 价值」；时刻并回日期，知识意义 + 下一步合成状态列。标「旧格式账本」。叙述式账本（### 日期 标题 + 段落）每个日期小节一行，标「旧账本叙述」。
  7. 人物候选记录（标「候选页」）、人物页里没有表格的叙述段（标「人物页」）、微信时间线（标「微信时间线」；这个人没有别的页时才读，免得同一批事实读三遍）、
     wiki/reflections/个人记录/ 的日页（标「日页」，按小节聚合）和夜间反思（标「夜间反思」）、wiki/projects/产品甲 值班/事件/ 的事件单（标「事件单」，带页状态）、
     自由格式的项目页和 wiki/projects 下其他页（标「项目页」，带页状态）、问题页、热点页（标「问题页」「热点页」）。--wide 再加其他目录（标「其他页」）。
     自由格式页里的密码、密钥、身份证号在显示前遮掉（手机号、邮箱不遮，本人 2026-10-21）。
  8. 全库事件索引 .vault-meta/events.jsonl（只在本机有；标「全库事件索引」）：补前面没直接读过的页；人物页已读的不再从索引取一遍。
  9. 「谁在谁的页上」：某人的事记在别人的页上时（比如方仁泽的付款记在赵六页），标〔记在别人的页：页名〕。
  5. 外接盘在时：今天（和昨天，赶上凌晨 02:07 前的空档）已发布中午版、还没发布凌晨版的 05b_综合.json 里 show==true 的决定（定了）和待办，
     标「今天上午的，还没写回」。路径跟着 SKEL_TL_ROOT / SKEL_UNDERSTAND_ROOT（和 tl/core.py 同口径，没挂盘就是没有，不报错）。

认人（--person）：
  第 6 步（2026-10-20）：先读人物名册 <知识库>/data/people/registry.jsonl（skel/registry.py；每人一个固定编号 p-NNNN，名字、别名、语音错字、微信 id、微信备注都挂在编号下，
  还记着主页 wiki_main 和并进来的其他页名 merged_stems）：名字（归一后精确相等，或取第一段）命中名册里的一个人，就用名册给的所有名字去搜、用 wiki_main + merged_stems 的页去读，
  输出里说一句「名册认出：…」；命中不了、或名册文件不在（环境变量 SKEL_REGISTRY=off 也算不在），才走下面原来的规矩，那时输出和没有名册时逐字一样。
  名册里有这个人但没有页（阿梅）：退出码 0，行标〔记在别人的页〕，说明里讲清「名册里有他、还没有人物页」。语音错字（银铃、老沉）只在整个名字精确相等时认，
  搜行时只带三个字以上的错字（两个字的错字常是常用词），你查的那个词自己总是带上。名册里一个名字对到两个人（ambiguous）：不猜，走原来的规矩并说明。
  名字规矩——人物页「<名字>人物与资料整理.md」，或页名（去掉「人物与资料整理」「微信事件账本」等后缀）按「-」「（」「(」「 」切开的第一段精确等于名字；
  再加人物卡——外接盘 <时间线>/people.json 里 name、aliases、wechat 等于名字的那张，用它的 wiki 页面列表（老陈的主页是《青禾老陈人物与资料整理》，
  所以 --person 老陈 要靠人物卡才找得到那页）。盘不在时这层跳过，输出末尾说「外接盘没插，人物卡别名没用上」。
  第 7 步的补充：认人再加几把钥匙——页头 title / aliases（戴思远（名校研二）、闵闵）、人物候选记录和 wxid 页（靠微信人名对照 <外接盘>/微信/人名对照.json：
  wxid ↔ 备注名/昵称，如蒋凤兰 → wxid_xxx 候选页；环境变量 QUERY_WECHAT_NAMES 可指定）、页名中间一段（某大学-谢昕哲-x材料分析项目 里的谢昕哲，只在别的办法都没认出时用）。
  同一个第一段的页是同一个人（魏坚 的账本页和 魏坚（…）人物与资料整理）。名字像但不是同一个人的（方来/方仁泽、邱琦/谢昕哲、蒋鹏～/任铮）不并，只在末尾说一句「另有相近的名字」。
  没有页、没有人物卡、只在日页或别人的账本里被提到的人（阿梅）：退出码 0，行标〔记在别人的页〕，说明里讲清楚没有他的页；哪都没有才退出码 3，
  最接近的页名只推荐真像的（同姓差一个字、英文差一个字符、名字互相包含），不凑数。
  对不上就列最接近的页名，退出码 3。

输出（人看的）：第一行说查的是什么、读了哪几处；每条一行
  2026-10-16 11:28｜我→吴洋｜决定：把 OpenCode Go 订阅……｜已定｜[[2026-10-16 个人记录]] 11:28「但是你就不要限制……」
  按时间倒序，个人记录整理写的行在前、旧账本和别处整理的行在后（防止 limit 把我们的行挤掉）；最后一行「共 N 条，显示 M 条，截掉 K 条」。
  来源标签放在行末：〔旧账本·页名〕〔旧格式账本·页名〕〔旧账本叙述·…〕〔候选页·页名〕〔日页·[[页]] §小节〕〔事件单·…〕〔项目页·…〕〔全库事件索引·页名〕，另加〔记在别人的页：页名〕；
  页头有 status 的页，状态列写「页状态：resolved」。
  单元格里的 HTML 注释（<!--pr:…-->）不显示；表格里 [[页\\|别名]] 的转义竖线、没转义的 [[页|别名]]、行尾少了竖线、列多了，都不会把列数弄错。

环境变量（测试用）：QUERY_VAULT（知识库根）、QUERY_MAP（writeback_map.json 路径）、SKEL_TL_ROOT / SKEL_UNDERSTAND_ROOT（外接盘上的时间线目录）、
QUERY_WECHAT_NAMES / SKEL_WB_WECHAT_NAMES（微信人名对照.json 路径，默认 <时间线目录的上一级>/微信/人名对照.json）、
SKEL_REGISTRY（人物名册文件路径，默认 <知识库>/data/people/registry.jsonl；off = 当没有名册）、
SKEL_MONEY（off = 不出「钱和账户」那一节）、SKEL_MONEY_DIR（钱和账户两张表所在目录，默认 <知识库>/data/money 和 data/accounts）、
SKEL_TODOS（off = 不出「待办账本」那一节）、SKEL_TODOS_FILE（待办账本正本文件，默认 <知识库>/data/todos/todos.jsonl）。
"""
import argparse
import datetime as dt
import difflib
import json
import os
import re
import sys
import time
import unicodedata

HERE = os.path.dirname(os.path.realpath(__file__))          # …/scripts/skel（realpath：从软链路径调用也找得到知识库）
SCRIPTS = os.path.dirname(HERE)
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
import prconfig  # noqa: E402  只用标准库、没有副作用；路径和本人姓名从配置取（paths.vault、paths.tl_root、paths.projects_file、owner.*）


def _cfg(fn, key, default=""):
    """读配置；配置文件坏了、键不存在都当没配（查询是辅助工具，不能因为配置把它弄挂）。"""
    try:
        return getattr(prconfig, fn)(key)
    except Exception:  # noqa: BLE001
        return default


DISK = _cfg("path", "paths.data_root")                       # 和 tl/core.py 同一个口径；这里不 import 它

PEOPLE_SUFFIXES = (("人物与资料整理", "main"), ("微信事件账本", "ledger"), ("人物候选记录", "cand"), ("微信聊天时间线", "tl"), ("微信时间线", "tl"))
DECISION_PAGE = "用户本人决策与偏好账本"
ME = ("我", "本人", "用户", "用户本人", "我 / 用户") + tuple(x for x in dict.fromkeys([_cfg("get", "owner.name"), *(_cfg("get", "owner.aliases", []) or [])]) if x and isinstance(x, str))
HEAD_WORDS = ("时间", "日期", "时刻")
EVENT_HEAD_WORDS = ("事件", "原子事件", "节点", "动作")      # 旧格式账本表头里「事件」这一列可能的叫法
DECISION_CATS = ("决策", "否决", "偏好")
TODO_CATS = ("承诺",)
OPEN_WORDS = ("未办", "在等")
NOW_MAX_LINES = 15
SIM_DEDUP = 0.62
SIM_DEDUP_OLD = 0.88                # 旧账本、候选页、日页这些「别处」的行之间同一天文字这么像就并成一行（Codex 常把同一件事在候选、账本、时间线各写一遍）
ADJ_LINES = 3                       # 「相邻几行」：两处命中的行号差不超过这个数
PARTICLES = "阿小老大"               # 名字开头的这些字不算「同姓」（阿梅和阿福不是相近的名字）
CAP_ZONE_PER_PAGE = 5               # 日页、项目页这类自由格式页，一页最多列几处（超出的说一声）
CAP_SCOPED_PER_PAGE = 40            # 人物自己的页里没有表格的叙述段，一页最多列几段（按最近的留）
SNIP_LEN = 170                      # 自由格式的行摘出来的长度（按句子截，不截半句）
DOC_MAX_BYTES = 2_000_000           # 超过这么大的页不当自由格式读
DOC_SKIP_DIRS = tuple(_cfg("get", "paths.vault_skip_dirs", []) or [])     # wiki/projects 下默认不扫的大子树（产品运营台账之类，不是个人记录；配置 paths.vault_skip_dirs）；--wide 才扫
QLEVEL_TEXT = {1: "几个词在相邻几行，不在同一行", 2: "几个词在同一节，不在同一行", 3: "几个词在同一页的不同处"}
SRC_NAME = {"old": "旧账本", "legacy": "旧格式账本", "cand": "候选页", "tl": "微信时间线", "narr": "旧账本叙述", "page": "人物页", "daily": "日页", "nightly": "夜间反思",
            "ticket": "事件单", "proj": "项目页", "question": "问题页", "misc": "热点页", "wide": "其他页", "index": "全库事件索引"}
SAMPLE_PROJECTS = []        # 项目清单（paths.projects_file，缺省 <时间线>/writeback_map.json）不在、读不出来时没有项目；下游都按「没有项目」处理

MARK_LINE = re.compile(r"^<!--\s*personal-record:(now|ledger|recent7|profile|people-links):(start|end)\s*-->$")
ANCHOR_RE = re.compile(r"<!--\s*event-ledger:v1\s*-->")
PR_RE = re.compile(r"<!--\s*pr:([^\s>]+?)\s*-->")
COMMENT_RE = re.compile(r"<!--.*?-->", re.S)
DATE_RE = re.compile(r"(\d{4})-(\d{1,2})-(\d{1,2})")
TIME_RE = re.compile(r"(?<!\d)(\d{1,2}):(\d{2})(?!\d)")
LINK_RE = re.compile(r"\[\[([^\]|]*)(?:\|([^\]]*))?\]\]")
HEADING_LINE_RE = re.compile(r"^(#{1,6})\s+(\S.*)$")
COMMENT_ONLY_RE = re.compile(r"^(?:<!--.*?-->\s*)+$")
# 行首的日期（清掉列表符号、加粗以后）：2026-10-19、10-19、2026年10月19日、10月19日，后面可带 HH:MM
LEAD_DATE_RE = re.compile(r"^(?:(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})日?|(\d{1,2})[-/月](\d{1,2})日?)(?![\d])(?!\s*[个天月条次分周年人页行秒%台])(?:[ T]+(\d{1,2}):(\d{2})(?!\d))?")
LEAD_TIME_RE = re.compile(r"^(\d{1,2}):(\d{2})(?!\d)")
ANY_DATE_RE = re.compile(r"(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})")
KIND_DECIDE_RE = re.compile(r"^(?:决定|决策|定了)[：:]")
KIND_TODO_RE = re.compile(r"^(?:待办|承诺|提醒)[：:]|^\[(?:待办|承诺|等对方)\]")
NAME_STRIP_RE = re.compile(r"[\s_\-—–~～·•.,，。:：;；!！?？'\"“”‘’()（）\[\]【】<>《》/\\|]+")
CJK_NAME_RE = re.compile(r"[一-鿿]+")
WXID_RE = re.compile(r"^(?:wxid_[0-9a-z]+|\d{8,}@(?:openim|chatroom)|[0-9a-z_]{6,}@(?:openim|chatroom))$", re.I)


# ---------------------------------------------------------------- 路径（每次现取，测试里改环境变量也跟着变）
def vault():
    return os.environ.get("QUERY_VAULT") or _cfg("path", "paths.vault")


def tl_root():
    return os.environ.get("SKEL_TL_ROOT") or _cfg("path", "paths.tl_root")


def understand_root():
    return os.environ.get("SKEL_UNDERSTAND_ROOT") or os.path.join(tl_root(), "理解")


def map_path():
    return os.environ.get("QUERY_MAP") or _cfg("path", "paths.projects_file")


def people_dir():
    return os.path.join(vault(), "wiki", "people")


def archive_base():
    return os.path.join(vault(), "wiki", "meta", "archives", "ledgers")


# ---------------------------------------------------------------- 人物名册（data/people/registry.jsonl，skel/registry.py）
_REG_MOD = []


def registry_mod():
    """同目录的 registry.py（按文件路径加载，不改 sys.path、不 import skel 包）；加载不了就是 None，等于没有名册。"""
    if not _REG_MOD:
        mod = None
        try:
            import importlib.util
            spec = importlib.util.spec_from_file_location("skel_registry_for_query", os.path.join(HERE, "registry.py"))
            mod = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = mod
            spec.loader.exec_module(mod)
        except Exception:  # noqa: BLE001  名册是加分项，坏了也不能让查询挂掉
            mod = None
        _REG_MOD.append(mod)
    return _REG_MOD[0]


_MONEY_MOD = []


def money_mod():
    """同目录的 money.py（钱和账户表，第 8 步）；按文件路径加载，加载不了就是 None，这一节安静地不出。"""
    if not _MONEY_MOD:
        mod = None
        try:
            import importlib.util
            spec = importlib.util.spec_from_file_location("skel_money_for_query", os.path.join(HERE, "money.py"))
            mod = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = mod
            spec.loader.exec_module(mod)
        except Exception:  # noqa: BLE001  钱和账户是加分项，坏了也不能让查询挂掉
            mod = None
        _MONEY_MOD.append(mod)
    return _MONEY_MOD[0]


_TODOS_MOD = []


def todos_mod():
    """同目录的 todos.py（待办账本，第 8 步后半）；按文件路径加载，加载不了就是 None，这一节安静地不出。"""
    if not _TODOS_MOD:
        mod = None
        try:
            import importlib.util
            spec = importlib.util.spec_from_file_location("skel_todos_for_query", os.path.join(HERE, "todos.py"))
            mod = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = mod
            spec.loader.exec_module(mod)
        except Exception:  # noqa: BLE001  待办账本是加分项，坏了也不能让查询挂掉
            mod = None
        _TODOS_MOD.append(mod)
    return _TODOS_MOD[0]


def load_registry():
    """名册（Registry）或 None：文件不在、读不出、SKEL_REGISTRY=off、没有一行，都是 None，认人走原来的规矩。"""
    mod = registry_mod()
    if mod is None:
        return None
    try:
        reg = mod.load(vault())
    except Exception:  # noqa: BLE001
        return None
    return reg if reg else None


# ---------------------------------------------------------------- 小工具
def tidy(s):
    return " ".join(str(s or "").split())


def nfc(s):
    """macOS 上文件名可能是分解形式（NFD），和命令行里敲的字不相等；统一成 NFC 再比。"""
    return unicodedata.normalize("NFC", str(s or ""))


def load_json(p):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def read_text(p):
    try:
        with open(p, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return None


def clean_cell(s):
    """去掉 HTML 注释（<!--pr:…--> 不显示）、转义竖线还原、空白压成一个空格。"""
    return tidy(COMMENT_RE.sub("", str(s or "")).replace("\\|", "|"))


def split_row(line):
    """表格一行拆成单元格。\\| 和 [[页|别名]] 里的竖线不算分隔；行首行尾的竖线可有可无。"""
    s = line.strip().replace("\\|", "\x00")
    s = re.sub(r"\[\[[^\]]*\]\]", lambda m: m.group(0).replace("|", "\x00"), s)
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    return [c.replace("\x00", "|").strip() for c in s.split("|")]


def is_sep(cells):
    cs = [c.replace(" ", "") for c in cells if c.strip()]
    return bool(cs) and all(re.fullmatch(r":?-{2,}:?", c) for c in cs)


DEFAULT_CM = {"time": 0, "subject": 1, "event": 2, "category": 3, "evidence": 4, "status": 5, "alias": 6}


def colmap_from(cells):
    """表头 → 列号。七列新格式只有 time/subject/event/category/evidence/status/alias；
    旧格式（日期、时间、类别、事件、证据、知识意义、下一步 及其变体）多出 clock（第二个时间列）、meaning（知识意义这类说明列）、next（下一步）。"""
    cm = {}
    for i, c in enumerate(cells):
        c = c.strip()
        if c in HEAD_WORDS:
            if "time" not in cm:
                cm["time"] = i
            else:
                cm.setdefault("clock", i)
        elif c in ("时间窗口", "覆盖时段", "时段"):
            cm.setdefault("clock", i)
        elif "主体" in c or c == "关键参与者":
            cm.setdefault("subject", i)
        elif "类别" in c or c == "类型":
            cm.setdefault("category", i)
        elif "证据" in c:
            cm.setdefault("evidence", i)
        elif "状态" in c:
            cm.setdefault("status", i)
        elif c == "下一步":
            cm.setdefault("next", i)
        elif "别名" in c:
            cm.setdefault("alias", i)
        elif "事件" in c or c in EVENT_HEAD_WORDS:
            cm.setdefault("event", i)
        elif c in ("知识意义", "价值", "账本判断", "说明", "重要性", "备注"):
            cm.setdefault("meaning", i)
    return cm


def fit_cells(cells, cm):
    """列数不对时补齐。多出来的：先去掉末尾的空列；还多（事件里多了没转义的竖线）就并回「事件」列。"""
    ncols = max(cm.values()) + 1 if cm else len(cells)
    while len(cells) > ncols and not cells[-1].strip():
        cells = cells[:-1]
    e = cm.get("event")
    if len(cells) > ncols and e is not None:
        extra = len(cells) - ncols
        cells = cells[:e] + [" | ".join(cells[e:e + extra + 1])] + cells[e + extra + 1:]
    return cells + [""] * (ncols - len(cells))


def link_text(s):
    """[[页名|别名]] → 别名；[[页名]] → 页名（去掉「人物与资料整理」后缀）。"""
    def f(m):
        t = (m.group(2) or m.group(1) or "").strip()
        for suf, _ in PEOPLE_SUFFIXES:
            if t.endswith(suf):
                t = t[:-len(suf)]
        return t.strip()
    return tidy(LINK_RE.sub(f, s))


def first_segment(name):
    return re.split(r"[-（( ]", name.strip())[0]


def same(a, b):
    return a.strip().casefold() == b.strip().casefold()


def norm_text(s):
    return re.sub(r"[\W_]+", "", str(s or "")).lower()


def sim(a, b):
    a, b = norm_text(a), norm_text(b)
    if not a or not b:
        return 0.0
    sm = difflib.SequenceMatcher(None, a, b)
    if sm.real_quick_ratio() < SIM_DEDUP or sm.quick_ratio() < SIM_DEDUP:
        return 0.0
    return sm.ratio()


# ---------------------------------------------------------------- 页面扫描：整块 + 表格
def next_is_sep(lines, i):
    """第 i 行（0 起）的下一行是不是表格的分隔行（|---|---|）。"""
    if i + 1 >= len(lines):
        return False
    nx = lines[i + 1].strip()
    return nx.startswith("|") and is_sep(split_row(nx))


def legacy_header_ok(cells):
    """没有锚点的旧格式表：表头第一格是日期/时间，且有一列叫「事件」（或原子事件、节点、动作）才当账本读。"""
    return any(c.strip() in EVENT_HEAD_WORDS or c.strip().endswith("事件") for c in cells)


def scan_text(text, archive=False, loose=False):
    """一页 → {blocks: {now, ledger, recent7: [行]}, block_ln: {…: [行号]}, tables: [{ours, cm, rows: [(行号, 单元格)], legacy, sec, sec_title}], covered: {行号}}。
    表格从锚点 <!-- event-ledger:v1 --> 起，到标题行或别的正文为止（中间的空行、HTML 注释不算断；有的旧表被注释分成几段）。
    整块标记里的表格是我们写的（ours）；归档页没有锚点，认「表头第一格是时间/日期」的表。
    loose=True：没有锚点的旧格式账本表（日期、时间、类别、事件、证据、知识意义、下一步 等）也读，认「表头第一格是日期/时间、有一列叫事件、下一行是分隔行」，
    这种表遇到空行或别的正文就结束；标 legacy。covered 是已经被整块或表格占用的行号（自由格式读取时跳过它们，免得重复）。"""
    blocks = {"now": [], "ledger": [], "recent7": [], "profile": [], "people-links": []}
    block_ln = {"now": [], "ledger": [], "recent7": [], "profile": [], "people-links": []}
    tables = []
    covered = set()
    cur = None
    tbl = None
    expect = False
    sec_ln, sec_title = 0, ""
    lines = text.split("\n")

    def close():
        nonlocal tbl
        if tbl is not None:
            tables.append(tbl)
            tbl = None

    for ln, raw in enumerate(lines):
        st = raw.strip()
        m = MARK_LINE.match(st)
        if m:
            close()
            expect = False
            cur = m.group(1) if m.group(2) == "start" else None
            covered.add(ln + 1)
            continue
        if cur:
            blocks[cur].append(raw.rstrip())
            block_ln[cur].append(ln + 1)
            covered.add(ln + 1)
        hm = HEADING_LINE_RE.match(st)
        if hm:
            sec_ln, sec_title = ln + 1, tidy(hm.group(2))
        if ANCHOR_RE.search(st) and st.startswith("<!--"):
            close()
            expect = True
            covered.add(ln + 1)
            continue
        if st.startswith("|"):
            cells = split_row(st)
            if tbl is not None and tbl["legacy"] and cells and cells[0] in HEAD_WORDS and next_is_sep(lines, ln):
                close()                                     # 旧格式里紧挨着的下一张表
            if tbl is None:
                if expect or ((archive or cur == "ledger") and cells and cells[0] in HEAD_WORDS):
                    tbl = {"ours": cur == "ledger", "cm": None, "rows": [], "legacy": False, "sec": sec_ln, "sec_title": sec_title}
                    expect = False
                elif loose and cells and cells[0] in HEAD_WORDS and next_is_sep(lines, ln) and legacy_header_ok(cells):
                    tbl = {"ours": False, "cm": colmap_from(cells), "rows": [], "legacy": True, "sec": sec_ln, "sec_title": sec_title}
                    covered.add(ln + 1)
                    continue
                else:
                    continue
            covered.add(ln + 1)
            if is_sep(cells):
                continue
            if cells and cells[0] in HEAD_WORDS:
                if tbl["cm"] is None:
                    tbl["cm"] = colmap_from(cells)
                continue
            tbl["rows"].append((ln + 1, cells))
            continue
        if tbl is not None and tbl["legacy"]:
            close()
            continue
        if tbl is not None or expect:
            if st == "" or st.startswith("<!--"):
                continue
            close()
            expect = False
    close()
    return {"blocks": blocks, "block_ln": block_ln, "tables": tables, "covered": covered}


# ---------------------------------------------------------------- 行
def kind_of(pr_id, category):
    if pr_id:
        c = pr_id[:1].upper()
        if c == "D":
            return "决定"
        if c == "L":
            return "待办"
        if c == "F":                    # 人物近况（writeback 的 person_facts）：别人的事，不是本人的决定也不是待办，类别写「承诺」也不能当待办（它的状态词是「近况」，不会是 open）
            return "其他"
    if any(k in category for k in DECISION_CATS):
        return "决定"
    if any(k in category for k in TODO_CATS):
        return "待办"
    return "其他"


def status_info(status):
    """状态文字 → (状态词, 是不是没办完, 提醒日)。状态词是第一个标点前的词：已定、未办、在等、已办、不做了。"""
    st = tidy(status)
    word = re.split(r"[，,；;：:、（(\s]", st, maxsplit=1)[0] if st else ""
    m = re.search(r"(\d{1,2}-\d{1,2})\s*提醒", st)
    return word, word in OPEN_WORDS, (m.group(1) if m else "")


def make_row(**kw):
    r = {"date": "", "time": "", "subject": "", "counterpart": "", "event": "", "category": "", "evidence": "", "status": "", "alias": "",
         "pr_id": "", "kind": "其他", "status_word": "", "open": False, "remind": "", "source": "old", "src_label": "", "page": "", "owner": "",
         "project": "", "thread": "", "archived": "", "pref": 5,
         "page_key": "", "ln": 0, "sec": 0, "section": "", "hits": None, "qlevel": 0, "doc": False, "sec_level": None, "scoped": False, "legacy": False, "via": ""}
    r.update(kw)
    r["tier"] = 0 if r["source"] in ("pr", "recent7", "unwritten") else 1
    return r


def table_rows(scan, page, owner, source_for, archived="", path=""):
    """一页的表格行 → 行 dict 列表。source_for(ours:bool, pr_id, legacy:bool) → (source, pref)。返回 (行, 没有日期而跳过的行数)。
    旧格式表（没有锚点、多了「知识意义」「下一步」这类列）：状态列用「知识意义」，有「下一步」就接在后面。"""
    rows, nodate = [], 0
    for tbl in scan["tables"]:
        cm = tbl["cm"] or dict(DEFAULT_CM)
        legacy = bool(tbl.get("legacy"))
        for _ln, cells in tbl["rows"]:
            cells = fit_cells(cells, cm)

            def g(k, _c=cells, _cm=cm):
                i = _cm.get(k)
                return _c[i] if i is not None and i < len(_c) else ""
            tcell = g("time")
            dm = DATE_RE.search(tcell)
            d = None
            if dm:
                try:
                    d = dt.date(int(dm.group(1)), int(dm.group(2)), int(dm.group(3)))
                except ValueError:
                    d = None
            if d is None:
                nodate += 1
                continue
            tm = TIME_RE.search(tcell[dm.end():]) or TIME_RE.search(g("clock") or "")
            pm = PR_RE.search(" ".join(cells))
            pr_id = pm.group(1) if pm else ""
            category = clean_cell(g("category"))
            status = clean_cell(g("status"))
            if not status and ("meaning" in cm or "next" in cm):
                meaning, nxt = clean_cell(g("meaning")), clean_cell(g("next"))
                status = meaning
                if nxt and nxt not in ("无", "—", "-", "暂无", meaning):
                    status = (meaning + "；" if meaning else "") + "下一步：" + nxt
            word, is_open, remind = status_info(status)
            source, pref = source_for(tbl["ours"], pr_id, legacy)
            subject = link_text(clean_cell(g("subject")))
            rows.append(make_row(date=d.isoformat(), time=f"{int(tm.group(1)):02d}:{tm.group(2)}" if tm else "", subject=subject,
                                 event=clean_cell(g("event")), category=category, evidence=clean_cell(g("evidence")), status=status,
                                 alias=clean_cell(g("alias")), pr_id=pr_id, kind=kind_of(pr_id, category), status_word=word, open=is_open,
                                 remind=remind, source=source, page=page, owner=owner or "", archived=archived, pref=pref,
                                 page_key=path or page, ln=_ln, sec=tbl.get("sec", 0), section=tbl.get("sec_title", ""), legacy=legacy))
    return rows, nodate


def decorate(r):
    """补 who（谁→谁）和 src_label（来源说明）。"""
    s, owner, cp = r["subject"], r["owner"], r["counterpart"]
    if cp:
        r["who"] = f"{s}→{cp}" if s else cp
    elif r["source"] == "pr" and owner:
        if s in ME or s.startswith("我"):
            r["who"] = f"我→{owner}"
        elif s and (owner.casefold() in s.casefold() or s.casefold() in owner.casefold()):
            r["who"] = f"{s}→我"
        else:
            r["who"] = s or "—"
    else:
        r["who"] = s or "—"
    ev = r["evidence"]
    arc = f"（归档 {r['archived']}）" if r["archived"] else ""
    if r["source"] == "pr":
        r["src_label"] = (ev or "无证据") + arc + (f" 〔记在别人的页：{r['via']}〕" if r["via"] else "")
    elif r["source"] == "recent7":
        r["src_label"] = (ev + " " if ev else "") + f"〔项目页 {r['page']}〕"
    elif r["source"] == "unwritten":
        r["src_label"] = r["unwritten_note"] + "；" + ev
    elif r["source"] == "decision":
        links = " ".join(re.findall(r"\[\[[^\]]*\]\]", ev))
        r["src_label"] = f"〔决策账本·别处整理〕{links}".strip() + arc
    elif r["source"] in ("legacy", "cand", "tl", "old"):
        links = " ".join(re.findall(r"\[\[[^\]]*\]\]", ev))
        r["src_label"] = f"〔{SRC_NAME[r['source']]}·{r['page']}〕{links}".strip() + arc
    elif not r["src_label"]:          # 自由格式的行、全库事件索引的行：建行的时候已经写好了出处
        r["src_label"] = f"〔{SRC_NAME.get(r['source'], r['source'])}·{r['page']}〕"
    return r


def row_label(r):
    cat = r["category"]
    if r["kind"] in ("决定", "待办"):
        redundant = {"决定": ("决策", "决定"), "待办": ("待办",)}[r["kind"]]
        return r["kind"] + (f"·{cat}" if cat and cat not in redundant else "")
    return cat or "其他"


LINK_TARGET_RE = re.compile(r"\]\([^)\s]*\)")


def haystack(r):
    h = r.get("_h")
    if h is None:
        parts = [r["event"], r["alias"], LINK_TARGET_RE.sub("]", r["evidence"]), r["subject"], r["counterpart"], r["thread"], r["owner"], r["status"]]    # 状态列也搜：里面常有细节（「已办：……微信转方仁泽 1000 元」）；证据里 markdown 链接的路径部分不搜（路径里的 xu 不是人名）
        h = r["_h"] = " ".join(parts).lower()
    return h


ASCII_TERM_RE = re.compile(r"[A-Za-z0-9 ._@\-]+")
_BOUND = {}


def term_in(low, t):
    """t（已小写）在 low（已小写）里吗。纯英文数字的名字（Xu、tom1）按词边界找，免得「xu」命中「xunlei」；含中文的名字照旧按子串。"""
    if t not in _BOUND:
        _BOUND[t] = re.compile(r"(?<![a-z0-9])" + re.escape(t) + r"(?![a-z0-9])") if ASCII_TERM_RE.fullmatch(t) else None
    pat = _BOUND[t]
    return (t in low) if pat is None else (t in low and pat.search(low) is not None)


def match_any(r, terms):
    h = haystack(r)
    return any(term_in(h, t.lower()) for t in terms)


def ghit(low, group, bound):
    """一组词里有没有哪个在 low 里。bound=True（人名那一组）：英文名按词边界；--q 的词一律按子串。"""
    return any(term_in(low, t) for t in group) if bound else any(t in low for t in group)


def match_all(r, terms):
    h = haystack(r)
    return all(t.lower() in h for t in terms)


# ---------------------------------------------------------------- 项目页的「最近 7 天」块
def infer_date(mm, dd, today):
    for y in (today.year, today.year - 1):
        try:
            d = dt.date(y, mm, dd)
        except ValueError:
            continue
        if d <= today + dt.timedelta(days=31):
            return d
    return None


def parse_recent7(lines, today, page, project, lns=None, path=""):
    rows = []
    for idx, raw in enumerate(lines):
        s = raw.strip()
        if not s.startswith("- "):
            continue
        s = s[2:].strip()
        pm = PR_RE.search(s)                 # 写回把 <!--pr:编号--> 放在行尾（括号后面）
        pr_id = pm.group(1) if pm else ""
        s = tidy(COMMENT_RE.sub("", s))
        date = time_s = ""
        m = re.match(r"(\d{1,2})-(\d{1,2})(?:\s+(\d{1,2}):(\d{2}))?\s+", s)
        if m:
            d = infer_date(int(m.group(1)), int(m.group(2)), today)
            if d:
                date = d.isoformat()
                time_s = f"{int(m.group(3)):02d}:{m.group(4)}" if m.group(3) else ""
            s = s[m.end():]
        m = re.match(r"([^\s：:（(]{1,8})[：:]\s*(.*)$", s)
        if not m:
            continue
        label, body = m.group(1), m.group(2)
        ev = ""
        m2 = re.search(r"[（(]\s*((?:\[\[[^\]]*\]\][^）)]*)+)\s*[）)]\s*$", body)
        if m2:
            ev = tidy(m2.group(1))
            body = body[:m2.start()]
        if not date:       # 待办行没有日期：取证据里 [[2026-10-16 个人记录]] 的日期
            dm = DATE_RE.search(ev)
            if dm:
                try:
                    date = dt.date(int(dm.group(1)), int(dm.group(2)), int(dm.group(3))).isoformat()
                except ValueError:
                    pass
        if not date:
            continue
        status = ""
        if label == "待办" or label == "提醒":
            m3 = re.search(r"[，,]\s*((?:未办|在等|已办|不做了)(?:[，,]\s*\d{1,2}-\d{1,2}\s*提醒)?)\s*$", body)
            if m3:
                status = m3.group(1)
                body = body[:m3.start()]
        elif label == "决定":
            status = "已定"
        kind = "决定" if label == "决定" else "待办" if label in ("待办", "提醒") else "其他"
        if pr_id[:1].upper() == "D":
            kind = "决定"
        elif pr_id[:1].upper() == "L":
            kind = "待办"
        word, is_open, remind = status_info(status)
        rows.append(make_row(date=date, time=time_s, subject="我" if kind == "决定" else "", event=tidy(body), category="" if kind != "其他" else label, evidence=ev, status=status,
                             pr_id=pr_id, kind=kind, status_word=word, open=is_open, remind=remind, source="recent7", page=page, project=project, pref=2,
                             page_key=path or page, ln=(lns[idx] if lns and idx < len(lns) else 0)))
    return rows


# ---------------------------------------------------------------- 外接盘：今天中午还没写回的
def unwritten_rows(today):
    """今天和昨天：发布了中午版、还没发布凌晨版的 05b 里 show==true 的决定（定了）和待办。盘不在 / 没有就是空，不报错。"""
    out, labels = [], []
    root = understand_root()
    if not os.path.isdir(root):
        return out, labels
    for k in (0, 1):
        day_d = today - dt.timedelta(days=k)
        day = day_d.isoformat()
        d = os.path.join(root, day)
        if not os.path.isfile(os.path.join(d, "07_published_noon.json")) or os.path.isfile(os.path.join(d, "07_published_night.json")):
            continue
        ed = load_json(os.path.join(d, "05b_综合.json"))
        if not isinstance(ed, dict) or (ed.get("_meta") or {}).get("mode") != "noon":
            continue
        labels.append(f"外接盘 {day} 的 05b（中午版，没写回）")
        note = ("今天上午的，还没写回" if k == 0 else "昨天中午版的，还没写回")
        titles = {t.get("id"): tidy(t.get("title")) for t in ed.get("threads") or [] if isinstance(t, dict)}

        def quote_ev(x, _day=day):
            q = tidy(x.get("quote"))
            q = (q[:20] + "……") if len(q) > 20 else q
            return f"[[{_day} 个人记录]]" + (f" {tidy(x.get('time'))}" if tidy(x.get("time")) else "") + (f"「{q}」" if q else " 无原话")
        for x in ed.get("decisions") or []:
            if not isinstance(x, dict) or not x.get("show") or tidy(x.get("status")) != "定了" or not tidy(x.get("text")):
                continue
            tm = TIME_RE.search(str(x.get("time") or ""))
            out.append(make_row(date=day, time=f"{int(tm.group(1)):02d}:{tm.group(2)}" if tm else "", subject="我", counterpart=tidy(x.get("with")), event=tidy(x["text"]),
                                category="决策", evidence=quote_ev(x), status="已定", kind="决定", status_word="已定", source="unwritten", pref=3,
                                thread=titles.get(x.get("thread"), ""), unwritten_note=note))
        for x in ed.get("todos") or []:
            if not isinstance(x, dict) or not x.get("show") or not tidy(x.get("text")):
                continue
            tm = TIME_RE.search(str(x.get("time") or ""))
            who = tidy(x.get("who")) or "本人"
            st = tidy(x.get("status")) or "未办"
            when = tidy(x.get("when"))
            word, is_open, remind = status_info(st)
            out.append(make_row(date=day, time=f"{int(tm.group(1)):02d}:{tm.group(2)}" if tm else "", subject="我" if who in ME else who,
                                counterpart="" if who in ME else "我", event=tidy(x["text"]) + (f"（{when}）" if when else ""), category=tidy(x.get("kind")) or "待办",
                                evidence=quote_ev(x), status=st, kind="待办", status_word=word, open=is_open, remind=remind, source="unwritten", pref=3,
                                thread=titles.get(x.get("thread"), ""), unwritten_note=note))
    return out, labels


# ---------------------------------------------------------------- 项目清单、人物索引
def norm_projects(data):
    if isinstance(data, dict):
        for k in ("projects", "项目", "items"):
            if k in data:
                data = data[k]
                break
    if isinstance(data, dict):
        data = [dict(v, key=v.get("key", k)) for k, v in data.items() if isinstance(v, dict) and v.get("page")]
    out = []
    if isinstance(data, list):
        for v in data:
            if isinstance(v, dict) and (v.get("page") or v.get("title") or v.get("key")):
                row = {"key": tidy(v.get("key") or v.get("title")), "title": tidy(v.get("title") or v.get("key")), "page": tidy(v.get("page")), "about": tidy(v.get("about"))}
                if isinstance(v.get("words"), list):                 # 研判认项目用的补充关键词（可选）
                    row["words"] = [tidy(w) for w in v["words"] if isinstance(w, str) and tidy(w)]
                out.append(row)
    return out


def load_projects(ctx):
    data = load_json(map_path())
    projs = norm_projects(data) if data is not None else []
    if projs:
        return projs
    ctx["map_note"] = "项目清单（paths.projects_file）" + ("读不出项目" if (data is not None or os.path.exists(map_path())) else "还不在") + "，没有项目"
    return [dict(p) for p in SAMPLE_PROJECTS]


def page_stem(path):
    return nfc(os.path.splitext(os.path.basename(path))[0])


def find_project(ctx, name):
    """--project 的值 → (项目 dict | None, 候选页名列表)。key / title / 页名精确等于优先；再是包含；都不行就到 wiki/projects 下按名字找带最近 7 天块的页。"""
    projs = ctx["projects"]
    exact = [p for p in projs if any(same(name, x) for x in (p["key"], p["title"], page_stem(p["page"])) if x)]
    if len(exact) == 1:
        return exact[0], []
    part = exact or [p for p in projs if any(name.casefold() in x.casefold() for x in (p["key"], p["title"], page_stem(p["page"])) if x)]
    if len(part) == 1:
        return part[0], []
    if len(part) > 1:
        return None, [p["title"] for p in part]
    found = []
    base = os.path.join(vault(), "wiki", "projects")
    for dp, _dn, fns in os.walk(base):
        for fn in fns:
            if fn.endswith(".md") and (name.casefold() in fn.casefold() or name.casefold() in os.path.basename(dp).casefold()):
                p = os.path.join(dp, fn)
                t = read_text(p)
                if t and "personal-record:recent7:start" in t:
                    found.append(p)
    if len(found) == 1:
        rel = os.path.relpath(found[0], vault()).replace(os.sep, "/")
        return {"key": name, "title": page_stem(found[0]), "page": rel, "about": ""}, []
    cands = [page_stem(p) for p in found] or sorted({x for p in projs for x in (p["title"],)})
    return None, cands


def build_people_index():
    """wiki/people 下的页 → {人名(页名去掉后缀): {kind: [路径]}}。kind：main 主页、ledger 微信事件账本、cand 候选、tl 时间线、other 别的。"""
    idx = {}
    d = people_dir()
    try:
        names = sorted(os.listdir(d))
    except OSError:
        return idx
    for fn in names:
        if not fn.endswith(".md") or fn.startswith("_"):
            continue
        stem = nfc(fn[:-3])
        fam, kind = stem.strip(), "other"
        for suf, k in PEOPLE_SUFFIXES:
            if stem.endswith(suf):
                fam, kind = stem[:-len(suf)].strip(), k
                break
        if fam == DECISION_PAGE or fam == "":
            continue
        idx.setdefault(fam, {}).setdefault(kind, []).append(os.path.join(d, fn))
    return idx


def fam_of_wiki_path(p):
    stem = nfc(page_stem(p))
    for suf, _ in PEOPLE_SUFFIXES:
        if stem.endswith(suf):
            return stem[:-len(suf)].strip()
    return stem.strip()


# ---------------------------------------------------------------- 认人：名字目录
def nkey(s):
    """名字比较用的键：统一成 NFC、小写，去掉空白和标点（「蒋鹏」认得页名「蒋鹏～」；「Mike-外贸」和「Andrew」不同键，但页名第一段「Andrew」同键）。"""
    return NAME_STRIP_RE.sub("", nfc(s)).casefold()


def fam_keys(fam):
    out = []
    for n in (fam, first_segment(fam)):
        k = nkey(n)
        if k and k not in out:
            out.append(k)
    return out


def strip_people_suffix(t):
    t = nfc(t).strip()
    for suf, _ in PEOPLE_SUFFIXES:
        if t.endswith(suf):
            return t[:-len(suf)].strip()
    return t


def parse_frontmatter(lines):
    """--- 开头的页头 → (字典, 正文从第几行（0 起）开始)。只认 key: value、key: [a, b]、以及 key: 下面的「- 项」列表；没有页头返回 ({}, 0)。"""
    if not lines or lines[0].strip() != "---":
        return {}, 0
    fm, key = {}, None
    for i in range(1, min(len(lines), 300)):
        raw = lines[i].rstrip()
        if raw.strip() == "---":
            return fm, i + 1
        m = re.match(r"^([A-Za-z_][\w\-]*)\s*:\s*(.*)$", raw)
        if m:
            key, v = m.group(1), m.group(2).strip()
            if v.startswith("[") and v.endswith("]"):
                fm[key] = [x.strip().strip("\"'") for x in v[1:-1].split(",") if x.strip()]
            elif v == "":
                fm[key] = []
            else:
                fm[key] = v.strip("\"'")
        elif key and re.match(r"^\s+-\s+", raw):
            if not isinstance(fm.get(key), list):
                fm[key] = []
            fm[key].append(re.sub(r"^\s+-\s+", "", raw).strip().strip("\"'"))
    return {}, 0                            # 页头没闭合：当没有


def read_fm(ctx, path):
    """页头（只读文件开头 6KB）。缓存在 ctx 里。"""
    c = ctx["fm_cache"]
    if path not in c:
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                head = f.read(6000)
        except OSError:
            head = ""
        c[path] = parse_frontmatter(head.split("\n"))[0]
    return c[path]


def load_wx_names():
    """微信人名对照（微信 id → {name, remark, nick, type}）。在外接盘上（和写回同一份）；没插、没有就是空。"""
    for p in (os.environ.get("QUERY_WECHAT_NAMES"), os.environ.get("SKEL_WB_WECHAT_NAMES"),
              os.path.join(tl_root(), "人名对照.json"), os.path.join(os.path.dirname(tl_root()), "微信", "人名对照.json")):
        if not p:
            continue
        d = load_json(p)
        if isinstance(d, dict) and d:
            return d
    return {}


def edit_distance(a, b, cap=3):
    if abs(len(a) - len(b)) > cap:
        return cap + 1
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def name_similarity(a, b, relaxed=False):
    """两个名字像不像（但不是同一个名字）→ 越小越像的 (编辑距离, -共有字数)；不像返回 None。
    中文名：同姓（头一个字相同，阿/小/老/大 这类称呼字不算）且差一个字；或差两个字但除了姓还共有一个字；或三个字以上只差一个字。
    relaxed=True（两个名字都有人物卡，比如方来和方仁泽）：同姓、最多差两个字就算。英文名：差不超过一个字符，或相似度 ≥ 0.85。"""
    ka, kb = nkey(a), nkey(b)
    if not ka or not kb or ka == kb:
        return None
    if CJK_NAME_RE.fullmatch(ka) and CJK_NAME_RE.fullmatch(kb) and 2 <= len(ka) <= 5 and 2 <= len(kb) <= 5:
        ed = edit_distance(ka, kb, 2)
        if ed > 2:
            return None
        shared = len(set(ka[1:]) & set(kb[1:]))
        if ka[0] == kb[0] and ka[0] not in PARTICLES and (ed == 1 or shared >= 1 or relaxed):
            return (ed, -shared)
        if ed == 1 and min(len(ka), len(kb)) >= 3:
            return (ed, -len(set(ka) & set(kb)))
        return None
    if min(len(ka), len(kb)) >= 4 and not CJK_NAME_RE.search(ka + kb):
        if edit_distance(ka, kb, 1) <= 1:
            return (1, 0)
        if difflib.SequenceMatcher(None, ka, kb).ratio() >= 0.85:
            return (2, 0)
    return None


def build_graph(ctx):
    """名字目录：哪些名字指向哪些页族。来源：页名（整个、第一段、去标点）、页头 title / aliases、人物卡、微信人名对照（微信 id 的页 ↔ 备注名、昵称）。
    {key_fams: {名字键: {页族}}, seg_fams: {第一段键: {页族}}, wx: [{wxid, names, keys}], pool: {名字键: 显示名}}"""
    idx = ctx["index"]
    g = {"key_fams": {}, "seg_fams": {}, "mid_fams": {}, "wx": [], "pool": {}}

    def add(key, fam):
        if key:
            g["key_fams"].setdefault(key, set()).add(fam)

    def pool(name, label=None):
        k = nkey(name)
        if k and not WXID_RE.match(name.strip()) and k not in g["pool"]:
            g["pool"][k] = label or name.strip()
    for fam, ent in idx.items():
        for k in fam_keys(fam):
            add(k, fam)
        g["seg_fams"].setdefault(nkey(first_segment(fam)), set()).add(fam)
        for seg in re.split(r"[-－—（(]", nfc(fam))[1:]:             # 「某大学-谢昕哲-x材料分析项目」：中间的人名也是一把钥匙（只在别的办法都没认出来时才用）
            mk = nkey(seg)
            if len(mk) >= 2:
                g["mid_fams"].setdefault(mk, set()).add(fam)
        pool(first_segment(fam))
        for kind in ("main", "other", "ledger", "cand"):
            for path in ent.get(kind, [])[:1]:
                fm = read_fm(ctx, path)
                names = [strip_people_suffix(fm.get("title") or "")] + list(fm.get("aliases") or []) if isinstance(fm.get("aliases"), list) else [strip_people_suffix(fm.get("title") or "")]
                for n in names:
                    if n:
                        add(nkey(n), fam)
                        add(nkey(first_segment(n)), fam)
    g["card_keys"] = set()
    for c in ctx["cards"]:
        for n in [c.get("name", "")] + list(c.get("aliases") or []):
            if n:
                pool(str(n))
                g["card_keys"].add(nkey(str(n)))
    for wxid, e in (ctx.get("wx_raw") or {}).items():
        if not isinstance(e, dict) or e.get("type") == "group":
            continue
        names = [str(e.get(k) or "").strip() for k in ("name", "remark", "nick")]
        names = [n for n in dict.fromkeys(names) if n]
        keys = set()
        for n in names:
            for part in (n, first_segment(n)):
                k = nkey(part)
                if len(k) >= 2:
                    keys.add(k)
        keys.add(nkey(wxid))
        g["wx"].append({"wxid": wxid, "names": names, "keys": keys})
        for n in names:
            pool(first_segment(n))
    return g


def readable_fam(ctx, f):
    ent = ctx["index"].get(f) or {}
    return any(ent.get(k) for k in ("main", "other", "ledger", "cand", "tl"))


def reg_fams(ctx, reg, p):
    """名册里这个人的页族：wiki_main 和 merged_stems 的页名，对到人物页目录里真有的页族（页名里的手机号遮罩后再比；读得到的才算）。"""
    by = ctx.get("_reg_by_stem")
    if by is None:
        by = ctx["_reg_by_stem"] = {}
        mod = registry_mod()
        for fam in ctx["index"]:
            for k in {mod.stem_key(fam), mod.stem_key(mod.page_base(nfc(fam)))}:
                by.setdefault(k, set()).add(fam)
    fams = set()
    for st in reg.stems(p):
        fams |= by.get(st, set())
    return {f for f in fams if readable_fam(ctx, f)}


def registry_hints(ctx, res, name, reg, m, sugg_exclude=()):
    """名册没认出（或对到多个人）时：补上相近的名字建议；对到多个人要说明白。"""
    if m["status"] == "ambiguous":
        who = "、".join(f"{reg.get(i)['name']}（{i}）" for i in m["ids"])
        ctx.setdefault("reg_notes", []).append(f"人物名册里「{name}」对到多个人：{who}，不猜，按页名规矩查")
    sugg = reg.suggest(name, n=3, exclude=sugg_exclude)
    known_sim = {nkey(x) for x in res["similar"]}
    for sg in sugg:
        if nkey(sg["name"]) not in known_sim:
            res["similar"].append(sg["name"])
            known_sim.add(nkey(sg["name"]))
    res["similar"] = res["similar"][:4]
    if not res["known"] and sugg:
        labels = [f"{sg['name']}（名册 {sg['id']}）" for sg in sugg]
        keys = [sg["name"] for sg in sugg]
        ctx["candidates"] = labels + [c for c in ctx["candidates"] if c not in labels]
        ctx["candidate_keys"] = keys + [k for k in ctx["candidate_keys"] if k not in keys]


def resolve_by_registry(ctx, name, reg, m):
    """名册认出了这个人：用名册给的所有名字去搜、用 wiki_main + merged_stems 的页去读。→ 和 resolve_person_pages 同样形状的字典，多一个 registry 键。
    名册给不出读得到的页（没有页、或页在别的机器上）时，用正名按原来的页名规矩再找一遍页。"""
    p = m["person"]
    canon = nfc(p["name"])
    leg = resolve_person_pages(ctx, canon)               # 正名按原规矩走一遍：相近的名字从这里来；名册没有页时也靠它找页
    fams = reg_fams(ctx, reg, p)
    from_registry = bool(fams)
    if not fams:
        fams = set(leg["families"])
    mod = registry_mod()
    mine = reg.strong_keys(p)
    # 页名的第一段只在它本来就是这个人的名字/微信 id 时才当搜索词（wxid_xxx 页里的链接要搜得到；「某大学-谢昕哲-…」的「哈工大」不算）
    terms = [name] + reg.terms(p) + [first_segment(f) for f in sorted(fams) if mod.norm(first_segment(f)) in mine]
    terms = list(dict.fromkeys(t.strip() for t in terms if len(nkey(t)) >= 2 and t.strip() not in ME))
    near = []
    for f, ent in ctx["index"].items():
        if f not in fams and len(canon) >= 2 and canon.casefold() in f.casefold() and (ent.get("main") or ent.get("ledger") or ent.get("other")):
            near.append(page_stem((ent.get("main") or ent.get("other") or ent.get("ledger"))[0]))
    own = {nkey(t) for t in reg.all_names(p)}
    similar = [x for x in leg["similar"] if nkey(x) not in own and reg.find(x)["person"] is not p]
    res = {"families": sorted(fams), "terms": terms, "card": None, "wx": [], "near": sorted(near)[:5], "similar": similar, "known": True,
           "registry": {"id": p["id"], "name": p["name"], "status": p.get("status", ""), "via": m["via"], "token": m["token"], "segment": m["segment"],
                        "relation": p.get("relation", ""), "wiki_main": p.get("wiki_main"), "pages_from_registry": from_registry}}
    registry_hints(ctx, res, canon, reg, {"status": "ok"}, sugg_exclude=(p["id"],))
    return res


def resolve_person(ctx, name):
    """认人：先查人物名册（有就用名册给的名字和页），名册没有这个人、或没有名册，才走原来的页名规矩（resolve_person_pages）。"""
    name = nfc(name)
    reg = ctx.get("reg")
    m = {"status": "none"}
    if reg:
        m = reg.find(name)
        if m["status"] == "ok":
            return resolve_by_registry(ctx, name, reg, m)
    res = resolve_person_pages(ctx, name)
    if reg:
        registry_hints(ctx, res, name, reg, m)
    return res


def resolve_person_pages(ctx, name):
    """人名 → {families, terms, card, wx, near, similar, known}。永远返回一个字典：known 为 False 表示页、人物卡、微信对照里都没这个人
    （这时仍可能在日页、别人的账本里被提到，由调用方查了再决定要不要退出码 3）。ctx['candidates'] 里是最接近的页名。"""
    index = ctx["index"]
    G = ctx["graph"]
    name = nfc(name)
    key = nkey(name)
    card = None
    for c in ctx["cards"]:
        toks = [c.get("name", "")] + list(c.get("aliases") or []) + list(c.get("wechat") or [])
        if any(nkey(str(n)) == key for n in toks if n):
            card = c
            break
    fams = set(G["key_fams"].get(key, ()))
    wx_hits = [e for e in G["wx"] if key in e["keys"]]
    for e in wx_hits:
        for k in e["keys"]:
            fams |= G["key_fams"].get(k, set())
    terms = [name]
    if card:
        toks = [str(card.get("name") or "")] + [str(x) for x in card.get("wechat") or []]
        terms += [str(card.get("name") or "")] + [str(x) for x in card.get("aliases") or []] + [str(x) for x in card.get("wechat") or []]
        for n in toks:
            fams |= G["key_fams"].get(nkey(n), set())
        for w in card.get("wiki") or []:
            f = fam_of_wiki_path(str(w))
            if f in index:
                fams.add(f)
    for e in wx_hits:
        terms += e["names"] + [first_segment(n) for n in e["names"]]
    if not fams and not card and not wx_hits:
        fams |= G["mid_fams"].get(key, set())
    for f in list(fams):                                # 同一个第一段的页族是同一个人：「魏坚」的账本页和「魏坚（138****0000，生物算法）」的主页
        fams |= G["seg_fams"].get(nkey(first_segment(f)), set())
    fams = {f for f in fams if readable_fam(ctx, f)}
    terms += [first_segment(f) for f in fams]
    terms = list(dict.fromkeys(t.strip() for t in terms if len(nkey(t)) >= 2 and t.strip() not in ME))
    own_keys = {nkey(t) for t in terms} | {nkey(f) for f in fams}
    near = []
    for f, ent in index.items():
        if f not in fams and len(name) >= 2 and name.casefold() in f.casefold() and (ent.get("main") or ent.get("ledger") or ent.get("other")):
            near.append(page_stem((ent.get("main") or ent.get("other") or ent.get("ledger"))[0]))
    similar = []
    scored = []
    for k, disp in G["pool"].items():
        if k in own_keys:
            continue
        sc = name_similarity(name, disp, relaxed=(k in G["card_keys"] and (card is not None or key in G["card_keys"])))
        if sc is not None:
            scored.append(((0 if k in G["card_keys"] else 1,) + sc, disp))       # 有人物卡的人排前面
    scored.sort()
    for _sc, disp in scored:
        if disp not in similar:
            similar.append(disp)
    known = bool(fams or card or wx_hits)
    res = {"families": sorted(fams), "terms": terms, "card": card, "wx": wx_hits, "near": sorted(near)[:5], "similar": similar[:3], "known": known}
    if not known:
        pool_pages = {}
        for f, ent in index.items():
            if readable_fam(ctx, f):
                pool_pages[f] = page_stem((ent.get("main") or ent.get("other") or ent.get("ledger") or ent.get("cand") or ent.get("tl"))[0])
        for c in ctx["cards"]:
            for n in [c.get("name", "")] + list(c.get("aliases") or []):
                if n:
                    pool_pages.setdefault(str(n), f"{n}（人物卡「{c.get('name')}」）")
        keys = closest(name, pool_pages, similar_first=[x for _sc, x in scored])
        ctx["candidates"] = [pool_pages[k] for k in keys]
        ctx["candidate_keys"] = keys
    return res


def closest(name, pool, n=8, similar_first=()):
    """pool 的 key 里和 name 最接近的几个：名字包含关系优先，其次是 name_similarity 认为相像的（同姓差一两个字、英文差一个字符）。不再按字符相似度凑数——
    「阿梅」和「阿福」只共有一个称呼字，不算相近。"""
    nk = nkey(name)
    contain = []
    for key in pool:
        kk = nkey(key)
        if nk and kk and len(nk) >= 2 and (nk in kk or (len(kk) >= 2 and kk in nk)):
            contain.append((abs(len(kk) - len(nk)), key))
    contain.sort()
    out = [k for _, k in contain]
    sim_keys = {nkey(first_segment(x)) for x in similar_first}
    for key in pool:
        if key not in out and (nkey(first_segment(key)) in sim_keys or nkey(key) in sim_keys):
            out.append(key)
    return out[:n]


# ---------------------------------------------------------------- 自由格式页（日页、事件单、项目页、候选页、叙述段）
def rel_of(path):
    return os.path.relpath(path, vault()).replace(os.sep, "/")


def lead_date(c, today):
    """清过的一行（或标题）开头的日期和时刻 → (ISO 日期或空, HH:MM 或空)。日期不带年的取今天往前最近的那一年；只有 HH:MM 开头的行返回 ("", 时刻)。"""
    m = LEAD_DATE_RE.match(c)
    if m:
        d = None
        try:
            if m.group(1):
                if 2000 <= int(m.group(1)) <= 2100:
                    d = dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            else:
                d = infer_date(int(m.group(4)), int(m.group(5)), today)
        except ValueError:
            d = None
        if d:
            return d.isoformat(), (f"{int(m.group(6)):02d}:{m.group(7)}" if m.group(6) else "")
    m = LEAD_TIME_RE.match(c)
    if m and int(m.group(1)) < 24 and int(m.group(2)) < 60:
        return "", f"{int(m.group(1)):02d}:{m.group(2)}"
    return "", ""


def iso_in(text):
    """一段文字里第一个完整日期 → ISO；没有返回空。"""
    m = ANY_DATE_RE.search(str(text or ""))
    if not m:
        return ""
    try:
        return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
    except ValueError:
        return ""


def heading_date(title, today):
    """标题开头的日期（「2026-04-13 建立联系」「10-19 08:07 …」）→ 这一节和它下面各级小节的日期；标题中间夹着的日期（「……（2026-10-18 05:27）」）只算这一节自己的。
    返回 (继承给小节的日期, 只给本节的日期)。"""
    d, _t = lead_date(title, today)
    return d, (d or iso_in(title))


def clean_md(s):
    """一行 markdown → 干净的文字：去注释、列表符号、引用符、复选框、加粗。"""
    s = COMMENT_RE.sub("", s)
    s = re.sub(r"^\s*(?:(?:[-*+]|\d+[.)])\s+|>\s*)+", "", s)
    s = re.sub(r"^\[[ xX]\]\s*", "", s)
    s = s.replace("**", "").replace("__", "")
    return tidy(s)


def strip_lead(c):
    """去掉行首已经单列出来的日期、时刻（和后面的分隔符）。"""
    m = LEAD_DATE_RE.match(c)
    if m:
        c = c[m.end():]
    else:
        m = LEAD_TIME_RE.match(c)
        if m:
            c = c[m.end():]
            c = re.sub(r"^\s*[-–—~～]\s*\d{1,2}:\d{2}", "", c)
    return c.lstrip(" ：:｜,，-–—").strip()


def parse_doc(text, today, covered=()):
    """自由格式页 → {fm, sections}。section：{id, ln, level, title, path, date, own_date, lines: [{ln, text, date, time, own}]}。
    跳过：页头、代码块、空行、注释、分隔线、covered 里的行（整块和已认出的账本表）。标题里的日期（或上级标题的日期）是这一节的日期；
    行首的日期是这一行自己的（own），缩进的下一层行继承上一条带日期行的日期；表格行拼成「格 ｜ 格」。"""
    lines = text.split("\n")
    fm, start = parse_frontmatter(lines)
    secs = [{"id": 0, "ln": start + 1, "level": 0, "title": "", "path": [], "date": "", "own_date": False, "inherit": "", "lines": []}]
    stack = []
    fence = False
    prev = None
    for i in range(start, len(lines)):
        ln = i + 1
        raw = lines[i]
        st = raw.strip()
        if ln in covered:
            prev = None
            continue
        if st.startswith("```") or st.startswith("~~~"):
            fence = not fence
            continue
        if fence:
            continue
        if not st:
            prev = None
            continue
        if COMMENT_ONLY_RE.match(st) or st in ("---", "***", "___"):
            continue
        hm = HEADING_LINE_RE.match(st)
        if hm:
            level = len(hm.group(1))
            title = clean_md(hm.group(2))
            while stack and stack[-1]["level"] >= level:
                stack.pop()
            d, d_self = heading_date(title, today)
            parent = stack[-1]["inherit"] if stack else ""
            sec = {"id": len(secs), "ln": ln, "level": level, "title": title, "path": [x["title"] for x in stack] + [title],
                   "date": d_self or parent, "own_date": bool(d_self), "inherit": d or parent, "lines": []}
            secs.append(sec)
            stack.append(sec)
            prev = None
            continue
        if st.startswith("|"):
            cells = split_row(st)
            if is_sep(cells):
                continue
            body = " ｜ ".join(c.strip() for c in cells if c.strip())
        else:
            body = st
        c = clean_md(body)
        if not c:
            continue
        indent = len(raw) - len(raw.lstrip())
        d, t = lead_date(c, today)
        own = bool(d)
        if own:
            prev = (indent, d)
        elif prev and indent > prev[0]:
            d = prev[1]
        secs[-1]["lines"].append({"ln": ln, "text": c, "date": d, "time": t, "own": own})
    return {"fm": fm, "sections": secs}


def get_doc(ctx, path):
    c = ctx["doc_cache"]
    if path not in c:
        text = read_text(path)
        if text is None or len(text) > DOC_MAX_BYTES:
            c[path] = None
        else:
            sc = scan_file(ctx, path, loose=True)
            c[path] = parse_doc(text, ctx["today"], sc["covered"] if sc else ())
    return c[path]


_PAGE_STATE = {}


def page_lifecycle(rel):
    """机器字段侧文件 .vault-meta/page-state.json（scripts/page_state.py 写，本机派生、不进 git）里这一页的 lifecycle 段，读不到就是 {}。
    2026-10-22 起候选页的 last_evidence_at 只在这里，页头里没有了（记忆层改造第 4 步把机器字段搬出 frontmatter）。"""
    root = vault()
    if root not in _PAGE_STATE:
        try:
            with open(os.path.join(root, ".vault-meta", "page-state.json"), encoding="utf-8") as f:
                pages = json.load(f).get("pages")
        except (OSError, ValueError, AttributeError):
            pages = None
        _PAGE_STATE[root] = pages if isinstance(pages, dict) else {}
    ent = _PAGE_STATE[root].get(unicodedata.normalize("NFC", rel))
    lc = ent.get("lifecycle") if isinstance(ent, dict) else None
    return lc if isinstance(lc, dict) else {}


def page_date(rel, fm, zone, today=None):
    """一页「大概是哪天的」：日页看文件名；事件单、项目页、问题页、候选页取页头的 updated / date，加上 last_evidence_at
    （侧文件 page-state.json 里的，旧页页头里留着的也认；都没有才用文件名里的日期，
    文件名里的日期常是活动日而不是写的日子，比今天晚的当作没有）；人物页的叙述段（page、narr）不给页日期——页头 updated 常被机器维护刷新，
    当作发生日期会让旧事看起来像新的。"""
    base = os.path.basename(rel)
    if zone in ("daily", "nightly"):
        return iso_in(base)
    if zone in ("page", "narr", "tl"):
        return ""
    best = ""
    for v in (fm.get("updated"), fm.get("date"), fm.get("last_evidence_at"), page_lifecycle(rel).get("last_evidence_at")):
        best = max(best, iso_in(v))
    if not best:
        best = iso_in(base)
        m = re.match(r"(\d{4})(\d{2})(\d{2})-\d{3}", base) if zone == "ticket" else None
        if m:
            try:
                best = max(best, dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat())
            except ValueError:
                pass
    if today is not None and best > today.isoformat():
        return ""
    return best


SENS_RES = [
    (re.compile(r"(?<![A-Za-z0-9_])(?:sk-[A-Za-z0-9_\-]{16,}|(?:ghp|gho|ghs|ghu)_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|xox[abp]-[A-Za-z0-9\-]{10,}|AKIA[0-9A-Z]{16})"), "（密钥已隐去）"),
    (re.compile(r"((?:密钥|密码|口令|验证码|secret|api[_ -]?key|password|passwd|token)\s*[:：=]\s*[\"'`]?)[^\s\"'`，,；;。）)]{6,}", re.I), r"\1（已隐去）"),
    (re.compile(r"(?<!\d)\d{6}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?!\d)"), "（身份证号已隐去）"),
]


def mask_sensitive(s):
    """自由格式页里的行原样摘出来之前，把密钥、密码、身份证号遮掉（手机号、邮箱不遮，本人 2026-10-21；账本表里的行写入时已经扫过，自由格式页没有）。"""
    for pat, rep in SENS_RES:
        s = pat.sub(rep, s)
    return s


def snippet(text, terms, maxlen=SNIP_LEN):
    """一行摘要：短的原样；长的按句子切，取含关键词的那句；一句还太长就围着关键词截一段（两头用「……」标出）。密钥、口令、身份证号这类先遮掉。"""
    s = tidy(mask_sensitive(str(text or "")))
    if len(s) <= maxlen:
        return s
    low = [t.lower() for t in terms if t]
    parts = [p.strip() for p in re.split(r"(?<=[。！？!?；;])", s) if p.strip()]
    pick = next((p for p in parts if any(t in p.lower() for t in low)), parts[0] if parts else s)
    if len(pick) <= maxlen:
        return pick
    pl = pick.lower()
    pos = [pl.find(t) for t in low if t in pl]
    i = min(pos) if pos else 0
    a = max(0, i - 50)
    b = min(len(pick), a + maxlen)
    return ("……" if a else "") + pick[a:b] + ("……" if b < len(pick) else "")


def kind_from_text(c):
    if KIND_DECIDE_RE.match(c):
        return "决定"
    if KIND_TODO_RE.match(c):
        return "待办"
    return "其他"


ZONE_SRC = {"daily": ("daily", 4), "nightly": ("nightly", 4), "ticket": ("ticket", 4), "proj": ("proj", 5), "question": ("question", 5), "misc": ("misc", 5),
            "wide": ("wide", 6), "cand": ("cand", 6), "narr": ("narr", 5), "page": ("page", 5), "tl": ("tl", 7)}


def doc_rows(ctx, path, zone, owner="", scoped=False):
    """一张自由格式页 → 行列表（每节最多一行）。
    scoped=True：这页本来就是被查的人 / 项目自己的页（人物页的叙述段、候选页、项目的工作区页），人名那一组词不用在文字里找；
        没有别的词要找时（--person 单查），每个带日期的节（标题带日期，或节里行首带日期的行）各列一行。
    scoped=False：日页、事件单、项目页这类别人的页，只列词命中的节：先看词是否在同一行（0）、相邻几行（1）、同一节（2）；
        全不满足但命中了一部分词，也列出来（sec_level 为 None），让整页层面再判断（3）。"""
    groups, sg = ctx["groups"], ctx["sg"]
    n = len(groups)
    active = [i for i in range(n) if not (scoped and i == sg)]
    plain = not active
    if plain and not (scoped and ctx["scoped_mode"]):
        return []
    text = read_text(path)
    if text is None or len(text) > DOC_MAX_BYTES:
        return []
    if active:
        low = text.lower()
        if not all(ghit(low, groups[i], i == sg) for i in active):
            return []
    doc = get_doc(ctx, path)
    if not doc:
        return []
    rel = rel_of(path)
    stem = page_stem(path)
    pdate = page_date(rel, doc["fm"], zone, ctx["today"])
    src, pref = ZONE_SRC[zone]
    flat = [t for g in groups for t in g]
    need = set(active)
    rows = []
    for sec in doc["sections"]:
        head = []
        if sec["title"]:
            head = [{"ln": sec["ln"], "text": sec["title"], "date": sec["date"] if sec["own_date"] else "", "time": "", "own": sec["own_date"], "head": True}]
        items = head + sec["lines"]
        if not items:
            continue
        label = sec["title"][:40]
        if plain:
            if sec["own_date"] and sec["title"]:
                if not sec["lines"]:
                    continue                      # 只有标题、正文在已读的表格里（旧账本的「## 2026-08-18 增量事件账本」）：表格行已经列了
                first = sec["lines"][0]
                ev = sec["title"] + "：" + strip_lead(first["text"])
                rows.append(_doc_row(ctx, path, stem, src, pref, owner, sec, label, snippet(strip_lead(ev), flat), sec["date"], first["time"], sec["ln"], set(), None, scoped,
                                     kind_from_text(first["text"])))
            else:
                for it in sec["lines"]:
                    if it["own"] and it["date"]:
                        rows.append(_doc_row(ctx, path, stem, src, pref, owner, sec, label, snippet(strip_lead(it["text"]), flat), it["date"], it["time"], it["ln"], set(), None, scoped,
                                             kind_from_text(strip_lead(it["text"]))))
            continue
        lh = []
        for it in items:
            tl = it["text"].lower()
            h = {i for i in active if ghit(tl, groups[i], i == sg)}
            if h:
                lh.append((it, h))
        if not lh:
            continue
        cover = set().union(*(h for _it, h in lh))
        level, chosen = None, []
        if len(need) == 1:
            level, chosen = 0, [it for it, _h in lh][:3]
        else:
            for it, h in lh:
                if h >= need:
                    level, chosen = 0, [it]
                    break
            if level is None:
                for j, (it, _h) in enumerate(lh):
                    cov, mem = set(), []
                    for it2, h2 in lh[j:]:
                        if it2["ln"] - it["ln"] > ADJ_LINES:
                            break
                        cov |= h2
                        mem.append(it2)
                    if cov >= need:
                        level, chosen = 1, mem
                        break
            if level is None and cover >= need:
                level = 2
                for i in sorted(need):
                    for it, h in lh:
                        if i in h:
                            if it not in chosen:
                                chosen.append(it)
                            break
            if level is None:
                chosen = [it for it, _h in lh][:2]
        if chosen and all(c.get("head") for c in chosen) and sec["lines"]:
            chosen = chosen + [sec["lines"][0]]
        texts = []
        for it in chosen:
            tx = strip_lead(it["text"]) if (it.get("own") or LEAD_TIME_RE.match(it["text"])) else it["text"]
            tx = snippet(tx, flat)
            if tx and tx not in texts:
                texts.append(tx)
        first_dated = next((it for it in chosen if it.get("date")), None)
        date = (first_dated["date"] if first_dated else "") or sec["date"] or pdate
        tm = next((it["time"] for it in chosen if it.get("time")), "")
        hits = set(cover) | ({sg} if (scoped and sg is not None) else set())
        first_body = next((it for it in chosen if not it.get("head")), chosen[0])
        rows.append(_doc_row(ctx, path, stem, src, pref, owner, sec, label, " ／ ".join(texts), date, tm, chosen[0]["ln"], hits, level, scoped,
                             kind_from_text(strip_lead(first_body["text"]))))
    return rows


def _doc_row(ctx, path, stem, src, pref, owner, sec, label, event, date, tm, ln, hits, level, scoped, kind):
    sect = f" §{label}" if label else ""
    st = ""
    if src in ("ticket", "proj", "question", "wide"):             # 事件单、项目页页头的 status（resolved、completed、active……）放进状态列
        v = (get_doc(ctx, path) or {}).get("fm", {}).get("status")
        st = f"页状态：{v}" if isinstance(v, str) and v else ""
    return make_row(date=date, time=tm, event=event, category=SRC_NAME[src], source=src, page=stem, owner=owner, kind=kind, pref=pref, status=st,
                    page_key=path, ln=ln, sec=sec["ln"], section=label, doc=True, hits=hits, sec_level=level, scoped=scoped,
                    src_label=f"〔{SRC_NAME[src]}·[[{stem}]]{sect}〕")


def zone_pages(ctx):
    """自由格式页的清单 [(路径, zone)]：个人记录日页（窗口里的）、夜间反思（窗口里的）、事件单、wiki/projects 下的页（默认不含两棵大子树）、问题页、热点页；
    --wide 再加全库其他页（除了归档和 ingest-runs）。"""
    if ctx.get("zones") is not None:
        return ctx["zones"]
    wiki = os.path.join(vault(), "wiki")
    lo, hi = ctx["window"]
    out = []

    def day_pages(dirp, zone):
        try:
            names = sorted(os.listdir(dirp))
        except OSError:
            return
        for fn in names:
            if not fn.endswith(".md") or fn.startswith("_"):
                continue
            d = iso_in(fn)
            if not d or (lo and d < lo.isoformat()) or (hi and d > hi.isoformat()):
                continue
            out.append((os.path.join(dirp, fn), zone))
    day_pages(os.path.join(wiki, "reflections", "个人记录"), "daily")
    day_pages(os.path.join(wiki, "reflections", "daily"), "nightly")
    skip = () if ctx["wide"] else DOC_SKIP_DIRS
    for dp, dn, fns in os.walk(os.path.join(wiki, "projects")):
        dn[:] = sorted(d for d in dn if d not in skip and not d.startswith((".", "_")))
        zone = "ticket" if os.path.basename(dp) == "事件" else "proj"
        for fn in sorted(fns):
            if fn.endswith(".md") and not fn.startswith("_"):
                out.append((os.path.join(dp, fn), zone))
    for dirp, zone in ((os.path.join(wiki, "questions"), "question"),):
        try:
            for fn in sorted(os.listdir(dirp)):
                if fn.endswith(".md") and not fn.startswith("_"):
                    out.append((os.path.join(dirp, fn), zone))
        except OSError:
            pass
    if os.path.isfile(os.path.join(wiki, "hot.md")):
        out.append((os.path.join(wiki, "hot.md"), "misc"))
    if ctx["wide"]:
        done = {"people", "projects", "reflections", "questions", "compat", "canvases", "bases"}
        try:
            tops = sorted(os.listdir(wiki))
        except OSError:
            tops = []
        for top in tops:
            tp = os.path.join(wiki, top)
            if top in done or top.startswith(".") or not os.path.isdir(tp):
                continue
            for dp, dn, fns in os.walk(tp):
                dn[:] = sorted(d for d in dn if d not in ("archives", "ingest-runs", "_archive") and not d.startswith("."))
                for fn in sorted(fns):
                    if fn.endswith(".md"):
                        out.append((os.path.join(dp, fn), "wide"))
    ctx["zones"] = out
    return out


def zone_rows(ctx, owner=""):
    """日页、事件单、项目页、问题页……里词命中的节。"""
    rows = []
    counts = {}
    for path, zone in zone_pages(ctx):
        counts[zone] = counts.get(zone, 0) + 1
        ctx["read_rel"].add(rel_of(path))
        rows += doc_rows(ctx, path, zone, owner=owner, scoped=False)
    for z, c in counts.items():
        ctx["zone_counts"][z] = ctx["zone_counts"].get(z, 0) + c
    return rows


def people_text_rows(ctx, owner=""):
    """被查的人自己没有页时：别人的页（人物页、旧账本的叙述段、候选页）里提到他的段。"""
    rows = []
    for fam in sorted(ctx["index"]):
        ent = ctx["index"][fam]
        for kind, zone in (("main", "page"), ("other", "page"), ("ledger", "narr"), ("cand", "cand")):
            for path in ent.get(kind, []):
                rows += doc_rows(ctx, path, zone, owner=owner, scoped=False)
    return rows


def index_rows(ctx):
    """全库事件索引（.vault-meta/events.jsonl，wiki_event_index.py 生成，本机文件、不进 git）里的行：只取我们没直接读过的页（直接读的更新鲜）。
    人物页、归档、日页不取。没有这个文件就是空。"""
    groups = ctx["groups"]
    flat = [t for g in groups for t in g]
    path = os.path.join(vault(), ".vault-meta", "events.jsonl")
    if not flat or not os.path.isfile(path):
        return []
    rows = []
    try:
        f = open(path, encoding="utf-8", errors="replace")
    except OSError:
        return []
    with f:
        for line in f:
            low = line.lower()
            if not any(t in low for t in flat):
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            page = str(d.get("page") or "")
            if (page in ctx["read_rel"] or page.startswith(("wiki/people/", "wiki/meta/archives/", "wiki/compat/", "wiki/reflections/"))):
                continue
            day = iso_in(d.get("start"))
            if not day:
                continue
            tm = ""
            m = re.search(r"T(\d{2}):(\d{2})", str(d.get("occurred_at") or ""))
            if m and d.get("time_precision") in ("minute", "second"):
                tm = f"{m.group(1)}:{m.group(2)}"
            cat = tidy(d.get("category"))
            al = d.get("aliases")
            row = make_row(date=day, time=tm, subject=tidy(d.get("subject")), event=snippet(d.get("text"), flat, 400), category=cat,
                                 evidence=snippet(str(d.get("evidence") or "").replace("`", ""), flat, 200),
                                 status=snippet(d.get("status"), flat, 200), alias="；".join(al) if isinstance(al, list) else tidy(al), kind=kind_of("", cat), source="index", pref=6,
                                 page=page_stem(page), page_key=page, ln=int(d.get("source_line") or 0), sec=0, section=tidy(d.get("heading_entity")),
                                 src_label=f"〔{SRC_NAME['index']}·{page_stem(page)}〕")
            h = haystack(row)
            sg = ctx["sg"]
            if not any(ghit(h, g, i == sg) for i, g in enumerate(groups)):      # 上面按子串粗筛过一遍；这里按词边界（英文名）再核一次，免得「xu」命中路径里的 tongxu
                continue
            rows.append(row)
            if len(rows) >= 400:
                break
    return rows


# ---------------------------------------------------------------- 收集
def scan_file(ctx, path, archive=False, loose=False):
    key = (path, archive, loose)
    if key not in ctx["cache"]:
        t = read_text(path)
        ctx["cache"][key] = None if t is None else scan_text(t, archive, loose)
    return ctx["cache"][key]


def src_pr_or_old(ours, pr_id, legacy=False):
    if ours or pr_id:
        return ("pr", 0)
    return ("legacy", 5) if legacy else ("old", 5)


def src_decision(ours, pr_id, legacy=False):
    return ("pr", 1) if (ours or pr_id) else ("decision", 4)


def src_for(kind):
    """人物页族里各种页的行来源：主页 / 账本照旧（我们的 pr，旧账本，旧格式账本）；候选页、微信时间线单独标。"""
    def f(ours, pr_id, legacy=False):
        if ours or pr_id:
            return ("pr", 0)
        if kind == "cand":
            return ("cand", 6)
        if kind == "tl":
            return ("tl", 7)
        return ("legacy", 5) if legacy else ("old", 5)
    return f


def month_in_window(fn, ctx):
    m = re.fullmatch(r"(\d{4})-(\d{2})\.md", fn)
    if not m:
        return False
    y, mo = int(m.group(1)), int(m.group(2))
    start = dt.date(y, mo, 1)
    end = (dt.date(y + (mo == 12), mo % 12 + 1, 1) - dt.timedelta(days=1))
    lo, hi = ctx["window"]
    return (lo is None or end >= lo) and (hi is None or start <= hi)


def archive_rows(ctx, dirs, owner, source_for, base_sub=("personal-record",)):
    """历史：归档页里的行（只读窗口覆盖到的月份）。dirs = 归档目录名（页名）。"""
    rows = []
    for sub in base_sub:
        for dn in dirs:
            d = os.path.join(archive_base(), sub, dn)
            if not os.path.isdir(d):
                continue
            for fn in sorted(os.listdir(d)):
                if not month_in_window(fn, ctx):
                    continue
                sc = scan_file(ctx, os.path.join(d, fn), archive=True)
                if not sc:
                    continue
                rs, nd = table_rows(sc, dn, owner, source_for, archived=fn[:-3], path=os.path.join(d, fn))
                ctx["nodate"] += nd
                rows += rs
                ctx["labels"].add(f"归档 {sub}/{dn}/{fn[:-3]}")
    return rows


DOC_ZONE_OF_KIND = {"main": "page", "other": "page", "ledger": "narr", "cand": "cand", "tl": "tl"}


def person_page_rows(ctx, fam, owner):
    """一个页族的所有页：表格行（新格式、旧格式）+ 没有表格的叙述段（带日期的节）。
    主页、其他页、账本、候选页都读；微信时间线只在这个页族没有别的页时才读（它和账本、候选页常是同一批事实写三遍）。"""
    rows = []
    ent = ctx["index"].get(fam, {})
    kinds = ["main", "other", "ledger", "cand"]
    if not any(ent.get(k) for k in ("main", "other", "ledger", "cand")):
        kinds.append("tl")
    for kind in kinds:
        for path in ent.get(kind, []):
            sc = scan_file(ctx, path, loose=True)
            if not sc:
                continue
            ctx["labels"].add(page_stem(path))
            ctx["read_rel"].add(rel_of(path))
            if kind in ("main", "other"):
                b = sc["blocks"]
                if b["now"] or b["ledger"]:
                    ctx["has_ours_block"] = True
                if b["now"]:     # 行尾的 <!--pr:编号--> 渲染出来看不见，打印时也去掉
                    nl = [COMMENT_RE.sub("", x).rstrip() for x in b["now"]]
                    ctx["now_blocks"].append({"page": page_stem(path), "lines": [x for x in nl if x.strip()]})
                summ = [x.strip() for x in b["ledger"] if "往期摘要" in x and not x.strip().startswith("|")]
                if summ:
                    ctx["summaries"].append({"page": page_stem(path), "lines": summ})
            rs, nd = table_rows(sc, page_stem(path), owner, src_for(kind), path=path)
            for r in rs:
                r["scoped"] = True
            ctx["nodate"] += nd
            rows += rs
            ds = doc_rows(ctx, path, DOC_ZONE_OF_KIND[kind], owner=owner, scoped=True)
            if len(ds) > CAP_SCOPED_PER_PAGE:
                ds.sort(key=lambda r: r["time"], reverse=True)
                ds.sort(key=lambda r: r["date"], reverse=True)
                ctx["notes"].append(f"{page_stem(path)} 里没有表格的叙述段有 {len(ds)} 段，只列了最近 {CAP_SCOPED_PER_PAGE} 段，要全部请读那一页")
                ds = ds[:CAP_SCOPED_PER_PAGE]
            rows += ds
    return rows


def mention_rows(ctx, terms, exclude, only_ours):
    """别的页族的账本表里提到这些名字的行：我们写的行（行尾有 pr 编号、或在我们的块里）永远带；别处整理的行只在被查的人自己没有页时才带（否则太多）。"""
    rows = []
    for fam in sorted(ctx["index"]):
        if fam in exclude:
            continue
        ent = ctx["index"][fam]
        for kind in ("main", "other", "ledger", "cand"):
            for path in ent.get(kind, []):
                sc = scan_file(ctx, path, loose=True)
                if not sc:
                    continue
                ctx["read_rel"].add(rel_of(path))
                rs, _nd = table_rows(sc, page_stem(path), first_segment(fam), src_for(kind), path=path)
                for r in rs:
                    if match_any(r, terms) and (r["tier"] == 0 or not only_ours):
                        r["via"] = page_stem(path)
                        rows.append(r)
    return rows


def decision_rows(ctx):
    rows = []
    path = os.path.join(people_dir(), DECISION_PAGE + ".md")
    sc = scan_file(ctx, path)
    if sc:
        ctx["labels"].add(DECISION_PAGE)
        ctx["read_rel"].add(rel_of(path))
        rs, nd = table_rows(sc, DECISION_PAGE, "", src_decision, path=path)
        ctx["nodate"] += nd
        rows += rs
    if ctx["history"]:
        rows += archive_rows(ctx, [DECISION_PAGE], "", src_decision)
        rows += archive_rows(ctx, ["user-decision-ledger"], "", src_decision, base_sub=("",))
    return rows


def project_block_rows(ctx, proj, loud=False):
    """项目页最近 7 天块里的行。loud：是用户点名要查的这个项目（页不存在要说一声）；扫全部项目找人名时不吵。"""
    path = os.path.join(vault(), proj["page"].replace("/", os.sep)) if proj["page"] else ""
    sc = scan_file(ctx, path) if path else None
    if sc is None:
        if loud:
            ctx["notes"].append(f"项目页不存在：{proj['page'] or '（对照表没写 page）'}")
        return []
    ctx["labels"].add(f"{page_stem(path)}（最近 7 天块）")
    ctx["read_rel"].add(rel_of(path))
    if not sc["blocks"]["recent7"]:
        if loud:
            ctx["empty_projects"].append(page_stem(path))
        return []
    ctx["any_recent7"] = True
    return parse_recent7(sc["blocks"]["recent7"], ctx["today"], page_stem(path), proj["key"], lns=sc["block_ln"]["recent7"], path=path)


def collect(ctx, args):
    """按 --person / --project / --q 把各处的行收齐（还没按天数、种类等过滤）。"""
    rows = []
    person, project = args.person, args.project
    if person and ctx["person"].get("registry"):
        person = ctx["person"]["registry"]["name"]            # 行里「我→谁」写名册的正名，不管你用别名、错字还是微信 id 查
    q_mode = bool(ctx["groups"])
    if person:
        res = ctx["person"]
        for fam in res["families"]:
            rows += person_page_rows(ctx, fam, person)
        if ctx["history"]:
            dirs = sorted({page_stem(p) for fam in res["families"] for k in ("main", "other", "ledger") for p in ctx["index"][fam].get(k, [])})
            rows += archive_rows(ctx, dirs, person, src_pr_or_old)
        terms = res["terms"]
        rows += mention_rows(ctx, terms, set(res["families"]), only_ours=bool(res["families"]))
        rows += [r for r in decision_rows(ctx) if match_any(r, terms)]
        for proj in ctx["projects"]:
            rows += [r for r in project_block_rows(ctx, proj) if match_any(r, terms)]
        rows += [r for r in ctx["unwritten"] if match_any(r, terms)]
        rows += zone_rows(ctx, owner=person)
        if not res["families"]:
            rows += people_text_rows(ctx, owner=person)
        rows += index_rows(ctx)
        if project:
            pj = ctx["proj"]
            pt = [pj["key"], pj["title"]]
            rows = [r for r in rows if r["project"] == pj["key"] or match_any(r, pt)]
    elif project:
        pj = ctx["proj"]
        pt = [t for t in (pj["key"], pj["title"]) if len(t) >= 2]
        blk = project_block_rows(ctx, pj, loud=True)
        rows += blk
        if not blk and pj["page"]:         # 页里还没有「最近 7 天」块：按自由格式读它自己的页（带日期的节）
            ppath = os.path.join(vault(), pj["page"].replace("/", os.sep))
            if os.path.isfile(ppath):
                rows += doc_rows(ctx, ppath, "proj", owner="", scoped=True)
        if ctx["history"]:
            rows += archive_rows(ctx, [page_stem(pj["page"])], "", src_pr_or_old)
        rows += [r for r in decision_rows(ctx) if match_any(r, pt)]
        rows += [r for r in ctx["unwritten"] if match_any(r, pt)]
    else:
        for fam in sorted(ctx["index"]):
            ent = ctx["index"][fam]
            if not any(ent.get(k) for k in ("main", "other", "ledger", "cand", "tl")):
                continue
            rows += person_page_rows(ctx, fam, first_segment(fam))
        rows += decision_rows(ctx)
        for proj in ctx["projects"]:
            rows += project_block_rows(ctx, proj)
        rows += ctx["unwritten"]
        if q_mode:
            rows += zone_rows(ctx)
            rows += index_rows(ctx)
        if ctx["history"]:
            base = os.path.join(archive_base(), "personal-record")
            try:
                dirs = sorted(d for d in os.listdir(base) if os.path.isdir(os.path.join(base, d)) and d != DECISION_PAGE)
            except OSError:
                dirs = []
            rows += archive_rows(ctx, dirs, "", src_pr_or_old)
    return rows


# ---------------------------------------------------------------- 关键词命中：同行 / 相邻几行 / 同一节 / 同一页
def annotate_q(rows, ctx):
    """给每行标 qlevel：0 词都在这一行（旧规矩）、1 在相邻几行、2 在同一节、3 在同一页的不同处；没命中的标 None（之后丢掉）。
    词分组：--q 的每个词一组；--person 时人名那一组放在最前（sg），被查的人自己页里的行默认满足这一组。"""
    groups, sg = ctx["groups"], ctx["sg"]
    n = len(groups)
    if n == 0 or (n == 1 and sg == 0):
        for r in rows:
            r["qlevel"] = 0
        return rows
    full = set(range(n))
    for r in rows:
        if r["hits"] is None:
            h = haystack(r)
            r["hits"] = {i for i, g in enumerate(groups) if ghit(h, g, i == sg)}
        if r["scoped"] and sg is not None:
            r["hits"] = set(r["hits"]) | {sg}
        r["qlevel"] = None

    def lvl(r, k):
        if r["qlevel"] is None or r["qlevel"] > k:
            r["qlevel"] = k
    for r in rows:
        if r["doc"]:
            if r["sec_level"] is not None:
                lvl(r, r["sec_level"])
        elif r["hits"] >= full:
            lvl(r, 0)
    by_page = {}
    for r in rows:
        own = {sg} if (r["scoped"] and sg is not None) else set()       # 被查的人自己页里的行默认满足人名那一组，不算「自己命中」
        if r["hits"] - own:
            by_page.setdefault(r["page_key"] or f"_{id(r)}", []).append(r)
    for _page, rs in by_page.items():
        rs.sort(key=lambda r: r["ln"])
        for i, r in enumerate(rs):
            cov, mem = set(), []
            for r2 in rs[i:]:
                if r2["ln"] - r["ln"] > ADJ_LINES:
                    break
                cov |= r2["hits"]
                mem.append(r2)
            if cov >= full:
                for m in mem:
                    lvl(m, 1)
        by_sec = {}
        for r in rs:
            by_sec.setdefault(r["sec"], []).append(r)
        for _s, rr in by_sec.items():
            if set().union(*(x["hits"] for x in rr)) >= full:
                for m in rr:
                    lvl(m, 2)
        if set().union(*(x["hits"] for x in rs)) >= full:
            for i in sorted(full):
                cand = sorted((x for x in rs if i in x["hits"] and not (x["scoped"] and i == sg)), key=lambda x: (x["date"], x["time"]), reverse=True)
                for m in cand[:2]:
                    lvl(m, 3)
    return [r for r in rows if r["qlevel"] is not None]


def apply_filters(rows, args, ctx, days=None):
    days = args.days if days is None else days
    today = ctx["today"]
    kinds = ctx["kinds"]
    cats = ctx["cats"]
    out = []
    for r in rows:
        if args.source == "pr" and r["tier"] != 0:
            continue
        if ctx["on"]:
            if r["date"] != ctx["on"]:
                continue
        elif days > 0:
            if not r["date"]:
                continue
            if r["date"] < (today - dt.timedelta(days=days)).isoformat():
                continue
        if kinds and r["kind"] not in kinds:
            continue
        if cats and not any(c in r["category"] for c in cats):
            continue
        if args.open and not r["open"]:
            continue
        out.append(r)
    return out


def cap_zone_rows(rows, ctx, note=True):
    """日页、事件单、项目页这类别人的自由格式页，一页最多列 CAP_ZONE_PER_PAGE 处（词靠得越近越先留、同样近的取新的），多的在说明里讲一声。"""
    by_page, out = {}, []
    for r in rows:
        if r["doc"] and not r["scoped"]:
            by_page.setdefault(r["page_key"], []).append(r)
        else:
            out.append(r)
    more = []
    for page, rs in by_page.items():
        if len(rs) > CAP_ZONE_PER_PAGE:
            rs.sort(key=lambda r: (r["date"], r["time"]), reverse=True)
            rs.sort(key=lambda r: r["qlevel"] if r["qlevel"] is not None else 9)
            more.append((len(rs) - CAP_ZONE_PER_PAGE, page_stem(page)))
            rs = rs[:CAP_ZONE_PER_PAGE]
        out += rs
    if more and note:
        more.sort(reverse=True)
        ctx["notes"].append(f"{len(more)} 页里还有更多处也提到了（日页、事件单、项目页每页只列 {CAP_ZONE_PER_PAGE} 处，要全部请读那一页）：" + "、".join(f"{n}（还有 {k} 处）" for k, n in more[:5]) + (f" 等" if len(more) > 5 else ""))
    return out


def dedup(rows):
    """同一件事只留一行：pr 编号相同；或日期时间事件开头相同；或我们这边的行同一天文字很像（人物页、决策账本、项目页写同一条）；
    或别处的行（旧账本、候选页、日页……）同一天文字更像（SIM_DEDUP_OLD）——Codex 常把同一件事在候选页、账本、时间线各写一遍，日页里也会复述。"""
    rows = sorted(rows, key=lambda r: r["pref"])
    kept, seen_pr, seen_key, ours_by_day, all_by_day = [], {}, {}, {}, {}

    def fold(into, r):
        into["also"].append(r["page"] or r["source"])
        if r["qlevel"] is not None and (into["qlevel"] is None or r["qlevel"] < into["qlevel"]):
            into["qlevel"] = r["qlevel"]
    for r in rows:
        if r["pr_id"] and r["pr_id"] in seen_pr:
            fold(seen_pr[r["pr_id"]], r)
            continue
        k = (r["date"], r["time"], norm_text(r["event"])[:40])
        if k in seen_key:
            fold(seen_key[k], r)
            continue
        ours = r["tier"] == 0 or r["source"] == "decision"
        dup = None
        if ours:
            for o in ours_by_day.get(r["date"], []):
                if (o["time"] == r["time"] or not o["time"] or not r["time"]) and sim(o["event"], r["event"]) >= SIM_DEDUP:
                    dup = o
                    break
        elif r["date"]:
            for o in all_by_day.get(r["date"], []):
                if (o["time"] == r["time"] or not o["time"] or not r["time"]) and sim(o["event"], r["event"]) >= SIM_DEDUP_OLD:
                    dup = o
                    break
        if dup:
            fold(dup, r)
            continue
        r["also"] = []
        seen_key[k] = r
        if r["pr_id"]:
            seen_pr[r["pr_id"]] = r
        if ours:
            ours_by_day.setdefault(r["date"], []).append(r)
        all_by_day.setdefault(r["date"], []).append(r)
        kept.append(r)
    return kept


# ---------------------------------------------------------------- 输出
def fmt_line(r):
    t = r["date"] + (" " + r["time"] if r["time"] else "")
    line = "｜".join([t, r["who"], f"{row_label(r)}：{r['event']}", r["status"] or "—", r["src_label"]])
    if r.get("qlevel"):
        line += f"  （命中：{QLEVEL_TEXT[r['qlevel']]}）"
    return line


def pages_summary(labels):
    labels = sorted(labels)
    if len(labels) <= 8:
        return "、".join(labels)
    return "、".join(labels[:6]) + f" 等共 {len(labels)} 处"


ZONE_TEXT = {"daily": "个人记录日页", "nightly": "夜间反思", "ticket": "事件单", "proj": "项目页", "question": "问题页", "misc": "热点页", "wide": "其他页"}


def zones_summary(ctx):
    bits = [f"{ZONE_TEXT.get(z, z)} {c} 页" for z, c in ctx["zone_counts"].items() if c]
    if ctx.get("index_used"):
        bits.append("全库事件索引")
    return "、".join(bits)


REG_VIA = {"name": "名字", "alias": "别名", "asr": "语音转写的错字", "wechat_id": "微信 id", "wechat_remark": "微信备注", "wechat_nick": "微信昵称"}


def registry_extra(rg, asked):
    """第一行里「名册认出」的那一小段：编号、正名、是靠什么认出的。"""
    same_name = nkey(asked) == nkey(rg["name"])
    how = "" if same_name else ("，取名字的第一段认出" if rg.get("segment") else f"，「{rg.get('token') or asked}」是他的{REG_VIA.get(rg.get('via'), '写法')}")
    return f"（名册 {rg['id']} {rg['name']}{how}）"


def describe_query(args, ctx):
    bits = []
    if args.person:
        res = ctx["person"]
        card = res["card"] if res else None
        extra = ""
        if card:
            names = [str(x) for x in (card.get("aliases") or []) + (card.get("wechat") or []) if x and not same(str(x), args.person)]
            extra = f"（人物卡：{card.get('name')}" + (f"，别名 {'、'.join(names)}" if names else "") + "）"
        elif res and res["wx"]:
            extra = "（微信对照：" + "、".join(dict.fromkeys(n for e in res["wx"] for n in e["names"])) + "）"
        elif res and res.get("registry"):
            extra = registry_extra(res["registry"], args.person)
        bits.append(f"人物「{args.person}」{extra}")
    if args.project:
        pj = ctx["proj"]
        bits.append(f"项目「{pj['title']}」" + (f"（{pj['about']}）" if pj.get("about") else ""))
    if args.q:
        bits.append(f"关键词「{args.q}」")
    if not bits:
        bits.append("全库")
    scope = f"只看 {ctx['on']}" if ctx["on"] else f"近 {args.days} 天" if args.days > 0 else "不限天数"
    cond = []
    if args.kind:
        cond.append("只看" + "、".join(sorted(ctx["kinds"])))
    if args.cat:
        cond.append("类别" + "、".join(ctx["cats"]))
    if args.open:
        cond.append("只看没办完的")
    cond.append("只看个人记录整理写的" if args.source == "pr" else "全部来源")
    if ctx["history"]:
        cond.append("含归档")
    zs = zones_summary(ctx)
    return ("查：" + "、".join(bits) + "｜" + scope + "｜" + "，".join(cond) + "｜读了：" + (pages_summary(ctx["labels"]) or "（没有读到任何页）")
            + ("｜另查：" + zs if zs else ""))


def parse_day(s):
    s = s.strip()
    m = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if m:
        return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    m = re.fullmatch(r"(\d{1,2})-(\d{1,2})", s)
    if m:
        return infer_date(int(m.group(1)), int(m.group(2)), dt.date.today())
    raise ValueError(s)


def norm_kinds(s):
    syn = {"决定": "决定", "决策": "决定", "待办": "待办", "承诺": "待办", "todo": "待办", "decision": "决定"}
    out = set()
    for k in re.split(r"[,，\s]+", s.strip()):
        if not k:
            continue
        if k.lower() not in syn and k not in syn:
            raise ValueError(k)
        out.add(syn.get(k) or syn[k.lower()])
    return out


def run(args):
    t0 = time.time()
    today = parse_day(args.today) if args.today else (parse_day(os.environ["QUERY_TODAY"]) if os.environ.get("QUERY_TODAY") else dt.date.today())
    if not vault():
        print("没配知识库：在 ~/.config/personal-record/config.json 里配 paths.vault（知识库根目录），或用环境变量 QUERY_VAULT 指到知识库根；没有知识库就用不了这个查询", file=sys.stderr)
        return 2
    if not os.path.isdir(os.path.join(vault(), "wiki")):
        print(f"找不到知识库的 wiki 目录：{os.path.join(vault(), 'wiki')}（可用环境变量 QUERY_VAULT 指到知识库根）", file=sys.stderr)
        return 2
    try:
        kinds = norm_kinds(args.kind) if args.kind else set()
    except ValueError as e:
        print(f"--kind 只认 决定、待办（也接受 决策、承诺），不认识「{e}」", file=sys.stderr)
        return 2
    try:
        on = parse_day(args.on).isoformat() if args.on else ""
    except ValueError:
        print(f"--on 要写成 2026-10-16 或 10-16：{args.on}", file=sys.stderr)
        return 2
    if on:
        d = dt.date.fromisoformat(on)
        window = (d, d)
    elif args.days > 0:
        window = (today - dt.timedelta(days=args.days), today)
    else:
        window = (None, None)
    disk_card = load_json(os.path.join(tl_root(), "people.json"))
    cards = [c for c in (disk_card.get("people") if isinstance(disk_card, dict) else []) or [] if isinstance(c, dict)]
    qterms = [t for t in re.split(r"[\s,，、]+", args.q or "") if t]
    ctx = {"today": today, "kinds": kinds, "cats": [c for c in re.split(r"[,，\s]+", args.cat or "") if c], "on": on, "window": window,
           "qterms": qterms, "history": args.intent == "history", "cache": {}, "labels": set(), "notes": [],
           "nodate": 0, "now_blocks": [], "summaries": [], "has_ours_block": False, "any_recent7": False, "empty_projects": [], "candidates": [], "candidate_keys": [],
           "index": build_people_index(), "cards": cards, "person": None, "proj": None,
           "fm_cache": {}, "doc_cache": {}, "read_rel": set(), "zone_counts": {}, "zones": None, "wide": bool(args.wide),
           "scoped_mode": bool(args.person or args.project), "groups": [], "sg": None, "wx_raw": {}}
    ctx["projects"] = load_projects(ctx)

    if args.person:
        ctx["wx_raw"] = load_wx_names()
        ctx["graph"] = build_graph(ctx)
        ctx["reg"] = load_registry()
        ctx["person"] = resolve_person(ctx, args.person.strip())
        ctx["groups"].append([t.lower() for t in ctx["person"]["terms"]])
        ctx["sg"] = 0
    ctx["groups"] += [[t.lower()] for t in qterms]
    if args.project:
        pj, cands = find_project(ctx, args.project.strip())
        if pj is None:
            ctx["candidates"] = cands
            return not_found(args, "project", ctx)
        ctx["proj"] = pj
    un, un_labels = unwritten_rows(today)
    ctx["unwritten"] = un
    for lb in un_labels:
        ctx["labels"].add(lb)

    rows = collect(ctx, args)
    ctx["index_used"] = any(r["source"] == "index" for r in rows)
    rows = annotate_q(rows, ctx)
    res = ctx["person"]
    if args.person and not res["known"] and not rows:
        tb0 = todos_block(args, ctx, [])               # 人只在待办账本里出现（wiki、名册、人物卡都没有）：账本里查得到就别说「没找到」
        if not (tb0 and tb0["todos"]):
            return not_found(args, "person", ctx)
    sel = apply_filters(rows, args, ctx)
    sel = dedup(cap_zone_rows(sel, ctx))
    for r in sel:
        decorate(r)
    tod = today.isoformat()
    sel.sort(key=lambda r: r["time"], reverse=True)
    sel.sort(key=lambda r: min(r["date"], tod), reverse=True)           # 页里写的将来的日期（活动日、预约）排序时当作今天，别压过刚发生的事
    sel.sort(key=lambda r: r["tier"])
    if len(ctx["groups"]) > 1:                         # 几个词一起查：词靠得越近越靠前（同行 → 相邻 → 同节 → 同页），同样近的再按「我们写的在前、时间倒序」
        sel.sort(key=lambda r: r["qlevel"])
    total = len(sel)
    shown = sel if args.limit <= 0 else sel[:args.limit]
    for r in shown:                                    # 输出前再遮一遍：没有锚点的旧格式账本、候选页的表格不是写回写的，没扫过密钥、口令、身份证号（页名里的号码是页名本身，不动）
        for fld in ("event", "status", "evidence"):
            if r.get(fld):
                r[fld] = mask_sensitive(r[fld])

    mb = money_block(args, ctx)
    tb = todos_block(args, ctx, shown)

    notes = list(ctx.get("reg_notes", [])) + list(ctx["notes"])
    if args.person:
        if disk_card is None:
            notes.append(card_layer_note())
        if not res["known"]:
            notes.append(f"没有叫「{args.person}」的人物页或人物卡" + ("、名册条目" if ctx.get("reg") else "") + "（写回报告的「没对上的人」里会列他），下面是日页、别人的账本、项目页里提到他的行")
        rg = res.get("registry")
        if rg:
            notes.append(f"名册：{rg['id']} {rg['name']}（{rg['status']}）" + (f"——{rg['relation']}" if rg["relation"] else ""))
            if not res["families"]:
                notes.append(f"名册里有他（{rg['id']} {rg['name']}），还没有人物页（写回开了 auto_person 会自动建最简主页）；下面是日页、别人的账本、项目页里提到他的行")
        if res["near"]:
            notes.append("另有名字相近的页没读：" + "、".join(res["near"]) + "（如果是同一个人，用 --person 页名里的人名再查一次）")
        if res["similar"]:
            notes.append("另有相近的名字（名字像，但不是同一个人，没并进来）：" + "、".join(res["similar"]))
        if res["families"]:
            if not ctx["has_ours_block"]:
                notes.append("这几页里还没有个人记录整理写回的块（写回还没写到这页），下面只有旧账本、决策账本里的行")
            elif not any(r["tier"] == 0 for r in rows):
                notes.append("个人记录的块在，但里面还没有可查的行")
    if args.project and ctx.get("map_note"):
        notes.append(ctx["map_note"])
    if args.project and ctx["empty_projects"]:
        notes.append("项目页里还没有「个人记录·最近 7 天相关」块（写回还没写到）：" + "、".join(ctx["empty_projects"]))
    if ctx["history"] and not any(True for _ in ctx["labels"] if str(_).startswith("归档")):
        notes.append("没有找到可读的归档页（wiki/meta/archives/ledgers/personal-record/ 下还没有挪过去的月份）")
    if ctx["nodate"]:
        notes.append(f"{ctx['nodate']} 行没有写日期，没法算天数，没列进来")
    undated = sum(1 for r in rows if r["doc"] and not r["date"])
    if undated and (on or args.days > 0):
        notes.append(f"{undated} 段自由格式的文字没有日期，没法算天数，没列进来（--days 0 才列）")
    if total == 0 and not on and args.days > 0:
        more = len(dedup(cap_zone_rows([dict(r) for r in apply_filters(rows, args, ctx, days=0)], ctx, note=False)))
        if more:
            notes.append(f"不限天数有 {more} 条（--days 0）")
    elapsed = int((time.time() - t0) * 1000)

    if args.json:
        out = {"query": {"person": args.person, "project": args.project, "q": args.q, "days": args.days, "on": on, "kind": sorted(kinds), "cat": ctx["cats"],
                         "open": args.open, "source": args.source, "limit": args.limit, "intent": args.intent, "today": today.isoformat(), "wide": bool(args.wide)},
               "pages_read": sorted(ctx["labels"]), "other_read": zones_summary(ctx), "notes": notes, "total": total, "shown": len(shown), "truncated": total - len(shown),
               "now_blocks": ctx["now_blocks"] if args.person else [], "summaries": ctx["summaries"] if (args.person and ctx["history"]) else [],
               "similar_names": res["similar"] if args.person else [],
               **({"registry": res["registry"]} if args.person and res.get("registry") else {}),
               "rows": [{k: r[k] for k in ("date", "time", "who", "subject", "counterpart", "kind", "category", "event", "status", "status_word", "open",
                                          "remind", "evidence", "source", "src_label", "page", "pr_id", "alias", "archived", "also", "qlevel", "section", "ln")} for r in shown],
               "elapsed_ms": elapsed}
        if mb is not None:
            out.update(money=mb["money"], accounts=mb["accounts"], money_total=mb["total_money"], accounts_total=mb["total_accounts"], money_notes=mb["notes"])
        if tb is not None:
            out.update(todos=tb["todos"], todos_total=tb["total"], todos_notes=tb["notes"])
        print(json.dumps(out, ensure_ascii=False, indent=1))
        return 0

    print(describe_query(args, ctx))
    print("先列个人记录整理写的，再列旧账本和别处整理的，各自按时间倒序。" + ("几个词一起查时，词靠得越近的越靠前。" if len(ctx["groups"]) > 1 else ""))
    if args.person:
        for b in ctx["now_blocks"]:
            print(f"\n== 「现在」块：{b['page']} ==")
            for ln in b["lines"][:NOW_MAX_LINES]:
                print(ln)
            if len(b["lines"]) > NOW_MAX_LINES:
                print(f"（还有 {len(b['lines']) - NOW_MAX_LINES} 行没显示，读 [[{b['page']}]]）")
        if ctx["history"]:
            for sm in ctx["summaries"]:
                print(f"\n== 往期摘要：{sm['page']} ==")
                for ln in sm["lines"][:NOW_MAX_LINES]:
                    print(ln)
        print()
    for r in shown:
        print(fmt_line(r) + (f"  （同一件事还见于：{'、'.join(dict.fromkeys(r['also']))}）" if r["also"] else ""))
    if mb and (mb["lines_m"] or mb["lines_a"]):
        print("\n== 钱和账户（data/money、data/accounts 两张表）==")
        if mb["lines_m"]:
            print(f"钱（共 {mb['total_money']} 条）：")
            print("\n".join(mb["lines_m"]))
        if mb["lines_a"]:
            print(f"账户（共 {mb['total_accounts']} 个）：")
            print("\n".join(mb["lines_a"]))
    for n in (mb["notes"] if mb else []):
        print("说明：" + n)
    if tb and tb["lines"]:
        print(f"\n== 待办账本（data/todos/todos.jsonl，账本更新于 {tb['updated'] or '—'}；共 {tb['total']} 条）==")
        print("\n".join(tb["lines"]))
    for n in (tb["notes"] if tb else []):
        print("说明：" + n)
    for n in notes:
        print("说明：" + n)
    print(f"共 {total} 条，显示 {len(shown)} 条，截掉 {total - len(shown)} 条（--limit {args.limit}）")
    return 0


def money_block(args, ctx):
    """「钱和账户」一节：None = 不出（不适用、关了、表读不出、出错——什么都不输出）；否则 {money, accounts, lines_m, lines_a, total_money, total_accounts, notes}。
    适用：认出了人（名册）；或给了 --q；或只给了 --open（整个库）。--project / --kind / --cat 给了不适用。"""
    try:
        if args.project or args.kind or args.cat:
            return None
        pid = ""
        if args.person:
            rg = (ctx.get("person") or {}).get("registry")
            if not rg:
                return None
            pid = rg["id"]
        elif not ctx["qterms"] and not args.open:
            return None
        mod = money_mod()
        if mod is None or not mod.enabled():
            return None
        tabs = mod.read_tables(vault())
        if tabs is None:
            return None
        w0 = ctx["window"][0]
        since = w0.isoformat() if (w0 and not ctx["history"] and not ctx["on"]) else ""
        sel = mod.select(tabs[0], tabs[1], pid=pid, terms=ctx["qterms"], open_only=bool(args.open), on=ctx["on"], since=since)
        ms, as_ = sel["money"], sel["accounts"]
        lim = args.limit if args.limit > 0 else None
        ms_show, as_show = ms[:lim], as_[:lim]
        notes = []
        if sel["hidden_old"]:
            notes.append(f"钱表里还有 {sel['hidden_old']} 条更早的已办完的没列（--days 0 才列；没办完的不受天数管）")
        if len(ms) > len(ms_show):
            notes.append(f"钱表还有 {len(ms) - len(ms_show)} 条没显示（--limit 0 全显示）")
        if len(as_) > len(as_show):
            notes.append(f"账户表还有 {len(as_) - len(as_show)} 个没显示（--limit 0 全显示）")
        if not ms and not as_ and not sel["hidden_old"]:         # 查过、没有：说一句，免得没有这一节被当成没查
            what = (f"「{args.person}」" if args.person else "") + (("含「" + " ".join(ctx["qterms"]) + "」") if ctx["qterms"] else "") + ("没办完" if args.open else "")
            notes.append(f"钱和账户两张表已查，没有{what or '相关'}的行")
        return {"money": [mod.money_brief(d, lv) for d, lv in ms_show], "accounts": [mod.account_brief(a, ro, lv) for a, ro, lv in as_show],
                "lines_m": [mod.money_line(d, lv) for d, lv in ms_show], "lines_a": [mod.account_line(a, ro, lv) for a, ro, lv in as_show],
                "total_money": len(ms), "total_accounts": len(as_), "notes": notes}
    except Exception:  # noqa: BLE001
        return None


def todos_block(args, ctx, shown):
    """「待办账本」一节：None = 不出（不适用、关了、正本读不出、出错——什么都不输出）；否则 {todos, lines, total, notes, updated}。
    适用：认人了（--person）；或给了 --q；或只给了 --open（整个库）。--project / --cat 给了、--kind 里没有「待办」不适用。shown：上面已经列出的 wiki 行（用来标「同编号的行也在上面」）。"""
    try:
        if args.project or args.cat or (args.kind and "待办" not in ctx["kinds"]):
            return None
        pid, terms = "", []
        if args.person:
            res = ctx.get("person") or {}
            pid = (res.get("registry") or {}).get("id", "")
            terms = list(res.get("terms") or [])
            if not pid and not terms:
                return None
        elif not ctx["qterms"] and not args.open:
            return None
        mod = todos_mod()
        if mod is None or not mod.enabled():
            return None
        got = mod.read_rows_ex(vault())
        if got is None:
            return None
        meta, rows, problems = got
        w0 = ctx["window"][0]
        since = w0.isoformat() if (w0 and not ctx["history"] and not ctx["on"]) else ""
        sel = mod.select(rows, person=bool(args.person), pid=pid, terms=terms, qterms=ctx["qterms"], open_only=bool(args.open), on=ctx["on"], since=since)
        items = sel["items"]
        lim = args.limit if args.limit > 0 else None
        show = items[:lim]
        have = {r.get("pr_id") for r in shown if r.get("pr_id")}
        notes = []
        if problems:                  # 读到一半的账本别当成全部：坏行被跳过、重复的编号会各列一遍
            notes.append(f"待办账本文件 data/todos/todos.jsonl 有 {len(problems)} 处不对（{'；'.join(problems[:2])}），下面的行可能不全或有重复；Mac 上先修好它")
        if sel["hidden_old"]:
            notes.append(f"待办账本里还有 {sel['hidden_old']} 条更早办完 / 不用做了的没列（--days 0 才列；没办完的不受天数管）")
        if len(items) > len(show):
            notes.append(f"待办账本还有 {len(items) - len(show)} 条没显示（--limit 0 全显示）")
        if not items and not sel["hidden_old"]:               # 查过、没有：说一句，免得没有这一节被当成没查
            what = (f"「{args.person}」" if args.person else "") + (("含「" + " ".join(ctx["qterms"]) + "」") if ctx["qterms"] else "") + ("没办完" if args.open else "")
            notes.append(f"待办账本已查（data/todos/todos.jsonl，共 {len(rows)} 条），没有{what or '相关'}的行")
        return {"todos": [mod.todo_brief(r, r["id"] in have) for r in show],             # 遮罩在 todos.py 里按字段做完了（不会越过「｜」吞掉后面的字段）
                "lines": [mod.todo_line(r, r["id"] in have) for r in show],
                "total": len(items), "notes": notes, "updated": str(meta.get("updated") or "")}
    except Exception:  # noqa: BLE001
        return None


def card_layer_note():
    if not os.path.isdir(tl_root()):
        return "外接盘没插，人物卡别名没用上"
    return "外接盘上没读到 people.json，人物卡别名没用上"


def not_found(args, what, ctx):
    name = args.person if what == "person" else args.project
    cands = ctx["candidates"]
    if args.json:
        print(json.dumps({"error": what + "_not_found", "name": name, "candidates": cands}, ensure_ascii=False, indent=1))
    elif what == "person":
        print(f"没找到叫「{name}」的人物页、候选页或人物卡，日页、别人的账本、项目页里也没有提到他。认人规矩：人物卡的名字/别名/微信名，或微信人名对照里的备注名/昵称，"
              f"或页名「{name}人物与资料整理」，或页名按「-」「（」「(」「 」切开的第一段等于「{name}」。")
        eg = ctx.get("candidate_keys") or []
        print("最接近的页名：" + ("、".join(cands) if cands else "（没有）") + "。" + (f"是其中哪位，就用那个名字重查（比如 --person {eg[0]}）；" if eg else "") + "不自作主张猜一个。")
        if ctx.get("reg"):
            print("已查过人物名册（data/people/registry.jsonl），里面也没有这个名字。" if not ctx.get("reg_notes") else "说明：" + "；".join(ctx["reg_notes"]))
        if not ctx["cards"]:
            print(card_layer_note())
    else:
        print(f"没找到项目「{name}」" + ("，或者不止一个" if cands else "") + "。项目清单在 scripts/skel/writeback_map.json。")
        print("可选：" + ("、".join(cands) if cands else "（没有）") + "。")
    return 3


def build_parser():
    ap = argparse.ArgumentParser(description="查本人最近跟谁、跟哪件事定了什么，谁欠谁什么，还挂着什么（读 wiki 里个人记录整理每晚写回的块）。", epilog="详细说明（读哪些页、认人规矩、输出格式）见 scripts/skel/query.py 文件开头的注释。",
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--person", help="人名（人物页、人物卡别名都认）")
    ap.add_argument("--project", help="项目 key 或 title")
    ap.add_argument("--q", help="关键词（空格隔开的多个词：在同一行、相邻几行、同一节或同一页里都出现就算命中，词靠得越近越靠前）")
    ap.add_argument("--days", type=int, default=30, help="只看最近 N 天，默认 30；0 不限")
    ap.add_argument("--on", help="只看某一天（2026-10-16 或 10-16）")
    ap.add_argument("--kind", help="决定 / 待办，逗号隔开")
    ap.add_argument("--cat", help="类别，逗号隔开（决策、承诺、付款、风险……）")
    ap.add_argument("--open", action="store_true", help="只看没办完的（未办、在等）")
    ap.add_argument("--source", choices=("pr", "all"), default="all", help="pr 只看个人记录整理写的；默认 all")
    ap.add_argument("--limit", type=int, default=20, help="最多显示几行，默认 20；0 不限")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    ap.add_argument("--intent", choices=("current", "history"), default="current", help="history：连归档也查")
    ap.add_argument("--wide", action="store_true", help="自由格式页也扫 wiki/projects 里默认跳过的两棵大子树和全库其他页（慢一点）")
    ap.add_argument("--today", help=argparse.SUPPRESS)
    return ap


def main(argv=None):
    try:
        import signal
        signal.signal(signal.SIGPIPE, signal.SIG_DFL)      # 接 head 之类提前关管道时不吐栈（Windows 没有 SIGPIPE，跳过）
    except (AttributeError, ValueError, ImportError):
        pass
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass
    ap = build_parser()
    args = ap.parse_args(argv)
    if args.days < 0 or args.limit < 0:
        ap.error("--days、--limit 不能是负数")
    return run(args)


if __name__ == "__main__":
    sys.exit(main())
