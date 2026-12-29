#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PY="$ROOT_DIR/.venv/bin/python"
PMD="$ROOT_DIR/.venv/bin/pymobiledevice3"

# 若 tunneld 尚未啟動，透過 Ubuntu 圖形密碼視窗 (pkexec) 在背景啟動
if ! curl -s --max-time 1 http://127.0.0.1:49151/ >/dev/null 2>&1; then
  if command -v pkexec >/dev/null 2>&1; then
    pkexec bash -c "nohup '$PMD' remote tunneld >/tmp/ios_klickr_tunneld.log 2>&1 &" || true
    sleep 1.5
  fi
fi

exec "$PY" -m ios_klickr.app
