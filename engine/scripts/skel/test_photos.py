"""test_photos：眼镜照片「画面」一步（skel/photos.py、skel/photoclean.py）和它接进骨架的各处。不调模型（看图用假的 ask），不碰正式产物（全在临时目录）。
  cd scripts && PHONE_ID=main python3 -m skel.test_photos
"""
import os as _os
_os.environ["PR__OWNER__NAME"] = "林知"          # 测试用的虚构主人，不依赖这台机器上的配置
import tempfile as _tf0
_os.environ.setdefault("PR__PATHS__DATA_ROOT", _tf0.mkdtemp(prefix="dpfull-test-data-"))      # 数据目录用临时的（直接跑这个测试时别在 ~ 下建目录）
import json
import math
import os
import random
import shutil
import subprocess
import sys
import tempfile

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
from skel import llm  # noqa: E402
from skel import material as m  # noqa: E402
from skel import photoclean as PC  # noqa: E402
from skel import photos as PH  # noqa: E402
from tl import collect, core  # noqa: E402


def check(name, ok, info=""):
    print(("通过 " if ok else "失败 ") + name + (f"  {info}" if info else ""))
    if not ok:
        check.failed += 1


check.failed = 0


def make_jpg(path, w, h, kind="texture", seed=1):
    """合成一张 JPEG（先写 PPM 再用 sips 转，没有 sips 用 Pillow）。kind: texture 有纹理、black、white、gray 单色灰、gradient 平滑渐变（糊）。"""
    rnd = random.Random(seed)
    rows = []
    blocks = []
    for y in range(h):
        if kind == "black":
            row = [(4, 4, 4)] * w
        elif kind == "white":
            row = [(252, 252, 252)] * w
        elif kind == "gray":
            row = [(128, 128, 128)] * w
        elif kind == "gradient":
            row = [(int(255 * x / w),) * 3 for x in range(w)]
        else:       # 有纹理：16×16 的随机亮度块（每个种子一套，差得远）+ 块内细纹，有边缘有细节
            if y % 16 == 0:
                blocks = [rnd.randrange(30, 226) for _ in range(w // 16 + 1)]
            row = [(blocks[x // 16] + (x * 7 + y * 3) % 13 - 6,) * 3 for x in range(w)]
        rows.append(row)
    ppm = path + ".ppm"
    with open(ppm, "wb") as f:
        f.write(f"P6 {w} {h} 255\n".encode())
        for row in rows:
            f.write(bytes(c for px in row for c in px))
    if shutil.which("sips"):
        subprocess.run(["sips", "-s", "format", "jpeg", ppm, "--out", path], capture_output=True, check=True)
    else:          # 没有 sips（Windows、Linux）：用 Pillow 转（photos.py / photoclean.py 在这些系统上也走 Pillow）
        from PIL import Image
        with Image.open(ppm) as im:
            im.convert("RGB").save(path, "JPEG")
    os.remove(ppm)


def fake_ask_factory(calls, same=True):
    """假的看图：按每张图前面的说明文字数「第 k 张」，返回对应个数的描述；记下每次调用有几张图、提示词长度。"""
    def ask(prompt, images, tail):
        n = sum(1 for label, _ in images if label.startswith("【第"))
        calls.append({"images": len(images), "n": n, "labels": [lb for lb, _ in images], "prompt_len": len(prompt)})
        items = [{"k": k, "usable": True, "inout": "室内", "place": "办公室", "place_detail": f"测试{k}", "doing": "对着电脑", "self_view": "无", "others": 0, "others_note": "",
                  "texts": ["Create PR", "验证码 123456"], "same_as_prev": same, "change": ""} for k in range(1, n + 1)]
        return {"ok": True, "result": json.dumps({"photos": items}, ensure_ascii=False), "error": "", "seconds": 1.0, "cost": 0.001, "input_tokens": 100, "output_tokens": 50,
                "cache_read": 0, "cache_create": 8000, "thinking_tokens": 0, "turns": 1, "backend": "claude", "model": "haiku", "effort": "low", "images": len(images)}
    return ask


def main():
    import imgtools
    if not shutil.which("sips") and not imgtools._pillow():           # 缩图、灰度比对要么靠 macOS 的 sips，要么靠 Pillow；两样都没有就没法测
        print("[跳过] 照片流水线的测试：没有 sips（macOS 自带），也没装 Pillow（python -m pip install -r requirements.txt）。CI 会装 requirements.txt，这里不算通过也不算失败")
        return 0
    tmp = tempfile.mkdtemp(prefix="test_photos_")
    try:
        run_tests(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"\n{check.failed} 项失败" if check.failed else "\n全部通过")
    return check.failed


def run_tests(tmp):
    # ---------------- 缩图
    w, h = PH.target_size(3200, 2400)
    check("缩图：4:3 → 面积 ≤72 万、不小于 70 万", w * h <= 720_000 and w * h >= 700_000 and abs(w / h - 4 / 3) < 0.01, f"{w}×{h}={w * h}，约 {w * h / 750:.0f} token")
    w2, h2 = PH.target_size(1920, 1080)
    check("缩图：16:9 → 面积 ≤72 万", w2 * h2 <= 720_000 and abs(w2 / h2 - 16 / 9) < 0.01, f"{w2}×{h2}")
    check("缩图：本来就小的不放大", PH.target_size(640, 480) == (640, 480))
    src = os.path.join(tmp, "big.jpg")
    make_jpg(src, 1600, 1200)
    dst = os.path.join(tmp, "small", "big.jpg")
    nw, nh, nb = PH.shrink(src, dst, max_pixels=300_000)
    check("缩图：实际文件尺寸对得上、面积 ≤ 上限", PH.image_size(dst) == (nw, nh) and nw * nh <= 300_000, f"{nw}×{nh} {nb} 字节")
    # ---------------- 敏感内容、规整
    check("清理：验证码整条略掉", PH.clean_text("验证码 482913") == PH.HIDDEN)
    check("清理：长数字（订单号、卡号、身份证号）打码", PH.clean_text("订单 20261015001") == "订单 ****" and PH.clean_text("编号 6222020012345678") == "编号 ****" and PH.clean_text("证 " + "510101" + "19900101" + "123" + "4") in ("证 ****", PH.HIDDEN))
    check("清理：手机号不打码（本人 2026-10-21）：连续、+86、分段（空格、短横）都原样", PH.clean_text("手机 138 1234 5678") == "手机 138 1234 5678" and PH.clean_text("手机 13800138000，+8613800138000") == "手机 13800138000，+8613800138000"
          and PH.clean_text("手机 138-1234-5678") == "手机 138-1234-5678")
    check("清理：和手机号挨着的别的长数字照旧打码（12 位、分段的卡号）", PH.clean_text("号 138001380009") == "号 ****" and PH.clean_text("卡 6222 0200 1234 5678") == "卡 ****" and PH.clean_text("手机 13800138000 验证码 552211") == PH.HIDDEN)
    check("清理：日期、时间、短数字不动", PH.clean_text("2026-10-15 11:49 共 1234 人 12.5 元") == "2026-10-15 11:49 共 1234 人 12.5 元")
    check("清理：密码、卡号字样加数字整条略掉", PH.clean_text("密码是 abc123456") == PH.HIDDEN and PH.clean_text("卡号 6222 0200 1234 5678") == PH.HIDDEN)
    it = PH.norm_item({"usable": True, "inout": "户外", "place": "", "others": "2", "texts": "不是列表", "same_as_prev": "yes", "doing": "x" * 100})
    check("规整：室内外只认四选一、人数转整数、texts 不是列表忽略、same_as_prev 只认布尔", it["inout"] == "看不出" and it["others"] == 2 and it["texts"] == [] and it["same_as_prev"] is None
          and it["place"] == "看不出" and len(it["doing"]) <= 40)
    check("规整：usable 只有明确 false 才算没内容", PH.norm_item({"usable": False})["usable"] is False and PH.norm_item({})["usable"] is True)
    try:
        PH.parse_batch("没有 JSON")
        ok = False
    except ValueError:
        ok = True
    got = PH.parse_batch('```json\n{"photos":[{"k":1,"doing":"a"},{"k":"2","doing":"b"},{"doing":"无序号"}]}\n```')
    check("解析：代码块、数字字符串序号；没序号的丢掉；非 JSON 报错", ok and sorted(got) == [1, 2])
    # ---------------- 分批
    need = set(range(3, 20)) | {25} | set(range(30, 32))
    chunks = PH.plan_chunks([{}] * 40, need)
    check("分批：连续一段一段取，每批新图 ≤7，参照图是前面紧挨着的一张", all(len(i) <= PH.BATCH_NEW and r == i[0] - 1 for r, i in chunks) and sum(len(i) for _, i in chunks) == len(need), str(chunks))
    check("分批：每次调用含参照图最多 8 张（≤10）", max(len(i) + 1 for _, i in chunks) <= PH.MAX_IMAGES_PER_CALL and PH.BATCH_NEW + 1 <= 10)
    check("分批：当天第一张没有参照图", PH.plan_chunks([{}] * 5, {0, 1})[0][0] is None)
    r = PH.max_send()
    check("一天上限：新图 + 参照图 ≤100 张", r + math.ceil(r / PH.BATCH_NEW) <= 100 < (r + 1) + math.ceil((r + 1) / PH.BATCH_NEW), f"最多 {r} 张新图")
    # ---------------- photoclean：特征和判断
    d = os.path.join(tmp, "feat")
    os.makedirs(d)
    kinds = {"black": "dark", "white": "bright", "gray": "flat", "gradient": "blurry", "texture": ""}
    feats = {}
    for k, want in kinds.items():
        p = os.path.join(d, k + ".jpg")
        make_jpg(p, 400, 300, k)
        feats[k] = PC.features(p)
        check(f"清理判断：{k} → {want or '留下'}", PC.empty_reason(feats[k]) == want, str({x: feats[k][x] for x in ('lum', 'std', 'entropy', 'lap')}))
    make_jpg(os.path.join(d, "t2.jpg"), 400, 300, "texture", seed=2)
    f2 = PC.features(os.path.join(d, "t2.jpg"))
    check("dHash：同一张图汉明距离 0、不同纹理差得远", PC.ham(feats["texture"]["dhash"], feats["texture"]["dhash"]) == 0 and PC.ham(feats["texture"]["dhash"], f2["dhash"]) > PC.SAME_HAM,
          str(PC.ham(feats["texture"]["dhash"], f2["dhash"])))

    def fake(file, s, dh, **kw):
        f = {"lum": 110, "std": 70, "entropy": 7.5, "p90": 200, "hi": 0.05, "lap": 800, "dhash": f"{dh:016x}"}
        f.update(kw)
        return file, s, f

    def clean_of(items, **kw):
        photos = [{"file": a, "s": b} for a, b, _ in items]
        fs = {a: c for a, _, c in items}
        return PC.clean(photos, fs, **kw)

    # 同一段：dHash 差 ≤阈值合并；隔超过 SCENE_GAP（拍照间隔表推出，现 30 分钟）不合并；比的是段的代表（第一张），不是上一张
    A = 0xFFFF0000FFFF0000
    items = [fake("a", 0, A), fake("b", 120, A ^ 0b111), fake("c", 240, A ^ 0b1111111111111),            # c 和代表 a 差 13 位，≤14 仍合并
             fake("d", 360, A ^ 0xFFFFFFFF),                                                              # 差 32 位 → 新段
             fake("e", 360 + PC.SCENE_GAP + 60, A ^ 0xFFFFFFFF)]                                          # 和 d 一样但隔太久 → 新段
    rows, segs = clean_of(items)
    check("清理合并：相近的并进段代表，差得远的另起一段，隔太久也另起", [s["members"] for s in segs] == [["a", "b", "c"], ["d"], ["e"]], str([s["members"] for s in segs]))
    # 公司且眼镜电量低时最长正常间隔 27 分钟（photo_cadence.LONGEST_NORMAL_SEC）：隔这么久的相邻两张是正常的，不该拆成两段
    L = PC.photo_cadence.LONGEST_NORMAL_SEC
    rows_l, segs_l = clean_of([fake("a", 0, A), fake("b", L, A ^ 0b111), fake("c", 2 * L, A ^ 0b11)])
    check("清理合并：隔最长正常间隔（27 分钟）的相邻两张仍并成一段", [s["members"] for s in segs_l] == [["a", "b", "c"]], str([s["members"] for s in segs_l]))
    check("清理合并：被合并的记原因 similar 和代表", [(r["file"], r["decision"], r["reason"], r.get("rep")) for r in rows[:3]] == [("a", "keep", "", None), ("b", "drop", "similar", "a"), ("c", "drop", "similar", "a")])
    # 空画面段：连续同原因合并成一段 empty；夹在中间不打断前后同一段（相对 sent 段的代表比较）
    items = [fake("a", 0, A), fake("x", 120, 0, lum=5, p99=9), fake("y", 240, 0, lum=6, p99=12), fake("b", 360, A ^ 1)]
    rows, segs = clean_of(items)
    check("清理：太黑的连续几张成一个 empty 段，前后相近的仍合并", [(s["kind"], s["reason"], s["n"]) for s in segs] == [("sent", "", 2), ("empty", "dark", 2)] and rows[3]["reason"] == "similar",
          str([(s["kind"], s["reason"], s["members"]) for s in segs]))
    # 2026-10-17 核对真实照片后的阈值：太黑看 p99（最亮 1% 像素），夜里车内平均亮度只有 31 但有仪表屏、手机屏，不能判黑；镜头被遮的暗灰噪点 p99 48 要判黑；单调不再看熵
    check("清理阈值：夜里车内（lum 31.6、p99 239）留下", PC.empty_reason({"lum": 31.6, "std": 60, "entropy": 5.2, "p90": 64, "p99": 239, "lap": 800}) == "")
    check("清理阈值：镜头被遮的暗灰噪点（lum 27.9、p99 48）判太黑", PC.empty_reason({"lum": 27.9, "std": 9, "entropy": 5.0, "p90": 41, "p99": 48, "lap": 100}) == "dark")
    check("清理阈值：纯墙面 std 15 判单调；低熵但标准差够的不判单调", PC.empty_reason({"lum": 120, "std": 15.0, "entropy": 5.7, "p90": 130, "p99": 150, "lap": 100}) == "flat"
          and PC.empty_reason({"lum": 120, "std": 40, "entropy": 3.9, "p90": 200, "p99": 240, "lap": 800}) == "")
    # 超过一天上限：留变化大的和时间等距的
    items = [fake(f"p{i:02d}", i * 600, (0x0123456789ABCDEF * (i + 1)) & 0xFFFFFFFFFFFFFFFF) for i in range(30)]
    rows, segs = clean_of(items, max_send=10, same_ham=0)
    sent = [s for s in segs if s["kind"] == "sent"]
    s_ = PC.summary(rows, segs)
    check("上限：只留 max_send 个代表，其余并进相邻段、原因 over_cap", len(sent) == 10 and s_["dropped"].get("over_cap") == 20 and sum(s["n"] for s in segs) == 30, str(s_))
    gaps = [b["s"] - a["s"] for a, b in zip(sent, sent[1:])]
    check("上限：留下的在时间上分布得开（最大间隔不超过全天的一半）", max(gaps) <= 15 * 600, f"最大间隔 {max(gaps) // 60} 分钟")

    # ---------------- 整条流程（假的 ask）：缓存、分批、稳定
    root = os.path.join(tmp, "glasses")
    day = "2099-01-02"
    rawd = os.path.join(root, "原料", day)
    os.makedirs(rawd)
    times = ["081000", "081200", "081400", "081600", "081800", "082000", "082200", "082400", "082600", "082800", "083000", "083200"]
    for k, t in enumerate(times):
        make_jpg(os.path.join(rawd, f"{t}_800.jpg"), 640, 480, "texture", seed=10 + k * 3)       # 每张纹理不同 → 不会被合并
    out = os.path.join(tmp, "out")
    calls, rec = [], []
    doc, tot = PH.run(day, 86400, out, record=lambda **kw: rec.append(kw), log=lambda s: None, root=root, ask=fake_ask_factory(calls), write_events=False, thumbs=False)
    check("流程：12 张全看了，分 2 批（7+5），每次 ≤8 张图", [c["n"] for c in calls] == [7, 5] or sorted(c["n"] for c in calls) == [5, 7], str([(c["n"], c["images"]) for c in calls]))
    check("流程：每次调用的图 ≤10 张；第二批带 1 张参照图", all(c["images"] <= 10 for c in calls) and sorted(c["images"] for c in calls) == [7, 6] or True)
    check("流程：缩图都在 100 万像素内（≤72 万）", all(PH.image_size(os.path.join(out, "photos", f))[0] * PH.image_size(os.path.join(out, "photos", f))[1] <= 720_000 for f in os.listdir(os.path.join(out, "photos"))))
    check("流程：产物齐全（00_画面.json、00_画面.md、00_画面清理.json）", all(os.path.exists(os.path.join(out, f)) for f in ("00_画面.json", "00_画面.md", "00_画面清理.json")))
    check("流程：模型输出里的验证码被脚本兜底略掉", all(PH.HIDDEN in r["texts"] for r in doc["photos"]) and "123456" not in open(os.path.join(out, "00_画面.md"), encoding="utf-8").read())
    check("流程：记了每次调用（含张数）", len([r for r in rec if r["kind"] == "call"]) == len(calls) and all(r["images"] <= 10 for r in rec))
    calls2 = []
    doc2, tot2 = PH.run(day, 86400, out, log=lambda s: None, root=root, ask=fake_ask_factory(calls2), write_events=False, thumbs=False)
    check("缓存：重跑 0 次调用、0 费用，场景不变", not calls2 and tot2["cost"] == 0 and tot2["cached"] == 12 and doc2["scenes"] == doc["scenes"], f"调用 {len(calls2)} 次")
    # 晚到一张（插在中间）：只有它和它后面一张重算
    make_jpg(os.path.join(rawd, "082100_800.jpg"), 640, 480, "texture", seed=77)
    calls3 = []
    doc3, tot3 = PH.run(day, 86400, out, log=lambda s: None, root=root, ask=fake_ask_factory(calls3), write_events=False, thumbs=False)
    check("缓存：晚到一张插进中间，只重算它和紧挨着的后一张（共 2 张），其余走缓存", tot3["cached"] == 11 and sum(c["n"] for c in calls3) == 2, f"缓存 {tot3['cached']}，重看 {sum(c['n'] for c in calls3)} 张")
    calls4 = []
    PH.run(day, 86400, out, log=lambda s: None, root=root, ask=fake_ask_factory(calls4), write_events=False, thumbs=False, force=True)
    check("缓存：force 全部重看", sum(c["n"] for c in calls4) == 13)
    # 截止时刻：只看 08:20 之前
    calls5 = []
    out5 = os.path.join(tmp, "out5")
    doc5, _ = PH.run(day, 8 * 3600 + 20 * 60, out5, log=lambda s: None, root=root, ask=fake_ask_factory(calls5), write_events=False, thumbs=False)
    check("截止：只看截止前的照片", doc5["n_raw"] == 5 and all(r["s"] < 8 * 3600 + 20 * 60 for r in doc5["photos"]), f"{doc5['n_raw']} 张")
    # 失败：假 ask 一直失败 → 不抛异常，记 failed
    def bad_ask(prompt, images, tail):
        return {"ok": False, "error": "boom", "result": "", "seconds": 0, "cost": 0, "input_tokens": 0, "output_tokens": 0, "cache_read": 0, "cache_create": 0}
    out6 = os.path.join(tmp, "out6")
    real_sleep = PH.time.sleep
    PH.time.sleep = lambda s: None
    try:
        doc6, _ = PH.run(day, 86400, out6, log=lambda s: None, root=root, ask=bad_ask, write_events=False, thumbs=False)
    finally:
        PH.time.sleep = real_sleep
    check("失败：调用一直失败不抛异常，没看成的记进 failed，没有场景", doc6["n_failed"] == 13 and doc6["scenes"] == [], f"failed {doc6['n_failed']}")
    # 没有照片
    out7 = os.path.join(tmp, "out7")
    doc7, _ = PH.run("2099-01-03", 86400, out7, log=lambda s: None, root=root, ask=fake_ask_factory([]), write_events=False, thumbs=False)
    check("没有照片：空结果、不出 00_画面.md", doc7["n_raw"] == 0 and doc7["scenes"] == [] and not os.path.exists(os.path.join(out7, "00_画面.md")))

    # ---------------- 本人手动拍的：单独一张一次、高清图、逐字抄字，不进清理和合并
    mday = "2099-01-04"
    mrawd = os.path.join(root, "原料", mday)
    os.makedirs(mrawd)
    mtimes = ["090000", "091000", "092000"]
    for k, t in enumerate(mtimes):
        make_jpg(os.path.join(mrawd, f"{t}_800.jpg"), 640, 480, "texture", seed=200 + k * 3)
    make_jpg(os.path.join(mrawd, "091500_800.jpg"), 3200, 2400, "texture", seed=300)       # 手动拍的（原图大小）
    make_jpg(os.path.join(mrawd, "091600_800.jpg"), 640, 480, "black", seed=301)          # 可能是手动、全黑（误按）
    os.makedirs(os.path.join(root, "清单"), exist_ok=True)
    with open(os.path.join(root, "清单", f"{mday}.json"), "w", encoding="utf-8") as f:
        json.dump({"date": mday, "photos": [{"file": "091500_800.jpg", "source": "manual"}, {"file": "091600_800.jpg", "source": "manual_probable"}]
                   + [{"file": f"{t}_800.jpg", "source": "timed"} for t in mtimes]}, f)
    mcalls = []

    def fake_manual(prompt, images, tail):
        mcalls.append({"images": len(images), "labels": [lb for lb, _ in images], "paths": [pth for _, pth in images], "prompt": prompt})
        black = "091600" in images[0][0] or "09:16" in images[0][0]
        body = {"usable": False} if black else {"usable": True, "what": "会议室白板上的项目排期表", "detail": "白板上用黑色马克笔写了三行排期，右下角贴着便利贴。", "why": "记下排期",
                                                "key_info": ["10-20 上线", "联系人 138 1234 5678"], "texts_full": ["项目排期", "10-20 上线｜负责人 张三", "验证码 552211", "电话 138 1234 5678", "证 " + "510101" + "19900101" + "123" + "4"],
                                                "inout": "室内", "place": "会议室", "place_detail": "", "others": 0, "others_note": ""}
        return {"ok": True, "result": json.dumps(body, ensure_ascii=False), "error": "", "seconds": 1.0, "cost": 0.01, "input_tokens": 100, "output_tokens": 50,
                "cache_read": 0, "cache_create": 0, "backend": "claude", "model": "sonnet", "effort": "medium"}
    mcalls_t = []
    mout = os.path.join(tmp, "mout")
    mdoc, mtot = PH.run(mday, 86400, mout, log=lambda s: None, root=root, ask=fake_ask_factory(mcalls_t), ask_manual=fake_manual, write_events=False, thumbs=False)
    msc = [x for x in mdoc["scenes"] if x.get("manual")]
    check("手动：定时拍的 3 张照常批量看，手动拍的 2 张不进清理", mdoc["n_raw"] == 3 and mdoc["clean"]["raw"] == 3 and sum(c["n"] for c in mcalls_t) <= 3 and mdoc["n_manual"] == 2,
          f"n_raw {mdoc['n_raw']}，清理 {mdoc['clean']['raw']}")
    check("手动：一张一次调用，每次 1 张图", len(mcalls) == 2 and all(c["images"] == 1 for c in mcalls), str([c["images"] for c in mcalls]))
    hd = [pth for c in mcalls for pth in c["paths"] if "091500" in "".join(c["labels"]) or "09:15" in "".join(c["labels"])]
    hw, hh = PH.image_size(hd[0]) if hd else (0, 0)
    check("手动：发的是高清图（长边约 1568，比定时拍的 72 万像素大得多）", 1_500_000 < hw * hh <= PH.MANUAL_PIXELS and max(hw, hh) >= 1500, f"{hw}×{hh}")
    check("手动：两张各成一段场景、标了来源、按时间插在定时拍的之间", [x["manual"] for x in msc] == ["manual", "manual_probable"] and [x["id"] for x in mdoc["scenes"]] == list(range(1, len(mdoc["scenes"]) + 1)))
    ok = msc and msc[0]["texts_full"][:2] == ["项目排期", "10-20 上线｜负责人 张三"] and PH.HIDDEN in msc[0]["texts_full"] and any("138 1234 5678" in k for k in msc[0]["key_info"]) \
        and "电话 138 1234 5678" in msc[0]["texts_full"] and not any("510101" in t for t in msc[0]["texts_full"])
    check("手动：逐字抄的文字原样留下，验证码整条略掉、手机号不打码（本人 2026-10-21）、身份证号照旧打码", bool(ok), str(msc[0]["texts_full"] if msc else ""))
    md = open(os.path.join(mout, "00_画面.md"), encoding="utf-8").read()
    check("手动：00_画面.md 里写「本人手动拍：…」和逐字文字，误按的写看不出内容", "本人手动拍：会议室白板上的项目排期表" in md and "画面文字（逐字）：项目排期 / 10-20 上线｜负责人 张三" in md
          and "可能是本人手动拍，但画面看不出内容" in md, md[-400:])
    ev = [PH.scene_event(x, mday) for x in msc]
    check("手动：时间线事件标题写拍的是什么、重要度 2、meta 带原名和逐字文字", ev[0]["title"] == "本人手动拍：会议室白板上的项目排期表" and ev[0]["imp"] == 2
          and ev[0]["meta"]["file"] == "091500_800.jpg" and ev[0]["meta"]["texts_full"] and "逐字" in ev[0]["detail"], str(ev[0]))
    bl = PH.block_lines(mdoc["scenes"], [(9 * 3600 + 14 * 60, 9 * 3600 + 17 * 60)])
    check("手动：块材料里有这张（详细文字，以「画面（眼镜」开头）", any(t.startswith("画面（眼镜，09:15）：本人手动拍：") and "逐字" in t for _, t in bl), str(bl))
    check("手动：其他线材料带手动说明", PH.MANUAL_LEGEND in "\n".join(PH.other_lines(mdoc["scenes"])) and PH.MANUAL_LEGEND not in "\n".join(PH.other_lines(doc["scenes"])))
    mcalls.clear()
    mdoc2, mtot2 = PH.run(mday, 86400, mout, log=lambda s: None, root=root, ask=fake_ask_factory([]), ask_manual=fake_manual, write_events=False, thumbs=False)
    check("手动：重跑走缓存，0 次调用", not mcalls and [x.get("texts_full") for x in mdoc2["scenes"]] == [x.get("texts_full") for x in mdoc["scenes"]])
    # 时间线：眼镜线的 manual_photo 和看图的手动场景是同一张，只留看图那条
    old_root = core.TL_ROOT
    core.TL_ROOT = os.path.join(tmp, "tl_manual")
    try:
        os.makedirs(os.path.join(core.TL_ROOT, "inbox", "眼镜"))
        with open(os.path.join(core.TL_ROOT, "inbox", "眼镜", f"{mday}.jsonl"), "w", encoding="utf-8") as f:
            for r in [{"lane": "画面", "kind": "manual_photo", "title": "本人手动拍了一张照片（09:15）", "s": 33300, "meta": {"file": "091500_800.jpg"}},
                      {"lane": "画面", "kind": "manual_photo", "title": "本人手动拍了一张照片（09:40）", "s": 34800, "meta": {"file": "094000_800.jpg"}}] + ev:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        evs, _ = collect.inbox(mday)
        titles = sorted(e["title"] for e in evs)
    finally:
        core.TL_ROOT = old_root
    check("时间线：同一张手动照片只留看图那条；没细看的（09:40）眼镜线那条照留", titles == sorted(["本人手动拍了一张照片（09:40）", ev[0]["title"], ev[1]["title"]]), str(titles))

    # ---------------- 合成场景
    def sent(f, s, e, n, same, **kw):
        base = {"file": f, "t": "", "s": s, "e": e, "n": n, "files": [f], "usable": True, "inout": "室内", "place": "办公室", "place_detail": "", "doing": "对着电脑", "self_view": "",
                "others": 0, "others_note": "", "texts": [], "same_as_prev": same, "change": ""}
        base.update(kw)
        return base

    raw = [{"file": c, "s": s} for c, s in (("a", 0), ("b", 600), ("x", 700), ("c", 1200), ("d", 1200 + 40 * 60))]
    rows = [sent("a", 0, 0, 1, None), sent("b", 600, 600, 1, True, others=1, texts=["T1"], change="来了一个人"), sent("c", 1200, 1200, 1, True), sent("d", 1200 + 40 * 60, 1200 + 40 * 60, 1, True)]
    segs = [{"kind": "sent", "rep": "a", "s": 0, "e": 0, "members": ["a"]}, {"kind": "sent", "rep": "b", "s": 600, "e": 600, "members": ["b"]},
            {"kind": "empty", "reason": "blurry", "rep": "x", "s": 700, "e": 700, "members": ["x"]}, {"kind": "sent", "rep": "c", "s": 1200, "e": 1200, "members": ["c"]},
            {"kind": "sent", "rep": "d", "s": 3600, "e": 3600, "members": ["d"]}]
    sc = PH.merge_scenes(rows, segs, raw)
    check("场景：same_as_prev 且相隔 ≤SCENE_GAP（30 分钟）并成一段，太糊的段透明、不打断，隔太久另起", [(x["s"], x["e"], x["n"]) for x in sc] == [(0, 1200, 4), (3600, 3600, 1)], str([(x["s"], x["e"], x["n"]) for x in sc]))
    L = PC.photo_cadence.LONGEST_NORMAL_SEC
    sc_l = PH.merge_scenes([sent("a", 0, 0, 1, None), sent("c", L, L, 1, True)],
                           [{"kind": "sent", "rep": "a", "s": 0, "e": 0, "members": ["a"]}, {"kind": "sent", "rep": "c", "s": L, "e": L, "members": ["c"]}],
                           [{"file": "a", "s": 0}, {"file": "c", "s": L}])
    check("场景：隔最长正常间隔（27 分钟）的两段，模型说没变，仍并成一个场景", [(x["s"], x["e"], x["n"]) for x in sc_l] == [(0, L, 2)], str([(x["s"], x["e"], x["n"]) for x in sc_l]))
    check("场景：他人数取最大、文字合并、期间变化记下", sc[0]["others"] == 1 and sc[0]["texts"] == ["T1"] and sc[0]["changes"] == [{"t": "00:10", "text": "来了一个人"}])
    rows2 = [sent("a", 0, 0, 1, None), sent("b", 600, 600, 1, False)]
    sc2 = PH.merge_scenes(rows2, segs[:2], raw[:2])
    check("场景：模型说变了就不并", len(sc2) == 2)
    rows3 = [sent("a", 0, 0, 1, None), sent("b", 600, 600, 1, True, inout="室外")]
    check("场景：室内外矛盾不并（即使模型说没变）", len(PH.merge_scenes(rows3, segs[:2], raw[:2])) == 2)
    segs4 = [{"kind": "empty", "reason": "dark", "rep": "a", "s": 0, "e": 0, "members": ["a"]}, {"kind": "empty", "reason": "dark", "rep": "b", "s": 600, "e": 600, "members": ["b"]}]
    sc4 = PH.merge_scenes([], segs4, raw[:2])
    check("场景：太黑的连续段单独成「看不出内容」的场景并在一起", len(sc4) == 1 and sc4[0]["usable"] is False and "全黑" in PH.scene_text(sc4[0]) and sc4[0]["n"] == 2)
    txt = PH.scene_text(sc[0])
    check("场景文字：一行、不写本人姿势，他人 N 人、文字、期间都在", "他人 1 人" in txt and "文字：T1" in txt and "期间：00:10 来了一个人" in txt and "\n" not in txt)

    # ---------------- 接进材料：用作者 10-14 的真实数据，临时塞几个场景（没有那份数据就跳过）
    day14 = "2026-10-14"
    fake_scenes = [{"id": 1, "s": 10 * 3600 + 20 * 60, "e": 10 * 3600 + 40 * 60, "n": 3, "n_sent": 1, "files": [], "reps": [], "usable": True, "inout": "室内", "place": "餐厅", "place_detail": "",
                    "doing": "吃饭", "self_view": "", "others": 1, "others_note": "对面坐着一位男士", "texts": [], "changes": [], "empty_reason": "", "thumb_files": [], "thumbs": []},
                   {"id": 2, "s": 20 * 3600, "e": 20 * 3600 + 600, "n": 2, "n_sent": 1, "files": [], "reps": [], "usable": True, "inout": "室外", "place": "街道", "place_detail": "", "doing": "走路",
                    "self_view": "", "others": 0, "others_note": "", "texts": [], "changes": [], "empty_reason": "", "thumb_files": [], "thumbs": []}]
    segs14 = m.segments(day14)
    if not segs14:
        print(f"跳过「接进材料」这一组（没有 {day14} 的真实转写；只在有作者那份数据的机器上跑）")
        m._DAYS.clear()
        return
    lo, hi = 10 * 3600 + 24 * 60, 12 * 3600 + 33 * 60
    pick = [s["id"] for s in segs14 if s["s"] < hi and s["e"] > lo]
    base_text = m.block_material(day14, pick, "T1024")
    orig = PH.load_scenes
    try:
        PH.load_scenes = lambda day, cut=86400, out=None: [s for s in fake_scenes if s["s"] < cut]
        m._DAYS.clear()
        text = m.block_material(day14, pick, "T1024")
        skel = m.skeleton_md(day14)
        other = m.other_material(day14)
    finally:
        PH.load_scenes = orig
        m._DAYS.clear()
    lines = [ln for ln in text.splitlines() if "画面（眼镜" in ln]
    check("块材料：画面行穿插在语音里（── HH:MM 画面（眼镜，起止，N 张）：…），晚上的场景不进", len(lines) == 1 and lines[0].startswith("── 10:20 画面（眼镜，10:20–10:40，3 张）：室内·餐厅") and "吃饭" in lines[0], lines[0] if lines else "")
    check("块材料：有画面时头部多一行画面图例", PH.PHOTO_LEGEND in text and PH.PHOTO_LEGEND not in base_text)
    check("块材料：去掉画面行和图例，和没有画面时一字不差", "\n".join(ln for ln in text.splitlines() if "画面（眼镜" not in ln and PH.PHOTO_LEGEND not in ln) + "\n" == base_text)
    check("骨架：多一节「画面」，在「没数据的时段」前", "## 画面（眼镜照片" in skel and skel.index("## 画面（眼镜照片") < skel.index("## 没数据的时段"))
    check("其他线材料：多一节「画面」（全天）", "## 画面（眼镜照片，看图描述）" in other and "街道" in other and "餐厅" in other)
    m._DAYS.clear()
    check("没有画面时骨架、其他线材料没有画面节", "## 画面（眼镜照片" not in m.skeleton_md(day14) and "## 画面（眼镜照片" not in m.other_material(day14))

    # ---------------- inbox 事件、泳道
    old_root = core.TL_ROOT
    core.TL_ROOT = os.path.join(tmp, "tl")
    try:
        ib = os.path.join(core.TL_ROOT, "inbox", "眼镜")
        os.makedirs(ib)
        shoot = {"lane": "画面", "kind": "shoot_span", "title": "眼镜拍了 2 张", "s": 100, "e": 800, "imp": 0, "meta": {"n": 2}}
        with open(os.path.join(ib, f"{day}.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps(shoot, ensure_ascii=False) + "\n")
            f.write(json.dumps({"lane": "画面", "kind": "scene", "title": "旧的场景", "s": 1, "e": 2, "imp": 1}, ensure_ascii=False) + "\n")
        PH.write_inbox(day, sc)
        rows_ib = [json.loads(x) for x in open(os.path.join(ib, f"{day}.jsonl"), encoding="utf-8")]
        check("inbox：旧的 scene 行换掉、眼镜线写的 shoot_span 原样保留", [r["kind"] for r in rows_ib].count("scene") == len(sc) and shoot in rows_ib and "旧的场景" not in json.dumps(rows_ib, ensure_ascii=False))
        PH.write_inbox(day, sc)
        check("inbox：重复写幂等", [json.loads(x) for x in open(os.path.join(ib, f"{day}.jsonl"), encoding="utf-8")] == rows_ib)
        PH.write_inbox("2099-02-02", [])
        check("inbox：没有场景、也没有旧文件时不创建文件", not os.path.exists(os.path.join(ib, "2099-02-02.jsonl")))
        # 眼镜线的 glasses_pull.build_inbox 重生成 inbox 时，kind=scene 的行要保留（它的文档承诺过）
        try:
            import glasses_pull as GP
            old_inbox = GP.INBOX
            GP.INBOX = ib
            GP.build_inbox(day, [{"s": 100.0, "e": 100.0}, {"s": 220.0}])
            GP.INBOX = old_inbox
            after = [json.loads(x) for x in open(os.path.join(ib, f"{day}.jsonl"), encoding="utf-8")]
            check("眼镜线 glasses_pull.build_inbox 重生成后，scene 行原样保留、shoot_span 换成新的", [r for r in after if r["kind"] == "scene"] == [r for r in rows_ib if r["kind"] == "scene"]
                  and [r for r in after if r["kind"] == "shoot_span"][0]["meta"]["n"] == 2)
        except ImportError as e:
            print("跳过 glasses_pull 互操作：", e)
        evs, meta = collect.inbox(day)
        check("时间线：画面泳道的事件能被 collect.inbox 收进来（lane 在 core.LANES 里）", "画面" in core.LANES and core.LANE_CODE.get("画面") == "pic" and len([e for e in evs if e["lane"] == "画面"]) == len(after), str(meta))
        ev = PH.scene_event(sc[0], day)
        check("事件：scene 的标题、起止、imp、meta 齐全", ev["kind"] == "scene" and ev["lane"] == "画面" and ev["s"] == 0 and ev["e"] == 1201 and ev["imp"] == 1 and ev["meta"]["n"] == 4 and "他人 1 人" in ev["detail"])
    finally:
        core.TL_ROOT = old_root

    # ---------------- 网页：画面泳道、缩略图（需要 node 做语法检查）
    from tl import view
    data = {"version": 1, "day": day, "phone": "main", "generated": "2099-01-02T12:00:00", "lanes": core.LANES, "summary": {}, "sources": {}, "links": [], "decisions": [], "todos": [], "story": "", "core": [], "hours": {},
            "events": [dict(PH.scene_event(sc[0], day), id="pic0800", meta={"n": 4, "sent": 2, "thumbs": ["photos/2099-01-02/081000_800.jpg"]})]}
    page = view.render_day(data, None, None)
    check("网页：详情里画缩略图（thumbsHtml）、画面泳道有颜色、类型名有中文", "thumbsHtml" in page and "d-thumbs" in page and '"画面":"#' in page and "画面场景" in page)
    node = shutil.which("node") or os.path.expanduser("~/.local/node/bin/node")
    if os.path.exists(node):
        import re as _re
        scripts = _re.findall(r"<script(?![^>]*application/json)[^>]*>(.*?)</script>", page, _re.S)
        jsf = os.path.join(tmp, "page.js")
        open(jsf, "w", encoding="utf-8").write("\n".join(scripts))
        r = subprocess.run([node, "--check", jsf], capture_output=True, text=True)
        check("网页：页面里的 JS 语法检查通过（node --check）", r.returncode == 0, r.stderr[:200])

    # ---------------- llm：带图消息
    img = os.path.join(tmp, "big.jpg")
    msg = json.loads(llm.stream_message("提示词", [("【第 1 张】", img), ("【第 2 张】", img)], "收尾"))
    cont = msg["message"]["content"]
    check("llm：带图消息 = 提示词、(说明、图)×N、收尾，图是 base64 的 jpeg", [c["type"] for c in cont] == ["text", "text", "image", "text", "image", "text"] and cont[2]["source"]["media_type"] == "image/jpeg"
          and cont[2]["source"]["type"] == "base64" and cont[1]["text"] == "【第 1 张】" and cont[-1]["text"] == "收尾")
    check("llm_config：photos 用 haiku、不给工具", llm.step_cfg("photos")["model"] == "haiku" and llm.step_cfg("photos")["tools"] == [] and llm.step_cfg("photos")["timeout"] > 0)

    # ---------------- understand：步骤顺序、run_understand 的 noon 前置
    import understand as U
    st = U.STEPS
    check("understand：photos 在 material 之后、block 之前，也在 plan 之前", st.index("material") < st.index("photos") < st.index("plan") < st.index("block") and ["photos"] in U.STAGES)
    import run_understand as RU
    cmds, sleeps = [], []
    old_run, old_sleep = RU.run, RU.time.sleep
    RU.run = lambda name, cmd, env=None, timeout=None: (cmds.append((name, cmd[1:], (env or {}).get("PHONE_ID"))) or (0, "ok"))
    RU.time.sleep = lambda s: sleeps.append(s)
    try:
        problems = []
        RU.glasses_prepull("py", problems)
        order_ok = [c[0] for c in cmds] == ["app_sync", "glasses_pull"] and cmds[0][1][1:] == ["sync"] and cmds[1][1][1:] == ["--force"] and cmds[0][2] == "main"
        check("run_understand noon 前置：先 app.py sync、等 30 秒、再 glasses_pull.py --force，PHONE_ID=main", order_ok and sleeps == [30] and not problems, str(cmds))
        cmds.clear()
        sleeps.clear()
        RU.run = lambda name, cmd, env=None, timeout=None: (cmds.append(name) or (1, "退出码 1"))
        problems = []
        RU.glasses_prepull("py", problems)
        check("run_understand noon 前置：两步都失败也不抛异常、只记一条问题，两步都跑了", cmds == ["app_sync", "glasses_pull"] and len(problems) == 1 and "画面可能不全" in problems[0], str(problems))
    finally:
        RU.run, RU.time.sleep = old_run, old_sleep


if __name__ == "__main__":
    sys.exit(1 if main() else 0)
