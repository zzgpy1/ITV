# -*- coding: utf-8 -*-
"""播放器：把代理地址丢给 PotPlayer / VLC / 系统默认"""
from __future__ import annotations

import os
import subprocess
import sys

from .config import Settings

KNOWN_PLAYERS = [
    r"C:\Program Files\DAUM\PotPlayer\PotPlayerMini64.exe",
    r"C:\Program Files (x86)\DAUM\PotPlayer\PotPlayerMini64.exe",
    r"C:\Program Files\VideoLAN\VLC\vlc.exe",
    r"C:\Program Files (x86)\VideoLAN\VLC\vlc.exe",
]


def detect_player() -> str:
    for p in KNOWN_PLAYERS:
        if os.path.exists(p):
            return p
    return ""


def launch(settings: Settings, url: str) -> tuple[bool, str]:
    if settings.use_default_player:
        try:
            os.startfile(url)  # type: ignore[attr-defined]
            return True, "已交给系统默认播放器"
        except Exception as e:
            return False, f"打开失败：{e}"

    exe = settings.player_path or detect_player()
    if not exe or not os.path.exists(exe):
        try:
            os.startfile(url)  # type: ignore[attr-defined]
            return True, "没找到 PotPlayer，已交给系统默认播放器"
        except Exception as e:
            return False, f"没找到播放器：{e}"

    try:
        args = [exe, url]
        if exe.lower().endswith("vlc.exe"):
            args = [exe, "--network-caching=1500", url]
        subprocess.Popen(args, close_fds=True)
        return True, f"已用 {os.path.basename(exe)} 打开"
    except Exception as e:
        return False, f"启动播放器失败：{e}"
