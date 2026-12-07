"""test_query：核对 skel/query.py（查本人最近跟谁、跟哪件事定了什么，谁欠谁什么，还挂着什么）。
全部在临时目录里造一个假的知识库（人物页含我们写的「现在」块和事件账本块、旧账本表、项目页最近 7 天块、本人决策账本、归档月页）和一块假的外接盘，
用子进程像真人那样跑命令，不碰真的知识库和外接硬盘，不调模型。每个查询计时（< 3 秒），并核对 query.py 一个文件都没写。
  python3 scripts/skel/test_query.py
"""
import os as _os
_os.environ["PR__OWNER__NAME"] = "林知"          # 测试用的虚构主人，不依赖这台机器上的配置
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
QUERY = os.path.join(HERE, "query.py")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
from skel import query as Q  # noqa: E402

os.environ["PR__PATHS__VAULT_SKIP_DIRS"] = "运营台账"           # 默认不扫的大子树（配置 paths.vault_skip_dirs，新用户缺省为空）；子进程也认
Q.DOC_SKIP_DIRS = ("运营台账",)

TMP = tempfile.mkdtemp(prefix="query-test-")
VAULT = os.path.join(TMP, "vault")
DISK = os.path.join(TMP, "disk", "时间线")            # 假的外接盘：SKEL_TL_ROOT 指到这里
NODISK = os.path.join(TMP, "nodisk", "时间线")          # 盘没插：这个目录不存在
CWD = os.path.join(TMP, "cwd")                         # 子进程在这里跑，核对它没往当前目录写东西
MAP = os.path.join(TMP, "writeback_map.json")
TODAY = "2026-10-17"
HEAD = "| 时间 | 主体 | 事件 | 类别 | 证据 | 状态/下一步 | 检索别名 |\n|---|---|---|---|---|---|---|\n"
ANCHOR = "<!-- event-ledger:v1 -->\n"


def check(name, ok, info=""):
    info = " ".join(str(info).split())[:240]
    print(("通过 " if ok else "失败 ") + name + (f"  {info}" if info else ""))
    if not ok:
        check.failed += 1


check.failed = 0


def put(rel, text, root=VAULT):
    p = os.path.join(root, *rel.split("/"))
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(text)
    return p


# ---------------------------------------------------------------- 造数据
XUYI_NOW = """<!-- personal-record:now:start -->
## 现在（个人记录）
> 个人记录整理每晚自动更新，标记外面的内容不会被改。
- 还挂着的：报价模板还没给任勇；订阅续期 11-08
- 最近 7 天定的：
  - 10-16 11:28 把 OpenCode Go 订阅的 key 发给吴洋，不限模型，[[2026-10-16 个人记录]]<!--pr:D20261016-01-->
- 更早的记录：[[吴洋微信事件账本]]
<!-- personal-record:now:end -->
"""
XUYI_LEDGER = ("<!-- personal-record:ledger:start -->\n## 事件账本（个人记录）\n往期摘要：2026-07：和吴洋聊了合作分成（[[personal-record 归档页]]）\n" + ANCHOR + HEAD
               + "| 2026-10-16 11:28 | 我 | 把 OpenCode Go 订阅的 key 和地址发给吴洋用，不限制模型 | 决策 | [[2026-10-16 个人记录]] 11:28「但是你就不要限制什么模型了」 | 已定 <!--pr:D20261016-01--> | 订阅共享；不限模型 |\n"
               + "| 2026-10-16 | 我 | 答应吴洋把报价模板发给他，参考 [[内容项目工作区\\|内容项目]] 的写法 | 承诺 | [[2026-10-16 个人记录\\|10-16 日页]] 无原话 | 未办，10-19 提醒 <!--pr:L20261016-02--> | 报价模板 |\n"
               + "<!-- 写回备注：下一行是手工补的 -->\n"
               + "| 2026-10-15 20:10 | 吴洋 | 说周末会把测试结果发过来 | 承诺 | [[2026-10-15 个人记录]] 20:10「周末给你」 | 在等，10-19 提醒 <!--pr:L20261015-03--> | 测试结果 |\n"
               + "| 2026-10-14 09:00 | 我 | 决定先不买新服务器 | 决策 | [[2026-10-14 个人记录]] 无原话 | 不做了 <!--pr:D20261014-01 --> | 服务器 |\n"
               + "<!-- personal-record:ledger:end -->\n")
XUYI_OLD = ("\n## 事件账本（Codex 旧）\n\n" + ANCHOR + HEAD
            + "| 2026-10-16 18:00 | 吴洋 | 旧账本里 10-16 傍晚的一条（比我们 10-14、10-15 的行都新） | 状态 | `.raw/w.json` | 旧状态 | 傍晚 |\n"
            + "| 2026-10-13 15:00 | 我 / 吴洋 | 讨论 [[吴洋人物与资料整理|吴洋]] 的分成比例，对方报价偏高 | 偏好 | `.raw/x.json` | 仅为讨论 | 分成 |\n"
            + "| 2026-10-12 | 吴洋 | 承诺周五前给出方案 | 承诺 | `.raw/y.json` | 未办，等对方 | 方案 |\n"
            + "| 2026-10-11 10:00 | 我 | 事件里有没转义的 a|b 竖线 | 其他 | `a` | 状态 | 别名 |\n"
            + "| 2026-10-11 09:00 | 我 | 末尾多了空列的行 | 其他 | `a` | 状态2 | 别名 | |\n"
            + "| 没有日期 | 我 | 这一行没有日期 | 其他 | e | s | a |\n"
            + "| 2026-10-10 10:00 | 我 | 行尾少了竖线的旧行 | 风险 | e | 旧状态 | a\n")
XUYI = "---\ntype: person\ntitle: 吴洋人物与资料整理\n---\n\n# 吴洋人物与资料整理\n\n正文一段。\n\n" + XUYI_NOW + "\n" + XUYI_LEDGER + XUYI_OLD

MUBAI = ("# 青禾陈明人物与资料整理\n\n<!-- personal-record:now:start -->\n## 现在（个人记录）\n"
         + "".join(f"- 现在块第 {i} 行\n" for i in range(1, 19)) + "<!-- personal-record:now:end -->\n\n"
         + "<!-- personal-record:ledger:start -->\n## 事件账本（个人记录）\n" + ANCHOR + HEAD
         + "| 2026-10-16 08:30 | 我 | 账号这件事先不定方案，打包后发给陈明，听他看法（成本、报价） | 决策 | [[2026-10-16 个人记录]] 08:30「账号这个东西」 | 已定 <!--pr:D20261016-02--> | 账号方案；报价 |\n"
         + "| 2026-10-05 12:00 | 我 | 决定下周和陈明碰一次培训课表 | 决策 | [[2026-10-05 个人记录]] 无原话 | 已定 <!--pr:D20261005-01--> | 培训课表 |\n"
         + "<!-- personal-record:ledger:end -->\n")
MUBAI_OLD = ("# 青禾陈明微信事件账本\n\n## 2026-10 增量\n\n" + ANCHOR + HEAD
             + "| 2026-10-15 18:50 | 我 | 本人提供账号管理入口供对方自用 | 账号权限 | `.raw/a.json` | 入口原值不入库 | 账号 |\n"
             + "| 2026-10-09 11:00 | 青禾陈明 / 用户 | 约定见面谈报价框架 | 承诺 | `.raw/b.json` | 已办 | 报价 |\n")
HEQI_OLD = ("# 陈明 微信事件账本\n\n" + ANCHOR + HEAD
            + "| 2026-10-14 19:22 | 林知 / 陈明 | 微信转账 7900 元 | 付款 | `.raw/c.json` | 只确认消息 | 转账 |\n"
            + "\n<!-- auto-wechat -->\n"
            + "| 2026-10-12 10:58 | 林知 / 陈明 | 询问中间商，价格请对方协商 | 状态 | `.raw/d.json` | 主体与报价待确认 | 报价 |\n")
ZHANGTAO = ("# 老刘-新都私域群人物与资料整理\n\n" + ANCHOR + HEAD
            + "| 2026-10-16 14:00 | 老刘 | 下午去他那边聊聊，报价模板之后再说 | 承诺 | `.raw/e.json` | 未办，等对方 | 报价模板 |\n")
CAOMIN = "# 王姐人物与资料整理\n\n" + ANCHOR + HEAD + "| 2026-10-16 09:00 | 我 | 和王姐吃饭 | 其他 | e | 已办 | 吃饭 |\n"
CAOMIN_BABA = "# 王姐爸爸人物与资料整理\n\n" + ANCHOR + HEAD + "| 2026-10-16 09:00 | 我 | 问候 | 其他 | e | 已办 | 问候 |\n"
CAND_ONLY = "# Niko人物候选记录\n\n" + ANCHOR + HEAD + "| 2026-10-16 09:00 | 我 | 候选线索 | 其他 | e | 候选 | x |\n"
DECISIONS = ("---\ntype: event-ledger\n---\n\n# 用户本人决策与偏好账本\n\n## 事件账本\n\n" + ANCHOR + HEAD
             + "| 2026-10-16 11:28 | 我 | 把 OpenCode Go 订阅的 key 和地址发给吴洋用，不限制模型 | 决策 | [[2026-10-16 个人记录]] 11:28「但是你就不要限制什么模型了」 | 已定 <!--pr:D20261016-01--> | 订阅共享 |\n"
             + "| 2026-10-15 09:59 | 我 | 要求活动征集的头衔简单说明即可，只写创始人之一 | 偏好 | Codex 会话 `abc`；本人原话“就一个简单的头衔说明就行了” | 已写入用户画像 | 简短头衔 |\n"
             + "| 2026-10-14 15:22 | 我 | 答应了内容项目的助理先把封面做完再发布 | 承诺 | `.raw/f.jsonl` | 未办，下周看 | 封面 |\n"
             + "| 2026-10-13 08:15 | 我 | 决定迁移 Windows 定时任务前先盘点，内容项目的心跳不动 | 决策 | `.raw/g.jsonl` | 先完成清单 | 迁移 |\n"
             + "| 2026-09-01 08:15 | 我 | 九月初的老决定：报价不打折 | 决策 | `.raw/h.jsonl` | 已定 | 报价 |\n")
PROJECT = ("# 内容项目工作区\n\n正文。\n\n## 个人记录·最近 7 天相关\n\n<!-- personal-record:recent7:start -->\n## 个人记录·最近 7 天相关\n> 个人记录整理每晚自动更新。\n"
           "- 10-16 11:28 决定：封面先做清晰 v2，再统一发布（[[2026-10-16 个人记录]]）<!--pr:D20261016-05-->\n"
           "- 10-16 11:28 决定：把 OpenCode Go 订阅的 key 发给吴洋，不限模型（[[2026-10-16 个人记录]]）<!--pr:D20261016-01-->\n"
           "- 10-14 09:00 决定：决定先不买新服务器，吴洋同意（[[2026-10-14 个人记录]]）\n"
           "- 待办：把四条视频的发布结果回给助理，未办，10-18 提醒（[[2026-10-16 个人记录]]）<!--pr:L20261016-09-->\n"
           "- 待办：和陈明碰一下封面报价，在等（[[2026-10-15 个人记录]]）\n"
           "- 09-01 09:00 决定：旧决定不该出现在 30 天窗口里（[[2026-09-01 个人记录]]）\n"
           "- 提醒：别忘了周日开会，未办，10-19 提醒（[[2026-10-17 个人记录]]）\n"
           "<!-- personal-record:recent7:end -->\n")
OTHER_PROJECT = ("# 小红书互动维护\n\n<!-- personal-record:recent7:start -->\n- 10-16 10:00 决定：评论区先回高赞的（[[2026-10-16 个人记录]]）\n"
                 "<!-- personal-record:recent7:end -->\n")
ARCH_PAGE = ("---\ntype: meta\n---\n\n# 台账归档 吴洋人物与资料整理 2026-07\n\n本页是归档。\n\n" + HEAD
             + "| 2026-07-20 10:00 | 我 | 和吴洋约好七月的合作分成比例 | 决策 | [[2026-07-20 个人记录]] 无原话 | 已定 <!--pr:D20260720-01--> | 分成 |\n")
ARCH_DEC_OLD = ("# 台账归档 用户本人决策与偏好账本 2026-05\n\n" + HEAD
                + "| 2026-05-20 10:00 | 我 | 五月的老偏好：回复一律中文 | 偏好 | `.raw/z.jsonl` | 已写入 | 中文 |\n")

# ---- 第二批造数据：旧格式账本、叙述账本、候选页 + 微信人名对照、日页、事件单、自由格式项目页、全库事件索引
MIN_MAIN = ("---\ntype: person\ntitle: \"戴思远（名校研二）人物与资料整理\"\nupdated: 2026-05-02\naliases: [闵闵, 小闵]\nrelated:\n  - \"[[戴思远微信事件账本]]\"\n---\n\n# 戴思远（名校研二）人物与资料整理\n\n## 人物与关系说明\n\n前实习生，学习型协作。\n\n"
            "## 关键事实\n\n| 时间 | 事件 | 价值 |\n|---|---|---|\n| 2026-03-02 | 对方问入职工资，用户回复试用期按天算 | 说明当时已谈到工资 |\n| 2026-03-05 | 对方发来学习计划 | 计划见附件 |\n\n后面一段话。\n")
MIN_LEDGER = ("---\ntype: person\ntitle: \"戴思远微信事件账本\"\nrelated:\n  - \"[[戴思远（名校研二）人物与资料整理]]\"\n---\n\n# 戴思远微信事件账本\n\n## 事件卡\n\n"
              "| 日期 | 时间 | 类别 | 事件 | 证据 | 知识意义 | 下一步 |\n|---|---|---|---|---|---|---|\n"
              "| 2026-01-10 | 09:30 | 交付 | 对方交了第一版视频翻译脚本，用户让他改字幕 | `.raw/m1.json` | 只确认脚本交付，未确认上线 | 等第二版 |\n"
              "| 2026-01-12 | 20:00 | 状态 | 讨论备案和域名的办法 | `.raw/m2.json` | 仅为讨论 | 无 |\n"
              "| 2026-01-13 | 08:00 | 状态 | 对方留了手机号 13\x3987654321 备用，密码：abc123456xyz | `.raw/m3.json` | 号码不入库 | 无 |\n\n"
              "## 另一张\n\n| 日期 | 事件 | 账本判断 |\n|---|---|---|\n| 2026-02-03 | 对方请假一周 | 请假已批 |\n")
