#!/usr/bin/env python3
"""migrate_ledger：待办账本从数据盘搬进知识库（一次性，可重跑）。旧 <时间线>/理解/_ledger.json → 新 <知识库>/data/todos/todos.jsonl（2026-10-20 第 8 步后半）。
需要先配知识库（paths.vault）；没配就没有正本可写，本脚本直接说明并退出（退出码 2），整理照旧用旧路径，不影响任何功能。

  python3 scripts/skel/migrate_ledger.py --dry-run     只报告：读到什么、会写什么、认人编号对上几条、往返校验过不过、正本现在是什么状态；不写任何文件
  python3 scripts/skel/migrate_ledger.py               真搬：读旧账本（持有账本锁，所以不会读到整理写到一半的），写正本，再把写出去的文件读回来和旧账本逐项比
  python3 scripts/skel/migrate_ledger.py --check       不搬，只对照：仓库正本和旧路径那份镜像是不是同一份账本（里面的条目、头信息逐项相等；认人编号不算）
  --src 文件 --dest 文件   换来源 / 目标（测试用；来源也认 SKEL_LEDGER、SKEL_TL_ROOT、SKEL_UNDERSTAND_ROOT，目标也认 SKEL_TODOS_FILE；换了来源就必须给目标）
  --force                  正本已经被 ledger.save 写过（_writer 不是 migrate_ledger）时也覆盖。默认拒绝：那说明新代码已经在用它了，旧路径只是镜像，不该倒着覆盖
  --allow-sensitive        正本是要进 git 的：账本里有长得像银行卡号、身份证号、密钥、口令的内容时默认不搬（只报条目和字段，不带值；手机号、邮箱不算，本人 2026-10-21）；确认没问题再加这个

什么时候跑：
  1. 不依赖任何快照：每次都读「此刻」旧路径上的账本，所以 02:07 夜间整理跑完之后再跑一遍，拿到的就是最新的（那一遍是对的，今晚先跑的那一遍会被它覆盖——只要正本还是 migrate_ledger 写的）。
  2. 顺序：先打补丁、重启 tl-serve，最后跑本脚本。补丁打上而正本还没生成时，一切照旧；正本一生成，ledger.py 自动切过去，tl-serve 也已经是新代码，不会再绕过它写旧路径。
     反过来（先迁移后打补丁）不建议：补丁之前旧代码不认正本，整理照常写旧路径，打补丁时正本已经过期；新代码读的时候会发现旧路径比正本新、改读旧路径那份并吭声（下次 save 补齐正本），但中间不要隔一轮夜间整理。
  3. 不要在夜间整理在跑的时候读数据盘（默认 02:07 开跑）。本脚本读旧账本时拿账本锁，整理的最后一步写账本也拿同一把锁，所以不会读到写一半的，但为了不抢整理的 I/O，别在这段时间跑。

重跑的安全：
  - 整个「读旧账本 → 判断正本状态 → 写正本」在账本锁里做完（和整理、网页服务写账本同一把锁），中间不会有人插一次保存。
  - 正本不存在 → 写。正本存在且内容（去掉认人编号）和旧账本一样 → 什么都不写（只报「已是最新」）。
  - 正本存在、不一样、而且 _meta._writer 还是 migrate_ledger（之后没有人用 ledger.save 动过）→ 覆盖成最新的；但旧账本的 updated 比正本还旧（拿了一份老拷贝）→ 拒绝（退出码 3），要覆盖加 --force。
  - 来源不是正式那份（给了 --src、或设了 SKEL_LEDGER / SKEL_TL_ROOT / SKEL_UNDERSTAND_ROOT）而没给 --dest（也没设 SKEL_TODOS_FILE）→ 拒绝（退出码 2）：免得把测试数据写进仓库正本。--dry-run、--check 不写，不受这条限制。
  - 正本存在、不一样、_writer 是 ledger.save（新代码已经在写）→ 拒绝（退出码 3），说明谁比谁新；要硬覆盖用 --force。
退出码：0 搬好了 / 已是最新 / dry-run 或 --check 一致；1 往返校验不过、或 --check 发现不一致；2 来源读不出 / 参数不对 / 账本里有重复编号；3 被拒绝（正本是 ledger.save 写的、旧账本比正本旧、含敏感内容）。
只用本仓库的代码；写的只有 --dest 那一个文件（原子替换），不碰旧账本、不碰 git。
"""
import argparse
import hashlib
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
os.environ.setdefault("PHONE_ID", "main")
from skel import ledger as L  # noqa: E402
from skel import todos as T  # noqa: E402
from tl import core as C  # noqa: E402


