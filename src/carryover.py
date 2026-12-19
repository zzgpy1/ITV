# src/carryover.py
"""把上一轮已上线、但本轮没测出来的「重点台」沿用下来。

为什么需要：央视/卫视的源本来就少，Azure 海外 runner 偶尔抖一下，
一台只有一个源时本轮必然掉台，播放列表就残缺。频道不该因为一次抽检失败而消失，
只有「多次确认无效」的地址才该被拉黑（不在本模块职责内）。

规则：
- 只对不同重点台（央视 CCTV-*、各卫视、CCTV-4K/8K）兜底，避免把垃圾台长期带在身上；
- 每台最多沿用 2 条地址，标 source_state="carry_over"，下一轮仍会参与实测；
- 已有本轮实测结果的台不覆盖，实测优先。
"""
import re
from pathlib import Path
from typing import Dict, List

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


def carry_over_missing(channels: List[Dict], prev_path: Path = None, limit: int = 2,
                       focus_only: bool = True, append_backup: bool = True) -> int:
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

    have = {ch.get("name", "") for ch in channels}
    added = 0
    backed = 0
    by_name = {ch.get("name", ""): ch for ch in channels}
    for name, urls in prev.items():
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
