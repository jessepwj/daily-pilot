#!/usr/bin/env python3
"""writeback：把放到本人面前的决定和待办，写回人物页、项目页、本人决策账本（个人记录整理的第 4 层）。

  python3 skel/writeback.py --day 2026-10-16              # 写一天：这天的决定 + 待办账本整批刷新
  python3 skel/writeback.py --day 2026-10-14..2026-10-16  # 补写一段
  python3 skel/writeback.py --day … --dry-run             # 只算不写：每页「改后全文」和 diff 写到 <时间线>/写回/dryrun/<时间>/，不动 wiki、不写 state
  python3 skel/writeback.py --day … --archive             # 不是每月 1 日也跑一遍归档（默认只在每月 1 日跑）

为什么要有它：别的会话要查「本人跟谁、哪件事定了什么、谁欠谁什么」时，不该去翻每天的日页和账本 json，
人物页、项目页、本人决策账本里应该就有一份最新的、对得上的记录。规划见知识库《个人记录整理·用起来与 skill 化计划》第 3 节。
只写已经放到本人面前的，只写确定对得上的人和项目，拿不准的不写、不猜。

写什么
  决定  理解/<D>/05b_综合.json 里 status == "定了" 且 show == true 的（折叠的、拿不准的不写）。行编号 D<YYYYMMDD>-<两位序号>（只数要写的）。
        只处理有 理解/<D>/07_published_night.json 的天（凌晨那次发布过）；没有就跳过并写明原因（缺 05b、只发布过中午版、05b 是中午版……）。
  待办  直接用待办账本 理解/_ledger.json（它是正本，状态会变）：owner 不是 AI、本人见过的（last_reported 不空，或 history 里有 mode 是 learn / web 的）、
        since 在 [MIN_SINCE, 这次处理到的那天] 之间。行编号就是账本编号（L20261016-02）。每次整批刷新：状态变了就改那一行的「状态/下一步」，不另加行。
        上限是处理到的那天：中午只是半天的结果，不写回（规划 3.1），中午放出的新待办等当天晚上的整理再写。
  近况  （开关 skel/features.json 的 person_facts，默认关；没写这个键 = 关。2026-10-22 加）别人的近况，不只是本人的决定和待办：每天整理里出现的、关于别人的、三个月后翻他的人物页还值得知道的事——
        工作收入、身份关系、严重或长期的健康问题、搬家行程、重要经历、诉求态度、答应的事、联系方式（一过性的小病小痛、吃了什么、当天心情不写）。只处理有 07_published_night.json 的天（同决定）。
        材料四路：整理出来的两路（转述，kind=sum）——理解/<D>/05b_综合.json 的 threads、misc、people，和微信逐人摘要 <微信>/摘要/<D>.md 的「## 逐人」每个「### 名字」小节（只留「时间和对象」「发生了什么」「出现的人」「拿不准的地方」）；
        原话两路（kind=raw）——微信原始消息 <微信>/原料/<D>/chats/*.json（私聊 + 本人说过话的群；广告会话、文件传输助手不要；只取文字、语音转写、引用回复，一条最多 400 字，一个会话最多 5000 字、总共 20000 字）、
        录音转写 理解/<D>/blocks/B*.material.md（只取 05b「录音里认出的人」里把握是确定/大概、而且是和某个人对话的窗口，去掉 media 外放的句子；总共 9000 字按需要分给各窗口，一个窗口最多 3000 字，短窗口用不完的让给长的）。文件不在就跳过那一路并记一笔。
        （2026-10-22 第三轮）窗口放不下时不再从开头截：按 05b threads 的步骤时刻（事件的 who 和窗口里的人对得上、时刻落在窗口里的，前后各 3 / 6 句）、提到人名清单里的人（前后 1 / 2 句）、自述（自我介绍、工作收入、家人、搬家出差这类话）挑和人有关的片段，
        三类线索按 2:1:1 分剩下的字数，同一类放不下就铺开取，没有任何线索就开头、中段、结尾各取一处，最后在每段两头补满；片段之间写「……（此处省略 N 句）」，窗口开头写明共多少句、只给了多少；报告「问题」里写清给了哪几段（时刻、理由）。
        核对 quote 用的单元仍是整个窗口的全文（不受给模型的长度限制），不能跨过省略处拼。
        整天的材料 + 当天已写回的决定和待办（让它别重复）一次问模型（llm.run("writeback_facts")，提示词 prompts/writeback_facts.md，每天 1 次，所有人一起问）。
        模型只管挑，**代码核对，不信模型**：person 必须在人名清单里且认得出唯一一页人物主页（否则丢，列进「没对上的人」）；category 只能 状态/承诺/付款/风险/其他（别的词退回「状态」记一笔，不在总词表里的丢）；
        quote 必须能在给模型的材料里逐字找到（只忽略空白、标点、全半角和大小写的差别；同一个人连发的几条微信、录音里同一说话人号连着的几句可以连着引，不能隔着别人拼；找到后存的是材料里的原样片段），找不到的整条丢并记进问题清单。
        **先在原话里核**：在微信原始消息或录音转写里找到 = 「原文核到」，时刻取那条消息、那句转写的时刻（不用模型报的），来源词取 微信/录音；原话里没有、只在整理出的摘要里找到 = 「据整理摘要」，时刻用模型报的，来源词取模型写的（微信/录音/电脑，没写清按所在小节定，综合里的兜底按录音并记一笔）；
        每人每天最多 4 条；和当天 D/L 文字相似度 ≥ 0.6 的丢（重复）；原文片段所在的会话或小节里一次都没出现这个人的名字或别名的，照写但记一条「核对提示」（可能安错人，请人看一眼）。
        行编号 F<YYYYMMDD>-<两位序号>（核对后只数要写的，按时刻排），行尾 <!--pr:F…-->，写进那个人人物页的「事件账本」块，和 D/L 行同一张七列表、同一套 upsert/排序/块外指纹保险；
        主体是那个人的页链接，证据：原文核到的 `[[D 个人记录]] 微信 HH:MM「原话前 20 字」`，据摘要的 `[[D 个人记录]] 微信 HH:MM（据整理摘要）`（没有引号；时刻不知道就不写）；状态/下一步列写「近况」（confidence 是「大概」的写「近况（大概）」）。
        没有人物页的人（2026-10-22 第三轮，开关 auto_person 开着）：照 D/L「没对上的人」同一套规矩——名册里有他、缺主页 → 这条近况核对过关后建最简主页、回填名册 wiki_main、再写 F 行；名册里没有、名字像人名、而且这条近况是「原文核到」的
        （只在整理摘要里有的不为它新建）→ 新增名册条目（status 待确认）、建主页、写 F 行；名字不像人名、命中多页、名册里对到多个人、名册里是本人/系统，照旧丢并记问题。--dry-run 只在报告「人物名册自动补齐」里写「将会」，不建页、不写名册，
        预演产物里放一份虚拟的新页让 F 行看得到。
        同一天重跑按编号替换；这天的事实比上次少了，多出来的旧 F 行删掉（只删我们标记过的）；模型结果按「日期 + 材料指纹 + 提示词指纹」缓存在 state["fact_cache"]，材料没变不再问（原始结果缓存，每次重新核对）；
        这天模型调用失败：旧的 F 行留着，记进 state["fact_days"][D].incomplete，下次一起补，最多 3 个晚上。F 记录和 D/L 记录同放 state["records"]（kind = "fact"），所以 upsert、删除、未写成功重试、月归档都走同一套。
        「现在」块里多一小段「近况」：最近 30 天的 F 行最多 3 条（新的在上）；没有就不加。
  日页人物链接  （同一个开关）这天对上的人物页（这天的 D、L、F 里写到的人物页，加上微信逐人摘要里认得出主页的人）汇成一行，写进日页 wiki/reflections/个人记录/<D> 个人记录.md「## 人」标题紧接着的
        <!-- personal-record:people-links:start/end --> 块：`人物页：[[页名|显示名]]、[[…]]`。只动这个块（块外指纹保险、页锁同其他页）；日页没有「## 人」标题就不写、记一笔。
        注意：日页由 publish.py 的 daily_publish.write_wiki **整页覆盖写**，publish 重发某天后这个块会丢，要补跑 writeback --day 那天。
  档案  （开关 skel/features.json 的 person_profile，默认关；2026-10-22 第三轮加，独立于 person_facts）人物页「现在」块后面紧接一块 <!-- personal-record:profile:start/end -->，把正本表里关于这个人的固定信息摆在页上，别的会话打开人物页不用另查：
        编号、名字、别名（≤5 个，多的写共几个）、和本人的关系（名册里有才写，超过 200 字在标点处断开写「节选，全文见名册」）；钱——他和本人之间近 90 天的往来（没办完的待付/未定/约定不受天数限制），新的在上，最多 8 笔，
        每笔一行就是 query.py 的 money_line（编号、日期时刻、谁→谁、金额、状态、用途、关联；用途、状态、标识不截断，给人看的不留半句），多了写「另有 N 笔，用 query.py 查」；账户——他是户主、使用者或出钱的（account_line：类别、名字、标识按表里的写法，卡只有尾号，11 位以上数字已遮）。
        没有数据的项不写；整块没有内容（页不在名册里、或人是本人/系统）就不加块，已有的块删掉。对象 = state 里已有我们写回块的人物页 + 名册里有、钱表或账户表里有他的行、页已经存在的人（不新建页、不写别的块；页上没有「现在」块就放在它本来的位置）。
        state["profile_pages"] 记着哪些页有档案块（数据没了回头删块用）。块外指纹、页锁、回读核对同其他块；文字里再扫一遍敏感值（手机号、邮箱原样）。开关关 = 页面、state、报告和改前逐字节一样（页上已有的块不动也不删）。

写到哪（每处只动我们自己的标记块，标记外一个字都不变）
  人物页  wiki/people/<名字>人物与资料整理.md
          「现在」块 <!-- personal-record:now:start/end -->      插在第一个 `## ` 标题前面（没有就放页尾）：还挂着的、最近 7 天定的、更早记录的链接
          「事件账本」块 <!-- personal-record:ledger:start/end -->  放页尾（页尾最后一节要是一张有人往表尾追加行的事件账本表，就放在那一节标题前面），
                                                                    往期摘要一行 + 一张带 <!-- event-ledger:v1 --> 锚点的七列表，新的在上
          标题写成 `## 事件账本（个人记录·名字）`，不写成精确的 `## 事件账本`：wiki_event_index.heading_chain_at 取锚点往上最近一个标题的文字当 heading_entity，
          名字写进标题，索引里这张表的实体才是这个人；精确的 `## 事件账本` 会跟页里已有的同名标题重名（龙皓月页就有两个），Obsidian 的 [[页#事件账本]] 不知道指哪个；
          索引只认锚点不认标题文字，旧版判定（page_has_legacy_ledger）只在「没有锚点」时才看标题，所以换成这个写法不影响索引读出。
  项目页  skel/writeback_map.json 里的 5 页：页尾一块 <!-- personal-record:recent7:start/end -->，整块重写；不加事件账本行；归属里标了私事的不进项目页
  决策账本 wiki/people/用户本人决策与偏好账本.md：只写决定，主体「我」，接在第一张事件账本表分隔行下面（新的在上），别的行是 Codex 写的，不碰；
          我们的行靠行尾的 <!--pr:D…--> 认出来。这页已经在 wiki_ledger_archive.py 的月归档名单里（保留 30 天），不用另管。

每一行（七列，照 wiki/meta/事件账本统一规范.md）
  时间 YYYY-MM-DD HH:MM（待办用账本 since 加配对到的 05b 待办的时刻，拿不到时刻就只写日期）｜主体 我 或 [[页面名]]（待办账本里「谁」是本人的一律写我，其余听归属）｜事件 一句话｜类别 受控词｜
  证据 [[YYYY-MM-DD 个人记录]] HH:MM「原话前 20 字」或「无原话」｜状态/下一步 决定写「已定」，待办写 未办/在等/已办/不做了（有提醒日加「，M-D 提醒」），末尾 <!--pr:编号-->｜检索别名 0–2 个，用「；」分隔
  单元格里不能有裸的 |（换成「｜」）、不能换行。

认人（只认确定的，不模糊猜）：0（第 6 步，2026-10-20）先查人物名册 <知识库>/data/people/registry.jsonl（skel/registry.py）：名字 / 别名 / 语音错字 / 微信 id / 微信备注 / 微信昵称（归一后精确相等，或取第一段）
  对到名册里的一个人，就写到他的 wiki_main（或 merged_stems 里以「人物与资料整理」结尾的页）；名册里有他但没有可写的主页，再按下面 1-3 条找一遍，还没有就算没对上（报告里写明名册编号）；
  名册里对到多个人算 multi，不猜。名册文件不在 = 没有这一条，下面三条和以前一模一样。给模型的人名清单也先列名册里的人（名字｜别名），再补人物卡、微信对照、页名里还没列的；
  1 人物卡 people.json 的 name / aliases / wechat 精确等于 → 用它 wiki 列表里以「人物与资料整理.md」结尾的那一页；
  2 微信人名对照.json 的 name / remark / nick 精确等于 → 再按第 3 条用那个微信名找；3 wiki/people/ 顶层文件名 `<名字>人物与资料整理.md`，
  或去掉后缀按「-」「（」「(」「 」切开的第一段精确等于名字。命中多页或零页都算没对上，不写，列进报告的「没对上的人」；只有候选页没有主页的不新建页，同样列出来。

归属判断交给模型（llm.run("writeback")，在 llm_config.json 的 writeback 一步配，现为 sonnet；提示词 prompts/writeback.md，每次把还没问过的条目一起问）：persons、subject 必须在人名清单里，category 必须在受控词表里，
  project 必须在对照表里，不合格的那条不写、记进问题清单。结果按「编号 + 正文指纹」缓存在 state.json 里，正文没变就不再问。
  待办行：主体由脚本按待办账本的「谁」定（本人写「我」，其余走认人规矩写人物页链接，认不出写原名），模型给的 persons 只决定这行写进哪些人物页；
  「谁」里表示不确定的括号（「阿梅（大概）」「阿梅(?)」，词表 WHO_UNSURE_WORDS）认人前先去掉（clean_who），去掉后认得出、模型又没归人的，按这个人补进 persons；「张三（客户）」这种身份备注括号不动；
  类别只能是 承诺/状态/付款/交付/账号权限/风险/其他，模型给了决策、否决、偏好就退回「状态」并记一笔问题，不丢整行（决策、否决、偏好只给 D 开头的决定行用）。
人物名册自动补齐（第 6 步，开关 skel/features.json 的 auto_person，默认关）：打开后，报告「没对上的人」里这两种会自动处理（要有名册文件，没有就不动；人物近况 F 行里没对上的人也走这套，见上面「近况」一段）：
  名册里有他、缺人物主页 → 建最简主页 wiki/people/<名字>人物与资料整理.md（frontmatter、一句「是谁（待补）」、空的事件账本表加锚点），回填名册该人的 wiki_main（原来的候选页并进 merged_stems）；
  名册里也没有 → 先新增名册条目（p-编号顺延，status 待确认，sources.created 写清哪天、哪几条里出现），再建同样的主页。
  只对「像人名」的名字动（2 到 20 个字、不含斜杠、反斜杠、冒号、星号、问号、引号、尖括号、竖线、方括号、# 和 ^、不是 wxid、不是「对方」「客户」这类泛称、不含群、公司、平台一类的字；待办账本里「谁」那一栏的自由文字，名册里没有就不新建）。
  名册写入加锁（同写人物页的 wiki_lock 单页锁）、原子替换、回读核对；--dry-run 只在报告的「人物名册自动补齐」一节写「将会做什么」，不写名册、不建页。
敏感值：写进任何页之前按格式扫一遍（sk-、ghp_、长串十六进制或 base64、密码、验证码、卡号、身份证号），扫到就换成「（敏感值不写）」并记进问题清单。手机号、邮箱不扫、原样写（本人 2026-10-21）。

同一天重跑不出重复行：状态记在 <时间线>/写回/state.json（每天写过哪些编号、写在哪些页、归属缓存）；重跑时按行尾 <!--pr:编号--> 找到原来那行替换；
  某天这次的决定比上次少了，多出来的旧 D 编号行删掉（只删我们标记过的行）；state 里记着写过、页里却找不到那行（被人改过），就新加一行并记一笔；
  已经被月归档挪走的行（归档页里有这个编号）不再加回来。
硬保险：每页写之前和写之后各算一次「去掉我们三种标记块（和决策账本里我们的行）以后的全文」指纹（忽略空行），不相等就放弃写这一页、记问题；
  写完回读再核一次，不对就把原内容放回去。写每一页前用 scripts/wiki_lock.py 加锁（照 scripts/wiki_save.py 的 page_lock），写完放锁。

归档（防止人物页越写越大，规划 3.5）：我们块里的账本行只留 ARCHIVE_KEEP_DAYS（90）天，更早的按月挪到 wiki/meta/archives/ledgers/personal-record/<页名>/YYYY-MM.md
  （scripts/wiki_ledger_archive.py 的 archive_block_rows），主页块「往期摘要」加指针；每月 1 日先归档，再给「已归档、整月都过了保留期、却还没有总结句」的月份让模型读归档页写一句补上。什么都不删。

每次跑完写一份给人看的报告 <时间线>/写回/<D>.md（dry-run 写在 dryrun/<时间>/ 里）：写了哪些行到哪些页、没对上的人、问题清单、跳过了什么。
外接盘不在（<时间线>目录不存在）就整个跳过，退出码 2。退出码：0 正常（有问题清单也算正常），1 出错，2 外接盘不在，4 等心跳会话回答模型（llm 的 file 后端，同 understand.py）。

测试：skel/test_writeback.py（临时目录造假的时间线和假的 wiki，模型用假函数）、tests/test_wiki_ledger_archive.py（归档脚本）。
环境变量（只给测试和换机器用）：SKEL_TL_ROOT / SKEL_UNDERSTAND_ROOT / SKEL_LEDGER（同整理骨架）、SKEL_WB_VAULT（知识库根）、SKEL_WB_MAP（项目对照表）、SKEL_WB_WECHAT_NAMES（微信人名对照）、
SKEL_WB_WECHAT_SUMMARY（微信逐人摘要目录，默认 <个人记录>/微信/摘要）、SKEL_WB_WECHAT_RAW（微信原始消息目录，默认 <个人记录>/微信/原料）、SKEL_REGISTRY（人物名册文件；off = 当没有名册）。试跑：--features person_facts,auto_person,person_profile（或环境变量 SKEL_FEATURES=…）。钱表和账户表读 <知识库>/data/money/money.jsonl、data/accounts/accounts.jsonl（SKEL_MONEY=off 当没有，SKEL_MONEY_DIR 换目录）。
"""
import argparse
import contextlib
import datetime as dt
import difflib
import hashlib
import importlib.util
import json
import os
import pathlib
import re
import stat
import sys
import tempfile
import time
import unicodedata

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
os.environ.setdefault("PHONE_ID", "main")
import prconfig  # noqa: E402
from portable import fcntl  # noqa: E402  跨平台：Windows 上用 msvcrt 实现同样的 flock
from skel import features  # noqa: E402
from skel import ledger as L  # noqa: E402
from skel import llm  # noqa: E402
from skel import money as money_tables  # noqa: E402
from skel import registry  # noqa: E402
from tl import core  # noqa: E402

PROMPT = os.path.join(HERE, "prompts", "writeback.md")
PROMPT_FACTS = os.path.join(HERE, "prompts", "writeback_facts.md")
MAP_PATH = prconfig.path("paths.projects_file")          # 项目对照表（个人数据、不进仓库）；默认 <时间线>/writeback_map.json，没有这个文件 = 空表

MIN_SINCE = "2026-10-14"            # 待办只取 since 不早于这天的（写回上线前的账本不补）
NOW_DAYS = 7                        # 「现在」块、项目页「最近 7 天相关」看多少天
ARCHIVE_KEEP_DAYS = 90              # 人物页账本块里的行留多少天，更早的按月挪走
DECISION_PAGE = "wiki/people/用户本人决策与偏好账本.md"
PEOPLE_DIR = "wiki/people"
MAIN_SUFFIX = "人物与资料整理"
OLD_SUFFIXES = ("微信事件账本", "微信时间线", "人物候选记录")
CATS = ("决策", "承诺", "否决", "偏好", "状态", "付款", "交付", "账号权限", "部署", "验证", "风险", "其他")
TODO_CATS = ("承诺", "状态", "付款", "交付", "账号权限", "风险", "其他")      # 待办行只能用这几个；决策、否决、偏好只给「决定」行用（待办变成「不做了」不等于本人否决了一件事）
TODO_CAT_FALLBACK = "状态"
ATTR_VER = "2"                      # 归属提示词/规则改版就加一，旧缓存自然失效，重新问
ALIAS_REQUIRED = ("决策", "付款", "账号权限")
STATUS_WORD = {"open": "未办", "waiting": "在等", "done": "已办", "dropped": "不做了"}
SENS_MASK = "（敏感值不写）"
GENERIC_NAMES = ("我", "本人", "用户", "电脑ai", "ai", "对方", "客户", "老板", "同事", "朋友", "同学", "家人", "大家", "别人", "某人", "无", "未知", "商家", "客服", "同伴", "群友", "群里")
NOT_PERSON_WORDS = ("群", "公司", "平台", "团队", "机构", "官方", "客服", "学校", "银行", "医院", "工作室", "大学")      # 带这些字的更像群、机构，不新建人物
BATCH = 40                          # 一次问模型的条目数上限
LINKS_NAME = "people-links"         # 日页「## 人」下面的人物页链接块（person_facts），不在人物页、项目页里出现；放进 BLOCK_NAMES 是为了块外指纹和标记检查对日页也管用
PROFILE_NAME = "profile"            # 人物页「档案」块（person_profile）：紧接在「现在」块后面
BLOCK_NAMES = ("now", "ledger", "recent7", LINKS_NAME, PROFILE_NAME)
PROFILE_DAYS = 90                   # 档案块里「钱」看多少天（没办完的不受限）
PROFILE_MONEY_MAX = 8               # 钱最多列几笔
PROFILE_ACCT_MAX = 10               # 账户最多列几个
PROFILE_ALIAS_MAX = 5
PROFILE_REL_MAX = 200               # 关系超过这么多字，在最后一个标点处断开，写「节选，全文见名册」
ANCHOR = "<!-- event-ledger:v1 -->"
LEDGER_HEADER = "| 时间 | 主体 | 事件 | 类别 | 证据 | 状态/下一步 | 检索别名 |"
LEDGER_SEP = "|---|---|---|---|---|---|---|"
SUMMARY_PREFIX = "往期摘要："
DEFAULT_SUMMARY = SUMMARY_PREFIX + "（还没有）"
# 网页待办由 ledger.web_new_id 生成，同一秒第 2 条起另有数字后缀。
ROW_ID_RE = re.compile(r"<!--pr:([DLF]\d{8}-\d+|LW\d{8}-\d{6}(?:-[1-9]\d*)?)-->")
DROW_RE = re.compile(r"^\s*\|.*<!--pr:D\d{8}-\d+-->")
HEADING_RE = re.compile(r"^(#{1,6})\s+\S")
PEOPLE_HEADING_RE = re.compile(r"^##\s+人\s*$")
DAYPAGE_DIR = "wiki/reflections/个人记录"
# ---- 人物近况（person_facts）
FACT_CATS = ("状态", "承诺", "付款", "风险", "其他")      # F 行只能用这几个
FACT_CAT_FALLBACK = "状态"
FACT_STATUS = "近况"
FACT_VER = "2"                      # 近况的核对规则/缓存格式改版就加一，旧缓存自然失效（提示词改了靠提示词指纹失效）。2：材料加了微信原始消息和录音转写，quote 先在原文里核
FACT_PER_PERSON = 4                 # 每人每天最多几条
FACT_NOW_DAYS = 30                  # 「现在」块的近况看多少天
FACT_NOW_MAX = 3
FACT_QUOTE_MIN, FACT_QUOTE_MAX = 6, 30      # 原文片段的字数（算字母、数字、汉字，不算标点空白）
FACT_TEXT_MAX = 160
FACT_DUP_SIM = 0.6                  # 和当天 D/L 文字这么像就当重复
FACT_PRIOR_SIM = 0.7                # 和同一个人页上近 FACT_PRIOR_DAYS 天里更早的 F 行文字这么像，就当是同一件事又说了一遍（事实没变不再写一行）
FACT_PRIOR_DAYS = 30
FACT_SELF = ("我", "本人", "用户")                  # 再加配置里的 owner.name / owner.aliases（owner_names()）
FACT_SRC_WORDS = ("微信", "录音", "电脑")                  # 证据列里标的来源
FACT_EV_SUM = "（据整理摘要）"                              # quote 只在整理出的摘要里找得到、原始消息和录音转写里找不到时，证据列写这个，不加「」
FACT_WX_TOTAL = 20000               # 给模型的微信原始消息总字数上限（超了的会话整个不给，记一笔）
FACT_WX_CHAT = 5000                 # 一个会话最多给多少字（超了只给前面的，记一笔）
FACT_WX_MSG = 400                   # 一条消息最多给多少字（本人发的长文、申诉信之类只给开头；超过的后面写「（后略）」，核对 quote 也只认给出去的部分）
FACT_REC_TOTAL = 9000               # 给模型的录音转写总字数上限（各窗口按需要分：短的窗口用不完的份额让给长的）。2026-10-22 从 8000 放宽
FACT_REC_WINDOW = 3000              # 一个录音窗口最多给多少字（原 2500）
FACT_REC_FLOOR = 800                # 一个窗口至少给多少字（窗口本身不到这么长就全给）
REC_STEP_RANGE = (3, 6)             # 录音窗口放不下时按「线索」挑片段：整理的事里（05b threads 的 steps）落在窗口里、又和窗口里的人对得上的步骤时刻，前后各取几句
REC_NAME_RANGE = (1, 2)             # 句子里提到人名清单里的人
REC_CUE_RANGE = (1, 2)              # 自我介绍、工作收入、家人、搬家出差这类「和人有关」的话
REC_CLASS_W = (("步骤", 2), ("人名", 1), ("自述", 1))      # 三类线索分剩余字数的比例；哪一类没有线索，份额让给后面的
REC_GAP = "……（此处省略 {n} 句）"
REC_CUE_STRONG = re.compile(r"我叫|我姓|自我介绍|大家好|担任|[我咱].{0,4}(?:在|于).{0,12}(?:工作|上班|任职)|我(?:现在|目前)?(?:是|在)(?:做|从事|负责)|(?:之前|以前|原来|目前|现在|最近).{0,6}(?:做|从事|负责|创业)")
REC_CUE_WEAK = re.compile(r"工资|月薪|年薪|收入|薪水|老婆|老公|媳妇|女朋友|男朋友|儿子|女儿|孩子|父母|妈妈|爸爸|搬家|搬到|出差|离职|辞职|入职|跳槽|创业|结婚|离婚|怀孕|买房|买车|住院|手术|确诊|手机号|微信号|邮箱")
REC_UNRELATED_WHO = ("电脑 AI", "电脑AI", "电脑", "本人", "参加者", "无", "AI")      # 事件的 who 只有这些，说明不是在讲某个具体的人，步骤不当线索
FACT_REC_MIN_CONF = ("确定", "大概")  # 05b「录音里认出的人」只取这两档的窗口；「猜的」不给
FACT_REC_SKIP = ("无真人", "自语", "自称", "推销", "外放", "来源不明", "没有依据")      # 这几类不是「和某个人的对话」，窗口不给
WX_RAW_KINDS = ("text", "voice", "quote")                # 微信原始消息里取这几种有文字的（语音是转写）
CST = dt.timezone(dt.timedelta(hours=8))                # 个人记录的时刻都是东八区
REC_LINE_RE = re.compile(r"^(\d\d):(\d\d):(\d\d) \[([^\]]*)\] (.*)$")
WX_KEEP = ("1", "2", "5", "6")      # 微信逐人摘要每个小节只留这几块：时间和对象、发生了什么、出现的人、拿不准的地方（3、4 是本人的候选决定和待办，7 是线索，已经重复）
ANCHOR_RE = re.compile(r"^\s*<!--\s*event-ledger:v1\s*-->\s*$")
FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})")