MIN_TL = "# 戴思远微信时间线\n\n| 日期 | 事件 | 知识意义 |\n|---|---|---|\n| 2026-01-10 | 时间线上的重复一行 | 不该重复读 |\n"
QICHEN_MAIN = "# 启明人物与资料整理\n\n## 定位\n\n- 老同学，偶尔问账号价格。\n"
QICHEN_LEDGER = ("---\ntype: event-ledger\ntitle: \"启明微信事件账本\"\n---\n\n# 启明微信事件账本\n\n## 这页回答什么\n\n回答发生过哪些事。\n\n## 关键事件\n\n"
                 "### 2025-10-07 认识到一个成都数据分析公司线索\n\n她先发来小程序，说是成都本地同行。\n\n### 2026-01-23 到 2026-01-30 连续催视频拍摄\n\n她连续问视频拍了没有。\n\n## 事件结论\n\n- 核心是内容生产。\n")
WXQ_CAND = ("---\ntype: person\ntitle: wxid_testqfm001人物候选记录\nstatus: candidate\n---\n\n# wxid_testqfm001人物候选记录\n\n"
            "## 2026-10-15 商城图片处理流程讨论\n\n本人围绕拍摄产品图、用 AI 处理底色，询问对方是否已有基础骨架；约 4–5 千元的流程费用，没有形成正式报价。\n\n"
            "## 2026-10-19 发来人事行政部流程清单\n\n对方发来流程清单，本人回「好的我梳理一下」。\n")
WXQ_MAP = {"wxid_testqfm001": {"name": "蒋凤兰-商城智能体", "remark": "蒋凤兰-商城智能体", "nick": "蒋凤兰", "type": "private", "last_seen": "2026-10-19"},
           "wxid_testzrz": {"name": "方仁泽-吴扬朋友留学生美国", "remark": "方仁泽-吴扬朋友留学生美国", "nick": "ᝰꫛꫀꪝᝰ", "type": "private", "last_seen": "2026-10-19"},
           "99999@chatroom": {"name": "某个群", "remark": "", "nick": "某个群", "type": "group", "last_seen": "2026-10-19"}}
ZHANGLAI = ("# 方来人物与资料整理\n\n" + ANCHOR + HEAD
            + "| 2026-10-16 22:33 | 方来 | 约定回来后分享个人方案 | 承诺 | `.raw/z1.json` | 只有约定，未交付 | 个人方案 |\n")
ZHAOLIU = ("# 赵六人物与资料整理\n\n<!-- personal-record:ledger:start -->\n## 事件账本（个人记录）\n" + ANCHOR + HEAD
           + "| 2026-10-17 23:52 | 我 | 决定某游戏脚本做不做，想好后微信找阿梅 | 状态 | [[2026-10-17 个人记录]] 23:52「我思考一下」 | 未办 <!--pr:L20261017-04--> | 某游戏脚本 |\n"
           + "| 2026-10-19 15:52 | 我 | 付款定为本人直接付，微信转方仁泽 1000 元 | 付款 | [[2026-10-19 个人记录]] 15:52 | 已办 <!--pr:L20261019-03--> | 补差价 |\n"
           + "<!-- personal-record:ledger:end -->\n")
LIUPENG = "# 蒋鹏～\n\n" + ANCHOR + HEAD + "| 2026-10-12 14:00 | 蒋鹏～ | 约定周末送样品 | 承诺 | `.raw/l1.json` | 未办，等对方 | 样品 |\n"
FANZHENG = "# 任铮人物与资料整理\n\n" + ANCHOR + HEAD + "| 2026-10-13 10:00 | 任铮 | 说下周三带材料来 | 承诺 | `.raw/f1.json` | 未办，等对方 | 材料 |\n"
HAOQI = "# 邱琦人物与资料整理\n\n" + ANCHOR + HEAD + "| 2026-10-11 10:00 | 邱琦 | 问了企业微信接入的价格 | 状态 | `.raw/h1.json` | 在等 | 企业微信 |\n"
SHEN = "# 某大学-谢昕哲-x材料分析项目人物与资料整理\n\n" + ANCHOR + HEAD + "| 2026-10-10 10:00 | 谢昕哲 | 发来 x 材料分析的需求清单 | 状态 | `.raw/s1.json` | 在等 | 材料分析 |\n"
ANIHC = ("---\ntype: person\ntitle: \"Anihc 人物与资料整理\"\nupdated: 2026-05-08\n---\n\n# Anihc 人物与资料整理\n\n" + ANCHOR + HEAD
         + "| 2026-05-08 10:00 | Anihc | 约好周末联调接口 | 承诺 | `.raw/a1.json` | 已办 | 联调 |\n")
WIDE_PAGE = "---\ntype: concept\nupdated: 2026-10-16\n---\n\n# 某业务页\n\n- 宽查才能查到的钓鱼词出现在这里\n"
BIG_SUBTREE_PAGE = "---\ntype: project\nupdated: 2026-10-16\n---\n\n# 大子树里的页\n\n- 默认不扫的子树里也有钓鱼词\n"
AQIU = "# 阿福人物与资料整理\n\n" + ANCHOR + HEAD + "| 2026-10-10 09:00 | 我 | 和阿福吃饭 | 其他 | e | 已办 | 吃饭 |\n"
DAILY16 = ("---\ntype: journal\ntitle: \"2026-10-16 个人记录\"\ndate: 2026-10-16\n---\n\n# 2026-10-16 个人记录\n\n## 主线\n\n### 某游戏脚本线\n\n20:15–23:53 ｜ 家 ｜ 和陈明、阿梅（大概）\n\n"
           "- 20:15 转来下载站和脚本视频，聊手机端封号率\n- 22:28 阿梅发起语音，长通话开始\n- 23:52 本人说要思考怎么搞APK\n"
           "- **待办**：[待办] **决定某游戏脚本这件事做不做，想好后微信找阿梅**\n\n"
           "### 视频号发布线\n\n- 视频号已提交审核\n- 视频号登录失效，需要扫码\n- 其他无关的一行\n\n### 视频号账号线\n\n- 视频号换了新账号\n- 一行别的\n- 一行别的\n- 一行别的\n- 一行别的\n- 一行别的\n- 登录用微信扫码\n\n"
           "### 蒋凤兰商城智能体\n\n- 蒋凤兰发来三部门流程清单\n\n## 杂项\n\n- 送王姐上班，08:01 到公司\n")
DAILY15 = "---\ntype: journal\ndate: 2026-10-15\n---\n\n# 2026-10-15 个人记录\n\n## 主线\n\n### 零散\n\n- 视频号发布后登录提示异常\n- 某游戏脚本的APK下载站被封了\n"
TICKET = ("---\ntype: incident\ntitle: \"游客点下载链接必然失败\"\nincident_id: 20261018-002\nupdated: 2026-10-16\nstatus: resolved\n---\n\n# 20261018-002 游客点下载链接必然失败\n\n"
          "## 当前状态与下一步\n\n- 状态：已关单。游客下载入口已上线。\n\n## 已做动作\n\n- 10-16 08:07 本人点 B。游客点下载先弹说明框。\n- 10-16 08:31 发布，游客端到端通过。\n")
IDNO_Q = "510101" + "19900101" + "123" + "4"                  # 测试用身份证号现拼，不以整串字面量写在文件里
PROJ_FREE = ("---\ntype: project\ntitle: 某游戏脚本调研\nupdated: 2026-10-16\nstatus: researching\n---\n\n# 某游戏脚本调研\n\n## 边界\n\n"
             "- 手游辅助 APK 二开只自己用，不做反检测。\n- 手机 密码：hunter2hunter2 和 key sk-\x61bcdefghijklmnopqrstuvwx 不该露出来；联系电话 13\x3812345678，邮箱 amei.test@example.com，身份证 " + IDNO_Q + "\n\n"
             "## 2026-10-12 早期记录\n\n- 当时只有下载站链接，某游戏这个词出现在标题里\n")
EVENTS_JSONL = (json.dumps({"page": "wiki/entities/某个实体.md", "heading_entity": "事件账本", "start": "2026-10-14", "end": "2026-10-14", "time_raw": "2026-10-14 10:00", "occurred_at": "2026-10-14T10:00:00",
                            "time_precision": "minute", "source_line": 12, "subject": "某实体", "text": "电费户号尾号 4791，归丛树家", "category": "状态", "evidence": "`短信`", "status": "已核对", "aliases": ["电费", "户号"]}, ensure_ascii=False) + "\n"
                + json.dumps({"page": "wiki/people/吴洋人物与资料整理.md", "heading_entity": "x", "start": "2026-10-14", "end": "2026-10-14", "time_raw": "2026-10-14", "occurred_at": "2026-10-14", "time_precision": "day",
                              "source_line": 3, "subject": "吴洋", "text": "人物页里的户号行不该从索引里再取一遍", "category": "状态", "evidence": "", "status": "", "aliases": []}, ensure_ascii=False) + "\n"
                + json.dumps({"page": "wiki/抖音文案研究/runs/run-status.md", "heading_entity": "事件账本", "start": "2026-09-25", "end": "2026-09-25", "time_raw": "2026-09-25", "occurred_at": None, "time_precision": "day",
                              "source_line": 137, "subject": "抖音文案研究", "text": "同旭某片完成全文核查，累计十六位作者", "category": "状态", "evidence": "[作者首样本](creator-study-tonglu.md)", "status": "已删临时文件", "aliases": []}, ensure_ascii=False) + "\n"
                + json.dumps({"page": "wiki/抖音文案研究/runs/run-status2.md", "heading_entity": "事件账本", "start": "2026-09-26", "end": "2026-09-26", "time_raw": "2026-09-26", "occurred_at": None, "time_precision": "day",
                              "source_line": 5, "subject": "抖音文案研究", "text": "Lu 的第二条样本也完成核查", "category": "状态", "evidence": "", "status": "", "aliases": []}, ensure_ascii=False) + "\n")

XUPAGE = "# Lu-建筑行业ai应用人物与资料整理\n\n" + ANCHOR + HEAD + "| 2026-10-09 10:00 | Lu | 说下周分享建筑行业的 AI 用法 | 承诺 | `.raw/x1.json` | 未办，等对方 | 分享 |\n"
CARDS = {"说明": "测试用", "people": [
    {"name": "陈明", "role": "合伙人", "aliases": ["明哥", "周总"], "wechat": ["陈明", "青禾陈明"],
     "wiki": ["wiki/people/陈明人物候选记录.md", "wiki/people/陈明微信事件账本.md", "wiki/people/青禾陈明人物与资料整理.md", "wiki/people/青禾陈明微信事件账本.md"]},
    {"name": "吴洋", "aliases": ["小许"], "wechat": ["吴洋"], "wiki": ["wiki/people/吴洋人物与资料整理.md"]},
    {"name": "方来", "role": "熟人"},
    {"name": "方仁泽", "role": "Claude 账号群里的海外同学"},
], "confirmed": [], "pending_confirm": []}
MAP_DATA = {"projects": [
    {"key": "neirong", "title": "内容项目", "page": "wiki/projects/内容项目/内容项目工作区.md", "about": "口播内容主线"},
    {"key": "ghost", "title": "不存在页的项目", "page": "wiki/projects/ghost/ghost.md", "about": "页还没建"},
    {"key": "nopage", "title": "没写页的项目"}]}


def noon_05b(todos_show=True):
    return {"headline": "测试", "threads": [{"id": "T3", "title": "给吴洋的订阅", "level": "main"}],
            "decisions": [{"text": "上午定：吴洋的订阅下次续期前先不动", "time": "11:28", "with": "吴洋", "status": "定了", "show": True, "quote": "但是你就不要限制什么模型了，这句话比较长超过二十个字", "thread": "T3"},
                          {"text": "折叠的决定：不该出现", "time": "09:00", "with": "吴洋", "status": "定了", "show": False, "quote": "x"},
                          {"text": "未确认的决定：不该出现", "time": "09:30", "with": "吴洋", "status": "未确认", "show": True, "quote": "x"}],
            "todos": [{"text": "上午答应吴洋把报价模板今天发出去", "who": "本人", "when": "今天", "kind": "承诺", "status": "未办", "time": "12:01", "quote": "我下午发给你", "show": todos_show, "thread": "T3"},
                      {"text": "折叠的待办：不该出现", "who": "本人", "kind": "待办", "status": "未办", "time": "10:00", "quote": "x", "show": False}],
            "_meta": {"mode": "noon", "day": TODAY}}


