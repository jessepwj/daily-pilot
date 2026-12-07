"""devices：读手机清单（配置里的 devices.file，缺省 ~/.config/personal-record/devices.json，样例见 config/devices.example.json），
按环境变量 PHONE_ID 选当前这台手机（不设就是配置里的 devices.default，缺省 main）。
别的脚本用 devices.cur() 拿 usb 序列号、私网地址、局域网地址、分辨率、状态文件后缀，不再写死机型。
没配手机（清单文件不在）：all_devices() 返回空表、configured() 为假，数据目录、网页那一头据此把手机那条线画灰、不报错；
只有真要连手机的 key()/cur() 才退出并说清怎么配。"""
import json, os

import prconfig

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def file_path():
    return prconfig.path("devices.file")


def all_devices():
    """{key: 设备信息}。清单文件不在（没配手机）返回空表；文件在但读不出来或格式不对：退出并说清。"""
    p = file_path()
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        raise SystemExit(f"手机清单 {p} 读不出来：{e}")
    if not isinstance(d, dict):
        raise SystemExit(f"手机清单 {p} 的最外层必须是 JSON 对象（设备 key → 信息）")
    return {k: v for k, v in d.items() if not k.startswith("_") and isinstance(v, dict)}


def configured():
    """有没有配手机（清单里至少有一台）。"""
    return bool(all_devices())


def default_key():
    return os.environ.get("PHONE_ID") or prconfig.get("devices.default") or "main"


def key():
    k = default_key()
    devs = all_devices()
    if k not in devs:
        if not devs:
            raise SystemExit(f"没配手机：手机清单 {file_path()} 不在。照 config/devices.example.json 写一份放到那里（或在配置里用 devices.file 指过去）；PHONE_ID={k}")
        raise SystemExit(f"PHONE_ID={k} 不在手机清单 {file_path()} 里（有：{', '.join(devs)}）")
    return k


def cur():
    k = key()
    c = dict(all_devices()[k])
    c["key"] = k
    ts, lan = c.get("ts_ip"), c.get("lan")
    ok = lambda v: bool(v) and "REPLACE_ME" not in str(v)
    c["remote"] = (ts + ":5555") if ok(ts) else (lan + ":5555") if ok(lan) else c.get("usb", "")
    return c


def rec_button(c=None):
    """录音机主页底部圆按钮：横向居中，纵向约 90.5%（1080x2400 实测 540,2172；1220x2712 实测 608,2456）。"""
    w, h = (c or cur())["size"]
    return w // 2, round(h * 0.905)
