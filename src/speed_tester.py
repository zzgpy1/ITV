import asyncio
import aiohttp
import time
import re
from urllib.parse import urlparse, urljoin

from src.config_loader import config
from src.logger import logger
from src.database import get_db_cache, channel_key
from src.http_client import HttpClient

HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
HTTP_TIMEOUT = config.http_timeout
HEAD_TIMEOUT = int(config.get("timeout", 6))
DOWNLOAD_CHUNK_SIZE = config.download_chunk_size
MAX_RETRY_BEFORE_BLACKLIST = config.max_retry_before_blacklist
SLOW_SPEED_THRESHOLD = config.slow_speed_threshold
CACHE_SPEED_HOURS = config.cache_speed_hours
HOST_CACHE_TTL = int(config.get("host_cache_ttl_seconds", 300))
FINAL_VERIFY_ENABLE = bool(config.get("final_verify_enable", True))
# 同一主机连续失败多少次就本轮直接放弃该主机的其余地址（省掉大量必然超时的探测）
HOST_DEAD_THRESHOLD = int(config.get("host_dead_threshold", 3))

INVALID_CONTENT_PATTERNS = [r'<html', r'<!DOCTYPE', r'404 not found', r'access denied',
                            r'forbidden', r'请勿滥用', r'该资源暂不可用', r'live\.twitch\.tv/embed', r'youtube\.com']

# 合法的直播流 content-type 白名单（不少源返回 text/plain 或 octet-stream）
VALID_CONTENT_TYPES = ("video", "mpegurl", "x-mpegurl", "mp2t", "octet-stream", "text/plain")

# Host 级进程内缓存：host -> (latency_ms, success, timestamp)
_HOST_CACHE: dict = {}
# 本轮内 host 连续失败计数，用于快速跳过整台死主机
_HOST_FAILS: dict = {}


def _get_host(url: str) -> str:
    try:
        return urlparse(url).netloc
    except Exception:
        return ""


def _fmt_dur(sec: float) -> str:
    sec = int(max(sec, 0))
    if sec >= 3600:
        return f"{sec // 3600}h{(sec % 3600) // 60:02d}m"
    if sec >= 60:
        return f"{sec // 60}m{sec % 60:02d}s"
    return f"{sec}s"


class _Progress:
    """单行滚动进度：每 interval 秒才写一行日志，避免把 Actions 日志刷成上千行。"""

    def __init__(self, total: int, label: str = "测速", interval: float = 20.0):
        self.total = max(int(total), 1)
        self.done = 0
        self.label = label
        self.interval = interval
        self.start = time.time()
        self._last = 0.0
        self._finished = False

    def update(self, n: int = 1):
        self.done += n
        now = time.time()
        if now - self._last < self.interval and self.done < self.total:
            return
        self._last = now
        final = self.done >= self.total
        self._finished = final
        self._emit(now, final=final)

    def _emit(self, now: float, final: bool = False):
        elapsed = now - self.start
        pct = self.done * 100 // self.total
        rate = self.done / elapsed if elapsed > 0 else 0
        eta = (self.total - self.done) / rate if rate > 0 else 0
        filled = int(20 * self.done / self.total)
        bar = "█" * filled + "░" * (20 - filled)
        tag = "✅" if final else "⏳"
        tail = f"总耗时 {_fmt_dur(elapsed)}" if final else f"剩约 {_fmt_dur(eta)}"
        logger.info(f"{tag} {self.label} {pct:3d}% |{bar}| {self.done}/{self.total} · "
                    f"{rate:.1f}/s · 已用 {_fmt_dur(elapsed)} · {tail}")

    def close(self):
        if not self._finished:
            self._emit(time.time(), final=True)


async def _head_verify(session: aiohttp.ClientSession, url: str, timeout: int = 5) -> bool:
    """最终轻量校验（只 HEAD，不下载）"""
    try:
        async with session.head(url, timeout=timeout, allow_redirects=True, headers=HEADERS) as resp:
            return resp.status == 200
    except Exception:
        return False


async def _verify_hls_segment(session: aiohttp.ClientSession, url: str, playlist: bytes,
                              depth: int = 0) -> bool:
    """真正拉一个分片：m3u8 壳子（分片 404 / 返回网页）不算能播"""
    try:
        text = playlist.decode('utf-8', 'replace')
        if text.lstrip().startswith('<!DOCTYPE') or '<html' in text[:200].lower():
            return False
        refs = [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.strip().startswith('#')]
        if not refs:
            return False
        first = refs[0]
        if not first.startswith('http'):
            first = urljoin(url, first)
        is_master = '#EXT-X-STREAM-INF' in text
        if is_master and depth < 1:
            async with session.get(first, timeout=HEAD_TIMEOUT, headers=HEADERS) as resp:
                if resp.status != 200:
                    return False
                child = await resp.content.read(256 * 1024)
            return await _verify_hls_segment(session, first, child, depth + 1)
        async with session.get(first, timeout=HEAD_TIMEOUT,
                               headers={**HEADERS, "Range": "bytes=0-2047"}) as resp:
            if resp.status not in (200, 206):
                return False
            chunk = await resp.content.read(2048)
            if not chunk:
                return False
            head = chunk.lstrip()[:32].lower()
            return not (head.startswith(b'<') or b'<!doctype' in head or b'<html' in head)
    except Exception:
        return False


