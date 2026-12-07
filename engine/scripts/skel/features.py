"""features：骨架新功能的开关（2026-10-15 加）。文件 skel/features.json：{"edit": false, "learn": false, "judge": false, "agent_todo": false}。

- edit：综合判断一步（prompts/edit.md）+ 新格式发布（飞书、知识库日页、网页竖向时间图）+ 待办账本。false = 不跑 edit、按旧格式发。
- learn：学反馈一步（prompts/learn.md）。false = 不跑。
- judge（2026-10-19 加）：compose 和 edit 之间多一轮「研判」（sonnet，prompts/judge.md，skel/judge.py）：每条待办和挂着的事先说清现在到哪了，已了结的写结论，还剩的给建议和判断；
  edit 只拿精简结果。要和 edit 一起开才有用（单独开 judge 不开 edit，研判不跑）；false = 提示词、材料、产出、飞书和没有这个功能时逐字一样。
  它不进 load() 的返回（load() 只有 edit、learn 两个键），也不算进 any_on()：常识和规矩只看 edit、learn；读它用 on("judge") 或 judge_on()（要 edit 也开着）。
- agent_todo（2026-10-20 加）：AI 替本人把待办办掉（skel/agent_todo.py）。研判多定一个 owner（本人 / AI / 对方 / 无），ai_action 扩成查资料、起草、准备、提醒、发消息几类；
  不对外的由负责这一轮的会话起子智能体办，对外的本人点同意才发。要和 judge、edit 一起开才有用（研判是它的源头），读它用 agent_todo_on()；
  false（或文件里没有这个键）= 研判提示词、材料、产出、飞书、网页和没有这个功能时逐字一样。同样不进 load() 的返回，也不算进 any_on()。
- selfcheck（2026-10-20 加）：compose 之后、judge 和 edit 之前多一步「问之前先查」（sonnet，带只读工具，prompts/selfcheck.md，skel/selfcheck.py）：
  成稿里所有「要问本人的问题」和「要本人回答或选择的待办」，先去原料、知识库、待办账本、本人以前的回答里逐条查；查到的（found）和推得出的（inferred）不再作为问题，
  把结论或推断交给 judge 和 edit 写进条目，只有查不到又影响钱、承诺、账号、凭证或接下来要做的事的（ask）才保留为问题，并补上时刻、原话、当时在做什么、AI 的最佳猜测。
  结果给 edit 用，所以要和 edit 一起开才跑（单独开 selfcheck 不开 edit，自查不跑）；false（或文件里没有这个键）= 提示词、材料、产出、飞书和没有这个功能时逐字一样。
  同样不进 load() 的返回，也不算进 any_on()；读它用 selfcheck_on()。出错或超时只记日志，往下照旧（等于没开）。
- reconcile（2026-10-20 加）：发布前对账（skel/reconcile.py，publish.py 在读进综合判断后调用）：这一轮要推给本人的待办和问题，和整理材料截止之后新出现的证据
  （answers.jsonl 里本人的回复、本人对电脑 AI 说的话、他自己发的微信、待办账本现在的状态、别的会话的结果、事件单）对一遍，haiku 逐条判「已办 / 已回答 / 不用做了 / 仍要本人」；
  判了的不再放进「要你做的」「要你确认」，飞书多一小节「已对上账」，网页折叠并注明依据，账本同步（已办 → done，不用做了 → dropped；钱、承诺类只记备注）。
  结果给 publish 用，所以要和 edit 一起开才跑（单独开 reconcile 不开 edit，对账不跑）；false（或文件里没有这个键）= 提示词、材料、产出、飞书、网页、日页、账本和没有这个功能时逐字一样。
  同样不进 load() 的返回，也不算进 any_on()；读它用 reconcile_on()。出错只记日志、原样发布。
- auto_person（2026-10-20 加，第 6 步）：写回（skel/writeback.py）报告里「没对上的人」自动补齐：名册（data/people/registry.jsonl）里有他、缺人物主页的，建最简主页并回填名册的 wiki_main；
  名册里也没有的，新增名册条目（status 待确认、来源写清）并建最简主页。不依赖 edit 等别的开关，但要有名册文件才动（没有名册 = 不动，只在报告里说一句）；
  --dry-run 时只在报告里写「将会做什么」，不写名册、不建页。false（或文件里没有这个键）= 写回的报告、wiki、名册和没有这个功能时逐字一样。
  同样不进 load() 的返回，也不算进 any_on()；读它用 auto_person_on()。
- money_write（2026-10-20 加，第 8 步）：夜里整天那次整理在写回之后，把当天的银行、国网、运营商短信和微信转账消息解析成候选行，去重、校验后追加写进钱表 data/money/money.jsonl（skel/sms_money.py）。
  不依赖 edit 等别的开关；只在 night 且不是 --dry-run 时跑；中午那次不写。缺省关（新用户用不着）：要用先配知识库（paths.vault，钱表账户表在 <知识库>/data/money 和 data/accounts）并建好账户表，再把这一项改成 true。
  false（或文件里没有这个键）= 不跑、不读原料、不写表，和没有这个功能时逐字一样。
  同样不进 load() 的返回，也不算进 any_on()；读它用 money_write_on()。
- money_llm（2026-10-20 加，第 8 步）：钱表自动写里「用途」再让 haiku 补一遍（只补 for 和 event，必须带出处原话，没有出处就不写；金额、方向、对方模型改不了）。要和 money_write 一起开才有用；
  false = 用途只靠脚本线索（账户表、转账备注、当天整理），找不到写「不详」、把握写「低」。读它用 money_llm_on()。
- person_facts（2026-10-22 加）：写回（skel/writeback.py）多写两样：① 别人的近况——每天整理里出现的、关于别人的工作收入、身份关系、健康、搬家行程、重要经历、诉求态度、答应的事、联系方式，
  让模型一次挑出来（prompts/writeback_facts.md，llm_config.json 的 writeback_facts 一步，每天 1 次；材料 = 综合 + 微信逐人摘要 + 微信原始消息 + 录音转写），代码先在原话里核 quote，只在摘要里有的标「据整理摘要」，写进那个人的人物页事件账本块（行编号 F<YYYYMMDD>-<序号>，状态列「近况」），
  「现在」块多一段「近况」（最近 30 天最多 3 条）；② 日页「## 人」标题下面一个 <!-- personal-record:people-links --> 块，一行链到这天出现的人物页。
  不依赖 edit 等别的开关；--dry-run 照常只算不写。false（或文件里没有这个键）= 写回的页面、state、报告和没有这个功能时逐字节一样。
  同样不进 load() 的返回，也不算进 any_on()；读它用 person_facts_on()。Daily Pilot 的 features.json 缺省关（新用户用不着：要先开 features.writeback、配好知识库和人物页，再改成 true）。
- person_profile（2026-10-22 加）：写回（skel/writeback.py）给人物页多写一块「档案」<!-- personal-record:profile:start/end -->，紧接在「现在」块后面（页上没有「现在」块就放在「现在」块本来的位置）：
  把正本表里关于这个人的固定信息摆在页上，别的会话打开人物页不用另查——名册（编号、名字、别名≤5、和本人的关系）、钱（和本人之间近 90 天的往来，每笔一行，最多 8 行）、账户（归他、他使用、他出钱的）。
  对象 = 已经有我们写回块的人物页 + 名册里有、钱表或账户表里有他的行的人（页要已经存在，不新建）。没有数据的项不写，整块没有内容就不加块（已有的块会被删掉）。
  不依赖 edit 等别的开关，也不依赖 person_facts；--dry-run 照常只算不写。false（或文件里没有这个键）= 写回的页面、state、报告和没有这个功能时逐字节一样（页上已有的档案块不动，也不删）。
  同样不进 load() 的返回，也不算进 any_on()；读它用 person_profile_on()。Daily Pilot 的 features.json 缺省关（要先有名册、钱表、账户表和人物页，再改成 true）。
- ledger_dream（2026-11-12 加）：夜里核对账本（skel/ledger_dream.py，prompts/ledger_dream.md）：夜里那轮发布、写回之后，账本里还挂着的事（含交给 AI 办的、提醒日没到的，这两类平时研判、综合判断、学反馈都看不见）
  对一遍建账之后的记录（本人对电脑 AI 说的话、AI 回复、微信、网页和飞书回复、之后几天整理定下的事、知识库做梦摘出的本人原话），按亲口说的话关掉已办、不用办的，记进展；
  关掉的写进下一次飞书「账本核对」一节（这一节只在新格式发布里有，也就是 edit 开着时）。核对本身不依赖 edit 等别的开关；只在 night 且不是 --dry-run 时跑。false（或文件里没有这个键）= 不跑、不读、不改账本、飞书和没有这个功能时逐字一样。
  同样不进 load() 的返回，也不算进 any_on()；读它用 ledger_dream_on() 或 on("ledger_dream")。Daily Pilot 的 features.json 缺省关。
- quick（2026-11-12 加）：白天快报（skel/quick.py，prompts/quick.md，定时任务 quick，时刻在配置 schedule.quick.times）：白天每隔一两个小时看刚过去这一段的录音、
  电脑会话、微信、网页回复，有新定下的事、新待办、账本里办掉的，就当场记账本、推一条短消息；没有新东西不推。false（或文件里没有这个键）= 定时叫起来也直接退出，什么都不读不改。
  同样不进 load() 的返回，也不算进 any_on()；读它用 quick_on() 或 on("quick")。Daily Pilot 的 features.json 缺省关，schedule.quick.times 缺省空（不排这个定时任务）。
- close_review（2026-12-06 加）：待办自动关账（skel/close_review.py）。研判、事项归并、夜里核对判了「已了结 / 该关」却被「涉及钱、承诺、账号」或「靠会话记录判的」压成继续挂的，不再只是挂着：
  记成待确认关账（账本条目的 close_proposal），推送里多一节「我看已经办完了」（飞书、日页、网页），一行一条写依据；普通事连续两晚（night 那一轮）都在这一节、本人没说「还没」就自动关
  （条目历史写「自动关了（两轮没说还没）：依据」，网页上点「撤销」能改回来）；钱、对外承诺、账号类永远不自动关，等本人回「都对」或「N 还没」（learn 的确定性前置解析，不调模型）。
  同时研判看全部挂着的事（提醒日没到的、交给 AI 办的也看，只判办完了没有）。要和 judge、edit 一起开才有用，读它用 close_review_on()；
  false（或文件里没有这个键）= 研判、事项归并、夜里核对、推送、网页和没有这个功能时逐字一样。同样不进 load() 的返回，也不算进 any_on()。（OWNER_RE 收窄、研判「营销短信」只用在短信来源、夜里核对去掉 45 条上限、「要你做」里不放等对方的，这几处不看这个开关。）
- 常识（profile.json 的 priors）和规矩（rules_learned.md）只在 edit 或 learn 开着时才喂给提示词，两个都关时提示词和旧版一字不差（块缓存也不失效）。

临时打开：命令行 --features edit,learn,judge,agent_todo,selfcheck,reconcile,auto_person,money_write,money_llm,person_facts,person_profile,ledger_dream,quick,close_review（understand.py、publish.py、learn.py、run_understand.py、writeback.py 都认），写进环境变量 SKEL_FEATURES，
子进程继承。命令行给的只会把对应开关打开，不会改文件；文件由本人验收后再改。
"""
import json
import os

PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "features.json")
NAMES = ("edit", "learn")
EXTRA = ("judge", "agent_todo", "selfcheck", "reconcile", "auto_person", "money_write", "money_llm", "person_facts", "person_profile", "ledger_dream", "quick", "matter_link", "close_review")  # 不进 load()；matter_link 缺省关闭，和 judge/edit 一起跑。
ENV = "SKEL_FEATURES"


def _file():
    """features.json 的内容，再盖上配置里的 skel_features（和仓库缺省不一样的开关放配置，不改这个文件；测试在新机器条件下配置是空的）。"""
    try:
        f = json.load(open(PATH, encoding="utf-8"))
    except (OSError, ValueError):
        f = {}
    try:
        import prconfig
        ov = prconfig.get("skel_features", {})
        if isinstance(ov, dict):
            f = {**f, **{k: v for k, v in ov.items() if not str(k).startswith("_")}}
    except Exception:  # noqa: BLE001  配置读不出来就只用文件，不因为开关挂掉整理
        pass
    return f


def load():
    f = _file()
    out = {n: bool(f.get(n)) for n in NAMES}
    for n in (os.environ.get(ENV) or "").replace(" ", "").split(","):
        if n in out:
            out[n] = True
    return out


def _flag(name):
    f = _file()
    return bool(f.get(name)) or name in (os.environ.get(ENV) or "").replace(" ", "").split(",")


