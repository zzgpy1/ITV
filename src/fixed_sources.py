# src/fixed_sources.py
"""自带候选源 - 纯数据，不做任何强制注入

历史上这里是「固定源 + 锁定注入」，该机制已取消：固定源不保证一直稳，
留着它等于把死链塞进输出。
现在这张表只是把一批已知可用的地址交给采集流程，与订阅源同规则：
一起测速、一起过流畅度闸门，过不了就直接丢，不保证一定出现在输出里。
"""

# 2026-12-18 在家宽上逐条实拉分片验证过的国内直连央视源
# 序号即频道：0001~0015 对应 CCTV-1~15
_TSFILE = "http://{host}/tsfile/live/{idx:04d}_1.m3u8?key=txiptv&playlive=1&authid=0"
_TSFILE_HOSTS = ["124.165.251.82:85", "222.169.85.8:9901"]

EXTRA_SOURCES = {
    f"CCTV-{i}": [_TSFILE.format(host=h, idx=i) for h in _TSFILE_HOSTS]
    for i in range(1, 16)
}


def _merge(name: str, urls) -> None:
    EXTRA_SOURCES.setdefault(name, [])
    for u in urls:
        if u not in EXTRA_SOURCES[name]:
            EXTRA_SOURCES[name].append(u)


# 2026-12-19 补：CCTV-1/2/11 等长期缺口台的海外可达源（与 173.208.212.130:8181 的
# /720p/cctv10.m3u8 同一套 CDN，实测 302 到可用边缘节点）。仍按普通候选源走
# 测速 + 流畅度闸门，过不了就丢弃。
for _i in (1, 2, 3, 4, 5, 6, 7, 8, 9, 11, 12, 13, 14, 15, 16, 17):
    _merge(f"CCTV-{_i}", [
        f"http://173.208.212.130:8181/720p/cctv{_i}.m3u8",
        f"http://173.208.234.146/live/cctv{_i}.m3u8",
        f"http://cdn5.163189.xyz/163189/cctv{_i}",
    ])

# 2026-12-19 再补：107.150.60.122 的 hd 档（与已在用的 cctv6hd / cctv8hd 同源），
# 实测 CCTV-1/2/10/11/12/4K/8K 全部 200 且有分片，专治 CCTV-2 这类单点缺口
for _i in (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17):
    _merge(f"CCTV-{_i}", [f"http://107.150.60.122/live/cctv{_i}hd.m3u8"])
_merge("CCTV-4K", ["http://107.150.60.122/live/cctv4k.m3u8"])
_merge("CCTV-8K", ["http://107.150.60.122/live/cctv8k.m3u8"])

# CCTV-5+ / 4K / 8K：同一 CDN 上另有清晰度档位
_merge("CCTV-5+", [
    "http://173.208.212.130:8181/720p/cctv5p.m3u8",
    "http://cdn5.163189.xyz/163189/cctv5p",
])
_merge("CCTV-4K", [
    "http://173.208.212.130:8181/1080p/cctv4k.m3u8",
    "http://cdn5.163189.xyz/163189/cctv4k",
])
_merge("CCTV-8K", [
    "http://173.208.212.130:8181/1080p/cctv8k.m3u8",
    "http://cdn5.163189.xyz/163189/cctv8k",
])
