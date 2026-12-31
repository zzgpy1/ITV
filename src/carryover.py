# src/carryover.py
"""把上一轮已上线、但本轮没测出来的「重点台」沿用下来。

为什么需要：央视/卫视的源本来就少，Azure 海外 runner 偶尔抖一下，
一台只有一个源时本轮必然掉台，播放列表就残缺。频道不该因为一次抽检失败而消失，
只有「多次确认无效」的地址才该被拉黑（不在本模块职责内）。

规则：
- 只对不同重点台（央视 CCTV-*、各卫视、CCTV-4K/8K）兜底，避免把垃圾台长期带在身上；
- 每台最多沿用 2 条地址，标 source_state="carry_over"，下一轮仍会参与实测；
- 已有本轮实测结果的台不覆盖，实测优先；
- **补台前先快速探活**：上一轮的地址可能是几小时前判定的，服务器早关了。
  不探就直接补，播放器里就会出现"台在、点开黑屏"——央视那几个共享服务器尤其如此。
"""
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Dict, List
from urllib.request import Request, urlopen

from src.config_loader import config
from src.logger import logger
from src import provenance

SEED_STALE_DAYS = 8

CARRY_PATTERNS = [
    re.compile(r"^CCTV[-－]?\s*(\d{1,2}|\dK|\d{1,2}\+|\dK\+)", re.IGNORECASE),
    re.compile(r"CCTV[-－]?\s*(4K|8K)", re.IGNORECASE),
    re.compile(r"卫视"),
    re.compile(r"^CGTN"),
]


def _is_focus(name: str) -> bool:
    return any(p.search(name) for p in CARRY_PATTERNS)


def _parse_m3u(path: Path) -> Dict[str, List[str]]:
    """从上一轮 tv.m3u 里读出 {台名: [地址...]}"""
    out: Dict[str, List[str]] = {}
    if not path.exists():
        return out
    pending = None
    try:
        lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return out
    for line in lines:
        line = line.strip()
        if line.startswith("#EXTINF"):
            m = re.match(r"^#EXTINF:[^,]*,(.+)$", line)
            pending = m.group(1).strip() if m else None
        elif line and not line.startswith("#") and pending:
            urls = out.setdefault(pending, [])
            if line not in urls:
                urls.append(line)
            pending = None
    return out


def _alive(url: str, timeout: float = 3.0) -> bool:
    """3 秒内能否取到播放列表首包。

    只回答"这个地址现在还活着吗"，不判画质/流畅度——那是本轮实测的活。
    目的是拦住"上一轮通过、现在服务器已经关了"的地址，别让它们顶着台名进播放器。
    """
    try:
        with urlopen(Request(url, headers={"User-Agent": "okhttp/3.12"}), timeout=timeout) as resp:
            if getattr(resp, "status", 200) >= 400:
                return False
            return len(resp.read(1024)) > 20
    except Exception:
        return False


def _filter_alive(urls: List[str]) -> List[str]:
    if not urls:
        return []
    with ThreadPoolExecutor(max_workers=min(16, len(urls))) as ex:
        flags = list(ex.map(_alive, urls))
    return [u for u, ok in zip(urls, flags) if ok]


