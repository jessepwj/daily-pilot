# Daily Pilot

**每天把你的一天，画成一篇连环画。**

![今日放映：你的一天自己播成一段小片，可爱、科幻、像素三种口味](docs/images/play.webp)

你的 AI 助手每天自动把手机、微信、电脑上发生的事整理一遍，画成一篇给你自己看的连环画，顺便记下你答应了谁什么、定了什么。点一下「放映」，这一天就像上面这样自己播给你看。所有内容只存在你自己的电脑和手机上。

## 怎么装：把这句话发给你的 AI 助手

> 请帮我安装 Daily Pilot：https://github.com/jessepwj/daily-pilot ，照仓库里的 AGENTS.md 一步步做，能替我做的都替我做。

Claude Code、Codex、Cursor、Antigravity 这类**能在你电脑上执行命令的 AI 助手**都可以。它会自己下载、安装，带你把手机连上，最后画出你的第一篇连环画。整个过程大约 10 分钟，装的时候只问你一个问题：手机是什么牌子。

想先看看效果再决定？装的第一步就是打开一篇示例给你看。

<details>
<summary>我想自己动手装</summary>

需要 Python 3.10 或更新的版本。

```bash
git clone --depth 1 https://github.com/jessepwj/daily-pilot.git
cd daily-pilot
bash scripts/install.sh                                          # macOS / Linux
powershell -ExecutionPolicy Bypass -File scripts\install.ps1     # Windows
daily-pilot story demo --open                                    # 先看示例：它会自己把今天播一遍，播完能翻一整周
```

安装脚本不联网、几秒钟装完。之后打开你的 AI 助手说一句「帮我配置 Daily Pilot」，接手机、接微信、定时整理都由它带着做。

</details>

## 装好以后你会得到什么

**每天一篇连环画。** 把你的今天演一遍：地铁上回的消息、会上定的事、卡了两个小时的那个数字、晚上陪孩子骑的平衡车。每天中午和晚上自动更新，电脑上、手机上打开就能看。

![Daily Pilot 每天画给你的连环画](docs/images/hero.webp)

**点一下「放映」，这一天自己播给你看。** 封面、每一格、今天的高光、答应的事、几个数字、晚安，一张接一张自己往下走，像刷短视频一样，一分钟看完一天；每个星期还有一段「一周放映」。手机上是整屏的：开着录屏放一遍，就是一段能直接发出去的竖屏小片。

**四种口味，十三套样式。** 可爱的（主角是一只叫小航的橘猫）、清爽的、科幻的，还有一座像素小镇。每天按当天的内容，在你喜欢的口味里自动挑一套：平常的工作日是漫画分格，出差那天是手账，累到不想说话的一天是放映厅。不喜欢随手点一下就能换，也可以固定用一种。

![可爱和清爽口味的几套样式](docs/images/looks.webp)

画册里有一页「同一天，十三种画法」，十三套样式的实况小样摆在一起，点哪张进哪张。

喜欢酷一点的，对你的 AI 助手说一句「我要科幻风」：全息终端、神经网络、极光、星图，四套带动效的样式，画面也换成全息影像。

![科幻口味的四套样式](docs/images/scifi.webp)

想看自己的一天被「演」出来，说一句「我要像素小镇」：你的像素小人从家里出发，走到公司、咖啡馆、公园，走到哪儿，当时说的话就在哪儿弹出来；钟从早走到晚，天黑了窗户和路灯会亮。小镇是同一座，每天走的路不一样。

![像素小镇：一天在小镇地图上重演](docs/images/pixel.webp)

**答应的事，有人替你盯到做完。** 答应了谁什么、哪天之前要做，整理时都会记下来。做完了不用自己勾，它从后面几天的记录里认得出来；还没做的会一直留在连环画末尾和手机上。随时可以问你的 AI 助手：「我还有什么没做？」

