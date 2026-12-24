#!/usr/bin/env python3
"""wx_voice：在微信会话里发一条语音条（真机验证通过）。

微信不能把音频文件当语音条发，只能在会话里长按「按住说话」现场录。做法：长按录音键的同时，让手机自己的扬声器播一段合成语音，麦克风录进去：
  1. 合成音频（--text 用 TTS：默认 macOS say 的 Tingting；--tts minimax 用 MiniMax 克隆/预设音色；或直接给 --audio 文件）
  2. 推到手机 /sdcard/Download/wxvoice.m4a
  3. 手机上装着无界面播放服务 app.voiceplay（源码 scripts/voiceplay/，build.sh 编译，adb install -r；首次要
     adb shell appops set app.voiceplay MANAGE_EXTERNAL_STORAGE allow；小米会弹「USB 安装提示」要点继续安装）
  4. adb shell input swipe x y x y <ms> 在「按住说话」上原地按住（=长按录音），按下 1 秒后 am start-foreground-service 开始播放，到时间松手即发送
  5. 读回：长按最新的语音气泡 →「转文字」，转出来的字和原文对得上才算 sent_verified（微信自己的识别当证据，比看气泡「6″」可靠）

用法（在 phone-lab 目录下；前提：手机已在目标会话页，没有的话先 python3 scripts/ph.py wx chat 会话名，或用 phone_task.py run 找到会话）：
  python3 scripts/wx_voice.py --chat 会话标题 (--text 文字 [--tts say|minimax] [--voice 音色] | --audio 文件) [--no-verify] [--dry-run]
    --chat    必须等于当前会话标题（只防走错人，和 phone_send.py 同一个规矩）；标题读不出或对不上就不动。
    --dry-run 只合成、推送、核对会话页和输入栏模式，不按住、不发送。
  最后一行 RESULT {...}；退出码 0 发出且读回一致，1 发出但没核上（别重发，人工看聊天），2 没发（拒绝或出错）。

踩过的坑（别重踩）：
  - 播放不能用 am start 打开播放器（AudioPreview 是盖在微信上的半透明页：抢焦点、吞触摸，长按录音被取消，只录到 1 秒）；
    也不能先放后切回微信（后台播放被静音）。无界面前台服务不抢焦点，微信录音不被打断。
  - app_process 起 Java 播放被系统杀（Killed）；tinyplay 没权限打不开 /dev/snd。
  - 播放服务读不了 shell 推到 Android/data 下的文件（EACCES），也读不了 Download（没权限）；给它 MANAGE_EXTERNAL_STORAGE 的 appops 后读 /sdcard/Download 才行。
  - 会话列表的行位置会变（一发消息会话就顶到最前），点之前一律先 wx list 读当前位置，点完核对标题。
  - 音量：音乐流扬声器 4/15 就够转写；声音有扬声器味，不是原声。
  - 长按语音气泡的菜单在某些时刻出不来（原因没查实），换一下位置或重试；转文字要等 3–4 秒。
"""
import argparse, difflib, json, os, re, subprocess, sys, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import phone_mirror  # noqa: E402
import phonelab as P  # noqa: E402
import prconfig  # noqa: E402
import wx  # noqa: E402

ADB = prconfig.tool("adb")
PKG = "app.voiceplay"
REMOTE = "/sdcard/Download/wxvoice.m4a"
OUT = os.path.join(P.SCRATCH, "voice")


def sh(*a, timeout=20):
    return subprocess.run([ADB, "-s", P.DEV, *a], capture_output=True, text=True, timeout=timeout)


def norm(s):
    return re.sub(r"[\s，。！？、,.!?:：;；\"'“”‘’…\-—]", "", s or "")


def synth(text, tts, voice, tag, plain=False):
    os.makedirs(OUT, exist_ok=True)
    m4a = os.path.join(OUT, f"{tag}.m4a")
    if tts == "say":
        aiff = os.path.join(OUT, f"{tag}.aiff")
        subprocess.run(["say", "-v", voice or "Tingting", "-o", aiff, text], check=True)
        subprocess.run(["afconvert", "-f", "m4af", "-d", "aac", aiff, m4a], check=True)
    elif tts == "minimax":
        import minimax_tts  # noqa: E402  （scripts/minimax_tts.py，克隆说明见它的开头）
        # 默认用听过 11 种设置后选定的自然说法：calm、1.2 倍、短停顿、较长的话开头一个嗯；--plain 按原文原速
        opts = {} if plain else dict(minimax_tts.NATURAL)
        mp3 = minimax_tts.synth(text if plain else minimax_tts.natural(text), voice, os.path.join(OUT, f"{tag}.mp3"),
                                paygo=bool(voice and "(" not in voice), **opts)  # 克隆音色（id 里没有括号）要按量付费 key，套餐 key 回 1008
        subprocess.run(["afconvert", "-f", "m4af", "-d", "aac", mp3, m4a], check=True)
    else:
        raise SystemExit(f"未知 --tts {tts}")
    return m4a


def to_m4a(path, tag):
    os.makedirs(OUT, exist_ok=True)
    m4a = os.path.join(OUT, f"{tag}.m4a")
    subprocess.run(["afconvert", "-f", "m4af", "-d", "aac", path, m4a], check=True)
    return m4a


def duration(path):
    out = subprocess.run(["afinfo", path], capture_output=True, text=True).stdout
    m = re.search(r"estimated duration: ([\d.]+)", out)
    return float(m.group(1)) if m else 5.0


def ensure_screen():
    import unlock
    return unlock.ensure_unlocked(P.DEV)


