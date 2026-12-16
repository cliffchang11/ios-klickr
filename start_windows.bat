@echo off
chcp 65001 >nul
cd /d "%~dp0"

echo ============================================
echo   iOS Klick'r - Windows 啟動工具
echo ============================================
echo 請確認已安裝 iTunes (或 Apple Devices) 並用 Sideloadly 安裝 WDA。
echo.

REM 若已打包成 iOS-Klickr.exe 則優先使用執行檔
if exist "iOS-Klickr.exe" (
    echo 啟動 iOS-Klickr.exe 開發者通道 (tunneld)...
    start "iOS-Klickr tunneld" /min "iOS-Klickr.exe" --pmd3 remote tunneld
    timeout /t 3 /nobreak >nul
    start "" "iOS-Klickr.exe"
    exit /b 0
)

if not exist ".venv\Scripts\python.exe" (
    echo 建立 Python 虛擬環境並安裝套件...
    python -m venv .venv
    .venv\Scripts\pip install -e .
)

echo 啟動 tunneld...
start "iOS-Klickr tunneld" /min .venv\Scripts\python.exe -m pymobiledevice3 remote tunneld
timeout /t 3 /nobreak >nul
.venv\Scripts\python.exe -m ios_klickr.app

