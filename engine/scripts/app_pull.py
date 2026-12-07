#!/usr/bin/env python3
"""app_pull：把手机上 GlassCam 自己记的 jsonl（时间轴、通知、事件、拍摄清单）拉到电脑的数据盘，校验后写「确认文件」，手机上的清理模块据此删掉已到电脑的。

  PHONE_ID=main python3 scripts/app_pull.py            拉取并写确认
  PHONE_ID=main python3 scripts/app_pull.py --dry-run  只看会拉什么、会确认什么，不写硬盘、不写手机
  PHONE_ID=main python3 scripts/app_pull.py --force     不管手机在不在 Wi-Fi，全拉
  python3 scripts/app_pull.py --selftest               用本地假手机目录跑自测，不碰真手机

手机上（App 源码在 App 源码目录，配置 phone.app_source_dir）：files/{timeline,notif,events,shots,power}/YYYYMMDD.jsonl。存到
  <手机数据根>/app/<子目录>/YYYY-MM-DD.jsonl        数据根 = PC.phone_base(设备)，即 <数据根>/个人记录/手机/<设备清单里的 label>
  <手机数据根>/app/.pull-state.json                  已核对的手机文件（大小、sha256），避免重复拉

确认协议（手机 Cleanup 模块读 files/confirmed/*.txt）：每行「相对路径<TAB>大小<TAB>sha256」，路径带子目录如 timeline/20261014.jsonl。
  - 只确认昨天及以前的文件，且手机上最后修改已超过 2 分钟；今天的文件每次覆盖拉，永远不确认。
  - 确认的前提：拉下来的副本大小、sha256 都和手机上一致，并且已落到硬盘。
  - 每次运行把「当前能确认的全部」整份写成 confirmed/app_pull.txt（先写 .tmp 再 mv），所以手机清理掉的行下次不会丢状态。
    只写自己这份：confirmed/files.txt 归 `app.py confirm`（录音、照片的确认往里追加），手机读 confirmed/ 下全部 *.txt。
    2026-10-21 以前这里整份覆盖 files.txt，每小时把录音的确认行冲掉，App 录音攒了 5 天、241 个没确认。
  - 本脚本不删手机上任何文件，手机上被写的只有 confirmed/app_pull.txt 和 mac_seen.json。
  - 每次运行结束（无论拉到几个文件，--dry-run 除外）往手机写 files/mac_seen.json：{"pull_ms":这次运行时刻,"confirm_ms":最近一次写确认的时刻,
    "files":本次拉到的文件数,"ok":没有校验失败}（先 push 成 .tmp 再 mv），手机上 Report.sync 读它显示「电脑上次来拉」。

硬盘上已有同名文件时不会被缩短：手机文件是硬盘文件的延长 → 替换；硬盘文件已包含手机文件 → 保留；两边各有不同的行
（比如清理后手机上又补写了一条迟到的事件）→ 按行合并，不丢任何一行。
"""
import argparse
import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import phone_conf as PC  # noqa: E402
import prconfig  # noqa: E402

ADB = prconfig.tool("adb")
PKG = PC.app_package()
PD = PC.app_files_dir()
SUBS = ("timeline", "notif", "events", "shots", "power")
NAME = re.compile(r"^(\d{4})(\d{2})(\d{2})\.jsonl$")
SETTLE_SEC = 120            # 手机上最后修改不足这么久的不确认（可能还在写）
MOBILE_LIMIT = float("inf")   # 手机在移动数据上且待拉超过这个字节数就先不拉。不设上限（一天约 200MB 不用省），要限流再改这个数
CONF_NAME = "app_pull.txt"   # 本脚本自己的确认文件（不碰 files.txt，那份归 app.py confirm 追加）
LOCK = os.path.join(os.path.dirname(HERE), "scratch", "app", "app_pull.lock")


def log(msg):
    print(f"{dt.datetime.now():%H:%M:%S} {msg}", flush=True)


def sha_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------- 手机访问（可替换：自测用 FakePhone）----------

