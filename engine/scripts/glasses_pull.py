#!/usr/bin/env python3
"""glasses_pull：把手机上 GlassCam 攒的眼镜照片拉到电脑的数据盘，并生成按天的清单、覆盖说明、时间线 inbox。

  PHONE_ID=main python3 scripts/glasses_pull.py            拉取（手机在 Wi-Fi 上，或待拉不多时才拉）
  PHONE_ID=main python3 scripts/glasses_pull.py --force    不管 Wi-Fi，全拉
  PHONE_ID=main python3 scripts/glasses_pull.py --dry-run  只看会拉什么，不写不删
  PHONE_ID=main python3 scripts/glasses_pull.py --rebuild  不拉，只按硬盘上现有的照片重生成清单、覆盖、inbox

手机上 GlassCam（源码在 App 源码目录，配置 phone.app_source_dir）把眼镜热点传下来的照片放 files/raw/<日期>/，眼镜时钟已校时，文件名就是拍摄时刻
YYYYMMDDHHMMSSmmm.JPG（北京时间，精确到毫秒）；同时记 shots/<日期>.jsonl（每次拍照请求与回包）、events/<日期>.jsonl（连接、传输、状态变化）。

存到 <数据根>/个人记录/：
  眼镜/原料/<YYYY-MM-DD>/HHMMSS_mmm.jpg      原件（校验 sha256 一致才算数；文件名 2000 年开头的是没校时拍的，放 眼镜/原料/_未校时/）
  眼镜/清单/<YYYY-MM-DD>.json                 当天每张的时刻（t、s 是眼镜钟；s_phone 是按校时模型反推的手机时刻，2026-10-16 起）、大小、sha256
  眼镜/覆盖/<YYYY-MM-DD>.json                 哪些时段拍了、哪些没拍、为什么
  眼镜/运行记录/<YYYY-MM-DD>/{shots,events}.jsonl   手机端原始记录副本，排障用
  时间线/inbox/眼镜/<YYYY-MM-DD>.jsonl         拍摄段事件（lane「画面」，时间用 s_phone，没有就用眼镜钟）；看图理解产生的场景事件（kind scene）由理解步骤写，本脚本重生成时保留

删手机上的：照片校验一致后删（手机这份只是中转，原件在眼镜和硬盘上）；shots/events 只删 3 天前的，且硬盘上已有副本。
"""
import sys as _sys  # noqa: E402
if __name__ == "__main__" and {"-h", "--help"} & set(_sys.argv[1:]):     # 2026-10-17：只打印用法就退出。以前不认 --help，拿它试用法会真跑一遍（拉取、删手机上的文件、清理、转写）
    print(__doc__)
    _sys.exit(0)
import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from phonelab import DEV  # noqa: E402
import photo_cadence  # noqa: E402
import phone_conf as PC  # noqa: E402
import prconfig  # noqa: E402
if __name__ == "__main__":     # 眼镜线是可选的：没开、没配手机就干净退出（--help 已在上面处理；被别的脚本 import 时不受影响）
    if not prconfig.get("lines.glasses", False):
        print("[跳过] 眼镜线没开（lines.glasses=false）")
        sys.exit(0)
    PC.need_phone("glasses_pull")

ADB = prconfig.tool("adb")
DISK = PC.data_root()
BASE = os.path.join(DISK, prconfig.get("paths.base_dir_name"))
GL = os.path.join(BASE, "眼镜")
RAW = os.path.join(GL, "原料")
LIST = os.path.join(GL, "清单")
COVER = os.path.join(GL, "覆盖")
RUNS = os.path.join(GL, "运行记录")
INBOX = os.path.join(PC.tl_root(), "inbox", "眼镜")
PKG = PC.app_package()
PD = PC.app_files_dir()
SPAN_GAP = photo_cadence.GAP_SEC  # 相邻两张超过这么久（拍照间隔表推出：最长正常间隔 + 余量，现 30 分钟，见 photo_cadence.py）就算两个拍摄段
FORCE = "--force" in sys.argv
DRY = "--dry-run" in sys.argv
REBUILD = "--rebuild" in sys.argv
NAME = re.compile(r"^(\d{4})(\d{2})(\d{2})(\d{2})(\d{2})(\d{2})(\d{3})\.(\w+)$")