def set_cli(spec):
    """--features 的值（逗号分隔）→ 环境变量（子进程继承）。认不出的名字报错，免得拼错了以为打开了。"""
    if not spec:
        return
    names = [x for x in spec.replace(" ", "").split(",") if x]
    bad = [x for x in names if x not in NAMES + EXTRA]
    if bad:
        raise SystemExit(f"--features 不认识 {bad}，可用：{','.join(NAMES + EXTRA)}")
    old = [x for x in (os.environ.get(ENV) or "").split(",") if x]
    os.environ[ENV] = ",".join(dict.fromkeys(old + names))


def on(name):
    return _flag(name) if name in EXTRA else load()[name]


def any_on():
    return any(load().values())


def judge_on():
    """研判要 edit 一起开才跑（研判的结果是给 edit 用的）。"""
    return _flag("judge") and load()["edit"]


def matter_link_on():
    return _flag("matter_link") and judge_on()


def close_review_on():
    """待办自动关账（close_review）要研判（judge，它又要 edit）一起开才跑：信号是研判、事项归并给的，推送在新格式发布里。"""
    return _flag("close_review") and judge_on()


def agent_todo_on():
    """AI 代办（agent_todo）要研判（judge，它又要 edit）一起开才跑：owner 和 ai_action 都是研判给的。"""
    return _flag("agent_todo") and judge_on()


