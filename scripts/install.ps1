$ErrorActionPreference = "Stop"

$RepoDir = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $RepoDir

$PyCmd = $null
foreach ($cand in @("py -3", "python", "python3")) {
    try {
        $parts = $cand.Split(" ")
        $exe = $parts[0]
        $arg = if ($parts.Length -gt 1) { $parts[1] } else { "" }
        $ok = if ($arg) { & $exe $arg -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" 2>$null; $LASTEXITCODE -eq 0 }
              else { & $exe -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" 2>$null; $LASTEXITCODE -eq 0 }
        if ($ok) { $PyCmd = $cand; break }
    } catch { }
}

if (-not $PyCmd) {
    Write-Host "[错误] 未找到 Python 3.10+。请先安装 Python 3.10+（推荐 winget install Python.Python.3.12）" -ForegroundColor Red
    exit 1
}

$VenvDir = Join-Path $RepoDir ".venv"
if (-not (Test-Path $VenvDir)) {
    Write-Host "[1/3] 创建独立虚拟环境 (.venv)..."
    if ($PyCmd -eq "py -3") { & py -3 -m venv $VenvDir } else { & $PyCmd -m venv $VenvDir }
}

$VenvPy = Join-Path $VenvDir "Scripts\python.exe"
$VenvDp = Join-Path $VenvDir "Scripts\daily-pilot.exe"

Write-Host "[2/3] 安装 Daily Pilot CLI 与基础依赖..."
& $VenvPy -m pip install --upgrade pip | Out-Null
& $VenvPy -m pip install -e $RepoDir

$ScriptsDir = Join-Path $VenvDir "Scripts"
$UserPath = [Environment]::GetEnvironmentVariable("Path", "User")
if (-not $UserPath) { $UserPath = "" }
if ($UserPath.Split(";") -notcontains $ScriptsDir) {
    [Environment]::SetEnvironmentVariable("Path", ($UserPath.TrimEnd(";") + ";" + $ScriptsDir).TrimStart(";"), "User")
    Write-Host "已将 $ScriptsDir 添加到当前用户的 PATH 环境变量（新开终端生效）。"
}

Write-Host "[3/3] 同步全局 Skill 到本机所有 AI 助手..."
& $VenvDp skill install

Write-Host ""
Write-Host "==================================================" -ForegroundColor Green
Write-Host "Daily Pilot 基础安装完成！"
Write-Host "现在打开你常用的 AI 助手（Codex / Claude Code / Antigravity / Cursor），直接说："
Write-Host "  「帮我安装并配置 Daily Pilot」"
Write-Host "==================================================" -ForegroundColor Green
