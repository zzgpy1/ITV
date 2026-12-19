# src/proxy_utils.py
import asyncio
import aiohttp
from urllib.parse import urlparse
from src.config_loader import config
from src.logger import logger

GITHUB_RAW_PROXIES = config.github_raw_proxies
GITHUB_PROXY_TIMEOUT = config.github_proxy_timeout

# 拉源（整份 txt/m3u，几百 KB）和探活（单个 TS 分片）不是一回事：
# 用 timeout（探活 4~6s）去下整份源，会在网络稍慢时被误判成"拉取失败"，
# 直接丢掉整个源的所有频道。这里单独给源下载一个更宽的超时。
SOURCE_FETCH_TIMEOUT = max(15, int(getattr(config, "fetch_timeout", 20) or 20))
# 单次尝试的超时要短于外层单源超时，否则第一跳卡死就把回退的机会吃光了
SOURCE_TRY_TIMEOUT = 8
# 直连回退用的独立 session（不能靠 proxy=None，aiohttp 会回落到会话级代理）
_direct_session = None

def get_direct_session() -> aiohttp.ClientSession:
    global _direct_session
    if _direct_session is None or _direct_session.closed:
        _direct_session = aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=SOURCE_TRY_TIMEOUT + 4))
    return _direct_session

async def _try_get(session: aiohttp.ClientSession, url: str, timeout: int):
    try:
        async with session.get(url, timeout=timeout, headers={"User-Agent": "Mozilla/5.0"}) as resp:
            if resp.status == 200:
                return await resp.text()
            logger.debug(f"GET {url} 非 200: {resp.status}")
    except Exception as e:
        logger.debug(f"GET {url} 异常: {e}")
    return None

# 这两家要「前缀 + 路径」，其余 gh 加速站基本都吃「前缀 + 完整 URL」
PATH_FORM_PROXIES = ("https://ghproxy.net/", "https://gh.api.99988866.xyz/")

def should_proxy(url: str) -> bool:
    if not config.enable_github_proxy:
        return False
    return "raw.githubusercontent.com" in url

def build_proxy_url(original_url: str, proxy_prefix: str) -> str:
    if proxy_prefix.startswith(PATH_FORM_PROXIES):
        return f"{proxy_prefix}{urlparse(original_url).path}"
    return f"{proxy_prefix}{original_url}"

async def fetch_with_proxy_fallback(session: aiohttp.ClientSession, url: str):
    if not should_proxy(url):
        # 第一跳走会话默认链路（本机配了 IPTV_PROXY 就是走代理）
        content = await _try_get(session, url, SOURCE_TRY_TIMEOUT)
        if content is not None:
            return content, None
        # 第二跳改直连：代理对大文件偶发卡住/被限速，直连往往几秒就下来了
        logger.info(f"🔁 代理链路失败，改直连重试: {url}")
        content = await _try_get(get_direct_session(), url, SOURCE_TRY_TIMEOUT)
        if content is not None:
            logger.info(f"✅ 直连拿到源: {url}")
        return content, None

    for proxy_prefix in GITHUB_RAW_PROXIES:
        proxy_url = build_proxy_url(url, proxy_prefix)
        try:
            async with session.get(proxy_url, timeout=GITHUB_PROXY_TIMEOUT, headers={"User-Agent": "Mozilla/5.0"}) as resp:
                if resp.status == 200:
                    logger.info(f"✅ 代理拉取成功: {proxy_prefix[:40]}...")
                    return await resp.text(), proxy_prefix
        except asyncio.TimeoutError:
            logger.warning(f"⏱️ 代理 {proxy_prefix} 超时")
        except Exception:
            pass
        await asyncio.sleep(0.2)
    return None, None
