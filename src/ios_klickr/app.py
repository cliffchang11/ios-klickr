"""Application entry point for iOS Klick'r GUI and frozen pymobiledevice3 sub-commands."""

from __future__ import annotations

import os
import sys


def main() -> int:
    """Launch the iOS Klick'r desktop application or dispatch --pmd3 subcommands."""
    if len(sys.argv) >= 2 and sys.argv[1] == "--pmd3":
        from pymobiledevice3.__main__ import main as pmd3_main

        sys.argv = ["pymobiledevice3", *sys.argv[2:]]
        pmd3_main()
        return 0

    if sys.platform.startswith("linux") and os.environ.get("QT_IM_MODULE") in ("fcitx", "fcitx5"):
        os.environ["QT_IM_MODULE"] = "ibus"

    from pathlib import Path
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication
    from .gui.main_window import MainWindow

    app = QApplication(sys.argv)
    app.setDesktopFileName("ios-klickr")
    base_dir = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2]))
    icon_path = base_dir / "assets" / "ios_klickr.png"
    if icon_path.is_file():
        app.setWindowIcon(QIcon(str(icon_path)))
    win = MainWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
