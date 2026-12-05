# Daily Pilot 安装脚本（Windows）
# 全程不联网：不下载任何依赖，只在本文件夹里建一个独立环境，再把 daily-pilot 命令放到你的电脑上。
$ErrorActionPreference = "Stop"

$RepoDir = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $RepoDir

function Test-Py([string[]]$cmd) {
    try {
        $exe = $cmd[0]
        $rest = @()
        if ($cmd.Length -gt 1) { $rest = $cmd[1..($cmd.Length - 1)] }
        & $exe @rest -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" 2>$null
        return ($LASTEXITCODE -eq 0)
    } catch { return $false }
}

$PyCmd = $null
foreach ($cand in @(@("py", "-3"), @("python"), @("python3"))) {
    if (Test-Py $cand) { $PyCmd = $cand; break }
}

if (-not $PyCmd) {
    Write-Host "[缺少 Python] 这台电脑上没有 Python 3.10 或更新的版本。" -ForegroundColor Yellow
    Write-Host "  办法一：运行  winget install -e --id Python.Python.3.12"
    Write-Host "  办法二：下载安装包  https://registry.npmmirror.com/-/binary/python/3.12.8/python-3.12.8-amd64.exe"
    Write-Host "          安装时勾选 Add python.exe to PATH"
    Write-Host "装好以后新开一个窗口，重新运行本脚本。"
    exit 1
}

$VenvDir = Join-Path $RepoDir ".venv"
$ScriptsDir = Join-Path $VenvDir "Scripts"
$VenvPy = Join-Path $ScriptsDir "python.exe"

Write-Host "[1/3] 准备独立环境..."
if (-not (Test-Path $VenvPy)) {
    $exe = $PyCmd[0]
    $rest = @()
    if ($PyCmd.Length -gt 1) { $rest = $PyCmd[1..($PyCmd.Length - 1)] }
    & $exe @rest -m venv $VenvDir
}

Write-Host "[2/3] 安装 daily-pilot 命令..."
# 把本文件夹登记进独立环境（代替 pip install -e，那一步要联网下载构建工具，网不好时会卡几分钟）
$SiteDir = (& $VenvPy -c "import sysconfig; print(sysconfig.get_paths()['purelib'])").Trim()
[System.IO.File]::WriteAllText((Join-Path $SiteDir "daily_pilot_repo.pth"), $RepoDir + "`n", (New-Object System.Text.UTF8Encoding($false)))
foreach ($name in @("daily-pilot", "dp")) {
    $old = Join-Path $ScriptsDir "$name.exe"
    if (Test-Path $old) { Remove-Item $old -Force }
    $cmdFile = Join-Path $ScriptsDir "$name.cmd"
    [System.IO.File]::WriteAllText($cmdFile, "@echo off`r`n""%~dp0python.exe"" -m daily_pilot %*`r`n", [System.Text.Encoding]::ASCII)
}
$VenvDp = Join-Path $ScriptsDir "daily-pilot.cmd"
& $VenvDp --version | Out-Null

$UserPath = [Environment]::GetEnvironmentVariable("Path", "User")
if (-not $UserPath) { $UserPath = "" }
if ($UserPath.Split(";") -notcontains $ScriptsDir) {
    [Environment]::SetEnvironmentVariable("Path", ($UserPath.TrimEnd(";") + ";" + $ScriptsDir).TrimStart(";"), "User")
}
$env:Path = "$ScriptsDir;$env:Path"

Write-Host "[3/3] 把使用说明同步给这台电脑上的 AI 助手..."
& $VenvDp skill install | Out-Null

Write-Host ""
Write-Host "==================================================" -ForegroundColor Green
Write-Host "Daily Pilot 装好了。"
Write-Host "命令位置：$VenvDp"
Write-Host "接下来不用再敲命令。打开你常用的 AI 助手，对它说："
Write-Host "  帮我配置 Daily Pilot"
Write-Host "想先看看成品长什么样，运行："
Write-Host "  daily-pilot story demo --open"
Write-Host "==================================================" -ForegroundColor Green
