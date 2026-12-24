"""重点台质量闸门：境外机房不收 + 内容必须是真直播。

为什么还要多一道
    在这之前已经有三道关：可达性探测、ffmpeg 解码、流畅度闸门。但这三道都能被
    「境外转载站」骗过去：
      - 美国机房（Nocix / WholeSale / GTHost）上的聚合站，m3u8 合法、序列也推进，
        实际内容是购物广告、影视轮播、往期录像——这就是「CCTV 在卖锅」的来源；
      - 另一类 HTTP 200 但正文只有一句 "this content is not available in your area"。
    所以在成片前对重点台（央视/卫视/港澳台）补两道闸：
      1. 归属地闸：主机 IP 不在中国大陆 → 剔除（src/geo_ip.py）
      2. 内容闸：ENDLIST / VOD / 文本提示页 / 序列不推进 → 剔除（src/live_check.py）

为什么要限定「重点台」
    地方台和分省包大量依赖省级 CDN 与运营商城域网地址，云端 runner 在境外本来就
    探不到；对它们一刀切会直接腰斩台数，反而比现在还差。
"""

from __future__ import annotations

import asyncio
from typing import Callable, Dict, List, Optional
from urllib.parse import urlparse

from src import provenance
from src.config_loader import config
from src.logger import logger


# 港澳台台必须用境外源，把它们一起塞进「只认境内」会直接砍掉一大片。
# 这里只给「大陆央视 + 大陆上星卫视」做境内限定。
_HKMT_WORDS = ("凤凰", "翡翠", "明珠", "TVB", "ViuTV", "HOY", "澳视", "澳门", "莲花", "澳亚",
               "香港", "台湾", "东森", "中天", "三立", "民视", "台视", "华视", "中视", "TVBS",
               "非凡", "寰宇", "纬来", "靖天", "八大", "龙华", "无线", "港台")


def needs_domestic_source(name: str) -> bool:
    """这个台是否必须用境内源：大陆央视（含 CGTN/CETV）与大陆上星卫视。"""
    n = (name or "").strip()
    if not n:
        return False
    if any(w.upper() in n.upper() for w in _HKMT_WORDS):
        return False
    up = n.upper()
    if up.startswith(("CCTV", "CGTN", "CETV")) or n.startswith("中国教育"):
        return True
    return "卫视" in n


def _host(url: str) -> str:
    try:
        return (urlparse(url).hostname or "").lower()
    except Exception:  # noqa: BLE001
        return ""


def _urls_of(ch: dict) -> List[str]:
    urls = ch.get("urls")
    if isinstance(urls, str):
        urls = [urls]
    if not isinstance(urls, list):
        urls = []
    urls = [u for u in urls if isinstance(u, str) and u]
    single = ch.get("url")
    if isinstance(single, str) and single and single not in urls:
        urls.insert(0, single)
    return urls


def _set_urls(ch: dict, urls: List[str]) -> None:
    ch["urls"] = urls
    if urls:
        ch["url"] = urls[0]


async def _geo_gate(channels: List[dict], is_priority: Callable[[str], bool]) -> Dict[str, int]:
    """重点台剔除境外主机地址。未知归属放行（宁可漏拦，不误杀）。"""
    from src.geo_ip import get_geo_resolver

    pri = [ch for ch in channels if needs_domestic_source(ch.get("name", "") or "")]
    pri_ids = {id(ch) for ch in pri}
    if not pri:
        return {"channels": 0, "urls": 0, "dropped_channels": 0}

    hosts = set()
    for ch in pri:
        lock = set(ch.get("lock_source") or [])
        for u in _urls_of(ch):
            if u in lock:      # 保底源是我们用国内出口逐台抓帧确认过的，不再判归属
                continue
            h = _host(u)
            if h:
                hosts.add(h)

    resolver = get_geo_resolver()
    cc = await resolver.countries(hosts)

    dropped_urls = 0
    dropped_channels = 0
    kept_channels = []
    for ch in channels:
        if id(ch) not in pri_ids:
            kept_channels.append(ch)
            continue
        urls = _urls_of(ch)
        lock = set(ch.get("lock_source") or [])
        keep = []
        for u in urls:
            if u in lock:
                keep.append(u)
                continue
            country = cc.get(_host(u))
            if country in (None, "CN"):
                keep.append(u)
            else:
                dropped_urls += 1
                if dropped_urls <= 12:
                    logger.info(f"🚫 境外源剔除: {ch.get('name','')} ← {_host(u)} ({country})")
        if not keep:
            dropped_channels += 1
            continue
        _set_urls(ch, keep)
        if lock:
            lock_keep = [u for u in lock if u in keep]
            if lock_keep:
                ch["lock_source"] = lock_keep
            else:
                ch.pop("lock_source", None)
        kept_channels.append(ch)

    channels[:] = kept_channels
    return {"channels": len(pri), "urls": dropped_urls, "dropped_channels": dropped_channels}


