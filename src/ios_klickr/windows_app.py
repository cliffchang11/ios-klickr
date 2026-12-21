"""Windows lightweight desktop app installer and windowless launcher for iOS Klick'r."""

from __future__ import annotations

import argparse
import ctypes
from dataclasses import dataclass
import os
from pathlib import Path
import subprocess
import sys
import time
import traceback
from typing import Any, Callable, Optional

from PIL import Image
import requests


APP_DISPLAY_NAME = "iOS Klick'r"
SHORTCUT_FILENAME = "iOS Klick'r.lnk"
TUNNELD_URL = "http://127.0.0.1:49151/"
CREATE_NO_WINDOW = 0x08000000
ICO_SIZES = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]


def get_project_root() -> Path:
    """Return the repository/project root directory."""
    return Path(__file__).resolve().parents[2]


def get_log_path(project_root: Optional[Path] = None) -> Path:
    """Return log path for Windows windowless launcher and background tunneld."""
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        return Path(local_app_data) / "iOS-Klickr" / "windows_launcher.log"
    root = project_root or get_project_root()
    return root / ".ios_klickr_windows.log"


def generate_ico(png_path: Path, ico_path: Path) -> Path:
    """Convert PNG app icon into a multi-resolution Windows .ico file."""
    if not png_path.is_file():
        raise FileNotFoundError(f"Icon PNG not found: {png_path}")
    ico_path.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(png_path) as img:
        rgba = img.convert("RGBA")
        rgba.save(ico_path, format="ICO", sizes=ICO_SIZES)
    return ico_path


def set_lnk_runas_flag(lnk_path: Path) -> None:
    """Set SLDF_RUNAS_USER (bit 0x20 at offset 0x15) on a Windows .lnk file."""
    data = bytearray(lnk_path.read_bytes())
    if len(data) <= 0x15:
        raise ValueError(f"Invalid .lnk file (too short): {lnk_path}")
    data[0x15] |= 0x20
    lnk_path.write_bytes(bytes(data))


def _ps_quote(value: str) -> str:
    """Single-quote a string safely for PowerShell."""
    return "'" + value.replace("'", "''") + "'"


def build_install_shortcuts_ps(
    *,
    target_exe: Path,
    arguments: str,
    working_dir: Path,
    icon_path: Path,
    shortcut_name: str = SHORTCUT_FILENAME,
    description: str = "iOS Klick'r Automation Controller",
    run_as_admin: bool = True,
) -> str:
    """Build PowerShell script to create Desktop and Start Menu shortcuts with RunAs flag."""
    runas_block = ""
    if run_as_admin:
        runas_block = (
            "    $bytes = [System.IO.File]::ReadAllBytes($lnkPath)\n"
            "    if ($bytes.Length -gt 0x15) {\n"
            "        $bytes[0x15] = $bytes[0x15] -bor 0x20\n"
            "        [System.IO.File]::WriteAllBytes($lnkPath, $bytes)\n"
            "    }\n"
        )
    return (
        "$ErrorActionPreference = 'Stop'\n"
        "$shell = New-Object -ComObject WScript.Shell\n"
        "$desktopDir = [Environment]::GetFolderPath('Desktop')\n"
        "$programsDir = [Environment]::GetFolderPath('Programs')\n"
        "$targets = @(\n"
        f"    (Join-Path $desktopDir {_ps_quote(shortcut_name)}),\n"
        f"    (Join-Path $programsDir {_ps_quote(shortcut_name)})\n"
        ")\n"
        "foreach ($lnkPath in $targets) {\n"
        "    $dir = Split-Path -Parent $lnkPath\n"
        "    if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }\n"
        "    $sc = $shell.CreateShortcut($lnkPath)\n"
        f"    $sc.TargetPath = {_ps_quote(str(target_exe))}\n"
        f"    $sc.Arguments = {_ps_quote(arguments)}\n"
        f"    $sc.WorkingDirectory = {_ps_quote(str(working_dir))}\n"
        f"    $sc.IconLocation = {_ps_quote(str(icon_path) + ',0')}\n"
        f"    $sc.Description = {_ps_quote(description)}\n"
        "    $sc.Save()\n"
        f"{runas_block}"
        "    Write-Output $lnkPath\n"
        "}\n"
        "try {\n"
        "    Add-Type -Namespace Win32 -Name ShellRefresh -MemberDefinition "
        "'[DllImport(\"shell32.dll\")] public static extern void SHChangeNotify(int wEventId, int uFlags, IntPtr dwItem1, IntPtr dwItem2);'\n"
        "    [Win32.ShellRefresh]::SHChangeNotify(0x08000000, 0x0000, [IntPtr]::Zero, [IntPtr]::Zero)\n"
        "} catch {}\n"
    )


