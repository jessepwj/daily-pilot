"""Adding a computer on the phone's PC page: scan, paste, or by hand."""

import json
import os
import re
import sys

import phone_page
import pytest
from phone_page import Computer, Phone, row, talk

pytestmark = pytest.mark.skipif(bool(os.environ.get("CI")) or sys.platform == "win32" or not phone_page.browser(), reason="needs Chrome, not on CI")

LINK = "http://192.168.1.10:18766/c#k=abcdefghijklmnopqrstuv&f=AAAAAAAAAAAAAAAAAAAAAA&a=192.168.1.10,100.64.0.9"
NOT_FOUND = {"ok": False, "code": "unreachable", "error": "没找到这台电脑", "how": "手机和电脑要连着同一个 Wi-Fi"}
EXPIRED = {"ok": False, "code": "expired", "error": "这个二维码过期了", "how": "在电脑上点「换一个」，再扫一次。"}
MODAL = "document.getElementById('addModal').classList.contains('on')"
ALL = "[].map.call(document.querySelectorAll('#noHostAdd, #addModal.on #addBox'), e => e.innerText).join('|')"


def computer(words):
    c = Computer(claude=[row("claude", "m1", words)])
    c.talks = {"m1": talk("claude", words, words)}
    return c


@pytest.fixture
def phone():
    made = []

    def start(hosts=1):
        """A phone with this many computers; `new` is one it does not know yet, and what connecting says is up to the test."""
        p = Phone(mac=computer("书房"), new=computer("新来的"))
        made.append(p)
        about = [{"id": i, "name": i.upper(), "short": i.upper(), "os": "macos", "has_hub": True, "default_host": i == "mac"} for i in ("mac", "new")]
        p.load()
        p.js(f"localStorage.clear(); localStorage.hosts = {json.dumps(json.dumps(about[:hosts]))}; window.onpagehide = null")
        reload(p)
        p.new = about[1]
        return p

    yield start
    for p in made:
        errors = p.js("window.errors || []")
        p.close()
        assert not errors


def reload(p):
    p.js("window.gone = true")
    p.cmd("Page.reload")
    p.until("!window.gone && document.readyState === 'complete' && !!window.dpPcRefresh")
    # What the App does with a link is said by the test, when it is time: answer(...) below.
    p.js("window.asked = []; DP_PC.connectLink = (id, link) => { asked.push([id, link]); }; DP_PC.copiedLink = () => window.clip || ''")


def answer(p, res, nth=-1):
    p.until("asked.length > 0")
    asked = p.js("asked")[nth]
    if res.get("ok"):
        host = json.dumps({**p.new, "id": res["host_id"]})
        p.js(f"(() => {{ const h = {host}, l = hosts(); if (!l.some(x => x.id === h.id)) hosts([...l, h]); }})()")
    p.js(f"__dpHubCb({asked[0]}, {json.dumps(json.dumps(res))})")
    return asked[1]


def scanned(p, link=LINK, ask=False):
    p.js(f"dpPcLink({json.dumps(json.dumps({'link': link, 'ask': ask}))})")


def says(p, *words):
    for w in words:
        p.until(f"({ALL}).indexOf({json.dumps(w)}) >= 0")


def test_a_phone_without_a_computer_starts_with_the_two_ways(phone):
    p = phone(hosts=0)
    says(p, "扫一扫", "粘贴", "给我连接手机的二维码", "手动填写")
    assert p.js("getComputedStyle(document.querySelector('.composer')).display") == "none"
    p.tap("#noHostAdd [data-add=scan]")
    assert p.js("told.scanLink.length") == 1
    scanned(p)
    says(p, "正在连接", "192.168.1.10")
    assert not p.js(MODAL)
    assert answer(p, {"ok": True, "host_id": "new", "known": False}) == LINK
    p.shows("答：新来的")
    assert p.toast == "已连上：NEW"
    assert p.js("getComputedStyle(document.querySelector('.composer')).display") == "flex"


def test_another_one_is_added_and_becomes_the_one_in_use(phone):
    p = phone()
    p.shows("答：书房")
    p.tap("#btnOpenHosts")
    p.tap("#btnAddHost")
    says(p, "扫一扫", "粘贴")
    assert p.js("document.querySelectorAll('#addModal input').length") == 1  # the eight fields are not in the way
    scanned(p)
    answer(p, {"ok": True, "host_id": "new", "known": False})
    p.shows("答：新来的")
    assert not p.js(MODAL) and "NEW" in p.link
    assert p.js("hosts().find(h => h.default_host).id") == "new"


def test_scanning_one_that_is_there_already_goes_on_with_it(phone):
    p = phone()
    p.shows("答：书房")
    scanned(p)
    answer(p, {"ok": True, "host_id": "mac", "known": True})
    p.until("document.getElementById('toast').textContent === '又连上了：MAC'")
    p.shows("答：书房")
    assert p.js("hosts().length") == 1 and not p.js(MODAL)


