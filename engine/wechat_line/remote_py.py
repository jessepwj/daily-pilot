#!/usr/bin/env python3
"""把 remote_export.py 送到「开着 PC 微信的 Windows」上运行，只读、Windows 上不落任何文件。两种跑法（wechat.mode）：

  local   本机就是那台 Windows：直接用 wechat.python（装好依赖的 venv）起 remote_export.py，不经 SSH。
  remote  电脑是 Mac：经 SSH 把脚本从 stdin 送进 Windows，由那边的 venv python 在内存里执行。
          主机、用户、端口、私钥、Windows 上的目录和 python 都走配置（wechat.remote.*、wechat.decrypt_dir、wechat.python），代码里不写死。

参数以 JSON 放进环境变量 WXL_ARGS 交给导出脚本，脚本所在目录（config.json、all_keys.json 的位置）放在 WXL_SRC。
导出脚本的 stdout 原样（字节）返回，由 fetch_stream.parse_stream 解码。

作为模块用：run_remote（fetch_stream 调）；命令行：remote_py.py [--show] script.py '{"k": 1}'（--show 只打印将要执行的命令，不执行）。
"""
from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import wxl_config as wc  # noqa: E402

_run = subprocess.run   # 测试里换成桩，不真的起进程

BOOT = r"""
$ErrorActionPreference='Continue'
$OutputEncoding=New-Object System.Text.UTF8Encoding $false
[Console]::OutputEncoding=New-Object System.Text.UTF8Encoding $false
$env:PYTHONIOENCODING='utf-8'
$env:PYTHONUTF8='1'
$env:PYTHONDONTWRITEBYTECODE='1'
$env:WXL_ARGS=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('%(args)s'))
$env:WXL_SRC='%(src)s'
$b64=[Console]::In.ReadToEnd()
$py='%(py)s'
Set-Location -LiteralPath $env:WXL_SRC
$b64 | & $py -c "import sys,base64;exec(compile(base64.b64decode(sys.stdin.read().strip().lstrip(chr(65279))).decode('utf-8'),'wxl_remote','exec'))"
exit $LASTEXITCODE
"""


class TransportError(RuntimeError):
    pass


def encode_powershell(script: str) -> str:
    """Windows PowerShell 的 -EncodedCommand 要 UTF-16LE 的 base64。"""
    return base64.b64encode(script.encode("utf-16le")).decode("ascii")


def _ps_quote(s: str) -> str:
    return s.replace("'", "''")


def ssh_base(r: dict) -> list:
    """ssh 命令前半段（到主机为止）。BatchMode：缺密钥时直接失败，不在定时任务里卡着等输入密码。"""
    host, user = r["host"], r["user"]
    if not host:
        raise TransportError("wechat.remote.host 没配")
    if host.startswith("-") or user.startswith("-") or any(c.isspace() for c in host + user):
        raise TransportError("wechat.remote.host / user 不合法（有空格或以 - 开头）")
    argv = [r["ssh"], "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "StrictHostKeyChecking=accept-new",
            "-o", "ConnectTimeout=8", "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=2"]
    if r["key"]:
        argv += ["-i", os.path.expanduser(r["key"])]
    if r["port"]:
        argv += ["-p", str(r["port"])]
    if user:
        argv += ["-l", user]
    return argv + [host]


def build_remote(script_path, args: dict | None = None, *, remote_cfg: dict | None = None, src: str | None = None, py: str | None = None) -> dict:
    """remote 模式要执行的东西：{argv, input}。argv 的最后一项是整条远程命令（PowerShell -EncodedCommand），input 是脚本本体的 base64（走 stdin）。"""
    r = remote_cfg or wc.remote()
    src = src or wc.decrypt_dir()
    py = py or wc.python_exe()
    if not src or not py:
        raise TransportError("wechat.decrypt_dir 没配：写 Windows 上放 config.json 和 all_keys.json 的目录")
    code = Path(script_path).read_bytes()
    argb = base64.b64encode(json.dumps(args or {}, ensure_ascii=False).encode("utf-8")).decode()
    boot = BOOT % dict(args=argb, src=_ps_quote(src), py=_ps_quote(py))
    cmd = ("powershell.exe -NoLogo -NoProfile -NonInteractive -InputFormat Text -OutputFormat Text "
           f"-ExecutionPolicy Bypass -EncodedCommand {encode_powershell(boot)}")
    return {"argv": ssh_base(r) + [cmd], "input": base64.b64encode(code)}


def build_local(script_path, args: dict | None = None, *, src: str | None = None, py: str | None = None) -> dict:
    """local 模式要执行的东西：{argv, env, cwd}。"""
    src = src or wc.decrypt_dir()
    py = py or wc.python_exe()
    if not src or not py:
        raise TransportError("wechat.decrypt_dir / wechat.python 没配")
    env = dict(os.environ)
    env.update({"PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1",
                "WXL_ARGS": json.dumps(args or {}, ensure_ascii=False), "WXL_SRC": src})
    return {"argv": [py, str(script_path)], "env": env, "cwd": src if os.path.isdir(src) else None}


def describe(script_path, args: dict | None = None) -> dict:
    """给 --dry-run 看的：将要执行什么（不执行、不读密钥；远程命令只列 ssh 部分，不贴整段脚本）。"""
    if wc.mode() == "local":
        b = build_local(script_path, args)
        return {"mode": "local", "argv": b["argv"], "cwd": b["cwd"], "env": {"WXL_SRC": b["env"]["WXL_SRC"], "WXL_ARGS": json.loads(b["env"]["WXL_ARGS"])}}
    b = build_remote(script_path, args)
    return {"mode": "remote", "argv": b["argv"][:-1] + ["powershell.exe … -EncodedCommand <启动脚本，内含 decrypt_dir 和 python 路径>"],
            "stdin": f"remote_export.py 本体的 base64（{len(b['input'])} 字节）"}


def run_remote(script_path: Path, args: dict | None = None, timeout: int = 900, stdout_to=None):
    """按 wechat.mode 执行，返回 (返回码, stdout 字节, stderr 字节)。"""
    m = wc.mode()
    if m == "local":
        b = build_local(script_path, args)
        proc = _run(b["argv"], capture_output=True, timeout=timeout, env=b["env"], cwd=b["cwd"])
    elif m == "remote":
        b = build_remote(script_path, args)
        proc = _run(b["argv"], input=b["input"], capture_output=True, timeout=timeout)
    else:
        raise TransportError("微信线没装（wechat.mode 留空）")
    return proc.returncode, proc.stdout, proc.stderr


if __name__ == "__main__":
    argv = sys.argv[1:]
    show = "--show" in argv
    argv = [a for a in argv if a != "--show"]
    script = Path(argv[0])
    a = json.loads(argv[1]) if len(argv) > 1 else {}
    if show:
        print(json.dumps(describe(script, a), ensure_ascii=False, indent=1))
        sys.exit(0)
    rc, out, err = run_remote(script, a)
    sys.stdout.buffer.write(out)
    sys.stderr.write(err.decode("utf-8", "replace")[-3000:])
    sys.exit(rc)
