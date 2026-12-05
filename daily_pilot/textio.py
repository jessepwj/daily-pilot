"""Text in and out, whatever the computer's own code page is.

Most people who run this are on a Chinese Windows, where a Python whose output is piped speaks GBK. The reader
on the other end of that pipe is an AI assistant, and assistants read UTF-8: Chinese arrives as garbage, and one
emoji in a WeChat nickname ("A🌸小美") ends the command with UnicodeEncodeError after it has done all its work.
The other direction has the same trap: the day's result is a file some tool wrote, and Windows PowerShell's `>`
writes UTF-16, its `Out-File -Encoding utf8` puts a BOM in front.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

OUTPUT_ENCODING_ENV = "DAILY_PILOT_OUTPUT_ENCODING"


def utf8_stdio() -> None:
    """Print UTF-8 from here on, and never die over a character.

    A few shells still read a command's output in the system code page (Windows PowerShell 5.1 left as it comes,
    a Python script calling us with `text=True`). For them: `DAILY_PILOT_OUTPUT_ENCODING=gbk` names the encoding,
    `=locale` leaves the system's own. Either way a character the encoding lacks is replaced, not fatal.
    """
    wanted = os.environ.get(OUTPUT_ENCODING_ENV, "").strip().lower() or "utf-8"
    for stream in (sys.stdout, sys.stderr):
        try:
            if wanted in ("locale", "system", "ansi"):
                stream.reconfigure(errors="replace")
            else:
                try:
                    stream.reconfigure(encoding=wanted, errors="replace")
                except LookupError:  # a name Python does not know: better readable than faithful to a typo
                    stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass  # replaced by something that is not a text stream (a test harness, an embedding host)


def read_text_any(path: Path) -> str:
    """The text of a file someone handed us: UTF-8 with or without a BOM, UTF-16 or UTF-32, or the GBK an old
    Notepad saves. Never raises over the bytes; a file that is really damaged comes back with marks in it."""
    raw = Path(path).read_bytes()
    if raw[:4] in (b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff"):
        return raw.decode("utf-32", errors="replace")
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16", errors="replace")
    if len(raw) >= 4 and raw[1] == 0 and raw[3] == 0 and raw[0] and raw[2]:
        return raw.decode("utf-16-le", errors="replace")  # no BOM: plain text never has a zero as every other byte
    if len(raw) >= 4 and raw[0] == 0 and raw[2] == 0 and raw[1] and raw[3]:
        return raw.decode("utf-16-be", errors="replace")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        pass
    # Not clean UTF-8. Two candidates: UTF-8 with a little damage (a file cut off in the middle of a character),
    # or GBK. Read as UTF-8, a damaged file has a mark or two; a GBK file has one for nearly every character.
    # (Trying GBK first does not tell them apart: an even run of UTF-8 bytes passes as GBK and comes out as
    # the familiar garbage.)
    text = raw.decode("utf-8-sig", errors="replace")
    if text.count("\ufffd") * 4 <= sum(b >= 0x80 for b in raw):
        return text
    try:
        return raw.decode("gb18030")
    except UnicodeDecodeError:
        return text
