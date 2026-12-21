# 线：交什么、几点前交、边界、出问题看哪

这一页写 Daily Pilot 自带的几条线。换人、换设备时线可以不一样：至少要有一条录音；新加一条线，照统一接口交四样东西（原料、清单、覆盖说明、摘要），正本是 `docs/full/各线交付接口.md`。装了哪几条、负责怎么维护，见 `local.md`。

整理本体只验收各线的交付、不替它们改代码；某条线的采集坏了，修那条线的脚本，别在整理里绕。「盘」等缩写见 `local.md`。

**共同的**：中午那轮开跑前交齐当天上午的，凌晨那轮开跑前交齐昨天全天的（具体时刻是配置 `schedule.lines_due` 和 `schedule.lines.*`，`daily-pilot full doctor` 会检查它们咬合）；整理在读交付目录的时段别重建、别动；已交的日子不重建；覆盖说明的路径和字段整理在读，不能改；验证码、身份证号、完整银行卡号、密钥、密码不进摘要（手机号、邮箱可以写）。整理开跑时只等微信线和电脑线（缺了最多等 15 分钟），手机眼镜线不出摘要、不等。

各线的定时任务和时刻以配置为准：`daily-pilot full jobs` 看总表，`daily-pilot full schedule status` 看装没装、跑没跑。

## 1. 手机眼镜线（手机上的「Daily Pilot」App 和眼镜）

- **做什么**：手机上的「Daily Pilot」App（包名 `app.dailypilot.companion`）全天录音、记定位、通知、通话状态、步数和耗电，有眼镜的话控制眼镜定时拍照；电脑侧拉取、转文字（转文字服务只做这一步）、清理、看护。眼镜照片由 App 经眼镜临时热点下到手机，再由电脑拉到盘上。
- **代码**：手机端 `android/glasscam/`；电脑端在 `scripts/`：拉照片 `glasses_pull.py`、拉 App 数据 `app_pull.py`、拉录音和定位并转写 `midday.py`（调 `capture_pull.py`、`audio_proc.py`）、看护 `app_watch.py` 和 `ts_watchdog.py`、清理 `retention.py`、App 状态和开关 `app.py`、眼镜 `glasses_ctl.py`。App 的模块、权限、保活见 `docs/full/手机.md`。
- **交什么**：原料 `盘/眼镜/原料/日期/`、清单 `盘/眼镜/清单/日期.json` 和 `盘/时间线/inbox/眼镜/日期.jsonl`、覆盖说明 `盘/眼镜/覆盖/日期.json`（每段 `state` 是在拍、没拍还是不知道）。不出摘要：照片由整理的 `photos` 一步逐张看。录音转写在 `手机目录/transcripts/日期.jsonl`。中午整理开跑前会先让 App 立即传一次照片再拉。
- **边界**：多台手机时用 `PHONE_ID` 选，不设就是 `main`。动手机控制层（`ph.py`、`nav.py`、`uiread.py` 等）的改动，先跟本人说清、他同意再改。不破坏全天录音、看护和拉取。App 要的权限和系统设置用 adb 自己开，只有付钱、删本人的数据、账号安全才先问。点手机界面交给 `daily-pilot-phone`（按其防抢屏与最多拉回 2 次边界操作，不打断通话）。时间线网页只走私网（本机，或 Tailscale）。
- **出问题先看**：App 状态 `python3 app.py status`、`health`，自检 `selftest`、自动修 `fix`；眼镜 `python3 glasses_ctl.py status`；日志在配置 `paths.state_dir` 下（拉取、看护各有自己的日志）；看护发现问题会按配置的推送渠道提醒。症状对照表在 `docs/full/常见问题.md`（日页是空的、手机掉线、录音停了）。

## 2. 微信线（可选）