def say(msg=""):
    print(msg, flush=True)


def read_source(src):
    """旧账本 → (字典, 原始字节)；读不出 / 不是账本抛 ValueError。"""
    try:
        with open(src, "rb") as f:
            raw = f.read()
    except OSError as e:
        raise ValueError(f"读不出旧账本 {src}：{e}") from None
    try:
        d = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as e:
        raise ValueError(f"旧账本 {src} 不是合法 JSON：{e}") from None
    if not isinstance(d, dict) or not isinstance(d.get("items"), list):
        raise ValueError(f"旧账本 {src} 不是账本（要有 items 列表）")
    return d, raw


def problems(d):
    """账本本身的毛病：条目不是对象、没有 id、编号重复 → [(是否致命, 说明)]。"""
    out, seen = [], {}
    for i, it in enumerate(d["items"]):
        if not isinstance(it, dict) or not isinstance(it.get("id"), str) or not it["id"]:
            out.append((True, f"第 {i} 条没有 id（或不是对象），搬进去读不回来"))
            continue
        if it["id"] in seen:
            out.append((True, f"编号 {it['id']} 重复（第 {seen[it['id']]} 条和第 {i} 条）"))
        seen[it["id"]] = i
    return out


def strip_ledger(led):
    return dict(led, items=[T.strip_derived(x) if isinstance(x, dict) else x for x in led.get("items", [])])


def same_ledger(a, b):
    """两份账本逐项严格相等（认人编号不算）。"""
    return T.strict_equal(strip_ledger(a), strip_ledger(b))


def report_ids(items, ids, reg_ok):
    n = len(items)
    w = sum(1 for x in ids if x[0])
    o = sum(1 for x in ids if x[1])
    n_owner = sum(1 for it in items if isinstance(it.get("owner"), str) and it["owner"].strip())
    say(f"认人编号：who_id 对上 {w}/{n} 条；owner_id 对上 {o}/{n_owner} 条（owner 缺省的 {n - n_owner} 条留空，缺省就是本人）" + ("" if reg_ok else "——名册读不出，全部留空"))
    miss = {}
    for it, (wid, oid) in zip(items, ids):
        for fld, got in (("who", wid), ("owner", oid)):
            v = it.get(fld)
            if isinstance(v, str) and v.strip() and not got:
                miss.setdefault((fld, v.strip()), []).append(it.get("id"))
    ai = {k: v for k, v in miss.items() if k[1].casefold() in T.NOT_PERSON}
    miss = {k: v for k, v in miss.items() if k not in ai}
    if ai:
        say("留空是对的（AI 本身不是名册里的人）：" + "、".join(f"{fld}「{v}」{len(idl)} 条" for (fld, v), idl in sorted(ai.items())))
    if miss:
        say("对不上、留空的（不猜；要对上就给名册加别名，下次写入自动对）：")
        for (fld, v), idl in sorted(miss.items(), key=lambda kv: (-len(kv[1]), kv[0])):
            say(f"  - {fld}「{v}」{len(idl)} 条（{'、'.join(idl[:3])}{'…' if len(idl) > 3 else ''}）")


