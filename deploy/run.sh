#!/usr/bin/env bash
# 前台启动看板（调试用；常驻请用 systemd，见 deploy/qa.service）
#
#   bash deploy/run.sh          → http://localhost:8899
#   bash deploy/run.sh 9000     → 指定端口
#   HOST=127.0.0.1 bash deploy/run.sh   → 只监听本机
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$APP_DIR"
PORT="${1:-8899}"
HOST="${HOST:-0.0.0.0}"
PY="$APP_DIR/.venv/bin/python3"

if [ ! -x "$PY" ]; then
  echo "还没有虚拟环境，先执行：bash deploy/setup.sh" >&2
  exit 1
fi

if [ -z "${QA_DB_HOST:-}" ] && [ ! -f "${AIP_MCP_CONFIG:-/mnt/d/histoneGitFiles/aip-dev-mcp/config.yaml}" ]; then
  echo "没有数据库连接配置：请设置 QA_DB_HOST/QA_DB_USER/QA_DB_PASSWORD，" >&2
  echo "或用 AIP_MCP_CONFIG 指向 aip-dev-mcp 的 config.yaml" >&2
  exit 1
fi

exec "$PY" -m qa serve --host "$HOST" --port "$PORT"