def build():
    put("wiki/people/吴洋人物与资料整理.md", XUYI)
    put("wiki/people/青禾陈明人物与资料整理.md", MUBAI)
    put("wiki/people/青禾陈明微信事件账本.md", MUBAI_OLD)
    put("wiki/people/陈明微信事件账本.md", HEQI_OLD)
    put("wiki/people/老刘-新都私域群人物与资料整理.md", ZHANGTAO)
    put("wiki/people/王姐人物与资料整理.md", CAOMIN)
    put("wiki/people/王姐爸爸人物与资料整理.md", CAOMIN_BABA)
    put("wiki/people/Niko人物候选记录.md", CAND_ONLY)
    put("wiki/people/用户本人决策与偏好账本.md", DECISIONS)
    put("wiki/projects/内容项目/内容项目工作区.md", PROJECT)
    put("wiki/projects/小红书互动/小红书互动维护.md", OTHER_PROJECT)
    put("wiki/meta/archives/ledgers/personal-record/吴洋人物与资料整理/2026-07.md", ARCH_PAGE)
    put("wiki/meta/archives/ledgers/user-decision-ledger/2026-05.md", ARCH_DEC_OLD)
    put("wiki/people/戴思远（名校研二）人物与资料整理.md", MIN_MAIN)
    put("wiki/people/戴思远微信事件账本.md", MIN_LEDGER)
    put("wiki/people/戴思远微信时间线.md", MIN_TL)
    put("wiki/people/启明人物与资料整理.md", QICHEN_MAIN)
    put("wiki/people/启明微信事件账本.md", QICHEN_LEDGER)
    put("wiki/people/wxid_testqfm001人物候选记录.md", WXQ_CAND)
    # 10-22 起候选页的 last_evidence_at 只在机器字段侧文件里（scripts/page_state.py），页头没有
    put(".vault-meta/page-state.json", json.dumps({"version": 1, "pages": {"wiki/people/wxid_testqfm001人物候选记录.md": {"lifecycle": {"last_evidence_at": "2026-10-15"}}}}, ensure_ascii=False))
    put("wiki/people/方来人物与资料整理.md", ZHANGLAI)
    put("wiki/people/赵六人物与资料整理.md", ZHAOLIU)
    put("wiki/people/阿福人物与资料整理.md", AQIU)
    put("wiki/people/蒋鹏～.md", LIUPENG)
    put("wiki/people/Lu-建筑行业ai应用人物与资料整理.md", XUPAGE)
    put("wiki/people/Anihc 人物与资料整理.md", ANIHC)
    put("wiki/people/任铮人物与资料整理.md", FANZHENG)
    put("wiki/people/邱琦人物与资料整理.md", HAOQI)
    put("wiki/people/某大学-谢昕哲-x材料分析项目人物与资料整理.md", SHEN)
    put("wiki/business/某业务页.md", WIDE_PAGE)
    put("wiki/projects/运营台账/大子树里的页.md", BIG_SUBTREE_PAGE)
    put("wiki/reflections/个人记录/2026-10-16 个人记录.md", DAILY16)
    put("wiki/reflections/个人记录/2026-10-15 个人记录.md", DAILY15)
    put("wiki/projects/产品甲 值班/事件/20261018-002-游客下载.md", TICKET)
    put("wiki/projects/某游戏脚本调研.md", PROJ_FREE)
    put(".vault-meta/events.jsonl", EVENTS_JSONL)
    put("微信/人名对照.json", json.dumps(WXQ_MAP, ensure_ascii=False), root=os.path.join(TMP, "disk"))
    with open(MAP, "w", encoding="utf-8") as f:
        json.dump(MAP_DATA, f, ensure_ascii=False)
    put("people.json", json.dumps(CARDS, ensure_ascii=False), root=DISK)
    day = os.path.join("理解", TODAY)
    put(f"{day}/05b_综合.json", json.dumps(noon_05b(), ensure_ascii=False), root=DISK)
    put(f"{day}/07_published_noon.json", "{}", root=DISK)
    # 昨天：中午和凌晨都发布过 = 已经写回，不能再出现
    y = os.path.join("理解", "2026-10-16")
    put(f"{y}/05b_综合.json", json.dumps(dict(noon_05b(), _meta={"mode": "night"}), ensure_ascii=False), root=DISK)
    put(f"{y}/07_published_noon.json", "{}", root=DISK)
    put(f"{y}/07_published_night.json", "{}", root=DISK)
    os.makedirs(CWD, exist_ok=True)


def snapshot():
    snap = {}
    for root in (TMP,):
        for dp, _dn, fns in os.walk(root):
            for fn in fns:
                p = os.path.join(dp, fn)
                st = os.stat(p)
                snap[p] = (st.st_size, st.st_mtime_ns)
            snap[dp] = None
    return snap


TIMES = []


def q(*args, disk=True, env=None, mapfile=MAP):
    """像真人那样跑 query.py。返回 (退出码, 标准输出, 标准错误)。"""
    e = dict(os.environ)
    e.update({"QUERY_VAULT": VAULT, "SKEL_TL_ROOT": DISK if disk else NODISK, "QUERY_MAP": mapfile, "PYTHONIOENCODING": "utf-8"})
    e.pop("SKEL_UNDERSTAND_ROOT", None)
    e.update(env or {})
    t = time.time()
    p = subprocess.run([sys.executable, QUERY, "--today", TODAY, *args], capture_output=True, text=True, encoding="utf-8", env=e, cwd=CWD)
    el = time.time() - t
    TIMES.append((" ".join(args), el))
    return p.returncode, p.stdout, p.stderr


def lines_of(out):
    return [ln for ln in out.split("\n") if ln.strip()]


def data_lines(out):
    """输出里的数据行（以日期开头）。"""
    return [ln for ln in out.split("\n") if re.match(r"\d{4}-\d{2}-\d{2}", ln)]


# ---------------------------------------------------------------- 1 小零件
def test_units():
    c = Q.split_row("| 2026-10-16 | 我 | 参考 [[页\\|别名]] 和 [[页2|别名2]] 的写法 | 承诺 | e | 未办 <!--pr:L1-01--> | a |")
    check("split_row：转义竖线和没转义的 [[页|别名]] 都不拆列", len(c) == 7 and c[2] == "参考 [[页|别名]] 和 [[页2|别名2]] 的写法" and c[5] == "未办 <!--pr:L1-01-->", c)
    c = Q.split_row("| a | b | c")
    check("split_row：行尾少了竖线也行", c == ["a", "b", "c"], c)
    c = Q.split_row("a | b |")
    check("split_row：行首少了竖线也行", c == ["a", "b"], c)
    cm = Q.colmap_from(["时间", "主体", "事件", "类别", "证据", "状态/下一步", "检索别名"])
    check("colmap_from：七列表头", cm == Q.DEFAULT_CM, cm)
    cells = Q.fit_cells(["t", "s", "e1", "e2", "cat", "ev", "st", "al"], cm)
    check("fit_cells：多出来的列并回「事件」", len(cells) == 7 and cells[2] == "e1 | e2" and cells[3] == "cat" and cells[6] == "al", cells)
    check("fit_cells：少的列补齐", len(Q.fit_cells(["t", "s"], cm)) == 7)
    check("clean_cell：HTML 注释去掉、转义竖线还原", Q.clean_cell("已定 <!--pr:D20261016-01--> a\\|b") == "已定 a|b")
    check("kind_of：编号 D / L 优先；没编号按类别", Q.kind_of("D2026-1", "承诺") == "决定" and Q.kind_of("L2026-1", "决策") == "待办"
          and Q.kind_of("", "否决") == "决定" and Q.kind_of("", "偏好") == "决定" and Q.kind_of("", "承诺") == "待办" and Q.kind_of("", "付款") == "其他")
    check("status_info", Q.status_info("未办，10-19 提醒") == ("未办", True, "10-19") and Q.status_info("在等") == ("在等", True, "")
          and Q.status_info("已办")[1] is False and Q.status_info("不做了")[1] is False and Q.status_info("已定")[1] is False)
    sc = Q.scan_text("x\n" + ANCHOR + HEAD + "| 2026-01-01 | a | b | c | d | e | f |\n<!-- 注释不断表 -->\n\n| 2026-01-02 | a | b | c | d | e | f |\n## 标题\n| 2026-01-03 | a | b | c | d | e | f |\n")
    check("scan_text：注释和空行不断表，标题行断表，锚点外的表不读", len(sc["tables"]) == 1 and len(sc["tables"][0]["rows"]) == 2, [len(t["rows"]) for t in sc["tables"]])
    import datetime as dt
    rows = Q.parse_recent7(["- 10-16 11:28 决定：封面先做 v2（[[2026-10-16 个人记录]]）<!--pr:D20261016-05-->", "- 待办：回助理，未办，10-18 提醒（[[2026-10-15 个人记录]]）<!--pr:L20261015-02-->",
                            "- 待办：没链接的待办，未办", "> 引用不算"], dt.date(2026, 10, 17), "页", "k")
    check("parse_recent7：有日期的决定、没日期的待办取证据里的日期；没日期也没链接的、引用行丢掉", len(rows) == 2, [(r["date"], r["kind"]) for r in rows])
    check("parse_recent7：字段", rows[0]["kind"] == "决定" and rows[0]["time"] == "11:28" and rows[0]["date"] == "2026-10-16" and rows[0]["evidence"] == "[[2026-10-16 个人记录]]"
          and rows[0]["event"] == "封面先做 v2" and rows[0]["status"] == "已定" and rows[0]["pr_id"] == "D20261016-05" and rows[1]["pr_id"] == "L20261015-02"
          and rows[1]["kind"] == "待办" and rows[1]["status"] == "未办，10-18 提醒" and rows[1]["open"] and rows[1]["remind"] == "10-18" and rows[1]["date"] == "2026-10-15" and rows[1]["event"] == "回助理",
          [(r["date"], r["kind"], r["status"], r["event"]) for r in rows])
    check("infer_date：MM-DD 不带年，跨年推成去年", Q.infer_date(12, 30, dt.date(2026, 1, 2)) == dt.date(2025, 12, 30) and Q.infer_date(10, 16, dt.date(2026, 10, 17)) == dt.date(2026, 10, 16))
    check("norm_projects：list / dict / {projects: [...]} 三种形状都认；坏的不抛", len(Q.norm_projects([{"key": "a", "page": "p"}])) == 1 and len(Q.norm_projects({"a": {"page": "p"}})) == 1
          and len(Q.norm_projects({"projects": [{"title": "t", "page": "p"}]})) == 1 and Q.norm_projects("坏的") == [] and Q.norm_projects(None) == [])


# ---------------------------------------------------------------- 2 --person
def test_person():
    rc, out, err = q("--person", "吴洋")
    ls = lines_of(out)
    check("--person 吴洋：退出码 0，第一行说查的是什么、读了哪几页", rc == 0 and ls[0].startswith("查：人物「吴洋」") and "读了：" in ls[0] and "吴洋人物与资料整理" in ls[0], (rc, ls[:1], err))
    check("--person：先打印「现在」块原文（嵌套的缩进行也在，行尾的 pr 注释去掉）", "## 现在（个人记录）" in out and "还挂着的：报价模板还没给任勇" in out and "  - 10-16 11:28 把 OpenCode Go 订阅的 key 发给吴洋，不限模型，[[2026-10-16 个人记录]]" in out
          and out.index("还挂着的") < out.index("2026-10-16 11:28｜") and "<!--" not in out.split("\n共 ")[0].split("2026-10-17 12:01")[0])
    check("--person：最后一行是「共 N 条，显示 M 条，截掉 K 条」", re.fullmatch(r"共 \d+ 条，显示 \d+ 条，截掉 \d+ 条（--limit 20）", ls[-1]) is not None, ls[-1])
    dl = data_lines(out)
    first = next((x for x in dl if "OpenCode Go" in x), "")
    check("输出格式：时间｜我→吴洋｜决定：事件｜已定｜证据", re.match(r"2026-10-16 11:28｜我→吴洋｜决定：把 OpenCode Go 订阅的 key 和地址发给吴洋用，不限制模型｜已定｜\[\[2026-10-16 个人记录\]\] 11:28「但是你就不要限制什么模型了」", first) is not None, first)
    check("<!--pr:…--> 注释不显示（正文干净）", "<!--" not in out and "pr:D2026" not in out and "pr:L2026" not in out, [x for x in dl if "pr:" in x])
    todo = [x for x in dl if "报价模板发给他" in x]
    check("转义竖线 [[页\\|别名]]：列数没错，状态列是「未办，10-19 提醒」、证据列保留链接", len(todo) == 1 and "｜未办，10-19 提醒｜[[2026-10-16 个人记录|10-16 日页]] 无原话" in todo[0]
          and "[[内容项目工作区|内容项目]]" in todo[0] and todo[0].startswith("2026-10-16｜我→吴洋｜待办·承诺："), todo)
    wait = [x for x in dl if "周末会把测试结果" in x]
    check("别人欠我的：主体是吴洋 → 「吴洋→我」，状态「在等」", len(wait) == 1 and "｜吴洋→我｜待办·承诺：" in wait[0] and "｜在等，10-19 提醒｜" in wait[0], wait)
    dropped = [x for x in dl if "先不买新服务器" in x]
    check("D 编号的决定带「不做了」状态也列出来（状态原样）", len(dropped) == 1 and "｜不做了｜" in dropped[0] and "pr:D20261014-01 " not in dropped[0], dropped)
    old = [x for x in dl if "旧账本" in x]
    check("旧账本里比我们的行更新的那条（10-16 傍晚）也排在我们所有行的后面", any("10-16 傍晚的一条" in x for x in old) and dl.index(next(x for x in dl if "10-16 傍晚的一条" in x)) > max(i for i, x in enumerate(dl) if "旧账本" not in x))
    check("旧账本的行标明来源、排在我们的行后面", len(old) >= 3 and all("〔旧账本·吴洋人物与资料整理〕" in x for x in old if "分成比例" in x or "周五前" in x)
          and dl.index(old[0]) > max(i for i, x in enumerate(dl) if "旧账本" not in x), [x[:60] for x in dl])
    def key(x):
        m = re.match(r"(\d{4}-\d{2}-\d{2})(?: (\d{2}:\d{2}))?", x)
        return (m.group(1), m.group(2) or "")
    ours, olds = [key(x) for x in dl if "旧账本" not in x], [key(x) for x in dl if "旧账本" in x]
    check("按时间倒序（我们的行一组、旧账本一组，各自按 日期 时间 倒序；没写时刻的排在当天最后）", ours == sorted(ours, key=lambda k: (k[0], k[1]), reverse=True) and olds == sorted(olds, key=lambda k: (k[0], k[1]), reverse=True), (ours, olds))
    rc, out, _ = q("--person", "吴洋", "--days", "10")
    check("事件里有没转义竖线（列多了）：并回事件，类别、状态没错位", any(re.search(r"｜其他：事件里有没转义的 a \| b 竖线｜状态｜", x) for x in data_lines(out)), [x for x in data_lines(out) if "转义" in x])
    check("末尾多了空列的行：状态没被挤掉", any(re.search(r"｜其他：末尾多了空列的行｜状态2｜", x) for x in data_lines(out)), [x for x in data_lines(out) if "空列" in x])
    check("行尾少了竖线的旧行也读到", any("行尾少了竖线的旧行" in x for x in data_lines(out)))
    check("没有日期的行不列、说明里提了一句", not any("这一行没有日期" in x for x in data_lines(out)) and "没有写日期" in out, out[-300:])
    rc, out, _ = q("--person", "吴洋", "--source", "pr")
    check("--source pr：旧账本的行不见了，我们的行还在", rc == 0 and not any("旧账本" in x for x in data_lines(out)) and len(data_lines(out)) >= 4, len(data_lines(out)))
    rc, out, _ = q("--person", "吴洋", "--limit", "2")
    check("--limit 2：显示 2 行，最后一行说截掉了几条", len(data_lines(out)) == 2 and re.search(r"显示 2 条，截掉 \d+ 条（--limit 2）$", lines_of(out)[-1]) is not None, lines_of(out)[-1])
    # 现在块超过 15 行
    rc, out, _ = q("--person", "青禾陈明")
    check("「现在」块最多 15 行（含标题行），多的说一声", "现在块第 14 行" in out and "现在块第 15 行" not in out and "还有 4 行没显示" in out, out[:900])