async def probe_channel_advanced(session: aiohttp.ClientSession, channel: dict, db):
    """
    返回: (channel, latency, is_valid, speed, is_slow)
    """
    url = channel["url"]
    host = _get_host(url)

    # 本轮内该主机已连续失败多次：直接判死，不再浪费超时时间
    if host and _HOST_FAILS.get(host, 0) >= HOST_DEAD_THRESHOLD:
        channel["_dead_host"] = True
        return channel, 0, False, 0, False

    # 冻结源：若已到期则解冻进入测速
    if await db.is_frozen(url):
        logger.debug(f"⛔ 冻结中跳过: {url[:80]}")
        channel["_frozen_skip"] = True
        return channel, 0, False, 0, False

    # 速度缓存
    key = channel_key(channel["name"], url)
    cached = await db.get_speed_result(key, max_age_hours=CACHE_SPEED_HOURS)
    if cached and cached.get("latency", 9999) < SLOW_SPEED_THRESHOLD:
        channel["latency"] = cached["latency"]
        channel["video_codec"] = cached.get("video_codec", "")
        return channel, cached["latency"], True, 0, False

    # Host 缓存
    if host:
        h = _HOST_CACHE.get(host)
        if h and (time.time() - h[2]) < HOST_CACHE_TTL and h[1] and h[0] < SLOW_SPEED_THRESHOLD:
            channel["latency"] = h[0]
            channel["_host_cache_hit"] = True
            return channel, h[0], True, 0, False

    try:
        start = time.time()
        async with session.head(url, timeout=HEAD_TIMEOUT, allow_redirects=True, headers=HEADERS) as resp:
            if resp.status != 200:
                await _record_failure(db, url, key, host)
                return channel, 0, False, 0, False
            content_type = resp.headers.get("content-type", "").lower()
            # 允许 HLS / TS / 通用二进制流，避免合法源因 content-type 被判死
            if not any(t in content_type for t in VALID_CONTENT_TYPES):
                await _record_failure(db, url, key, host)
                return channel, 0, False, 0, False

        head_latency = int((time.time() - start) * 1000)
        start_download = time.time()
        range_header = {"Range": f"bytes=0-{DOWNLOAD_CHUNK_SIZE-1}"}
        async with session.get(url, timeout=HTTP_TIMEOUT, headers={**HEADERS, **range_header}) as resp:
            if resp.status not in [200, 206]:
                await _record_failure(db, url, key, host)
                return channel, head_latency, False, 0, False

            data = await resp.content.read(DOWNLOAD_CHUNK_SIZE)
            if not data:
                await _record_failure(db, url, key, host)
                return channel, head_latency, False, 0, False

            data_lower = data.lower()
            for pattern in INVALID_CONTENT_PATTERNS:
                if re.search(pattern.encode(), data_lower):
                    await _record_failure(db, url, key, host)
                    return channel, head_latency, False, 0, False

            is_valid = False
            is_playlist = False
            if data.startswith(b'#EXTM3U') or b'#EXTINF' in data:
                is_valid = True
                is_playlist = True
            else:
                for sig in [b'\x00\x00\x00\x18ftyp', b'\x00\x00\x00\x1cftyp',
                            b'\x1a\x45\xdf\xa3', b'\x47\x40\x00', b'FLV']:
                    if data.startswith(sig):
                        is_valid = True
                        break
            if not is_valid:
                await _record_failure(db, url, key, host)
                return channel, head_latency, False, 0, False
            # m3u8 壳子还要验证分片真的能拉，否则「能播」是假的
            if is_playlist and not await _verify_hls_segment(session, url, data):
                logger.debug(f"🕳️ 分片不可用: {url[:80]}")
                await _record_failure(db, url, key, host)
                return channel, head_latency, False, 0, False

            download_time = time.time() - start_download
            speed = len(data) / max(download_time, 0.001) / 1024
            final_latency = head_latency + int(download_time * 1000)
            is_slow = final_latency > SLOW_SPEED_THRESHOLD

            # 记录成功 + 写测速缓存 + 解冻
            await db.set_speed_result(key, {
                "name": channel.get("name", ""),
                "url": url,
                "latency": final_latency,
                "video_codec": channel.get("video_codec", ""),
            })
            await db.update_candidate_latency(key, final_latency, True)
            await db.save_speed_history(key, url, final_latency, True)
            if await db.is_frozen(url):
                await db.unfreeze_source(url)
            if host:
                _HOST_CACHE[host] = (final_latency, True, time.time())
                _HOST_FAILS.pop(host, None)
            channel["latency"] = final_latency
            channel["speed"] = speed
            return channel, final_latency, True, speed, is_slow

    except Exception as e:
        logger.debug(f"测速失败 {url}: {e}")
        # 只有网络层失败（超时/连不上）才算这台主机真的挂了，HTTP 403 之类不算
        await _record_failure(db, url, key, host, count_host=True)
        return channel, 0, False, 0, False


