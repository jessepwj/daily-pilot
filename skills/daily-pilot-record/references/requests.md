# 用户可能会提的其他要求

改了口味、动效、小人之后，跑一次 `daily-pilot story rebuild`，已有的日子才会按新的重画。

| 用户说 | 你做 |
|---|---|
| 太幼稚了 / 酷一点、科幻一点 / 正经一点 / 像游戏那样 | `daily-pilot setup set story.taste=scifi`（`clean` 简洁、`pixel` 像素小镇、`cute` 可爱手绘、`auto` 自动），再重画 |
| 换个样式看看 | 页面顶上能点着换。以后都用某一套：`daily-pilot story theme <id>`（有哪些看 `daily-pilot story themes`）；改回自动：`daily-pilot story theme auto` |
| 像素小镇里的我不像我 | `daily-pilot setup set story.avatar.style=long story.avatar.glasses=true story.avatar.top=#e9785e`。`style`：`short` `long` `bun` `cap` `thin`；颜色项：`hair` `skin` `top` `pants`。再重画 |
| 太晃了 / 我要全部特效 | `daily-pilot setup set story.motion=calm`（只留缓慢的）、`off`（静止）、`full`（全开），再重画 |
| 我要看详细的 | 页面底部有「查看这一天的详细记录」；每天默认就看详细版：`daily-pilot setup set story.audience=pro` |
| 我要给别人演示，别露出我自己的 | `daily-pilot story demo --push --open`（可加 `--taste scifi`）：电脑和手机都换成一周示例。演示完 `daily-pilot story push`，手机换回他自己的。拍竖屏小片：手机上点「放映」录屏，或 `daily-pilot story demo --play` |
| 早上别提醒我 / 早一点 / 提醒一次看看 | 手机每天 08:30 之后提醒一次，只数他自己要做的，没有就不提醒。关：`daily-pilot phone module morning off`；改时间：`daily-pilot phone config set mod_morning_cfg.at=07:30`；现在发一次：`daily-pilot phone ctl morning` |
| 放到手机桌面上 | 长按桌面空白处 →「小组件」（小米、红米叫「安卓小部件」）→ Daily Pilot 的「今天的连环画」拖出来。每次整理完自动更新 |
| 不想要连环画了 | `daily-pilot setup set story.enabled=false`，文字记录照常 |
| 认出哪句是我说的 | `daily-pilot voiceprint setup --json`，请他录 30 秒，`daily-pilot voiceprint enroll <音频> --name 本人 --json` |
| 晚上别录 / 在家别录 | `daily-pilot phone privacy set --night 23:00-07:00 --night-home-only false`；他在家时 `daily-pilot phone privacy set --home-here` |
| 别记电脑上的活动 | `daily-pilot setup set record.collect_pc_presence=false` |
| 电脑快满了 / 旧录音留多久 | `daily-pilot retention status --json`；`daily-pilot retention config --audio-days 15 --json`。文字、日记、连环画不会删 |
| 找几天前的一件事、对照两天、摘录原句 | `daily-pilot story open --recall`，用法见仓库 `docs/recall.md` |

自己做一套样式或换主角：仓库 `docs/story-themes.md`。
