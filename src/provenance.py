# src/provenance.py
"""源「证据等级」登记表：区分「本轮真拉过流」和「只是缓存/沿用」。

为什么需要：以前只要速度缓存命中（最长 72 小时）＋ 一次 4 秒轻验，就算"通过"，
一轮 2673 个源里 2669 个是这么来的。对全国用户来说，「刚才我真拉到 64KB 流」
和「七小时前拉过、刚才只回了个 200」并不是同一件事，产物里必须分开。

等级（由弱到强）：
  unknown    来源不明（正常不该出现）
  carried    沿用上一轮 / 历史种子，本轮没测到
  probe_only 本轮探测通过，但闸门真播没过（重点台兜底保留的那类）
  recent     上一轮实测通过、本轮没测到（云端 runner 在境外，省级源常被探失败）
  fresh      速度缓存 ≤ probe_fresh_cache_hours 且本轮轻验通过
  live       本轮真的拉到数据/分片（含闸门真播）

只有 live / fresh / recent 可以进主清单 tv.m3u（recent 只当备用源，排在后面）；
carried / probe_only / unknown 进 tv_maybe.m3u（不判死，标明未验证，客户端自行试播）。

2026-12-24 这天来回校准了两次，结论记在这里，别再反复：
  第一次：主清单 596 台里 470 台是 recent，用户开播放器大面积播不出来，
          于是 recent 一律踢出主清单。结果主清单掉到 152 台，CCTV-1、湖南卫视
          这些主力台集体消失，用户更不满意。
  第二次：把消失的 391 台在国内网络重测，359 台（92%）仍能拉到流，真死的只有 32 台。
          根因是云端 runner 在境外，省级 CDN（cztv / hebyun / jlntv）大面积探不到，
          skip_dead_host 一轮跳掉 4000 多条。所以 recent 放回主清单，
          但每台源按证据强度排序（live > fresh > recent），首选源永远是最新的那个。
"""
from typing import Dict

TIER_RANK = {"unknown": 0, "carried": 1, "probe_only": 2, "recent": 3, "fresh": 4, "live": 5}

# 2026-12-24 二次校准：recent 重新进主清单，但在 run.py 里只排在 live/fresh 之后当备用。
# 依据：把 #1273 那版消失的 391 台在国内网络上重测，359 台（92%）仍能拉到流，
# 真正拉不动的只有 32 台，且多数是 hebtv/4gtv 那种带过期签名、一次性 token 的地址。
# 说明「本轮没测到」大比例是云端 runner 在境外探不到国内省级 CDN（cztv/hebyun/jlntv），
# 不是源死了。一刀切剔除等于把活着的一半台扔掉，所以恢复 recent 进主清单，
# 靠排序保证首选源仍是本轮实测的那个。
VERIFIED_TIERS = ("live", "fresh", "recent")

_TIERS: Dict[str, str] = {}


def reset() -> None:
    _TIERS.clear()


def mark(url: str, tier: str) -> None:
    """登记一条地址的等级；同一地址只保留最强的那次证据（live 不会被 fresh 覆盖）。"""
    if not url:
        return
    if TIER_RANK.get(tier, 0) >= TIER_RANK.get(_TIERS.get(url, "unknown"), 0):
        _TIERS[url] = tier


def tier(url: str) -> str:
    return _TIERS.get(url, "unknown")


def is_verified(url: str) -> bool:
    return _TIERS.get(url, "unknown") in VERIFIED_TIERS


def stats() -> Dict[str, int]:
    out: Dict[str, int] = {}
    for t in _TIERS.values():
        out[t] = out.get(t, 0) + 1
    return out


def describe() -> str:
    s = stats()
    total = sum(s.values())
    if not total:
        return "源分级: 无记录"
    parts = [f"{k}={v}" for k, v in sorted(s.items(), key=lambda kv: -TIER_RANK.get(kv[0], 0))]
    verified = sum(v for k, v in s.items() if k in VERIFIED_TIERS)
    return f"源分级: 共 {total} 条 → " + ", ".join(parts) + f"（已验证 {verified}）"
