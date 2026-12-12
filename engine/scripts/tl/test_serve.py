"""test_serve：核对 tl/serve.py（时间线网页服务：只读提供网页、收反馈和待办标签）。全部在临时目录里跑，不碰外接硬盘上的真数据（把 core.TL_ROOT、PHONES 和 SKEL_LEDGER 换成临时的），
服务绑 127.0.0.1 的空闲端口。
  cd scripts && python3 -m tl.test_serve
"""
import os as _os
_os.environ["PR__OWNER__NAME"] = "林知"          # 测试用的虚构主人，不依赖这台机器上的配置
import http.client
import json
import os
import re
import sys
import tempfile
import threading

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
TMP = tempfile.mkdtemp(prefix="tl-serve-test-")
# 测试用的地址按段拼出来（Tailscale 的 CGNAT 段、局域网段），免得源码里留下像真实设备的地址字面量
TS = ".".join(("100", "100", "0", "5"))
TS_RELAY = ".".join(("100", "101", "0", "6"))
TS_LOW = ".".join(("100", "64", "0", "9"))
LAN = ".".join(("192", "168", "1", "53"))
os.environ["PR__WEB__TAILSCALE_IP"] = TS           # 配置里的 Tailscale 地址（新用户缺省是空，serve 会问 tailscale ip -4）
os.environ["SKEL_LEDGER"] = os.path.join(TMP, "理解", "_ledger.json")
os.environ.setdefault("PHONE_ID", "main")
from tl import core  # noqa: E402
core.DISK = TMP                                    # 数据目录用临时目录（普通目录，存在就算可用）
core.TL_ROOT = os.path.join(TMP, "tl")
core.PHONES = os.path.join(TMP, "phones")
from skel import ledger as L  # noqa: E402
from tl import serve as S  # noqa: E402
from tl import status as ST  # noqa: E402
from tl import fbkit, view, webcfg  # noqa: E402


def check(name, ok, info=""):
    print(("通过 " if ok else "失败 ") + name + (f"  {info}" if info else ""))
    if not ok:
        check.failed += 1


check.failed = 0
TODAY = __import__("time").strftime("%Y-%m-%d")


