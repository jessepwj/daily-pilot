"""photos：理解骨架「画面」一步（看图）。眼镜每隔几分钟拍一张，这里先用脚本清理（skel/photoclean.py：太黑、太亮、太糊、画面单调的扔掉，
和同一段代表几乎一样的合并），再把留下的代表交给 haiku 看，得到每张的结构化描述，最后把几乎没变的相邻段合成场景，供后面各步当「画面」材料用。
设计见 skel/DESIGN.md「画面」一节，提示词 skel/prompts/photos.md，模型配置 skel/llm_config.json 的 photos。

  输入  <眼镜线>/原料/<日期>/HHMMSS_mmm.jpg（原件 3200×2400）、清单/<日期>.json（sha256）
  产物  <理解>/<日期>/00_画面清理.json   每张的去留、原因、代表是谁、各项数值，段列表，汇总（扔了多少、合了多少、剩多少）
        <理解>/<日期>/00_画面.json       发给模型的代表的描述（photos）、合成的场景（scenes）、用量（stats）
        <理解>/<日期>/00_画面.md         给 cross、verify 读的全天逐场景文字
        <理解>/<日期>/photos/<sha 前 16 位>.jpg   发给模型的缩小图（像素面积 ≤72 万，≈1000 token 一张，JPEG 质量 80）
        <理解>/<日期>/cache/pfeat_<sha>.json、photo_<键>.json   特征缓存、每张图的看图缓存
        <时间线>/inbox/眼镜/<日期>.jsonl   里 kind=scene 的事件（泳道「画面」；kind=shoot_span 的是眼镜线自己写的，原样保留）
        <时间线>/html/photos/<日期>/<原名>.jpg  网页详情里的缩略图（宽 320）

规矩（本人 2026-10-15 定）：照片要做理解，用 haiku；每张图 ≤1000 token（像素面积 ≤72 万）；一次调用最多 10 张（实际 1 张参照图 + 最多 7 张新图 = 8 张）；
一次调用总上下文远低于 100K token（8 张图 ≈ 8K，加提示词约 10K）；一天交给模型的图（含参照图）≤100 张（约 100K token）。先用脚本清理再看图，像语音先砍静音再转写。

缓存：每张发给模型的图一条，键 = 原图 sha256 + 前一张发给模型的图的 sha256 + 提示词模板和人物外貌线索的哈希 + 后端、模型、强度 + 系统提示。
「和前一张比有没有变化」要看前一张，所以前一张换了（比如晚到的照片插进来）那一张才重算；其余同样的图、同样的提示词、同样的模型，重跑走缓存、费用 0。
只把没有缓存的图分批发（连续的一批没缓存的图，前面带上一张已有的图当参照，参照图只用来比较、不要描述）。
清理的特征按图缓存（pfeat），段的划分是 skel/photoclean.py 的纯函数，同样的照片同样的划分，所以 photos 的结果稳定，不会让块缓存无故失效。

本人手动拍的（清单里 source=manual，眼镜线用 73 01 NN 实时认出；manual_probable 是按时间推测的）不走上面这套（本人 10-16：手动拍的很重要，要单独理解，
不能压缩来理解，要详细，特别是文字）：不过清理、不和别的合并，一张一次调用，用长边约 1568 的高清图（Claude 看图的最高清晰度），模型用 photos_manual 的配置（sonnet，
haiku 抄小字不够稳），提示词 skel/prompts/photo_manual.md：写拍的是什么、详细描述、可能想记下什么、要点，画面文字逐字抄。结果作为单独一段场景（manual 字段）
和定时拍的场景一起进 00_画面.json/.md、块材料、其他线材料和时间线（标题「本人手动拍：…」）。一天最多 MAX_MANUAL_PER_DAY 张，缓存 cache/manual_<键>.json。

不认人：提示词里写明；人物卡（时间线/people.json）里有 appearance（或「外貌」）字段的才给模型当线索，现在没有，一律只写人数和外观。
敏感内容：提示词要求不抄验证码、身份证号、卡号、密码；脚本再兜一层（见 clean_text）。手机号照常抄、不遮（本人 2026-10-21）。
"""
import concurrent.futures as cf
import difflib
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import threading
import time

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
import imgtools  # noqa: E402
import prconfig  # noqa: E402
from skel import llm  # noqa: E402
from skel import photoclean as PC  # noqa: E402
from tl import core  # noqa: E402

GLASSES = os.path.join(core.DISK, "个人记录", "眼镜")
PROMPT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "prompts", "photos.md")
JSON_NAME, MD_NAME, CLEAN_NAME = "00_画面.json", "00_画面.md", "00_画面清理.json"
NAME_RE = re.compile(r"^(\d{2})(\d{2})(\d{2})_(\d{3})(?:_b)?\.jpe?g$", re.I)
MAX_PIXELS = 720_000        # 宽×高 ≤72 万 → 约 960 token 一张（Claude 看图 token ≈ 宽×高÷750）
JPEG_QUALITY = 80
BATCH_NEW = 7               # 每次调用的新图张数；再加一张参照图 = 8 张（本人定：一次最多 10 张，建议 6–8）
MAX_IMAGES_PER_CALL = 10
MAX_IMAGES_PER_DAY = 100       # 一天发给模型的图（含每批一张参照图）≤100 张，约 100K token（本人定）
PAR = 3                     # 同时发几个调用
SCENE_GAP = PC.SCENE_GAP    # 相邻两张隔得比这久，不合成一段；= 拍照间隔表里最长正常间隔 + 余量（现 30 分钟，见 photo_cadence.py），正常间隔内不断
PAD = 10 * 60               # 块材料里：语音前这么久之内拍的画面也算相关
THUMB_W = 320
MANUAL_SOURCES = {"manual": "本人手动拍", "manual_probable": "可能是本人手动拍"}      # 清单 source 的取值（眼镜线写的）→ 页面和材料里怎么称呼
SKIP_SOURCES = {"test"}      # 本人试快门、测音量拍的（眼镜线按 眼镜/来源修正.json 标），不算当天的记录，不看
MANUAL_PROMPT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "prompts", "photo_manual.md")
MANUAL_PIXELS = 1_850_000   # 长边约 1568（4:3 → 1570×1177）：Claude 看图最高就到这个清晰度，原图 3200×2400 发过去也会被缩到这里；≈2500 token 一张
MANUAL_QUALITY = 92
MAX_MANUAL_PER_DAY = 40
NORM_VERSION = 3            # norm_item 的规则改了就加一（缓存里存的是规整后的结果，规则改了要重看）
PHOTO_LEGEND = ("画面：`── HH:MM 画面` 开头的行是眼镜每隔几分钟拍的照片，经看图模型（haiku）描述的结果；只是粗略描述，可能不准或看不清，不认人。"
                "镜头不一定朝前，拍到的下巴、领口、手多半是本人。「他人 N 人」不含本人。几乎没变的相邻照片已合成一段，写起止时刻和张数。")
