"""Reading the apps' own conversation records: one JSON object per line, in files that grow to tens of megabytes."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path


def new_lines(path: Path, offset: int, block: int = 1 << 20) -> Iterator[bytes]:
    """The whole lines after offset, about a block at a time: a record of 30 MB read in one go costs the process 200 MB
    that it never gives back. A last line without its newline counts only when it is complete."""
    rest = b""
    try:
        f = path.open("rb")
    except OSError:
        return
    with f:
        f.seek(offset)
        while raw := f.read(block):
            rest += raw
            cut = rest.rfind(b"\n") + 1
            if cut:
                yield rest[:cut]
                rest = rest[cut:]
    if rest.strip():
        try:
            json.loads(rest)
        except ValueError:
            return
        yield rest
