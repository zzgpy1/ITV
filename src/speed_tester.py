import asyncio
import aiohttp
import time
import re
from collections import Counter
from urllib.parse import urlparse, urljoin

from src.config_loader import config
from src.logger import logger
from src.database import get_db_cache, channel_key
from src.http_client import HttpClient
from src import provenance
from src.report import REPORT

def _looks_textual(data: bytes) -> bool:
    """判断一段数据是不是网页/文本（不能用首字节判断：TS 载荷里 0x3C 也常见）"""
    head = data[:512]
    if not head:
        return False
    if head[:7] == b'#EXTM3U':
        return True
    printable = sum(1 for b in head if 32 <= b <= 126 or b in (9, 10, 13))
    return printable / len(head) > 0.9


HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
HTTP_TIMEOUT = config.http_timeout
HEAD_TIMEOUT = int(config.get("timeout", 6))
DOWNLOAD_CHUNK_SIZE = config.download_chunk_size
MAX_RETRY_BEFORE_BLACKLIST = config.max_retry_before_blacklist
SLOW_SPEED_THRESHOLD = config.slow_speed_threshold
CACHE_SPEED_HOURS = config.cache_speed_hours
# 速度缓存「可直接复用」的时限：超过它的缓存只能当线索，必须真拉一次流才算通过。
# 调度 6 小时一轮，取 8 小时 = 「上一轮真测过的可复用，再老就必须重测」。
FRESH_CACHE_HOURS = float(config.get("probe_fresh_cache_hours", 8))
HOST_CACHE_TTL = int(config.get("host_cache_ttl_seconds", 300))
FINAL_VERIFY_ENABLE = bool(config.get("final_verify_enable", True))
# 同一主机连续失败多少次就本轮直接放弃该主机的其余地址（省掉大量必然超时的探测）
HOST_DEAD_THRESHOLD = int(config.get("host_dead_threshold", 3))
# 分片级「能不能流畅播」阈值：读多少字节、小于多少算空流、低于多少 KB/s 算卡
SEGMENT_READ_BYTES = int(config.get("segment_read_bytes", 262144))
MIN_SEGMENT_BYTES = int(config.get("min_segment_bytes", 16384))
MIN_SEGMENT_KBPS = float(config.get("min_segment_kbps", 120))

# 代理熔断：家宽出口被打爆（或代理自身限流）时，源站会整批返 503，
# 一条 503 还会连带把整个主机判死。这里做两件事：
#   ① 每条 503/429 立刻用直连补测一次，能过就按直连算；
#   ② 503 占比过高时整轮切直连，并清空主机失败表，避免好源被连坐。
PROXY_BAD_STATUS = (429, 502, 503, 504)
PROXY_TRIP_MIN = int(config.get("proxy_trip_min_samples", 40))
PROXY_TRIP_RATIO = float(config.get("proxy_trip_ratio", 0.6))
_PROXY_PROBES = 0
_PROXY_BAD = 0
_FORCE_DIRECT = False
_DIRECT_RESCUED = 0

INVALID_CONTENT_PATTERNS = [r'<html', r'<!DOCTYPE', r'404 not found', r'access denied',
                            r'forbidden', r'请勿滥用', r'该资源暂不可用', r'live\.twitch\.tv/embed', r'youtube\.com']

# 合法的直播流 content-type 白名单（不少源返回 text/plain 或 octet-stream）
VALID_CONTENT_TYPES = ("video", "mpegurl", "x-mpegurl", "mp2t", "octet-stream", "text/plain")

# Host 级进程内缓存：host -> (latency_ms, success, timestamp)
_HOST_CACHE: dict = {}
# 本轮「每个唯一地址」的最终结论：url -> 失败原因；只用于日志诊断与口径核对。
# 以前用 Counter 直接累加，一次失败可能在多个分支被加多次，而且日志只打 top12，
# 于是「失败原因合计」永远对不上「失败地址数」，看不出账是怎么差的。
PROBE_OUTCOME: dict = {}
PROBE_OK: set = set()
# 本轮内 host 连续失败计数，用于快速跳过整台死主机
_HOST_FAILS: dict = {}


def _probe_session(session):
    """熔断后统一走直连；本来就是直连会话时原样返回"""
    if _FORCE_DIRECT:
        return HttpClient.get_direct_session()
    return session


def _is_proxy_session(session) -> bool:
    """当前会话是否经代理（直连会话不参与熔断统计，否则会自己触发自己）"""
    try:
        return session is not HttpClient.get_direct_session()
    except Exception:
        return False