def log(msg):
    core.log(msg)


def owner_names():
    """本人的名字和自称（配置 owner.name / owner.aliases）；没配 = 空集合。写回里「谁」是本人时主体写「我」。"""
    out = set()
    for key in ("owner.name", "owner.aliases"):
        v = prconfig.get(key, "" if key == "owner.name" else [])
        for x in ([v] if isinstance(v, str) else (v or [])):
            if isinstance(x, str) and x.strip() and prconfig.PLACEHOLDER not in x:
                out.add(x.strip())
    return out


# ================================================================ 路径
def vault_root():
    return os.environ.get("SKEL_WB_VAULT") or core.VAULT


def wb_dir():
    return os.path.join(core.TL_ROOT, "写回")


def state_path():
    return os.path.join(wb_dir(), "state.json")


def und_root():
    return core.understand_root()


def people_json_path():
    return os.path.join(core.TL_ROOT, "people.json")


def wechat_names_path():
    return os.environ.get("SKEL_WB_WECHAT_NAMES") or os.path.join(os.path.dirname(core.PHONES), "微信", "人名对照.json")


def map_path():
    return os.environ.get("SKEL_WB_MAP") or MAP_PATH


_VAULT_MODS = {}


def vault_module(name):
    """加载 <知识库>/scripts/<name>.py（wiki_lock、wiki_ledger_archive），按文件路径加载，不改 sys.path。
    知识库里没有这个脚本（不是作者那样的库）返回 None：加锁退回自带的简单锁，归档这一步跳过。"""
    if name not in _VAULT_MODS:
        p = os.path.join(core.VAULT, "scripts", name + ".py") if core.VAULT else ""
        if not p or not os.path.isfile(p):
            _VAULT_MODS[name] = None
        else:
            spec = importlib.util.spec_from_file_location("wb_vault_" + name, p)
            mod = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = mod
            spec.loader.exec_module(mod)
            _VAULT_MODS[name] = mod
    return _VAULT_MODS[name]


# ================================================================ 敏感值
SENS = [
    ("密钥(sk-)", re.compile(r"\bsk-[A-Za-z0-9_\-]{8,}"), None),
    ("密钥(ghp_)", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{8,}"), None),
    ("密钥(github_pat)", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{8,}"), None),
    ("十六进制长串", re.compile(r"(?<![A-Za-z0-9])[A-Fa-f0-9]{32,}(?![A-Za-z0-9])"), None),
    ("长串密钥", re.compile(r"(?<![A-Za-z0-9+/=_\-])(?=[A-Za-z0-9+/=_\-]*[A-Za-z])(?=[A-Za-z0-9+/=_\-]*\d)[A-Za-z0-9+/=_\-]{40,}(?![A-Za-z0-9+/=_\-])"), None),
    ("密码", re.compile(r"((?:密码|口令|password|passwd|pwd)\s*(?:是|为|:|：|=)\s*)([^\s，。；;,、）)」]+)", re.I), 2),
    ("验证码", re.compile(r"(验证码[^\d\n]{0,12})(\d{4,8})(?!\d)"), 2),
    ("验证码", re.compile(r"(?<!\d)(\d{4,8})([^\d\n]{0,12}验证码)"), 1),
    ("身份证号", re.compile(r"(?<!\d)\d{17}[\dXx](?![\dXx])"), None),
    ("卡号", re.compile(r"(?<!\d)\d{16,19}(?!\d)"), None),
]


def scrub(text):
    """按格式扫一遍敏感值，换成「（敏感值不写）」。返回 (新文字, [命中的种类])。"""
    s = str(text or "")
    kinds = []
    for kind, rx, grp in SENS:
        def rep(m, grp=grp):
            if grp is None:
                return SENS_MASK
            return m.group(0).replace(m.group(grp), SENS_MASK, 1) if grp == 1 else m.group(1) + SENS_MASK
        new, n = rx.subn(rep, s)
        if n:
            kinds.append(kind)
            s = new
    return s, kinds


# ================================================================ 单元格和时间
def cell(s):
    """表格单元格里的自由文字：不能有裸的 |、换行；不让文字里的 [[ ]] 和 HTML 注释冒充我们的链接和标记。"""
    s = str(s if s is not None else "")
    s = s.replace("|", "｜").replace("\r", " ").replace("\n", " ").replace("\t", " ")
    s = s.replace("[[", "［［").replace("]]", "］］").replace("<!--", "＜!--").replace("-->", "--＞")
    return re.sub(r" {2,}", " ", s).strip()


def hhmm_of(s):
    m = re.search(r"(?<!\d)(\d{1,2}):(\d{2})", str(s or ""))
    if m and int(m.group(1)) < 24 and int(m.group(2)) < 60:
        return f"{int(m.group(1)):02d}:{m.group(2)}"
    return ""


def parse_time(raw, day):
    """决定的 time → (YYYY-MM-DD, 'HH:MM' 或 '')。空 = 只知道是这一天；换算不出来（「傍晚」「下周」之类）返回 None。
    认：HH:MM、HH:MM:SS、MM-DD HH:MM、YYYY-MM-DD HH:MM。"""
    s = str(raw or "").strip()
    if not s:
        return day, ""
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})(?:[ T]+(\d{1,2}:\d{2})(?::\d{2})?)?", s)
    if m:
        try:
            dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}", hhmm_of(m.group(4) or "")
    m = re.fullmatch(r"(\d{1,2})-(\d{1,2})(?:[ T]+(\d{1,2}:\d{2})(?::\d{2})?)?", s)
    if m:
        y = int(day[:4])
        try:
            d = dt.date(y, int(m.group(1)), int(m.group(2)))
            if d > dt.date.fromisoformat(day):
                d = dt.date(y - 1, int(m.group(1)), int(m.group(2)))
        except ValueError:
            return None
        return d.isoformat(), hhmm_of(m.group(3) or "")
    m = re.fullmatch(r"(\d{1,2}:\d{2})(?::\d{2})?", s)
    if m and hhmm_of(s):
        return day, hhmm_of(s)
    return None


def close_note(item):
    """已办、不做了的待办：账本里最后一条同状态记录的说明（「本人说账号成本不用管了」）。超过 60 字在 60 字内最后一个逗号处断开，不留半句。"""
    for h in reversed(item.get("history") or []):
        if isinstance(h, dict) and h.get("status") == item.get("status") and str(h.get("note") or "").strip():
            n = re.sub(r"\s+", " ", str(h["note"]).strip()).rstrip("。")
            if len(n) > 60:
                cut = max(n.rfind(c, 0, 60) for c in "，；,;")
                n = n[:cut] if cut > 0 else n
            return n
    return ""


def mmdd(d):
    d = str(d or "")
    return d[5:10] if re.match(r"\d{4}-\d{2}-\d{2}", d) else d


def day_link(d):
    return f"[[{d} 个人记录]]"


def short_quote(q, n=20):
    q = " ".join(str(q or "").split()).replace("「", "").replace("」", "")
    return q[:n].rstrip()


def sha(s):
    return hashlib.sha1(str(s).encode("utf-8")).hexdigest()


def extract_json(text):
    t = (text or "").strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
    err = "没有花括号"
    for cand in (t, t[t.find("{"): t.rfind("}") + 1] if "{" in t else ""):
        try:
            v = json.loads(cand)
            if isinstance(v, dict):
                return v
            err = "顶层不是对象"
        except ValueError as e:
            err = str(e)
    raise ValueError(f"{err}；开头 {t[:60]!r}")


# ================================================================ Markdown 结构：行、标记块、位置、指纹
def split_text(text):
    """→ (行列表, 换行符)；换行符混用返回 (None, None)，这种页面不碰。"""
    if "\r" in text:
        if text.count("\r\n") != text.count("\n") or text.count("\r") != text.count("\r\n"):
            return None, None
        return text.replace("\r\n", "\n").split("\n"), "\r\n"
    return text.split("\n"), "\n"


def fence_mask(lines):
    """代码围栏里的行 = True（围栏里的标题、标记不算数）。"""
    mask = [False] * len(lines)
    fence = None
    for i, line in enumerate(lines):
        if fence:
            mask[i] = True
            if re.fullmatch(r"\s*" + re.escape(fence[0]) + "{" + str(fence[1]) + r",}\s*", line):
                fence = None
            continue
        m = FENCE_RE.match(line)
        if m:
            fence = (m.group(1)[0], len(m.group(1)))
            mask[i] = True
    return mask


def marker(name, which):
    return f"<!-- personal-record:{name}:{which} -->"


def find_blocks(lines, mask):
    """→ ({块名: (开始行, 结束行)}, [错误])。标记必须独占一行、各一个、开始在结束前面。"""
    found, errs = {}, []
    for name in BLOCK_NAMES:
        st, en = marker(name, "start"), marker(name, "end")
        ss = [i for i, line in enumerate(lines) if not mask[i] and line.strip() == st]
        es = [i for i, line in enumerate(lines) if not mask[i] and line.strip() == en]
        if sum(1 for line in lines if line.strip() in (st, en)) != len(ss) + len(es):
            errs.append(f"{name} 块的标记落在代码围栏里")
            continue
        if not ss and not es:
            continue
        if len(ss) != 1 or len(es) != 1 or ss[0] > es[0]:
            errs.append(f"{name} 块的标记不完整或重复（开始 {len(ss)} 个、结束 {len(es)} 个）")
            continue
        found[name] = (ss[0], es[0])
    return found, errs


def fingerprint(text):
    """去掉我们三种标记块（和决策账本里行尾带 <!--pr:D…--> 的行）以后的全文指纹，忽略空行和事件账本锚点行（决策账本主表锚点丢了会补回，见 edit_decision_page）。
    写页前后各算一次，不相等 = 写到了标记外面，放弃这一页。"""
    lines, _ = split_text(text)
    if lines is None:
        lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    mask = fence_mask(lines)
    blocks, _ = find_blocks(lines, mask)
    skip = set()
    for s, e in blocks.values():
        skip.update(range(s, e + 1))
    kept = [line for i, line in enumerate(lines) if i not in skip and not DROW_RE.match(line) and line.strip() and not ANCHOR_RE.match(line)]
    return hashlib.sha256("\n".join(kept).encode("utf-8")).hexdigest()


def is_open_marker(line):
    """独占一行的 HTML 注释，且是「开始」那种（不是 <!-- /xxx -->、不是 …-end、不是我们自己的标记和事件账本锚点）。"""
    m = re.match(r"^\s*<!--\s*(?!/)([^>]*?)-->\s*$", line)
    if not m:
        return False
    t = m.group(1).strip()
    if not t or t.startswith("personal-record:") or t.startswith("event-ledger:"):
        return False
    return not re.search(r"(?:^|[-:\s_])end$", t)


def attached_start(lines, idx):
    """标题上面紧挨着的「开始」标记（别人的块是 <!-- 开始 --> 紧接 ## 标题）要一起算，我们插在它们前面，免得插进别人块的中间。"""
    j = idx
    while j - 1 >= 0 and is_open_marker(lines[j - 1]):
        j -= 1
    return j


def frontmatter_end(lines):
    if lines and lines[0].strip() == "---":
        for k in range(1, len(lines)):
            if lines[k].strip() == "---":
                return k + 1
    return 0


def place_top(lines, mask, ours, blocks=None):
    """「现在」块的位置：第一个 `## ` 标题前面（标题上面紧挨着的开始标记一起算）；没有 `## ` 就放正文末尾
    （已经有我们的账本块就放在它前面，其次是页尾）。我们自己的块里的标题不算。"""
    for i in range(frontmatter_end(lines), len(lines)):
        if mask[i] or i in ours:
            continue
        if re.match(r"^##(?!#)\s+\S", lines[i]):
            return ("before", attached_start(lines, i))
    if blocks and "ledger" in blocks:
        return ("before", blocks["ledger"][0])
    return place_tail(lines, mask, ours)


def place_tail(lines, mask, ours):
    """页尾块的位置。页尾最后一节里有事件账本表（有人往表尾追加行）→ 放在那一节标题前面（连同它的父标题、开始标记），
    免得别人追加到我们块后面、打乱他们的表；否则放在最后一个非空行后面。"""
    end = len(lines)
    while end > 0 and not lines[end - 1].strip():
        end -= 1
    heads = [i for i in range(end) if not mask[i] and i not in ours and HEADING_RE.match(lines[i])]
    if not heads:
        return ("end", end)
    h = heads[-1]
    if not any(not mask[j] and j not in ours and ANCHOR_RE.match(lines[j]) for j in range(h, end)):
        return ("end", end)
    level = len(HEADING_RE.match(lines[h]).group(1))
    while True:
        k = h - 1
        while k >= 0 and not lines[k].strip():
            k -= 1
        if k >= 0 and k in heads and len(HEADING_RE.match(lines[k]).group(1)) < level:
            h, level = k, len(HEADING_RE.match(lines[k]).group(1))
            continue
        break
    return ("before", attached_start(lines, h))


def insert_block(lines, place, block):
    mode, idx = place
    pre, post = lines[:idx], lines[idx:]
    if mode == "end":
        add = ([""] if pre and pre[-1].strip() else []) + block
        return pre + add + (post if post else [""])
    return pre + ([""] if pre and pre[-1].strip() else []) + block + [""] + post


# ================================================================ 账本表的行
def first_cell(row):
    return row.strip().lstrip("|").split("|", 1)[0].strip()


def row_id(row):
    m = ROW_ID_RE.search(row)
    return m.group(1) if m else ""


def tkey(row):
    m = re.match(r"(\d{4}-\d{2}-\d{2})(?:\s+(\d{2}:\d{2}))?", first_cell(row))
    return (m.group(1) + " " + (m.group(2) or "00:00")) if m else ""


def insert_pos(rows, row):
    """新行的位置：我们的行（带 <!--pr:--> 的）按时间倒序，新的在上；插在第一个比它旧的前面，没有就接在我们最后一行后面，一行都没有就放最上面。"""
    nk, nid = tkey(row), row_id(row)
    last = None
    for i, r in enumerate(rows):
        rid = row_id(r)
        if not rid:
            continue
        last = i
        rk = tkey(r)
        if rk < nk or (rk == nk and rid > nid):
            return i
    return 0 if last is None else last + 1


def upsert_row(rows, rid, row, known_here, archived, notes, problems):
    """按编号找原来那行替换；找不到：state 记着写过 → 先看有没有被月归档挪走，没有就新加并记一笔；没写过 → 新加。"""
    idxs = [i for i, r in enumerate(rows) if row_id(r) == rid]
    if idxs:
        for extra in reversed(idxs[1:]):
            del rows[extra]
            problems.append((rid, f"页里有重复的 {rid} 行，删掉了多的"))
        i = idxs[0]
        if rows[i] == row:
            notes.append(("same", rid))
        else:
            rows[i] = row
            notes.append(("replaced", rid))
        return
    if known_here and archived(rid):
        notes.append(("archived", rid))
        return
    if known_here:
        problems.append((rid, f"state 里记着写过 {rid}，页里找不到原来那行（被人改过？），新加了一行"))
    rows.insert(insert_pos(rows, row), row)
    notes.append(("new", rid))


def delete_rows(rows, rid, notes):
    n = 0
    for i in reversed(range(len(rows))):
        if row_id(rows[i]) == rid:
            del rows[i]
            n += 1
    if n:
        notes.append(("deleted", rid))


# ================================================================ 块的渲染和解析
def person_short(name_base):
    """页名去掉后缀后的第一段（「吴洋（名校硕士创业）」→「吴洋」），用在块标题里。"""
    return re.split(r"[-（( ]", name_base.strip(), maxsplit=1)[0] or name_base


def render_ledger_block(short, summary, rows):
    return [marker("ledger", "start"), f"## 事件账本（个人记录·{short}）", summary or DEFAULT_SUMMARY, ANCHOR, LEDGER_HEADER, LEDGER_SEP,
            *rows, marker("ledger", "end")]


def parse_ledger_block(lines, s, e):
    summary, rows, hdr = None, [], 0
    for line in lines[s + 1:e]:
        if line.startswith(SUMMARY_PREFIX):
            summary = line
        elif line.startswith("|"):
            if hdr < 2 and (hdr == 0 or re.match(r"^\|\s*:?-", line)):
                hdr += 1
                continue
            rows.append(line)
    return summary, rows


def render_now_block(today, anchor_day, hanging, decided, old_links, facts=None):
    head = [marker("now", "start"), "## 现在（个人记录）",
            f"> 个人记录整理每晚自动更新，手改会被覆盖。最近一次：{today} 凌晨，整理到 {mmdd(anchor_day)}。"]
    body = []
    if not hanging and not decided:
        body.append("- 最近 7 天没有新的决定和挂着的事。")
    else:
        body.append("- 还挂着的：" + ("" if hanging else "没有"))
        body += ["  - " + x for x in hanging]
        body.append("- 最近 7 天定的：" + ("" if decided else "没有"))
        body += ["  - " + x for x in decided]
    if facts:                                     # person_facts 开着、最近 30 天有这个人的近况才有这一段
        body.append("- 近况：")
        body += ["  - " + x for x in facts]
    if old_links:
        body.append("- 更早的记录：" + "、".join(f"[[{x}]]" for x in old_links))
    return head + body + [marker("now", "end")]


def render_recent7_block(today, anchor_day, lines_):
    head = [marker("recent7", "start"), "## 个人记录·最近 7 天相关",
            f"> 个人记录整理每晚自动更新，手改会被覆盖。最近一次：{today} 凌晨，整理到 {mmdd(anchor_day)}。"]
    return head + (lines_ or ["- 最近 7 天没有相关的决定和待办。"]) + [marker("recent7", "end")]


# ================================================================ 人物页「档案」块（person_profile）：正本表里关于这个人的固定信息
def profile_between(d, pid):
    """钱表的一行是不是「这个人和本人之间」的往来（一头是他、一头是本人）。"""
    ends = {money_tables.pid_of(d.get("from")), money_tables.pid_of(d.get("to"))}
    return ends == {pid, money_tables.ME}


def profile_roles(a, pid):
    return [r for r, k in (("户主", "owner"), ("使用", "user"), ("出钱", "payer")) if money_tables.pid_of(a.get(k)) == pid]


def profile_has_rows(pid, tables):
    """钱表里有他和本人之间的往来，或账户表里有他的账户。tables = (钱的行, 账户的行) 或 None。"""
    if not tables or not pid:
        return False
    money, accts = tables
    return any(profile_between(d, pid) for d in money) or any(profile_roles(a, pid) for a in accts)