class AdbPhone:
    """真手机：只读命令加 pull；唯一的写是 write_confirm（confirmed/app_pull.txt）和 write_seen。"""

    def __init__(self, dev=None):
        if dev is None:
            from phonelab import DEV  # noqa: E402  按 PHONE_ID 选设备（USB 优先，否则 Tailscale 地址）
            dev = DEV
        self.dev = dev

    def sh(self, cmd, timeout=120):
        r = subprocess.run([ADB, "-s", self.dev, "shell", cmd], capture_output=True, timeout=timeout)
        if r.returncode != 0:
            raise RuntimeError(f"adb shell {cmd!r} 失败：{r.stderr.decode(errors='replace')[:200]}")
        return r.stdout.decode("utf-8", errors="replace")

    def list_files(self):
        """返回 (手机当前秒级时间, [(相对路径, 大小, 修改时间秒, sha256)])。只读。"""
        cmd = (f"cd {PD} 2>/dev/null || exit 0; echo NOW $(date +%s); "
               f"for d in {' '.join(SUBS)}; do for f in $d/*.jsonl; do "
               f"[ -f \"$f\" ] && echo \"F $(stat -c '%s %Y' \"$f\") $(sha256sum \"$f\" | cut -d' ' -f1) $f\"; done; done; true")
        out = self.sh(cmd, timeout=300)
        now = int(time.time())
        rows = []
        for line in out.splitlines():
            if line.startswith("NOW "):
                try:
                    now = int(line[4:].strip())
                except ValueError:
                    pass
            elif line.startswith("F "):
                p = line[2:].split(" ", 3)
                if len(p) == 4 and p[0].isdigit() and p[1].isdigit() and re.fullmatch(r"[0-9a-f]{64}", p[2]):
                    rows.append((p[3].strip(), int(p[0]), int(p[1]), p[2]))
        return now, rows

    def pull(self, rel, local):
        r = subprocess.run([ADB, "-s", self.dev, "pull", f"{PD}/{rel}", local], capture_output=True, timeout=300)
        return r.returncode == 0 and os.path.exists(local)

    def on_wifi(self):
        out = self.sh("ip -o route get 223.5.5.5 2>/dev/null; true")
        m = re.search(r"\bdev (\w+)", out)
        return bool(m and m.group(1).startswith("wlan"))

    def write_confirm(self, text, tmp_local):
        """整份确认写到手机：先 push 成 .tmp 再 mv 覆盖，手机端读到的永远是完整文件。"""
        with open(tmp_local, "w", encoding="utf-8") as f:
            f.write(text)
        try:
            self.sh(f"mkdir -p {PD}/confirmed")
            r = subprocess.run([ADB, "-s", self.dev, "push", tmp_local, f"{PD}/confirmed/{CONF_NAME}.tmp"], capture_output=True, timeout=120)
            if r.returncode != 0:
                raise RuntimeError(f"adb push 确认文件失败：{r.stderr.decode(errors='replace')[:200]}")
            self.sh(f"mv -f {PD}/confirmed/{CONF_NAME}.tmp {PD}/confirmed/{CONF_NAME}")
        finally:
            if os.path.exists(tmp_local):
                os.remove(tmp_local)


    def write_seen(self, text, tmp_local):
        """告诉手机「电脑来过了」：files/mac_seen.json，先 push 成 .tmp 再 mv 覆盖。"""
        with open(tmp_local, "w", encoding="utf-8") as f:
            f.write(text)
        try:
            r = subprocess.run([ADB, "-s", self.dev, "push", tmp_local, f"{PD}/mac_seen.json.tmp"], capture_output=True, timeout=60)
            if r.returncode != 0:
                raise RuntimeError(f"adb push mac_seen 失败：{r.stderr.decode(errors='replace')[:200]}")
            self.sh(f"mv -f {PD}/mac_seen.json.tmp {PD}/mac_seen.json")
        finally:
            if os.path.exists(tmp_local):
                os.remove(tmp_local)