def test_person_alias_and_names():
    rc, out, err = q("--person", "陈明")
    dl = data_lines(out)
    check("--person 陈明：靠人物卡别名找到《青禾陈明人物与资料整理》", rc == 0 and "青禾陈明人物与资料整理" in lines_of(out)[0] and any("账号这件事先不定方案" in x for x in dl), (rc, lines_of(out)[:1], err))
    check("人物卡里列的几页都读：青禾陈明微信事件账本、陈明微信事件账本", any("青禾陈明微信事件账本" in x for x in dl) and any("〔旧账本·陈明微信事件账本〕" in x for x in dl), [x[:50] for x in dl])
    check("人物卡别名：明哥 也到同一个人", "青禾陈明人物与资料整理" in q("--person", "明哥")[1])
    check("决策账本、项目页里提到他的行也带进来", any("发给陈明" in x for x in dl) or any("陈明" in x and "封面报价" in x for x in dl), [x[:60] for x in dl])
    check("人物卡在时不说「外接盘没插」", "外接盘没插" not in out)
    rc, out, err = q("--person", "陈明", disk=False)
    dl = data_lines(out)
    check("盘不在：照常出结果（只靠页名认人，读到《陈明微信事件账本》）", rc == 0 and any("〔旧账本·陈明微信事件账本〕" in x for x in dl), (rc, err, out[:200]))
    check("盘不在：输出末尾说「外接盘没插，人物卡别名没用上」、提示名字相近的《青禾陈明》页没读", "外接盘没插，人物卡别名没用上" in out and "青禾陈明人物与资料整理" in out.split("说明：外接盘")[-1] + out, out[-500:])
    check("盘不在时没把青禾陈明当成同一个人：没读它的整页，只带进它账本里提到「陈明」的、我们写的行，并标明记在别人的页", not any("约定见面谈报价框架" in x for x in dl)
          and any("账号这件事先不定方案" in x and "记在别人的页：青禾陈明人物与资料整理" in x for x in dl), [x[:80] for x in dl])
    check("最后一行仍是「共…」", lines_of(out)[-1].startswith("共 "), lines_of(out)[-1])
    rc, out, _ = q("--person", "老刘")
    check("页名按「-」切开的第一段等于名字：老刘 → 《老刘-新都私域群人物与资料整理》", rc == 0 and any("报价模板之后再说" in x for x in data_lines(out)), out[:300])
    rc, out, _ = q("--person", "王姐")
    check("王姐只读《王姐人物与资料整理》，名字相近的《王姐爸爸》不自作主张读，但提示一句", rc == 0 and any("和王姐吃饭" in x for x in data_lines(out)) and not any("问候" in x for x in data_lines(out))
          and "另有名字相近的页没读：王姐爸爸人物与资料整理" in out, out[-400:])
    rc, out, err = q("--person", "吴洋艺")
    check("认不出人：退出码 3，列出最接近的页名，不猜", rc == 3 and "没找到叫「吴洋艺」" in out and "吴洋人物与资料整理" in out and "不自作主张猜一个" in out, (rc, out))
    rc, out, _ = q("--person", "Niko")
    check("只有候选记录页的人也认得到：读候选页，行标〔候选页·…〕（候选不是定了的事，所以排在最后）", rc == 0 and any("候选线索" in x and "〔候选页·Niko人物候选记录〕" in x for x in data_lines(out)), (rc, out[:300]))
    rc, out, _ = q("--person", "xyz", "--json")
    j = json.loads(out)
    check("认不出人 + --json：error 和 candidates", rc == 3 and j["error"] == "person_not_found" and isinstance(j["candidates"], list), out[:200])


# ---------------------------------------------------------------- 3 --project / --q
def test_project_and_q():
    rc, out, err = q("--project", "内容项目")
    dl = data_lines(out)
    check("--project：key 或 title 都认（title）", rc == 0 and lines_of(out)[0].startswith("查：项目「内容项目」") and "（口播内容主线）" in lines_of(out)[0], (rc, lines_of(out)[:1], err))
    check("--project key：neirong", "查：项目「内容项目」" in q("--project", "neirong")[1])
    check("项目页最近 7 天块里的决定、待办都读到（带项目页来源）", any("封面先做清晰 v2" in x and "｜决定：" in x and x.startswith("2026-10-16 11:28｜") for x in dl)
          and any("发布结果回给助理" in x and "｜未办，10-18 提醒｜" in x and "〔项目页 内容项目工作区〕" in x for x in dl), [x[:80] for x in dl])
    check("没有日期的待办行：日期取证据链接里的", any(x.startswith("2026-10-15｜") and "封面报价" in x for x in dl), [x[:50] for x in dl])
    check("项目页读完，决策账本里提到「内容项目」的行也带进来（别处整理的，标明）", any("〔决策账本·别处整理〕" in x and "内容项目" in x for x in dl), [x[:80] for x in dl])
    check("30 天窗口外的旧决定不列", not any("旧决定不该出现" in x for x in dl))
    check("--days 0：窗口外的旧决定列出来", any("旧决定不该出现" in x for x in data_lines(q("--project", "内容项目", "--days", "0")[1])))
    rc, out, _ = q("--project", "内容项目", "--kind", "待办", "--days", "7")
    dl = data_lines(out)
    check("--project 内容项目 --kind 待办 --days 7：只有待办", rc == 0 and len(dl) >= 3 and all("｜待办" in x for x in dl), [x[:60] for x in dl])
    rc, out, _ = q("--project", "内容项目", "--open")
    dl = data_lines(out)
    check("--open：只留未办、在等", len(dl) >= 3 and all(re.search(r"｜(未办|在等)[^｜]*｜", x) for x in dl) and not any("｜已定｜" in x for x in dl), [x[:70] for x in dl])
    rc, out, _ = q("--project", "小红书互动")
    check("不在对照表里的项目：按页名到 wiki/projects 下找带最近 7 天块的页", rc == 0 and any("评论区先回高赞" in x for x in data_lines(out)), out[:300])
    rc, out, _ = q("--project", "ghost")
    check("对照表里有、页还没建：不报错，说一声", rc == 0 and "项目页不存在：wiki/projects/ghost/ghost.md" in out and lines_of(out)[-1].startswith("共 0 条"), out[-300:])
    rc, out, _ = q("--project", "nopage")
    check("对照表里没写 page：不报错，说一声", rc == 0 and "项目页不存在：（对照表没写 page）" in out and lines_of(out)[-1].startswith("共 0 条"), out[-300:])
    rc, out, _ = q("--project", "完全没有")
    check("项目认不出：退出码 3，列出对照表里有的", rc == 3 and "内容项目" in out, (rc, out))
    rc, out, _ = q("--project", "内容项目", mapfile=os.path.join(TMP, "没有这个文件.json"))
    check("writeback_map.json 不在：没有项目清单，说一句，按页名照常查", rc == 0 and "paths.projects_file" in out and "还不在" in out and any("封面先做清晰 v2" in x for x in data_lines(out)), out[-300:])
    bad = put("bad_map.json", "{这不是 json", root=TMP)
    rc, out, _ = q("--project", "内容项目", mapfile=bad)
    check("writeback_map.json 坏了：容错，说读不出项目", rc == 0 and "paths.projects_file" in out and "读不出项目" in out, out[-200:])
    listmap = put("list_map.json", json.dumps([{"key": "k1", "title": "内容项目", "page": "wiki/projects/内容项目/内容项目工作区.md"}], ensure_ascii=False), root=TMP)
    rc, out, _ = q("--project", "k1", mapfile=listmap)
    check("对照表是 list 形状也认", rc == 0 and any("封面先做清晰 v2" in x for x in data_lines(out)))

    rc, out, _ = q("--q", "报价")
    dl = data_lines(out)
    check("--q 报价：事件、检索别名、证据里搜，跨人物页 / 旧账本 / 决策账本 / 项目页", rc == 0 and len(dl) >= 6 and any("报价模板发给他" in x for x in dl) and any("约定见面谈报价框架" in x for x in dl)
          and any("报价模板之后再说" in x for x in dl) and any("封面报价" in x for x in dl), [x[:50] for x in dl])
    check("--q 在检索别名里搜（别名「报价」命中，事件里没有这两个字）", any("账号这件事先不定方案" in x for x in dl) or any("询问中间商" in x for x in dl), [x[:50] for x in dl])
    check("--q 默认 30 天：九月初的老决定不列", not any("九月初的老决定" in x for x in dl))
    rc, out, _ = q("--q", "报价", "--days", "0")
    check("--days 0 不限天数：老决定出来了", any("九月初的老决定" in x for x in data_lines(out)))
    rc, out, _ = q("--q", "报价 模板")
    dl = data_lines(out)
    tight = [x for x in dl if "（命中：" not in x]
    check("--q 多个词：同一行里都有的排在前面（不带命中提示），行里两个词都在", len(tight) >= 2 and all(("报价" in x and "模板" in x) for x in tight) and dl[:len(tight)] == tight, [x[:60] for x in dl])
    rc, out, _ = q("--q", "A_不会出现的词_Z")
    check("没查到：说 0 条，退出码仍是 0", rc == 0 and lines_of(out)[-1].startswith("共 0 条，显示 0 条，截掉 0 条"), out[-200:])
    rc, out, _ = q("--q", "报价", "--person", "吴洋")
    check("--person 和 --q 一起：只留这个人相关又含关键词的", rc == 0 and len(data_lines(out)) >= 1 and all("报价" in x for x in data_lines(out)), out[:300])
    rc, out, _ = q("--person", "陈明", "--project", "内容项目")
    check("--person 和 --project 一起：两边都沾的", rc == 0 and all(("陈明" in x) for x in data_lines(out)) and any("封面报价" in x for x in data_lines(out)), out[:400])


# ---------------------------------------------------------------- 4 过滤
def test_filters():
    rc, out, _ = q("--person", "吴洋", "--days", "1")
    check("--days 1：只有 10-16 以后的（含 1 天前的那一天）", all(x[:10] >= "2026-10-16" for x in data_lines(out)) and len(data_lines(out)) >= 3, [x[:30] for x in data_lines(out)])
    rc, out, _ = q("--person", "吴洋", "--days", "0")
    check("--days 0 不限：能看到更早的旧行", any(x.startswith("2026-10-10") for x in data_lines(out)))
    rc, out, _ = q("--person", "吴洋", "--on", "10-16")
    check("--on 10-16：只看那一天", len(data_lines(out)) >= 2 and all(x.startswith("2026-10-16") for x in data_lines(out)), [x[:30] for x in data_lines(out)])
    rc, out, _ = q("--person", "吴洋", "--on", "2026-10-16", "--kind", "待办")
    dl = data_lines(out)
    check("10-16 我答应了谁什么：--on 10-16 --kind 待办（人物页的承诺行 + 项目页行 + 决策账本行）", len(dl) >= 1 and all(x.startswith("2026-10-16") and "｜待办" in x for x in dl) and any("报价模板发给他" in x for x in dl), [x[:60] for x in dl])
    rc, out, _ = q("--on", "10-16", "--cat", "承诺")
    dl = data_lines(out)
    check("--cat 承诺：全库当天的承诺类行（人物页、旧账本）", len(dl) >= 2 and all("承诺" in x.split("｜")[2] for x in dl), [x[:70] for x in dl])
    check("全库查询：人物页的行也带「我→谁」", any(x.split("｜")[1] == "我→吴洋" for x in dl) and any(x.split("｜")[1].startswith("老刘") for x in dl), [x.split("｜")[1] for x in dl])
    rc, out, _ = q("--person", "吴洋", "--kind", "决定")
    dl = data_lines(out)
    check("--kind 决定：编号 D 的、旧账本里类别是决策/否决/偏好的", len(dl) >= 3 and all("｜决定" in x for x in dl) and any("〔旧账本" in x and "分成比例" in x for x in dl), [x[:60] for x in dl])
    rc, out, _ = q("--person", "吴洋", "--kind", "待办", "--days", "30")
    dl = data_lines(out)
    check("--kind 待办：编号 L 的、旧账本里类别是承诺的", len(dl) >= 3 and all("｜待办" in x for x in dl) and any("周五前给出方案" in x for x in dl), [x[:60] for x in dl])
    rc, out, _ = q("--person", "吴洋", "--kind", "决定,待办")
    check("--kind 决定,待办 都要", any("｜决定" in x for x in data_lines(out)) and any("｜待办" in x for x in data_lines(out)))
    rc, out, err = q("--kind", "乱写")
    check("--kind 不认识的词：退出码 2", rc == 2 and "不认识" in err, (rc, err))
    rc, out, err = q("--on", "昨天")
    check("--on 写错：退出码 2", rc == 2, (rc, err))
    rc, out, _ = q("--person", "吴洋", "--open")
    dl = data_lines(out)
    check("--open：只剩未办 / 在等（人物页 2 条、旧账本里以「未办」开头的 1 条、今天上午还没写回的 1 条）", len(dl) == 4 and all(re.search(r"｜(未办|在等)[^｜]*｜", x) for x in dl)
          and any("周五前给出方案" in x and "〔旧账本" in x for x in dl) and any("今天上午的，还没写回" in x for x in dl), [x[:70] for x in dl])
    rc, out, _ = q("--person", "吴洋", "--open", "--source", "pr")
    check("--open --source pr：旧账本那条不见了，剩 3 条", len(data_lines(out)) == 3 and not any("旧账本" in x for x in data_lines(out)), [x[:70] for x in data_lines(out)])
    rc, out, _ = q("--open", "--days", "0")
    check("不给人也不给项目，--open：全库还挂着的", rc == 0 and lines_of(out)[0].startswith("查：全库") and len(data_lines(out)) >= 5 and all(re.search(r"｜(未办|在等)[^｜]*｜", x) for x in data_lines(out)), [x[:60] for x in data_lines(out)])


