import asyncio
from datetime import datetime
from pathlib import Path
from src.logger import logger
from src.database import get_db_cache
from src.source_pool.discoverer import SourceDiscoverer
from src.candidate.observer import CandidateObserver
from src.stable.manager import StableManager
from src.config_loader import config
from src.speed_tester import test_channels_concurrent

class IPTVOrchestrator:
    MAX_NEW_SOURCES_PER_RUN = 5000
    MAX_OBSERVE_PER_RUN = 3000
    MIN_CANDIDATE_THRESHOLD = 500  # 候选池最少观察源数

    def __init__(self, data_dir: Path = None):
        self.data_dir = data_dir or Path("data")
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.db = None
        self.discoverer = SourceDiscoverer(self.data_dir / "source_pool.json")
        self.candidate_observer = CandidateObserver()
        self.stable_manager = StableManager()
        self.stats = {"last_discover": None, "last_observe": None, "total_promoted": 0}

    async def _ensure_db(self):
        if self.db is None:
            self.db = await get_db_cache()

    async def discover_phase(self) -> dict:
        logger.info("="*50 + "\n阶段1: 发现新源（国内频道）\n" + "="*50)
        await self._ensure_db()
        try:
            new_sources = await asyncio.wait_for(
                self.discoverer.discover(self.db, filter_domestic=True, force_refresh=True),
                timeout=120
            )
            total_new = sum(len(s) for s in new_sources.values())
            self.stats["last_discover"] = datetime.now()
            if total_new == 0:
                logger.info("✅ 没有发现新源")
                return {}
            added = []
            count = 0
            for channel_name, sources in new_sources.items():
                for src in sources:
                    if count >= self.MAX_NEW_SOURCES_PER_RUN:
                        break
                    added.append((src.get_key(), channel_name, src.url))
                    count += 1
                if count >= self.MAX_NEW_SOURCES_PER_RUN:
                    break
            await self.candidate_observer.add_candidates_batch(added)
            logger.info(f"✅ 发现阶段完成: {len(added)} 个新源进入候选池")
            return new_sources
        except Exception as e:
            logger.error(f"❌ 发现新源阶段失败: {e}")
            return {}

    async def _speed_test_phase(self):
        await self._ensure_db()
        # 只测「还没被证实是死链」的候选，且按最久未检查轮转，避免每轮把上千个坏源重跑一遍
        # 单独兜异常：这一阶段失败不能把整条流水线（采集/生成）带崩
        try:
            limit = min(int(config.get("candidate_test_limit", 800)), self.MAX_OBSERVE_PER_RUN)
            rows = await self.db.query_observing_candidates(limit)
        except Exception as e:
            logger.warning(f"⚠️ 候选源查询失败，跳过本阶段: {e}")
            return

        if not rows:
            logger.info("📭 没有候选源需要测速")
            return

        logger.info("="*50 + "\n阶段1.5: 测速候选源\n" + "="*50)
        logger.info(f"📊 候选源测速: {len(rows)} 个（上限 {limit}，按 未失败/失败1次/冷却后复活 三桶配额轮转）")

        channels_dict = {}
        for row in rows:
            channels_dict[row["key"]] = {
                "name": row["name"],
                "url": row["url"],
                "source_key": row["key"],
            }

        logger.info(f"🔍 开始测速 {len(channels_dict)} 个候选源...")
        try:
            valid_channels = await test_channels_concurrent(channels_dict, report=False)
        except Exception as e:
            logger.warning(f"⚠️ 候选源测速失败，跳过本阶段: {e}")
            return
        logger.info(f"✅ 测速完成: {len(valid_channels)}/{len(channels_dict)} 个有效")
        # 被同主机去重/冻结跳过、以及失败的候选，也要推进 last_check，
        # 不然它们每轮都排在「最久未检查」队头，后面的候选永远轮不到，稳定池就涨不起来。
        try:
            valid_keys = {c.get("source_key") for c in valid_channels if isinstance(c, dict)}
            stale = [k for k in channels_dict if k not in valid_keys]
            if stale:
                await self.db.touch_candidates(stale)
                logger.info(f"🔁 本轮未通过/未测的候选已推后轮转: {len(stale)} 个")
        except Exception as e:
            logger.warning(f"⚠️ 候选轮转推进失败: {e}")
        # 注意：这里只负责测速与计数（update_candidate_latency 会按阈值标记 stable），
        # 真正的提升统一交给 promote_phase，避免「测一次就上线」绕过成功率门槛。

    async def observe_phase(self) -> list:
        logger.info("="*50 + "\n阶段2: 从缓存观察候选源\n" + "="*50)
        try:
            stats = await self.candidate_observer.get_statistics()
            if stats['observing'] == 0:
                logger.info("📭 没有候选源需要观察")
                return []
            stable_candidates = await self.candidate_observer.observe_batch_from_cache(
                batch_size=self.MAX_OBSERVE_PER_RUN
            )
            self.stats["last_observe"] = datetime.now()
            logger.info(f"✅ 观察阶段完成: {len(stable_candidates)} 个源达到稳定标准")
            return stable_candidates
        except Exception as e:
            logger.error(f"❌ 观察候选源阶段失败: {e}")
            return []

    async def promote_phase(self, stable_candidates: list = None, limit: int = 200) -> int:
        logger.info("="*50 + "\n阶段3: 提升稳定源\n" + "="*50)
        try:
            await self._ensure_db()
            promoted = 0
            if stable_candidates:
                pool = stable_candidates[:limit]
                for obs in pool:
                    existing = await self.stable_manager.get_stable_source(obs.channel_name)
                    if existing and existing.get('is_fixed') and not existing.get('auto_optimize', True):
                        continue
                    # 只在明显更快（>10%）时才替换，避免同级源来回抖动
                    if existing and existing.get('latency', 9999) <= (obs.avg_latency or 9999) * 1.1:
                        continue
                    if await self.stable_manager.promote_candidate(obs.channel_name, obs.url, obs.avg_latency, ""):
                        promoted += 1
                        await self.candidate_observer.mark_promoted(obs.source_key)
                        logger.debug(f"📌 已提升: {obs.channel_name}")
                self.stats["total_promoted"] += promoted
                logger.info(f"✅ 提升阶段完成: {promoted} 个源被提升")
                return promoted

            # 没有现成的 stable 列表时，从候选池按「最久未检查」轮转取，避免只盯着前 50 条
            rows = await self.db.get_candidates_for_promotion(limit=limit)
            if not rows:
                min_s = int(config.get("candidate_min_success", 2))
                min_r = float(config.get("candidate_min_success_rate", 0.5))
                saved = await self.candidate_observer.get_statistics()
                logger.info(f"📭 没有达到提升门槛的候选源：要求 success≥{min_s} 且成功率≥{min_r:.0%}"
                            f"（候选池 total={saved.get('total', 0)}, observing={saved.get('observing', 0)},"
                            f" stable={saved.get('stable', 0)}）")
                return 0
            for row in rows:
                name, url, latency = row['name'], row['url'], row['latency'] or 0
                existing = await self.stable_manager.get_stable_source(name)
                if existing and existing.get('is_fixed') and not existing.get('auto_optimize', True):
                    await self.db.touch_candidate(row['key'])
                    continue
                if existing and existing.get('latency', 9999) <= latency * 1.1:
                    await self.db.touch_candidate(row['key'])
                    continue
                if await self.stable_manager.promote_candidate(name, url, latency, ""):
                    promoted += 1
                    await self.candidate_observer.mark_promoted(row['key'])
                    logger.debug(f"📌 已提升: {name}")
            self.stats["total_promoted"] += promoted
            logger.info(f"✅ 提升阶段完成: {promoted} 个源被提升")
            return promoted
        except Exception as e:
            logger.error(f"❌ 提升稳定源阶段失败: {e}")
            return 0

    async def run_once(self, skip_discover: bool = False) -> dict:
        logger.info("🚀 IPTV 自治系统启动")

        # 自动补全候选池（若观察源不足）。以前只要 skip_discover=False 就必然全量发现，
        # 阈值判断形同虚设；而且 run.py 一直传 True，等于自动发现从来没跑过
        stats = await self.candidate_observer.get_statistics()
        if skip_discover:
            logger.info("⏭️ 跳过发现阶段（AUTO_DISCOVER 未开启）")
        elif stats['observing'] < self.MIN_CANDIDATE_THRESHOLD:
            logger.warning(f"⚠️ 候选池观察源仅 {stats['observing']} 个，少于阈值 {self.MIN_CANDIDATE_THRESHOLD}，执行全量发现")
            await self.discover_phase()
        else:
            logger.info(f"✅ 候选池观察源 {stats['observing']} 个，够用，跳过发现阶段")

        await self._speed_test_phase()
        await self.observe_phase()
        await self.promote_phase(None, limit=200)

        logger.info("📊 自治模式统计:")
        final_stats = await self.candidate_observer.get_statistics()
        logger.info(f"  候选池总数: {final_stats['total']}, 观察中: {final_stats['observing']}, 稳定: {final_stats['stable']}")
        logger.info(f"  本次新提升: {self.stats.get('total_promoted', 0)}")
        return self.stats


_orchestrator = None

async def run_autonomous_mode(skip_discover: bool = False):
    global _orchestrator
    if _orchestrator is None:
        _orchestrator = IPTVOrchestrator()
    return await _orchestrator.run_once(skip_discover=skip_discover)

