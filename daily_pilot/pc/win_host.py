"""Live control of a whole Windows screen: OpenUU as the Windows service it comes with.

As an ordinary program it wants administrator rights at every start, and shows nothing of a locked screen or of the
questions Windows asks. Installed once as a service it needs neither the user nor a window: Windows asks one time.

Everything that needs the rights is one script. What it installs it takes a copy of first, into a folder only administrators
can write to, and compares the copy; so nobody can put another file in its place in between. It answers with a number,
because a file for its words would again be one that others can touch."""

from __future__ import annotations

import base64
import contextlib
import os
import re
import subprocess
from pathlib import Path
from typing import Any

from daily_pilot import winproc

SERVICE, RULE = "OpenUUService", "Daily Pilot Remote"
_SAID = {
    10: "包没拷进 Program Files",
    11: "包的内容和说好的不一样，没装",
    12: "包没解开",
    13: "设置没写进去",
    14: "防火墙没放行",
    15: "服务没装上或没启动",
    16: "正在用的那份停不下来或删不掉，没换成新的",
    17: "新的放好了，但还被别的程序占着（多半是杀毒软件在检查它），过一两分钟再装一次",
    20: "服务没启动",
    21: "服务没停下来",
    90: "没拿到管理员权限：弹出的窗口要点「是」（需要管理员密码的电脑，请管理员来点）",
}


def folder() -> Path:
    return Path(os.environ.get("ProgramFiles") or r"C:\Program Files") / "DailyPilot" / "OpenUU"


def program(version: str) -> Path:
    return folder() / version / "OpenUU.exe"


def state() -> str:
    """running | stopped | "" when it is not installed."""
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        p = subprocess.run(["sc", "query", SERVICE], capture_output=True, text=True, errors="replace", timeout=8, creationflags=winproc.NO_WINDOW)
        if p.returncode == 0:
            return "running" if "RUNNING" in p.stdout else "stopped"
    return ""


def _quoted(text: Any) -> str:
    return "'" + re.sub("(['\u2018-\u201b])", r"\1\1", str(text)) + "'"  # the curly ones end it as well


def _as_admin(script: str, timeout: float) -> dict[str, Any]:
    """The script itself goes along, not the name of a file with it."""
    code = base64.b64encode(("$ErrorActionPreference = 'Stop'\n" + script).encode("utf-16-le")).decode()
    ask = (
        "try { $p = Start-Process powershell -Verb RunAs -WindowStyle Hidden -Wait -PassThru -ArgumentList "
        f"'-NoProfile -NonInteractive -ExecutionPolicy Bypass -EncodedCommand {code}' }} catch {{ exit 90 }}; exit $p.ExitCode"
    )
    try:
        p = subprocess.run(["powershell", "-NoProfile", "-Command", ask], capture_output=True, timeout=timeout, creationflags=winproc.NO_WINDOW)
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "等了很久没有结果：看看电脑上是不是还有一个窗口在等人点「是」"}
    except OSError as exc:
        return {"ok": False, "error": str(exc)[:200]}
    return {"ok": True} if p.returncode == 0 else {"ok": False, "step": p.returncode, "error": _SAID.get(p.returncode, f"没装成（{p.returncode}）")}


