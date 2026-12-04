"""Strict SQLite WAL parser: validates WAL header and frame checksums, returns only committed frames."""

from __future__ import annotations

import struct

PAGE_SIZE = 4096
MASK = 0xFFFFFFFF


def checksum(data: bytes, state: tuple[int, int], endian: str) -> tuple[int, int]:
    if len(data) % 8:
        raise ValueError("invalid checksum block length")
    a, b = state
    for x, y in struct.iter_unpack(endian + "II", data):
        a = (a + x + b) & MASK
        b = (b + y + a) & MASK
    return a, b


def committed_frames(data: bytes) -> tuple[list[tuple[int, bytes]], int | None]:
    """Return `(frames, committed_db_pages)` for valid committed frames only."""
    if not data:
        return [], None
    if len(data) < 32:
        raise ValueError("truncated WAL header")
    magic, _, page_size, _, salt1, salt2, stored1, stored2 = struct.unpack(">8I", data[:32])
    if magic not in (0x377F0682, 0x377F0683) or page_size != PAGE_SIZE:
        raise ValueError("unsupported WAL header")
    endian = "<" if magic == 0x377F0682 else ">"
    state = checksum(data[:24], (0, 0), endian)
    if state != (stored1, stored2):
        raise ValueError("invalid WAL header checksum")

    frames: list[tuple[int, bytes]] = []
    committed_count = 0
    committed_size: int | None = None
    offset = 32
    while offset + 24 + PAGE_SIZE <= len(data):
        header = data[offset : offset + 24]
        pg, size, s1, s2, c1, c2 = struct.unpack(">6I", header)
        if pg == 0 or (s1, s2) != (salt1, salt2):
            break
        page = data[offset + 24 : offset + 24 + PAGE_SIZE]
        state = checksum(header[:8], state, endian)
        state = checksum(page, state, endian)
        if state != (c1, c2):
            raise ValueError("invalid WAL frame checksum")
        frames.append((pg, page))
        if size:
            committed_count = len(frames)
            committed_size = size
        offset += 24 + PAGE_SIZE
    return frames[:committed_count], committed_size