def selfcheck_on():
    """自查（selfcheck）要 edit 一起开才跑（自查的结果是给 edit 用的；judge 开不开都行，开着时 judge 也读它）。"""
    return _flag("selfcheck") and load()["edit"]


def reconcile_on():
    """发布前对账（reconcile）要 edit 一起开才跑（对账改的是综合判断的结果，发布才用得上）。"""
    return _flag("reconcile") and load()["edit"]


def auto_person_on():
    """人物名册自动补齐（writeback 的 auto_person）：不依赖 edit 等别的开关。"""
    return _flag("auto_person")


def money_write_on():
    """钱表自动写（sms_money --write）：不依赖 edit 等别的开关。"""
    return _flag("money_write")


def money_llm_on():
    """钱表自动写里让 haiku 补用途：要 money_write 一起开才有用。"""
    return _flag("money_write") and _flag("money_llm")


def person_facts_on():
    """写回的「人物近况」和日页人物链接（person_facts）：不依赖 edit 等别的开关；默认关（features.json 没有这个键 = 关）。"""
    return _flag("person_facts")


def person_profile_on():
    """人物页「档案」块（person_profile）：不依赖 edit 等别的开关；默认关（features.json 没有这个键 = 关）。"""
    return _flag("person_profile")


def ledger_dream_on():
    """夜里核对账本（ledger_dream）：不依赖 edit 等别的开关；默认关（features.json 没有这个键 = 关）。"""
    return _flag("ledger_dream")


def quick_on():
    """白天快报（quick）：不依赖 edit 等别的开关；默认关（features.json 没有这个键 = 关）。"""
    return _flag("quick")
