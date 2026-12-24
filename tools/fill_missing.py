"""给 config/priority_sources.m3u 里缺源的重点台补源。

rebuild_priority.py 每台最多送检 8 条候选，像 CCTV-2 / CCTV-6 这种冷门台，
前 8 条恰好全是假源时就会被判"没找到真直播源"。本脚本对指定台放宽到全部候选
（不限条数），重新做「可达性 + 直播性」双检，把找到的真直播源追加进保底源文件。

用法：
    python tools/fill_missing.py CCTV-2 CCTV-6
    python tools/fill_missing.py CCTV-2 --push
"""
from __future__ import annotations

import argparse
import re
import sys
import asyncio
import pathlib
import importlib.util

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

spec = importlib.util.spec_from_file_location("rp", ROOT / "tools" / "rebuild_priority.py")
rp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rp)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("channels", nargs="+")
    ap.add_argument("--push", action="store_true")
    ap.add_argument("--max-keep", type=int, default=3)
    args = ap.parse_args()

    from src.blacklist_filter import get_blacklist_filter
    bf = get_blacklist_filter()

    texts = []
    for line in (ROOT / "config" / "subscribe.txt").read_text(encoding="utf-8", errors="ignore").splitlines():
        u = line.strip()
        if not u.startswith("http"):
            continue
        u = rp.mirror_url(u)
        try:
            texts.append(rp.http_get(u).decode("utf-8", "ignore"))
        except Exception as e:
            print(f"  ! 订阅失败 {u[:60]}: {type(e).__name__}")

    pri = ROOT / "config" / "priority_sources.m3u"
    pri_text = pri.read_text(encoding="utf-8", errors="ignore") if pri.exists() else ""
    texts.append(pri_text)

    wanted = {rp.norm_name(c): c for c in args.channels}
    cand: dict[str, list[str]] = {k: [] for k in wanted}
    seen = set()
    for text in texts:
        for raw_name, url in rp.parse_playlist(text):
            n = rp.norm_name(raw_name)
            if n in cand and url not in seen and not bf.is_blacklisted(url):
                seen.add(url)
                cand[n].append(url)

    for k, v in cand.items():
        print(f"① {k}: 候选 {len(v)} 条（不加条数上限）")

    found: dict[str, list[str]] = {}
    for name, urls in cand.items():
        if not urls:
            print(f"   {name} 没有任何候选")
            continue
        ok = set(asyncio.run(rp.reachable(urls)))
        print(f"   可达 {len(ok)} 条")
        if not ok:
            continue
        live = asyncio.run(rp.filter_live(sorted(ok), wait=rp.LIVE_WAIT, concurrency=rp.CONCURRENCY))
        print(f"   真直播 {len(live)} 条: {live[:2]}")
        if live:
            found[name] = live[:args.max_keep]

    if not found:
        print("没补到任何真直播源（这些台当前订阅里确实没有可用的直播地址）")
        return

    # 追加/替换到保底源文件
    kept_lines = []
    skip_names = set(found)
    i = 0
    lines = pri_text.splitlines()
    while i < len(lines):
        line = lines[i]
        m = re.search(r",(.+)$", line) if line.startswith("#EXTINF") else None
        if m and rp.norm_name(m.group(1).strip()) in skip_names:
            # 整段跳过（EXTINF + 其地址行）
            i += 1
            while i < len(lines) and lines[i].strip() and not lines[i].startswith("#"):
                i += 1
            continue
        kept_lines.append(line)
        i += 1

    for name, urls in found.items():
        kept_lines.append(f'#EXTINF:-1 group-title="{rp.group_of(name)}",{name}')
        kept_lines.extend(urls)

    out = "\n".join(kept_lines).rstrip() + "\n"
    pri.write_text(out, encoding="utf-8", newline="\n")
    print(f"② 已更新 {pri}，补进 {list(found)}")

    if args.push:
        import base64
        import json
        import urllib.request
        spec2 = importlib.util.spec_from_file_location("rs", ROOT / "tools" / "rebuild_seed.py")
        rs = importlib.util.module_from_spec(spec2)
        spec2.loader.exec_module(rs)
        token = rs.find_token()
        body = {"message": f"chore: 补齐重点台保底源 {list(found)}", "branch": "main",
                "content": base64.b64encode(pri.read_bytes()).decode()}
        try:
            cur = json.loads(rp.http_get(
                f"https://api.github.com/repos/{rp.REPO}/contents/config/priority_sources.m3u?ref=main",
                timeout=60).decode())
            body["sha"] = cur["sha"]
        except Exception:
            pass
        req = urllib.request.Request(
            f"https://api.github.com/repos/{rp.REPO}/contents/config/priority_sources.m3u",
            data=json.dumps(body).encode(), method="PUT")
        for k, v in {"Authorization": "Bearer " + token, "User-Agent": "itv",
                     "Accept": "application/vnd.github+json",
                     "Content-Type": "application/json"}.items():
            req.add_header(k, v)
        with urllib.request.urlopen(req, timeout=120) as r:
            print("③ 已推送:", json.loads(r.read())["content"]["sha"][:8])


if __name__ == "__main__":
    main()