def test_what_went_wrong_stays_on_the_sheet_with_what_to_do(phone):
    p = phone()
    scanned(p)
    answer(p, NOT_FOUND)
    says(p, "没找到这台电脑", "同一个 Wi-Fi", "再试一次", "扫一扫")
    p.tap("#addBox [data-add=again]")
    p.until("asked.length === 2")
    assert answer(p, EXPIRED) == LINK
    says(p, "过期了", "换一个")
    assert p.js("!document.querySelector('#addBox [data-add=again]')")  # the same code will not get any better
    p.js("dpPcBack()")
    p.tap("#btnOpenHosts")
    p.tap("#btnAddHost")
    assert "过期" not in p.js(ALL)


def test_paste_takes_the_link_that_was_copied_and_connects(phone):
    p = phone(hosts=0)
    p.tap("#noHostAdd [data-add=paste]")
    says(p, "没找到复制好的链接", "点「复制」")
    p.js(f"window.clip = {json.dumps('用这个：' + LINK)}")
    p.tap("#noHostAdd [data-add=paste]")
    assert LINK in answer(p, NOT_FOUND)
    # held down and pasted by hand: no button needed
    p.js(f"(() => {{ const i = document.querySelector('#noHostAdd input'); i.value = {json.dumps(LINK)}; i.dispatchEvent(new InputEvent('input', {{bubbles: true, inputType: 'insertFromPaste'}})); }})()")
    p.until("asked.length === 2")
    answer(p, NOT_FOUND)
    # something else typed in: the button now connects, and the App says what is wrong with it
    p.js("(() => { const i = document.querySelector('#noHostAdd input'); i.value = 'abc'; i.dispatchEvent(new InputEvent('input', {bubbles: true})); })()")
    assert p.js("document.querySelector('#noHostAdd [data-add=paste]').textContent") == "连接" and p.js("asked.length") == 2
    p.tap("#noHostAdd [data-add=paste]")
    assert answer(p, {"ok": False, "code": "not_a_link", "error": "这不是电脑上给的链接", "how": "整条发到手机上。"}) == "abc"
    says(p, "这不是电脑上给的链接")


def test_from_a_browser_it_asks_first(phone):
    p = phone()
    p.shows("答：书房")
    scanned(p, ask=True)
    says(p, "要连上 192.168.1.10 这台电脑吗")
    assert p.js("asked.length") == 0
    p.tap("#addBox [data-add=no]")
    assert not p.js(MODAL) and p.js("asked.length") == 0
    scanned(p, ask=True)
    p.tap("#addBox [data-add=yes]")
    answer(p, {"ok": True, "host_id": "new", "known": False})
    p.shows("答：新来的")


def test_a_link_that_came_while_the_page_was_not_there_is_taken_up(phone):
    for hosts in (0, 1):
        p = phone(hosts=hosts)
        p.js(f"sessionStorage.link = {json.dumps(json.dumps({'link': LINK, 'ask': True}))}")
        reload(p)
        says(p, "要连上 192.168.1.10")


def test_closed_while_connecting_a_failure_is_not_brought_up_but_success_counts(phone):
    p = phone()
    p.shows("答：书房")
    scanned(p)
    p.js("dpPcBack()")
    assert not p.js(MODAL)
    answer(p, NOT_FOUND)
    assert not p.js(MODAL)
    scanned(p)
    p.tap("#btnAddClose")
    answer(p, {"ok": True, "host_id": "new", "known": False})
    p.shows("答：新来的")


def test_the_way_back_goes_one_sheet_at_a_time(phone):
    p = phone()
    p.tap("#btnOpenHosts")
    p.tap("#btnAddHost")
    p.tap("#addBox [data-add=form]")
    assert "扫码或者粘贴链接" in p.js("document.getElementById('editModal').innerText")
    assert p.js("told.setCanGoBack.slice(-1)[0][0]") is True
    p.js("dpPcBack()")
    assert p.js(MODAL)
    p.js("dpPcBack()")
    assert not p.js(MODAL) and p.js("told.setCanGoBack.slice(-1)[0][0]") is False


def test_the_form_still_adds_and_edits(phone):
    p = phone()
    p.shows("答：书房")
    p.js("DP_PC.saveHost = j => { window.saved = JSON.parse(j); return JSON.stringify({ok: true, host_id: 'mac'}); }")
    p.tap("#btnOpenHosts")
    p.tap("[data-hedit]")
    assert p.js("document.getElementById('editTitle').textContent") == "编辑电脑" and p.js("document.getElementById('editTip').offsetParent === null")
    p.js("dpPcBack()")
    p.tap("#btnOpenHosts")
    p.tap("#btnAddHost")
    p.tap("#addBox [data-add=form]")
    p.js("document.getElementById('fLan').value = '192.168.1.10'")
    p.tap("#btnEditSave")
    assert p.js("saved.lan_ips") == ["192.168.1.10"] and not p.js(MODAL)


def test_the_page_calls_nothing_the_app_does_not_have():
    root = phone_page.PAGE.parents[2]
    tab = (root / "src/app/dailypilot/companion/PcTabView.java").read_text(encoding="utf-8")
    there = set(re.findall(r"@JavascriptInterface public \w+ (\w+)\(", tab))
    called = set(re.findall(r"DP_PC\.(\w+)", phone_page.PAGE.read_text(encoding="utf-8")))
    assert called <= there, called - there
    page = phone_page.PAGE.read_text(encoding="utf-8")
    assert all(f"window.{fn} =" in page for fn in re.findall(r'(?:tellPage\("|window\.)(dpPc\w+)', tab))