MANUAL_LEGEND = ("写着「本人手动拍」的画面是本人自己按快门拍的（不是定时拍），说明他特意想记下这个画面，当成重要线索；它用高清图单独细看过，"
                 "「画面文字（逐字）」是逐字抄的，看不清的字是「□」。「可能是本人手动拍」是按时间推测的，没那么确定。")


def hms(sec):
    sec = max(0, int(sec))
    return f"{sec // 3600:02d}:{sec % 3600 // 60:02d}:{sec % 60:02d}"


def hhmm(sec):
    return core.hhmm(sec)


def hash_of(*parts):
    h = hashlib.sha256()
    for p in parts:
        h.update(str(p).encode("utf-8"))
        h.update(b"\x00")
    return h.hexdigest()[:16]


def sha_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


UNDERSTAND_ROOT = os.environ.get("SKEL_UNDERSTAND_ROOT") or os.path.join(core.TL_ROOT, "理解")      # 环境变量只给测试用：在拷贝出来的目录里整套重跑，不动正式产物


def default_out(day):
    return os.path.join(UNDERSTAND_ROOT, day)


# ---------------------------------------------------------------- 照片列表、缩小
def list_photos(day, cut=86400, root=None):
    """当天开始时刻在 cut（距 0 点的秒数）之前的照片，按时刻排：[{file, path, s, t, sha, size, source}]（source 是清单里眼镜线写的 timed / manual / manual_probable / unknown）。sha 取清单里的（文件大小对得上才信），没有就现算。"""
    d = os.path.join(root or GLASSES, "原料", day)
    if not os.path.isdir(d):
        return []
    man = {x.get("file"): x for x in (core.load_json(os.path.join(root or GLASSES, "清单", f"{day}.json"), {}) or {}).get("photos", [])}
    out = []
    for n in sorted(os.listdir(d)):
        m = NAME_RE.match(n)
        if not m or n.startswith("."):
            continue
        h, mi, s, ms = (int(x) for x in m.groups())
        mf = man.get(n) or {}
        # 文件名是眼镜钟，校时后走慢约 15%；清单有 s_phone（眼镜线按校时模型反推的手机时刻，10-16 起）就用它，和 inbox 拍摄段同一口径
        sp = mf.get("s_phone")
        sec = float(sp) if isinstance(sp, (int, float)) else h * 3600 + mi * 60 + s + ms / 1000
        p = os.path.join(d, n)
        size = os.path.getsize(p)
        if sec >= cut or size <= 0:
            continue
        out.append({"file": n, "path": p, "s": round(sec, 3), "t": hms(sec), "size": size,
                    "sha": mf["sha256"] if mf.get("sha256") and mf.get("size") == size else sha_file(p), "source": str(mf.get("source") or "")})
    out.sort(key=lambda x: (x["s"], x["file"]))
    return out


def image_size(path):
    if not shutil.which("sips"):          # 没有 sips（Windows、Linux）：用 Pillow
        return imgtools.photo_size(path)
    r = subprocess.run(["sips", "-g", "pixelWidth", "-g", "pixelHeight", path], capture_output=True, text=True, timeout=60)
    w = re.search(r"pixelWidth:\s*(\d+)", r.stdout)
    h = re.search(r"pixelHeight:\s*(\d+)", r.stdout)
    if r.returncode or not (w and h):
        raise RuntimeError(f"读不出图片尺寸 {path}：{r.stderr.strip()[:120]}")
    return int(w.group(1)), int(h.group(1))


def target_size(w, h, max_pixels=MAX_PIXELS):
    """等比缩到像素面积 ≤ max_pixels（不放大）：4:3 → 979×734，16:9 → 1131×636。"""
    if w * h <= max_pixels:
        return w, h
    k = math.sqrt(max_pixels / (w * h))
    return max(1, int(w * k)), max(1, int(h * k))


def shrink(src, dst, max_pixels=MAX_PIXELS, quality=JPEG_QUALITY):
    """缩小成 JPEG（macOS sips）。返回 (宽, 高, 字节数)。"""
    w, h = image_size(src)
    nw, nh = target_size(w, h, max_pixels)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    tmp = dst + ".tmp.jpg"
    if not shutil.which("sips"):          # 没有 sips（Windows、Linux）：用 Pillow
        imgtools.photo_save_jpeg(src, tmp, size=(nw, nh), quality=quality)
    else:
        r = subprocess.run(["sips", "-z", str(nh), str(nw), "-s", "format", "jpeg", "-s", "formatOptions", str(quality), src, "--out", tmp],
                           capture_output=True, text=True, timeout=120)
        if r.returncode or not os.path.exists(tmp) or os.path.getsize(tmp) == 0:
            raise RuntimeError(f"缩图失败 {src}：{r.stderr.strip()[:160]}")
    os.replace(tmp, dst)
    return nw, nh, os.path.getsize(dst)


# ---------------------------------------------------------------- 提示词、解析、清理
def template():
    with open(PROMPT_PATH, encoding="utf-8") as f:
        return prconfig.fill_owner(f.read())


def people_hint():
    """人物卡里有 appearance（或「外貌」）的才给模型当线索；没有就明说一律不认人。"""
    d = core.load_json(os.path.join(core.TL_ROOT, "people.json"), {}) or {}
    cards = [(p.get("name", ""), p.get("appearance") or p.get("外貌")) for p in d.get("people", []) if p.get("appearance") or p.get("外貌")]
    if not cards:
        return "人物卡里没有任何人的外貌线索，所以一律不认人，只写人数和外观。"
    return ("人物卡里只有这几位有外貌线索：" + "；".join(f"{n}：{a}" for n, a in cards)
            + "。画面里的人和线索明显吻合时，才在 others_note 里写「像某某（依据：…）」；没有明确依据一律不认。")


def build_prompt(n, has_ref, hint):
    ref = ("第 1 张前面另有一张「参照图」（上一批的最后一张），只用来和第 1 张比较有没有变化，不要为参照图写描述。" if has_ref
           else "这是这一段的第一张，没有参照图，第 1 张的 same_as_prev 写 null。")
    return template().replace("{n}", str(n)).replace("{ref_note}", ref).replace("{people_hint}", hint)


SENSITIVE = re.compile(r"验证码|校验码|动态码|密码|passwd|password|cvv|卡号|身份证|二维码|收款码|付款码|口令|密钥|secret|token", re.I)
LONG_NUM = re.compile(r"\+?\d{6,}")                                               # 连着的 6 位以上数字（验证码、卡号、身份证号、订单号；11 位手机号放行）
GROUP_NUM = re.compile(r"(?<!\d)\d{3,4}(?:[ -]\d{3,4}){1,3}(?!\d)")                  # 用空格或短横隔开的几组数字（卡号；3-4-4 分段的手机号放行）
PHONE_RUN = re.compile(r"\+?(?:86)?1[3-9]\d{9}")                                   # 手机号：整串连续 11 位（可带 +86）
PHONE_GROUP = re.compile(r"1[3-9]\d[ -]\d{4}[ -]\d{4}")                           # 手机号：138 1234 5678、138-1234-5678
HIDDEN = "（敏感内容，已略）"
NO_TEXT = re.compile(r"看不清|看不全|看不出|无法辨认|无法识别|难以辨认|模糊不清|字迹不清|不可见")       # 模型的免责话，不是文字内容
ON_SCREEN = re.compile(r"屏幕|视频通话|通话中|照片里|海报|画面中的人|手机里|不计入|不算")             # 他人其实是屏幕里的人
CEILING = re.compile(r"天花板|通风口|风口|管道|灯|墙")                                           # 只有这些线索
EVIDENCE = re.compile(r"桌|椅|电脑|显示器|键盘|屏幕|招牌|店|窗外|沙发|床|餐|菜|车|路|街|楼梯|电梯|柜台|收银")      # 有这些才能说是什么场所
NO_CHANGE = re.compile(r"基本不变|没变|未变|没有变化|无变化|不变|相同|一致|没有明显变化")             # change 写的其实是「没变」