# ---------------------------------------------------------------- 5 重复、归档、今天上午
def test_dedup_history_unwritten():
    rc, out, _ = q("--person", "吴洋")
    dl = [x for x in data_lines(out) if "OpenCode Go" in x]
    check("人物页和决策账本里同一个 pr 编号：只列一行，说明还见于哪里", len(dl) == 1 and "同一件事还见于：用户本人决策与偏好账本" in dl[0], dl)
    check("项目页里文字稍有不同的同一件事（同一天同一时刻、文字很像）也只留一行", len(dl) == 1 and "内容项目工作区" in dl[0], dl)
    rc, out2, _ = q("--person", "吴洋", "--days", "5")
    nb = [x for x in data_lines(out2) if "先不买新服务器" in x]
    check("没有 pr 编号的项目页行：同一天同一时刻文字很像，按文字合并", len(nb) == 1 and "同一件事还见于：内容项目工作区" in nb[0] and "｜我→吴洋｜" in nb[0], nb)
    rc, out2, _ = q("--project", "内容项目", "--days", "3")
    check("没有人物页参与的 --project 查询里，项目页那一行照常列出", any("把 OpenCode Go 订阅的 key 发给吴洋，不限模型" in x for x in data_lines(out2)))
    rc, out2, _ = q("--person", "吴洋", "--days", "3")
    check("不同的两件事（同一天、文字不像）不会被误合并", sum(1 for x in data_lines(out2) if "｜决定：" in x) >= 2, [x[:50] for x in data_lines(out2)])

    rc, out, _ = q("--person", "吴洋", "--days", "0")
    check("默认不查归档：七月的归档行不出现", not any("七月的合作分成" in x or "合作分成比例" in x and "归档" in x for x in data_lines(out)))
    rc, out, _ = q("--person", "吴洋", "--days", "0", "--intent", "history")
    dl = data_lines(out)
    check("--intent history：归档页里的行查得到，标明归档月份", any("和吴洋约好七月的合作分成比例" in x and "（归档 2026-07）" in x for x in dl), [x[:80] for x in dl])
    check("--intent history：「往期摘要」打出来", "== 往期摘要：吴洋人物与资料整理 ==" in out and "和吴洋聊了合作分成" in out, out[:800])
    check("--intent history：读了的页里列出归档页", "归档 personal-record/吴洋人物与资料整理/2026-07" in lines_of(out)[0], lines_of(out)[0][:300])
    rc, out, _ = q("--q", "五月的老偏好", "--days", "0", "--intent", "history")
    check("--intent history：本人决策账本的旧月归档（user-decision-ledger）也查", any("五月的老偏好" in x and "（归档 2026-05）" in x for x in data_lines(out)), out[:300])
    rc, out, _ = q("--q", "五月的老偏好", "--days", "0")
    check("不加 history：旧月归档不查", not data_lines(out))
    rc, out, _ = q("--person", "吴洋", "--days", "30", "--intent", "history")
    check("history 配 30 天窗口：窗口外的月份不读（七月的归档行不出现，归档页也没打开）", not any("七月的合作分成" in x for x in data_lines(out)) and "归档 personal-record" not in lines_of(out)[0], lines_of(out)[0][:300])
    rc, out, _ = q("--person", "吴洋", "--on", "2026-07-20", "--intent", "history")
    check("history 配 --on：只读那个月", len(data_lines(out)) == 1 and "七月的合作分成" in data_lines(out)[0], data_lines(out))

    rc, out, _ = q("--person", "吴洋", "--days", "3")
    dl = data_lines(out)
    sup = [x for x in dl if "今天上午的，还没写回" in x]
    check("外接盘在：今天中午还没写回的决定和待办，标明「今天上午的，还没写回」", len(sup) == 2 and any("上午定：吴洋的订阅" in x and x.startswith("2026-10-17 11:28｜我→吴洋｜决定：") for x in sup)
          and any("上午答应吴洋把报价模板今天发出去（今天）" in x and "｜待办·承诺：" in x and "｜未办｜" in x for x in sup), sup)
    check("今天上午的在最前面（我们这一组里日期最新）", dl[0].startswith("2026-10-17"), dl[0][:40])
    check("原话只带前 20 字", "[[2026-10-17 个人记录]] 11:28「但是你就不要限制什么模型了，这句话比较长……」" in out and "超过二十个字" not in out, [x for x in sup][:1])
    check("show=false 的、状态不是「定了」的不带", "折叠的决定" not in out and "未确认的决定" not in out and "折叠的待办" not in out)
    check("昨天中午和凌晨都发布过的（已写回）不重复带", "2026-10-16" not in " ".join(x for x in sup))
    check("读了的页里说明了读了外接盘的 05b", "外接盘 2026-10-17 的 05b" in lines_of(out)[0], lines_of(out)[0][:200])
    rc, out, _ = q("--person", "吴洋", "--days", "3", "--source", "pr")
    check("--source pr 也包含今天上午还没写回的", "今天上午的，还没写回" in out)
    rc, out, _ = q("--person", "吴洋", "--days", "3", disk=False)
    check("盘不在：安静跳过这一步，其余照常", rc == 0 and "今天上午的，还没写回" not in out and len(data_lines(out)) >= 3 and "外接盘 2026" not in lines_of(out)[0], (rc, out[:200]))
    rc, out, _ = q("--q", "上午定", "--days", "3")
    check("--q 也搜今天还没写回的", "今天上午的，还没写回" in out)
    rc, out, _ = q("--person", "陈明", "--days", "3")
    check("无关的人不带出今天上午的条目", "今天上午的，还没写回" not in out)
    # 没有 07_published_noon.json 就不算已发布
    d2 = os.path.join(TMP, "disk2", "时间线")
    put("理解/" + TODAY + "/05b_综合.json", json.dumps(noon_05b(), ensure_ascii=False), root=d2)
    put("people.json", json.dumps(CARDS, ensure_ascii=False), root=d2)
    rc, out, _ = q("--person", "吴洋", "--days", "3", env={"SKEL_TL_ROOT": d2})
    check("没有 07_published_noon.json：不算已发布，不带", "今天上午的，还没写回" not in out)
    # 凌晨版已发布（写回过了）：今天的也不带
    put("理解/" + TODAY + "/07_published_noon.json", "{}", root=d2)
    put("理解/" + TODAY + "/07_published_night.json", "{}", root=d2)
    rc, out, _ = q("--person", "吴洋", "--days", "3", env={"SKEL_TL_ROOT": d2})
    check("已有 07_published_night.json：当作已写回，不带", "今天上午的，还没写回" not in out)
    # 05b 已经被凌晨那次改写成 night 版、还没发布：不能当中午版
    d4 = os.path.join(TMP, "disk4", "时间线")
    put("理解/" + TODAY + "/05b_综合.json", json.dumps(dict(noon_05b(), _meta={"mode": "night"}), ensure_ascii=False), root=d4)
    put("理解/" + TODAY + "/07_published_noon.json", "{}", root=d4)
    rc, out, _ = q("--person", "吴洋", "--days", "3", env={"SKEL_TL_ROOT": d4})
    check("05b 已是凌晨版（还没发布）：不当作中午版带出来", "今天上午的，还没写回" not in out and "上午定：吴洋的订阅" not in out)
    # 昨天只有中午版：凌晨 02:07 前的空档，标「昨天中午版的」
    d3 = os.path.join(TMP, "disk3", "时间线")
    put("理解/2026-10-16/05b_综合.json", json.dumps(dict(noon_05b(), _meta={"mode": "noon"}), ensure_ascii=False), root=d3)
    put("理解/2026-10-16/07_published_noon.json", "{}", root=d3)
    rc, out, _ = q("--person", "吴洋", "--days", "3", env={"SKEL_TL_ROOT": d3})
    check("昨天只发布了中午版：标「昨天中午版的，还没写回」", "昨天中午版的，还没写回" in out and "2026-10-16 11:28｜我→吴洋｜决定：上午定" in out, out[:600])
    # 环境变量 SKEL_UNDERSTAND_ROOT 单独换
    rc, out, _ = q("--person", "吴洋", "--days", "3", env={"SKEL_UNDERSTAND_ROOT": os.path.join(DISK, "理解")})
    check("SKEL_UNDERSTAND_ROOT 单独换也认", "今天上午的，还没写回" in out)


# ---------------------------------------------------------------- 7 步新增：多词、更宽的来源、旧格式账本、认人
def test_multiword_q():
    """第 1 点：几个词不要求在同一行；同一页、相邻几行就算命中，词越近越靠前。"""
    rc, out, _ = q("--q", "视频号 登录", "--days", "0")
    dl = data_lines(out)
    check("--q 两个词：词在同一行的排最前，不带「命中」说明", rc == 0 and len(dl) == 3 and "命中" not in dl[0] and "命中" not in dl[1] and "视频号登录失效" in dl[0] and "视频号发布后登录提示异常" in dl[1], dl)
    check("--q 两个词：词在相邻几行的排在后面，说清楚是「相邻几行」", "命中：几个词在相邻几行，不在同一行" in dl[2] and "视频号账号线" in dl[2], dl[2:])
    rc, out, _ = q("--q", "某游戏 APK", "--days", "0")
    dl = data_lines(out)
    check("--q \"某游戏 APK\"（旧版返回 0 条）现在有结果", rc == 0 and len(dl) >= 4, len(dl))
    lv = [0 if "命中" not in x else (1 if "相邻几行" in x else 3) for x in dl]
    check("词靠得越近越靠前：同一行 → 相邻几行 → 同一页不同处", lv == sorted(lv) and 0 in lv and 1 in lv and 3 in lv, lv)
    check("同一页不同处的行带「命中：几个词在同一页的不同处」", any("某游戏脚本调研" in x and "几个词在同一页的不同处" in x for x in dl), dl)
    check("词在相邻几行的行把相关的几行合在一条里", any("本人说要思考怎么搞APK" in x and "决定某游戏脚本这件事做不做" in x for x in dl), dl)
    rc, out, _ = q("--q", "视频号 钓鱼词", "--days", "0")
    check("几个词在任何一页都没同时出现：0 条，不是错误，退出码 0", rc == 0 and not data_lines(out) and "共 0 条" in out, out[-200:])
    rc, out, _ = q("--q", "报价")
    check("只查一个词：不带「命中」说明，格式照旧", rc == 0 and data_lines(out) and "命中：" not in out, out[-300:])
    rc, out, _ = q("--q", "某游戏 APK", "--days", "0", "--json")
    j = json.loads(out)
    check("--json：每行带 qlevel（0/1/3…），按它排", rc == 0 and all("qlevel" in r for r in j["rows"]) and [r["qlevel"] for r in j["rows"]] == sorted(r["qlevel"] for r in j["rows"]), [r["qlevel"] for r in j["rows"]])
    rc, out, _ = q("--q", "某游戏 APK", "--days", "0", "--source", "pr")
    check("--source pr：只留个人记录整理自己写的行，日页、项目页的行不出现", rc == 0 and not any("〔日页·" in x or "〔项目页·" in x for x in data_lines(out)), data_lines(out))


def test_wider_sources():
    """第 2 点：日页、事件单、自由格式的项目页、全库事件索引；每个新来源都标明，页状态带上。"""
    rc, out, _ = q("--q", "视频号", "--days", "0")
    dl = data_lines(out)
    check("日页的行标「日页」、带小节名和链接", any(x.startswith("2026-10-16") and "｜日页：" in x and "〔日页·[[2026-10-16 个人记录]] §视频号发布线〕" in x for x in dl), dl[:3])
    check("日页里的行用日页自己的日期（10-15 页的行是 10-15）", any(x.startswith("2026-10-15") and "〔日页·[[2026-10-15 个人记录]]" in x for x in dl), dl)
    rc, out, _ = q("--q", "游客", "--days", "0")
    dl = data_lines(out)
    check("事件单：标「事件单」，带页状态（resolved）", rc == 0 and dl and all("〔事件单·" in x and "页状态：resolved" in x for x in dl) and any("游客点下载先弹说明框" in x for x in dl), dl)
    rc, out, _ = q("--q", "户号", "--days", "0")
    dl = data_lines(out)
    check("全库事件索引：补人物页、日页之外的页（标「全库事件索引」）", rc == 0 and any("电费户号尾号 4791" in x and "〔全库事件索引·某个实体〕" in x for x in dl), dl)
    check("索引里属于已经直接读过的页（吴洋人物页）的行不再取一遍", not any("不该从索引里再取一遍" in x for x in dl), dl)
    check("说明里写了另查了哪些来源", "另查：" in out and "全库事件索引" in out.split("\n")[0], out.split("\n")[0])
    rc, out, _ = q("--q", "某游戏 调研", "--days", "0")
    dl = data_lines(out)
    check("自由格式项目页：标「项目页」，带 frontmatter 状态", any("〔项目页·[[某游戏脚本调研]]" in x and "页状态：researching" in x for x in dl), dl)
    rc, out, _ = q("--q", "某游戏 密码", "--days", "0")
    check("自由格式页里的密码、密钥、身份证号不原样露出来", rc == 0 and "hunter2hunter2" not in out and "sk-\x61bcdefghijklmnopqrstuvwx" not in out and IDNO_Q not in out, out)
    check("……手机号、邮箱不遮：原样露出来，不会变成 138****5678", "13\x3812345678" in out and "138****5678" not in out and "amei.test@example.com" in out, out[-500:])
    check("……被遮掉的地方有标记", "已隐去" in out, out[-400:])
    rc, out, _ = q("--q", "钓鱼词")
    check("默认不扫 business 目录和大子树", rc == 0 and not data_lines(out), out[-200:])
    rc, out, _ = q("--q", "钓鱼词", "--wide")
    dl = data_lines(out)
    check("--wide：多扫其他目录和大子树，标「其他页」「项目页」", len(dl) == 2 and any("〔其他页·" in x for x in dl) and any("〔项目页·[[大子树里的页]]" in x for x in dl), dl)
    rc, out, _ = q("--q", "视频号", "--days", "0", "--source", "pr")
    check("--source pr：视频号只在日页里 → 0 条", rc == 0 and not data_lines(out), data_lines(out))
    rc, out, _ = q("--q", "游客", "--days", "5")
    check("--days 5：事件单的日期是 10-16，距 10-17 一天，仍在窗口里", rc == 0 and len(data_lines(out)) >= 2, out[-200:])