def page_state(chat):
    """返回 (ok, 说明, d)：前台是微信会话页、标题等于 chat。"""
    d = wx.see()
    if wx.page_type(d) != "chat":
        return False, "前台不是微信会话页（先 ph.py wx chat 会话名）", d
    title = wx.chat_title(d)
    if norm(title) != norm(chat):
        return False, f"会话标题 {title!r} 不等于 --chat {chat!r}", d
    return True, title, d


def verify_by_transcript(expect):
    """长按最新语音气泡 →「转文字」→ 读新出现的转写文字，和 expect 比。返回 (ok, 转写文字)。
    发送后聊天会滚到底，最新的语音气泡固定在输入栏上方（1080 基准 y≈2113、靠右），不靠 OCR 找气泡（「6″」这种短字常认丢或和旧转写粘在一起）；
    转写出现在气泡下面、整屏会上滚，所以用「转文字之前没有的文字行」取新转写，不靠位置。"""
    x, y = wx.X(800), wx.Y(2113)
    before = {r["text"] for r in wx.see()["rows"]}
    for attempt in range(3):
        sh("shell", "input", "swipe", str(int(x)), str(int(y)), str(int(x)), str(int(y)), "900")
        time.sleep(0.7)
        d = wx.see()
        t = [r for r in d["rows"] if r["text"].strip() == "转文字"]
        if t:
            sh("shell", "input", "tap", str(int(t[0]["cx"])), str(int(t[0]["cy"])))
            break
        time.sleep(0.5)  # 菜单没出来：不按 BACK（没菜单时 BACK 会退出会话），原地再长按一次
    else:
        return False, "（菜单没出来）"
    time.sleep(4)
    d = wx.see()
    if wx.page_type(d) != "chat":
        return False, "（验证时离开了会话页）"
    MENU = {"倍速播放", "听筒播放", "背景播放", "收藏", "删除", "撤回", "多选", "转文字", "引用", "提醒", "连续朗读", "播放"}  # 长按菜单的字，转写前后可能被认进来
    rows = [r for r in d["rows"] if r["text"] not in before and r["text"].strip() not in MENU and wx.Y(1400) < r["cy"] < wx.Y(2230) and r["cx"] < wx.X(950)]
    text = "".join(r["text"] for r in rows)
    ratio = difflib.SequenceMatcher(None, norm(text), norm(expect)).ratio() if expect else 0
    return (ratio >= 0.75 or norm(expect) in norm(text)), text


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--chat", required=True)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--text")
    g.add_argument("--audio")
    ap.add_argument("--tts", default="say")
    ap.add_argument("--voice")
    ap.add_argument("--plain", action="store_true", help="minimax 不加自然说法（停顿、语气词、1.2 倍、calm），按原文原速合成")
    ap.add_argument("--no-verify", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    tag = time.strftime("%Y%m%d-%H%M%S")
    m4a = synth(a.text, a.tts, a.voice, tag, a.plain) if a.text else to_m4a(a.audio, tag)
    dur = duration(m4a)
    if dur > 55:
        print(json.dumps({"status": "refused", "note": "音频超过 55 秒，微信语音条上限 60 秒"}, ensure_ascii=False)); return 2
    sh("push", m4a, REMOTE)
    if not ensure_screen():
        print("RESULT " + json.dumps({"status": "error", "note": "解锁失败"}, ensure_ascii=False)); return 2

    ok, info, d = page_state(a.chat)
    if not ok:
        print("RESULT " + json.dumps({"status": "refused", "note": info}, ensure_ascii=False)); return 2
    if not wx.voice_mode(d):  # 输入栏在打字模式：点最左边的语音图标切成「按住说话」
        sh("shell", "input", "tap", str(wx.X(66)), str(wx.Y(2276)))
        time.sleep(1.0)
        ok, info, d = page_state(a.chat)
        if not ok or not wx.voice_mode(d):
            print("RESULT " + json.dumps({"status": "refused", "note": "切不到语音输入模式：" + str(info)}, ensure_ascii=False)); return 2
    if a.dry_run:
        print("RESULT " + json.dumps({"status": "dry_run", "chat": info, "duration_s": round(dur, 1)}, ensure_ascii=False)); return 0

    hold_ms = int((dur + 2.5) * 1000)
    x, y = wx.X(480), wx.Y(2276)  # 「按住说话」条正中
    before = len(wx.see()["rows"])  # noqa: F841
    phone_mirror.guard(P.DEV, P.ADB)     # 一按住就是将近一分钟，中间没有别的命令：从这一刻起重新算，窗口才不会在按住的时候收起
    p = subprocess.Popen([ADB, "-s", P.DEV, "shell", "input", "swipe", str(x), str(y), str(x), str(y), str(hold_ms)])
    time.sleep(1.0)  # 先按住（开始录音），再播放；播放服务是前台服务，不抢焦点、不打断微信录音
    r = sh("shell", "am", "start-foreground-service", "-n", f"{PKG}/.PlaySvc", "--es", "f", REMOTE)
    p.wait(timeout=hold_ms / 1000 + 10)
    time.sleep(1.2)
    res = {"status": "sent_unverified", "chat": info, "duration_s": round(dur, 1), "service": r.stdout.strip()[:80]}
    if a.text and not a.no_verify:
        okv, text = verify_by_transcript(a.text)
        res.update({"status": "sent_verified" if okv else "sent_unverified", "transcript": text})
    print("RESULT " + json.dumps(res, ensure_ascii=False))
    return 0 if res["status"] == "sent_verified" else 1


if __name__ == "__main__":
    phone_mirror.guard(P.DEV, P.ADB)     # 强制投屏：画面没投到电脑上就不动手机（退出码 5）；只拦命令行入口
    sys.exit(main())
