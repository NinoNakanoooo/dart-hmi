"""程序入口：python -m dart_hmi [--sim] [--connect]"""
from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QIcon
from PySide6.QtWidgets import QApplication

from .ui.main_window import MainWindow

ICON_PATH = Path(__file__).resolve().parent / "assets" / "dart_hmi.ico"


def main() -> int:
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setApplicationName("DART HMI")
    app.setApplicationDisplayName("飞镖机器人上位机")
    if ICON_PATH.exists():
        app.setWindowIcon(QIcon(str(ICON_PATH)))

    font = QFont("Microsoft YaHei UI", 9)
    font.setHintingPreference(QFont.PreferFullHinting)
    app.setFont(font)

    win = MainWindow()
    win.show()

    if "--sim" in sys.argv:
        win.chk_sim.setChecked(True)
        win._toggle_connection()
    elif "--connect" in sys.argv:
        win._toggle_connection()

    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
