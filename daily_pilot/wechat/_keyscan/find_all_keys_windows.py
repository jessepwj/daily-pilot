"""
从微信进程内存中提取所有数据库的缓存raw key

WCDB为每个DB缓存: x'<64hex_enc_key><32hex_salt>'
salt嵌在hex字符串中，可以直接匹配DB文件的salt
"""
import ctypes
import ctypes.wintypes as wt
import hashlib
import hmac
import json
import os, sys, time, re, struct

import functools
print = functools.partial(print, flush=True)

from key_scan_common import (
    collect_db_files, scan_memory_for_keys, cross_verify_keys, save_results,
    verify_enc_key,
)

kernel32 = ctypes.windll.kernel32
MEM_COMMIT = 0x1000
READABLE = {0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80}

# WeChat 4.1.x stores per-database keys behind a WCDB Config.Cipher object.
# The older x'<key><salt>' scan below remains as a fallback for older builds.
CONFIG_CIPHER_NAME = b"com.Tencent.WCDB.Config.Cipher"
CONFIG_XOR_MASK = bytes.fromhex(
    "d2c7442458020000004889442450488b"
    "450048844c2448488944254048584c24"
)
CONFIG_HEX_RE = re.compile(rb"[xX]'([0-9a-fA-F]{64,192})'")


class MBI(ctypes.Structure):
    _fields_ = [
        ("BaseAddress", ctypes.c_uint64), ("AllocationBase", ctypes.c_uint64),
        ("AllocationProtect", wt.DWORD), ("_pad1", wt.DWORD),
        ("RegionSize", ctypes.c_uint64), ("State", wt.DWORD),
        ("Protect", wt.DWORD), ("Type", wt.DWORD), ("_pad2", wt.DWORD),
    ]


def get_pids():
    """返回待检查进程，按内存降序。

    Config.Cipher 的 key 已验证在 Weixin.exe 主进程中。默认只读主进程，
    减少不必要的跨进程访问；只有 coverage 仍缺 key 且明确设置
    ``WECHAT_SCAN_INCLUDE_HELPER=1`` 时才加入 WeChatAppEx.exe 回退。
    这不是隐身保证，只是最小化扫描范围。
    """
    import subprocess
    process_names = {"Weixin.exe"}
    helper_enabled = os.environ.get("WECHAT_SCAN_INCLUDE_HELPER", "0").lower() in {
        "1", "true", "yes", "on"
    }
    if helper_enabled:
        process_names.add("WeChatAppEx.exe")
    r = subprocess.run(["tasklist", "/FO", "CSV", "/NH"],
                       capture_output=True, text=True, encoding="gbk",
                       errors="replace")
    pids = []
    for line in r.stdout.strip().split('\n'):
        if not line.strip():
            continue
        p = line.strip('"').split('","')
        if len(p) >= 5 and p[0] in process_names:
            pid = int(p[1])
            mem = int(p[4].replace(',', '').replace(' K', '').strip() or '0')
            pids.append((pid, mem, p[0]))
    if not pids:
        raise RuntimeError("Weixin.exe 未运行")
    pids.sort(key=lambda x: x[1], reverse=True)
    for pid, mem, name in pids:
        print(f"[+] 只读检查 {name} PID={pid} ({mem // 1024}MB)")
    return pids


def read_mem(h, addr, sz):
    buf = ctypes.create_string_buffer(sz)
    n = ctypes.c_size_t(0)
    if kernel32.ReadProcessMemory(h, ctypes.c_uint64(addr), buf, sz, ctypes.byref(n)):
        return buf.raw[:n.value]
    return None


def enum_regions(h):
    regs = []
    addr = 0
    mbi = MBI()
    while addr < 0x7FFFFFFFFFFF:
        if kernel32.VirtualQueryEx(h, ctypes.c_uint64(addr), ctypes.byref(mbi), ctypes.sizeof(mbi)) == 0:
            break
        protect = int(mbi.Protect or 0)
        if (mbi.State == MEM_COMMIT and (protect & 0xFF) & 0xE6
                and not (protect & 0x100)
                and 0 < mbi.RegionSize < 500 * 1024 * 1024):
            regs.append((mbi.BaseAddress, mbi.RegionSize))
        nxt = mbi.BaseAddress + mbi.RegionSize
        if nxt <= addr:
            break
        addr = nxt
    return regs