def profile_cut(text, limit):
    """超过 limit 字就在 limit 以内最后一个标点处断开（不留半句、不加省略号），断过的末尾写「（节选，全文见名册）」。"""
    t = " ".join(str(text or "").split())
    if len(t) <= limit:
        return t
    cut = max(t.rfind(c, 0, limit) for c in "；。，、;,")
    return t[:cut if cut >= limit // 3 else limit].rstrip("；。，、;, ") + "（节选，全文见名册）"


def profile_block(p, tables, today):
    """名册里一个人 p + 钱表和账户表 → (档案块的行（含标记；没有内容 = []）, 统计 dict)。
    名册：编号、名字、别名（最多 PROFILE_ALIAS_MAX 个）、和本人的关系（名册里有才写）；钱：他和本人之间近 PROFILE_DAYS 天的往来（没办完的不受天数限制），新的在上，最多 PROFILE_MONEY_MAX 笔，
    多了写「另有 N 笔，用 query.py 查」；账户：他是户主、使用者或出钱的。行的写法就是 query.py 一行一条的写法（money_line / account_line：数字已遮、卡只有尾号）。
    没有数据的项不写。p 是本人或系统（kind self / system）、没有编号或名字：不出块。"""
    stat = {"money": 0, "shown": 0, "accts": 0}
    if not p or p.get("kind") in ("self", "system") or not p.get("id") or not str(p.get("name") or "").strip():
        return [], stat
    pid, name = p["id"], str(p["name"]).strip()
    out = [f"- 编号：{pid}　名字：{name}"]
    al = [a for a in dict.fromkeys(str(x).strip() for x in p.get("aliases") or []) if a and a != name]
    if al:
        out.append("- 别名：" + "、".join(al[:PROFILE_ALIAS_MAX]) + (f"（共 {len(al)} 个，其余见名册）" if len(al) > PROFILE_ALIAS_MAX else ""))
    rel = profile_cut(p.get("relation"), PROFILE_REL_MAX)
    if rel:
        out.append("- 和本人的关系：" + rel)
    if tables:
        money, accts = tables
        cut = (dt.date.fromisoformat(today) - dt.timedelta(days=PROFILE_DAYS - 1)).isoformat()
        rows = sorted((d for d in money if profile_between(d, pid) and (str(d.get("date") or "") >= cut or money_tables.is_open_money(d))),
                      key=lambda d: (d.get("date") or "", d.get("time") or "", d["id"]), reverse=True)
        stat["money"], stat["shown"] = len(rows), min(len(rows), PROFILE_MONEY_MAX)
        if rows:
            out.append(f"- 钱（和本人之间近 {PROFILE_DAYS} 天，没办完的不限天数，共 {len(rows)} 笔）：")
            out += ["  - " + money_tables.money_line(d, full=True) for d in rows[:PROFILE_MONEY_MAX]]
            if len(rows) > PROFILE_MONEY_MAX:
                out.append(f"  - 另有 {len(rows) - PROFILE_MONEY_MAX} 笔，用 query.py 查（在 Daily Pilot 目录下运行 python3 scripts/skel/query.py --person {name}）")
        mine = [a for a in accts if profile_roles(a, pid)]
        stat["accts"] = len(mine)
        if mine:
            out.append(f"- 账户（他是户主、使用者或出钱的，共 {len(mine)} 个）：")
            out += ["  - " + money_tables.account_line(a, profile_roles(a, pid), full=True) for a in mine[:PROFILE_ACCT_MAX]]
            if len(mine) > PROFILE_ACCT_MAX:
                out.append(f"  - 另有 {len(mine) - PROFILE_ACCT_MAX} 个，用 query.py 查（在 Daily Pilot 目录下运行 python3 scripts/skel/query.py --person {name}）")
    return ([marker(PROFILE_NAME, "start"), "## 档案（个人记录）",
             "> 个人记录整理每晚按正本表自动生成，手改会被覆盖。正本：人物名册 data/people/registry.jsonl、钱 data/money/money.jsonl、账户 data/accounts/accounts.jsonl。",
             *out, marker(PROFILE_NAME, "end")], stat)


# ================================================================ 页面编辑（纯函数：旧文字 → 新文字）
class PageError(Exception):
    pass


def ours_lines(blocks):
    ours = set()
    for s, e in blocks.values():
        ours.update(range(s, e + 1))
    return ours


def split_foreign(old, new):
    """整块重写前，把别人写进我们块里的段落（以不是我们这块标题的「## 」开头，一直到我们的标题或块尾）拣出来 → (放块前的行, 放块后的行)。
    10-25 凌晨：「Pro中转切换」会话把「## 2026-10-24 旧站额度不够…」一节写在 recent7 的开始标记和我们的标题之间，整块重写把它删了，块外指纹查不到。"""
    own = next((x for x in new[1:] if x.startswith("## ")), None)
    body = old[1:-1]
    k = body.index(own) if own in body else None
    pre = body[:k] if k else []
    rest = body[k + 1:] if k is not None else body
    j = next((i for i, x in enumerate(rest) if x.startswith("## ") and x != own), None)
    post = rest[j:] if j is not None else []
    keep = lambda xs: xs if any(x.strip() for x in xs) else []
    return keep(pre), keep(post)


def put_block(lines, s, e, new, name, notes, problems):
    """lines[s:e+1] 换成 new；块里别人写的段落挪到块外（前面的放前面、后面的放后面），记一笔。"""
    pre, post = split_foreign(lines[s:e + 1], new)
    if pre or post:
        problems.append(("", f"{name} 块里有别人写的 {len(pre) + len(post)} 行（不是写回生成的），挪到块外保留：" + next(x for x in pre + post if x.strip())[:40]))
    while pre and not pre[-1].strip():
        pre = pre[:-1]
    if pre or post:
        notes.append((f"{name}_kept_foreign", [c for c in ("\n".join(pre), "\n".join(post)) if c.strip()]))       # 挪出去的原文：指纹保险拿掉它们再比
    return lines[:s] + (pre + [""] if pre else []) + new + ([""] + post if post else []) + lines[e + 1:]


def edit_person_page(text, spec):
    """人物页：账本块（行的增改删）+ 现在块。spec = {short, ledger:{upsert:{id:row}, delete:{id}, known:{id}, archived:fn}, now:[行]|None}。
    返回 (新文字, notes, problems)。块不存在就新建（账本块没有行可写时不新建）。"""
    lines, nl = split_text(text)
    if lines is None:
        raise PageError("换行符混用，不碰")
    mask = fence_mask(lines)
    blocks, errs = find_blocks(lines, mask)
    if errs:
        raise PageError("；".join(errs))
    notes, problems = [], []
    led = spec.get("ledger") or {}
    if led.get("upsert") or led.get("delete"):
        if "ledger" in blocks:
            s, e = blocks["ledger"]
            summary, rows = parse_ledger_block(lines, s, e)
        else:
            summary, rows = None, []
        for rid in sorted(led.get("delete") or ()):
            delete_rows(rows, rid, notes)
        for rid, row in sorted((led.get("upsert") or {}).items(), key=lambda kv: tkey(kv[1]), reverse=True):
            upsert_row(rows, rid, row, rid in (led.get("known") or ()), led.get("archived") or (lambda _r: False), notes, problems)
        if "ledger" in blocks or rows:
            new = render_ledger_block(spec["short"], summary, rows)
            if "ledger" in blocks:
                s, e = blocks["ledger"]
                lines = lines[:s] + new + lines[e + 1:]
            else:
                lines = insert_block(lines, place_tail(lines, mask, ours_lines(blocks)), new)
            mask = fence_mask(lines)
            blocks, errs = find_blocks(lines, mask)
            if errs:
                raise PageError("；".join(errs))
    if spec.get("now"):
        if "now" in blocks:
            s, e = blocks["now"]
            lines = put_block(lines, s, e, spec["now"], "now", notes, problems)
        else:
            lines = insert_block(lines, place_top(lines, mask, ours_lines(blocks), blocks), spec["now"])
        notes.append(("now", ""))
    prof = spec.get("profile")                    # None = 不管（开关关）；[] = 这个人没有档案，已有的块删掉；有内容 = 写
    if prof is not None:
        mask = fence_mask(lines)
        blocks, errs = find_blocks(lines, mask)
        if errs:
            raise PageError("；".join(errs))
        if prof:
            if PROFILE_NAME in blocks:
                s, e = blocks[PROFILE_NAME]
                if lines[s:e + 1] == prof:
                    notes.append(("profile_same", ""))
                else:
                    lines = lines[:s] + prof + lines[e + 1:]
                    notes.append(("profile", ""))
            else:
                if "now" in blocks:                 # 紧接在「现在」块后面
                    e = blocks["now"][1]
                    lines = lines[:e + 1] + [""] + prof + lines[e + 1:]
                else:                               # 页上没有「现在」块（名册里有、钱或账户表里有他，但写回没写过他的页）：放在「现在」块本来的位置
                    lines = insert_block(lines, place_top(lines, mask, ours_lines(blocks), blocks), prof)
                notes.append(("profile_new", ""))
        elif PROFILE_NAME in blocks:
            s, e = blocks[PROFILE_NAME]
            del lines[s:e + 1]
            if 0 < s < len(lines) and not lines[s - 1].strip() and not lines[s].strip():
                del lines[s]
            notes.append(("profile_deleted", ""))
    return nl.join(lines), notes, problems


def edit_project_page(text, block):
    """项目页：页尾一块 recent7，整块重写；没有且没内容（block 为 None）就不动。"""
    lines, nl = split_text(text)
    if lines is None:
        raise PageError("换行符混用，不碰")
    mask = fence_mask(lines)
    blocks, errs = find_blocks(lines, mask)
    if errs:
        raise PageError("；".join(errs))
    if block is None:
        return text, [], []
    notes, problems = [("recent7", "")], []
    if "recent7" in blocks:
        s, e = blocks["recent7"]
        lines = put_block(lines, s, e, block, "recent7", notes, problems)
    else:
        lines = insert_block(lines, place_tail(lines, mask, ours_lines(blocks)), block)
    return nl.join(lines), notes, problems


def edit_day_page(text, line):
    """日页：「## 人」标题紧接着的人物页链接块（person_facts）。line 是 `人物页：[[…]]、[[…]]` 一行；空 = 这天没有对上的人（块已有就删掉，没有就不动）。
    只动我们的块（块外指纹由 guarded_edit 把关）。日页没有「## 人」标题且没有现成的块 → 不写，记一笔。"""
    lines, nl = split_text(text)
    if lines is None:
        raise PageError("换行符混用，不碰")
    mask = fence_mask(lines)
    blocks, errs = find_blocks(lines, mask)
    if errs:
        raise PageError("；".join(errs))
    block = [marker(LINKS_NAME, "start"), line, marker(LINKS_NAME, "end")]
    if LINKS_NAME in blocks:
        s, e = blocks[LINKS_NAME]
        if not line:
            return nl.join(lines[:s] + lines[e + 1:]), [("deleted", LINKS_NAME)], []
        if lines[s:e + 1] == block:
            return text, [("same", LINKS_NAME)], []
        return nl.join(lines[:s] + block + lines[e + 1:]), [("replaced", LINKS_NAME)], []
    if not line:
        return text, [], []
    h = next((i for i, ln in enumerate(lines) if not mask[i] and PEOPLE_HEADING_RE.match(ln)), None)
    if h is None:
        return text, [("noheading", LINKS_NAME)], [("", "日页里没有「## 人」标题，没写人物页链接")]
    return nl.join(lines[:h + 1] + block + lines[h + 1:]), [("new", LINKS_NAME)], []


DECISION_SECTION_RE = re.compile(r"^##\s+事件账本\s*$")


def is_table_head(lines, h):
    return h + 1 < len(lines) and "|" in lines[h] and re.match(r"^\s*\|?[\s:|-]+\|[\s:|-]*$", lines[h + 1]) is not None


def decision_table_head(lines, mask):
    """「## 事件账本」一节里第一张表的表头行号；没有这一节、或这一节到下一个标题前没有表，返回 None。"""
    for i, line in enumerate(lines):
        if mask[i] or not DECISION_SECTION_RE.match(line):
            continue
        for h in range(i + 1, len(lines)):
            if not mask[h] and re.match(r"^#{1,3}\s", lines[h]):
                return None
            if not mask[h] and is_table_head(lines, h):
                return h
        return None
    return None


def edit_decision_page(text, spec):
    """本人决策账本：在第一张事件账本表里增改删我们的行。别人的行一行不碰。spec = {upsert:{id:row}, delete:{id}, known:{id}, archived:fn}。"""
    lines, nl = split_text(text)
    if lines is None:
        raise PageError("换行符混用，不碰")
    mask = fence_mask(lines)
    notes, problems = [], []
    # 表按「## 事件账本」一节找，不按第一个锚点：10-20 发现主表锚点被换成了空行，取 anchors[0] 就静默写进了后面的「回填」老表，
    # 一连几晚的新决定都落错表、query.py 读不到。锚点丢了就补回去（只补这一行，表里别人的行不动）
    h = decision_table_head(lines, mask)
    if h is None:
        anchors = [i for i, line in enumerate(lines) if not mask[i] and ANCHOR_RE.match(line)]
        if not anchors:
            raise PageError("页里没有「## 事件账本」一节，也没有事件账本锚点")
        h = anchors[0] + 1
        while h < len(lines) and not lines[h].strip():
            h += 1
        if not is_table_head(lines, h):
            raise PageError("第一个锚点后面不是表格")
    else:
        p = h - 1
        while p >= 0 and not lines[p].strip():
            p -= 1
        if p < 0 or not ANCHOR_RE.match(lines[p]):
            if p + 1 < h:                         # 锚点被换成的空行原地填回
                lines[h - 1] = ANCHOR
            else:
                lines.insert(h, ANCHOR)
                h += 1
            problems.append(("", "「事件账本」主表的锚点不见了，补回去了"))
    t0 = h + 2
    t1 = t0
    while t1 < len(lines) and lines[t1].lstrip().startswith("|"):
        t1 += 1
    # 我们的行在整页里按编号找（可能被别人挪过位置），删除和替换都在原地做
    for rid in sorted(spec.get("delete") or ()):
        for i in reversed(range(len(lines))):
            if lines[i].lstrip().startswith("|") and row_id(lines[i]) == rid:
                del lines[i]
                if i < t1:
                    t1 -= 1
                notes.append(("deleted", rid))
    for rid, row in sorted((spec.get("upsert") or {}).items(), key=lambda kv: tkey(kv[1]), reverse=True):
        idxs = [i for i, line in enumerate(lines) if line.lstrip().startswith("|") and row_id(line) == rid]
        if idxs:
            for extra in reversed(idxs[1:]):
                del lines[extra]
                if extra < t1:
                    t1 -= 1
                problems.append((rid, f"页里有重复的 {rid} 行，删掉了多的"))
            if lines[idxs[0]] == row:
                notes.append(("same", rid))
            else:
                lines[idxs[0]] = row
                notes.append(("replaced", rid))
            continue
        known = rid in (spec.get("known") or ())
        if known and (spec.get("archived") or (lambda _r: False))(rid):
            notes.append(("archived", rid))
            continue
        if known:
            problems.append((rid, f"state 里记着写过 {rid}，页里找不到原来那行（被人改过？），新加了一行"))
        region = lines[t0:t1]
        pos = t0 + insert_pos(region, row)
        lines.insert(pos, row)
        t1 += 1
        notes.append(("new", rid))
    return nl.join(lines), notes, problems


# ================================================================ 写页：加锁、指纹、原子替换
@contextlib.contextmanager
def page_lock(root, relative, wait=20.0):
    """照 scripts/wiki_save.py 的 page_lock：用 wiki_lock 的单页锁，被别人占着就等一会儿。"""
    wl = vault_module("wiki_lock")
    if wl is None:                       # 知识库里没有 wiki_lock.py：用自带的简单锁（只防 Daily Pilot 自己的两个写回同时写同一页）
        with _simple_page_lock(root, relative, wait):
            yield
        return
    meta, locks = wl.ensure_dirs(pathlib.Path(root))
    deadline = time.time() + wait
    while True:
        try:
            with wl.meta_lock(meta):
                if wl.lock_path(locks, relative).exists():
                    raise wl.LockError(f"lock held: {relative}", wl.EXIT_LOCK_HELD)
                wl.acquire_locked(locks, relative, 3600)
                owned = wl.read_record(wl.lock_path(locks, relative))
            break
        except wl.LockError:
            if time.time() > deadline:
                raise
            time.sleep(0.3)
    try:
        yield
    finally:
        with wl.meta_lock(meta):
            if wl.read_record(wl.lock_path(locks, relative)) == owned:
                wl.release_locked(locks, relative)


@contextlib.contextmanager
def _simple_page_lock(root, relative, wait=20.0, stale=3600):
    """没有知识库自带的 wiki_lock 时的单页锁：<状态目录>/locks/ 下按页建一个目录当锁（mkdir 是原子的），超过 stale 秒当过期。"""
    key = hashlib.sha1((os.path.abspath(str(root)) + "\0" + relative).encode("utf-8")).hexdigest()[:20]
    base = os.path.join(prconfig.path("paths.state_dir"), "locks")
    os.makedirs(base, exist_ok=True)
    lock = os.path.join(base, f"wb-{key}.lock")
    deadline = time.time() + wait
    while True:
        try:
            os.mkdir(lock)
            break
        except FileExistsError:
            try:
                if time.time() - os.path.getmtime(lock) > stale:
                    os.rmdir(lock)
                    continue
            except OSError:
                pass
            if time.time() > deadline:
                raise RuntimeError(f"lock held: {relative}")
            time.sleep(0.3)
    try:
        yield
    finally:
        try:
            os.rmdir(lock)
        except OSError:
            pass


def atomic_write(path, before, after):
    """替换前再核一次文件没被别人改过；保留原权限。"""
    tmp = None
    try:
        mode = stat.S_IMODE(os.stat(path).st_mode)
        with tempfile.NamedTemporaryFile(dir=os.path.dirname(path), prefix=".writeback-", delete=False) as fh:
            tmp = fh.name
            fh.write(after)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, mode)
        with open(path, "rb") as f:
            if f.read() != before:
                raise PageError("写之前页面被别人改了，放弃这次（下次再写）")
        os.replace(tmp, path)
        tmp = None
    finally:
        if tmp and os.path.exists(tmp):
            os.unlink(tmp)


def moved_out(text, notes):
    """块里别人写的段落被 put_block 挪到块外：比指纹前拿掉这几段，别的块外内容照旧一字不许动。"""
    for k, chunks in notes:
        if str(k).endswith("_kept_foreign"):
            for c in chunks:
                text = text.replace(c, "", 1)
    return text


def guarded_edit(root, rel, editor, dry, overlay, virtual=None):
    """读页 → 改 → 指纹保险 → （非 dry-run）加锁写入并回读核对。editor(text) → (新文字, notes, problems)。
    返回 dict：rel, changed, notes, problems, error, before, after, wrote。overlay 是 dry-run 时放「改后全文」的地方。
    virtual：预演时页还没建（auto_person 将会建的新页），拿这份文字当原文，让预演产物里看得到整页；真跑不传。"""
    path = os.path.join(root, rel)
    res = {"rel": rel, "changed": False, "notes": [], "problems": [], "error": "", "before": "", "after": "", "wrote": False}
    use_virtual = bool(dry and virtual is not None and not os.path.isfile(path))
    if not os.path.isfile(path) and not use_virtual:
        res["error"] = "页面不存在"
        return res

    def work():
        raw = virtual.encode("utf-8") if use_virtual else open(path, "rb").read()
        try:
            before = raw.decode("utf-8")
        except UnicodeDecodeError:
            res["error"] = "页面不是 UTF-8，不碰"
            return
        res["before"] = before
        try:
            after, notes, problems = editor(before)
        except PageError as e:
            res["error"] = str(e)
            return
        res["notes"], res["problems"], res["after"] = notes, problems, after
        if fingerprint(before) != fingerprint(moved_out(after, notes)):
            res["error"] = "指纹保险：标记外面的内容有变化，放弃写这一页"
            res["after"] = before
            return
        after_lines = split_text(after)[0] or after.split("\n")
        _, errs = find_blocks(after_lines, fence_mask(after_lines))
        if errs:
            res["error"] = "写出来的标记块不完整：" + "；".join(errs)
            res["after"] = before
            return
        res["changed"] = after != before
        if dry:
            return
        if res["changed"]:
            atomic_write(path, raw, after.encode("utf-8"))
            back = open(path, "rb").read().decode("utf-8")
            if back != after or fingerprint(moved_out(back, notes)) != fingerprint(before):
                atomic_write(path, back.encode("utf-8"), raw)
                res["error"] = "回读核对不对，已把原内容放回去"
                res["changed"] = False
                res["after"] = before
                return
            res["wrote"] = True

    if dry:
        work()
    else:
        try:
            with page_lock(root, rel):
                work()
        except PageError as e:
            res["error"] = str(e)
        except Exception as e:  # noqa: BLE001  锁拿不到等
            res["error"] = f"{type(e).__name__}: {e}"
    if dry and res["changed"]:
        overlay[rel] = res["after"]
    return res


# ================================================================ 认人
def first_seg(base):
    return re.split(r"[-（( ]", base.strip(), maxsplit=1)[0]


# 待办账本「谁」里常带的不确定括号限定语（「阿梅（大概）」「阿梅(?)」）：认人前先去掉。只去这一类；
# 括号里是身份/备注的（「张三（客户）」「某某(Sub2API)」「吴洋（名校硕士创业）」）是名字的一部分，不动。
WHO_UNSURE_WORDS = ("大概", "大约", "可能", "或许", "也许", "疑似", "似乎", "好像", "应该", "估计", "待确认", "待核实", "未确认", "不确定", "不太确定", "存疑", "猜", "?", "？")
WHO_BRACKET_RE = re.compile(r"\s*[（(]([^（）()]*)[）)]")


def clean_who(who):
    """去掉名字里表示不确定的括号（含全角/半角、前面的空格），可以套多层：「阿梅（大概）」→「阿梅」。
    去完什么都不剩（整个就是「（待确认）」）原样返回，不能变成空——空的「谁」会被当成本人。"""
    s = str(who or "").strip()
    cur = s
    while True:
        nxt = WHO_BRACKET_RE.sub(lambda m: "" if any(w in m.group(1) for w in WHO_UNSURE_WORDS) else m.group(0), cur)
        if nxt == cur:
            break
        cur = nxt
    return cur.strip() or s


def split_who(who):
    """「赵工/商家发货」按 / 、 , ， 拆成几个名字逐个认；括号里的分隔符不拆：「甲公司（张三、李四一方）」「小周（周某某，某某兄弟）」是一个名字加备注，
    以前直接按分隔符切，括号被撕成两半（「甲公司（张三」「李四一方）」），报告的「没对上的人」里出现半截名字。括号没配平（少了右括号）就不拆括号后面的。"""
    out, cur, depth = [], "", 0
    for ch in str(who or ""):
        if ch in "（(":
            depth += 1
        elif ch in "）)":
            depth = max(0, depth - 1)
        if depth == 0 and ch in "/、,，":
            out.append(cur)
            cur = ""
        else:
            cur += ch
    out.append(cur)
    return [x.strip() for x in out if x.strip()]


def person_page_text(name, pid, day, relation="", carry=()):
    """最简人物主页：frontmatter、一句「是谁」、同一人候选页的正文（carry，见 candidate_carry）、空的事件账本表加锚点
    （写回的块之后会放在事件账本这一节前面）。"""
    who = f"{name}：{relation}（据人物名册 {pid}，身份待确认）" if relation else f"{name}是谁（待补）。"
    old = "".join(f"## 候选期记录（从 [[{stem}]] 并入，{day}）\n\n> 写回建这张主页时把候选页正文原样并进来（标题降一级）；候选页之后会被候选生命周期改成跳转桩，正文以这里为准。\n\n{body}\n\n"
                  for stem, body in carry)
    return (f'---\ntype: person\ntitle: "{name}{MAIN_SUFFIX}"\ncreated: {day}\nupdated: {day}\ntags:\n  - people\n  - auto-created\nstatus: candidate\nperson_id: {pid}\n---\n\n'
            f"# {name}{MAIN_SUFFIX}\n\n{who}\n\n{old}## 事件账本\n\n{ANCHOR}\n{LEDGER_HEADER}\n{LEDGER_SEP}\n")


CAND_SUFFIX = "人物候选记录"


def candidate_carry(root, name, pid):
    """同一人还没变成跳转桩的候选页（文件名「<名字>人物候选记录.md」，或页头 person_id 是这个编号）→ [(页名, 要并进主页的正文)]。
    正文 = 去掉页头和一级标题、标题降一级、去掉我们自己的块标记。2026-10-23 加：机械维护的候选生命周期看到主档已存在，
    就把候选页整页换成跳转桩（正文只留在 git 历史里），候选期正文就这样从库里看不到了。"""
    d = os.path.join(root, PEOPLE_DIR)
    out = []
    for f in sorted(os.listdir(d)) if os.path.isdir(d) else []:
        if not f.endswith(CAND_SUFFIX + ".md"):
            continue
        try:
            with open(os.path.join(d, f), encoding="utf-8") as fh:
                lines = fh.read().replace("\r\n", "\n").split("\n")
        except OSError:
            continue
        k = frontmatter_end(lines)
        fm = "\n".join(lines[:k])
        if re.search(r"^type:\s*['\"]?(redirect|alias)", fm, re.M):
            continue
        same_pid = bool(pid) and re.search(rf"^person_id:\s*['\"]?{re.escape(pid)}['\"]?\s*$", fm, re.M)
        if f[:-len(CAND_SUFFIX + ".md")].strip() != name and not same_pid:
            continue
        body = []
        for ln in lines[k:]:
            if re.match(r"^# ", ln) or re.match(r"^<!--\s*personal-record:", ln.strip()):
                continue
            body.append("#" + ln if re.match(r"^#{2,5} ", ln) else ln)
        text = "\n".join(body).strip()
        if text:
            out.append((f[:-len(CAND_SUFFIX + ".md")].strip() != name, f[:-3], text))
    return [(stem, text) for _other, stem, text in sorted(out)]      # 文件名就是这个名字的排前面，按编号认到的其次


def registry_stem_key(name):
    """文件名/页名的比较键（NFC、手机号换成遮罩形式、去两端空白）：只为比较，名册里的页名写遮罩还是完整号码都对得上同一张页。"""
    return registry.stem_key(name)


