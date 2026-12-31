# -*- coding: utf-8 -*-
"""主窗口"""
from __future__ import annotations

import time
from datetime import datetime

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QGuiApplication
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QHBoxLayout, QHeaderView, QInputDialog,
    QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMenu,
    QMessageBox, QPlainTextEdit, QPushButton, QSplitter, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from ..core import player
from ..core.catalog import Catalog, Channel, Source
from ..core.config import Settings, app_dir
from ..core.local_task import OUT_DIR
from ..core.order import ChannelOrder, load_demo
from ..core.proxy import ProxyServer
from ..core.sources import DEFAULT_SUBSCRIBE
from ..core.workers import CloudWorker, LocalWorker, ProbeWorker, RefreshWorker
from .settings_dialog import SettingsDialog
from .style import QSS

COLOR_OK = QColor("#16a34a")
COLOR_BAD = QColor("#dc2626")
COLOR_UNK = QColor("#8a93a3")
COLOR_BLUE = QColor("#3f6fff")


def fmt_time(ts: float) -> str:
    if not ts:
        return "—"
    return datetime.fromtimestamp(ts).strftime("%m-%d %H:%M")


def fmt_url(u: str, n: int = 62) -> str:
    return u if len(u) <= n else u[:n] + "…"


def group_rank(g: str) -> int:
    if "央视" in g:
        return 0
    if "卫视" in g:
        return 1
    if "分省" in g or "地方" in g or "本地" in g:
        return 2
    if "综艺" in g or "解说" in g:
        return 4
    return 3


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.settings = Settings.load()
        self.cat = Catalog.load()
        self.order = ChannelOrder(load_demo())
        self.proxy = ProxyServer(self.settings)
        self.proxy.cat_provider = lambda: self.cat
        self.proxy.order_provider = lambda: self.order
        self.worker = None
        self.current: Channel | None = None
        self.url_rows: dict[str, int] = {}

        self.setWindowTitle("ITV 桌面 · 电视源搜索检测与播放")
        self.resize(1440, 900)
        self.setStyleSheet(QSS)

        self._build()
        self._log("ITV 桌面已启动")
        self._log(f"数据目录：{app_dir()}")
        if self.cat.channels:
            self._log(f"本地源库：{len(self.cat.channels)} 台 / "
                      f"{sum(len(c.sources) for c in self.cat.channels.values())} 条源"
                      f"（{fmt_time(self.cat.refreshed_at)}）")
        self._refresh_channels()
        if not self.cat.channels:
            QTimer.singleShot(400, self.refresh_catalog)

    # ---------------- UI ----------------
    def _build(self):
        root = QWidget()
        v = QVBoxLayout(root)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)

        # 顶栏
        top = QWidget(objectName="topbar")
        h = QHBoxLayout(top)
        h.setContentsMargins(16, 10, 16, 10)
        h.setSpacing(10)

        brand = QLabel("ITV 桌面", objectName="brand")
        h.addWidget(brand)

        self.btn_refresh = QPushButton("刷新源库")
        self.btn_refresh.clicked.connect(self.refresh_catalog)
        h.addWidget(self.btn_refresh)

        self.lbl_updated = QLabel("—", objectName="hint")
        h.addWidget(self.lbl_updated)

        h.addStretch(1)

        self.search = QLineEdit()
        self.search.setPlaceholderText("搜台名，例如 湖南卫视 / CCTV5 / 凤凰")
        self.search.setClearButtonEnabled(True)
        self.search.setFixedWidth(300)
        self.search.textChanged.connect(self._on_search)
        h.addWidget(self.search)

        self.btn_probe = QPushButton("检测此台", objectName="primary")
        self.btn_probe.clicked.connect(self.probe_current)
        h.addWidget(self.btn_probe)

        self.btn_local = QPushButton("本地全量检测")
        self.btn_local.clicked.connect(self.run_local)
        h.addWidget(self.btn_local)

        self.btn_cloud = QPushButton("云端更新")
        self.btn_cloud.clicked.connect(self.run_cloud)
        h.addWidget(self.btn_cloud)

        self.btn_proxy = QPushButton("代理：未启动")
        self.btn_proxy.clicked.connect(self.toggle_proxy)
        h.addWidget(self.btn_proxy)

        self.btn_setting = QPushButton("设置")
        self.btn_setting.clicked.connect(self.open_settings)
        h.addWidget(self.btn_setting)

        v.addWidget(top)

        # 主体
        self.splitter = QSplitter(Qt.Vertical)
        body = QSplitter(Qt.Horizontal)

        # 左：频道
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(12, 12, 6, 12)
        lv.setSpacing(8)

        row = QHBoxLayout()
        self.group = QComboBox()
        self.group.addItem("全部分组")
        self.group.currentIndexChanged.connect(self._refresh_channels)
        row.addWidget(self.group, 1)
        lv.addLayout(row)

        self.list = QListWidget()
        self.list.setSelectionMode(QAbstractItemView.SingleSelection)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.currentItemChanged.connect(self._on_channel)
        lv.addWidget(self.list, 1)

        self.lbl_list_stat = QLabel("—", objectName="stat")
        lv.addWidget(self.lbl_list_stat)

        # 右：源
        right = QWidget()
        rv = QVBoxLayout(right)
        rv.setContentsMargins(6, 12, 12, 12)
        rv.setSpacing(8)

        head = QHBoxLayout()
        self.lbl_channel = QLabel("选一个台", objectName="panelTitle")
        head.addWidget(self.lbl_channel)
        self.lbl_ch_stat = QLabel("", objectName="stat")
        head.addWidget(self.lbl_ch_stat)
        head.addStretch(1)

        self.btn_play = QPushButton("▶ 播放选中源", objectName="primary")
        self.btn_play.clicked.connect(self.play_current)
        head.addWidget(self.btn_play)

        self.btn_copy_proxy = QPushButton("复制代理地址")
        self.btn_copy_proxy.clicked.connect(self.copy_proxy)
        head.addWidget(self.btn_copy_proxy)

        self.btn_all = QPushButton("全部频道")
        self.btn_all.setToolTip("复制一份播放列表地址，播放器加载后就能一个地址切全部频道")
        self.btn_all.clicked.connect(self.copy_playlist)
        head.addWidget(self.btn_all)

        self.btn_probe_one = QPushButton("检测选中")
        self.btn_probe_one.clicked.connect(self.probe_selected)
        head.addWidget(self.btn_probe_one)
        rv.addLayout(head)

        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["状态", "来源", "地址", "首字节", "速度", "说明"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setAlternatingRowColors(False)
        self.table.doubleClicked.connect(self.play_current)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._table_menu)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.Fixed)
        hh.setSectionResizeMode(1, QHeaderView.Fixed)
        hh.setSectionResizeMode(2, QHeaderView.Stretch)
        hh.setSectionResizeMode(3, QHeaderView.Fixed)
        hh.setSectionResizeMode(4, QHeaderView.Fixed)
        hh.setSectionResizeMode(5, QHeaderView.Fixed)
        self.table.setColumnWidth(0, 72)
        self.table.setColumnWidth(1, 96)
        self.table.setColumnWidth(3, 84)
        self.table.setColumnWidth(4, 84)
        self.table.setColumnWidth(5, 120)
        rv.addWidget(self.table, 1)

        body.addWidget(left)
        body.addWidget(right)
        body.setStretchFactor(0, 3)
        body.setStretchFactor(1, 7)
        body.setSizes([380, 1000])

        # 日志
        log_box = QWidget()
        lv2 = QVBoxLayout(log_box)
        lv2.setContentsMargins(12, 0, 12, 8)
        lv2.setSpacing(4)
        lv2.addWidget(QLabel("运行日志", objectName="stat"))
        self.logbox = QPlainTextEdit()
        self.logbox.setReadOnly(True)
        self.logbox.setMaximumBlockCount(2000)
        lv2.addWidget(self.logbox)

        self.splitter.addWidget(body)
        self.splitter.addWidget(log_box)
        self.splitter.setSizes([680, 140])
        v.addWidget(self.splitter, 1)

        self.setCentralWidget(root)

        self.lbl_proxy = QLabel("代理未启动")
        self.lbl_task = QLabel("空闲")
        self.statusBar().addWidget(self.lbl_proxy, 1)
        self.statusBar().addPermanentWidget(self.lbl_task)

    # ---------------- 日志 ----------------
    def _log(self, msg: str):
        self.logbox.appendPlainText(f"[{datetime.now():%H:%M:%S}] {msg}")

    # ---------------- 频道列表 ----------------
    def _fill_groups(self):
        cur = self.group.currentText() or "全部分组"
        groups = sorted({c.group for c in self.cat.channels.values()},
                        key=lambda g: (self.order.group_rank(g), g))
        self.group.blockSignals(True)
        self.group.clear()
        self.group.addItem("全部分组")
        for g in groups:
            self.group.addItem(g)
        idx = self.group.findText(cur)
        self.group.setCurrentIndex(idx if idx >= 0 else 0)
        self.group.blockSignals(False)

    def _on_search(self, _text: str):
        if not hasattr(self, "_search_timer"):
            self._search_timer = QTimer(self)
            self._search_timer.setSingleShot(True)
            self._search_timer.timeout.connect(self._refresh_channels)
        self._search_timer.start(220)

    def _refresh_channels(self):
        self._fill_groups()
        g = self.group.currentText()
        kw = self.search.text().strip()
        items = list(self.cat.channels.values())
        if g and g != "全部分组":
            items = [c for c in items if c.group == g]
        if kw:
            low = kw.lower()
            items = [c for c in items if low in c.name.lower()]
        if g == "全部分组" and not kw:
            items.sort(key=lambda c: (self.order.sort_key(c.name, c.group),
                                      self.order.group_rank(c.group)))
        else:
            items.sort(key=lambda c: self.order.sort_key(c.name, c.group))

        self.list.blockSignals(True)
        self.list.clear()
        for c in items:
            mark = "●" if c.ok_count else "○"
            show = c.name if len(c.name) <= 16 else c.name[:15] + "…"
            it = QListWidgetItem(f"{mark} {show}    {c.ok_count}/{len(c.sources)}")
            it.setData(Qt.UserRole, c.name)
            it.setToolTip(f"{c.name}（{c.group}）")
            it.setForeground(COLOR_OK if c.ok_count else COLOR_UNK)
            self.list.addItem(it)
        self.list.blockSignals(False)

        total = len(items)
        alive = sum(1 for c in items if c.ok_count)
        if not total and kw:
            self.lbl_list_stat.setText(f"没搜到「{kw}」——源库只有云端整理过的台，想更全点「本地全量检测」")
        else:
            self.lbl_list_stat.setText(f"共 {total} 台，其中 {alive} 台有可用源")
        self.lbl_updated.setText(f"源库 {fmt_time(self.cat.refreshed_at)}")

        if total:
            self.list.setCurrentRow(0)

    def _on_channel(self, cur: QListWidgetItem | None, _prev=None):
        if cur is None:
            return
        name = cur.data(Qt.UserRole)
        ch = self.cat.channels.get(name)
        if not ch:
            return
        self.current = ch
        self.lbl_channel.setText(ch.name)
        self.lbl_ch_stat.setText(f"{ch.group} · 可用 {ch.ok_count}/{len(ch.sources)}")
        self._fill_table(ch)

    def _fill_table(self, ch: Channel):
        self.table.setRowCount(0)
        self.url_rows.clear()
        for s in ch.sources:
            r = self.table.rowCount()
            self.table.insertRow(r)
            self.url_rows[s.url] = r
            self._paint_row(r, s)

    def _paint_row(self, r: int, s: Source):
        def cell(col: int, text: str, color: QColor | None = None):
            it = QTableWidgetItem(text)
            if color:
                it.setForeground(color)
            if col in (3, 4):
                it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            else:
                it.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            self.table.setItem(r, col, it)

        st_txt = {"ok": "可用", "dead": "不可用", "unknown": "未测"}[s.status]
        st_color = {"ok": COLOR_OK, "dead": COLOR_BAD, "unknown": COLOR_UNK}[s.status]
        cell(0, st_txt, st_color)
        cell(1, s.tag or s.kind or "—")
        cell(2, fmt_url(s.url))
        cell(3, f"{s.latency:.0f} ms" if s.latency >= 0 else "—",
             COLOR_OK if 0 <= s.latency <= 3000 else None)
        cell(4, f"{s.kbps:.0f} KB/s" if s.kbps >= 0 else "—",
             COLOR_OK if s.kbps >= 300 else None)
        cell(5, s.reason or "—", COLOR_BAD if s.status == "dead" else None)

    # ---------------- 操作 ----------------
    def _selected_source(self) -> Source | None:
        if not self.current:
            return None
        row = self.table.currentRow()
        if row < 0 or row >= len(self.current.sources):
            return None
        return self.current.sources[row]

    def play_current(self):
        s = self._selected_source()
        if not s:
            self._log("先选中一行源再播放")
            return
        self._ensure_proxy()
        url = self.proxy.play_url(s.url)
        ok, msg = player.launch(self.settings, url)
        self._log(f"播放 {s.url} → {msg}")

    def copy_proxy(self):
        s = self._selected_source()
        if not s:
            return
        self._ensure_proxy()
        QGuiApplication.clipboard().setText(self.proxy.play_url(s.url))
        self._log("代理地址已复制")

    def copy_playlist(self):
        self._ensure_proxy()
        url = self.proxy.playlist_url()
        QGuiApplication.clipboard().setText(url)
        n = sum(1 for c in self.cat.channels.values() if c.ok_count)
        self._log(f"全部频道播放地址：{url}（{n} 台）")
        QMessageBox.information(
            self, "全部频道播放地址",
            f"已复制到剪贴板：\n{url}\n\n"
            f"里面是 {n} 个有可用源的台，每台自动挑最快的一条源，顺序按节目单。\n\n"
            "用法：\n"
            "· PotPlayer：右键 →「打开」→「打开 URL/文件」，粘贴地址\n"
            "· VLC：「媒体」→「打开网络串流」，粘贴地址\n"
            "加载后就能在播放器里直接换台，所有请求都走本机代理。")

    def _table_menu(self, pos):
        s = self._selected_source()
        if not s:
            return
        m = QMenu(self)
        m.addAction("播放", self.play_current)
        m.addAction("复制代理地址", self.copy_proxy)
        m.addAction("复制原始地址",
                    lambda: QGuiApplication.clipboard().setText(s.url))
        m.addAction("只用这条再检测一次", self.probe_selected)
        m.exec(self.table.viewport().mapToGlobal(pos))

    def _ensure_proxy(self):
        if not self.proxy.running:
            ok, msg = self.proxy.start()
            self._log(msg)
            self._update_proxy_label()

    def toggle_proxy(self):
        if self.proxy.running:
            self.proxy.stop()
            self._log("代理已停止")
        else:
            ok, msg = self.proxy.start()
            self._log(msg)
        self._update_proxy_label()

    def _update_proxy_label(self):
        if self.proxy.running:
            self.btn_proxy.setText(f"代理：运行中 :{self.proxy.port}")
            self.lbl_proxy.setText(f"代理 http://127.0.0.1:{self.proxy.port}/play")
        else:
            self.btn_proxy.setText("代理：未启动")
            self.lbl_proxy.setText("代理未启动")

    # ---------------- 检测 ----------------
    def _busy(self, on: bool, msg: str = ""):
        for b in (self.btn_refresh, self.btn_probe, self.btn_local, self.btn_cloud):
            b.setEnabled(not on)
        self.lbl_task.setText(msg if on else "空闲")

    def probe_current(self):
        if not self.current:
            return
        self._probe_list(self.current.sources)

    def probe_selected(self):
        s = self._selected_source()
        if s:
            self._probe_list([s])

    def _probe_list(self, sources: list[Source]):
        if not sources:
            return
        if self.worker and self.worker.isRunning():
            self._log("还有任务在跑，等会儿")
            return
        self._busy(True, f"检测 {len(sources)} 条")
        self._log(f"开始检测 {len(sources)} 条源")
        w = ProbeWorker(sources, self.settings, self)
        w.log.connect(self._log)
        w.one_done.connect(self._on_probe_one)
        w.done.connect(self._on_probe_done)
        w.finished.connect(lambda: self._busy(False))
        self.worker = w
        w.start()

    def _on_probe_one(self, s: Source):
        r = self.url_rows.get(s.url)
        if r is not None and r < self.table.rowCount():
            self._paint_row(r, s)
        if self.current and s in self.current.sources:
            self.lbl_ch_stat.setText(
                f"{self.current.group} · 可用 {self.current.ok_count}/{len(self.current.sources)}")

    def _on_probe_done(self, ok: int, total: int):
        self._log(f"检测完成：{ok}/{total} 条可用")
        self.cat.save()
        if self.current:
            name = self.current.name
            self._refresh_keep(name)

    def _refresh_keep(self, name: str):
        kw = self.search.text()
        g = self.group.currentText()
        self.search.blockSignals(True)
        self._refresh_channels()
        self.search.blockSignals(False)
        for i in range(self.list.count()):
            it = self.list.item(i)
            if it.data(Qt.UserRole) == name:
                self.list.setCurrentRow(i)
                break

    # ---------------- 源库 ----------------
    def refresh_catalog(self):
        if self.worker and self.worker.isRunning():
            self._log("还有任务在跑，等会儿")
            return
        self._busy(True, "刷新源库")
        w = RefreshWorker(self.cat, self.settings, self)
        w.log.connect(self._log)
        w.done.connect(self._on_refresh_done)
        w.finished.connect(lambda: self._busy(False))
        self.worker = w
        w.start()

    def _on_refresh_done(self, cat: Catalog, msg: str):
        self._log(f"源库刷新：{msg}")
        self.cat = cat
        self.order = ChannelOrder(load_demo())
        self._refresh_channels()

    # ---------------- 本地全量 ----------------
    def run_local(self):
        if self.worker and self.worker.isRunning():
            self._log("还有任务在跑，等会儿")
            return
        n, ok = QInputDialog.getInt(
            self, "本地全量检测",
            "先测多少条源？（0 = 全部，几千条会很慢，建议先用 200 试）",
            200, 0, 20000, 50)
        if not ok:
            return
        urls = list(DEFAULT_SUBSCRIBE) + list(self.settings.extra_subscribe)
        self._busy(True, "本地全量检测")
        self._log(f"本地模式启动：{len(urls)} 个订阅源，测速上限 {n or '全部'}")
        w = LocalWorker(urls, self.settings, n, self)
        w.log.connect(self._log)
        w.progress.connect(self._on_progress)
        w.done.connect(self._on_local_done)
        w.finished.connect(lambda: self._busy(False))
        self.worker = w
        w.start()

    def _on_progress(self, stage: str, cur: int, total: int):
        self.lbl_task.setText(f"{stage} {cur}/{total}")

    def _on_local_done(self, res):
        if not res:
            self._log("本地任务没跑完")
            return
        self._log(f"本地完成：{res['sources_ok']}/{res['total']} 可用，覆盖 {res['channels']} 台，"
                  f"用时 {res['cost']}s")
        cat = res.get("catalog")
        if cat:
            self.cat = cat
            self.cat.save()
            self._refresh_channels()
        QMessageBox.information(self, "本地检测完成",
                                f"可用源 {res['sources_ok']}/{res['total']}\n"
                                f"覆盖 {res['channels']} 台\n"
                                f"导出：{res['m3u']}")

    # ---------------- 云端 ----------------
    def run_cloud(self):
        if self.worker and self.worker.isRunning():
            self._log("还有任务在跑，等会儿")
            return
        if not self.settings.gh_token:
            QMessageBox.information(self, "还没配 Token",
                                    "云端更新需要 GitHub Token（Actions 写权限）。\n"
                                    "点「设置」填进去，或者先在本地跑检测。")
            self.open_settings()
            return
        ret = QMessageBox.question(
            self, "触发云端工作流",
            f"现在触发 {self.settings.gh_owner}/{self.settings.gh_repo} 的\n"
            f"{self.settings.gh_workflow}？\n\n跑一轮大概十几分钟。")
        if ret != QMessageBox.Yes:
            return
        self._busy(True, "云端工作流")
        w = CloudWorker(self.settings, force=False, skip_discover=False, parent=self)
        w.log.connect(self._log)
        w.progress.connect(lambda t: self.lbl_task.setText(t))
        w.done.connect(self._on_cloud_done)
        w.finished.connect(lambda: self._busy(False))
        self.worker = w
        w.start()

    def _on_cloud_done(self, info):
        if not info:
            return
        if info.get("conclusion") == "success":
            self._log("云端跑完了，自动刷新源库")
            self.refresh_catalog()
        else:
            self._log("云端没有成功，源库不动")

    # ---------------- 设置 ----------------
    def open_settings(self):
        dlg = SettingsDialog(self.settings, self)
        if dlg.exec():
            self.settings = dlg.settings
            self.settings.save()
            self.proxy.cfg = self.settings
            self._log("设置已保存")
            self._update_proxy_label()

    # ---------------- 退出 ----------------
    def closeEvent(self, e):
        try:
            if self.proxy.running:
                self.proxy.stop()
            self.settings.save()
        except Exception:
            pass
        e.accept()
