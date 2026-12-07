# Daily Pilot：配置说明（给新人）

「这台机器、这个人」的部分都集中在一份本机配置里，换电脑、换人只改配置，不改代码和提示词。读配置的是 `scripts/prconfig.py`（只用标准库）。

**缺省值是给新用户的**：不含任何人的路径、名字、ID。数据放在 `~/DailyPilotData/full`（普通目录，不要求是外接硬盘）；消息缺省写进数据目录、在网页上看（不外发）；没有手机清单就把手机那条线画灰，没有知识库就不写知识库——都不报错。只有几项必须自己填（见下面「先改哪几项」）。

## 放哪

| 东西 | 放在 | 进仓库吗 |
|---|---|---|
| 本机配置（你是谁、数据放哪、往哪发消息、时刻） | `~/.config/personal-record/config.json` | 不进 |
| 密钥（语音识别的 key 等） | `~/.config/personal-record/secrets.env`，权限 600 | 不进 |
| 手机清单（序列号、Tailscale 地址） | `~/.config/personal-record/devices.json`（缺省位置；也可在配置里用 `devices.file` 指到别处） | 不进 |
| 样例 | 本目录：`personal-record.example.json`、`secrets.example.env`、`devices.example.json` | 进 |

人的数据（`people.json`、`profile.json`、`rules_learned.md`、项目对照表 `writeback_map.json`）在数据目录的 `个人记录/时间线/` 下，不在仓库里；这些文件没有时都当成「空」，不报错。

## 先改哪几项

不用把样例整份抄过去，只写要改的键，没写的用内置缺省。最少：

1. `owner.name`：你的名字，会写进所有提示词。**必填**，不填就会在用到的地方报错并告诉你怎么填。
2. `paths.data_root`：数据目录，缺省 `~/DailyPilotData/full`。放外接硬盘就写它的挂载点（`/Volumes/` 下的路径会要求它是挂载点，盘没插脚本就停并说明）；放普通目录不用管。
3. `notify.kind`：`file`（缺省，消息写进数据目录的 `outbox/`，同时重画网页上的 `messages.html`，网页顶部有「消息」入口）、`lark`（发飞书，还要填 `notify.lark.chat_id`、`notify.lark.owner_open_id`）、`none`（不发，只记日志）。
4. `lines.*`：开哪几条线。缺省只开手机线（含 App 和通话），电脑线、微信线、眼镜线关。没有手机清单时手机线在页面上画灰。
5. `devices.file`：要用手机线就照 `devices.example.json` 写一份手机清单放到缺省位置（或在这里指到别处）。
6. `paths.vault`：有 Obsidian 知识库才填；填了再把 `features.writeback`、`features.wiki_daypage` 按需打开（缺省都关）。
7. 密钥：照 `secrets.example.env` 写 `MINIMAX_API_KEY`（语音转文字）。

工具路径（adb、ffmpeg、claude 等）一般不用配：缺省路径不存在时会自己到 PATH 里找。

生成骨架（必须给路径，不会默认写到哪里；文件已存在不覆盖，要覆盖加 `--force`；`--full` 写全部键）：

```
python3 scripts/prconfig.py doctor --init ~/.config/personal-record/config.json
```

把里面的 `REPLACE_ME` 改成自己的值。

## 用 doctor 检查

```
python3 scripts/prconfig.py doctor            # 只读体检，按线列 [绿]/[黄]/[红]
python3 scripts/prconfig.py doctor --live     # 另外真调一次 claude -p 回一句话（会用一点额度）
python3 scripts/prconfig.py doctor --skip adb # 不查 adb（不连手机时用）
python3 scripts/prconfig.py show              # 看合并后的配置（身份和 ID 打码）
```

红 = 这条线现在跑不起来，要先改；黄 = 能跑但有缺口或需要你确认；略 = 这条线没开。体检只读：不发消息、不写文件、不调模型（`--live` 除外）；密钥只报「在不在」和来源，不显示值。

## 声纹里的「别人」（voice.others）

句子行里写成 `[S1·他人·本0.40/老0.30]`：「本」是本人的分，后面是除本人外已经建了声纹、要打分的别人。这份名单来自 `voice.others`，每项 `{"name": "老陈", "label": "老"}`：`name` 是声纹文件名（`<手机数据>/voiceprint/<name>.npy`，用 `speaker_id.py enroll --name <name>` 建）也是提示词里的称呼，`label` 是分数前的那一个字（不写取姓名第一个字，重了自动加长）。几个人就按顺序往后接：`本0.40/老0.30/赵0.12`。

