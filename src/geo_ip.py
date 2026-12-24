"""重点台源主机的归属地判定：境外机房的转载站一律不收。

为什么需要这个
    央视/卫视名下的源里长期混着一批「美国机房 + IP 直连」的转载站
    （Nocix、WholeSale Internet、GTHost 之类）。它们 m3u8 格式完全合法、
    MEDIA-SEQUENCE 照常推进，探测和 ffmpeg 都判「能播」，但点开是购物广告、
    影视轮播、往期录像——用户看到的就是「CCTV 在卖锅、放电视剧」。
    这类站点的共同特征是 IP 归属不在中国大陆，所以重点台只留境内主机。

做法
    - 域名先 DNS 解析成 IP（解析不到记为未知、不拦），IP 字面量直接用。
    - 批量打 ip-api.com/batch（免费版只走 http，单次 100 个 IP，限速 45 次/分钟）。
    - 结果落 data/geo_cache.json，7 天有效，避免每轮重复查询。
    - 查询失败一律返回 None（未知＝放行）：宁可漏拦，也不误杀国内源。
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import time
from pathlib import Path
from typing import Dict, Iterable, Optional, Set

from src.config_loader import config
from src.logger import logger

CACHE_TTL_SECONDS = 7 * 86400
_BATCH_API = "http://ip-api.com/batch?fields=status,countryCode,query"
_CHUNK = 100          # 免费接口单次最多 100 个 IP
_MIN_INTERVAL = 1.6   # 45 次/分钟，留点余量
_RESOLVE_TIMEOUT = 3.0

# 域名必须用「国内 DNS」解析成 IP 再判归属。
# 云端 runner 在境外，本地递归解析会把芒果 TV、百视通这类全国 CDN 解析到
# 美国/新加坡节点（实测 湖南卫视 hlsal-ldvt.qing.mgtv.com → US），
# 结果把真·国内台整台误杀。改走阿里 DoH（返回的是国内节点）再判。
_DOH_API = "https://dns.alidns.com/resolve"


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


class GeoResolver:
    """host（域名或 IP）→ 两位国家码。未知返回 None。"""

    def __init__(self, cache_file: Optional[Path] = None):
        base = Path(getattr(config, "data_dir", "data"))
        self.cache_file = Path(cache_file) if cache_file else base / "geo_cache.json"
        self._cache: Dict[str, Dict] = {}
        self._load()

    # ---------- 缓存 ----------
    def _load(self) -> None:
        try:
            if self.cache_file.exists():
                raw = json.loads(self.cache_file.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    self._cache = {k: v for k, v in raw.items() if isinstance(v, dict)}
        except Exception as e:  # noqa: BLE001
            logger.warning(f"归属地缓存读取失败（忽略，本轮重新查）: {e}")

    def _save(self) -> None:
        try:
            self.cache_file.parent.mkdir(parents=True, exist_ok=True)
            self.cache_file.write_text(json.dumps(self._cache, ensure_ascii=False), encoding="utf-8")
        except Exception as e:  # noqa: BLE001
            logger.warning(f"归属地缓存写入失败（不影响本轮）: {e}")

    def _cached_cc(self, ip: str) -> Optional[str]:
        ent = self._cache.get(ip)
        if not ent:
            return None
        if time.time() - float(ent.get("ts", 0)) > CACHE_TTL_SECONDS:
            return None
        return ent.get("cc")

    # ---------- 解析 ----------
    async def _resolve_hosts(self, hosts: Iterable[str]) -> Dict[str, str]:
        """域名 → IP。解析失败的 host 不出现在返回里。"""
        out: Dict[str, str] = {}
        todo = []
        for h in set(hosts):
            h = (h or "").strip().lower()
            if not h:
                continue
            if _is_ip(h):
                out[h] = h
            else:
                todo.append(h)

        if todo:
            loop = asyncio.get_running_loop()

            async def local_dns(h: str):
                try:
                    info = await asyncio.wait_for(
                        loop.getaddrinfo(h, None, type=0), timeout=_RESOLVE_TIMEOUT)
                    for item in info:
                        ip = item[4][0]
                        if ipaddress.ip_address(ip).version == 4:
                            return ip
                    return info[0][4][0] if info else None
                except Exception:  # noqa: BLE001
                    return None

            try:
                from src.http_client import HttpClient
                session = HttpClient.get_direct_session()
            except Exception:  # noqa: BLE001
                session = None

            sem = asyncio.Semaphore(8)

            async def one(h: str):
                # 先用国内 DoH 拿国内节点，失败再退回本地解析（宁可判未知放行）
                if session is not None:
                    async with sem:
                        try:
                            async with session.get(_DOH_API, params={"name": h, "type": "A"},
                                                   timeout=_RESOLVE_TIMEOUT + 3) as r:
                                if r.status == 200:
                                    data = await r.json(content_type=None)
                                    for ans in (data or {}).get("Answer", []) or []:
                                        if ans.get("type") != 1:
                                            continue
                                        ip = str(ans.get("data", "")).strip()
                                        if ip and ipaddress.ip_address(ip).version == 4:
                                            return h, ip
                        except Exception:  # noqa: BLE001
                            pass
                return h, await local_dns(h)

            for h, ip in await asyncio.gather(*[one(h) for h in todo]):
                if ip:
                    out.setdefault(h, ip)
        return out

    async def _query_batch(self, ips: list) -> Dict[str, Optional[str]]:
        """批量查国家码。返回 {ip: cc 或 None}。"""
        result: Dict[str, Optional[str]] = {ip: None for ip in ips}
        if not ips:
            return result

        try:
            from src.http_client import HttpClient
            session = HttpClient.get_direct_session()
        except Exception as e:  # noqa: BLE001
            logger.warning(f"归属地查询初始化失败（本轮跳过境外过滤）: {e}")
            return result

        for i in range(0, len(ips), _CHUNK):
            chunk = ips[i:i + _CHUNK]
            if i:
                await asyncio.sleep(_MIN_INTERVAL)
            try:
                async with session.post(_BATCH_API, json=[{"query": ip} for ip in chunk],
                                        timeout=max(10, int(getattr(config, "http_timeout", 10)) + 5)) as r:
                    if r.status != 200:
                        logger.warning(f"归属地接口返回 HTTP {r.status}，本批按未知处理")
                        continue
                    data = await r.json(content_type=None)
                if not isinstance(data, list):
                    continue
                for row in data:
                    ip = (row or {}).get("query")
                    if not ip:
                        continue
                    cc = row.get("countryCode") if row.get("status") == "success" else None
                    result[ip] = cc
                    if cc:
                        self._cache[ip] = {"cc": cc, "ts": int(time.time())}
            except Exception as e:  # noqa: BLE001
                logger.warning(f"归属地查询失败（本批按未知处理）: {type(e).__name__}")
        self._save()
        return result

    async def countries(self, hosts: Iterable[str]) -> Dict[str, Optional[str]]:
        """host → 国家码（CN/US/...），未知为 None。"""
        hosts = {(h or "").strip().lower() for h in hosts if h}
        if not hosts:
            return {}

        host_ip = await self._resolve_hosts(hosts)
        need, known = [], {}
        for host in hosts:
            ip = host_ip.get(host)
            if not ip:
                known[host] = None
                continue
            cc = self._cached_cc(ip)
            if cc:
                known[host] = cc
            else:
                need.append(ip)

        if need:
            queried = await self._query_batch(sorted(set(need)))
            for host in hosts:
                if host in known:
                    continue
                ip = host_ip.get(host)
                known[host] = queried.get(ip) if ip else None
        return known


_resolver: Optional[GeoResolver] = None


def get_geo_resolver() -> GeoResolver:
    global _resolver
    if _resolver is None:
        _resolver = GeoResolver()
    return _resolver
