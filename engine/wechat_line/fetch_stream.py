"""本机端：调 remote_py 运行 remote_export.py（local 直接起，remote 经 SSH），把 stdout 的 WXL1 记录解出来。"""
import base64, json, subprocess, sys, zlib, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import remote_py as rp

REMOTE_EXPORT = Path(__file__).parent / "remote_export.py"


def parse_stream(data: bytes):
    recs, bad = [], 0
    for line in data.decode("ascii", "replace").splitlines():
        if not line.startswith("WXL1 "):
            continue
        try:
            _, kind, b64 = line.split(" ", 2)
            recs.append((kind, json.loads(zlib.decompress(base64.b64decode(b64)).decode("utf-8"))))
        except Exception:
            bad += 1
    return recs, bad


def run(args: dict, timeout=1500):
    t = time.time()
    # 起不来（没装 ssh、配置不对）和超时都不往上抛：当作这一次没拿到，由调用方重试、写覆盖说明
    try:
        rc, out, err = rp.run_remote(REMOTE_EXPORT, args, timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"rc": 124, "records": [], "bad_lines": 0, "stderr": "", "ssh_err": f"超时：{timeout} 秒没跑完", "bytes": 0, "secs": round(time.time() - t, 1)}
    except (OSError, rp.TransportError) as e:
        return {"rc": 127, "records": [], "bad_lines": 0, "stderr": "", "ssh_err": f"没能起导出：{e}"[:300], "bytes": 0, "secs": round(time.time() - t, 1)}
    recs, bad = parse_stream(out)
    errall = err.decode("utf-8", "replace")
    errtxt = "\n".join(l for l in errall.splitlines() if l.startswith("[") and "s]" in l[:12])
    ssh_err = " | ".join(l.strip() for l in errall.splitlines() if l.strip() and not l.startswith(("[", "#< CLIXML", "<Objs")))[-300:]
    return {"rc": rc, "records": recs, "bad_lines": bad, "stderr": errtxt, "ssh_err": ssh_err, "bytes": len(out), "secs": round(time.time() - t, 1)}


if __name__ == "__main__":
    a = json.loads(sys.argv[1])
    r = run(a)
    print("rc", r["rc"], "bytes", r["bytes"], "secs", r["secs"], "bad", r["bad_lines"])
    print(r["stderr"])
    for k, o in r["records"]:
        if k == "voice" and not o.get("selftest"):
            o = {**o, "b64": f"<{len(o['b64'])} chars>"}
        if k == "voice" and o.get("selftest"):
            import hashlib
            raw = base64.b64decode(o["b64"])
            print("selftest sha ok:", hashlib.sha256(raw).hexdigest() == o["sha"], len(raw))
            continue
        if k == "chat":
            o = {kk: vv for kk, vv in o.items() if kk != "messages"}
        print(k, json.dumps(o, ensure_ascii=False)[:1500])
