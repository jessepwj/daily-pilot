---
name: daily-pilot-record
description: 全局共享的个人第二大脑知识库查询与每日记录整理技能（兼容 claude-obsidian）：用于查知识库、查最近跟谁定了什么、谁欠谁什么、有哪些未完待办、某天发生了什么、某个人之前的往来背景，以及每日采集整理写入 Obsidian、配置轻量声纹识别和整理后给出个性化配置优化建议。安装在电脑全局所有 AI Agent 下，任何 AI 会话都能直接调用同一个第二大脑。
---

# Daily Pilot 个人记录整理与全局共享第二大脑（Obsidian）

本 Skill 安装在电脑**全局所有 AI Agent 目录**下，负责两件事：
1. **随时查第二大脑（全 AI 共享）**：无论你在 Codex、Claude Code、Antigravity 还是 Cursor 里问「我最近跟谁定了什么」「还有哪些待办」「张三之前聊过什么」，先跑 `daily-pilot vault info --json` 找到知识库路径，再看 `wiki/hot.md` 或跑 `daily-pilot vault query "关键词" --json` 核对原文再答；
2. **每日自动整理沉淀**：把「手机环境录音 / 电话与微信通话录音 / 通知 / 定位 + 电脑活动 + Windows 微信聊天」沉淀进 **Obsidian 第二大脑**（`wiki/daily/`、`wiki/todos.md`、`wiki/decisions.md`、`wiki/people/`、`wiki/hot.md`、`wiki/index.md`、`wiki/log.md`），并在每次整理后给出 **1–2 条基于当天真实数据的配置优化建议**。

## 一、日常随时查询与记录（电脑上所有 AI 助手通用）

当用户在任意对话里问「**我最近跟谁定了什么 / 谁欠谁什么 / 有哪些待办没做完 / 某天聊了什么 / 之前是怎么定的**」时，直接用下面命令检索知识库（不依赖当前工作目录）：
1. **关键词检索第二大脑**：`daily-pilot vault query "<关键词>" --json`（查 `wiki/` 下日记、待办、决定、人物活页）。
2. **快速看近期动态与待办**：先通过 `daily-pilot doctor --json` 拿到 `output_dir`（知识库根目录），直接读取 `<output_dir>/wiki/hot.md` 和 `<output_dir>/wiki/todos.md`，核对原文后再回答，不编造没证据的事实。
3. **随时记一笔**：平时对话里出现重要决定、长期偏好或新待办时，直接按 Obsidian 双链 `[[页面名]]` 增量写入对应活页并在 `wiki/log.md` 记一行。

## 二、核心设计：默认每日 2 次自动整理 + 越用越好用

- 不锁死特定 AI 或外部编排 API，直接用你当前的 Codex / Claude / Antigravity 会话干活。
- **默认自动节奏（每天 2 次，可按需调成 3 次）**：**中午 12:30（上午半天总结）+ 晚上 22:30（全天完整总结）**，优先绑定当前会话原生的心跳/定时任务机制。
- **首次使用或补跑多天**：支持一键回溯最近 3–5 天（默认推荐 3 天）：
  ```bash
  daily-pilot record backfill --days 3 --json
  ```
  跑完后逐天读 `bundle_md` 整理并发布，最后把这几天的关键事件、待办与人物一次性汇报给用户。

---

## 每日整理标准流程（4 步闭环）

### 第 1 步：采集最新数据并打包当日素材
```bash
daily-pilot collect --tick --json
daily-pilot record pack --date YYYY-MM-DD --json
```
（如省略 `--date`，默认今天；凌晨跑昨天全天时传入昨天日期。）

### 第 2 步：由你（当前 AI）直接阅读素材包并提炼
读取上一步输出的 `bundle_md`（或 `bundle_json`），按以下高价值维度整理（**宁缺毋滥，不编造没证据的事实**；注意利用转写里自带的 `[对方]`/`[本方]` 双声道标签和 `[本人]` 声纹标签）：
1. **今日概览**（2–4 句大白话讲清今天干了什么、最重要的进展）。
2. **时间线**（按时间串联主要工作/交流/外出片段，注明信息来源；没有数据的时段坦诚标明空缺，不脑补）。
3. **新增待办与承诺**（明确谁答应了谁做什么、截止时间）。
4. **重要决定与偏好**（敲定的方案、取舍、规律）。
5. **涉及人物动态**（今天有实质交流的人及核心要点，自动用 `[[姓名]]` 关联）。

