#!/usr/bin/env python3
"""智能眼镜（AIMB-G2 Pro，青橙无线 QC 协议）蓝牙控制：Mac 端原型。

协议来自厂家 SDK 说明和 DZZ（眼镜配套 App）的日志（逐字节核对过）。这是按这些资料自行对照出来的原型，不是厂家提供或认可的实现，
只在自己的眼镜上试；协议和 SDK 的权利归厂家，使用前请自行确认厂家的条款：
  帧 = BC + 动作(1) + 长度(2,LE) + CRC16-MODBUS(2,LE，只算负载) + 负载；无负载时 CRC 写 FFFF。
  服务 de5bf728-…，写特征 de5bf72a-…，通知特征 de5bf729-…。

用法（在仓库根目录下，需要 bleak）：
  uv run --with bleak python3 scripts/glasses_ble.py scan
  uv run --with bleak python3 scripts/glasses_ble.py probe        # 只读：电量、设备信息、未同步媒体数
  uv run --with bleak python3 scripts/glasses_ble.py time         # 校时（改眼镜时钟）
  uv run --with bleak python3 scripts/glasses_ble.py photo        # 拍一张
  uv run --with bleak python3 scripts/glasses_ble.py shoot --every 60 --count 10   # 间隔拍摄并记电量
所有命令都先在 10 秒内扫描并按名字 AIMB-G2pro 连接；DZZ 连着眼镜时扫不到，要先关掉 DZZ。
"""
import argparse
import asyncio
import datetime as dt
import json
import sys
import time

from bleak import BleakClient, BleakScanner

NAME_PREFIX = "AIMB-G2pro"
SVC = "de5bf728-d711-4e47-af26-65e3012a5dc7"
CH_NOTIFY = "de5bf729-d711-4e47-af26-65e3012a5dc7"
CH_WRITE = "de5bf72a-d711-4e47-af26-65e3012a5dc7"

ACT_SYNC_TIME = 0x40
ACT_CONTROL = 0x41
ACT_BATTERY = 0x42
ACT_DEVINFO = 0x43
ACT_WEAR = 0x46
ACT_WEAR_SUPPORT = 0x47
ACT_REPORT = 0x73


def crc16(b: bytes) -> int:
    c = 0xFFFF
    for x in b:
        c ^= x
        for _ in range(8):
            c = (c >> 1) ^ 0xA001 if c & 1 else c >> 1
    return c


def frame(act: int, payload: bytes = b"") -> bytes:
    if not payload:
        return bytes([0xBC, act, 0, 0, 0xFF, 0xFF])
    return bytes([0xBC, act]) + len(payload).to_bytes(2, "little") + crc16(payload).to_bytes(2, "little") + payload


