#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PY="$ROOT_DIR/.venv/bin/python"
PMD="$ROOT_DIR/.venv/bin/pymobiledevice3"
RAW_IPA="${WDA_IPA:-$HOME/Downloads/WebDriverAgentRunner-Runner.ipa}"
SIGNED_IPA="$ROOT_DIR/tools/out/WDA-zsign.ipa"

# 1. 若超過 5 天（免費 7 天憑證將到期）且目前有插 USB 且原始 IPA 存在，依各手機 UDID 自動靜默重簽安裝
if [[ -f "$RAW_IPA" ]]; then
  UDID="$(idevice_id -l 2>/dev/null | head -n 1 || true)"
  if [[ -n "$UDID" ]]; then
    STAMP_FILE="$ROOT_DIR/tools/out/.signed_${UDID}"
    NEED_SIGN=0
    if [[ ! -f "$STAMP_FILE" ]] || [[ -n "$(find "$STAMP_FILE" -mtime +5 2>/dev/null || true)" ]]; then
      NEED_SIGN=1
    fi
    if [[ "$NEED_SIGN" -eq 1 ]]; then
      mkdir -p "$ROOT_DIR/tools/out"
      if "$ROOT_DIR/tools/install_wda_docker.sh" "$RAW_IPA" "$UDID" >/tmp/ios_klickr_resign.log 2>&1; then
        touch "$STAMP_FILE"
      else
        # 若因 Apple 憑證需互動登入/2FA 失敗，開啟終端機讓使用者輸入
        if command -v gnome-terminal >/dev/null 2>&1; then
          gnome-terminal --wait -- bash -c "if '$ROOT_DIR/tools/install_wda_docker.sh' '$RAW_IPA' '$UDID'; then touch '$STAMP_FILE'; fi; echo '按 Enter 繼續...'; read" || true
        fi
      fi
    fi
  fi
fi

# 2. 若 tunneld 尚未啟動，透過 Ubuntu 圖形密碼視窗 (pkexec) 在背景啟動
if ! curl -s --max-time 1 http://127.0.0.1:49151/ >/dev/null 2>&1; then
  if command -v pkexec >/dev/null 2>&1; then
    pkexec bash -c "nohup '$PMD' remote tunneld >/tmp/ios_klickr_tunneld.log 2>&1 &" || true
    sleep 1.5
  fi
fi

exec "$PY" -m ios_klickr.app
