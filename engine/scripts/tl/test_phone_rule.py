"""test_phone_rule：「手机号、邮箱不遮」的规矩在时间线这一层的自测——手机号、邮箱不遮；身份证号、卡号等别的长数字照旧遮（全用造出来的假号码，不碰真数据）。
  覆盖 tl/collect.py 的 _mask（短信标题里的长数字）、_tail（没存联系人的号码当名字用）和 tl/export.py 的 _clean（写进知识库 / 飞书的整理结论）。
  cd scripts && python3 -m tl.test_phone_rule
测试用的“手机号、身份证号、卡号”现拼，不以整串字面量写在文件里。
"""
import os
import sys

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
from tl import collect as C  # noqa: E402
from tl import export as E  # noqa: E402

PHONE = "138" + "1234" + "5678"                         # 11 位手机号
PHONE86 = "86" + PHONE                                   # 带 86 前缀
IDNO = "110101" + "1990" + "0101" + "123X"               # 18 位身份证号
IDNO_N = "110101" + "1990" + "0101" + "1234"             # 18 位纯数字
CARD = "6222" + "0212" + "3456" + "7890" + "123"         # 19 位卡号
LAND = "028" + "8765" + "4321"                           # 10 位座机（带区号）
PHONE12 = PHONE + "9"                                    # 12 位：不是手机号，不能放行
FAILED = []


def check(name, ok, info=""):
    print(("通过 " if ok else "失败 ") + name + (f"  {info}" if info and not ok else ""))
    if not ok:
        FAILED.append(name)


def main():
    # collect._mask：短信 / 通知标题里的长数字
    out = C._mask(f"收到验证 {PHONE} 来电，身份证 {IDNO_N}，卡 {CARD}，户号 {PHONE12}")
    check("collect._mask：11 位手机号原样留下", PHONE in out, out)
    check("collect._mask：身份证号、卡号、12 位数字照旧遮中间", IDNO_N not in out and CARD not in out and PHONE12 not in out and "11…34" in out and "62…23" in out, out)
    check("collect._mask：86 开头的手机号原样，7 位以上的别的数字（座机）照旧遮", PHONE86 in C._mask(PHONE86) and C._mask(LAND) != LAND and "…" in C._mask(LAND), (C._mask(PHONE86), C._mask(LAND)))
    check("collect._mask：6 位以内的数字（验证码以外的小数）不动", C._mask("金额 123456") == "金额 123456")
    # collect._tail：没存联系人的号码当名字
    check("collect._tail：手机号写完整号码（+86 的也原样）", C._tail(PHONE) == PHONE and C._tail("+" + PHONE86) == "+" + PHONE86, (C._tail(PHONE), C._tail("+" + PHONE86)))
    check("collect._tail：座机、短号、服务号仍只写尾号；空的写「陌生号码」", C._tail(LAND) == "尾号4321" and C._tail("10086") == "尾号0086" and C._tail("") == "陌生号码" and C._tail(None) == "陌生号码",
          (C._tail(LAND), C._tail("10086"), C._tail("")))
    check("collect._tail：12 位数字不是手机号，只写尾号", C._tail(PHONE12) == "尾号" + PHONE12[-4:], C._tail(PHONE12))
    # export._clean：写进知识库 / 飞书的结论
    out = E._clean(f"联系{PHONE}（备用 {PHONE86}）\n身份证 {IDNO_N} 卡 {CARD} 订单 {PHONE12}")
    check("export._clean：手机号（含 86 前缀）原样留下", PHONE in out and PHONE86 in out, out)
    check("export._clean：身份证号、卡号、12 位订单号照旧换成「…」", IDNO_N not in out and CARD not in out and PHONE12 not in out and out.count("…") >= 3, out)
    check("export._clean：换行压成空格；None 当空串", "\n" not in out and E._clean(None) == "")
    return len(FAILED)


if __name__ == "__main__":
    n = main()
    print("\n" + ("全部通过" if not n else f"{n} 项失败"))
    sys.exit(1 if n else 0)
