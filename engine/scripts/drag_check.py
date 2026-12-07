#!/usr/bin/env python3
"""拖拽检查（真机）：下拉快捷设置，把亮度滑块往下拖一截，系统亮度值要明显变小；再往上拖到滑块顶，要明显变大；最后按原值写回、收起通知栏。
滑块位置按测试机（设备清单里 key 为 test 的那台）的快捷设置排版写死（压缩坐标 x=218，填充顶边 y≈252，往下拖到 300）；换机型或系统版本后排版变了要重对。
用法：python3 scripts/drag_check.py    输出末尾 DRAG OK 或 DRAG FAIL。亮度最后会还原；中途异常也会按原值写回。"""
import os, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import devices  # noqa: E402
import prconfig  # noqa: E402
import phone_conf as PC  # noqa: E402
PH = [sys.executable, os.path.join(HERE, "ph.py")]
_D = PC.need_phone("drag_check.py")  # 没配手机：打印「[跳过]」退出 0（要在 devices.key() 之前，没清单时 key() 会直接报错）
if devices.key() != "test" and not os.environ.get("DRAG_CHECK_FORCE"):
    sys.exit("drag_check 的滑块位置是按测试机的快捷设置排版写死的，主力机 1220x2712 排版不同，拖下去可能拖到别的东西。"
             "要跑就先在主力机上量好位置改脚本，再设 DRAG_CHECK_FORCE=1。")
ADB = [prconfig.tool("adb"), "-s", PC.adb_target(_D) or _D["usb"], "shell"]


def ph(*a):
    return subprocess.run(PH + list(a), capture_output=True, text=True, timeout=60).stdout


def bright():
    return int(subprocess.run(ADB + ["settings", "get", "system", "screen_brightness"], capture_output=True, text=True, timeout=20).stdout.strip() or 0)


orig = bright()
problems = []
try:
    ph("notif", "--settings")
    time.sleep(1.2)
    ph("drag", "218", "252", "218", "300")
    time.sleep(0.8)
    low = bright()
    if not low < orig - 40:
        problems.append(f"往下拖亮度没明显变小：{orig}→{low}")
    ph("drag", "218", "300", "218", "215")  # 往上拖到滑块顶：亮度要比刚才大很多
    time.sleep(0.8)
    back = bright()
    if not back > low + 60:
        problems.append(f"往上拖亮度没明显变大：{low}→{back}")
finally:
    subprocess.run(ADB + ["settings", "put", "system", "screen_brightness", str(orig)], capture_output=True, timeout=20)  # 一律按原值写回（只改亮度，可逆；自动亮度会自己调，原值每次可能不同）
    ph("notif", "--close")
print(f"亮度 原{orig}→下拖{low if 'low' in dir() else '?'}→回拖{back if 'back' in dir() else '?'}")
print("DRAG OK" if not problems else "DRAG FAIL：" + "；".join(problems))
sys.exit(0 if not problems else 1)
