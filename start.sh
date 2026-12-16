#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PY="$ROOT_DIR/.venv/bin/python"
PMD="$ROOT_DIR/.venv/bin/pymobiledevice3"
RAW_IPA="${WDA_IPA:-$HOME/Downloads/WebDriverAgentRunner-Runner.ipa}"
SIGNED_IPA="$ROOT_DIR/tools/out/WDA-zsign.ipa"
FORCE_RESIGN=0

for arg in "$@"; do
  case "$arg" in
    --resign) FORCE_RESIGN=1 ;;
  esac
done

# 1. 偵測 USB 連線的 iPhone
UDID="$(idevice_id -l | head -n 1 || true)"
if [[ -z "$UDID" ]]; then
  echo "❌ 未偵測到 USB 連線的 iPhone，請插線、解鎖手機並信任此電腦。"
  exit 1
fi
echo "✓ 偵測到裝置 UDID: $UDID"

# 2. 若需要（首次、超過 6 天或指定 --resign），自動重簽並安裝 WDA
NEED_SIGN=0
if [[ "$FORCE_RESIGN" -eq 1 ]] || [[ ! -f "$SIGNED_IPA" ]]; then
  NEED_SIGN=1
elif [[ -n "$(find "$SIGNED_IPA" -mtime +5 2>/dev/null || true)" ]]; then
  echo "ℹ 距離上次簽名已超過 6 天，自動重新簽名 WDA..."
  NEED_SIGN=1
fi

if [[ "$NEED_SIGN" -eq 1 ]]; then
  if [[ ! -f "$RAW_IPA" ]]; then
    echo "❌ 找不到原始 WDA IPA: $RAW_IPA"
    exit 1
  fi
  "$ROOT_DIR/tools/install_wda_docker.sh" "$RAW_IPA" "$UDID"
fi

# 3. 檢查並啟動純 USB tunneld（避免誤連 Wi-Fi mobdev2 導致卡死）
TUNNEL_JSON="$(curl -s http://127.0.0.1:49151/ 2>/dev/null || true)"
if ! echo "$TUNNEL_JSON" | grep -q "usbmux-$UDID"; then
  echo "▶ 啟動純 USB iOS 開發者通道 (tunneld)，請輸入 sudo 密碼..."
  sudo -v
  sudo pkill -f "pymobiledevice3 remote tunneld" 2>/dev/null || true
  sleep 0.5
  sudo -b "$PMD" remote tunneld --no-wifi --no-mobdev2 >/tmp/ios_klickr_tunneld.log 2>&1

  echo -n "⏳ 等待 USB 開發者通道就緒"
  for _ in $(seq 1 30); do
    if curl -s http://127.0.0.1:49151/ 2>/dev/null | grep -q "usbmux-$UDID"; then
      echo " ✓"
      break
    fi
    echo -n "."
    sleep 0.5
  done
  if ! curl -s http://127.0.0.1:49151/ 2>/dev/null | grep -q "usbmux-$UDID"; then
    echo ""
    echo "❌ tunneld 未偵測到 USB 裝置，請重新插拔 USB 線後再試（日誌：/tmp/ios_klickr_tunneld.log）"
    exit 1
  fi
else
  echo "✓ USB tunneld 通道已在運行"
fi

# 4. 檢查並自動掛載 DeveloperDiskImage（加 timeout 避免卡死）
MOUNTER_OUT="$(timeout 6 "$PMD" mounter list --tunnel "$UDID" 2>/dev/null || echo "[]")"
if [[ "$MOUNTER_OUT" == "[]" ]]; then
  echo "▶ 自動掛載 DeveloperDiskImage..."
  timeout 20 "$PMD" mounter auto-mount --tunnel "$UDID"
else
  echo "✓ DeveloperDiskImage 已掛載"
fi

# 5. 自動取得 WDA Bundle ID 並在背景啟動 xcuitest
WDA_BUNDLE="$("$PMD" apps list --udid "$UDID" 2>/dev/null \
  | grep -oE 'com\.facebook\.WebDriverAgentRunner\.xctrunner[^"]*' | head -n 1 || true)"
WDA_BUNDLE="${WDA_BUNDLE:-com.facebook.WebDriverAgentRunner.xctrunner.6SZFS7K342}"
echo "▶ 啟動 WDA ($WDA_BUNDLE)..."

"$PMD" developer dvt xcuitest --tunnel "$UDID" "$WDA_BUNDLE" >/tmp/ios_klickr_wda.log 2>&1 &
WDA_PID=$!

cleanup() {
  if kill -0 "$WDA_PID" 2>/dev/null; then
    kill "$WDA_PID" 2>/dev/null || true
  fi
}
trap cleanup EXIT

# 等待 WDA 啟動完成（看到 testRunnerReady 或等 4 秒）
for _ in $(seq 1 20); do
  if ! kill -0 "$WDA_PID" 2>/dev/null; then
    echo "❌ WDA 啟動失敗，請查看 /tmp/ios_klickr_wda.log："
    tail -n 20 /tmp/ios_klickr_wda.log
    exit 1
  fi
  if grep -q "testRunnerReadyWithCapabilities" /tmp/ios_klickr_wda.log 2>/dev/null; then
    break
  fi
  sleep 0.5
done
echo "✓ WDA 已啟動"

# 6. 啟動桌面 GUI
echo "▶ 開啟 iOS Klick'r 控制視窗..."
"$PY" -m ios_klickr.app

