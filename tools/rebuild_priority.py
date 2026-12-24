"""重建 config/priority_sources.m3u —— 央视 / 卫视 / 港澳台 的「真直播」保底源。

为什么要重建：
    原来的保底源是靠「能拉到 m3u8」筛出来的，里面混着一批假源：
      - cdn5.163189.xyz 的 cctv1/3/4/9/12/14/16/17：playlist 序列十几秒不动，点开一直转圈
      - cdn.metvbox.stream 的 cctv8/10/11/15：同样是假活流
      - p2.bdstatic.com 的百度直播流：带 ENDLIST，内容是一段春晚录像
    这些源被 _merge_priority 置顶后，会一直污染央视频道。本脚本改成
    「可达性 + 直播性」双重判定，只留真直播。

用法（必须在能直连国内源的网络下跑，GitHub runner 在境外测不了）：
    python tools/rebuild_priority.py            # 只生成，不推送
    python tools/rebuild_priority.py --push     # 生成并推送
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import json
import pathlib
import re
import sys
import urllib.request

REPO = "zzgpy1/ITV"
ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from src.live_check import filter_live  # noqa: E402

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 Chrome/120 Safari/537.36"}
TIMEOUT = 8
CONCURRENCY = 32
MAX_CAND_PER_CHANNEL = 8
MAX_KEEP_PER_CHANNEL = 3
LIVE_WAIT = 6.0

CCTV_GROUP = "📺央视频道"
WS_GROUP = "📺卫视频道"
HK_GROUP = "🌏港澳台频道"

# CCTV-1 / CCTV1 / 央视一套 之类归一到 CCTV-1
CCTV_ALIAS = {
    "央视一套": "CCTV-1", "央视二套": "CCTV-2", "央视三套": "CCTV-3", "央视四套": "CCTV-4",
    "央视五套": "CCTV-5", "央视六套": "CCTV-6", "央视七套": "CCTV-7", "央视八套": "CCTV-8",
    "央视九套": "CCTV-9", "央视十套": "CCTV-10", "央视十一套": "CCTV-11", "央视十二套": "CCTV-12",
    "央视十三套": "CCTV-13", "央视十四套": "CCTV-14", "央视十五套": "CCTV-15",
    "央视十六套": "CCTV-16", "央视十七套": "CCTV-17",
}
HK_KEYS = ("凤凰", "TVB", "翡翠", "明珠", "东森", "中天", "三立", "民视", "台视", "华视",
           "中视", "澳门", "香港", "Viu", "Now", "无线", "寰宇", "美亚", "天映", "龙祥",
           "靖天", "公视", "八大", "纬来", "卫视中文", "星空")


def norm_name(raw: str) -> str:
    n = re.sub(r"\s+", "", raw)
    n = re.sub(r"[（(].*?[)）]", "", n)          # 去掉 (1080p) 这类后缀
    # 注意：这里不能剥 4K/8K —— 它们是频道本身的区分信息（CCTV-4K 不是 CCTV-4）
    suffix = re.compile(r"(高清|超清|标清|蓝光|HD|FHD|UHD|HEVC|H\.?26[45])$", re.I)
    for _ in range(3):                           # "CCTV-4K超高清" 要连剥两次
        nn = suffix.sub("", n)
        if nn == n:
            break
        n = nn
    if n in CCTV_ALIAS:
        return CCTV_ALIAS[n]
    m = re.match(r"^CCTV-?(4|8)K(.*)$", n, re.I)
    if m:
        return f"CCTV-{m.group(1)}K"
    m = re.match(r"^CCTV-?(\d{1,2})(\+|P)?(.*)$", n, re.I)
    if m:
        base = f"CCTV-{int(m.group(1))}"
        if m.group(2):
            base += "+"
        tail = m.group(3)
        if tail in ("4K", "8K", "4k", "8k"):
            base += tail.upper()
        elif tail in ("欧洲", "美洲"):
            base += tail
        return base
    return n


def group_of(name: str) -> str | None:
    if name.startswith("CCTV"):
        return CCTV_GROUP
    if name.endswith("卫视") and len(name) <= 8:
        return WS_GROUP
    if any(k.lower() in name.lower() for k in HK_KEYS):
        return HK_GROUP
    return None


def http_get(url: str, timeout: int = 45) -> bytes:
    req = urllib.request.Request(url, headers=UA)
    return urllib.request.urlopen(req, timeout=timeout).read()


def parse_playlist(text: str):
    out, cur = [], None
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("#EXTINF"):
            m = re.search(r",(.+)$", line)
            cur = m.group(1).strip() if m else ""
        elif line and not line.startswith("#") and cur:
            out.append((cur, line))
            cur = None
        elif line and not line.startswith("#") and not cur:
            pass
    return out


async def probe_ok(session, sem, url):
    async with sem:
        try:
            async with session.get(url, timeout=TIMEOUT) as r:
                if r.status >= 400:
                    return None
                body = await r.content.read(4096)
                head = body[:400].lower()
                if b"<html" in head:
                    return None
                if body[:7] == b"#EXTM3U" or body[:3] == b"FLV" or len(body) > 800:
                    return url
        except Exception:
            return None
    return None


async def reachable(urls):
    import aiohttp
    sem = asyncio.Semaphore(CONCURRENCY)
    conn = aiohttp.TCPConnector(limit=CONCURRENCY, ssl=False, force_close=True)
    async with aiohttp.ClientSession(connector=conn, headers=UA) as s:
        res = await asyncio.gather(*[probe_ok(s, sem, u) for u in urls])
    return [u for u in res if u]


def mirror_url(u: str) -> str:
    """把 raw.githubusercontent.com 换成 jsdelivr 的 /gh/ 形式（本机直连 raw 常被重置）。

    注意路径必须是 /gh/user/repo@branch/path，少了 gh/ 前缀 jsdelivr 一律 404/HTTPError。
    """
    m = re.match(r"https?://raw\.githubusercontent\.com/([^/]+)/([^/]+)/(.+)$", u)
    if not m:
        return u
    user, repo, rest = m.groups()
    rest = re.sub(r"^refs/heads/", "", rest)
    if "/" in rest:
        branch, path = rest.split("/", 1)
        return f"https://cdn.jsdelivr.net/gh/{user}/{repo}@{branch}/{path}"
    return u


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--push", action="store_true")
    args = ap.parse_args()

    from src.blacklist_filter import get_blacklist_filter
    bf = get_blacklist_filter()

    # ① 候选：现有保底源 + 全部上游订阅
    sources = []
    pri = ROOT / "config" / "priority_sources.m3u"
    if pri.exists():
        sources.append(("已有保底源", pri.read_text(encoding="utf-8", errors="ignore")))
    sub = ROOT / "config" / "subscribe.txt"
    for line in sub.read_text(encoding="utf-8", errors="ignore").splitlines():
        u = line.strip()
        if not u.startswith("http"):
            continue
        u = mirror_url(u)
        try:
            sources.append((u.split("/")[-1][:28], http_get(u).decode("utf-8", "ignore")))
        except Exception as e:
            print(f"  ! 订阅失败 {u[:70]}: {type(e).__name__}")

    cand: dict[str, list[str]] = {}
    seen = set()
    for tag, text in sources:
        for raw_name, url in parse_playlist(text):
            if not url.startswith("http") or url in seen:
                continue
            name = norm_name(raw_name)
            if not group_of(name):
                continue
            if bf.is_blacklisted(url):
                continue
            seen.add(url)
            cand.setdefault(name, []).append(url)

    print(f"① 候选台 {len(cand)} 个，地址 {len(seen)} 条")
    if not cand:
        raise SystemExit("没有候选，放弃")

    # ② 可达性
    plan = {k: v[:MAX_CAND_PER_CHANNEL] for k, v in cand.items()}
    flat = [u for v in plan.values() for u in v]
    print(f"② 可达性实测 {len(flat)} 条，并发 {CONCURRENCY}")
    ok_urls = set(asyncio.run(reachable(flat)))
    print(f"   可达 {len(ok_urls)} 条")

    # ③ 直播性
    print(f"③ 直播性复检（隔 {LIVE_WAIT}s 复查序列）")
    live = set(asyncio.run(filter_live(sorted(ok_urls), wait=LIVE_WAIT, concurrency=CONCURRENCY)))
    print(f"   真直播 {len(live)} 条（剔除回放/假活流 {len(ok_urls) - len(live)} 条）")

    final: dict[str, list[str]] = {}
    for k, v in plan.items():
        keep = [u for u in v if u in live][:MAX_KEEP_PER_CHANNEL]
        if keep:
            final[k] = keep

    order = {CCTV_GROUP: 0, WS_GROUP: 1, HK_GROUP: 2}
    lines = ["#EXTM3U",
             "# 央视 / 卫视 / 港澳台 重点台保底源",
             "# 由 tools/rebuild_priority.py 在国内网络生成：可达性 + 直播性双检，只留真直播",
             "# 回放（ENDLIST）、序列不推进的假活流、点播 CDN 均在生成时剔除"]
    for name in sorted(final, key=lambda n: (order[group_of(n)], n)):
        lines.append(f'#EXTINF:-1 group-title="{group_of(name)}",{name}')
        lines.extend(final[name])
    out = ROOT / "config" / "priority_sources.m3u"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    n_urls = sum(len(v) for v in final.values())
    print(f"④ 已写入 {out}（{len(final)} 台 / {n_urls} 条）")

    missing = [k for k in ("CCTV-1", "CCTV-2", "CCTV-5", "CCTV-6", "CCTV-13") if k not in final]
    if missing:
        print(f"   ⚠️ 这些重点台没找到真直播源：{missing}")

    if not args.push:
        print("完成（未推送；加 --push 上传）")
        return

    import importlib.util
    spec = importlib.util.spec_from_file_location("rs", ROOT / "tools" / "rebuild_seed.py")
    rs = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rs)
    token = rs.find_token()
    body = {
        "message": f"chore: 重建重点台保底源（真直播 {len(final)} 台 / {n_urls} 条）",
        "branch": "main",
        "content": base64.b64encode(out.read_bytes()).decode(),
    }
    try:
        cur = json.loads(http_get(
            f"https://api.github.com/repos/{REPO}/contents/config/priority_sources.m3u?ref=main",
            timeout=60, ).decode())
        body["sha"] = cur["sha"]
    except Exception:
        pass
    req = urllib.request.Request(
        f"https://api.github.com/repos/{REPO}/contents/config/priority_sources.m3u",
        data=json.dumps(body).encode(), method="PUT")
    for k, v in {"Authorization": "Bearer " + token, "User-Agent": "itv",
                 "Accept": "application/vnd.github+json",
                 "Content-Type": "application/json"}.items():
        req.add_header(k, v)
    with urllib.request.urlopen(req, timeout=120) as r:
        print("⑤ 已推送 priority_sources.m3u:", json.loads(r.read())["content"]["sha"][:8])


if __name__ == "__main__":
    main()
