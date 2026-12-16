# skel：个人记录理解骨架（总分总）

原则和目的见仓库根的 docs/ 和 docs/dev/设计.md。本文件只记引擎的实现。MiniMax 只做转文字；下面所有「AI」步骤都是后台 `claude -p`。

## 一次运行

```
understand.py <日期> [--cutoff HH:MM] [--mode noon|night]
  前置：capture_pull + audio_proc（现有脚本，不改）
  0 material   脚本  骨架概览 + 语音段索引 + 其他线材料
  0b photos    脚本+AI  眼镜照片：脚本清理（太黑太亮太糊单调的扔、几乎一样的合并）→ haiku 看图 → 合成场景；画面写进骨架、其他线材料，块材料按时间穿插（见下面「画面」）
  1 plan       AI    定方向和分块（sonnet；10-18 到 10-19 用过 opus，10-20 本人定 opus 只留给 edit）：全天大致情况、看点（focus：要找的事、依据、大约几点；看了骨架、账本里挂着的事、前几天的结论）、
                     按意思把语音段并成块，每块 2 到 4 句导读（在干嘛、可能是谁、要留意什么、容易错在哪）
  2a block     AI×N  每块一个（并行），按线内摘要规范写笔记；提示词带看点，时段落在这块的标出来
  2b other     AI    其他线（定位、出行、步数、通知、短信通话、应用），和 block 同时跑（不等 plan、block）
  2c lines     读    微信/电脑/眼镜各线交来的线内摘要（<个人记录>/<线名>/摘要/日期.md）
  3 cross      AI    串联和对人：直接读各块笔记、其他线笔记、各线摘要；跨块和跨线的联系、同一个人、全天候选总表、要回原文核对的点；照看点逐条找
                     （10-17 以前中间还有一步 rec_link「录音串联」：它和 cross 的对人、合并总表是同一件事做两遍，还多一层转述，并进了 cross）
  4 verify     AI    回原文核对（每条决定、待办、对人判断）和查漏（重点人物、高密度段、摘要说没事但活动多的段）
  5 compose    AI    收口成稿 JSON：decisions → todos → story/core/hours/links → questions → people
  5b judge     AI    （开关 judge，默认关）研判：每条待办、账本里挂着的事，先说清现在到哪了，已了结的写结论，还剩的给建议和判断（sonnet，读人物页、项目页、近 7 天微信原文；见下面「研判」）
  6 check      脚本  原话在原文里能不能找到；写回 events/日期.json、网页、（凌晨）知识库日页和飞书
```

## 工作目录

`<数据目录>/个人记录/时间线/理解/<日期>/`

| 文件 | 谁写 | 内容 |
|---|---|---|
| `00_骨架.md` | material | 全天概览（给 plan 和后面各步读）；有画面时多一节「画面」 |
| `00_画面.json`、`00_画面.md`、`00_画面清理.json`、`photos/`、`cache/photo_*`、`cache/pfeat_*` | photos | 眼镜照片的看图结果、逐场景文字、每张的去留和原因、发给模型的缩小图、看图缓存、清理特征缓存（见下面「画面」） |
| `00_segments.json` | material | 语音段索引（每段的时间、地点、人声构成、前台应用、亮屏、后台播放迹象、预览句） |
| `01_plan.json` | plan | 块划分和导读 |
| `blocks/<块>.material.md` | material（按 plan 渲染） | 块内逐句文字稿，穿插同时段的手机、位置、通话变化 |
| `blocks/<块>.note.md` | block | 线内摘要规范的笔记 |
| `02_其他线.material.md` / `02_其他线.note.md` | material / other | |
| `03_跨线.md` | cross | |
| `04_核对.md` | verify | |
| `05_成稿.json` | compose | 字段沿用时间线 narrative（decisions、todos、story、core、hours、links），另加 questions、people |
| `05b_综合.json`、`05b_综合.md` | edit | 综合判断：headline、threads、decisions/todos（show、fold_reason）、questions、ledger、people、misc、`_meta`（成稿哈希、核对出的问题、修补记录、候选对应）；`05b_综合.fail.json` = edit 失败 |
| `05a_研判.json`、`05a_研判.md`、`judge/<n>.material.md` | judge | 研判结果（每条待办、账本事项的阶段、结论、建议、判断、去留）和每包材料；`05a_研判.fail.json` = judge 失败（edit 照没有研判走） |
| `05a_事项归并.json` | judge 的归并预处理 | 仅开 `matter_link` 时生成。存经过核对的关联、证据引用和各来源覆盖，不存原话副本 |
| `05_degraded.json` | understand.py（开头、发布前、结尾各写一次） | 失败处理的结果：`missing_blocks`（`[{"start":"HH:MM","end":"HH:MM","why":"…"}]`）、`block_failed`、`steps`（降级的步骤和原因）、`problems`（写给本人看的完整句子）、`stop`（停下时的步骤和原因，没停是 null）；skel/publish.py 和 run_understand.py 读它 |
| `06_check.json` | check | 原话核对结果；开着 edit 时多一个 `edit` 键（综合核对），发布退回旧格式时多一个 `edit_fallback` 键 |
| `runs.jsonl` | understand.py | 每步耗时、模型、token、成败 |

## 中午和凌晨

- 中午：日期=今天，cutoff=13:00，只理解到 cutoff。
- 凌晨：日期=昨天，全天。上午的块直接沿用中午已经切好、写好的块和笔记（2026-10-17 起，见下面「切块规则和夜里沿用中午的块」），只切中午之后的语音；串联、核对、成稿重做一整天。

## 切块规则和夜里沿用中午的块（2026-10-17 改，skel/chunk.py、prompts/plan.md、understand.py 的 step_plan / step_block）

### 怎么切（plan 步骤）

- **按事件链切，不按钟点切。** 一通电话、一次停留里的一段连续对话（一个语音段，块大小 ≤ 13000）、一次行程（两次 ≥ 40 分钟的长停留之间的路上和中途短停留连起来，比如 离开公司→路上打电话→到店配眼镜→开车去聚会）整条放进同一块，不从中间切开。
  事件链总量超过 18000 的不强制（只能切）；截止时刻前 15 分钟内还没结束的停留当作长停留（截止后怎么样不知道）。
- **块大小 W = 字数 + 句数 × 10**（块材料约 1.39 × 字数 + 16 × 句数 + 1.6k 字）。W ≤ 13000 为目标，> 18000 脚本强制切开，< 3000 并进相邻块（几十字的短电话、只有外放的零碎段）。
  依据（10-15、10-16 两天 24 个块的真实笔记，统计脚本 scratch/chunking-20261017/tools/block_stats.py）：笔记长度几乎不随材料增长（模型每次最多写 4 到 6 千字），块越大笔记越薄——
  W ≤ 1.2 万的块笔记中位 3.2k 字、每万 W 约 29 个时刻引用；1.2 到 1.8 万 4.3k 字、26 个；> 1.8 万 4.8k 字、20 个（最薄的 2.6 万的块每万 W 只有 11 个）。
- **脚本做的那一半（skel/chunk.py，不调模型）：**
  1. 骨架里多两节：「事件链」（material.sec_chains）和「可切点」（material.sec_cuts）；语音段表多一列「块大小」。可切点 = 句间空隙 ≥ 4 秒、切点不严格落在强制事件链里面的位置，优先事件链的边界。
  2. 模型切完，`understand.norm_plan` 调 `chunk.fit` 修整：边界落在事件链里的挪到最近的可切点；< 3000 的块并进空隙较小的相邻块（短电话、外放块不单独成块）；> 18000 的按 ceil(W/13000) 份在停顿最长处切开。每处修整在日志里写一行「切块修整：…」。
  3. fit 出错（异常）只记日志，用模型原样的切法，不挡整夜。
- 提示词（prompts/plan.md）按重要性写规则：不把一件事从中间切开 → 太小的不单独成块 → 块别太大、也别切得比需要更碎（6000 到 13000 为常态）→ 边界只能选可切点 → 其他。
- **做不到的：** 隔得远的因果链（比如 15:12 在万象城、17:49 才去配眼镜；20:06 承诺分享、20:38 才演示）超过块大小上限，仍会在不同块；这类联系靠 cross（它看全部块的笔记）和 plan 的看点（plan 看得到全天）。

### 夜里沿用中午已经切好的块

- 中午那次的切法另存 `01_plan_noon.json`（夜里重切 `01_plan.json` 会覆盖它）。plan 现在写 `mode`、`cutoff`、`rules="chunk-v1"`；夜里沿用的会多一个 `carry`（截止、沿用到几点、沿用和解冻的块号），沿用的块带 `frozen: true`。
  **10-17 以前的中午那次是旧格式（没有标记）：** 从 `runs.jsonl` 最后一次成功的 plan 行（mode=noon、有 cutoff）认出来再另存，所以改完当天的中午整理即使用旧代码也能接上。
- 夜里 plan：中午的块范围、标题、导读原样放在最前面，模型只切「沿用的最后一块结束」以后的语音（`{carry}` 写进提示词，块号接着往后编）。
  中午的最后几块如果结尾落在没做完的事中间（`chunk.open_tail`：那件停留或那段对话在中午最后一块结束后还在继续），这几块解冻，和之后的语音一起重切，日志写「B05 的结尾落在没做完的事中间，解冻重切」。
  中午没跑、plan 失败、认不出，照常整天重切。`--cutoff`（中午）和 `--force` 都不沿用。
- **块笔记怎么沿用（step_block）：**
  - 严格缓存：块材料（不含标题行）+ 人物卡/作息/先验 + block.md + 后端/模型/强度 + 系统提示 一样 → 「Bxx 材料和提示词没变，沿用缓存」。overview 和导读不在键里，所以沿用的块只要材料不变就命中。
  - 软沿用：严格键没命中（中午到夜里之间人物卡、先验、模型变了，或手机/定位这类背景行随数据补全小改了），但沿用块的「句子行 + 电脑线消息 + 画面行」（`chunk.soft_hash`，不比声纹分、说话人标签、手机/位置/通话记录/走路等背景行）和中午的快照一致 → 直接用中午的笔记，日志「Bxx 沿用中午的笔记（句子、电脑线消息、画面没变）」，`runs.jsonl` 记 `noon=true`。
    中午各块的笔记和指纹在夜里第一次接手时存进 `cache/noon_blocks.json`（块文件夜里会被重写，存了就不再动）。
  - **取舍（本人 2026-10-17 接受）：软沿用会忽略中午到夜里人物卡、作息、先验、block.md/common.md、后端或模型的变化——这些沿用块的笔记还是用中午写的。** 句子、电脑线消息、画面变了会重新理解。
    **要全部重做就加 `--force`**（整天重切，严格缓存和软沿用都不用，块全部重跑）。
  - `prompts/block.md`、`prompts/common.md` 一改，严格缓存全部失配，只剩软沿用兜底；所以改这两个文件的当天，夜里沿用块靠的是软沿用。
- 测试：`skel/test_chunk.py`（区域、可切点、fit、冻结、解冻、软哈希、旧格式认出、step_block 软沿用、骨架两节）、`skel/test_material.py`。

## 调模型：skel/llm.py + skel/llm_config.json（2026-10-15 实测）

- 所有模型调用都走 `skel/llm.py` 的 `run(step, prompt, model=None, tools=None, cwd=None, add_dirs=None)`，每步用哪个后端、模型、推理强度、给不给工具在 `llm_config.json` 里按步骤配。
  后端 `claude`（`claude -p`）已实现；`codex`（`codex exec`，GPT-6）命令拼装和调用写好了（`codex_cmd`，参数逐个对过 `codex exec --help`），**还没真调用过**；`file` 是心跳会话回答（下面「两种跑法」）。以后拿同一套提示词比两边质量，过关的步骤把配置里的 `backend` 改成 `codex` 就行。
- 材料走 stdin，`--output-format json` 取 result 和 usage；cross、verify 只给 Read、Grep、Glob 并 `--add-dir <个人记录>`；输出由 understand.py 落盘，不让模型写文件。
- **固定开销**：同一个「只回复 ok」的小调用，在知识库目录里默认参数跑约 2.9 万 token 上下文；cwd 换成外接硬盘上的工作目录约 2.2 万；
  再加 `--tools ""`、`--disable-slash-commands`、`--strict-mcp-config` 降到约 0.6 万；再用 `--system-prompt` 换掉默认系统提示、`--setting-sources project`（不加载
  `~/.claude/settings.json` 的 hooks、插件）降到 0.37–0.47k（几百 token）；给 Read、Grep、Glob 三个工具再加约 2.5k。不给 `--bare`（只有 Bash、Read、Edit，没有 Grep、Glob）。
- 认证和模型映射在 `~/.claude/settings.json` 的 env 块里（不是钥匙串）：`--setting-sources project` 会把它丢掉，所以 llm.py 只读那个 env 块里的
  `ANTHROPIC_*`、`CLAUDE_CODE_SUBAGENT*` 放进子进程环境变量（不上命令行），其余环境变量清干净（和 launchd 一致；桌面版带来的 `CLAUDE_*` 会让嵌套的 claude 报 Not logged in）。
  只读 settings.json，不改。`--no-session-persistence` 不在 `~/.claude` 下留会话记录。
- sonnet 的 `medium` 强度遇到难判的块也会想很久（thinking 上万 token，一块两三分钟）；费用大头是输出（含 thinking），不是输入。

## 两种跑法（2026-10-17 加）：命令行（方式 A）和心跳会话（方式 B）

模型调用只有 `skel/llm.py` 一个入口，「谁来回答」是后端的事；流程（material→…→check→publish）、核对、产出两种跑法完全一样。

| | 方式 A：cli（默认） | 方式 B：session（心跳会话） |
|---|---|---|
| 谁回答模型那一步 | 命令行 `claude -p` | 开着的会话（Claude Code，或没有 `-p` 的 AI 工具）读请求文件、写回答文件，默认自己答，独立请求量大时按需并行 |
| 怎么选 | `skel/run_config.json` 的 `noon` / `night`（现在两个都是 `cli`）；`run_understand.py --runner cli\|session` 临时覆盖，不改文件；`--retry`（自动重跑）永远 cli | 同左 |
| 实现 | 配置里的后端（claude） | 只给 understand 子进程加环境变量 `SKEL_LLM_BACKEND=file`（learn、dispatch、weekly 照旧走配置里的后端）；该变量只在 `llm.run()` 里覆盖，`step_cfg()` 不变，所以块缓存键、看图缓存键不变，命令行兜底能沿用会话写出的块笔记 |

方式 B 的流程：
1. `run_understand.py --mode noon --runner session`：拉数据、转写照旧 → `understand.py` 跑到要模型的那一步，每个请求写成 `理解/<日期>/_agent/<步骤>-<键>.request.md`（说明、系统提示、提示词、图片路径）→ 退出码 4（`AGENT_WAIT_RC`，**不是失败**：不发飞书提醒、不跑 publish，`run_understand` 也返回 4）。
   同时写 `_agent/pending.json`（understand.py：停在哪个阶段、哪些请求没答）和 `_agent/state.json`（run_understand：mode、day、dry、problems、features）。
