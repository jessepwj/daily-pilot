# 手机：不常用但会问到的

命令都可以加 `--json`。`ctl`、`config`、`privacy`、`rec`、`pull` 走数据线、无线 ADB 或 App 的无线桥接都行，哪条通用哪条。

## 通话和微信语音录音（由你去打开）

安卓不让普通 App 在通话时录到对方，所以要开手机系统自带的录音，Daily Pilot 再去取。

1. `daily-pilot phone call-rec --json`：`ai_auto_configure_plan` 里是这个牌子的入口和步骤，`has_recordings` 说明以前有没有录到过。
2. 用 `daily-pilot phone open 电话`、`daily-pilot phone open 录音机` 加 `look`、`tap`，把「通话自动录音」和「应用通话录音」（勾微信）打开。菜单和写的不一样就以屏幕为准自己找。
3. 亲自进去确认没有这个功能，才如实告诉用户这部手机不支持。

打开后 `phone pull` 会把系统录音一起取回，双声道的能分出对方和本人。

## 短信验证码（默认关）

用户明确同意才开：

```bash
daily-pilot setup set phone.allow_sms_read=true
daily-pilot phone grant --with-sms
daily-pilot phone sms-codes --limit 5
```

验证码只用在他刚交代的那件事上，不写进任何记录。

## 锁着屏也能操作（默认关）

先讲清楚，他同意再配：密码只存这台电脑的受保护文件；锁屏界面截图多半是黑的，要现场校准一次；**一次没解开就停，绝不自动重试**，连错 5 次手机会锁定倒计时。

```bash
daily-pilot phone unlock status
daily-pilot phone unlock config --mode pin --pin <密码>
daily-pilot phone unlock run
daily-pilot phone unlock sleep
```

`--mode` 还有 `swipe`、`password`、`pattern`、`script`（自己校准的步骤，`--steps-json <文件>`）。关掉用 `daily-pilot phone unlock config --disable`。失败的情况记在 `~/.daily-pilot/unlock_fail.jsonl`，不含密码。用完用 `sleep` 锁回去。

## 录音、地点和隐私

- `daily-pilot phone privacy set --home-here`：把手机现在的位置和 Wi-Fi 记成「家」；`--home-wifi`、`--home-radius` 手动写。`--night-home-only true` 是夜里只在家才停录，`false` 是到点一律停。
- `--add-place 公司:work`、`--add-place 健身房:known`：给现在所在的地方起名字，整理时就不会写「没标记的地方」。
- `--skip-notif <包名>`：某个 App 的通知不记。
- `daily-pilot phone rec on` / `off` 是总开关。临时的：`pause` 默认停 10 分钟、`stop` 默认停 60 分钟（`--minutes` 改），`resume` 接着录；夜里不录的时段要录，用 `start`，默认录 120 分钟。

## App 的全部设置

不用猜名字，先让它自己说：

```bash
daily-pilot phone config schema --group rec
daily-pilot phone config get mod_rec_cfg.bitrate_kbps
daily-pilot phone config set mod_rec_cfg.bitrate_kbps=48 mod_loc_cfg.quality=high
daily-pilot phone config reset mod_rec_cfg.bitrate_kbps
daily-pilot phone module
daily-pilot phone module loc on
```

`schema` 列出每项的中文名、默认值、现在的值；`--group` 按关键词筛。模块有 `rec` `loc` `notif` `calllog` `events` `care` `alerts` `morning` `cleanup` `power` `glasses`。早上提醒现在发一次看看：`daily-pilot phone ctl morning`，没发会说原因。

## 看状态、查问题

```bash
daily-pilot phone ctl selftest
daily-pilot phone ctl fix
daily-pilot phone app-log --lines 100
daily-pilot phone timeline
daily-pilot phone power --days 7
daily-pilot phone ctl update_status
daily-pilot phone bridge status
daily-pilot phone shot
```

`selftest` 是 App 自己的红黄绿；`ctl help` 列出全部能调的方法；`shot` 只要一张截图；`update_status` 里 `selfupdate` 是 App 自己更新到哪一步。

## 投屏窗口

- 状态和配置：`daily-pilot phone mirror status`；关了想再弹出来：`daily-pilot phone mirror on`。大小位置：`daily-pilot setup set phone.mirror.window_height=700`。
- 窗口默认只能看。用户说想自己在电脑上点手机：`daily-pilot setup set phone.mirror.allow_control=true`，用完改回 `false`。这是给他用的，不是给你用的。开着它的时候窗口不会自己收起（他在窗口里点，程序看不出来），所以他用完一定要改回去。
- 你停手 1 分钟后窗口自己收起，下次操作再弹出来，不用管它。开着投屏时手机拿在手里滑动会卡，所以别为了省事让它一直开着。想改时间：`daily-pilot setup set phone.mirror.close_after=120`，0 是不自动收起。
- 没有命令能关掉投屏。用户坚持不要，只能他自己改配置文件里的 `phone.mirror.enabled`，你不替他改。
- 本来就投不了的不拦你：手机只有无线桥接、电脑没有桌面、系统没有 scrcpy 安装包，照常操作，但要告诉用户这次他看不到。

## 留多久

`daily-pilot retention status` 看占用和规则；`daily-pilot retention config --audio-days 15 --phone-unconfirmed-days 30` 改天数（0 是不删）；`daily-pilot retention run --dry-run` 先看会删什么。文字稿、日记、连环画不会被清理。
