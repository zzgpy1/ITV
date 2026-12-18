#!/usr/bin/env python3
import asyncio
import os
import sys
from pathlib import Path

from src.config_loader import config
from src.logger import logger
from src.subscribe_manager import SubscribeManager
from src.fetcher import fetch_all_sources_incremental
from src.parser import parse_and_dedupe
from src.speed_tester import test_channels_concurrent, apply_playback_gate
from src.ffmpeg_validator import validate_batch
from src.merger import merge_channels_by_name
from src.blacklist_filter import get_blacklist_filter
from src.demo_filter import parse_demo_order_with_categories
from src.database import get_db_cache
from src.stable.manager import StableManager
from src.generator import generate_outputs_from_demo, quick_generate_from_stable
from src.orchestrator import run_autonomous_mode
from src.fixed_sources import CCTV_FIXED_SOURCES, CCTV_TRUSTED_SOURCES
from src.http_client import HttpClient


async def main():
    logger.info("🚀 IPTV 智能整理平台启动")
    db = await get_db_cache()

    try:
        await db.cleanup_frozen()
        await db.reset_toxic_frozen(int(config.get("frozen_reset_threshold", 5000)))
        n_frozen = await db.get_frozen_count()
        logger.info(f"❄️ 当前冻结源: {n_frozen}")
    except Exception as e:
        logger.warning(f"清理冻结源失败: {e}")

    # 历史与僵尸候选回收，避免数据库无限膨胀
    try:
        pruned = await db.cleanup_speed_history(keep_days=int(config.get("speed_history_days", 7)))
        pruned += await db.cleanup_candidate_pool(stale_days=int(config.get("candidate_stale_days", 30)))
        if pruned > 10000:
            await db.vacuum()
    except Exception as e:
        logger.warning(f"清理历史数据失败: {e}")

    stable_mgr = StableManager()
    # 固定源不再启动即写库：改为每轮实测它的所有备选地址，谁能播才用谁（见下方 fixed_verified）

    demo_order = parse_demo_order_with_categories() if config.enable_demo_filter else []

    # 阶段 1：缓存初版
    try:
        stable_all = await stable_mgr.get_stable_sources()
        if stable_all:
            n = quick_generate_from_stable(stable_all, demo_order)
            logger.info(f"⚡ 缓存初版已生成: {n} 个频道")
    except Exception as e:
        logger.warning(f"缓存初版失败: {e}")

    # 阶段 2：完整流程
    sub_mgr = SubscribeManager()
    sources = sub_mgr.get_all_subscribe_urls() or config.iptv_sources
    logger.info(f"📋 使用 {len(sources)} 个源")

    raw_contents = await fetch_all_sources_incremental(sources, db)
    channels_dict = parse_and_dedupe(raw_contents)
    if not channels_dict:
        logger.warning("⚠️ 未获取到任何频道，保留缓存初版输出")
        await db.close()
        await HttpClient.close()
        return 0

    # 固定源的每个备选地址都进本轮测速队列，只有真正能播的才允许写进输出
    fixed_urls = {}
    for name, urls in CCTV_FIXED_SOURCES.items():
        url_list = urls if isinstance(urls, list) else [urls]
        for i, u in enumerate(url_list):
            if not u:
                continue
            key = f"__fixed__{name}__{i}"
            channels_dict[key] = {"name": name, "url": u, "source_key": key, "is_fixed": True}
            fixed_urls.setdefault(name, set()).add(u)
    logger.info(f"📌 固定源备选地址已入队: {sum(len(v) for v in fixed_urls.values())} 个")

    # 国内直连源。分两种情况：
    #   设了 IPTV_PROXY：整条链走代理，测速+流畅度闸门能真实反映国内网络，这批源也要过闸门；
    #   没设代理：海外 runner 够不到它们，直接锁定注入（日志会标注「未验证」）。
    using_proxy = bool(os.environ.get("IPTV_PROXY") or os.environ.get("HTTPS_PROXY")
                       or os.environ.get("HTTP_PROXY"))
    if using_proxy:
        for _name, _urls in CCTV_TRUSTED_SOURCES.items():
            for _i, _u in enumerate(_urls if isinstance(_urls, list) else [_urls]):
                if not _u:
                    continue
                _key = f"__cn__{_name}__{_i}"
                channels_dict[_key] = {"name": _name, "url": _u, "source_key": _key, "is_fixed": True}
                fixed_urls.setdefault(_name, set()).add(_u)
        logger.info(f"🧭 已启用代理，国内直连源 {sum(len(v) for v in fixed_urls.values())} 个地址一并进测速与闸门")
    trusted_map = {}
    for _name, _urls in ({} if using_proxy else CCTV_TRUSTED_SOURCES).items():
        _list = _urls if isinstance(_urls, list) else [_urls]
        _list = [u for u in _list if u]
        if not _name or not _list:
            continue
        trusted_map[_name] = {
            "url": _list[0],
            "latency": 30,
            "video_codec": "",
            "is_fixed": True,
            "auto_optimize": False,   # 锁死，不被候选源顶掉
            "status": "active",
            "urls": _list,
        }
    logger.info(f"📌 国内直连固定源: {len(trusted_map)} 个（不参与云端测速）")

    valid_channels = await test_channels_concurrent(channels_dict)
    logger.info(f"📊 通过测速: {len(valid_channels)}")

    if config.ffmpeg_enable and valid_channels:
        valid_channels = await validate_batch(valid_channels)
        logger.info(f"📊 通过ffmpeg: {len(valid_channels)}")

    # 流畅度闸门：真播几段，首字节慢 / 吞吐低的直接剔除，保证点开就能看
    valid_channels = await apply_playback_gate(valid_channels)
    logger.info(f"📊 通过流畅度: {len(valid_channels)}")

    # 把本轮结果（含编码信息）写回测速缓存，下一轮可直接复用
    if valid_channels:
        try:
            await db.save_speed_results(valid_channels)
        except Exception as e:
            logger.warning(f"写入测速缓存失败: {e}")

    # 只用「本轮实测通过」的固定源参与合并，死链不再强行注入
    fixed_verified = {}
    for name, urls in fixed_urls.items():
        best = None
        for ch in valid_channels:
            if ch.get("name") == name and ch.get("url") in urls:
                if best is None or ch.get("latency", 9999) < best.get("latency", 9999):
                    best = ch
        if best:
            fixed_verified[name] = {
                "url": best["url"],
                "latency": best.get("latency", 0),
                "video_codec": best.get("video_codec", ""),
                "is_fixed": True,
                "auto_optimize": True,
                "status": "active",
            }
    fixed_verified.update(trusted_map)
    logger.info(f"📌 固定源可用: {len(fixed_verified)}（含国内直连 {len(trusted_map)}）")
    await stable_mgr.sync_fixed_status(fixed_verified)

    merged = merge_channels_by_name(valid_channels, fixed_verified, None)
    logger.info(f"📊 合并: {len(merged)}")

    if config.enable_blacklist:
        merged = get_blacklist_filter().filter_channels(merged)
        logger.info(f"📊 黑名单过滤后: {len(merged)}")

    # ===== 关键：直接让 Generator 做分类，不再预先调用 filter_and_order_by_demo =====
    generate_outputs_from_demo(merged, demo_order)
    logger.info(f"✅ 最终输出已生成")

    if config.autonomous_mode:
        await run_autonomous_mode(skip_discover=True)

    logger.info("🎉 全部完成！")
    await db.close()
    await HttpClient.close()
    return 0


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.warning("⚠️ 用户中断")
        sys.exit(1)