2. 会话循环：`python3 skel/agent_step.py next --mode noon --wait 540`（等到有活）→ 读请求、把回答写进 `<步骤>-<键>.response.md`（只写回答；JSON 步骤只写一个对象）→ `agent_step.py resume`（= `run_understand.py --agent-resume --runner session`：跳过拉取转写，understand 从 pending.json 的 step 起 `--from-step`；回答在的直接读，块笔记、看图结果有缓存）→ 又停下就回到 next，直到发布。发布成功后 `_agent/` 改名 `_agent.done-<时间>`，不删。
   `agent_step.py status` 的退出码：0 有请求要答、10 已发布、11 整理在跑、12 都答完可以 resume、13 还没开始或不是这种跑法。
3. 兜底：14:47（之后 15:17、15:47）自动重跑发现这天有 `_agent/state.json`（和 pending.json），改跑 `--retry --agent-resume --runner cli`，子进程环境加 `SKEL_LLM_BACKEND=file`、`SKEL_AGENT_FALLBACK=claude`：会话答了的直接用，没答的命令行补（补出的结果也存成回答文件），从停下的那一步接着跑。

要点和限制：
- 请求的键 = sha256 前 16 位(步骤名、系统提示、提示词、tail、每张图的说明文字+路径+文件大小)：材料没变键就不变，重跑能找到会话已写好的回答；提示词变了（比如 `ask()` 解析 JSON 失败后带着错误再问）另起一个请求。同一份材料在同一个进程里第二次请求（photos.py 一批的回答解析失败，原样再问）另起 `<键>-r2`，否则会反复读到同一份坏回答。
- `AgentPending` 继承 `BaseException`：understand.py、photos.py 里的 `except Exception` 是降级逻辑，等模型不是失败，不能被吞。线程池里并行的块、批、步骤用「先 submit 再取结果」，一个在等不会取消别的，所以同一阶段的请求一次写齐（photos.py 原来的 `ex.map` 会取消没开始的，已改）。
- pending.json 的 requests 是本进程里「要了没回答」的请求（不是扫目录：目录里可能有以前留下的、已不需要的请求）。
- 回答只检查「文件存在且非空」；格式对不对由 understand.py 原有的解析和重试判断（和方式 A 一样），所以派子智能体时要求它写完先自己检查。
- 同一天同一个 mode 只有一个 `_agent/`；试运行（`--dry-run`）也能用 session，但要用 `SKEL_TL_ROOT` / `SKEL_UNDERSTAND_ROOT` 换隔离目录（碰上正式跑留下的状态会拒绝）。
- 方式 A 的行为不受影响：配置是 cli、不设环境变量时，`run_understand.py` 起的每个命令和环境、`understand.py` 的阶段循环、`llm.run()` 都和加这个功能之前一样（2026-10-17 对着改前备份逐场景比对过）。
- 代码：`skel/llm.py`（file 后端、`AgentPending`、`codex_cmd`）、`understand.py`（`write_pending`、退出码 4）、`run_understand.py`（`--runner`、`--agent-resume`、`state.json`）、`skel/retry_unpublished.py`、`skel/agent_step.py`、测试 `skel/test_agent.py`。

## understand.py 的文件
`understand.py <日期> [--cutoff HH:MM] [--mode noon|night] [--from-step 名] [--only-step 名] [--force]`，步骤名 material、voice、photos、plan、block、other、cross、verify、compose、edit、check。
每步都从工作目录里的文件读输入、把输出写回文件，所以任何一步都能单独重跑。除上表外工作目录里还有：

| 文件 | 内容 |
|---|---|
| `voice_scores.json` | 每句的「别人」声纹分（配置 `voice.others` 里的人，缺省没有别人，每人一个声纹；`skel/voice.py` 用 `asr/.venv` 的 Python 算，按句缓存，已有不重算；一个人时是 `name`+`scores`，多个人时第二个人起放 `others`，格式见 `skel/voiceslots.py`） |
| `blocks/skip<序号>.material.md` | plan 判为外放、杂音而跳过的语音原文（不逐句理解，verify 查漏时可以打开） |
| `cache/block_<哈希>.json` | 块笔记缓存；键 = 块材料（不含标题行）+ 提示词模板 + 人物卡/作息 + 模型，没变不重跑 |
| `01_plan_noon.json`、`cache/noon_blocks.json` | 中午那次的切法、夜里第一次接手时中午各块的笔记和材料指纹（夜里沿用用，见「切块规则和夜里沿用中午的块」） |
| `05_成稿.md` | 05_成稿.json 渲染成给人看的 Markdown（每条决定、待办带「原话在原文里找没找到」） |
| `runs.jsonl` | 每次调用一行（kind=call）、每步一行（kind=step）：模型、秒数、token、费用、成败 |

understand.py 默认不发布：不写 events/日期.json、不出网页、不写知识库、不推飞书。加 `--publish` 才跑最后一步 publish（见下面「发布和定时」）。

## 画面：眼镜照片（2026-10-15 加，skel/photos.py、skel/photoclean.py、skel/prompts/photos.md）

本人定的硬规矩：照片要做理解，用 haiku；**每张图 ≤1K token**（Claude 看图 token ≈ 宽×高÷750，像素面积 ≤72 万：4:3 缩成 979×734、16:9 缩成 1131×636，JPEG 质量 80）；
**一次调用最多 10 张**（实际 1 张参照图 + 最多 7 张新图 = 8 张）；**一次调用总上下文远低于 100K token**（8 张图加提示词约 12.6K）；**一天交给模型的图（含参照图）≤100 张**（约 100K token）。

```
photos（understand.py step_photos → skel/photos.py run）
  输入  <个人记录>/眼镜/原料/<日期>/HHMMSS_毫秒.jpg（原件 3200×2400，间隔按地点和动静自动调：公司静止每 15 分钟一张、走动或其他标记点 10 分钟，户外静止 5 分钟、走路 2 分钟、车上 3 分钟，位置不明 7 分钟，最密不低于 90 秒，在家不拍）、眼镜/清单/<日期>.json（sha256）
  1 清理（skel/photoclean.py，纯脚本，不要 PIL，用 sips 缩成 400×300 的 BMP 读像素）：每张算 亮度、标准差、熵（只记录不参与判定）、亮度 90%/99% 分位、拉普拉斯方差、dHash（64 位）
      太黑 dark（亮度 99% 分位 <80，即最亮的 1% 像素也很暗）、太亮 bright（平均亮度 >238）、画面单调 flat（标准差 <16）、太糊 blurry（缩一半后拉普拉斯方差 <250）→ 扔掉，不发给模型（10-17 用 10-15 至 10-17 的 139 张真实照片核对：新旧规则丢的是同一批，只改了余量；证据 scratch/glasses/photo-threshold-proposal-2026-10-17.md；太亮、白板文档样本没有，未验证）
      和「同一段的代表」（段里第一张）的 dHash 汉明距离 ≤14、且相隔 ≤ SCENE_GAP（现 30 分钟，= 拍照间隔表最长正常间隔 27 分钟 + 3 分钟余量，由 scripts/photo_cadence.py 定）→ 合并进这一段，只留代表发给模型，记起止和张数（similar）
      清完代表还超过上限（87 张新图 + 13 张参照图 = 100）→ 留变化大的一半、再按时间等距补，其余并进相邻段（over_cap）
      结果存 00_画面清理.json：每张的去留、原因、代表、各项数值，段列表，汇总（拍了多少、扔了多少、合了多少、剩多少）
  2 看图：代表按时间分批，每批最多 7 张新图，前面带上一张（已有的）当参照图（只用来比较「有没有变化」，不要描述）；用 llm.py 的 images 参数，
      stream-json 输入、每张图前一段说明文字（第几张、拍摄时刻）；输出 JSON：usable、inout、place、place_detail、doing、self_view、others、others_note、texts、same_as_prev、change
      不认人（人物卡有 appearance 才给线索，现在没有）；屏幕文字只摘软件名、标题、主题，不逐字转抄；验证码、身份证号、卡号、密码不抄（手机号照抄，本人 2026-10-21），脚本再兜一层（clean_text）
      场所只写有证据的（桌椅电脑、招牌、窗外、车内饰）；只有天花板、墙面时写「看不出」，不凭天花板猜办公室、走廊；拿不准是不是别人的数 0，在 others_note 里写「疑似有人：…」
      缓存：每张发给模型的图一条（cache/photo_<键>.json），键 = 原图 sha + 前一张发给模型的图的 sha + 提示词模板哈希 + 模型、强度 + 系统提示 + norm 规则版本；
      重跑 0 调用 0 费用；晚到的照片插进中间只重算它和紧挨着的后一张。出错不算理解失败（和 edit 一样，不能让整夜退回），没看成的照片这次没有画面材料
  3 合成场景：相邻两段隔 ≤ SCENE_GAP（现 30 分钟，同上）、模型说基本没变（same_as_prev）、室内外不矛盾 → 一个场景；太黑太亮的单独成「看不出内容」的场景；太糊、单调的不单独写（透明，不打断）
  产物  00_画面.json（photos = 每个代表的描述，scenes = 场景）、00_画面.md（逐场景一行：起止（N 张）室内·办公室（线索）｜在做什么｜他人 N 人｜文字｜期间）
      inbox：<时间线>/inbox/眼镜/<日期>.jsonl 里 kind=scene 的事件（泳道「画面」，imp=1，meta 有 n、sent、thumbs），旧的 scene 行换掉，眼镜线写的 shoot_span 原样保留
      缩略图：<时间线>/html/photos/<日期>/<原名>.jpg（宽 320，每个场景最多 3 张），网页详情里显示
接进各步（material.py 读 00_画面.json，Day.scenes；没拍、没看图时各处和以前一字不差，块缓存不受影响）
  骨架  多一节「画面」（plan 看得到：比如「眼镜照片显示在电脑前看 AI 对话界面」）
  块材料  每段语音里或前 10 分钟内的场景，穿插一行「── HH:MM 画面（眼镜，起止，N 张）：…」；头部多一行画面图例（只有这个块有画面行时才加）
  其他线材料  多一节「画面」（全天逐场景）
  cross  多一节「眼镜画面」（00_画面.md 全文）和文件路径；verify 多一行画面文件、缩小图、清理记录的路径（原图在眼镜线原料目录，可 Read 打开核对）
  compose 的事件流不含画面泳道（那些事件要到下次重建才进时间线，进不进流会因先后而不同）；check 的原话语料不含画面描述（模型的话不算原文）
  网页  时间线「画面」泳道：scene 事件（标题 = 室内外·场所｜在做什么），详情里显示缩略图；shoot_span（拍摄段）imp=0 默认折叠。tl/core.py 的 LANES 加了「画面」（不加的话 collect.inbox 会丢掉这条泳道的事件）
钱：haiku 约 0.0006 美元/张（含参照图和提示词摊销）；一天 100 张约 $0.06
测试：skel/test_photos.py（缩图、清理、分批、缓存、场景、接进材料、inbox、网页、noon 前置）；整套重跑的环境变量见下面「整套重跑（不动正式产物）」；设了 SKEL_UNDERSTAND_ROOT 时 photos 步骤不写 inbox 和缩略图
```

### noon 前置：眼镜照片到位（run_understand.py）

13:00 前的照片可能还在眼镜里没传。noon 模式在拉取前先 `PHONE_ID=main python3 scripts/app.py sync`（立即传一次）→ 等 30 秒 → `python3 scripts/glasses_pull.py --force`；失败只记问题（正文里注明「13:00 前的画面可能不全」），不中断；--dry-run 不做这一步，--skip glasses 可跳过。

### 本人手动拍的照片（2026-10-16 加）

本人 10-16 对眼镜会话说：「眼镜是我可以手动拍照的，这个比较重要，要单独理解，而且不能压缩来理解，理解也要详细，特别是有一些万一是文字类的」。眼镜线在清单（`眼镜/清单/<日期>.json`）里给每张照片写 `source`：timed（App 定时拍）、manual（手机当场数到眼镜新照片计数 `73 01 NN` 涨了、App 没发拍照指令，就是本人按的快门）、manual_probable（按时间对不上 App 记录，多半是手动，也可能是调试时拍的）、unknown。

- manual 和 manual_probable 不进清理、不和别的合并，`look_manual` 一张一次调用：图缩到长边约 1568（`MANUAL_PIXELS` 185 万像素，Claude 看图最高就到这个清晰度，原图发过去也会被缩到这里），JPEG 质量 92；提示词 `prompts/photo_manual.md`，模型用 `llm_config.json` 的 `photos_manual`（sonnet、medium；haiku 抄小字不够稳，手动拍的一天没几张，费用可以接受。2026-10-17 拿 10-16 的 6 张手动照片让 haiku 跑两次、sonnet 跑一次对照：haiku 把屏幕里的「98 秒」读成「96 秒」、漏数会议室里第三个人、模糊照片编出 10 行「□□□□」、key_info 常留空，仍保留 sonnet，证据见 `llm_config.json` 的 `_分档`）。
- 输出：拍的是什么（what，一句完整的话）、详细描述（detail）、可能想记下什么（why）、要点（key_info）、画面文字逐字抄（texts_full，看不清的字写「□」）。敏感内容照 `clean_text` 兜底（验证码整条略掉，6 位以上数字打码；11 位手机号不打码，本人 2026-10-21）。
- 每张成一段场景（`manual` 字段），和定时拍的场景按时间排在一起，进 00_画面.json/.md、骨架、块材料、其他线材料（有手动照片时多一行 `MANUAL_LEGEND` 说明）和时间线事件（标题「本人手动拍：…」，重要度 2，meta.file 是原名）。
- 眼镜线自己也往 inbox/眼镜 写一条 kind=manual_photo（「本人手动拍了一张照片」）；`tl/collect.inbox` 看到同一个 meta.file 已经有细看过的 scene，就不要眼镜线那条，免得一张照片两条。
- source=test（本人试快门、测音量拍的，眼镜线按 `眼镜/来源修正.json` 标）整张不看，`SKIP_SOURCES`，日志写一句哪几张。眼镜钟每次校时后比手机慢约 13–18%，眼镜线 10-16 12:06 改了对时算法重算来源：10-16 是 timed 14、manual_probable 2、test 2；10-15 是 timed 46、manual_probable 11、unknown 11（unknown 走定时那套）。
- 眼镜已拍未传：眼镜每 2 小时传一次照片，连不上就一直在眼镜里。眼镜线在 `眼镜/覆盖/<日期>.json` 写 `shot_not_transferred`（n、times、last_transfer）；`pending_lines` 只取截止前、原料里还没有的时刻，骨架和其他线材料的「画面」节加一句「已拍待传，不是没拍」（没有画面场景时也单独出这一节）。传回来之后这句自动没有。
- 一天最多细看 `MAX_MANUAL_PER_DAY`（40）张；缓存 `cache/manual_<键>.json`，键含原图 sha、来源、提示词、人物线索、模型配置。
- 试跑：10-15 的 12 张 manual_probable（scratch/manual-photos-20261016/try-1015/），sonnet 12 次，加上因为前后图变了要重看的 10 张定时照片，共 $0.37；车里夜拍的路牌、中控屏能读出车速、导航距离，桌上手机的 App 界面能抄出大部分字；全黑、误按的 3 张写「看不出内容」。

## 人物卡

`<数据目录>/个人记录/时间线/people.json`：每人 name、aliases、转写常见错写、微信昵称、关系、常见场景、声纹名、知识库页。
本人确认过的「某天某段是谁」追加进去。老陈 = 青禾老陈；王姐 = 微信「玲玲玲玲玲玲玲」，暂无声纹。

## 发布和定时（2026-10-15）

