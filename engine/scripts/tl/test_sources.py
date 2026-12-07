"""test_sources：sources.py 的合并规则自测，全用造出来的假数据（临时目录），不碰硬盘上的真实数据。
  cd scripts && python3.13 tl/test_sources.py
"""
import os as _os
_os.environ["PR__OWNER__NAME"] = "林知"          # 测试用的虚构主人，不依赖这台机器上的配置
import csv
import datetime as dt
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tl import sources as S  # noqa: E402

DAY = "2026-10-15"
D0 = dt.datetime.strptime(DAY, "%Y-%m-%d").timestamp()
LAT, LON = 31.2304, 121.4737            # 约 1 米 = 0.000009 度纬度
FAILED = []


def check(name, ok, info=""):
    print(("通过 " if ok else "失败 ") + name + (f"  {info}" if info else ""))
    if not ok:
        FAILED.append(name)


def write_jsonl(base, sub, rows, day=DAY):
    p = os.path.join(base, "app", sub, f"{day}.jsonl")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        for r in rows:
            f.write((r if isinstance(r, str) else json.dumps(r, ensure_ascii=False)) + "\n")


def write_csv(base, pts, day=DAY):
    p = os.path.join(base, "location", day.replace("-", "") + ".csv")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["time", "lat", "lon", "accuracy", "timestamp_ms"])
        for t, la, lo in pts:
            w.writerow(["x", la, lo, 40, int((D0 + t) * 1000)])


def fix(t, lat=LAT, lon=LON, acc=30, kind="fix"):
    return {"ts": int((D0 + t) * 1000), "source": "loc", "kind": kind, "data": {"lat": lat, "lon": lon, "acc": acc, "provider": "fused"}}


def post(t, pkg, title, text="", **kw):
    r = {"ts": int((D0 + t) * 1000), "ev": "post", "pkg": pkg, "key": f"0|{pkg}|1", "title": title, "text": text, "ongoing": False}
    r.update(kw)
    return r


