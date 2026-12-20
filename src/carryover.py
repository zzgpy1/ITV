# src/carryover.py
"""把上一轮已上线、但本轮没测出来的「重点台」沿用下来。

为什么需要：央视/卫视的源本来就少，Azure 海外 runner 偶尔抖一下，
一台只有一个源时本轮必然掉台，播放列表就残缺。频道不该因为一次抽检失败而消失，
只有「多次确认无效」的地址才该被拉黑（不在本模块职责内）。

规则：
- 只对不同重点台（央视 CCTV-*、各卫视、CCTV-4K/8K）兜底，避免把垃圾台长期带在身上；
- 每台最多沿用 2 条地址，标 source_state="carry_over"，下一轮仍会参与实测；
- 已有本轮实测结果的台不覆盖，实测优先；
- **补台前先快速探活**：上一轮的地址可能是几小时前判定的，服务器早关了。
  不探就直接补，播放器里就会出现"台在、点开黑屏"——央视那几个共享服务器尤其如此。
"""
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Dict, List
from urllib.error import URLError
from urllib.request import Request, urlopen

from src.config_loader import config
from src.logger import logger

CARRY_PATTERNS = [
    re.compile(r"^CCTV[-－]?\s*(\d{1,2}|\dK|\d{1,2}\+|\dK\+)", re.IGNORECASE),
    re.compile(r"CCTV[-－]?\s*(4K|8K)", re.IGNORECASE),
    re.compile(r"卫视"),
    re.compile(r"^CGTN"),
]


def _is_focus(name: str) -> bool:
    return any(p.search(name) for p in CARRY_PATTERNS)


def _parse_m3u(path: Path) -> Dict[str, List[str]]:
    """从上一轮 tv.m3u 里读出 {台名: [地址...]}"""
    out: Dict[str, List[str]] = {}
    if not path.exists():
        return out
    pending = None
    try:
        lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return out
    for line in lines:
        line = line.strip()
        if line.startswith("#EXTINF"):
            m = re.match(r"^#EXTINF:[^,]*,(.+)$", line)
            pending = m.group(1).strip() if m else None
        elif line and not line.startswith("#") and pending:
            urls = out.setdefault(pending, [])
            if line not in urls:
                urls.append(line)
            pending = None
    return out


def _alive(url: str, timeout: float = 3.0) -> bool:
    """3 秒内能否取到播放列表首包。

    只回答"这个地址现在还活着吗"，不判画质/流畅度——那是本轮实测的活。
    目的是拦住"上一轮通过、现在服务器已经关了"的地址，别让它们顶着台名进播放器。
    """
    try:
        with urlopen(Request(url, headers={"User-Agent": "okhttp/3.12"}), timeout=timeout) as resp:
            if getattr(resp, "status", 200) >= 400:
                return False
            return len(resp.read(1024)) > 20
    except Exception:
        return False


def _filter_alive(urls: List[str]) -> List[str]:
    if not urls:
        return []
    with ThreadPoolExecutor(max_workers=min(16, len(urls))) as ex:
        flags = list(ex.map(_alive, urls))
    return [u for u, ok in zip(urls, flags) if ok]


def carry_over_missing(channels: List[Dict], prev_path: Path = None, limit: int = 2,
                       focus_only: bool = True, append_backup: bool = True,
                       probe: bool = True) -> int:
    """给缺失的频道补上上一轮地址，返回补了几个台

    focus_only=False 时对所有频道生效：这是「结果不衰减」的关键——
    iptv-api 每轮都拿上一轮的有效结果打底，本轮测不到不等于这台就没了。
    """
    if not channels and not prev_path:
        return 0
    prev_path = prev_path or (Path(config.output_dir) / "tv.m3u")
    prev = _parse_m3u(prev_path)
    if not prev:
        return 0

    # 补台前统一探活：上一轮的地址可能是几小时前判定的，先并发探一遍，
    # 已经连不上的直接不补——否则播放器里就是"台在、点开黑屏"。
    # probe=False 用于历史种子文件：那些地址是早前实测通过、境内可播的，
    # 境外 runner 探不到不等于死了（省级 CDN 常封境外 IP），探活会把它们全筛掉。
    all_urls = sorted({u for urls in prev.values() for u in urls})
    if probe and all_urls:
        alive = set(_filter_alive(all_urls))
        if len(alive) < len(all_urls):
            logger.info(f"🩺 沿用前探活: 上一轮 {len(all_urls)} 条地址中 "
                        f"{len(all_urls) - len(alive)} 条已失效，不再补入")
    else:
        alive = set(all_urls)

    have = {ch.get("name", "") for ch in channels}
    added = 0
    backed = 0
    by_name = {ch.get("name", ""): ch for ch in channels}
    for name, urls in prev.items():
        urls = [u for u in urls if u in alive]
        if not urls:
            continue
        if name in have:
            # 已有本轮实测结果：把上一轮的可用地址补作备用源（多源平滑切台）
            if not append_backup:
                continue
            ch = by_name.get(name) or {}
            cur = ch.get("urls") or ([ch["url"]] if ch.get("url") else [])
            cur = list(cur)
            for u in urls[:limit]:
                if u not in cur and len(cur) < 4:
                    cur.append(u)
                    backed += 1
            if cur:
                ch["urls"] = cur
                ch.setdefault("url", cur[0])
            continue
        if focus_only and not _is_focus(name):
            continue
        use = urls[:limit]
        channels.append({
            "name": name,
            "url": use[0],
            "urls": list(use),
            "latency": 9999,
            "source_state": "carry_over",
            "is_fixed": False,
        })
        added += 1

    if added or backed:
        logger.info(f"♻️ 沿用上一轮结果: 补台 {added} 个 / 补备用源 {backed} 条"
                    f"（本轮未测到，先保台不消失，下轮继续实测）")
    return added