def build_uninstall_shortcuts_ps(shortcut_name: str = SHORTCUT_FILENAME) -> str:
    """Build PowerShell script to remove Desktop and Start Menu shortcuts."""
    return (
        "$ErrorActionPreference = 'Stop'\n"
        "$desktopDir = [Environment]::GetFolderPath('Desktop')\n"
        "$programsDir = [Environment]::GetFolderPath('Programs')\n"
        "$targets = @(\n"
        f"    (Join-Path $desktopDir {_ps_quote(shortcut_name)}),\n"
        f"    (Join-Path $programsDir {_ps_quote(shortcut_name)})\n"
        ")\n"
        "foreach ($lnkPath in $targets) {\n"
        "    if (Test-Path $lnkPath) {\n"
        "        Remove-Item -LiteralPath $lnkPath -Force\n"
        "        Write-Output \"REMOVED: $lnkPath\"\n"
        "    }\n"
        "}\n"
    )


def _run_powershell(script: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
        capture_output=True,
        text=True,
        check=False,
    )


def install_shortcuts(
    project_root: Optional[Path] = None,
    *,
    ps_runner: Callable[[str], subprocess.CompletedProcess[str]] = _run_powershell,
) -> list[str]:
    """Generate .ico and install Desktop + Start Menu shortcuts for the current project folder."""
    root = (project_root or get_project_root()).resolve()
    png_path = root / "assets" / "ios_klickr.png"
    ico_path = root / "assets" / "ios_klickr.ico"
    generate_ico(png_path, ico_path)

    pythonw = root / ".venv" / "Scripts" / "pythonw.exe"
    target_exe = pythonw if pythonw.is_file() else Path(sys.executable)
    ps_script = build_install_shortcuts_ps(
        target_exe=target_exe,
        arguments="-m ios_klickr.windows_app launch",
        working_dir=root,
        icon_path=ico_path,
        run_as_admin=True,
    )
    proc = ps_runner(ps_script)
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        raise RuntimeError(f"Failed to create Windows shortcuts: {detail}")
    return [line.strip() for line in proc.stdout.splitlines() if line.strip()]


def uninstall_shortcuts(
    *,
    ps_runner: Callable[[str], subprocess.CompletedProcess[str]] = _run_powershell,
) -> list[str]:
    """Remove Desktop and Start Menu shortcuts created by install_shortcuts."""
    ps_script = build_uninstall_shortcuts_ps()
    proc = ps_runner(ps_script)
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        raise RuntimeError(f"Failed to remove Windows shortcuts: {detail}")
    return [line.strip() for line in proc.stdout.splitlines() if line.strip()]


def is_windows_admin() -> bool:
    """Return True if current process holds Windows Administrator privileges."""
    if sys.platform != "win32":
        return True
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001
        return False


def show_error_dialog(title: str, message: str) -> None:
    """Display a native Windows error MessageBox (or stderr on non-Windows)."""
    if sys.platform == "win32":
        try:
            ctypes.windll.user32.MessageBoxW(None, message, title, 0x10)
            return
        except Exception:  # noqa: BLE001
            pass
    print(f"[{title}] {message}", file=sys.stderr)


def relaunch_as_admin(project_root: Path) -> bool:
    """Trigger UAC elevation for the current Python executable running windows_app launch."""
    if sys.platform != "win32":
        return False
    res = ctypes.windll.shell32.ShellExecuteW(
        None,
        "runas",
        sys.executable,
        "-m ios_klickr.windows_app launch",
        str(project_root),
        1,
    )
    return int(res) > 32


def is_tunneld_reachable(url: str = TUNNELD_URL, timeout: float = 0.5) -> bool:
    """Return True if local pymobiledevice3 tunneld HTTP API responds."""
    try:
        resp = requests.get(url, timeout=timeout)
        return resp.status_code == 200
    except Exception:  # noqa: BLE001
        return False


