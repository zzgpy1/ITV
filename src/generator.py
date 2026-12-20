# src/generator.py
"""输出生成器 - 别名前置 + 城市映射兜底 + Demo 顺序输出 + 非电视内容过滤"""

import json
import re
from typing import List, Dict, Tuple, Optional
from datetime import datetime

from src.config_loader import config
from src.constants import PROVINCES
from src.logger import logger
from src.demo_filter import parse_demo_order_with_categories, detect_province, match_channel_name
from src.alias_matcher import get_alias_matcher


CCTV_CATEGORY = "📺央视频道"
SATELLITE_CATEGORY = "📡卫视频道"
HKMT_CATEGORY = "🌊港·澳·台"
OTHER_CATEGORY = "🧩其他频道"
CATEGORY_PREFIXES = ("☘️", "📺", "📡", "🌊")


# ========== 频道名（英文/别名）→ 可识别中文名（仅用于分类判断，不改变输出名） ==========
CHANNEL_CLASSIFY_ALIAS = {
    # 英文地方台/卫视 → 中文名
    'Baicheng TV': '白城',
    'Siping TV': '四平',
    'Tonghua TV': '通化',
    'Harbin Comprehensive News Channel': '哈尔滨新闻综合',
    'Harbin Movie Channel': '哈尔滨影视',
    'Hebei TV': '河北卫视',
    'Hunan TV': '湖南卫视',
    'Hunan Economy Channel': '湖南经视',
    'Guangdong Satellite TV': '广东卫视',
    'Guangxi Variety & Travel Channel': '广西综艺旅游',
    'Jiangsu Public & News Channel': '江苏公共新闻',
    'Kangba TV': '康巴卫视',
    'Lanzhou Comprehensive News Channel': '兰州新闻综合',
    'Lanzhou Culture & Tourism Channel': '兰州文旅',
    'Jingmen Comprehensive News Channel': '荆门新闻综合',
    'Xizang TV Tibetan': '西藏藏语',
    'Zhejiang International Channel': '浙江国际',
    'Zhejiang TV International': '浙江国际',
    'Yichang Sanxia Travel & Life Channel': '宜昌三峡文旅',
    'Yichang Sanxia General Channel': '宜昌三峡综合',
    'Chaozhou Public Channel': '潮州公共',
    'Chifeng Comprehensive News Chanel': '赤峰综合',
    'Chuxiong News Channel': '楚雄新闻',
    'Dongguan Comprehensive News Channel': '东莞综合',
    'Hebi News Channel': '鹤壁新闻',
    'Nei Monggol TV': '内蒙古卫视',
    'Nei Monggol TV 2 Mongolian Culture Channel': '内蒙古蒙语文化',
    'Anhui TV': '安徽卫视',
    'Guangzhou TV': '广州综合',
    'QTV-1': '青岛新闻综合',
    'QTV-2': '青岛生活',
    'QTV-3': '青岛影视',
    'QTV-4': '青岛教育',
    'QTV-6': '青岛城阳',
    'Xinjiang TV 2': '新疆TV2',
    'Xinjiang TV 3': '新疆TV3',
    'Xinjiang TV 5': '新疆TV5',
    'Xinjiang TV 8': '新疆TV8',

    # 中文别名 → 可识别全名（补省份信息）
    '第一财经': '上海第一财经',
    '数码时代': '浙江数码时代',
    '钱江都市': '浙江钱江都市',
    '长影频道': '吉林长影频道',
}