def _note_proxy_status(status: int, session) -> None:
    """统计代理链路健康度：503/429 占比过高就整轮切直连"""
    global _PROXY_PROBES, _PROXY_BAD, _FORCE_DIRECT
    if _FORCE_DIRECT or not _is_proxy_session(session):
        return
    _PROXY_PROBES += 1
    if status not in PROXY_BAD_STATUS:
        return
    _PROXY_BAD += 1
    if _PROXY_PROBES >= PROXY_TRIP_MIN and _PROXY_BAD / _PROXY_PROBES >= PROXY_TRIP_RATIO:
        _FORCE_DIRECT = True
        _HOST_FAILS.clear()
        logger.warning(f"🔌 代理链路异常：{_PROXY_BAD}/{_PROXY_PROBES} 条探测返回 {status}，"
                       f"本轮自动切直连；主机失败表已清空，避免好源被连坐判死")


async def _range_probe(session, url: str, probe_bytes: int):
    """一次 Range GET，返回 (status, content_type, data)；网络异常时 status=0"""
    try:
        async with session.get(url, timeout=HTTP_TIMEOUT,
                               headers={**HEADERS, "Range": f"bytes=0-{probe_bytes-1}"},
                               allow_redirects=True) as resp:
            ctype = (resp.headers.get("content-type", "") or "").lower()
            data = await resp.content.read(probe_bytes) if resp.status in (200, 206) else b""
            return resp.status, ctype, data
    except Exception as e:
        return 0, "exc_" + type(e).__name__, b""


def _mark_fail(url: str, reason: str) -> None:
    """记一个地址的失败原因（setdefault：保留最先命中的、最具体的那条）

    已经判通过的地址不再记失败：同一地址在重试/多段回退里可能先失败后成功，
    两边都记会让「通过 + 失败」比唯一地址数多出来（上一轮就多记了 173 条，口径核对为负）。
    """
    if url and url not in PROBE_OK:
        PROBE_OUTCOME.setdefault(url, reason)


