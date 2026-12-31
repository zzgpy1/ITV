# -*- coding: utf-8 -*-
"""本地模式：采集订阅源 -> 过滤去重 -> 测速 -> 每台挑最好 -> 导出 m3u/txt"""
from __future__ import annotations

import ipaddress
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse

import requests

from .catalog import Catalog, Channel, Source, clean_group, UA
from .config import Settings, data_dir
from .probe import probe_many

OUT_DIR = os.path.join(data_dir(), "output")


def is_private_host(host: str) -> bool:
    try:
        ip = ipaddress.ip_address(host)
        return ip.is_private or ip.is_loopback or ip.is_link_local
    except ValueError:
        return False


def skip_url(url: str) -> bool:
    low = url.lower()
    if low.startswith(("rtp://", "rtsp://", "udp://", "rtmp://")):
        return True
    try:
        host = urlparse(url).hostname or ""
    except Exception:
        return True
    if not host:
        return True
    if is_private_host(host):
        return True
    if re.match(r"^(224|239)\.", host):
        return True
    return False


def fetch_subscribe(urls: list[str], progress=None, log=None) -> Catalog:
    cat = Catalog()
    session = requests.Session()
    session.trust_env = False
    session.headers.update({"User-Agent": UA})
    lock = threading.Lock()

    def one(i_url):
        i, url = i_url
        if progress:
            progress(f"[{i}/{len(urls)}] {urlsplit_host(url)}")
        try:
            r = session.get(url, timeout=25)
            if r.status_code != 200 or len(r.content) < 200:
                if log:
                    log(f"  跳过 {urlsplit_host(url)} HTTP {r.status_code}")
                return
            text = r.text
            with lock:
                if "#EXTM3U" in text[:2000] or "#EXTINF" in text:
                    n = cat.merge_m3u(text, "subscribe")
                else:
                    n = cat.merge_txt(text, "subscribe")
            if log:
                log(f"  {urlsplit_host(url)} +{n}")
        except Exception as e:
            if log:
                log(f"  失败 {urlsplit_host(url)}: {type(e).__name__}")

    with ThreadPoolExecutor(max_workers=6) as ex:
        list(ex.map(one, list(enumerate(urls, 1))))
    return cat


def urlsplit_host(u: str) -> str:
    try:
        return urlparse(u).hostname or u[:30]
    except Exception:
        return u[:30]


def prune(cat: Catalog) -> tuple[int, int]:
    """过滤必然不通的地址，返回 (去重前源数, 去重后源数)"""
    before = sum(len(c.sources) for c in cat.channels.values())
    seen: set[str] = set()
    for ch in list(cat.channels.values()):
        keep: list[Source] = []
        for s in ch.sources:
            if skip_url(s.url):
                continue
            if s.url in seen:
                continue
            seen.add(s.url)
            keep.append(s)
        ch.sources = keep
        if not keep:
            del cat.channels[ch.name]
    return before, len(seen)


def pick_best(cat: Catalog, per_channel: int = 3) -> None:
    """每台留最好的几条源，但不清空——测过的源留在库里，方便下次直接复用"""
    for ch in cat.channels.values():
        ch.sources.sort(key=lambda s: (0 if s.status == "ok" else 1, -s.kbps))
        ok = [s for s in ch.sources if s.status == "ok"]
        if ok:
            ch.sources = ok[:per_channel]
        else:
            # 一条都没通过闸门时留最多 2 条待复测，别把台变成空壳
            ch.sources = ch.sources[:2]


def export(cat: Catalog, name: str = "tv_local") -> tuple[str, str]:
    os.makedirs(OUT_DIR, exist_ok=True)
    m3u_path = os.path.join(OUT_DIR, f"{name}.m3u")
    txt_path = os.path.join(OUT_DIR, f"{name}.txt")
    groups: dict[str, list[Channel]] = {}
    for ch in cat.channels.values():
        if ch.ok_count == 0:
            continue
        groups.setdefault(ch.group, []).append(ch)

    with open(m3u_path, "w", encoding="utf-8") as f:
        f.write("#EXTM3U\n")
        f.write(f"# Generated: {time.strftime('%Y-%m-%d %H:%M:%S')} by ITV Desktop\n")
        for g, chs in groups.items():
            f.write(f"\n# ----- {g} -----\n")
            for ch in chs:
                for s in ch.sources:
                    if s.status != "ok":
                        continue
                    f.write(f'#EXTINF:-1 tvg-id="{ch.tvg_id}" group-title="{g}",{ch.name}\n')
                    f.write(f"{s.url}\n")

    with open(txt_path, "w", encoding="utf-8") as f:
        for ch in sorted(cat.channels.values(), key=lambda c: c.name):
            for s in ch.sources:
                if s.status == "ok":
                    f.write(f"{ch.name},{s.url}\n")

    # 一条可用源都没有的台，单独列一份清单，方便拿去补订阅源
    miss_path = os.path.join(OUT_DIR, f"{name}_缺源台.txt")
    dead = sorted(c.name for c in cat.channels.values() if c.ok_count == 0)
    with open(miss_path, "w", encoding="utf-8") as f:
        f.write(f"# 本地检测后一条可用源都没有的台（共 {len(dead)} 个）\n")
        f.write(f"# 生成时间 {time.strftime('%Y-%m-%d %H:%M:%S')}\n")
        for n in dead:
            f.write(n + "\n")
    return m3u_path, txt_path


def run_local(subscribe_urls: list[str], settings: Settings,
              limit: int = 0,
              on_log=None, on_progress=None,
              stop_flag: threading.Event | None = None) -> dict:
    """完整本地流程，返回统计"""
    t0 = time.time()
    if on_progress:
        on_progress("采集", 0, 1)
    cat = fetch_subscribe(subscribe_urls, progress=on_log and (lambda m: on_log(m)), log=on_log)
    raw_channels = len(cat.channels)
    before, after = prune(cat)
    if on_log:
        on_log(f"采集完成：{raw_channels} 台 / {before} 条源，过滤去重后 {after} 条")

    all_sources = [s for c in cat.channels.values() for s in c.sources]
    if limit:
        all_sources = all_sources[:limit]
    total = len(all_sources)
    if on_log:
        on_log(f"开始测速，共 {total} 条，并发 {settings.concurrency}")

    done = 0
    ok = 0
    lock = threading.Lock()

    def on_one(s: Source):
        nonlocal done, ok
        with lock:
            done += 1
            if s.status == "ok":
                ok += 1
            if on_progress and done % 5 == 0:
                on_progress("测速", done, total)
            if on_log and done % 20 == 0:
                on_log(f"  测速进度 {done}/{total}，可用 {ok}")

    probe_many(all_sources, settings, on_done=on_one, stop_flag=stop_flag)
    if on_progress:
        on_progress("测速", total, total)

    pick_best(cat)
    m3u, txt = export(cat)
    covered = sum(1 for c in cat.channels.values() if c.ok_count > 0)
    cost = int(time.time() - t0)
    if on_log:
        on_log(f"完成：可用 {ok}/{total} 条源，覆盖 {covered} 台，用时 {cost}s")
        on_log(f"已导出：{m3u}")
    return {"channels": covered, "sources_ok": ok, "total": total,
            "cost": cost, "m3u": m3u, "txt": txt, "catalog": cat}