def install_script(package: Path, sha256: str, version: str, secrets: Path, pin_key: str, port: int) -> str:
    """The PIN is not in here: what a program was started with, others can read."""
    return f"""
$step = 10
try {{
  $root = {_quoted(folder())}
  $new = Join-Path $root 'new'
  New-Item -ItemType Directory -Force $root | Out-Null
  $zip = Join-Path $root 'package.zip'
  Copy-Item -LiteralPath {_quoted(package)} -Destination $zip -Force
  $step = 11
  if ((Get-FileHash -Algorithm SHA256 -LiteralPath $zip).Hash -ne '{sha256.upper()}') {{ Remove-Item -Force $zip; exit 11 }}
  $step = 12
  if (Test-Path -LiteralPath $new) {{ Remove-Item -Recurse -Force -LiteralPath $new }}
  Add-Type -AssemblyName System.IO.Compression.FileSystem
  [IO.Compression.ZipFile]::ExtractToDirectory($zip, $new)
  Remove-Item -Force $zip
  if (-not (Test-Path -LiteralPath (Join-Path $new 'OpenUU.exe'))) {{ exit 12 }}
  $step = 16  # up to here, one that is installed already has gone on running
  if (Get-Service {SERVICE} -ErrorAction SilentlyContinue) {{ Stop-Service {SERVICE} -Force; (Get-Service {SERVICE}).WaitForStatus('Stopped', '00:00:20') }}
  Get-Process OpenUU -ErrorAction SilentlyContinue | Where-Object {{ $_.Path -and $_.Path.StartsWith($root) }} | Stop-Process -Force
  for ($i = 0; ; $i++) {{
    try {{ Get-ChildItem -LiteralPath $root -Directory | Where-Object {{ $_.Name -ne 'new' }} | Remove-Item -Recurse -Force; break }}
    catch {{ if ($i -ge 10) {{ throw }}; Start-Sleep -Milliseconds 500 }}
  }}
  $step = 17
  for ($i = 0; ; $i++) {{  # something that checks new files for viruses may still have them open
    try {{ Rename-Item -LiteralPath $new -NewName {_quoted(version)}; break }}
    catch {{ if ($i -ge 60) {{ throw }}; Start-Sleep -Milliseconds 500 }}
  }}
  $exe = Join-Path (Join-Path $root {_quoted(version)}) 'OpenUU.exe'
  $step = 13
  $pin = (Get-Content -Encoding UTF8 -LiteralPath {_quoted(secrets)} | Where-Object {{ $_ -like '{pin_key}=*' }} | Select-Object -First 1).Split('=', 2)[1].Trim()
  $dir = Join-Path $env:ProgramData 'OpenUU'
  New-Item -ItemType Directory -Force $dir | Out-Null
  # Anybody may make a folder there, and would be its owner.
  icacls $dir /setowner '*S-1-5-32-544' /T /C /Q | Out-Null
  icacls $dir /reset /T /C /Q | Out-Null
  icacls $dir /inheritance:r /grant:r '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' /Q | Out-Null
  if ($LASTEXITCODE -ne 0) {{ exit 13 }}
  # PreventDisplaySleep would hold as long as the service runs, which is always. The phone says when it looks: /hub/wake
  $set = [ordered]@{{ AutoStartHost = $true; HostPort = {int(port)}; HostPin = $pin; PreventDisplaySleep = $false; MuteHostAudioDuringRemote = $false; NotificationSyncEnabled = $false;
    WanConfig = @{{ coord_url = ''; relay_url = ''; relay_auth_token = ''; enable_public_fallback = $false }} }}
  [IO.File]::WriteAllText((Join-Path $dir 'service_host_config.json'), ($set | ConvertTo-Json), (New-Object Text.UTF8Encoding $false))
  $step = 14
  netsh advfirewall firewall delete rule name="{RULE}" | Out-Null
  netsh advfirewall firewall add rule name="{RULE}" dir=in action=allow protocol=UDP localport={int(port)} remoteip=localsubnet,100.64.0.0/10 profile=any program="$exe" | Out-Null
  if ($LASTEXITCODE -ne 0) {{ exit 14 }}
  $step = 15
  $p = Start-Process -FilePath $exe -ArgumentList '--install-service' -WindowStyle Hidden -Wait -PassThru
  if ($p.ExitCode -ne 0) {{ exit 15 }}
  exit 0
}} catch {{ Start-Service {SERVICE} -ErrorAction SilentlyContinue; exit $step }}
"""


def install(package: Path, sha256: str, version: str, secrets: Path, pin_key: str, port: int) -> dict[str, Any]:
    return _as_admin(install_script(package, sha256, version, secrets, pin_key, port), 300.0)


def start() -> dict[str, Any]:
    return _as_admin(f"try {{ Start-Service {SERVICE}; exit 0 }} catch {{ exit 20 }}", 120.0)


def stop() -> dict[str, Any]:
    return _as_admin(f"try {{ Stop-Service {SERVICE} -Force; (Get-Service {SERVICE}).WaitForStatus('Stopped', '00:00:20'); exit 0 }} catch {{ exit 21 }}", 120.0)
