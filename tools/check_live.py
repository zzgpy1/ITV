"""用 src/live_check 判定一份清单里的频道是否真直播（支持 --filter）。"""
import argparse
import asyncio
import re
import sys
import pathlib
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from src.live_check import judge  # noqa: E402

UA = {"User-Agent": "Mozilla/5.0"}
import aiohttp  # noqa: E402


def load(src):
    if src.startswith("http"):
        return urllib.request.urlopen(urllib.request.Request(src, headers=UA), timeout=45).read().decode("utf-8", "ignore")
    return open(src, encoding="utf-8", errors="ignore").read()


def parse(text):
    out, cur = [], None
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("#EXTINF"):
            m = re.search(r",(.+)$", line)
            cur = m.group(1).strip() if m else ""
        elif line and not line.startswith("#") and cur:
            out.append((cur, line))
            cur = None
    return out


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("source")
    ap.add_argument("--filter", default="")
    args = ap.parse_args()
    pairs = parse(load(args.source))
    if args.filter:
        pairs = [(n, u) for n, u in pairs if args.filter.lower() in n.lower()]
    print(f"待检 {len(pairs)} 条\n")
    conn = aiohttp.TCPConnector(limit=12, ssl=False)
    async with aiohttp.ClientSession(connector=conn, headers=UA) as s:
        res = await asyncio.gather(*[judge(s, u) for _, u in pairs])
    ok = 0
    for (n, u), (live, why) in zip(pairs, res):
        print(f"{'✅' if live else '❌'} {n:18s} {why}")
        if live:
            ok += 1
        else:
            print(f"      {u[:110]}")
    print(f"\n合计 {len(pairs)}，真直播 {ok}，有问题 {len(pairs)-ok}")


asyncio.run(main())
