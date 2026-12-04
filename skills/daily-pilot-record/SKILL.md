---
name: daily-pilot-record
description: 每日个人记录采集、整理并沉淀到 Obsidian 第二大脑知识库（claude-obsidian 基础结构）+ 生成本地时间线网页；也用于查最近跟谁定了什么、谁欠谁什么、有哪些待办没办完。不锁死任何特定 AI，直接用用户当前的 Codex / Claude / Antigravity 会话（含定时会话）完成理解与总结。
---

# Daily Pilot 个人记录整理与第二大脑（Obsidian）

本 Skill 把「手机录音/通知/定位 + 电脑活动 + Windows 微信聊天」汇总成每天的清晰记录，并直接沉淀进你的 **Obsidian 第二大脑知识库**（`wiki/daily/`、`wiki/todos.md`、`wiki/decisions.md`、`wiki/people/`、`wiki/index.md`、`wiki/log.md`）。

## 核心设计：默认每日 2 次自动整理 + 用你现在的 AI 干活

- 不需要额外购买昂贵的外部编排 API，也不锁死 `claude -p`。
- **默认自动节奏（每天 2 次，可按需调成 3 次）**：**中午 12:30（上午半天总结）+ 晚上 22:30（全天完整总结）**。
- **唤醒方式由当前 AI 自行选最快的**：优先绑定当前会话原生的心跳/定时任务机制（Codex 定时任务/心跳、Claude Code 定时会话、Antigravity `/schedule`），到点醒来跑完下面 3 步并直接把结果汇报给用户。
- **首次使用或补跑多天**：支持一键回溯最近 3–5 天（默认推荐 3 天）：
  ```bash
  daily-pilot record backfill --days 3 --json
  ```
  跑完后逐天读 `bundle_md` 整理并发布，最后把这几天的关键事件、待办与人物一次性汇报给用户。

---

## 每日整理标准流程（3 步闭环）

### 第 1 步：采集最新数据并打包当日素材
```bash
daily-pilot collect --tick --json
daily-pilot record pack --date YYYY-MM-DD --json
```
（如省略 `--date`，默认今天；凌晨跑昨天全天时传入昨天日期。）

### 第 2 步：由你（当前 AI）直接阅读素材包并提炼
读取上一步输出的 `bundle_md`（或 `bundle_json`），按以下高价值维度整理（**宁缺毋滥，不编造没证据的事实**）：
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
发布后**必须做收尾检查**：确认返回的 `daily_md` 和 `timeline_html` 已生成，把今日精简摘要 + 新增待办发给用户确认；若有不准的地方，按用户反馈直接修正并重新发布。

---

## 平时查询与顺手记进第二大脑

- **先查再答**：当用户问「上次跟某某怎么定的」「我还有什么待办」「最近谁欠我什么」时，先看知识库的 `wiki/hot.md` 或跑 `daily-pilot vault query "关键词" --json`，核对 `wiki/todos.md`、`wiki/decisions.md`、`wiki/people/` 原文后再回答。
- **顺手记一笔（save 原则）**：平时对话里出现重要决定、有价值的研究进展或新承诺时，顺手用 Obsidian 双链 `[[页面名]]` 更新对应活页（`wiki/decisions.md` / `wiki/todos.md` / `wiki/projects/`）并在 `wiki/log.md` 记一行；普通闲聊不落库。
- **可选完整增强**：如果用户想要 `/autoresearch`、`/canvas`、`/wiki-lint` 等高阶玩法，运行 `daily-pilot vault install-claude-obsidian` 即可在同一个目录无缝叠加完整 `claude-obsidian` 插件（零迁移成本）。

## 交互与自愈约定

- 如果某条数据源缺席（比如手机没连上、微信密钥过期、还没填 MiniMax API Key），**先照常整理已有的其他数据源并明确说明哪条线缺了**，然后用一道小选择题问用户要不要现在顺手修好，绝不要因为缺一条线就整天罢工。
- 若工具输出带 `[UPDATE_AVAILABLE]`，顺口提醒用户可运行 `daily-pilot update` 整体更新。