def _find_all(data, needle):
    pos = 0
    while True:
        pos = data.find(needle, pos)
        if pos < 0:
            return
        yield pos
        pos += 1


def scan_config_cipher_process(pid, db_files, salt_to_dbs, key_map,
                               remaining_salts, seen_candidates, print_fn):
    """Scan the current WeChat 4.x Config.Cipher layout for validated keys.

    The new layout is deliberately validated against every DB page-1 HMAC. A
    string hit or a plausible 32-byte value alone is never considered a key.
    Returns counters for the run so the caller can report version/anchor drift.
    """
    h = kernel32.OpenProcess(0x0010 | 0x0400, False, pid)
    if not h:
        return {"open": False, "regions": 0, "name_hits": 0,
                "pair_hits": 0, "config_records": 0, "candidates": 0}
    stats = {"open": True, "regions": 0, "name_hits": 0,
             "pair_hits": 0, "config_records": 0, "candidates": 0}
    try:
        regions = enum_regions(h)
        stats["regions"] = len(regions)

        def read(addr, size):
            return read_mem(h, addr, size)

        # First pass: find the marker string address.
        marker_addresses = []
        for base, size in regions:
            data = read(base, size)
            if not data:
                continue
            marker_addresses.extend(base + off for off in _find_all(data, CONFIG_CIPHER_NAME))
        stats["name_hits"] = len(marker_addresses)
        if not marker_addresses:
            return stats

        # Second pass: find std::string-like [pointer][length] references.
        pairs = {
            struct.pack("<Q", address) + struct.pack("<Q", len(CONFIG_CIPHER_NAME))
            for address in marker_addresses
        }
        pair_addresses = []
        for base, size in regions:
            data = read(base, size)
            if not data:
                continue
            for pair in pairs:
                pair_addresses.extend(base + off for off in _find_all(data, pair))
        stats["pair_hits"] = len(pair_addresses)

        for pair_address in pair_addresses:
            node = read(pair_address - 0x10, 0x50)
            if not node or len(node) < 0x40:
                continue
            try:
                if struct.unpack_from("<Q", node, 0x10)[0] not in marker_addresses:
                    continue
                if struct.unpack_from("<Q", node, 0x18)[0] != len(CONFIG_CIPHER_NAME):
                    continue
                config_ptr = struct.unpack_from("<Q", node, 0x28)[0]
                if not (0x10000 <= config_ptr < 0x800000000000):
                    continue
                obj = read(config_ptr + 0x88, 0x28)
                if not obj or len(obj) < 0x18:
                    continue
                data_ptr = struct.unpack_from("<Q", obj, 0x8)[0]
                data_len = struct.unpack_from("<Q", obj, 0x10)[0]
                if not (0 < data_len <= 1024 and 0x10000 <= data_ptr < 0x800000000000):
                    continue
                blob = read(data_ptr, int(data_len))
                if not blob or len(blob) != data_len:
                    continue
                stats["config_records"] += 1
                decoded = bytes(
                    value ^ CONFIG_XOR_MASK[index % len(CONFIG_XOR_MASK)]
                    for index, value in enumerate(blob)
                )
                for match in CONFIG_HEX_RE.finditer(decoded):
                    run = match.group(1).decode().lower()
                    starts = [0]
                    if len(run) > 96:
                        starts += list(range(0, len(run) - 63, 32))
                        starts.append(len(run) - 64)
                    for start in dict.fromkeys(starts):
                        if start + 64 > len(run):
                            continue
                        candidate = bytes.fromhex(run[start:start + 64])
                        if (candidate in seen_candidates
                                or len(set(candidate)) < 15
                                or candidate in {b"\x00" * 32, b"\xff" * 32}):
                            continue
                        seen_candidates.add(candidate)
                        stats["candidates"] += 1
                        for rel, path, size, salt_hex, page1 in db_files:
                            if salt_hex not in remaining_salts:
                                continue
                            if verify_enc_key(candidate, page1):
                                key_map[salt_hex] = candidate.hex()
                                remaining_salts.discard(salt_hex)
                                print_fn(
                                    "  [CONFIG.CIPHER FOUND] %s (PID=%s)"
                                    % (", ".join(salt_to_dbs[salt_hex]), pid)
                                )
                                break
            except (OSError, struct.error, ValueError):
                continue
        return stats
    finally:
        kernel32.CloseHandle(h)