```
run_understand.py --mode noon|night      launchd 13:00 / 02:07 的外壳（日志 <state_dir>/understand_<mode>.log）
  等别的拉取转写跑完 → capture_pull.py → audio_proc.py（原样调用，失败只记问题）→ 刷新当天时间线事件（narrate=keep，不调 MiniMax）
  → understand.py <日期> --mode M [--cutoff 13:00] → skel/publish.py <日期> --mode M
  失败（硬失败，停下的那种，见下面「失败处理」）：飞书提醒哪一步、为什么停、日志在哪；night 发「凌晨整理失败（没发布，后面的步骤没跑）：…停下的原因：…，04:37 会自动重跑（之后还有 05:37、06:37…）」（noon 是 14:47、15:17、15:47；10-17 起由 skel/retry_unpublished.py 真的去重跑；10-15 起不再退回旧版 MiniMax 日报，04:30 的 run_daily.py 已卸载）
skel/publish.py <日期> --mode noon|night [--dry-run] [--force] [--problem 文字]
  1 tl.build(narrate="skel") 用 05_成稿.json 重建 events/日期.json 和网页（narrated_by = 骨架（中午，到 13:00）/ 骨架（凌晨，整天））
  2 night：写 wiki/reflections/个人记录/<日期> 个人记录.md（daily_publish.write_wiki(skel=...)：决定、待办和提醒、一天、核心事件、分小时、人、要问本人的、杂项，每条带出处和原话核对；统计行沿用）
  3 推飞书（daily_publish.push_md）：决定、待办、想问你，都编号；消息编号记进 reports/pushes.json[日期]，本人引用回复，collect_answers 收回；
    网页链接是 http://127.0.0.1:8765/<日期>.html（只在本机；tl/serve.py，见下面「网页上的反馈和待办标签」）
  4 写 理解/<日期>/07_published_<mode>.json；--dry-run 全部写到 07_publish_dryrun/，不发不写
understand.py <日期> --mode M --publish [--dry-run] [--force-publish]    等于最后加 publish 一步（前面有步骤失败不发布）
```

### 稳健性（2026-10-17 加）：失败处理、自动重跑、开跑前看各线交齐、edit 失败、原话核对语料、眼镜不出摘要、录音 422

- **失败处理：出问题别整个停摆**（本人 10-17 定：先重试一两次；还不行就能做成什么样做成什么样、说明哪里缺了；只有大部分失败、或做出来也没意义才停；停下后多次自动重跑）。
  - **重试**只有 `understand.ask()` 这一层（`llm.run` 只发一次，不叠）：调用出错最多发 3 次（重试 2 次，间隔 20、60 秒）；超时一次就是整个 timeout（块 20 分钟），所以超时最多发 2 次；JSON 步骤解析不出来带着错误再问一次（共 2 次）。
    重试用完仍失败抛 `AskFailed(kind=timeout|api|json, attempts)`，`why_short()` 把它写成一句话：「模型连续 2 次超时」「模型调用连续 3 次失败」。（weekly、learn、photos、edit 的「重做」各有自己的重试，不在这条流水线的步骤里，没动。）
  - **降级（照常往下做并发布）**：少数块失败（**不到一半**，13 块里 6 块以内；正好一半也发）→ 用成功的块，失败块的笔记写「本块理解失败（原因），这段时间的事没有被理解到，不是没发生」；
    voice、other、cross、verify 重试后仍失败 → 这一步的旧产物删掉（可能是中午那次留下的，不能让后面当成这次的）、登记原因、往下走；cross 失败时 `03_跨线.md` 放没经串联整理的原料（cross 的输入原样，里面就有各块笔记），verify、compose 照读。
    compose 的材料末尾多一节「这次没做成的部分」（有缺失才有，正常时提示词一字不差），提醒别把没理解到的时段写成「没动静」。
    发布时（skel/publish.py 读 `05_degraded.json`）：`problems` 加上写给本人看的完整句子（飞书「⚠️」行、07_published 的 problems），例如「14:00–15:10 这段没理解到（模型连续 2 次超时），这段的事可能漏了」
    （超过两段合成一句：「有 5 段没理解到（09:00–09:30、10:00–10:30、11:00–11:30 等，共 5 段；原因：…），这几段的事可能漏了」）；07_published 另有结构化字段
    `"missing_blocks": [{"start": "HH:MM", "end": "HH:MM", "why": "一句话原因"}]`（没有缺失时是空列表；格式固定，网页按它显示；一个块有几段时间范围就写几条，结束时刻有秒数进一分钟）和 `"degraded_steps"`（降级的步骤名）。
    runs.jsonl 里降级的步骤记 `ok=false, degraded=true`。降级发布也算「已发布」：后面的自动重跑不会再补那几段，要补手动 `run_understand.py --mode … --force`（成功的块有缓存，只重做缺的）。
  - **停下**（退出码 1，不跑后面的步骤、不发布，原因写进 `05_degraded.json` 的 `stop`）：**超过一半的块失败**；**前提缺失**（`premise_problem`，在 material 步骤里查：一句录音文字都没有而这天有录音文件没转写成功／没转写——照做会把「没说话」当事实，
    这时即使有定位、通知也停；或者没有录音文字、定位通知短信步数手机使用画面各线摘要也全是空的——没有东西可理解）；plan、compose（没有降级办法）、check、发布失败。
    run_understand 看到理解步骤退出非 0，读 `stop.why`（只认这次 understand 运行期间写的）发飞书：「【个人记录整理】2026-10-16 凌晨整理停下了，没发布：13 块里 8 块没理解成功（超过一半，模型连续 2 次超时），剩下的内容不到一半，做出来会漏掉大半天，没有意义。后面的步骤没跑。04:37 会自动重跑（之后还有 05:37、06:37，最多再试 3 次）。日志：…」；
    没有 stop（外壳或 understand.py 自己崩了）还是「…整理失败：理解（understand.py）：退出码 1，04:37 会自动重跑（…）」。
- **自动重跑**（`skel/retry_unpublished.py --mode night|noon`，launchd `app.dailypilot.full.phone-understand-night-retry` 04:37、05:37、06:37，`-noon-retry` 14:47、15:17、15:47，plist 的 StartCalendarInterval 是数组，备份在 scripts/launchd/；时刻也在 `run_understand.RETRY_AT`，飞书文案里的「下一次几点」从那里算）：
  该次整理（night=昨天、noon=今天）的 `理解/<日期>/07_published_<mode>.json` 不在、且没有整理在跑（进程里没有 run_understand.py / understand.py / skel/publish.py，run_understand 的 flock 锁没被占）才调一次
  `run_understand.py --mode M --day D --retry`；每个时刻都判断一遍，所以前一次成功（或前一次还在跑）后面的就跳过。成功或失败都用 run_understand.alert 发一句飞书（key `understand-retry-ok|fail-<mode>-<日期>`）：
  失败的一句带停下的原因和下一次几点还会重跑（最后一次说「这是最后一次自动重跑，需要手动看」）；成功但那次是降级发布的，说有几段没理解到。已发布、有人在跑、硬盘没插都只写日志。`--dry-run` 只判断。
  `--retry`：失败的飞书提醒由重跑脚本统一发，run_understand 自己不发。日志同一个文件 `<state_dir>/understand_<mode>.log`（phone_health 06:00 兜底靠里面的「飞书提醒已发」判断发过没有）。
- **锁**：run_understand 同一个 mode 同时只跑一个（`<state_dir>/understand_<mode>.lock`，flock，进程死了自动放）；撞上退出码 3，不发提醒；`--dry-run` 不拿锁。
  为的是 launchd 补触发（电脑休眠错过的整理醒来后补跑）、自动重跑、整理会话手动跑撞在一起。
- **开跑前看微信线、电脑线交齐没有**（run_understand.wait_for_lines，放在录音转写之后、刷新时间线事件之前；`--skip lines` 跳过）：该日 `覆盖/<日期>.json`（generated_at）和 `摘要/<日期>.md`（修改时间）都在、
  都是截止之后生成的（night：次日 0 点后；noon：当天 12:00 后）；缺了每分钟看一次、最多等 15 分钟，还缺就照跑，把「微信线 10-17 12 点该交的没交到，用的是 10-17 11:51 时的旧版 / 没有可用的 / 缺摘要」
  写进 problems（飞书「⚠️」行、07_published 的 problems）和日志。还没到该交的时刻（手动提前跑）不等不报，`--dry-run` 看一眼不等。眼镜线不看。
- **edit 失败如实记**：step_edit 失败不算整次失败（发布退回旧格式），但 runs.jsonl 里 edit 步骤现在记 `ok=false, fallback=true, error=原因`（以前记成功）；综合核对不合格也记一条 note；
  skel/publish.py 退回旧格式时往 problems 加「综合判断这次没成功，发的是旧格式（原因）」（飞书「⚠️」行和 07_published 的 problems；07_published 本来就有 `format: legacy`、`edit_fallback`）。
- **原话核对的语料**加了「本人补充与反馈」（understand.owner_texts：reports/answers.jsonl 近 30 天、_learn/day_facts.jsonl、_feedback/tags.jsonl 的 note）：成稿里 src 写「本人 10-16 补充」的原话出在那里，不在录音里。
- **眼镜线不出摘要**（material.NO_SUMMARY_LINES）：骨架「各线交来的东西」里眼镜写「不出摘要（照片在「画面」一步逐张看图）；清单在/不在」，cross、verify 不再带「眼镜线摘要：未交」。
- **App 录音 422**（audio_proc.py）：MiniMax 回 HTTP 422「No clear speaker was detected (711)」是 NoSpeaker 不是错误：记进文件 state 的 `no_voice`（块名、时刻、人声检测秒数、mp3 路径、原因）、块 .json 里 `asr.no_speaker=true`，
  文件照常处理完（finished），以后不再重送；旧状态里已有的这类 error 开跑时一次性迁移。别的 4xx（密钥错、套餐到期）仍是错误。测试：skel/test_audio.py。
- **转写限流熔断、new_sensitive、预期内的等待**（2026-11-10，audio_proc.py / asr_limit.py / retry_unpublished.py / takeover_guard.py）：
  MiniMax 回 429 用量上限（2056）时 audio_proc 立刻停（不再每个文件重试三次），没做完的文件状态不动、写熔断记号 `<state_dir>/asr_limited.json`、飞书只提醒一次（12 小时冷却）、退出码 75；
  midday.py 看到记号没有新录音也再试一次转写；run_understand 看到 75 往问题里写「转写额度暂时用尽」，不算失败。422 `output new_sensitive (1027)` 记进文件 state 的 `blocked`（和 `no_voice` 分开），块 mp3 留着、不再重送。
  文件中途停过重做时，转好且切法没变的块用 .json 缓存不重送；同一块的句子按（文件、块名）替换。处理顺序：今天昨天的先做（新的在前），更早的积压后做。
  understand 因「这天有录音文件没转写成文字」停下时 05_degraded.json 的 stop 带 `wait: "transcribe"`：这是预期内的等待（手机在外面、转写没跑完、额度用尽），run_understand 和 retry_unpublished
  只写日志不发失败提醒，窗口（schedule.retry）用完还不行才提醒，提醒里写还差哪些录音、转写额度、手机最后一次拉到录音的时刻。
  10-22 起 retry 的两个 plist 不再自己定时，窗口由保底 takeover_guard 在 14:47 / 04:37 起 `retry_unpublished.py --persist`（不退出、到点再看后面的窗口）接住；以前这个时刻只发「请打开会话说一句接手」，没有任何东西去重跑。
- 测试：skel/test_retry.py（重跑三次的时刻和文案、锁、失败文案含停下原因、plist 时刻、各线交齐、预期内的等待与 --persist）、skel/test_robust.py（重试次数、少数块失败照常发布、过半失败停、各步降级、前提缺失、publish 的 missing_blocks 和 problems、edit 失败、本人补充语料、眼镜摘要、10-16 离线重算）、skel/test_audio.py。

### 叙述怎么接进时间线（tl/skel_narr.py）

- `build(narrate="skel")` 读 `05_成稿.json`：decisions todos story core hours links 进叙述，questions people misc 另存在 events 文件顶层，`skel` 里存来源、模式、截止、原始成稿（orig）、被引用事件当时的样子（basis）、编号映射结果（map）。
- **保护**：当天叙述 narrated_by 以「骨架」开头，之后 build 的 llm、keep（midday、hourly、daily.py、build_timeline.py）都沿用它，不再调 MiniMax 写叙述。（10-15 起白天已没有 MiniMax 叙述，SKEL_ALLOW_LLM_OVER_NOON 作废。）
- **事件编号不稳**（实测）：编号 = 泳道代码 + 开始时刻（+字母）。录音时间校正、微信线或电脑线重出、对话泳道随 MiniMax 日报换了，同一个编号会指到别的事件（10-14：成稿的 rec1025 是「人声 100 分钟」，重建后 rec1025 成了「外放或杂音 1 分钟」，那件事变成 rec1026）。
  所以 understand.py 在 compose 后存 `05_events_snapshot.json`（当时每个事件的编号、泳道、类型、起止、标题）和 `05_meta.json`（模式、截止、运行号）；发布和每次重建都按 泳道、标题、开始时刻 把旧编号一对一映射到现在的事件（`skel_narr.match_events`：同标题开始差 ≤6 分钟；标题只差数字；录音、对话泳道同标题时长相近允许差 ≤75 分钟（转写时间被校正过）；时间重叠过半且标题相似），对不上的从条目的 ids 里去掉并记日志（条目本身保留，联系两头缺一头整条丢）。
  10-14 的成稿没有快照，用 compose 当时读的那份 events 文件（05:16 生成，之后没动，备份在 scratch/publish-backup-20261015/timeline/）补了一份（文件里有 backfilled 说明）。
- 对话泳道（`tl/collect.conversations`）10-15 起取骨架成稿里靠人声撑起的核心事件，不再读 MiniMax 日报；10-14 以前的事件文件重建时，旧 talk 编号会有几个映射不上。

### 网页上的反馈和待办标签（tl/serve.py，2026-10-15 加）

本人要的（10-15 19:40 语音）：网页上有**一个**地方反馈，一次用语音输入说完（哪些办了、哪些不对、哪些不想看、补充什么），不要每条待办单独填；下次整理时处理掉。有的是本人已经实地办了，有的是「你更新慢了」，待办要能打标签。

