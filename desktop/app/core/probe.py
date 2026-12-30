# -*- coding: utf-8 -*-
"""探测：对单个源做 Range 直测 + HLS 分片测速，判定可用性"""
from __future__ import annotations

import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Callable, Iterable
from urllib.parse import urljoin

import requests
import urllib3

from .catalog import Source
from .config import Settings

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

_local = threading.local()

CHUNK = 64 * 1024


def _session() -> requests.Session:
    s = getattr(_local, "s", None)
    if s is None:
        s = requests.Session()
        s.trust_env = False
        _local.s = s
    return s


def _headers(url: str, settings: Settings) -> dict:
    m = re.match(r"(https?://[^/]+)", url)
    origin = m.group(1) if m else ""
    return {"User-Agent": settings.proxy_ua,
            "Referer": origin + "/",
            "Accept": "*/*"}


def _timed_read(resp, limit: int, deadline: float, t_req: float | None = None) -> tuple[bytes, float, float]:
    """读最多 limit 字节，返回 (数据, 首字节毫秒, 速度kbps)"""
    t0 = t_req if t_req is not None else time.perf_counter()
    first = None
    total = 0
    buf = bytearray()
    for chunk in resp.iter_content(CHUNK):
        if first is None:
            first = time.perf_counter()
        if chunk:
            buf.extend(chunk)
            total += len(chunk)
        if total >= limit or time.perf_counter() - t0 > deadline:
            break
    now = time.perf_counter()
    ttfb = ((first or now) - t0) * 1000
    dur = max(now - (first or now), 0.001)
    kbps = (total / 1024) / dur
    return bytes(buf[:limit]), ttfb, kbps


def _parse_m3u8(text: str, base_url: str) -> tuple[list[str], list[str]]:
    """返回 (子播放列表, 分片)"""
    variants, segs = [], []
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    for i, line in enumerate(lines):
        if line.startswith("#"):
            if line.startswith("#EXT-X-STREAM-INF"):
                for j in range(i + 1, len(lines)):
                    if not lines[j].startswith("#"):
                        variants.append(urljoin(base_url, lines[j]))
                        break
            continue
        segs.append(urljoin(base_url, line))
    return variants, segs


def probe_one(src: Source, settings: Settings) -> Source:
    url = src.url
    src.checked_at = time.time()
    src.reason = ""
    if not url.lower().startswith(("http://", "https://")):
        src.status = "dead"
        src.reason = "unsupported_scheme"
        return src

    s = _session()
    t_req = time.perf_counter()
    try:
        r = s.get(url, headers=_headers(url, settings), stream=True,
                  timeout=(5, settings.probe_timeout), allow_redirects=True,
                  verify=False)
    except requests.exceptions.SSLError:
        try:
            r = s.get(url, headers=_headers(url, settings), stream=True,
                      timeout=(5, settings.probe_timeout), verify=False)
        except Exception as e:
            src.status = "dead"
            src.reason = f"exc_{type(e).__name__}"
            return src
    except Exception as e:
        src.status = "dead"
        src.reason = f"exc_{type(e).__name__}"
        return src

    src.http = r.status_code
    if r.status_code not in (200, 206):
        src.status = "dead"
        src.reason = f"http_{r.status_code}"
        r.close()
        return src

    ct = (r.headers.get("Content-Type") or "").lower()
    if any(x in ct for x in ("text/html", "application/json", "image/")):
        src.status = "dead"
        src.reason = f"ctype_{ct.split(';')[0]}"
        r.close()
        return src

    deadline = settings.probe_timeout
    data, ttfb, kbps = _timed_read(r, 128 * 1024, deadline + 5, t_req)
    r.close()

    src.latency = round(ttfb, 1)

    head = data[:512].lstrip()
    is_hls = head[:7] == b"#EXTM3U" or "mpegurl" in ct or url.lower().split("?")[0].endswith(".m3u8")
    src.is_hls = is_hls

    if is_hls:
        if not head[:7] == b"#EXTM3U":
            # 声明是 HLS 但没拿到清单，拿一次完整清单
            try:
                r2 = s.get(url, headers=_headers(url, settings), timeout=(5, settings.probe_timeout))
                data = r2.content
                r2.close()
            except Exception as e:
                src.status = "dead"
                src.reason = f"hls_fetch_{type(e).__name__}"
                return src
        text = data.decode("utf-8", "ignore")
        variants, segs = _parse_m3u8(text, url)
        target = variants[0] if variants else None
        if target and settings.deep_hls:
            try:
                rv = s.get(target, headers=_headers(target, settings), timeout=(5, settings.probe_timeout))
                vs, vseg = _parse_m3u8(rv.text, target)
                rv.close()
                if vseg:
                    segs = vseg
            except Exception:
                pass
        if segs and settings.deep_hls:
            speeds, sizes = [], []
            for seg in segs[:2]:
                try:
                    rs = s.get(seg, headers=_headers(seg, settings), stream=True,
                               timeout=(5, settings.probe_timeout))
                    if rs.status_code not in (200, 206):
                        continue
                    d, sf, sk = _timed_read(rs, 256 * 1024, deadline)
                    rs.close()
                    if len(d) < 1024:
                        continue
                    sizes.append(len(d))
                    speeds.append(sk)
                except Exception:
                    continue
            if speeds:
                kbps = min(speeds)
            elif settings.deep_hls:
                src.status = "dead"
                src.reason = "seg_no_data"
                return src
        elif not segs:
            src.status = "dead"
            src.reason = "empty_playlist"
            return src
    else:
        if len(data) < 1024:
            src.status = "dead"
            src.reason = "empty_body"
            return src

    src.kbps = round(kbps, 1)
    if ttfb > settings.gate_ttfb_ms:
        src.status = "dead"
        src.reason = "slow_ttfb"
    elif kbps < settings.gate_min_kbps:
        src.status = "dead"
        src.reason = "slow_speed"
    else:
        src.status = "ok"
        src.reason = "hls" if is_hls else "direct"
    return src


def probe_many(sources: list[Source], settings: Settings,
               on_done: Callable[[Source], None] | None = None,
               stop_flag: threading.Event | None = None,
               workers: int | None = None) -> None:
    n = workers or settings.concurrency
    with ThreadPoolExecutor(max_workers=n) as ex:
        futs = {ex.submit(probe_one, s, settings): s for s in sources}
        for f in as_completed(futs):
            if stop_flag is not None and stop_flag.is_set():
                for x in futs:
                    x.cancel()
                break
            s = futs[f]
            try:
                f.result()
            except Exception as e:
                s.status = "dead"
                s.reason = f"exc_{type(e).__name__}"
            if on_done:
                on_done(s)
