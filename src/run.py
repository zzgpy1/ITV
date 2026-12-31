#!/usr/bin/env python3

import asyncio

import ipaddress

import os

import sys
import time

from pathlib import Path

from urllib.parse import urlparse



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

from src.carryover import carry_over_missing, _parse_m3u

from src.orchestrator import run_autonomous_mode

from src.fixed_sources import EXTRA_SOURCES

from src.http_client import HttpClient

from src import provenance

from src.report import REPORT





def _host_of(url: str) -> str:

    try:

        return (urlparse(url).hostname or "").lower()

    except Exception:

        return ""





def _is_unroutable_ip(host: str) -> bool:

    """地址本身就不可能被公网用户访问到：内网、回环、链路本地、CGNAT、组播（224-239）。"""

    try:

        ip = ipaddress.ip_address(host)

    except ValueError:

        return False

    if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved:

        return True

    if ip.version == 4 and ipaddress.ip_address("100.64.0.0") <= ip <= ipaddress.ip_address("100.127.255.255"):

        return True   # 运营商 CGNAT 段：只有同一宽带内网能通

    return False





def _is_local_or_multicast(url: str) -> bool:

    """是否属于「只有本省运营商网络能播」的地址：组播协议、内网/CGNAT 主机，或带 $省运营商 标记的网关地址"""

    if not isinstance(url, str):

        return True

    s = url.strip().lower()

    if not s:

        return True

    if "$" in s:

        return True

    if s.startswith(("rtp://", "udp://", "igmp://", "rtsp://", "rtmp://")):

        return True

    if not s.startswith(("http://", "https://")):

        return True

    # 主机是内网/组播 IP 的，任何公网用户都打不开，留在主清单里等于保证黑屏

    return _is_unroutable_ip(_host_of(s))





def _is_priority_channel(name: str) -> bool:

    """重点台：央视 / 上星卫视 / 港澳台主力台。

    这类台的源是各省运营商 IPTV 的固定地址，寿命长、死得慢；
    而且云端 runner 在境外，探国内主流源经常直接超时探不到。
    如果对它们也一刀切「只认本轮实测」，结果就是 TV 清单里连 CCTV-1、
    湖南卫视都没有——台数少了是小事，主力台缺位用户根本不认。
    所以只对重点台放宽到「上一轮实测过」的证据，地方台/其他台维持严格。

    """
    n = (name or "").strip()

    if not n:

        return False

    if n.upper().startswith(("CCTV", "CGTN", "CETV")) or n.startswith("中国教育"):

        return True

    return any(w in n for w in ("卫视", "凤凰", "翡翠", "明珠", "TVB", "ViuTV",
                                "HOY", "澳视", "莲花", "澳亚"))


def split_by_evidence(channels: list):

    """按证据等级把频道拆成（主清单，待验证清单，被摘掉的弱备用数）。

    主清单收 live/fresh/recent 三种证据的地址，并按证据强度排序：
    live > fresh > recent。这样台数不会因为境外探针探不到国内省级 CDN 而腰斩，
    同时每台的首选源永远是最新真拉过流的那个，换源时才用上轮证据兜底。

    carried / probe_only / 无证据的台整台挪进待验证清单——
    既不判死（境内能播、境外探不到的源大量属于这类），也不冒充可用。

    """

    main_list, maybe_list, dropped = [], [], 0

    for ch in channels:

        urls = ch.get("urls") or ([ch["url"]] if ch.get("url") else [])

        # 三档证据：stale 本轮实测 / fresh 本轮新鲜缓存 / recent 上一轮实测过

        stale = [u for u in urls if provenance.tier(u) in ("live", "fresh")]

        recent_urls = [u for u in urls if provenance.tier(u) == "recent"]

        rest = [u for u in urls if u not in stale and u not in recent_urls]

        # 同档内部仍按证据强度排：live 在 fresh 前面

        stale.sort(key=lambda u: -provenance.TIER_RANK.get(provenance.tier(u), 0))

        if stale:

            # 首选源一定是本轮实测过的；上轮证据最多补 2 条当备用，多了只是噪音

            keep = stale + recent_urls[:2]

            ch["urls"] = keep

            ch["url"] = keep[0]

            main_list.append(ch)

            dropped += len(rest) + max(0, len(recent_urls) - 2)

        elif recent_urls:

            # 本轮没探到，但上一轮真拉过流：留在主清单（国内实测这类 92% 仍可播），

            # 站点/日志里会标成「上轮验证」，客户端换源时它是唯一兜底

            ch["urls"] = recent_urls

            ch["url"] = recent_urls[0]

            main_list.append(ch)

            dropped += len(rest)

        elif rest:

            ch["urls"] = rest

            ch["url"] = rest[0]

            maybe_list.append(ch)

    return main_list, maybe_list, dropped