### 第 3 步：一键写回 Obsidian 第二大脑 + 渲染本地时间线网页并验收
把你整理好的结构化 JSON 写成临时文件（或直接传字符串）执行发布：
```bash
daily-pilot record publish --input /path/to/summary.json --json
```
JSON 格式：
```json
{
  "date": "2026-12-04",
  "summary": "今日概览...",
  "timeline": [
    {"time": "09:30", "title": "项目对齐", "detail": "和张三确认了交付时间"}
  ],
  "todos": ["周三前把方案发给 [[张三]]"],
  "decisions": ["优先支持单机 Windows + 安卓手机"],
  "people": [
    {"name": "张三", "note": "确认了交付时间，待发方案"}
  ]
}
```
发布后**必须做收尾检查**：确认返回的 `daily_md` 和 `timeline_html` 已生成；同时 `publish` 会**自动执行一次电脑端过期原料清理**（详见返回 JSON 中的 `retention` 字段：默认只删 15 天前已转写且已发布日报的原始录音、原始通知、微信导出中间快照、素材包以及 30 天前的电脑活动日志；未转写、未发布日报的日期一律安全留着，Obsidian `wiki/`、时间线网页和 `transcripts/` 文字稿永久保留）。如发现 `retention.kept_back` 里有长期未整理的旧日期或未转写录音，顺手提醒用户一句。把今日精简摘要 + 新增待办发给用户确认；若有不准的地方，按用户反馈直接修正并重新发布。

### 第 4 步：顺手给 1–2 条「推荐配置优化建议」（让系统越用越好用，由用户决定）
查看第 1 步 `pack` 返回的 `optimization_hints`（以及你在整理中观察到的真实痛点，如夜间空白录音、有通话没通话录音、未命名常去地点、多人对话分不清谁是本人）：
- **有实质可改进项才提，每次最多挑 1–2 条**，用极简选择题附在日报汇报末尾，给出默认推荐，**由用户决定要不要改**；
- 用户说「好 / 帮我配」→ 你直接执行对应配置命令（如 `daily-pilot phone privacy set --night 23:00-07:00 --home-here`、`daily-pilot phone call-rec`、`daily-pilot voiceprint setup`）；
- 用户说「不用了 / 以后别提醒这个」→ 立刻执行 `daily-pilot record dismiss-hint <hint_id>` 永久记录忽略，绝不下次重复唠叨！

---

## 进阶能力速查（声纹识别 / 隐私规则 / 第二大脑查询）

| 能力 | 命令与说明 |
|---|---|
| 查看声纹识别状态 | `daily-pilot voiceprint status --json`（超轻量 CAM++ ONNX，全套 `<80MB`，无需 PyTorch） |
| 一键备好声纹模型 | 先 `pip install -r requirements-voiceprint.txt`，再运行 `daily-pilot voiceprint setup --json` |
| 注册本人（或家人/同事）声纹 | 让用户录一段 30 秒清晰单人语音，运行 `daily-pilot voiceprint enroll <音频路径> --name 本人 --json`（换场景补充加 `--append`）；建档后环境录音自动标出 `[本人]` |
| 调整夜间停录 / 设家 / 标地点 | `daily-pilot phone privacy show --json` / `daily-pilot phone privacy set --night 23:00-07:00 --home-here --json` |
| 查看电话/微信通话录音指引 | `daily-pilot phone call-rec --json` |
| 查询第二大脑历史记录 | 先看 `wiki/hot.md` 或跑 `daily-pilot vault query "关键词" --json`，核对原文后再回答 |
| **查看/调整手机与电脑自动清理策略** | `daily-pilot retention status --json`（看占用与预览）；`daily-pilot retention run --dry-run --json`（只预览）；`daily-pilot retention config --audio-days 15 --wechat-days 15 --pc-days 30 --json`（按需改保留天数，`0`=永不删） |
| 可选叠加完整 `claude-obsidian` | `daily-pilot vault install-claude-obsidian`（同目录零迁移，解锁 `/autoresearch`、`/canvas`、`/wiki-lint`） |

## 交互、自愈与更新检查约定

- **顺手记一笔（save 原则）**：平时对话里出现重要决定、有价值的研究进展或新承诺时，顺手用 Obsidian 双链 `[[页面名]]` 更新对应活页并在 `wiki/log.md` 记一行；普通闲聊不落库。
- **单源缺席不罢工**：如果某条数据源缺席（如手机离线、微信密钥过期、未填 ASR Key），先照常整理已有的其他数据源并明确说明哪条线缺了，再用一道小选择题问用户要不要顺手修好。
- **自动检查更新（Ego Lite 风格，不与上游失联）**：每次整理完如任意命令输出含 `[daily-pilot:update]`（或主动跑 `daily-pilot check-update` / `python scripts/check_update.py` 检出新版本），**先交完今天的整理结果**，再在结尾把新版本号与优化亮点清楚告知用户，**由用户自己决定是否运行 `daily-pilot update`**（用户同意后再升级，升级后自动同步新版 Skill）。
