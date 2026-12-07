# MiniMax：Daily Pilot 里怎么用、怎么配、还能干什么

Daily Pilot 里 MiniMax 只做**两件事**：把录音和微信语音**转成文字**（必需，只在装了手机线、App、通话线或微信语音时才要），以及可选的**合成语音**（让手机在微信里发语音条）。**理解、整理、写回全部是 Claude**，Daily Pilot 没有用 MiniMax 的文本模型跑整套流程。

下面按顺序讲：配置怎么写、Daily Pilot 具体调了哪些接口和模型、会遇到什么错、MiniMax 一共有哪些模型能用（作者知识库里整理的清单，2026-11-19 对着官方页复核过）。

> 价格和模型更新很快，**用之前先看官方页**：[模型概览](https://platform.minimax.cn/docs/guides/models-intro)、[定价](https://platform.minimax.cn/docs/pricing/overview)、[M Plan 套餐](https://platform.minimax.cn/docs/m-plan/intro)。这一页里的数字都标了读取日期，不当永久事实。

## 1. 先要你自己的 key

**默认用你自己的 MiniMax 账号建 key。** 作者的 key 不公开；个别情况下作者会单独给你一个套餐 key，那样你用的是作者的套餐额度（转文字、语音、图像、视频共用一份），别批量生成视频，也别转发。自己建的话，在 MiniMax 开放平台的控制台里建：

| key 类型 | 哪里建 | 用在哪 |
|---|---|---|
| **套餐（订阅）key** | M Plan 订阅后，控制台的订阅 Key（作者这边以 `sk-cp-` 开头） | 转文字、预设音色合成、文本、图像、视频，都扣套餐额度 |
| **按量付费 key** | 控制台「账户钱包 → 获取 API Key」 | 声音克隆、用克隆音色合成**必须**用它（套餐 key 调克隆回 2061、合成回 1008） |

只想让 Daily Pilot 转文字：一个套餐 key 就够，不用按量 key。

## 2. 配置怎么写

**密钥**写进 `~/.config/personal-record/secrets.env`（权限 600，不进仓库），样例是 `config/secrets.example.env`：

```
MINIMAX_API_KEY=你自己的key
# MINIMAX_BASE_URL=https://api.minimax.cn/v1        # 缺省就是这个（国内站）
```

也可以直接设同名环境变量，环境变量优先。查找顺序：环境变量 → `secrets.env`。检查在不在（只报在不在，不显示值）：`python3 scripts/prconfig.py doctor`。

**合成语音是例外**：`scripts/minimax_tts.py` 不读 `secrets.env`，只读环境变量，或者从 `scripts/` 往上找到的第一个 `.env` 文件。要用语音条的话，把 `MINIMAX_API_KEY`（预设音色）、`MINIMAX_PAYGO_API_KEY`（按量 key，声音克隆和克隆音色合成要）、`MINIMAX_TTS_MODEL`（缺省 `speech-2.8-hd`）设成环境变量，或写进仓库根的 `.env`（这次已把 `.env` 加进 `.gitignore`，仍然别手滑提交）。

**配置**（`~/.config/personal-record/config.json`，不写就用缺省，缺省值如下）：

```json
"asr": {
  "provider": "minimax",
  "base_url": "https://api.minimax.cn/v1",
  "model": "asr-1.0",
  "language": "zh",
  "env_key": "MINIMAX_API_KEY",
  "speaker_model": "iic/speech_campplus_sv_zh-cn_16k-common"
}
```

- `env_key`：key 的变量名，想换名字改这里。
- `provider` 目前只实现了 `minimax`，写别的 `doctor` 会提示。
- `speaker_model` 是声纹（判断「像不像本人」）用的开源模型，和 MiniMax 无关，在本机算。
- 国际站账号：`base_url` 改成国际站的接口地址，以官方文档为准（作者用的是国内站）。
- 微信线的语音转文字用同一个 key、同一套 `asr.*` 配置；配置 `wechat.voice` 缺省是开的，没配 key 时会自动不取语音。

没装手机线、App、通话线和微信语音的人（比如只装电脑线），**不需要 MiniMax key**。

## 3. Daily Pilot 具体调了什么

| 用途 | 模型 | 接口 | 代码 | 必需吗 |
|---|---|---|---|---|
| 录音、通话、微信语音转文字（带说话人分离、字级或句级时间） | `asr-1.0` | `POST {base_url}/speech_to_text`，multipart，`response_format=verbose_json` | `scripts/audio_proc.py` 的 `asr()`；微信线 `wechat_line/wxl_core.py` | 用手机线、App、通话线或微信语音就必需 |
| 合成语音（手机在微信里发语音条） | `speech-2.8-hd`（可换成 `speech-2.8-turbo` 等） | `POST {base_url}/t2a_v2` | `scripts/minimax_tts.py`、`scripts/wx_voice.py` | 可选 |
| 克隆你自己的声音（只能是本人，要先在平台实名认证） | 同上 | `POST /files/upload`（`purpose=voice_clone`）→ `POST /voice_clone` | `scripts/minimax_tts.py clone` | 可选，花钱 |

转文字的流程（`audio_proc.py`）：先用本机的 Silero 找出人声（全天录音九成以上是静音，这一步直接砍掉）→ 把人声按真实时间拼成不超过 480 秒的块（MiniMax 单次上限 500 秒）→ 每块一次 `speech_to_text`，**用字级时间再重新断句**（句级会把一个人连着说的话并成一个超长「句子」，只有首尾两个时间）→ 时间映射回真实时刻。立体声通话录音左右声道各自转写，每句天然知道是哪边说的。**只有被判断为有人声的片段才会送出去。**

## 4. 会遇到的错（代码里都处理了，你自己做的话要照这个处理）

| 现象 | 含义 | 该怎么办 |
|---|---|---|
| HTTP 422「No clear speaker was detected (711)」 | 这一块里没有它认得出的说话人（噪音、很短的响动） | 不是错误，记为无人声，**以后不再重送** |
| HTTP 422「output new_sensitive (1027)」 | 输出内容审核没过，这块有人说话但转不出文字 | 不是错误，重送多少次都一样，记下来，要听原音 |
| HTTP 429「已达到 Token Plan 用量上限 (2056)」，或 402 欠费 | 服务端当前不收活（转写用量计入套餐额度） | **立刻停（熔断）**，别逐个文件重试；留下记号，下一轮再试，提醒一次（12 小时内不重复） |
| 同一个人被拆成两个说话人号（S1、S2），或两个人被并成一个号 | 说话人号只在一块里有意义 | 不跨块、不整体归属，按内容判断是谁 |

以上的实现见 `scripts/audio_proc.py`（`NoSpeaker`、`SensitiveOutput`、`RateLimited`）和 `scripts/asr_limit.py`。

## 5. MiniMax 有哪些模型（2026-11-19 对着官方模型页和定价页）

下表的「官方说明」摘自[模型概览](https://platform.minimax.cn/docs/guides/models-intro)，价格来自[定价页](https://platform.minimax.cn/docs/pricing/overview)（国内站，元，按量），「作者用法」是作者自己试过的情况。

| 类别 | 模型 ID | 官方说明 | 按量价 | 作者用法和实测 |
|---|---|---|---|---|
| 文本 | `MiniMax-M3.1-Flash` | 原生多模态、1M 上下文的 Frontier Coding 模型，思考深度可调 | 输入 1.00、输出 4.00、缓存读 0.10（元/百万 token） | 作者的网页产品里用它做文本；两个兼容接口（OpenAI、Anthropic）都能调 |
| 文本 | `MiniMax-M3` | 同样 1M 上下文 | 今天没取到 | 可用 |
| 文本（历史） | `MiniMax-M2.7`、`M2.5`、`M2.1`（含 highspeed）、`M2` | — | — | 都能调 |
| 语音合成 | `speech-2.8-hd` | 新一代 HD，情绪渲染融合语气词 | 3.50 元/万字符 | Daily Pilot 合成语音用它；有 300 多个系统音色 |
| 语音合成 | `speech-2.8-turbo` | Turbo，速度更快 | 2.00 元/万字符 | 可用 |
| 语音合成（历史） | `speech-2.6-hd/turbo`、`speech-02-hd/turbo` | — | — | 都能调 |
| **语音识别** | `asr-1.0`（官方定价页写作「语音识别 Speech-to-Text」，按小时计费，支持流式、说话人分离、字幕导出） | 官方**模型概览页没有列出 ASR 模型**，接口和模型名以 Daily Pilot 代码实际调用为准 | **2.50 元/小时** | Daily Pilot 转文字用它；作者自用时按量约每小时人声 2.5 元，只有被判断为有人声的片段才计 |
| 图像 | `MiniMax-H3-Image`、`MiniMax-H3-Image-Highspeed` | 文生图和图片编辑（1 到 16 张参考图），可按宽高或面积档加长宽比指定尺寸，支持流式 | 本页没取到 | 作者的知识库清单里**还没有**这两个，是这次复核才看到的新模型，没实测 |
| 图像（历史） | `image-01`、`image-01-live` | 文生图、图生图；live 加强手绘卡通画风 | 0.025 元/张 | 可用，没在 Daily Pilot 里用 |
| 视频 | `MiniMax-H3` | 文生、图生、首尾帧、多模态参考，768P 和 2K，4 到 15 秒 | 768P 0.50、2K 0.80 元/秒 | 作者实测过，画质最好、生成慢（约 17 秒算 1 秒） |
| 视频 | `MiniMax-H3-Highspeed`、`H3-Lite`、`H3-Max`、`H3-Max-Turbo` | 速度、成本不同的档位 | Highspeed 768P 0.40/480P 0.26；Lite 768P 0.26/480P 0.16；Max 768P 0.50/480P 0.33；Max-Turbo 768P 0.26/480P 0.17（元/秒；Turbo 是作者 10-26 读自视频定价页，今天的概览页没列） | Max-Turbo 480P 实测约 2 倍实时，画质比 H3 软但够用；整条带音轨；三镜头的分镜切得准，中文对白用转写回读一字不差 |
| 视频再生成 | `MiniMax-H3-Regeneration` | 768P 升 2K | 0.30 元/秒 | 没试 |
| 视频（历史） | `Hailuo 2.3`、`2.3 Fast`、`Hailuo 02` | — | — | 历史模型，按条计费，不适用 M Plan 里 H3 的口径 |
| 音乐 | `music-3.0`、`music-2.6`、`music-cover` | 作曲、翻唱、风格迁移 | — | **2026-08-20 起付费音乐、歌词接口不再面向新用户**，历史付费用户可继续用，免费接口已停 |
| 声音克隆 | `/voice_clone`（不是独立模型） | 10 秒到 5 分钟样本，只能克隆本人的声音 | 按字符计费，音色费在第一次真正合成时才收 | 要先实名认证；音色约 7 天没合成过会失效 |

视频接口：`POST https://api.minimax.cn/v2/video_generation` 提交，`GET /v2/query/video_generation/{task_id}` 查，成功后直接下载 `task.content.url`；单条 H3 4 到 15 秒、H3-Max 5 到 15 秒，只能整数秒，提示词不超过 7000 字符；文生视频必须给 `ratio`。旧的 `video-01`、`/v1/video_generation` 已作废。

**没有的：实时语音对话模型**（语音进语音出、能随时打断）。MiniMax 只有 ASR、文本、流式合成可以自己拼；作者 2026-10-22 查过，阿里百炼有（Qwen-Audio、Qwen-Omni-Realtime 系列），没实测，需要时看官方页。

## 6. 套餐（M Plan）和用量

- 三档 Go、Explore、Build，用量约 1 倍、3 倍、12 倍（国际站 Build 写 7.5 倍，两站说法不一）。**Go 不含视频**，Explore、Build 含 H3。
- 文本、图像、音频（含转文字和合成）、视频**共用一份额度**。额度有两个窗口：5 小时窗口和周窗口，从首次使用起算，**未用完不结转**；视频**只扣周窗口**，消耗远高于文本。
- 官方页没有写每天每周能转多少小时录音、生成多少张图。作者的做法是实测：视频上，套餐的扣量大致和上面的按量价目成正比。
- 查剩余：控制台 `platform.minimax.cn/console/plan`；接口 `GET https://www.minimax.cn/v1/token_plan/remains`（只返回一行总剩余百分比，统计滞后约 20 秒）；也可以用官方命令行 `mmx quota`。

## 7. 用 Claude Code 接 MiniMax 的文本模型（可选，Daily Pilot 不需要）

MiniMax 有 Anthropic 兼容接口，Claude Code 可以指过去。作者记下来的写法（key 换成你自己的）：

```
ANTHROPIC_BASE_URL=https://api.minimax.cn/anthropic
ANTHROPIC_AUTH_TOKEN=<你的订阅 Key>
ANTHROPIC_MODEL=MiniMax-M3.1-Flash[1m]
ANTHROPIC_DEFAULT_SONNET_MODEL=MiniMax-M3.1-Flash[1m]     # opus、haiku 同理
CLAUDE_CODE_AUTO_COMPACT_WINDOW=524288
```

几个坑：

1. **Anthropic 兼容接口遇到不认识的模型名不会报错，悄悄回退成另一个模型**（2026-10-10 实测写 `MiniMax-M3.1` 返回 200，响应里 `model` 却是 `MiniMax-M3`）。验证模型名对不对，看响应的 `model` 字段，或改用 OpenAI 兼容接口（那边不认识会直接 400）。
2. M 系列在 OpenAI 接口里把思考内容用 `<think>…</think>` 内嵌在 `content` 里，自己要剥；思考类模型 `max_tokens` 别设太小（至少 256）。
3. 作者 2026-11-19 做过一次小样本同题对比（6 个中文任务，不是严格基准）：MiniMax 的思考占输出的约 80%，6 题完成 5 题；最后一题限 1800 token 时 1798 个都是思考、没出正文，放宽到 4096 仍然如此。所以**限输出长度时要给思考留足空间**。这只能说明当时的观察，不代表该模型长期表现。

**作者试过又撤回的：** 2026-10-22 把 MiniMax M3.1 Flash 接成 Claude Code 的子智能体，用了一阵没比 Haiku 好，代理已卸载，不再推荐。Daily Pilot 的理解步骤（`claude -p`）也没有用 MiniMax 文本模型跑过整套，**不保证能用**；想试，先在 `scripts/skel/sandbox.py` 的隔离拷贝里跑一天，别动正式的。

## 8. 你自己做的时候

- 转文字的调用集中在 `scripts/audio_proc.py` 的 `asr()`，微信线 `wechat_line/wxl_core.py` 里另有一份（`third_party/wechat-decrypt` 里还有它自己的一份）；想换别家的转写服务，从这几处下手，输出要保持「分块、带说话人号、带真实时间」的形状，后面的声纹、整理都靠它。
- 不管换不换，**限流熔断、无人声、内容审核**这三类错要单独处理（第 4 节），不然一批录音一次额度用尽就会白耗半小时。
- 只用得到转文字，一个套餐 key 就够；想发语音条、克隆声音，再加一个按量 key。
- key 只放 `secrets.env` 或环境变量，别写进代码、文档、聊天、日志。