def _mark_ok(url: str, tier: str = "live") -> None:
    if url:
        PROBE_OUTCOME.pop(url, None)
        PROBE_OK.add(url)
        provenance.mark(url, tier)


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
    """里程碑式进度：只在跨过 step% 档位、或距上次输出超过 heartbeat 秒时写一行。

    早先是每 20 秒一行，一轮 40 分钟就是 120 行，日志里全是进度条，
    真正有用的阶段结论（通过多少、闸门淘汰多少）反而被冲走了。
    现在一轮 17672 个地址大约只留 11 行。
    """

    def __init__(self, total: int, label: str = "测速", step: int = 10, heartbeat: float = 300.0):
        self.total = max(int(total), 1)
        self.done = 0
        self.label = label
        self.step = max(int(step), 1)
        self.heartbeat = heartbeat
        self.start = time.time()
        self._last = time.time()
        self._bucket = -1
        self._finished = False

    def update(self, n: int = 1):
        self.done += n
        now = time.time()
        final = self.done >= self.total
        bucket = (self.done * 100 // self.total) // self.step
        if not final:
            if bucket <= self._bucket and now - self._last < self.heartbeat:
                return
        self._bucket = max(self._bucket, bucket)
        self._last = now
        self._finished = final
        self._emit(now, final=final)

    def _emit(self, now: float, final: bool = False):
        elapsed = now - self.start
        pct = self.done * 100 // self.total
        rate = self.done / elapsed if elapsed > 0 else 0
        eta = (self.total - self.done) / rate if rate > 0 else 0
        filled = int(16 * self.done / self.total)
        bar = "█" * filled + "░" * (16 - filled)
        tag = "✅" if final else "⏳"
        tail = f"总耗时 {_fmt_dur(elapsed)}" if final else f"剩约 {_fmt_dur(eta)}"
        # 控制在一行之内（约 60 字符），避免在窄终端/手机上看日志时被折成两行
        logger.info(f"{tag} {self.label} {pct:3d}% |{bar}| {self.done}/{self.total} · "
                    f"{rate:.1f}/s · {tail}")

    def close(self):
        if not self._finished:
            self._emit(time.time(), final=True)


async def _head_verify(session: aiohttp.ClientSession, url: str, timeout: int = 5) -> bool:
    """最终轻量校验（只 HEAD，不下载）"""
    session = _probe_session(session)
    try:
        async with session.head(url, timeout=timeout, allow_redirects=True, headers=HEADERS) as resp:
            return resp.status == 200
    except Exception:
        return False


async def _head_verify_maybe(session: aiohttp.ClientSession, url: str, timeout: int = 5) -> bool:
    """轻量存活校验：Range GET 2KB。

    HEAD 在国内直播服务器上极不可靠（403/404/400/直接断连），拿它判活会把好源误杀。
    """
    session = _probe_session(session)
    try:
        async with session.get(url, timeout=timeout, allow_redirects=True,
                               headers={**HEADERS, "Range": "bytes=0-2047"}) as resp:
            if resp.status not in (200, 206):
                return False
            chunk = await resp.content.read(2048)
            if not chunk:
                return False
            head = chunk.lstrip()[:16].lower()
            return not (head.startswith(b'<') or head.startswith(b'<!doctype'))
    except Exception:
        return False


async def _verify_hls_segment(session: aiohttp.ClientSession, url: str, playlist: bytes, root_url: str = "",
                              depth: int = 0):
    """
    「能流畅播」判定（不依赖本地，云端就能判）：
      1. 播放列表得是活的直播窗口（有分片、TARGETDURATION 合理），网页/空壳直接毙；
      2. 主播放列表最多下钻 2 层；
      3. 从直播沿往回最多试 3 段分片，**任意一段**拉得到、够大、够快就算过。
         以前只试最后一段：直播窗口刚滚过、或最后一段带过期 token，整台就被判死，
         实测这批误杀占了失败原因的第一名（2453 条），其中 45% 在本机是能播的。
    返回 (ok, kbps, seg_bytes, seg_seconds)
    """
    # 埋点一律用「频道原始地址」：子播放列表/分片的地址不能算进唯一地址口径里，
    # 否则「通过 + 失败」会比唯一地址数还多（上一轮口径核对出现 -173 就是这个原因）
    mark_url = root_url or url
    session = _probe_session(session)
    try:
        text = playlist.decode('utf-8', 'replace')
        head_low = text.lstrip()[:200].lower()
        if head_low.startswith('<!doctype') or '<html' in head_low:
            _mark_fail(mark_url, "seg_html_playlist")
            return False, 0.0, 0, 0.0

        seg_lines = [ln for ln in text.splitlines() if ln.startswith('#EXTINF')]  # noqa: F841
        refs = [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.strip().startswith('#')]
        if not refs:
            _mark_fail(mark_url, "seg_no_ref")
            return False, 0.0, 0, 0.0
        m = re.search(r'#EXT-X-TARGETDURATION:\s*(\d+)', text)
        if m:
            td = int(m.group(1))
            if td <= 0 or td > 30:
                _mark_fail(mark_url, "seg_bad_td")
                return False, 0.0, 0, 0.0

        # 单分片的 m3u8 也可能是能播的（部分县的轮播台），只要求至少有 1 段
        candidates = refs[-3:][::-1]  # 直播沿优先，再往前补试
        best_kbps, best_bytes, best_secs = 0.0, 0, 0.0
        child = None
        for ref in candidates:
            target = ref if ref.startswith('http') else urljoin(url, ref)
            try:
                start = time.time()
                async with session.get(target, timeout=HEAD_TIMEOUT, headers=HEADERS) as resp:
                    if resp.status not in (200, 206):
                        continue
                    chunk = await resp.content.read(SEGMENT_READ_BYTES)
                elapsed = max(time.time() - start, 0.001)
            except Exception:
                continue
            if not chunk:
                continue
            body = chunk.lstrip()
            if body[:7] == b'#EXTM3U':  # 这一层其实是子播放列表
                child = (target, chunk)
                break
            if _looks_textual(chunk):
                continue
            if len(chunk) < MIN_SEGMENT_BYTES:
                best_bytes = max(best_bytes, len(chunk))
                continue
            kbps = len(chunk) / elapsed / 1024
            if kbps > best_kbps:
                best_kbps, best_bytes, best_secs = kbps, len(chunk), elapsed
            if kbps >= MIN_SEGMENT_KBPS:
                return True, kbps, len(chunk), elapsed

        if child is not None:
            if depth >= 2:
                _mark_fail(mark_url, "seg_depth")
                return False, 0.0, 0, 0.0
            return await _verify_hls_segment(session, child[0], child[1], depth + 1, mark_url)

        if best_kbps > 0:
            _mark_fail(mark_url, "seg_slow")
            return False, best_kbps, best_bytes, best_secs
        if best_bytes > 0:
            _mark_fail(mark_url, "seg_small")
            return False, 0.0, best_bytes, 0.0
        _mark_fail(mark_url, "seg_no_data")
        return False, 0.0, 0, 0.0
    except Exception as e:
        _mark_fail(mark_url, "seg_exc_" + type(e).__name__)
        return False, 0.0, 0, 0.0


async def probe_channel_advanced(session: aiohttp.ClientSession, channel: dict, db):
    """
    返回: (channel, latency, is_valid, speed, is_slow)
    """
    url = channel["url"]
    host = _get_host(url)

    # 本轮内该主机已连续失败多次：直接判死，不再浪费超时时间
    if host and _HOST_FAILS.get(host, 0) >= HOST_DEAD_THRESHOLD:
        channel["_dead_host"] = True
        _mark_fail(url, "skip_dead_host")
        return channel, 0, False, 0, False

    # 冻结源：若已到期则解冻进入测速
    if await db.is_frozen(url):
        logger.debug(f"⛔ 冻结中跳过: {url[:80]}")
        channel["_frozen_skip"] = True
        _mark_fail(url, "skip_frozen")
        return channel, 0, False, 0, False

    # 速度缓存
    key = channel_key(channel["name"], url)
    cached = await db.get_speed_result(key, max_age_hours=CACHE_SPEED_HOURS)
    if cached and cached.get("latency", 9999) < SLOW_SPEED_THRESHOLD:
        # 缓存命中也要摸一下：几小时前通过不代表现在还在，直接放行就是"点开黑屏"。
        # 更要紧的是「新鲜度」：以前 72 小时内的缓存只要轻验回 200 就算通过，
        # 一轮 2673 个源里 2669 个是这么进来的。现在只有 FRESH_CACHE_HOURS 以内的
        # 才算 fresh（可直接用），更老的必须真拉一次流，拿到 live 证据。
        age_h = float(cached.get("age_hours") or 9999)
        if age_h <= FRESH_CACHE_HOURS and await _head_verify_maybe(session, url, timeout=4):
            channel["latency"] = cached["latency"]
            channel["video_codec"] = cached.get("video_codec", "")
            channel["_speed_cache_hit"] = True
            channel["_cache_age_h"] = age_h
            _mark_ok(url, "fresh")
            return channel, cached["latency"], True, 0, False
        logger.debug(f"🧟 速度缓存{'过期' if age_h > FRESH_CACHE_HOURS else '已失效'}"
                     f"（{age_h:.1f}h），改为实测: {url[:80]}")

    # 说明：以前这里命中 Host 缓存就整条放行（同一 CDN 一个地址通，整机死台都变"有效"），
    # 现在每条地址都必须真的拉到数据/分片才算通过。

    try:
        # 不做 HEAD 预检：不少国内直播服务器对 HEAD 返 403/404/400（有的直接断连），
        # GET 却完全正常。实测同一批源「HEAD 通过 0.3% / 直接拉分片通过 74%」，
        # 用 HEAD 当门槛会把能播的源成批误杀。这里一次 Range GET 同时拿状态、类型和数据。
        start_download = time.time()
        # 探测只判「这地址活着、吐的是流」：读 64KB 足够，不必拉满 256KB。
        # 拉满会把 20~40KB/s 的慢源拖成超时误杀，而质量本来就该由后面的闸门判。
        probe_bytes = min(DOWNLOAD_CHUNK_SIZE, 65536)
        status, content_type, data = await _range_probe(_probe_session(session), url, probe_bytes)
        if status in PROXY_BAD_STATUS and _is_proxy_session(session):
            # 代理返 503 不代表源死了：立刻用直连补测一次，能过就按直连算
            global _DIRECT_RESCUED
            _note_proxy_status(status, session)
            if not _FORCE_DIRECT:
                s2, c2, d2 = await _range_probe(HttpClient.get_direct_session(), url, probe_bytes)
                if s2 in (200, 206) and d2:
                    status, content_type, data = s2, c2, d2
                    channel["_direct_rescue"] = True
                    _DIRECT_RESCUED += 1
        if status not in (200, 206):
            _mark_fail(url, f"http_{status}" if status else "exc_probe")
            # 链路层的 503/429 是限流，不该算源站死，否则整台主机被连坐
            await _record_failure(db, url, key, host, count_host=status not in PROXY_BAD_STATUS)
            return channel, 0, False, 0, False
        head_latency = int((time.time() - start_download) * 1000)
        if not data:
            _mark_fail(url, "empty_body")
            await _record_failure(db, url, key, host)
            return channel, head_latency, False, 0, False

        data_lower = data.lower()
        for pattern in INVALID_CONTENT_PATTERNS:
            # 模式里 "<!DOCTYPE" 是大写，而 data 已小写化：必须统一小写再匹配
            if re.search(pattern.lower().encode(), data_lower):
                _mark_fail(url, "invalid_content")
                await _record_failure(db, url, key, host)
                return channel, head_latency, False, 0, False

        # content-type 只做参考：很多地方台把 m3u8 标成 text/html / application/json，
        # 以前先按头拒会把能播的源整批误杀（实测 1151 条死在 text/html 上）。
        # 真正靠内容判断：m3u8 看 #EXTM3U，裸流看 TS/FLV/MP4 签名，HTML 错误页由上面的模式拦。
        ctype_ok = (not content_type) or any(t in content_type for t in VALID_CONTENT_TYPES)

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
            # 细分原因只留在代码里做诊断，对外统一记「不是流」，
            # 否则日志里会出现 not_stream_b'<!DOC' 这种没法读的键
            _mark_fail(url, "not_stream" if ctype_ok else "ctype_" + content_type.split(";")[0][:20])
            await _record_failure(db, url, key, host)
            return channel, head_latency, False, 0, False
        download_time = time.time() - start_download
        speed = len(data) / max(download_time, 0.001) / 1024
        segment_ms = 0
        # m3u8 还要下钻到分片：拿得到、够大、够快才算真能流畅播
        if is_playlist:
            ok, seg_kbps, seg_bytes, seg_secs = await _verify_hls_segment(session, url, data)
            if not ok:
                logger.debug(f"🕳️ 分片不可用或太慢: {url[:80]} ({seg_bytes}B, {seg_kbps:.0f}KB/s)")
                _mark_fail(url, "hls_segment")
                await _record_failure(db, url, key, host)
                return channel, head_latency, False, 0, False
            speed = seg_kbps
            segment_ms = int(seg_secs * 1000)
            channel["segment_kbps"] = round(seg_kbps, 1)
        final_latency = head_latency + segment_ms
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
        _mark_ok(url)
        return channel, final_latency, True, speed, is_slow

    except Exception as e:
        _mark_fail(url, "exc_" + type(e).__name__)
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
            # 只有"没真下载过"的（速度缓存 / 主机缓存）才补一次轻量校验；
            # 已经拉过分片的源不再 HEAD——很多服务器对 HEAD 返 405，会把好源误删
            if not (ch.get("_host_cache_hit") or ch.get("_speed_cache_hit")):
                return ch
            return ch if await _head_verify_maybe(session, ch["url"], timeout=5) else None

    results = await asyncio.gather(*[check(ch) for ch in channels])
    kept = [r for r in results if r is not None]
    removed = len(channels) - len(kept)
    if removed > 0:
        logger.info(f"🔎 最终校验剔除 {removed} 个 Host 缓存假阳性频道")
    return kept


async def test_channels_concurrent(channels_dict: dict, revive_names: dict = None,
                                   revived_urls: list = None, report: bool = True) -> list:
    db = await get_db_cache()
    channels = list(channels_dict.values())
    valid = []
    semaphore = asyncio.Semaphore(config.max_workers)

    # --- 冻结源统计：一次查集合，避免 1.7 万次串行 is_frozen 查询 ---
    frozen_in_batch = 0
    normal_channels = []
    frozen_urls = await db.get_frozen_set()
    for ch in channels:
        url = ch.get("url")
        if not url or not isinstance(url, str):
            continue
        if url in frozen_urls:
            frozen_in_batch += 1
        else:
            normal_channels.append(ch)

    # --- 到期解冻：把 reset_toxic_frozen 刚放回的地址加入测速队列 ---
    # 这些地址必须带「真实台名」才值得测：名字只有 retest 的话，测通了也补不出台。
    # 台名从上一轮 tv.m3u / 历史种子里按 URL 反查。
    if revived_urls is not None:
        retest_urls = list(revived_urls)
    else:
        retest_urls = await db.get_sources_to_retest(limit=int(config.get("revive_quota_per_round", 600)))
    unnamed_skip = 0
    if retest_urls:
        names = revive_names or {}
        existing_urls = {ch.get("url") for ch in normal_channels}
        for u in retest_urls:
            if not u or u in existing_urls:
                continue
            name = names.get(u)
            if not name:
                unnamed_skip += 1
                continue
            normal_channels.append({"name": name, "url": u, "source_key": u, "_revived": True})
            existing_urls.add(u)
        if unnamed_skip:
            logger.info(f"❔ 复活地址里 {unnamed_skip} 条查不到台名，跳过（测通了也补不出台）")

    frozen_total = await db.get_frozen_count()
    unique_to_test = len({ch.get("url") for ch in normal_channels if ch.get("url")})
    if frozen_in_batch or retest_urls or frozen_total:
        logger.info(f"❄️ 冷却跳过 {frozen_in_batch} 条（连续失败≥2 且在冷却期）；到期复测 {len(retest_urls)} 条；"
                    f"冻结表共 {frozen_total} 条；本轮实际待测 {unique_to_test} 条")
        if report:
            # 只让主测速写报表：自治模式/IPv6 那几轮小测速会把 counters 覆盖成 0，
            # 体检页上就变成「冷却跳过 0 条」，看起来像冷却没生效
            REPORT.update(frozen_skipped=frozen_in_batch, revived=len(retest_urls),
                          frozen_total=frozen_total, probe_pool=unique_to_test)

    if not normal_channels:
        logger.warning("⚠️ 无可用源测速")
        return []

    # --- 同一 URL 只测一次：订阅源里同一地址常被不同台名重复收录 ---
    by_url: dict = {}
    for ch in normal_channels:
        by_url.setdefault(ch["url"], []).append(ch)
    dup_saved = len(normal_channels) - len(by_url)
    _HOST_FAILS.clear()
    PROBE_OUTCOME.clear()
    PROBE_OK.clear()
    provenance.reset()   # 每轮重新记证据等级：上一轮的结论不能当本轮的

    async with HttpClient.probe_session() as session:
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

    # 失败原因按「唯一地址」记账：一次探测只留一条最具体的原因，合计必然等于失败地址数。
    # 以前用 Counter 累加且只打 top12，日志里原因合计 5765 对不上失败 10238，查不出账差。
    by_reason = Counter(PROBE_OUTCOME.values())
    if by_reason:
        logger.info("🧪 探测失败原因（按唯一地址，全量）: "
                    + ", ".join(f"{k}={v}" for k, v in by_reason.most_common()))
    accounted = len((set(PROBE_OK) | set(PROBE_OUTCOME)) & set(by_url))
    unaccounted = len(by_url) - accounted
    logger.info(f"🧾 口径核对: 唯一地址 {len(by_url)} = 通过 {len(PROBE_OK)} + 失败 {len(PROBE_OUTCOME)}"
                f" + 未归类 {unaccounted}")
    if unaccounted:
        logger.warning(f"⚠️ 口径核对不平: {unaccounted} 个地址既没记成功也没记失败"
                       f"（合计原因 {sum(by_reason.values())} 条）")
    logger.info(f"📊 测速完成，有效频道: {len(verified)}/{len(normal_channels)}"
                f"（唯一地址 {len(by_url)}，冻结跳过 {frozen_in_batch}，解冻重测 {len(retest_urls)}）")
    logger.info(f"🎖️ {provenance.describe()}")
    if _DIRECT_RESCUED or _FORCE_DIRECT:
        logger.info(f"🔌 代理链路：直连补测救回 {_DIRECT_RESCUED} 条，"
                    f"熔断状态 {'已切直连' if _FORCE_DIRECT else '正常'}")
    # 落盘：以后核对「这轮到底测了多少、为什么失败」不用再翻 Actions 日志
    if report:
        REPORT.stage("测速", unique_urls=len(by_url), ok=len(PROBE_OK), fail=len(PROBE_OUTCOME),
                     unaccounted=unaccounted, frozen_skipped=frozen_in_batch,
                     retest=len(retest_urls), channels_in=len(normal_channels),
                     channels_out=len(verified), proxy_rescued=_DIRECT_RESCUED,
                     force_direct=_FORCE_DIRECT)
        REPORT.section("probe_reasons", dict(by_reason))
        REPORT.section("provenance", provenance.stats())
    return verified

# ===== 流畅度闸门 =====
# 测速那一步只判“能拉到”，这一步真播：连着拉 3 个分片，量首字节、吞吐、连续性。
# 首字节慢 = 点开要转圈；吞吐低 = 播几秒就卡。两个都过才允许进输出。
GATE_ENABLE = bool(config.get("gate_enable", True))
GATE_SEGMENTS = int(config.get("gate_segments", 3))
GATE_MIN_KBPS = float(config.get("gate_min_kbps", 200))
GATE_MAX_TTFB_MS = int(config.get("gate_max_ttfb_ms", 3000))
GATE_TOP_PER_CHANNEL = int(config.get("gate_top_per_channel", 3))
# 重点台（央视/卫视）多播几个候选：真实高码率的地址往往延迟不占优，只试前 3 个会白白错过
GATE_PRIORITY_TOP = int(config.get("gate_priority_top", 8))
# 央视/卫视这类重点频道：前几个候选播不动时，继续往后试几个（只在前面全失败时才花钱）
GATE_PRIORITY_EXTRA = int(config.get("gate_priority_extra", 6))
# 重点台全部候选都没过闸门时，保留排名最靠前的一条（标"备用"），保证台名不消失
GATE_PRIORITY_FALLBACK = bool(config.get("gate_priority_fallback", True))
# 只认真正的重点台：以前带「电视」会把大量地方台算进来，闸门补测与兜底都多花钱
PRIORITY_CHANNEL_RE = re.compile(r'cctv|央视|cgtn|cetv|卫视', re.IGNORECASE)
GATE_READ_LIMIT = int(config.get("gate_read_bytes", 1572864))   # 单段最多读多少，够量吞吐就停
# 卫视频道单独一套吞吐下限：卫视基本都是 1080p，按地方台的低阈值放过去，
# 表现就是「能出画面、隔几秒缓冲一次」。央视已经实测流畅，不跟着抬阈值。
GATE_SAT_MIN_KBPS = float(config.get("gate_satellite_min_kbps", 260))
# 地方频道全候选都没过闸门时是否保留最优一条（排在最后，标 slow），
# 避免云端探不到运营商城域网就把台整台砍掉
GATE_LOCAL_FALLBACK = bool(config.get("gate_local_fallback", True))


def _min_kbps_for(name: str) -> float:
    """这台用哪档吞吐下限：卫视单独一档，其余用全局档。"""
    return GATE_SAT_MIN_KBPS if "卫视" in (name or "") else GATE_MIN_KBPS


def _pick_variant(text: str, base_url: str) -> str:
    """主播放列表里挑码率最高的那个变体"""
    lines = [ln.strip() for ln in text.splitlines()]
    best_url, best_bw = None, -1
    for i, ln in enumerate(lines):
        if not ln.upper().startswith("#EXT-X-STREAM-INF"):
            continue
        m = re.search(r'BANDWIDTH=(\d+)', ln, re.I)
        bw = int(m.group(1)) if m else 0
        for j in range(i + 1, min(i + 4, len(lines))):
            nxt = lines[j]
            if not nxt or nxt.startswith('#'):
                continue
            if bw > best_bw:
                best_bw, best_url = bw, (nxt if nxt.startswith('http') else urljoin(base_url, nxt))
            break
    return best_url


async def _probe_playback(session: aiohttp.ClientSession, url: str) -> dict:
    """真的播一遍：拉连续几个分片，返回首字节/吞吐；不可播返回 None"""
    try:
        t0 = time.time()
        async with session.get(url, timeout=HEAD_TIMEOUT + 3, headers=HEADERS) as resp:
            if resp.status not in (200, 206):
                return None
            raw = await resp.content.read(200 * 1024)
        _playlist_ttfb = time.time() - t0   # 仅诊断用：闸门要看的是「分片首字节」
        if not raw:
            return None
        text = raw.decode('utf-8', 'replace')
        low = text.lstrip()[:200].lower()
        if low.startswith('<!doctype') or '<html' in low:
            return None

        base = url
        if text.lstrip().startswith('#EXTM3U'):
            if '#EXT-X-STREAM-INF' in text:
                variant = _pick_variant(text, url)
                if not variant:
                    return None
                base = variant
                async with session.get(base, timeout=HEAD_TIMEOUT + 3, headers=HEADERS) as resp:
                    if resp.status not in (200, 206):
                        return None
                    raw = await resp.content.read(200 * 1024)
                text = raw.decode('utf-8', 'replace')
            refs = [ln.strip() for ln in text.splitlines()
                    if ln.strip() and not ln.strip().startswith('#')]
            if not refs:
                return None
            segs = [r if r.startswith('http') else urljoin(base, r) for r in refs][-GATE_SEGMENTS:]
        else:
            segs = [url]

        total, elapsed, first_ttfb = 0, 0.0, None
        for seg in segs:
            ts = time.time()
            got = 0
            async with session.get(seg, timeout=HTTP_TIMEOUT + 8, headers=HEADERS) as resp:
                if resp.status not in (200, 206):
                    return None
                async for chunk in resp.content.iter_chunked(16384):
                    if not chunk:
                        break
                    if _looks_textual(chunk[:512]):
                        return None          # 分片位置上还是播放列表/网页
                    if first_ttfb is None:
                        first_ttfb = time.time() - ts
                    got += len(chunk)
                    total += len(chunk)
                    if got >= GATE_READ_LIMIT:
                        break
            elapsed += time.time() - ts
        if not total or first_ttfb is None:
            return None

        kbps = total / 1024 / max(elapsed, 0.001)
        ttfb_ms = int(first_ttfb * 1000)
        return {
            "kbps": round(kbps),
            "ttfb_ms": ttfb_ms,
            "bytes": total,
            "segments": len(segs),
            "ok": kbps >= GATE_MIN_KBPS and ttfb_ms <= GATE_MAX_TTFB_MS,
        }
    except Exception as e:
        logger.debug(f"播放探测异常 {url[:70]}: {e}")
        return None


async def apply_playback_gate(channels: list) -> list:
    """每个频道先挑最靠前的几个候选真播一遍；央视/卫视播不动时继续往后试，
    既保证画质门槛，又尽量不让重点频道因为“前两个候选恰好是坏的”而整台消失"""
    if not GATE_ENABLE or not channels:
        return channels

    groups = {}
    for ch in channels:
        groups.setdefault(ch.get("name", ""), []).append(ch)

    def _rank(items):
        # 吞吐优先、延迟次之：latency 只是“响应快”，不代表播得动；
        # 以前按 latency 排前 N 个，容易整批都是“点开快、播两秒就卡”的地址。
        def key(c):
            kbps = float(c.get("segment_kbps") or 0)
            return (0 if kbps > 0 else 1, -kbps, c.get("latency", 9999))
        return sorted(items, key=key)

    picked = []
    remaining = {}
    for name, items in groups.items():
        ordered = _rank(items)
        priority = bool(PRIORITY_CHANNEL_RE.search(name or ""))
        take = GATE_PRIORITY_TOP if priority else GATE_TOP_PER_CHANNEL
        picked.extend(ordered[:take])
        if priority:
            remaining[name] = ordered[take:]

    sem = asyncio.Semaphore(int(getattr(config, "max_workers", 20)))

    async def run(ch, sess):
        async with sem:
            r = await _probe_playback(sess, ch["url"])
        if r:
            # 闸门阈值按台别取：卫视要求更高吞吐，地方台沿用全局档
            r = dict(r)
            r["ok"] = (r["kbps"] >= _min_kbps_for(ch.get("name"))
                       and r["ttfb_ms"] <= GATE_MAX_TTFB_MS)
        if r and r["ok"]:
            ch["kbps"] = r["kbps"]
            ch["ttfb_ms"] = r["ttfb_ms"]
            ch["smooth"] = True
            return ch
        logger.debug(f"🎬 流畅度不过: {ch.get('name')} {ch['url'][:70]} {r}")
        return None

    async with HttpClient.probe_session() as session:
        results = await asyncio.gather(*[run(ch, session) for ch in picked], return_exceptions=True)
        passed = [r for r in results if isinstance(r, dict)]

        # 第二轮：重点频道前面全没过的，往后多试几个候选
        winners = {c.get("name") for c in passed}
        retry = []
        for name, items in remaining.items():
            if name in winners or not items:
                continue
            retry.extend(items[:GATE_PRIORITY_EXTRA])
        if retry:
            # 口径要说清：这里试的是「候选地址」，救回的是「频道」，两者数量级本来就不一样，
            # 以前直接用候选差算频道数，才会出现「续测 66 个、救回 328 个」这种不可能的数字
            logger.info(f"🎬 重点频道续测: 前序候选全未通过，继续试 {len(retry)} 个候选地址"
                        f"（涵盖 {len({c.get('name') for c in retry})} 个频道）")
            extra = await asyncio.gather(*[run(ch, session) for ch in retry], return_exceptions=True)
            got = [r for r in extra if isinstance(r, dict)]
            # 同一频道只留一个（顺序靠前的优先）
            seen = set(winners)
            for ch in got:
                nm = ch.get("name")
                if nm in seen:
                    continue
                seen.add(nm)
                passed.append(ch)
            rescued_names = {c.get("name") for c in passed} - winners
            logger.info(f"🎬 重点频道续测结果: 救回 {len(rescued_names)} 个频道"
                        f"（候选通过 {len(got)}/{len(retry)}）")

    # 第三轮：重点台兜底。央视/卫视的源大量是省级运营商内网/tsfile，云端 runner 拉不动，
    # 但不代表用户家里拉不动。全部候选都没过闸门时保留一条（标备用），别让整台从列表里消失。
    if GATE_PRIORITY_FALLBACK:
        winners = {c.get("name") for c in passed}
        rescued = 0
        for name, items in groups.items():
            if name in winners or not PRIORITY_CHANNEL_RE.search(name or ""):
                continue
            ordered = _rank(items)
            if not ordered:
                continue
            ch = ordered[0]
            ch["fallback"] = True
            ch["smooth"] = False
            passed.append(ch)
            rescued += 1
        if rescued:
            logger.info(f"🎬 重点台兜底: {rescued} 个央视/卫视无源过闸门，保留排名第一的地址作备用")

    # 地方频道兜底：云端探不到运营商城域网，不等于用户家里拉不动。
    # 整台一条都没过闸门时保留一条（优先历史吞吐最高的），标 slow，
    # 既不丢台（台数骤减用户明确不接受），也不让它冒充流畅源。
    if GATE_LOCAL_FALLBACK:
        winners = {c.get("name") for c in passed}
        local_rescued = 0
        for name, items in groups.items():
            if name in winners or PRIORITY_CHANNEL_RE.search(name or ""):
                continue
            ordered = [c for c in _rank(items) if (c.get("kbps") or c.get("segment_kbps"))]
            if not ordered:
                ordered = _rank(items)
            if not ordered:
                continue
            ch = ordered[0]
            ch["fallback"] = True
            ch["smooth"] = False
            ch["slow"] = True
            passed.append(ch)
            local_rescued += 1
        if local_rescued:
            logger.info(f"🎬 地方频道兜底: {local_rescued} 个台无源过闸门，各保留一条（标 slow，排最后）")

    # 同台有多条时按实测吞吐降序：第一条决定用户点开后会不会立刻转圈
    passed.sort(key=lambda c: (1 if c.get("fallback") else 0, -(c.get("kbps") or 0)))

    smooth_n = sum(1 for c in passed if not c.get("fallback"))
    probed_candidates = len(picked) + len(retry)
    smooth_names = {c.get("name") for c in passed if not c.get("fallback")}
    all_names = set(groups.keys())
    # 分母分开写：候选通过率 ≠ 频道覆盖率。以前只报一个 965/2036，会被误读成「频道只过了 47%」
    logger.info(f"🎬 流畅度闸门: 候选 {smooth_n}/{probed_candidates} 通过"
                f"（卫视≥{GATE_SAT_MIN_KBPS:.0f}KB/s、其他≥{GATE_MIN_KBPS:.0f}KB/s，首字节≤{GATE_MAX_TTFB_MS}ms，连拉{GATE_SEGMENTS}段）"
                f"，备用兜底 {len(passed) - smooth_n} 个")
    logger.info(f"🎬 频道覆盖: {len(smooth_names)}/{len(all_names)} 个频道至少有一条源过闸门")
    kbps = sorted((c.get("kbps") or 0) for c in passed if not c.get("fallback"))
    if kbps:
        logger.info(f"🎬 吞吐中位数 {kbps[len(kbps)//2]}KB/s，最低 {kbps[0]}KB/s")
    REPORT.stage("流畅度闸门", candidates_probed=probed_candidates, candidates_passed=smooth_n,
                 fallback=len(passed) - smooth_n, channels_total=len(all_names),
                 channels_covered=len(smooth_names),
                 median_kbps=(kbps[len(kbps) // 2] if kbps else 0))
    return passed


