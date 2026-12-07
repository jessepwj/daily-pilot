#!/usr/bin/env python3
"""fix_rec_times：一次性把已有文字稿里「全天录音」句子的时间校正过来（2026-10-15）。要用 asr/.venv 的 Python：

  asr/.venv/bin/python scripts/fix_rec_times.py --phone main --dry-run     只算、只报告，不写任何东西
  asr/.venv/bin/python scripts/fix_rec_times.py --phone main               校正（先备份原文字稿和 state 再改）

背景：录音机被微信通话等占用麦克风时会暂停，同一个 mp3 里接着录，文件时长比墙钟短；旧版 audio_proc 用「文件开始时刻 + 文件内偏移」
算句子时间，所以暂停多少，后面的句子就整体早多少（10-14 下午以后早了 38–48 分钟）。依据和算法见 rec_clock.py。

做什么：
1. 先从手机上更新录音机日志的事件存档（audio/.rec_events.json；手机连不上就用已有的）。
2. 对 transcripts/*.jsonl 里每一句 src=recorder 的：偏移 = 旧 t − 该文件旧起点（来自 audio/.proc_state.json 或 speech 块 json 的 start_epoch），
   新 t = 按日志换算的真实时刻；end 跟着平移（句长不变）。只改 t、end；去掉 audio_proc 估算时留的 tl 标记；
   刷视频标记 media 是用 t 和手机使用记录比出来的，t 变了它必须重算，一并重算。别的字段（文本、说话人、声纹分、丢弃标记）一概不动。不重新转写。
3. 句子换了日期的按新日期归档（午夜附近）；重写 .md；state 里这些文件记上新的起点、暂停段、clock=log。
4. 改之前把涉及的 jsonl/md 和 .proc_state.json 备份到 transcripts/backup-before-timefix-2026-10-15/。已校正过的不会再校一次（标记文件 audio/.time_fix_20261015.json，--force 才重来）。
app_call（通话录音）不动：挂断才写完，没有暂停。
"""
import argparse, datetime as dt, glob, json, os, shutil, statistics, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import phone_conf as PC  # noqa: E402
TAG = "20261015"
BACKUP = "backup-before-timefix-2026-10-15"


