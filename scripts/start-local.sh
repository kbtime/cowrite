#!/usr/bin/env bash
set -euo pipefail

REBUILD_FRONTEND=0
for arg in "$@"; do
  case "$arg" in
    --rebuild)
      REBUILD_FRONTEND=1
      ;;
    -h|--help)
      echo "用法: ./scripts/start-local.sh [--rebuild]"
      echo "  --rebuild  强制重新构建前端 dist 产物"
      exit 0
      ;;
    *)
      echo "错误：未知参数 $arg（支持 --rebuild / --help）" >&2
      exit 2
      ;;
  esac
done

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

DIST_INDEX="$FRONTEND_DIR/dist/index.html"
needs_frontend_build() {
  if [ "$REBUILD_FRONTEND" -eq 1 ] || [ ! -f "$DIST_INDEX" ]; then
    return 0
  fi
  for f in package.json package-lock.json index.html vite.config.ts tsconfig.json tailwind.config.cjs postcss.config.cjs; do
    if [ -f "$FRONTEND_DIR/$f" ] && [ "$FRONTEND_DIR/$f" -nt "$DIST_INDEX" ]; then
      return 0
    fi
  done
  if [ -d "$FRONTEND_DIR/src" ] && [ -n "$(find "$FRONTEND_DIR/src" -type f ! -name '._*' -newer "$DIST_INDEX" -print -quit)" ]; then
    return 0
  fi
  return 1
}

if needs_frontend_build; then
  echo "[CoWrite] 正在构建前端资源..."
  if ! command -v npm >/dev/null 2>&1; then
    echo "错误：未检测到 npm，请先安装 Node.js 20+ 后重试。" >&2
    exit 1
  fi
  (
    cd "$FRONTEND_DIR"
    if [ ! -d node_modules ] || { [ -f package-lock.json ] && [ ! -f node_modules/.package-lock.json ]; } || { [ -f package-lock.json ] && [ package-lock.json -nt node_modules/.package-lock.json ]; }; then
      npm install --no-audit --no-fund
    fi
    npm run build
  )
  if [ ! -f "$DIST_INDEX" ]; then
    echo "错误：前端构建完成但未找到 $DIST_INDEX。" >&2
    exit 1
  fi
fi

export HOST PORT COWRITE_AUTH_MODE DATA_DIR BASE_PATH
export FRONTEND_DIST_DIR="${FRONTEND_DIST_DIR:-$FRONTEND_DIR/dist}"
export COWRITE_MIGRATIONS_DIR="${COWRITE_MIGRATIONS_DIR:-$BACKEND_DIR/migrations}"

echo "[CoWrite] 正在启动双写 CoWrite（Ctrl+C 停止）"
exec "$VENV_DIR/bin/cowrite-server"
