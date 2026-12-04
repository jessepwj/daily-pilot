#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."
REPO_DIR="$(pwd)"

PY=""
for cand in python3 python; do
  if command -v "$cand" >/dev/null 2>&1; then
    if "$cand" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" 2>/dev/null; then
      PY="$cand"
      break
    fi
  fi
done

if [ -z "$PY" ]; then
  echo "[错误] 未找到 Python 3.10+。请先安装 Python（macOS 可运行: brew install python）"
  exit 1
fi

VENV_DIR="$REPO_DIR/.venv"
if [ ! -d "$VENV_DIR" ]; then
  echo "[1/3] 创建独立虚拟环境 (.venv)..."
  "$PY" -m venv "$VENV_DIR"
fi

echo "[2/3] 安装 Daily Pilot CLI 与基础依赖..."
"$VENV_DIR/bin/python" -m pip install --upgrade pip >/dev/null
"$VENV_DIR/bin/pip" install -e "$REPO_DIR"

mkdir -p "$HOME/.local/bin"
ln -sf "$VENV_DIR/bin/daily-pilot" "$HOME/.local/bin/daily-pilot"

echo "[3/3] 同步全局 Skill 到本机所有 AI 助手..."
"$VENV_DIR/bin/daily-pilot" skill install

echo ""
echo "=================================================="
echo "Daily Pilot 基础安装完成！"
echo "1) 若终端提示找不到 daily-pilot，请运行："
echo "   export PATH=\"\$HOME/.local/bin:\$PATH\""
echo "2) 现在打开你常用的 AI 助手（Codex / Claude Code / Antigravity / Cursor），直接说："
echo "   「帮我安装并配置 Daily Pilot」"
echo "=================================================="