def clean_text(s, limit=60):
    """模型输出里的字符串兜底清理：含验证码、密码、卡号等字样的整条换成「（敏感内容，已略）」；连着 6 位以上的数字（卡号、身份证号、订单号、验证码）换成 ****；手机号不遮（本人 2026-10-21）。"""
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    if SENSITIVE.search(s) and re.search(r"\d{3,}", s):
        return HIDDEN
    s = LONG_NUM.sub(lambda m: m.group(0) if PHONE_RUN.fullmatch(m.group(0)) else "****", s)
    s = GROUP_NUM.sub(lambda m: m.group(0) if PHONE_GROUP.fullmatch(m.group(0)) else ("****" if sum(c.isdigit() for c in m.group(0)) >= 8 else m.group(0)), s)
    return s[:limit]


def _tri(v):
    return True if v is True else (False if v is False else None)


def norm_item(d):
    """模型给的一张图的 JSON → 规整字段（类型、长度、清理敏感内容）。"""
    inout = clean_text(d.get("inout"), 6)
    usable = d.get("usable") is not False
    try:
        others = max(0, int(d.get("others") or 0))
    except (TypeError, ValueError):
        others = 0
    texts = []
    for t in (d.get("texts") if isinstance(d.get("texts"), list) else []):
        t = clean_text(t, 40) if isinstance(t, str) else ""
        if t and t not in texts and not NO_TEXT.search(t):
            texts.append(t)
    note = clean_text(d.get("others_note"), 40)
    if ON_SCREEN.search(note) and not note.startswith("疑似有人"):      # 屏幕、视频通话、照片里的人不算在场（模型有时自己写了「不计入」还是填了 1），说明只是废话，不留
        others, note = 0, ""
    place, detail = clean_text(d.get("place"), 16) or "看不出", clean_text(d.get("place_detail"), 40)
    if place != "看不出" and CEILING.search(detail) and not EVIDENCE.search(detail + clean_text(d.get("doing"), 40)):
        place = "看不出"       # 只凭天花板、墙面猜的场所不要
    change = clean_text(d.get("change"), 50)
    if NO_CHANGE.search(change):
        change = ""
    return {"usable": usable, "inout": inout if inout in ("室内", "室外", "车内") else "看不出", "place": place,
            "place_detail": detail, "doing": clean_text(d.get("doing"), 40), "self_view": clean_text(d.get("self_view"), 30),
            "others": others, "others_note": note, "texts": texts[:5],
            "same_as_prev": _tri(d.get("same_as_prev")), "change": change}


def norm_manual(d):
    """手动照片那一次调用给的 JSON → 规整字段：通用的那些照 norm_item，另加 what、detail、why、key_info、texts_full（逐字抄的文字，每行一条）。"""
    base = norm_item({**d, "doing": d.get("what"), "texts": [], "same_as_prev": None, "change": "", "self_view": ""})
    full = []
    for t in (d.get("texts_full") if isinstance(d.get("texts_full"), list) else []):
        t = clean_text(t, 300) if isinstance(t, str) else ""
        if t and not NO_TEXT.fullmatch(t):
            full.append(t)
    key = [x for x in (clean_text(t, 60) for t in (d.get("key_info") if isinstance(d.get("key_info"), list) else []) if isinstance(t, str)) if x]
    return {**base, "what": clean_text(d.get("what"), 40), "detail": clean_text(d.get("detail"), 400), "why": clean_text(d.get("why"), 80),
            "key_info": key[:15], "texts_full": full[:120]}


def manual_template():
    with open(MANUAL_PROMPT_PATH, encoding="utf-8") as f:
        return prconfig.fill_owner(f.read())


def parse_one(text):
    """手动照片一次调用的回复 → 原始字典。"""
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", (text or "").strip())
    for cand in (t, t[t.find("{"): t.rfind("}") + 1] if "{" in t else ""):
        try:
            v = json.loads(cand)
            if isinstance(v, dict):
                return v
        except ValueError:
            continue
    raise ValueError(f"不是合法 JSON：开头 {t[:60]!r}")


def parse_batch(text):
    """模型回复 → {序号: 原始字典}。"""
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", (text or "").strip())
    obj = None
    for cand in (t, t[t.find("{"): t.rfind("}") + 1] if "{" in t else ""):
        try:
            v = json.loads(cand)
            if isinstance(v, dict):
                obj = v
                break
        except ValueError:
            continue
    if obj is None:
        raise ValueError(f"不是合法 JSON：开头 {t[:60]!r}")
    items = obj.get("photos")
    if not isinstance(items, list):
        raise ValueError("缺 photos 数组")
    out = {}
    for x in items:
        if isinstance(x, dict):
            try:
                out[int(x.get("k"))] = x
            except (TypeError, ValueError):
                continue
    return out


# ---------------------------------------------------------------- 看图（缓存、分批、调用）
def cache_key(p, prev, pkey, sc, llm_system):
    return hash_of(p["sha"], prev["sha"] if prev else "-", pkey, sc["backend"], sc["model"], sc.get("effort"), llm_system)


def plan_chunks(photos, need):
    """没缓存的图（序号集合 need）分批：连续的一段一段取，每批 ≤BATCH_NEW 张新图；每批 = (参照图序号或 None, [新图序号])。参照图是新图前面紧挨着的那一张。"""
    chunks, i, n = [], 0, len(photos)
    while i < n:
        if i not in need:
            i += 1
            continue
        j = i
        while j < n and j in need:
            j += 1
        for a in range(i, j, BATCH_NEW):
            idx = list(range(a, min(a + BATCH_NEW, j)))
            chunks.append((idx[0] - 1 if idx[0] > 0 else None, idx))
        i = j
    return chunks


def max_send(images_per_day=MAX_IMAGES_PER_DAY):
    """一天发给模型的图（新图 + 每批一张参照图）≤ images_per_day 时，最多能有几张新图。100 → 87（87 + 13 张参照图）。"""
    r = images_per_day
    while r + math.ceil(r / BATCH_NEW) > images_per_day:
        r -= 1
    return r