class BridgePhone:
    """免 ADB 无线桥接备用通道（PcBridge 18765 端口）：ADB 不在线时自动接手。"""

    def __init__(self):
        import phone_bridge
        ep = phone_bridge.resolve()
        if not ep.get("ok"):
            raise RuntimeError(ep.get("error", "PcBridge 不可达"))
        self.pb = phone_bridge
        self.ep = ep

    def list_files(self):
        now = int((self.ep.get("ping") or {}).get("now_sec") or time.time())
        rows = []
        for sub in SUBS:
            try:
                res = self.pb.list_files(sub, need_sha=True, timeout=120.0)
            except RuntimeError:
                continue
            now = int(res.get("now_sec") or now)
            for it in res.get("entries") or []:
                rel = str(it.get("path") or "")
                name = os.path.basename(rel)
                if not NAME.match(name):
                    continue
                sha = str(it.get("sha256") or "")
                if re.fullmatch(r"[0-9a-f]{64}", sha):
                    rows.append((rel, int(it.get("size") or 0), int(it.get("mtime") or 0), sha))
        return now, rows

    def pull(self, rel, local):
        ok, _ = self.pb.pull_file(rel, local, timeout=300.0)
        return ok and os.path.exists(local)

    def on_wifi(self):
        ping = self.ep.get("ping") or {}
        if "wifi_on" in ping:
            return bool(ping["wifi_on"])
        return True

    def write_confirm(self, text, tmp_local):
        self.pb.write_meta(f"confirmed/{CONF_NAME}", text, timeout=30.0)

    def write_seen(self, text, tmp_local):
        self.pb.write_meta("mac_seen.json", text, timeout=20.0)


# ---------- 本地落盘 ----------

def iso_name(name):
    m = NAME.match(name)
    return f"{m.group(1)}-{m.group(2)}-{m.group(3)}.jsonl"


def read_bytes(path):
    with open(path, "rb") as f:
        return f.read()