def test_legacy_ledgers():
    """第 2、4 点：没有 event-ledger:v1 锚点的旧格式账本（日期、时间、类别、事件、证据、知识意义、下一步）、叙述式账本、挂在别的页名下的账本。"""
    rc, out, _ = q("--person", "戴思远", "--days", "0")
    dl = data_lines(out)
    check("旧格式账本（无锚点，日期、时间分两列）：读到，时刻并回日期", rc == 0 and any(x.startswith("2026-01-10 09:30｜") and "对方交了第一版视频翻译脚本" in x for x in dl), dl)
    check("旧格式账本：知识意义 + 下一步合成状态列", any("只确认脚本交付，未确认上线；下一步：等第二版" in x for x in dl), dl)
    check("旧格式账本：标「旧格式账本」和所在页", all("〔旧格式账本·" in x for x in dl) and any("〔旧格式账本·戴思远微信事件账本〕" in x for x in dl), dl)
    check("同一页里的第二张表（日期、事件、账本判断）也读", any("对方请假一周" in x and "请假已批" in x for x in dl), dl)
    check("主页里的「关键事实」表（时间、事件、价值）也读", any("对方问入职工资" in x for x in dl), dl)
    check("旧格式账本里的密码输出时遮掉（写回没扫过这类表），手机号原样", any("对方留了手机号" in x for x in dl) and "13\x3987654321" in out and "abc123456xyz" not in out and "139****4321" not in out, [x for x in dl if "手机号" in x])
    check("时间线页不重复读（只读账本和主页）", not any("时间线上的重复一行" in x for x in dl), dl)
    check("主页和账本页是同一个人：在第一行说读了两页", "戴思远（名校研二）人物与资料整理" in out.split("\n")[0] and "戴思远微信事件账本" in out.split("\n")[0], out.split("\n")[0])
    rc2, out2, _ = q("--person", "戴思远（名校研二）", "--days", "0")
    rc3, out3, _ = q("--person", "闵闵", "--days", "0")
    check("用页头 title 的全名、页头 aliases 里的别名查，是同一批行", data_lines(out2) == dl and data_lines(out3) == dl, (len(data_lines(out2)), len(data_lines(out3))))
    rc, out, _ = q("--person", "启明", "--days", "0")
    dl = data_lines(out)
    check("叙述式账本（### 日期 标题 + 段落）：每个日期小节一行、标「旧账本叙述」", rc == 0 and len(dl) == 2 and all("〔旧账本叙述·" in x for x in dl) and dl[0].startswith("2026-01-23") and dl[1].startswith("2025-10-07"), dl)
    check("叙述式账本：小节标题里「A 到 B」的日期取开头那个", "连续催视频拍摄" in dl[0], dl[0])
    check("叙述式账本里「这页回答什么」之类的说明小节不当事件", not any("回答发生过哪些事" in x for x in dl), dl)
    rc, out, _ = q("--person", "启明")
    check("默认 30 天窗口：2026 年初的旧账本行不出现（要 --days 0）", rc == 0 and not data_lines(out), out[-200:])
    rc, out, _ = q("--person", "anihc", "--days", "0")
    check("英文名不分大小写，页名「Anihc 人物与资料整理」", rc == 0 and any("约好周末联调接口" in x for x in data_lines(out)), out[:300])
    rc, out, _ = q("--person", "陈明", "--days", "0")
    check("原有的锚点账本照常读（回归：青禾陈明、陈明两页）", any("微信转账 7900 元" in x for x in data_lines(out)) and any("账号这件事先不定方案" in x for x in data_lines(out)))


def test_person_resolution():
    """第 3 点：候选页、wxid 页、人名对照、中间一段是人名的页名；认不出时给相近的名字，不乱并相近的人。"""
    rc, out, _ = q("--person", "蒋凤兰", "--days", "0")
    dl = data_lines(out)
    check("人名对照：蒋凤兰 → wxid 页（候选页）的行", rc == 0 and any("〔候选页·wxid_testqfm001人物候选记录〕" in x and "发来人事行政部流程清单" in x for x in dl), dl)
    check("……第一行写明用了微信对照里的哪几个名字", "（微信对照：蒋凤兰-商城智能体、蒋凤兰）" in out.split("\n")[0], out.split("\n")[0])
    check("……日页里写到她的小节也查到（标日页）", any("〔日页·" in x and "蒋凤兰发来三部门流程清单" in x for x in dl), dl)
    old = os.environ.get("QUERY_VAULT")
    os.environ["QUERY_VAULT"] = VAULT
    try:
        Q._PAGE_STATE.clear()
        pd = Q.page_date("wiki/people/wxid_testqfm001人物候选记录.md", {}, "cand", Q.dt.date(2026, 10, 20))
        pd2 = Q.page_date("wiki/people/没有侧文件条目人物候选记录.md", {}, "cand", Q.dt.date(2026, 10, 20))
    finally:
        Q._PAGE_STATE.clear()
        os.environ.pop("QUERY_VAULT") if old is None else os.environ.__setitem__("QUERY_VAULT", old)
    check("候选页的页日期取侧文件 page-state.json 里的 last_evidence_at（页头已没有这个键）", pd == "2026-10-15" and pd2 == "", (pd, pd2))
    rc, out2, _ = q("--person", "wxid_testqfm001", "--days", "0")
    rc3, out3, _ = q("--person", "蒋凤兰商城智能体", "--days", "0")
    check("用微信 id 查，是同一批行", data_lines(out2) == dl, (len(data_lines(out2)), rc3))
    rc, out4, _ = q("--person", "蒋凤兰", "--days", "0", disk=False)
    check("外接盘没插（没有对照）：不吐栈，仍能从日页里查到她", rc == 0 and any("〔日页·" in x and "蒋凤兰" in x for x in data_lines(out4)) and not any("候选页" in x for x in data_lines(out4)), (rc, data_lines(out4)))
    # 相近但不同的人不并
    rc, out, _ = q("--person", "方来", "--days", "0")
    dl = data_lines(out)
    check("方来：只有方来自己的行，没有方仁泽的付款行", rc == 0 and any("约定回来后分享个人方案" in x for x in dl) and not any("方仁泽 1000 元" in x for x in dl), dl)
    check("方来：另有相近的名字，写明「不是同一个人，没并进来」，列出方仁泽", re.search(r"另有相近的名字（名字像，但不是同一个人，没并进来）：.*方仁泽", out) is not None, out)
    rc, out, _ = q("--person", "方仁泽", "--days", "0")
    dl = data_lines(out)
    check("方仁泽：他的付款行（记在赵六页上）找到，标「记在别人的页」；没有方来的行", rc == 0 and any("微信转方仁泽 1000 元" in x and "〔记在别人的页：赵六人物与资料整理〕" in x for x in dl) and not any("约定回来后分享个人方案" in x for x in dl), dl)
    check("方仁泽：提示相近的是方来", re.search(r"另有相近的名字.*：方来", out) is not None, out)
    for a, b, ra, rb in (("任铮", "蒋鹏～", "说下周三带材料来", "约定周末送样品"), ("邱琦", "谢昕哲", "问了企业微信接入的价格", "发来 x 材料分析的需求清单")):
        rc1, o1, _ = q("--person", a, "--days", "0")
        rc2, o2, _ = q("--person", b, "--days", "0")
        d1, d2 = data_lines(o1), data_lines(o2)
        check(f"{a} 和 {b} 是两个人：各查各的，互相没有对方的行", rc1 == 0 and rc2 == 0 and any(ra in x for x in d1) and not any(rb in x for x in d1) and any(rb in x for x in d2) and not any(ra in x for x in d2), (d1, d2))
    rc, out, _ = q("--person", "谢昕哲", "--days", "0")
    check("页名中间一段是人名（某大学-谢昕哲-x材料分析项目）：认得这页，不再说「名字相近的页没读」", "某大学-谢昕哲-x材料分析项目人物与资料整理" in out.split("\n")[0] and "名字相近的页没读" not in out, out.split("\n")[0])
    # 只在文字里出现的人
    rc, out, err = q("--person", "阿梅", "--days", "0")
    dl = data_lines(out)
    check("阿梅（没有人物页、人物卡，只在日页和别人的账本里）：退出码 0（旧版是 3），行标「记在别人的页」", rc == 0 and any("〔记在别人的页：赵六人物与资料整理〕" in x and "微信找阿梅" in x for x in dl) and any("〔日页·" in x for x in dl), (rc, dl))
    check("……说明里讲清楚他没有页没有卡", "没有叫「阿梅」的人物页或人物卡" in out, out[-300:])
    rc, out, err = q("--person", "阿东", "--days", "0")
    check("阿东（哪都没有）：退出码 3，不推荐不相干的「阿福」", rc == 3 and "阿福" not in out + err, (rc, out[-200:], err[-200:]))
    rc, out, err = q("--person", "陈鸣", "--days", "0")
    check("陈鸣（打错了陈明）：退出码 3，推荐「陈明」", rc == 3 and "陈明" in out + err and "不自作主张猜一个" in out + err, (rc, out[-300:]))
    rc, out, _ = q("--person", "阿福", "--days", "0")
    check("阿福有自己的页：行是他的，不夹阿梅", rc == 0 and any("和阿福吃饭" in x for x in data_lines(out)) and not any("阿梅" in x for x in data_lines(out)), data_lines(out))
    rc, out, _ = q("--person", "Lu-建筑行业ai应用", "--days", "0")
    dl = data_lines(out)
    check("英文名 Lu：全库事件索引的行按词边界核对——正文里真有 Lu 的算，路径里的 tonglu 不算", rc == 0 and any("说下周分享建筑行业" in x for x in dl) and any("Lu 的第二条样本" in x for x in dl) and not any("同旭某片" in x for x in dl), dl)
    rc, out, _ = q("--person", "赵六", "--days", "0")
    check("赵六页上记着的别人的事（方仁泽付款）仍算赵六页的行，不标「记在别人的页」", rc == 0 and all("记在别人的页" not in x for x in data_lines(out)), data_lines(out))


def test_new_units():
    check("edit_distance：差一个字 / 两个字 / 超出上限", Q.edit_distance("方来", "方仁泽") == 2 and Q.edit_distance("陈明", "陈鸣") == 1 and Q.edit_distance("abc", "abc") == 0 and Q.edit_distance("abcdef", "x", 2) > 2)
    check("nkey：去标点、统一大小写（蒋鹏～ = 蒋鹏）", Q.nkey("蒋鹏～") == Q.nkey("蒋鹏") and Q.nkey("Anihc ") == "anihc")
    check("name_similarity：同姓差一个字像；称呼字（阿）不算同姓", Q.name_similarity("陈鸣", "陈明") is not None and Q.name_similarity("阿梅", "阿福") is None and Q.name_similarity("陈明", "陈明") is None)
    check("name_similarity：方来/方仁泽 只有两边都有人物卡（relaxed）才算像", Q.name_similarity("方来", "方仁泽") is None and Q.name_similarity("方来", "方仁泽", relaxed=True) is not None)
    check("name_similarity：英文名差一个字符像、差太多不像", Q.name_similarity("Andrew", "Andrex") is not None and Q.name_similarity("Andrew", "Zhang") is None)
    fm, n = Q.parse_frontmatter(["---", "title: \"戴思远（名校研二）\"", "aliases: [闵闵, 小闵]", "related:", "  - \"[[a]]\"", "---", "正文"])
    check("parse_frontmatter：title 去引号、aliases 方括号、related 列表；正文从第 6 行起", fm.get("title") == "戴思远（名校研二）" and fm.get("aliases") == ["闵闵", "小闵"] and fm.get("related") == ["[[a]]"] and n == 6, (fm, n))
    check("parse_frontmatter：没有页头 / 页头没闭合 → 空", Q.parse_frontmatter(["# 标题"]) == ({}, 0) and Q.parse_frontmatter(["---", "a: 1"]) == ({}, 0))
    legacy = "| 日期 | 时间 | 类别 | 事件 | 证据 | 知识意义 | 下一步 |\n|---|---|---|---|---|---|---|\n| 2026-01-10 | 09:30 | 交付 | 交了脚本 | `e` | 只确认交付 | 等第二版 |\n"
    sc = Q.scan_text(legacy)
    sc2 = Q.scan_text(legacy, loose=True)
    check("scan_text：没有锚点的旧表默认不读，loose=True 才读", len(sc["tables"]) == 0 and len(sc2["tables"]) == 1 and sc2["tables"][0]["legacy"], (len(sc["tables"]), len(sc2["tables"])))
    nolegacy = "| 名称 | 价格 |\n|---|---|\n| 某物 | 3 元 |\n"
    check("scan_text(loose)：首列不是日期/时间的普通表不当账本", len(Q.scan_text(nolegacy, loose=True)["tables"]) == 0)
    cm = Q.colmap_from(["日期", "时间", "类别", "事件", "证据", "知识意义", "下一步"])
    check("colmap_from：日期、时间分列，知识意义和下一步各占一列", cm.get("clock") is not None and cm.get("meaning") is not None and cm.get("next") is not None, cm)
    masked = Q.mask_sensitive("密码：hunter2hunter2 key sk-\x61bcdefghijklmnopqrstuvwx 电话 13\x3812345678 邮箱 who@example.com 证 " + IDNO_Q)
    check("mask_sensitive：密码、sk- 密钥、18 位身份证号被遮；11 位手机号、邮箱不遮", all(x not in masked for x in ("hunter2hunter2", "sk-\x61bcdefghijklmnopqrstuvwx", IDNO_Q)) and "13\x3812345678" in masked and "who@example.com" in masked and "身份证号已隐去" in masked, masked)