def ensure_features(photos, cdir, par=PAR):
    """每张图的清理特征（skel/photoclean.py），按原图 sha 缓存。"""
    feats = {}
    todo = []
    for p in photos:
        path = os.path.join(cdir, f"pfeat_{p['sha'][:16]}.json")
        hit = core.load_json(path)
        if hit and hit.get("v") == PC.VERSION:
            feats[p["file"]] = hit
        else:
            todo.append((p, path))

    def one(x):
        p, path = x
        f = PC.features(p["path"])
        core.save_json(path, f)
        return p["file"], f

    if todo:
        with cf.ThreadPoolExecutor(par) as ex:
            feats.update(dict(ex.map(one, todo)))
    return feats


def run(day, cut=86400, out=None, record=None, log=None, force=False, root=None, ask=None, par=PAR, write_events=True, thumbs=True, ask_manual=None):
    """看图一步。返回 (doc, 用量合计)。record(**kw) 记一行 runs.jsonl，log(文字) 打日志，ask(prompt, images, tail) → llm.run 一样的字典（测试时换成假的）；
    ask_manual 同样，是看手动照片用的（不给就用 llm.run 的 photos_manual 配置）。"""
    log = log or (lambda m: print(m, flush=True))
    record = record or (lambda **kw: None)
    out = out or default_out(day)
    os.makedirs(out, exist_ok=True)
    sc = llm.step_cfg("photos")
    llm_system = llm.system_prompt()
    raw_all = list_photos(day, cut, root)
    skipped = [p for p in raw_all if p["source"] in SKIP_SOURCES]
    if skipped:
        log(f"照片：{len(skipped)} 张是测试拍的（{'、'.join(p['t'] for p in skipped)}），不看")
        raw_all = [p for p in raw_all if p["source"] not in SKIP_SOURCES]
    manual = [p for p in raw_all if p["source"] in MANUAL_SOURCES]
    raw = [p for p in raw_all if p["source"] not in MANUAL_SOURCES]         # 定时拍的（和清单里没写来源的）走清理、合并、批量看
    tot = {"calls": 0, "cached": 0, "images": 0, "seconds": 0.0, "cost": 0.0, "in_tokens": 0, "out_tokens": 0, "failed": 0}
    cdir = os.path.join(out, "cache")
    os.makedirs(cdir, exist_ok=True)
    # ---- 脚本清理：太黑太亮太糊单调的扔掉，几乎一样的合并，只留代表
    feats = ensure_features(raw, cdir, par)
    crow, segs = PC.clean(raw, feats, max_send=max_send())
    csum = PC.summary(crow, segs)
    core.save_json(os.path.join(out, CLEAN_NAME), {"day": day, "cutoff": hhmm(cut) if cut < 86400 else None, "generated": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                                    "params": PC.params(max_send()), "summary": csum, "segments": segs, "photos": crow}, indent=1)
    by_file = {p["file"]: p for p in raw}
    photos = [by_file[s["rep"]] for s in segs if s["kind"] == "sent"]       # 发给模型的代表，按时间
    seg_of = {s["rep"]: s for s in segs if s["kind"] == "sent"}
    log(f"画面清理：拍了 {csum['raw']} 张 → 扔掉 {csum['dropped_total']}（"
        + ("、".join(f"{PC.REASON_SHORT.get(k, k)} {v}" for k, v in csum["dropped"].items()) or "无") + f"）→ 留 {csum['sent']} 张发给模型，分成 {csum['segments']} 段")
    hint, tmpl = people_hint(), template()
    pkey = hash_of(tmpl, hint, NORM_VERSION)
    if ask is None:
        def ask(prompt, images, tail):
            return llm.run("photos", prompt, cwd=out, images=images, tail=tail)
    keys = [cache_key(p, photos[i - 1] if i else None, pkey, sc, llm_system) for i, p in enumerate(photos)]
    recs = [None] * len(photos)
    for i, p in enumerate(photos):
        hit = None if force else core.load_json(os.path.join(cdir, f"photo_{keys[i]}.json"))
        if hit and hit.get("rec"):
            recs[i] = hit
    tot["cached"] = sum(1 for r in recs if r)
    log(f"画面：要看 {len(photos)} 张，缓存里已有 {tot['cached']} 张，要新看 {len(photos) - tot['cached']} 张；模型 {sc['model']}")
    lock = threading.Lock()

    def prepare(p):
        """缩图（已经有就不重做）。相邻两批共用一张参照图，几个线程可能同时要它，所以加锁。"""
        with lock:
            if "small" in p:
                return
            dst = os.path.join(out, "photos", p["sha"][:16] + ".jpg")
            if os.path.exists(dst) and os.path.getsize(dst) > 0:
                p["bytes"] = os.path.getsize(dst)
                p["w"], p["h"] = image_size(dst)
            else:
                p["w"], p["h"], p["bytes"] = shrink(p["path"], dst)
            p["small"] = dst

    def one_chunk(chunk):
        try:
            return _one_chunk(chunk)
        except Exception as e:  # noqa: BLE001      一批出错只算这一批没看成，不拖垮整个步骤
            return f"{photos[chunk[1][0]]['t'][:5]}–{photos[chunk[1][-1]]['t'][:5]}（{len(chunk[1])} 张）", 0, len(chunk[1]), f"{type(e).__name__}: {e}"[:200]

    def _one_chunk(chunk):
        ref_i, idx = chunk
        todo = [photos[i] for i in idx] + ([photos[ref_i]] if ref_i is not None else [])
        for p in todo:
            prepare(p)
        images = ([(f"【参照图｜拍摄时刻 {photos[ref_i]['t']}｜上一批最后一张，只用来和第 1 张比较，不要描述】", photos[ref_i]["small"])] if ref_i is not None else [])
        images += [(f"【第 {k} 张｜拍摄时刻 {photos[i]['t']}】", photos[i]["small"]) for k, i in enumerate(idx, 1)]
        assert len(images) <= MAX_IMAGES_PER_CALL, f"一次调用 {len(images)} 张，超过 {MAX_IMAGES_PER_CALL}"
        label = f"{photos[idx[0]]['t'][:5]}–{photos[idx[-1]]['t'][:5]}（{len(idx)} 张）"
        prompt = build_prompt(len(idx), ref_i is not None, hint)
        tail = "现在只回一个 JSON 对象，photos 数组里按序号给每一张（不含参照图）一个对象。"
        got, err, last = {}, "", None
        for attempt in (1, 2):
            res = ask(prompt, images, tail)
            last = res
            with lock:
                tot["calls"] += 1
                tot["images"] += len(images)
                tot["seconds"] += res.get("seconds", 0)
                tot["cost"] += res.get("cost", 0) or 0
                tot["in_tokens"] += res.get("input_tokens", 0) + res.get("cache_read", 0) + res.get("cache_create", 0)
                tot["out_tokens"] += res.get("output_tokens", 0)
            record(kind="call", step="photos", label=label + ("" if attempt == 1 else "（重试）"), backend=res.get("backend"), model=res.get("model"),
                   effort=res.get("effort"), ok=res.get("ok"), seconds=res.get("seconds"), images=len(images), input_tokens=res.get("input_tokens", 0),
                   output_tokens=res.get("output_tokens", 0), cache_read=res.get("cache_read", 0), cache_create=res.get("cache_create", 0),
                   thinking_tokens=res.get("thinking_tokens", 0), cost=res.get("cost", 0), turns=res.get("turns"), prompt_chars=len(prompt),
                   result_chars=len(res.get("result") or ""), error=res.get("error", ""))
            if not res.get("ok"):
                err = (res.get("error") or "")[:200]
                time.sleep(5 if attempt == 1 else 0)
                continue
            try:
                parsed = parse_batch(res["result"])
            except ValueError as e:
                err = str(e)[:200]
                continue
            got = {k: v for k, v in parsed.items() if 1 <= k <= len(idx)}
            if len(got) == len(idx):
                break
            err = f"只给了 {sorted(got)} / 要 1–{len(idx)}"
        call_in = (last or {}).get("input_tokens", 0) + (last or {}).get("cache_read", 0) + (last or {}).get("cache_create", 0)
        done = 0
        for k, i in enumerate(idx, 1):
            if k not in got:
                continue
            rec = norm_item(got[k])
            if i == 0:
                rec["same_as_prev"] = None       # 当天第一张没有前一张
            ent = {"key": keys[i], "file": photos[i]["file"], "sha": photos[i]["sha"], "prev_sha": photos[i - 1]["sha"] if i else None, "rec": rec,
                   "bytes": photos[i].get("bytes"), "w": photos[i].get("w"), "h": photos[i].get("h"), "model": sc["model"], "effort": sc.get("effort"),
                   "call": {"images": len(images), "input_tokens_total": call_in, "output_tokens": (last or {}).get("output_tokens", 0)},
                   "saved": time.strftime("%Y-%m-%dT%H:%M:%S")}
            core.save_json(os.path.join(cdir, f"photo_{keys[i]}.json"), ent)
            with lock:
                recs[i] = ent
            done += 1
        return label, done, len(idx), err

    for pass_no in (1, 2):
        need = {i for i, r in enumerate(recs) if r is None}
        if not need:
            break
        chunks = plan_chunks(photos, need)
        log(f"  第 {pass_no} 轮：{len(need)} 张，分 {len(chunks)} 批（每批新图 ≤{BATCH_NEW} 张 + 1 张参照图）")
        with cf.ThreadPoolExecutor(par) as ex:
            # 先 submit 再逐个取结果，不用 ex.map：方式 B（llm 的 file 后端）里一批在等心跳会话回答会抛 AgentPending（BaseException，one_chunk 的 except Exception 接不住，故意的），
            # ex.map 出错时会取消还没开始的批，那样后面的批就没写出请求；这样写 with 退出时会等所有批都跑完（每批各自写出请求、或读到回答存好缓存），再把 AgentPending 抛出去。
            # 方式 A 没有区别：one_chunk 不抛 Exception，结果还是按批的顺序逐个取、逐个打日志。
            futs = [ex.submit(one_chunk, c) for c in chunks]
            for f in futs:
                label, done, n, err = f.result()
                log(f"  {label} 看了 {done}/{n} 张" + (f"；{err}" if err else ""))
    failed = [photos[i]["file"] for i, r in enumerate(recs) if r is None]
    tot["failed"] = len(failed)
    rows = []
    for p, r in zip(photos, recs):
        if r is None:
            continue
        sg = seg_of[p["file"]]
        rows.append({"file": p["file"], "t": p["t"], "s": sg["s"], "e": sg["e"], "n": sg["n"], "files": sg["members"], "sha": p["sha"][:16], "bytes": r.get("bytes"),
                     "w": r.get("w"), "h": r.get("h"), **r["rec"]})
    scenes = merge_scenes(rows, segs, raw, failed)
    mscenes, mfailed = look_manual(day, manual, out, cdir, tot, force=force, record=record, log=log, ask=ask_manual, par=par, hint=hint)
    if mscenes:
        scenes = sorted(scenes + mscenes, key=lambda x: (x["s"], bool(x.get("manual"))))
        for k, x in enumerate(scenes, 1):
            x["id"] = k
    th = write_thumbs(day, scenes) if (scenes and thumbs) else {}
    for s in scenes:
        s["thumbs"] = [th[f] for f in s["thumb_files"] if f in th]
    doc = {"day": day, "cutoff": hhmm(cut) if cut < 86400 else None, "generated": time.strftime("%Y-%m-%dT%H:%M:%S"), "model": sc["model"], "effort": sc.get("effort"),
           "prompt_hash": pkey, "n_raw": len(raw), "n_sent": len(photos), "n_failed": len(failed), "failed": failed, "clean": csum,
           "n_manual": len(manual), "manual_failed": mfailed, "manual_model": llm.step_cfg("photos_manual")["model"] if manual else None,
           "stats": {k: (round(v, 4) if isinstance(v, float) else v) for k, v in tot.items()}, "photos": rows, "scenes": scenes}
    core.save_json(os.path.join(out, JSON_NAME), doc, indent=1)
    md_path = os.path.join(out, MD_NAME)
    if scenes:
        with open(md_path, "w", encoding="utf-8") as f:
            f.write(render_md(doc))
    elif os.path.exists(md_path):
        os.remove(md_path)
    if write_events:
        write_inbox(day, scenes)
    sizes = [r["bytes"] for r in rows if r.get("bytes")]
    log(f"画面：{len(rows)} 张看了、手动拍的 {len(manual)} 张单独看了 {len(manual) - len(mfailed)} 张 → {len(scenes)} 个场景，失败 {len(failed)} 张；调用 {tot['calls']} 次、缓存 {tot['cached']} 张、费用 ${tot['cost']:.4f}"
        + (f"；缩图最大 {max(sizes) // 1000}KB、平均 {sum(sizes) // len(sizes) // 1000}KB" if sizes else ""))
    return doc, tot


