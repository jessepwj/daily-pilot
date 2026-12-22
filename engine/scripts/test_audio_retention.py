"""Exercise full-tier cleanup using only synthetic, temporary data."""
import datetime as dt
import json
import os
from pathlib import Path
import shutil
import tempfile
import time
from unittest.mock import patch
import wave


def main():
    with tempfile.TemporaryDirectory() as work:
        base = Path(work)
        conf = base / "conf.json"
        conf.write_text("{}", encoding="utf-8")
        os.environ.update(PR_CONFIG=str(conf), PR_LEGACY="0", DAILY_PILOT_HOME=str(base / "pilot"))
        import daily_publish as publish
        import audio_retention as audio
        publish.KEEP_DAYS = 15
        raw = base / "audio" / "apprec"
        raw.mkdir(parents=True)
        old = time.time() - 30 * 86400
        state = {}
        for name in ("silent", "quiet", "done", "partial", "broken", "fresh", "unrelated", "blocked", "unclear"):
            path = raw / (name + ".wav")
            with wave.open(str(path), "wb") as stream:
                stream.setnchannels(2)
                stream.setsampwidth(2)
                stream.setframerate(16000)
                signal = b"\0\0\1\0" if name in ("quiet", "done", "unrelated", "blocked", "unclear") else bytes(4)
                stream.writeframes(bytes(16000 * 4 - 4) + signal)
            if name != "fresh":
                os.utime(path, (old, old))
            state["apprec/" + path.name] = {"start": old, "done_sec": 1, "finished": name != "partial"}
        state["apprec/broken.wav"]["error"] = "bad audio"
        state["apprec/blocked.wav"]["blocked"] = [{"chunk": "sample"}]
        state["apprec/unclear.wav"]["no_voice"] = [{"chunk": "sample"}]
        state_file = raw.parent / ".proc_state.json"
        state_file.write_text(json.dumps(state), encoding="utf-8")
        transcript = base / "transcripts" / (dt.date.fromtimestamp(old).isoformat() + ".jsonl")
        transcript.parent.mkdir()
        transcript.write_text("".join(json.dumps({
            "src": "other" if name == "unrelated" else "apprec", "file": name + ".wav",
            "text": "" if name in ("silent", "quiet") else "test"
        }) + "\n" for name in ("silent", "quiet", "done", "unrelated", "blocked", "unclear")), encoding="utf-8")
        with patch.object(audio, "is_digital_silence", return_value=False):
            assert "原始录音 1 个" in publish.cleanup(str(base), dry=True)
        assert len(list(raw.iterdir())) == 9
        # Exercise the actual decoder when available, independent of local PR configuration.
        tools = {tool: shutil.which(tool) for tool in ("ffmpeg", "ffprobe")}
        if all(tools.values()):
            with patch.object(audio.prconfig, "tool", side_effect=tools.get):
                assert "原始录音 2 个" in publish.cleanup(str(base), dry=True)
                assert len(list(raw.iterdir())) == 9
                assert "原始录音 2 个" in publish.cleanup(str(base))
        else:
            with patch.object(audio, "is_digital_silence", side_effect=lambda path, **kw: path.stem == "silent"):
                assert "原始录音 2 个" in publish.cleanup(str(base))
        assert {p.stem for p in raw.iterdir()} == {"quiet", "partial", "broken", "fresh", "unrelated", "blocked", "unclear"}
        saved = json.loads(state_file.read_text(encoding="utf-8"))
        assert {k for k, st in saved.items() if st.get("raw_deleted")} == {"apprec/silent.wav", "apprec/done.wav"}
        assert transcript.exists()


if __name__ == "__main__":
    main()