def main():
    with tempfile.TemporaryDirectory() as base:
        # ---- 定位
        write_csv(base, [(3600, LAT, LON), (3900, LAT, LON), (4200, LAT, LON)])               # 老来源：1:00 1:05 1:10
        write_jsonl(base, "timeline", [fix(3630), fix(3930, lat=LAT + 0.001), fix(4500),         # 1:00:30 与老点重复；1:05:30 离老点 111 米；1:15 新点
                                       fix(5000, acc=5000), fix(5100, kind="passive", acc=300), fix(5200, kind="passive", acc=10),
                                       fix(-5), {"ts": int((D0 + 86400 + 5) * 1000), "source": "loc", "kind": "fix", "data": {"lat": LAT, "lon": LON, "acc": 20}},
                                       {"ts": 1, "source": "loc", "kind": "miss", "data": {}}])
        old = S.load_location(base, DAY, "old")
        app = S.load_location(base, DAY, "app")
        al = S.load_location(base, DAY, "all")
        check("定位：只读老来源 3 点", len(old) == 3)
        check("定位：App 过滤（精度 5000 的 fix、精度 300 的 passive、跨天、miss 都丢）", len(app) == 4 and [p["t"] - D0 for p in app] == [3630, 3930, 4500, 5200], str([p["t"] - D0 for p in app]))
        check("定位：合并后按时间排", [p["t"] for p in al] == sorted(p["t"] for p in al))
        check("定位：同一分钟且 50 米内只留一个，留 App 的", sum(1 for p in al if abs(p["t"] - D0 - 3600) < 90) == 1 and next(p for p in al if abs(p["t"] - D0 - 3600) < 90)["src"] == "app")
        check("定位：同一分钟但相距 111 米不去重", sum(1 for p in al if abs(p["t"] - D0 - 3900) < 90) == 2)
        check("定位：合并总数 = 3 + 4 - 1", len(al) == 6, str(len(al)))
        write_csv(base, [(7200, LAT, LON), (7230, LAT, LON)])                                    # 老来源自己的点之间不去重（和以前读 CSV 一样）
        check("定位：老来源自己 30 秒内的两个点都留", len(S.load_location(base, DAY, "old")) == 2)
        check("定位：location_points 是 (t, lat, lon)", S.location_points(base, DAY, "app")[0][1:] == (LAT, LON))
        with tempfile.TemporaryDirectory() as empty:
            check("定位：两个来源都没有文件也能跑", S.load_location(empty, DAY) == [] and S.location_points(empty, DAY) == [] and S.notif_cover(empty, DAY) == [])
            check("通知：两个来源都没有文件也能跑", S.load_notifications(empty, DAY) == [])
        os.environ[S.MODE_ENV] = "app"
        check("环境变量 PHONE_SOURCES=app 只读 App", len(S.load_location(base, DAY)) == 4)
        os.environ[S.MODE_ENV] = "old"
        check("环境变量 PHONE_SOURCES=old 只读老来源", len(S.load_location(base, DAY)) == 2)
        del os.environ[S.MODE_ENV]

        # ---- 通知
        T = 10 * 3600
        old_rows = [
            {"key": "k1", "pkg": "com.a", "user": "0", "when": int((D0 + T) * 1000), "title": "张三", "text": "吃饭了吗", "flags": [], "channel": "", "imp": 3, "seen": "x"},
            {"key": "k2", "pkg": "com.teslamotors.tesla", "user": "0", "when": int((D0 + T + 100) * 1000), "title": "Model Y", "text": "已连接", "flags": ["FOREGROUND_SERVICE"], "channel": "", "imp": 2, "seen": "x"},
        ]
        os.makedirs(os.path.join(base, "notifications"), exist_ok=True)
        with open(os.path.join(base, "notifications", f"{DAY}.jsonl"), "w", encoding="utf-8") as f:
            for r in old_rows + [old_rows[0]]:                                                  # 重复一行：老逻辑按 (pkg,title,text,when) 去重
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        prev = (D0 - 3600) * 1000
        write_jsonl(base, "notif", [
            post(T + 30, "com.a", "张三", "吃饭了吗"),                                            # 和老的同一条（相差 30 秒）→ 合并
            post(T + 40, "com.a", "张三", "在吗"),                                                # 同标题但正文不同 → 另一条消息，要留
            post(T + 300, "com.a", "张三", "吃饭了吗"),                                           # 5 分钟后同样内容 → 新的一条
            post(T + 50, "com.tencent.mm", "", "", private=True, count=2, key="0|com.tencent.mm|1"),   # 微信只有条数 → 丢
            post(T + 60, "com.tencent.wework", "", "", private=True, count=1),                   # 企业微信同
            post(T + 70, "com.mendhak.gpslogger", "30° 41'", "精确度 30 米", ongoing=True),       # 常驻/系统类 → 丢
            post(T + 80, "app.dailypilot.companion", "运行中", "x", ongoing=True),                   # App 自己 → 丢
            post(T + 90, "com.b", "短信正在运行", "点按", ongoing=True, key="0|com.b|9"),         # 常驻通知一闪而过（10 秒内被撤）→ 丢
            {"ts": int((D0 + T + 100) * 1000), "ev": "remove", "pkg": "com.b", "key": "0|com.b|9", "reason": 8},
            post(T + 200, "com.b", "下载中", "30%", ongoing=True, key="0|com.b|10"),              # 常驻通知，没被撤 → 留
            {"ts": int((D0 + T + 400) * 1000), "ev": "remove", "pkg": "com.a", "key": "0|com.a|1", "title": "张三", "text": "吃饭了吗", "reason": 2},   # 被划掉 → 不当新通知
            post(T + 500, "com.c", "", ""),                                                       # 没标题没正文 → 丢
            post(T + 510, "com.c", "", "", group_summary=True),                                   # 空的组摘要 → 丢
            post(T + 520, "com.c", "长文", "短", big="这是很长很长的正文"),                        # text 取 big 和 text 里长的
            {"ts": int((D0 + T + 600) * 1000), "ev": "active", "pkg": "com.d", "key": "0|com.d|1", "title": "昨天的通知", "text": "还在栏里",
             "ongoing": False, "when": int(prev), "flags": ["AUTO_CANCEL"]},                     # 在栏快照里带着前一天的通知 → 归前一天，不进今天
            {"ts": int((D0 + T + 700) * 1000), "ev": "active", "pkg": "com.teslamotors.tesla", "key": "k2", "title": "Model Y", "text": "已连接",
             "ongoing": True, "when": int((D0 + T + 690) * 1000), "flags": ["ONLY_ALERT_ONCE", "NO_CLEAR", "FOREGROUND_SERVICE"], "channel": "phone_key_service_channel_v2"},   # 在栏快照，新的一条「已连接」
            "这行不是 JSON",
        ])
        rows = S.load_notifications(base, DAY)
        titles = [(r["pkg"], r["title"], r["text"]) for r in rows]
        check("通知：按 when 排序", [r["when"] for r in rows] == sorted(r["when"] for r in rows))
        check("通知：老逻辑的 sig 去重", sum(1 for r in rows if r["title"] == "张三" and r["text"] == "吃饭了吗" and abs(r["when"] - (D0 + T) * 1000) < 1000) == 1)
        check("通知：新旧同 pkg 同标题 2 分钟内正文相同 → 只留老的一条", [r for r in rows if r["pkg"] == "com.a" and r["text"] == "吃饭了吗"][0].get("src") != "app")
        check("通知：同标题但正文不同的另一条消息要留", ("com.a", "张三", "在吗") in titles)
        check("通知：5 分钟后的同内容算新的一条", sum(1 for r in rows if r["pkg"] == "com.a" and r["text"] == "吃饭了吗") == 2)
        check("通知：微信、企业微信（只有条数）丢", not any(r["pkg"].startswith("com.tencent") for r in rows))
        check("通知：GPSLogger 等常驻/系统类和 App 自己丢", not any(r["pkg"] in ("com.mendhak.gpslogger", "app.dailypilot.companion") for r in rows))
        check("通知：常驻通知一闪而过（10 秒内被撤）丢，没被撤的留", ("com.b", "短信正在运行", "点按") not in titles and ("com.b", "下载中", "30%") in titles)
        check("通知：remove 不当新通知", sum(1 for r in rows if r["title"] == "张三") == 3)
        check("通知：没标题没正文、空组摘要丢", not any(r["pkg"] == "com.c" and not (r["title"] or r["text"]) for r in rows))
        check("通知：text 取 bigText（比 text 长时）", ("com.c", "长文", "这是很长很长的正文") in titles)
        check("通知：快照里前一天的通知不进今天", not any(r["pkg"] == "com.d" for r in rows))
        check("通知：Tesla 在栏快照是新的一条已连接（和老的差 10 分钟，不合并）", len(S.tesla_connect_times(rows)) == 2, str(S.tesla_connect_times(rows)))
        check("通知：转成老格式字段", all({"key", "pkg", "user", "when", "title", "text", "flags", "channel", "imp", "seen"} <= set(r) for r in rows))
        check("通知：坏行跳过不报错", True)
        os.environ[S.MODE_ENV] = "app"
        check("通知：PHONE_SOURCES=app 不含老来源的行", not any(r.get("src") != "app" for r in S.load_notifications(base, DAY)))
        os.environ[S.MODE_ENV] = "old"
        check("通知：PHONE_SOURCES=old 只有老来源的行", len(S.load_notifications(base, DAY)) == 2)
        del os.environ[S.MODE_ENV]

        # ---- 监听覆盖
        h = 3600
        write_jsonl(base, "timeline", [
            {"ts": int((D0 + 8 * h) * 1000), "source": "notif", "kind": "listener", "data": {"state": "connected"}},
            {"ts": int((D0 + 8 * h + 600) * 1000), "source": "glasses", "kind": "x", "data": {}},
            {"ts": int((D0 + 9 * h) * 1000), "source": "glasses", "kind": "x", "data": {}},
            {"ts": int((D0 + 9 * h + 1800) * 1000), "source": "notif", "kind": "listener", "data": {"state": "disconnected"}},
            {"ts": int((D0 + 14 * h) * 1000), "source": "notif", "kind": "listener", "data": {"state": "connected"}},
            {"ts": int((D0 + 14 * h + 300) * 1000), "source": "glasses", "kind": "x", "data": {}},
            {"ts": int((D0 + 17 * h) * 1000), "source": "glasses", "kind": "x", "data": {}},        # 14:05 到 17:00 隔了快 3 小时：中间不算在工作
            {"ts": int((D0 + 17 * h + 300) * 1000), "source": "glasses", "kind": "x", "data": {}},
        ])
        write_jsonl(base, "notif", [])
        cov = [[round(a - D0), round(b - D0)] for a, b in S.notif_cover(base, DAY)]
        check("监听覆盖：连上到断开算一段；断开后到再连上不算", cov[0] == [8 * h, 9 * h + 1800], str(cov))
        check("监听覆盖：相邻两行隔超过 90 分钟，中间断开", len(cov) == 3 and cov[1] == [14 * h, 14 * h + 360] and cov[2][0] == 17 * h, str(cov))
        check("监听覆盖：没断开的算到当天最后一行之后一分钟", cov[2][1] == 17 * h + 300 + 60, str(cov))
        # 前一天末了是连着的：这天从 0 点算起（第一行在 0:30 之内）
        prev_day = (dt.date.fromisoformat(DAY) - dt.timedelta(days=1)).isoformat()
        write_jsonl(base, "timeline", [{"ts": int((D0 - 600) * 1000), "source": "notif", "kind": "listener", "data": {"state": "connected"}}], prev_day)
        write_jsonl(base, "timeline", [{"ts": int((D0 + 600) * 1000), "source": "glasses", "kind": "x", "data": {}}, {"ts": int((D0 + 1200) * 1000), "source": "glasses", "kind": "x", "data": {}}])
        cov = [[round(a - D0), round(b - D0)] for a, b in S.notif_cover(base, DAY)]
        check("监听覆盖：前一天末了连着、这天没有 listener 事件 → 从 0 点算起", cov == [[0, 1260]], str(cov))
    print(f"\n{len(FAILED)} 项失败" if FAILED else "\n全部通过")
    return len(FAILED)


if __name__ == "__main__":
    sys.exit(1 if main() else 0)
