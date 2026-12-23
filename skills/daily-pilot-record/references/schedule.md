# 让它每天自己整理：设好、登记、试一次

**做到什么算好**：到点不用人开口，当天的连环画自己出来；`daily-pilot record schedule show --json` 里 `schedule_registered` 为真、`pending_days` 是空的；至少亲眼见它自动跑成过一次。

登记不能省：登记了，漏掉的时候每条命令才会提醒，隔天还能补。先确认后台收集装好了：`daily-pilot collect --install-schedule --json` 返回的 `ok` 为真。

按顺序选第一个做得到的。

## 办法一：你自己有定时功能

多数 AI 软件有「定时任务」「自动化」「心跳」。设两个每天的定时（12:30、22:30），内容写：「按 daily-pilot-record 技能整理我的个人记录，前几天落下的一起补上，不要向我提问」。然后登记，写清用的是哪种：

```bash
daily-pilot record schedule session --via "Claude 桌面版定时任务，每天 12:30 和 22:30" --json
```

这种定时在会话关掉、过期后会停，软件要开着才跑。

## 办法二：你有能在后台跑的命令行

交给每 30 分钟的后台收集，到点由它叫你，电脑醒来后也会补跑：

```bash
daily-pilot record schedule auto --ai-command "<你的无界面命令>" --json
daily-pilot record schedule run --force --json
```

命令里提示词的位置写 `{prompt}`，不写就接在最后。例子（**参数各版本会变，先看 `claude --help`、`codex exec --help`**）：

- Claude Code：`claude -p {prompt} --allowedTools Bash(daily-pilot:*),Read,Write,Edit`。`{prompt}` 要紧跟 `-p`，放在 `--allowedTools` 后面会被当成工具名。
- Codex：`codex exec --skip-git-repo-check --sandbox workspace-write -c sandbox_workspace_write.network_access=true {prompt}`。最后那一项是准许联网，不写的话连不上手机、也转不了文字。只能写用户主目录里的文件：笔记库或素材放在别的盘，再加 `--add-dir <那个文件夹>`。

`run --force` 是当场试跑，会用掉一次整理的额度，要等几分钟。**它返回 `ok` 之后，再看今天的连环画是不是真的更新了**，不能只看返回。没成就看 `~/.daily-pilot/logs/organize-日期.log`，常见原因：

- 后台没登录、没权限用工具、读不到命令。让它能跑 `daily-pilot`，能读写放记录和素材的文件夹（`daily-pilot vault info --json`、`~/DailyPilotData`）；要连手机就得允许访问本机网络。
- 找不到命令（`ERR_AI_COMMAND_NOT_FOUND`）：写完整路径，Mac 用 `which`、Windows 用 `where` 查。
- Windows 的 PowerShell 5.1 会吃掉参数里面的双引号，命令里尽量不用引号。

给的权限够整理用就行，不要为了省事关掉全部确认。

## 办法三：两样都没有

告诉用户：「我没法自己定时，你每天睡前对我说一句『整理今天』就行；哪天忘了，下次我会一起补上。」

## 改时间、取消

整理时间：`daily-pilot setup set record.daily_slots='["12:30","22:30"]'`（用办法一的，记得把自己的定时也改掉）。取消登记：`daily-pilot record schedule off --json`。收集间隔：`daily-pilot collect --install-schedule --interval 15`。
