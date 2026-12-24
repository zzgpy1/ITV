"""从 HLS 主清单解析分辨率/帧率，给「只回了 200、没跑过 ffprobe」的源补上清晰度。

为什么需要：ffmpeg 深度验证一轮只能覆盖一百来条，剩下的地址在 tv.m3u 里没有任何
width/height/fps 属性，播放器换源时看不出哪条是 1080、哪条是标清。而绝大多数
m3u8 主清单（master playlist）本来就在 `#EXT-X-STREAM-INF` 里写着
`RESOLUTION=1920x1080,FRAME-RATE=25`，读前 64KB 就能拿到，成本几乎为零。

拿不到的情况（单码率直出流、ts、php 直出）一律留空，不编造。
"""
import asyncio
import re
from typing import Dict, Iterable, List, Optional, Tuple

import aiohttp

from src.config_loader import config
from src.logger import logger

_MASTER_HINT = "#EXT-X-STREAM-INF"
_RES_RE = re.compile(r"RESOLUTION=(\d{2,5})x(\d{2,5})", re.I)
_FPS_RE = re.compile(r"FRAME-RATE=([\d.]+)", re.I)
_HEAD_BYTES = 65536
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
      "Accept": "*/*"}


def _is_hls(url: str) -> bool:
    u = url.lower()
    return ".m3u8" in u or "playlist" in u or "/hls/" in u


def parse_master(text: str) -> Optional[Tuple[int, int, float]]:
    """返回该主清单里最高的 (宽, 高, 帧率)；不是主清单则返回 None"""
    if _MASTER_HINT not in text:
        return None
    best: Optional[Tuple[int, int, float]] = None
    for line in text.splitlines():
        if not line.lstrip().upper().startswith(_MASTER_HINT):
            continue
        m = _RES_RE.search(line)
        if not m:
            continue
        w, h = int(m.group(1)), int(m.group(2))
        f = _FPS_RE.search(line)
        fps = float(f.group(1)) if f else 0.0
        if best is None or (h, fps) > (best[1], best[2]):
            best = (w, h, fps)
    return best


async def _fetch_head(session: aiohttp.ClientSession, url: str, timeout: float) -> str:
    headers = dict(UA)
    headers["Range"] = f"bytes=0-{_HEAD_BYTES - 1}"
    async with session.get(url, headers=headers,
                           timeout=aiohttp.ClientTimeout(total=timeout)) as r:
        if r.status >= 400:
            return ""
        raw = await r.content.read(_HEAD_BYTES)
        return raw.decode("utf-8", "ignore")


async def _probe_one(session, sem, url, timeout):
    async with sem:
        try:
            return url, parse_master(await _fetch_head(session, url, timeout))
        except Exception:
            return url, None


def _collect_urls(channels: Iterable[dict]) -> List[str]:
    seen = set()
    out = []
    for ch in channels:
        for u in (ch.get("urls") or [ch.get("url")] or []):
            if isinstance(u, str) and u.startswith("http") and _is_hls(u) and u not in seen:
                seen.add(u)
                out.append(u)
    return out


async def annotate_resolutions(channels: List[dict],
                               concurrency: int = None,
                               timeout: float = None) -> Dict[str, Tuple[int, int, float]]:
    """给每个频道补 width/height/fps，并把同一频道的源按清晰度重排（高清在前）。

    只做「有证据才动」的排序：
      · 已解析到分辨率的地址按 (高, 帧率) 降序排在前面
      · 没解析到的一律保持原来的相对顺序，整体排在后面
    """
    concurrency = int(concurrency or config.get("res_probe_concurrency", 16))
    timeout = float(timeout or config.get("res_probe_timeout", 6))
    urls = _collect_urls(channels)
    if not urls:
        logger.info("🎞️ 清晰度解析：没有需要解析的 m3u8 地址")
        return {}

    sem = asyncio.Semaphore(concurrency)
    connector = aiohttp.TCPConnector(limit=concurrency, ssl=False, force_close=True)
    async with aiohttp.ClientSession(connector=connector) as session:
        results = await asyncio.gather(*(_probe_one(session, sem, u, timeout) for u in urls))

    known = {u: r for u, r in results if r}
    bucketed = {"4k": 0, "1080": 0, "720": 0, "sd": 0}
    for w, h, _f in known.values():
        if h >= 2160:
            bucketed["4k"] += 1
        elif h >= 1080:
            bucketed["1080"] += 1
        elif h >= 720:
            bucketed["720"] += 1
        else:
            bucketed["sd"] += 1

    changed = 0
    for ch in channels:
        urls_of = [u for u in (ch.get("urls") or []) if isinstance(u, str)]
        if not urls_of:
            continue
        hit = [u for u in urls_of if u in known]
        miss = [u for u in urls_of if u not in known]
        hit.sort(key=lambda u: (known[u][1], known[u][2]), reverse=True)
        ordered = hit + miss
        if ordered != urls_of:
            changed += 1
        ch["urls"] = ordered
        ch["url"] = ordered[0]
        best = known.get(ordered[0])
        if best:
            ch["width"], ch["height"], ch["fps"] = best[0], best[1], best[2]

    logger.info(f"🎞️ 清晰度解析：{len(urls)} 条 m3u8 → 解析到 {len(known)} 条"
                f"（4K {bucketed['4k']} / 1080P {bucketed['1080']} / 720P {bucketed['720']}"
                f" / 标清 {bucketed['sd']}），{changed} 个频道按清晰度重排主源")
    return known
