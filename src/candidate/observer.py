from datetime import datetime
from typing import List
from src.logger import logger
from src.database import get_db_cache
from src.candidate.models import ObservationResult, CandidateStatus
from src.config_loader import config


class CandidateObserver:
    MIN_SUCCESS_COUNT = config.candidate_min_success
    MIN_SUCCESS_RATE = config.candidate_min_success_rate
    MAX_AVG_LATENCY = config.candidate_max_latency
    MAX_OBSERVE_PER_RUN = 3000

    def __init__(self):
        self.db = None

    async def _ensure_db(self):
        if self.db is None:
            self.db = await get_db_cache()

    async def add_candidate(self, source_key: str, channel_name: str, url: str):
        await self._ensure_db()
        await self.db.add_to_candidate(source_key, channel_name, url)

    async def add_candidates_batch(self, sources: List[tuple]):
        await self._ensure_db()
        await self.db.add_candidates_batch(sources)

    async def observe_batch_from_cache(self, batch_size: int = None) -> List[ObservationResult]:
        """从候选池挑出达到稳定标准的源。

        以前是「先查 key 列表，再逐条 SELECT name/url」的 N+1 查询（最多 3000 次），
        现在一次取全字段；达标写回也走 db.set_candidate_status。
        """
        if batch_size is None:
            batch_size = self.MAX_OBSERVE_PER_RUN
        await self._ensure_db()

        rows = await self.db.get_candidates_by_status("observing", limit=batch_size)
        if not rows:
            return []

        stable_results = []
        for idx, row in enumerate(rows, 1):
            obs = ObservationResult(source_key=row["key"], channel_name=row["name"], url=row["url"])
            obs.success_count = row["success"] or 0
            obs.fail_count = row["fail"] or 0
            obs.avg_latency = row["avg"] or 0
            obs.check_count = obs.success_count + obs.fail_count
            obs.last_check = datetime.now()

            if obs.check_count >= self.MIN_SUCCESS_COUNT:
                rate_ok = obs.success_rate >= self.MIN_SUCCESS_RATE
                lat_ok = 0 < obs.avg_latency <= self.MAX_AVG_LATENCY
                if rate_ok and lat_ok:
                    obs.status = CandidateStatus.STABLE
                    await self.db.set_candidate_status(row["key"], "stable")
                    stable_results.append(obs)
                    logger.debug(f"✅ 候选源稳定: {obs.channel_name} "
                                 f"(成功率 {obs.success_rate:.2%}, 延迟 {obs.avg_latency}ms)")
            if idx % 100 == 0:
                logger.info(f"  📊 观察进度: {idx}/{len(rows)}，稳定 {len(stable_results)} 个")
        return stable_results

    async def get_stable_candidates(self) -> List[ObservationResult]:
        await self._ensure_db()
        rows = await self.db.get_candidates_by_status("stable", limit=self.MAX_OBSERVE_PER_RUN)
        result = []
        for row in rows:
            obs = ObservationResult(source_key=row["key"], channel_name=row["name"], url=row["url"])
            obs.avg_latency = row["avg"] or 0
            obs.success_count = row["success"] or 0
            obs.fail_count = row["fail"] or 0
            obs.status = CandidateStatus.STABLE
            result.append(obs)
        return result

    async def mark_promoted(self, source_key: str):
        await self._ensure_db()
        await self.db.set_candidate_status(source_key, "promoted")

    async def get_statistics(self) -> dict:
        await self._ensure_db()
        return await self.db.get_candidate_statistics()
