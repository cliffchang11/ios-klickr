@echo off
setlocal EnableExtensions

cd /d "%~dp0"

echo ============================================
echo   iOS Klick'r - Uninstall Windows Shortcuts
echo ============================================
echo.

if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -c "import ios_klickr.windows_app" >nul 2>&1
    if not errorlevel 1 (
        ".venv\Scripts\python.exe" -m ios_klickr.windows_app uninstall
        if not errorlevel 1 goto :done
    )
)

powershell -NoProfile -ExecutionPolicy Bypass -Command "$n = 'iOS Klick''r.lnk'; @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs')) | ForEach-Object { $p = Join-Path $_ $n; if (Test-Path $p) { Remove-Item -LiteralPath $p -Force; Write-Output ('REMOVED: ' + $p) } }"
if errorlevel 1 (
    echo [ERROR] Failed to remove Windows shortcuts.
    pause
    exit /b 1
)

:done
echo.
echo [SUCCESS] Desktop and Start Menu shortcuts have been removed.
echo Your project folder and scripts were kept intact.
pause
exit /b 0
