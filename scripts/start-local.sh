#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BACKEND_DIR="$ROOT_DIR/backend"
FRONTEND_DIR="$ROOT_DIR/frontend"
VENV_DIR="$BACKEND_DIR/.venv"

HOST="${HOST:-127.0.0.1}"
PORT="${PORT:-8092}"
COWRITE_AUTH_MODE="${COWRITE_AUTH_MODE:-local}"
DATA_DIR="${DATA_DIR:-$HOME/.cowrite}"
BASE_PATH="${BASE_PATH:-}"

mkdir -p "$DATA_DIR"

if [ ! -x "$VENV_DIR/bin/python" ]; then
  echo "[CoWrite] 创建独立 Python 虚拟环境：$VENV_DIR"
  if command -v uv >/dev/null 2>&1; then
    uv venv "$VENV_DIR"
  else
    python3 -m venv "$VENV_DIR"
  fi
fi

if [ ! -x "$VENV_DIR/bin/cowrite-server" ]; then
  echo "[CoWrite] 安装后端依赖..."
  if command -v uv >/dev/null 2>&1; then
    uv pip install --python "$VENV_DIR/bin/python" -e "$BACKEND_DIR"
  else
    "$VENV_DIR/bin/pip" install -e "$BACKEND_DIR"
  fi
fi

if [ ! -f "$FRONTEND_DIR/dist/index.html" ]; then
  echo "[CoWrite] 检测到未构建前端，正在执行构建..."
  if ! command -v npm >/dev/null 2>&1; then
    echo "错误：未检测到 npm，请先安装 Node.js 20+ 后重试。" >&2
    exit 1
  fi
  (
    cd "$FRONTEND_DIR"
    if [ ! -d node_modules ]; then
      npm install --no-audit --no-fund
    fi
    npm run build
  )
fi

export HOST PORT COWRITE_AUTH_MODE DATA_DIR BASE_PATH
export FRONTEND_DIST_DIR="${FRONTEND_DIST_DIR:-$FRONTEND_DIR/dist}"
export COWRITE_MIGRATIONS_DIR="${COWRITE_MIGRATIONS_DIR:-$BACKEND_DIR/migrations}"

echo "[CoWrite] 正在启动双写 CoWrite（Ctrl+C 停止）"
exec "$VENV_DIR/bin/cowrite-server"