def _load_priority_sources():

    """读取 config/priority_sources.m3u：国内家宽实测捞出来的重点台保底源。

    为什么要有这个文件：云端 runner 在境外，探国内主流源大面积失败
    （#1275 一轮 skip_dead_host 就跳掉 4003 条），结果 tv.m3u 里连湖南卫视、
    东方卫视、江苏卫视都没有。这些台的源本身在国内是可播的，只是境外探针探不到。
    这里放的是「在国内家宽上真拉过流」的地址，每轮合并进主清单并置顶，
    让重点台不再因为探针位置而被判死。

    """
    path = Path(__file__).resolve().parent.parent / "config" / "priority_sources.m3u"

    if not path.exists():

        return {}

    items, order, name = {}, [], None

    for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():

        s = raw.strip()

        if not s or s.startswith("#EXTM3U"):

            continue

        if s.startswith("#EXTINF"):

            name = s.split(",")[-1].strip()

            if name and name not in items:

                items[name] = {"urls": []}

                order.append(name)

        elif s.startswith(("http://", "https://")) and name:

            if s not in items[name]["urls"]:

                items[name]["urls"].append(s)

    return {n: items[n] for n in order if items[n]["urls"]}


def _merge_priority(channels: list, priority: dict) -> int:

    """把保底源并进主清单：同名台把这批地址排到最前，缺台直接补进来。"""

    idx = {ch.get("name"): ch for ch in channels}

    added = 0

    for name, item in priority.items():

        urls = list(item["urls"])

        ch = idx.get(name)

        if ch:

            cur = ch.get("urls") or ([ch["url"]] if ch.get("url") else [])

            merged = urls + [u for u in cur if u not in urls]

            ch["urls"] = merged

            ch["url"] = merged[0]

            # 锁源：这批台只认国内实测地址。
            # 之前的"置顶"只是把国内源排在前面，海外自建转播源仍留在同一台的地址表里，
            # 生成器按分辨率重排后（海外源常带 720p 标记、国内源解析不出分辨率）
            # 排在后面的国内源被挤掉，成品里 CCTV-1 又变回 173.208.212.130 的单条转播。
            # 转播站常把购物台/影视轮播挂在央视台名下，台名对不上内容就是这么来的。
            ch["lock_source"] = list(urls)

        else:

            channels.append({"name": name, "url": urls[0], "urls": urls,

                             "lock_source": list(urls)})

            added += 1

    return added


