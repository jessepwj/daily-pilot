#!/usr/bin/env python3
"""minimax_tts：MiniMax 合成语音和克隆音色（给 wx_voice.py 用）。自包含，只用标准库。

  python3 scripts/minimax_tts.py say "要说的话" --voice <voice_id> [--paygo] [--out x.mp3]   用预设音色或克隆音色合成
  python3 scripts/minimax_tts.py clone --audio 样本.m4a --voice-id my-voice-1                上传样本并克隆（花钱，见下）
  python3 scripts/minimax_tts.py voices                                                       列出账号下已克隆的音色

密钥（环境变量，或从本文件所在目录往上找到的第一个 .env 里读）：
  MINIMAX_API_KEY          套餐（Token Plan）key：预设音色合成走套餐额度
  MINIMAX_PAYGO_API_KEY    按量付费 key（控制台「账户钱包→获取 API Key」建）：克隆、用克隆音色合成都必须用它（套餐 key 调克隆回 2061、合成回 1008）
  MINIMAX_BASE_URL         默认 https://api.minimax.cn/v1
  MINIMAX_TTS_MODEL        默认 speech-2.8-hd

克隆要点（官方文档 https://platform.minimaxi.com/docs/api-reference/voice-cloning-uploadcloneaudio ）：要先在平台完成实名认证（否则 2038）；
样本 mp3/m4a/wav，10 秒到 5 分钟，≤20MB，只能是本人自己的声音；先 POST /files/upload（purpose=voice_clone）拿 file_id，再 POST /voice_clone
（file_id、voice_id：8–256 位、字母开头）。克隆那次接口内会试听合成一句并按字符计费，音色费在第一次真正合成时才收；音色约 7 天内没合成过会失效。
"""
import argparse, json, os, sys, tempfile, urllib.error, urllib.request, uuid

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_VOICE = "Chinese (Mandarin)_Crisp_Girl"


def load_env():
    """从本文件所在目录往上找第一个 .env，只补环境变量里没有的。"""
    d = HERE
    for _ in range(5):
        p = os.path.join(d, ".env")
        if os.path.isfile(p):
            for line in open(p, encoding="utf-8"):
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
            return
        d = os.path.dirname(d)


def config(paygo=False):
    load_env()
    key = os.environ.get("MINIMAX_PAYGO_API_KEY" if paygo else "MINIMAX_API_KEY", "").strip()
    if not key:
        raise SystemExit(f"缺 {'MINIMAX_PAYGO_API_KEY' if paygo else 'MINIMAX_API_KEY'}（环境变量或 .env）")
    return {"api_key": key, "base_url": os.environ.get("MINIMAX_BASE_URL", "https://api.minimax.cn/v1").rstrip("/"),
            "model": os.environ.get("MINIMAX_TTS_MODEL", "speech-2.8-hd")}


def _call(req, timeout):
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        raise SystemExit(f"HTTP {e.code}: {e.read().decode(errors='replace')[:500]}")


def _post_json(cfg, path, payload, timeout=60):
    req = urllib.request.Request(cfg["base_url"] + path, data=json.dumps(payload).encode(), headers={
        "Content-Type": "application/json", "Authorization": f"Bearer {cfg['api_key']}"}, method="POST")
    return _call(req, timeout)


def _check(d, what):
    br = d.get("base_resp") or {}
    if br.get("status_code") not in (0, None):
        raise SystemExit(f"{what}失败：{br}")


def natural(text):
    """听过 11 种设置后选定的自然说法（样本 i）：calm 情绪、语速 1.2、逗号后停 0.2 秒、句号问号叹号后停 0.3 秒、较长的话开头一个「(emm)」。
    只加标记，不改字；<#秒#> 不随语速缩短，所以停得短；短句（12 字以内）本来就自然，原样返回；不在末尾加停顿，不连着放。"""
    import re
    t = text.strip()
    if len(re.sub(r"\s", "", t)) <= 12:
        return t
    t = re.sub(r"([，,、])(?=[^\s<])", lambda m: m.group(1) + "<#0.2#>", t)
    t = re.sub(r"([。！？!?；;])(?=[^\s<])", lambda m: m.group(1) + "<#0.3#>", t)
    return ("(emm)" if len(t) > 20 else "") + t


