# -*- coding: utf-8 -*-
"""入口"""
from __future__ import annotations

import os
import sys

# 打包后 PyInstaller 用 sys._MEIPASS
if getattr(sys, "frozen", False):
    HERE = sys._MEIPASS  # type: ignore[attr-defined]
    sys.path.insert(0, HERE)
else:
    HERE = os.path.dirname(os.path.abspath(__file__))
    sys.path.insert(0, os.path.dirname(HERE))

import warnings

warnings.filterwarnings("ignore")

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication

from app.ui.main_window import MainWindow


def main():
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setApplicationName("ITV Desktop")
    app.setFont(QFont("Microsoft YaHei UI", 9))
    w = MainWindow()
    w.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
