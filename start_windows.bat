@echo off
setlocal EnableExtensions

REM Ensure working directory is this script's folder (especially after UAC elevation)
cd /d "%~dp0"
set "SCRIPT_PATH=%~f0"

REM Auto-elevate to Administrator so pymobiledevice3 tunneld can create the iOS 17+ TUN interface
net session >nul 2>&1
if errorlevel 1 (
    echo Requesting Administrator privileges for iOS developer tunnel...
    powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Process -FilePath $env:SCRIPT_PATH -Verb RunAs"
    if errorlevel 1 (
        echo [ERROR] Administrator elevation was cancelled or failed.
        echo Please right-click start_windows.bat and choose "Run as administrator".
        pause
        exit /b 1
    )
    exit /b 0
)

echo ============================================
echo   iOS Klick'r - Windows Launcher
echo ============================================
echo Make sure iTunes ^(or Apple Devices^) is installed and WDA is installed on your iPhone.
echo.

REM Mode B: Prefer packaged executable if present in the same folder
if exist "iOS-Klickr.exe" (
    echo Starting iOS-Klickr.exe developer tunnel ^(tunneld^)...
    start "iOS-Klickr tunneld" /min "iOS-Klickr.exe" --pmd3 remote tunneld
    timeout /t 3 /nobreak >nul
    start "" "iOS-Klickr.exe"
    exit /b 0
)

REM Mode A: Source code mode with Python 3.10+
if not exist "pyproject.toml" (
    echo [ERROR] pyproject.toml not found in "%cd%".
    echo Make sure you extracted the full ZIP archive before running start_windows.bat.
    pause
    exit /b 1
)

set "PY_CMD="
python -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
if not errorlevel 1 (
    set "PY_CMD=python"
)

if not defined PY_CMD (
    py -3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
    if not errorlevel 1 (
        set "PY_CMD=py -3"
    )
)

if not exist ".venv\Scripts\python.exe" (
    if not defined PY_CMD (
        echo [ERROR] Python 3.10+ was not found on this machine.
        echo Please install Python 3.12 from https://www.python.org/downloads/
        echo and check "Add python.exe to PATH" during installation.
        pause
        exit /b 1
    )
    echo Creating Python virtual environment ^(.venv^)...
    %PY_CMD% -m venv .venv
    if errorlevel 1 (
        echo [ERROR] Failed to create .venv virtual environment.
        pause
        exit /b 1
    )
)

REM Verify required packages exist inside .venv (self-heal incomplete installs)
".venv\Scripts\python.exe" -c "import ios_klickr, pymobiledevice3, PySide6" >nul 2>&1
if errorlevel 1 (
    echo Installing Python dependencies into .venv ^(this may take 1-2 minutes^)...
    ".venv\Scripts\python.exe" -m pip install --upgrade pip
    ".venv\Scripts\python.exe" -m pip install -e .
    if errorlevel 1 (
        echo [ERROR] Failed to install project dependencies.
        echo Please check your network connection and try again.
        pause
        exit /b 1
    )
)

echo Starting tunneld in background...
start "iOS-Klickr tunneld" /min ".venv\Scripts\python.exe" -m pymobiledevice3 remote tunneld
timeout /t 3 /nobreak >nul

echo Launching iOS Klick'r GUI...
".venv\Scripts\python.exe" -m ios_klickr.app
if errorlevel 1 (
    echo [ERROR] iOS Klick'r exited unexpectedly ^(code %errorlevel%^).
    pause
    exit /b %errorlevel%
)

exit /b 0
