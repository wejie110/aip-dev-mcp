#!/usr/bin/env bash
# 在目标机器上跑一次：建虚拟环境 + 装依赖
#
#   bash deploy/setup.sh
#   PYTHON=python3.11 bash deploy/setup.sh     # 指定解释器
#
# 需要 python3.9+；优先用 uv（不依赖系统 pip），没有 uv 就用 python3 -m venv。
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$APP_DIR"
PYTHON="${PYTHON:-python3}"

echo "==> 工程目录：$APP_DIR"

if [ -x "$APP_DIR/.venv/bin/python3" ]; then
  echo "==> 已有 .venv，直接更新依赖"
else
  if command -v uv >/dev/null 2>&1; then
    echo "==> 用 uv 建虚拟环境"
    uv venv "$APP_DIR/.venv" --python "$PYTHON"
  else
    echo "==> 用 $PYTHON -m venv 建虚拟环境"
    "$PYTHON" -m venv "$APP_DIR/.venv"
  fi
fi

if command -v uv >/dev/null 2>&1; then
  uv pip install -r "$APP_DIR/requirements.txt" --python "$APP_DIR/.venv/bin/python3"
else
  "$APP_DIR/.venv/bin/python3" -m pip install -U pip
  "$APP_DIR/.venv/bin/python3" -m pip install -r "$APP_DIR/requirements.txt"
fi

echo
echo "✔ 环境就绪：$APP_DIR/.venv"
echo "  下一步：bash deploy/run.sh            （本机试跑）"
echo "          bash deploy/run.sh 8899       （指定端口）"