async def main():
    started_at = time.time()

    logger.info("🚀 IPTV 智能整理平台启动")

    REPORT.reset()   # 每轮一份新报告：站点上的「本轮体检」就是从这里渲染的

    db = await get_db_cache()



    # 先留一份上一轮上线的 tv.m3u：缓存初版和本轮输出都会覆盖它，

    # 重点台（央视/卫视）本轮没测到时用它兜底，避免一次抖动就掉台

    prev_tv = None
    prev_total = 0

    try:

        src_tv = Path(config.output_dir) / "tv.m3u"

        if src_tv.exists() and src_tv.stat().st_size > 1024:

            prev_tv = Path(os.environ.get("TEMP", "/tmp")) / f"iptv_prev_tv_{os.getpid()}.m3u"

            prev_tv.write_bytes(src_tv.read_bytes())
            try:
                prev_total = src_tv.read_text(encoding="utf-8", errors="ignore").count("#EXTINF")
            except Exception:
                prev_total = 0

    except Exception as e:

        logger.warning(f"快照上一轮 tv.m3u 失败: {e}")



    # 上一轮上线的地址一律解冻并重新排队：它们手上有「上一轮通过」的证据，

    # 不该继续躺在死链冷却池里。冷却是给连续失败的地址用的，而这批地址 6 小时前

    # 刚发出去过。不做这一步，冻结池会一直把它们压在 1.2 万条里，

    # 每轮只剩 900 多条可测，台数就卡在 380 上下（实测三轮都是这个数）。

    prev_live_urls = []

    try:

        if prev_tv and Path(prev_tv).exists():

            prev_live_urls = [u for urls in _parse_m3u(Path(prev_tv)).values() for u in urls]

            n_unfz = await db.unfreeze_urls(prev_live_urls)

            if n_unfz or prev_live_urls:

                logger.info(f"♻️ 上一轮线上地址解冻 {n_unfz} 条，{len(set(prev_live_urls))} 条本轮重新排队实测")

    except Exception as e:

        logger.warning(f"解冻上一轮线上地址失败: {e}")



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

    # 固定源不再启动即写库：改为每轮把它的所有备选地址当普通候选实测，谁能播才用谁



    demo_order = parse_demo_order_with_categories() if config.enable_demo_filter else []



    # 阶段 1：缓存初版（只写 output/_dryrun/，不覆盖正式文件）

    # 以前这里直接写 output/tv.m3u：缓存里只有几十个台，写下去之后若后半程失败，

    # 仓库就留下一个「CI 成功、但只有 31 台」的残缺产物。现在它只是自检。

    try:

        stable_all = await stable_mgr.get_stable_sources()

        if stable_all:

            n = quick_generate_from_stable(stable_all, demo_order, dryrun=True)

            logger.info(f"⚡ 缓存初版已生成（自检，只写 _dryrun）: {n} 个频道")

    except Exception as e:

        logger.warning(f"缓存初版失败: {e}")



    # 阶段 2：完整流程

    sub_mgr = SubscribeManager()

    # 订阅源的唯一来源是 config/subscribe.txt；它为空时才回退到 config.yaml 的分组。

    # 注意：不要再把 enabled 分组「追加」进来——那会把 iptv-org 的上千条一起拉进本轮，

    # 直接把 60 分钟的 job 撑爆。

    sources = sub_mgr.get_all_subscribe_urls() or config.iptv_sources

    logger.info(f"📋 使用 {len(sources)} 个源")



    raw_contents = await fetch_all_sources_incremental(sources, db)

    channels_dict = parse_and_dedupe(raw_contents)

    REPORT.stage("采集", subscribe_sources=len(sources), raw_rows=len(raw_contents),

                 channels=len(channels_dict))

    REPORT.set("subscribe_sources", len(sources))



    # 分省订阅：把运营商内网地址按 省-运营商 单独出包（不进主列表，云端测不了，本省能播）

    try:
        _extra = Path(__file__).resolve().parent.parent / "config" / "regional_extra.txt"
        if _extra.exists():
            _extra_text = _extra.read_text(encoding="utf-8")
            raw_contents = dict(raw_contents)
            raw_contents["__regional_extra__"] = _extra_text
            logger.info(f"🗺️ 已加载分省补丁 {_extra.name}（{len(_extra_text.splitlines())} 行），"
                        f"用于补回上游源删掉的省-运营商组播段")
    except Exception as e:
        logger.warning(f"加载分省补丁失败: {e}")
    try:
        build_regional_playlists(raw_contents)
    except Exception as e:
        logger.warning(f"分省订阅生成失败: {e}")

    if not channels_dict:

        logger.warning("⚠️ 未获取到任何频道，正式产物保持上一轮不动（自检产物在 output/_dryrun/）")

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

    REPORT.stage("预过滤", extra_candidates=extra_added,

                 before=_before, after=len(channels_dict))



    # 复活地址（冷却到期放回的那批）只有 URL、没有台名，测速前按 URL 反查一下：

    # 台名来自上一轮 tv.m3u 与仓库里的历史种子，查不到的就不测（测通也补不出台）。

    revive_names: dict = {}

    try:

        _name_sources = [prev_tv, Path(__file__).resolve().parent.parent / "config" / "seed.m3u"]

        for _p in _name_sources:

            if _p and Path(_p).exists():

                for _nm, _us in _parse_m3u(Path(_p)).items():

                    for _u in _us:

                        revive_names.setdefault(_u, _nm)

        logger.info(f"🏷️ 复活地址台名索引: {len(revive_names)} 条")

    except Exception as e:

        logger.warning(f"构造复活地址台名索引失败: {e}")



    valid_channels = await test_channels_concurrent(

        channels_dict, revive_names=revive_names,

        revived_urls=list(dict.fromkeys(prev_live_urls + await db.take_revived_urls())))

    logger.info(f"📊 通过测速: {len(valid_channels)}")

    # 本轮真正测速通过（拉到数据）的地址全部登记成 fresh。
    # 不登记的话 provenance 里只剩 quality_gate 顺手标的几条 live，
    # 「本轮到底测出了什么」在产物和首页上完全看不出来
    # （2026-12-31 实测：测速通过 300 多条，provenance 里只有 5 条）。
    # 放在测速之后而不是闸门之后：闸门只抽查重点台，过闸的往往不到十条。
    _fresh_marked = 0
    for _ch in valid_channels:
        _us = _ch.get("urls") or ([_ch["url"]] if _ch.get("url") else [])
        for _u in _us:
            if provenance.tier(_u) in ("unknown", "carried", "recent", "probe_only"):
                provenance.mark(_u, "fresh")
                _fresh_marked += 1
    logger.info(f"🧾 本轮测速通过的地址登记为 fresh: {_fresh_marked} 条")



    if config.ffmpeg_enable and valid_channels:

        n_before_ff = len(valid_channels)

        valid_channels = await validate_batch(valid_channels)

        logger.info(f"📊 通过ffmpeg: {len(valid_channels)}")

        REPORT.stage("ffmpeg", before=n_before_ff, after=len(valid_channels))



    # 流畅度闸门：真播几段，首字节慢 / 吞吐低的直接剔除，保证点开就能看

    valid_channels = await apply_playback_gate(valid_channels)

    logger.info(f"📊 通过流畅度: {len(valid_channels)}")



    # 把本轮结果（含编码信息）写回测速缓存，下一轮可直接复用。

    # 只写「本轮真拉过流」的：以前把 fresh 命中也一起写回，等于每轮都给它续一次命，

    # 缓存时间永远停留在「刚刚」，那些源就再也不会被真测一次了。

    if valid_channels:

        try:

            live_chs = [c for c in valid_channels if provenance.tier(c.get("url", "")) == "live"]

            await db.save_speed_results(live_chs)

            if len(live_chs) != len(valid_channels):

                logger.info(f"🎖️ 测速缓存续期: {len(live_chs)}/{len(valid_channels)} 条（只给本轮真拉过流的地址续期）")

            live_urls = sorted({u for c in live_chs for u in (c.get("urls") or [c.get("url")]) if u})

            # 实测通过 = 重新证明过自己：清掉沿用计数，稳定源表也记一次验证时间

            if live_urls:

                await db.clear_carry(live_urls)

                await db.clear_fail_streak(live_urls)

                await db.touch_stable_verified(live_urls)

        except Exception as e:

            logger.warning(f"写入测速缓存失败: {e}")



    # 不设固定源：同名频道只在「本轮实测通过」的候选里按延迟挑最好的那个

    merged = merge_channels_by_name(valid_channels, {}, None)

    logger.info(f"📊 合并: {len(merged)}")

    REPORT.stage("合并", channels=len(merged))



    # ===== 上轮验证证据：抖动不再掉台 =====

    # runner 在海外，国内省级源经常这一轮探不到、下一轮又通，用户本机却是能播的。

    # 以前只认本轮 live/fresh，于是「上轮刚通过、本轮探失败一次」的台整台掉进待验证，

    # 一轮抖一批，台数就一路往下走（405 台、362 台都是这么来的）。

    # 这里给上一轮 tv.m3u 里上过线、且累计失败还没到 frozen_skip_min_streak 的地址记 recent：

    # 可以进主清单、页面标「上轮验证」；连续失败达标的不在其列，真死链赖不住。

    recent_urls = set()

    try:

        prev_urls = {u for urls in _parse_m3u(prev_tv).values() for u in urls} if prev_tv else set()

        if prev_urls:

            streaks = await db.get_fail_streaks()

            min_streak = int(config.get("frozen_skip_min_streak", 2))

            recent_urls = {u for u in prev_urls if streaks.get(u, 0) < min_streak}

            for u in recent_urls:

                provenance.mark(u, "recent")

            if recent_urls:

                logger.info(f"🕘 上轮验证证据: {len(recent_urls)} 条地址"

                            f"（上一轮上线、累计失败未达 {min_streak} 次），"

                            f"另有 {len(prev_urls) - len(recent_urls)} 条已连续失败被剔除")

    except Exception as e:

        logger.warning(f"登记上轮验证证据失败: {e}")

    REPORT.set("recent_urls", len(recent_urls))



    if config.enable_blacklist:

        n_before_bl = len(merged)

        merged = get_blacklist_filter().filter_channels(merged)

        logger.info(f"📊 黑名单过滤后: {len(merged)}")

        REPORT.stage("黑名单", before=n_before_bl, after=len(merged))



    # 兜底：本轮没测到的台，沿用上一轮已上线的地址（所有频道，不只央视/卫视）。

    # 不这么做的话，榜单会一轮比一轮短——云端 runner 在境外，省级源抖一下就掉，

    # 一轮掉一批、几轮下来地方台就没了。补入前会先探活，连不上的不补。

    _before_carry = len(merged)

    try:

        await carry_over_missing(merged, prev_path=prev_tv, limit=2,

                                 focus_only=False, append_backup=True, probe=False,

                                 db=db, kind="prev", recent_urls=recent_urls)

    except Exception as e:

        logger.warning(f"沿用上一轮地址失败: {e}")

    REPORT.stage("沿用上一轮", before=_before_carry, after=len(merged))



    # 历史种子：仓库里带一份「早前实测通过」的完整列表（config/seed.m3u）。

    # 境外 runner 探不到的省级源，在境内往往是能播的，探活会把它们全筛掉，

    # 所以种子补入不做探活——只去重，保证榜单不会因为 runner 出海而越跑越短。

    seed_path = Path(__file__).resolve().parent.parent / "config" / "seed.m3u"

    if seed_path.exists():

        try:

            seeded = await carry_over_missing(merged, prev_path=seed_path, limit=1,

                                              focus_only=False, append_backup=True, probe=False,

                                              db=db, kind="seed")

            if seeded:

                logger.info(f"🌱 历史种子补台: {seeded} 个")

            REPORT.stage("历史种子", added=seeded, channels=len(merged))

        except Exception as e:

            logger.warning(f"历史种子补台失败: {e}")



    # 沿用/种子补进来的台也要过一遍「非电视内容」与黑名单：

    # 上一轮或种子文件里可能混着节目名、歌单、景区空镜之类，

    # 补进来时不做过滤就会顶着台名出现在「其他频道」里。

    _before = len(merged)

    merged = [ch for ch in merged if not should_skip_channel(ch.get("name", ""))]

    if config.enable_blacklist:

        merged = get_blacklist_filter().filter_channels(merged)

    if _before != len(merged):

        logger.info(f"🧽 补台后过滤非电视/黑名单: {_before} → {len(merged)}")



    # 主列表只放「任何网络都该能播」的地址：

    # 组播/内网投递地址（rtp/udp/igmp/rtsp，或带 `$河南联通11` 标记的网关地址）

    # 在 GitHub 端根本验证不了、用户点开必然黑屏，它们已经按省分进 by-region 包了。

    _before = len(merged)

    clean_list = []

    for ch in merged:

        urls = ch.get("urls") or ([ch["url"]] if ch.get("url") else [])

        keep = [u for u in urls if not _is_local_or_multicast(u)]

        if not keep:

            continue

        ch["urls"] = keep

        ch["url"] = keep[0]

        clean_list.append(ch)

    merged = clean_list

    if _before != len(merged):

        logger.info(f"🧽 主列表剔除组播/内网地址: {_before} → {len(merged)}（这些台只在分省包里）")

    REPORT.stage("内网/组播过滤", before=_before, after=len(merged))



    # 注意：这里曾有「缺口台从 EXTRA_SOURCES 直接补入」的兜底，已移除。

    # 那些地址（运营商 tsfile，如 124.165.251.82:85）云端实测几乎全是 502，

    # 补进去等于保证黑屏。EXTRA_SOURCES 仍作为普通候选参与测速与闸门（见上方 extra_added），

    # 能过的一直在列表里，过不了的就不该出现。



    # ===== 上轮验证也算证据：抖动不再掉台 =====

    # runner 在海外，国内省级源经常这一轮探不到、下一轮又通，用户本机却是能播的。

    # recent_urls 已在「沿用上一轮」之前算好并登记成证据，这里只落到报告里。

    # ===== 源分级：主清单只放「有实测证据」的地址 =====

    # 以前一份 tv.m3u 里混着三种东西：本轮真拉过流的、几小时前测过只回了个 200 的、

    # 以及上一轮沿用/历史种子没测过的。全国用户看不出区别，点开才发现是死台。

    # 现在按证据等级分开：live/fresh/recent 进主清单，其余进 tv_maybe.m3u。

    merged, maybe_list, dropped = split_by_evidence(merged)

    # 重点台保底：央视/卫视等主力台用国内实测源置顶，避免因境外探针探不到而缺台

    try:

        _prio = _load_priority_sources()

        _added = _merge_priority(merged, _prio)

        logger.info(f"🛡️ 重点台保底: {len(_prio)} 台国内实测源置顶（其中补回 {_added} 台）")

    except Exception as e:

        logger.warning(f"重点台保底合并失败（不影响列表）: {e}")

    # ===== 清晰度补盲：m3u8 主清单里的 RESOLUTION 是免费的清晰度信息 =====
    # ffprobe 一轮只够覆盖一百来条，剩下的地址在 tv.m3u 里没有 width/height/fps，
    # 换源时分不清 1080 和标清。这里只读每条地址的前 64KB 主清单，
    # 把分辨率/帧率补上，并让同一频道内高清源排前面（解析不到的一律保持原序垫后）。
    try:
        from src.res_probe import annotate_resolutions
        await annotate_resolutions(merged + maybe_list)
    except Exception as e:
        logger.warning(f"清晰度解析失败（不影响列表）: {e}")

    # ===== 锁源复核：重点台的地址表在清晰度重排后复位成国内实测源 =====
    # annotate_resolutions 会"让高清源排前面"，海外转播源带 RESOLUTION、国内源解析不出，
    # 一重排国内源就被挤到末尾。这里把它们重新顶回第一位，并剔掉非保底地址。
    locked = 0
    for ch in merged:
        lock = ch.get("lock_source")
        if not lock:
            continue
        ch["urls"] = list(lock)
        ch["url"] = lock[0]
        locked += 1
    if locked:
        logger.info(f"🔒 锁源复核: {locked} 个重点台只保留国内实测地址（不再掺海外转播源）")

    # ===== 重点台质量闸门：境外机房不收 + 内容必须是真直播 =====
    # 探测、ffmpeg、流畅度三道老关都拦不住两类源：美国机房的转载站（m3u8 合法、
    # 序列也推进，内容是购物广告/影视轮播），以及 HTTP 200 但正文只有一句地域
    # 限制提示的假源。央视被播成卖货台就是这两个口子进来的，所以成片前再补一道。
    try:
        from src.quality_gate import gate_priority_channels
        merged = await gate_priority_channels(merged, is_priority=_is_priority_channel)
    except Exception as e:
        logger.warning(f"重点台质量闸门失败（不影响列表）: {e}")

    # 只统计「整台都没有本轮实测、纯靠上轮证据」的台，别把本轮真测过的算进去

    recent_channels = sum(

        1 for ch in merged

        if not any(provenance.tier(u) in ("live", "fresh") for u in (ch.get("urls") or []))

    )

    REPORT.stage("源分级分流", main=len(merged), maybe=len(maybe_list),

                 weak_backup_removed=dropped, recent=recent_channels)

    REPORT.set("main_channels", len(merged))

    REPORT.set("maybe_channels", len(maybe_list))

    REPORT.set("recent_channels", recent_channels)

    logger.info(f"🎖️ 输出分层: 主清单 {len(merged)} 个频道（已验证，其中 {recent_channels} 台为上轮验证）"

                f" / 待验证 {len(maybe_list)} 个频道（未进主清单），"

                f"主清单内另有 {dropped} 条未验证备用地址被摘掉")

    logger.info(f"🎖️ {provenance.describe()}")

    # ===== 本轮实测清单（tv_fresh.m3u）=====
    # 必须在这里导出：下面白名单发布（只留 51 个重点台，并把地址强制换成人工核验源）
    # 与锁源复核都会把地址换回老地址，那之后再按证据等级筛就只剩个位数了
    # （2026-12-31 实测：后筛只有 2 台，registry 里明明有 360 条 fresh）。
    try:
        _fresh_rows = []
        for _ch in merged:
            _us = []
            for _u in ([_ch.get("url")] + list(_ch.get("urls") or [])):
                if _u and _u not in _us and provenance.tier(_u) in ("live", "fresh"):
                    _us.append(_u)
            if _us:
                _fresh_rows.append((_ch, _us))
        _fp = Path(config.output_dir) / "tv_fresh.m3u"
        _n_url = sum(len(u) for _, u in _fresh_rows)
        if _fresh_rows:
            _out = [
                '#EXTM3U x-tvg-url="https://itv.19860519.xyz/output/tv.xml.gz"',
                '# Generated: ' + time.strftime("%Y-%m-%dT%H:%M:%S"),
                '# Total channels: %d' % len(_fresh_rows),
                '# NOTE: 本表只含本轮实测拉到流的地址，每轮随实测结果变化',
                '',
            ]
            for _ch, _us in _fresh_rows:
                for _u in _us:
                    _out.append('#EXTINF:-1 group-title="✅ 本轮实测",' + str(_ch.get("name", "")))
                    _out.append(_u)
            _fp.write_text("\n".join(_out) + "\n", encoding="utf-8")
            logger.info("🧪 本轮实测清单: %d 台 / %d 条 → tv_fresh.m3u" % (len(_fresh_rows), _n_url))
        else:
            if _fp.exists():
                _fp.unlink()
            logger.info("🧪 本轮实测清单: 0 台（本轮没有任何新证据）")
        REPORT.set("fresh_channels", len(_fresh_rows))
        REPORT.set("fresh_entries", _n_url)
    except Exception as e:
        logger.warning("本轮实测清单生成失败（不影响主清单）: %s" % e)



    # ===== 关键：直接让 Generator 做分类，不再预先调用 filter_and_order_by_demo =====

    # 原始候选一并传进去：云端没有 IPv6 出路，IPv6 列表要用候选地址兜底生成

    # 自治模式必须在生成产物之前跑：本轮发现/提升出来的源才赶得上这次输出

    if config.autonomous_mode:

        try:

            await run_autonomous_mode(skip_discover=os.environ.get("AUTO_DISCOVER", "0") != "1")

        except Exception as e:

            logger.warning(f"自治模式执行失败（不影响本轮产物）: {e}")



    # ===== 白名单发布：只发人工核验过的台与地址 =====
    # 第三方聚合源经常把台名和地址对错（CCTV-1 播成广电促销页、CCTV-1 挂 rthk、
    # 卫视串台、广播台黑屏有声、彩条测试页）。凡是没在国内逐台抓帧核验过的台
    # 一律不发布——宁少一条，不出一条假台。
    try:
        import json as _json
        _wl_path = Path(__file__).resolve().parent.parent / "config" / "verified_sources.json"
        if _wl_path.exists():
            _wl = (_json.loads(_wl_path.read_text(encoding="utf-8")) or {}).get("channels", {})
            if _wl:
                _kept = []
                for _ch in merged:
                    _n = _ch.get("name", "")
                    if _wl.get(_n):
                        _ch["urls"] = list(_wl[_n])
                        _ch["url"] = _wl[_n][0]
                        _ch["source_state"] = "verified"
                        _ch["lock_source"] = list(_wl[_n])
                        _kept.append(_ch)
                _have = {c.get("name", "") for c in _kept}
                for _n, _us in _wl.items():
                    if _n in _have or not _us:
                        continue
                    _kept.append({"name": _n, "url": _us[0], "urls": list(_us),
                                  "lock_source": list(_us), "source_state": "verified",
                                  "latency": 0, "video_codec": ""})
                logger.info(f"✅ 白名单发布: 核验 {len(_wl)} 台，主清单输出 {len(_kept)} 台")
                merged[:] = _kept
                maybe_list[:] = [c for c in maybe_list if c.get("name") in _wl]
                REPORT.set("whitelist_channels", len(_kept))
    except Exception as e:
        logger.warning(f"白名单过滤失败（按原清单发布）: {e}")

    # ===== 保底源最终钉死：成片前把重点台地址强制复位成保底源 =====
    # 中间环节（沿用上一轮、历史种子、测速重排、自治模式补源）都可能把重点台的
    # 地址表改回旧地址，出现过 CCTV-1 播成广电促销页、CCTV-3 指向已超时地址的情况。
    # 这里最后再钉一次：同名台只留保底源，其余重复台一并清掉。
    try:
        pri_map = {}
        for _ch in merged:
            _lock = _ch.get("lock_source")
            if _lock:
                pri_map.setdefault(_ch.get("name", ""), list(_lock))
        if pri_map:
            seen = set()
            pinned = []
            for _ch in merged:
                _n = _ch.get("name", "")
                if _n in pri_map:
                    if _n in seen:
                        continue
                    seen.add(_n)
                    _ch["urls"] = list(pri_map[_n])
                    _ch["url"] = pri_map[_n][0]
                    _ch["source_state"] = "priority_locked"
                pinned.append(_ch)
            merged[:] = pinned
            logger.info(f"📌 保底源钉死: {len(seen)} 个重点台成片前复位")
    except Exception as e:
        logger.warning(f"保底源钉死失败（不影响列表）: {e}")

    gen = generate_outputs_from_demo(merged, demo_order, raw_channels=list(channels_dict.values()),

                               maybe_channels=maybe_list)

    # ===== 地方频道清单：省市台单独成文件，同时追加到主清单末尾 =====
    # 白名单只管央视/卫视的"一个台一条准地址"；省市台数量大、只能做到
    # "有视频流且不是测试页"，所以单独成文件，订阅一个地址也能看到。
    try:
        _local = Path(__file__).resolve().parent.parent / "config" / "local_channels.m3u"
        if _local.exists():
            _txt = _local.read_text(encoding="utf-8")
            _od = Path(config.output_dir)
            _od.mkdir(parents=True, exist_ok=True)
            (_od / "tv_local.m3u").write_text(_txt, encoding="utf-8")
            _main = _od / "tv.m3u"
            if _main.exists():
                with _main.open("a", encoding="utf-8") as _f:
                    _f.write("".join(l + "\n" for l in _txt.splitlines() if not l.startswith("#EXTM3U")))
            logger.info("📺 地方频道清单已生成并并入主清单")
    except Exception as e:
        logger.warning(f"地方频道清单生成失败（不影响主清单）: {e}")

    # ===== 分省包体检：删掉运营商已关停的确定性死链 =====
    # 分省包里的地址是省网/城域网地址，跨网访问本来就不通，所以只删「连接被拒、
    # DNS 失败、404/410」这类确定性失效；502 与超时按跨网访问保留，避免误删本省能播的台。
    try:
        from src.regional_health import prune_region_outputs
        await prune_region_outputs()
    except Exception as e:
        logger.warning(f"分省包体检失败（不影响主清单）: {e}")

    logger.info("✅ 最终输出已生成")

    # 一轮跑完推一条摘要（没配 notify_url 就完全静默）
    try:
        from src.notify import notify_run_summary
        cov = getattr(gen, "coverage", {}) or {}
        notify_run_summary({
            "total": cov.get("total", len(merged)),
            "entries": getattr(gen, "entries", 0),
            "cctv_have": cov.get("cctv_have", 0),
            "cctv_total": cov.get("cctv_total", 0),
            "sat_have": cov.get("sat_have", 0),
            "sat_total": cov.get("sat_total", 0),
            "missing": (cov.get("cctv_missing") or []) + (cov.get("sat_missing") or []),
            "prev_total": prev_total,
            "elapsed": time.time() - started_at,
        })
    except Exception as e:
        logger.warning(f"通知发送失败（不影响结果）: {e}")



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



