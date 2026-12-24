"""判断一条 IPTV 源到底是「实时直播」，还是「点播/回放/卡死的假活流」。

为什么需要这个模块：
    只判断「能拉到 m3u8」是不够的。实测发现三类假源都能通过普通的可达性探测：
    1. 回放录像：m3u8 带 #EXT-X-ENDLIST / #EXT-X-PLAYLIST-TYPE:VOD，
       片子播完就固定不变了。线上 CCTV-2 挂的百度直播流就是一段春晚录像。
    2. 卡死的假活流：playlist 能打开、状态码 200，但 #EXT-X-MEDIA-SEQUENCE
       和分片列表十几秒都不动一下，播放器只会转圈。
    3. 聚合站的伪频道：地址看着是 cctv1，实际内容跟台标无关。
    前两类靠本模块判定，第三类靠域名黑名单（config/blacklist.txt）拦。

判定标准（HLS）：
    - ENDLIST / PLAYLIST-TYPE:VOD  → 回放，判假
    - 隔 wait 秒再拉一次，MEDIA-SEQUENCE 或分片列表有变化 → 实时直播
    - 两次完全一致 → 卡死，判假
"""
from __future__ import annotations

import asyncio
import re

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 Chrome/120 Safari/537.36"}

_SEQ_RE = re.compile(r"#EXT-X-MEDIA-SEQUENCE:\s*(\d+)")
_SEG_RE = re.compile(r"^(?!#)(\S+\.(?:ts|m4s|mp4|aac|cmfv))\s*$", re.M | re.I)


def _first_variant(text: str, base: str) -> str | None:
    lines = [x.strip() for x in text.splitlines() if x.strip()]
    for i, line in enumerate(lines):
        if line.startswith("#EXT-X-STREAM-INF"):
            for nxt in lines[i + 1:]:
                if nxt.startswith("#"):
                    continue
                if nxt.startswith("http"):
                    return nxt
                m = re.match(r"(https?://[^/]+)(/.*)", base)
                return (m.group(1) + "/" if m else base) + nxt.lstrip("/")
    return None


def _looks_like_text(txt: str) -> bool:
    """短、几乎全是可打印字符 → 是提示页，不是流。

    有些转载站/地域限制网关会回 HTTP 200，正文只有一句
    "this content is not available in your area, thanks."，
    前面所有闸门都判它「能播」，点开却是黑屏加一行字。
    """
    if not txt:
        return False
    sample = txt[:512]
    printable = sum(1 for c in sample if c.isprintable() or c in "\r\n\t")
    return printable / max(1, len(sample)) > 0.95


async def _get(session, url, timeout=10):
    async with session.get(url, timeout=timeout) as r:
        body = await r.read()
        return r.status, body.decode("utf-8", "ignore"), str(r.url)


async def judge(session, url: str, wait: float = 6.0, timeout: float = 10.0):
    """返回 (是否实时直播, 判定说明)。"""
    try:
        st, txt, final = await _get(session, url, timeout)
        if st >= 400:
            return False, f"HTTP{st}"
        head = txt.lstrip()
        if not head.startswith("#EXTM3U"):
            if head.startswith("<"):
                return False, "错误页"
            if len(txt) < 512 and _looks_like_text(txt):
                return False, "文本提示页"
            # 直连 TS / FLV：没有 playlist 语义，交给 ffmpeg 那一层去判，
            # 这里不否决，避免把正常的裸流误杀
            return True, "非HLS裸流"
        if "#EXT-X-STREAM-INF" in txt:
            sub = _first_variant(txt, final)
            if not sub:
                return False, "master无子清单"
            st2, txt, final = await _get(session, sub, timeout)
            if st2 >= 400:
                return False, f"子清单HTTP{st2}"

        if "#EXT-X-ENDLIST" in txt:
            return False, "回放(ENDLIST)"
        if "#EXT-X-PLAYLIST-TYPE:VOD" in txt:
            return False, "点播(VOD)"

        seq1 = _SEQ_RE.search(txt)
        segs1 = _SEG_RE.findall(txt)
        # 关键：等待时间必须跟着分片时长走。
        # 央视频道很多流是 10 秒一片，死等 6 秒再拉，playlist 根本来不及更新，
        # 会把正常直播判成"序列不推进"。按 TARGETDURATION + 3 秒等，才判得准。
        td = re.search(r"#EXT-X-TARGETDURATION:\s*(\d+)", txt)
        wait_eff = max(wait, (int(td.group(1)) + 3) if td else wait)
        await asyncio.sleep(wait_eff)
        st3, txt2, _ = await _get(session, final, timeout)
        if st3 >= 400:
            return False, f"复检HTTP{st3}"
        seq2 = _SEQ_RE.search(txt2)
        segs2 = _SEG_RE.findall(txt2)
        if (seq1.group(1) if seq1 else None) != (seq2.group(1) if seq2 else None) or segs1 != segs2:
            return True, "实时直播"
        return False, "序列不推进(假活流)"
    except asyncio.TimeoutError:
        return False, "超时"
    except Exception as e:  # noqa: BLE001
        return False, f"异常:{type(e).__name__}"


async def filter_live(urls, wait: float = 6.0, timeout: float = 10.0, concurrency: int = 24):
    """并发筛掉回放/假活流，返回保留下来的 URL 列表（保持原顺序）。"""
    import aiohttp

    if not urls:
        return []
    sem = asyncio.Semaphore(concurrency)
    conn = aiohttp.TCPConnector(limit=concurrency, ssl=False, force_close=True)

    async def one(s, u):
        async with sem:
            ok, _ = await judge(s, u, wait, timeout)
            return u, ok

    async with aiohttp.ClientSession(connector=conn, headers=UA) as s:
        res = await asyncio.gather(*[one(s, u) for u in urls])
    keep = {u for u, ok in res if ok}
    return [u for u in urls if u in keep]
