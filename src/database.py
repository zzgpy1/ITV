import aiosqlite
import hashlib
from datetime import datetime, timedelta
from typing import Optional, Dict, List
from src.config_loader import config
from src.logger import logger


class DatabaseCache:
    _instance = None
    _conn = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    async def init(self):
        if not config.database_enable:
            return
        try:
            config.data_dir.mkdir(parents=True, exist_ok=True)
            self._conn = await aiosqlite.connect(str(config.data_dir / "iptv_cache.db"))
            # WAL + NORMAL：热路径上每次写都会 commit，不调优的话 1.7 万次落盘能拖掉好几分钟
            await self._conn.execute("PRAGMA journal_mode=WAL")
            await self._conn.execute("PRAGMA synchronous=NORMAL")
            await self._conn.execute("PRAGMA temp_store=MEMORY")
            await self._create_tables()
            await self._migrate_from_blacklist()
            logger.info(f"✅ 数据库缓存已启用: {config.data_dir / 'iptv_cache.db'}")
        except Exception as e:
            logger.warning(f"⚠️ 数据库初始化失败: {e}")
            self._conn = None

    async def _create_tables(self):
        await self._conn.execute('''
            CREATE TABLE IF NOT EXISTS channel_cache (
                channel_key TEXT PRIMARY KEY,
                name TEXT,
                url TEXT,
                latency INTEGER,
                video_codec TEXT,
                updated_at TIMESTAMP
            )
        ''')
        await self._conn.execute('''
            CREATE TABLE IF NOT EXISTS raw_cache (
                url TEXT PRIMARY KEY,
                content TEXT,
                updated_at TIMESTAMP
            )
        ''')
        await self._conn.execute('''
            CREATE TABLE IF NOT EXISTS metadata (
                key TEXT PRIMARY KEY,
                value TEXT
            )
        ''')
        # 冻结表（替代旧 blacklist）
        await self._conn.execute('''
            CREATE TABLE IF NOT EXISTS frozen_sources (
                url TEXT PRIMARY KEY,
                reason TEXT,
                frozen_at TIMESTAMP,
                retest_after TIMESTAMP,
                fail_streak INTEGER DEFAULT 1
            )
        ''')
        await self._conn.execute('''
            CREATE TABLE IF NOT EXISTS speed_history (
                channel_key TEXT,
                url TEXT,
                timestamp TIMESTAMP,
                latency INTEGER,
                success INTEGER,
                PRIMARY KEY (channel_key, timestamp)
            )
        ''')
        await self._conn.execute('''
            CREATE TABLE IF NOT EXISTS candidate_pool (
                channel_key TEXT PRIMARY KEY,
                name TEXT,
                url TEXT,
                discovered_at TIMESTAMP,
                last_check TIMESTAMP,
                success_count INTEGER DEFAULT 0,
                fail_count INTEGER DEFAULT 0,
                avg_latency INTEGER DEFAULT 0,
                status TEXT DEFAULT 'observing'
            )
        ''')
        await self._conn.execute('''
            CREATE TABLE IF NOT EXISTS ffprobe_cache (
                url TEXT PRIMARY KEY,
                valid INTEGER,
                video_codec TEXT,
                has_video INTEGER,
                width INTEGER DEFAULT 0,
                height INTEGER DEFAULT 0,
                fps REAL DEFAULT 0,
                updated_at TIMESTAMP
            )
        ''')
        # 老库补列：分辨率/帧率是后加的，用 ALTER 补，重复执行会被 except 吞掉
        for col, decl in (("width", "INTEGER DEFAULT 0"), ("height", "INTEGER DEFAULT 0"), ("fps", "REAL DEFAULT 0")):
            try:
                await self._conn.execute(f'ALTER TABLE ffprobe_cache ADD COLUMN {col} {decl}')
            except Exception:
                pass
        # 失败计数单独存一张表：解冻会删 frozen_sources 行，计数不能跟着丢
        await self._conn.execute('''
            CREATE TABLE IF NOT EXISTS url_failures (
                url TEXT PRIMARY KEY,
                streak INTEGER DEFAULT 0,
                last_fail_at TIMESTAMP
            )
        ''')
        # 沿用计数：一条地址连续多少轮「只被沿用、没被实测通过」。
        # 以前沿用不看次数也不看时间，死台可以一轮一轮跟着走下去，榜单越滚越假。
        await self._conn.execute('''
            CREATE TABLE IF NOT EXISTS carry_stats (
                url TEXT PRIMARY KEY,
                rounds INTEGER DEFAULT 0,
                first_carried_at TIMESTAMP,
                last_carried_at TIMESTAMP
            )
        ''')
        await self._conn.execute('''
            CREATE TABLE IF NOT EXISTS stable_sources (
                channel_name TEXT PRIMARY KEY,
                url TEXT,
                latency INTEGER,
                video_codec TEXT,
                is_fixed INTEGER DEFAULT 0,
                auto_optimize INTEGER DEFAULT 1,
                promoted_at TIMESTAMP,
                last_verified TIMESTAMP,
                fail_count INTEGER DEFAULT 0,
                status TEXT DEFAULT 'active'
            )
        ''')
        await self._conn.execute('CREATE INDEX IF NOT EXISTS idx_channel_cache_updated ON channel_cache(updated_at)')
        await self._conn.execute('CREATE INDEX IF NOT EXISTS idx_speed_history_key_time ON speed_history(channel_key, timestamp)')
        await self._conn.execute('CREATE INDEX IF NOT EXISTS idx_candidate_status ON candidate_pool(status)')
        await self._conn.execute('CREATE INDEX IF NOT EXISTS idx_stable_channel ON stable_sources(channel_name)')
        await self._conn.execute('CREATE INDEX IF NOT EXISTS idx_frozen_retest ON frozen_sources(retest_after)')
        await self._conn.commit()

    async def _migrate_from_blacklist(self):
        """若存在旧 blacklist 表，迁移到 frozen_sources 后删除"""
        try:
            cursor = await self._conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='blacklist'"
            )
            row = await cursor.fetchone()
            await cursor.close()
            if not row:
                return
            # 迁移
            await self._conn.execute('''
                INSERT OR IGNORE INTO frozen_sources (url, reason, frozen_at, retest_after, fail_streak)
                SELECT url, COALESCE(reason, 'migrated'), COALESCE(added_at, ?), ?, COALESCE(fail_count, 1)
                FROM blacklist
            ''', (datetime.now().isoformat(), datetime.now().isoformat()))
            await self._conn.execute('DROP TABLE blacklist')
            await self._conn.commit()
            logger.info("🔁 已将旧 blacklist 表迁移至 frozen_sources")
        except Exception as e:
            logger.warning(f"迁移 blacklist 失败: {e}")

    # ------- 原始缓存 -------
    async def get_raw_source(self, url: str) -> Optional[str]:
        if not self._conn: return None
        cursor = await self._conn.execute('SELECT content, updated_at FROM raw_cache WHERE url = ?', (url,))
        row = await cursor.fetchone()
        await cursor.close()
        if row and datetime.now() - datetime.fromisoformat(row[1]) < timedelta(hours=config.cache_raw_hours):
            return row[0]
        return None

    async def set_raw_source(self, url: str, content: str):
        if not self._conn: return
        await self._conn.execute('INSERT OR REPLACE INTO raw_cache (url, content, updated_at) VALUES (?,?,?)',
                                 (url, content, datetime.now().isoformat()))
        await self._conn.commit()

    # ------- 测速缓存 -------
    async def get_speed_result(self, channel_key: str, max_age_hours: int = None) -> Optional[Dict]:
        if not self._conn: return None
        cursor = await self._conn.execute(
            'SELECT name, url, latency, video_codec, updated_at FROM channel_cache WHERE channel_key = ?', (channel_key,))
        row = await cursor.fetchone()
        await cursor.close()
        if row:
            age_limit = max_age_hours if max_age_hours is not None else config.cache_speed_hours
            try:
                age_h = (datetime.now() - datetime.fromisoformat(row[4])).total_seconds() / 3600.0
            except (TypeError, ValueError):
                return None
            if age_h < age_limit:
                # age_hours 一定要带出去：调用方要靠它判断「这条缓存有多新鲜」，
                # 7 小时前的成绩和 5 分钟前的成绩不能当同一件事用
                return {"name": row[0], "url": row[1], "latency": row[2], "video_codec": row[3],
                        "age_hours": round(age_h, 2)}
        return None

    async def set_speed_result(self, channel_key: str, channel_data: Dict):
        if not self._conn: return
        await self._conn.execute('''INSERT OR REPLACE INTO channel_cache (channel_key, name, url, latency, video_codec, updated_at)
                                    VALUES (?,?,?,?,?,?)''',
                                 (channel_key, channel_data.get("name",""), channel_data.get("url",""),
                                  channel_data.get("latency",9999), channel_data.get("video_codec",""),
                                  datetime.now().isoformat()))
        await self._conn.commit()

    async def save_speed_results(self, channels: List[Dict]):
        """批量写入测速缓存（key 与 channel_key() 保持一致，统一走 md5）"""
        if not self._conn or not channels: return
        now = datetime.now().isoformat()
        data = [(channel_key(ch.get("name", ""), ch.get("url", "")), ch.get("name",""), ch.get("url",""),
                 ch.get("latency",9999), ch.get("video_codec",""), now) for ch in channels if ch.get("url")]
        if not data:
            return
        await self._conn.executemany(
            '''INSERT OR REPLACE INTO channel_cache
               (channel_key, name, url, latency, video_codec, updated_at)
               VALUES (?,?,?,?,?,?)''', data)
        await self._conn.commit()

    # ------- 历史数据保留策略 -------
    async def cleanup_speed_history(self, keep_days: int = 7) -> int:
        """清理超过保留期的测速历史，避免 speed_history 无限膨胀"""
        if not self._conn: return 0
        cutoff = (datetime.now() - timedelta(days=keep_days)).isoformat()
        cursor = await self._conn.execute('DELETE FROM speed_history WHERE timestamp < ?', (cutoff,))
        await self._conn.commit()
        deleted = cursor.rowcount or 0
        if deleted > 0:
            logger.info(f"🧹 清理 {deleted} 条过期测速历史（保留 {keep_days} 天）")
        return deleted

    async def cleanup_candidate_pool(self, stale_days: int = 30) -> int:
        """回收长期未被提升的僵尸候选，避免候选池只进不出"""
        if not self._conn: return 0
        cutoff = (datetime.now() - timedelta(days=stale_days)).isoformat()
        cursor = await self._conn.execute(
            "DELETE FROM candidate_pool WHERE status = 'stable' AND COALESCE(last_check, discovered_at) < ?",
            (cutoff,)
        )
        await self._conn.commit()
        deleted = cursor.rowcount or 0
        if deleted > 0:
            logger.info(f"🧹 回收 {deleted} 个长期未提升的候选源（>{stale_days} 天）")
        return deleted

    # ------- 沿用计数（carry_stats） -------
    async def bump_carry(self, urls: List[str]) -> None:
        """本轮「只沿用、没实测通过」的地址计数 +1"""
        if not self._conn or not urls:
            return
        now = datetime.now().isoformat()
        await self._conn.executemany(
            '''INSERT INTO carry_stats (url, rounds, first_carried_at, last_carried_at)
               VALUES (?, 1, ?, ?)
               ON CONFLICT(url) DO UPDATE SET
                   rounds = carry_stats.rounds + 1,
                   last_carried_at = excluded.last_carried_at''',
            [(u, now, now) for u in urls]
        )
        await self._conn.commit()

    async def get_carry_rounds(self) -> Dict[str, int]:
        """url -> 已连续沿用的轮数"""
        if not self._conn:
            return {}
        cursor = await self._conn.execute('SELECT url, rounds FROM carry_stats')
        rows = await cursor.fetchall()
        await cursor.close()
        return {r[0]: int(r[1] or 0) for r in rows}

    async def clear_carry(self, urls: List[str]) -> None:
        """本轮实测通过的地址，清零沿用计数（重新证明过自己）"""
        if not self._conn or not urls:
            return
        await self._conn.executemany('DELETE FROM carry_stats WHERE url = ?', [(u,) for u in urls])
        await self._conn.commit()

    # ------- 冻结机制 -------
    async def freeze_source(self, url: str, reason: str = "连续失败", fail_streak: int = None):
        """冻结一个源，按失败次数指数退避计算 retest_after"""
        if not self._conn: return
        now = datetime.now()
        if fail_streak is None:
            cursor = await self._conn.execute('SELECT fail_streak FROM frozen_sources WHERE url = ?', (url,))
            row = await cursor.fetchone()
            await cursor.close()
            fail_streak = (row[0] if row else 0) + 1
        # 抖动宽限放在「写入侧」而不是「读取侧」：连续失败没到阈值就压根不写冻结行。
        # 以前是把阈值放在 get_frozen_set/is_frozen 里过滤，结果历史一万多行
        # （fail_streak 都停在 1）在阈值一抬到 2 之后集体失效，冷却整个失灵、
        # 每轮又回到全量重测 1.3 万条（实测 25 分钟）。
        min_streak = int(config.get("frozen_skip_min_streak", 2))
        if fail_streak < min_streak:
            return
        # 冷却阶梯：默认 4h → 12h → 24h → 72h → 7天。
        # 关键点是第一档必须比调度间隔（6 小时）长，否则「刚冻结的下一轮就全到期」，
        # 冻结等于没冻 —— 之前 1h/6h 两档就是这个问题。
        ladder = config.get("fail_cooldown_ladder_hours") or [12, 24, 72, 168]
        idx = min(max(fail_streak, 1), len(ladder)) - 1
        hours = float(ladder[idx])
        # 多次实测都拉不起来的地址，进入「长期失效」，默认永久不再回流（dead_source_retest_days: 0）。
        # 每轮回测几百上千条已确认死链纯属白烧 runner 时间，最后都会以 timeout/403 结束。
        # 想让它再测就把 dead_source_retest_days 改成 >0 的天数，复活逻辑会自动恢复。
        dead_threshold = int(config.get("dead_source_threshold", 8))
        if fail_streak >= dead_threshold:
            days = float(config.get("dead_source_retest_days", 0) or 0)
            if days <= 0:
                hours = 24 * 365 * 20      # 视作永不回流，但仍可人工解冻
                reason = "长期失效"
                logger.debug(f"⚰️ 源连续失败 {fail_streak} 次，永久停用: {url[:80]}")
            else:
                hours = 24 * days
                reason = "长期失效"
                logger.info(f"⚰️ 源连续失败 {fail_streak} 次，转入长期失效（{days:.0f} 天后再测）: {url[:80]}")
        retest_after = (now + timedelta(hours=hours)).isoformat()
        await self._conn.execute('''
            INSERT OR REPLACE INTO frozen_sources (url, reason, frozen_at, retest_after, fail_streak)
            VALUES (?, ?, ?, ?, ?)
        ''', (url, reason, now.isoformat(), retest_after, fail_streak))
        await self._conn.commit()

    async def unfreeze_source(self, url: str):
        """实测通过：解冻，并把连续失败计数一起清零（否则它会顶着旧计数继续被跳过）"""
        if not self._conn: return
        await self._conn.execute('DELETE FROM frozen_sources WHERE url = ?', (url,))
        await self._conn.execute('DELETE FROM url_failures WHERE url = ?', (url,))
        await self._conn.commit()

    async def unfreeze_urls(self, urls) -> int:
        """批量解冻（含连计数一起清）。用于「上一轮的线上地址」这种有通过证据的批量复活。"""
        if not self._conn or not urls:
            return 0
        lst = [u for u in dict.fromkeys(urls) if u]
        total = 0
        for i in range(0, len(lst), 400):
            chunk = lst[i:i + 400]
            ph = ",".join("?" * len(chunk))
            cur = await self._conn.execute(f'DELETE FROM frozen_sources WHERE url IN ({ph})', chunk)
            total += cur.rowcount or 0
            await self._conn.execute(f'DELETE FROM url_failures WHERE url IN ({ph})', chunk)
        await self._conn.commit()
        return total

    async def is_frozen(self, url: str) -> bool:
        """是否处于冻结状态：在冻结表里、且冷却期未结束。

        进表即代表「连续失败已达 frozen_skip_min_streak」，所以这里不再看 fail_streak
        （历史行那一列停在 1，用它做判断会让冷却整体失效）。
        """
        if not self._conn: return False
        cursor = await self._conn.execute('SELECT retest_after FROM frozen_sources WHERE url = ?', (url,))
        row = await cursor.fetchone()
        await cursor.close()
        if not row: return False
        try:
            return datetime.now() < datetime.fromisoformat(row[0])
        except Exception:
            return False

    async def take_revived_urls(self) -> List[str]:
        """取走本轮 reset_toxic_frozen 刚放回的地址（取一次就清空）。

        这批行已经被删掉了，用 get_sources_to_retest 再查必然是空 ——
        以前就是这个原因，复活额度每轮都白费（复活 1200 条、实际测 0 条）。
        """
        out = list(getattr(self, "_revived_urls", []) or [])
        self._revived_urls = []
        return out

    async def get_sources_to_retest(self, limit: int = 2000) -> List[str]:
        """获取到期可重测的冻结源 URL 列表"""
        if not self._conn: return []
        now = datetime.now().isoformat()
        dead_days = float(config.get("dead_source_retest_days", 0) or 0)
        skip_dead = " AND COALESCE(reason, '') <> '长期失效'" if dead_days <= 0 else ""
        cursor = await self._conn.execute(
            'SELECT url FROM frozen_sources WHERE retest_after <= ?' + skip_dead + ' LIMIT ?', (now, limit)
        )
        rows = await cursor.fetchall()
        await cursor.close()
        return [r[0] for r in rows]

    async def increment_fail_count(self, url: str) -> int:
        """连续失败计数：存在 url_failures 表里，不跟着冻结行一起被删。

        以前计数存在 frozen_sources.fail_streak 里，到期解冻是 DELETE 整行，
        计数跟着归零 —— 死链永远凑不到 dead_source_threshold，也就永远进不了长冷却，
        于是每轮都要把 1.3 万条重测一遍。
        """
        if not self._conn: return 0
        interval_min = int(config.get("fail_count_interval_minutes", 30))
        cursor = await self._conn.execute(
            'SELECT streak, last_fail_at FROM url_failures WHERE url = ?', (url,))
        row = await cursor.fetchone()
        await cursor.close()
        streak = (row[0] or 0) if row else 0
        last = row[1] if row else None
        # 短时间内（默认 30 分钟内）重复失败不叠加计数：
        # 否则连续几轮跑任务会把只是临时抽风的源迅速凑够 3 次、误冻结丢频道
        if last and interval_min > 0:
            try:
                if (datetime.now() - datetime.fromisoformat(last)).total_seconds() < interval_min * 60:
                    return streak
            except Exception:
                pass
        streak += 1
        await self._conn.execute(
            '''INSERT INTO url_failures (url, streak, last_fail_at) VALUES (?,?,?)
               ON CONFLICT(url) DO UPDATE SET streak = excluded.streak,
                                              last_fail_at = excluded.last_fail_at''',
            (url, streak, datetime.now().isoformat()))
        await self._conn.commit()
        await self.freeze_source(url, "连续失败" if streak > 1 else "首次失败", streak)
        return streak

    async def get_fail_streaks(self) -> Dict[str, int]:
        """当前所有地址的连续失败计数（真实口径，存在 url_failures 表）。

        「上轮验证」判定要用它而不是 frozen_sources.fail_streak：后者是历史遗留列，
        老行全都停在 1，拿它当「失败次数」会得出完全错误的结论。
        """
        if not self._conn: return {}
        cursor = await self._conn.execute('SELECT url, streak FROM url_failures')
        rows = await cursor.fetchall()
        await cursor.close()
        return {r[0]: int(r[1] or 0) for r in rows}

    async def clear_fail_streak(self, urls: List[str]) -> None:
        """实测通过 = 重新证明过自己，连续失败计数清零（冻结行由 unfreeze 处理）"""
        if not self._conn or not urls:
            return
        await self._conn.executemany('DELETE FROM url_failures WHERE url = ?', [(u,) for u in urls])
        await self._conn.commit()

    async def get_frozen_count(self) -> int:
        if not self._conn: return 0
        cursor = await self._conn.execute('SELECT COUNT(*) FROM frozen_sources')
        row = await cursor.fetchone()
        await cursor.close()
        return row[0] if row else 0

    async def reset_toxic_frozen(self, threshold: int = 5000) -> int:
        """解冻已经到期的源，让它们重新排队复测；**不再整表清空**。

        以前是「冻结条数超过 threshold 就把整张表删掉重来」，后果很直接：
        每轮一开始冻结表都被清光，一万多条死地址全部重新排队，
        于是每轮都要把整个源池重测一遍（实测 13k 条、15 分钟起）。
        现在只按 `retest_after` 到期解冻，死的地址越攒越多、活的一直复用，
        本轮实际要测的量会一轮比一轮少。
        """
        if not self._conn: return 0
        cursor = await self._conn.execute("DELETE FROM frozen_sources WHERE reason = '永久失效'")
        legacy = cursor.rowcount or 0
        await self._conn.commit()
        if legacy:
            logger.warning(f"🔓 解冻历史永久黑名单 {legacy} 条（重新纳入失败计数体系）")

        # 到期的冻结源：按「每轮复活配额」放回来，超出的推迟到下一轮。
        # 又不变成全量重测 —— 冷却就白做了。
        now = datetime.now()
        # 一次性迁移：旧逻辑把阈值当 1 用，冻结行越攒越多、fail_streak 全停在 1，
        # 这些地址大多只是抖了一下，却被冷藏到 12h/24h/72h 之后。把它们提前到期，
        # 交给下面的复活配额分批放回。新逻辑只写 streak≥2 的行，不会再命中这里，所以幂等。
        try:
            cur = await self._conn.execute(
                'UPDATE frozen_sources SET retest_after = ? '
                'WHERE COALESCE(fail_streak, 0) <= 1 AND retest_after > ?',
                (now.isoformat(), now.isoformat()))
            hist = cur.rowcount or 0
            if hist:
                logger.info(f"🩹 历史抖动行提前到期 {hist} 条（fail_streak≤1，交给本轮复活配额分批放回）")
            await self._conn.commit()
        except Exception as e:
            logger.warning(f"历史抖动行迁移失败: {e}")

        dead_days = float(config.get("dead_source_retest_days", 0) or 0)
        # 一次性迁移：已连续失败到阈值的历史行，直接打上「长期失效」并推到远期。
        # 以前它们是 7 天冷却一次，每轮复活队列里塞满这些永远不会通的地址（实测一轮里
        # 1945 条中 907 条失败，大半是这批），白烧 runner 时间。dead_source_retest_days
        # 设成 >0 时可以关掉这个行为（那就按天数正常回流）。
        if dead_days <= 0:
            try:
                far = (now + timedelta(days=365 * 20)).isoformat()
                dead_th = int(config.get("dead_source_threshold", 8))
                cur = await self._conn.execute(
                    "UPDATE frozen_sources SET reason = ?, retest_after = ? "
                    "WHERE COALESCE(fail_streak, 0) >= ? AND COALESCE(reason, '') <> ?",
                    ("长期失效", far, dead_th, "长期失效"))
                n_dead = cur.rowcount or 0
                if n_dead:
                    logger.info(f"⚰️ 历史死链一次性停用 {n_dead} 条（连续失败≥{dead_th} 次，不再回流复测）")
                await self._conn.commit()
            except Exception as e:
                logger.warning(f"历史死链停用失败: {e}")

        quota = int(config.get("revive_quota_per_round", 600))
        deferred = 0
        # 长期失效的地址不再进入复活队列（dead_source_retest_days > 0 时照旧按天数回流）
        skip_dead = " AND COALESCE(reason, '') <> '长期失效'" if dead_days <= 0 else ""
        cursor = await self._conn.execute(
            'SELECT url FROM frozen_sources WHERE retest_after IS NOT NULL AND retest_after <= ?'
            + skip_dead +
            ' ORDER BY retest_after ASC LIMIT ?', (now.isoformat(), quota))
        due_urls = [r[0] for r in await cursor.fetchall()]
        await cursor.close()
        if due_urls:
            await self._conn.executemany('DELETE FROM frozen_sources WHERE url = ?', [(u,) for u in due_urls])
            # 记下来给测速阶段用：这一批刚被删行，再去查 get_sources_to_retest 查不到，
            # 以前就是这么白丢了一整轮复活额度（复活 1200 条、实际 retest=0、一条没测）。
            self._revived_urls = list(due_urls)
            # 其余到期的先推迟到下一轮（+6h），保证本轮队列不被死链撑爆
            nxt = (now + timedelta(hours=float(config.get("freeze_defer_hours", 6)))).isoformat()
            cur = await self._conn.execute(
                'UPDATE frozen_sources SET retest_after = ? WHERE retest_after IS NOT NULL AND retest_after <= ?'
                + skip_dead,
                (nxt, now.isoformat()))
            deferred = cur.rowcount or 0
            await self._conn.commit()
        due = len(due_urls)
        staying = await self.get_frozen_count()
        if due or staying:
            logger.info(f"❄️ 冻结到期复活 {due} 条（每轮配额 {quota}），其余 {deferred} 条推迟到下一轮，"
                        f"仍在冷却 {staying} 条（本轮不重测）")
        return due + legacy

    async def cleanup_frozen(self) -> int:
        """清理长期未再失败的计数残留，保留仍在退避中的有效冻结"""
        if not self._conn: return 0
        # 仅清理 fail_streak 未达阈值、且最后失败时间已超过保留期的记录
        cutoff = (datetime.now() - timedelta(days=7)).isoformat()
        cursor = await self._conn.execute(
            'DELETE FROM frozen_sources WHERE fail_streak < ? AND COALESCE(frozen_at, retest_after) < ?',
            (config.max_retry_before_blacklist, cutoff)
        )
        await self._conn.commit()
        deleted = cursor.rowcount or 0
        if deleted > 0:
            logger.info(f"🧹 清理 {deleted} 条过期的失败计数记录")
        return deleted

    # 兼容旧方法名
    async def add_to_blacklist(self, url: str, reason: str = "多次失败"):
        await self.freeze_source(url, reason)

    async def is_blacklisted(self, url: str) -> bool:
        return await self.is_frozen(url)

    async def get_blacklist_count(self) -> int:
        return await self.get_frozen_count()

    async def cleanup_blacklist(self) -> int:
        return await self.cleanup_frozen()

    # ------- 候选池 -------
    async def add_to_candidate(self, channel_key: str, name: str, url: str, latency: int = 0):
        """加入候选池；已存在时保留累计计数，只刷新状态与延迟"""
        if not self._conn: return
        now = datetime.now().isoformat()
        await self._conn.execute('''
            INSERT INTO candidate_pool
                (channel_key, name, url, discovered_at, last_check, success_count, fail_count, avg_latency, status)
            VALUES (?,?,?,?,?,0,0,?,'observing')
            ON CONFLICT(channel_key) DO UPDATE SET
                name = CASE WHEN excluded.name <> '' THEN excluded.name ELSE candidate_pool.name END,
                url = CASE WHEN excluded.url <> '' THEN excluded.url ELSE candidate_pool.url END,
                last_check = excluded.last_check,
                avg_latency = CASE WHEN excluded.avg_latency > 0 THEN excluded.avg_latency ELSE candidate_pool.avg_latency END
        ''', (channel_key, name, url, now, now, latency))
        await self._conn.commit()

    async def update_candidate_latency(self, channel_key: str, latency: int, success: bool):
        if not self._conn: return
        cursor = await self._conn.execute('SELECT success_count, fail_count, avg_latency FROM candidate_pool WHERE channel_key = ?', (channel_key,))
        row = await cursor.fetchone()
        await cursor.close()
        if row:
            sc, fc, avg = row[0] or 0, row[1] or 0, row[2] or 0
            if success:
                sc += 1
                avg = (avg * (sc - 1) + latency) // sc if sc > 0 else latency
            else:
                fc += 1
            total = sc + fc
            rate = (sc / total) if total else 0.0
            min_success = int(config.get("candidate_min_success", 3))
            min_rate = float(config.get("candidate_min_success_rate", 0.5))
            max_latency = int(config.get("candidate_max_latency", 3000))
            status = 'stable' if (sc >= min_success and rate >= min_rate and 0 < avg <= max_latency) else 'observing'
            await self._conn.execute('''UPDATE candidate_pool SET success_count=?, fail_count=?, avg_latency=?, last_check=?, status=?
                                        WHERE channel_key=?''', (sc, fc, avg, datetime.now().isoformat(), status, channel_key))
        # 不存在就什么都不做：主流程（订阅源）的地址本来就不在候选池里，
        # 以前这里会以空 name/url 插一条 observing 记录，一轮上千条垃圾行
        await self._conn.commit()

    async def get_candidate_stats_batch(self) -> Dict[str, Dict]:
        if not self._conn: return {}
        cursor = await self._conn.execute('SELECT channel_key, success_count, fail_count, avg_latency FROM candidate_pool')
        rows = await cursor.fetchall()
        return {r[0]: {'success': r[1], 'fail': r[2], 'avg': r[3]} for r in rows}

    async def get_candidates_by_status(self, status: str, limit: int = 3000) -> List[Dict]:
        if not self._conn: return []
        cursor = await self._conn.execute(
            '''SELECT channel_key, name, url, success_count, fail_count, avg_latency
               FROM candidate_pool WHERE status = ? ORDER BY discovered_at ASC LIMIT ?''',
            (status, limit))
        rows = await cursor.fetchall()
        await cursor.close()
        return [{'key': r[0], 'name': r[1] or '', 'url': r[2] or '',
                 'success': r[3], 'fail': r[4], 'avg': r[5]} for r in rows]

    async def set_candidate_status(self, channel_key: str, status: str):
        if not self._conn: return
        await self._conn.execute('UPDATE candidate_pool SET status = ? WHERE channel_key = ?',
                                 (status, channel_key))
        await self._conn.commit()

    async def get_candidate_statistics(self) -> Dict[str, int]:
        stats = {'total': 0, 'observing': 0, 'stable': 0, 'promoted': 0, 'rejected': 0}
        if not self._conn: return stats
        cursor = await self._conn.execute('SELECT status, COUNT(*) FROM candidate_pool GROUP BY status')
        rows = await cursor.fetchall()
        await cursor.close()
        for status, count in rows:
            stats['total'] += count
            if status in stats:
                stats[status] = count
        return stats

    async def add_candidates_batch(self, sources: List[tuple]):
        """一次 executemany + 一次 commit（原先逐条 commit，5000 条能拖满超时）"""
        if not self._conn or not sources: return
        now = datetime.now().isoformat()
        rows = [(k, n or '', u or '', now, now) for k, n, u in sources]
        await self._conn.executemany(
            '''INSERT INTO candidate_pool
                 (channel_key, name, url, discovered_at, last_check, success_count, fail_count, avg_latency, status)
               VALUES (?,?,?,?,?,0,0,0,'observing')
               ON CONFLICT(channel_key) DO UPDATE SET
                 name = CASE WHEN excluded.name <> '' THEN excluded.name ELSE candidate_pool.name END,
                 url = CASE WHEN excluded.url <> '' THEN excluded.url ELSE candidate_pool.url END,
                 last_check = excluded.last_check''', rows)
        await self._conn.commit()

    async def query_observing_candidates(self, limit: int = 800) -> List[Dict]:
        """按「配额 + 最久未检查」挑本轮要测的候选。

        以前一条 `fail_count < 2` 把失败两次的全锁死：观察池 1022 个，能测的只剩 11 个，
        那些源永远不会被再试一次，稳定池自然 0 提升。现在分三桶：
          fresh  未失败过的（主力，60%）
          retry  失败 1 次的（30%，再给一次机会）
          revive 失败 ≥2 次但已冷却够久的（10%，慢慢复活，不至于永久封印）
        还没测过的排最前，避免新候选永远排不上队。
        """
        if not self._conn:
            return []
        limit = max(1, int(limit))
        q_fresh = max(1, int(limit * float(config.get("candidate_quota_fresh", 0.6))))
        q_retry = max(1, int(limit * float(config.get("candidate_quota_retry", 0.3))))
        q_revive = max(0, limit - q_fresh - q_retry)
        cooldown_h = float(config.get("candidate_revive_hours", 24))
        revive_before = (datetime.now() - timedelta(hours=cooldown_h)).isoformat()

        buckets = [
            ("fresh", q_fresh, "COALESCE(fail_count,0)=0", ()),
            ("retry", q_retry, "COALESCE(fail_count,0)=1", ()),
            ("revive", q_revive, "COALESCE(fail_count,0)>=2 AND COALESCE(last_check, discovered_at) < ?",
             (revive_before,)),
        ]
        out: List[Dict] = []
        seen = set()
        for _tag, quota, cond, params in buckets:
            if quota <= 0:
                continue
            cursor = await self._conn.execute(
                f'''SELECT channel_key, name, url FROM candidate_pool
                    WHERE status = 'observing' AND {cond}
                    ORDER BY COALESCE(last_check, discovered_at) ASC
                    LIMIT ?''', params + (quota,))
            rows = await cursor.fetchall()
            await cursor.close()
            for r in rows:
                if r[0] in seen:
                    continue
                seen.add(r[0])
                out.append({'key': r[0], 'name': r[1], 'url': r[2]})
        return out

    async def get_frozen_set(self) -> set:
        """当前仍在冻结期的 URL 集合：一次查询代替逐条 is_frozen（1.7 万次串行查询）

        注意不要再按 fail_streak 过滤：进表即已达标（阈值在 freeze_source 写入时判定），
        历史上这一列长期停在 1，按它过滤会让整张表失效。
        """
        if not self._conn: return set()
        now = datetime.now()
        cursor = await self._conn.execute('SELECT url, retest_after FROM frozen_sources')
        rows = await cursor.fetchall()
        await cursor.close()
        out = set()
        for url, retest_after in rows:
            try:
                if retest_after and now < datetime.fromisoformat(retest_after):
                    out.add(url)
            except (TypeError, ValueError):
                continue
        return out

    async def get_candidates_for_promotion(self, limit: int = 500) -> List[Dict]:
        if not self._conn: return []
        cursor = await self._conn.execute('''SELECT channel_key, name, url, avg_latency, success_count, fail_count
                                             FROM candidate_pool WHERE status = 'stable' AND fail_count < 3
                                             ORDER BY last_check ASC LIMIT ?''', (limit,))
        rows = await cursor.fetchall()
        await cursor.close()
        return [{'key': r[0], 'name': r[1], 'url': r[2], 'latency': r[3], 'success': r[4], 'fail': r[5]} for r in rows]

    async def touch_candidate(self, channel_key: str):
        """刷新候选的检查时间，用于提升阶段的公平轮转"""
        if not self._conn: return
        await self._conn.execute('UPDATE candidate_pool SET last_check = ? WHERE channel_key = ?',
                                 (datetime.now().isoformat(), channel_key))
        await self._conn.commit()

    async def touch_candidates(self, channel_keys: List[str]):
        """批量刷新检查时间：本轮被同主机去重/冻结跳过的候选也要推后，
        否则它们的 last_check 永远最早，每轮都霸占队头，后面的行永远轮不到。"""
        if not self._conn or not channel_keys: return
        now = datetime.now().isoformat()
        await self._conn.executemany(
            'UPDATE candidate_pool SET last_check = ? WHERE channel_key = ?',
            [(now, k) for k in channel_keys]
        )
        await self._conn.commit()

    # ------- 速度历史 -------
    async def save_speed_history(self, channel_key: str, url: str, latency: int, success: bool):
        if not self._conn: return
        await self._conn.execute('INSERT OR REPLACE INTO speed_history (channel_key, url, timestamp, latency, success) VALUES (?,?,?,?,?)',
                                 (channel_key, url, datetime.now().isoformat(), latency, 1 if success else 0))
        await self._conn.commit()

    async def get_speed_history(self, channel_key: str, days: int = 30) -> List[Dict]:
        if not self._conn: return []
        cutoff = (datetime.now() - timedelta(days=days)).isoformat()
        cursor = await self._conn.execute('SELECT timestamp, latency, success FROM speed_history WHERE channel_key = ? AND timestamp > ? ORDER BY timestamp ASC',
                                          (channel_key, cutoff))
        rows = await cursor.fetchall()
        return [{'timestamp': r[0], 'latency': r[1], 'success': r[2]} for r in rows]

    # ------- 稳定源 -------
    async def get_stable_source(self, channel_name: str) -> Optional[Dict]:
        if not self._conn: return None
        cursor = await self._conn.execute('SELECT * FROM stable_sources WHERE channel_name = ?', (channel_name,))
        row = await cursor.fetchone()
        await cursor.close()
        if row:
            return {
                'channel_name': row[0], 'url': row[1], 'latency': row[2], 'video_codec': row[3],
                'is_fixed': bool(row[4]), 'auto_optimize': bool(row[5]), 'promoted_at': row[6],
                'last_verified': row[7], 'fail_count': row[8], 'status': row[9]
            }
        return None

    async def upsert_stable_source(self, channel_name: str, url: str, latency: int, video_codec: str = '',
                                   is_fixed: bool = False, auto_optimize: bool = True):
        if not self._conn: return
        await self._conn.execute('''INSERT OR REPLACE INTO stable_sources
                                    (channel_name, url, latency, video_codec, is_fixed, auto_optimize, promoted_at, last_verified, fail_count, status)
                                    VALUES (?,?,?,?,?,?,?,?,?,?)''',
                                 (channel_name, url, latency, video_codec, 1 if is_fixed else 0, 1 if auto_optimize else 0,
                                  datetime.now().isoformat(), datetime.now().isoformat(), 0, 'active'))
        await self._conn.commit()

    async def set_stable_status(self, channel_name: str, status: str):
        if not self._conn: return
        await self._conn.execute('UPDATE stable_sources SET status = ? WHERE channel_name = ?',
                                 (status, channel_name))
        await self._conn.commit()

    async def delete_stable_source(self, channel_name: str):
        if not self._conn: return
        await self._conn.execute('DELETE FROM stable_sources WHERE channel_name = ?', (channel_name,))
        await self._conn.commit()

    async def touch_stable_verified(self, urls: List[str]) -> int:
        """把本轮真拉过流的地址，在稳定源表里记一次「刚刚验证过」。
        以前 last_verified 只在提升时写一次，之后就永远停在提升那天，
        谁也不知道这个"稳定源"到底是刚测过还是三个月前测过。
        """
        if not self._conn or not urls:
            return 0
        now = datetime.now().isoformat()
        cur = await self._conn.executemany(
            'UPDATE stable_sources SET last_verified = ? WHERE url = ?', [(now, u) for u in urls])
        await self._conn.commit()
        return cur.rowcount or 0

    async def get_all_stable_sources(self) -> Dict[str, Dict]:
        if not self._conn: return {}
        cursor = await self._conn.execute('SELECT * FROM stable_sources')
        rows = await cursor.fetchall()
        result = {}
        for row in rows:
            result[row[0]] = {
                'url': row[1], 'latency': row[2], 'video_codec': row[3],
                'is_fixed': bool(row[4]), 'auto_optimize': bool(row[5]),
                'promoted_at': row[6], 'last_verified': row[7],
                'fail_count': row[8], 'status': row[9]
            }
        return result

    async def update_stable_status(self, channel_name: str, fail_count: int = None, status: str = None):
        if not self._conn: return
        updates, params = [], []
        if fail_count is not None:
            updates.append("fail_count=?")
            params.append(fail_count)
        if status is not None:
            updates.append("status=?")
            params.append(status)
        if not updates: return
        updates.append("last_verified=?")
        params.append(datetime.now().isoformat())
        params.append(channel_name)
        allowed = {"url", "latency", "video_codec", "is_fixed", "auto_optimize",
                   "status", "fail_count", "updated_at"}
        updates = [u for u in updates if u.split("=")[0].strip() in allowed]
        if not updates:
            return
        await self._conn.execute(f"UPDATE stable_sources SET {','.join(updates)} WHERE channel_name = ?", params)
        await self._conn.commit()

    # ------- FFprobe缓存 -------
    async def get_cached_probe_result(self, url: str) -> Optional[Dict]:
        try:
            cursor = await self._conn.execute(
                'SELECT valid, video_codec, has_video, width, height, fps, updated_at FROM ffprobe_cache WHERE url = ?', (url,))
            row = await cursor.fetchone()
            if row:
                # 通过的结果按 ffprobe_cache_hours 复用；失败的结果只缓存很短时间（默认 60 分钟），
                # 否则一次网络抖动就会让这个源 7 天内不再被验证，永久从输出里消失。
                hours = (config.ffprobe_cache_hours if row[0]
                         else int(config.get("ffprobe_negative_cache_minutes", 60)) / 60.0)
                if datetime.now() - datetime.fromisoformat(row[6]) < timedelta(hours=hours):
                    return {"valid": bool(row[0]), "video_codec": row[1], "has_video": bool(row[2]),
                            "width": int(row[3] or 0), "height": int(row[4] or 0), "fps": float(row[5] or 0)}
        except: pass
        return None

    async def save_probe_result(self, url: str, result: dict):
        try:
            await self._conn.execute(
                'INSERT OR REPLACE INTO ffprobe_cache (url, valid, video_codec, has_video, width, height, fps, updated_at) '
                'VALUES (?,?,?,?,?,?,?,?)',
                (url, 1 if result.get("valid") else 0, result.get("video_codec", ""),
                 1 if result.get("has_video") else 0,
                 int(result.get("width") or 0), int(result.get("height") or 0),
                 float(result.get("fps") or 0), datetime.now().isoformat()))
            await self._conn.commit()
        except: pass

    async def close(self):
        if self._conn:
            await self._conn.close()
            self._conn = None

    async def vacuum(self) -> bool:
        """大批量删除后回收磁盘空间（VACUUM 必须在事务之外执行）"""
        if not self._conn: return False
        try:
            await self._conn.commit()
            await self._conn.execute('VACUUM')
            await self._conn.commit()
            logger.info("🗜️ 数据库已压缩（VACUUM）")
            return True
        except Exception as e:
            logger.warning(f"数据库压缩失败: {e}")
            return False


_db_cache = None


async def get_db_cache() -> DatabaseCache:
    global _db_cache
    if _db_cache is None:
        _db_cache = DatabaseCache()
        await _db_cache.init()
    elif _db_cache._conn is None:
        await _db_cache.init()
    return _db_cache


def channel_key(name: str, url: str) -> str:
    return hashlib.md5(f"{name}|{url}".encode()).hexdigest()


