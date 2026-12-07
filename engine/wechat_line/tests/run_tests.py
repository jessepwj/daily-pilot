#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""微信线测试入口：python3 wechat_line/tests/run_tests.py [-v] [名字片段 …]

跑 tests/ 下所有 test_*.py（标准库 unittest，不需要装任何包）。全部在临时目录里，用虚构数据：
不连任何机器、不解密、不调模型、不读真实配置和聊天、不写 ~/.config。
单个文件也能直接跑：python3 -m unittest test_pipeline（在 tests 目录里）。
"""
import os
import sys
import unittest
from pathlib import Path

os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")
sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))


def main(argv):
    verbose = "-v" in argv
    names = [a for a in argv if not a.startswith("-")]
    suite = unittest.TestSuite()
    for f in sorted(HERE.glob("test_*.py")):
        if names and not any(n in f.stem for n in names):
            continue
        if f.stem == "test_prepare" and not any((d / "find_all_keys_windows.py").is_file() for d in (HERE.parent.parent.parent / "daily_pilot" / "wechat" / "_keyscan", HERE.parent.parent / "third_party" / "wechat-decrypt")):
            print("跳过 test_prepare：Windows 准备脚本要 Daily Pilot 自带的取密钥文件（daily_pilot/wechat/_keyscan），这个目录布局里没有")
            continue
        suite.addTests(unittest.defaultTestLoader.loadTestsFromName(f.stem))
    res = unittest.TextTestRunner(verbosity=2 if verbose else 1).run(suite)
    return 0 if res.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
