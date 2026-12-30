# -*- coding: utf-8 -*-
"""配置读写：存在 %APPDATA%\\ITVDesktop\\config.json"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, asdict, field
from typing import Any

APP_DIR_NAME = "ITVDesktop"


def app_dir() -> str:
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    d = os.path.join(base, APP_DIR_NAME)
    os.makedirs(d, exist_ok=True)
    return d


def data_dir() -> str:
    d = os.path.join(app_dir(), "data")
    os.makedirs(d, exist_ok=True)
    return d


CFG_PATH = os.path.join(app_dir(), "config.json")


@dataclass
class Settings:
    # 源库
    catalog_base: str = "https://itv.19860519.xyz"
    extra_subscribe: list[str] = field(default_factory=list)

    # 代理
    proxy_port: int = 18790
    proxy_ua: str = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                     "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")

    # 播放器
    player_path: str = ""
    use_default_player: bool = False

    # 检测
    concurrency: int = 12
    gate_ttfb_ms: int = 6000
    gate_min_kbps: int = 110
    probe_timeout: float = 8.0
    deep_hls: bool = True          # 是否钻一层分片测速

    # 云端工作流
    gh_token: str = ""
    gh_owner: str = "zzgpy1"
    gh_repo: str = "ITV"
    gh_workflow: str = "update_iptv.yml"

    # 界面
    last_search: str = ""
    window_geometry: str = ""

    def save(self) -> None:
        with open(CFG_PATH, "w", encoding="utf-8") as f:
            json.dump(asdict(self), f, ensure_ascii=False, indent=2)

    @classmethod
    def load(cls) -> "Settings":
        if not os.path.exists(CFG_PATH):
            s = cls()
            s.save()
            return s
        try:
            with open(CFG_PATH, "r", encoding="utf-8") as f:
                raw: dict[str, Any] = json.load(f)
            s = cls()
            for k, v in raw.items():
                if hasattr(s, k):
                    setattr(s, k, v)
            return s
        except Exception:
            return cls()