def log(m):
    print(time.strftime("%H:%M:%S"), m, flush=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--phone", default="main")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--no-pull", action="store_true", help="不连手机，用已有的事件存档")
    a = ap.parse_args()
    devs = PC.all_devices()
    if not devs:      # 没配手机：这条线没开，不算故障
        print(f"[跳过] fix_rec_times：{PC.NO_PHONE_MSG}", flush=True)
        sys.exit(PC.NO_PHONE_EXIT)
    if a.phone not in devs:
        sys.exit(f"设备清单里没有 {a.phone}（有：{', '.join(devs)}）")
    os.environ["PHONE_ID"] = a.phone
    sys.argv = [sys.argv[0]] + (["--dry-run"] if a.dry_run else [])   # audio_proc 的 DRY 看 sys.argv
    import rec_clock
    import audio_proc
    base = PC.phone_base(dict(devs[a.phone], label=devs[a.phone].get("label") or a.phone))
    if not os.path.isdir(base):
        sys.exit(f"数据根不在：{base}")
    marker = os.path.join(base, "audio", f".time_fix_{TAG}.json")
    if os.path.exists(marker) and not a.force:
        sys.exit(f"已经校正过了（{marker}），要重来加 --force（会从备份里的原文字稿和 state 重新算，不是在已校正的基础上再校）")
    tdir = os.path.join(base, "transcripts")
    bdir = os.path.join(tdir, BACKUP)
    redo = a.force and os.path.exists(os.path.join(bdir, "proc_state.json"))   # 重来：读备份里的原始数据
    src_dir = bdir if redo else tdir

    # 1. 事件存档
    if not a.no_pull:
        try:
            import capture_pull
            if a.dry_run:   # 试运行也要最新事件，但不写存档
                t_pull = time.time()
                out = capture_pull.sh(f"cd '{capture_pull.REC_LOG_DIR}' 2>/dev/null && grep -hE '{rec_clock.PHONE_GREP}' "
                                      "com.android.soundrecorder.log.1 com.android.soundrecorder.log 2>/dev/null; true")
                events = rec_clock.parse_log_lines(out)
                store = {"pulled": t_pull, "events": sorted(set(events) | set(rec_clock.load_store(base)["events"]))}
            else:
                capture_pull.pull_rec_log(base)
                store = rec_clock.load_store(base)
        except Exception as e:
            log(f"手机上的日志没抽到（{type(e).__name__}: {str(e)[:120]}），用已有的事件存档")
            store = rec_clock.load_store(base)
    else:
        store = rec_clock.load_store(base)
    if not store["events"]:
        sys.exit("没有录音机事件存档，没法校正")
    events = store["events"]
    log(f"事件存档：{len(events)} 条，抽取于 {dt.datetime.fromtimestamp(store['pulled']):%m-%d %H:%M:%S}")

    # 2. 读文字稿和 state
    state_path = os.path.join(base, "audio", ".proc_state.json")
    state = json.load(open(os.path.join(bdir, "proc_state.json") if redo else state_path, encoding="utf-8"))
    day_rows = {}     # 原日期 → 原顺序的 rows
    for p in sorted(glob.glob(os.path.join(src_dir, "????-??-??.jsonl"))):
        day = os.path.basename(p)[:10]
        day_rows[day] = [json.loads(x) for x in open(p, encoding="utf-8")]

    # 每个全天录音文件：旧起点（state 里的 start；没有就用 speech 块 json 的 start_epoch）、新时钟
    files = {}
    real_name = lambda n: n[:-8] if n.endswith(".partial") else n    # 句子里的 file 是处理时的文件名，可能带 .partial
    for day, rows in day_rows.items():
        for r in rows:
            fname = real_name(r["file"]) if r.get("src") == "recorder" else None
            if fname is None or fname in files:
                continue
            key = f"recorder/{fname}"
            old_start = state.get(key, {}).get("start")
            if old_start is None:
                cj = os.path.join(base, "speech", day, r["chunk"] + ".json")
                if os.path.exists(cj):
                    old_start = json.load(open(cj, encoding="utf-8")).get("start_epoch")
            clk = rec_clock.clock_for_name(events, fname)
            files[fname] = {"key": key, "old_start": old_start, "clk": clk}
    for fname, f in sorted(files.items()):
        why = "" if f["clk"] and f["old_start"] else "（跳过：" + ("日志里没有这个文件的开始事件" if not f["clk"] else "找不到旧起点") + "）"
        if f["clk"]:
            c = f["clk"]
            log(f"文件 {fname}：旧起点 {dt.datetime.fromtimestamp(f['old_start']):%m-%d %H:%M:%S.%f}"[:-3] +
                f" → 新起点 {dt.datetime.fromtimestamp(c.start):%m-%d %H:%M:%S.%f}"[:-3] +
                f"，暂停 {len(c.pauses)} 次共 {sum((r if r else p) - p for p, r in c.pauses) / 60:.1f} 分钟 {why}")
        else:
            log(f"文件 {fname}：{why}")

    # 3. 逐句改时间
    media_cache, changed, per_file = {}, 0, {}
    new_rows_by_day, kept_order = {}, []
    cross = 0
    for day, rows in day_rows.items():
        for r in rows:
            f = files.get(real_name(r["file"])) if r.get("src") == "recorder" else None
            if f and f["clk"] and f["old_start"] is not None:
                off = r["t"] - f["old_start"]
                new_t = f["clk"].wall(off)
                dur = r["end"] - r["t"]
                per_file.setdefault(real_name(r["file"]), []).append((new_t - r["t"]) / 60)
                r = dict(r, t=new_t, end=new_t + dur)
                r.pop("tl", None)
                changed += 1
            nd = dt.datetime.fromtimestamp(r["t"]).strftime("%Y-%m-%d")
            if nd != day:
                cross += 1
            new_rows_by_day.setdefault(nd, []).append((r, f is not None and f["clk"] is not None))
    log(f"改了 {changed} 句的时间；其中换了日期的 {cross} 句")
    for fname, shifts in sorted(per_file.items()):
        log(f"  {fname}: {len(shifts)} 句，平移 {min(shifts):.1f}～{max(shifts):.1f} 分钟（中位 {statistics.median(shifts):.1f}）")

    # 4. 重算 media 标记（只对改过时间的 recorder 句子）
    for nd, items in new_rows_by_day.items():
        if nd not in media_cache:
            media_cache[nd] = audio_proc.media_intervals(base, nd)
        flips = 0
        for r, fixed in items:
            if not fixed:
                continue
            mid = (r["t"] + r["end"]) / 2
            m = any(s <= mid <= e for s, e in media_cache[nd])
            if bool(r.get("media")) != m:
                flips += 1
            r["media"] = m
        if flips:
            log(f"  {nd}：刷视频标记重算后变了 {flips} 句")

    if a.dry_run:
        log("试运行结束，没写任何东西")
        return

    # 5. 备份、写回
    os.makedirs(bdir, exist_ok=True)
    for day in day_rows:
        for ext in (".jsonl", ".md"):
            src = os.path.join(tdir, day + ext)
            if os.path.exists(src) and not os.path.exists(os.path.join(bdir, day + ext)):
                shutil.copy2(src, bdir)
    if not os.path.exists(os.path.join(bdir, "proc_state.json")):
        shutil.copy2(state_path, os.path.join(bdir, "proc_state.json"))
    log(f"原文字稿和 state 备份在 {bdir}")
    for nd, items in sorted(new_rows_by_day.items()):
        rows = [r for r, _ in items]
        rows.sort(key=lambda r: r["t"])        # 稳定排序：同一块内的顺序不变
        jl = os.path.join(tdir, f"{nd}.jsonl")
        with open(jl + ".tmp", "w", encoding="utf-8") as fh:
            for r in rows:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
        os.replace(jl + ".tmp", jl)
        audio_proc.render_md(os.path.join(tdir, f"{nd}.md"), nd, rows)
        log(f"写回 {nd}：{len(rows)} 句")
    # state 里所有全天录音文件都换成按日志的时钟（包括还没有句子的，比如正在录的那个：以后接着处理就按新时钟）
    if redo:
        state = json.load(open(state_path, encoding="utf-8"))   # 进度（done_sec、finished…）以当前的为准，只换时钟
    for key, st in state.items():
        if not key.startswith("recorder/"):
            continue
        clk = rec_clock.clock_for_name(events, key.split("/", 1)[1])
        if clk is not None:
            st["start"], st["pauses"], st["clock"] = clk.start, clk.pauses, "log"
            log(f"state {key}：起点 {dt.datetime.fromtimestamp(clk.start):%m-%d %H:%M:%S}，暂停 {len(clk.pauses)} 段")
    tmp = state_path + ".tmp"
    json.dump(state, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    os.replace(tmp, state_path)
    json.dump({"done": time.strftime("%Y-%m-%d %H:%M:%S"), "backup": bdir, "changed_rows": changed, "cross_day_rows": cross,
               "files": sorted(per_file)}, open(marker, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    log("完成。")


if __name__ == "__main__":
    main()