```
tl/serve.py（launchd app.dailypilot.full.tl-serve，KeepAlive，python3.13；plist 在 scripts/launchd/，复制到 ~/Library/LaunchAgents 并 bootstrap；日志 <state_dir>/tl-serve.log）
  默认只绑 127.0.0.1、端口 8765，只有这台 Mac 能开（本人 10-15 20:50 要求网页不对外）；配置 web.remote=true 才另绑本机 Tailscale 地址（web.tailscale_ip，没配就问 `tailscale ip -4`；没起来每 20 秒重试）；不绑 0.0.0.0。地址在 tl/webcfg.py 一处定义，view.py、publish.py、serve.py 共用
  只读提供 <时间线>/html/（日页、总览页、照片），路径不许越出这个目录；来源要是本机或 Tailscale 段，Host 要是本机或 Tailscale 的名字，POST 要 application/json 且同源，请求体 ≤ 64KB
  GET  /api/status?day=|page=index|page=other   页面打开时读（60 秒一次、切回标签页时再读）：这页的反馈、最近几条反馈（learn 读没读、处理结果）、这页每个条目的账本状态和反馈标记（见下面「页面绑定和实时状态标记」）
  GET  /api/feedback?day=   这一天已交的反馈（含 learn 是否读过）+ 待办标签状态（旧接口，保留）
  POST /api/feedback        {day, text, page}   一段反馈；page = {type day|index|other, path, day, hash, open, view} 是在哪个页面交的（缺省按日页）
  POST /api/tag             {day, ledger_id 或 text, tag, note, who, key}   tag ∈ 已办 | 不用做了 | 还在等 | 写一句 | 撤销
落盘
  两种都追加进 <手机数据根>/reports/answers.jsonl，格式和飞书回复一致：{day 针对哪天, time, message_id "web-<毫秒时间戳>", text, source "web", kind "feedback"|"tag"}；
  所以 learn 和 understand.py 的 facts_text（近 30 天喂 cross、verify、compose、edit）不用改就能用上。标签的 text 是一句可读的话（「本人在网页上把待办「X」标为「已办」……」），带 applied=true
  标签另外当场改账本（skel/ledger.py web_apply）：已办 → done，不用做了 → dropped，还在等 → waiting，写一句只记 history，撤销 → 恢复到上一个标签之前；
    history 记「本人 <时刻> 在网页标了…」（mode=web，带记录编号，重放幂等）；待办没有 ledger_id 的，按文字在账本里找最像的（相似度 ≥ 0.6），找不到新建一条（LW<日期>-<时分秒>）再标
  每次标签也记一行进 <时间线>/理解/_feedback/tags.jsonl：页面状态、撤销、重放都靠它；publish 写账本之前 reapply_web 把发布期间标的补回（账本读改写上锁：ledger.file_lock），服务启动时也补一遍
learn：反馈（网页和飞书一样处理）里说某件挂着的事办了、不用办了、在等谁、有进展 → ledger 一类 {ledger_id 或文字, change done|dropped|waiting|progress, who, note}，落盘时更新账本（learn_apply）；
  edit 的提示词（prompts/edit.md「挂着的事」末尾）也写明：本人补充里的【网页标签】——已办 → 不再问、不放出，不用做了 → 折叠，还在等 → 不放出、不问；
  「你更新慢了」按事实处理，对应的事关掉，不写成规矩；网页标签账本已当场改好，learn 不再重复改（纯标签只记「跳过」，写一句的备注才送去学）；learn.py --dry-run --answers-file 可以模拟一条网页反馈
网页（tl/view.py）：日页顶部（日期下面）一个大文本框「用语音输入一次说完：…」加「交」按钮，下面列这一天已交的反馈（「已收到，下次整理时处理」；learn 读过后变「已处理 · 时刻」）；
  待办（竖向时间图里放出的和折叠的、旧格式的待办卡）旁边四个小按钮，点了当场变样子（已办、不用做了：划掉变灰；还在等：琥珀色；写一句：下面显示你写的），再点别的会替换，带「撤销上一步」；
  手机上按钮 ≥36px 高、390 宽不横向溢出；输入的文字实时存 localStorage（刷新不丢）；用 file:// 打开时反馈区只显示「用 http://127.0.0.1:8765/<日期>.html 打开才能反馈」，别的照常
  总览页（index.html）也有同样的反馈框和「我的反馈」小条，「近几天的待办和提醒」没有标签按钮，但有实时状态标记（2026-10-16 起，见下一节）
飞书里的网页链接：http://127.0.0.1:8765/<日期>.html（publish.py 的 link，跟着 webcfg；600 字预算不算链接）；默认只在这台 Mac 上能开
```

### 页面绑定和实时状态标记（2026-10-16 加）

本人 10-16 08:35 的要求：「反馈在什么页面都要有；我反馈了，你要绑定一下我是在哪个页面反馈的，这样后面处理有上下文、知道我说的是哪些事；特别是总览那里，已经处理好、已经决定好的事要标记一下，我已经反馈了的事也要标记一下。我多补反馈可以，但你不要显示得让我以为没反馈、你没收到没处理，这样会导致我重复反馈。」

```
每个页面都有反馈框  tl/fbkit.py（CSS + window.TLFB 的 JS）：日页、总览页自己嵌一份（自包含，file:// 也能开，只是不能交）；
                    serve.py 送出别的 html 页面时（没有 id="tl-fb-kit"、也不是 10-16 以前自带旧框的老日页）在 </body> 前塞一份（inject_widget，type=other）
                    样式和交法和日页一样：一个大文本框，语音输入一次说完，一次交；框下面列这一页最近 3 条反馈（点开看原话）
我的反馈小条        每个页面顶部（日页在日期下面，总览页在简介下面）：最近 3 条（再看更多）：时间、「来自 日页 10-15 / 总览页 / 其他页」、状态（已处理 08:39 / 已收到，下次整理时处理）、
                    处理结果一句话（读过的才有：哪几件办了/不用做了/在等、记下几条事实、新记几条待办、转告几个会话）；点一条展开原话和处理时对上的事；
                    有没读过的就写「N 条已收到，等下次整理处理（不用重复交，要补充直接再交一条）」，免得以为没收到
交的时候记什么      answers.jsonl 的 web 记录多了 page = {type day|index|other, path, day（日页才有）, hash（地址里的 #片段）, open（交的时候展开了哪些块：日页是 th-T6 这类事件块和 hr-9 小时，总览页是 done-<日期>）, view（当时屏幕上看到哪一块：日页 th-T3，总览页 <日期>#<序号>）}
                    和 page_type（day|index|other，方便筛）；day：日页 = 那天；总览页、别的页 = 交的当天。page_items 是那个页面当时的条目快照，待办配上了账本编号（ledger_id）
                    网页标签（kind=tag）的 answers 记录也带 page。页面上下文只是辅助：字段不是字符串当没有、太长截断，不会因为它让反馈交不上
总览页的条目        render_index 在页面里嵌 payload：{page: "index", items: [{n, day 所属日期, who, text, when, kind, ledger_id}]}，条目 = 「近几天的待办和提醒」从上到下的待办（view.rollup_items，
                    页面的 li 带 data-n、data-t，和 payload 对得上）；pageitems.page_items("index") 读它，prompt_lines 按【MM-DD 那天的待办】分组，说「第几个」指总览序号
待办对账本          pageitems.annotate：条目自带 ledger_id 就用，其余按文字相似度（≥0.6，已安排的 AI 代办、提醒日放宽到 ≥0.45）一对一配，只配这天或之前开始的账本条目；
                    learn 的提示词里待办末尾带「［账本 编号］」，ledger 一类直接写那个编号
实时状态标记        GET /api/status（tl/status.py）实时算，不是发布时写死（反馈常在发布之后交、在 learn 之后才有结果）：
                      账本徽标  已办（绿）、不用做了（灰，划掉变淡）、在等某人（琥珀）、已安排（靛蓝：AI 去办 <日期>、<日期> 再提醒）；还要本人处理的没有徽标；
                                带哪天、处理时刻（learn 学反馈的时刻来自 learned.jsonl）和账本最后一笔的说明；本人刚在网页上标的，标签按钮那里已经写了，不重复
                      反馈标记  learn 读过的：「已反馈 08:31 · 已处理 08:39」加一句结果，来自 results/<ts>.json 里这条反馈对应的账本改动（ledger_id 对上条目）和当天事实里引的「页面待办『…』」（文字相似 ≥0.5 对上条目）；
                                没读过的：没法知道指到哪几条（实测 10-15 20:24 那条，原话和页面条目文字的重合度，14 条真被提到的里一条也分不出来），所以不在条目上乱标，
                                在待办上方写「这一页你交过 N 条反馈（最近 08:31），已收到，下次整理时处理；整理之前，下面条目的状态还没按它改」，再加顶部小条
                      总览页    已办、不用做了的收进每天下面的「已处理 N 件」（点开看），标题旁写「还要你处理 N 件 · 已处理 M 件 · 在等或已安排 K 件」；日页上是划掉变灰加徽标
                      learn 记「跳过」的反馈（只是应一声）也算读过，写「只是应一声，没有要处理的」
learn               feedback_header 写明在日页（哪天）、总览页还是别的页交的；page_context_lines 写交的时候展开了什么、看到哪一块（th-T6 换成那件事的标题）和页面条目；
                    prompts/learn.md 说明日页、总览页的「第几个」各指什么、［账本 编号］直接用、总览页的 day_facts 写条目所属那天；
                    learn.py --print-prompt [--answers-file f] 只打印提示词（不调模型、不写东西）看模型拿到了什么；--dry-run --answers-file 还是模拟一条反馈看拆得对不对
重渲已发布的页面    只用 时间线/events/<日期>.json 和 view.render_day / render_index 重新渲染 html（不跑 tl.build、collect、publish rebuild，不动 events、账本、answers.jsonl，已发布叙述的事件编号不变）
测试                tl/test_serve.py（状态接口、页面绑定、清洗、注入、脚本语法）、skel/test_dispatch.py（总览页条目、对账本）、skel/test_learn.py（页面上下文进提示词）
```

### 日页的「一天的经过」：分小时和事件间的联系合成一节（2026-10-16 加，tl/view.py）

本人 10-16 11:00 看 10-15 日页：「分小时」（每小时一行带各泳道小标签）、「事件间的联系」里「规则连上的」（24 条，大多是「X 发生在 公司」「路上走了 190 步」「通知后 1 分钟打开了 calendar」）
和「AI 看出的」（12 条）三块分开摆，信息量太大看不下去。原话：「你保留详细的可以，但是你要把它们处理合并为一个内容，我才能处理」。
做法：`s-hours` 和 `s-links` 合成一节「一天的经过」放在原来分小时的位置，`s-links` 不再单独显示。数据（events 文件、页面 payload）一个字没动，只改页面怎么画，所以页面待办条目的序号（pageitems）不受影响。

```
收起时    每小时一行：时刻（点数字放大泳道图，和以前一样）、在哪（🏠家 / 🏢公司 / 路上 / 地名；一小时里待过几处按先后都写，十分钟以下的小段不写）、几件事、一句话概括（每小时那句，写全不截断）；
          没数据、没动静的连续几小时并成一灰行（和以前一样；没有事、说的也只是「在家」这类的小时也算没动静）；各泳道件数收起时不显示。10-15 日页收起后 19 行（17 个小时行 + 2 条灰行），手机上整节约 1600px
点开      只重画这一小时那一行（一天 200 多件事也顺）：先是各泳道件数（小、灰），再按时间列事件（时刻、泳道、标题；点一下选中，泳道图出详情，和以前一样）；右上角「全部展开/收起」；地址里 #open=9,17 可直接展开
联系      不再单列，挂在事件上（prepLinks → NOTES / XTRA）。看时间先后，不看 AI 给的 a→b（实测 12 条里 3 条的方向和时间相反）：
            时间靠后的那件下面一行「↳ 接着 08:18 前面那件的标题（AI 给的说明）」，点它跳到并展开前面那件所在的小时、选中它（页面只滚到列表里那一条，不被拽去泳道图），闪一下；
            前面那件下面一个小标记「→ 后面 17:01 有跟进」，点了跳到后面那件；两头在同一小时也照样显示
            关系词：跟进→接着，同一件事→同一件事，导致→起因（前面那件下面写「引出了后面」），提到→提到 / 被提到；规则连上的其余几种（同一通电话、微信和当面是同一件事…）用规则自己的词
          规则连上的：「X 发生在 某地」和小时那行的地点重复，不显示；「路上走了 N 步」并进那趟路的标题后面（「家→公司：开车 1.2 公里，路上走了 190 步、99 步」，一趟路有几段步行就写几个数）；
          「通知后 N 分钟打开了 X」并进那条通知的标题后面
不变      泳道图上选中事件时画的连线（实线规则、虚线 AI）、右边详情里「有联系的事件」
为什么    联系本来就是事件的一部分，分开列一长串反而淹掉有用的；「X 发生在 公司」每条都重复小时那行的地点，路上走的步和点开的通知只是那一行的补充。
          10-15 日页手机宽度：原来分小时 + 联系共约 6900px（8.5 屏），现在收起约 1600px，点开哪个小时才多出哪个小时的内容
测试      tl/test_serve.py 里有页面脚本 node --check；联系是否挂对、能不能跳，用浏览器对 10-15 日页逐条点过（12 条 AI 联系：靠后那件上 12 行「↳」、靠前那件上 12 个「→」，24 个都点了能跳）

### 网页反馈的处理标准：对上条目、转告、AI 代办（2026-10-15 加）

本人 10-15 20:24 交了第一条真实网页反馈，是看着页面按顺序说的（「第一个登录链接已经做了，第二个已经拒绝他了……」），原话单独看不懂；
本人要求「你都可以做一遍，然后记录下来，以后这种操作按这个标准去做」。主会话当场逐条做了一遍，再把做法固化成下面这套（规矩原文在 rules_learned.md 10-15 那几条）。

```
交反馈  tl/serve.py submit_feedback 顺带存 page_items：那一刻那天页面上的决定、待办、问题，按页面顺序编号（tl/pageitems.py；新格式按 anchor、零散最后、先放出后折叠，同 view.py buildVT）
learn   网页反馈附上 page_items（旧记录没有就读当前页面）和电脑线近 3 天的会话名单（skel/dispatch.sessions）；按顺序和内容逐条对上：
          day_facts  每条一句单独读也懂的事实 → 理解/_learn/day_facts.jsonl → understand.facts_text 和原话一起喂 cross、verify、compose、edit
          ledger     本人的待办办了、不用办、在等 → 账本
          tasks      本人要某天提醒的 → remind_on；要 AI 替他联系别人的 → owner=AI、kind=微信跟进、action{to, when, message, skip_if}（日期落在周末挪到下周一）
          relay      本人拍板了别的会话在等的事，或说「你自己决定」→ 理解/_dispatch/queue.jsonl（to 照抄会话名单里的完整标题）
账本    open_items 不给 AI 代办、不给提醒日没到的；提醒日到了标「今天是本人定的提醒日」（edit 要 show=true）；
        recent_closed：3 天内关掉的单独一节给 edit（同一件事材料里再出现就折叠，不再列成新待办）
        scheduled_items：AI 代办和提醒日没到的，不带编号当背景给 edit（材料里又说到同一件事就折叠成「已安排 AI 去办」「到 X 日再提醒」，
        不再列成新待办或「等对方」；10-15 预跑里「称林老师的客户说下周再沟通」就是蒋凤兰那件，有了这节 edit 才问「是蒋凤兰吗」）
        ledger 脚本补条目：「待确认」的折叠待办也记一条（等答案），但不算放到本人面前（last_reported 不记）
dispatch（run_understand 最后跑；launchd app.dailypilot.full.skel-dispatch 每天 08:33 再跑）
          转告：按名字在会话名单里找（完整标题 → 去掉 ⏰ 后缀 → 唯一的包含关系 → 字面很像且明显比第二像）；认不准交给「个人记录整理」会话；
                Claude 用 scripts/claude_send.py，Codex 用 scripts/codex_thread.py send <ID>；00:00–08:00 不发
          AI 代办：日期到了（下午的 13 点后、上午的 9 点后）、今天没交过 → claude_send 交给「个人记录整理」会话按授权办理；交不过去就飞书把草稿发给本人
          办完：dispatch.py --close <编号> --note …；--list 看队列和 AI 代办