- **做什么**：每天从 Windows 电脑上的 PC 微信只读导出聊天，语音转文字，逐人（逐群）写摘要，再做微信内串联。没装就不出，页面这一路画灰。
- **代码**：`wechat_line/`，入口 `wechat_line/run_line.py`；装法见 `wechat_line/README.md`。逐人摘要用便宜的模型，串联用中档模型，调模型在 `wechat_line/llm.py`。
- **交什么**：原料 `盘/微信/原料/日期/`、清单 `盘/时间线/inbox/微信/日期.jsonl`、覆盖说明 `盘/微信/覆盖/日期.json`（看 `status`、`covered_until`、`errors`）、摘要 `盘/微信/摘要/日期.md`（逐人一段，最后串联）、运行记录 `盘/微信/运行记录/日期.jsonl`。人名对照 `盘/微信/人名对照.json`（写回认人也用它）。
- **边界**：Windows 那边只读、零落盘，不改那边任何文件、库、服务、计划任务；群里只收本人发的、@本人的和上下文，别人发的 @所有人不收（其中带「请回复、务必、截止」这类措辞的，群名、条数和那条的话记在覆盖说明 `excluded_names.群@所有人带要求`）；广告、服务号、机器人不收（判成广告的会话名字和一句话记在 `excluded_names.广告推送`，模型判的还带往来历史 `history{total,me,days}`）。这两列整理都接在微信线摘要后面给串联再看一眼（`understand.py` 的 `excluded_ads`），认识的人或所在组织要本人交东西、报名、有截止时间的会被捡回来；手机上的消息只有同步到 PC 微信才读得到，那台电脑休眠或没开微信的时段，覆盖说明会写明缺口，不能当成「没人聊」。
- **出问题先看**：覆盖说明里的 `errors`、`notes`；该线的日志（`daily-pilot full status` 给路径）；手动补跑 `python3 wechat_line/run_line.py --date 日期 [--until HH:MM]`（和定时任务排队，不会撞）。

## 3. 电脑线

- **做什么**：本人对 Claude Code、Codex 说的每一句和 AI 每轮最后的回复、浏览器浏览（只标题和域名）、每分钟在不在电脑前（键鼠闲置、锁屏、前台软件）、知识库当天的变化（可选）；按工作段切开写摘要。顺带解决录音里「本人对电脑 AI 说的话」：这里有原文。macOS 和 Windows 的采集来源略有不同，见 `docs/full/电脑线.md`。
- **代码**：`pcline/`，入口 `pcline/run.py`（`midday`、`night`、`day 日期`、`watchdog`）；在场采样 `pcline/presence.py`（每分钟）。逐段摘要用中档模型，后端可用配置 `llm.pc_backend` 换。
- **交什么**：原料 `盘/电脑/原料/日期/`（本人逐句在 `human.jsonl`；会话名单 `sessions.json`，转告找会话用它）、清单 `盘/时间线/inbox/电脑/日期.jsonl`（一天 20 到 40 条，40 是上限）、覆盖说明 `盘/电脑/覆盖/日期.json`、摘要 `盘/电脑/摘要/日期.md`（总览、候选决定、候选待办分三块：本人要做、AI 在等本人、AI 答应要做还没见结果；再是各段）。
- **边界**：只读，不碰、不打扰别的会话；分清会话里哪些「用户消息」不是本人发的（心跳、定时任务、会话间消息、系统提醒）；不记窗口标题、不截屏；AI 浏览的内容不进摘要正文；密钥和凭证不进摘要；知识库只读 git。
- **出问题先看**：该线的 `run.log`（在配置 `paths.pc_state_dir` 下）；在场采样的日文件；覆盖说明的 `gaps`、`degraded`；手动补跑 `python3 pcline/run.py day 日期 [--until HH:MM]`。macOS 上前台软件读不到时多半是 Python 路径换了、要重新给完全磁盘访问。`run.log` 写 ok 不等于交付正确，要同时看覆盖说明。

## 4. 想加一条新线

照 `docs/full/各线交付接口.md` 第 5 节：交四样东西，线名登记进配置，`daily-pilot full doctor` 能检查它。先不用改整理本体。