def do_check(src, dest):
    """正本 vs 旧路径镜像。"""
    try:
        mirror, _raw = read_source(src)
    except ValueError as e:
        say(f"✗ {e}")
        return 2
    try:
        canon = T.read_ledger(dest)
    except T.TodosError as e:
        say(f"✗ 正本读不出：{e}")
        return 1
    if canon is None:
        say(f"正本还没生成（{dest}）；旧账本 {src}：{len(mirror['items'])} 条。先跑本脚本（不加参数）。")
        return 1
    meta = T.read_meta(dest)
    say(f"正本 {dest}：{len(canon['items'])} 条，updated {canon.get('updated')}，_writer {meta.get('_writer')}")
    say(f"镜像 {src}：{len(mirror['items'])} 条，updated {mirror.get('updated')}")
    if same_ledger(canon, mirror):
        say("✓ 一致：条目、头信息逐项相等")
        return 0
    cm = {x.get("id"): x for x in canon["items"] if isinstance(x, dict)}
    mm = {x.get("id"): x for x in mirror["items"] if isinstance(x, dict)}
    only_c, only_m = sorted(set(cm) - set(mm)), sorted(set(mm) - set(cm))
    diff = sorted(i for i in set(cm) & set(mm) if not T.strict_equal(T.strip_derived(cm[i]), T.strip_derived(mm[i])))
    say(f"✗ 不一致：只在正本 {len(only_c)} 条{only_c[:5]}，只在镜像 {len(only_m)} 条{only_m[:5]}，两边都有但内容不同 {len(diff)} 条{diff[:5]}")
    cu, mu = str(canon.get("updated") or ""), str(mirror.get("updated") or "")
    if mu > cu:
        say("  镜像的 updated 比正本新：有进程绕过 ledger.py 写了旧路径（没重启的旧进程？手改？）。确认旧路径那份是对的，就加 --force 重新搬一遍。")
    elif cu > mu:
        say("  正本的 updated 比镜像新：多半是最近一次写镜像没成功（数据盘当时不在？）。下一次 save 会自动补上；也可以手动再保存一次。")
    return 1


def main(argv=None):
    ap = argparse.ArgumentParser(description="待办账本：数据盘 _ledger.json → 仓库 data/todos/todos.jsonl（一次性，可重跑）",
                                 formatter_class=argparse.RawDescriptionHelpFormatter, epilog="详细说明见本文件开头的注释。")
    ap.add_argument("--dry-run", action="store_true", help="只报告，不写")
    ap.add_argument("--check", action="store_true", help="只对照正本和旧路径镜像是否一致")
    ap.add_argument("--src", help="旧账本 json（默认 skel/ledger.py 的 path()）")
    ap.add_argument("--dest", help="正本 jsonl（默认 data/todos/todos.jsonl，或 SKEL_TODOS_FILE）")
    ap.add_argument("--force", action="store_true", help="正本已被 ledger.save 写过也覆盖")
    ap.add_argument("--allow-sensitive", action="store_true", help="含敏感样式的内容也搬")
    a = ap.parse_args(argv)
    src = a.src or L.path()
    dest = a.dest or T.canonical_path()
    if dest is None:
        say("✗ 没配知识库（paths.vault）：待办账本的仓库正本放在 <知识库>/data/todos/todos.jsonl，没有知识库就没有正本可搬；整理照旧用旧路径。要用就先配 paths.vault（或用 --dest 指定一个文件）。")
        return 2
    if a.check:
        return do_check(src, dest)
    isolated = bool(a.src) or any(os.environ.get(k) for k in ("SKEL_LEDGER", "SKEL_TL_ROOT", "SKEL_UNDERSTAND_ROOT"))
    if isolated and not a.dest and not (os.environ.get(T.ENV_FILE) or "").strip() and not a.dry_run:
        say("✗ 来源不是正式那份（给了 --src、或设了 SKEL_LEDGER / SKEL_TL_ROOT / SKEL_UNDERSTAND_ROOT），不给 --dest（或 SKEL_TODOS_FILE）就不写：免得把测试数据写进仓库正本。")
        return 2
    try:
        with L.file_lock(src):          # 和整理、网页服务写账本同一把锁：读到的一定是完整的一版，从读到写完中间不会有人插一次保存
            return migrate(a, src, dest)
    except ValueError as e:
        say(f"✗ {e}")
        return 2


def source_name(src):
    """写进 _meta._source.file 的名字：在数据目录里就写相对数据目录的路径，别的写文件名（正本进 git，不带本机的绝对路径）。"""
    try:
        rel = os.path.relpath(src, C.DISK)
        if not rel.startswith(".."):
            return rel
    except ValueError:
        pass
    return os.path.basename(src)