def write_atomic(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + f".{os.getpid()}.tmp"
    try:
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def merge_into(tmp, dest):
    """把拉下来的手机文件 tmp 并入硬盘文件 dest（绝不让 dest 变短）。返回 new/same/extend/keep/merge。"""
    if not os.path.exists(dest):
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        os.replace(tmp, dest)
        return "new"
    lb, pb = read_bytes(dest), read_bytes(tmp)
    if lb == pb:
        os.remove(tmp)
        return "same"
    if pb.startswith(lb):          # 手机文件是硬盘文件的延长（今天的文件一直在追加）
        os.replace(tmp, dest)
        return "extend"
    if lb.startswith(pb):          # 硬盘上已经包含手机这份
        os.remove(tmp)
        return "keep"
    seen = set(l for l in lb.split(b"\n") if l)
    extra = [l for l in pb.split(b"\n") if l and l not in seen]
    merged = lb if lb.endswith(b"\n") or not lb else lb + b"\n"
    merged += b"".join(l + b"\n" for l in extra)
    write_atomic(dest, merged)
    os.remove(tmp)
    return "merge"


def load_state(path):
    try:
        with open(path, encoding="utf-8") as f:
            s = json.load(f)
        return s if isinstance(s, dict) else {}
    except (OSError, ValueError):
        return {}


# ---------- 主流程 ----------

def run_pull(phone, base, dry=False, force=False, mobile_limit=None, say=log):
    """一次拉取。返回 dict 统计。phone 要有 list_files / pull / on_wifi / write_confirm。"""
    mobile_limit = MOBILE_LIMIT if mobile_limit is None else mobile_limit
    app_dir = os.path.join(base, "app")
    tmpdir = os.path.join(app_dir, ".tmp")
    state_path = os.path.join(app_dir, ".pull-state.json")
    state = load_state(state_path)
    files_state = state.get("files", {})
    stat = {"listed": 0, "pulled": 0, "same": 0, "bad": 0, "skipped_mobile": 0, "confirmed": 0, "merged": 0}

    phone_now, rows = phone.list_files()
    today = dt.datetime.fromtimestamp(phone_now).strftime("%Y%m%d")
    items = []
    for rel, size, mtime, sha in sorted(rows):
        sub, _, name = rel.partition("/")
        if sub not in SUBS or not NAME.match(name):
            continue
        dest = os.path.join(app_dir, sub, iso_name(name))
        is_today = name[:8] >= today
        covered = False
        if os.path.exists(dest):
            st = files_state.get(rel)
            if st and st.get("size") == size and st.get("sha") == sha:
                covered = True
            elif os.path.getsize(dest) == size and sha_file(dest) == sha:
                covered = True
        items.append({"rel": rel, "size": size, "mtime": mtime, "sha": sha, "dest": dest, "today": is_today, "covered": covered})
    stat["listed"] = len(items)

    todo = [i for i in items if not i["covered"]]
    pending = sum(i["size"] for i in todo)
    say(f"手机上 {len(items)} 个文件，待拉 {len(todo)} 个 {pending / 1e6:.2f}MB")
    skip_pull = False
    if todo and not force and not dry and pending > mobile_limit and not phone.on_wifi():
        say(f"手机在移动数据上且待拉超过 {mobile_limit / 1e6:.0f}MB，等 Wi-Fi 再拉（--force 可强拉）")
        skip_pull = True
        stat["skipped_mobile"] = len(todo)

    if not dry and not skip_pull and todo:
        os.makedirs(tmpdir, exist_ok=True)
        for fn in os.listdir(tmpdir):      # 上次异常退出留下的半截文件
            if fn.endswith(".part"):
                try:
                    os.remove(os.path.join(tmpdir, fn))
                except OSError:
                    pass
    for i in todo:
        rel = i["rel"]
        if dry:
            say(f"[dry] 会拉 {rel} ({i['size']}B) → {i['dest']}")
            continue
        if skip_pull:
            continue
        tmp = os.path.join(tmpdir, rel.replace("/", "__") + f".{os.getpid()}.part")
        try:
            ok = phone.pull(rel, tmp)
            if not ok or os.path.getsize(tmp) != i["size"] or sha_file(tmp) != i["sha"]:
                say(f"校验失败（拉取中途手机上的文件变了，或传输不全），这次不确认：{rel}")
                stat["bad"] += 1
                continue
            mode = merge_into(tmp, i["dest"])
            files_state[rel] = {"size": i["size"], "sha": i["sha"], "pulled": int(time.time())}
            i["covered"] = True
            stat["pulled"] += 1
            if mode == "merge":
                stat["merged"] += 1
                say(f"{rel}：硬盘和手机各有不同的行，已按行合并（没丢任何一行）")
            elif mode == "keep":
                say(f"{rel}：硬盘上的已包含手机这份，保留硬盘的")
        except Exception as e:  # noqa: BLE001
            say(f"拉 {rel} 出错：{e}")
            stat["bad"] += 1
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)
    stat["same"] = sum(1 for i in items if i["covered"]) - stat["pulled"]

    # 确认：昨天及以前、手机上已停写、并且硬盘上有了这份内容
    lines = []
    for i in items:
        if i["today"] or phone_now - i["mtime"] < SETTLE_SEC:
            continue
        if i["covered"] or dry:     # 试运行假设拉取都会成功
            lines.append(f"{i['rel']}\t{i['size']}\t{i['sha']}")
            if dry:
                say(f"[dry] {'' if i['covered'] else '拉完后'}会确认 {i['rel']}")
    stat["confirmed"] = len(lines)
    text = "".join(l + "\n" for l in lines)
    if dry:
        say(f"[dry] 会写 confirmed/{CONF_NAME}：{len(lines)} 行")
    else:
        os.makedirs(app_dir, exist_ok=True)
        if lines or state.get("confirm_nonempty"):
            try:
                phone.write_confirm(text, os.path.join(tmpdir if os.path.isdir(tmpdir) else app_dir, "files.txt.confirm"))
                state["confirm_nonempty"] = bool(lines)
                state["confirm_ms"] = int(time.time() * 1000)
                say(f"已写确认 {len(lines)} 行")
            except Exception as e:  # noqa: BLE001
                say(f"写确认文件失败（下次再试）：{e}")
        live = {i["rel"] for i in items}
        keep_after = time.time() - 60 * 86400
        state["files"] = {k: v for k, v in files_state.items() if k in live or v.get("pulled", 0) > keep_after}
        state["updated"] = int(time.time())
        write_atomic(state_path, json.dumps(state, ensure_ascii=False, indent=1).encode("utf-8"))
        write_seen(phone, stat, state, tmpdir if os.path.isdir(tmpdir) else app_dir, say)
    say(f"拉到 {stat['pulled']}，已在硬盘 {stat['same']}，校验失败 {stat['bad']}，确认 {stat['confirmed']}")
    return stat