def look_manual(day, manual, out, cdir, tot, force=False, record=None, log=None, ask=None, par=PAR, hint=""):
    """本人手动拍的照片：一张一次调用，高清图，详细描述加逐字抄文字。返回 (场景列表, 没看成的文件名)。场景和 merge_scenes 出的同样字段，另带 manual 和细看的结果。"""
    if not manual:
        return [], []
    record = record or (lambda **kw: None)
    log = log or (lambda m: None)
    sc = llm.step_cfg("photos_manual")
    llm_system = llm.system_prompt()
    tmpl = manual_template()
    if ask is None:
        def ask(prompt, images, tail):
            return llm.run("photos_manual", prompt, cwd=out, images=images, tail=tail)
    todo = manual[:MAX_MANUAL_PER_DAY]
    if len(manual) > len(todo):
        log(f"  手动拍的有 {len(manual)} 张，超过一天 {MAX_MANUAL_PER_DAY} 张的上限，只细看前 {len(todo)} 张")
    lock = threading.Lock()

    def one(p):
        key = hash_of(p["sha"], p["source"], tmpl, hint, NORM_VERSION, sc["backend"], sc["model"], sc.get("effort"), llm_system)
        cpath = os.path.join(cdir, f"manual_{key}.json")
        hit = None if force else core.load_json(cpath)
        if hit and hit.get("rec"):
            with lock:
                tot["cached"] += 1
            return p, hit, ""
        dst = os.path.join(out, "photos", p["sha"][:16] + "_hd.jpg")
        if os.path.exists(dst) and os.path.getsize(dst) > 0:
            w, h, nbytes = *image_size(dst), os.path.getsize(dst)
        else:
            w, h, nbytes = shrink(p["path"], dst, MANUAL_PIXELS, MANUAL_QUALITY)
        prompt = (tmpl.replace("{t}", p["t"]).replace("{people_hint}", hint)
                  .replace("{source_note}", "眼镜实时认出是手动按的快门" if p["source"] == "manual" else "按时间推测可能是手动拍的，不一定"))
        err = ""
        for attempt in (1, 2):
            res = ask(prompt, [(f"【本人手动拍｜拍摄时刻 {p['t']}】", dst)], "现在只回一个 JSON 对象。")
            with lock:
                tot["calls"] += 1
                tot["images"] += 1
                tot["seconds"] += res.get("seconds", 0)
                tot["cost"] += res.get("cost", 0) or 0
                tot["in_tokens"] += res.get("input_tokens", 0) + res.get("cache_read", 0) + res.get("cache_create", 0)
                tot["out_tokens"] += res.get("output_tokens", 0)
            record(kind="call", step="photos_manual", label=p["t"][:8] + ("" if attempt == 1 else "（重试）"), backend=res.get("backend"), model=res.get("model"),
                   effort=res.get("effort"), ok=res.get("ok"), seconds=res.get("seconds"), images=1, input_tokens=res.get("input_tokens", 0),
                   output_tokens=res.get("output_tokens", 0), cache_read=res.get("cache_read", 0), cache_create=res.get("cache_create", 0),
                   thinking_tokens=res.get("thinking_tokens", 0), cost=res.get("cost", 0), turns=res.get("turns"), prompt_chars=len(prompt),
                   result_chars=len(res.get("result") or ""), error=res.get("error", ""))
            if not res.get("ok"):
                err = (res.get("error") or "")[:200]
                continue
            try:
                rec = norm_manual(parse_one(res["result"]))
            except ValueError as e:
                err = str(e)[:200]
                continue
            ent = {"key": key, "file": p["file"], "sha": p["sha"], "source": p["source"], "rec": rec, "bytes": nbytes, "w": w, "h": h,
                   "model": sc["model"], "effort": sc.get("effort"), "saved": time.strftime("%Y-%m-%dT%H:%M:%S")}
            core.save_json(cpath, ent)
            return p, ent, ""
        return p, None, err

    scenes, failed = [], []
    with cf.ThreadPoolExecutor(par) as ex:
        futs = [ex.submit(one, p) for p in todo]       # 不用 ex.map，原因同上面看图那一处：等心跳会话回答（AgentPending）时不要取消还没开始的，让每张都写出请求
        for p, ent, err in (f.result() for f in futs):
            if not ent:
                failed.append(p["file"])
                log(f"  手动拍的 {p['t'][:8]} 没看成：{err}")
                continue
            r = ent["rec"]
            scenes.append({"id": 0, "s": p["s"], "e": p["s"], "reps": [p["file"]], "usable": r["usable"], "inout": r["inout"], "place": r["place"],
                           "place_detail": r["place_detail"], "doing": r["what"], "self_view": "", "others": r["others"], "others_note": r["others_note"],
                           "texts": [], "changes": [], "empty_reason": "", "n": 1, "files": [p["file"]], "n_sent": 1, "thumb_files": [p["file"]],
                           "manual": p["source"], "what": r["what"], "detail": r["detail"], "why": r["why"], "key_info": r["key_info"], "texts_full": r["texts_full"],
                           "hd": {"w": ent.get("w"), "h": ent.get("h"), "bytes": ent.get("bytes"), "model": ent.get("model")}})
    failed += [p["file"] for p in manual[MAX_MANUAL_PER_DAY:]]
    log(f"  手动拍的：{len(manual)} 张，细看了 {len(scenes)} 张（模型 {sc['model']}）" + (f"，没看成 {len(failed)} 张" if failed else ""))
    return sorted(scenes, key=lambda x: x["s"]), failed