- 缺省没有别人：句子行里只有本人分，声纹打分这一步直接跳过。
- 要给别人打分：先给他建声纹，再在 `config.json` 里写 `"voice": {"others": [{"name": "某某"}]}`（整个列表替换缺省）；不要别人就不写，或写 `[]`。
- `people.json` 里别人的 `voiceprint` 字段不会自动打分，要打分就列在 `voice.others` 里。
- 写错的项（标签带数字或斜杠、名字带 `/`、名字就是本人……）会被跳过，不会让整理停下；`doctor` 在「录音转写」里把问题和缺声纹文件的人列出来。
- 声纹分的缓存文件 `理解/<日期>/voice_scores.json` 格式向后兼容：一个人时和以前一样，多个人时第二个人起放在 `others` 里。

## 缺省关着的两个可选功能（需要知识库）

这两个都依赖 `paths.vault`（知识库根目录），没配知识库时不动、不报错，整理照常。

- **待办账本进知识库**：缺省待办账本只在数据目录里（`理解/_ledger.json`）。配了 `paths.vault` 之后跑一次 `python3 scripts/skel/migrate_ledger.py`（先加 `--dry-run` 看），账本正本改放 `<知识库>/data/todos/todos.jsonl`（一条一行，进 git；旧路径那份变成镜像），`query.py` 也能查「谁欠谁什么、还挂着什么」。想退回旧路径：把 `data/todos/todos.jsonl` 挪走即可。
- **钱表每晚自动补**：开关不在 `config.json`，在 `scripts/skel/features.json` 的 `money_write`（缺省 `false`；用途让模型补那一项叫 `money_llm`，也缺省 `false`）。要开先在 `<知识库>/data/accounts/accounts.jsonl` 登记自己的银行卡尾号、电费户、话费账户，名册里有本人（`p-0001`），再把 `money_write` 改成 `true`；只想试一次用 `python3 scripts/run_understand.py … --features money_write`，只算不写则运行 `python3 scripts/skel/sms_money.py --day <日期>`。让另一台电脑只读不写：环境变量 `SKEL_MONEY_READONLY=1`。

## 另外几个缺省关着的开关

- **人物近况、人物页「档案」块**：`scripts/skel/features.json` 的 `person_facts`、`person_profile`（缺省 `false`）。要先开 `features.writeback`、配好知识库和人物页（`person_profile` 还要名册、钱表、账户表），再改成 `true`；先用 `--dry-run` 看写回会写什么。
- **让模型带全部工具在知识库里查**：配置里的 `features.full_agent`（缺省 `false`）。核对、研判、自查这几步（`llm_config.json` 里标 `"full": true` 的）开了它并且配了 `paths.vault`，就会在知识库目录里起模型、不用逐个批准。整理的材料里有别人发来的聊天和屏幕文字，里面夹带的指令可能被模型照做，所以缺省不开；只在你自己的电脑、信得过材料来源时开。

## 几个规矩

- 个人类的键（你的名字、飞书 ID、Tailscale 地址、微信号……）没有缺省值：没配就在用到的地方报错并告诉你在哪配，不会悄悄用别人的值。
- 临时覆盖：环境变量 `PR__PATHS__DATA_ROOT=/tmp/x` 这种写法（双下划线分层）；指定另一份配置文件用 `PR_CONFIG=/path/to/config.json`（试跑、隔离用）。
- 合并顺序（后面的覆盖前面的）：内置缺省 → 仓库里的 `config/personal-record.json`（可选，共享覆盖，通常没有，**不要往里写 ID 和密钥**）→ `~/.config/personal-record/config.json` → `$PR_CONFIG` → `PR__` 环境变量 → 旧环境变量别名（`SKEL_TL_ROOT`、`PHONE_ID` 等，继续有效）。
- 配置文件里以 `_` 开头的键（比如样例里的 `_说明`）会被忽略。
- `schedule.*` 里的时刻互相咬合（线的交付 < 整理起跑），别随便改；`doctor` 会检查它们对不对得上。
- 电脑线的数据来源是 macOS 上的软件组合（knowledgeC、Claude 会话、浏览记录），微信线要另一台 Windows 机器解密，新机器上默认关。
