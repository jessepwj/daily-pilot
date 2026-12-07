"""photoclean：看图之前的脚本清理（像语音先用人声检测砍掉静音再转写）。纯脚本，不调模型，不要 PIL 和 numpy（用 macOS 自带的 sips 把图缩成小 BMP 再读像素）。

每张图算：平均亮度 lum、亮度标准差 std、灰度熵 entropy、亮度 90% 分位 p90 与 99% 分位 p99、拉普拉斯方差 lap（清晰度）、亮部占比 hi、感知哈希 dhash（9×8 差值哈希，64 位）。
然后按顺序决定去留（reason）：
  dark     太黑：最亮的 1% 像素（p99）也低于 DARK_P99（镜头被遮住、挂在口袋里、关灯）。夜里车内有仪表屏、手机屏，p99 会一直在 200 以上，所以不用平均亮度
  bright   太亮：lum > BRIGHT_LUM（过曝、对着光）
  flat     画面单调：标准差 < FLAT_STD（对着一面墙、一张桌面、一片天花板，没东西）。熵不再参与（除全黑帧外从不触发，且夜里有用的车内照熵比纯墙面还低）
  blurry   太糊：拉普拉斯方差 < BLUR_LAP（走动中的运动模糊、没对上焦；单调的图归 flat，不算糊）
  similar  和这一段的代表（段里第一张）比，dHash 汉明距离 ≤ SAME_HAM，并且相隔不超过 SCENE_GAP（拍照间隔表推出的断开阈值，现 30 分钟）：合并进这一段，只留代表发给模型
  over_cap 清完还超过 MAX_SEND 张：优先留和上一张代表差别大的（变化多）、再按时间等距补，其余并进相邻的段
清理结果（每张的去留、原因、代表是谁、各项数值）存 00_画面清理.json，网页和排查用。「太糊」阈值用 2026-10-15 的真实照片调过（见 DESIGN.md「画面」一节）；「太黑」「单调」2026-10-17 用 10-15 至 10-17 的 139 张真实照片核对后改成现在这样（证据 scratch/glasses/photo-threshold-proposal-2026-10-17.md）：
这三天新旧规则丢的是同一批 13 张，没有有信息的被误删，改的是余量；「太亮」没有真实过曝样本，保持 238。
"""
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import math

_SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)
import imgtools  # noqa: E402
import photo_cadence  # noqa: E402

GRAY_W, GRAY_H = 400, 300
DARK_P99 = 80.0         # 亮度 99% 分位（0–255）低于它算太黑：没信息的最高 48，有信息的最低 162，49–121 之间结果相同
BRIGHT_LUM = 238.0
BLUR_LAP = 250.0        # 拉普拉斯方差（缩一半后算）低于它算太糊；10-15 的 37 张里清楚的 ≥346，运动模糊和一团色块的 168–178
FLAT_STD = 16.0         # 亮度标准差低于它算单调：纯墙面 13.1–15.0，15.5–30.5 之间结果相同；没有白板、文档样本，别随手调大
SAME_HAM = 14           # dHash 汉明距离 ≤ 它算同一段（64 位）
SCENE_GAP = photo_cadence.GAP_SEC   # 同一段里相邻两张最多隔这么久（现 30 分钟 = 最长正常拍照间隔 + 余量，见 photo_cadence.py）
MAX_SEND = 87           # 一天最多发给模型这么多张新图（本人定：一天 50–100 张、约 100K token 以内；87 张新图 + 13 张参照图 = 100，见 photos.max_send）
VERSION = 2             # 改了算法或阈值就加一，缓存的特征跟着换（2：特征新增 p99，太黑改看 p99、单调去掉熵）