def main():
    from config import load_config
    _cfg = load_config()
    db_dir = _cfg["db_dir"]
    out_file = _cfg["keys_file"]

    print("=" * 60)
    print("  提取所有微信数据库密钥")
    print("=" * 60)

    # 1. 收集所有DB文件及其salt
    db_files, salt_to_dbs = collect_db_files(db_dir)

    print(f"\n找到 {len(db_files)} 个数据库, {len(salt_to_dbs)} 个不同的salt")
    for salt_hex, dbs in sorted(salt_to_dbs.items(), key=lambda x: len(x[1]), reverse=True):
        print(f"  salt {salt_hex}: {', '.join(dbs)}")

    # 2. 打开所有微信进程
    pids = get_pids()

    hex_re = re.compile(b"x'([0-9a-fA-F]{64,192})'")
    key_map = {}
    remaining_salts = set(salt_to_dbs.keys())
    all_hex_matches = 0
    t0 = time.time()

    # WeChat 4.1.x path: Config.Cipher carries independent keys for the
    # message_N.db shards. Run this before the legacy literal scan so a layout
    # change cannot be mistaken for “no keys”.
    seen_candidates = set()
    print("\n[*] 尝试新版 WCDB Config.Cipher 内存布局")
    for pid, mem_kb, process_name in pids:
        stats = scan_config_cipher_process(
            pid, db_files, salt_to_dbs, key_map, remaining_salts,
            seen_candidates, print,
        )
        if stats["open"]:
            print(
                "  %s PID=%s: marker=%d pair=%d records=%d candidates=%d"
                % (process_name, pid, stats["name_hits"], stats["pair_hits"],
                   stats["config_records"], stats["candidates"])
            )
        if not remaining_salts:
            break

    # Older builds still expose x'<key><salt>' literals. Keep this fallback,
    # but only pay its full scan cost when the new path left salts unresolved.
    if remaining_salts:
        print("\n[*] Config.Cipher 未覆盖全部数据库，回退旧版 hex 扫描")

    for pid, mem_kb, process_name in pids if remaining_salts else []:
        h = kernel32.OpenProcess(0x0010 | 0x0400, False, pid)
        if not h:
            print(f"[WARN] 无法打开进程 PID={pid}，跳过")
            continue

        try:
            regions = enum_regions(h)
            total_bytes = sum(s for _, s in regions)
            total_mb = total_bytes / 1024 / 1024
            print(f"\n[*] 扫描 PID={pid} ({total_mb:.0f}MB, {len(regions)} 区域)")

            scanned_bytes = 0
            for reg_idx, (base, size) in enumerate(regions):
                data = read_mem(h, base, size)
                scanned_bytes += size
                if not data:
                    continue

                all_hex_matches += scan_memory_for_keys(
                    data, hex_re, db_files, salt_to_dbs,
                    key_map, remaining_salts, base, pid, print,
                )

                if (reg_idx + 1) % 200 == 0:
                    elapsed = time.time() - t0
                    progress = scanned_bytes / total_bytes * 100 if total_bytes else 100
                    print(
                        f"  [{progress:.1f}%] {len(key_map)}/{len(salt_to_dbs)} salts matched, "
                        f"{all_hex_matches} hex patterns, {elapsed:.1f}s"
                    )
        finally:
            kernel32.CloseHandle(h)

        if not remaining_salts:
            print(f"\n[+] 所有密钥已找到，跳过剩余进程")
            break

    elapsed = time.time() - t0
    print(f"\n扫描完成: {elapsed:.1f}s, {len(pids)} 个进程, {all_hex_matches} hex模式")

    cross_verify_keys(db_files, salt_to_dbs, key_map, print)
    save_results(db_files, salt_to_dbs, key_map, db_dir, out_file, print)


if __name__ == '__main__':
    try:
        main()
    except RuntimeError as e:
        print(f"\n[ERROR] {e}")
        sys.exit(1)