def migrate(a, src, dest):
    """读旧账本 → 报告 → 判断正本状态 → 写（调用方持有账本锁）。"""
    led, raw = read_source(src)
    fatal = [m for bad, m in problems(led) if bad]
    if fatal:
        for m in fatal:
            say("✗ " + m)
        return 2
    items = led["items"]
    sha = hashlib.sha256(raw).hexdigest()
    cnt = {}
    for it in items:
        cnt[it.get("status")] = cnt.get(it.get("status"), 0) + 1
    say(f"旧账本 {src}：{len(items)} 条，updated {led.get('updated')}，版本 {led.get('version')}；状态 " + "、".join(f"{k} {v}" for k, v in sorted(cnt.items(), key=lambda kv: str(kv[0]))))

    reg = T.load_registry()
    ids = T.derive_ids(items, reg)
    report_ids(items, ids, bool(reg))
    extra = {"_source": {"file": source_name(src), "updated": led.get("updated"), "sha256": sha, "items": len(items)}, "_migrated_at": time.strftime("%Y-%m-%dT%H:%M:%S")}
    text = T.render(led, writer="migrate_ledger", ids=ids, extra_meta=extra)

    ok, why = T.roundtrip(led, text)
    say(f"往返校验（渲染出的文件读回来 vs 旧账本，逐项严格相等，类型也要一样）：" + ("✓ 通过" if ok else "✗ 不通过——" + why))
    if not ok:
        return 1
    sens = T.scan_sensitive(items)
    if sens:
        say(f"敏感内容检查：{len(sens)} 处长得像银行卡号 / 身份证号 / 密钥 / 口令（正本要进 git）：")
        for iid, fld, kind in sens[:15]:
            say(f"  - {iid} 的 {fld}：{kind}")
        if not a.allow_sensitive:
            say("✗ 默认不搬。先把旧账本里这些改成遮罩（卡号只留尾号），或确认没问题后加 --allow-sensitive。")
            return 3
    else:
        say("敏感内容检查：✓ 没有长得像银行卡号 / 身份证号 / 密钥 / 授权链接的内容")

    # ---- 正本现在是什么状态
    action = "write"
    try:
        have = T.read_ledger(dest)
    except T.TodosError as e:
        have, action = None, "overwrite_bad"
        say(f"正本 {dest} 现在读不出（{e}）；会覆盖。")
    if have is not None:
        meta = T.read_meta(dest)
        if same_ledger(have, led):
            say(f"正本 {dest} 已是最新（{len(have['items'])} 条，内容和旧账本一致）。")
            action = "same"
        elif meta.get("_writer") == "migrate_ledger" and not a.force and str(led.get("updated") or "") < str(have.get("updated") or ""):
            say(f"✗ 拒绝：旧账本 updated {led.get('updated')} 比正本 updated {have.get('updated')} 还旧（拿了一份老拷贝？），覆盖会丢掉较新的内容。确认要覆盖：加 --force。")
            return 3
        elif meta.get("_writer") == "migrate_ledger" or a.force:
            say(f"正本 {dest} 和旧账本不同（正本 updated {have.get('updated')}，_writer {meta.get('_writer')}；旧账本 updated {led.get('updated')}）"
                + ("；它是上一次迁移写的、之后没人动过" if meta.get("_writer") == "migrate_ledger" else "；--force 覆盖"))
            action = "overwrite"
        else:
            say(f"✗ 拒绝：正本 {dest} 已被 {meta.get('_writer') or '别的程序'} 写过（updated {have.get('updated')}，{len(have['items'])} 条），旧账本 updated {led.get('updated')}。"
                "说明新代码已经在用正本，旧路径只是镜像，不能倒着覆盖。想看差异：加 --check；确认要覆盖：加 --force。")
            return 3
    else:
        if action == "write":
            say(f"正本 {dest} 还不存在；会新建。")

    if a.dry_run:
        say("（--dry-run：没有写任何文件）" + ("" if action == "same" else f" 真跑会{ {'write': '新建', 'overwrite': '覆盖', 'overwrite_bad': '覆盖'}.get(action) }正本。"))
        return 0
    if action == "same":
        return 0
    T.write_text_atomic(dest, text)
    # 写出去的文件再读回来，和旧账本比一遍（比上面比的是内存里的文本，这一遍比的是落到盘上的文件）
    back = T.read_ledger(dest)
    if back is None or not T.strict_equal(back, led):
        say("✗ 写出去的文件读回来和旧账本不一致：" + (T.first_diff(led, back) if back is not None else "读不出"))
        return 1
    say(f"✓ 已写 {dest}（{len(items)} 条）；落盘文件读回来和旧账本逐项相等。")
    say("接下来：补丁（让 ledger.py 用正本）打上之后，整理每次保存会同时写正本和旧路径的镜像；tl-serve 要重启一次才用新代码。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