def write_seen(phone, stat, state, tmp_dir, say):
    """每次运行结束（不管拉到几个文件）告诉手机电脑来过了。失败只记一句，不影响拉取结果。"""
    if not hasattr(phone, "write_seen"):
        return
    obj = {"pull_ms": int(time.time() * 1000), "confirm_ms": int(state.get("confirm_ms", 0)), "files": stat["pulled"],
           "ok": stat["bad"] == 0, "bad": stat["bad"], "skipped_mobile": stat["skipped_mobile"]}
    try:
        phone.write_seen(json.dumps(obj, ensure_ascii=False), os.path.join(tmp_dir, "mac_seen.json.local"))
    except Exception as e:  # noqa: BLE001
        say(f"写 mac_seen.json 失败（不影响拉取）：{e}")


def main(argv=None):
    ap = argparse.ArgumentParser(description="把手机上 GlassCam 的 jsonl 拉到数据盘并写确认文件")
    ap.add_argument("--dry-run", action="store_true", help="只打印，不写硬盘、不写手机")
    ap.add_argument("--force", action="store_true", help="手机在移动数据上也拉")
    ap.add_argument("--selftest", action="store_true", help="用假手机目录自测")
    a = ap.parse_args(argv)
    if a.selftest:
        return selftest()
    C = PC.need_phone("app_pull")
    PC.need_disk()
    base = PC.phone_base(C)
    lock = None
    if not a.dry_run:
        lock = PC.try_lock(LOCK)
        if lock is None:
            log("另一个 app_pull 正在跑，退出")
            return 0
    try:
        try:
            phone = AdbPhone()
            run_pull(phone, base, dry=a.dry_run, force=a.force)
        except (RuntimeError, subprocess.TimeoutExpired, OSError) as e:
            import phone_bridge
            if not phone_bridge.has_token():
                log(f"连不上手机或读取失败：{e}")
                return 3
            log(f"ADB 不可用（{e}），尝试切到 PcBridge 无线桥接…")
            try:
                phone = BridgePhone()
                run_pull(phone, base, dry=a.dry_run, force=a.force)
            except Exception as be:
                log(f"PcBridge 也连不上或读取失败：{be}")
                return 3
    finally:
        if lock:
            lock.close()
    return 0


# ---------- 自测 ----------

class FakePhone:
    """用本地目录模拟手机 files/：不提供任何删除接口。"""

    def __init__(self, root, now):
        self.root, self.now, self.wifi = root, now, True
        self.pulls = []
        self.corrupt = set()
        self.confirm_writes = 0
        self.seen_writes = 0

    def put(self, rel, data, mtime=None):
        p = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data)
        os.utime(p, (mtime or self.now - 86400, mtime or self.now - 86400))

    def list_files(self):
        rows = []
        for sub in SUBS:
            d = os.path.join(self.root, sub)
            if os.path.isdir(d):
                for n in sorted(os.listdir(d)):
                    p = os.path.join(d, n)
                    if os.path.isfile(p) and n.endswith(".jsonl"):
                        rows.append((f"{sub}/{n}", os.path.getsize(p), int(os.path.getmtime(p)), sha_file(p)))
        return self.now, rows

    def pull(self, rel, local):
        self.pulls.append(rel)
        data = read_bytes(os.path.join(self.root, rel))
        if rel in self.corrupt:
            data = data[:-1]
        with open(local, "wb") as f:
            f.write(data)
        return True

    def on_wifi(self):
        return self.wifi

    def write_confirm(self, text, tmp_local):
        self.confirm_writes += 1
        write_atomic(os.path.join(self.root, "confirmed", CONF_NAME), text.encode("utf-8"))

    def write_seen(self, text, tmp_local):
        self.seen_writes += 1
        write_atomic(os.path.join(self.root, "mac_seen.json"), text.encode("utf-8"))

    def snapshot(self):
        snap = {}
        for dp, _, fns in os.walk(self.root):
            for fn in fns:
                p = os.path.join(dp, fn)
                snap[os.path.relpath(p, self.root)] = sha_file(p)
        return snap