测试    skel/test_dispatch.py（离线：页面条目、账本提醒和 AI 代办、learn 转告和事实、找会话、送出时机）
```
微信跟进用主力机上的微信原版（本人 10-15 允许这类他明确交代的跟进；Mac 微信没登录，登上去会把 Windows 微信挤掉、微信线断）；只在灭屏时操作，发前核对聊天标题，发后核对确实发出，回桌面锁屏。

### 问题怎么被收回

`daily_publish.collect_answers` 的约定：本人在飞书里**引用（回复）**推送那条消息，或不引用而以「日报」「个人记录」开头发一句；回答按消息编号对到 `pushes.json[日期]["msg_ids"]` 里的那天，存进 `reports/answers.jsonl`（只有文字，没有按题号对）。
`push_md` 把 noon、night 推送的消息编号都记进同一天，并按消息记 `by_msg[消息编号] = {mode, questions}`；`collect_answers` 给新回答多存一个 `questions`（它回复的那条消息问了什么），旧记录没有这个字段，读取不受影响。

## 综合判断、待办账本、学反馈（2026-10-15 加，开关 `skel/features.json`）

总纲和本人原话：知识库《个人记录整理·多线改造规划》5.1、5.2。`features.json` = `{"edit": false, "learn": false}`（10-19 晚起多一个 `judge`，默认 false，见下面「研判」，它不进 `features.load()` 的返回）；命令行 `--features edit,learn` 临时打开（understand.py、publish.py、learn.py、run_understand.py 都认；写进环境变量 `SKEL_FEATURES`，不改文件）。
**两个都关时一切照旧**：不跑 edit、不跑 learn、按旧格式发，priors 和 rules_learned.md 也不进提示词（common.md 末尾的 `{priors}` 为空，提示词和块缓存键和以前一字不差）。

```
edit（understand.py step_edit，skel/edit.py）
  输入  05_成稿.json 全部内容（成稿候选）+ 账本里这天或之前还 open、waiting 的事 + rules_learned.md 全文 + 本人补充（带当时问的问题）+ 常识（priors，在 common.md 里）
  输出  05b_综合.json / 05b_综合.md（threads 带 result 一句话结局、anchor 关键时刻；todos 带 status 未办|待确认|已办）；模型和强度在 llm_config.json 的 edit（10-18 起 opus，high）
  核对  skel/edit.py analyze：严重 = 问题挂在已办（decision.status=已办、折叠原因写已办已回复、账本里 done）或每天固定的事上、成稿里的决定待办在 05b 里没着落 → 带着问题清单重做一次（最多一次），
        还不行脚本修补（去掉那个问题；补回折叠的条目，写明「脚本补」）并记进 _meta.repairs；
        脚本能直接修的记 fixed（check 步再核时是幂等的，不会再出现）：quote 照候选恢复、去掉不存在的 ids、条目改挂 T0、问题超过 3 个只留 3 个；
        第二轮加的：问题问的是一条放出的待办 → 那条自动改成 status=待确认、show=false（由问题带出，不进「要你做的」，不再只报警告）；待确认却 show=true → 改成不放出；
        main 超过 5 件 → 多的降成 minor；问题的 thread 不存在或只是零散 → 按问题和各主线的文字相似度（含人名）挂到最像的那件事，认不出才挂 T0（about 对不上条目的问题留在它自己的 thread 上）。
        其余记 warn。check 步再核一遍，写进 06_check.json["edit"]
  失败  edit 调用失败不算理解失败（不改退出码，免得 run_understand.py 把整夜算成失败）：写 05b_综合.fail.json，publish 时退回旧格式，日志和 06_check.json 的 edit_fallback 写明
publish（skel/publish.py）开着 edit 且 05b 能用（存在、哈希和现在的成稿对得上、模式一致、核对通过）才走新格式，否则退回旧格式
  飞书（第二轮 10-15 改）  一句话 → 今天的事（只列 level=main，按关键时刻 anchor 排，每件一行「标题 时间 地点 和谁：result」，result 缺了才退回概述第一句；minor、routine 不进）
        → 要你做的（show=true 且 status 不是待确认，≤5 条，本人的在前、等对方的在后）→ 要你确认（≤3，每个前面带那件事的标题；存进 pushes.json by_msg，collect_answers 照旧收回）
        →「另有 N 条已折叠、M 件次要的事，在网页里」。2026-10-22 起默认完整版（publish.FEISHU_BUDGET=None，本人：正文不需要 600 字的限制）：不砍档、不硬截，多一节「定下的事」，待办、AI 代办、在等别人全列；只有显式给 budget 才按 publish.TRIM_LEVELS 一档档砍 result 以外的东西
        （待办的时间 → 地点 → 人 → 待办字数 → 待办条数），砍到第几档记进 result_<mode>.json 的 feishu_size
  知识库日页  一句话 → 主线（每件事的经过、放出的决定待办）→ 要你做 → 要你确认 → 折叠的细节（全部折叠的决定、待办，带折叠原因、出处、原话核对）→ 人 → 杂项 → 分小时 → 当天数据 → 原文
  网页  events 文件多存 threads、headline、ledger、shown、folded，顶层 decisions、todos 只放放出的；tl/view.py 顶部画竖向时间图，按 anchor（关键时刻）排：
        main 实心粗、minor 空心细、routine 只占一行灰字；每件事默认只显示标题、时间地点和谁、result、放出的决定待办的小标签、要确认的问题，概述和经过收进 details（main 展开、minor 收起），
        折叠的在 details 里再收一层「已折叠 N 条」。原来的决定和待办两张卡由它代替，其余各节（泳道图等）不变。skel["edit"] 存原始 05b，hourly 重建（from_prev）照旧保护
  --dry-run  新格式的事件文件和网页也写到 07_publish_dryrun/（不动正式的）；账本「会怎么改」写到 ledger_changes_<mode>.json/.md
账本（skel/ledger.py）
  存哪（2026-10-20 第 8 步后半）：缺省是旧路径 <理解目录>/_ledger.json（环境变量 SKEL_LEDGER 可直接换；不设就跟着 SKEL_UNDERSTAND_ROOT / TL_ROOT 走）。配了知识库（paths.vault）又跑过 skel/migrate_ledger.py 的话，
  正本在 <知识库>/data/todos/todos.jsonl（skel/todos.py 讲格式：第一行 _meta，其后一条一行，多 who_id / owner_id 两个名册编号；文本进 git，只由跑整理的那台电脑写），旧路径变成**镜像**：
  每次 save 正本后同步写一份旧格式（沙盒、一次性脚本、回滚到旧代码还认它；锁和 _feedback/tags.jsonl 也还在那个目录）。没配知识库 = 没有正本，一切照旧（新用户的缺省）。
  load / save 对外结构不变（who_id / owner_id 读出来去掉）。store_path() 决定读写哪份：SKEL_LEDGER > SKEL_TODOS=off（走旧路径）> SKEL_TODOS_FILE > 理解目录被换成隔离拷贝（走拷贝里的旧路径）> 正本在就用正本 > 旧路径；
  所以正本文件还没生成（没跑过 skel/migrate_ledger.py）时一切照旧，生成之后自动切过去。query.py 读正本（不需要数据目录在），--person / --q / --open 多一节「待办账本」；没有正本时不出这一节。
  条目 id、text、who、since、status（open/waiting/done/dropped）、thread、last_reported（"日期 noon|night"）、last_checked、history
  只有正式发布成功后才按 05b 的 ledger 更新（new 加、progress/done 更新、这次放出的记 last_reported；没变化只记 last_checked）；edit 给的账本条目和放出的 todo 配对不上时，脚本按文字相似配对或补一条
  已关闭（done、dropped）的条目 edit 不许改：它给的 progress、done 只在 history 记一笔（写明 edit 给了什么、想标成什么），status 和 closed 不动（2026-10-17 加；试运行里 edit 曾把本人标了「不用做了」的条目改成「已办」）。
  重开已关闭的条目只有本人明确说的两条路：learn_apply（反馈里说「还在等」）和网页标签（web_apply，含「撤销」）
learn（skel/learn.py，skel/prompts/learn.md）
  读 answers.jsonl 里 message_id 不在 理解/_learn/learned.jsonl 的回复（manual-* 也算；只应一声的跳过），带上当时问的问题、现有 priors、人物卡、作息、规矩，调 claude（learn，sonnet，medium）
  落盘  priors → profile.json；people → people.json（只追加或补字段，冲突进 conflicts）；rules → rules_learned.md + 知识库《内容标准》3.9 末尾；tasks → 账本（who=本人）；conflicts → _learn/conflicts.jsonl
  run_understand.py 在 understand 之前先 `learn.py --collect`（collect_answers 再学）；`learn.py --dry-run` 只出结果不落盘（存 _learn/dryrun/），和 --collect 一起用也不收飞书回复、不往 answers.jsonl 和 _learn/runs.jsonl 追加；
  `run_understand.py --dry-run` 干脆不跑 learn（日志写「试运行不学反馈」），试运行的日志写 `understand_<mode>.dryrun.log`，不追加正式的 `understand_<mode>.log`

#### 整套重跑（不动正式产物）
用拷贝出来的目录在 launchd 之外整套重跑一遍（验收、对照用）时设两个环境变量，**两个一起设**，`SKEL_UNDERSTAND_ROOT` 指向 `$SKEL_TL_ROOT/理解`：
- `SKEL_TL_ROOT`：`tl/core.py` 的 `TL_ROOT`（run_understand.py 的 `TL_ROOT` 同一个口径）。events、html、inbox、people.json、profile.json，以及 collect / view / coverage / status 读写的理解目录都跟着它走。
- `SKEL_UNDERSTAND_ROOT`：理解目录（`core.understand_root()`）。understand.py 的 `<日期>/` 工作目录、photos / material / recent、`tl/skel_narr.work_dir`（publish 的 `07_publish_dryrun/` 写在这下面）、
  账本 `_ledger.json`、`_learn/`、`_dispatch/queue.jsonl` 都认它；不设就是 `<TL_ROOT>/理解`。
- 只设 `SKEL_UNDERSTAND_ROOT` 不设 `SKEL_TL_ROOT`：理解目录里的东西隔开了，但 `tl.build`、`view`、`coverage`、`status`、`collect.conversations`、understand.py 读当天事实（`_learn/day_facts.jsonl`）仍读写正式的 events / html / 理解（这几处用 `TL_ROOT/理解`），所以整套重跑别只设一个。
- 仍要 `--skip pull,audio`（这两步写手机目录，不认这两个变量）；`events` 一步写 `TL_ROOT/events`，设了 `SKEL_TL_ROOT` 就写进拷贝里。地名缓存 `location/places.json` 在手机目录，内容没变就不再重写（tl/collect.py）。`SKEL_LEDGER`、`SKEL_DISPATCH_QUEUE` 还能单独覆盖账本、转告队列的路径。
- 账本路径（`skel/ledger.default_path()`）、`skel/learn.py` 的 `LEARN_DIR`、`PROFILE`、`PEOPLE`、`DISPATCH_QUEUE`、`skel/dispatch.QUEUE` 都是从这两个变量算出来的，不设时和以前一字不差。
```

### 10-16 凌晨第一次带综合判断的真跑修的三处
- 对话泳道是上一次成稿派生的（collect.conversations），以前进 compose 的事件流，compose 就引用 talk 编号而不是底下的人声段，发布重建时对话泳道一个都没出、5 个编号全丢。
  现在：understand.event_stream 不放「对话」（和「画面」一样）；collect.conversations 遇到 core 引用 talk 编号，换成快照里和它重叠的人声段、通话；skel_narr.match_events 对话泳道只看时间重叠、不看标题（标题就是 core 标题，每版都换说法）。
- ledger.plan_update 的「放宽配对」只认这次 edit 新加的条目（以前当天早些时候学反馈加的也算）；pair_todos 第二轮放宽只在同一个人之间（「本人：考虑买 32G/48G」被配给了「赵工：24G 预计 10-24 发货」）。
- capture_pull：App 主录（scratch/remote/app_rec_primary<后缀> 在）时，不再报「录音机没在录」「GPSLogger 没在记」。

- 10-16 09:15 补（整理会话）：`/api/status` 的「我的反馈」和条目标记也算飞书引用回复和会话里亲口说的（answers.jsonl 里 om_*、manual-*，页面标签写「飞书回复」「会话里说的」）；旧接口 `/api/feedback` 仍只给网页反馈。页面上的「问题」：回答原文里「」引了这个问题（相似度 ≥0.6），或飞书回复的那次推送只问了这一个，就标「已回答：…」，没被 learn 读过的显示「已收到」。起因：本人 08:35 在会话里答了 10-15 页上的 DGX 问题，页面上问题还挂着。

## 研判：每条待办先说清现在到哪了（2026-10-19 晚加，开关 `judge`，skel/judge.py、skel/prompts/judge.md、skel/prompts/edit_judge.md）

起因（本人 10-19 中午的两条纠正）：待办里列着「阿梅要预支几千元」，其实本人早上 07:41 已经回复了他；账本里挂着「帮王姐开电脑」，其实本人 10-15 当晚就办完了。
原因是 edit 只看成稿候选和账本文字，没人去读「本人后来回了没有」「这件事现在到哪了」。研判就补这一步：每条事项先判断现在到哪了，已了结的写结论，剩下的再给建议和判断。

**开关**：`features.json` 的 `judge`（和 edit 一起开才跑，`features.judge_on()`；`--features edit,judge` 临时打开；默认 false，本人验收后才改）。
**关着时一切照旧**：不跑这一步（`understand.py` 的步骤表里悄悄去掉）、edit 的提示词一字不差（`build_prompt(..., extra="")`）、05b、飞书、网页数据逐字一样；
`skel/test_judge.py` 和 `tools/identity_check.py` 对着 10-19 的真实数据证明过（edit 提示词、05b、06_check、飞书、网页 payload 逐字一样）。`features.load()` 仍只返回 edit、learn 两个键（旧测试和 run_understand 的 state 按这两个读），judge 用 `features.on("judge")`。

```
judge（understand.py step_judge，skel/judge.py）  compose 之后、edit 之前
  1 备材料（脚本，不调模型）  collect_items：05_成稿.json 的 todos（编号 C<序号>，从 0 数）+ 账本 open_items（编号照账本，如 L20261015-10）；
       不研判：由该会话找本人的（涉及花钱、承诺的除外）、营销短信和陌生来电、本人这几天已在网页打过标签的账本条目（记进 05a 的 skipped）。
       认人（people.json 加别名）和项目（writeback_map.json 加几个补充），对每个人：query.py 的行（近 30 天，≤12 行）、近 7 天微信原文最后几十条、day_facts 里提到他的；
       微信来源的候选待办带「来源消息」「后续消息」和「来源是不是本人自己发的（is me）」；账本事项带每天的记录和「N 天没有实质动静」。
       分组（并查集）：同一个人、同一个项目、候选和它配上的账本条目并成一组（牵连事项超过 HOT_KEY=8 的人或项目太泛，只给上下文不并组）；
       装包 ≈ PACK_CHARS=40000 字，组不拆开（一组自己超了才按事项拆，上下文重复），包间并行 ≤ PAR_PACKS=4；每包材料存 judge/<n>.material.md。材料里的密钥、长数字串（卡号、身份证号、订单号）打码（scrub、material.mask）；手机号、邮箱不打码（本人 2026-10-21）。
  2 研判（sonnet，high，工具 Read/Grep/Glob，timeout 1200，budget 3；llm_config.json 的 judge）  走 understand.ask（重试、JSON 重问、runs.jsonl、块缓存同一套）
       每条给：阶段（已了结｜本人已回复｜还剩｜等对方｜该关）、结论、还剩什么、建议 advice{do, why, basis[{src, quote}], ai_action}、判断 verdict（建议接受｜建议拒绝｜先等｜不用你管）、
       把握、账本事项的去留 keep（继续挂｜关掉｜到某天再提醒 + remind_on）和理由、same_as
       规矩（prompts/judge.md）：来源是本人自己发的先当结论；先看后续消息再下结论，拿不准就写把握低、不编；账本事项必须给去留，挂 3 天以上没动静的必须明确；
       advice 只给还剩本人要做的事，依据 quote 必须逐字抄自材料；借钱、付款、转账、承诺、账号：可以给建议，但标「你来定，AI 不会代办」
  3 规整（judge.norm_item / norm_pack）  枚举合法化；依据的原话不在这一包材料里的去掉并计数（basis_dropped），一条依据都核不了的 advice 标 basis_unverified、把握降成低；
       已了结、本人已回复、该关的不留建议；涉及钱、承诺、账号的建议标 owner_decides、补「你来定，AI 不会代办」、不留 ai_action；到某天再提醒的日期必须晚于当天，否则改成继续挂；
       漏了的事项不补（记在 missing）；一个包失败不影响别的包，全失败 = 05a_研判.fail.json，edit 完全照没有研判走
  输出  05a_研判.json（items、skipped、failed_packs、stats、usage；src_hash = 现在这份成稿的哈希，对不上 edit 不用）+ 05a_研判.md
