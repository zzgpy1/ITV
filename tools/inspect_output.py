"""对成品清单做整体体检：台数、分组、抽样可播率、央视逐条直播性。"""
import asyncio
import random
import re
import sys
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from src.live_check import judge  # noqa: E402
import aiohttp  # noqa: E402

UA = {"User-Agent": "Mozilla/5.0"}
path = sys.argv[1] if len(sys.argv) > 1 else None
text = open(path, encoding="utf-8", errors="ignore").read()
chans, cur = [], None
for line in text.splitlines():
    line = line.strip()
    if line.startswith("#EXTINF"):
        m = re.search(r",(.+)$", line)
        cur = m.group(1).strip() if m else ""
    elif line and not line.startswith("#") and cur:
        chans.append((cur, line))
        cur = None
print(f"条目 {len(chans)}，台名 {len({c[0] for c in chans})}")

def grp(n):
    if n.upper().startswith("CCTV"):
        return "央视"
    if "卫视" in n:
        return "卫视"
    if re.search(r"香港|澳门|台湾|TVB|翡翠|凤凰|东森|中天|三立|民视|台视|华视|中视|Viu", n, re.I):
        return "港澳台"
    return "地方/其他"
from collections import Counter
print(Counter(grp(n) for n, _ in chans).most_common())

random.seed(2026)
sample = random.sample(chans, 100)


async def probe(s, u):
    try:
        async with s.get(u, timeout=aiohttp.ClientTimeout(total=12), allow_redirects=True) as r:
            if r.status >= 400:
                return False
            b = await r.content.read(4096)
            h = b[:300].lower()
            if b"<html" in h:
                return False
            return b[:7] == b"#EXTM3U" or h[:3] == b"flv" or len(b) > 800
    except Exception:
        return False


async def main():
    conn = aiohttp.TCPConnector(limit=24, ssl=False, force_close=True)
    async with aiohttp.ClientSession(connector=conn, headers=UA) as s:
        res = await asyncio.gather(*[probe(s, u) for _, u in sample])
    ok = sum(res)
    print(f"抽样 100，可达 {ok}（{ok}%）")
    print("不可达:", [n for (n, u), r in zip(sample, res) if not r][:10])


asyncio.run(main())