class People:
    """名字 → 人物主页。只认精确对得上的，命中多页或零页都算没对上。"""

    def __init__(self, root, cards, wechat, registry=None):
        d = os.path.join(root, PEOPLE_DIR)
        self.root = root
        self.files = sorted(f for f in (os.listdir(d) if os.path.isdir(d) else []) if f.endswith(".md") and os.path.isfile(os.path.join(d, f)))
        self.mains = [f for f in self.files if f.endswith(MAIN_SUFFIX + ".md")]
        self.cards = [c for c in cards if isinstance(c, dict) and c.get("name") and c.get("role") != "本人"]
        self.wechat = [v for v in (wechat or {}).values() if isinstance(v, dict) and v.get("type") == "private"]
        self.registry = registry if registry else None          # 人物名册（skel/registry.py）；None = 没有名册，认人只走下面的页名规矩
        self._fkey = {}                                         # 名册里写的页名（比较时手机号换成遮罩形式，完整号码和遮罩写法对得上同一个文件）→ people 目录里真实的文件名
        for f in self.files:
            self._fkey.setdefault(registry_stem_key(f), f)
        self._memo = {}

    @staticmethod
    def base(f):
        return f[:-len(MAIN_SUFFIX + ".md")].strip()

    def rel(self, f):
        return f"{PEOPLE_DIR}/{f}"

    def by_name(self, name):
        """文件名 `<名字>人物与资料整理.md`，或去掉后缀按 - （ ( 空格 切开的第一段精确等于名字。"""
        return [f for f in self.mains if self.base(f) == name or first_seg(self.base(f)) == name]

    def candidates(self, name):
        out = []
        for f in self.files:
            if f.endswith("人物候选记录.md"):
                b = f[:-len("人物候选记录.md")].strip()
                if b == name or first_seg(b) == name:
                    out.append(f)
        return out

    def card_tokens(self, c):
        return [c["name"], *[a for a in (c.get("aliases") or []) if a], *[w for w in (c.get("wechat") or []) if w]]

    def card_pages(self, c):
        out = []
        for w in c.get("wiki") or []:
            f = os.path.basename(str(w))
            if f.endswith(MAIN_SUFFIX + ".md") and f in self.files and f not in out:
                out.append(f)
        return out

    def resolve(self, name):
        """→ {status: ok|none|multi|candidate_only, file, files, detail}。名字里表示不确定的括号（「阿梅（大概）」）先去掉再认（clean_who）。"""
        name = clean_who(name)
        if name in self._memo:
            return self._memo[name]
        r = self._resolve(name)
        self._memo[name] = r
        return r

    def registry_main(self, p):
        """名册里这个人的主页文件名（people 目录里真有的、以「人物与资料整理.md」结尾的）：wiki_main 优先，再看 merged_stems 里的。没有 = None。"""
        cands = []
        if p.get("wiki_main"):
            cands.append(os.path.basename(str(p["wiki_main"])))
        cands += [str(x).strip() + MAIN_SUFFIX + ".md" for x in p.get("merged_stems") or []]
        for c in cands:
            if c.endswith(MAIN_SUFFIX + ".md"):
                f = self._fkey.get(registry_stem_key(c))
                if f and f in self.mains:
                    return f
        return None

    def _resolve(self, name):
        """先查名册（名册里有就用名册给的主页），名册没有这个人、或没有名册，才走原来的规矩。"""
        reg = self.registry
        if not reg or not name:
            return self._resolve_legacy(name)
        m = reg.find(name)
        if m["status"] == "none":
            return self._resolve_legacy(name)
        if m["status"] == "ambiguous":
            who = "、".join(f"{reg.get(i)['name']}（{i}）" for i in m["ids"])
            return {"status": "multi", "file": None, "files": [], "detail": f"人物名册里「{name}」对到多个人：{who}", "pid": None}
        p = m["person"]
        pid, canon = p["id"], p["name"]
        main = self.registry_main(p)
        if main:
            return {"status": "ok", "file": main, "files": [main], "detail": "", "pid": pid}
        # 名册里有他，但没有可写的主页：名册可能比 wiki 旧，按原来的规矩（用写的名字和正名各找一遍）再找一次
        old = self._resolve_legacy(name)
        if old["status"] not in ("ok", "multi") and canon != name:
            old = self._resolve_legacy(canon)
        if old["status"] in ("ok", "multi"):
            return {**old, "pid": pid}
        others = []
        wm = os.path.basename(str(p.get("wiki_main") or ""))
        if wm and self._fkey.get(registry_stem_key(wm)):
            others.append(self._fkey[registry_stem_key(wm)])
        others = list(dict.fromkeys(others + list(old.get("files") or [])))
        if others:
            return {"status": "candidate_only", "file": None, "files": others, "pid": pid,
                    "detail": f"名册 {pid} {canon} 只有候选/旧页、没有人物主页：" + "、".join(others)}
        return {"status": "none", "file": None, "files": [], "pid": pid, "detail": f"名册里有（{pid} {canon}，{p.get('status', '')}），但还没有人物页"}

    def _resolve_legacy(self, name):
        def ok(f):
            return {"status": "ok", "file": f, "files": [f], "detail": ""}

        def multi(fs, why):
            return {"status": "multi", "file": None, "files": fs, "detail": f"{why}命中多页：{'、'.join(fs)}"}

        if not name:
            return {"status": "none", "file": None, "files": [], "detail": "名字是空的"}
        cards = [c for c in self.cards if name in self.card_tokens(c)]
        cand_files = []
        if len(cards) > 1:
            return {"status": "multi", "file": None, "files": [], "detail": "人物卡里有多张卡都写着这个名字：" + "、".join(c["name"] for c in cards)}
        if cards:
            c = cards[0]
            pages = self.card_pages(c)
            if len(pages) == 1:
                return ok(pages[0])
            if len(pages) > 1:
                return multi(pages, "人物卡的 wiki 列表里")
            hit = self.by_name(c["name"]) if c["name"] != name else []
            hit = list(dict.fromkeys(self.by_name(name) + hit))
            if len(hit) == 1:
                return ok(hit[0])
            if len(hit) > 1:
                return multi(hit, "按文件名")
            cand_files = [os.path.basename(str(w)) for w in (c.get("wiki") or []) if os.path.basename(str(w)) in self.files] + self.candidates(c["name"])
        w_entries = [v for v in self.wechat if name in (v.get("name"), v.get("remark"), v.get("nick"))]
        if w_entries:
            names = []
            for v in w_entries:
                for k in ("name", "remark", "nick"):
                    if v.get(k) and v[k] not in names:
                        names.append(v[k])
            hit = []
            for n in names:
                for f in self.by_name(n):
                    if f not in hit:
                        hit.append(f)
            if len(hit) == 1:
                return ok(hit[0])
            if len(hit) > 1:
                return multi(hit, "按微信人名对照")
            for n in names:
                cand_files += self.candidates(n)
        hit = self.by_name(name)
        if len(hit) == 1:
            return ok(hit[0])
        if len(hit) > 1:
            return multi(hit, "按文件名")
        cand_files = list(dict.fromkeys(cand_files + self.candidates(name)))
        if cand_files:
            return {"status": "candidate_only", "file": None, "files": cand_files,
                    "detail": "只有候选/旧页、没有人物主页：" + "、".join(cand_files)}
        return {"status": "none", "file": None, "files": [], "detail": "人物卡、微信人名对照、wiki/people 文件名里都没有对上的主页"}

    def card_of(self, f):
        for c in self.cards:
            if f in self.card_pages(c):
                return c
        return None

    def old_links(self, f):
        """同一人的旧页（只放链接）：人物卡 wiki 列表里别的页，加 wiki/people 里同名开头的微信事件账本、微信时间线、人物候选记录。"""
        b = self.base(f)
        fs = first_seg(b)
        out = []
        c = self.card_of(f)
        if c:
            for w in c.get("wiki") or []:
                x = os.path.basename(str(w))
                if x in self.files and x != f and x not in out:
                    out.append(x)
        for x in self.files:
            for suf in OLD_SUFFIXES:
                if x.endswith(suf + ".md"):
                    n = x[:-len(suf + ".md")].strip()
                    if (n == b or n == fs or any(n.startswith(fs + sep) for sep in "-（( ")) and x not in out:
                        out.append(x)
        return [x[:-3] for x in sorted(out)]

    def name_lines(self):
        """给模型的人名清单：每行一个人，「名字｜别名：甲、乙」。返回 (行列表, 允许的名字集合)。
        有名册时先列名册里的人（名字、别名、微信备注），再补人物卡、微信对照、页名里名册没认领的；同一个人不再另起一行。"""
        seen, lines, emitted = set(), [], set()
        reg = self.registry

        def add(toks, pid=None):
            toks = [t for t in dict.fromkeys(str(x).strip() for x in toks if str(x or "").strip()) if not re.search(r"@openim|@chatroom|^wxid_|^\d+$", t) and scrub(t)[0] == t]     # 名字里夹着卡号、身份证号、密码之类的不给模型，也就不会被归属到（手机号不算敏感，2026-10-21）
            if reg and pid is None:
                hit = {m["person"]["id"] for m in (reg.find(t) for t in toks) if m["status"] == "ok"}
                if hit & emitted:                       # 名册里这个人已经列过了，不再另起一行（免得模型以为是两个人）
                    seen.update(toks)
                    return
            toks = [t for t in toks if t not in seen]
            if toks:
                lines.append(toks[0] + (f"｜别名：{'、'.join(toks[1:])}" if len(toks) > 1 else ""))
                seen.update(toks)
                if pid:
                    emitted.add(pid)
        if reg:
            for p in reg.rows:
                if p.get("kind") in ("self", "system"):
                    continue
                toks = [p.get("name")] + list(p.get("aliases") or [])
                for w in p.get("wechat") or []:
                    toks += list(w.get("remarks") or []) if isinstance(w, dict) else []
                add(toks, pid=p["id"])
        for c in self.cards:
            add(self.card_tokens(c))
        for v in self.wechat:
            add([v.get("name"), v.get("remark"), v.get("nick")])
        for f in self.mains:
            b = self.base(f)
            add([b, first_seg(b)])
        return lines, seen


# ================================================================ 人物近况（person_facts）的材料和核对（纯函数）
def qnorm(s):
    """原文片段比对用：NFKC、只留字母数字汉字、小写 → (归一后的字符串, 每个字符在原串里的下标)。空白、标点、全半角、大小写的差别都忽略。"""
    chars, idx = [], []
    for i, ch in enumerate(str(s)):
        for c in unicodedata.normalize("NFKC", ch):
            if c.isalnum():
                chars.append(c.lower())
                idx.append(i)
    return "".join(chars), idx


def make_unit(label, kind, src, ctx, pieces):
    """核对 quote 用的一个单元。kind：raw = 原文（微信原始消息、录音转写），sum = 整理出来的摘要和综合。
    pieces = [(时刻 HH:MM 或 "", 文字)]，一个单元里可以有几条连着的话（同一个人连续发的几条微信、录音里同一个说话人连着的几句），拼起来可以连着引；
    ctx = 这个单元的来龙去脉（会话名、发言人、录音窗口里认出的人），核对「原文片段所在处有没有这个人」时和文字一起看。"""
    texts, starts, pos = [], [], 0
    for hh, t in pieces:
        starts.append((pos, hh))
        texts.append(t)
        pos += len(t) + 1
    text = "\n".join(texts)
    nt, idx = qnorm(text)
    return {"label": label, "kind": kind, "src": src, "ctx": ctx, "text": text, "starts": starts, "nt": nt, "idx": idx}


def unit_time(u, pos):
    """单元里第 pos 个字符（原文下标）所在那条话的时刻。"""
    hh = ""
    for off, h in u["starts"]:
        if off > pos:
            break
        hh = h
    return hh


def find_quote(nq, units):
    """归一后的片段 nq 在各单元里找 → (原样片段, [命中的单元下标], (第一个命中的单元下标, 命中处在该单元原文里的起点))；找不到 (None, [], None)。
    原文单元（kind=raw）优先：只要原文里有，就只在原文里算命中；原文里没有才看摘要单元。原样片段 = 第一个命中处在原文里的那一段（空白压成一个空格），存进账本的是它，不是模型写的版本。"""
    for kind in ("raw", "sum"):
        span, hits, where = None, [], None
        for k, u in enumerate(units):
            if u["kind"] != kind:
                continue
            j = u["nt"].find(nq) if nq else -1
            if j >= 0:
                hits.append(k)
                if span is None:
                    a, b = u["idx"][j], u["idx"][j + len(nq) - 1]
                    span, where = " ".join(u["text"][a:b + 1].split()), (k, a)
        if span is not None:
            return span, hits, where
    return None, [], None


def load_wechat_raw(base, day, cap_total=FACT_WX_TOTAL, cap_chat=FACT_WX_CHAT):
    """<微信>/原料/<D>/chats/*.json（微信线抓下来的原始消息）→ ([给模型看的文字块], [单元], [备注])。
    只要私聊，和本人说过话的群；不要广告会话（manifest.json 的 ad_excluded）、文件传输助手；只取有文字的消息（文字、语音转写、引用回复），转账、图片、系统消息这些不给。
    同一个人连着发的几条合成一个单元；文字都扫过敏感值。一个会话最多 cap_chat 字、总共 cap_total 字，超了的记在备注里。"""
    notes = []
    cdir = os.path.join(base, day, "chats")
    if not os.path.isdir(cdir):
        return [], [], [f"微信原始消息目录不在（{os.path.join(base, day)}），这一路跳过，微信的近况只能引整理摘要"]
    ads = set()
    try:
        with open(os.path.join(base, day, "manifest.json"), encoding="utf-8") as f:
            ads = {a.get("raw") for a in (json.load(f).get("ad_excluded") or []) if isinstance(a, dict)}
    except (OSError, ValueError):
        notes.append("微信原料的 manifest.json 读不出来，没法按它排除广告会话")
    chats = []
    for fn in sorted(os.listdir(cdir)):
        if not fn.endswith(".json") or fn in ads:
            continue
        try:
            with open(os.path.join(cdir, fn), encoding="utf-8") as f:
                c = json.load(f)
        except (OSError, ValueError):
            notes.append(f"微信原始消息 {fn} 读不出来，跳过")
            continue
        if not isinstance(c, dict) or c.get("type") == "filehelper":
            continue
        if c.get("type") != "private" and not c.get("n_me"):
            continue
        msgs = []
        for m in c.get("messages") or []:
            if not isinstance(m, dict) or m.get("kind") not in WX_RAW_KINDS or not isinstance(m.get("ts"), (int, float)):
                continue
            t = re.sub(r"^\[语音 \d+s\]\s*", "", str(m.get("text") or "")).strip()
            t = scrub(t)[0].replace("\n", " ")
            if qnorm(t)[0]:
                msgs.append((int(m["ts"]), "本人" if m.get("from") == "me" else str(m.get("from") or "").strip() or "（无名）", m["kind"] == "voice", t[:FACT_WX_MSG], len(t) > FACT_WX_MSG))
        if msgs:
            chats.append((c.get("type") != "private", -int(c.get("n_me") or 0), c, fn, sorted(msgs, key=lambda x: x[0])))
    chats.sort(key=lambda x: (x[0], x[1], x[3]))
    blocks, units, used = [], [], 0
    for is_group, _n, c, fn, msgs in chats:
        name = str(c.get("name") or c.get("remark") or c.get("nick") or fn).strip()
        room = min(cap_chat, cap_total - used)
        if room < 200:
            notes.append(f"微信会话「{name}」因总长度上限没给")
            continue
        lines, run, got, cut = [], None, 0, 0
        for k, (ts, who, voice, t, long_) in enumerate(msgs):
            if got + len(t) > room:
                cut = len(msgs) - k
                break
            hms = dt.datetime.fromtimestamp(ts, CST).strftime("%H:%M:%S")
            lines.append(f"{hms} {who}{'（语音转写）' if voice else ''}：{t}{'……（后略）' if long_ else ''}")
            if run is None or run["who"] != who:
                run = {"who": who, "pieces": []}
                units.append((name, is_group, run))
            run["pieces"].append((hms[:5], t))
            got += len(t)
        if not got:
            notes.append(f"微信会话「{name}」因总长度上限没给")
            continue
        head = f"【微信{'群' if is_group else '私聊'}：{name}｜{'本人说过 ' + str(c.get('n_me') or 0) + ' 条' if is_group else '共 ' + str(c.get('n') or len(msgs)) + ' 条，本人 ' + str(c.get('n_me') or 0) + ' 条'}】"
        if cut:
            lines.append(f"（这个会话后面还有 {cut} 条因长度没给）")
            notes.append(f"微信会话「{name}」只给了前 {len(msgs) - cut} 条（后面 {cut} 条因长度上限没给）")
        blocks.append(head + "\n" + "\n".join(lines))
        used += got
    us = [make_unit(f"微信·{name}", "raw", "微信", f"{name} {run['who']}", run["pieces"]) for name, _g, run in units]
    return blocks, us, notes


def rec_name_regex(names):
    """人名清单里的名字/别名 → 一个正则（长的在前）；没有可用的名字返回 None。太短的、泛称、账号 id、带空白的不要。"""
    toks = []
    for t in dict.fromkeys(str(x).strip() for x in names or ()):
        if not (2 <= len(t) <= 10) or re.search(r"\s|@|^wxid_|^\d+$", t) or t.casefold().replace(" ", "") in GENERIC_NAMES or scrub(t)[0] != t:
            continue
        toks.append(t)
    toks.sort(key=len, reverse=True)
    return re.compile("|".join(re.escape(t) for t in toks)) if toks else None


def rec_who_related(thread_who, win_who, name_rx):
    """事件的 who 和录音窗口认出的人对得上吗：两边都出现同一个人名清单里的名字，或者事件 who 里某一段（去掉电脑 AI、本人这类）是窗口认出的人的子串。"""
    tw, ww = str(thread_who or ""), str(win_who or "")
    if name_rx is not None and {m.group(0) for m in name_rx.finditer(tw)} & {m.group(0) for m in name_rx.finditer(ww)}:
        return True
    toks = [x for x in re.split(r"[、,，/／和与及\s（）()]+", tw) if len(x) >= 2 and x not in REC_UNRELATED_WHO]
    return any(x in ww for x in toks)


def rec_step_times(doc, win_who, name_rx, lo=0, hi=86400):
    """05b threads 里的步骤时刻（秒），只要：事件的 who 和这个窗口认出的人对得上的，而且时刻落在窗口 [lo, hi) 秒里的。→ [(秒, 理由)]。"""
    out = []
    for t in doc.get("threads") or []:
        if not isinstance(t, dict) or not rec_who_related(t.get("who"), win_who, name_rx):
            continue
        for st in t.get("steps") or []:
            if not isinstance(st, dict):
                continue
            m = re.search(r"(?<!\d)(\d{1,2}):(\d{2})", str(st.get("time") or ""))
            if m and int(m[1]) < 24 and int(m[2]) < 60 and lo <= int(m[1]) * 3600 + int(m[2]) * 60 < hi:
                out.append((int(m[1]) * 3600 + int(m[2]) * 60, f"步骤 {int(m[1]):02d}:{m[2]}「{' '.join(str(st.get('text') or '').split())[:14]}」"))
    return out


def spread_order(n):
    """0..n-1 的一个排法：任取前几个，在整段里都铺得开（黄金分割序列）。同样重要的线索太多放不下时，按这个顺序取，不会都挤在窗口开头。"""
    return sorted(range(n), key=lambda j: ((j + 0.5) * 0.6180339887498949) % 1.0)