def call(port, method, path, body=None, headers=None, raw_body=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    h = {"Host": f"127.0.0.1:{port}"}
    if body is not None:
        raw_body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        h["Content-Type"] = "application/json"
    h.update(headers or {})
    c.request(method, path, body=raw_body, headers=h)
    r = c.getresponse()
    data = r.read()
    c.close()
    try:
        return r.status, json.loads(data.decode("utf-8")), r
    except ValueError:
        return r.status, data, r


def main():
    os.makedirs(os.path.join(core.TL_ROOT, "html", "photos", TODAY), exist_ok=True)
    os.makedirs(os.path.join(core.TL_ROOT, "events"), exist_ok=True)
    open(os.path.join(core.TL_ROOT, "html", f"{TODAY}.html"), "w", encoding="utf-8").write("<html>日页</html>")
    open(os.path.join(core.TL_ROOT, "html", "index.html"), "w", encoding="utf-8").write("<html>总览</html>")
    open(os.path.join(core.TL_ROOT, "html", ".hidden.html"), "w").write("x")
    open(os.path.join(core.TL_ROOT, "html", "photos", TODAY, "a.jpg"), "wb").write(b"\xff\xd8jpg")
    open(os.path.join(core.TL_ROOT, "events", f"{TODAY}.json"), "w").write("{}")
    open(os.path.join(TMP, "secret.txt"), "w").write("秘密")
    os.symlink(os.path.join(TMP, "secret.txt"), os.path.join(core.TL_ROOT, "html", "link.txt"))
    L.save({"version": 1, "items": [{"id": "L1", "text": "回复 Vijay：是否已和团队商定干这个项目", "who": "本人", "since": TODAY, "status": "open", "thread": "",
                                      "last_reported": "", "last_checked": "", "history": []}]})
    answers = S.answers_path()
    os.makedirs(os.path.dirname(answers), exist_ok=True)
    with open(answers, "w", encoding="utf-8") as f:
        f.write(json.dumps({"day": TODAY, "time": "2026-10-15 14:35", "message_id": "om_old", "text": "老回复"}, ensure_ascii=False) + "\n")

    srv = S.Server(("127.0.0.1", 0), S.Handler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    # 1 绑定地址和地址配置
    check("webcfg：默认只在本机（REMOTE 关），端口 8765，链接是 127.0.0.1", webcfg.LOOPBACK == "127.0.0.1" and webcfg.TAILSCALE_IP == TS and webcfg.PORT == 8765 and (webcfg.REMOTE or webcfg.page_url("2026-10-15") == "http://127.0.0.1:8765/2026-10-15.html"))
    src = open(S.__file__, encoding="utf-8").read()
    check("serve.py 没有写 0.0.0.0 的绑定", '("0.0.0.0"' not in src and "'0.0.0.0'" not in src and 'ThreadingHTTPServer(("", ' not in src)
    check("来源检查：本机、Tailscale 段放行，局域网和公网拒绝", S.peer_ok("127.0.0.1") and S.peer_ok(TS) and S.peer_ok(TS_LOW) and not S.peer_ok(LAN) and not S.peer_ok("8.8.8.8") and not S.peer_ok("100.128.0.1"))
    if webcfg.REMOTE:
        check("Host 检查：本机、Tailscale 地址、*.ts.net 放行，别的拒绝", all(S.host_ok(h) for h in ("127.0.0.1:8765", "localhost:8765", TS + ":8765", "mac.tail1234.ts.net:8765")) and not S.host_ok("evil.com") and not S.host_ok(LAN + ":8765") and not S.host_ok(""))
    else:   # 默认只在本机（本人 10-15 要求网页不对外）：Tailscale 地址也拒
        check("Host 检查（只在本机）：127.0.0.1、localhost 放行，Tailscale 地址和别的拒绝", all(S.host_ok(h) for h in ("127.0.0.1:8765", "localhost:8765")) and not any(S.host_ok(h) for h in (TS + ":8765", "mac.tail1234.ts.net:8765", "evil.com", LAN + ":8765", "")))

    tokf = os.path.join(TMP, "tl-relay-token")
    S.RELAY_TOKEN_FILE = tokf
    check("中转口令文件没有时：经中转（Tailscale 来源 + 本机 Host）一律拒，本机来源和直连 Tailscale 地址照过", not S.relay_ok(TS_RELAY, "127.0.0.1:18766", "tlk=x") and S.relay_ok("127.0.0.1", "127.0.0.1:8765", "") and S.relay_ok(TS_RELAY, TS + ":8765", ""))
    with open(tokf, "w") as f:
        f.write("abc123\n")
    check("中转口令：cookie tlk 对才放行，错的、缺的、别的 cookie 名拒；localhost 同样要", S.relay_ok(TS_RELAY, "127.0.0.1:18766", "a=1; tlk=abc123") and S.relay_ok(TS_RELAY, "localhost:18766", "tlk=abc123") and not S.relay_ok(TS_RELAY, "127.0.0.1:18766", "tlk=abc12") and not S.relay_ok(TS_RELAY, "127.0.0.1:18766", "") and not S.relay_ok(TS_RELAY, "127.0.0.1:18766", "xtlk=abc123") and not S.relay_ok(TS_RELAY, "localhost:18766", None))
    check("中转口令：Mac 本机来源不要口令", S.relay_ok("127.0.0.1", "127.0.0.1:8765", None) and S.relay_ok("::1", "localhost:8765", None))

    # 2 只读提供网页
    st, body, r = call(port, "GET", f"/{TODAY}.html")
    check("GET 日页 200，内容对，每次要问一下（no-cache，不是 no-store，浏览器才会带 ETag 来问）", st == 200 and "日页" in body.decode() and r.getheader("Cache-Control") == "no-cache", str(st))
    etag = r.getheader("ETag")
    check("页面响应带 ETag（强标记，页面内容的哈希）", bool(etag) and etag.startswith('"') and etag.endswith('"') and not etag.startswith("W/"), str(etag))
    st, body2, r2 = call(port, "GET", f"/{TODAY}.html", headers={"If-None-Match": etag})
    check("带上 ETag 再取、没变 → 304，没有正文，ETag 和 Cache-Control 还在", st == 304 and body2 == b"" and r2.getheader("ETag") == etag and r2.getheader("Cache-Control") == "no-cache" and r2.getheader("Content-Length") is None, f"{st} {body2!r} {r2.getheader('ETag')}")
    st, body2, _ = call(port, "GET", f"/{TODAY}.html", headers={"If-None-Match": 'W/' + etag})
    check("If-None-Match 带 W/ 弱标记也认", st == 304)
    st, body2, _ = call(port, "GET", f"/{TODAY}.html", headers={"If-None-Match": '"abc", ' + etag + ', "def"'})
    check("If-None-Match 是逗号分隔的多个，其中有一个对就 304", st == 304)
    st, body2, _ = call(port, "GET", f"/{TODAY}.html", headers={"If-None-Match": "*"})
    check("If-None-Match: * → 304", st == 304)
    st, body2, r2 = call(port, "GET", f"/{TODAY}.html", headers={"If-None-Match": '"0000"'})
    check("ETag 对不上 → 200 带正文和新的 ETag", st == 200 and "日页" in body2.decode() and r2.getheader("ETag") == etag, str(st))
    st, _, r2 = call(port, "HEAD", f"/{TODAY}.html", headers={"If-None-Match": etag})
    check("HEAD 带 ETag 也是 304", st == 304 and r2.getheader("ETag") == etag)
    st, _, _ = call(port, "GET", f"/{TODAY}.html", headers={"If-None-Match": etag, "Host": "evil.com"})
    check("防护在 304 之前：Host 不对，即使 ETag 对也是 403", st == 403, str(st))
    page_file = os.path.join(core.TL_ROOT, "html", f"{TODAY}.html")
    open(page_file, "w", encoding="utf-8").write("<html>日页，重出过了</html>")
    st, body2, r2 = call(port, "GET", f"/{TODAY}.html", headers={"If-None-Match": etag})
    check("页面重出（内容变了）后，带旧 ETag 取 → 200 带新正文和新 ETag", st == 200 and "重出过了" in body2.decode() and r2.getheader("ETag") not in (None, etag), f"{st} {r2.getheader('ETag')}")
    etag2 = r2.getheader("ETag")
    st, body2, _ = call(port, "GET", f"/{TODAY}.html", headers={"If-None-Match": etag2})
    check("新 ETag 再取 → 304", st == 304 and body2 == b"")
    open(page_file, "w", encoding="utf-8").write("<html>日页</html>")      # 还原，后面的测试用
    st, ph, rph = call(port, "GET", f"/photos/{TODAY}/a.jpg")
    pe = rph.getheader("ETag")
    st2, _, _ = call(port, "GET", f"/photos/{TODAY}/a.jpg", headers={"If-None-Match": pe})
    check("照片等静态文件也带 ETag（文件修改时间加大小）、带上就 304；照片的缓存头不变", st == 200 and bool(pe) and st2 == 304 and rph.getheader("Cache-Control") == "private, max-age=3600", str(pe))
    st, _, _ = call(port, "GET", f"/api/health", headers={"If-None-Match": "*"})
    check("接口不走 304（health 照常 200）", st == 200)
    st, body, _ = call(port, "GET", "/")
    check("GET / 给总览页", st == 200 and "总览" in body.decode())
    st, body, r = call(port, "GET", f"/photos/{TODAY}/a.jpg")
    check("GET 照片 200，图片类型", st == 200 and r.getheader("Content-Type") == "image/jpeg", str(r.getheader("Content-Type")))
    for p in ("/../../../etc/passwd", "/%2e%2e/%2e%2e/etc/passwd", "/..%2f..%2fetc/passwd", "/photos/../../%E7%90%86%E8%A7%A3/_ledger.json", "/link.txt", "/.hidden.html", f"/events/{TODAY}.json", "/photos", "/%00.html", "/nothere.html"):
        st, _, _ = call(port, "GET", p)
        check(f"路径不许越出 html 目录：{p} → 404", st == 404, str(st))
    st, _, _ = call(port, "HEAD", f"/{TODAY}.html")
    check("HEAD 能用", st == 200)
    st, _, _ = call(port, "PUT", f"/{TODAY}.html", body={})
    check("别的方法不支持（PUT 不是 2xx）", st >= 400, str(st))

    # 3 防护
    st, _, _ = call(port, "GET", "/api/health", headers={"Host": "evil.com"})
    check("Host 不对 → 403", st == 403)
    st, _, _ = call(port, "POST", "/api/feedback", body={"day": TODAY, "text": "x"}, headers={"Origin": "http://evil.com"})
    check("跨站（Origin 和 Host 不同）→ 403，没写入", st == 403 and "x" not in open(answers, encoding="utf-8").read().split("老回复")[-1])
    st, _, _ = call(port, "POST", "/api/feedback", raw_body=b'{"day":"%s","text":"x"}' % TODAY.encode(), headers={"Content-Type": "text/plain"})
    check("Content-Type 不是 application/json → 415", st == 415)
    st, _, _ = call(port, "POST", "/api/feedback", raw_body=b"x" * 70000, headers={"Content-Type": "application/json"})
    check("请求体超过 64KB → 413", st == 413)
    st, _, _ = call(port, "POST", "/api/feedback", raw_body=b"{bad", headers={"Content-Type": "application/json"})
    check("不是合法 JSON → 400", st == 400)
    st, _, _ = call(port, "POST", "/api/nothing", body={})
    check("没有的接口 → 404", st == 404)

    # 4 交反馈
    st, j, _ = call(port, "POST", "/api/feedback", body={"day": TODAY, "text": "Vijay 那个我回了；阿里云不用提醒；今天下午去了公司。"})
    check("交反馈：200，id 是 web-<毫秒时间戳>", st == 200 and j["ok"] and j["id"].startswith("web-") and j["id"][4:].isdigit(), str(j))
    rows = [json.loads(ln) for ln in open(answers, encoding="utf-8")]
    last = rows[-1]
    check("answers.jsonl 追加一行：day、time、message_id、text、source=web、kind=feedback，旧行不动",
          len(rows) == 2 and rows[0]["message_id"] == "om_old" and last["source"] == "web" and last["kind"] == "feedback" and last["day"] == TODAY and last["message_id"] == j["id"]
          and last["text"].startswith("Vijay") and len(last["time"]) == 16, str(last))
    check("交反馈时存下那天页面上的条目（page_items，learn 靠它对「第一个、第二个」）", isinstance(last.get("page_items"), list), str(last.get("page_items"))[:200])
    st, j2, _ = call(port, "POST", "/api/feedback", body={"day": TODAY, "text": "Vijay 那个我回了；阿里云不用提醒；今天下午去了公司。"})
    check("连点两下：60 秒内同一段话只收一条", j2.get("duplicate") and j2["id"] == j["id"] and len(open(answers, encoding="utf-8").read().splitlines()) == 2)
    for bad in ({"day": TODAY, "text": "  "}, {"day": "2026-13-45", "text": "x"}, {"day": "abc", "text": "x"}, {"text": "x"}, {"day": TODAY, "text": "字" * 20001}):
        st, j3, _ = call(port, "POST", "/api/feedback", body=bad)
        check(f"反馈参数不合法 → 4xx：{str(bad)[:40]}", 400 <= st < 500 and not j3["ok"], str(st))
    st, j4, _ = call(port, "GET", f"/api/feedback?day={TODAY}")
    check("GET 列这一天的反馈：新的在前，未处理", st == 200 and len(j4["feedback"]) == 1 and j4["feedback"][0]["text"].startswith("Vijay") and not j4["feedback"][0]["processed"], str(j4)[:200])
    os.makedirs(os.path.dirname(S.learned_path()), exist_ok=True)
    open(S.learned_path(), "w", encoding="utf-8").write(json.dumps({"message_id": j["id"], "learned_at": "2026-10-16T02:10:00"}) + "\n")
    st, j4, _ = call(port, "GET", f"/api/feedback?day={TODAY}")
    check("learn 学过之后显示已处理（带时刻）", j4["feedback"][0]["processed"] and j4["feedback"][0]["processed_at"].startswith("2026-10-16"))
    st, j4, _ = call(port, "GET", "/api/feedback?day=" + (__import__("datetime").date.today() - __import__("datetime").timedelta(days=5)).isoformat())
    check("别的日子没有反馈", st == 200 and j4["feedback"] == [])

    # 5 打标签：对得上账本条目（按文字）
    todo = "回复 Vijay：是否已和团队商定干这个项目，全天未回"
    st, t1, _ = call(port, "POST", "/api/tag", body={"day": TODAY, "tag": "已办", "text": todo, "who": "本人", "key": "kv"})
    led = L.load()
    check("标已办：按文字对到账本里已有的条目（不新建），状态 done", st == 200 and t1["ledger_id"] == "L1" and not t1["created"] and led["items"][0]["status"] == "done" and len(led["items"]) == 1, str(t1)[:200])
    check("账本 history 记「本人 <时刻> 在网页标了已办」", led["items"][0]["history"][-1]["note"].startswith("本人 ") and "在网页标了「已办」" in led["items"][0]["history"][-1]["note"])
    rows = [json.loads(ln) for ln in open(answers, encoding="utf-8")]
    tagrow = rows[-1]
    check("answers.jsonl 也追加了这条标签（source=web、kind=tag、applied=true、可读的一句话）", tagrow["source"] == "web" and tagrow["kind"] == "tag" and tagrow["applied"] is True and "「已办」" in tagrow["text"] and tagrow["ledger_id"] == "L1", str(tagrow))
    check("tags.jsonl 记了一行", len(S.tag_records()) == 1 and S.tag_records()[0]["prev_status"] == "open")
    st, t2, _ = call(port, "POST", "/api/tag", body={"day": TODAY, "tag": "还在等", "text": "回复 Vijay：是否已和团队商定干这个项目", "key": "kv2", "ledger_id": ""})
    check("改标还在等：同一条（文字相近），状态 waiting", t2["ledger_id"] == "L1" and L.load()["items"][0]["status"] == "waiting" and t2["summary"]["tag"] == "还在等")
    st, t3, _ = call(port, "POST", "/api/tag", body={"day": TODAY, "tag": "写一句", "text": todo, "key": "kv", "note": "口头回了"})
    check("写一句：备注进状态，状态不变", t3["summary"]["note"] == "口头回了" and t3["summary"]["tag"] == "还在等" and L.load()["items"][0]["status"] == "waiting")
    st, t3b, _ = call(port, "POST", "/api/tag", body={"day": TODAY, "tag": "写一句", "text": todo})
    check("写一句不写内容 → 400", st == 400)
    st, g, _ = call(port, "GET", f"/api/feedback?day={TODAY}")
    sm = g["tags"]["L1"]
    check("GET 带出标签状态（重新打开页面能还原）：tag、note、keys、可撤销", sm["tag"] == "还在等" and sm["note"] == "口头回了" and "kv" in sm["keys"] and sm["can_undo"] and sm["undo_label"] == "撤销这一句", str(sm))
    st, u1, _ = call(port, "POST", "/api/tag", body={"day": TODAY, "tag": "撤销", "text": todo, "key": "kv"})
    check("撤销 1：先去掉那一句，标签还在", u1["summary"]["note"] == "" and u1["summary"]["tag"] == "还在等" and u1["summary"]["undo_label"] == "撤销「还在等」")
    st, u2, _ = call(port, "POST", "/api/tag", body={"day": TODAY, "tag": "撤销", "text": todo, "key": "kv"})
    check("撤销 2：去掉还在等，恢复到上一个标签（已办）之后的状态 done", u2["summary"]["tag"] == "已办" and L.load()["items"][0]["status"] == "done")
    st, u3, _ = call(port, "POST", "/api/tag", body={"day": TODAY, "tag": "撤销", "text": todo, "key": "kv"})
    check("撤销 3：去掉已办，状态回到 open", u3["summary"]["tag"] == "" and not u3["summary"]["can_undo"] and L.load()["items"][0]["status"] == "open")
    st, u4, _ = call(port, "POST", "/api/tag", body={"day": TODAY, "tag": "撤销", "text": todo, "key": "kv"})
    check("没有可撤销的 → 409", st == 409)

    # 6 对不上的：新建
    st, n1, _ = call(port, "POST", "/api/tag", body={"day": TODAY, "tag": "不用做了", "text": "核对阿里云 Token Plan 个人版 10-16 00:00 前后到期，确认要不要续", "who": "本人", "key": "kali"})
    led = L.load()
    new = [x for x in led["items"] if x["id"] == n1["ledger_id"]][0]
    check("对不上账本里已有的：新建一条（LW 开头），再标 dropped", n1["created"] and n1["ledger_id"].startswith("LW") and new["status"] == "dropped" and new["source"] == "web" and new["since"] == TODAY and len(led["items"]) == 2, str(new)[:200])
    st, n2, _ = call(port, "POST", "/api/tag", body={"day": TODAY, "tag": "已办", "text": "阿里云 Token Plan 个人版到期，确认要不要续（改写过）", "key": "kali"})
    check("同一条（key 相同）再标：还是那一条，不再新建", n2["ledger_id"] == n1["ledger_id"] and not n2["created"] and len(L.load()["items"]) == 2)
    for bad in ({"day": TODAY, "tag": "随便", "text": "x"}, {"day": TODAY, "tag": "已办"}, {"day": "x", "tag": "已办", "text": "y"}):
        st, _, _ = call(port, "POST", "/api/tag", body=bad)
        check(f"标签参数不合法 → 4xx：{str(bad)[:40]}", 400 <= st < 500, str(st))
    st, n3, _ = call(port, "POST", "/api/tag", body={"day": TODAY, "tag": "已办", "ledger_id": "L1", "text": ""})
    check("页面直接给了 ledger_id 就用它", n3["ledger_id"] == "L1" and L.load()["items"][0]["status"] == "done")

    # 7 启动补账本、publish 前补回
    led = L.load()
    led["items"] = [x for x in led["items"] if not x["id"].startswith("LW")]      # 模拟 publish 写回的账本盖掉了发布期间网页新建的条目
    L.save(led)
    S.reapply_on_start()
    led = L.load()
    check("启动时补回账本里缺的标签（含网页新建的条目）", any(x["id"] == n1["ledger_id"] and x["status"] == "done" for x in led["items"]), str([(x["id"], x["status"]) for x in led["items"]]))
    led["items"][0]["status"] = "open"
    led["items"][0]["history"] = [h for h in led["items"][0]["history"] if h.get("mode") != "web"]
    L2, n = L.reapply_web(led, L.web_tag_records())
    check("publish 前 reapply_web：被盖掉的标签补回，已有的不重复", n >= 1 and L2["items"][0]["status"] in ("done", "open"))

    # 8 每个页面都有反馈框 + 页面绑定 + 实时状态标记（2026-10-16）
    import datetime as _dt
    import re as _re
    YEST = (_dt.date.today() - _dt.timedelta(days=1)).isoformat()
    hist = lambda note, mode="learn", **kw: [dict({"day": TODAY, "mode": mode, "change": "done", "note": note, "status": "done", "source": "web-learned1"}, **kw)]
    L.save({"version": 1, "items": [
        {"id": "A1", "text": "回复 Vijay：是否已和团队商定干这个项目", "who": "本人", "since": YEST, "status": "done", "closed": TODAY, "history": hist("本人说已经拒绝他了")},
        {"id": "A2", "text": "核对阿里云 Token Plan 个人版到期，确认要不要续", "who": "本人", "since": YEST, "status": "dropped", "closed": TODAY, "history": hist("不续了", change="dropped")},
        {"id": "A3", "text": "赵工代买的 24G Mac mini 预计 10-24 发货", "who": "赵工", "since": YEST, "status": "waiting", "history": hist("仍在等发货", change="waiting")},
        {"id": "A4", "text": "替本人给蒋凤兰发微信跟进：她说先梳理 SKILL 的流程、下周再沟通开会", "who": "AI", "owner": "AI", "since": YEST, "status": "open", "remind_on": "2099-01-01", "history": []},
        {"id": "A5", "text": "看账号用量，定要不要用吴洋的供号渠道", "who": "本人", "since": YEST, "status": "open", "history": []},
        {"id": "A6", "text": "10-16 晚去茶话会分享", "who": "任勇", "since": TODAY, "status": "waiting", "history": []}]})
    day_data = {"version": 1, "day": YEST, "events": [], "headline": "测试",
                "threads": [{"id": "T1", "title": "上午", "anchor": "09:00", "level": "main"}, {"id": "T0", "title": "零散", "level": "minor"}],
                "shown": {"decisions": [{"text": "阿里云不续", "thread": "T1"}], "questions": [{"q": "是不是老陈？", "thread": "T1"}],
                          "todos": [{"text": "回复 Vijay：是否已和团队商定干这个项目", "who": "本人", "thread": "T1", "kind": "待办"},
                                    {"text": "看账号用量，定要不要用吴洋的供号渠道", "who": "本人", "thread": "T1", "kind": "待办"}]},
                "folded": {"todos": [{"text": "核对阿里云 Token Plan 个人版到期，确认要不要续", "who": "本人", "thread": "T1", "fold_reason": "x"},
                                     {"text": "赵工代买的 24G Mac mini 预计 10-24 发货", "who": "赵工", "thread": "T0", "fold_reason": "x"},
                                     {"text": "先梳理 SKILL 流程，下周再沟通开会", "who": "蒋凤兰", "thread": "T0", "fold_reason": "x"}], "decisions": []},
                "todos": [{"text": "回复 Vijay：是否已和团队商定干这个项目", "who": "本人", "kind": "待办", "when": ""},
                          {"text": "看账号用量，定要不要用吴洋的供号渠道", "who": "本人", "kind": "待办", "when": ""},
                          {"text": "赵工代买的 24G Mac mini 预计 10-24 发货", "who": "赵工", "kind": "等对方", "when": "10-24"}],
                "decisions": [{"text": "阿里云不续"}]}
    html_d = os.path.join(core.TL_ROOT, "html")
    page_yest = view.render_day(day_data, None, None)
    open(os.path.join(html_d, f"{YEST}.html"), "w", encoding="utf-8", newline="").write(page_yest)          # newline=""：Windows 上不把 \n 写成 \r\n（后面按字节对比）
    index_html = view.render_index([day_data])
    open(os.path.join(html_d, "index.html"), "w", encoding="utf-8", newline="").write(index_html)
    open(os.path.join(html_d, "other.html"), "w", encoding="utf-8").write("<html><head><title>别的</title></head><body><h1>别的页</h1></body></html>")
    open(os.path.join(html_d, "nobody.html"), "w", encoding="utf-8").write("<html><h1>没有 body 标签的页面</h1>")
    ans_rows = [{"day": YEST, "time": TODAY + " 08:31", "message_id": "web-learned1", "text": "Vijay 那个我拒绝了；阿里云不续了", "source": "web", "kind": "feedback",
                 "page": {"type": "day", "path": f"/{YEST}.html", "day": YEST}, "page_type": "day"},
                {"day": YEST, "time": int(__import__("time").mktime(__import__("time").strptime(TODAY + " 07:01", "%Y-%m-%d %H:%M")) * 1000), "message_id": "manual-sess1", "text": "会话里本人亲口说的：Vijay 的事"},      # 手写进来的有的把时间记成毫秒时间戳      # 会话里说的（没有 source）：针对 YEST，不是在日页交的
                {"day": YEST, "time": TODAY + " 07:02", "message_id": "om_feishu1", "text": "飞书回复：第一个问题我办了", "questions": ["问题一"]},
                {"day": YEST, "time": TODAY + " 07:03", "message_id": "web-app1", "text": "手机 App 的日页里交的", "source": "web", "kind": "feedback",
                 "page": {"type": "day", "path": f"/{YEST}.html", "day": YEST, "via": "app"}, "page_type": "day"}]
    with open(answers, "a", encoding="utf-8") as f:
        f.write("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in ans_rows))
    os.makedirs(os.path.join(os.path.dirname(S.learned_path()), "results"), exist_ok=True)
    json.dump({"ts": "T1", "messages": ["web-learned1"], "result": {"day_facts": [{"day": YEST, "text": "页面待办『核对阿里云 Token Plan 个人版到期，确认要不要续』：本人说不续，不用阿里云", "source": "web-learned1"}]},
               "applied": {"ledger_changes": [{"ledger_id": "A1", "text": "回复 Vijay：是否已和团队商定干这个项目", "change": "done", "status_before": "open", "status_after": "done", "note": "本人说已经拒绝他了", "source": "web-learned1"}]}},
              open(os.path.join(os.path.dirname(S.learned_path()), "results", "T1.json"), "w", encoding="utf-8"), ensure_ascii=False)
    with open(S.learned_path(), "a", encoding="utf-8") as f:
        f.write(json.dumps({"message_id": "web-learned1", "learned_at": TODAY + "T08:39:49", "result": "results/T1.json", "counts": {"day_facts": 1, "ledger": 1}}) + "\n")
        f.write(json.dumps({"message_id": "web-app1", "learned_at": TODAY + "T08:40:00", "skipped": "只是应一声"}) + "\n")      # 手机 App 日页里交的那条：读过了（只是应一声）

    st, j, _ = call(port, "GET", f"/api/status?day={YEST}")
    by = lambda pre: [x for x in j["items"] if x["text"].startswith(pre)][0]
    vj, ali, lx, qf, uses = by("回复 Vijay"), by("核对阿里云"), by("赵工：赵工代买的"), by("蒋凤兰：先梳理"), by("看账号用量")
    check("GET /api/status?day=：条目按页面顺序编号，待办对上账本编号", st == 200 and j["ok"] and [x["n"] for x in j["items"]] == list(range(1, len(j["items"]) + 1)) and vj["ledger_id"] == "A1" and ali["ledger_id"] == "A2" and lx["ledger_id"] == "A3", str(j["items"])[:300])
    check("账本已办 → 徽标「已办」（done），带哪天和处理时刻、取最后一笔的说明", vj["st"]["label"] == "已办" and vj["st"]["tone"] == "done" and vj["st"]["at"] == "08:39" and "已经拒绝" in vj["st"]["note"], str(vj["st"]))
    check("账本不用做了 → 徽标「不用做了」（drop）", ali["st"]["label"] == "不用做了" and ali["st"]["tone"] == "drop", str(ali["st"]))
    check("账本在等某人 → 「在等赵工」（wait），不是等本人处理的待办", lx["st"]["label"] == "在等赵工" and lx["st"]["tone"] == "wait", str(lx["st"]))
    check("AI 代办（提醒日没到）→ 已安排（sched），放宽相似度能配上折叠的那条", qf["ledger_id"] == "A4" and qf["st"]["tone"] == "sched" and "AI 去办" in qf["st"]["label"], str(qf))
    check("还要本人处理的（账本 open、没安排）没有徽标", uses["ledger_id"] == "A5" and uses["st"] is None, str(uses))
    check("决定、问题条目没有账本编号和徽标，只可能有反馈标记", all(not x.get("ledger_id") and x["st"] is None for x in j["items"] if x["kind"] != "待办"))
    check("learn 读过的反馈：账本改动对上的待办标「已反馈 + 已处理 + 结果」", vj["fb"] and vj["fb"][0]["state"] == "processed" and vj["fb"][0]["at"] == "08:31" and vj["fb"][0]["done_at"] == "08:39" and "已办" in vj["fb"][0]["text"], str(vj["fb"]))
    check("当天事实里引的页面条目（页面待办『…』）也对上：阿里云那条标了反馈和本人怎么说的", ali["fb"] and "不续" in ali["fb"][0]["text"], str(ali["fb"]))
    check("没被反馈指到的条目不标反馈", not uses["fb"] and not lx["fb"])
    r0 = [r for r in j["recent"] if r["id"] == "web-learned1"][0]
    check("最近反馈：时间、在哪页交的、已处理 + 处理结果一句话（账本里哪件办了）", r0["id"] == "web-learned1" and r0["state"] == "processed" and r0["page"]["label"] == f"日页 {YEST[5:]}" and "已办" in r0["result"] and r0["text"].startswith("Vijay"), str(r0))
    fl = [r for r in j["feedback"] if r["id"] == "web-learned1"][0]
    check("接口兼容旧字段：feedback 行有 id、at、text、processed、processed_at", fl["processed"] is True and fl["processed_at"].startswith(TODAY) and "text" in fl)
    check("没有未读反馈时 pending_page 为 0", j["pending_page"]["n"] == 0)

    # 交反馈带页面信息
    pl = S.answers_path()
    st, f1, _ = call(port, "POST", "/api/feedback", body={"text": "总览上第二个我办了", "page": {"type": "index", "path": "/index.html", "hash": "#x", "open": ["done-" + YEST], "view": f"{YEST}#2"}})
    rec = [json.loads(ln) for ln in open(pl, encoding="utf-8")][-1]
    check("总览页交的反馈：day 记交的当天，page.type=index、path、hash、open、view 都记下，另记 page_type", st == 200 and rec["day"] == TODAY and rec["page_type"] == "index" and rec["page"]["type"] == "index" and rec["page"]["path"] == "/index.html" and rec["page"]["hash"] == "#x" and rec["page"]["open"] == ["done-" + YEST] and rec["page"]["view"] == f"{YEST}#2", str(rec)[:300])
    check("总览页反馈存的 page_items：近几天待办，带所属日期和账本编号", [x.get("day") for x in rec["page_items"]] == [YEST] * 3 and rec["page_items"][0].get("ledger_id") == "A1" and rec["page_items"][1].get("ledger_id") == "A5" and rec["page_items"][2].get("ledger_id") == "A3", str(rec["page_items"]))
    check("接口回的 row：来自总览页、已收到", f1["row"]["page"]["label"] == "总览页" and f1["row"]["state"] == "received", str(f1["row"]))
    st, f2, _ = call(port, "POST", "/api/feedback", body={"day": YEST, "text": "日页上的补充", "page": {"type": "day", "path": f"/{YEST}.html", "open": ["th-T1"] * 20, "hash": "#" + "x" * 500, "view": "th-T1"}})
    rec2 = [json.loads(ln) for ln in open(pl, encoding="utf-8")][-1]
    check("日页反馈：day 是那天、page 带展开的块（最多 12 个）、hash 截到 300、page_items 带账本编号", rec2["day"] == YEST and rec2["page"]["day"] == YEST and len(rec2["page"]["open"]) == 12 and len(rec2["page"]["hash"]) == 300 and any(x.get("ledger_id") == "A1" for x in rec2["page_items"]), str(rec2)[:200])
    st, f3, _ = call(port, "POST", "/api/feedback", body={"text": "别的页交的", "page": {"type": "other", "path": "/other.html"}})
    rec3 = [json.loads(ln) for ln in open(pl, encoding="utf-8")][-1]
    check("别的页面的反馈：page.type=other、path 记下，没有条目快照也不报错", st == 200 and rec3["page"]["type"] == "other" and rec3["page"]["path"] == "/other.html" and rec3["page_items"] == [] and rec3["day"] == TODAY, str(rec3)[:200])
    st, f4, _ = call(port, "POST", "/api/feedback", body={"day": YEST, "text": "老页面没带 page"})
    rec4 = [json.loads(ln) for ln in open(pl, encoding="utf-8")][-1]
    check("旧页面没带 page：按日页算（兼容）", st == 200 and rec4["page"]["type"] == "day" and rec4["page"]["path"] == f"/{YEST}.html" and rec4["page_type"] == "day")
    st, f5, _ = call(port, "POST", "/api/feedback", body={"text": "evil", "page": {"type": "evil", "path": "javascript:alert(1)\n", "open": [1, {"a": 1}, "ok"], "hash": 7}})
    check("page.type 不认识 → 按日页算，日页要有合法 day（没有 → 400）", st == 400, str(f5))
    st, f6, _ = call(port, "POST", "/api/feedback", body={"day": YEST, "text": "evil2", "page": {"type": "day", "path": "javascript:alert(1)", "open": [1, {"a": 1}, "ok"], "hash": 7, "view": ["x"]}})
    rec6 = [json.loads(ln) for ln in open(pl, encoding="utf-8")][-1]
    check("page 里的怪东西被清洗：path 不是 / 开头改回默认、open 只留字符串、hash/view 不是字符串变空", rec6["page"]["path"] == f"/{YEST}.html" and rec6["page"]["open"] == ["ok"] and rec6["page"]["view"] == "" and rec6["page"]["hash"] == "7")
    st, d1, _ = call(port, "POST", "/api/feedback", body={"text": "总览上第二个我办了", "page": {"type": "index"}})
    check("连点：同一页同一段话 60 秒内只收一条；同一段话换个页面算新的", d1.get("duplicate") and d1["id"] == f1["id"])
    st, d2, _ = call(port, "POST", "/api/feedback", body={"day": TODAY, "text": "总览上第二个我办了", "page": {"type": "day"}})
    check("同一段话在日页交 → 不算重复", st == 200 and not d2.get("duplicate"))

    st, j2, _ = call(port, "GET", f"/api/status?day={YEST}")
    check("没被 learn 读过的反馈：已收到、下次整理处理；这页的 pending_page 数对（日页那几条，不含总览页的）", j2["pending_page"]["n"] == 3 and any(r["state"] == "received" and r["result"] == ST.PENDING_TEXT for r in j2["recent"]) and all(x["fb"] == [] or x["fb"][0]["state"] == "processed" for x in j2["items"]), str(j2["pending_page"]))
    check("日页的反馈列表只放在这一天的日页交的（含手机 App 里交的）：会话里说的、飞书回复、总览页、别的页面的都不在", {r["page"]["type"] for r in j2["feedback"]} == {"day"} and all(r["day"] == YEST for r in j2["feedback"])
          and {"web-learned1", "web-app1"} <= {r["id"] for r in j2["feedback"]} and not ({"manual-sess1", "om_feishu1", f1["id"], f3["id"]} & {r["id"] for r in j2["feedback"]}), str([(r["id"], r["page"]["label"]) for r in j2["feedback"]]))
    check("顶部小条 recent 也只放这一页自己的，新的在前，每条带来自哪页（App 里交的标「手机 App · 日页」）", len(j2["recent"]) == len(j2["feedback"]) <= ST.RECENT_N and {r["id"] for r in j2["recent"]} == {r["id"] for r in j2["feedback"]}
          and j2["recent"][0]["at"] >= j2["recent"][-1]["at"] and [r["page"]["label"] for r in j2["recent"] if r["id"] == "web-app1"] == [f"手机 App · 日页 {YEST[5:]}"], str([r["page"]["label"] for r in j2["recent"]]))
    check("别处来的反馈单列 elsewhere（不丢）：针对这一天的会话里说的、飞书回复，带来自哪里；总览页、别的页面交的 day 记的是交的当天，不算这一天的", {r["id"] for r in j2["elsewhere"]} == {"manual-sess1", "om_feishu1"}
          and {r["id"]: r["page"]["label"] for r in j2["elsewhere"]} == {"manual-sess1": f"会话里说的（{YEST[5:]}）", "om_feishu1": f"飞书回复（{YEST[5:]}）"} and j2["elsewhere_n"] == 2, str(j2["elsewhere"])[:300])
    check("手写进来的反馈时间是毫秒时间戳 → 换成「日期 时:分」显示", [r["at"] for r in j2["elsewhere"] if r["id"] == "manual-sess1"] == [TODAY + " 07:01"] and ST.norm_time("2026-10-16 08:35") == "2026-10-16 08:35" and ST.norm_time(None) == "")
    st, ji, _ = call(port, "GET", "/api/status?page=index")
    its = ji["items"]
    check("GET /api/status?page=index：总览页上的待办（序号和页面上的 data-n 一致），带所属日期、账本编号和状态", st == 200 and [x["n"] for x in its] == [1, 2, 3] and its[0]["day"] == YEST and its[0]["st"]["label"] == "已办" and its[2]["st"]["label"] == "在等赵工" and its[1]["st"] is None, str(its)[:300])
    check("总览页的 pending_page 只算在总览页交的", ji["pending_page"]["n"] == 1 and [r["page"]["type"] for r in ji["feedback"]] == ["index"], str(ji["pending_page"]))
    ex_ids = {r["id"] for r in ji["elsewhere"]}
    check("总览页的反馈列表只放总览页交的；别处来的（日页、会话、飞书、别的页面）单列 elsewhere，不丢，也不含总览页自己的", [r["id"] for r in ji["feedback"]] == [f1["id"]] and [r["id"] for r in ji["recent"]] == [f1["id"]]
          and {"web-learned1", "web-app1", "manual-sess1", "om_feishu1", f3["id"]} <= ex_ids and f1["id"] not in ex_ids and ji["elsewhere_n"] >= len(ex_ids), str(sorted(ex_ids)))
    st, jf, _ = call(port, "GET", f"/api/feedback?day={TODAY}")
    check("旧接口 /api/feedback?day= 也只列在这天日页交的（总览页、别的页面交的 day 记交的当天，不算）", st == 200 and {r["page"]["type"] for r in jf["feedback"]} == {"day"} and d2["id"] in {r["id"] for r in jf["feedback"]} and not ({f1["id"], f3["id"]} & {r["id"] for r in jf["feedback"]}), str([(r["id"], r["page"]["type"]) for r in jf["feedback"]]))
    check("总览页上待办的反馈标记：和日页一样（learn 读过的那条账本改动）", its[0]["fb"] and its[0]["fb"][0]["state"] == "processed", str(its[0]["fb"]))
    check("只有一天也能搜索和直达，等对方单独标明",
          'id="idx-q"' in index_html and f'class="idx-latest" href="{YEST}.html"' in index_html
          and index_html.count('<small class="td-role">等对方</small>') == 1)
    sample = {"day": TODAY, "headline": "<今天> & 记录", "story": "这里是一句完整的话。后半段不作摘要。",
              "core": [{"title": "这里是一句完整的话"}, {"title": "另一件事"}],
              "todos": [{"text": "收集资料", "judge": {"owner": "AI"}}, {"text": "等待对方", "judge": {"owner": "对方"}}]}
    multi = view.render_index([day_data, dict(sample, agent=[])])
    check("最近一天按日期选，标题安全转义，摘要不重复，保留不同的重点",
          f'class="idx-latest" href="{TODAY}.html"' in multi and "&lt;今天&gt; &amp; 记录" in multi
          and multi.count("这里是一句完整的话") == 1 and "另一件事" in multi and "后半段不作摘要" not in multi)
    check("待办分工和日页一致，没启用代办时忽略研判分工，反馈编号与快照不变",
          multi.count('class="td-role"') == 3 and 'class="td-role">AI 代办' in multi
          and 'class="td-role"' not in view.render_index([sample])
          and view._index_payload_items([sample]) == view._index_payload_items([dict(sample, agent=[])]))
    check("空总览没有空入口", 'class="idx-latest"' not in view.render_index([]) and 'id="idx-q"' not in view.render_index([]))
    check("日页仅从已显示的决定、待办和确认原文构造定位列表", 'buildTodo();buildReadingJumps();' in page_yest
          and '".vp .vtags .vtag."' in page_yest and 'id="reading-jumps"' in page_yest)
    li_n = [int(x) for x in _re.findall(r'<li data-n="(\d+)"', index_html)]
    check("总览页 HTML：待办 li 的 data-n 和 payload 条目一一对上，payload 里嵌了条目", li_n == [1, 2, 3] and '"page": "index"' in index_html and index_html.count('id="tl-fb-kit"') == 1 and 'id="s-fbbar"' in index_html and 'id="s-fb"' in index_html)
    check("日页 HTML：带反馈框的脚本和「我的反馈」位置，样式只嵌一份", page_yest.count('id="tl-fb-kit"') == 1 and 's-fbbar' in page_yest and page_yest.count(".fbbar{") == 1)
    st, j3, _ = call(port, "GET", "/api/status?page=other")
    check("GET /api/status?page=other 能用，没有条目", st == 200 and j3["items"] == [] and j3["pending_page"]["n"] == 1, str(j3["pending_page"]))
    for bad in ("/api/status?page=evil", "/api/status?day=abc"):
        st, _, _ = call(port, "GET", bad)
        check(f"status 参数不合法 → 400：{bad}", st == 400, str(st))
    st, _, _ = call(port, "GET", "/api/status?page=index", headers={"Host": "evil.com"})
    check("/api/status 也过 Host 检查", st == 403)
    st, _, _ = call(port, "POST", "/api/status", body={})
    check("/api/status 只能 GET（POST 404）", st == 404)

    # learn 读过之后（含只是应一声的跳过）状态变成已处理
    with open(S.learned_path(), "a", encoding="utf-8") as f:
        f.write(json.dumps({"message_id": f1["id"], "learned_at": TODAY + "T09:10:00", "skipped": "只是应一声"}) + "\n")
    st, ji2, _ = call(port, "GET", "/api/status?page=index")
    row_f1 = [r for r in ji2["feedback"] if r["id"] == f1["id"]][0]
    check("跳过的反馈：state=processed、结果「只是应一声，没有要处理的」", row_f1["state"] == "processed" and row_f1["result"] == ST.SKIP_TEXT and ji2["pending_page"]["n"] == 0, str(row_f1))

    st, fa, _ = call(port, "POST", "/api/feedback", body={"text": "App 总览页里交的", "page": {"type": "index", "path": "/index.html", "via": "app"}})
    st, fe, _ = call(port, "POST", "/api/feedback", body={"day": YEST, "text": "evil via", "page": {"type": "day", "via": "evil"}})
    recs = [json.loads(ln) for ln in open(pl, encoding="utf-8")]
    ra, re_ = [x for x in recs if x["message_id"] == fa["id"]][0], [x for x in recs if x["message_id"] == fe["id"]][0]
    check("页面脚本认出手机 App 就带 via=app，serve 记进 page.via；别的值不信、网页交的不带这个字段；标签是「手机 App · 总览页」", ra["page"].get("via") == "app" and "via" not in re_["page"] and fa["row"]["page"]["label"] == "手机 App · 总览页" and fe["row"]["page"]["label"] == f"日页 {YEST[5:]}", str(ra["page"]) + str(re_["page"]))

    # 标签带页面信息
    st, tg, _ = call(port, "POST", "/api/tag", body={"day": YEST, "tag": "已办", "ledger_id": "A5", "text": "看账号用量，定要不要用吴洋的供号渠道", "page": {"type": "day", "path": f"/{YEST}.html", "open": ["th-T1"]}})
    tagrec = [json.loads(ln) for ln in open(pl, encoding="utf-8")][-1]
    check("网页标签也记在哪个页面标的", st == 200 and tagrec["kind"] == "tag" and tagrec["page"]["open"] == ["th-T1"] and tagrec["page_type"] == "day")
    st, j4, _ = call(port, "GET", f"/api/status?day={YEST}")
    uses4 = [x for x in j4["items"] if x["text"].startswith("看账号用量")][0]
    check("网页上标了已办之后：状态接口里这条变成「已办」，来源是网页（页面据此不重复显示）", uses4["st"]["label"] == "已办" and uses4["st"]["by"] == "web" and j4["tags"]["A5"]["tag"] == "已办", str(uses4["st"]))

    # 每个 html 页面都有反馈框：别的页送出时塞一份，日页、总览页自己带了不重复塞
    st, body, r = call(port, "GET", "/other.html")
    t = body.decode()
    check("别的 html 页：送出时塞进反馈框（脚本、样式、启动），塞在 </body> 前，只塞一份", st == 200 and t.count('id="tl-fb-kit"') == 1 and t.index('id="tl-fb-kit"') < t.index("</body>") and 'TLFB.init({type:"other"' in t and "别的页" in t and int(r.getheader("Content-Length")) == len(body), str(len(t)))
    st, body, _ = call(port, "GET", "/nobody.html")
    check("没有 </body> 的页面：接在末尾", st == 200 and body.decode().count('id="tl-fb-kit"') == 1 and body.decode().startswith("<html><h1>没有 body"))
    st, body, _ = call(port, "GET", f"/{YEST}.html")
    check("日页自己带了反馈框，送出时不重复塞", st == 200 and body.decode() == page_yest)
    st, body, _ = call(port, "GET", "/")
    check("总览页同样不重复塞", st == 200 and body.decode() == index_html)
    st, body, r = call(port, "HEAD", "/other.html")
    check("HEAD 别的页：Content-Length 是塞完之后的", st == 200 and int(r.getheader("Content-Length")) > len(open(os.path.join(html_d, "other.html"), "rb").read()))
    check("fbkit.snippet 自带基础样式变量（别的页没有 view.py 的 :root）", "--ink3" in fbkit.snippet() and "TLFB.init" in fbkit.snippet())
    # 页面里的脚本语法没错（node 在才查）：日页、总览页、塞进别的页的那份
    import shutil as _sh
    import subprocess as _sp
    if _sh.which("node"):
        def js_ok(html, tag):
            for k, m in enumerate(_re.finditer(r"<script(?![^>]*application/json)[^>]*>(.*?)</script>", html, _re.S)):
                fp = os.path.join(TMP, f"chk-{tag}-{k}.js")
                open(fp, "w", encoding="utf-8").write(m.group(1))
                if _sp.run(["node", "--check", fp], capture_output=True).returncode != 0:
                    return False
            return True
        check("页面脚本语法：日页、总览页、塞进别的页的反馈框（node --check）", js_ok(page_yest, "day") and js_ok(index_html, "idx") and js_ok(fbkit.snippet(), "snip"))
    # 隔了一道：反馈接口的三道防护对新接口仍然有效
    st, _, _ = call(port, "POST", "/api/feedback", body={"day": YEST, "text": "x", "page": {"type": "day"}}, headers={"Origin": "http://evil.com"})
    check("带 page 的反馈同样过同源检查", st == 403)

    # 手机 App「时间线」标签内嵌显示网页，只多一个 /api/app/latest
    st, body, _ = call(port, "GET", "/api/app/latest")
    check("GET /api/app/latest：给出最新有页面的日子", st == 200 and body["ok"] and body["day"] == TODAY, str(body)[:200])
    st, _, _ = call(port, "GET", "/api/app/latest", headers={"Host": "evil.com"})
    check("App 接口同样过 Host 检查", st == 403, str(st))

    srv.shutdown()
    print("全部通过" if not check.failed else f"失败 {check.failed} 项")
    sys.exit(1 if check.failed else 0)


if __name__ == "__main__":
    main()