**每周自动出一页回顾。** 这七天各是什么样、这周的高光、来往最多的人、定下的事、做完和没做完的事，一页看完。不用你做任何事。

![每周回顾，三种口味各一版](docs/images/week.webp)

**每个月一面日历墙，还有一页专门讲人。** 月回顾把这个月的每一天摆成一面墙：哪天心情不错、哪天辛苦，一眼看得出，下面是这个月的高光、定下的事、办完的和还开着的事。「这些日子里的人」把记录里出现过的人排成一页：这几天来往最多的是谁、谁好久不见了、答应过谁的事还没办。两页都是自动出的，画册和手机 App 里都有入口。

![月回顾和人物页](docs/images/month.webp)

**手机上打开就能看。** 手机 App 里有当天的连环画、这一周和这个月的回顾、这些日子里的人、还没做完的事。画好了会发一条通知，通知里就带着今天最要紧的那一幕；还有没办完的事，第二天早上提醒你一次。还可以把「今天的连环画」放到手机桌面上（长按桌面，选小组件，找到 Daily Pilot）：不用打开 App，一眼就看到今天这篇和还有几件事等着。

![手机 App](docs/images/app.webp)

**一键出海报。** 每一天都能变成一张竖版海报：标题、最要紧的那一幕、三个小片段、几个数字。手机 App 里点「海报」就能存相册、发朋友圈。

![今日海报，三种口味](docs/images/poster.webp)

**一本越攒越厚的画册。** 每一天都留着，翻回去就知道上周三干了什么。

**越用越懂你。** 你说过「多写孩子的事」「工作细节少写」，它会记住，以后每天都照着来。

