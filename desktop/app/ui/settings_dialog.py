# -*- coding: utf-8 -*-
"""设置对话框"""
from __future__ import annotations

import os

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog,
    QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QSpinBox,
    QVBoxLayout, QWidget,
)

from ..core import player
from ..core.config import Settings
from .style import QSS


class SettingsDialog(QDialog):
    def __init__(self, settings: Settings, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.setWindowTitle("设置")
        self.setMinimumWidth(620)
        self.setStyleSheet(QSS)

        v = QVBoxLayout(self)
        v.setContentsMargins(18, 16, 18, 14)
        v.setSpacing(12)

        form = QFormLayout()
        form.setSpacing(10)

        self.base = QLineEdit(settings.catalog_base)
        form.addRow("源库站点", self.base)

        self.port = QSpinBox()
        self.port.setRange(1024, 65000)
        self.port.setValue(settings.proxy_port)
        form.addRow("本地代理端口", self.port)

        self.ua = QLineEdit(settings.proxy_ua)
        form.addRow("请求 UA", self.ua)

        prow = QHBoxLayout()
        self.player = QLineEdit(settings.player_path)
        prow.addWidget(self.player, 1)
        b = QPushButton("选播放器…")
        b.clicked.connect(self._pick_player)
        prow.addWidget(b)
        b2 = QPushButton("自动识别")
        b2.clicked.connect(lambda: self.player.setText(player.detect_player()))
        prow.addWidget(b2)
        pw = QWidget()
        pw.setLayout(prow)
        form.addRow("播放器", pw)

        self.defplayer = QCheckBox("直接用系统默认播放器")
        self.defplayer.setChecked(settings.use_default_player)
        form.addRow("", self.defplayer)

        self.conc = QSpinBox()
        self.conc.setRange(1, 64)
        self.conc.setValue(settings.concurrency)
        form.addRow("并发数", self.conc)

        self.ttfb = QSpinBox()
        self.ttfb.setRange(500, 30000)
        self.ttfb.setSingleStep(500)
        self.ttfb.setValue(settings.gate_ttfb_ms)
        form.addRow("首字节上限 (ms)", self.ttfb)

        self.kbps = QSpinBox()
        self.kbps.setRange(10, 5000)
        self.kbps.setSingleStep(10)
        self.kbps.setValue(settings.gate_min_kbps)
        form.addRow("速度下限 (KB/s)", self.kbps)

        self.timeout = QDoubleSpinBox()
        self.timeout.setRange(2.0, 60.0)
        self.timeout.setSingleStep(1.0)
        self.timeout.setValue(settings.probe_timeout)
        form.addRow("单条超时 (s)", self.timeout)

        self.deep = QCheckBox("HLS 钻一层分片测速（更准，但慢一点）")
        self.deep.setChecked(settings.deep_hls)
        form.addRow("", self.deep)

        v.addLayout(form)

        v.addWidget(self._section("云端工作流（GitHub Actions）"))
        form2 = QFormLayout()
        form2.setSpacing(10)
        self.token = QLineEdit(settings.gh_token)
        self.token.setEchoMode(QLineEdit.Password)
        self.token.setPlaceholderText("fine-grained PAT，要有 Actions: write + Contents: read")
        form2.addRow("Token", self.token)
        self.owner = QLineEdit(settings.gh_owner)
        form2.addRow("仓库所有者", self.owner)
        self.repo = QLineEdit(settings.gh_repo)
        form2.addRow("仓库名", self.repo)
        self.wf = QLineEdit(settings.gh_workflow)
        form2.addRow("工作流文件", self.wf)
        v.addLayout(form2)

        tip = QLabel("Token 只存在本机 %APPDATA%\\ITVDesktop\\config.json，不外传。")
        tip.setObjectName("hint")
        tip.setWordWrap(True)
        v.addWidget(tip)

        btns = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        btns.button(QDialogButtonBox.Save).setText("保存")
        btns.button(QDialogButtonBox.Cancel).setText("取消")
        btns.accepted.connect(self._save)
        btns.rejected.connect(self.reject)
        v.addWidget(btns)

    def _section(self, text: str) -> QLabel:
        lb = QLabel(text)
        lb.setObjectName("panelTitle")
        lb.setContentsMargins(0, 8, 0, 0)
        return lb

    def _pick_player(self):
        p, _ = QFileDialog.getOpenFileName(self, "选择播放器", "", "可执行文件 (*.exe)")
        if p:
            self.player.setText(p)

    def _save(self):
        s = self.settings
        s.catalog_base = self.base.text().strip() or s.catalog_base
        s.proxy_port = self.port.value()
        s.proxy_ua = self.ua.text().strip() or s.proxy_ua
        s.player_path = self.player.text().strip()
        s.use_default_player = self.defplayer.isChecked()
        s.concurrency = self.conc.value()
        s.gate_ttfb_ms = self.ttfb.value()
        s.gate_min_kbps = self.kbps.value()
        s.probe_timeout = self.timeout.value()
        s.deep_hls = self.deep.isChecked()
        s.gh_token = self.token.text().strip()
        s.gh_owner = self.owner.text().strip()
        s.gh_repo = self.repo.text().strip()
        s.gh_workflow = self.wf.text().strip()
        self.accept()
