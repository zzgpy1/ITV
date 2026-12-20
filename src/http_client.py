import os
import aiohttp
from contextlib import asynccontextmanager
from typing import AsyncGenerator
from src.config_loader import config


class HttpClient:
    """全局 aiohttp 会话。

    - session_context()：默认链路。设了 IPTV_PROXY / HTTPS_PROXY / HTTP_PROXY 就走代理
      （云端 runner 需要国内出口时用）。
    - probe_session()：探活/测速/闸门/ffprobe 前置 HEAD 用的链路。
      config.probe_direct=true（或环境变量 PROBE_DIRECT=true）时强制直连，
      代理只用于拉源——否则一次代理抽风就能把一批国内源判死。
    """

    _session: aiohttp.ClientSession = None
    _direct: aiohttp.ClientSession = None

    @classmethod
    def _connector(cls) -> aiohttp.TCPConnector:
        # 连接池上限要跟并发数匹配：limit_per_host 太小会让同一 CDN 上的频道串行排队
        workers = int(getattr(config, "max_workers", 20))
        return aiohttp.TCPConnector(limit=max(100, workers * 3),
                                    limit_per_host=max(20, workers),
                                    ttl_dns_cache=300)

    @classmethod
    def get_session(cls) -> aiohttp.ClientSession:
        if cls._session is None or cls._session.closed:
            timeout = aiohttp.ClientTimeout(total=config.http_timeout + 5)
            # 采集与测速统一走这里：设了 IPTV_PROXY / HTTPS_PROXY 就整个会话走代理
            proxy = (os.environ.get('IPTV_PROXY') or os.environ.get('HTTPS_PROXY')
                     or os.environ.get('HTTP_PROXY') or None)
            cls._session = aiohttp.ClientSession(connector=cls._connector(),
                                                 timeout=timeout, proxy=proxy)
        return cls._session

    @classmethod
    def get_direct_session(cls) -> aiohttp.ClientSession:
        """不带代理的会话（探活专用）。不能靠 proxy=None —— aiohttp 会回落到会话级代理"""
        if cls._direct is None or cls._direct.closed:
            timeout = aiohttp.ClientTimeout(total=config.http_timeout + 5)
            cls._direct = aiohttp.ClientSession(connector=cls._connector(), timeout=timeout)
        return cls._direct

    @classmethod
    async def close(cls):
        for attr in ("_session", "_direct"):
            sess = getattr(cls, attr)
            if sess and not sess.closed:
                await sess.close()
            setattr(cls, attr, None)

    @classmethod
    @asynccontextmanager
    async def session_context(cls) -> AsyncGenerator[aiohttp.ClientSession, None]:
        yield cls.get_session()

    @classmethod
    @asynccontextmanager
    async def probe_session(cls) -> AsyncGenerator[aiohttp.ClientSession, None]:
        if bool(config.get("probe_direct", False)):
            yield cls.get_direct_session()
        else:
            yield cls.get_session()
