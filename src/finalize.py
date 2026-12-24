"""成片收尾：把产线的多源清单收敛成「一台一条、顺序规范」的成品。

为什么要有这一步
    产线出来的 tv.m3u 是「一台多条候选」的形态，第一条是哪条取决于本轮探测
    顺序，用户点开后台首条未必最好；候选里还混着境外机房、面板代理、购物台，
    云端 runner 拉得动，家里宽带打不开。首页与订阅都指向 tv.m3u，所以必须在
    这一层就把口径钉死，而不是另发一个旁挂文件。

收敛口径
    · 央视 18 台固定走福建 / 浙江两个国内单播节点，CCTV-5+ 紧跟 CCTV-5
    · 卫视按 config/verified_sources.json 的首条（逐台抓帧核过台标）
    · 地方与港澳台以 config/local_baseline.m3u 为基线，再并入本轮新采到的台
    · 购物 / 广播 / 测试卡 / 游戏点播 / 境外冒充一律不进
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Dict, List, Tuple

FJ = "http://218.104.239.114:9901/tsfile/live/%04d_1.m3u8?key=txiptv&playlive=1&authid=0"
ZJ = "http://183.129.255.66:8480/hls/%d/index.m3u8"

# 央视播出顺序：5+ 必须紧跟 5，其余按台号
CCTV_ORDER: List[Tuple[str, str]] = [
    ("CCTV-1", FJ % 1), ("CCTV-2", FJ % 2), ("CCTV-3", FJ % 3), ("CCTV-4", FJ % 4),
    ("CCTV-5", FJ % 5), ("CCTV-5+", ZJ % 6),
    ("CCTV-6", FJ % 6), ("CCTV-7", FJ % 7), ("CCTV-8", FJ % 8), ("CCTV-9", FJ % 9),
    ("CCTV-10", FJ % 10), ("CCTV-11", ZJ % 12), ("CCTV-12", FJ % 12),
    ("CCTV-13", FJ % 13), ("CCTV-14", FJ % 14), ("CCTV-15", FJ % 15),
    ("CCTV-16", ZJ % 17), ("CCTV-17", ZJ % 18),
]
CCTV_TVG_ID = {"CCTV-5+": "6", "CCTV-16": "1864", "CCTV-17": "17"}

# 这些名字一律不进成品：购物台、广播（有声黑屏）、测试卡、游戏点播、境外冒充
BAD_NAME = re.compile(r"购物|广播|测试|彩条|游戏|^fox|cgnt|中国之声|完美游戏|not 24/7", re.I)
# 归到央视/卫视段的判定，地方基线里要把它们剔掉，避免重复
NOT_LOCAL = re.compile(r"^(cctv|cgtn)|卫视|高尔夫|^CETV", re.I)

# 卫视里个别台白名单首条不在运营商网内，这里覆盖成实测可用的国内地址
SAT_OVERRIDE = {"吉林卫视": "http://cssbyd.imwork.net:8082/hls/41/index.m3u8"}

HEADER = '#EXTM3U x-tvg-url="https://itv.19860519.xyz/output/tv.xml.gz"'


def _parse(text: str) -> List[Tuple[str, str]]:
    """把 m3u 拆成 (EXTINF, url) 对，顺带丢掉没有 EXTINF 的裸地址。"""
    rows: List[Tuple[str, str]] = []
    cur = None
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("#EXTINF"):
            cur = line
        elif line.startswith("http") and cur:
            rows.append((cur, line))
            cur = None
    return rows


def _name_of(extinf: str) -> str:
    return extinf.split(",")[-1].strip()


def finalize_single_source(output_dir: str, config_dir: str) -> Dict[str, int]:
    """按单源口径重写 output/tv.m3u，并把旧的多源版留在 tv_multi.m3u。

    返回统计值，供日志与站点使用。
    """
    od = Path(output_dir)
    cd = Path(config_dir)
    out_path = od / "tv.m3u"
    if not out_path.exists():
        raise FileNotFoundError(out_path)

    raw = out_path.read_text(encoding="utf-8", errors="ignore")
    # 上一轮的多源版留档，出问题可以直接换回去
    (od / "tv_multi.m3u").write_text(raw, encoding="utf-8")

    lines: List[str] = [HEADER]
    names: List[str] = []

    # 1) 央视：固定国内单播节点
    for name, url in CCTV_ORDER:
        tid = CCTV_TVG_ID.get(name) or re.sub(r"[^0-9]", "", name)
        lines += [f'#EXTINF:-1 tvg-id="{tid}" group-title="📺央视频道",{name}', url]
        names.append(name)

    # 2) 卫视：白名单首条
    wl_path = cd / "verified_sources.json"
    sat_count = 0
    if wl_path.exists():
        channels = json.loads(wl_path.read_text(encoding="utf-8")).get("channels") or {}
        for name, urls in channels.items():
            if not name.endswith("卫视") or not urls:
                continue
            url = SAT_OVERRIDE.get(name) or urls[0]
            lines += [f'#EXTINF:-1 group-title="📡卫视频道",{name}', url]
            names.append(name)
            sat_count += 1

    # 3) 地方与港澳台：基线优先，再并入本轮采集到的新台
    seen = set(names)
    local_count = 0
    sources = [cd / "local_baseline.m3u", out_path]
    for src in sources:
        if not src.exists():
            continue
        for extinf, url in _parse(src.read_text(encoding="utf-8", errors="ignore")):
            name = _name_of(extinf)
            if not name or name in seen or NOT_LOCAL.search(name) or BAD_NAME.search(name):
                continue
            seen.add(name)
            # 基线里的分组标签可能沿用了「央视频道/卫视频道」，会把这台塞进央视组下，
            # 统一改写成地方分组
            if re.search(r'group-title="[^"]*?(央视|卫视)', extinf):
                extinf = re.sub(r'group-title="[^"]*"', 'group-title="🧩其他频道"', extinf, count=1)
            lines += [extinf, url]
            names.append(name)
            local_count += 1

    text = "\n".join(lines) + "\n"
    out_path.write_text(text, encoding="utf-8")
    # 兼容旧链接：把同一份成品再写到 tv_single2.m3u
    (od / "tv_single2.m3u").write_text(text, encoding="utf-8")

    return {
        "total": len(names),
        "entries": len(names),
        "cctv": len(CCTV_ORDER),
        "satellite": sat_count,
        "local": local_count,
    }
