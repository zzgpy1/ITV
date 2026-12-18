# src/proxy_utils.py
import asyncio
import aiohttp
from urllib.parse import urlparse
from src.config_loader import config
from src.logger import logger

GITHUB_RAW_PROXIES = config.github_raw_proxies
GITHUB_PROXY_TIMEOUT = config.github_proxy_timeout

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
        try:
            async with session.get(url, timeout=config.timeout, headers={"User-Agent": "Mozilla/5.0"}) as resp:
                if resp.status == 200:
                    return await resp.text(), None
                return None, None
        except Exception as e:
            logger.debug(f"直连 {url} 失败: {e}")
            return None, None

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
