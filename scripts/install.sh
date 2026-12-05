#!/usr/bin/env bash
# Daily Pilot 安装脚本（macOS / Linux）
# 全程不联网：不下载任何依赖，只在本文件夹里建一个独立环境，再把 `daily-pilot` 命令放到你的电脑上。
set -euo pipefail

cd "$(dirname "$0")/.."
REPO_DIR="$(pwd)"

PY=""
for cand in python3.13 python3.12 python3.11 python3.10 python3 python; do
  if command -v "$cand" >/dev/null 2>&1; then
    if "$cand" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" 2>/dev/null; then
      PY="$cand"
      break
    fi
  fi
done

if [ -z "$PY" ]; then
  echo "[缺少 Python] 这台电脑上没有 Python 3.10 或更新的版本。"
  echo "  macOS：运行  brew install python@3.12"
  echo "         或下载安装包  https://registry.npmmirror.com/-/binary/python/3.12.8/python-3.12.8-macos11.pkg"
  echo "  Linux：运行  sudo apt install python3 python3-venv   （或用你的发行版对应的命令）"
  echo "装好以后重新运行本脚本。"
  exit 1
fi

VENV_DIR="$REPO_DIR/.venv"
VPY="$VENV_DIR/bin/python"
echo "[1/3] 准备独立环境..."
if [ ! -x "$VPY" ]; then
  # 有些 Linux 没装 ensurepip；基础功能不需要 pip，所以失败时退一步不带 pip 再建一次
  "$PY" -m venv "$VENV_DIR" 2>/dev/null || "$PY" -m venv --without-pip "$VENV_DIR"
fi

echo "[2/3] 安装 daily-pilot 命令..."
# 把本文件夹登记进独立环境（代替 `pip install -e`，那一步要联网下载构建工具，网不好时会卡几分钟）
SITE_DIR="$("$VPY" -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')"
printf '%s\n' "$REPO_DIR" > "$SITE_DIR/daily_pilot_repo.pth"
for name in daily-pilot dp; do
  cat > "$VENV_DIR/bin/$name" <<EOF
#!/bin/sh
exec "$VPY" -m daily_pilot "\$@"
EOF
  chmod +x "$VENV_DIR/bin/$name"
done
"$VENV_DIR/bin/daily-pilot" --version >/dev/null

mkdir -p "$HOME/.local/bin"
ln -sf "$VENV_DIR/bin/daily-pilot" "$HOME/.local/bin/daily-pilot"
ln -sf "$VENV_DIR/bin/dp" "$HOME/.local/bin/dp"

# 让新开的终端直接认得 daily-pilot（只在还没配置过时追加一行；全新的电脑上没有配置文件就建一个）
case ":$PATH:" in
  *":$HOME/.local/bin:"*) ;;
  *)
    case "${SHELL:-}" in
      */zsh) RC_FILES="$HOME/.zshrc" ;;
      */bash) if [ -f "$HOME/.bashrc" ]; then RC_FILES="$HOME/.bashrc"; else RC_FILES="$HOME/.bash_profile"; fi ;;
      *) RC_FILES="$HOME/.profile" ;;
    esac
    for rc in $RC_FILES; do
      if ! grep -q 'Daily Pilot' "$rc" 2>/dev/null; then
        printf '\n# Daily Pilot\nexport PATH="$HOME/.local/bin:$PATH"\n' >> "$rc"
      fi
    done
    ;;
esac

echo "[3/3] 把使用说明同步给这台电脑上的 AI 助手..."
"$VENV_DIR/bin/daily-pilot" skill install >/dev/null

echo ""
echo "=================================================="
echo "Daily Pilot 装好了。"
echo "命令位置：$HOME/.local/bin/daily-pilot"
echo "接下来不用再敲命令。打开你常用的 AI 助手，对它说："
echo "  帮我配置 Daily Pilot"
echo "想先看看成品长什么样，运行："
echo "  $HOME/.local/bin/daily-pilot story demo --open"
echo "=================================================="
