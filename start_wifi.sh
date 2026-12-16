#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PY="$ROOT_DIR/.venv/bin/python"
PMD="$ROOT_DIR/.venv/bin/pymobiledevice3"

# 1. 重啟為支援 Wi-Fi 的 tunneld（移除 --no-wifi / --no-mobdev2）
echo "▶ 啟動 Wi-Fi iOS 開發者通道 (tunneld)，請輸入 sudo 密碼..."
sudo -v
sudo pkill -f "pymobiledevice3 remote tunneld" 2>/dev/null || true
sleep 0.5
sudo -b "$PMD" remote tunneld >/tmp/ios_klickr_tunneld.log 2>&1

echo -n "⏳ 等待透過 Wi-Fi 發現已配對的 iPhone（請保持手機螢幕亮起解鎖）"
WIFI_INFO=""
for _ in $(seq 1 40); do
  WIFI_INFO="$("$PY" -c '
import re, requests
try:
    data = requests.get("http://127.0.0.1:49151/", timeout=1).json()
    for udid, entries in data.items():
        for e in entries:
            m = re.search(r"(\d+\.\d+\.\d+\.\d+)$", str(e.get("interface", "")))
            if m:
                print(f"{udid} {m.group(1)}")
                raise SystemExit(0)
except Exception:
    pass
' || true)"
  if [[ -n "$WIFI_INFO" ]]; then
    echo " ✓"
    break
  fi
  echo -n "."
  sleep 0.5
done

if [[ -z "$WIFI_INFO" ]]; then
  echo ""
  echo "❌ 尚未在區網內找到 iPhone，請確認手機已解鎖並連上同一個 Wi-Fi。"
  exit 1
fi

UDID="$(echo "$WIFI_INFO" | awk '{print $1}')"
IPHONE_IP="$(echo "$WIFI_INFO" | awk '{print $2}')"
echo "✓ 偵測到 Wi-Fi 裝置：UDID=$UDID, IP=$IPHONE_IP"

# 2. 開啟控制視窗（進去後請在左上角下拉選單選「iPhone (Wi-Fi WDA)」再按「連線裝置」）
echo "▶ 開啟 iOS Klick'r 控制視窗（左上角請選擇「iPhone (Wi-Fi WDA)」並點「連線裝置」）..."
"$PY" -m ios_klickr.app

