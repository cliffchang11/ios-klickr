"""Application entry point for iOS Klick'r GUI and frozen pymobiledevice3 sub-commands."""

from __future__ import annotations

import ctypes
import os
from pathlib import Path
import sys
from typing import Any, Optional


APP_USER_MODEL_ID = "cliffchang11.ios_klickr.app"
WM_SETICON = 0x0080
ICON_SMALL = 0
ICON_BIG = 1
IMAGE_ICON = 1
LR_LOADFROMFILE = 0x0010
SM_CXICON = 11
SM_CYICON = 12
SM_CXSMICON = 49
SM_CYSMICON = 50


def set_windows_app_id(
    app_id: str = APP_USER_MODEL_ID,
    *,
    platform: Optional[str] = None,
    shell32: Any = None,
) -> bool:
    """Register Windows AppUserModelID before QApplication so taskbar uses our own icon."""
    plat = sys.platform if platform is None else platform
    if plat != "win32":
        return False
    try:
        lib = shell32 if shell32 is not None else ctypes.windll.shell32
        lib.SetCurrentProcessExplicitAppUserModelID(app_id)
        return True
    except Exception:  # noqa: BLE001
        return False


def resolve_app_icon_paths(
    base_dir: Optional[Path] = None,
    *,
    platform: Optional[str] = None,
    cwd: Optional[Path] = None,
) -> tuple[Optional[Path], Optional[Path]]:
    """Return (qt_icon_path, win32_ico_path) prioritizing .ico on Windows and .png elsewhere."""
    plat = sys.platform if platform is None else platform
    candidates: list[Path] = []
    if base_dir is not None:
        candidates.append(base_dir / "assets")
    else:
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidates.append(Path(meipass) / "assets")
        candidates.append(Path(__file__).resolve().parents[2] / "assets")
    cwd_assets = (cwd if cwd is not None else Path.cwd()) / "assets"
    if cwd_assets not in candidates:
        candidates.append(cwd_assets)

    ico_found: Optional[Path] = None
    png_found: Optional[Path] = None
    for assets_dir in candidates:
        if ico_found is None and (assets_dir / "ios_klickr.ico").is_file():
            ico_found = assets_dir / "ios_klickr.ico"
        if png_found is None and (assets_dir / "ios_klickr.png").is_file():
            png_found = assets_dir / "ios_klickr.png"

    if plat == "win32":
        return (ico_found or png_found, ico_found)
    return (png_found or ico_found, ico_found)


def apply_win32_window_icon(
    hwnd: int,
    ico_path: Optional[Path],
    *,
    platform: Optional[str] = None,
    user32: Any = None,
) -> tuple[Any, Any]:
    """Apply .ico directly to native Win32 HWND (ICON_BIG & ICON_SMALL) for Windows taskbar."""
    plat = sys.platform if platform is None else platform
    if plat != "win32" or not hwnd or ico_path is None or not ico_path.is_file():
        return (None, None)
    try:
        lib = user32 if user32 is not None else ctypes.windll.user32
        if user32 is None:
            lib.LoadImageW.argtypes = [
                ctypes.c_void_p,
                ctypes.c_wchar_p,
                ctypes.c_uint,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_uint,
            ]
            lib.LoadImageW.restype = ctypes.c_void_p
            lib.SendMessageW.argtypes = [
                ctypes.c_void_p,
                ctypes.c_uint,
                ctypes.c_size_t,
                ctypes.c_void_p,
            ]
            lib.SendMessageW.restype = ctypes.c_ssize_t

        big_w = int(lib.GetSystemMetrics(SM_CXICON)) or 48
        big_h = int(lib.GetSystemMetrics(SM_CYICON)) or 48
        small_w = int(lib.GetSystemMetrics(SM_CXSMICON)) or 16
        small_h = int(lib.GetSystemMetrics(SM_CYSMICON)) or 16

        hicon_big = lib.LoadImageW(None, str(ico_path), IMAGE_ICON, big_w, big_h, LR_LOADFROMFILE)
        hicon_small = lib.LoadImageW(
            None, str(ico_path), IMAGE_ICON, small_w, small_h, LR_LOADFROMFILE
        )
        if hicon_big:
            lib.SendMessageW(hwnd, WM_SETICON, ICON_BIG, hicon_big)
        if hicon_small:
            lib.SendMessageW(hwnd, WM_SETICON, ICON_SMALL, hicon_small)
        return (hicon_big, hicon_small)
    except Exception:  # noqa: BLE001
        return (None, None)


def main() -> int:
    """Launch the iOS Klick'r desktop application or dispatch --pmd3 subcommands."""
    if len(sys.argv) >= 2 and sys.argv[1] == "--pmd3":
        from pymobiledevice3.__main__ import main as pmd3_main

        sys.argv = ["pymobiledevice3", *sys.argv[2:]]
        pmd3_main()
        return 0

    if sys.platform.startswith("linux") and os.environ.get("QT_IM_MODULE") in ("fcitx", "fcitx5"):
        os.environ["QT_IM_MODULE"] = "ibus"

    # Must be set before QApplication / native window creation on Windows
    set_windows_app_id()

    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication
    from .gui.main_window import MainWindow

    app = QApplication(sys.argv)
    app.setDesktopFileName("ios-klickr")
    qt_icon_path, ico_path = resolve_app_icon_paths()
    app_icon = QIcon(str(qt_icon_path)) if qt_icon_path is not None else QIcon()
    if not app_icon.isNull():
        app.setWindowIcon(app_icon)

    win = MainWindow()
    if not app_icon.isNull():
        win.setWindowIcon(app_icon)
    win.show()

    if sys.platform == "win32" and ico_path is not None:
        win._win32_hicons = apply_win32_window_icon(int(win.winId()), ico_path)  # type: ignore[attr-defined]

    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