def log(msg):
    print(f"{dt.datetime.now():%H:%M:%S} {msg}", flush=True)


def sh(cmd, timeout=120):
    r = subprocess.run([ADB, "-s", DEV, "shell", cmd], capture_output=True, timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError(f"adb shell {cmd!r} 失败：{r.stderr.decode(errors='replace')[:200]}")
    return r.stdout.decode("utf-8", errors="replace")


def sha_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def on_wifi():
    out = sh("ip -o route get 223.5.5.5 2>/dev/null; true")
    m = re.search(r"\bdev (\w+)", out)
    return bool(m and m.group(1).startswith("wlan"))


def sec_of_day(h, m, s, ms=0):
    return h * 3600 + m * 60 + s + ms / 1000.0


def hms(sec):
    sec = int(sec)
    return f"{sec // 3600:02d}:{sec % 3600 // 60:02d}"


# ---------- 拉取 ----------

def list_phone_raw():
    """返回 [(相对路径, 大小, sha256)]，不含 .part。"""
    out = sh(f"cd {PD}/raw 2>/dev/null && for f in */*; do case $f in *.part|'*/*') ;; *) echo \"$(stat -c %s $f) $(sha256sum $f | cut -d' ' -f1) $f\";; esac; done; true", timeout=300)
    rows = []
    for line in out.splitlines():
        p = line.split(" ", 2)
        if len(p) == 3 and p[0].isdigit():
            rows.append((p[2], int(p[0]), p[1]))
    return rows


def dest_for(rel):
    folder, name = rel.split("/", 1)
    m = NAME.match(name)
    if not m:
        return os.path.join(RAW, "_其他", name)
    y, mo, d, h, mi, s, ms, ext = m.groups()
    if y == "2000":
        return os.path.join(RAW, "_未校时", name)
    return os.path.join(RAW, f"{y}-{mo}-{d}", f"{h}{mi}{s}_{ms}.{ext.lower()}")


def pull_photos(rows):
    got = skipped = bad = 0
    touched = set()
    tmpdir = os.path.join(GL, ".tmp")
    for rel, size, sha in rows:
        dest = dest_for(rel)
        day = os.path.basename(os.path.dirname(dest))
        if os.path.exists(dest) and sha_file(dest) == sha:
            skipped += 1
        else:
            if DRY:
                log(f"[dry] 会拉 {rel} → {dest}")
                continue
            os.makedirs(tmpdir, exist_ok=True)
            tmp = os.path.join(tmpdir, os.path.basename(rel))
            r = subprocess.run([ADB, "-s", DEV, "pull", f"{PD}/raw/{rel}", tmp], capture_output=True, timeout=300)
            if r.returncode != 0 or not os.path.exists(tmp) or sha_file(tmp) != sha:
                log(f"校验失败，不删手机上的：{rel}")
                bad += 1
                if os.path.exists(tmp):
                    os.remove(tmp)
                continue
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            if os.path.exists(dest):  # 同名但内容不同：别覆盖，加后缀并存
                dest = dest.rsplit(".", 1)[0] + "_b." + dest.rsplit(".", 1)[1]
            os.replace(tmp, dest)
            got += 1
        if not DRY:
            if sha_file(dest) == sha:
                sh(f"rm -f {PD}/raw/{rel}")
                touched.add(day)
    if not DRY:
        sh(f"rmdir {PD}/raw/* 2>/dev/null; true")
    return got, skipped, bad, touched


def pull_run_records():
    """shots/events 的 jsonl 复制到硬盘；3 天前的在手机上删掉。返回涉及的日期。"""
    days = set()
    out = sh(f"ls {PD}/shots {PD}/events 2>/dev/null; true")
    names = sorted({x for x in out.split() if re.match(r"^\d{8}\.jsonl$", x)})
    today = dt.date.today()
    for n in names:
        d = dt.datetime.strptime(n[:8], "%Y%m%d").date()
        day = d.isoformat()
        days.add(day)
        if DRY:
            continue
        for kind in ("shots", "events"):
            tmp = os.path.join(GL, ".tmp", f"{kind}-{n}")
            os.makedirs(os.path.dirname(tmp), exist_ok=True)
            r = subprocess.run([ADB, "-s", DEV, "pull", f"{PD}/{kind}/{n}", tmp], capture_output=True, timeout=120)
            if r.returncode != 0:
                continue
            dst_dir = os.path.join(RUNS, day)
            os.makedirs(dst_dir, exist_ok=True)
            dst = os.path.join(dst_dir, f"{kind}.jsonl")
            os.replace(tmp, dst)
            if (today - d).days >= 3 and os.path.getsize(dst) > 0:
                sh(f"rm -f {PD}/{kind}/{n}")
    return days


# ---------- 清单 / 覆盖 / inbox ----------

def read_jsonl(path):
    rows = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        rows.append(json.loads(line))
                    except ValueError:
                        pass
    except OSError:
        pass
    return rows


def day_photos(day):
    d = os.path.join(RAW, day)
    out = []
    if not os.path.isdir(d):
        return out
    for n in sorted(os.listdir(d)):
        m = re.match(r"^(\d{2})(\d{2})(\d{2})_(\d{3})", n)
        if not m or n.startswith("."):
            continue
        h, mi, s, ms = (int(x) for x in m.groups())
        p = os.path.join(d, n)
        out.append({"file": n, "t": f"{h:02d}:{mi:02d}:{s:02d}.{ms:03d}", "s": round(sec_of_day(h, mi, s, ms), 3),
                    "size": os.path.getsize(p), "sha256": sha_file(p)})
    return out


def write_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(path + ".tmp", path)


def spans(photos):
    out = []
    for p in photos:
        if out and p["s"] - out[-1]["e"] <= SPAN_GAP:
            out[-1]["e"] = p["s"]
            out[-1]["n"] += 1
        else:
            out.append({"s": p["s"], "e": p["s"], "n": 1})
    return out


CLOCK_RATES = [0.78 + 0.005 * i for i in range(45)]   # 眼镜钟相对手机钟的走速范围
SKIP_PHOTO = 4.0       # 照片没对上任何 App 拍照（别的方式拍的）的代价
SKIP_ACK = 4.0         # 已经传过的时段里，App 拍了但没有对应照片的代价
SKIP_ACK_LATE = 0.5    # 最近一次成功传输之后拍的，照片还在眼镜里，没对上很正常
GATE_Z = 2.0           # 误差超过 2 倍容差不配对


def _sync_points(day, events, sod):
    """手机每次成功校时的时刻（当天的秒数，可为负：取前一天的最后几次，给凌晨第一批拍照用）。"""
    pts = [sod(e["t"]) for e in events if e.get("ev") == "sync_time" and e.get("ok") and "t" in e]
    try:
        prev = (dt.datetime.strptime(day, "%Y-%m-%d") - dt.timedelta(days=1)).strftime("%Y-%m-%d")
        d0 = dt.datetime.strptime(day, "%Y-%m-%d")
        for e in read_jsonl(os.path.join(RUNS, prev, "events.jsonl")):
            if e.get("ev") == "sync_time" and e.get("ok") and "t" in e:
                pts.append((dt.datetime.fromtimestamp(e["t"] / 1000.0) - d0).total_seconds())
    except Exception:  # noqa: BLE001
        pass
    return sorted(set(pts))


def _predict(a, syncs, r):
    """手机时刻 a 的快门，在眼镜钟上应该是几点；返回 (预测值, 容差秒)。没有更早的校时点就当作刚校过、容差放宽。"""
    s = max([x for x in syncs if x <= a], default=None)
    if s is None:
        return a, 120.0
    return s + r * (a - s), 8.0 + 0.04 * (a - s)


def _align(acks, phs, syncs, r, last_tr):
    """acks（手机时刻）和照片（眼镜钟时刻）的序列对齐。返回 (总代价, [(ack下标, 照片下标)])。"""
    n, m = len(acks), len(phs)
    pred = [_predict(a, syncs, r) for a in acks]
    skip_a = [SKIP_ACK if a <= last_tr else SKIP_ACK_LATE for a in acks]
    INF = 1e18
    cost = [[INF] * (m + 1) for _ in range(n + 1)]
    back = [[None] * (m + 1) for _ in range(n + 1)]
    cost[0][0] = 0.0
    for i in range(n + 1):
        for j in range(m + 1):
            c = cost[i][j]
            if c >= INF:
                continue
            if i < n and c + skip_a[i] < cost[i + 1][j]:
                cost[i + 1][j], back[i + 1][j] = c + skip_a[i], "a"
            if j < m and c + SKIP_PHOTO < cost[i][j + 1]:
                cost[i][j + 1], back[i][j + 1] = c + SKIP_PHOTO, "p"
            if i < n and j < m:
                g, tol = pred[i]
                z = abs(phs[j] - g) / tol
                if z <= GATE_Z and c + z * z < cost[i + 1][j + 1]:
                    cost[i + 1][j + 1], back[i + 1][j + 1] = c + z * z, "m"
    pairs, i, j = [], n, m
    while i > 0 or j > 0:
        b = back[i][j]
        if b == "m":
            pairs.append((i - 1, j - 1)); i -= 1; j -= 1
        elif b == "a":
            i -= 1
        else:
            j -= 1
    pairs.reverse()
    return cost[n][m], pairs


def _phone_time(g, syncs, r):
    """眼镜钟上的 g 秒，反推成手机时刻（拿来跟 manual_shot 的上报时刻比）。"""
    best, bv = g, 1e18
    for k, s in enumerate(syncs):
        p = s + (g - s) / r
        nxt = syncs[k + 1] if k + 1 < len(syncs) else 1e9
        v = max(0.0, s - p, p - nxt)
        if v < bv:
            best, bv = min(max(p, s), nxt), v
    return best


def classify_by_clock(day, ps, acks, events, sod):
    """按校时点 + 走速模型给照片分来源（见 classify 的说明）。能解释就写 source 并返回 True；不能就不动 ps 返回 False。"""
    syncs = _sync_points(day, events, sod)
    if not syncs or not acks or not ps:
        return False
    trs = [sod(e["t"]) for e in events if e.get("ev") == "transfer" and e.get("ok") and e.get("files", 0) > 0 and "t" in e]
    last_tr = max(trs) if trs else 1e9
    phs = [p["s"] for p in ps]
    best = None
    for r in CLOCK_RATES:
        c, pairs = _align(acks, phs, syncs, r, last_tr)
        if best is None or c < best[0]:
            best = (c, r, pairs)
    c, r, pairs = best
    due = [a for a in acks if a <= last_tr]
    matched_due = sum(1 for i, _j in pairs if acks[i] <= last_tr)
    if due and matched_due < 0.6 * len(due):
        return False
    if not due and len(pairs) < 0.6 * min(len(acks), len(ps)):
        return False
    for _i, j in pairs:
        ps[j]["source"], ps[j]["source_basis"] = "timed", f"clock_model r={r:.3f}"
    extra = [j for j in range(len(ps)) if "source" not in ps[j]]
    # 多出来的照片：按 manual_shot（手机当场数到手动拍）认领，每次上报认领 manual 张、挑上报时刻之前最近的
    first = min([e["t"] for e in events if "t" in e] or [0])
    t_first = sod(first) if first else 0
    pt = {j: _phone_time(ps[j]["s"], syncs, r) for j in extra}
    ms_events = sorted((sod(e["t"]), max(1, int(e.get("manual", 1)))) for e in events if e.get("ev") == "manual_shot" and "t" in e)
    free = set(extra)
    for t_det, cnt in ms_events:
        for _ in range(cnt):
            cand = [j for j in free if t_det - 6 * 3600 <= pt[j] <= t_det + 40]
            if not cand:
                break
            j = max(cand, key=lambda x: pt[x])
            free.discard(j)
            ps[j]["source"], ps[j]["source_basis"] = "manual", f"manual_shot@{hms(t_det)[:8]}"
    for j in free:
        if min(pt[j], ps[j]["s"]) < t_first - 20:
            ps[j]["source"], ps[j]["source_basis"] = "unknown", "before_run_records"
        else:
            ps[j]["source"], ps[j]["source_basis"] = "manual_probable", "clock_model_unmatched"
    # 眼镜钟校时后走慢，文件名里的时间越往后越偏早（10-16 晚 21:56 的拍照文件名是 21:48）；用同一个模型把每张照片反推成手机时刻，
    # 时间线 inbox 用它（清单里原来的 t、s 仍是眼镜钟，不动，免得破坏对齐和已有的下游）。推不出合理值（偏差超过 30 分钟）就不写，inbox 退回眼镜钟。
    for p in ps:
        sp_ = _phone_time(p["s"], syncs, r)
        if abs(sp_ - p["s"]) <= 1800:
            p["s_phone"] = round(sp_, 1)
    return True


def classify(day, photos):
    """给当天每张照片打 source 标记：timed（App 定时/策略拍的）、manual（本人按快门拍的，已被手机实时数到）、
    manual_probable（对不上任何 App 拍照记录，多半是本人手动拍的）、unknown（手机端当天没有运行记录）。

    依据（手机端 shots.jsonl 的成功回包 + events.jsonl 的 manual_shot，见 CamService.countReport）：
    1. 张数对得上（App 拍的 + 数到的手动拍 == 硬盘上的照片数）：两边都按时间排序，一一对应，不受眼镜时钟漂移影响（basis=order）；
    2. 对不上（比如手动拍的时候手机没连着、没数到）：先用 App 拍的时刻估眼镜时钟和手机时钟的偏差，再就近配对（±30 秒），
       配不上的标 manual_probable（basis=time）。
    眼镜时钟约每小时漂 10 秒、每 3 小时校一次时，所以不能直接拿文件名时间去对 App 的拍照时刻。

    2026-10-16 起先走第 0 种（clock_model，见 classify_by_clock）：手机每次校时（events 里 sync_time ok）后，眼镜钟被设成当时的手机时间，
    之后比手机走得慢（实测快门时刻离校时越久差得越多，约慢 13–18%，所以不是固定偏差）。按「校时点 + 比例 × 经过时间」预测每个 App 拍照时刻
    在眼镜钟上的位置，整条序列做动态规划对齐（允许有的 App 拍照还没传到、有的照片 App 不知道），对不上的才是别的方式拍的；
    再按 manual_shot 事件把这些多出来的照片认成「手机当场数到的手动拍」。对不齐（样本太少或误差太大）才退回下面的旧办法。
    """
    shots = read_jsonl(os.path.join(RUNS, day, "shots.jsonl"))
    events = read_jsonl(os.path.join(RUNS, day, "events.jsonl"))
    d0 = dt.datetime.strptime(day, "%Y-%m-%d")

    def sod(ms):
        return (dt.datetime.fromtimestamp(ms / 1000.0) - d0).total_seconds()

    av = [p for p in photos if not re.search(r"\.(jpe?g|png|heic)$", p["file"], re.I)]   # 录音、录像不是拍照，不参与配对也不算「手动拍」
    for p in av:
        p["source"], p["source_basis"] = "av", "not_photo"
    ps = sorted((p for p in photos if p not in av), key=lambda x: x["s"])
    if not shots and not events:
        for p in ps:
            p["source"], p["source_basis"] = "unknown", "no_run_records"
        return {"timed": 0, "manual": 0, "manual_probable": 0, "unknown": len(ps)} | ({"av": len(av)} if av else {})
    acks = sorted(sod(r.get("req_ms") or r["t"]) for r in shots if r.get("ack") and "t" in r)
    if classify_by_clock(day, ps, acks, events, sod):
        cnt = {k: sum(1 for p in ps if p["source"] == k) for k in ("timed", "manual", "manual_probable", "unknown")}
        if av:
            cnt["av"] = len(av)
        return cnt
    manual = []
    for e in events:
        if e.get("ev") == "manual_shot" and "t" in e:
            manual += [sod(e["t"]) - 1.4] * max(1, int(e.get("manual", 1)))   # 上报比实际按快门晚约 1.4 秒
    manual.sort()
    exp = sorted([(t, "timed") for t in acks] + [(t, "manual") for t in manual])
    if len(exp) == len(ps):
        for (t, kind), p in zip(exp, ps):
            p["source"], p["source_basis"] = kind, "order"
    else:
        # 眼镜时钟会漂（实测 10-15 下午比手机慢 47–60 秒），所以不用固定偏差：从第一对开始沿时间往后走，偏差跟着上一对更新（滑动估计），
        # 每个 App 拍照时刻在「预测位置 ±45 秒」里找最近的没配过的照片。
        offs = []
        for t, _k in exp:
            near = min(ps, key=lambda x: abs(x["s"] - t), default=None)
            if near is not None and abs(near["s"] - t) <= 90:
                offs.append(near["s"] - t)
        offs.sort()
        off = offs[len(offs) // 2] if offs else 0
        used = set()
        for t, kind in exp:
            best, bd = None, 1e9
            for i, p in enumerate(ps):
                dlt = p["s"] - t
                if i in used or abs(dlt) > 90:
                    continue
                score = min(abs(dlt - off), abs(dlt))   # 跟着预测的偏差，或者眼镜刚校过时（偏差接近 0）
                if score <= 15 or abs(dlt - off) <= 50:
                    if score < bd:
                        best, bd = i, score
            if best is not None:
                used.add(best)
                ps[best]["source"], ps[best]["source_basis"] = kind, "time"
                off = 0.5 * off + 0.5 * (ps[best]["s"] - t)
        first = min([r["t"] for r in shots + events if "t" in r] or [0])
        t_first = sod(first) if first else 0
        for i, p in enumerate(ps):
            if i in used:
                continue
            if p["s"] < t_first + (offs[0] if offs else 0) - 20:
                p["source"], p["source_basis"] = "unknown", "before_run_records"   # 手机端当天第一条记录之前拍的（别的方式拍的测试照）
            else:
                p["source"], p["source_basis"] = "manual_probable", "time"
    cnt = {"timed": 0, "manual": 0, "manual_probable": 0, "unknown": 0}
    for p in ps:
        cnt[p["source"]] += 1
    if av:
        cnt["av"] = len(av)
    return cnt


def build_inbox(day, photos):
    path = os.path.join(INBOX, f"{day}.jsonl")
    keep = [r for r in read_jsonl(path) if r.get("kind") not in ("shoot_span", "manual_photo")]  # 理解步骤写的场景事件原样保留
    ev = []
    # 时间用手机时刻（classify_by_clock 写的 s_phone），没有就用眼镜钟的 s；清单文件本身不变
    photos = sorted(({**p, "s": p.get("s_phone", p["s"]), "t": hms(p.get("s_phone", p["s"]))} if "s_phone" in p else p for p in photos),
                    key=lambda x: x["s"])
    for p in photos:
        if p.get("source") in ("manual", "manual_probable"):
            sure = p["source"] == "manual"
            ev.append({"lane": "画面", "kind": "manual_photo", "title": f"本人手动拍了一张照片（{p['t'][:5]}）" + ("" if sure else "（多半）"),
                       "s": int(p["s"]), "e": int(p["s"]) + 1, "imp": 2 if sure else 1,
                       "detail": ("本人按眼镜快门拍的（手机当场数到了），不是定时拍；" if sure else "对不上任何 App 拍照记录，多半是本人按快门拍的（也可能是调试时电脑直接发的指令拍的）；")
                                 + "要单独看、用原图（不压缩）、写详细，画面里有文字就把文字读出来",
                       "meta": {"path": f"眼镜/原料/{day}/{p['file']}", "file": p["file"], "source": p["source"], "basis": p.get("source_basis", "")}})
    for sp in spans(photos):
        gap = (sp["e"] - sp["s"]) / max(1, sp["n"] - 1) / 60 if sp["n"] > 1 else 0
        ev.append({"lane": "画面", "kind": "shoot_span",
                   "title": f"眼镜拍了 {sp['n']} 张（{hms(sp['s'])}–{hms(sp['e'])}）",
                   "s": int(sp["s"]), "e": int(sp["e"]) + 1, "imp": 0,
                   "detail": f"约每 {gap:.0f} 分钟一张，还没看图" if sp["n"] > 1 else "单张，还没看图",
                   "meta": {"path": f"眼镜/原料/{day}/", "n": sp["n"]}})
    rows = sorted(keep + ev, key=lambda r: (r.get("s", 0), r.get("kind", "")))
    os.makedirs(INBOX, exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    os.replace(path + ".tmp", path)


def build_cover(day, photos):
    """覆盖说明：先按手机上记的状态变化切成段（拍摄中/夜间/在家/暂停），拍摄中再按照片间隔找缺口并找原因。"""
    events = read_jsonl(os.path.join(RUNS, day, "events.jsonl"))
    shots = read_jsonl(os.path.join(RUNS, day, "shots.jsonl"))
    d0 = dt.datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=None)

    def secs(t_ms):
        return (dt.datetime.fromtimestamp(t_ms / 1000.0) - d0).total_seconds()

    states = []  # (秒, 原因)
    for e in events:
        if e.get("ev") == "state" and "t" in e:
            states.append((secs(e["t"]), e.get("reason", "?")))
    states.sort()
    cur_end = 86400
    periods = []
    if not states:
        periods.append({"s": 0, "e": cur_end, "state": "unknown", "reason": "手机端没有这天的状态记录"})
    else:
        if states[0][0] > 0:
            periods.append({"s": 0, "e": int(states[0][0]), "state": "unknown", "reason": "手机端当天首条记录之前没有数据（程序未运行或旧版本）"})
        for i, (s, reason) in enumerate(states):
            e = states[i + 1][0] if i + 1 < len(states) else min(cur_end, secs(time.time() * 1000) if day == dt.date.today().isoformat() else cur_end)
            if e <= s:
                continue
            periods.append({"s": int(s), "e": int(e), "state": "shooting" if reason == "ok" else "not_shooting", "reason": reason})
    why = {"night": "夜间窗口外不拍", "home": "在家不拍", "paused": "手动暂停", "disabled": "开关关闭", "ok": "在拍"}
    # 已拍未传：手机端记到眼镜应答了快门（ack），但那之后还没有一次成功传输 → 照片还在眼镜里，电脑上的清单暂时没有。
    # 只对当天算（过了零点，下一天的传输会把它们带过来）；这样清单里"空着的一段"能和"真的没拍"分开。
    last_tr = max([e["t"] for e in events if e.get("ev") == "transfer" and e.get("ok") and "t" in e] or [0])
    waiting = [x for x in shots if x.get("ack") and x.get("t", 0) > last_tr] if day == dt.date.today().isoformat() else []
    wait_s = [secs(x["t"]) for x in waiting]
    out = []
    for p in periods:
        if p["state"] == "shooting":
            ps = [x for x in photos if p["s"] <= x["s"] < p["e"]]
            conn_fail = [e for e in events if e.get("ev") == "connect_fail" and p["s"] <= secs(e["t"]) < p["e"]]
            busy = [x for x in shots if x.get("skip") == "glasses_busy" and p["s"] <= secs(x["t"]) < p["e"]]
            low = [x for x in shots if x.get("skip") == "glasses_low" and p["s"] <= secs(x["t"]) < p["e"]]
            p["photos"] = len(ps)
            p["detail"] = []
            if conn_fail:
                p["detail"].append(f"连不上眼镜 {len(conn_fail)} 次（眼镜没开机、太远或被别的应用占着）")
            if busy:
                p["detail"].append(f"眼镜忙（传输中）错过 {len(busy)} 次")
            if low:
                p["detail"].append(f"眼镜电量低于下限，跳过 {len(low)} 次")
            # 拍摄中且超过断开阈值（photo_cadence.GAP_SEC，现 30 分钟）没一张，标出缺口
            gaps = []
            last = p["s"]
            for x in ps + [{"s": p["e"]}]:
                if x["s"] - last > photo_cadence.GAP_SEC:
                    gaps.append({"s": int(last), "e": int(x["s"])})
                last = x["s"]
            if gaps:
                for g in gaps:
                    k = sum(1 for w in wait_s if g["s"] <= w < g["e"])
                    if k:
                        g["shot_not_transferred"] = k  # 这一段里手机记到拍了、但照片还在眼镜上没传过来的张数
                p["photo_gaps"] = gaps               # 旧名 gaps_over_25min（阈值当时写死 25 分钟）；读的一方两个名字都认
                p["gap_over_s"] = photo_cadence.GAP_SEC   # 这些缺口是按多少秒判的，读的人据此写文案，不再各自写死
            k = sum(1 for w in wait_s if p["s"] <= w < p["e"])
            if k:
                p["detail"].append(f"另有 {k} 张已拍、还在眼镜上没传到电脑（传输每隔一段时间一次，传完清单会补上）")
            p["reason"] = why["ok"]
        else:
            p["reason"] = why.get(p["reason"], p["reason"]) if p["state"] == "not_shooting" else p["reason"]
        out.append(p)
    write_json(os.path.join(COVER, f"{day}.json"), {
        "date": day, "generated": dt.datetime.now().isoformat(timespec="seconds"), "photos": len(photos),
        "first": photos[0]["t"] if photos else None, "last": photos[-1]["t"] if photos else None,
        "shot_not_transferred": {"n": len(waiting), "times": [hms(w) for w in wait_s],
                                 "last_transfer": hms(secs(last_tr)) if last_tr else None} if waiting else None,
        "note": "s/e 是距当天 0 点的秒数；state: shooting 在拍、not_shooting 按规矩不拍、unknown 手机端没记录",
        "periods": out})


def build_day(day):
    photos = day_photos(day)
    src = classify(day, photos)
    # 人工修正：演练、测试时拍的不能当本人手动拍（「个人记录整理」要求）。眼镜/来源修正.json：{"2026-10-16": {"101502_123.jpg": "test"}}
    try:
        fix = json.load(open(os.path.join(GL, "来源修正.json"), encoding="utf-8")).get(day, {})
    except (OSError, ValueError):
        fix = {}
    if fix:
        for p in photos:
            if p["file"] in fix:
                p["source"], p["source_basis"] = fix[p["file"]], "override"
        src = {}
        for p in photos:
            src[p["source"]] = src.get(p["source"], 0) + 1
    write_json(os.path.join(LIST, f"{day}.json"), {"date": day, "count": len(photos), "sources": src, "photos": photos})
    build_cover(day, photos)
    build_inbox(day, photos)
    return len(photos)


def liveness():
    """手机上的 App 过了下次醒来时间还没醒（被停、被冻、进程没了）就广播 Tick 拉一把。10 分钟内的迟到不算（系统会延后闹钟）。"""
    try:
        st = json.loads(sh(f"cat {PD}/status.json"))
        nxt = dt.datetime.fromisoformat(st["next_wake"])
        late = (dt.datetime.now(nxt.tzinfo) - nxt).total_seconds()
        if late > 600:
            log(f"App 已超过下次醒来时间 {late / 60:.0f} 分钟没动，广播 Tick 拉起")
            sh(f"am broadcast -n {PKG}/.Tick >/dev/null 2>&1; true")
    except Exception as e:  # noqa: BLE001
        log(f"看不到 App 状态（{e}），广播 Tick 试一下")
        try:
            sh(f"am broadcast -n {PKG}/.Tick >/dev/null 2>&1; true")
        except Exception:  # noqa: BLE001
            pass


def main():
    if not os.path.isdir(DISK):
        log(f"数据目录 {DISK} 不存在（外接硬盘没挂载？），退出")
        return 2
    days = set()
    if not REBUILD:
        try:
            rows = list_phone_raw()
        except Exception as e:  # noqa: BLE001
            log(f"连不上手机：{e}")
            return 3
        liveness()
        total = sum(r[1] for r in rows)
        log(f"手机上待拉 {len(rows)} 个文件 {total / 1e6:.1f}MB")
        if rows and not FORCE and not DRY and total > 30e6 and not on_wifi():
            log("手机在移动数据上且待拉超过 30MB，等 Wi-Fi 再拉（--force 可强拉）")
            rows = []
        got, skipped, bad, touched = pull_photos(rows)
        log(f"拉到 {got}，已在硬盘跳过 {skipped}，校验失败 {bad}")
        days |= touched
        if not DRY:
            days |= pull_run_records()
    else:
        days = {d for d in os.listdir(RAW) if re.match(r"^\d{4}-\d{2}-\d{2}$", d)} if os.path.isdir(RAW) else set()
    days.add(dt.date.today().isoformat())
    if DRY:
        return 0
    for day in sorted(days):
        n = build_day(day)
        log(f"{day}：清单 {n} 张，覆盖、inbox 已更新")
    return 0


if __name__ == "__main__":
    sys.exit(main())
