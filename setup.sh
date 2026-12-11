#!/usr/bin/env bash
# FineReport MCP macOS / Linux 一键安装与配置脚本
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$PROJECT_ROOT"

WITH_DB=0
WITH_BROWSER=0
PASSTHROUGH=()

for arg in "$@"; do
  case "$arg" in
    --with-db) WITH_DB=1 ;;
    --with-browser) WITH_BROWSER=1 ;;
    *) PASSTHROUGH+=("$arg") ;;
  esac
done

VENV_PY="$PROJECT_ROOT/.venv/bin/python"
if [ ! -x "$VENV_PY" ]; then
  SYS_PY=""
  for cand in python3.12 python3.11 python3.10 python3; do
    if command -v "$cand" >/dev/null 2>&1; then
      if "$cand" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)' >/dev/null 2>&1; then
        SYS_PY="$(command -v "$cand")"
        break
      fi
    fi
  done
  if [ -z "$SYS_PY" ]; then
    echo "错误：未检测到 Python 3.10+，请先安装后重试。" >&2
    exit 1
  fi
  echo "[1/3] 使用 $SYS_PY 创建虚拟环境 .venv ..."
  "$SYS_PY" -m venv "$PROJECT_ROOT/.venv"
else
  echo "[1/3] 复用已有虚拟环境: $VENV_PY"
fi

EXTRAS=""
[ "$WITH_DB" -eq 1 ] && EXTRAS="db"
[ "$WITH_BROWSER" -eq 1 ] && EXTRAS="${EXTRAS:+$EXTRAS,}browser"
TARGET="."
[ -n "$EXTRAS" ] && TARGET=".[$EXTRAS]"

echo "[2/3] 安装 finereport-mcp ($TARGET) ..."
"$VENV_PY" -m pip install --upgrade pip
"$VENV_PY" -m pip install -e "$TARGET"

if [ "$WITH_BROWSER" -eq 1 ]; then
  echo "[+] 安装 Playwright Chromium ..."
  "$VENV_PY" -m playwright install chromium
fi

echo "[3/3] 启动一键配置向导 ..."
exec "$VENV_PY" -B -m finereport_mcp.setup_cli --python "$VENV_PY" "${PASSTHROUGH[@]}"