def bcd(n: int) -> int:
    return ((n // 10) << 4) | (n % 10)


def time_payload(now: dt.datetime | None = None) -> bytes:
    n = now or dt.datetime.now()
    # 年%2000、月、日、时、分、秒（BCD）+ 语言（zh_CN=0），与 SDK 的 SyncTime 一致
    return bytes([bcd(n.year % 2000), bcd(n.month), bcd(n.day), bcd(n.hour), bcd(n.minute), bcd(n.second), 0])


class Frames:
    """把通知字节流切成帧（回包可能被拆成多个蓝牙包）。"""

    def __init__(self):
        self.buf = b""
        self.items = []  # (时间戳, 动作, 负载)
        self.waiters = []

    def feed(self, data: bytes):
        self.buf += bytes(data)
        while True:
            i = self.buf.find(b"\xbc")
            if i < 0:
                self.buf = b""
                return
            self.buf = self.buf[i:]
            if len(self.buf) < 6:
                return
            n = int.from_bytes(self.buf[2:4], "little")
            if len(self.buf) < 6 + n:
                return
            act, payload = self.buf[1], self.buf[6:6 + n]
            self.buf = self.buf[6 + n:]
            self.items.append((time.time(), act, payload))
            for w in list(self.waiters):
                w(act, payload)


class Glasses:
    def __init__(self, scan_seconds=10.0):
        self.scan_seconds = scan_seconds
        self.client = None
        self.frames = Frames()
        self.name = None

    async def connect(self):
        found = None
        t0 = time.time()
        while time.time() - t0 < self.scan_seconds and not found:
            devs = await BleakScanner.discover(timeout=3.0, return_adv=True)
            for d, adv in devs.values():
                nm = d.name or adv.local_name or ""
                if nm.startswith(NAME_PREFIX):
                    found = d
                    self.name = nm
                    break
        if not found:
            raise SystemExit("没扫到眼镜：确认眼镜已开机，并且手机上的 DZZ 已关掉（它连着时眼镜不再广播）")
        self.client = BleakClient(found, timeout=15.0)
        await self.client.connect()
        await self.client.start_notify(CH_NOTIFY, lambda _c, data: self.frames.feed(data))
        return self

    async def close(self):
        if self.client and self.client.is_connected:
            await self.client.disconnect()

    async def ask(self, act: int, payload: bytes = b"", timeout=4.0, match=None):
        """发一帧，等同动作的回包（match(payload) 为真才算）。返回负载或 None。"""
        fut = asyncio.get_running_loop().create_future()

        def w(a, p):
            if a == act and (match is None or match(p)) and not fut.done():
                fut.set_result(p)

        self.frames.waiters.append(w)
        try:
            await self.client.write_gatt_char(CH_WRITE, frame(act, payload), response=False)
            return await asyncio.wait_for(fut, timeout)
        except asyncio.TimeoutError:
            return None
        finally:
            self.frames.waiters.remove(w)

    async def battery(self):
        p = await self.ask(ACT_BATTERY, b"\x00\x00")
        return (p[0], p[1]) if p and len(p) >= 2 else None  # (电量%, 是否充电)

    async def sync_time(self):
        return await self.ask(ACT_SYNC_TIME, time_payload())

    async def photo(self):
        return await self.ask(ACT_CONTROL, b"\x02\x01\x01")

    async def media_count(self):
        p = await self.ask(ACT_CONTROL, b"\x02\x04")
        return p  # 原始负载，格式待核对

    async def device_info(self):
        return await self.ask(ACT_DEVINFO, b"\x00\x00")


def jl(**kw):
    kw["t"] = dt.datetime.now().isoformat(timespec="seconds")
    print(json.dumps(kw, ensure_ascii=False), flush=True)


async def cmd_scan(_a):
    devs = await BleakScanner.discover(timeout=8.0, return_adv=True)
    rows = []
    for d, adv in devs.values():
        nm = d.name or adv.local_name or ""
        rows.append((adv.rssi, nm, str(d.address), sorted(adv.service_uuids)))
    for rssi, nm, addr, uu in sorted(rows, reverse=True):
        if nm or uu:
            print(rssi, nm, addr, uu)
    print("眼镜:", [r for r in rows if r[1].startswith(NAME_PREFIX)] or "没扫到")


async def cmd_probe(_a):
    g = await Glasses().connect()
    try:
        jl(ev="connected", name=g.name)
        await asyncio.sleep(0.5)
        jl(ev="battery", v=await g.battery())
        di = await g.device_info()
        jl(ev="device_info", hex=di.hex() if di else None)
        mc = await g.media_count()
        jl(ev="media_count_raw", hex=mc.hex() if mc else None)
        await asyncio.sleep(1.0)
        jl(ev="frames_seen", n=len(g.frames.items), acts=sorted({hex(a) for _t, a, _p in g.frames.items}))
    finally:
        await g.close()


async def cmd_time(_a):
    g = await Glasses().connect()
    try:
        r = await g.sync_time()
        jl(ev="sync_time", reply=r.hex() if r is not None else None, sent=time_payload().hex())
    finally:
        await g.close()


async def cmd_photo(_a):
    g = await Glasses().connect()
    try:
        r = await g.photo()
        jl(ev="photo", reply=r.hex() if r is not None else None)
        await asyncio.sleep(2.0)
        jl(ev="frames_after", items=[(a, p.hex()) for _t, a, p in g.frames.items][-6:])
        jl(ev="battery", v=await g.battery())
    finally:
        await g.close()


async def cmd_shoot(a):
    g = await Glasses().connect()
    try:
        jl(ev="connected", name=g.name)
        jl(ev="sync_time", reply=(lambda r: r.hex() if r is not None else None)(await g.sync_time()))
        jl(ev="battery0", v=await g.battery())
        for i in range(a.count):
            t0 = time.time()
            r = await g.photo()
            jl(ev="photo", i=i + 1, reply=r.hex() if r is not None else None)
            if i % a.battery_every == 0:
                jl(ev="battery", i=i + 1, v=await g.battery())
            await asyncio.sleep(max(0.0, a.every - (time.time() - t0)))
        jl(ev="battery_end", v=await g.battery())
    finally:
        await g.close()


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for n in ("scan", "probe", "time", "photo"):
        sub.add_parser(n)
    s = sub.add_parser("shoot")
    s.add_argument("--every", type=float, default=60.0)
    s.add_argument("--count", type=int, default=10)
    s.add_argument("--battery-every", type=int, default=5)
    a = ap.parse_args()
    asyncio.run({"scan": cmd_scan, "probe": cmd_probe, "time": cmd_time, "photo": cmd_photo, "shoot": cmd_shoot}[a.cmd](a))


if __name__ == "__main__":
    sys.exit(main())