# ---------------------------------------------------------------- 合成场景
def _compat(a, b):
    return a == b or "看不出" in (a, b)


def merge_scenes(rows, segs, raw, failed=()):
    """rows = 发给模型的代表的描述（每个带它这一段的起止、张数、成员 files）；segs = 清理的段；raw = 当天（截止前）全部照片。
    合成规则：相邻两段隔 ≤SCENE_GAP（现 30 分钟）、模型说代表和前一张基本没变（same_as_prev）、室内外不矛盾 → 并成一个场景；
    太黑、太亮的段（镜头被遮住、在暗处）单独成「看不出内容」的场景，连着的同原因的并在一起；太糊、画面单调的段不单独写（它们透明：夹在两段之间不打断合并，只记在清理文件里）。
    每个场景的 n 和 files 数的是这段时间里拍的全部照片（含被扔掉的、被合并的）。"""
    by_rep = {r["file"]: r for r in rows}
    items = []
    for sg in segs:
        if sg["kind"] == "sent":
            if sg["rep"] in by_rep:
                items.append(by_rep[sg["rep"]])
        elif sg["reason"] in ("dark", "bright"):
            items.append({"file": sg["rep"], "s": sg["s"], "e": sg["e"], "usable": False, "inout": "看不出", "place": "看不出", "place_detail": "", "doing": "", "self_view": "",
                          "others": 0, "others_note": "", "texts": [], "same_as_prev": None, "change": "", "empty_reason": sg["reason"]})
    scenes = []
    for p in items:
        cur = scenes[-1] if scenes else None
        if cur and p["s"] - cur["e"] <= SCENE_GAP and ((p.get("empty_reason") and p["empty_reason"] == cur.get("empty_reason"))
                                                       or (not p.get("empty_reason") and not cur.get("empty_reason") and p.get("same_as_prev") is True
                                                           and p["usable"] and cur["usable"] and _compat(p["inout"], cur["inout"]))
                                                       or (not p["usable"] and not cur["usable"] and not p.get("empty_reason") and not cur.get("empty_reason") and p.get("same_as_prev") is True)):
            cur["e"] = p["e"]
            cur["reps"].append(p["file"])
            cur["others"] = max(cur["others"], p["others"])
            for t in p["texts"]:
                if len(cur["texts"]) < 6 and not any(difflib.SequenceMatcher(None, t, x).ratio() > 0.6 for x in cur["texts"]):
                    cur["texts"].append(t)
            if p["change"]:
                cur["changes"].append({"t": hhmm(p["s"]), "text": p["change"]})
            continue
        scenes.append({"id": len(scenes) + 1, "s": p["s"], "e": p["e"], "reps": [p["file"]], "usable": p["usable"], "inout": p["inout"], "place": p["place"],
                       "place_detail": p["place_detail"], "doing": p["doing"], "self_view": p["self_view"], "others": p["others"], "others_note": p["others_note"],
                       "texts": list(p["texts"]), "changes": [], "empty_reason": p.get("empty_reason", "")})
    for sc in scenes:
        inside = [x for x in raw if sc["s"] <= x["s"] <= sc["e"]]
        sc["n"] = len(inside)
        sc["files"] = [x["file"] for x in inside]
        sc["n_sent"] = len(sc["reps"])
        r = sc["reps"]
        sc["thumb_files"] = list(dict.fromkeys([r[0], r[len(r) // 2], r[-1]]))
        sc["thumb_files"] = sc["thumb_files"] if sc["usable"] else sc["thumb_files"][:1]
    return scenes


def span_txt(sc):
    return hhmm(sc["s"]) if int(sc["e"]) // 60 == int(sc["s"]) // 60 else f"{hhmm(sc['s'])}–{hhmm(sc['e'])}"


def scene_text(sc):
    """一段画面的一行描述（不带时刻）：室内·办公室（地点线索）｜在做什么｜他人 N 人｜文字：…｜期间：…。本人的姿势（self_view）只存在 00_画面.json 里，不进这一行（噪音多）。"""
    if sc.get("manual"):
        return manual_text(sc)
    if not sc["usable"]:
        return {"dark": "画面几乎全黑（镜头被遮住或在暗处）", "bright": "画面过亮（过曝）"}.get(sc.get("empty_reason"), "画面看不出内容（被遮住、过暗或糊成一片）")
    where = sc["place"] if sc["place"].startswith(sc["inout"]) or sc["inout"] == "看不出" else f"{sc['inout']}·{sc['place']}"
    bits = [where + (f"（{sc['place_detail']}）" if sc["place_detail"] else "")]
    if sc["doing"] and sc["doing"] != "看不出":
        bits.append(sc["doing"])
    bits.append(f"他人 {sc['others']} 人" + (f"（{sc['others_note']}）" if sc["others_note"] else ""))
    if sc["texts"]:
        bits.append("文字：" + "；".join(sc["texts"]))
    if sc["changes"]:
        bits.append("期间：" + "；".join(f"{c['t']} {c['text']}" for c in sc["changes"][:3]))
    return "｜".join(bits)


def manual_text(sc):
    """手动拍的一张：本人手动拍：拍的是什么｜场所｜详细描述｜可能想记下｜要点｜画面文字（逐字）｜他人。不截断（本人 10-16：手动拍的要详细，文字要全）。"""
    lab = MANUAL_SOURCES.get(sc["manual"], "本人手动拍")
    if not sc["usable"]:
        return f"{lab}，但画面看不出内容（可能是误按了快门）"
    bits = [f"{lab}：{sc['what'] or '看不出拍的是什么'}"]
    if sc["place"] != "看不出" or sc["place_detail"]:
        bits.append((sc["place"] if sc["inout"] == "看不出" else f"{sc['inout']}·{sc['place']}") + (f"（{sc['place_detail']}）" if sc["place_detail"] else ""))
    if sc.get("detail"):
        bits.append(sc["detail"])
    if sc.get("why"):
        bits.append("可能想记下：" + sc["why"])
    if sc.get("key_info"):
        bits.append("要点：" + "；".join(sc["key_info"]))
    if sc.get("texts_full"):
        bits.append("画面文字（逐字）：" + " / ".join(sc["texts_full"]))
    if sc["others"]:
        bits.append(f"他人 {sc['others']} 人" + (f"（{sc['others_note']}）" if sc["others_note"] else ""))
    return "｜".join(bits)


def scene_line(sc):
    return f"{span_txt(sc)}（{sc['n']} 张）{scene_text(sc)}"


def render_md(doc):
    sc = doc["scenes"]
    cl = doc.get("clean") or {}
    drops = "、".join(f"{PC.REASON_SHORT.get(k, k)} {v}" for k, v in (cl.get("dropped") or {}).items())
    out = [f"# {doc['day']} 画面（眼镜照片，看图模型 {doc['model']} 的粗略描述）" + (f"（只到 {doc['cutoff']}）" if doc.get("cutoff") else ""),
           f"拍了 {doc.get('n_raw', len(doc['photos']))} 张" + (f"，脚本清理掉 {cl.get('dropped_total', 0)} 张（{drops}）" if cl.get("dropped_total") else "")
           + f"，交给模型看了 {doc.get('n_sent', len(doc['photos']))} 张，合成 {len(sc)} 段（几乎没变的相邻照片合成一段）。只作线索：可能不准、看不清、不认人；镜头不一定朝前，拍到的下巴、领口、手多半是本人，「他人」不含本人。"
           f"原图在 眼镜/原料/{doc['day']}/（文件名 HHMMSS_毫秒.jpg），要核对可以打开。"
           + (f" 有 {doc['n_failed']} 张没看成：{'、'.join(doc['failed'][:6])}。" if doc.get("n_failed") else ""), ""]
    if doc.get("n_manual"):
        out[1] += (f" 另有本人手动拍的 {doc['n_manual']} 张，不参与清理和合并，每张用高清图单独细看（模型 {doc.get('manual_model')}），文字逐字抄录，在下面写「本人手动拍」"
                   + (f"；其中 {len(doc['manual_failed'])} 张没看成：{'、'.join(doc['manual_failed'])}" if doc.get("manual_failed") else "") + "。")
    out += [f"- {scene_line(s)}" for s in sc] or ["- （没有照片）"]
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------- 给 material.py 用的渲染
def pending_lines(day, cut=86400, root=None):
    """眼镜已经拍了、还没传回手机的照片（眼镜线写在 眼镜/覆盖/<日期>.json 的 shot_not_transferred；眼镜每 2 小时传一次，连不上就一直在眼镜里）。
    只算截止前拍的、原料里还没有的；没有返回空列表。给材料加一句，免得把这段当成没拍。"""
    g = root or GLASSES
    pend = (core.load_json(os.path.join(g, "覆盖", f"{day}.json"), {}) or {}).get("shot_not_transferred") or {}
    d = os.path.join(g, "原料", day)
    have = {n[:4] for n in os.listdir(d)} if os.path.isdir(d) else set()
    times = [t for t in pend.get("times") or [] if re.match(r"^\d{2}:\d{2}$", t) and int(t[:2]) * 3600 + int(t[3:]) * 60 < cut and t.replace(":", "") not in have]
    if not times:
        return []
    return [f"- 眼镜在 {'、'.join(times)} 还拍了 {len(times)} 张，没传回手机（眼镜每 2 小时传一次，最后一次传是 {pend.get('last_transfer') or '不清楚'}），所以这几个时刻没有画面描述；这段是已拍待传，不是没拍。"]


def skeleton_lines(scenes):
    """00_骨架.md 里的「画面」节（给 plan 看大概）。没有场景返回空列表（骨架和以前一字不差）。"""
    if not scenes:
        return []
    n = sum(s["n"] for s in scenes)
    return ["## 画面（眼镜照片，看图模型的粗略描述）",
            f"下面的段共覆盖 {n} 张照片（太糊、画面单调的已被脚本扔掉，不在内），合成 {len(scenes)} 段（几乎没变的相邻照片合成一段）；只作线索，可能不准，不认人。逐段见 00_画面.md；原图在 眼镜/原料/<日期>/。"] \
        + ([MANUAL_LEGEND] if any(s.get("manual") for s in scenes) else []) + [f"- {scene_line(s)}"[:170] for s in scenes]


def other_lines(scenes):
    if not scenes:
        return []
    return ["## 画面（眼镜照片，看图描述）",
            "眼镜每隔几分钟拍一张，下面是看图模型的粗略描述（几乎没变的相邻照片合成一段；可能不准，不认人；镜头不一定朝前，拍到的下巴、领口、手多半是本人）。"
            "能印证在哪、和几个人在一起、屏幕和文件上写了什么。"] \
        + ([MANUAL_LEGEND] if any(s.get("manual") for s in scenes) else []) + [f"- {scene_line(s)}" for s in scenes]


def block_lines(scenes, spans, pad=PAD):
    """块材料里穿插的画面：每段语音 [a, b] 内（或前 pad 秒内结束）的场景 → {(时刻, 文字)}。文字以「画面」开头。"""
    out = set()
    for a, b in spans:
        for sc in scenes:
            if sc["e"] >= a - pad and sc["s"] <= b:
                out.add((int(sc["s"]), f"画面（眼镜，{hhmm(sc['s'])}）：{manual_text(sc)}" if sc.get("manual") else f"画面（眼镜，{span_txt(sc)}，{sc['n']} 张）：{scene_text(sc)}"))
    return out


def load_doc(day, out=None):
    return core.load_json(os.path.join(out or default_out(day), JSON_NAME), {}) or {}


def load_scenes(day, cut=86400, out=None):
    """00_画面.json 里开始在 cut 之前的场景（没有这个文件、没有照片返回空列表）。"""
    return [s for s in load_doc(day, out).get("scenes", []) if s["s"] < cut]


# ---------------------------------------------------------------- 时间线：inbox 事件、缩略图
def thumb_dir(day):
    return os.path.join(core.TL_ROOT, "html", "photos", day)


def write_thumbs(day, scenes):
    """每段最多 3 张缩略图（宽 320）→ <时间线>/html/photos/<日期>/<原名>.jpg。返回 {原名: 网页里的相对路径}。缩略图写不出来不影响别的。"""
    res = {}
    td = thumb_dir(day)
    for sc in scenes:
        for fn in sc["thumb_files"]:
            dst = os.path.join(td, fn)
            if os.path.exists(dst) and os.path.getsize(dst) > 0:
                res[fn] = f"photos/{day}/{fn}"
                continue
            raw = os.path.join(GLASSES, "原料", day, fn)
            if not os.path.exists(raw):
                continue
            try:
                os.makedirs(td, exist_ok=True)
                tmp = dst + ".tmp.jpg"
                if shutil.which("sips"):
                    r = subprocess.run(["sips", "-Z", str(THUMB_W), "-s", "format", "jpeg", "-s", "formatOptions", "70", raw, "--out", tmp], capture_output=True, text=True, timeout=60)
                    ok_ = r.returncode == 0
                else:          # 没有 sips（Windows、Linux）：用 Pillow
                    imgtools.photo_save_jpeg(raw, tmp, quality=70, long_side=THUMB_W)
                    ok_ = True
                if ok_ and os.path.exists(tmp) and os.path.getsize(tmp) > 0:
                    os.replace(tmp, dst)
                    res[fn] = f"photos/{day}/{fn}"
            except Exception:  # noqa: BLE001
                continue
    return res


def scene_event(sc, day):
    if sc.get("manual"):          # 本人手动拍的：单独一条，标题写拍的是什么，详情写全（逐字抄的文字也在里面）
        lab = MANUAL_SOURCES.get(sc["manual"], "本人手动拍")
        ev = {"lane": "画面", "kind": "scene", "title": f"{lab}：{sc['what']}" if sc["usable"] and sc["what"] else f"{lab}（看不出内容）",
              "s": int(sc["s"]), "e": int(sc["e"]) + 1, "imp": 2 if sc["usable"] else 0, "detail": f"{hhmm(sc['s'])} {manual_text(sc)}",
              "meta": {"n": 1, "sent": 1, "thumbs": sc.get("thumbs") or [], "manual": sc["manual"], "file": sc["reps"][0], "texts_full": sc.get("texts_full") or []}}
        if sc["usable"] and sc["place"] != "看不出":
            ev["place"] = sc["place"]
        return ev
    title = (f"{sc['inout']}·{sc['place']}" + (f"｜{sc['doing']}" if sc["doing"] and sc["doing"] != "看不出" else "")) if sc["usable"] else {"dark": "画面全黑", "bright": "画面过亮"}.get(sc.get("empty_reason"), "画面无内容")
    ev = {"lane": "画面", "kind": "scene", "title": title, "s": int(sc["s"]), "e": int(sc["e"]) + 1, "imp": 1 if sc["usable"] else 0,
          "detail": f"{span_txt(sc)}（拍了 {sc['n']} 张，看了 {sc['n_sent']} 张）{scene_text(sc)}",
          "meta": {"n": sc["n"], "sent": sc["n_sent"], "thumbs": sc.get("thumbs") or []}}
    if sc["usable"] and sc["place"] != "看不出":
        ev["place"] = sc["place"]
    return ev


def write_inbox(day, scenes):
    """<时间线>/inbox/眼镜/<日期>.jsonl：去掉旧的 kind=scene 行，写这次的；kind=shoot_span（眼镜线自己写的）原样保留。原子替换。"""
    inbox = os.path.join(core.TL_ROOT, "inbox", "眼镜")
    path = os.path.join(inbox, f"{day}.jsonl")
    keep = []
    if os.path.exists(path):
        for ln in open(path, encoding="utf-8").read().splitlines():
            try:
                r = json.loads(ln)
            except ValueError:
                continue
            if r.get("kind") != "scene":
                keep.append(r)
    rows = sorted(keep + [scene_event(s, day) for s in scenes], key=lambda r: (r.get("s", 0), r.get("kind", "")))
    if not rows and not os.path.exists(path):
        return
    os.makedirs(inbox, exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    os.replace(path + ".tmp", path)


# ---------------------------------------------------------------- 命令行：单独跑一遍看图（等于 understand.py <日期> --only-step photos，但不重做骨架材料）
def main():
    import argparse
    ap = argparse.ArgumentParser(description="理解骨架：看图（眼镜照片）")
    ap.add_argument("day")
    ap.add_argument("--cutoff", help="HH:MM，只看这个时刻之前的照片")
    ap.add_argument("--force", action="store_true", help="不用缓存")
    ap.add_argument("--out", help="输出目录（默认 理解/<日期>/）")
    ap.add_argument("--no-events", action="store_true", help="不写 inbox 事件")
    a = ap.parse_args()
    cut = 86400
    if a.cutoff:
        h, m = a.cutoff.split(":")[:2]
        cut = int(h) * 3600 + int(m) * 60
    core.need_disk()
    doc, tot = run(a.day, cut, a.out, force=a.force, write_events=not a.no_events)
    for s in doc["scenes"]:
        print(scene_line(s))


if __name__ == "__main__":
    main()
