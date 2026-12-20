@echo off
setlocal EnableExtensions

cd /d "%~dp0"

echo ============================================
echo   iOS Klick'r - Install Windows Desktop App
echo ============================================
echo.

if not exist "pyproject.toml" (
    echo [ERROR] pyproject.toml not found in "%cd%".
    echo Please extract the full ZIP archive first, then run install_windows_app.bat.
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

".venv\Scripts\python.exe" -c "import ios_klickr.windows_app, pymobiledevice3, PySide6" >nul 2>&1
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

echo Creating Desktop and Start Menu shortcuts...
".venv\Scripts\python.exe" -m ios_klickr.windows_app install
if errorlevel 1 (
    echo [ERROR] Failed to install Windows app shortcuts.
    pause
    exit /b 1
)

echo.
echo [SUCCESS] iOS Klick'r has been installed!
echo You can now launch "iOS Klick'r" from your Desktop or Start Menu.
echo Note: Do not delete this folder ("%cd%"). If you move it, run this installer again.
pause
exit /b 0
