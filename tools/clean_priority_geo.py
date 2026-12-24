"""清理 config/priority_sources.m3u 里的境外地址。

背景
    这个文件本来是「国内家宽实测过」的重点台保底源，事实上一大半指向美国机房的
    转载站（Nocix / WholeSale / GTHost）。它们被当成保底源之后，run.py 的锁源
逻辑会把它们顶到每个央视台的第一位，成品里 CCTV-1 打开就是购物广告。
    保底源只要还留着这些地址，"重点台只认境内源"这道闸就等于没开——因为
    geo 闸剔完之后，锁源又把这些地址检索回来了。

用法
    python3 -m tools.clean_priority_geo            # 试运行，只打印
    python3 -m tools.clean_priority_geo --write    # 真正改写文件
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.geo_ip import get_geo_resolver  # noqa: E402
from src.logger import logger  # noqa: E402

PATH = ROOT / "config" / "priority_sources.m3u"


def _host(url: str) -> str:
    from urllib.parse import urlparse
    try:
        return (urlparse(url).hostname or "").lower()
    except Exception:  # noqa: BLE001
        return ""


async def main(write: bool) -> int:
    if not PATH.exists():
        logger.warning(f"文件不存在: {PATH}")
        return 1

    head, items, name = [], [], None
    for raw in PATH.read_text(encoding="utf-8", errors="ignore").splitlines():
        s = raw.strip()
        if not s:
            continue
        if s.startswith("#EXTM3U"):
            head.append(s)
        elif s.startswith("#EXTINF"):
            name = s.rsplit(",", 1)[-1].strip()
            items.append((name, []))
        elif name and s.startswith(("http://", "https://")):
            items[-1][1].append(s)

    hosts = {_host(u) for _n, urls in items for u in urls if _host(u)}
    cc = await get_geo_resolver().countries(hosts)

    kept, dropped, dropped_hosts = [], 0, set()
    for n, urls in items:
        keep = []
        for u in urls:
            host = _host(u)
            country = cc.get(host)
            if country in (None, "CN"):
                keep.append(u)
            else:
                dropped += 1
                dropped_hosts.add(f"{host}({country})")
        if keep:
            kept.append((n, keep))

    logger.info(f"保底源: 原 {len(items)} 台 / {sum(len(u) for _n, u in items)} 条地址 → "
                f"留 {len(kept)} 台 / {sum(len(u) for _n, u in kept)} 条")
    logger.info(f"剔除境外地址 {dropped} 条，涉及主机: {sorted(dropped_hosts)}")

    out = ["#EXTM3U"]
    for n, urls in kept:
        out.append(f"#EXTINF:-1,{n}")
        out.extend(urls)
    text = "\n".join(out) + "\n"

    if not write:
        logger.info("试运行结束（加 --write 才会改写文件）")
        return 0

    PATH.write_text(text, encoding="utf-8")
    logger.info(f"已改写 {PATH}")
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args()
    raise SystemExit(asyncio.run(main(args.write)))