**AI 能帮你操作手机。** 连上以后，可以让它替你在手机上点一点、查个东西、发条消息。它一动手，你的电脑上就会弹出一个窗口，实时显示手机画面，看得见它点了什么；窗口只能看、不能点，你自己关就行（用 [scrcpy](https://github.com/Genymobile/scrcpy) 显示，第一次由 AI 帮你装好）。

**画错了就说一句。** 每天那一篇的最后都有「说一句」：哪里画错了、漏了什么、以后想怎么画，打一句或者用输入法说一句就行，下一次整理会照着改。

**想看全部细节也行。** 每篇连环画底下都能点进「详细记录」，是信息最全的专业版；手机 App 里也能一键切到专业模式，看每一项记录和每一个开关。

## 需要什么

- 一台电脑：Windows 10/11 或 macOS。
- 一部安卓手机：安卓 8.0 以上（小米、华为、荣耀、OPPO、vivo、三星等）。**不支持 iPhone，也不支持纯血鸿蒙（HarmonyOS NEXT）。**
- 一个能在电脑上执行命令的 AI 助手。
- Windows 第一次接好电脑微信后，安装向导会打开一次「微信消息」。可以按日期查看会话，页面打开时会提示新收到的消息，之后也能随时让 AI 助手打开。电脑微信已经下载的附件可在页面取用。图片需要原件，微信缓存里可直接读的原图会显示。也可以在电脑微信里打开大图，点「保存」并存入消息页显示的目录。
- 读电脑微信的聊天记录只在 Windows 上可用。没有 Windows 电脑也行：微信每来一条新消息，手机 App 会从通知里记下是谁发来的、这条消息开头的一行（最多 80 个字，只有对方发来的，不是完整聊天），整理时照样知道今天谁找过你。装之前 AI 助手会先告诉你这一点；不想记，装的时候说一声，或者之后在手机 App 的设置里把「微信消息记到哪一步」改成「只记条数」。1.5.0 以前装的，升级后这一项保持原来的只记条数，想打开跟你的 AI 助手说一声。

## 两档：简单档和完整档

装好以后默认是**简单档**：Daily Pilot 在后台收集，每天由你平时用的 AI 助手整理成连环画。什么电脑都能用，花费就是你的 AI 平时的额度。

想要更细，可以升到**完整档**：手机全天录音和定位、电脑、微信、通话，每天中午和凌晨各自动整理一次，不用你开对话；每条决定和待办都带原话和出处，写回知识库的人物页和项目页，还会替你跟进待办。它要的多一些：一台常开的电脑、能无人值守调用的 AI 命令行（Claude Code 或 Codex）、一部接好的安卓手机、语音转文字；按量计费时一天大约几美元到十几美元的模型费用。

不确定选哪个，对你的 AI 助手说「看看我适合哪一档」：它会运行 `daily-pilot tier`，按你这台电脑有什么给出建议，缺什么也会说清楚。两档用同一个手机 App、同一个知识库，升上去或退回来都不丢东西。完整档的说明在 [`docs/full/`](docs/full/README.md)。

## 常见问题

**我的内容会传到哪里去？**
不会传给我们，Daily Pilot 没有服务器。素材、整理结果和连环画都存在你自己的电脑上；连环画会同步一份到你自己的手机里，走的是家里的 Wi-Fi 或数据线，不经过任何服务器。负责整理的是你自己的 AI 助手，所以它能读到这些内容，这一点和你平时把东西发给它是一样的。连环画里的插画是预先画好、随软件一起装到你电脑上的，画的时候不联网。

**要花钱吗？**
Daily Pilot 本身免费、开源。你的 AI 助手每天整理一两次会用掉它的一点额度。只有一样是可选的付费项：把录音变成文字，可以用云端服务（效果好），也可以用你电脑自己转（免费）。

**会录音吗？**
默认不录。看到第一篇连环画以后，AI 会问你要不要加上录音，加了连环画会详细很多。可以设成晚上不录、在家不录，随时能关。把录音变成文字有两种办法：选云端服务（MiniMax 等），录音会传到那家的服务器上转；选「用这台电脑自己转」，录音不出你的电脑。

**电脑上会记些什么？**
每半小时记一次你正在用哪个软件、窗口标题是什么（比如正在看的网页的名字），用来知道这一天在电脑上忙了什么。不截屏、不记你打的字，标题里的邮箱和长串数字会先抹掉；涉及钱、看病、找工作这类私事，整理时的约定是只用来看懂这一天，不画进连环画。不想记就对 AI 助手说「别记电脑上的活动」（`daily-pilot setup set record.collect_pc_presence=false`）。

**电脑要一直开着吗？**
不用。电脑关着的时候手机先自己存着，开机后会自动补上落下的那几天。

**AI 助手没按时整理怎么办？**
落下的日子不会丢。下次你用任何功能时它都会提醒，并把落下的一起补上；连着好几天没整理，电脑上会弹一条提醒。

**想给朋友演示，又不想露出自己的内容？**
对 AI 助手说「我要演示一下」。它会把电脑和手机上的内容换成一周的示例；演示完说一声，就换回你自己的。

**能发给别人看吗？**
可以。让 AI 助手「把今天的导出成长图」，就能发微信或朋友圈。发之前记得看一眼里面有没有不想让别人看到的内容。

<details>
<summary>给技术用户：命令、结构和扩展</summary>

Daily Pilot 是一个只用 Python 标准库写的命令行程序，加一个安卓伴侣 App 和四份给 AI 助手的使用说明（skills）。AI 助手负责理解和整理，程序负责收集、存储和出图。

```bash
daily-pilot doctor                      # 红黄绿体检
daily-pilot verify                      # 逐项实测，全部通过才算真的能用
daily-pilot story demo --open [--taste scifi|pixel] [--push]   # 一周示例，打开就自己播（加 --page 直接看长页）；--push 把示例也送到手机（演示模式）
daily-pilot story open [--album]        # 打开最新一篇 / 画册
daily-pilot story open --play [--week]  # 放映：今天（或这一周）自己播成一段竖屏小片
daily-pilot story open --week | --month | --people   # 这一周的回顾 / 这个月的回顾 / 这些日子里的人
daily-pilot story themes                # 全部样式
daily-pilot story theme <id|auto>       # 固定一种样式 / 改回自动
daily-pilot setup set story.taste=scifi     # 口味：auto / cute 可爱 / clean 清爽 / scifi 科幻 / pixel 像素小镇
daily-pilot setup set story.motion=full     # 动效：auto / full 全开 / calm 克制 / off 关
daily-pilot story push                  # 把连环画送到手机（平时发布后自动送）
daily-pilot story export --format poster   # 一屏海报（1080×1920）；png = 长图，html = 单个网页
daily-pilot setup set story.audience=pro    # 每天默认看专业版
daily-pilot record schedule show        # 上次什么时候整理、落了哪几天
daily-pilot collect --tick              # 立刻收一次素材
daily-pilot record pack                 # 打包当天素材给 AI 读
daily-pilot record publish --input x.json   # 写入记录并画出连环画
daily-pilot record todos [--done|--drop|--wait|--open|--undo 编号或几个字]   # 挂着的事 / 办完了、不做了、在等别人、还没办完、勾错了
daily-pilot record prefs [--add "多写孩子的事"]   # 这个人对整理的要求
daily-pilot vault query "关键词"         # 搜记录
daily-pilot phone look                  # 看手机屏幕
daily-pilot phone tap "发送"            # 在手机上点（电脑上会同时出现手机画面）
daily-pilot phone mirror [on|off|status|install]   # 手机画面投到电脑：开 / 关 / 看状态 / 装投屏工具
daily-pilot wechat pull --hours 24      # 读最近 24 小时的微信（仅 Windows）
daily-pilot update                      # 更新程序、使用说明和手机 App
```

- **记录存在哪**：一个 Obsidian 兼容的文件夹（`wiki/daily`、`wiki/todos.md`、`wiki/decisions.md`、`wiki/people/`），兼容 `claude-obsidian`。已经有知识库的话，默认放进它里面单独的 `DailyPilot` 文件夹，不动原有内容。连环画在 `story/` 下，是纯 HTML，可以直接用浏览器打开。
- **自己做样式**：一套样式就是一个文件夹里的 `page.html` + `style.css` + `theme.json`，放进 `~/.daily-pilot/story_themes/` 就生效。字段和写法见 [docs/story-themes.md](docs/story-themes.md)。
- **回顾、人物和放映**：每发布一天就重画它所在的那一周（`story/week/`）、那个月（`story/month/`，一个月里记了三天以上才有）、人物页（`story/people.html`）和放映页（`story/play/`），纯计算，不调用 AI。
- **换主角和画风**：画面包是一个文件夹的图片加一份清单，放进 `~/.daily-pilot/story_packs/`，`daily-pilot story pack <id>` 切换。
- **四份使用说明**：`daily-pilot-setup`（安装和修理）、`daily-pilot-record`（每日整理和查询）、`daily-pilot-phone`（操作手机）、`daily-pilot-wechat`（读微信）。`daily-pilot skill install` 会同步到本机各个 AI 助手的目录。
- **手机端**：伴侣 App 负责通知、位置、录音（默认关）、通话录音拉取，以及拔线后的无线连接；安装包在 `prebuilt/`，源码在 `apps/android-companion/`。
- **语音转文字**：MiniMax、任何兼容 OpenAI 接口的服务，或本地 `faster-whisper`；可选轻量声纹识别，标出哪句是你本人说的。
- **网络**：安装不需要联网。更新时 GitHub 连不上会自动换镜像再试（`update.github_mirrors`，设成 `[]` 可关闭）。
- **开发**：`python -m pytest -q`；给 AI 助手的安装说明见 [AGENTS.md](AGENTS.md)。

</details>

## 许可

MIT。插画由 AI 生成，随软件以同样的许可分发。