# ========== 非电视频道内容（直接跳过，不输出） ==========
SKIP_PATTERNS = [
    # 春晚录像
    re.compile(r'\d{4}\s*年?春晚|春晚\s*\d{4}'),
    # 电影/点播片库（不是直播电视频道）
    re.compile(r'^电影[_\-\s·]|^电影$|经典电影|^影院|院线|^点播|VOD', re.IGNORECASE),
    re.compile(r'^(电视剧|动漫|综艺|纪录片)_'),
    # 服务端/负载均衡的内部频道（“服务器01 未知”之类）
    re.compile(r'^服务器\s*\d*$|^服务器\s*\d+\s|^server\s*\d*$|^服务器\d+'),
    # 单部剧/单片循环台、明星点播台
    re.compile(
        r'^航拍中国|^动物世界$|^人与自然$|^倚天屠龙记$|^天龙八部$|^陀枪师姐$|'
        r'^西游记$|^三国演义$|^水浒传$|^红楼梦$|^寻秦记$|^新动漫$'
    ),
    # 影视解说（短视频内容，不是直播频道）
    re.compile(r'^解说[_\-\s·]|^.*侃电影$|^.*看电影$|^.*说电影$|^.*说剧$'),
    # 纯点播/动画片/球赛循环台（无频道属性）
    re.compile(r'^淘电影$|^猫和老鼠$|^魅力足球$|^靖天电影台$|^CHC.*电影$|^凤凰电影$|^龙华电影$'),
    # 境外台 / 宗教台 / 明星点播（国内直播列表里没意义）
    re.compile(
        r'^HBO|^Discovery|^动物星球$|^半岛新闻$|^新加坡|^朝鲜中央台|'
        r'^泰国ASTV|^Alabbassia|^龙祥时代$|^刘德华$|^王晶$|^BBS|^VOA',
        re.IGNORECASE
    ),
    # 影视片段（短视频平台）
    re.compile(r'倩女幽魂|龙门飞甲|飞碟之谜'),
    # 景区/风景直播
    re.compile(
        r'乌镇|月牙泉|泰山望人松|泰山太平岭|恒山|六盘山|黄果树|黄花城|鼓浪屿|东极岛|'
        r'张家界|崇圣寺|朱鹮|九华山风景区|翡翠湾|芦村远眺|中央电视塔东|^黄山$'
    ),
    # 音乐录像
    re.compile(r'^音乐欣赏$|^音乐现场$'),
    # 熊猫直播
    re.compile(r'熊猫(直|直播)$'),
    # 测试/调试
    re.compile(r'^retest$|^test$'),
    # 外文国际台
    re.compile(
        r'^(RT|VOA|VoA|CNA|Arirang|Newsmax|WionNews|Wild Earth|'
        r'Pet Club TV|Trace Sports|Supreme Master TV|Home Plus|Good|Good 2|'
        r'Bread TV|Beautiful Life TV|ABN China|Angel TV Chinese|美国之音|BBS佛教)(\s|$|[^\x00-\x7f])',
        re.IGNORECASE
    ),
    # 韩国台
    re.compile(r'^韩国'),
    # 其他明显非电视内容
    re.compile(r'^China Travel$|^Discovering China$'),
    # 节目名 / 歌单 / 合集冒充频道：源站常把「2021《精选5首酒吧DJ舞曲》」这类点播条目
    # 混在直播列表里，它们没有频道属性，点开也是单曲循环
    re.compile(r'\d{4}\s*《'),
    re.compile(r'^《[^》]{1,40}》$'),
    re.compile(r'精选\s*\d+\s*首|^\d+\s*首\s*(歌|曲)'),
    re.compile(r'DJ|舞曲|串烧|慢摇|嗨曲|夜店|歌单', re.IGNORECASE),
    re.compile(r'^(歌曲|音乐合集|无损音乐|发烧音乐|MV|KTV)[_\-\s·]?'),
    # 单部影片/剧集循环（带年份或集数，如「2020 战狼Ⅱ」「庆余年 第2季」）
    re.compile(r'《[^》]+》'),   # 名字里带书名号的基本都是节目/影片，不是台
    # 歌名/歌单冒充频道（「☆一笑江湖」「2021最佳伤感情歌」「劲爆舞曲」）
    re.compile(r'^[★☆♪♫♬※◆◇●○▲△■□]\s*\S'),
    re.compile(r'伤感|情歌|神曲|金曲|老歌|劲爆|洗脑|网络歌曲|经典歌曲'),
    re.compile(r'教程|部署|安装|破解|直播源|接口|后台|搭建'),
    # 境外新闻/综合台：国内外直播清单里没有观看价值，且云端也播不了
    re.compile(
        r'^(ABC News|CBC|CNN|CNBC|NPR|BBC|Fox News|Sky News|Bloomberg|NHK|DW|'
        r'France ?24|Al ?Jazeera|Euronews|MSNBC|PBS|CBS|NBC|TV BRICS|RT\b)',
        re.IGNORECASE
    ),
]


