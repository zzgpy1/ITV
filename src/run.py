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
from src.regional import build_regional_playlists
from src.speed_tester import test_channels_concurrent, apply_playback_gate
from src.ffmpeg_validator import validate_batch
from src.merger import merge_channels_by_name
from src.blacklist_filter import get_blacklist_filter
from src.demo_filter import parse_demo_order_with_categories
from src.database import get_db_cache
from src.stable.manager import StableManager
from src.generator import generate_outputs_from_demo, quick_generate_from_stable, should_skip_channel
from src.carryover import carry_over_missing
from src.orchestrator import run_autonomous_mode
from src.fixed_sources import EXTRA_SOURCES
from src.http_client import HttpClient


async def main():
    logger.info("🚀 IPTV 智能整理平台启动")
    db = await get_db_cache()

    # 先留一份上一轮上线的 tv.m3u：缓存初版和本轮输出都会覆盖它，
    # 重点台（央视/卫视）本轮没测到时用它兜底，避免一次抖动就掉台
    prev_tv = None
    try:
        src_tv = Path(config.output_dir) / "tv.m3u"
        if src_tv.exists() and src_tv.stat().st_size > 1024:
            prev_tv = Path(os.environ.get("TEMP", "/tmp")) / "iptv_prev_tv.m3u"
            prev_tv.write_bytes(src_tv.read_bytes())
    except Exception as e:
        logger.warning(f"快照上一轮 tv.m3u 失败: {e}")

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

    # 分省订阅：把运营商内网地址按 省-运营商 单独出包（不进主列表，云端测不了，本省能播）
    try:
        build_regional_playlists(raw_contents)
    except Exception as e:
        logger.warning(f"分省订阅生成失败: {e}")
    if not channels_dict:
        logger.warning("⚠️ 未获取到任何频道，保留缓存初版输出")
        await db.close()
        await HttpClient.close()
        return 0

    # 自带候选源（原固定源里的国内直连地址）：只当普通候选，跟订阅源一起测速、过流畅度闸门，
    # 过不了就不要，不做任何强制注入。
    extra_added = 0
    for _name, _urls in EXTRA_SOURCES.items():
        for _i, _u in enumerate(_urls if isinstance(_urls, list) else [_urls]):
            if not _u:
                continue
            _key = f"__extra__{_name}__{_i}"
            channels_dict[_key] = {"name": _name, "url": _u, "source_key": _key}
            extra_added += 1
    if extra_added:
        logger.info(f"➕ 自带候选源 {extra_added} 个（与订阅源同规则，需过测速与闸门）")

    # 采集前先切掉“非电视频道/境外内容/影视点播循环台”，省得拿死链去测、白占一轮配额
    _before = len(channels_dict)
    channels_dict = {k: v for k, v in channels_dict.items() if not should_skip_channel(v.get("name", ""))}
    if _before != len(channels_dict):
        logger.info(f"🧽 预过滤非电视/境外内容: {_before} → {len(channels_dict)}")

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

    # 不设固定源：同名频道只在「本轮实测通过」的候选里按延迟挑最好的那个
    merged = merge_channels_by_name(valid_channels, {}, None)
    logger.info(f"📊 合并: {len(merged)}")

    if config.enable_blacklist:
        merged = get_blacklist_filter().filter_channels(merged)
        logger.info(f"📊 黑名单过滤后: {len(merged)}")

    # 兜底：本轮没测到的台，沿用上一轮已上线的地址（所有频道，不只央视/卫视）。
    # 不这么做的话，榜单会一轮比一轮短——测速抖动一次，台就永久消失。
    try:
        carry_over_missing(merged, prev_path=prev_tv, limit=3, focus_only=False)
    except Exception as e:
        logger.warning(f"沿用上一轮地址失败: {e}")

    # 最后一道兜底：自带候选里还有、但本轮完全没测到的央视台（如 CCTV-2），
    # 直接放进列表（标注未实测），客户端自己有 wifi/宽带差异，能播就用
    try:
        have = {ch.get("name", "") for ch in merged}
        extra_added2 = 0
        for _name, _urls in EXTRA_SOURCES.items():
            if _name in have or should_skip_channel(_name):
                continue
            _use = [u for u in _urls if u][:2]
            if not _use:
                continue
            merged.append({"name": _name, "url": _use[0], "urls": _use,
                           "latency": 9999, "source_state": "extra_fallback"})
            extra_added2 += 1
        if extra_added2:
            logger.info(f"🩹 缺口台补入自带候选: {extra_added2} 个（未实测，客户端可试播）")
    except Exception as e:
        logger.warning(f"缺口台补入失败: {e}")

    # ===== 关键：直接让 Generator 做分类，不再预先调用 filter_and_order_by_demo =====
    # 原始候选一并传进去：云端没有 IPv6 出路，IPv6 列表要用候选地址兜底生成
    generate_outputs_from_demo(merged, demo_order, raw_channels=list(channels_dict.values()))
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