async def carry_over_missing(channels: List[Dict], prev_path: Path = None, limit: int = 2,
                             focus_only: bool = True, append_backup: bool = True,
                             probe: bool = True, db=None, kind: str = "prev",
                             recent_urls: set = None) -> int:
    """给缺失的频道补上上一轮地址，返回补了几个台

    focus_only=False 时对所有频道生效：这是「结果不衰减」的关键——
    iptv-api 每轮都拿上一轮的有效结果打底，本轮测不到不等于这台就没了。

    3 期新增两道预算（以前只补不查，死台能一直跟着走）：
    - 时间：上一轮产物/种子文件太老就不补（carry_max_age_hours / seed_max_age_days）
    - 轮数：同一地址连续沿用 carry_max_rounds 轮还没实测通过，就停止沿用
    """
    if not channels and not prev_path:
        return 0
    prev_path = prev_path or (Path(config.output_dir) / "tv.m3u")
    prev = _parse_m3u(prev_path)
    if not prev:
        return 0

    # --- 时间预算：先看这份"上一轮"到底有多老 ---
    age_h = _playlist_age_hours(prev_path, header_only=(kind == "seed"))
    if kind == "seed":
        max_age_h = float(config.get("seed_max_age_days", 10)) * 24
        label = "历史种子"
    else:
        max_age_h = float(config.get("carry_max_age_hours", 24))
        label = "上一轮结果"
    # 种子超过这个天数就该重建了：过期种子补进来的地址不再算「上轮验证」，
    # 只进待验证清单（tv_maybe），不再顶着「可用」进主清单。
    stale_seed = bool(kind == "seed" and age_h is not None and age_h > SEED_STALE_DAYS * 24)
    if stale_seed:
        logger.warning(f"🌱 历史种子已 {age_h / 24:.1f} 天未重建（阈值 {SEED_STALE_DAYS} 天），本轮补入的地址降级为待验证，不进主清单；请跑 tools/rebuild_seed.py")
    if age_h is not None and age_h > max_age_h:
        logger.warning(f"⏳ {label}已 {age_h:.1f} 小时（上限 {max_age_h:.0f}h），本轮不沿用：{prev_path.name}")
        return 0

    # --- 轮数预算：连续沿用太多轮、始终没被实测通过的地址不再补 ---
    carry_rounds: Dict[str, int] = {}
    max_rounds = int(config.get("carry_max_rounds", 4))
    if db is not None:
        try:
            carry_rounds = await db.get_carry_rounds()
        except Exception as e:
            logger.warning(f"读取沿用计数失败（继续沿用）: {e}")

    # 补台前统一探活：上一轮的地址可能是几小时前判定的，先并发探一遍，
    # 已经连不上的直接不补——否则播放器里就是"台在、点开黑屏"。
    # probe=False 用于历史种子文件：那些地址是早前实测通过、境内可播的，
    # 境外 runner 探不到不等于死了（省级 CDN 常封境外 IP），探活会把它们全筛掉。
    all_urls = sorted({u for urls in prev.values() for u in urls})
    if probe and all_urls:
        alive = set(_filter_alive(all_urls))
        if len(alive) < len(all_urls):
            logger.info(f"🩺 沿用前探活: 上一轮 {len(all_urls)} 条地址中 "
                        f"{len(all_urls) - len(alive)} 条已失效，不再补入")
    else:
        alive = set(all_urls)

    expired = sum(1 for u in alive if carry_rounds.get(u, 0) >= max_rounds)
    if kind == "seed":
        # 历史种子不按轮数停用：种子里的省级源在境外 runner 上永远测不过，
        # 每轮累计，8 轮后整个池子被清空。2026-12-24 实测：1053 台种子里
        # 722 条地址被这条规则停用，最后只剩 8 台补得进来，榜单从 593 台一路缩到 232 台。
        # 种子的时效交给 seed_max_age_days（10 天）管，不再叠一层轮数限制。
        if expired:
            logger.info(f"🌱 历史种子: {expired} 条地址沿用轮数已超上限，按种子规则继续沿用")
        expired = 0
    elif expired:
        # 上一轮刚上线过的地址（recent_urls）不受「连续沿用 N 轮」限制：
        # 它上一轮是凭本轮 evidence 进的主清单，这一轮 runner 探不到不等于源坏了。
        # 没有这条豁免，省级源在境外 runner 长期探不通 → 沿用 4 轮后被永久停用，
        # 榜单几轮之后一路缩水（实测掉到 362 台）。
        kept = sum(1 for u in alive
                   if carry_rounds.get(u, 0) >= max_rounds and u in (recent_urls or set()))
        alive = {u for u in alive
                 if carry_rounds.get(u, 0) < max_rounds or u in (recent_urls or set())}
        logger.info(f"🧹 连续沿用已达 {max_rounds} 轮仍未实测通过，停止沿用 {expired - kept} 条地址"
                    f"（{kept} 条因上轮验证保留）")

    def _tier_for(u: str) -> str:
        if kind == "seed":
            return "carried" if stale_seed else "recent"
        return "recent" if u in (recent_urls or set()) else "carried"

    have = {ch.get("name", "") for ch in channels}
    added = 0
    backed = 0
    carried_urls: List[str] = []
    by_name = {ch.get("name", ""): ch for ch in channels}
    for name, urls in prev.items():
        urls = [u for u in urls if u in alive]
        if not urls:
            continue
        if name in have:
            # 已有本轮实测结果：把上一轮的可用地址补作备用源（多源平滑切台）
            if not append_backup:
                continue
            ch = by_name.get(name) or {}
            cur = ch.get("urls") or ([ch["url"]] if ch.get("url") else [])
            cur = list(cur)
            for u in urls[:limit]:
                if u not in cur and len(cur) < 4:
                    cur.append(u)
                    backed += 1
                    carried_urls.append(u)
                    # 上一轮刚验证过的地址算 recent（可留在主清单、页面标「上轮验证」）；
                    # 只有真正没证据的老地址才降级成 carried（进待验证）
                    # 历史种子一律算 recent：它是早前在国内实测通过的清单，进主清单当兜底源，
                    # 排序时会排在本轮实测源后面，不会被误当成首选。
                    provenance.mark(u, _tier_for(u))
            if cur:
                ch["urls"] = cur
                ch.setdefault("url", cur[0])
            continue
        if focus_only and not _is_focus(name):
            continue
        use = urls[:limit]
        for u in use:
            provenance.mark(u, _tier_for(u))
        carried_urls.extend(use)
        channels.append({
            "name": name,
            "url": use[0],
            "urls": list(use),
            "latency": 9999,
            "source_state": "carry_over",
            "is_fixed": False,
        })
        added += 1

    if db is not None and carried_urls:
        try:
            await db.bump_carry(sorted(set(carried_urls)))
        except Exception as e:
            logger.warning(f"记录沿用计数失败: {e}")

    if added or backed:
        logger.info(f"♻️ 沿用{label}: 补台 {added} 个 / 补备用源 {backed} 条"
                    f"（本轮未测到，只进待验证清单，下轮继续实测）")
    return added


def _playlist_age_hours(path: Path, header_only: bool = False):
    """这份 m3u 有多老：优先读文件里的 # Generated 时间，读不到就用文件修改时间。

    header_only=True 用于仓库里的种子文件：它是随代码 checkout 下来的，
    mtime 永远是「刚刚」，拿它算年龄等于永远新鲜，所以种子的年龄只看文件头。
    """
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")[:4096]
    except OSError:
        return None
    m = re.search(r"#\s*Generated:\s*(\d{4}-\d{2}-\d{2}T[\d:.]+)", text)
    if m:
        try:
            return (datetime.now() - datetime.fromisoformat(m.group(1))).total_seconds() / 3600.0
        except ValueError:
            pass
    if header_only:
        return None
    try:
        return (time.time() - path.stat().st_mtime) / 3600.0
    except OSError:
        return None
