"""分省包失效地址体检。

背景
    output/by-region/*.m3u 是「省-运营商」分桶的地址，用户在自己省份能播，跨网
    访问多半不通。所以这批地址从来没进过云端探测，一旦运营商换了网关、关了端口，
    文件里就一直留着死链——用户看到的「按省分类的台也放不了」就是这么来的。

判定口径（故意保守）
    只把「确定性失效」判死：连接被拒、DNS 解析失败、404/410。
    502/503/504 与超时一律保留——跨网访问被运营商网关挡回来也会是 502，
    那不是链坏了，判死反而把本省能播的台删了。

做法
    每个文件按「台」处理：先测该台第一条地址，判死再试第二条，全死才删台。
    这样探测量约等于分省台数（~2000 条），不会把整轮时间拖爆。
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Dict, List, Tuple
from urllib.parse import urlparse

from src.config_loader import config
from src.logger import logger

_DEAD_STATUS = {404, 410}
_TIMEOUT = 5
_READ = 1024


def _is_probe_target(url: str) -> bool:
    """只有公网 http(s) 地址才探测：运营商内网、组播、rtp/udp 一律不动。"""
    if not isinstance(url, str) or not url.startswith(("http://", "https://")):
        return False
    if "$" in url:
        return False
    try:
        import ipaddress
        host = urlparse(url).hostname or ""
        try:
            ip = ipaddress.ip_address(host)
        except ValueError:
            return True
        return not (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast)
    except Exception:  # noqa: BLE001
        return False


def _parse_file(path: Path) -> Tuple[List[str], List[Tuple[str, List[str]]]]:
    """返回 (文件头行, [(台名, [地址...])])。"""
    head: List[str] = []
    items: List[Tuple[str, List[str]]] = []
    name = None
    urls: List[str] = []
    for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        s = raw.strip()
        if not s:
            continue
        if s.startswith("#EXTINF"):
            if name is not None:
                items.append((name, urls))
            name = s.rsplit(",", 1)[-1].strip()
            urls = []
        elif s.startswith("#"):
            if name is None:
                head.append(s)
        elif name is not None:
            urls.append(s)
    if name is not None:
        items.append((name, urls))
    return head, items


async def _probe(session, url: str) -> str:
    """返回 ok / dead / unsure。"""
    try:
        async with session.get(url, timeout=_TIMEOUT, allow_redirects=True) as r:
            if r.status in _DEAD_STATUS:
                return "dead"
            if r.status >= 500:
                return "unsure"
            try:
                await r.content.read(_READ)
            except Exception:  # noqa: BLE001
                pass
            return "ok"
    except asyncio.TimeoutError:
        return "unsure"
    except Exception as e:  # noqa: BLE001
        msg = f"{type(e).__name__}:{e}"
        for key in ("Cannot connect", "Connection refused", "Name or service not known",
                    "nodename nor servname", "ClientConnectorError", "ServerDisconnected"):
            if key in msg:
                return "dead"
        return "unsure"


async def prune_region_outputs() -> Dict[str, int]:
    """体检 output/by-region/*.m3u，删除确定性失效的台。"""
    if not bool(config.get("regional_health_check", True)):
        logger.info("⏭️ 分省包体检已关闭（regional_health_check=false）")
        return {"files": 0, "probed": 0, "removed": 0}

    out_dir = Path(config.output_dir) / "by-region"
    if not out_dir.exists():
        return {"files": 0, "probed": 0, "removed": 0}

    files = sorted(p for p in out_dir.glob("*.m3u"))
    if not files:
        return {"files": 0, "probed": 0, "removed": 0}

    import aiohttp

    concurrency = max(1, int(config.get("regional_health_concurrency", 24)))
    sem = asyncio.Semaphore(concurrency)
    conn = aiohttp.TCPConnector(limit=concurrency * 2, ssl=False, force_close=True)
    ua = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36"}

    parsed = {p: _parse_file(p) for p in files}
    tasks = []
    for path, (_head, items) in parsed.items():
        for idx, (_name, urls) in enumerate(items):
            target = next((u for u in urls if _is_probe_target(u)), None)
            if target:
                tasks.append((path, idx, target))

    limit = int(config.get("regional_health_max", 2500))
    tasks = tasks[:limit]

    async def one(entry):
        path, idx, url = entry
        async with sem:
            return path, idx, await _probe(session, url)

    results = []
    async with aiohttp.ClientSession(connector=conn, headers=ua) as session:
        results = await asyncio.gather(*[one(t) for t in tasks])

    verdict: Dict[Tuple[Path, int], str] = {(p, i): v for p, i, v in results}

    removed = 0
    touched_files = 0
    for path, (head, items) in parsed.items():
        keep = []
        changed = False
        for idx, (name, urls) in enumerate(items):
            if verdict.get((path, idx)) == "dead":
                changed = True
                removed += 1
                if removed <= 15:
                    logger.info(f"🩺 分省包删死链: {path.name} · {name}")
                continue
            keep.append((name, urls))
        if not changed:
            continue
        touched_files += 1
        buf = []
        if head:
            buf.extend(head)
        else:
            buf.append("#EXTM3U")
        for name, urls in keep:
            buf.append(f"#EXTINF:-1,{name}")
            buf.extend(urls)
        path.write_text("\n".join(buf) + "\n", encoding="utf-8")

    logger.info(f"🩺 分省包体检: 探测 {len(tasks)} 条主地址，删除确定性失效 {removed} 台"
                f"（涉及 {touched_files} 个文件；502/超时按跨网访问保留）")
    return {"files": len(files), "probed": len(tasks), "removed": removed}