_HAS_CJK = re.compile(r'[\u4e00-\u9fff]')


def should_skip_channel(name: str) -> bool:
    """频道名是否属于“非电视频道/境外内容”，采集前一刀切掉，省得把死链当频道测"""
    if not name:
        return True
    return any(p.search(name) for p in SKIP_PATTERNS)


# ========== 繁体字 → 简体字（用于地名识别） ==========
TRADITIONAL_TO_SIMPLIFIED = {
    '餘': '余', '蕭': '萧', '頻': '频', '廣': '广', '東': '东',
    '電': '电', '視': '视', '臺': '台', '灣': '湾', '體': '体',
    '經': '经', '濟': '济', '線': '线', '門': '门', '華': '华',
    '國': '国', '際': '际', '數': '数', '碼': '码', '時': '时',
    '綜': '综', '藝': '艺', '劇': '剧', '場': '场', '聞': '闻',
    '間': '间', '陽': '阳', '陰': '阴', '縣': '县', '區': '区',
    '鎮': '镇', '鄉': '乡', '莊': '庄', '園': '园', '館': '馆',
    '廳': '厅', '長': '长', '龍': '龙', '鳳': '凤', '鷹': '鹰',
    '遼': '辽', '寧': '宁', '蘇': '苏', '魯': '鲁', '晉': '晋',
    '陝': '陕', '肅': '肃', '雲': '云', '貴': '贵', '瓊': '琼',
    '閩': '闽', '粵': '粤', '贛': '赣', '滬': '沪',
}


