#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
本地可播性体检（跑在你自己电脑 / NAS 上，用你的网络判断，而不是 GitHub 的机房）

用法：
    python tools/check_playable.py                     # 默认检查 output/tv.m3u
    python tools/check_playable.py 某个文件.m3u
    python tools/check_playable.py https://.../tv.m3u  # 直接检查线上地址

输出：
    output/tv_local.m3u   只保留你这边真的能播的频道
    output/tv_local.txt   频道名,URL
    output/check_report.txt 每个频道的结果

判定标准（比线上那套更接近真实播放）：
    1. 播放列表能拉到；
    2. 顺着 m3u8 往下钻最多 2 层；
    3. 真正拉到一个分片，且分片不是网页、不是又一个 m3u8。
"""
import concurrent.futures
import os
import re
import sys
import time
import urllib.parse
import urllib.request

UA = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept": "*/*",
}
TIMEOUT = 8
WORKERS = 16
DEFAULT_SOURCE = os.path.join("output", "tv.m3u")


def fetch(url, rng=None, timeout=TIMEOUT):
    headers = dict(UA)
    if rng:
        headers["Range"] = rng
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.status, resp.headers.get("content-type", ""), resp.read(8192)


def check_hls(url, depth=0, playlist=None):
    """返回 (可播, 说明)"""
    try:
        if playlist is None:
            status, ctype, body = fetch(url)
            if status not in (200, 206):
                return False, f"playlist HTTP {status}"
        else:
            body = playlist
        text = body.decode("utf-8", "replace")
        head = text.lstrip()[:200].lower()
        if head.startswith("<!doctype") or "<html" in head:
            return False, "返回网页"
        if not text.lstrip().startswith("#EXTM3U"):
            # 不是 HLS：直接当裸流，能拉到二进制就算可播
            binary = body[:1] not in (b"<", b"") and body[:7] != b"#EXTM3U"
            return (True, "裸流") if binary else (False, "内容不是流")
        refs = [ln.strip() for ln in text.splitlines()
                if ln.strip() and not ln.strip().startswith("#")]
        if not refs:
            return False, "播放列表为空"
        first = refs[0] if refs[0].startswith("http") else urllib.parse.urljoin(url, refs[0])
        status, ctype, seg = fetch(first)
        if status not in (200, 206):
            return False, f"分片 HTTP {status}"
        if not seg:
            return False, "分片为空"
        body_l = seg.lstrip()
        if body_l[:7] == b"#EXTM3U":
            if depth >= 2:
                return False, "嵌套播放列表过深"
            return check_hls(first, depth + 1, seg)
        if body_l[:1] == b"<" or b"<html" in body_l[:200].lower():
            return False, "分片是网页"
        return True, f"OK {ctype or 'binary'} {len(seg)}B"
    except Exception as e:
        return False, f"{type(e).__name__}: {str(e)[:60]}"


def load_entries(src):
    if src.startswith("http://") or src.startswith("https://"):
        _, _, raw = fetch(src, timeout=20)
        text = raw.decode("utf-8", "replace")
    else:
        with open(src, encoding="utf-8", errors="replace") as f:
            text = f.read()
    lines = text.splitlines()
    entries = []
    if any(ln.startswith("#EXTINF") for ln in lines):
        for i, ln in enumerate(lines):
            if not ln.startswith("#EXTINF"):
                continue
            name = ln.split(",")[-1].strip() or f"频道{len(entries)+1}"
            url = ""
            for j in range(i + 1, min(i + 4, len(lines))):
                if lines[j].startswith("#"):
                    continue
                url = lines[j].strip()
                break
            if url.startswith("http"):
                entries.append((name, url))
    else:
        for ln in lines:
            ln = ln.strip()
            if not ln or ln.startswith("#") or ",#genre#" in ln or ln.endswith(",#genre#"):
                continue
            if "," in ln:
                name, url = ln.split(",", 1)
                if url.strip().startswith("http"):
                    entries.append((name.strip(), url.strip()))
    return entries


def main():
    src = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_SOURCE
    if not src.startswith("http") and not os.path.exists(src):
        print(f"找不到 {src}，请先跑一轮采集，或把线上 tv.m3u 地址当参数传进来")
        return 1
    entries = load_entries(src)
    print(f"待检 {len(entries)} 个频道（来自 {src}），并发 {WORKERS}，超时 {TIMEOUT}s\n")

    results = []
    start = time.time()
    with concurrent.futures.ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futures = {pool.submit(check_hls, u): (n, u) for n, u in entries}
        for idx, fut in enumerate(concurrent.futures.as_completed(futures), 1):
            name, url = futures[fut]
            ok, msg = fut.result()
            results.append((name, url, ok, msg))
            if idx % 20 == 0 or idx == len(entries):
                print(f"  进度 {idx}/{len(entries)}  可播 {sum(1 for r in results if r[2])}")

    ok_list = [(n, u) for n, u, ok, _ in results if ok]
    os.makedirs("output", exist_ok=True)
    with open(os.path.join("output", "tv_local.m3u"), "w", encoding="utf-8") as f:
        f.write("#EXTM3U\n")
        for name, url in ok_list:
            f.write(f'#EXTINF:-1,{name}\n{url}\n')
    with open(os.path.join("output", "tv_local.txt"), "w", encoding="utf-8") as f:
        for name, url in ok_list:
            f.write(f"{name},{url}\n")
    with open(os.path.join("output", "check_report.txt"), "w", encoding="utf-8") as f:
        for name, url, ok, msg in sorted(results, key=lambda r: (not r[2], r[0])):
            f.write(f"[{'OK ' if ok else 'BAD'}] {name}\t{url}\t{msg}\n")

    print(f"\n完成，用时 {time.time()-start:.1f}s")
    print(f"可播 {len(ok_list)} / {len(entries)}")
    print("明细见 output/check_report.txt；可用清单见 output/tv_local.m3u")

    # 按分组统计一下，方便一眼看出哪类惨
    groups = {}
    for name, url, ok, _ in results:
        key = "央视" if "CCTV" in name.upper() or "央视" in name else (
            "卫视" if "卫视" in name else "其他")
        g = groups.setdefault(key, [0, 0])
        g[1] += 1
        if ok:
            g[0] += 1
    for k, (a, b) in groups.items():
        print(f"  {k}: {a}/{b} 可播")
    return 0


if __name__ == "__main__":
    sys.exit(main())
