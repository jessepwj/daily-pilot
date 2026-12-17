---
name: daily-pilot-wechat
description: 只读提取并整理 Windows PC 微信 4.x 本地聊天记录（零落盘内存解密 + 严格 WAL 校验 + DPAPI 密钥保护，兼支持可选远程 SSH 模式）。当用户说「查一下我微信里和某某聊了什么」「帮我总结今天微信群/私聊」「把微信聊天记到知识库」「微信读不出来了」时触发。
---

# Daily Pilot 微信聊天记录读取与整理

本模块为**纯只读、零落盘内存解密**读取器，默认面向单机 Windows（无需 SSH/Tailscale），同时也兼容已配置的远程 Windows 模式。

## 交互与自愈原则

0. **对用户只说人话**：密钥、数据库、分片、解密这些词和下面的错误代码都是给你看的。对用户只说「微信重新登录过，我重新接一下」「请先打开电脑微信并登录」这类话。
1. **先跑工具，遇错自己先诊断**：
   - 返回 `ERR_NO_WECHAT_KEYS` 或 `ERR_KEY_EXPIRED`（微信重登/升级后常见）：直接引导或执行 `daily-pilot wechat setup --force` 重新提取密钥并加密存盘，再重跑一次验证。
   - 返回 `missing_key_shards` 非空（微信新建了 `message_N.db` 分片）：同上，运行 `daily-pilot wechat setup --force` 补齐新分片密钥。
   - 返回 `ERR_WECHAT_3X_UNSUPPORTED`：说明用户还在用旧版微信 3.x，提示升级到官方 PC 微信 4.x。
   - 返回 `ERR_WECHAT_NOT_RUNNING`：请用户打开电脑微信登录后重试。
   - 若用户遇到未知版本偏移或环境报错，根据原始错误信息灵活排查，不要只回一句“失败了”。
2. **没说范围就按默认做，不先反问**：用户只说「帮我看看微信」时，直接总结今天的重要私聊和群聊（谁说了什么要紧的、有没有答应别人什么），讲完再问一句「要不要细看某个人或某个群」。
3. **诚实说明数据边界**：
   - 文字、引用、转账、红包、文件标题、合并转发、位置、通话记录都可完整读到；图片/视频原件在数据库里只留占位（`[图片]`），不要脑补图片内容。
4. **自动检查更新（Ego Lite 风格，由用户自己决定）**：
   - 命令输出若含 `[daily-pilot:update]`（或 `[UPDATE_AVAILABLE]` / `update_notice`，也可随时运行 `daily-pilot check-update` 或 `python scripts/check_update.py`），更新是自动且强制的（后台会自己更新，没有开关），**不用问用户**：**先完成当前微信查询/整理任务**，再在回复末尾告诉用户一句已自动更新到哪一版和亮点；`[AUTO_UPDATE_FAILED]` 要把原因告诉他，想马上再试运行 `daily-pilot update`。

---

## 常用命令速查

| 目的 | 命令 |
|---|---|
| 打开 Windows 的微信消息页 | `daily-pilot wechat inbox --json` |
| 检测微信版本、数据目录与依赖 | `daily-pilot wechat detect --json` |
| 提取/刷新微信 4.x 密钥（DPAPI 加密保存） | `daily-pilot wechat setup --json`（强刷加 `--force`） |
| 10 秒闭环验收（只查文件传输助手） | `daily-pilot wechat smoke --json` |
| 拉取最近 N 小时聊天 | `daily-pilot wechat pull --hours 24 --json` |
| 按日期拉取整天聊天 | `daily-pilot wechat pull --date 2026-12-04 --json` |
| 只查某个人或某个群 | `daily-pilot wechat pull --hours 72 --chat "张三" --json` |

拉取会把时间窗里每个会话的消息全部读出来（不截断）。远程模式按 `--date` 拉的就是那一天；整天聊天很多、Windows 那边读得慢时，把 `wechat.remote_timeout`（秒，默认 600）调大：`daily-pilot setup set wechat.remote_timeout=1200`。整理用的当天材料包放不下全部聊天时，每个会话保留开头和结尾，中间写明省略了几条，原文仍在当天的微信记录里。

## 查看下载好的附件和原图

在 Windows 打开消息页，查看对应消息或打开「查看附件」按月找已下载文件。图片在电脑微信里打开大图后，可在预览器点击「保存」，使用页面显示的保存目录。刷新后可在「已保存的图片」里打开。如果电脑微信只载入了缩略图，先在微信里确认能否打开原图。
用户要某条消息的图片或附件时，能控制他的 Windows 桌面就用电脑微信定位原消息，代他点「保存」或下载，再回到消息页核对文件。仅在当前助手无法操作该桌面时，请用户在预览器保存。

## 整理与写回知识库

- 读回聊天记录后，按「关键结论 → 谁答应了什么（待办）→ 做了什么决定 → 涉及人物」提炼给用户。
- 如果产生了重要决定、承诺或待办，主动问一句：「要不要我把这几件事记进你的待办？」用户同意就按 `daily-pilot-record` 技能记进去并回读核对。