edit（有研判结果时）
  提示词多两处：材料末尾「研判结果」一节（每条一行：编号｜阶段｜结论或建议的前 70 字｜判断｜去留｜同 X｜把握低，J.section_for_edit）和 prompts/edit_judge.md（怎么用：已了结的折叠、账本照去留、结论字段脚本挂、有新事实可推翻并写 judge_overrides）。edit 仍是 opus，不读研判读的那些上下文（贵）
  edit 之后脚本挂（J.attach，不让 opus 重写）：研判字段按候选序号（_meta.map.todos）和 ledger_id 挂到 05b 的 todos、ledger 条目上（norm_edit 对 judge 字段原样放行）；
       账本去留 关掉 → ledger 条目 change=done、status=done、show=false；到某天再提醒 → remind_on、show=false；
       已了结 / 本人已回复 / 该关、而 edit 还放出、又没写 judge_overrides 的待办 → 脚本改成不放出（折叠原因写研判结论，把握低的不动）；
       脚本改了什么、对不上的、推翻理由都记进 _meta.judge 和 issues（judge_forced 警告）；改了放不放之后重新核一遍 analyze/repair
  核对（check 步，06_check.json["judge"]）  依据的原话能在包材料里找到（understand.check_quote）；研判的账本去留真的落进了 05b 的 ledger（J.keep_landed）
账本  plan_update 把研判的 remind_on 落成条目的提醒日（op=remind；open_items 在这天之前不把它给 edit），到那天才再放出来
```

**要你做的怎么说（飞书，skel/publish.py advice_part）**：有 advice 的待办后面接「　→ 判断：半句建议」（`ADVICE_CAPS` 按 TRIM_LEVELS 的档限字数，高档不写；涉及钱的加（你来定）），有建议时多一行提示「回复「1 同意」或「1 不同意」」；
没有研判字段的待办什么都不加，没有任何建议时没有提示。仍守 600 字预算和 TRIM_LEVELS 的砍法。带建议的条目（序号 n、待办、建议、判断、judge_id、ledger_id、owner_decides）存进 `pushes.json` 的 `by_msg[消息编号].advice_items`（`push_md(..., extra=)`），
`collect_answers` 把它挂到本人引用回复的那条回答记录上（`advice_items`），learn 才知道「1 同意」是哪一条。

**网页（tl/view.py、tl/fbkit.py、tl/serve.py）**：待办下面有研判块（阶段徽标、结论或还剩、建议、理由、判断、把握低、依据可展开）；有建议的条目在「已办、不用做了、还在等、写一句」前多「同意建议」「不同意」两个标签（手机上 40px 高），
走原来的 `/api/tag`（`tag=同意建议|不同意建议`，带 `advice={do, verdict, stage, judge_id}`），记进 tags.jsonl 和 answers.jsonl，账本条目历史记一笔（change=agree|disagree，状态不变，可撤销）；
竖向时间图下面多一节「挂着的事」（研判过的账本条目：还剩、等对方、该关、本人已回复、已了结，带去留）。
每件事、每条决定待办问题旁边有一个小「引」按钮：把「〔阿梅约见·待办2：见面时定给阿梅…〕」这样的一段插进右边反馈框光标处，接着语音说意见；交反馈时 `refs=[{kind,label,text,thread,n,ledger_id}]`（label 还在文字里的才存，最多 30 条）和文字一起存进 answers.jsonl，learn 的提示词会列出每个标记指哪件事。
没有研判数据的页面不画研判块、挂着的事和投票标签；旧日页不变（页面上的「引」在能交反馈的页面上都有）。tl-serve 的 serve.py 改了要本人重启才生效。

**learn 怎么认同意、不同意（skel/learn.py）**：网页的 `同意建议|不同意建议` 标签和飞书回复里的「1 同意」「2 不同意」「全部同意」（数字必须是那次推送里带建议的序号）**不送模型**，脚本直接落：
存一条当天事实（「本人 10-19 同意了对待办「…」的建议：…」，写进 _learn/day_facts.jsonl，下一次整理的 cross/verify/compose/edit 都看得到）；飞书回复里条目带账本编号的，再给账本条目记一笔进展（状态不动；网页点的 serve 已经记过，不重记）；
同意了的建议本身是「过几天由 AI 发一条微信跟进」（05a_研判.json 里这条的 advice.ai_action：kind=微信跟进、有收件人和话、发送日不早于说这句话那天、不涉及钱承诺账号、判断不是建议拒绝）的，排一条 owner=AI 的待办走原来的派发（skel/dispatch.py）；
其余的同意只记成本人的决定，不代办。不同意只记。飞书回复除了表态还说了别的话（或那次推送还问了问题）的，别的话照常送模型拆，提示词里说明态度已另外记下。

**失败处理**：研判整步失败、某包失败，都只记日志和 05a_研判.fail.json，不改退出码，edit 按没有研判走（和旧流程完全一样）；`AgentPending`（方式 B）照常往上抛。

**跨来源事项归并（默认关闭）**。在隔离副本用 `--features edit,judge,matter_link` 试跑。先从当前轮已交的微信、逐句转写、电脑原料和本人反馈选证据。通话记录、位置、画面和通知只参加场景定位。归并调用无文件工具，一轮最多一次，失败沿用原流程。付诸出稿和账本的关联需要核对证据编号及逐字短引。截图、AI 回复、引用消息和录音转写单独出现时不自动关账。确认为同一义务时沿用既有 L 编号。有原话证据的新一轮用来源指纹幂等建条，并记录上一轮 L 编号。正式账本继续由 publish 在现有锁下更新。

## AI 代办：待办真的被办掉（2026-10-20 加，开关 `agent_todo`，skel/agent_todo.py、skel/prompts/judge_agent.md、skel/prompts/edit_judge_agent.md）

起因（本人 10-20）：研判只是把「现在到哪了、该怎么办」说给本人听，事情还是要本人去办。这一步让 AI 真的把能办的办掉：查资料、起草、备材料、定提醒，直接办；对外发消息，本人点同意才发。

**开关**：`features.json` 的 `agent_todo`（要和 `edit`、`judge` 一起开才算开，`features.agent_todo_on()`；`--features edit,judge,agent_todo` 临时打开；缺省关，本人验收后才改）。
**关着时一切照旧**：研判提示词一字不差（`understand.py` 里 `extra=fill(J.rules_for_judge(), …)` 关着是空串）、edit 提示词一字不差（`rules_for_edit` 不加 `edit_judge_agent.md`）、规整不加 owner、05b 没有 `agent` 键、事件文件没有 `agent`、
飞书和知识库日页逐字一样（AI 办的待办仍在「要你做的」里）、学反馈不上锁。`skel/test_agent_todo.py` 证明过；开着时全套测试（`SKEL_FEATURES=agent_todo python3 run_tests.py`）也全过。

```
研判（多一段 prompts/judge_agent.md，只在开着时拼进研判提示词）
  每条多一个 owner：本人｜AI｜对方｜无（下一步该谁动手）。owner=AI 时 advice.ai_action 必须写，kind 只有五种：
     查资料{question, scope}  起草{what, for_whom, brief}  准备{what}  提醒{when, text}   —— 不对外，AI 直接办（草稿只给本人自己用）
     发消息{to, channel(缺省微信), when, message, skip_if}                              —— 对外，本人点同意才发（旧的 kind=微信跟进 照认，等于发消息 + 微信）
  规整（judge.norm_item → agent_todo.norm_action，硬规则在代码里，不靠模型自觉）：
     涉及钱、对别人的承诺、账号安全（OWNER_RE）或项目和应用的发布上线、删除（agent_todo.RELEASE_RE）的，不许发消息，只许起草、准备、查资料、提醒，并标 owner_decides（「你来定，AI 不会代办」）；
     不认识的 kind、缺必要参数的（发消息缺收件人 / 话 / 日期，查资料缺问题，起草缺 what，提醒缺日期或话）、日期不晚于研判那天的，整条 ai_action 丢掉；
     风险判断看 text + do + why + ai_action 的所有字段（发出去的话本身也算）。最终 owner 由代码定（agent_owner）：阶段是已了结 / 本人已回复 / 该关 = 无；规整后还有 ai_action = AI；模型写 AI 或无、但没有可办的具体动作的，退回按阶段（等对方 = 对方，其余 = 本人）。
edit 之后（J.attach）
  owner=AI 且有 ai_action 的事项，另存成 05b 顶层 agent 行（id、kind_of、text、who、ledger_id、action、owner_decides、stage、do、why、verdict、judge）；候选和账本里同一件事（same_as）都归 AI 的只留账本那条。
  不依赖 edit 放不放（show/折叠）：交给 AI 的事不会因为 edit 折叠了就丢。待办上的 judge 字段多 owner，owner=对方 的前端归「在等别人」。
publish（skel/publish.py，plan_update 之后）
  A.land(账本, agent 行, day)：不对外的落进账本——已有账本条目的直接挂，候选待办没有账本条目就新建（thread「AI 代办」）；owner=AI、kind、action（带建议的模型 model：查资料和简单起草 haiku，涉及钱 / 要判断的起草和准备 sonnet）、
     owner_decides、judge_id，history 记「研判交给 AI」。提醒由脚本自己办：写 remind_on + prepared，不交给 AI。已经办过（有 prepared）、失败 MAX_FAILS=2 次、已关的不再接。
     对外的（发消息）不落账本：落了 dispatch 会在本人同意前就发。AI 代办的条目不进 open_items（不是本人的待办），进 scheduled_items（背景，写着「AI 在办」）。
  A.mark_reported：飞书写过的「已备好」「没办成」记上已报告，下次不重复写。