def resolve_tunneld_python(project_root: Path) -> Path:
    """Prefer .venv/Scripts/python.exe for headless tunneld subprocess."""
    venv_py = project_root / ".venv" / "Scripts" / "python.exe"
    if venv_py.is_file():
        return venv_py
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe":
        sibling = exe.with_name("python.exe")
        if sibling.is_file():
            return sibling
    return exe


@dataclass
class LauncherDeps:
    """Injectable hooks for deterministic behavioral testing of launch_gui_with_tunneld."""

    is_admin: Callable[[], bool] = is_windows_admin
    relaunch_admin: Callable[[Path], bool] = relaunch_as_admin
    tunneld_ready: Callable[[], bool] = is_tunneld_reachable
    popen: Callable[..., Any] = subprocess.Popen
    run_gui: Optional[Callable[[], int]] = None
    show_error: Callable[[str, str], None] = show_error_dialog
    sleep: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.monotonic


def _stop_process(proc: Any) -> None:
    """Gracefully terminate a subprocess, escalating to kill on timeout."""
    if proc is None:
        return
    try:
        if proc.poll() is not None:
            return
        proc.terminate()
        try:
            proc.wait(timeout=3.0)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=2.0)
    except Exception:  # noqa: BLE001
        pass


def launch_gui_with_tunneld(
    project_root: Optional[Path] = None,
    *,
    tunneld_wait_s: float = 5.0,
    deps: Optional[LauncherDeps] = None,
) -> int:
    """Launch hidden background tunneld (if needed), run GUI, and clean up tunneld on exit."""
    root = (project_root or get_project_root()).resolve()
    d = deps or LauncherDeps()

    if not d.is_admin():
        if d.relaunch_admin(root):
            return 0
        d.show_error(
            APP_DISPLAY_NAME,
            "Administrator privileges are required to start the iOS developer tunnel.\n"
            "Please accept the UAC prompt or run iOS Klick'r as administrator.",
        )
        return 1

    log_path = get_log_path(root)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    owned_proc: Any = None
    log_handle = None

    try:
        log_handle = log_path.open("a", encoding="utf-8")
        if not d.tunneld_ready():
            py_exe = resolve_tunneld_python(root)
            kwargs: dict[str, Any] = {
                "cwd": str(root),
                "stdout": log_handle,
                "stderr": subprocess.STDOUT,
            }
            if sys.platform == "win32":
                kwargs["creationflags"] = CREATE_NO_WINDOW
            owned_proc = d.popen(
                [str(py_exe), "-m", "pymobiledevice3", "remote", "tunneld"],
                **kwargs,
            )
            deadline = d.clock() + tunneld_wait_s
            while d.clock() < deadline:
                if d.tunneld_ready():
                    break
                if owned_proc.poll() is not None:
                    break
                d.sleep(0.2)

        from .app import main as app_main, set_windows_app_id

        set_windows_app_id()

        if d.run_gui is not None:
            return int(d.run_gui())

        return int(app_main())
    except Exception as exc:  # noqa: BLE001
        if log_handle is not None:
            log_handle.write("\n--- Launcher Exception ---\n")
            log_handle.write(traceback.format_exc())
            log_handle.flush()
        d.show_error(
            f"{APP_DISPLAY_NAME} - Launch Error",
            f"Failed to start {APP_DISPLAY_NAME}:\n{exc}\n\nLog file:\n{log_path}",
        )
        return 1
    finally:
        _stop_process(owned_proc)
        if log_handle is not None:
            try:
                log_handle.close()
            except Exception:  # noqa: BLE001
                pass


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="iOS Klick'r Windows app helper")
    parser.add_argument("action", choices=["install", "uninstall", "launch"])
    args = parser.parse_args(argv)

    if args.action == "install":
        created = install_shortcuts()
        for item in created:
            print(f"Created shortcut: {item}")
        return 0
    if args.action == "uninstall":
        removed = uninstall_shortcuts()
        if not removed:
            print("No shortcuts found to remove.")
        else:
            for item in removed:
                print(item)
        return 0
    return launch_gui_with_tunneld()


if __name__ == "__main__":
    raise SystemExit(main())