async def _live_gate(channels: List[dict], is_priority: Callable[[str], bool]) -> Dict[str, int]:
    """重点台内容真伪判定：只判「本轮实测过、且不是国内保底源」的候选。

    recent（上轮验证）不判：这类地址本轮云端根本没探到，拿去判定等于把国内
    省级 CDN 全判死，越治越缺台。
    """
    from src.live_check import judge

    top = int(config.get("priority_live_top_per_channel", 2))
    max_total = int(config.get("priority_live_max", 150))
    concurrency = max(1, int(config.get("priority_live_concurrency", 16)))
    wait = float(config.get("priority_live_wait", 0)) or 6.0

    plan: List[tuple] = []
    for ch in channels:
        if not is_priority(ch.get("name", "") or ""):
            continue
        lock = set(ch.get("lock_source") or [])
        cand = [u for u in _urls_of(ch)
                if u not in lock and provenance.tier(u) in ("live", "fresh")]
        for u in cand[:top]:
            if len(plan) >= max_total:
                break
            plan.append((ch, u))
        if len(plan) >= max_total:
            break

    if not plan:
        return {"probed": 0, "dropped_urls": 0, "dropped_channels": 0}

    import aiohttp

    ua = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "AppleWebKit/537.36 Chrome/120 Safari/537.36"}
    sem = asyncio.Semaphore(concurrency)
    conn = aiohttp.TCPConnector(limit=concurrency * 2, ssl=False, force_close=True)
    timeout = max(10, int(config.get("probe_timeout", 14)))

    # live_check.judge 的第一个参数是 session，这里给它一个真会话
    async with aiohttp.ClientSession(connector=conn, headers=ua) as session:
        async def run_one(url: str):
            async with sem:
                try:
                    return url, *await judge(session, url, wait=wait, timeout=timeout)
                except Exception as e:  # noqa: BLE001
                    return url, True, f"异常放行:{type(e).__name__}"

        results = await asyncio.gather(*[run_one(u) for _, u in plan])

    bad: Dict[str, str] = {u: why for u, ok, why in results if not ok}
    if bad:
        for u, why in list(bad.items())[:12]:
            logger.info(f"🎭 假直播剔除: {u[:80]} → {why}")

    dropped_urls = 0
    dropped_channels = 0
    kept = []
    for ch in channels:
        urls = _urls_of(ch)
        keep = [u for u in urls if u not in bad]
        dropped_urls += len(urls) - len(keep)
        if not keep:
            dropped_channels += 1
            continue
        if len(keep) != len(urls):
            _set_urls(ch, keep)
            lock = ch.get("lock_source")
            if lock:
                lock_keep = [u for u in lock if u in keep]
                if lock_keep:
                    ch["lock_source"] = lock_keep
                else:
                    ch.pop("lock_source", None)
        kept.append(ch)
    channels[:] = kept
    return {"probed": len(plan), "dropped_urls": dropped_urls, "dropped_channels": dropped_channels}


async def gate_priority_channels(channels: List[dict], is_priority: Callable[[str], bool]) -> List[dict]:
    """对重点台依次过「归属地闸」与「内容闸」，返回过滤后的列表。"""
    if not bool(config.get("priority_quality_gate", True)):
        logger.info("⏭️ 重点台质量闸门已关闭（priority_quality_gate=false）")
        return channels

    before = len(channels)

    if bool(config.get("priority_domestic_only", True)):
        try:
            g = await _geo_gate(channels, is_priority)
            if g["channels"]:
                logger.info(f"🌏 归属地闸（大陆央视/卫视）: {g['channels']} 个台，剔除境外地址 {g['urls']} 条"
                            f"（{'整台无境内源被移除 ' + str(g['dropped_channels']) + ' 台' if g['dropped_channels'] else '重点台均有境内源'}）")
        except Exception as e:  # noqa: BLE001
            logger.warning(f"重点台归属地闸失败（跳过，不影响列表）: {e}")

    if bool(config.get("priority_live_check", True)):
        try:
            g = await _live_gate(channels, is_priority)
            if g["probed"]:
                logger.info(f"🎭 重点台内容闸: 判 {g['probed']} 条候选，剔除 {g['dropped_urls']} 条"
                            f"（回放/文本页/假活流），整台移除 {g['dropped_channels']} 台")
        except Exception as e:  # noqa: BLE001
            logger.warning(f"重点台内容闸失败（跳过，不影响列表）: {e}")

    if len(channels) != before:
        logger.info(f"🧮 质量闸门合计: 主清单 {before} → {len(channels)} 个频道")
    return channels