def read_gray(path, w=GRAY_W, h=GRAY_H):
    """用 sips 缩成 w×h 的 24 位 BMP，读成灰度数组（行优先，自上而下）。没有 sips（Windows、Linux）用 Pillow（imgtools.photo_gray）。"""
    if not shutil.which("sips"):
        return imgtools.photo_gray(path, w, h)
    with tempfile.TemporaryDirectory() as d:
        out = os.path.join(d, "g.bmp")
        r = subprocess.run(["sips", "-z", str(h), str(w), "-s", "format", "bmp", path, "--out", out], capture_output=True, text=True, timeout=120)
        if r.returncode or not os.path.exists(out):
            raise RuntimeError(f"sips 缩图失败 {path}：{r.stderr.strip()[:160]}")
        b = open(out, "rb").read()
    off = struct.unpack("<I", b[10:14])[0]
    width, height, _planes, bpp = struct.unpack("<iiHH", b[18:30])
    top_down = height < 0
    height = abs(height)
    if bpp not in (24, 32):
        raise RuntimeError(f"BMP 位深 {bpp} 不支持")
    step = bpp // 8
    row = ((width * bpp + 31) // 32) * 4
    rows = []
    for y in range(height):
        seg = b[off + y * row: off + y * row + width * step]
        bl, gr, rd = seg[0::step], seg[1::step], seg[2::step]
        rows.append([(rd[x] * 299 + gr[x] * 587 + bl[x] * 114) // 1000 for x in range(width)])
    if not top_down:
        rows.reverse()
    return rows


def dhash(rows, cols=9, rws=8):
    """差值哈希：灰度分成 cols×rws 格取平均，每行里右边比左边亮记 1，共 (cols-1)×rws = 64 位。"""
    h, w = len(rows), len(rows[0])
    cell = []
    for j in range(rws):
        y0, y1 = j * h // rws, (j + 1) * h // rws
        line = []
        for i in range(cols):
            x0, x1 = i * w // cols, (i + 1) * w // cols
            tot = sum(sum(r[x0:x1]) for r in rows[y0:y1])
            line.append(tot / ((y1 - y0) * (x1 - x0)))
        cell.append(line)
    bits = 0
    for line in cell:
        for i in range(cols - 1):
            bits = (bits << 1) | (1 if line[i + 1] > line[i] else 0)
    return bits


def features(path):
    rows = read_gray(path)
    flat = [v for r in rows for v in r]
    n = len(flat)
    mean = sum(flat) / n
    std = math.sqrt(sum((v - mean) ** 2 for v in flat) / n)
    hist = [0] * 256
    for v in flat:
        hist[v] += 1
    ent = -sum(c / n * math.log2(c / n) for c in hist if c)
    acc, p90, p99 = 0, 255, 255
    got90 = False
    for v in range(256):
        acc += hist[v]
        if not got90 and acc >= 0.9 * n:
            p90, got90 = v, True
        if acc >= 0.99 * n:
            p99 = v
            break
    hi = sum(hist[240:]) / n
    # 拉普拉斯方差：缩一半（2×2 取平均）后算，压掉传感器噪点对清晰度的干扰
    h2, w2 = len(rows) // 2, len(rows[0]) // 2
    small = [[(rows[2 * y][2 * x] + rows[2 * y][2 * x + 1] + rows[2 * y + 1][2 * x] + rows[2 * y + 1][2 * x + 1]) / 4 for x in range(w2)] for y in range(h2)]
    s = s2 = 0.0
    cnt = 0
    for y in range(1, h2 - 1):
        a, b, c = small[y - 1], small[y], small[y + 1]
        for x in range(1, w2 - 1):
            v = 4 * b[x] - a[x] - c[x] - b[x - 1] - b[x + 1]
            s += v
            s2 += v * v
            cnt += 1
    lap = s2 / cnt - (s / cnt) ** 2
    return {"lum": round(mean, 1), "std": round(std, 1), "entropy": round(ent, 2), "p90": p90, "p99": p99, "hi": round(hi, 3), "lap": round(lap, 2), "dhash": f"{dhash(rows):016x}", "v": VERSION}


def params(max_send=MAX_SEND):
    return {"dark_p99": DARK_P99, "bright_lum": BRIGHT_LUM, "blur_lap": BLUR_LAP, "flat_std": FLAT_STD, "same_ham": SAME_HAM,
            "scene_gap_s": SCENE_GAP, "max_send": max_send, "gray": [GRAY_W, GRAY_H], "version": VERSION}


def ham(a, b):
    return bin(int(a, 16) ^ int(b, 16)).count("1")


def empty_reason(f):
    """太黑、太亮、画面单调、太糊 → 原因；有东西返回空。顺序：先看黑和亮，再看单调（一面白墙既单调也糊，算单调），最后才是糊（有内容但对不上焦、运动模糊）。"""
    if f.get("p99", 255) < DARK_P99:     # 旧缓存没有 p99 时按不黑处理，VERSION 变了会重算
        return "dark"
    if f["lum"] > BRIGHT_LUM:
        return "bright"
    if f["std"] < FLAT_STD:
        return "flat"
    if f["lap"] < BLUR_LAP:
        return "blurry"
    return ""


REASON_SHORT = {"dark": "太黑", "bright": "太亮", "blurry": "太糊", "flat": "画面单调", "similar": "合并", "over_cap": "超上限抽样"}
REASON_TXT = {"dark": "太黑（镜头被遮住或在暗处）", "bright": "太亮（过曝）", "blurry": "太糊", "flat": "画面单调（几乎只有一面墙、天花板或桌面）",
              "similar": "和同一段的代表几乎一样", "over_cap": "超过一天上限，抽样没留"}


def clean(photos, feats, max_send=MAX_SEND, same_ham=SAME_HAM, gap=SCENE_GAP):
    """photos 按时间排的 [{file, s, …}]，feats {file: 特征}。返回 (rows, segments)：
    rows：每张 {file, decision: keep|drop, reason, rep（合并进谁）, seg（段号）, ...特征}
    segments：按时间的段 [{id, kind: sent|empty, reason（empty 的原因）, rep, members, s, e, n}]；sent 段只有代表发给模型，empty 段不发。"""
    rows = {p["file"]: {"file": p["file"], "s": p["s"], **feats[p["file"]]} for p in photos}
    segs = []
    for p in photos:
        r = rows[p["file"]]
        reason = empty_reason(r)
        cur = segs[-1] if segs else None
        if reason:
            if cur and cur["kind"] == "empty" and cur["reason"] == reason and p["s"] - cur["e"] <= gap:
                cur["members"].append(p["file"])
                cur["e"] = p["s"]
            else:
                segs.append({"kind": "empty", "reason": reason, "rep": p["file"], "members": [p["file"]], "s": p["s"], "e": p["s"]})
            r["decision"], r["reason"] = "drop", reason
            continue
        # 和最近一个「发给模型」的段的代表比；中间隔了 empty 段也算连着（遮了一下镜头又回来）
        last = next((x for x in reversed(segs) if x["kind"] == "sent"), None)
        if last and p["s"] - last["e"] <= gap and ham(rows[last["rep"]]["dhash"], r["dhash"]) <= same_ham:
            last["members"].append(p["file"])
            last["e"] = p["s"]
            r["decision"], r["reason"], r["rep"] = "drop", "similar", last["rep"]
        else:
            segs.append({"kind": "sent", "reason": "", "rep": p["file"], "members": [p["file"]], "s": p["s"], "e": p["s"]})
            r["decision"], r["reason"] = "keep", ""
    # 超过一天上限：留变化大的一半 + 时间等距的一半，其余并进前一个 sent 段
    sent = [x for x in segs if x["kind"] == "sent"]
    capped = 0
    if len(sent) > max_send:
        change = {}
        prev = None
        for x in sent:
            change[x["rep"]] = 64 if prev is None else ham(rows[prev]["dhash"], rows[x["rep"]]["dhash"])
            prev = x["rep"]
        by_change = sorted(sent, key=lambda x: (-change[x["rep"]], x["s"]))
        keep = {x["rep"] for x in by_change[: max_send // 2]}
        rest = [x for x in sent if x["rep"] not in keep]
        need = max_send - len(keep)
        if need > 0 and rest:
            step = len(rest) / need
            keep |= {rest[min(int(i * step), len(rest) - 1)]["rep"] for i in range(need)}
        out, prev_sent = [], None
        for x in segs:
            if x["kind"] == "sent" and x["rep"] not in keep:
                tgt = prev_sent or next(y for y in segs if y["kind"] == "sent" and y["rep"] in keep)
                tgt["members"] += x["members"]
                tgt["members"].sort(key=lambda f: rows[f]["s"])
                tgt["e"] = max(tgt["e"], x["e"])
                for f in x["members"]:
                    rows[f]["decision"], rows[f]["reason"], rows[f]["rep"] = "drop", "over_cap", tgt["rep"]
                capped += len(x["members"])
                continue
            if x["kind"] == "sent":
                prev_sent = x
            out.append(x)
        segs = out
    for k, x in enumerate(segs, 1):
        x["id"] = k
        x["n"] = len(x["members"])
        for f in x["members"]:
            rows[f]["seg"] = k
    return [rows[p["file"]] for p in photos], segs


def summary(rows, segs):
    reasons = {}
    for r in rows:
        if r["decision"] == "drop":
            reasons[r["reason"]] = reasons.get(r["reason"], 0) + 1
    return {"raw": len(rows), "sent": sum(1 for r in rows if r["decision"] == "keep"), "dropped": reasons, "dropped_total": sum(reasons.values()),
            "segments": len(segs), "sent_segments": sum(1 for s in segs if s["kind"] == "sent"), "empty_segments": sum(1 for s in segs if s["kind"] == "empty")}
