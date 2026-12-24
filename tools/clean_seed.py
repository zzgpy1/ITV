"""按当前黑名单过滤 seed.m3u：命中黑名单的地址整条剔除，台名无剩余地址的整台删掉。

用法：python tools\clean_seed.py            # 只统计
      python tools\clean_seed.py --write    # 就地改写
"""
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SEED = os.path.join(ROOT, "config", "seed.m3u")
BL = os.path.join(ROOT, "config", "blacklist.txt")

pats = [l.strip() for l in open(BL, encoding="utf-8") if l.strip() and not l.strip().startswith("#")]
comp = [re.compile(p) for p in pats]


def blocked(u: str) -> str:
    for p, c in zip(pats, comp):
        if c.search(u):
            return p
    return ""


lines = open(SEED, encoding="utf-8").read().splitlines()
head, chans = [], []
cur = None
for line in lines:
    s = line.strip()
    if s.startswith("#EXTM3U") or s.startswith("# Generated") or s.startswith("# Total") or s.startswith("# NOTE"):
        head.append(line)
    elif s.startswith("#EXTINF"):
        m = re.search(r",(.+)$", s)
        cur = {"extinf": line, "name": m.group(1).strip() if m else "", "urls": []}
        chans.append(cur)
    elif s.startswith("http") and cur is not None:
        cur["urls"].append(s)

kept, killed, dead_ch = [], [], []
for ch in chans:
    good = [u for u in ch["urls"] if not blocked(u)]
    if not ch["urls"]:
        continue
    if not good:
        dead_ch.append(ch["name"])
        continue
    if len(good) != len(ch["urls"]):
        killed.append((ch["name"], len(ch["urls"]) - len(good)))
    ch["urls"] = good
    kept.append(ch)

print(f"seed 原 {len(chans)} 台 / {sum(len(c['urls']) for c in chans) if False else ''}")
print(f"保留 {len(kept)} 台，整台剔除 {len(dead_ch)} 台，被剔地址涉及 {len(killed)} 台")
for n in dead_ch:
    print("  删台:", n)

if "--write" in sys.argv:
    out = head[:]
    out.append("")
    for ch in kept:
        out.append(ch["extinf"])
        out.extend(ch["urls"])
    open(SEED, "w", encoding="utf-8").write("\n".join(out) + "\n")
    print("已写回", SEED)
