# -*- coding: utf-8 -*-
"""重建 config/seed.m3u（历史兜底种子）。

为什么要单独有这个脚本：
  云端 GitHub Actions 的 runner 在境外，探国内省级 CDN（cztv / hebyun / jlntv 等）
  大面积失败，种子里的省级源永远"实测不通过"。如果种子一直是老文件，
  超过 seed_max_age_days（10 天）就失效，主清单会再次缩水。
  所以定期在**国内网络**上重跑一遍：拿当前线上成品 + 上游候选，本机真拉流验证，
  只留能播的写进 seed.m3u，传上去让云端继续用。

跑法（国内网络 / 家宽）：
  python tools/rebuild_seed.py              # 只生成，不推送，打印统计
  python tools/rebuild_seed.py --push       # 生成并推送 config/seed.m3u
  python tools/rebuild_seed.py --push --trigger   # 推完顺手触发一轮工作流

token 来源优先级：环境变量 GITHUB_TOKEN → 桌面 ITV-main 下的 gh_*.py。
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import datetime as dt
import json
import os
import pathlib
import re
import sys
import urllib.request

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

REPO = "zzgpy1/ITV"
SITE = "https://itv.19860519.xyz/output/"
ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from src.live_check import filter_live  # noqa: E402

# 直播性复检：隔 6 秒再拉一次 playlist，比较 MEDIA-SEQUENCE / 分片列表
LIVE_WAIT = 6.0
LIVE_TIMEOUT = 10.0
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36"}
TIMEOUT = 8
CONCURRENCY = 40
MAX_PER_CHANNEL = 3
MAX_CAND = 6

# 短时效签名地址：streamid/livekey/jsbt 这类参数几小时就换一次，
# 今天实测通、明天点开就是 503 unauthorized。实测里 live.264788.xyz 这种
# 一批 36 条地址一小时内集体失效，把种子台数看着很多、点开一大半播不了。
# 处理原则：稳定地址优先且占满名额；某台只有签名源时才留 1 条兜底。
SIGNED_RE = re.compile(
    r"(streamid=|livekey=|expires?=|expiretime=|token=|auth=|sign=|signature="
    r"|wssecret|wstime|jsbt=|jsbk=|md5=|/status/|\?t=\d|&t=\d{9}|&e=\d{9})",
    re.I,
)


def stable_first(urls):
    """稳定性排序：不带时效签名的地址排前面，签名地址沉底。"""
    stable = [u for u in urls if not SIGNED_RE.search(u)]
    signed = [u for u in urls if SIGNED_RE.search(u)]
    return stable + signed


def find_token() -> str:
    tok = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if tok:
        return tok.strip()
    for base in (pathlib.Path.home() / "Desktop" / "ITV-main",
                 pathlib.Path(r"C:\Users\17338\Desktop\ITV-main")):
        if not base.exists():
            continue
        for p in base.glob("gh_*.py"):
            for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
                if line.startswith("TOKEN") and "github_pat_" in line:
                    m = re.search(r'"(github_pat_[^"]+)"', line)
                    if m:
                        return m.group(1)
    raise SystemExit("找不到 GitHub token：请设置环境变量 GITHUB_TOKEN，或保留桌面 ITV-main/gh_*.py")


def http_get(url: str, timeout: int = 40, token: str = "") -> bytes:
    req = urllib.request.Request(url, headers=dict(UA))
    if token:
        req.add_header("Authorization", "Bearer " + token)
        req.add_header("Accept", "application/vnd.github+json")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def via_cdn(u: str) -> str:
    """raw.githubusercontent 本机常被重置，转 jsdelivr。

    subscribe.txt 里有三种写法，都要吃得住，否则分支名会被当成路径：
        /user/repo/main/path
        /user/repo/master/path
        /user/repo/refs/heads/main/path
    """
    m = re.match(r"https?://raw\.githubusercontent\.com/([^/]+)/([^/]+)/(.+)", u)
    if not m:
        return u
    user, repo, rest = m.groups()
    rest = re.sub(r"^refs/heads/", "", rest)
    if "/" not in rest:
        return u
    branch, path = rest.split("/", 1)
    return f"https://cdn.jsdelivr.net/gh/{user}/{repo}@{branch}/{path}"


def parse_playlist(text: str):
    """返回 [(台名, 地址), ...]，兼容 m3u 与 txt(#genre# / 行内逗号)。"""
    out, cur = [], None
    for raw in text.splitlines():
        s = raw.strip()
        if not s:
            continue
        if s.startswith("#EXTINF"):
            cur = s.split(",")[-1].strip()
        elif s.startswith(("rtmp://", "rtsp://")):
            continue
        elif s.startswith(("http://", "https://")):
            if cur:
                out.append((cur, s))
                cur = None
        elif "," in s and "://" in s:
            nm, u = s.split(",", 1)
            if u.strip().startswith("http"):
                out.append((nm.strip(), u.strip()))
    return out


def load_blacklist():
    """复用仓库里的黑名单规则，避免把垃圾站写进种子。"""
    sys.path.insert(0, str(ROOT))
    try:
        from src.blacklist_filter import get_blacklist_filter
        return get_blacklist_filter()
    except Exception as e:
        print(f"  ! 黑名单未加载（{e}），跳过过滤")
        return None


async def probe(session, sem, url):
    async with sem:
        try:
            async with session.get(url, headers={**UA, "Range": "bytes=0-4095"},
                                   timeout=__import__("aiohttp").ClientTimeout(total=TIMEOUT)) as r:
                if r.status >= 400:
                    return None
                body = await r.content.read(4096)
                head = body[:400].lower()
                if b"<html" in head or head[:2] == b"<!":
                    return None
                if body[:7] == b"#EXTM3U" or body[:3] == b"FLV" or len(body) > 800:
                    return url
        except Exception:
            return None
    return None


async def build(candidates):
    import aiohttp
    # Windows 上大量连接被对端重置时，proactor 会把 ConnectionResetError 打到 stderr，
    # 属于正常噪音（探测失败的地址），静默掉免得淹没统计输出
    asyncio.get_running_loop().set_exception_handler(lambda loop, ctx: None)
    sem = asyncio.Semaphore(CONCURRENCY)
    conn = aiohttp.TCPConnector(limit=CONCURRENCY, ssl=False, force_close=True)
    jobs = []
    async with aiohttp.ClientSession(connector=conn) as s:
        for name, urls in candidates.items():
            for u in stable_first(urls)[:MAX_CAND]:
                jobs.append((name, asyncio.ensure_future(probe(s, sem, u))))
        good = {}
        for name, fut in jobs:
            r = await fut
            if r and r not in good.setdefault(name, []):
                good[name].append(r)
    picked, only_signed = {}, 0
    for k, v in good.items():
        stable = [u for u in v if not SIGNED_RE.search(u)]
        signed = [u for u in v if SIGNED_RE.search(u)]
        pick = stable[:MAX_PER_CHANNEL]
        if not pick and signed:
            pick = signed[:1]
            only_signed += 1
        if pick:
            picked[k] = pick
    if only_signed:
        print(f"   其中 {only_signed} 台只剩短时效签名源，各留 1 条兜底（过几小时可能失效）")
    return picked


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--push", action="store_true", help="推送 config/seed.m3u 到 GitHub")
    ap.add_argument("--trigger", action="store_true", help="推送后触发一轮工作流")
    args = ap.parse_args()

    candidates: dict[str, list[str]] = {}

    def add(name, url):
        lst = candidates.setdefault(name, [])
        if url not in lst:
            lst.append(url)

    print("① 读当前线上成品（作为台名骨架 + 首选候选）")
    try:
        live = http_get(SITE + "tv.m3u", 60).decode("utf-8", "replace")
        n = 0
        for name, u in parse_playlist(live):
            add(name, u)
            n += 1
        print(f"   线上 {len(candidates)} 台 / {n} 条地址")
    except Exception as e:
        print(f"   ! 线上成品读取失败: {e}")

    print("② 拉上游订阅补充候选")
    sub_path = ROOT / "config" / "subscribe.txt"
    for line in sub_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        u = line.strip()
        if not u.startswith("http") or "tv.19860519.xyz" in u:
            continue
        try:
            txt = http_get(via_cdn(u), 40).decode("utf-8", "replace")
        except Exception as e:
            print(f"   - {u.split('/')[3] if '/' in u else u}: {type(e).__name__}")
            continue
        for name, url in parse_playlist(txt):
            add(name, url)

    bl = load_blacklist()
    if bl is not None:
        before = len(candidates)
        filtered = {}
        for name, urls in candidates.items():
            kept = [u for u in urls if not bl.is_blacklisted(u)]
            if kept:
                filtered[name] = kept
        candidates = filtered
        print(f"③ 黑名单过滤: {before} 台 -> {len(candidates)} 台")

    print(f"④ 本机实测（{sum(min(len(v), MAX_CAND) for v in candidates.values())} 条地址，并发 {CONCURRENCY}）")
    good = asyncio.run(build(candidates))
    total = sum(len(v) for v in good.values())
    print(f"   可用 {len(good)} 台 / {total} 条地址")

    if len(good) < 100:
        raise SystemExit(f"可用台数只有 {len(good)}，明显异常，放弃写入（避免把种子弄坏）")

    # ④' 直播性复检：能拉到流 ≠ 是直播。
    # 回放录像带 ENDLIST、聚合站的假活流序列十几秒不动，这两类都能骗过可达性探测，
    # 进种子后表现就是"点开转圈 / 播到一半停了 / 内容是春晚录像"。
    print(f"④' 直播性复检（每条隔 {LIVE_WAIT}s 复查序列，判定回放与假活流）")
    all_urls = [u for v in good.values() for u in v]
    live = set(asyncio.run(filter_live(all_urls, wait=LIVE_WAIT,
                                       timeout=LIVE_TIMEOUT, concurrency=CONCURRENCY)))
    dead_urls = total - len(live)
    trimmed = {}
    for k, v in good.items():
        keep = [u for u in v if u in live]
        if keep:
            trimmed[k] = keep
    gone = len(good) - len(trimmed)
    good = trimmed
    total = sum(len(v) for v in good.values())
    print(f"   剔除非直播地址 {dead_urls} 条，整台剔除 {gone} 台 → 剩 {len(good)} 台 / {total} 条")

    if len(good) < 100:
        raise SystemExit(f"直播性复检后只剩 {len(good)} 台，明显异常，放弃写入")

    stamp = dt.datetime.now().astimezone().isoformat(timespec="seconds")
    lines = ["#EXTM3U", f"# Generated: {stamp}",
             f"# Total channels: {len(good)}",
             "# 由 tools/rebuild_seed.py 在国内网络实测生成，只含本次真拉到流的地址"]
    for name in sorted(good):
        lines.append(f"#EXTINF:-1,{name}")
        lines.extend(good[name])
    out = ROOT / "config" / "seed.m3u"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    print(f"⑤ 已写入 {out}（{out.stat().st_size} 字节，{len(good)} 台）")

    if not args.push:
        print("完成（未推送；加 --push 上传）")
        return

    token = find_token()
    cur = json.loads(http_get(f"https://api.github.com/repos/{REPO}/contents/config/seed.m3u?ref=main", token=token))
    body = {
        "message": f"chore: 重建历史种子（国内实测 {len(good)} 台 / {total} 条）",
        "branch": "main",
        "sha": cur["sha"],
        "content": base64.b64encode(out.read_bytes()).decode(),
    }
    req = urllib.request.Request(f"https://api.github.com/repos/{REPO}/contents/config/seed.m3u",
                                data=json.dumps(body).encode(), method="PUT")
    for k, v in {"Authorization": "Bearer " + token, "User-Agent": "itv",
                 "Accept": "application/vnd.github+json", "Content-Type": "application/json"}.items():
        req.add_header(k, v)
    with urllib.request.urlopen(req, timeout=120) as r:
        print("⑥ 已推送 seed.m3u:", json.loads(r.read())["content"]["sha"][:8])

    if args.trigger:
        req = urllib.request.Request(
            f"https://api.github.com/repos/{REPO}/actions/workflows/update_iptv.yml/dispatches",
            data=json.dumps({"ref": "main"}).encode(), method="POST")
        for k, v in {"Authorization": "Bearer " + token, "User-Agent": "itv",
                     "Accept": "application/vnd.github+json", "Content-Type": "application/json"}.items():
            req.add_header(k, v)
        with urllib.request.urlopen(req, timeout=60) as r:
            print("⑦ 已触发工作流:", r.status)


if __name__ == "__main__":
    main()