# ---------------------------------------------------------------- 6 JSON、盘不在、计时、只读
def test_json_disk_timing_readonly():
    rc, out, err = q("--person", "吴洋", "--json", "--days", "3")
    try:
        j = json.loads(out)
    except ValueError:
        j = {}
    r0 = (j.get("rows") or [{}])[0]
    check("--json：能解析，带 rows / now_blocks / pages_read / notes / total / shown", rc == 0 and all(k in j for k in ("rows", "now_blocks", "pages_read", "notes", "total", "shown", "truncated", "query")), list(j)[:12])
    check("--json：每行有 date、time、who、kind、event、status、open、source、evidence", all(k in r0 for k in ("date", "time", "who", "kind", "event", "status", "open", "source", "evidence", "category", "pr_id")), r0)
    check("--json：pr 编号在字段里，不在正文里", any(r["pr_id"] == "D20261016-01" for r in j.get("rows", [])) and not any("<!--" in r["event"] + r["status"] for r in j.get("rows", [])))
    check("--json：now_blocks 带「现在」块", j.get("now_blocks") and "报价模板还没给任勇" in "\n".join(j["now_blocks"][0]["lines"]))
    check("--json：source 区分 pr / unwritten / old", {"pr", "unwritten"} <= {r["source"] for r in j.get("rows", [])})

    rc, out, err = q("--q", "报价", "--disk")
    check("参数写错：退出码 2，不吐栈", rc == 2 and "Traceback" not in err, err[-200:])
    rc, out, err = q("--q", "报价", disk=False)
    check("外接盘不在时 --q 照常出结果，也不吐栈", rc == 0 and len(data_lines(out)) >= 3 and "Traceback" not in err, (rc, err[-200:]))
    rc, out, err = q("--project", "内容项目", disk=False)
    check("外接盘不在时 --project 照常出结果", rc == 0 and any("封面先做清晰 v2" in x for x in data_lines(out)))
    rc, out, err = q("--person", "吴洋", disk=False, env={"QUERY_VAULT": os.path.join(TMP, "没有这个库")})
    check("知识库路径不对：退出码 2，说清楚", rc == 2 and "找不到知识库的 wiki 目录" in err, (rc, err))


# ---------------------------------------------------------------- 钱和账户两张表（第 8 步，2026-10-20）
def money_env(d, **extra):
    """让 query.py 读临时的名册和两张表（SKEL_REGISTRY、SKEL_MONEY_DIR），不依赖真表内容。"""
    e = {"SKEL_REGISTRY": os.path.join(d, "registry.jsonl"), "SKEL_MONEY_DIR": d}
    e.update(extra)
    return e


def strip_money_block(out):
    """把输出里「钱和账户」那一节（空行 + 标题 + 钱/账户的行）拿掉，剩下的应该和关掉这一节时逐字一样。"""
    ls = out.split("\n")
    i = next((k for k, ln in enumerate(ls) if ln.startswith("== 钱和账户")), None)
    if i is None:
        return out
    j = next((k for k in range(i + 1, len(ls)) if ls[k].startswith(("说明：", "共 "))), len(ls))
    return "\n".join(ls[:i - 1] + ls[j:])


def test_money_section():
    import hashlib
    from skel import test_money as TM
    d = TM.write_set(os.path.join(TMP, "moneydata"))
    fp = [os.path.join(d, n) for n in ("money.jsonl", "accounts.jsonl", "registry.jsonl")]
    fingerprint = lambda: [(os.stat(f).st_size, os.stat(f).st_mtime_ns, hashlib.md5(open(f, "rb").read()).hexdigest()) for f in fp]
    before = fingerprint()
    env = money_env(d)
    off = money_env(d, SKEL_MONEY="off")

    rc, out, err = q("--person", "甲乙", env=env)
    ls = lines_of(out)
    check("--person 甲乙（名册认出、没有人物页）：退出码 0，多一节「== 钱和账户」", rc == 0 and any(ln.startswith("== 钱和账户") for ln in ls), (rc, err, out[:300]))
    check("钱：从 本人→甲乙 的那笔，一行：编号｜日期时间｜我→甲乙｜转交 7,000 元｜已付｜为了｜关联", "M20261015-02｜2026-10-15 10:05｜我→甲乙｜转交 7,000 元｜已付｜为了：转给甲乙，请她用教育认证代买电脑（给丙丁用）｜关联 M20261015-01" in out, out)
    check("钱：别人之间的（丙丁→本人）、与他无关的不出", "M20261015-01｜" not in out and "M20261016-01｜" not in out and "M20261017-01｜" not in out)
    check("账户：他是使用者的 A004 出来，写明「使用 甲乙」、续期日；户主是别人的 A001/A002 不出", "A004｜订阅｜某订阅｜户主 我｜使用 甲乙（本人发给她用）｜出钱 戊己｜标识 （账号不记）｜状态：使用中｜续期 2026-11-08" in out and "A001｜" not in out and "A002｜" not in out, out)
    check("最后一行仍是「共 N 条，显示 M 条，截掉 K 条」；钱和账户的行编号开头，不会被当成账本行（日期开头）", re.fullmatch(r"共 \d+ 条，显示 \d+ 条，截掉 \d+ 条（--limit 20）", ls[-1]) is not None and not any(re.match(r"\d{4}-", x) and x.startswith("M2026") for x in data_lines(out)))
    rc2, out2, _e = q("--person", "甲乙", env=off)
    check("SKEL_MONEY=off：没有这一节；去掉这一节后其余部分和关掉时逐字一样", rc2 == 0 and "钱和账户" not in out2 and strip_money_block(out) == out2, (len(strip_money_block(out)), len(out2)))

    # --open
    rc, out, err = q("--person", "戊己", "--open", env=env)
    check("--person 戊己 --open：没办完的约定（M20261017-01，待付·约定、每月、把握中）和有续期日的账户（A004 出钱人）", "M20261017-01｜2026-10-17 12:00｜我→戊己｜付出 300 元（每月）｜待付·约定｜为了：戊己帮开账号的每月感谢｜把握中" in out and "A004｜" in out, out)
    rc, out, err = q("--person", "丙丁", "--open", env=env)
    check("--person 丙丁 --open：他的钱都已付、账户没有续期日 → 不出这一节，只说一句「已查，没有没办完的」", rc == 0 and "== 钱和账户" not in out and "说明：钱和账户两张表已查，没有「丙丁」没办完的行" in out, out)
    rc, out, err = q("--person", "丙丁", env=env)
    check("--person 丙丁（不加 --open）：两笔转交的 -01、他的电费户 A002（户主/出钱）都在", "M20261015-01｜" in out and "A002｜电费户｜国网电费户·旧居（房东的表）｜户主/出钱 丙丁｜标识 5101098765432｜状态：不归本人缴" in out, out)

    # --q
    rc, out, err = q("--q", "5432", "--days", "0", env=env)
    head = out.split("共 ")[0]
    check("--q 5432（户号尾号）：账户表里的 A002 出来——户主是丙丁、不归本人缴；钱表没有；A001 不出", "A002｜电费户｜国网电费户·旧居" in out and "A001｜" not in out and "钱（共" not in out and "户主/出钱 丙丁" in out, out)
    rc, out, err = q("--q", "5101234567890", env=env)
    check("--q 整个户号：钱 M20261016-01（购电）和账户 A001 都命中，户号原样不遮", "M20261016-01｜" in out and "A001｜电费户｜国网电费户·现住" in out and "5101234567890" in out, out)
    rc, out, err = q("--q", "7000", env=env)
    check("--q 7000（金额）：两笔 7000 的转交都命中（金额不是字符串字段也能搜）", "M20261015-01｜" in out and "M20261015-02｜" in out, out)
    rc, out, err = q("--q", "教育认证 丙丁", env=env)
    ms = [ln for ln in out.split("\n") if ln.startswith("M2026")]
    check("--q 多个词：-02 一行里就有两个词排前面；-01 只有「丙丁」、靠同一件事命中，标「命中：几个词在同一件事的不同行」",
          len(ms) == 2 and ms[0].startswith("M20261015-02") and "命中：" not in ms[0] and ms[1].startswith("M20261015-01") and "命中：几个词在同一件事的不同行" in ms[1], ms)
    rc, out, err = q("--q", "教育认证 电费", env=env)
    check("--q 多个词分在不同事件的行里：钱不命中", not [ln for ln in out.split("\n") if ln.startswith("M2026")], out)
    rc, out, err = q("--q", "查无此词xyz", env=env)
    check("--q 没有命中：不出这一节，说一句「已查，没有含「…」的行」", rc == 0 and "== 钱和账户" not in out and "说明：钱和账户两张表已查，没有含「查无此词xyz」的行" in out, out)
    rc, out, err = q("--person", "甲乙", "--q", "认证", env=env)
    check("--person + --q：先按人、再按词（甲乙 + 认证 → 只有 -02）", "M20261015-02｜" in out and "M20261015-01｜" not in out and "A004｜" not in out, out)

    # 整个库只给 --open
    rc, out, err = q("--open", env=env)
    check("只给 --open（整个库）：没办完的钱（M20261017-01）和有续期日的账户（A004）", "M20261017-01｜" in out and "A004｜" in out and "M20261015-01｜" not in out, out)
    rc, out, err = q(env=env)
    check("什么都不给（整个库、没有 --open）：不出这一节", "== 钱和账户" not in out and "钱和账户两张表已查" not in out)

    # 不适用的筛法
    for args in (("--person", "甲乙", "--kind", "待办"), ("--person", "甲乙", "--cat", "承诺"), ("--project", "内容项目", "--q", "报价")):
        rc, out, err = q(*args, env=env)
        check(f"{' '.join(args)}：不出这一节（账本行的筛法 / 项目查询）", rc == 0 and "钱和账户" not in out, out[:200])
    rc, out, err = q("--person", "吴洋", env=money_env(d, SKEL_REGISTRY="off"))
    check("没有名册（SKEL_REGISTRY=off）认不出人：不出这一节（不靠名字猜）", rc == 0 and "钱和账户" not in out, out[:200])

    # --on / --days / --limit
    rc, out, err = q("--person", "甲乙", "--on", "2026-10-15", env=env)
    check("--on 2026-10-15：只列那天的钱；账户不列", "M20261015-02｜" in out and "A004｜" not in out, out)
    rc, out, err = q("--person", "甲乙", "--on", "2026-10-16", env=env)
    check("--on 2026-10-16（那天他没有钱）：已查没有", "== 钱和账户" not in out and "说明：钱和账户两张表已查，没有「甲乙」的行" in out, out)
    rc, out, err = q("--person", "甲乙", "--days", "1", env=env)
    check("--days 1（今天 10-17，窗口从 10-16）：已办完的 10-15 那笔不列，说明里讲有 1 条更早的（--days 0 才列）；账户不受天数管", "M20261015-02｜" not in out and "钱表里还有 1 条更早的已办完的没列" in out and "A004｜" in out, out)
    rc, out, err = q("--person", "戊己", "--days", "1", env=env)
    check("--days 1：没办完的约定不受天数管，照列", "M20261017-01｜" in out, out)
    rc, out, err = q("--person", "甲乙", "--days", "1", "--intent", "history", env=env)
    check("--intent history：不限天数，10-15 那笔又出来", "M20261015-02｜" in out, out)
    rc, out, err = q("--person", "本人", "--limit", "2", env=env)
    ms = [ln for ln in out.split("\n") if ln.startswith("M2026")]
    as_ = [ln for ln in out.split("\n") if ln.startswith("A00")]
    check("--limit 2：钱和账户各自最多 2 行，说明里讲各还有多少没显示", len(ms) == 2 and len(as_) == 2 and "钱表还有 2 条没显示（--limit 0 全显示）" in out and "账户表还有 1 个没显示（--limit 0 全显示）" in out and "钱（共 4 条）" in out and "账户（共 3 个）" in out, out)
    rc, out, err = q("--person", "本人", "--limit", "0", env=env)
    check("--limit 0：全显示（本人 4 条钱、3 个账户：A001、A003、A004；A002 户主是丙丁）", len([ln for ln in out.split("\n") if ln.startswith("M2026")]) == 4 and [ln[:4] for ln in out.split("\n") if ln.startswith("A00")] == ["A001", "A003", "A004"] and "没显示" not in out)

    # --json
    rc, out, err = q("--person", "甲乙", "--json", env=env)
    try:
        j = json.loads(out)
    except ValueError:
        j = {}
    check("--json：多 money、accounts 两个列表和 money_total、accounts_total、money_notes；每条有 id、line 和主要字段，没有证据",
          rc == 0 and [x["id"] for x in j.get("money", [])] == ["M20261015-02"] and [x["id"] for x in j.get("accounts", [])] == ["A004"] and j.get("money_total") == 1 and j.get("accounts_total") == 1
          and j["money"][0]["line"].startswith("M20261015-02｜") and j["money"][0]["amount"] == 7000.0 and j["accounts"][0]["roles"] == ["使用"] and "evidence" not in j["money"][0] and j.get("money_notes") == [], str(list(j)))
    rc, out, err = q("--person", "甲乙", "--json", env=off)
    try:
        j2 = json.loads(out)
    except ValueError:
        j2 = {}
    check("--json 关掉时：没有 money / accounts / money_total / accounts_total / money_notes 这几个键", rc == 0 and not any(k in j2 for k in ("money", "accounts", "money_total", "accounts_total", "money_notes")) and "rows" in j2, list(j2))
    for k in ("elapsed_ms", "money", "accounts", "money_total", "accounts_total", "money_notes"):
        j.pop(k, None)
        j2.pop(k, None)
    check("--json：去掉新键后和关掉时逐字一样", j == j2)
    rc, out, err = q("--q", "查无此词xyz", "--json", env=env)
    j3 = json.loads(out)
    check("--json 查过没有：money、accounts 是空列表，money_notes 说已查", j3.get("money") == [] and j3.get("accounts") == [] and any("已查" in n for n in j3.get("money_notes", [])), j3.get("money_notes"))

    # 表缺失 / 坏了：逐字一样
    broken = os.path.join(TMP, "moneydata-broken")
    os.makedirs(broken, exist_ok=True)
    with open(os.path.join(broken, "money.jsonl"), "w", encoding="utf-8") as f:
        f.write("{坏的\n[1]\n\x00\n")
    with open(os.path.join(broken, "accounts.jsonl"), "wb") as f:
        f.write(b"\xff\xfe")
    cases = [("--person", "甲乙"), ("--person", "戊己", "--open"), ("--q", "5432"), ("--open",), ("--person", "甲乙", "--json")]
    for args in cases:
        _rc, base_out, _e = q(*args, env=off)
        base_out = re.sub(r'"elapsed_ms": \d+', "", base_out)
        for label, e2 in (("表目录不存在", money_env(d, SKEL_MONEY_DIR=os.path.join(TMP, "没有这个目录"))), ("表文件是坏的", money_env(d, SKEL_MONEY_DIR=broken))):
            _rc2, o2, _e2 = q(*args, env=e2)
            o2 = re.sub(r'"elapsed_ms": \d+', "", o2)
            check(f"{label}：{' '.join(args)} 的输出和 SKEL_MONEY=off 逐字一样", _rc2 == _rc and o2 == base_out, (len(o2), len(base_out)))
    # 默认位置：临时知识库的 data/ 下没有表 → 和关掉一样（别的测试都是这样跑的）
    rc, out, err = q("--person", "吴洋")
    rc2, out2, err2 = q("--person", "吴洋", env={"SKEL_MONEY": "off"})
    check("没有 data/ 表（默认位置）：和 SKEL_MONEY=off 逐字一样，也不吐栈", rc == rc2 and out == out2 and "Traceback" not in err, err[-200:])

    # 显示前再遮一遍：表里万一有卡号全号、身份证号，不原样出；手机号原样（本人 2026-10-21）
    leak = os.path.join(TMP, "moneydata-leak")
    mrows = TM.money_rows()
    phone, card = "138" + "1234" + "5678", "".join(["6222", "0212", "3456", "7890", "123"])        # 不把完整号码写成字面量
    mrows[2]["for"] = f"充话费，号码 {phone}，卡 {card}，户号 5101234567890"
    TM.write_set(leak, mrows, TM.account_rows())
    rc, out, err = q("--person", "本人", "--limit", "0", env=money_env(leak))
    check("表里万一有卡号全号：显示前遮成 前3位****后4位；手机号和 510 开头的 13 位户号放行", phone in out and "138****5678" not in out and card not in out and "622****0123" in out and "5101234567890" in out, [x for x in out.split("\n") if "M20261016-01" in x])
    check("只读：两张表和名册跑完字节、修改时间都没变", fingerprint() == before)
    os.makedirs(os.path.join(TMP, "unused"), exist_ok=True)


