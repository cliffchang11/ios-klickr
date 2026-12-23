#!/usr/bin/env bash
set -euo pipefail

if [[ $# -lt 1 ]]; then
  echo "用法: $0 <WebDriverAgentRunner-Runner.ipa 路徑> [iPhone UDID]"
  exit 1
fi

IPA_PATH="$(realpath "$1")"
if [[ ! -f "$IPA_PATH" ]]; then
  echo "找不到檔案: $IPA_PATH"
  exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CFG_DIR="$SCRIPT_DIR/.plumesign_config"
mkdir -p "$CFG_DIR"

UDID="${2:-$(idevice_id -l | head -n 1 || true)}"
if [[ -z "$UDID" ]]; then
  echo "未偵測到 USB 連線的 iPhone，請插線並解鎖信任此電腦。"
  exit 1
fi

echo "目標裝置 UDID: $UDID"
echo "IPA 檔案: $IPA_PATH"

COMMON_MOUNTS=(
  -v "$SCRIPT_DIR:/tools"
  -v "$CFG_DIR:/root/.config"
  -v "/etc/ssl/certs:/etc/ssl/certs:ro"
  -e "SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt"
  -e "SSL_CERT_DIR=/etc/ssl/certs"
)

TTY_FLAGS=()
if [[ -t 0 ]]; then
  TTY_FLAGS=(-it)
fi

# Check if already logged in (unless FORCE_RELOGIN=1); if not, run interactive login
if [[ "${FORCE_RELOGIN:-0}" == "1" ]] || ! docker run --rm \
  "${COMMON_MOUNTS[@]}" \
  ubuntu:24.04 \
  /tools/plumesign-linux-x86_64 account list 2>&1 | grep -q "@"; then
  if [[ ! -t 0 ]]; then
    echo "尚未登入 Apple ID 或登入已過期，無法於非互動模式登入，請於終端機執行一次 $0"
    exit 2
  fi
  read -rp "請輸入 Apple ID Email: " APPLE_EMAIL
  docker run --rm -it \
    "${COMMON_MOUNTS[@]}" \
    ubuntu:24.04 \
    /tools/plumesign-linux-x86_64 account login -u "$APPLE_EMAIL"
fi

DEV_NAME="$(ideviceinfo -u "$UDID" -k DeviceName 2>/dev/null || echo "iPhone")"
OUT_DIR="$SCRIPT_DIR/out"
mkdir -p "$OUT_DIR"
WORK_TMP="$(mktemp -d)"
trap 'rm -rf "$WORK_TMP"' EXIT
SIGNED_IPA="$WORK_TMP/WDA-signed.ipa"

echo "確認裝置已註冊至 Apple Developer 帳號 ($DEV_NAME / $UDID)..."
if ! docker run --rm \
  "${COMMON_MOUNTS[@]}" \
  ubuntu:24.04 \
  /tools/plumesign-linux-x86_64 account devices 2>&1 | grep -q "$UDID"; then
  docker run --rm \
    "${COMMON_MOUNTS[@]}" \
    ubuntu:24.04 \
    /tools/plumesign-linux-x86_64 account register-device -u "$UDID" -n "$DEV_NAME"
fi

echo "開始以 Apple ID 簽名 WebDriverAgent..."
docker run --rm "${TTY_FLAGS[@]}" \
  "${COMMON_MOUNTS[@]}" \
  -v "$(dirname "$IPA_PATH"):/ipa:ro" \
  -v "$WORK_TMP:/out" \
  ubuntu:24.04 \
  /tools/plumesign-linux-x86_64 sign \
    --package "/ipa/$(basename "$IPA_PATH")" \
    --apple-id \
    -o "/out/WDA-signed.ipa"

echo "透過 zsign 補齊 PlugIns/*.xctest 遞迴簽名..."
unzip -q "$SIGNED_IPA" "Payload/WebDriverAgentRunner-Runner.app/embedded.mobileprovision" -d "$WORK_TMP"
MP_FILE="$WORK_TMP/Payload/WebDriverAgentRunner-Runner.app/embedded.mobileprovision"
python3 - "$MP_FILE" "$WORK_TMP/cert.pem" <<'PYEOF'
import plistlib, subprocess, sys
raw = open(sys.argv[1], "rb").read()
s = raw.find(b"<?xml")
e = raw.find(b"</plist>") + len(b"</plist>")
der = plistlib.loads(raw[s:e])["DeveloperCertificates"][0]
der_path = sys.argv[2] + ".der"
open(der_path, "wb").write(der)
subprocess.run(["openssl", "x509", "-inform", "DER", "-in", der_path, "-out", sys.argv[2]], check=True)
PYEOF
KEY_PEM="$(find "$CFG_DIR" -name "key.pem" | head -n 1)"
FINAL_IPA="$OUT_DIR/WDA-zsign.ipa"
"$SCRIPT_DIR/zsign" -k "$KEY_PEM" -c "$WORK_TMP/cert.pem" -m "$MP_FILE" -o "$FINAL_IPA" -z 6 "$SIGNED_IPA"

echo "透過 pymobiledevice3 安裝已簽名的 WDA 至 iPhone..."
"$SCRIPT_DIR/../.venv/bin/pymobiledevice3" apps install --udid "$UDID" "$FINAL_IPA"
echo "安裝完成！請檢查手機桌面是否出現 WebDriverAgentRunner-Runner。"

