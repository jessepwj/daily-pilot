#!/usr/bin/env python3
"""retention：每天一次，手机和硬盘的清理绑在一起（拉完确认无误手机就删；硬盘上超过 15 天的原始内容和手机清理一起跑）。

手机上（设备清单里每台，连不上跳过；小米录音机的日志只在 phone.xiaomi_recorder=true 时处理）：
  - 录音机调试日志超过 10MB：自己会滚动的机器不清；不滚动的（旧版录音机）先把开始/暂停/恢复事件存进 audio/.rec_events.json 再清，存不下来就不清；有没有「已拉取却留在手机上」的记录文件，有就提醒（phone_cleanup.py 里的逻辑，提醒走 notify.kind）。
  - 录音和定位在拉取时校验一致就删了（capture_pull.py），不在这里删。
  - 短信、通话记录：只拉副本，不删手机系统里的（体积小，验证码和银行短信也在里面）。
外接硬盘上（每台手机的数据根）：
  - 原始类，超过 15 天删：筛后人声音频 speech/、已处理完的原始录音 audio/、通知原文 notifications/*.jsonl、短信通话原文 extra/raw/*.json。
    通知和短信原文只在那天的时间线事件文件 events/日期.json 已经生成时才删（防止原文删了、整理还没出）；没生成先自己补一次（build_timeline 同款，只读硬盘、不调模型），补不出来才留着原文并报警。
    设备清单里 retired 有值的手机（退役的测试机）整个跳过：不连、不清、不提醒。
  - 整理后的长期留：文字稿、日报、时间线事件、定位、应用使用明细、步数、声纹。
电脑本地：scratch 日志过大截短、scratch/debug 和硬盘上 _scratch-archive 超过 30 天删。

用法：python3 scripts/retention.py            清一遍
      python3 scripts/retention.py --dry-run  只列要清什么
"""
import sys as _sys  # noqa: E402
if __name__ == "__main__" and {"-h", "--help"} & set(_sys.argv[1:]):     # 2026-10-17：只打印用法就退出。以前不认 --help，拿它试用法会真跑一遍（拉取、删手机上的文件、清理、转写）
    print(__doc__)
    _sys.exit(0)
import datetime as dt
import glob
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import phone_conf as PC  # noqa: E402
import phone_cleanup as pc  # noqa: E402
import daily_publish as pub  # noqa: E402
from tl import core  # noqa: E402

DRY = "--dry-run" in sys.argv
KEEP_DAYS = pub.KEEP_DAYS


def say(msg):
    print(("（试运行）" if DRY else "") + msg, flush=True)


def try_build_events(base, day):
    """那天的时间线事件文件缺了：先自己补一次再决定删不删原文（build 只读硬盘、不连手机、不调模型，narrate=keep 沿用已有叙述）。补出来返回 True。
    2026-11-10 起：以前缺了就只留着原文并每天飞书一条「事件文件没生成」，一个月里发了 9 条，补一次就能解决的事不该打扰本人。"""
    if DRY:
        return False
    key = next((k for k, v in PC.all_devices().items() if v.get("label") == os.path.basename(base)), None)
    if not key:
        return False
    try:
        from tl import build as tlb
        data = tlb.build(day, key, narrate="keep")
        try:
            from tl import view
            view.write(data)
        except ImportError:
            pass
        return os.path.exists(core.events_path(day))
    except (Exception, SystemExit) as e:
        print(f"{os.path.basename(base)}：自己补 {day} 的时间线事件没成（{type(e).__name__}: {str(e)[:100]}）", flush=True)
        return False


def clean_raw_text(base):
    """通知原文、短信通话原文：超过 KEEP_DAYS 天、且那天的事件文件已生成才删。事件文件缺了先自己补（try_build_events），补不出来才留着原文并提醒。"""
    cut = (dt.date.today() - dt.timedelta(days=KEEP_DAYS)).isoformat()
    gone, kept_back = 0, []
    for pattern in ("notifications/*.jsonl", "extra/raw/*.json"):
        for p in sorted(glob.glob(os.path.join(base, pattern))):
            m = re.match(r"(\d{4}-\d{2}-\d{2})", os.path.basename(p))
            if not m or m.group(1) >= cut:
                continue
            if not os.path.exists(core.events_path(m.group(1))) and not try_build_events(base, m.group(1)):
                kept_back.append(m.group(1))
                continue
            if not DRY:
                os.remove(p)
            gone += 1
    if gone:
        say(f"{os.path.basename(base)}：删了 {gone} 个 {KEEP_DAYS} 天前的通知、短信通话原文")
    if kept_back:
        say(f"{os.path.basename(base)}：{sorted(set(kept_back))} 的时间线事件还没生成，原文先留着（要补跑 build_timeline.py）")
        if not DRY:
            PC.notify(f"【手机清理】{os.path.basename(base)} 有 {len(set(kept_back))} 天的原文过期了，但时间线事件文件没生成，先留着没删：{', '.join(sorted(set(kept_back))[:5])}。"
                      "跑 `python3 scripts/build_timeline.py 日期` 补出来。", f"retention-missing-events-{dt.date.today():%Y%m%d}")


def main():
    if not PC.all_devices():
        print("[跳过] 手机上的清理：没配手机（设备清单是空的）", flush=True)
    for k, v in PC.all_devices().items():
        if v.get("retired"):         # 退役的手机不连、不清、不提醒（见 phone_cleanup.main）
            continue
        try:
            d = PC.adb_target(v, pc.ADB)
            if not d:
                continue
            if PC.xiaomi_recorder():
                pc.clean_phone(v["name"], d, v["label"])
            pc.check_leftover(v["name"], d, v["label"])
        except Exception as e:
            print(f"{v['name']}：出错 {type(e).__name__}: {e}", flush=True)
    try:
        phones = PC.phones_root()
        disk_ok = os.path.isdir(phones) and (os.path.ismount(PC.data_root()) if PC.data_root().startswith("/Volumes/") else True)
    except Exception:       # 数据根没配
        phones, disk_ok = "", False
    if disk_ok:
        for d in sorted(os.listdir(phones)):
            base = os.path.join(phones, d)
            if d.startswith("_") or not os.path.isdir(base):
                continue
            try:
                note = pub.cleanup(base, dry=DRY)
                if note:
                    say(f"{d}：{note}")
                clean_raw_text(base)
            except Exception as e:
                print(f"{d}：硬盘清理出错 {type(e).__name__}: {e}", flush=True)
    else:
        print("数据盘没插或还没有手机数据目录，硬盘清理跳过", flush=True)
    pc.clean_mac()
    pc.clean_old_scratch()
    print("清理完成", flush=True)


if __name__ == "__main__":
    main()
