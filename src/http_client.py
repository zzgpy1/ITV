import os
import aiohttp
from contextlib import asynccontextmanager
from typing import AsyncGenerator
from src.config_loader import config

class HttpClient:
    _session: aiohttp.ClientSession = None

    @classmethod
    def get_session(cls) -> aiohttp.ClientSession:
        if cls._session is None or cls._session.closed:
            # 连接池上限要跟并发数匹配：limit_per_host 太小会让同一 CDN 上的频道串行排队
            workers = int(getattr(config, "max_workers", 20))
            connector = aiohttp.TCPConnector(limit=max(100, workers * 3),
                                             limit_per_host=max(20, workers),
                                             ttl_dns_cache=300)
            timeout = aiohttp.ClientTimeout(total=config.http_timeout + 5)
            # 采集与测速统一走这里：设了 IPTV_PROXY / HTTPS_PROXY 就整个会话走代理，
            # 让 GitHub 的海外 runner 也能用国内出口去测源（测出来才是你真机能不能播）
            proxy = (os.environ.get('IPTV_PROXY') or os.environ.get('HTTPS_PROXY')
                     or os.environ.get('HTTP_PROXY') or None)
            cls._session = aiohttp.ClientSession(connector=connector, timeout=timeout, proxy=proxy)
        return cls._session

    @classmethod
    async def close(cls):
        if cls._session and not cls._session.closed:
            await cls._session.close()
            cls._session = None

    @classmethod
    @asynccontextmanager
    async def session_context(cls) -> AsyncGenerator[aiohttp.ClientSession, None]:
        session = cls.get_session()
        try:
            yield session
        finally:
            pass
