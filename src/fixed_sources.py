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