def pick_rec_lines(sel, room, step_secs, name_rx):
    """窗口里的句子 sel（时间顺序）放不进 room 字时，挑和人有关的片段。线索三类，按 REC_CLASS_W 的比例分剩下的字数：
    步骤（整理的事里落在窗口里、又和窗口里的人对得上的步骤时刻，前后各取 REC_STEP_RANGE 句）、人名（提到人名清单里的人）、自述（自我介绍、工作收入、家人、搬家出差这类话）；
    一类里线索太多放不下就铺开取（spread_order），自述里自我介绍类的先于普通的。三类都没有线索（或一个也放不进）就开头、中段、结尾各取一处。
    最后在片段两头各多取一句补满（轮流，不让一段独占）。→ ([选中的下标], {下标: 理由})。"""
    n = len(sel)
    lens = [len(x[4]) for x in sel]
    picked, why = set(), {}
    secs = [x[0] for x in sel]

    def add(label, idx, b, a, cap, spent):
        new = [i for i in range(max(0, idx - b), min(n, idx + a + 1)) if i not in picked]
        c = sum(lens[i] for i in new)
        if not new or spent + c > cap:
            return spent
        for i in new:
            picked.add(i)
            why[i] = label
        return spent + c
    seeds = {"步骤": [], "人名": [], "自述": []}
    seen_idx = set()
    for ss, label in sorted(step_secs):
        i = next((k for k in range(n) if secs[k] >= ss), None)
        if i is not None and i not in seen_idx:
            seen_idx.add(i)
            seeds["步骤"].append((i, 0, label))
    for i, x in enumerate(sel):
        m = name_rx.search(x[4]) if name_rx is not None else None
        if m:
            seeds["人名"].append((i, 0, f"提到「{m.group(0)}」"))
        if REC_CUE_STRONG.search(x[4]):
            seeds["自述"].append((i, 0, "自述"))
        elif REC_CUE_WEAK.search(x[4]):
            seeds["自述"].append((i, 1, "自述"))
    ranges = {"步骤": REC_STEP_RANGE, "人名": REC_NAME_RANGE, "自述": REC_CUE_RANGE}
    used = 0
    live = [(c, w) for c, w in REC_CLASS_W if seeds[c]]
    for k, (c, w) in enumerate(live):
        cap = (room - used) * w / sum(ww for _c, ww in live[k:])
        spent, b, a = 0, *ranges[c]
        for grade in (0, 1):
            part = [s_ for s_ in seeds[c] if s_[1] == grade]
            for j in spread_order(len(part)):
                spent = add(part[j][2], part[j][0], b, a, cap, spent)
        used += spent
    if not picked:                                      # 没有线索：开头、中段、结尾各取一处，下面补满时各自往两头长
        spent = 0
        for pos, lab in ((0, "开头"), (n // 2, "中段"), (n - 1, "结尾")):
            spent = add(lab, pos, 0, 0, room, spent)
        used = spent
    if not picked:                                      # 一句就超了：只能从头截
        got = 0
        for i in range(n):
            if got + lens[i] > room and got:
                break
            picked.add(i)
            why[i] = "开头"
            got += lens[i]
        used = got
    changed = True
    while changed and used < room:                      # 补满：每一段两头各多取一句，轮流
        changed = False
        for lo, hi in rec_segments(sorted(picked)):
            for i, lab in ((lo - 1, why[lo]), (hi + 1, why[hi])):
                if 0 <= i < n and i not in picked and used + lens[i] <= room:
                    picked.add(i)
                    why[i] = lab
                    used += lens[i]
                    changed = True
    return sorted(picked), why


def rec_segments(idxs):
    """排好序的下标 → [(起, 止)] 连续的一段一段。"""
    out = []
    for i in idxs:
        if out and out[-1][1] == i - 1:
            out[-1][1] = i
        else:
            out.append([i, i])
    return [tuple(x) for x in out]


def rec_allocate(needs, cap_total=FACT_REC_TOTAL, cap_window=FACT_REC_WINDOW, floor=FACT_REC_FLOOR):
    """各窗口给多少字：短的窗口用多少给多少，省下来的让给长的（从小到大分，每个窗口 = min(自己要的, 单窗口上限, 剩下的平均数)）；不到 floor 字的窗口按 floor 算。
    floor 把总数撑过 cap_total 时，从最后面的窗口开始整个不给。→ ([每个窗口的字数，不给 = 0])。"""
    n = len(needs)
    alloc = [0] * n
    left = cap_total
    order = sorted(range(n), key=lambda i: needs[i])
    for r, i in enumerate(order):
        share = left / (n - r)
        alloc[i] = int(min(needs[i], cap_window, max(share, min(needs[i], floor))))
        left -= alloc[i]
    while sum(alloc) > cap_total and any(alloc):
        j = max(i for i in range(n) if alloc[i])
        alloc[j] = 0
    return alloc


def load_recording(und_day_dir, doc, cap_total=FACT_REC_TOTAL, cap_window=FACT_REC_WINDOW, names=()):
    """理解/<D>/blocks/B*.material.md 里的逐句转写 → ([给模型看的文字块], [单元], [备注])。
    只取 05b「录音里认出的人」里把握是「确定」「大概」、而且是和某个人对话的窗口（无真人、本人自语、自称的来电、外放这些不要）里的句子，去掉被转写管线标成 media（外放的声音）的；
    总共 cap_total 字按需要分给各窗口（rec_allocate），一个窗口最多 cap_window。说话人号只在同一个窗口里有意义，同一个说话人号连着的句子合成一个单元。
    窗口放得下就全给；放不下不再从开头截，而是按 05b 的步骤时刻、人名、自述挑和人有关的片段（pick_rec_lines），片段之间写「……（此处省略 N 句）」，备注里写清给了哪几段、为什么。
    核对 quote 用的单元是整个窗口的全文（不受给模型的长度限制），片段之间不连着引。names：人名清单里所有的名字/别名（挑片段时认人名、认事件和窗口是不是同一个人）。"""
    notes, wins = [], []
    for p in doc.get("people") or []:
        if not isinstance(p, dict):
            continue
        who = str(p.get("who") or "").strip()
        m = re.match(r"\s*(\d{1,2}):(\d{2})\s*[–—~\-至到]+\s*(\d{1,2}):(\d{2})", str(p.get("when") or ""))
        if not m or not who or str(p.get("confidence") or "").strip() not in FACT_REC_MIN_CONF or any(k in who for k in FACT_REC_SKIP):
            continue
        wins.append((int(m[1]) * 60 + int(m[2]), int(m[3]) * 60 + int(m[4]), str(p.get("when")).strip(), who, str(p.get("confidence")).strip()))
    if not wins:
        return [], [], []
    bdir = os.path.join(und_day_dir, "blocks")
    lines = []
    try:
        names_ = sorted(fn for fn in os.listdir(bdir) if fn.endswith(".material.md"))
    except OSError:
        return [], [], [f"录音转写目录不在（{bdir}），录音这一路跳过，录音的近况只能引整理摘要"]
    for fn in names_:
        try:
            with open(os.path.join(bdir, fn), encoding="utf-8") as f:
                for ln in f:
                    m = REC_LINE_RE.match(ln.rstrip("\n"))
                    if m:
                        lab = m[4].split("·")
                        if "media" in lab or any(x.startswith("drop") for x in lab):
                            continue
                        t = scrub(m[5].strip())[0]
                        if len(qnorm(t)[0]) >= 2:
                            lines.append((int(m[1]) * 3600 + int(m[2]) * 60 + int(m[3]), f"{m[1]}:{m[2]}:{m[3]}", lab[0], lab[1] if len(lab) > 1 else "", t))
        except OSError:
            notes.append(f"录音转写 {fn} 读不出来，跳过")
    lines.sort(key=lambda x: x[0])
    sels = []
    for lo, hi, when, who, conf in wins:
        sels.append([x for x in lines if lo * 60 <= x[0] < (hi + 1) * 60])
    live = [k for k, sel in enumerate(sels) if sel]
    alloc = dict(zip(live, rec_allocate([sum(len(x[4]) for x in sels[k]) for k in live], cap_total, cap_window)))
    name_rx = rec_name_regex(names)
    blocks, units = [], []
    for k in live:
        lo, hi, when, who, conf = wins[k]
        sel, room = sels[k], alloc[k]
        if not room:
            notes.append(f"录音窗口 {when}（{who}）因总长度上限没给")
            continue
        total = sum(len(x[4]) for x in sel)
        if total <= room:
            idxs, why = list(range(len(sel))), {}
        else:
            idxs, why = pick_rec_lines(sel, room, rec_step_times(doc, who, name_rx, wins[k][0] * 60, (wins[k][1] + 1) * 60), name_rx)
        segs = rec_segments(idxs)
        out = []
        for si, (a, b) in enumerate(segs):
            if a > (segs[si - 1][1] + 1 if si else 0):
                out.append(REC_GAP.format(n=a - (segs[si - 1][1] + 1 if si else 0)))
            out += [f"{x[1]} [{x[2]}{'·' + x[3] if x[3] else ''}] {x[4]}" for x in sel[a:b + 1]]
        if segs and segs[-1][1] < len(sel) - 1:
            out.append(REC_GAP.format(n=len(sel) - 1 - segs[-1][1]))
        if total > room:
            given = sum(len(sel[i][4]) for i in idxs)
            desc = "、".join(f"{sel[a][1]}–{sel[b][1]}（{why.get(a, '')}{'，' + str(b - a + 1) + '句' if b > a else ''}）" for a, b in segs[:8]) + (f"等共 {len(segs)} 段" if len(segs) > 8 else "")
            notes.append(f"录音窗口 {when}（{who}）共 {len(sel)} 句 {total} 字，只给了 {len(idxs)} 句 {given} 字（{len(segs)} 段）：{desc}；其余 {len(sel) - len(idxs)} 句因长度上限没给")
            out.insert(0, f"（这个窗口共 {len(sel)} 句，只给了和人有关的 {len(idxs)} 句，片段之间用「……（此处省略 N 句）」隔开；引用的话不能跨过省略处）")
        blocks.append(f"【录音原文 {when}｜整理认出：{who}（{conf}）｜说话人号和「本人/他人」都是声纹猜的，常有错】\n" + "\n".join(out))
        run = None
        for _s, hms, spk, _role, t in sel:                      # 核对用的单元是整个窗口的全文
            if run is None or run["spk"] != spk:
                run = {"spk": spk, "pieces": []}
                units.append((when, who, run))
            run["pieces"].append((hms[:5], t))
    us = [make_unit(f"录音·{when}", "raw", "录音", f"{who} {when} {run['spk']}", run["pieces"]) for when, who, run in units]
    return blocks, us, notes


def parse_wechat_people(text):
    """微信线摘要 → [(名字, 小节标题, 小节正文)]：「## 逐人」一节里每个「### 名字（…）」小节。没有「## 逐人」返回空。名字 = 标题里第一个括号之前。"""
    m = re.search(r"(?m)^## 逐人[^\n]*$", text or "")
    if not m:
        return []
    rest = text[m.end():]
    nxt = re.search(r"(?m)^## \S", rest)
    body = rest[:nxt.start()] if nxt else rest
    out = []
    for part in re.split(r"(?m)^### ", body)[1:]:
        head, _, content = part.partition("\n")
        head = head.strip()
        name = re.split(r"[（(]", head, maxsplit=1)[0].strip()
        if name:
            out.append((name, head, content))
    return out


def wx_keep_blocks(content):
    """一个微信小节只留 WX_KEEP 里的那几块（以「**N. 」开头的加粗标题分块），去掉「会话标识」行（里面是会话 id）。一个标题都没有（格式不同）就整节保留，只去掉会话标识。"""
    out, cur, marked = [], None, False
    for ln in content.split("\n"):
        m = re.match(r"^\*\*(\d+)\.", ln)
        if m:
            cur, marked = m.group(1), True
        if ln.startswith("会话标识"):
            continue
        if not marked or cur in WX_KEEP:
            out.append(ln)
    return "\n".join(out).strip()


# ================================================================ 一次运行
class Run:
    def __init__(self, days, dry_run=False, today=None, ask=None, archive=None, sleep=time.sleep, ask_facts=None):
        self.days = days
        self.dry = dry_run
        self.today = today or dt.date.today().isoformat()
        self.ask = ask or self._ask_llm
        self.ask_facts = ask_facts or ask or self._ask_llm_facts        # 近况那一步用哪个函数问模型；测试只给一个假的 ask 时两边共用（假函数按提示词内容区分）
        self.archive_flag = archive            # None = 每月 1 日才跑
        self.sleep = sleep
        self.root = os.path.realpath(vault_root())
        self.problems = []                     # (日期或空, 编号或空, 说明)
        self.skipped = []                      # (日期, 原因)
        self.unmatched = {}                    # 名字 → {status, detail, ids}
        self.day_rows = {}                     # 日期 → [(编号, 页, 行状态)]
        self.page_results = []
        self.overlay = {}                      # dry-run：页 → 改后全文
        self.model_calls = 0
        self.model_cost = 0.0
        self.out_dir = None
        self.archive_notes = []
        self.reports = []
        self.gone = set()
        self.pending = []                      # 等心跳会话回答的请求（llm 的 file 后端）
        self.registry = registry.EMPTY         # 人物名册（load_static 读）
        self.auto_on = False                   # auto_person 开着吗（auto_people 里定）
        self.auto_log = []                     # 人物名册自动补齐：每个名字做了什么（预演时是将会做什么）
        self.facts_on = False                  # person_facts 开着吗（_execute 开头定）
        self.docs = {}                         # 日期 → 05b 综合（近况要用）
        self.wx_names = {}                     # 日期 → 微信逐人摘要里的名字（日页人物链接要用）
        self.fact_log = {}                     # 日期 → {ok, cache, calls, raw, kept, notes, line, daypage}（报告用）
        self.fact_drops = {}                   # 日期 → [(人, 文字, 原因)]：核对时被丢的近况
        self.profile_on = False                # person_profile 开着吗（_execute 开头定）
        self.tables = None                     # (钱的行, 账户的行)，person_profile 开着才读
        self.profile_log = []                  # 档案块：[{rel, pid, name, money, shown, accts}]（报告用）
        self.virtual_owner = {}                # 预演：新页 → 名册编号（auto_person 名册里已有他、将会建页的）
        self.virtual = {}                      # 预演：页 → 还没建的新页的文字（近况自动补页，预演不建页，用它让预演看得到 F 行）
        self._rec_names = None

    # ---------------------------------------------------------- 记问题
    def problem(self, day, rid, msg):
        self.problems.append((day or "", rid or "", scrub(msg)[0]))                  # 问题清单里偶尔会带模型给的名字，同样不留敏感值（卡号、身份证号、密码一类）

    def clean(self, text, day, rid):
        """敏感值扫一遍；扫到就换掉并记问题。"""
        out, kinds = scrub(text)
        for k in kinds:
            self.problem(day, rid, f"扫到{k}，已换成{SENS_MASK}")
        return out

    # ---------------------------------------------------------- 读输入
    def load_static(self):
        self.cards = (core.load_json(people_json_path(), {}) or {}).get("people") or []
        wc = core.load_json(wechat_names_path(), {})
        self.wechat = wc if isinstance(wc, dict) else {}
        self.registry = registry.load(self.root)
        self.people = People(self.root, self.cards, self.wechat, registry=self.registry)
        mp = core.load_json(map_path(), [])
        self.projects = []
        for p in mp if isinstance(mp, list) else (mp.get("projects") or []):
            if isinstance(p, dict) and p.get("key") and p.get("page"):
                if os.path.isfile(os.path.join(self.root, p["page"])):
                    self.projects.append(p)
                else:
                    self.problem("", "", f"项目对照表里「{p['key']}」的页面不存在：{p['page']}，这个项目不写")
        self.proj_by_key = {p["key"]: p for p in self.projects}

    def load_day(self, day):
        """→ (05b 或 None, 跳过原因)。只处理凌晨那次发布过的天。"""
        d = os.path.join(und_root(), day)
        if not os.path.isdir(d):
            return None, "这天没有整理目录"
        pub = os.path.join(d, "07_published_night.json")
        p05 = os.path.join(d, "05b_综合.json")
        if not os.path.isfile(pub):
            only = [f for f in os.listdir(d) if f.startswith("07_published_")]
            return None, "没有 07_published_night.json（凌晨那次没发布" + ("，只有 " + "、".join(sorted(only)) if only else "") + "）"
        pubd = core.load_json(pub, {}) or {}
        if pubd.get("dry_run"):
            return None, "07_published_night.json 是 dry-run 的，不算发布"
        if not os.path.isfile(p05):
            return None, "没有 05b_综合.json（旧格式或没跑综合判断）"
        doc = core.load_json(p05, None)
        if not isinstance(doc, dict) or not isinstance(doc.get("decisions"), list):
            return None, "05b_综合.json 读不出来或格式不对"
        meta = doc.get("_meta") or {}
        if (meta.get("mode") and meta.get("mode") != "night") or meta.get("cutoff"):
            return None, f"05b_综合.json 是中午版（mode={meta.get('mode')}，cutoff={meta.get('cutoff')}），不写回"
        doc["_published"] = pubd
        return doc, ""

    def decision_items(self, day, doc):
        titles = {t.get("id"): t.get("title", "") for t in (doc.get("threads") or []) if isinstance(t, dict)}
        results = {t.get("id"): str(t.get("result") or "") for t in (doc.get("threads") or []) if isinstance(t, dict)}
        out, n = [], 0
        for d in doc["decisions"]:
            if not isinstance(d, dict) or str(d.get("status") or "").strip() != "定了" or not d.get("show"):
                continue
            n += 1
            rid = f"D{day.replace('-', '')}-{n:02d}"
            tm = parse_time(d.get("time"), day)
            if tm is None:
                self.problem(day, rid, f"决定的时间「{d.get('time')}」换算不出来，不进账本：{str(d.get('text'))[:30]}")
                continue
            out.append({"id": rid, "kind": "decision", "day": day, "date": tm[0], "hhmm": tm[1], "text": str(d.get("text") or ""),
                        "with": str(d.get("with") or ""), "src": str(d.get("src") or ""), "quote": str(d.get("quote") or ""),
                        "thread": titles.get(d.get("thread"), ""), "thread_result": results.get(d.get("thread"), ""), "status": "已定"})
        return out

    def todo_items(self, anchor):
        ledger = L.load()
        cache_05b = {}
        out = []
        for x in ledger.get("items", []):
            since = str(x.get("since") or "")[:10]
            if not (MIN_SINCE <= since <= anchor):
                continue
            if x.get("owner", "本人") == "AI" or str(x.get("who") or "").strip() == "AI":
                continue
            hist = x.get("history") or []
            if not (x.get("last_reported") or any(isinstance(h, dict) and h.get("mode") in ("learn", "web") for h in hist)):
                continue
            if x.get("status") not in L.STATUSES or not str(x.get("text") or "").strip():
                continue
            hh, quote = self.pair_todo(since, x, cache_05b)
            closed = str(x.get("closed") or "")[:10]
            out.append({"id": str(x["id"]), "kind": "todo", "day": since, "date": since, "hhmm": hh, "text": str(x["text"]),
                        "who": str(x.get("who") or ""), "thread": str(x.get("thread") or ""), "quote": quote, "src": "",
                        "status": x["status"], "remind_on": str(x.get("remind_on") or "")[:10], "closed": closed,
                        "close_note": close_note(x)})
        return out

    def pair_todo(self, since, item, cache):
        """账本条目配对到 since 那天 05b 里的待办，取它 src 里的第一个时刻和原话。配不上 = 只写日期、无原话。"""
        if since not in cache:
            doc = core.load_json(os.path.join(und_root(), since, "05b_综合.json"), None)
            cache[since] = [t for t in (doc or {}).get("todos", []) if isinstance(t, dict)] if isinstance(doc, dict) else []
        todos = cache[since]
        best = next((t for t in todos if t.get("ledger_id") and t.get("ledger_id") == item.get("id")), None)
        if best is None:
            sc = [(L.sim(item.get("text"), t.get("text")), t) for t in todos]
            sc = [x for x in sc if x[0] >= L.SIM_TODO]
            best = max(sc, key=lambda x: x[0])[1] if sc else None
        if best is None:
            return "", ""
        return hhmm_of(best.get("src")), str(best.get("quote") or "")

    # ---------------------------------------------------------- 归属（模型）
    def _ask_llm(self, prompt, cwd):
        return llm.run("writeback", prompt, cwd=cwd)

    def workdir(self):
        d = os.path.join(self.out_dir or wb_dir(), "work")
        os.makedirs(d, exist_ok=True)
        return d

    def prompt_section(self, name, path=None):
        path = path or PROMPT
        text = prconfig.fill_owner(open(path, encoding="utf-8").read())
        parts = re.split(r"(?m)^<<<([^<>\n]+)>>>\s*$", text)
        for i in range(1, len(parts) - 1, 2):
            if parts[i].strip() == name:
                return parts[i + 1].strip("\n")
        raise RuntimeError(f"prompts/{os.path.basename(path)} 里没有「{name}」这一段")

    def ask_json(self, prompt, what, fn=None):
        """调一次模型；出错、JSON 不合法各重试（共 3 次）。返回 dict；失败抛 RuntimeError。fn：问模型的函数，不给用 self.ask（近况那一步传 self.ask_facts）。"""
        extra = ""
        last = ""
        for k in range(3):
            res = (fn or self.ask)(prompt + extra, self.workdir())
            self.model_calls += 1
            self.model_cost += float(res.get("cost") or 0)
            if not res.get("ok"):
                last = str(res.get("error") or "调用失败")[:160]
                log(f"  writeback {what} 出错：{last}")
                if k < 2:
                    self.sleep(5)
                continue
            try:
                return extract_json(res.get("result"))
            except ValueError as e:
                last = f"输出不是合法 JSON：{str(e)[:100]}"
                log(f"  writeback {what} {last}")
                extra = f"\n\n（上一次你的回答不是合法 JSON：{e}。这次只回一个 JSON 对象，不要代码块，不要别的文字。）"
        raise RuntimeError(f"{what} 调用失败：{last}")

    def render_items(self, items):
        out = []
        for it in items:
            it = {**it, "text": scrub(it["text"])[0], "with": scrub(it.get("with", ""))[0], "src": scrub(it.get("src", ""))[0],
                  "thread": scrub(it.get("thread", ""))[0], "thread_result": scrub(it.get("thread_result", ""))[0]}
            if it["kind"] == "decision":
                ev = (it["thread"] or "（无）") + (f"（结果：{it['thread_result']}）" if it["thread_result"] else "")
                out.append(f"[{it['id']}] 类型：决定｜时间：{it['hhmm'] or '（不详）'}｜所属事件：{ev}｜涉及（群名、对象，原文）：{it['with'] or '（无）'}｜来源：{it['src'] or '（无）'}\n正文：{it['text']}")
            else:
                out.append(f"[{it['id']}] 类型：待办｜状态：{STATUS_WORD.get(it['status'], it['status'])}｜谁：{clean_who(it['who']) or '（无）'}｜所属事件：{it['thread'] or '（无）'}｜开始：{it['day']}\n正文：{it['text']}")
        return "\n\n".join(out)

    def attribute(self, items, state):
        """给每条标归属。缓存里有（编号 + 正文指纹）就不问；没有的一起问模型；脚本核对，不合格的那条不写。
        返回 ({编号: 归属}, {编号: 失败原因})。"""
        name_lines, allowed = self.people.name_lines()
        allowed = set(allowed)
        cache = state["attr_cache"]
        good, bad, todo = {}, {}, []
        # 项目对照表也进键：writeback_map.json 加项目、改说明后，旧归属自然失效重新问（2026-10-22）
        msig = sha(json.dumps([[p.get("key"), p.get("page"), p.get("about", "")] for p in self.projects], ensure_ascii=False))[:8]
        for it in items:
            key = f"{it['id']}|{sha(it['text'])[:12]}|m{msig}|v{ATTR_VER}"
            it["_key"] = key
            if key in cache:
                good[it["id"]] = cache[key]
                cache[key]["used"] = self.today
            else:
                todo.append(it)
        if not todo:
            return good, bad
        tpl = self.prompt_section("归属")
        projects = "\n".join(f"- key：{p['key']}｜{p.get('title', p['key'])}｜{p.get('about', '')}" for p in self.projects) or "（没有）"
        for i in range(0, len(todo), BATCH):
            chunk = todo[i:i + BATCH]
            prompt = (tpl.replace("{names}", "\n".join(name_lines) or "（没有）").replace("{projects}", projects).replace("{items}", self.render_items(chunk)))
            try:
                raw = self.ask_json(prompt, "归属")
            except RuntimeError as e:
                for it in chunk:
                    bad[it["id"]] = ("call", str(e))
                continue
            got = {}
            for r in raw.get("items") if isinstance(raw.get("items"), list) else []:
                if isinstance(r, dict) and r.get("id"):
                    got[str(r["id"]).strip()] = r
            for it in chunk:
                r = got.get(it["id"])
                if r is None:
                    bad[it["id"]] = ("call", "模型没给这一条的归属")
                    continue
                att, err = self.check_attr(r, allowed, it["kind"])
                if err:
                    bad[it["id"]] = ("invalid", err)
                else:
                    if att.get("note"):
                        self.problem(it["day"], it["id"], att.pop("note"))
                    att["used"] = self.today
                    cache[it["_key"]] = att
                    good[it["id"]] = att
        return good, bad

    def check_attr(self, r, allowed, kind="decision"):
        """脚本核对模型给的归属。→ (干净的归属, 错误)。
        待办（kind=todo）：类别只能用 TODO_CATS，模型给了别的（决策、否决、偏好）就退回「状态」并带一条 note 让调用方记问题，不丢整行；
        待办的主体不听模型的（make_record 按账本的「谁」定），所以这里也不核对它。"""
        persons = r.get("persons")
        if persons is None:
            persons = []
        if not isinstance(persons, list):
            return None, "persons 不是数组"
        ps = []
        for p in persons:
            p = str(p).strip()
            if not p or p in ("我", "本人") or p in owner_names():
                continue
            if p not in allowed:
                return None, f"模型给了不在人名清单里的人名「{p}」"
            if p not in ps:
                ps.append(p)
        cat = str(r.get("category") or "").strip()
        if cat not in CATS:
            return None, f"模型给了不在受控词表里的类别「{cat}」"
        note = ""
        if kind == "todo" and cat not in TODO_CATS:
            note = f"待办的类别不能用「{cat}」（只能 {'、'.join(TODO_CATS)}），已退回「{TODO_CAT_FALLBACK}」"
            cat = TODO_CAT_FALLBACK
        subject = str(r.get("subject") or "").strip() or "我"
        if kind == "todo":
            subject = "我"
        elif subject != "我" and subject not in allowed:
            return None, f"模型给了不在人名清单里的主体「{subject}」"
        proj = r.get("project")
        proj = None if proj in (None, "", "null", "无") else str(proj).strip()
        if proj is not None and proj not in self.proj_by_key:
            return None, f"模型给了不在项目对照表里的项目「{proj}」"
        al = r.get("aliases") if isinstance(r.get("aliases"), list) else []
        aliases = []
        for a in al:
            a = cell(str(a)).replace("；", " ").replace(";", " ").strip()
            if a and a not in aliases:
                aliases.append(a[:24])
        priv = r.get("private")
        priv = priv.strip().lower() in ("true", "1", "是") if isinstance(priv, str) else bool(priv)
        out = {"persons": ps, "project": proj, "category": cat, "subject": subject, "aliases": aliases[:2], "private": priv}
        if note:
            out["note"] = note
        return out, ""

    # ---------------------------------------------------------- 记录和行
    def person_page(self, name, rid, day):
        """名字 → 人物主页相对路径；没对上记进「没对上的人」。"""
        r = self.people.resolve(name)
        if r["status"] == "ok":
            return self.people.rel(r["file"])
        u = self.unmatched.setdefault(name, {"status": r["status"], "detail": r["detail"], "ids": []})
        if r.get("pid"):
            u["pid"] = r["pid"]
        if rid not in u["ids"]:
            u["ids"].append(rid)
        return None

    def who_persons(self, who):
        """账本「谁」（已去掉括号限定语）→ 认得出人物页的名字（「赵工/商家发货」拆开逐个认），认不出的不要。"""
        parts = split_who(who)
        return [x for x in dict.fromkeys(parts) if self.people.resolve(x)["status"] == "ok"]

    def subject_cell(self, subject, rid, day):
        if subject == "我":
            return "我"
        r = self.people.resolve(subject)
        if r["status"] == "ok":
            return "[[" + self.people.rel(r["file"])[len(PEOPLE_DIR) + 1:-3] + "]]"
        parts = split_who(subject)
        if len(parts) > 1:                             # 「赵工/商家发货」：拆开逐个认，认出的写链接、其余原样；一个都认不出才算没对上
            got = [self.people.resolve(x) for x in parts]
            if any(g["status"] == "ok" for g in got):
                return "/".join("[[" + self.people.rel(g["file"])[len(PEOPLE_DIR) + 1:-3] + "]]" if g["status"] == "ok" else cell(scrub(x)[0])
                                for x, g in zip(parts, got))
        u = self.unmatched.setdefault(subject, {"status": r["status"], "detail": r["detail"], "ids": []})
        if r.get("pid"):
            u["pid"] = r["pid"]
        if rid not in u["ids"]:
            u["ids"].append(rid)
        return cell(scrub(subject)[0])                 # 对不上的名字原样写进主体列，名字里带卡号、身份证号之类的要抹（手机号不抹，2026-10-21）

    def make_record(self, it, att):
        """条目 + 归属 → 记录（含每个目标页要写的那一行）。"""
        rid, day = it["id"], it["day"]
        text = cell(self.clean(it["text"], day, rid))
        quote = cell(self.clean(short_quote(it["quote"]), day, rid))
        when = it["date"] + (" " + it["hhmm"] if it["hhmm"] else "")
        ev = day_link(it["day"]) + (" " + it["hhmm"] if it["hhmm"] else "") + (f"「{quote}」" if quote else " 无原话")
        if it["kind"] == "decision":
            status_cell = "已定" + f"<!--pr:{rid}-->"
        else:
            remind = it.get("remind_on") if it["status"] in ("open", "waiting") else ""        # 办完、不做了的，提醒日已经没意义
            note = cell(self.clean(it.get("close_note") or "", day, rid)) if it["status"] in ("done", "dropped") else ""
            status_cell = (STATUS_WORD.get(it["status"], it["status"]) + (f"，{mmdd(remind)} 提醒" if remind else "")
                           + (f"：{note}" if note else "") + f"<!--pr:{rid}-->")      # 不做了、已办带上为什么（账本最后那句），不然「预计 10-24 发货｜不做了」看不懂
        subj, cat = att["subject"], att["category"]
        if it["kind"] == "todo":
            # 待办的主体由脚本按账本的「谁」定，不听模型：本人 → 我；其余 → 按认人规矩写人物页链接，认不出写原名（subject_cell 处理）
            who = str(it.get("who") or "").strip()
            subj = "我" if clean_who(who) in ("", "本人", "我") or clean_who(who) in owner_names() else who
            if cat not in TODO_CATS:                      # 老缓存里的词也兜住
                cat = TODO_CAT_FALLBACK
        aliases = [cell(self.clean(a, day, rid)) for a in att["aliases"]]
        if cat in ALIAS_REQUIRED and not aliases:
            self.problem(day, rid, f"{cat}类没有检索别名（规范要求必填），行照写、别名留空")
        persons = list(att["persons"])                    # 不改归属缓存里的原话
        if it["kind"] == "todo" and subj != "我" and not persons and clean_who(subj) != subj:
            persons = self.who_persons(clean_who(subj))   # 账本「谁」带不确定括号（阿梅（大概））时模型常不敢归人：括号去掉后认得出的，按这个人归
        pages = []
        for pn in persons:
            pg = self.person_page(pn, rid, day)
            if pg and pg not in pages:
                pages.append(pg)
        rec = {"id": rid, "kind": it["kind"], "day": it["day"], "time": when, "text": text, "status": it["status"], "remind_on": it.get("remind_on", ""),
               "closed": it.get("closed", ""), "who": it.get("who", ""), "thread": it.get("thread", ""), "persons": persons, "project": att["project"],
               "category": cat, "subject": subj, "aliases": aliases, "private": att["private"], "person_pages": pages, "rows": {}}

        def row(subject_cell_):
            return "| " + " | ".join([when, subject_cell_, text, cat, ev, status_cell, "；".join(aliases)]) + " |"

        subj_cell = self.subject_cell(subj, rid, day)
        for pg in pages:
            rec["rows"][pg] = row(subj_cell)
        if it["kind"] == "decision":
            rec["rows"][DECISION_PAGE] = row("我")
        return rec

    # ---------------------------------------------------------- 人物名册自动补齐（auto_person，默认关）
    @staticmethod
    def auto_name_problem(name):
        """这个名字能不能自动建人物页 → 不行的原因，行返回 ""。"""
        n = str(name or "").strip()
        if len(n) < 2 or len(n) > 20:
            return "名字不在 2 到 20 个字之内"
        if re.search(r'[/\\:*?"<>|\[\]#^\n\r\t]', n) or n.startswith("."):
            return "名字里有不能放进页名的字符"
        if re.search(r"@openim|@chatroom|^wxid_|^\d+$", n) or scrub(n)[0] != n or re.search(r"\d{6,}", n):
            return "名字像账号 id，或带着长串数字（手机号、卡号）"
        if n.casefold().replace(" ", "") in GENERIC_NAMES:
            return "泛称，不是具体的人"
        if n in owner_names():
            return "是本人，不建人物页"
        if any(w in n for w in NOT_PERSON_WORDS):
            return "名字里带群、公司、平台一类的字，更像群或机构"
        if not re.search(r"[A-Za-z一-鿿]", n):
            return "名字里没有文字"
        return ""

    @staticmethod
    def auto_safe_name(name):
        """微信备注常用「|」隔开中英文名（「小明|Ming_abc」），放不进页名：换成空格当正名，原名记进名册 aliases 照样认得出（10-24 一位这样写备注的联系人因此没建页、近况被丢）。
        「/」「、」不换：「张三/李四」多半是两个人，照旧不建。"""
        return " ".join(str(name or "").replace("|", " ").split())

    def auto_candidates(self, items, good):
        """这一轮要用到、却没对上人物主页的名字 → {名字: {ids, days, src}}。src：model = 模型从人名清单里挑的（persons、决定的 subject）；who = 待办账本「谁」那一栏的自由文字。"""
        out = {}

        def add(name, it, src):
            name = str(name or "").strip()
            if not name or name in ("我", "本人", "用户") or name in owner_names():
                return
            if self.people.resolve(name)["status"] in ("ok", "multi"):
                return
            c = out.setdefault(name, {"ids": [], "days": [], "src": set()})
            if it["id"] not in c["ids"]:
                c["ids"].append(it["id"])
            if it["day"] not in c["days"]:
                c["days"].append(it["day"])
            c["src"].add(src)
        for it in items:
            att = good.get(it["id"])
            if not att:
                continue
            for pn in att["persons"]:
                add(pn, it, "model")
            if it["kind"] == "decision" and att["subject"] not in ("", "我"):
                add(att["subject"], it, "model")
            if it["kind"] == "todo":
                who = clean_who(str(it.get("who") or "").strip())          # 「阿梅（大概）」按「阿梅」记，和别处写的阿梅合成一个
                if who and who not in ("本人", "我") and who not in owner_names() and self.people.resolve(who)["status"] not in ("ok", "multi"):
                    parts = split_who(who)
                    if len(parts) > 1 and any(self.people.resolve(x)["status"] == "ok" for x in parts):
                        continue                  # 「赵工/商家发货」：认出一个就不算没对上（subject_cell 同一个规矩）
                    for x in (parts if len(parts) > 1 else [who]):
                        add(x, it, "who")
        return out

    def auto_page_for(self, p):
        """名册里这个人该建的主页（相对路径）：wiki_main 本来就是「人物与资料整理」页（文件不在了）就用它，否则 wiki/people/<名字>人物与资料整理.md。"""
        wm = str(p.get("wiki_main") or "")
        base = os.path.basename(wm)
        if wm and base.endswith(MAIN_SUFFIX + ".md") and "****" not in base:
            return wm
        return f"{PEOPLE_DIR}/{p['name']}{MAIN_SUFFIX}.md"

    def auto_people(self, items, good):
        """写回报告「没对上的人」里能自动补的补上：名册里有他、缺人物主页 → 建最简主页并回填名册 wiki_main；名册里也没有 → 新增名册条目并建主页。
        开关 auto_person 关着就什么都不做；没有名册文件不动；预演（--dry-run）只记「将会做什么」。"""
        if not features.auto_person_on():
            return
        self.auto_on = True
        cands = self.auto_candidates(items, good)
        reg = self.registry
        changed = False
        for name, c in cands.items():
            ent = {"name": name, "canon": "", "ids": c["ids"], "days": c["days"], "action": "skip", "pid": "", "page": "", "reason": "", "done": False}
            self.auto_log.append(ent)
            if not reg:
                ent["reason"] = "人物名册文件不存在"
                continue
            m = reg.find(name)
            if m["status"] == "ambiguous":
                ent["reason"] = "名册里这个名字对到多个人，不猜：" + "、".join(m["ids"])
                continue
            if m["status"] == "ok":
                p = m["person"]
                ent["pid"], ent["canon"] = p["id"], p["name"]
                if p.get("kind") in ("self", "system"):
                    ent["reason"] = f"名册里是 {p.get('kind')} 类，不建"
                    continue
                bad = self.auto_name_problem(p["name"])
                if bad:
                    ent["reason"] = f"名册正名「{p['name']}」不能自动建页：{bad}"
                    continue
                rel = self.auto_page_for(p)
                owner = reg.person_of_page(rel)
                if owner is not None and owner is not p:
                    ent["reason"] = f"{rel} 已经是名册 {owner['id']} 的页，不动"
                    continue
                ent.update(action="page", page=rel)
            else:
                if c["src"] == {"who"}:
                    ent["reason"] = "只出现在待办账本「谁」那一栏（自由文字），名册里没有，不当作人新建"
                    continue
                safe = self.auto_safe_name(name)
                bad = self.auto_name_problem(safe)
                if bad:
                    ent["reason"] = bad
                    continue
                ent.update(action="add", page=f"{PEOPLE_DIR}/{safe}{MAIN_SUFFIX}.md", canon=safe if safe != name else "")
            if self.dry:
                continue
            err = self.auto_apply(ent, c, m.get("person"))
            if err:
                ent["reason"] = err
                self.problem(c["days"][0] if c["days"] else "", c["ids"][0] if c["ids"] else "", f"auto_person「{name}」没做成：{err}")
            else:
                ent["done"] = True
                changed = True
        if changed:                      # 名册、人物页变了：重读，后面的行才写得到新页
            self.registry = registry.load(self.root)
            self.people = People(self.root, self.cards, self.wechat, registry=self.registry)

    def auto_apply(self, ent, c, p):
        """真做：add = 先新增名册条目（wiki_main 指向要建的页）再建页；page = 先建页再回填名册。失败返回原因。任何一步失败下一晚会接着补（名册里有、页缺 → 走 page 这条）。"""
        rel, name = ent["page"], (p["name"] if p else (ent.get("canon") or ent["name"]))
        raw = ent["name"]
        relation = (p or {}).get("relation") or ""
        if ent["action"] == "add":
            def ed(text):
                rows = [r for _i, _ln, r in registry.parse_text(text) if r]
                reg_rows = registry.Registry(rows)
                hit = next((h for h in (reg_rows.find(n) for n in dict.fromkeys((name, raw))) if h["status"] != "none"), {"status": "none"})
                if hit["status"] != "none":
                    return None, "加锁后再查，名册里已经有这个名字了（" + ",".join(hit["ids"]) + "），不重复加"
                pid = registry.next_id(rows)
                row = registry.new_row(pid, name, first_seen=min(c["days"]) if c["days"] else self.today, wiki_main=rel, wechat=self.auto_wechat(raw),
                                       aliases=[raw] if raw != name else None,
                                       source=f"写回自动新增（auto_person，{self.today} 跑）：{'、'.join(sorted(c['days']))} 的{c.get('from', '归属')}里出现「{name}」，人物名册、人物卡、微信人名对照、页名规矩都没有对上"
                                              f"（出现在 {'、'.join(c['ids'][:6])}{'……' if len(c['ids']) > 6 else ''}）；身份待本人确认")
                return registry.add_row_text(text, row), row
            row, err = self.reg_edit(ed)
            if err:
                return err
            ent["pid"] = row["id"]
        err = self.make_person_page(rel, name, ent["pid"], relation)
        if err:
            return err
        if ent["action"] == "page":
            old = os.path.basename(str(p.get("wiki_main") or ""))        # 原来的主页是候选/旧页（还在）就把它并进 merged_stems，页不在了就不留空指向
            old_stem = registry.page_base(old[:-3]) if old.endswith(".md") and self.people._fkey.get(registry_stem_key(old)) else None

            def ed2(text):
                new, row = registry.set_wiki_main_text(text, p["id"], rel, old_stem)
                return (new, row) if new is not None else (None, "名册里找不到这个编号 " + p["id"])
            row, err = self.reg_edit(ed2)
            if err:
                return "页建好了（" + rel + "），但回填名册 wiki_main 没成：" + err
        return ""

    def auto_wechat(self, name):
        """人名对照里同名的会话 → 名册 wechat 项（账号 id、备注、昵称）。"""
        out = []
        for wxid, v in (self.wechat or {}).items():
            if isinstance(v, dict) and v.get("type") == "private" and name in (v.get("name"), v.get("remark"), v.get("nick")):
                out.append({"id": wxid, "remarks": [v["remark"]] if v.get("remark") else [], "nick": v.get("nick") or "",
                            "type": "openim" if str(wxid).endswith("@openim") else "personal"})
        return out

    def reg_edit(self, editor):
        """名册写入：加锁（wiki_lock 单页锁）→ 读 → editor(全文) → (新全文, 结果) → 原子替换（写之前核对没被别人改）→ 回读核对。→ (结果, 错误)。名册文件不存在不创建。"""
        path = registry.registry_path(self.root)
        if not path or not os.path.isfile(path):
            return None, "名册文件不存在，不创建"
        try:
            with page_lock(self.root, registry.REL_PATH):
                raw = open(path, "rb").read()
                before = raw.decode("utf-8")
                new, out = editor(before)
                if new is None:
                    return None, out
                if new != before:
                    atomic_write(path, raw, new.encode("utf-8"))
                    back = open(path, "rb").read()
                    if back != new.encode("utf-8"):
                        atomic_write(path, back, raw)
                        return None, "回读核对不对，已把名册放回原样"
                return out, ""
        except PageError as e:
            return None, str(e)
        except Exception as e:  # noqa: BLE001  锁拿不到、读写出错
            return None, f"{type(e).__name__}: {e}"

    def make_person_page(self, rel, name, pid, relation):
        """建最简人物主页。页已经存在不覆盖（算成功）。加页锁，先写临时文件再 link 成目标（目标已存在就不会盖掉）。"""
        path = os.path.join(self.root, rel)
        try:
            with page_lock(self.root, rel):
                if os.path.exists(path):
                    return ""
                os.makedirs(os.path.dirname(path), exist_ok=True)
                text = person_page_text(name, pid, self.today, relation, candidate_carry(self.root, name, pid))
                with tempfile.NamedTemporaryFile(dir=os.path.dirname(path), prefix=".writeback-", delete=False) as fh:
                    tmp = fh.name
                    fh.write(text.encode("utf-8"))
                    fh.flush()
                    os.fsync(fh.fileno())
                try:
                    os.chmod(tmp, 0o644)
                    os.link(tmp, path)
                finally:
                    os.unlink(tmp)
                if open(path, "rb").read().decode("utf-8") != text:
                    return "建页后回读核对不对"
        except Exception as e:  # noqa: BLE001
            return f"建页失败 {type(e).__name__}: {e}"
        return ""

    # ---------------------------------------------------------- 人物近况 + 日页人物链接（person_facts，默认关）
    def _ask_llm_facts(self, prompt, cwd):
        return llm.run("writeback_facts", prompt, cwd=cwd)

    def wechat_summary(self, day):
        """微信线摘要全文；文件不在返回 None。目录：环境变量 SKEL_WB_WECHAT_SUMMARY（测试用），默认 <个人记录>/微信/摘要。"""
        base = os.environ.get("SKEL_WB_WECHAT_SUMMARY") or os.path.join(os.path.dirname(core.PHONES), "微信", "摘要")
        try:
            with open(os.path.join(base, f"{day}.md"), encoding="utf-8") as f:
                return f.read()
        except OSError:
            return None

    def wechat_raw_dir(self):
        """微信原始消息目录（<D>/chats/*.json 在它下面）；环境变量 SKEL_WB_WECHAT_RAW（测试用），默认 <个人记录>/微信/原料。"""
        return os.environ.get("SKEL_WB_WECHAT_RAW") or os.path.join(os.path.dirname(core.PHONES), "微信", "原料")

    def rec_names(self):
        """人名清单里所有的名字和别名（挑录音片段时认人名用），缓存；人物页或名册变了（auto_person 建了新页）要清掉。"""
        if getattr(self, "_rec_names", None) is None:
            self._rec_names = sorted(self.people.name_lines()[1])
        return self._rec_names

    def fact_material(self, day, doc):
        """这天给模型的材料 → (全文, 单元[], 微信逐人摘要里的名字[], 统计)。
        四路：综合（05b 的事件、杂项、录音里认出的人）、微信逐人摘要——这两路是整理出来的转述，单元 kind=sum；微信原始消息、录音转写——对方和本人的原话，单元 kind=raw。
        文字都扫过敏感值；quote 就在这些单元里核对，原文单元优先。"""
        notes = self.fact_log.setdefault(day, {}).setdefault("notes", [])
        sums, wx_names = [], []
        for t in doc.get("threads") or []:
            if not isinstance(t, dict):
                continue
            lines = [f"【事件 {t.get('id', '')}】{t.get('title', '')}｜时间：{t.get('time', '')}｜涉及：{t.get('who', '')}"]
            for key, label in (("result", "结果"), ("summary", "摘要")):
                if str(t.get(key) or "").strip():
                    lines.append(f"{label}：{str(t[key]).strip()}")
            steps = [f"- {st.get('time', '')} {st.get('text', '')}".strip() if isinstance(st, dict) else f"- {str(st).strip()}"
                     for st in t.get("steps") or [] if (isinstance(st, dict) and st.get("text")) or (not isinstance(st, dict) and str(st).strip())]
            if steps:
                lines += ["过程：", *steps]
            sums.append((f"综合·{t.get('id', '')}", "\n".join(lines)))
        misc = [str(x).strip() for x in doc.get("misc") or [] if str(x).strip()]
        if misc:
            sums.append(("杂项·", "\n".join("- " + x for x in misc)))
        ppl = []
        for p in doc.get("people") or []:
            if isinstance(p, dict):
                who = str(p.get("who") or "")
                if "无真人" in who or "本人自语" in who:
                    continue
                ppl.append(f"- {p.get('when', '')}｜{who}（{p.get('confidence', '')}）：{p.get('basis', '')}")
        if ppl:
            sums.append(("录音里认出的人·", "\n".join(ppl)))
        wx = self.wechat_summary(day)
        if wx is None:
            self.problem(day, "", "人物近况：这天的微信逐人摘要文件不在，这一路跳过，只用 05b 综合")
            notes.append("微信逐人摘要文件不在，只用 05b 综合")
        else:
            got = parse_wechat_people(wx)
            if not got:
                notes.append("微信逐人摘要里没有「## 逐人」一节（或一个小节都没有）")
            for name, head, body in got:
                wx_names.append(name)
                sums.append((f"微信·{name}", f"### {head}\n{wx_keep_blocks(body)}"))
        sums = [(label, scrub(text)[0]) for label, text in sums]
        wx_blocks, wx_units, wn = load_wechat_raw(self.wechat_raw_dir(), day)
        rec_blocks, rec_units, rn = load_recording(os.path.join(und_root(), day), doc, names=self.rec_names())
        for n in wn + rn:
            notes.append(n)
            self.problem(day, "", "人物近况：" + n)
        units = [make_unit(label, "sum", "微信" if label.startswith("微信·") else "", label, [("", text)]) for label, text in sums] + wx_units + rec_units
        header = {"综合": "当天综合：事件", "杂项": "当天综合：杂项（没归进事件的零碎）", "录音里认出的人": "当天综合：录音里认出的人（谁在场，只是线索，不是事实）",
                  "微信": "微信逐人摘要（整理写的转述，不是原话）"}
        out, cur = [], None
        for label, text in sums:
            g = label.split("·", 1)[0]
            if g != cur:
                out.append(f"===== {header.get(g, g)} =====")
                cur = g
            out.append(text)
        if wx_blocks:
            out += ["===== 微信原始消息（对方和本人发的原话，语音是自动转写，可能有错字）=====", *wx_blocks]
        if rec_blocks:
            out += ["===== 录音原文（逐句转写）=====", *rec_blocks]
        stat = {"sum": len(sums), "wx_chats": len(wx_blocks), "wx_chars": sum(len(u["text"]) for u in wx_units), "rec_windows": len(rec_blocks), "rec_chars": sum(len(u["text"]) for u in rec_units)}
        return "\n\n".join(out), units, wx_names, stat

    @staticmethod
    def fact_done(day, items):
        """这天已经写回的决定和待办（D、L）→ (给模型看的清单, 文字列表)，让模型别重复。"""
        rows, texts = [], []
        for it in items:
            if it["day"] != day:
                continue
            t = " ".join(scrub(it["text"])[0].split())
            rows.append(f"- [{it['id']}] {t}")
            texts.append(t)
        return "\n".join(rows) or "（没有）", texts

    def fact_stage(self, ok_days, items, state):
        """每个处理到的天问一次模型（材料没变用缓存）→ 核对 → ({F 编号: 记录}, {日期: 这天的结果})。结果 {ok, ids, ...}；模型调用失败 ok=False（旧的 F 行留着，下次补）。"""
        new, info = {}, {}
        name_lines, allowed = self.people.name_lines()
        allowed = set(allowed)
        tokens_of = {}                                       # 名字 → 同一行里所有写法（正名、别名），核对「原文片段所在小节里有没有这个人」用
        for ln in name_lines:
            first, _, rest = ln.partition("｜别名：")
            toks = [first] + [x for x in rest.split("、") if x]
            for t in toks:
                tokens_of.setdefault(t, toks)
        tpl = self.prompt_section("近况", PROMPT_FACTS)
        tsha = sha(tpl)[:6]
        pre, _, post = tpl.partition("{material}")
        cache = state["fact_cache"]
        for day in ok_days:
            d8 = day.replace("-", "")
            fl = self.fact_log.setdefault(day, {})
            material, units, wx_names, fl["material"] = self.fact_material(day, self.docs[day])
            self.wx_names[day] = wx_names
            done_txt, done_texts = self.fact_done(day, items)
            key = f"F{d8}|{sha(material + chr(10) + done_txt)[:12]}|{tsha}|v{FACT_VER}"
            if key in cache:
                raw, fl["cache"], fl["calls"] = cache[key]["facts"], True, 0
                cache[key]["used"] = self.today
            else:
                fill = lambda x: x.replace("{day}", day).replace("{names}", "\n".join(name_lines) or "（没有）").replace("{done}", done_txt)      # noqa: E731
                prompt = fill(pre) + material + fill(post)
                c0 = self.model_calls
                try:
                    resp = self.ask_json(prompt, f"人物近况 {day}", fn=self.ask_facts)
                    raw = resp.get("facts")
                    if not isinstance(raw, list):
                        raise RuntimeError("回答里没有 facts 数组")
                except RuntimeError as e:
                    fl.update(ok=False, cache=False, calls=self.model_calls - c0, error=str(e))
                    self.problem(day, "", f"人物近况调用失败，这天的近况这次没写（旧的留着，下次补）：{e}")
                    info[day] = {"ok": False, "ids": []}
                    continue
                except llm.AgentPending as e:               # 方式 B（心跳会话回答）：近况是锦上添花，不能把 D/L 的写回也拦住——记下请求、这天近况下次补，D/L 照写（退出码仍是 4，提醒会话去答）
                    self.pending.append(str(e))
                    fl.update(ok=False, cache=False, calls=self.model_calls - c0, error=f"等心跳会话回答（{e}）")
                    self.problem(day, "", f"人物近况在等心跳会话回答（{e}），这天的近况这次没写，D/L 照写；会话答了以后补跑 writeback --day {day}")
                    info[day] = {"ok": False, "ids": [], "pending": True}
                    continue
                fl["cache"], fl["calls"] = False, self.model_calls - c0
                cache[key] = {"facts": raw, "used": self.today}
            lo = (dt.date.fromisoformat(day) - dt.timedelta(days=FACT_PRIOR_DAYS)).isoformat()
            prior = [(pg, r["text"]) for r in list(state["records"].values()) + list(new.values())
                     if r.get("kind") == "fact" and lo <= r["day"] < day for pg in r.get("person_pages", [])]      # 更早的天里同一个人页上已经写过的近况
            good = self.fact_auto(day, self.check_facts(day, raw, units, allowed, tokens_of, done_texts, prior))
            recs = {}
            for n, f in enumerate(sorted(good, key=lambda f: (f["hhmm"] or "99:99", f["idx"])), 1):
                rid = f"F{d8}-{n:02d}"
                recs[rid] = self.make_fact_record(day, rid, f)
            new.update(recs)
            fl.update(ok=True, raw=len(raw), kept=len(recs))
            info[day] = {"ok": True, "ids": sorted(recs)}
        return new, info

    def check_facts(self, day, raw, units, allowed, tokens_of, done_texts, prior=()):
        """代码核对模型挑的近况，不信模型。→ 合格的 [dict]；不合格的丢掉并记进问题清单和 self.fact_drops。"""
        ref = f"F{day.replace('-', '')}-?"
        drops = self.fact_drops.setdefault(day, [])
        good, per_page, seen = [], {}, []

        def drop(person, text, why):
            text = " ".join(str(text).split())
            drops.append((person, text, why))
            self.problem(day, ref, f"近况被丢（{why}）：{person}｜{text[:50]}")

        def unmatched(person, status, detail):
            u = self.unmatched.setdefault(person, {"status": status, "detail": detail, "ids": []})
            if ref not in u["ids"]:
                u["ids"].append(ref)
        for idx, f in enumerate(raw):
            if not isinstance(f, dict):
                drop("", str(f)[:50], "不是对象")
                continue
            person = str(f.get("person") or "").strip()
            text = " ".join(str(f.get("text") or "").split()).rstrip("。.；;，, ")        # 末尾的句号去掉：「现在」块里文字后面还要接「，[[日页]]」
            if not person or not text:
                drop(person, text, "没给 person 或 text")
                continue
            if person in FACT_SELF or person in owner_names():
                drop(person, text, "写的是本人自己的事，不进别人的页")
                continue
            if person not in allowed:
                unmatched(person, "not_in_list", "近况里模型给了不在人名清单里的名字")
                drop(person, text, "不在人名清单里")
                continue
            r = self.people.resolve(person)
            plan = None                                   # auto_person 开着、名册里有他缺主页（或名册里没有、名字像人名）→ 这条近况核对过关后自动补页，不丢
            if r["status"] != "ok":
                plan, why_not = self.fact_auto_plan(person, r)
                if plan is None:
                    unmatched(person, r["status"], r["detail"])
                    if r.get("pid"):
                        self.unmatched[person]["pid"] = r["pid"]
                    drop(person, text, f"人物页没对上（{r['status']}）" + (f"；auto_person 没建：{why_not}" if why_not else ""))
                    continue
            page = plan["page"] if plan else self.people.rel(r["file"])
            cat = str(f.get("category") or "").strip()
            if cat not in FACT_CATS:
                if cat not in CATS:
                    drop(person, text, f"类别「{cat}」不在词表里")
                    continue
                self.problem(day, ref, f"近况的类别「{cat}」不在可用的词里（只能 {'、'.join(FACT_CATS)}），已退回「{FACT_CAT_FALLBACK}」：{person}｜{text[:30]}")
                cat = FACT_CAT_FALLBACK
            if re.search(r"…|\.\.\.|⋯", text):
                drop(person, text, "text 里有省略号")
                continue
            if len(text) > FACT_TEXT_MAX:
                drop(person, text, f"text 太长（{len(text)} 字）")
                continue
            q_raw = " ".join(str(f.get("quote") or "").split())
            nq, _ = qnorm(q_raw)
            if len(nq) < FACT_QUOTE_MIN:
                drop(person, text, f"原文片段没给或太短（不到 {FACT_QUOTE_MIN} 个字），不能算核实：「{q_raw}」")
                continue
            span, hits, where = find_quote(nq, units)
            if span is None:
                drop(person, text, f"原文片段在材料里找不到：「{q_raw[:40]}」")
                continue
            u0 = units[where[0]]
            ev = u0["kind"]                                    # raw = 在微信原始消息或录音转写里逐字找到；sum = 只在整理出的摘要里找到
            if plan and plan["action"] == "add" and ev != "raw":
                unmatched(person, r["status"], r["detail"])
                drop(person, text, f"人物页没对上（{r['status']}）；auto_person 没建：名册里没有他，这条只在整理摘要里找到、不是原话，不为它新建名册条目和主页（要原文核到才新建）")
                continue
            if any(L.sim(text, d) >= FACT_DUP_SIM for d in done_texts):
                drop(person, text, "和这天已登记的决定或待办重复")
                continue
            if any(pg == page and L.sim(text, t) >= FACT_PRIOR_SIM for pg, t in prior):
                drop(person, text, "近几天这个人页上已经写过一样的事")
                continue
            if any(pg == page and (nq in q or q in nq) for pg, q in seen):
                drop(person, text, "同一页同一段原文已经写过了")
                continue
            if per_page.get(page, 0) >= FACT_PER_PERSON:
                drop(person, text, f"超过每人每天 {FACT_PER_PERSON} 条")
                continue
            seen.append((page, nq))
            per_page[page] = per_page.get(page, 0) + 1
            toks = [t for t in tokens_of.get(person, [person]) if len(t) >= 2]
            warn = ""
            if toks and not any(t in units[k]["label"] + " " + units[k]["ctx"] + " " + units[k]["text"] for k in hits for t in toks):
                warn = f"核对提示：原文片段所在的会话或小节里没有出现「{person}」的名字或别名，可能安错了人，请人看一眼"
                self.problem(day, ref, f"{warn}：{text[:40]}")
            if ev == "raw":
                hhmm, srcw = unit_time(u0, where[1]), u0["src"]                 # 原文里的时刻是代码从消息、转写里取的，比模型报的准
            else:
                hhmm = hhmm_of(f.get("time"))
                srcw = next((w for w in FACT_SRC_WORDS if w in str(f.get("src") or "")), u0["src"])
                if not srcw:
                    srcw = "录音"
                    self.problem(day, ref, f"近况的来源没写清是微信、录音还是电脑，按录音记：{person}｜{text[:30]}")
            al = f.get("aliases") if isinstance(f.get("aliases"), list) else []
            aliases = []
            for a in al:
                a = cell(str(a)).replace("；", " ").replace(";", " ").strip()
                if a and a not in aliases:
                    aliases.append(a[:24])
            good.append({"idx": idx, "person": person, "page": page, "hhmm": hhmm, "cat": cat, "text": text, "quote": span[:FACT_QUOTE_MAX], "ev": ev, "srcw": srcw,
                         "src": " ".join(str(f.get("src") or "").split())[:30], "conf": "确定" if str(f.get("confidence") or "").strip() == "确定" else "大概",
                         "aliases": aliases[:2], "warn": warn, "auto": plan})
        return good

    def fact_auto_plan(self, person, r):
        """近况里的人没对上人物主页（r = resolve 的结果）时，auto_person 能不能自动补 → (方案, 不补的原因)。方案 {action: page|add, pid, canon, page}，规矩和 D/L 的 auto_people 一样：
        名册里有他、缺主页 → page（建最简主页、回填名册 wiki_main）；名册里也没有、名字像人名 → add（新增名册条目、建主页；还要这条近况是原文核到的，在 check_facts 里再卡）。
        不补：auto_person 关着、没有名册、命中多页或名册里对到多个人（不猜）、名册里是本人/系统、名字不像人名、页已经是别人的。"""
        if not features.auto_person_on():
            return None, ""
        reg = self.registry
        if not reg:
            return None, "人物名册文件不存在"
        if r["status"] not in ("none", "candidate_only"):
            return None, "命中多页，不猜"
        m = reg.find(person)
        if m["status"] == "ambiguous":
            return None, "名册里这个名字对到多个人，不猜：" + "、".join(m["ids"])
        if m["status"] == "ok":
            p = m["person"]
            if p.get("kind") in ("self", "system"):
                return None, f"名册里是 {p.get('kind')} 类，不建"
            bad = self.auto_name_problem(p["name"])
            if bad:
                return None, f"名册正名「{p['name']}」不能自动建页：{bad}"
            rel = self.auto_page_for(p)
            owner = reg.person_of_page(rel)
            if owner is not None and owner is not p:
                return None, f"{rel} 已经是名册 {owner['id']} 的页，不动"
            return {"action": "page", "pid": p["id"], "canon": p["name"], "page": rel}, ""
        safe = self.auto_safe_name(person)
        bad = self.auto_name_problem(safe)
        if bad:
            return None, bad
        return {"action": "add", "pid": "", "canon": safe if safe != person else "", "page": f"{PEOPLE_DIR}/{safe}{MAIN_SUFFIX}.md"}, ""

    def fact_auto(self, day, good):
        """check_facts 标了 auto 的近况：把要用的人物页和名册条目真补上（预演只记「将会做什么」，并在 self.virtual 里放一份虚拟的新页，让预演也看得到 F 行写在哪）。
        某个人补失败，他这天的近况整条丢（记问题）。→ 留下来的 good。成功补了页就重读名册和人物页索引，后面才认得出新页。"""
        autos = [f for f in good if f.get("auto")]
        if not autos:
            return good
        d8 = day.replace("-", "")
        ids = {}
        for n, f in enumerate(sorted(good, key=lambda f: (f["hhmm"] or "99:99", f["idx"])), 1):
            if f.get("auto"):
                ids.setdefault(f["auto"]["page"], []).append(f"F{d8}-{n:02d}")
        failed, changed = {}, False
        plans = {}
        for f in autos:
            plans.setdefault(f["auto"]["page"], (f["person"], f["auto"]))
        for page, (person, plan) in plans.items():
            fids = ids[page]
            ent = next((e for e in self.auto_log if self.dry and e["page"] == page and e["action"] == plan["action"]), None)      # 预演时 D/L 那边可能已经为同一个人记过一条，合并
            if ent is None:
                ent = {"name": person, "canon": plan["canon"], "ids": [], "days": [], "action": plan["action"], "pid": plan["pid"], "page": page, "reason": "", "done": False}
                self.auto_log.append(ent)
            ent["ids"] += [i for i in fids if i not in ent["ids"]]
            if day not in ent["days"]:
                ent["days"].append(day)
            c = {"ids": ent["ids"], "days": ent["days"], "src": {"fact"}, "from": "人物近况"}
            p = self.registry.get(plan["pid"]) if plan["pid"] else None
            if self.dry:
                self.virtual[page] = person_page_text(plan["canon"] or person, plan["pid"] or "p-????", self.today, (p or {}).get("relation") or "")
                if plan["pid"]:
                    self.virtual_owner[page] = plan["pid"]
                continue
            err = self.auto_apply(ent, c, p)
            if err:
                ent["reason"] = err
                failed[page] = err
                self.problem(day, fids[0], f"auto_person「{person}」没做成（近况）：{err}")
            else:
                ent["done"] = True
                changed = True
        if changed:
            self.registry = registry.load(self.root)
            self.people = People(self.root, self.cards, self.wechat, registry=self.registry)
            self._rec_names = None
        keep = []
        for f in good:
            if f.get("auto") and f["auto"]["page"] in failed:
                text = " ".join(str(f["text"]).split())
                self.fact_drops.setdefault(day, []).append((f["person"], text, "自动补人物页没成功：" + failed[f["auto"]["page"]]))
                self.problem(day, f"F{d8}-?", f"近况被丢（自动补人物页没成功）：{f['person']}｜{text[:50]}")
            else:
                keep.append(f)
        return keep

    def make_fact_record(self, day, rid, f):
        """核对过的近况 → 记录（含要写进那个人页的一行）。"""
        text = cell(self.clean(f["text"], day, rid))
        quote = cell(self.clean(short_quote(f["quote"]), day, rid))
        hh = f["hhmm"]
        when = day + (" " + hh if hh else "")
        ev = day_link(day) + f" {f['srcw']}" + (" " + hh if hh else "") + (f"「{quote}」" if f["ev"] == "raw" and quote else FACT_EV_SUM)      # 原文里核到才有「」；只在整理出的摘要里有的，不加引号、写明据摘要
        status_cell = FACT_STATUS + ("（大概）" if f["conf"] == "大概" else "") + f"<!--pr:{rid}-->"
        aliases = [cell(self.clean(a, day, rid)) for a in f["aliases"]]
        if f["cat"] in ALIAS_REQUIRED and not aliases:
            self.problem(day, rid, f"{f['cat']}类没有检索别名（规范要求必填），行照写、别名留空")
        subj = "[[" + os.path.basename(f["page"])[:-3] + "]]" if f.get("auto") else self.subject_cell(f["person"], rid, day)      # 自动补的页（预演时还没建）直接按计划的页名写链接
        row = "| " + " | ".join([when, subj, text, f["cat"], ev, status_cell, "；".join(aliases)]) + " |"
        return {"id": rid, "kind": "fact", "day": day, "time": when, "text": text, "status": "fact", "remind_on": "", "closed": "", "who": "", "thread": "",
                "persons": [f["person"]], "project": None, "category": f["cat"], "subject": f["person"], "aliases": aliases, "private": False,
                "person_pages": [f["page"]], "rows": {f["page"]: row}, "conf": f["conf"], "src": f["src"], "quote": quote, "ev": f["ev"], "srcw": f["srcw"], "warn": f["warn"]}

    def apply_daypages(self, ok_days, state):
        """日页「## 人」下面的人物页链接块：这天的 D、L、F 里写到的人物页，加上微信逐人摘要里认得出主页的人；只动我们的块。"""
        recs = state["records"].values()
        for day in ok_days:
            pages = []
            for kind in ("decision", "todo", "fact"):
                for r in sorted((r for r in recs if r.get("day") == day and r.get("kind") == kind), key=lambda r: r["id"]):
                    for rel in r.get("person_pages", []):
                        if rel not in pages:
                            pages.append(rel)
            for name in self.wx_names.get(day, []):
                r = self.people.resolve(name)
                if r["status"] == "ok" and self.people.rel(r["file"]) not in pages:
                    pages.append(self.people.rel(r["file"]))
            stems = [os.path.basename(rel)[:-3] for rel in pages]
            bases = [st[:-len(MAIN_SUFFIX)].strip() if st.endswith(MAIN_SUFFIX) else st for st in stems]
            shorts = [person_short(b) for b in bases]
            links = [f"[[{st}|{b if shorts.count(sh) > 1 else sh}]]" for st, b, sh in zip(stems, bases, shorts)]      # 显示名取第一段；两个人第一段一样（吴洋、吴洋-朋友）就都写全名，免得链接看着是同一个人
            line = ("人物页：" + "、".join(links)) if links else ""
            res = self.do_page(f"{DAYPAGE_DIR}/{day} 个人记录.md", "daypage", lambda t, line=line: edit_day_page(t, line))
            self.page_results.append(res)
            self.fact_log.setdefault(day, {})["daypage"] = (line, res)

    # ---------------------------------------------------------- state
    def load_state(self):
        d = core.load_json(state_path(), None)
        if not isinstance(d, dict):
            d = {}
        d.setdefault("version", 1)
        d.setdefault("days", {})
        d.setdefault("records", {})
        d.setdefault("attr_cache", {})
        d.setdefault("pages", {})
        if self.facts_on:                     # 关着的时候不加这两个键，state.json 和没有这个功能时一样
            d.setdefault("fact_days", {})
            d.setdefault("fact_cache", {})
        if self.profile_on:                   # 同上：档案块写在哪些页（数据没了要回头删块）
            d.setdefault("profile_pages", [])
        return d

    @contextlib.contextmanager
    def run_lock(self):
        if self.dry:
            yield
            return
        os.makedirs(wb_dir(), exist_ok=True)
        fd = os.open(os.path.join(wb_dir(), ".lock"), os.O_CREAT | os.O_RDWR, 0o644)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                raise RuntimeError("写回已经有一份在跑（<时间线>/写回/.lock 被占着）")
            yield
        finally:
            os.close(fd)

    # ---------------------------------------------------------- 主流程
    def execute(self):
        if not vault_root():
            return {"ok": False, "code": 2, "error": "没配知识库（paths.vault），写回关闭"}
        if not os.path.isdir(core.TL_ROOT):
            return {"ok": False, "code": 2, "error": f"数据目录里没有时间线（{core.TL_ROOT} 不存在），跳过写回"}
        if self.dry:
            ts = time.strftime("%Y%m%d-%H%M%S")
            self.out_dir = os.path.join(wb_dir(), "dryrun", ts)
            k = 1
            while os.path.exists(self.out_dir):
                k += 1
                self.out_dir = os.path.join(wb_dir(), "dryrun", f"{ts}-{k}")
            os.makedirs(self.out_dir)
        else:
            self.out_dir = wb_dir()
            os.makedirs(self.out_dir, exist_ok=True)
        with self.run_lock():
            return self._execute()

    def _execute(self):
        self.facts_on = features.person_facts_on()
        self.profile_on = features.person_profile_on()
        self.load_static()
        if self.profile_on:
            self.tables = money_tables.read_tables(self.root)
        state = self.load_state()
        prev_records = json.loads(json.dumps(state["records"]))
        # 上次没写全的天（归属调用失败等）自动补上，最多试 3 个晚上
        days = list(self.days)
        for d, v in sorted(state["days"].items()):
            if v.get("incomplete") and v.get("attempts", 0) < 3 and d not in days:
                days.append(d)
                log(f"  {d} 上次有条目没写成，这次一起补")
        if self.facts_on:
            for d, v in sorted(state["fact_days"].items()):
                if v.get("incomplete") and v.get("attempts", 0) < 3 and d not in days:
                    days.append(d)
                    log(f"  {d} 上次人物近况没写成，这次一起补")
        days = sorted(set(days))

        # ---- 读各天的决定
        dec_items, ok_days, day_ids = [], [], {}
        for day in days:
            doc, why = self.load_day(day)
            if doc is None:
                self.skipped.append((day, why))
                log(f"  {day} 跳过：{why}")
                continue
            ok_days.append(day)
            self.docs[day] = doc
            its = self.decision_items(day, doc)
            day_ids[day] = [i["id"] for i in its]
            dec_items += its
        # 这次处理到的那天（和以前写过的最晚那天）：待办的上限、「现在」块的窗口都以它为准
        cands = ok_days + list(state["days"])
        anchor = max(cands) if cands else ""
        if not anchor:
            self.skipped.append(("", "这次没有一天能写（原因见上），以前也没写过，什么都没做"))
        todo_items = self.todo_items(anchor) if anchor else []
        items = dec_items + todo_items

        # ---- 归属（模型）
        good, bad = self.attribute(items, state) if items else ({}, {})
        by_id = {i["id"]: i for i in items}
        for iid, (kind, why) in bad.items():
            self.problem(by_id[iid]["day"], iid, ("归属调用失败，这一条这次没写：" if kind == "call" else "归属不合格，这一条不写：") + why)

        # ---- 人物名册自动补齐（开关 auto_person，默认关）：先补，下面的行才写得到新建的人物页
        self.auto_people(items, good)

        # ---- 人物近况（开关 person_facts，默认关）：每个处理到的天问一次模型，代码核对
        fact_recs, fact_info = self.fact_stage(ok_days, items, state) if (self.facts_on and ok_days) else ({}, {})

        # ---- 新记录 → 要动哪些编号
        records = state["records"]
        new_records = {i["id"]: self.make_record(i, good[i["id"]]) for i in items if i["id"] in good}
        new_records.update(fact_recs)
        touched, gone = set(), set()
        for day in ok_days:
            before = set(state["days"].get(day, {}).get("ids") or [])
            now = set(day_ids[day])
            gone |= before - now                       # 这天的决定比上次少了：多出来的旧行删掉
            touched |= now | (before - now)
            failed = [i for i in day_ids[day] if i in bad]
            state["days"][day] = {"ids": sorted((now - set(failed)) | (set(failed) & before)),
                                  "ran_at": time.strftime("%Y-%m-%dT%H:%M:%S"), "incomplete": failed,
                                  "attempts": (state["days"].get(day, {}).get("attempts", 0) + 1) if failed else 0}
        for day, fi in fact_info.items():            # 近况：这天比上次少了的旧 F 行删掉；调用失败的旧的留着、标未完成，下次补
            before = set(state["fact_days"].get(day, {}).get("ids") or [])
            old = state["fact_days"].get(day, {})
            if fi["ok"]:
                gone |= before - set(fi["ids"])
                touched |= set(fi["ids"]) | before
                state["fact_days"][day] = {"ids": sorted(fi["ids"]), "ran_at": time.strftime("%Y-%m-%dT%H:%M:%S"), "incomplete": False, "attempts": 0}
            else:
                state["fact_days"][day] = {"ids": sorted(before), "ran_at": old.get("ran_at", ""), "incomplete": True,
                                           "attempts": old.get("attempts", 0) + (0 if fi.get("pending") else 1)}      # 等会话回答不算失败，不占「最多 3 个晚上」
        eligible = {i["id"] for i in todo_items}
        old_todos = {rid for rid, r in records.items() if r.get("kind") == "todo"}
        gone |= {rid for rid in old_todos - eligible}  # 不再符合条件（owner 变 AI、被删、since 在范围外……）
        touched |= eligible | old_todos
        touched |= {rid for rid, r in records.items() if r.get("unwritten")}      # 上次某一页没写成功（被锁、指纹保险……）的记录，这次再试
        for rid in touched:
            if rid in new_records:
                records[rid] = new_records[rid]        # 归属失败的（在 bad 里）不动：旧的留着、新的不写
        for rid in gone:
            records.pop(rid, None)
        self.gone = set(gone)

        # ---- 页面
        if anchor:
            self.apply_pages(state, prev_records, touched, gone, anchor)
        if self.facts_on and ok_days:                  # 日页「## 人」下面的人物页链接
            self.apply_daypages(ok_days, state)
        # ---- 存 state（归档那一步可能等模型，先存一次）
        state["last_run"] = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "days": days, "ok_days": ok_days, "dry_run": self.dry, "model_calls": self.model_calls}
        if self.facts_on:
            state["last_run"]["person_facts"] = True
        if self.profile_on:
            state["last_run"]["person_profile"] = True
        self.prune_cache(state)
        state["updated"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        self.save_state(state)
        # ---- 归档
        do_archive = self.archive_flag if self.archive_flag is not None else (self.today[8:10] == "01")
        if do_archive and anchor:
            self.archive_step(state)
        self.write_reports(days, state, anchor, items)
        return {"ok": True, "code": 0, "out_dir": self.out_dir, "reports": self.reports, "problems": self.problems, "skipped": self.skipped,
                "unmatched": self.unmatched, "pages": self.page_results, "days_ok": ok_days, "model_calls": self.model_calls, "state": state,
                "pending": self.pending, "archive_notes": self.archive_notes, "auto_people": self.auto_log}

    def save_state(self, state):
        core.save_json(os.path.join(self.out_dir, "state.json") if self.dry else state_path(), state, indent=1)

    def prune_cache(self, state):
        cut = (dt.date.fromisoformat(self.today) - dt.timedelta(days=120)).isoformat()
        state["attr_cache"] = {k: v for k, v in state["attr_cache"].items() if str(v.get("used", self.today)) >= cut}
        if self.facts_on:
            state["fact_cache"] = {k: v for k, v in state["fact_cache"].items() if str(v.get("used", self.today)) >= cut}

    # ---------------------------------------------------------- 页面
    def archived_checker(self, slug):
        d = os.path.join(self.root, "wiki", "meta", "archives", "ledgers", slug)
        cache = {}

        def check(rid):
            if "text" not in cache:
                txt = ""
                if os.path.isdir(d):
                    for f in sorted(os.listdir(d)):
                        if f.endswith(".md"):
                            txt += open(os.path.join(d, f), encoding="utf-8").read()
                cache["text"] = txt
            return f"<!--pr:{rid}-->" in cache["text"]
        return check

    def apply_pages(self, state, prev_records, touched, gone, anchor):
        records = state["records"]
        win_start = (dt.date.fromisoformat(anchor) - dt.timedelta(days=NOW_DAYS - 1)).isoformat()
        # 每页要增改删的行：新记录里有的 upsert；旧记录里写过、新记录不再写到这页的（人变了、决定没了）delete
        ops = {}

        def op(rel):
            return ops.setdefault(rel, {"upsert": {}, "delete": set(), "known": set()})
        for rid in touched:
            prev, rec = prev_records.get(rid), records.get(rid)
            for rel in (prev or {}).get("rows", {}):
                if rel not in (prev.get("unwritten") or []):
                    op(rel)["known"].add(rid)             # state 记着写成功过的页；上次没写成功的页，这次当新行加，不报「找不到原来那行」
                if rec is None or rel not in rec["rows"]:
                    op(rel)["delete"].add(rid)
            for rel, row in (rec or {}).get("rows", {}).items():
                op(rel)["upsert"][rid] = row
        pages = state["pages"]
        for rec in records.values():
            for rel in rec.get("person_pages", []):
                pages.setdefault(rel, {"kind": "person", "first": rec["day"]})
        # ---- 决策账本
        o = ops.get(DECISION_PAGE)
        if o and (o["upsert"] or o["delete"]):
            spec = {"upsert": o["upsert"], "delete": o["delete"] - set(o["upsert"]), "known": o["known"],
                    "archived": self.archived_checker("user-decision-ledger")}
            self.page_results.append(self.do_page(DECISION_PAGE, "decisions", lambda t, spec=spec: edit_decision_page(t, spec), records))
        # ---- 人物页
        for rel in sorted(pages):
            if pages[rel].get("kind") != "person":
                continue
            f = os.path.basename(rel)
            base = f[:-len(MAIN_SUFFIX + ".md")].strip() if f.endswith(MAIN_SUFFIX + ".md") else f[:-3]
            o = ops.get(rel, {"upsert": {}, "delete": set(), "known": set()})
            mine = [r for r in records.values() if rel in r.get("person_pages", [])]
            hanging = sorted([r for r in mine if r["kind"] == "todo" and r["status"] in ("open", "waiting")], key=lambda r: (r["time"], r["id"]), reverse=True)
            decided = sorted([r for r in mine if r["kind"] == "decision" and r["time"][:10] >= win_start], key=lambda r: (r["time"], r["id"]), reverse=True)
            facts = []
            if self.facts_on:
                fwin = (dt.date.fromisoformat(anchor) - dt.timedelta(days=FACT_NOW_DAYS - 1)).isoformat()
                facts = [self.fmt_fact(r) for r in sorted([r for r in mine if r["kind"] == "fact" and r["day"] >= fwin],
                                                          key=lambda r: (r["time"], r["id"]), reverse=True)[:FACT_NOW_MAX]]
            now = render_now_block(self.today, anchor, [self.fmt_todo(r) for r in hanging], [self.fmt_decision(r) for r in decided],
                                   self.people.old_links(f) if f in self.people.files else [], facts)
            spec = {"short": person_short(base), "now": now,
                    "ledger": {"upsert": o["upsert"], "delete": o["delete"] - set(o["upsert"]), "known": o["known"],
                               "archived": self.archived_checker("personal-record/" + f[:-3])}}
            if self.profile_on:
                spec["profile"] = self.profile_for(rel)
            self.page_results.append(self.do_page(rel, "person", lambda t, spec=spec: edit_person_page(t, spec), records))
        if self.profile_on:
            self.apply_profiles(state, set(rel for rel in pages if pages[rel].get("kind") == "person"))
        # ---- 项目页（整块重写；归属里标了私事的不进；还没有这个块又没有内容就不新建）
        for p in self.projects:
            mine = [r for r in records.values() if r.get("project") == p["key"] and not r.get("private")]
            decs = sorted([r for r in mine if r["kind"] == "decision" and r["time"][:10] >= win_start], key=lambda r: (r["time"], r["id"]), reverse=True)
            tds = sorted([r for r in mine if r["kind"] == "todo" and (r["status"] in ("open", "waiting") or (r.get("closed") and r["closed"] >= win_start))],
                         key=lambda r: (r["time"], r["id"]), reverse=True)
            lines_ = [self.fmt_proj_decision(r) for r in decs] + [self.fmt_proj_todo(r) for r in tds]
            path = os.path.join(self.root, p["page"])
            had = os.path.isfile(path) and marker("recent7", "start") in open(path, encoding="utf-8").read()
            if not lines_ and not had:
                continue
            pages.setdefault(p["page"], {"kind": "project", "first": anchor})
            block = render_recent7_block(self.today, anchor, lines_)
            self.page_results.append(self.do_page(p["page"], "project", lambda t, b=block: edit_project_page(t, b)))

    # ---------------------------------------------------------- 人物页「档案」块（person_profile，默认关）
    def profile_person(self, rel):
        """页 → 名册里拥有这页的人（名册没有、或两个人都认领 = None）。预演里 auto_person 将会建的新页，名册还没回填，按计划里的编号找。"""
        if self.dry and rel in self.virtual_owner:
            return self.registry.get(self.virtual_owner[rel])
        return self.registry.person_of_page(rel) if self.registry else None

    def profile_for(self, rel):
        """这一页该有的档案块（行，含标记）；没有内容 = []。同时记下统计（报告用）。"""
        p = self.profile_person(rel)
        lines, st = profile_block(p, self.tables, self.today)
        if lines:
            kept, kinds = [], []
            for ln in lines:                       # 敏感值再扫一遍（名册的关系、钱表的用途、账户的标识都来自正本表，表写入时已校验过，这是兜底；手机号、邮箱不算）
                new, ks = scrub(ln)
                kept.append(new)
                kinds += ks
            for k in dict.fromkeys(kinds):
                self.problem("", "", f"{rel}：档案块里扫到{k}，已换成{SENS_MASK}")
            lines = kept
            self.profile_log.append({"rel": rel, "pid": p["id"], "name": p["name"], **st})
        return lines

    def apply_profiles(self, state, person_pages):
        """名册里有、钱表或账户表里有他的行、人物页已经存在、但不在 state 的人物页名单里的人：也给他的页写档案块（不新建页，不写别的块）；
        以前写过档案块、这次没内容的页（人从表里没了）把块删掉。state["profile_pages"] 记着哪些页有档案块。"""
        extra = {}
        if self.registry and self.tables:
            for p in self.registry.rows:
                if p.get("kind") in ("self", "system") or not profile_has_rows(p["id"], self.tables):
                    continue
                f = self.people.registry_main(p)
                if f:
                    extra[self.people.rel(f)] = p
        prior_all = set(state.get("profile_pages", []))
        for rel in sorted(prior_all - set(person_pages)):
            extra.setdefault(rel, None)
        for rel in sorted(extra):
            if rel in person_pages or not os.path.isfile(os.path.join(self.root, rel)):
                continue
            prof = self.profile_for(rel)
            if not prof and rel not in prior_all:
                continue
            f = os.path.basename(rel)
            base = f[:-len(MAIN_SUFFIX + ".md")].strip() if f.endswith(MAIN_SUFFIX + ".md") else f[:-3]
            spec = {"short": person_short(base), "now": None, "ledger": {}, "profile": prof}
            self.page_results.append(self.do_page(rel, "profile", lambda t, spec=spec: edit_person_page(t, spec)))
        logged = {r["rel"] for r in self.profile_log}
        errs = {r["rel"] for r in self.page_results if r["error"]}
        state["profile_pages"] = sorted(logged | ((prior_all - logged) & errs))        # 写不成功的页下一晚还要回头处理

    @staticmethod
    def fmt_todo(r):
        s = f"{r['text']}，{STATUS_WORD.get(r['status'], r['status'])}"
        if r.get("remind_on"):
            s += f"，{mmdd(r['remind_on'])} 提醒"
        return s + f"，{day_link(r['day'])}<!--pr:{r['id']}-->"

    @staticmethod
    def fmt_decision(r):
        t = r["time"][5:] if len(r["time"]) >= 10 else r["time"]
        return f"{t} {r['text']}，{day_link(r['day'])}<!--pr:{r['id']}-->"

    @staticmethod
    def fmt_fact(r):
        t = r["time"][5:] if len(r["time"]) >= 10 else r["time"]
        return f"{t} {r['text']}" + ("（大概）" if r.get("conf") == "大概" else "") + f"，{day_link(r['day'])}<!--pr:{r['id']}-->"

    @staticmethod
    def fmt_proj_decision(r):
        t = r["time"][5:] if len(r["time"]) >= 10 else r["time"]
        return f"- {t} 决定：{r['text']}（{day_link(r['day'])}）<!--pr:{r['id']}-->"

    @staticmethod
    def fmt_proj_todo(r):
        s = f"- 待办：{r['text']}，{STATUS_WORD.get(r['status'], r['status'])}"
        if r.get("remind_on") and r["status"] in ("open", "waiting"):
            s += f"，{mmdd(r['remind_on'])} 提醒"
        return s + f"（{day_link(r['day'])}）<!--pr:{r['id']}-->"

    def do_page(self, rel, kind, editor, records=None):
        res = guarded_edit(self.root, rel, editor, self.dry, self.overlay, virtual=self.virtual.get(rel) if self.dry else None)
        res["kind"] = kind
        if records is not None and not self.dry:
            for r in records.values():
                if rel in r.get("rows", {}):
                    un = [x for x in r.get("unwritten", []) if x != rel]
                    if res["error"]:
                        un.append(rel)
                    if un:
                        r["unwritten"] = un
                    else:
                        r.pop("unwritten", None)
        if res["error"]:
            self.problem("", "", f"{rel}：{res['error']}，这一页没写")
        for rid, msg in res["problems"]:
            self.problem("", rid, f"{rel}：{msg}")
        return res

    # ---------------------------------------------------------- 归档
    def archive_step(self, state):
        """每月 1 日（或 --archive）：先对我们的块跑一遍归档（wiki_ledger_archive.archive_block_rows），再给整月都过了保留期、
        已归档、还没有总结句的月份补一句（模型读那个月的归档页）。预演只报告有多少行会被挪走。"""
        wla = vault_module("wiki_ledger_archive")
        if wla is None:
            self.archive_notes.append("知识库里没有 scripts/wiki_ledger_archive.py：本月不做账本归档")
            return
        today = dt.date.fromisoformat(self.today)
        aroot = pathlib.Path(self.root) / "wiki" / "meta" / "archives" / "ledgers"
        start, end = wla.block_markers("personal-record:ledger")
        for rel in sorted(state["pages"]):
            if state["pages"][rel].get("kind") != "person":
                continue
            path = os.path.join(self.root, rel)
            if not os.path.isfile(path):
                continue
            slug = "personal-record/" + os.path.basename(rel)[:-3]
            if self.dry:
                c, _ = wla.archive_block_rows(pathlib.Path(path), start, end, ARCHIVE_KEEP_DAYS, slug, today, apply=False, archive_root=aroot)
                if c:
                    self.archive_notes.append(f"{rel}：预演，有 {c} 行超过 {ARCHIVE_KEEP_DAYS} 天，正式跑会挪进归档页")
                continue
            try:
                with page_lock(self.root, rel):
                    raw = open(path, "rb").read()
                    before_fp = fingerprint(raw.decode("utf-8"))
                    c, m = wla.archive_block_rows(pathlib.Path(path), start, end, ARCHIVE_KEEP_DAYS, slug, today, apply=True, archive_root=aroot)
                    if m:
                        after = open(path, "rb").read()
                        if fingerprint(after.decode("utf-8")) != before_fp:
                            atomic_write(path, after, raw)
                            self.problem("", "", f"{rel}：归档后指纹对不上，已把原内容放回去")
                            continue
                        self.archive_notes.append(f"{rel}：挪走 {m} 行到 wiki/meta/archives/ledgers/{slug}/")
            except Exception as e:  # noqa: BLE001
                self.problem("", "", f"{rel}：归档出错 {type(e).__name__}: {e}")
                continue
            self.month_summaries(rel, slug, aroot, today)

    def month_summaries(self, rel, slug, aroot, today):
        wla = vault_module("wiki_ledger_archive")
        if wla is None:
            return
        d = pathlib.Path(aroot) / slug
        if not d.is_dir():
            return
        cutoff = today - dt.timedelta(days=ARCHIVE_KEEP_DAYS)
        months = []
        for f in sorted(d.glob("*.md")):
            ym = f.stem
            if re.fullmatch(r"\d{4}-\d{2}", ym):
                y, m = int(ym[:4]), int(ym[5:])
                if dt.date(y + (m == 12), m % 12 + 1, 1) - dt.timedelta(days=1) < cutoff:     # 整个月都过了保留期，归档页不会再增加
                    months.append(ym)
        lines, _ = split_text(open(os.path.join(self.root, rel), encoding="utf-8").read())
        if not months or lines is None:
            return
        blocks, _e = find_blocks(lines, fence_mask(lines))
        if "ledger" not in blocks:
            return
        s0, e0 = blocks["ledger"]
        cur = next((x for x in lines[s0:e0] if x.startswith(SUMMARY_PREFIX)), DEFAULT_SUMMARY)
        entries = wla.parse_summary_line(cur)
        need = [ym for ym in months if ym not in entries or entries[ym].split("：", 1)[1].startswith("已归档")]
        if not need:
            return
        tpl = self.prompt_section("月摘要")
        base = os.path.basename(rel)[:-3]
        person = person_short(base[:-len(MAIN_SUFFIX)] if base.endswith(MAIN_SUFFIX) else base)
        new_entries = {}
        for ym in need:
            rows = [x for x in open(d / (ym + ".md"), encoding="utf-8").read().split("\n") if re.match(r"^\|\s*\d{4}-", x)]
            prompt = tpl.replace("{person}", person).replace("{month}", ym).replace("{rows}", "\n".join(rows)[:6000])
            try:
                raw = self.ask_json(prompt, f"月摘要 {ym}")
            except RuntimeError as ex:
                self.problem("", "", f"{rel}：{ym} 的月摘要没写成：{ex}")
                continue
            except llm.AgentPending as ex:
                self.pending.append(str(ex))
                self.problem("", "", f"{rel}：{ym} 的月摘要在等心跳会话回答（{ex}）")
                continue
            summ = cell(self.clean(str(raw.get("summary") or ""), "", "")).replace("；", "，").replace("（", "(").replace("）", ")").strip()
            if not summ:
                self.problem("", "", f"{rel}：{ym} 的月摘要模型回了空")
                continue
            new_entries[ym] = f"{ym}：{summ}（{wla.archive_page_link(slug, ym)}）"
        if not new_entries:
            return

        def editor(text):
            ls, nl = split_text(text)
            bl, errs = find_blocks(ls, fence_mask(ls))
            if errs or "ledger" not in bl:
                raise PageError("账本块找不到")
            for i in range(bl["ledger"][0], bl["ledger"][1]):
                if ls[i].startswith(SUMMARY_PREFIX):
                    ent = wla.parse_summary_line(ls[i])
                    ent.update(new_entries)
                    ls[i] = wla.format_summary_line(ent)
                    break
            return nl.join(ls), [("summary", ",".join(new_entries))], []
        res = guarded_edit(self.root, rel, editor, False, self.overlay)
        if res["error"]:
            self.problem("", "", f"{rel}：补月摘要失败：{res['error']}")
        else:
            self.archive_notes.append(f"{rel}：补了 {'、'.join(new_entries)} 的月摘要")

    # ---------------------------------------------------------- 报告
    def write_reports(self, days, state, anchor, items):
        records = state["records"]
        last = days[-1] if days else self.today
        for day in days:
            md = [f"# 写回报告 {day}" + ("（预演，没有写任何页）" if self.dry else ""), "",
                  f"运行时间：{time.strftime('%Y-%m-%d %H:%M:%S')}；知识库：{self.root}", ""]
            skip = [r for d, r in self.skipped if d == day]
            if skip:
                md += ["## 跳过", f"- {day}：{skip[0]}", ""]
            else:
                ids = [i["id"] for i in items if i["kind"] == "decision" and i["day"] == day]
                md += [f"## {day} 的决定（共 {len(ids)} 条要写）"]
                for rid in ids:
                    rec = records.get(rid)
                    if rec:
                        pgs = "、".join(sorted(rec["rows"])) or "（没有页）"
                        md.append(f"- {rid} {rec['time']}｜{rec['category']}｜主体：{rec['subject']}｜{rec['text']}\n  - 人：{'、'.join(rec['persons']) or '无'}；项目：{rec['project'] or '无'}；{'私事' if rec['private'] else '非私事'}\n  - 行写到：{pgs}")
                    else:
                        md.append(f"- {rid}：这一条没写（见问题清单）")
                gone = sorted(r for r in self.gone if r.startswith("D" + day.replace("-", "")))
                if gone:
                    md.append(f"- 比上次少了、删掉旧行的：{'、'.join(gone)}")
                md.append("")
                if self.facts_on:
                    md += self.fact_day_section(day, state)
            if day == last:
                md += self.global_sections(items, state, anchor)
            else:
                md += [f"（页面整体变更、待办刷新、没对上的人、问题清单见 {last}.md）", ""]
            path = os.path.join(self.out_dir, f"{day}.md")
            with open(path, "w", encoding="utf-8") as f:
                f.write("\n".join(md))
            self.reports.append(path)
        if self.dry:
            self.write_dry_outputs()

    def global_sections(self, items, state, anchor):
        md = []
        todos = [i for i in items if i["kind"] == "todo"]
        md += [f"## 待办账本刷新（范围：since {MIN_SINCE} 到 {anchor}，本人见过、owner 不是 AI）", f"- 符合条件 {len(todos)} 条"]
        for t in todos:
            rec = state["records"].get(t["id"])
            if not rec:
                md.append(f"  - {t['id']} {STATUS_WORD.get(t['status'], t['status'])}｜{t['text'][:40]}｜没写成（见问题清单）")
                continue
            md.append(f"  - {t['id']} {STATUS_WORD.get(t['status'], t['status'])}｜{rec['category']}｜主体：{rec['subject']}｜谁(账本)：{t['who'] or '无'}｜{t['text'][:40]}\n"
                      f"    - 人：{'、'.join(rec['persons']) or '无'}；项目：{rec['project'] or '无'}；{'私事' if rec['private'] else '非私事'}；"
                      + ("写到：" + "、".join(sorted(rec["rows"])) if rec["rows"] else "没对上任何人页（只在项目页/不写行）"))
        md.append("")
        md += ["## 归属一览（每条决定和待办最后归到的人和项目）", "",
               "| 编号 | 类别 | 主体 | 人（写进哪些人物页） | 项目 | 私事 | 事 |", "|---|---|---|---|---|---|---|"]
        for i in sorted((i for i in items if state["records"].get(i["id"])), key=lambda i: i["id"]):
            rec = state["records"][i["id"]]
            md.append("| " + " | ".join([i["id"], rec["category"], cell(rec["subject"]), cell("、".join(rec["persons"]) or "无"), rec["project"] or "无", "是" if rec["private"] else "否", cell(rec["text"][:30])]) + " |")
        md.append("")
        if self.facts_on:
            md += self.fact_global_section()
        if self.profile_on:
            md += self.profile_section()
        md += ["## 写了哪些页"]
        # 按页的类型数好：本人决策账本也在 wiki/people/ 下，按目录数会把它算成人物页（10-17 汇报就这样把 6 个人物页报成了 7 个）
        kinds = {"person": "人物页", "decisions": "本人决策账本", "project": "项目页", "daypage": "日页", "profile": "档案页"}
        changed = [r for r in self.page_results if r["changed"]]
        by_kind = {}
        for r in changed:
            by_kind[r["kind"]] = by_kind.get(r["kind"], 0) + 1
        md.append(f"- 有改动的一共 {len(changed)} 页" + ("：" + "、".join(f"{kinds.get(k, k)} {v}" for k, v in by_kind.items()) if by_kind else ""))
        for r in self.page_results:
            cnt = {}
            for a, _ in r["notes"]:
                cnt[a] = cnt.get(a, 0) + 1
            name = {"new": "新增", "replaced": "替换", "same": "没变", "deleted": "删除", "archived": "已归档不再加", "now": "现在块已更新", "recent7": "最近7天块已更新",
                    "noheading": "日页没有「## 人」标题，没写", "profile_new": "档案块新增", "profile": "档案块更新", "profile_same": "档案块没变", "profile_deleted": "档案块删除",
                    "recent7_kept_foreign": "最近7天块里别人写的段落挪到块外", "now_kept_foreign": "现在块里别人写的段落挪到块外"}
            desc = "，".join(f"{name.get(k, k)} {v}" for k, v in cnt.items()) or "无变化"
            md.append(f"- [{r['kind']}] {r['rel']}：{'有改动' if r['changed'] else '内容没变'}（{desc}）" + (f"　错误：{r['error']}" if r["error"] else ""))
        md.append("")
        md += ["## 没对上的人"]
        if self.unmatched:
            for n, u in sorted(self.unmatched.items()):
                tip = {"candidate_only": "只有候选/旧页：建议本人决定要不要建主页（这次不自动建页）",
                       "multi": "建议在 people.json 人物卡里写明用哪一页（wiki 列表里只放一个主页）",
                       "none": "建议补人物卡（name/aliases/wiki）或在 wiki/people 建主页"}.get(u["status"], "")
                if self.registry and u["status"] in ("none", "candidate_only"):
                    tip = (("" if u.get("pid") else "名册里也没有他；")
                           + ("auto_person 开着，见下一节「人物名册自动补齐」" if self.auto_on else "开 auto_person 后写回会自动建最简主页并补名册"))
                if u["ids"] and all(i.startswith("F") for i in u["ids"]):       # 只在人物近况里出现
                    tip = ("只在人物近况里出现：auto_person 开着、近况也会触发，但这个名字没通过检查（原因见那几条近况被丢的说明）；有了人物页以后，补跑那一天 writeback --day 才会补写这几条"
                           if self.auto_on else "只在人物近况里出现（近况不触发 auto_person）：有了人物页以后，补跑那一天 writeback --day 才会补写这几条")      # auto_person 没开：和改前一字不差
                md.append(scrub(f"- {n}：{u['detail']}；出现在 {'、'.join(u['ids'])}；{tip}")[0])      # 名字里带卡号、身份证号一类的，报告里也不留（手机号可以写）
        else:
            md.append("- 没有")
        md.append("")
        md += self.auto_section()
        md += ["## 问题清单"]
        if self.problems:
            for d, rid, msg in self.problems:
                md.append(f"- {('[' + d + '] ') if d else ''}{(rid + '：') if rid else ''}{msg}")
        else:
            md.append("- 没有")
        md.append("")
        if self.archive_notes:
            md += ["## 归档"] + [f"- {x}" for x in self.archive_notes] + [""]
        md += ["## 跳过了什么"]
        md += [f"- {d or '整体'}：{r}" for d, r in self.skipped] or ["- 没有"]
        md += ["", f"模型调用 {self.model_calls} 次，花费约 ${self.model_cost:.3f}", ""]
        return md

    def fact_day_section(self, day, state):
        """报告里这天的「人物近况」一节（person_facts 开着才有）：写了哪些、核对时丢了哪些、日页人物链接。"""
        fl = self.fact_log.get(day) or {}
        if fl.get("ok") is False:
            return [f"## {day} 的人物近况", f"- 这天模型调用失败，近况这次没写（旧的留着，下次补）：{fl.get('error', '')}", ""]
        recs = sorted((r for r in state["records"].values() if r.get("kind") == "fact" and r["day"] == day), key=lambda r: r["id"])
        how = "用缓存，没调用模型" if fl.get("cache") else f"调用模型 {fl.get('calls', 0)} 次"
        md = [f"## {day} 的人物近况（共 {len(recs)} 条要写；模型挑出 {fl.get('raw', 0)} 条，{how}）"]
        md += [f"- 注：{n}" for n in fl.get("notes", [])]
        for r in recs:
            md.append(f"- {r['id']} {r['time']}｜{r['subject']}｜{r['category']}｜{r.get('conf', '')}｜{r['text']}")
            md.append(f"  - 来源：{r.get('srcw', '')}（模型写的：{r.get('src') or '无'}）；" + (f"原文核到：「{r.get('quote', '')}」" if r.get("ev") == "raw" else f"据整理摘要（摘要里的话：「{r.get('quote', '')}」）")
                      + f"；行写到：{'、'.join(r['person_pages'])}" + (f"；{r['warn']}" if r.get("warn") else ""))
        gone = sorted(r for r in self.gone if r.startswith("F" + day.replace("-", "")))
        if gone:
            md.append(f"- 比上次少了、删掉旧行的：{'、'.join(gone)}")
        drops = self.fact_drops.get(day) or []
        if drops:
            md.append(f"- 核对时被丢的 {len(drops)} 条：")
            md += [f"  - {p or '（无人名）'}｜{why}｜{t[:60]}" for p, t, why in drops]
        dp = fl.get("daypage")
        if dp:
            line, res = dp
            md.append(f"- 日页人物链接：{line or '（这天没有对上的人）'}" + (f"　错误：{res['error']}" if res["error"] else "") + ("　（日页里没有「## 人」标题，没写）" if any(a == "noheading" for a, _ in res["notes"]) else ""))
        md.append("")
        return md

    def fact_global_section(self):
        days = sorted(self.fact_log)
        raw = sum(v.get("raw", 0) for v in self.fact_log.values())
        kept = sum(v.get("kept", 0) for v in self.fact_log.values())
        calls = sum(v.get("calls", 0) for v in self.fact_log.values())
        cached = sum(1 for v in self.fact_log.values() if v.get("cache"))
        drops = [why for v in self.fact_drops.values() for _p, _t, why in v]
        reasons = {}
        for why in drops:
            k = re.split(r"[（：]", why)[0]
            reasons[k] = reasons.get(k, 0) + 1
        md = ["## 人物近况汇总（person_facts）",
              f"- 处理 {len(days)} 天：模型挑出 {raw} 条，核对后要写 {kept} 条，丢 {len(drops)} 条" + ("（" + "、".join(f"{k} {n}" for k, n in sorted(reasons.items())) + "）" if reasons else "")
              + f"；近况这一步模型调用 {calls} 次，{cached} 天用了缓存", ""]
        return md

    def profile_section(self):
        """报告里的「人物档案块」一节（person_profile 开着才有）：哪些页有档案块、钱和账户各几条、新增/更新/没变/删除各几页。"""
        cnt = {}
        for r in self.page_results:
            for a, _ in r["notes"]:
                if a.startswith("profile"):
                    cnt[a] = cnt.get(a, 0) + 1
        md = ["## 人物档案块（person_profile）"]
        if not self.registry:
            md.append("- 人物名册文件不存在，不出档案块")
        elif not self.tables:
            md.append("- 钱表和账户表读不出来（或 SKEL_MONEY=off），档案块里只有名册的内容")
        md.append(f"- 有档案块的人物页 {len(self.profile_log)} 个（新增 {cnt.get('profile_new', 0)}、更新 {cnt.get('profile', 0)}、没变 {cnt.get('profile_same', 0)}）；删掉了 {cnt.get('profile_deleted', 0)} 个（人从表里没了）"
                  + ("　（预演：下面是真跑时将会做的）" if self.dry else ""))
        for r in self.profile_log:
            md.append(f"  - {r['rel']}：{r['pid']} {r['name']}；钱 {r['money']} 笔（列 {r['shown']} 笔）；账户 {r['accts']} 个")
        md.append("")
        return md

    def auto_section(self):
        """报告里「人物名册自动补齐」一节；auto_person 关着就没有这一节（报告和没有这个功能时逐字一样）。"""
        if not self.auto_on:
            return []
        md = ["## 人物名册自动补齐（auto_person）"]
        if self.dry:
            md.append("- 预演：没有写名册、没有建页，下面是真跑时将会做的")
        elif not self.registry:
            md.append("- 人物名册文件不存在，什么都没动")
        if not self.auto_log:
            md.append("- 没有需要补的人")
        verb = {"page": ("建最简主页并回填名册 wiki_main", "名册里已有、缺主页"), "add": ("新增名册条目（待确认）并建最简主页", "名册里没有")}
        for e in self.auto_log:
            ids = "、".join(e["ids"][:6]) + ("……" if len(e["ids"]) > 6 else "")
            who = (e["canon"] or e["name"]) + (f"（{e['pid']}" + (f"；账本里写作「{e['name']}」" if e["canon"] and e["canon"] != e["name"] else "") + "）" if e["pid"] else "")
            if e["action"] == "skip":
                line = f"- {who}：不动（{e['reason']}）；出现在 {ids}"
            elif self.dry or e["done"]:
                line = f"- {who}：{'将会' if self.dry else '已'}{verb[e['action']][0]}（{verb[e['action']][1]}）→ {e['page']}；出现在 {ids}"
            else:
                line = f"- {who}：没做成（{e['reason']}）；出现在 {ids}"
            md.append(scrub(line)[0])
        md.append("")
        return md

    def write_dry_outputs(self):
        pdir = os.path.join(self.out_dir, "pages")
        os.makedirs(pdir, exist_ok=True)
        idx = ["# 预演产物（没有改任何 wiki 页、没有写 state）", ""]
        for r in self.page_results:
            safe = r["rel"].replace("/", "__")
            if r["changed"]:
                with open(os.path.join(pdir, safe + ".after.md"), "w", encoding="utf-8") as f:
                    f.write(r["after"])
                diff = "".join(difflib.unified_diff(r["before"].splitlines(True), r["after"].splitlines(True), "a/" + r["rel"], "b/" + r["rel"], n=3))
                with open(os.path.join(pdir, safe + ".diff"), "w", encoding="utf-8") as f:
                    f.write(diff)
            idx.append(f"- {r['rel']}：{'有改动，见 pages/' + safe + '.after.md 和 .diff' if r['changed'] else '内容没变'}" + (f"（错误：{r['error']}）" if r["error"] else ""))
        with open(os.path.join(self.out_dir, "summary.md"), "w", encoding="utf-8") as f:
            f.write("\n".join(idx) + "\n")


# ================================================================ 命令行
def parse_days(arg):
    arg = arg.strip()
    if ".." in arg:
        a, b = arg.split("..", 1)
        d0, d1 = dt.date.fromisoformat(a), dt.date.fromisoformat(b)
        if d1 < d0:
            raise ValueError("日期范围反了")
        return [(d0 + dt.timedelta(days=k)).isoformat() for k in range((d1 - d0).days + 1)]
    return [dt.date.fromisoformat(arg).isoformat()]


def run(days, dry_run=False, today=None, ask=None, archive=None, sleep=time.sleep, ask_facts=None):
    return Run(days, dry_run=dry_run, today=today, ask=ask, archive=archive, sleep=sleep, ask_facts=ask_facts).execute()


def main(argv=None):
    ap = argparse.ArgumentParser(description="把放到本人面前的决定和待办写回人物页、项目页、本人决策账本")
    ap.add_argument("--day", help="日期 YYYY-MM-DD，或 A..B；不给 = 昨天")
    ap.add_argument("--dry-run", action="store_true", help="只算不写：改后全文和 diff 写到 <时间线>/写回/dryrun/<时间>/，不动 wiki、不写 state")
    ap.add_argument("--archive", action="store_true", help="不是每月 1 日也跑归档")
    ap.add_argument("--no-archive", action="store_true", help="每月 1 日也不跑归档")
    ap.add_argument("--today", help="把「今天」换成这一天（测试用）")
    ap.add_argument("--features", help="临时打开 skel/features.json 里的开关（逗号分隔）；写回认 auto_person、person_facts")
    a = ap.parse_args(argv)
    features.set_cli(a.features)
    try:
        today = dt.date.fromisoformat(a.today) if a.today else dt.date.today()
        days = parse_days(a.day) if a.day else [(today - dt.timedelta(days=1)).isoformat()]
    except ValueError as e:
        print("日期不对：", e)
        return 1
    arch = True if a.archive else (False if a.no_archive else None)
    try:
        res = run(days, dry_run=a.dry_run, today=today.isoformat(), archive=arch)
    except llm.AgentPending as e:
        print("等心跳会话回答模型：", e)
        return 4
    except RuntimeError as e:
        print("写回没有跑：", e)
        return 1
    if not res.get("ok"):
        print(res.get("error"))
        return res.get("code", 1)
    print(f"写回完成{'（预演）' if a.dry_run else ''}：处理了 {len(res['days_ok'])} 天，改了 {sum(1 for p in res['pages'] if p['changed'])} 页，"
          f"问题 {len(res['problems'])} 条，没对上的人 {len(res['unmatched'])} 个，模型调用 {res['model_calls']} 次")
    for p in res["reports"]:
        print("报告：", p)
    if res.get("out_dir") and a.dry_run:
        print("预演产物：", res["out_dir"])
    return 4 if res.get("pending") else 0


if __name__ == "__main__":
    sys.exit(main())
