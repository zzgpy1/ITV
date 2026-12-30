# -*- coding: utf-8 -*-
"""后台线程：刷新源库 / 检测 / 本地全量 / 云端工作流"""
from __future__ import annotations

import threading

from PySide6.QtCore import QThread, Signal

from .catalog import Catalog, Source
from .cloud import GitHubCloud, CloudError
from .config import Settings
from .local_task import run_local
from .probe import probe_many


class RefreshWorker(QThread):
    log = Signal(str)
    done = Signal(object, str)

    def __init__(self, cat: Catalog, settings: Settings, parent=None):
        super().__init__(parent)
        self.cat = cat
        self.settings = settings

    def run(self):
        try:
            msg = self.cat.refresh_from_site(self.settings, progress=self.log.emit)
            self.done.emit(self.cat, msg)
        except Exception as e:
            self.done.emit(self.cat, f"刷新失败：{e}")


class ProbeWorker(QThread):
    log = Signal(str)
    one_done = Signal(object)
    done = Signal(int, int)

    def __init__(self, sources: list[Source], settings: Settings, parent=None):
        super().__init__(parent)
        self.sources = sources
        self.settings = settings
        self.stop_flag = threading.Event()

    def run(self):
        ok = 0
        total = len(self.sources)

        def on_one(s: Source):
            nonlocal ok
            if s.status == "ok":
                ok += 1
            self.one_done.emit(s)

        probe_many(self.sources, self.settings, on_done=on_one,
                   stop_flag=self.stop_flag, workers=self.settings.concurrency)
        self.done.emit(ok, total)

    def stop(self):
        self.stop_flag.set()


class LocalWorker(QThread):
    log = Signal(str)
    progress = Signal(str, int, int)
    done = Signal(object)

    def __init__(self, urls: list[str], settings: Settings, limit: int, parent=None):
        super().__init__(parent)
        self.urls = urls
        self.settings = settings
        self.limit = limit
        self.stop_flag = threading.Event()

    def run(self):
        try:
            res = run_local(self.urls, self.settings, limit=self.limit,
                            on_log=self.log.emit, on_progress=self.progress.emit,
                            stop_flag=self.stop_flag)
            self.done.emit(res)
        except Exception as e:
            self.log.emit(f"本地任务出错：{e}")
            self.done.emit(None)

    def stop(self):
        self.stop_flag.set()


class CloudWorker(QThread):
    log = Signal(str)
    progress = Signal(str)
    done = Signal(object)

    def __init__(self, settings: Settings, force: bool, skip_discover: bool, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.force = force
        self.skip_discover = skip_discover

    def run(self):
        s = self.settings
        gh = GitHubCloud(s.gh_token, s.gh_owner, s.gh_repo, s.gh_workflow)
        try:
            self.log.emit(f"触发 {s.gh_owner}/{s.gh_repo} 的 {s.gh_workflow} …")
            run_id = gh.trigger(force_refresh=self.force, skip_discover=self.skip_discover)
            if not run_id:
                self.log.emit("触发成功，但没拿到 run id（可能还在排队）")
                self.done.emit(None)
                return
            self.log.emit(f"已触发，run id = {run_id}")

            def tick(status, concl, sec):
                self.progress.emit(f"工作流 {status or '—'} / {concl or '—'} · 已 {sec}s")

            info = gh.wait_run(run_id, on_tick=tick)
            desc = GitHubCloud.describe(info)
            self.log.emit(f"工作流结束：{desc}")
            self.done.emit(info)
        except CloudError as e:
            self.log.emit(f"云端失败：{e}")
            self.done.emit(None)
        except Exception as e:
            self.log.emit(f"云端异常：{e}")
            self.done.emit(None)
