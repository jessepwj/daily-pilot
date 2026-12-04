---
name: daily-pilot-record
description: 每日个人记录采集、整理并沉淀到 Obsidian 第二大脑知识库（claude-obsidian 基础结构）+ 生成本地时间线网页；也用于查最近跟谁定了什么、谁欠谁什么、有哪些待办没办完。不锁死任何特定 AI，直接用用户当前的 Codex / Claude / Antigravity 会话（含定时会话）完成理解与总结。
---

# Daily Pilot 个人记录整理与第二大脑（Obsidian）

本 Skill 把「手机录音/通知/定位 + 电脑活动 + Windows 微信聊天」汇总成每天的清晰记录，并直接沉淀进你的 **Obsidian 第二大脑知识库**（`wiki/daily/`、`wiki/todos.md`、`wiki/decisions.md`、`wiki/people/`、`wiki/index.md`、`wiki/log.md`）。

## 核心设计：直接用你现在的 AI 干活

- 不需要额外购买昂贵的外部编排 API，也不锁死 `claude -p`。
- **最傻瓜的每日自动跑法**：在用户正在用的 AI 助手里（**默认推荐 Codex 定时任务**，Claude Code / Antigravity 也同样支持）建一个每天定时唤醒的会话，唤醒后直接按下面 3 步跑完即可。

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

## 平时查询第二大脑（先查再答）

当用户问「上次跟某某怎么定的」「我还有什么待办」「最近谁欠我什么」时，先查知识库再回答：
```bash
daily-pilot vault query "关键词" --json
```
也可直接读取知识库下的 `wiki/todos.md`、`wiki/decisions.md`、`wiki/people/` 核对原文后回答。

## 交互与自愈约定

- 如果某条数据源缺席（比如手机没连上、微信密钥过期、还没填 MiniMax API Key），**先照常整理已有的其他数据源并明确说明哪条线缺了**，然后用一道小选择题问用户要不要现在顺手修好，绝不要因为缺一条线就整天罢工。
- 若工具输出带 `[UPDATE_AVAILABLE]`，顺口提醒用户可运行 `daily-pilot update` 整体更新。