def selftest():
    import tempfile
    fails = []

    def check(ok, msg):
        print(("  ok: " if ok else "  FAIL: ") + msg)
        if not ok:
            fails.append(msg)

    def tree(base):
        out = {}
        for dp, _, fns in os.walk(base):
            for fn in fns:
                p = os.path.join(dp, fn)
                out[os.path.relpath(p, base)] = sha_file(p)
        return out

    quiet = lambda m: None  # noqa: E731
    now = int(dt.datetime(2026, 10, 15, 12, 0).timestamp())
    with tempfile.TemporaryDirectory() as t:
        pr, mac = os.path.join(t, "phone"), os.path.join(t, "mac")
        os.makedirs(pr)
        os.makedirs(mac)
        ph = FakePhone(pr, now)
        y = now - 86400
        ph.put("timeline/20261014.jsonl", b'{"ts":1}\n{"ts":2}\n', y)
        ph.put("notif/20261014.jsonl", b'{"n":1}\n', y)
        ph.put("events/20261013.jsonl", b'{"e":1}\n', y - 86400)
        ph.put("shots/20261014.jsonl", b'{"s":1}\n', y)
        ph.put("timeline/20261015.jsonl", b'{"ts":3}\n', now - 30)      # 今天
        ph.put("timeline/20261014.jsonl.part", b"x", y)                   # 不是 jsonl
        ph.put("timeline/readme.jsonl", b"x", y)                          # 名字不对
        ph.put("timeline/20261015x.jsonl", b"x", y)
        ph.put("config.json", b"{}", y)
        rec_conf = b"rec/20261014/rec_20261014_090000.m4a\t123\t" + b"a" * 64 + b"\n"
        ph.put("confirmed/files.txt", rec_conf, y)                         # app.py confirm 追加的录音确认，本脚本不能动
        before_phone = ph.snapshot()

        print("== 1. dry-run 不写任何东西")
        before_mac = tree(mac)
        st = run_pull(ph, mac, dry=True, say=quiet)
        check(tree(mac) == before_mac and ph.snapshot() == before_phone and not ph.pulls, "硬盘、手机、pull 都没动")
        check(not os.path.exists(os.path.join(mac, "app")), "连 app 目录都没建")
        check(ph.seen_writes == 0 and not os.path.exists(os.path.join(pr, "mac_seen.json")), "dry-run 不写 mac_seen.json")

        print("== 2. 首次拉取")
        st = run_pull(ph, mac, say=quiet)
        app = os.path.join(mac, "app")
        check(read_bytes(os.path.join(app, "timeline", "2026-10-14.jsonl")) == b'{"ts":1}\n{"ts":2}\n', "timeline 昨天文件拉到，文件名为 ISO 日期")
        check(os.path.exists(os.path.join(app, "notif", "2026-10-14.jsonl")) and os.path.exists(os.path.join(app, "events", "2026-10-13.jsonl"))
              and os.path.exists(os.path.join(app, "shots", "2026-10-14.jsonl")), "四个子目录都拉到")
        check(os.path.exists(os.path.join(app, "timeline", "2026-10-15.jsonl")), "今天的文件也拉了")
        conf = read_bytes(os.path.join(pr, "confirmed", CONF_NAME)).decode()
        cl = conf.strip().splitlines()
        check(len(cl) == 4 and all(len(l.split("\t")) == 3 for l in cl), "确认 4 行（昨天及以前的），格式 路径\\t大小\\tsha256")
        check("timeline/20261015.jsonl" not in conf, "今天的不确认")
        check(read_bytes(os.path.join(pr, "confirmed", "files.txt")) == rec_conf, "files.txt（录音的确认）原样不动")
        check("readme" not in conf and ".part" not in conf and "20261015x" not in conf, "名字不合规的忽略")
        l0 = [l for l in cl if l.startswith("timeline/20261014.jsonl")][0].split("\t")
        check(int(l0[1]) == 18 and l0[2] == hashlib.sha256(b'{"ts":1}\n{"ts":2}\n').hexdigest(), "大小和 sha256 对得上")
        check(not os.path.exists(os.path.join(app, ".tmp")) or not os.listdir(os.path.join(app, ".tmp")), "tmp 里没留半截文件")
        after = ph.snapshot()
        check({k: v for k, v in after.items() if k != f"confirmed/{CONF_NAME}" and k != "mac_seen.json"} == before_phone, f"手机上除 confirmed/{CONF_NAME} 和 mac_seen.json 外一个字节都没变（没删没改）")
        seen = json.loads(read_bytes(os.path.join(pr, "mac_seen.json")).decode())
        check(set(seen) >= {"pull_ms", "confirm_ms", "files", "ok"} and seen["ok"] is True and seen["files"] == 5 and seen["confirm_ms"] > 0
              and abs(seen["pull_ms"] - time.time() * 1000) < 60_000, f"mac_seen.json 写好了：{seen}")

        print("== 3. 幂等：再跑一次不重复拉")
        ph.pulls.clear()
        st = run_pull(ph, mac, say=quiet)
        check(ph.pulls == [], "没有任何重复 pull（今天的文件没变也不拉）")
        check(read_bytes(os.path.join(pr, "confirmed", CONF_NAME)).decode() == conf, "确认文件内容不变")
        seen2 = json.loads(read_bytes(os.path.join(pr, "mac_seen.json")).decode())
        check(seen2["files"] == 0 and seen2["ok"] is True and seen2["pull_ms"] >= seen["pull_ms"], f"什么都没拉也照样写 mac_seen.json：{seen2}")

        print("== 4. 今天的文件在追加：每次覆盖拉，不确认")
        ph.put("timeline/20261015.jsonl", b'{"ts":3}\n{"ts":4}\n', now - 10)
        ph.pulls.clear()
        run_pull(ph, mac, say=quiet)
        check(ph.pulls == ["timeline/20261015.jsonl"], "只拉今天的")
        check(read_bytes(os.path.join(app, "timeline", "2026-10-15.jsonl")) == b'{"ts":3}\n{"ts":4}\n', "硬盘上是最新的")
        check("20261015" not in read_bytes(os.path.join(pr, "confirmed", CONF_NAME)).decode(), "仍不确认今天的")

        print("== 5. 跨天后昨天的文件被拉全再确认")
        ph.now = now + 86400
        os.utime(os.path.join(pr, "timeline", "20261015.jsonl"), (now + 3600, now + 3600))
        ph.put("timeline/20261016.jsonl", b'{"ts":9}\n', ph.now - 5)
        run_pull(ph, mac, say=quiet)
        conf2 = read_bytes(os.path.join(pr, "confirmed", CONF_NAME)).decode()
        check("timeline/20261015.jsonl\t" in conf2 and "20261016" not in conf2, "20261015 现在是昨天 → 确认；20261016 是今天 → 不确认")

        print("== 6. 手机文件变了（确认后又追加）→ 新 sha 重新拉、重新确认")
        ph.now = now + 86400
        ph.put("timeline/20261014.jsonl", b'{"ts":1}\n{"ts":2}\n{"late":1}\n', y)
        ph.pulls.clear()
        run_pull(ph, mac, say=quiet)
        check(ph.pulls == ["timeline/20261014.jsonl"], "只重拉变了的那个")
        check(b'"late"' in read_bytes(os.path.join(app, "timeline", "2026-10-14.jsonl")), "硬盘上有迟到的那行")
        check(hashlib.sha256(b'{"ts":1}\n{"ts":2}\n{"late":1}\n').hexdigest() in read_bytes(os.path.join(pr, "confirmed", CONF_NAME)).decode(), "确认行更新为新 sha")

        print("== 7. 手机清理后补写了迟到的一行（手机文件比硬盘短且不同）→ 合并不丢行")
        os.remove(os.path.join(pr, "events", "20261013.jsonl"))
        ph.put("events/20261013.jsonl", b'{"late_event":1}\n', y - 86400)
        run_pull(ph, mac, say=quiet)
        merged = read_bytes(os.path.join(app, "events", "2026-10-13.jsonl"))
        check(merged == b'{"e":1}\n{"late_event":1}\n', f"硬盘上两行都在: {merged!r}")
        check(hashlib.sha256(b'{"late_event":1}\n').hexdigest() in read_bytes(os.path.join(pr, "confirmed", CONF_NAME)).decode(), "确认的是手机那份的 sha")
        ph.pulls.clear()
        run_pull(ph, mac, say=quiet)
        check(ph.pulls == [], "合并后再跑不重复拉（靠 .pull-state.json）")

        print("== 8. 拉到一半手机文件变了 / 传输不全 → 不覆盖、不确认")
        ph.put("notif/20261014.jsonl", b'{"n":1}\n{"n":2}\n', y)
        ph.corrupt.add("notif/20261014.jsonl")
        mac_before = read_bytes(os.path.join(app, "notif", "2026-10-14.jsonl"))
        run_pull(ph, mac, say=quiet)
        check(read_bytes(os.path.join(app, "notif", "2026-10-14.jsonl")) == mac_before, "硬盘上的没被半截文件覆盖")
        check("notif/20261014.jsonl" not in read_bytes(os.path.join(pr, "confirmed", CONF_NAME)).decode(), "这个文件这轮没有确认行")
        check(not [f for f in os.listdir(os.path.join(app, ".tmp"))], "tmp 清干净")
        ph.corrupt.clear()
        run_pull(ph, mac, say=quiet)
        check("notif/20261014.jsonl" in read_bytes(os.path.join(pr, "confirmed", CONF_NAME)).decode(), "下次正常就确认了")

        print("== 9. 手机刚改过（不足 2 分钟）的昨天文件：拉但不确认")
        ph.put("shots/20261015.jsonl", b'{"s":2}\n', ph.now - 60)    # ph.now 已是 10-16，所以 20261015 是昨天
        run_pull(ph, mac, say=quiet)
        check(os.path.exists(os.path.join(app, "shots", "2026-10-15.jsonl")) and "shots/20261015.jsonl" not in read_bytes(os.path.join(pr, "confirmed", CONF_NAME)).decode(), "拉了但没确认")
        os.utime(os.path.join(pr, "shots", "20261015.jsonl"), (ph.now - 600, ph.now - 600))
        run_pull(ph, mac, say=quiet)
        check("shots/20261015.jsonl" in read_bytes(os.path.join(pr, "confirmed", CONF_NAME)).decode(), "停写之后确认")

    print("== 10. 移动数据且待拉超限：不拉，但已核对过的照常确认")
    with tempfile.TemporaryDirectory() as t:
        pr, mac = os.path.join(t, "phone"), os.path.join(t, "mac")
        os.makedirs(pr)
        os.makedirs(mac)
        ph = FakePhone(pr, now)
        y = now - 86400
        ph.put("timeline/20261013.jsonl", b"a" * 100, y - 86400)
        run_pull(ph, mac, say=quiet)
        ph.put("timeline/20261014.jsonl", b"b" * 5000, y)
        ph.wifi = False
        ph.pulls.clear()
        run_pull(ph, mac, mobile_limit=1000, say=quiet)
        check(ph.pulls == [] and "timeline/20261013.jsonl" in read_bytes(os.path.join(pr, "confirmed", CONF_NAME)).decode()
              and "20261014" not in read_bytes(os.path.join(pr, "confirmed", CONF_NAME)).decode(), "没拉大的，旧确认保留")
        run_pull(ph, mac, force=True, mobile_limit=1000, say=quiet)
        check(ph.pulls == ["timeline/20261014.jsonl"], "--force 强拉")
        ph.wifi = True
        ph.put("timeline/20261012.jsonl", b"c" * 5000, y - 2 * 86400)
        ph.pulls.clear()
        run_pull(ph, mac, mobile_limit=1000, say=quiet)
        check(ph.pulls == ["timeline/20261012.jsonl"], "Wi-Fi 上照拉")

        print("== 写 mac_seen 失败不影响拉取")
        class BrokenSeen(FakePhone):
            def write_seen(self, text, tmp_local):
                raise RuntimeError("adb push 失败")
        pr2, mac2 = os.path.join(t, "phone2"), os.path.join(t, "mac2")
        os.makedirs(pr2)
        os.makedirs(mac2)
        bp = BrokenSeen(pr2, now)
        bp.put("timeline/20261014.jsonl", b'{"ts":1}\n', now - 86400)
        msgs = []
        st2 = run_pull(bp, mac2, say=msgs.append)
        check(st2["pulled"] == 1 and any("mac_seen" in m for m in msgs) and os.path.exists(os.path.join(pr2, "confirmed", CONF_NAME)), "拉取和确认照常，只记一句日志")

    print(f"\n自测完成，失败 {len(fails)}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