NATURAL = {"emotion": "calm", "speed": 1.2}   # 配合 natural() 用


def synth(text, voice, out, paygo=False, model=None, emotion=None, speed=1.0, pitch=0, vol=1.0, normalize=None, modify=None):
    """合成一句话写成 mp3。voice 是预设音色名或克隆的 voice_id；克隆音色必须 paygo=True。
    让声音不机械的旋钮：text 里用 <#0.3#> 手动停顿（秒，两个可发音的字之间，别连着放多个）；speech-2.8 系列支持 (breath)(emm)(chuckle)(sighs) 等语气词；
    emotion（happy/calm/surprised…，2.6 系列还有 fluent 更口语）；speed 0.5–2；normalize='quality' 用大模型处理数字和符号（只限非流式的 2.8/2.6）；
    modify={'pitch':..,'intensity':..,'timbre':..}（-100..100）微调音色。"""
    cfg = config(paygo)
    vs = {"voice_id": voice or DEFAULT_VOICE, "speed": speed, "vol": vol, "pitch": pitch}
    if emotion:
        vs["emotion"] = emotion
    body = {"model": model or cfg["model"], "text": text, "stream": False, "output_format": "hex", "voice_setting": vs,
            "audio_setting": {"sample_rate": 32000, "bitrate": 128000, "format": "mp3", "channel": 1}}
    if normalize:
        body["text_normalization_mode"] = normalize
    if modify:
        body["voice_modify"] = modify
    d = _post_json(cfg, "/t2a_v2", body, 90)
    _check(d, "合成")
    audio = (d.get("data") or {}).get("audio")
    if not audio:
        raise SystemExit(f"合成没有返回音频：{str(d)[:300]}")
    with open(out, "wb") as f:
        f.write(bytes.fromhex(audio))
    return out


def upload(cfg, path):
    b = uuid.uuid4().hex
    body = (f"--{b}\r\nContent-Disposition: form-data; name=\"purpose\"\r\n\r\nvoice_clone\r\n"
            f"--{b}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{os.path.basename(path)}\"\r\nContent-Type: application/octet-stream\r\n\r\n").encode()
    body += open(path, "rb").read() + f"\r\n--{b}--\r\n".encode()
    req = urllib.request.Request(cfg["base_url"] + "/files/upload", data=body, headers={
        "Content-Type": f"multipart/form-data; boundary={b}", "Authorization": f"Bearer {cfg['api_key']}"}, method="POST")
    d = _call(req, 120)
    _check(d, "上传")
    return d["file"]["file_id"]


def clone(path, voice_id, preview_text="你好，这是用我自己的声音合成的一句试听。"):
    cfg = config(paygo=True)
    d = _post_json(cfg, "/voice_clone", {"file_id": upload(cfg, path), "voice_id": voice_id, "text": preview_text, "model": cfg["model"]})
    _check(d, "克隆")
    return d


def main():
    ap = argparse.ArgumentParser()
    sp = ap.add_subparsers(dest="cmd", required=True)
    s = sp.add_parser("say"); s.add_argument("text"); s.add_argument("--voice"); s.add_argument("--out", default=os.path.join(tempfile.gettempdir(), "minimax_say.mp3")); s.add_argument("--paygo", action="store_true"); s.add_argument("--model"); s.add_argument("--emotion"); s.add_argument("--speed", type=float, default=1.0); s.add_argument("--normalize")
    c = sp.add_parser("clone"); c.add_argument("--audio", required=True); c.add_argument("--voice-id", required=True)
    sp.add_parser("voices")
    a = ap.parse_args()
    if a.cmd == "say":
        print(synth(a.text, a.voice, a.out, a.paygo, a.model, a.emotion, a.speed, normalize=a.normalize))
    elif a.cmd == "clone":
        d = clone(a.audio, a.voice_id)
        print(json.dumps({k: v for k, v in d.items() if k != "demo_audio"}, ensure_ascii=False)[:600])
    elif a.cmd == "voices":
        print(json.dumps(_post_json(config(paygo=True), "/get_voice", {"voice_type": "voice_cloning"}), ensure_ascii=False)[:2000])


if __name__ == "__main__":
    main()