# ---------------------------------------------------------------- 待办账本（第 8 步后半，2026-10-20）
def todos_items():
    def it(iid, text, who="本人", status="open", since=None, **kw):
        since = since or f"{iid[1:5]}-{iid[5:7]}-{iid[7:9]}"
        d = {"id": iid, "text": text, "who": who, "since": since, "status": status, "thread": "测试", "last_reported": "", "last_checked": "",
             "history": [{"day": since, "mode": "night", "change": "new", "note": "新建", "status": status}]}
        d.update(kw)
        return d
    return [it("L20261016-02", "答应吴洋把报价模板发给他", remind_on="2026-10-19"),
            it("L20261017-20", "约 10-26 告诉吴洋升 20x 和补差价金额", thread="账号转售", remind_on="2026-10-26",
               history=[{"day": "2026-10-17", "mode": "learn", "change": "new", "note": "本人交代", "status": "open"}]),
            it("L20261003-21", "把订阅 key 发给吴洋", status="done", closed="2026-10-03"),
            it("L20260802-22", "八月的旧事：问吴洋合作分成", status="dropped", closed="2026-08-02"),
            it("L20261016-23", "问陈明账号成本和报价", who="陈明", status="waiting"),
            it("L20261017-24", "替本人微信跟进老刘", who="AI", owner="AI", action={"kind": "微信跟进", "to": "老刘", "message": "老刘您好"})]


def strip_todos_block(out):
    """去掉「待办账本」那一节（空行 + 标题 + L 编号的行）和「说明：待办账本…」，剩下的应该和关掉这一节时逐字一样。"""
    ls = out.split("\n")
    i = next((k for k, ln in enumerate(ls) if ln.startswith("== 待办账本")), None)
    if i is not None:
        j = i + 1
        while j < len(ls) and re.match(r"L\d{8}-\d+｜", ls[j]):
            j += 1
        ls = ls[:i - 1] + ls[j:]
    return "\n".join(ln for ln in ls if not ln.startswith("说明：待办账本"))


def test_todos_section():
    import hashlib
    from skel import todos as T
    d = os.path.join(TMP, "todosdata")
    os.makedirs(d, exist_ok=True)
    tp = os.path.join(d, "todos.jsonl")
    T.write_ledger(tp, {"version": 1, "items": todos_items(), "updated": "2026-10-17T09:00:00"}, writer="test", reg=None)
    broken = os.path.join(d, "broken.jsonl")
    with open(broken, "wb") as f:
        f.write(b"{\xff bad\n[1]\n")
    fingerprint = lambda: (os.stat(tp).st_size, os.stat(tp).st_mtime_ns, hashlib.md5(open(tp, "rb").read()).hexdigest())
    before = fingerprint()
    on = {"SKEL_TODOS_FILE": tp}
    ids_of = lambda out: [ln.split("｜")[0] for ln in out.split("\n") if re.match(r"L\d{8}-\d+｜", ln)]

    rc, out, err = q("--person", "吴洋", env=on)
    check("--person 吴洋（没有名册，只按名字搜）：多一节「== 待办账本」，正文里提到吴洋的条目都在（含 who 是「本人」、没放到本人面前过的 L20261017-20）；陈明的、AI 代办老刘的不在",
          rc == 0 and "== 待办账本（data/todos/todos.jsonl，账本更新于 2026-10-17T09:00:00；共 3 条）==" in out and set(ids_of(out)) == {"L20261016-02", "L20261017-20", "L20261003-21"}, (rc, ids_of(out), err[-200:]))
    check("……没办完的在前、办完的在后；10-03 办完的在 30 天窗口里，八月的不在，说明里讲有 1 条更早的", ids_of(out)[-1] == "L20261003-21" and "待办账本里还有 1 条更早办完 / 不用做了的没列" in out, ids_of(out))
    check("……wiki 里已经有同编号行（L20261016-02 在吴洋页的账本里）的，行尾提一句；没有的不提", any(ln.startswith("L20261016-02｜") and ln.endswith("（同编号的行也在上面）") for ln in out.split("\n")) and not any(ln.startswith("L20261017-20｜") and "同编号" in ln for ln in out.split("\n")), [ln for ln in out.split("\n") if ln.startswith("L2026")])
    check("……最后一行仍是「共 N 条，显示 M 条，截掉 K 条」；L 编号的行不会被当成账本行（日期开头）", re.fullmatch(r"共 \d+ 条，显示 \d+ 条，截掉 \d+ 条（--limit 20）", lines_of(out)[-1]) is not None)
    rc, out, err = q("--person", "吴洋", "--open", env=on)
    check("--person 吴洋 --open：只列没办完的（办完的、不用做了的不列）", set(ids_of(out)) == {"L20261016-02", "L20261017-20"}, ids_of(out))
    rc, out, err = q("--person", "吴洋", "--days", "0", env=on)
    check("--days 0：八月的 L20260802-22 也列（排最后），没有「更早」的说明", ids_of(out)[-1] == "L20260802-22" and len(ids_of(out)) == 4 and "更早办完" not in out, ids_of(out))
    rc, out, err = q("--person", "陈明", env=on)
    check("--person 陈明：who 是陈明的 L20261016-23（在等）", ids_of(out) == ["L20261016-23"] and "L20261016-23｜在等｜" in out, ids_of(out))
    rc, out, err = q("--q", "报价", env=on)
    check("--q 报价：吴洋的、陈明的两条", set(ids_of(out)) == {"L20261016-02", "L20261016-23"}, ids_of(out))
    rc, out, err = q("--open", env=on)
    check("只给 --open（整个库）：4 条没办完的（办完的不列）", len(ids_of(out)) == 4 and "L20261003-21" not in ids_of(out), ids_of(out))
    rc, out, err = q("--person", "吴洋", disk=False, env=on)
    check("外接盘不在：照样出这一节", rc == 0 and len(ids_of(out)) == 3 and "外接盘没插" in out, (rc, ids_of(out)))
    rc, out, err = q("--person", "吴洋", "--json", env=on)
    j = json.loads(out)
    check("--json：多 todos、todos_total、todos_notes", j.get("todos_total") == 3 and [x["id"] for x in j["todos"]] == ids_of(q("--person", "吴洋", env=on)[1]) and j["todos"][0]["line"].startswith(j["todos"][0]["id"] + "｜") and len(j.get("todos_notes", [])) == 1, list(j))
    check("……L20261016-02 的 in_rows 为真（wiki 里也有）", [x for x in j["todos"] if x["id"] == "L20261016-02"][0]["in_rows"] is True)

    # 关掉 / 缺 / 坏了：逐字一样；有这一节时去掉它和关掉逐字一样（20 组参数，含 --json、认不出人的退出码 3）
    cases = [("--person", "吴洋"), ("--person", "吴洋", "--open"), ("--person", "吴洋", "--json"), ("--person", "陈明", "--days", "0"), ("--person", "老刘"), ("--project", "内容作战"),
             ("--project", "内容作战", "--open"), ("--q", "报价"), ("--q", "报价", "--days", "0", "--json"), ("--q", "三角洲 APK", "--days", "0"), ("--open",), ("--open", "--json"),
             ("--on", "2026-10-16"), ("--kind", "待办"), ("--kind", "决定", "--person", "吴洋"), ("--cat", "承诺"), ("--person", "吴洋", "--intent", "history"),
             ("--person", "吴洋", "--limit", "3"), ("--person", "吴洋", "--source", "pr"), ("--q", "钓鱼词", "--wide"), ("--person", "没有这个人xyz")]
    n_sec = 0
    norm = lambda o: re.sub(r'\n?\s*"elapsed_ms": \d+,?', "", o)
    for args in cases:
        rc0, off, _e = q(*args, env={"SKEL_TODOS": "off"})
        for label, e2 in (("正本不存在", {"SKEL_TODOS_FILE": os.path.join(d, "没有.jsonl")}), ("正本是坏的", {"SKEL_TODOS_FILE": broken}), ("默认位置没有 data/todos", {})):
            rc1, o1, _e1 = q(*args, env=e2)
            check(f"{label}：{' '.join(args)} 和 SKEL_TODOS=off 逐字一样", rc1 == rc0 and norm(o1) == norm(off), (rc1, rc0, len(o1), len(off)))
        rc2, o2, _e2 = q(*args, env=on)
        if "--json" in args:
            a, b = json.loads(o2) if o2.strip().startswith("{") else {}, json.loads(off) if off.strip().startswith("{") else {}
            sec = "todos" in a
            for k in ("elapsed_ms", "todos", "todos_total", "todos_notes"):
                a.pop(k, None)
                b.pop(k, None)
            same = rc2 == rc0 and a == b
        else:
            same = rc2 == rc0 and strip_todos_block(o2) == off
            sec = "== 待办账本" in o2 or "说明：待办账本" in o2
        n_sec += 1 if sec else 0
        check(f"有正本：{' '.join(args)} 去掉待办账本一节后和 SKEL_TODOS=off 逐字一样", same, (rc2, rc0))
    check(f"……{len(cases)} 组参数里有 {n_sec} 组真的出了这一节（不是空比较）", n_sec >= 8, n_sec)
    check("只读：正本跑完字节、修改时间都没变", fingerprint() == before)


def test_timing_and_readonly(before):
    slow = [(a, t) for a, t in TIMES if t >= 3.0]
    check(f"所有查询（{len(TIMES)} 次）每次都 < 3 秒", not slow, f"最慢 {max(t for _, t in TIMES):.2f}s：{max(TIMES, key=lambda x: x[1])[0]}")
    after = snapshot()
    check("只读：query.py 跑完临时目录里一个文件都没多、没少、没改", before == after, [p for p in set(before) | set(after) if before.get(p) != after.get(p)][:5])
    check("当前目录里没有多出文件", os.listdir(CWD) == [])


if __name__ == "__main__":
    build()
    before = snapshot()
    for fn in (test_units, test_person, test_person_alias_and_names, test_project_and_q, test_filters, test_dedup_history_unwritten, test_multiword_q, test_wider_sources,
               test_legacy_ledgers, test_person_resolution, test_new_units, test_json_disk_timing_readonly, test_money_section, test_todos_section):
        print(f"\n== {fn.__name__}")
        if fn is test_dedup_history_unwritten:
            before = None      # 这一项里会往临时目录加几块假盘；只读核对放到 test_readonly 的快照里做
        fn()
    # 只读核对：用一份新快照，再把所有查询重跑一遍对比（上面造假盘的写入不算 query.py 写的）
    print("\n== test_timing_and_readonly")
    snap1 = snapshot()
    for args in (("--person", "吴洋"), ("--person", "陈明", "--intent", "history", "--days", "0"), ("--project", "内容项目"), ("--q", "报价"), ("--open",)):
        q(*args)
        q(*args, disk=False)
    test_timing_and_readonly(snap1)
    shutil.rmtree(TMP, ignore_errors=True)
    print("\n失败 %d 项" % check.failed if check.failed else "\n全部通过")
    sys.exit(1 if check.failed else 0)