```

**谁去办（负责这一轮的会话，SKILL.md 里每轮跑一次）**：`python3 scripts/skel/agent_todo.py list [--day 日期] [--json]` 列出 ① AI 该做的不对外事项（编号、做法 + 参数、仅在分工时参考的模型建议、办完的命令），
涉及钱的标明「只准备，不动手」；② 对外的、本人还没表态的（「AI 不会自己发」）。办完：`agent_todo.py done <编号> --file 结果.md --summary 一句话`（结果复制到 `理解/_agent_todo/<编号>.md`，账本条目挂 `prepared{kind, summary, file, at}` + 历史；
查资料办完这件事就了结，起草 / 准备还要本人审、用，条目还给本人继续挂着，owner 去掉）；没办成：`agent_todo.py fail <编号> --note 原因`（`agent_fail`、`agent_fails`+1，owner 去掉）。

**同意之后马上发（快路径）**：网页点「同意建议」（`tl/serve.py` 的 `submit_tag` 存完标签之后），建议是对外发消息、不是 owner_decides、判断不是建议拒绝、不在 00:00–08:00（本人在睡），就后台起 `agent_todo.py fast-send`：
`learn.run_votes`（只处理纯表态，不调模型，同意了的发消息排成 owner=AI 的账本待办；学反馈整个过程上文件锁 `理解/_learn/.lock`，和整理开跑前的学反馈不会同时处理同一条表态）→ `dispatch.send_relays` → `dispatch.hand_over`。
夜里点的留到早上：`dispatch.py` 主流程开着时先跑 `run_votes` 再派发。`hand_over` 不碰不对外的 AI 代办（kind 是查资料 / 起草 / 准备 / 提醒的）；渠道不是微信的发消息没有自动发送的办法，草稿飞书发给本人、条目关掉。
`serve.py` 改了要本人重启 tl-serve 才生效。

**显示**（开着，事件文件有 `agent` 数组才有，没有这个键的页面一点痕迹都没有）：
- 飞书：「要你做的」只列本人要做的；后面多「AI 替你办」（等你同意的发消息写清发给谁、发什么，编号接在要你做的后面，回复「N 同意」就发；已备好 → 一句摘要；没办成 → 原因；在办）和「在等别人」（owner=对方），按 TRIM_LEVELS 的档限条数和字数，放不下的记进最后一行「另有 N 条…」。
- 知识库日页：多「## AI 替你办」「## 在等别人」两节，不限字数，已备好写全摘要和结果文件位置。
- 网页：竖向时间图下面多「AI 替你办」「在等别人」两块（在「挂着的事」上面）；各件事下面不再重复列这两类待办；发消息的卡写清发给谁、发什么、点「同意建议」才发（不对外的没有同意按钮）；
  状态接口（`tl/status.py`）补徽标「AI 在办」「AI 已备好」（note=一句摘要，`agent_text`=结果全文，网页可展开看，只读 `理解/_agent_todo/` 里的文件，最多 6000 字）「AI 没办成」。`tl/pageitems.py` 按同样的顺序编号（本人的待办 → AI 替你办 → 在等别人），「第几个」对得上。

**已知的边界**：① 研判里「交给 AI」的事项（交给别的会话去办的）没有对应的转告 kind，目前按「准备」处理；② 风险判断沿用研判的 OWNER_RE，宽（「答应」「账号」等字眼都算），宁可多拦；
③ 研判是模型输出，owner 和 ai_action 的取舍每次跑会有出入（硬规则不会）；④ 快路径只在 tl-serve 重启后生效，且依赖 05a_研判.json 里还留着那条 advice.ai_action。

## 发布前对账：不再把本人已经办完、答过的事推给他（2026-10-20 加，开关 `reconcile`，skel/reconcile.py、skel/prompts/reconcile.md）

**为什么**：整理用的材料在某个时刻截止（中午的电脑线是 12:28 的旧包，夜版以次日 0 点为界），截止之后到发布这一刻，本人已经在网页、飞书里答了，已经对电脑上的 AI 说了「不用了」，别的会话已经把事办完（提交、上线、关单），整理看不到就照样推。调查见 `.scratch/why-ask-1020/报告.md`（88 条里 32 条是「答案在，可是那一步拿不到」）。

**位置**：`publish.py` 里，综合判断（05b）读进来之后、重建网页和渲染飞书之前（`maybe_reconcile`）；也能单独跑 `python3 skel/reconcile.py <日期> --mode noon|night [--asof ...]`（只读，结果写 `05c_对账.json` / `.md`，隔离环境里才能不带 `--out`）。**开关**：`features.json` 的 `reconcile`（缺省关，和 `edit` 一起开才算开；`--features edit,reconcile` 临时开）。关着：publish 不导入对账模块，飞书、网页、日页、账本逐字和以前一样。

**一步一函数**：collect（放出的本人待办、要确认的问题、研判里「还剩」的挂着的事）→ windows（每个来源从哪个时刻算「截止之后」：电脑线 = 电脑线覆盖说明里这次交付的截止，微信 = 微信线覆盖说明，回复和账本 = 这一轮材料截止；读到现在）→ gather（answers.jsonl 里截止之后的回复、复用 pcline/chat.py 读电脑上本人对 AI 说的话和 AI 每轮最后的回复、微信原料里本人发出的话、账本现在的状态、事件单 / 会话 / 本机配置（judge_probe））→ shortlist（关键词和人名粗筛，每条只留最相关的几条，会话标题和微信联系人名也算）→ haiku 一批 6 条逐条判「已办 / 已回答（带答案）/ 不用做了 / 仍要本人」→ check（证据原话必须在证据原文里逐字找得到；只有 AI 的话作依据要「高」）→ decide → apply_edit（页面）→ 发布成功后 apply_ledger（账本）。

**怎么处理**：判了结的不再放进「要你做的」「要你确认」，飞书多一小节「已对上账」（一行一条：结果、时刻、来源），网页「挂着的事」改成已了结 / 本人已回复并写依据，日页多「## 已了结（对账）」；账本：已办 → done、不用做了 → dropped（history 记 mode=reconcile 和依据），已回答只记备注。**钱、对外承诺、账号、凭证**（`judge.OWNER_RE`）：账本状态永远不自动改；本人亲口说的，页面上收起来，只有 AI 的话作依据的只加一句「请你确认」、不收起来。
**出错降级**：读证据、调模型、解析、整个对账抛异常，都只记日志、写 `05c_对账.fail.json`，原样发布（先在 edit 的副本上改，整个成功才换回来）；一批失败，这批的条目照常推。
**已知的边界**：见 `.scratch/step4-reconcile/说明.md`（微信原料要等 12:30 / 0:40 才有、事件单和本机配置读的是「现在」的状态、问题含几问只答了一部分时会被一起收起来）。

## 钱表自动写：每晚把新的转账补进 data/money/money.jsonl（2026-10-20 第 8 步加，开关 `money_write`，缺省关，skel/sms_money.py、skel/prompts/money_for.md）

缺省关、要先准备：配知识库（`paths.vault`）；在 `<知识库>/data/accounts/accounts.jsonl` 登记自己的银行卡（尾号）、电费户、话费账户，名册里有本人（`p-0001`）；再把 `skel/features.json` 的 `money_write` 改成 `true`（临时试一次用 `--features money_write`）。
没配知识库、没有这些表时脚本说明原因、退出码 2，整理不受影响。

位置：run_understand.py 夜里（night）整天那次，writeback 之后；中午那次不跑，--dry-run 不跑，隔离目录（SKEL_TL_ROOT / SKEL_UNDERSTAND_ROOT）没给 SKEL_MONEY_DIR 不跑。命令 `skel/sms_money.py --day <日> --back 1 --write [--llm]`，超时 15 分钟，失败只记日志；退出码 3（校验不过、表本身有 ERROR、卡不在账户表）发一条提醒。
两层：脚本填 id、日期、时间、金额、方向、对方、状态、证据；用途（for）先脚本线索（账户表、转账备注、当天整理 05b_综合.json 里同金额又对得上人或时刻的那一句），找不到写「不详」、把握「低」；
开关 `money_llm` 开着时再让 haiku 补 for/event，必须带出处原话（原话在给它的材料里逐字找得到），金额、方向、对方、状态模型改不了。
来源：手机短信（工行 95588、中行 95566、国网 95598、移动 10086、电信 10001、其他签名的「充值/缴费/支付成功」）和微信私聊里 kind=transfer 的转账消息；银行短信写着「微信转账」又对得上一笔本人付出的微信转账（金额相等、相差 ≤ 5 分钟）合成一行，证据两边都留；
先进后出、金额相等、30 分钟内的两笔记「转交」并互相 related。去重按「同日、同金额、同方向、±5 分钟、对方不冲突」和表里已有的转账行比，重跑不多写。
写入：现有表 + 新行用 skel/money.py 同一套校验，有 ERROR 的新行（连同关联行）不写，表本身有 ERROR 一行不写；追加写（旧字节原样在前）、临时文件 + os.replace、写前确认文件没被改过、写后回读；设了 `SKEL_MONEY_READONLY=1` 就只算不写（想让另一台只读的电脑跑时用）。
不改旧行：前一天只发起、今天才收款的，报告里建议「M… 可改为已付」。--back 1 的前一天只补「银行短信写着微信转账、上一轮因为微信原料没交到而等着」的那一种。报告：<时间线>/写回/钱/<日>.md。测试：skel/test_sms_money.py。

## 人物近况：别人的近况写进人物页，日页「## 人」链到人物页（2026-10-22 加，开关 `person_facts`，默认关，skel/writeback.py、skel/prompts/writeback_facts.md）

位置：写回（writeback.py）里，在 D/L 归属之后、写页之前；开关关（features.json 没有这个键 = 关）时写回的页面、state、报告和没有这个功能时逐字节一样（金标准是改前代码的运行指纹，见 test_writeback.test_facts_off_identical）。
做什么：每个处理到的天（有 07_published_night.json），把四路材料 + 这天已写回的 D/L 一起交给模型（`llm.run("writeback_facts")`，llm_config.json 同名一步，sonnet high；**每天 1 次、所有人一起问**），挑「三个月后翻他的人物页还值得知道」的、关于别人的事实。
健康只写严重的、长期的、会影响安排的；一过性的小病小痛、吃了什么、当天心情不写（提示词里写死，2026-10-22 本人要求）。
材料四路：①②整理出来的转述（kind=sum）：05b 综合的 threads / misc / people，微信逐人摘要（`<个人记录>/微信/摘要/<日>.md` 的「## 逐人」每个小节，只留时间和对象、发生了什么、出现的人、拿不准的地方）；
③④原话（kind=raw）：微信原始消息（`<个人记录>/微信/原料/<日>/chats/*.json`，私聊 + 本人说过话的群，去广告会话和文件传输助手，只取文字、语音转写、引用回复，一条 ≤400 字、一个会话 ≤5000 字、总共 ≤20000 字）、
录音转写（`理解/<日>/blocks/B*.material.md` 里 05b「录音里认出的人」把握是确定/大概、且是和某个人对话的窗口，去掉 media 外放句子，总共 ≤9000 字按需要分给各窗口、一个窗口 ≤3000 字；窗口放不下怎么挑见下面「长录音挑片段」）。哪一路的文件不在就跳过那一路、记一笔，不整个停。
**quote 先在原话里核（2026-10-22 本人要求：原话必须是原话）**：整理出来的摘要是整理的人写的转述，不是对方说的话，不能当「原话」引。微信原始消息、录音转写里逐字找到 → 证据列 `[[D 个人记录]] 微信 HH:MM「原话前 20 字」`，时刻取那条消息、那句转写的时刻（代码取，不用模型报的）；
原话里找不到、只在摘要里找到 → 这条照样写（事实是整理得出的），但证据列不加「」，写 `[[D 个人记录]] 微信 HH:MM（据整理摘要）`；两边都找不到 → 丢。证据列都标来源词（微信/录音/电脑）。同一个人连发的几条微信、录音里同一说话人号连着的几句拼成一个单元，quote 可以连着引，不能隔着别人拼。
模型只管挑，**代码核对**（`Run.check_facts`）：person 在人名清单里且认得出唯一一页主页｜类别只能 状态/承诺/付款/风险/其他｜text 无省略号、≤160 字｜quote 在材料里逐字找得到（`qnorm` 忽略空白、标点、全半角、大小写；存的是材料里的原样片段）、≥6 个字｜
和当天 D/L 相似度 ≥ 0.6 丢｜和同一个人页近 30 天更早的 F 行相似度 ≥ 0.7 丢（同一件事又说一遍不再写）｜同一页同一段原文只写一次｜每人每天 ≤ 4 条｜原文所在的会话或小节里没出现这个人的名字或别名 → 照写但记「核对提示」。
写到：那个人人物页的事件账本块，行编号 F<YYYYMMDD>-<序号>（核对后只数要写的，按时刻排），状态列「近况」（confidence 大概 → 「近况（大概）」），行尾 <!--pr:F…-->；F 记录和 D/L 同放 state["records"]（kind = fact），upsert / 删除 / 未写成功重试 / 月归档走同一套；
「现在」块多一段「近况」（30 天内最多 3 条）。模型结果按「日期 + 材料指纹 + 提示词指纹」缓存在 state["fact_cache"]（原始结果，每次重新核对）；这天调用失败：旧 F 行留着，state["fact_days"][日].incomplete，下个晚上一起补，最多 3 个晚上。
日页：这天对上的人物页（D、L、F + 微信逐人认得出主页的）一行链接写进日页「## 人」标题下面的 `<!-- personal-record:people-links:start/end -->` 块；日页由 publish 整页覆盖写，publish 重发后块会丢，补跑 `writeback --day` 那天。
**没有人物页的人（2026-10-22 第三轮，开关 `auto_person` 开着）**：10-16 补写报告里「核对时被丢」的两条——卫秋成（名册 p-0172 有、没主页）、与时同行（p-0169 同）——不再丢。照 D/L「没对上的人」同一套规矩（`Run.fact_auto_plan`，复用 `auto_name_problem`、`auto_page_for`、`auto_apply`）：
① 名册里有他、缺主页 → 这条近况核对过关后建最简主页、回填名册 wiki_main，再写 F 行；② 名册里也没有、但在人名清单里（人物卡、微信人名对照、页名）、名字像人名、**而且这条近况是「原文核到」的**（只在整理摘要里有的不为它新建，记「不为它新建名册条目和主页」）→ 新增名册条目（p-编号顺延、status 待确认、sources.created 写「人物近况里出现」）、建主页、写 F 行；
③ 名字不像人名（带群、公司、平台……）、命中多页、名册里对到多个人、名册里是本人/系统、页已是别人的 → 照旧丢并记问题（问题里多一句「auto_person 没建：原因」）。模型给的名字不在人名清单里的仍然丢（清单外的名字不新建）。
顺序：`check_facts` 只做核对、给通过的近况标上方案（`auto`）；`fact_auto` 在编号排好之后、写行之前真做（按页合并，一个人一次）；做失败的这个人这天的近况整条丢（记问题），已经建好的页和名册条目不回滚；成功后重读名册和人物页索引。F 行的主体直接按计划的页名写链接。
预演：不建页、不写名册；`self.virtual` 里放一份虚拟的新页（`guarded_edit(virtual=)`），预演产物里看得到整页和 F 行；报告「人物名册自动补齐」写「将会…」，预演里 D/L 已经为同一个人记过的合并成一条。开关关 = 和以前一样丢，报告和问题清单逐字一样。

**长录音挑片段（同一轮）**：10-16 茶话会 781 句只给了开头 19 句。现在（`pick_rec_lines`）窗口放得下就全给（格式和以前一字不差，缓存键不变）；放不下不再从开头截：
线索三类——步骤（05b threads 的 steps 时刻，只取事件的 who 和窗口认出的人对得上、时刻落在窗口里的；前 3 后 6 句）、人名（句子里提到人名清单里的名字/别名；前 1 后 2 句）、自述（自我介绍、工作收入、家人、搬家出差这类话；强的「我叫、大家好、担任、我在…工作」先于弱的）；
三类按 2:1:1 分剩下的字数，哪类没有线索份额让给后面的；同一类放不下就按黄金分割序铺开取（不挤在开头）；一个线索都没有就开头、中段、结尾各取一处；最后每段两头轮流补满。片段之间写「……（此处省略 N 句）」，窗口开头写「共 N 句，只给了和人有关的 M 句……引用的话不能跨过省略处」。
分字数（`rec_allocate`）：从小到大分，每个窗口 = min(自己要的, 3000, 剩下的平均数)，不到 800 字的按 800；下限撑过总数时从最后面的窗口开始整个不给。**核对 quote 用的单元是整个窗口的全文**（不受给模型的长度限制），所以模型引的话只要是窗口里真有的、连续的就核得到。
报告「问题」里每个被挑过的窗口一条：共多少句多少字、给了几句几字几段、每段的时刻和理由（步骤 10:05「…」/ 提到「…」/ 自述 / 开头中段结尾）、其余多少句没给。10-16～10-21 实测：茶话会给了 32 句 6 段；窗口里没有线索的退到开头中段结尾。
已知局限：自述的词表是启发式的（会带进一些不相干的「现在做」「孩子」），但每类有字数份额、铺开取，最坏是浪费一点字数；人名线索会被常用词做的别名带偏（别名「宋词」）。

消费方：query.py 把 F 行记为「其他」（不当决定也不当待办）；`scripts/check_owners.py` 的 PR_ID 要认 F、写入者归属表 F5 / F9 要补（见 2026-10-22 REPORT）。测试：skel/test_writeback.py 的 test_facts_*、test_daypage_links。

## 人物页「档案」块：正本表里关于他的固定信息摆在人物页上（2026-10-22 第三轮，开关 `person_profile`，默认关，skel/writeback.py）

为什么：别的会话打开某人的人物页，该能看到名册、钱表、账户表里关于他的固定信息，不用再另查（`query.py --person`）。不依赖 `person_facts`，单独开关。
位置：人物页「现在」块后面紧接一块 `<!-- personal-record:profile:start/end -->`（`BLOCK_NAMES` 加了 `profile`，所以块外指纹、标记配对检查对它同样管用）；页上没有「现在」块（只是钱表里有他、写回没写过他的页）就放在「现在」块本来的位置（第一个 `## ` 标题前，没有就页尾）。
内容（`profile_block`，纯函数）：编号、名字｜别名（去重、去掉和名字一样的，≤5 个，多的写「共 N 个，其余见名册」）｜和本人的关系（名册 relation，有才写，>200 字在标点处断开写「（节选，全文见名册）」）｜
钱：他和本人之间（一头是他、一头是 p-0001）近 90 天的往来，没办完的（待付/未定/约定）不受天数限制，新的在上，最多 8 笔，每笔一行就是 `money.money_line`（M 编号｜日期时刻｜谁→谁｜金额｜状态｜为了｜关联｜把握），多了写「另有 N 笔，用 query.py 查（…--person 名字）」，和第三方的往来不列｜
账户：他是户主、使用者或出钱的（`money.account_line`：A 编号｜类别｜名字｜户主/使用/出钱 名字｜标识｜状态｜续期；标识按表里的写法，卡只有尾号，11 位以上连续数字已遮，13 位 510 开头的国网户号和手机号放行）。没有数据的项不写。
对象：state 里已有我们写回块的人物页（名册里有拥有这页的人才出块：`Registry.person_of_page`）＋ 名册里有、钱表或账户表里有他的行、页已存在的人（`apply_profiles`，不新建页、不写别的块）。没有名册、人是本人/系统、页不在名册里：不出块，以前写过的块删掉。
state["profile_pages"] 记着哪些页有档案块（数据没了回头删块用；某页写失败下一晚还会处理）；开关关着不加这个键。敏感值：每行再扫一遍 `scrub`（手机号、邮箱原样，密码、验证码、身份证号、长卡号换成「（敏感值不写）」并记问题）。
钱表和账户表读 `<知识库>/data/money/money.jsonl`、`data/accounts/accounts.jsonl`（`money.read_tables(vault)`；`SKEL_MONEY=off` 当没有，块里只有名册部分，报告说一声）。预演：只算不写，预演产物里有块，报告「人物档案块」一节写「将会」。
开关关 = 页面、state、报告和改前代码逐字节一样（`test_profile_off_identical`，金标准是改前的 writeback.py 在同一套假世界上跑出来的指纹）；关掉以后页上已有的块原样留着，不删不改。
**上线前要补的**（不在这一轮的代码里）：`scripts/check_owners.py` 的 `BLOCK_RE` 只认 now/ledger/recent7，要加 profile；写入者归属表 F5 加一行「profile 块」；`query.py` 的 `MARK_LINE` 同。档案块里的 `M…`/`A…` 行不带 `<!--pr:-->`，不会被事件索引、query 当事件读（测过）。

## 连续性：整理时参考前几天的结论、总览页「最近 7 天」和每周周报（2026-10-16 加）

本人 10-16 10:50：「总览那里要有连续性的理解，今天的整理要和前面的一些信息做联合推理，但是只参考一些结论结果，细节可能就没那么重要了；总览那里可以有周报。」「聊天比较多的人，后面你可以提醒一下建立声纹。」
所以做两样：整理一天时带上前几天的**结论**（不带细节）；每晚出一份「最近 7 天」放在总览页顶上，周日那天另存成周报。

### 1 整理时参考前几天的结论（skel/recent.py）
- **为什么**：以前每天的综合判断只看当天材料加账本，同一件事跨天的进展、前几天定过的事今天有没有变，模型不知道，只能靠账本里的零碎条目。
- **怎么做**：`recent.recent_text(day)` 读 day 之前最多 7 天的 `理解/<日>/05b_综合.json`，每天一段：一句话（headline）、main 级的事（标题、时间、和谁、result 一句）、放出来的决定（show=true 的，text 和 status）。
  没有 05b 的天跳过；05b 是中午版（有 cutoff）的标「只到 13:00」。
  **2026-10-17 带得更多**（本人 10-16 16:58：「光是结论会不会少了？……比如说待办事项、注意事项、发生了什么？这种其实并不消耗 token，只要不把原始的内容发一起看的话应该还好吧。」）：每天除了上面这些，再带
  ① 发生了什么：事的概述（summary）接在 result 后面，加上地点；次要的事（minor）也带，行首标「（次要）」；
  ② 待办（`待办[种类·状态]：谁：text（时间；当时放到本人面前 / 当时折叠、没放到本人面前，原因：…）`）：**只带账本里没有的**（见下面「不重复」）；
  ③ 注意事项：「当天问了本人：问题（答案会改变：…）」和「备注：杂项」。
  仍然**不带原文**：steps、quote、src、ids、people、账本字段、固定的事（routine）、零散（T0，「不属于哪件事的零碎条目」）、折叠的决定。夹在有结果的日子中间、没有 05b 的空档，末尾写一行「（12-18、12-17 没有整理结果，不是没发生事）」。
  **近的天多、远的天少**（`recent.TIERS`，按距今第几天）：昨天、前天全带（档 0）；第 3–5 天档 1 = main 的事（带概述）、放出的决定、账本里没有的放出的待办（不带次要的事、折叠的待办、问题、备注）；第 6、7 天档 2 = 第一版的结论。
  上限 3000 → **12000 字**（`recent.LIMIT`）：超了先让最早的天再降一档，再不够才整天整天地砍最早的；只剩最近一天还超就从它末尾一行一行砍，不在半句里截断；空档那一行的字数算在上限里。
- **不重复（先查过 edit 材料里已经有什么）**：待办账本里的事，edit 已经另外喂了三节——「挂着的事」（open、waiting，带编号和最近动静）、「最近本人说办了、不用办了的」（3 天内关掉的）、「已经安排好的」（AI 代办、提醒日没到的），状态是账本现在的；
  前几天 05b 里的待办是当天的快照，会过时（比如 10-15 放出的「10-16 早验收 ep87–90」账本里已经办完）。所以 recent 里的待办只带**账本里没有的**：`ledger_id` 对得上账本，或文字和任何一条账本条目相似度 ≥ 0.5（`SIM_LEDGER`，用 `ledger.sim`，办完关掉的也算有），就不带。
  剩下的主要是折叠了没进账本的（已办、由该会话找本人、对方在做……），让 edit 知道「这件事前几天已经看过、为什么没放出」。账本读不出来就不去重，待办照带。decisions 和事的经过不在账本里，照常带。
- **接在哪**：`understand._edit` 的材料末尾多一节，标题「前几天的主线和结论（只作背景：把今天的事和前几天连起来判断，比如同一件事今天有什么进展、之前定的事今天有没有变；不要把前几天的事当成今天发生的写进来）」（`understand.recent_section`）。
  前几天一天都没有可用的 05b，或读失败，就不加这一节（提示词和以前一字不差，读失败只记日志）。`prompts/edit.md` 新加「五、接上前几天的主线」：只作背景、不当成今天的事；今天是前几天某件事的后续就在 result 里写「接 10-15 的账号费用：…」，
  前几天定过的事今天有变化就写「之前定的是 A，今天变成 B」，没变化不重复放出。edit 没有缓存，提示词一改立刻生效；block 的缓存不受影响（common.md 没动）。
  2026-10-17 起「五」里多写了新带内容怎么用：待办只是背景（写着「当时折叠」的、同一件事今天没变化仍折叠，fold_reason 写「前几天已折叠，今天没变化」）、当天问过的问题（本人答过的不再问，没答又没新情况的不重复问）、备注只帮认人认事。
- 费用：第一版只多约 1000–3000 字输入；第二版 10-17 的情况（前三天）约 6300 字，七天满了约 10000 字左右，edit 的提示词本来约 3.5 万字，多一两成，约多一两分钱。
- 测试：`skel/test_recent.py`（带什么不带什么、账本去重、档位、上限、空档、接进 edit 的材料和提示词）；`skel/test_weekly.py` 里 recent 的几条按第二版改过。

### 2 总览页的「最近 7 天」和每周周报（skel/weekly.py、skel/prompts/weekly.md）
`python3 skel/weekly.py [--end YYYY-MM-DD] [--dry-run] [--show-prompt]`，end 默认昨天。
- **读什么**：end 往前 7 天（含 end）每天的 05b_综合.json（没有的天跳过，提示词里写明哪几天没有、不是没发生事）、待办账本（`ledger_view`：这周新开的、办完或不用做了的、还挂着要本人处理的、在等别人的、已安排好的 = AI 代办或提醒日没到；
  用账本现在的状态，end 之后才办完的不算挂着）、脚本数出来的「这周出现的人」（只看 thread 的 who，去掉本人、电脑 AI、群、泛称）。每天只带结论（一句话、main 事的 result 和 summary、minor 事的 result、放出的决定和待办），不带 steps 和原文。
- **调模型**：一次，`llm_config.json` 的 `weekly` 步（sonnet、medium、不给工具、超时 600 秒、1 美元），`prompts/weekly.md`（接 common.md 的精神，尤其第 8 条：每条单独读也懂的完整的话，不用「…」截断，不只报条数）。
  输出 JSON：summary（一句总括）、decided（这周定了什么）、progress（各件事这周的进展，跨天串起来，带 state：推进中/已落定/卡住/搁置）、pending（还挂着要本人处理）、waiting（在等谁）、people（往来多的人和为了什么事，天数以脚本数的为准）、ahead（下周要留意）；
  `norm_weekly` 规整（类型、空条目、条数上限，按条截不截句子），以「…」结尾的字段记警告。调用失败（出错、两次不是合法 JSON）抛错、退出码 1，**不动已有的 rolling.json**。
- **聊得多但没声纹的人（脚本算，不交给模型）**：过去 14 天里，某人出现在带当面对话或通话来源的事里——thread 的 ids 里有 `talk*`（对话），或 `tel*` 且 events 里那条是通话（kind=call，30 秒以上；短信、响一声的不算）——按天数算，同一天多件事只算一天；
  ≥3 天且 people.json 里没有声纹（名字、aliases、转写常错写、微信昵称都对一遍；voiceprint 是名字字符串才算有）就出「建议给 X 建声纹：最近 14 天有 N 天当面或电话聊过」。
  人名先取 events/<日>.json 里那条对话或通话自己记的对方（talk 的 meta.who、通话的 meta.name），没有才取 thread 的 who（所以「老陈、赵工」那件事里只有老陈当面谈、赵工在微信里，不会把赵工算进去）；events 里找不到那条（缺文件、编号对不上，比如 10-14 的旧编号）就只认 `talk*`、按 thread 的 who 算。
  本人、电脑 AI、群名（含「群」或「」）、对方/朋友这类泛称不算。结果存进 rolling.json 的 `voiceprint_suggest`，总览页显示在「最近 7 天」最后一节。
- **存哪**：`理解/_weekly/rolling.json`（最近 7 天，每晚覆盖）；`理解/_weekly/runs.jsonl`（每次调用一行：模型、秒数、token、费用）。end 是周日（周一凌晨整理的就是周日）时，另存 `理解/_weekly/<ISO 年>-W<周>.json` 和 `.md`（覆盖周一到周日，内容和当晚的 rolling 一样、kind=weekly，不另外调模型）。
- **什么时候跑**：`run_understand.py` 的 night 模式，publish 成功之后（不是 --dry-run；在 dispatch 之后）跑 `weekly.py --end <那天>`，超时 10 分钟；失败只记日志（「最近 7 天（周报）没出成」），不算整次整理失败，也不发提醒；总览页保留上一次的。noon 不跑。`--skip weekly` 可跳过。
- **出页面**：weekly.py 写完自己调 `view.write_index()`：只读 `events/*.json` 现成的数据重出 `html/index.html`，不重建任何一天的事件、不碰日页。以后任何一次重出总览页（`view.write`）都会读 rolling.json，所以这一块不会被覆盖掉。
- **显示**（`tl/view.py` 的 `_weekly_block`，`render_index` 在待办汇总上面加）：「最近 7 天」卡片：总括（粗体）→ 这周定了什么 → 各件事的进展 → 还挂着要你处理 → 在等别人 → 下周要留意 → 往来多的人 → 建议建声纹，每一节是可折叠的 `<details>`，**默认折起**，只显示「节名 · 条数」，点了再展开（本人 10-16：默认全展开手机上约 3.5 屏太长；折起后手机上这块约半屏，头部和总括那一句照常显示），文字全文不截断；
  卡片下面一个折叠的「往期周报」，展开是每份周报（`_weekly/*-W*.json`，新的在前，各自再展开看正文）；没有周报时写「还没有往期周报」。
  **没有 rolling.json（或坏了、缺起止日期）时这一块不显示，CSS 也不加，页面和以前一字不差**（test_weekly 里和改之前的 view.py 逐字对比过）。
  这一块里没有 `li[data-n]`、没有 `id=tdr`，payload 也没变：总览页待办汇总的序号、反馈标记、`tl/pageitems.page_items("index")` 的快照不受影响。
- **费用**：一次 sonnet medium，提示词约 8000 字，10-15 补跑实测 $0.058、18 秒；每晚一次，一个月不到两美元。
- 测试：`skel/test_weekly.py`（recent 只含结论、长度上限、没有 05b 的天跳过；weekly 的数据收集、声纹建议的计数和排除、存盘、周日归档、失败不动旧文件；render_index 没有 rolling.json 时和改之前一字不差、有时的位置和内容、待办快照不变、write_index 不碰日页）。

## 2026-10-21 流水线机制修补（7 条，来自 10-20 那天的真实数据）

每条都有先在旧代码上失败的测试（`run_tests.py` 自动跑）。起因、证据见当时的交付说明；这里只记实现落在哪。

1. **不自动关**（`judge.no_auto_close` / `judge.attach`，测试 `test_judge.t_no_auto_close`）：研判对账本事项写了「涉及钱、对别人的承诺或账号，把握不到高，不自动关」（或 `close_suggested`、或「靠会话记录判的了结……不自动关」）时，
   edit 无论有没有写 `judge_overrides`，都不能把它标成 done / dropped——attach 把它改成 `change=progress`、`status` 留空（账本里原来是什么就是什么），note 加一句原因，`_meta.judge.blocked` 和 issues（`judge_close_blocked`）留痕。edit_judge.md 第 6 条同步说明。
2. **隐藏条目也算已有**（`ledger.find_hidden_dup`，用在 `plan_update.find_similar`、`agent_todo._find_carrier`、`ledger_gate.find_existing`、`ledger.find_dup_task`；测试 `test_hidden_dup`）：提醒日没到（open_items 不给 edit）或交给 AI 办了的挂着条目，
   文字相似 ≥ 0.6 就认成同一件事（原来 0.75），同一个提醒日 / 同一所属事件加同一个人的旁证时 ≥ 0.5。10-20 的 L20261019-14 和研判新建的 L20261020-11 相似 0.73。
3. **本人更正待办内容时回写 text**（`ledger.text_fix` / `learn_apply`、`learn.norm_result`、`learn.tag_item_lines`、learn.md 的 `new_text` 字段；测试 `test_learn_textfix`）：网页「写一句」的那句话明显是在更正这条待办的内容，模型给 `new_text`（改正后的整句），
   满足「非空、不一样、和原文字像（≥0.35）、不超长、quote 是本人原话的逐字片段」才改；旧文字进 history（`text_before`）；拿不准不改。网页标签的 ledger 变更原来一律丢，现在只放行这一种（强制 progress、目标是打标签的那条）。
4. **写回认人去括号**（`writeback.clean_who`；测试 `test_writeback.test_who_bracket_qualifier`）：待办 who 里表示不确定的括号（「阿梅（大概）」）认人前去掉；身份备注括号（「张三（客户）」）不动。
5. **飞书硬截**（`publish.hard_cut` / `cut(hard=)` / `feishu_markdown_edit` 的第二遍；测试 `test_feishu_budget`）：走完 10 档仍超预算且有「AI 替你办」「在等别人」的长句收不住标点时，整套档位再走一遍，这些行硬截到该档上限（「…」算进上限）。
   另：「已备好」的摘要里 ≥2 个不同的 3 位以上数字本人当天自己的话（answers.jsonl）里都说过，就不再列（记上已报告，report 写 `said_skipped`）。
6. **渠道**（prompts：judge.md 第 13 条、judge_agent.md、edit_judge_agent.md、compose.md；代码：`agent_todo.channel_problem` / `norm_action`；测试 `test_channel`）：飞书只发得到本人和公司内的人；公司外的人走平时聊天渠道（多半是微信）；「提醒我」的对象是本人。
   代码里发消息的渠道是飞书、收件人不是本人也不是名册里 relation 写着合伙人 / 同事 / 同在公司的人，丢掉这条动作，原因记进 05a 的 `ai_action_dropped`。
7. **自查找先例**（prompts/selfcheck.md、`selfcheck.where_text`；测试 `test_selfcheck.t_credential_precedent`）：凭证、密码类不去读存凭证的页（页里有明文），和所有问题一样先找同一天同一类事本人已经表过态的话，猜测和先例一致并附原话。
