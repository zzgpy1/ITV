# -*- coding: utf-8 -*-
"""界面样式"""

QSS = """
QWidget {
    background: #f4f6fa;
    color: #1f2329;
    font-family: "Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI";
    font-size: 13px;
}
QMainWindow { background: #f4f6fa; }

#topbar {
    background: #ffffff;
    border-bottom: 1px solid #e5e8ef;
}
#brand { font-size: 15px; font-weight: 700; color: #1b3fa0; }
#hint { color: #8a93a3; font-size: 12px; }

QPushButton {
    background: #ffffff;
    border: 1px solid #d8dde7;
    border-radius: 6px;
    padding: 6px 13px;
    color: #1f2329;
}
QPushButton:hover { border-color: #3f6fff; color: #3f6fff; }
QPushButton:pressed { background: #eef2ff; }
QPushButton:disabled { color: #b6bcc7; border-color: #e5e8ef; background: #f7f8fb; }
QPushButton#primary {
    background: #3f6fff; color: #ffffff; border: none; font-weight: 600;
}
QPushButton#primary:hover { background: #2f5ff0; }
QPushButton#primary:disabled { background: #b9c8f5; color: #ffffff; }
QPushButton#ghost { border: none; background: transparent; color: #3f6fff; }
QPushButton#ghost:hover { background: #eef2ff; }

QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {
    background: #ffffff;
    border: 1px solid #d8dde7;
    border-radius: 6px;
    padding: 6px 10px;
    selection-background-color: #3f6fff;
}
QLineEdit:focus, QComboBox:focus { border-color: #3f6fff; }
QComboBox::drop-down { border: none; width: 18px; }
QComboBox QAbstractItemView {
    background: #ffffff; border: 1px solid #e5e8ef; selection-background-color: #eaf0ff;
    selection-color: #1b3fa0;
}

QListWidget, QTableWidget {
    background: #ffffff;
    border: 1px solid #e5e8ef;
    border-radius: 8px;
    outline: none;
}
QListWidget::item {
    padding: 7px 10px;
    border-bottom: 1px solid #f4f6fa;
}
QListWidget::item:selected {
    background: #eaf0ff;
    color: #1b3fa0;
}
QListWidget::item:hover { background: #f6f8fe; }

QTableWidget {
    gridline-color: #f2f4f8;
    selection-background-color: #eaf0ff;
    selection-color: #1b3fa0;
}
QHeaderView::section {
    background: #f8fafc;
    border: none;
    border-bottom: 1px solid #e5e8ef;
    border-right: 1px solid #f2f4f8;
    padding: 7px 8px;
    font-weight: 600;
    color: #4a5361;
}

QPlainTextEdit {
    background: #ffffff;
    border: 1px solid #e5e8ef;
    border-radius: 6px;
    font-family: Consolas, "Courier New", monospace;
    font-size: 12px;
    color: #4a5361;
}

QStatusBar { background: #ffffff; border-top: 1px solid #e5e8ef; color: #6b7480; }
QStatusBar::item { border: none; }

QSplitter::handle { background: #f4f6fa; width: 6px; }

QLabel#panelTitle { font-weight: 700; color: #1f2329; font-size: 14px; }
QLabel#stat { color: #8a93a3; font-size: 12px; }
QCheckBox { spacing: 6px; }
QDialog { background: #f4f6fa; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 0; }
QScrollBar::handle:vertical { background: #d5dae4; border-radius: 5px; min-height: 30px; }
QScrollBar::handle:vertical:hover { background: #c0c7d4; }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; }
QScrollBar:horizontal { background: transparent; height: 10px; }
QScrollBar::handle:horizontal { background: #d5dae4; border-radius: 5px; min-width: 30px; }
"""
