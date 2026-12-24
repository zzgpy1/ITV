#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""代理链路自检（跑在 GitHub Actions 里，采集之前）。

为什么需要：家宽代理出口被打爆时，源站会整批返 503。上一轮 5478 个地址里
3595 个死在 503 上，整轮等于白测，最后只能靠「沿用上一轮」凑数。
这里在采集前花 20 秒把「直连」和「走代理」各测 6 个国内直播源，把结论打出来；
代理明显不可用时写一个 marker 文件，让采集步骤改走直连探测。
"""
import os
import sys
import time
import urllib.request

SOURCES = [
    "https://ali-xwl.cztv.com/live/hangzhouds.m3u8",
    "http://hls.nntv.cn/nnlive/WLSH_24.m3u8",
    "https://satellitepull.cnr.cn/live/wxgshhzs/playlist.m3u8",
    "http://218.13.170.98:9901/tsfile/live/0141_1.m3u8",
    "https://yg.ygbox.de5.net/huya.php?id=11342386",
    "https://stream8.jlntv.cn/hctv/sd/live.m3u8",
]
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
      "Range": "bytes=0-2047"}
TIMEOUT = 8
MARKER = "proxy_unusable"


def probe(url, proxy=None):
    """返回 (状态, 毫秒, 明细)。明细用于定因：
    407 → 代理认证被拒（账号密码与容器不一致）；
    Tunnel connection failed: 407 → 同上，https 目标在 CONNECT 阶段被拒；
    time out / unreachable → 端口映射或防火墙白名单问题。"""
    handlers = [urllib.request.ProxyHandler({"http": proxy, "https": proxy} if proxy else {})]
    opener = urllib.request.build_opener(*handlers)
    start = time.time()
    try:
        with opener.open(urllib.request.Request(url, headers=UA), timeout=TIMEOUT) as r:
            r.read(1024)
            return str(r.status), int((time.time() - start) * 1000), ""
    except Exception as e:
        reason = getattr(e, "reason", None)
        detail = str(reason if reason is not None else e).replace("\n", " ")[:70]
        return type(e).__name__, int((time.time() - start) * 1000), detail


def bad(status):
    return status in ("429", "502", "503", "504") or not status.isdigit()


def main():
    proxy = (os.environ.get("IPTV_PROXY") or "").strip()
    if not proxy:
        print("未配置 IPTV_PROXY，跳过代理自检（采集走 runner 直连）")
        return

    rows = []
    for u in SOURCES:
        d_st, d_ms, d_dt = probe(u)
        p_st, p_ms, p_dt = probe(u, proxy)
        rows.append((u, d_st, d_ms, p_st, p_ms))
        print(f"{d_st:>22s} {d_ms:5d}ms | {p_st:>22s} {p_ms:5d}ms | {u[:72]}")
        if p_dt:
            print(f"{'':>52s}└ 代理侧: {p_dt}")

    proxy_bad = sum(1 for _u, _ds, _dm, ps, _pm in rows if bad(ps))
    direct_ok = sum(1 for _u, ds, _dm, _ps, _pm in rows if ds.isdigit() and int(ds) < 400)
    proxy_ok = sum(1 for _u, _ds, _dm, ps, _pm in rows if ps.isdigit() and int(ps) < 400)
    print(f"\n直连可用 {direct_ok}/{len(rows)}，代理可用 {proxy_ok}/{len(rows)}，代理异常 {proxy_bad}/{len(rows)}")

    if proxy_ok == 0 and direct_ok > 0:
        print("::warning::代理链路上一条都没通，本轮按直连采集（若持续 407，请核对 ITV_PROXY 的账号密码与容器一致）")

    if proxy_bad >= len(rows) * 0.6 and direct_ok > proxy_ok:
        with open(MARKER, "w", encoding="utf-8") as f:
            f.write("1")
        print("::warning::代理链路明显异常（大量 503/429），本次采集的探测阶段将改走直连")
    else:
        if os.path.exists(MARKER):
            os.remove(MARKER)
        print("代理链路正常，探测按原配置走")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # 自检失败不该阻断采集
        print(f"自检异常（已忽略）: {e}", file=sys.stderr)