async def _record_failure(db, url: str, key: str, host: str = "", count_host: bool = False):
    """记录失败并按阈值触发冻结；count_host=True 表示网络层失败，计入主机健康度"""
    if host and count_host:
        _HOST_FAILS[host] = _HOST_FAILS.get(host, 0) + 1
    fail_streak = await db.increment_fail_count(url)
    if fail_streak >= MAX_RETRY_BEFORE_BLACKLIST:
        # increment_fail_count 内部已冻结，这里仅打日志
        logger.debug(f"❄️ 源连续失败 {fail_streak} 次，已冻结: {url[:80]}")
    await db.update_candidate_latency(key, 0, False)
    await db.save_speed_history(key, url, 0, False)


async def _final_verify_batch(session: aiohttp.ClientSession, channels: list, sem: asyncio.Semaphore) -> list:
    """对入选频道做最终 HEAD 校验，剔除不可用的"""
    if not FINAL_VERIFY_ENABLE or not channels:
        return channels

    async def check(ch):
        async with sem:
            if ch.get("_host_cache_hit") and await _head_verify(session, ch["url"], timeout=5):
                return ch
            # 未走缓存或校验通过
            if not ch.get("_host_cache_hit"):
                return ch  # 已经实际下载测速，无需再校验
            return None

    results = await asyncio.gather(*[check(ch) for ch in channels])
    kept = [r for r in results if r is not None]
    removed = len(channels) - len(kept)
    if removed > 0:
        logger.info(f"🔎 最终校验剔除 {removed} 个 Host 缓存假阳性频道")
    return kept


async def test_channels_concurrent(channels_dict: dict) -> list:
    db = await get_db_cache()
    channels = list(channels_dict.values())
    valid = []
    semaphore = asyncio.Semaphore(config.max_workers)

    # --- 冻结源统计 ---
    frozen_in_batch = 0
    normal_channels = []
    for ch in channels:
        url = ch.get("url")
        if not url or not isinstance(url, str):
            continue
        if await db.is_frozen(url):
            frozen_in_batch += 1
        else:
            normal_channels.append(ch)

    # --- 到期解冻：额外取一批可重测的冻结源加入测速队列 ---
    retest_urls = await db.get_sources_to_retest(limit=500)
    if retest_urls:
        existing_urls = {ch.get("url") for ch in normal_channels}
        for u in retest_urls:
            if u and u not in existing_urls:
                normal_channels.append({"name": "retest", "url": u, "source_key": u})

    frozen_total = await db.get_frozen_count()
    if frozen_in_batch or retest_urls:
        logger.info(f"❄️ 冻结源 {frozen_in_batch} 个跳过；解冻重测 {len(retest_urls)} 个；冻结表总数 {frozen_total}")

    if not normal_channels:
        logger.warning("⚠️ 无可用源测速")
        return []

    # --- 同一 URL 只测一次：订阅源里同一地址常被不同台名重复收录 ---
    by_url: dict = {}
    for ch in normal_channels:
        by_url.setdefault(ch["url"], []).append(ch)
    dup_saved = len(normal_channels) - len(by_url)
    _HOST_FAILS.clear()

    async with HttpClient.session_context() as session:
        async def probe_with_semaphore(ch):
            async with semaphore:
                return await probe_channel_advanced(session, ch, db)

        async def run_group(url: str, group: list):
            res = await probe_with_semaphore(group[0])
            _, latency, ok, speed, is_slow = res
            if ok:
                for extra in group[1:]:
                    extra["latency"] = latency
                    extra["speed"] = speed
            return group, latency, ok, speed, is_slow

        logger.info(f"🔍 待测 {len(normal_channels)} 个频道 → 合并为 {len(by_url)} 个唯一地址"
                    f"（同址去重省下 {dup_saved} 次探测）")
        progress = _Progress(len(by_url), "测速")
        tasks = [run_group(u, g) for u, g in by_url.items()]
        for coro in asyncio.as_completed(tasks):
            group, latency, ok, speed, is_slow = await coro
            progress.update(1)
            if ok:
                if not is_slow:
                    valid.extend(group)
                else:
                    # 慢速入候选池
                    k = channel_key(group[0]["name"], group[0]["url"])
                    await db.add_to_candidate(k, group[0]["name"], group[0]["url"], latency)
                    logger.debug(f"🐢 慢速源: {group[0]['name']} {latency}ms")
        progress.close()

        # --- 最终校验 ---
        verified = await _final_verify_batch(session, valid, semaphore)

    logger.info(f"📊 测速完成，有效频道: {len(verified)}/{len(normal_channels)}"
                f"（唯一地址 {len(by_url)}，冻结跳过 {frozen_in_batch}，解冻重测 {len(retest_urls)}）")
    return verified
