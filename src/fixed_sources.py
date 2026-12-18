# src/fixed_sources.py
"""固定优质源配置 - 纯数据，由数据库管理"""

# 固定央视频道源配置
# 每个频道可指定多个备选URL，系统启动时自动同步到数据库
# auto_optimize=True 表示允许系统在发现更优源时自动替换（默认）
# auto_optimize=False 表示永久锁定，永不自动替换
CCTV_FIXED_SOURCES = {
    "CCTV-1": [
        "http://45.192.97.170:8880/play/1.m3u8",
        "http://112.27.235.94:8000/hls/1/index.m3u8",
        "http://112.46.85.60:8009/hls/501/index.m3u8",
        "http://182.150.23.74:808/hls/1/index.m3u8"
    ],
    "CCTV-2": [
        "http://45.192.97.170:8880/play/2.m3u8",
        "http://69.30.245.50/live/cctv2.m3u8",
        "http://112.27.235.94:8000/hls/2/index.m3u8",
        "http://182.150.23.74:808/hls/2/index.m3u8",
        "http://112.46.85.60:8009/hls/502/index.m3u8"
    ],
    "CCTV-3": [
        "http://69.30.245.50/live/cctv3.m3u8",
        "http://45.192.97.170:8880/play/3.m3u8",
        "http://112.27.235.94:8000/hls/3/index.m3u8",
        "http://182.150.23.74:808/hls/3/index.m3u8"
    ],
    "CCTV-4": [
        "http://69.30.245.50/live/cctv4.m3u8",
        "http://45.192.97.170:8880/play/4.m3u8",
        "http://112.27.235.94:8000/hls/4/index.m3u8",
        "http://182.150.23.74:808/hls/4/index.m3u8"
    ],
    "CCTV-5": [
        "http://69.30.245.50/live/cctv5.m3u8",
        "http://45.192.97.170:8880/play/5.m3u8",
        "http://112.27.235.94:8000/hls/5/index.m3u8",
        "http://182.150.23.74:808/hls/5/index.m3u8",
        "http://222.169.85.8:9901/tsfile/live/0005_1.m3u8"
    ],
    "CCTV-5+": [
        "http://45.192.97.170:8880/play/6.m3u8",
        "http://112.27.235.94:8000/hls/6/index.m3u8",
        "http://182.150.23.74:808/hls/16/index.m3u8"
    ],
    "CCTV-6": [
        "http://69.30.245.50/live/cctv6.m3u8",
        "http://45.192.97.170:8880/play/7.m3u8",
        "http://112.27.235.94:8000/hls/7/index.m3u8",
        "http://182.150.23.74:808/hls/6/index.m3u8",
        "http://222.169.85.8:9901/tsfile/live/0006_1.m3u8"
    ],
    "CCTV-7": [
        "http://69.30.245.50/live/cctv7.m3u8",
        "http://45.192.97.170:8880/play/8.m3u8",
        "http://112.27.235.94:8000/hls/8/index.m3u8",
        "http://182.150.23.74:808/hls/7/index.m3u8",
        "http://112.46.85.60:8009/hls/504/index.m3u8"
    ],
    "CCTV-8": [
        "http://69.30.245.50/live/cctv8.m3u8",
        "http://45.192.97.170:8880/play/9.m3u8",
        "http://112.27.235.94:8000/hls/9/index.m3u8",
        "http://182.150.23.74:808/hls/8/index.m3u8",
        "http://222.169.85.8:9901/tsfile/live/0008_1.m3u8"
    ],
    "CCTV-9": [
        "http://69.30.245.50/live/cctv9.m3u8",
        "http://45.192.97.170:8880/play/10.m3u8",
        "http://112.27.235.94:8000/hls/10/index.m3u8",
        "http://182.150.23.74:808/hls/9/index.m3u8",
        "http://222.169.85.8:9901/tsfile/live/0009_1.m3u8"
    ],
    "CCTV-10": [
        "http://69.30.245.50/live/cctv10.m3u8",
        "http://45.192.97.170:8880/play/11.m3u8",
        "http://182.150.23.74:808/hls/10/index.m3u8"
    ],
    "CCTV-11": [
        "http://45.192.97.170:8880/play/12.m3u8",
        "http://182.150.23.74:808/hls/11/index.m3u8",
        "http://112.27.235.94:8000/hls/12/index.m3u8"
    ],
    "CCTV-12": [
        "http://45.192.97.170:8880/play/13.m3u8",
        "http://182.150.23.74:808/hls/12/index.m3u8"
    ],
    "CCTV-13": [
        "http://45.192.97.170:8880/play/14.m3u8",
        "http://182.150.23.74:808/hls/3/index.m3u8"
    ],
    "CCTV-14": [
        "http://45.192.97.170:8880/play/15.m3u8",
        "http://182.150.23.74:808/hls/14/index.m3u8"
    ],
    "CCTV-15": [
        "http://45.192.97.170:8880/play/16.m3u8",
        "http://182.150.23.74:808/hls/15/index.m3u8",
        "http://112.27.235.94:8000/hls/16/index.m3u8"
    ],
    "CCTV-16": [
        "http://183.11.239.36:808/hls/169/index.m3u8"
    ],
    "CCTV-17": [
        "http://45.192.97.170:8880/play/17.m3u8",
        "http://222.169.85.8:9901/tsfile/live/0007_1.m3u8"
    ],
    "CCTV4欧洲": [
        "http://45.192.97.170:8880/play/18.m3u8"
    ],
    "CCTV4美洲": [
        "http://45.192.97.170:8880/play/19.m3u8"
    ],
}

ENABLE_FIXED_SOURCES = True

# ===== 国内直连的央视源（2026-12-18 在家宽上逐条实拉分片验证通过）=====
# GitHub 的 runner 在海外，够不到这些地址，因此它们不参与云端测速，直接锁定进输出。
# 换台/失效时优先重测这两个网关的 0001~0015 序号（1~15 对应 CCTV-1~15）。
_TSFILE = "http://{host}/tsfile/live/{idx:04d}_1.m3u8?key=txiptv&playlive=1&authid=0"
_TSFILE_HOSTS = ["124.165.251.82:85", "222.169.85.8:9901"]

CCTV_TRUSTED_SOURCES = {
    f"CCTV-{i}": [_TSFILE.format(host=h, idx=i) for h in _TSFILE_HOSTS]
    for i in range(1, 16)
}
CCTV_TRUSTED_SOURCES["CCTV-16"] = ["http://183.11.239.36:808/hls/169/index.m3u8"]