class Generator:
    def __init__(self):
        self.alias_matcher = get_alias_matcher()

    # ---------- 名称规范化（仅用于分类判断，不改变输出名） ----------
    def _to_simplified(self, text: str) -> str:
        return ''.join(TRADITIONAL_TO_SIMPLIFIED.get(c, c) for c in text)

    def _normalize_name(self, name: str) -> str:
        # 1. 去清晰度/状态后缀
        cleaned = re.sub(r'\s*\(\d+[pi]\)\s*|\s*\[[^\]]*\]\s*', '', name).strip()
        # 2. 繁简转换
        simplified = self._to_simplified(cleaned)
        # 3. 别名映射
        if simplified in CHANNEL_CLASSIFY_ALIAS:
            return CHANNEL_CLASSIFY_ALIAS[simplified]
        if cleaned in CHANNEL_CLASSIFY_ALIAS:
            return CHANNEL_CLASSIFY_ALIAS[cleaned]
        return simplified

    def _should_skip(self, name: str) -> bool:
        """判断是否为非电视内容，应跳过"""
        for pattern in SKIP_PATTERNS:
            if pattern.search(name):
                return True
        return False

    # ---------- 对外入口 ----------
    def generate_all(self, channels: List[Dict], demo_order: List[Tuple[str, str]] = None,
                     raw_channels: List[Dict] = None) -> None:
        output_dir = config.output_dir
        output_dir.mkdir(parents=True, exist_ok=True)

        if demo_order is None:
            demo_order = parse_demo_order_with_categories()

        # 1) 别名前置
        channels = self._normalize_with_alias(channels)

        # 2) 分类
        categorized = self._categorize_by_demo(channels, demo_order)

        # 3) 输出：只保留 tv.m3u 与 tv.txt
        self._log_coverage(categorized)
        self._generate_m3u(categorized, output_dir / "tv.m3u")
        self._generate_txt(categorized, output_dir / "tv.txt")
        # 3b) 按地址协议再拆两份：IPv4 / IPv6，给只有一类网络的客户端用
        try:
            self._generate_ip_split(categorized, output_dir, raw_channels)
        except Exception as e:
            logger.warning(f"IPv4/IPv6 拆分失败: {e}")
        # 清理历史遗留的多余产物，避免旧文件一直被提交
        for legacy in ("tv_multi.m3u", "channels.json", "tv_lite.m3u", "tv_epg.m3u"):
            p = output_dir / legacy
            try:
                if p.exists():
                    p.unlink()
            except Exception:
                pass
        logger.info("✅ 输出文件已生成（tv.m3u / tv.txt）")

        # 4) 本省完整包：主列表 + 本省运营商专属频道（云端测不了的地址按省分发）
        try:
            from src.regional import build_full_regional_playlists
            build_full_regional_playlists(categorized)
        except Exception as e:
            logger.warning(f"本省完整包生成失败: {e}")

        # 5) 站点首页（更新结果页）+ 结果日志
        try:
            from src.site import build_site
            build_site(categorized)
        except Exception as e:
            logger.warning(f"站点首页生成失败: {e}")

    def _log_coverage(self, categorized) -> None:
        """打出央视/卫视覆盖缺口，方便一眼看出到底缺哪几个台"""
        names = [ch.get("name", "") for chs in categorized.values() for ch in chs]
        blob = " | ".join(names)

        cctv_targets = [str(i) for i in range(1, 18)] + ["5+"]
        cctv_missing = []
        for num in cctv_targets:
            if num == "5+":
                pat = r'cctv[-\s]*5\s*\+'
            else:
                pat = rf'cctv[-\s]*{num}(?!\d|\+|欧洲|美洲|欧|美)'
            if not re.search(pat, blob, re.IGNORECASE):
                cctv_missing.append(f"CCTV-{num}")
        cctv_have = len(cctv_targets) - len(cctv_missing)

        sat_targets = list(PROVINCES)
        sat_missing = [f"{p}卫视" for p in sat_targets
                       if not re.search(rf'{p}\s*卫视|{p}\s*TV', blob, re.IGNORECASE)]
        sat_have = len(sat_targets) - len(sat_missing)

        logger.info(
            f"📋 覆盖检查: 央视 {cctv_have}/{len(cctv_targets)}"
            + (f"（缺 {', '.join(cctv_missing)}）" if cctv_missing else "")
        )
        logger.info(
            f"📋 覆盖检查: 卫视 {sat_have}/{len(sat_targets)}"
            + (f"（缺 {', '.join(sat_missing)}）" if sat_missing else "")
        )

    def _flatten(self, categorized) -> List[Dict]:
        """把分类结果摊平为频道列表，并补上 group_title"""
        out: List[Dict] = []
        for cat, chs in categorized.items():
            for ch in chs:
                c = ch.copy()
                c["group_title"] = cat
                out.append(c)
        return out

    def _normalize_with_alias(self, channels: List[Dict]) -> List[Dict]:
        if not self.alias_matcher:
            return channels
        out = []
        for ch in channels:
            c = ch.copy()
            original = c.get("name", "")
            std = self.alias_matcher.normalize(original)
            if std != original:
                c["name"] = std
                c["_original_name"] = original
            out.append(c)
        return out

    def _get_existing_categories(self, demo_order):
        categories: List[str] = []
        seen = set()
        province_map = {}
        for cat, _ in demo_order:
            if cat not in seen:
                seen.add(cat)
                categories.append(cat)
            if cat.startswith("☘️"):
                p = cat.replace("☘️", "").replace("频道", "").strip()
                if p:
                    province_map[p] = cat
        return {"all": categories, "all_set": set(categories), "province_map": province_map}

    # ---------- 分类核心 ----------
    def _infer_category(self, channel_name: str, existing: Dict) -> Optional[str]:
        """
        返回分类名 → 正常归类
        返回 None → 跳过（非电视频道/无法识别）
        """
        mapped = self._normalize_name(channel_name)
        name_lower = mapped.lower()
        all_set = existing["all_set"]

        # 1. 央视（CETV 中国教育台同属国家级，一并归入）
        for kw in ("cctv", "央视", "中央电视", "cntv", "cgtn", "cetv"):
            if kw in name_lower:
                if CCTV_CATEGORY in all_set:
                    return CCTV_CATEGORY
                break

        # 2. 港澳台
        for kw in ("tvb", "翡翠", "明珠", "凤凰", "无线", "rthk", "hoy", "viu",
                   "东森", "民视", "台视", "华视", "中视", "三立", "纬来", "tvbs",
                   "香港", "澳门", "台湾", "澳视", "八大", "中天",
                   "靖天", "靖洋", "龙华", "大立", "非凡", "寰宇"):
            if kw in name_lower:
                if HKMT_CATEGORY in all_set:
                    return HKMT_CATEGORY
                break

        # 3. 卫视
        if "卫视" in mapped:
            if SATELLITE_CATEGORY in all_set:
                return SATELLITE_CATEGORY

        # 4. 地方频道
        prov = detect_province(mapped)
        if prov and prov != "港澳台":
            if prov in existing["province_map"]:
                return existing["province_map"][prov]
            # demo 里没有这个省的分类，就地新建一个（不丢频道）
            return f"☘️{prov}频道"

        # 5. 认不出省份：兜到「其他频道」，也不丢
        return OTHER_CATEGORY

    def _categorize_by_demo(self, channels, demo_order):
        existing = self._get_existing_categories(demo_order)
        result = {cat: [] for cat in existing["all"]}

        if not demo_order:
            for ch in channels:
                cat = self._infer_category(ch["name"], existing)
                if cat:
                    result.setdefault(cat, []).append(ch)
            return result

        channel_map = {ch["name"]: ch for ch in channels}
        # 预计算：避免在 demo × channels 的双重循环里反复跑正则/别名匹配
        norm_cache: Dict[str, str] = {}
        for name in channel_map:
            if name not in norm_cache:
                norm_cache[name] = self._normalize_name(name)
        alias_cache: Dict[str, str] = {}
        if self.alias_matcher:
            for name in channel_map:
                alias_cache[name] = self.alias_matcher.normalize(name)

        # 省份分组（排除卫视，避免"湖南卫视"被归入☘️湖南频道）
        province_channels: Dict[str, List[Dict]] = {}
        for ch in channels:
            mapped = norm_cache.get(ch["name"]) or self._normalize_name(ch["name"])
            if "卫视" in mapped:
                continue
            prov = detect_province(mapped)
            if prov and prov != "港澳台":
                province_channels.setdefault(prov, []).append(ch)
        for p in province_channels:
            province_channels[p].sort(key=lambda x: x["name"])

        matched = set()
        total_matched = 0

        # 第一遍：具体频道名匹配
        for cat, demo_name in demo_order:
            dn = demo_name.strip()
            if not dn or dn.startswith(CATEGORY_PREFIXES):
                continue
            ch_found = None
            if dn in channel_map:
                ch_found = channel_map[dn]
            else:
                # 用带央视编号边界的匹配函数，禁止裸子串：
                # 否则 demo 的“CCTV-1”会被 CCTV-10 / CCTV-12 抢先满足，导致位置错乱、看起来少了台
                for name, c in channel_map.items():
                    if name in matched:
                        continue
                    std = alias_cache.get(name, name)
                    if std == dn or match_channel_name(std, dn) or match_channel_name(name, dn):
                        ch_found = c
                        break
            if ch_found and ch_found["name"] not in matched:
                if self._should_skip(ch_found["name"]):
                    continue
                # demo 里可能有归错省的频道：以频道名里的省份为准
                cat_use = cat
                if cat.startswith("☘️"):
                    cat_prov = cat[1:].replace("频道", "").strip()
                    name_prov = detect_province(
                        norm_cache.get(ch_found["name"]) or self._normalize_name(ch_found["name"])
                    )
                    if (name_prov and name_prov != "港澳台" and name_prov != cat_prov
                            and name_prov in existing["province_map"]):
                        cat_use = existing["province_map"][name_prov]
                matched.add(ch_found["name"])
                total_matched += 1
                result.setdefault(cat_use, []).append(ch_found)

        # 第二遍：分类行匹配
        for cat, demo_name in demo_order:
            dn = demo_name.strip()
            if not dn.startswith(CATEGORY_PREFIXES):
                continue
            p = dn[1:].replace("频道", "").strip()
            if p in province_channels:
                added = 0
                for ch in province_channels[p]:
                    if ch["name"] not in matched:
                        if self._should_skip(ch["name"]):
                            continue
                        matched.add(ch["name"])
                        total_matched += 1
                        result.setdefault(cat, []).append(ch)
                        added += 1
                if added:
                    logger.info(f"📌 分类匹配: {dn} -> 新增 {added} 个频道")

        # 第三遍：未匹配兜底
        unmatched = [ch for ch in channels if ch["name"] not in matched]
        skipped_count = 0
        if unmatched:
            unmatched.sort(key=lambda x: x["name"])
            for ch in unmatched:
                if self._should_skip(ch["name"]):
                    skipped_count += 1
                    logger.debug(f"⏭️ 跳过非电视内容: {ch['name']}")
                    continue
                # 目录里没有、名字里又没有一个汉字：基本都是境外台/源站的英文垃圾条目，
                # 中文地方台名至少会带一个汉字，按这条砍掉最干净
                if not _HAS_CJK.search(ch["name"]):
                    skipped_count += 1
                    logger.debug(f"⏭️ 跳过非中文条目: {ch['name']}")
                    continue
                cat = self._infer_category(ch["name"], existing)
                if cat:
                    result.setdefault(cat, []).append(ch)
                else:
                    skipped_count += 1
                    logger.debug(f"⏭️ 跳过无法归类: {ch['name']}")

        total_out = sum(len(v) for v in result.values())
        logger.info(
            f"📊 Demo 匹配: {total_matched}，未匹配: {len(unmatched)}"
            f"（其中跳过 {skipped_count}），最终输出: {total_out}"
        )
        for cat in list(result.keys()):
            if result.get(cat):
                logger.info(f"   {cat}: {len(result[cat])} 个频道")
        return result

    # ---------- 输出 ----------
    @staticmethod
    def _is_ipv6(url: str) -> bool:
        m = re.match(r'^[a-zA-Z][a-zA-Z0-9+.\-]*://([^/]+)', url or '')
        if not m:
            return False
        host = m.group(1).split('@')[-1]
        if host.startswith('['):
            return True
        return host.count(':') > 1

    def _generate_ip_split(self, categorized, output_dir, raw_channels=None):
        """按地址协议拆成 IPv4 / IPv6 两套列表：一台只要有一条该协议的可用地址就保留"""
        v4: Dict[str, List[Dict]] = {}
        v6: Dict[str, List[Dict]] = {}
        for cat, chs in categorized.items():
            for ch in chs:
                urls = self._url_list(ch)
                a = [u for u in urls if not self._is_ipv6(u)]
                b = [u for u in urls if self._is_ipv6(u)]
                if a:
                    item = dict(ch); item["url"] = a[0]; item["urls"] = a
                    v4.setdefault(cat, []).append(item)
                if b:
                    item = dict(ch); item["url"] = b[0]; item["urls"] = b
                    v6.setdefault(cat, []).append(item)

        stats = {}
        verified = True
        # Azure runner 没有 IPv6 出路，纯 IPv6 地址在云端必然测不通，
        # 于是当实测结果里一条 v6 都没有时，改从本轮采集到的原始候选里挑 v6 地址兜底，
        # 明确标注「未云端实测」，客户端自己试播（央视/卫视优先，其他台限 400 个）
        if not v6 and raw_channels:
            verified = False
            v6 = self._ipv6_from_raw(raw_channels)

        for tag, group in (("ipv4", v4), ("ipv6", v6)):
            if not group:
                continue
            self._generate_m3u(group, output_dir / f"tv_{tag}.m3u")
            self._generate_txt(group, output_dir / f"tv_{tag}.txt")
            stats[f"{tag}_channels"] = sum(len(v) for v in group.values())
            stats[f"{tag}_entries"] = sum(len(self._url_list(ch)) for v in group.values() for ch in v)
        stats["ipv6_verified"] = verified
        try:
            (output_dir / "ip_stats.json").write_text(
                json.dumps(stats, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass
        logger.info(f"🧮 IPv4/IPv6 拆分完成: IPv4 {stats.get('ipv4_channels', 0)} 台 / "
                    f"IPv6 {stats.get('ipv6_channels', 0)} 台"
                    f"{'' if verified else '（v6 为未实测候选）'}")

    def _ipv6_from_raw(self, raw_channels) -> Dict[str, List[Dict]]:
        """从原始候选里抽 IPv6 地址，按央视/卫视/其他归类，去重限量"""
        buckets: Dict[str, List[Dict]] = {"📺央视频道": [], "📡卫视频道": [], "🧩其他频道": []}
        seen = set()
        for ch in raw_channels:
            name = (ch.get("name") or "").strip()
            if not name or name in seen or should_skip_channel(name):
                continue
            urls = [u for u in self._url_list(ch) if self._is_ipv6(u)]
            if not urls:
                continue
            seen.add(name)
            if re.match(r'^(CCTV|CGTN|央视)', name, re.IGNORECASE):
                cat = "📺央视频道"
            elif "卫视" in name:
                cat = "📡卫视频道"
            else:
                cat = "🧩其他频道"
            buckets[cat].append({"name": name, "url": urls[0], "urls": urls[:3]})
        buckets["🧩其他频道"] = buckets["🧩其他频道"][:400]
        return {k: v for k, v in buckets.items() if v}

    @staticmethod
    def _url_list(ch: Dict) -> List[str]:
        """一个频道收集到的全部地址（主地址在前，备选去重后跟上）"""
        urls = []
        primary = ch.get("url", "")
        if primary:
            urls.append(primary)
        for u in (ch.get("urls") or []):
            if u and u not in urls:
                urls.append(u)
        return urls

    def _generate_m3u(self, categorized, path):
        total = sum(len(v) for v in categorized.values())
        entries = 0
        with open(path, 'w', encoding='utf-8') as f:
            f.write("#EXTM3U\n")
            f.write(f"# Generated: {datetime.now().isoformat()}\n")
            f.write(f"# Total channels: {total}\n")
            for cat, chs in categorized.items():
                if not chs:
                    continue
                f.write(f"\n# ----- {cat} ({len(chs)}个频道) -----\n")
                for ch in chs:
                    name = ch.get("name", "未知频道")
                    # 同一个台名把每条可用地址都写一遍（iptv-api 的做法）：
                    # 播放器会把它们当成同一频道的多个源，主源卡了自动切下一条，而不是换台
                    for u in self._url_list(ch):
                        f.write(f'#EXTINF:-1 group-title="{cat}",{name}\n{u}\n')
                        entries += 1
        logger.info(f"✅ M3U 已生成: {path}（{total} 个频道 / {entries} 条可用源）")

    def _generate_txt(self, categorized, path):
        total = sum(len(v) for v in categorized.values())
        entries = 0
        with open(path, 'w', encoding='utf-8') as f:
            f.write(f"# Generated: {datetime.now().isoformat()}\n")
            for cat, chs in categorized.items():
                if not chs:
                    continue
                f.write(f"\n{cat},#genre#\n")
                for ch in chs:
                    name = ch.get("name", "未知频道")
                    for u in self._url_list(ch):
                        f.write(f"{name},{u}\n")
                        entries += 1
        logger.info(f"✅ TXT 已生成: {path}（{total} 个频道 / {entries} 条可用源）")


def generate_outputs_from_demo(ordered_channels, demo_order, raw_channels=None):
    Generator().generate_all(ordered_channels, demo_order, raw_channels)


def quick_generate_from_stable(stable_sources: Dict[str, Dict], demo_order=None) -> int:
    if not stable_sources:
        return 0
    channels = []
    for name, src in stable_sources.items():
        if not src.get("url"):
            continue
        if src.get("status") not in (None, "active"):
            continue
        channels.append({
            "name": name,
            "url": src["url"],
            "urls": [src["url"]],
            "latency": src.get("latency", 0),
            "video_codec": src.get("video_codec", ""),
            "is_fixed": src.get("is_fixed", False),
            "source_state": "from_cache",
        })
    if not channels:
        return 0
    if demo_order is None:
        demo_order = parse_demo_order_with_categories()
    Generator().generate_all(channels, demo_order)
    return len(channels)
