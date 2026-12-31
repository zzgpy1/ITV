# src/generator.py
"""输出生成器 - 别名前置 + 城市映射兜底 + Demo 顺序输出 + 非电视内容过滤"""

import json
import os
import re
from typing import List, Dict, Tuple, Optional
from datetime import datetime

from src.config_loader import config
from src.logger import logger
from src.demo_filter import parse_demo_order_with_categories, detect_province, match_channel_name
from src.alias_matcher import get_alias_matcher
from src.report import REPORT
from src import provenance


CCTV_CATEGORY = "📺央视频道"
SATELLITE_CATEGORY = "📡卫视频道"
HKMT_CATEGORY = "🌊港·澳·台"
OTHER_CATEGORY = "🧩其他频道"
CATEGORY_PREFIXES = ("☘️", "📺", "📡", "🌊")

# 覆盖检查用的「上星台」名单：省 → 台名 + 可接受别名。
# 之前的名单直接拿 PROVINCES 拼「XX卫视」，但上海叫东方卫视、福建叫东南卫视，
# 台湾/澳门也没有「台湾卫视」「澳门卫视」这种台，导致每轮都误报「缺 4~6 个卫视」。
SAT_COVERAGE = [
    ("北京", "北京卫视"), ("天津", "天津卫视"), ("上海", "东方卫视", ("上海卫视",)),
    ("重庆", "重庆卫视"), ("河北", "河北卫视"), ("山西", "山西卫视"),
    ("辽宁", "辽宁卫视"), ("吉林", "吉林卫视"), ("黑龙江", "黑龙江卫视"),
    ("江苏", "江苏卫视"), ("浙江", "浙江卫视"), ("安徽", "安徽卫视"),
    ("福建", "东南卫视", ("福建卫视",)), ("江西", "江西卫视"), ("山东", "山东卫视"),
    ("河南", "河南卫视"), ("湖北", "湖北卫视"), ("湖南", "湖南卫视"),
    ("广东", "广东卫视"), ("海南", "海南卫视"), ("四川", "四川卫视"),
    ("贵州", "贵州卫视"), ("云南", "云南卫视"), ("陕西", "陕西卫视"),
    ("甘肃", "甘肃卫视"), ("青海", "青海卫视"), ("内蒙古", "内蒙古卫视"),
    ("广西", "广西卫视"), ("西藏", "西藏卫视"), ("宁夏", "宁夏卫视"),
    ("新疆", "新疆卫视"), ("香港", "香港卫视"),
]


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
        self.coverage = {}
        self.entries = 0
        self.tvg_url = ""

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
                     raw_channels: List[Dict] = None, dryrun: bool = False,
                     maybe_channels: List[Dict] = None, quiet: bool = False) -> None:
        """dryrun=True：只写 output/_dryrun/，绝不碰正式文件。

        maybe_channels：本轮没有任何「已验证」地址的频道（只有缓存/沿用/未实测的）。
        它们不判死，也不冒充可用，单独出 tv_maybe.m3u/.txt，站点上单独一张卡。
        """
        if dryrun:
            output_dir = config.output_dir / "_dryrun"
        else:
            output_dir = config.output_dir
        output_dir.mkdir(parents=True, exist_ok=True)

        if demo_order is None:
            demo_order = parse_demo_order_with_categories()

        # 1) 别名前置
        channels = self._normalize_with_alias(channels)

        # 2) 分类
        categorized = self._categorize_by_demo(channels, demo_order, verbose=not quiet)

        # 3) 输出：只保留 tv.m3u 与 tv.txt
        # 覆盖检查只对「本轮真正要发布的清单」有意义：自检初版拿的是上一轮缓存数据，
        # 打一份 卫视 2/32 只会误导（那 30 个台不是没了，是本轮还没采）。
        if not quiet:
            self._log_coverage(categorized)
        if dryrun:
            logger.info(f"🧪 自检产物只写 {output_dir}（不发布，正式文件保持上一轮）")
        # 节目单：只给正式出包拉，自检产物不碰 EPG；失败不影响列表
        if not dryrun:
            try:
                from src.epg import build_epg, site_base_url
                names = [ch.get("name", "") for chs in categorized.values() for ch in chs]
                mapping = build_epg(names, output_dir)
                if mapping:
                    for chs in categorized.values():
                        for ch in chs:
                            cid = mapping.get(ch.get("name", ""))
                            if cid:
                                ch["tvg_id"] = cid
                    base = site_base_url()
                    self.tvg_url = f"{base}/tv.xml.gz" if base else "tv.xml.gz"
            except Exception as e:
                logger.warning(f"节目单生成失败（不影响列表）: {e}")
        self._generate_m3u(categorized, output_dir / "tv.m3u")
        self._generate_txt(categorized, output_dir / "tv.txt")

        # 3a) 待验证清单：本轮没拿到「实测/新鲜缓存」证据的台，单独出一份，
        # 既不混进主清单冒充可用，也不直接丢掉（境内可播、境外探不到的源大量属于这类）
        maybe_cat = None
        if maybe_channels:
            m_cat = self._categorize_by_demo(self._normalize_with_alias(maybe_channels), demo_order)
            note = "本表频道本轮未取到实测证据（缓存过期/沿用上一轮/仅历史种子），请自行试播"
            self._generate_m3u(m_cat, output_dir / "tv_maybe.m3u", note=note)
            self._generate_txt(m_cat, output_dir / "tv_maybe.txt")
            maybe_cat = m_cat
            logger.info(f"🎖️ 待验证清单: {sum(len(v) for v in m_cat.values())} 个频道 → tv_maybe.m3u/.txt"
                        f"（不进主清单，也不判死）")
        else:
            for stale in ("tv_maybe.m3u", "tv_maybe.txt"):
                p = output_dir / stale
                try:
                    if p.exists():
                        p.unlink()
                except Exception:
                    pass
        if dryrun:
            return
        # 3b) 按地址协议再拆两份：IPv4 / IPv6，给只有一类网络的客户端用
        try:
            self._generate_ip_split(categorized, output_dir, raw_channels)
        except Exception as e:
            logger.warning(f"IPv4/IPv6 拆分失败: {e}")
        # 3c) 按清晰度再拆两份：1080P+ / 4K
        try:
            self._generate_quality_splits(categorized, output_dir)
        except Exception as e:
            logger.warning(f"清晰度分档失败: {e}")
        # 3d) 本轮实测清单：只含 live/fresh 证据，每轮跟着实测结果变
        try:
            # 本轮实测清单改由 src/run.py 在「白名单发布/锁源复核」之前导出：
            # 那之后 merged 已被换成人工核验的 51 台老地址，按证据等级筛只剩个位数。
            pass
        except Exception as e:
            logger.warning(f"本轮实测清单生成失败: {e}")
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
            from src.site import build_site, build_report_page
            summary = build_site(categorized, maybe_cat)
            # 本轮体检：把首页那些数字和阶段流水落成 report.json + report.html
            if summary:
                REPORT.update(**summary)
            REPORT.section("provenance", provenance.stats())
            REPORT.save(output_dir)
            build_report_page(REPORT.to_dict())
        except Exception as e:
            logger.warning(f"站点首页/体检报告生成失败: {e}")

    def _generate_fresh_split(self, categorized, output_dir) -> None:
        # 注意：已不再从 generate_all 调用（顺序不对会漏掉绝大多数实测台）。保留仅备查。
        """只留本轮真拉到流（live/fresh）的台与源，单独出一份 tv_fresh.m3u。

        为什么单独出：成品里很大一部分地址是「沿用上一轮 / 历史种子」，
        每天看着一模一样，没法判断这一轮到底测出了什么。
        这份文件每轮跟着实测结果变，拿它看真实产出最直接。
        """
        tiers = ("live", "fresh")
        # --- 诊断：证据表与分类结果对不对得上（结果写进 report.json 的 fresh_debug）---
        try:
            _reg = getattr(provenance, "_TIERS", {})
            _fk = [k for k, v in _reg.items() if v in tiers]
            _cu = []
            for _chs in categorized.values():
                for _ch in _chs:
                    _cu.extend(self._url_list(_ch))
            _hit = sum(1 for _u in _cu if provenance.tier(_u) in tiers)
            REPORT.section("fresh_debug", {
                "registry_total": len(_reg),
                "registry_fresh": len(_fk),
                "cat_urls": len(_cu),
                "cat_hit": _hit,
                "cat_sample": _cu[:3],
                "fresh_sample": _fk[:3],
            })
            logger.info(f"\U0001f9ea fresh 诊断: registry {len(_reg)}(fresh {len(_fk)}) / 分类内地址 {len(_cu)}，命中 {_hit}")
        except Exception as _e:
            REPORT.section("fresh_debug", {"error": str(_e)})
        fresh_cat = {}
        n_ch = n_url = 0
        for cat, chs in categorized.items():
            keep = []
            for ch in chs:
                urls = [u for u in self._url_list(ch) if provenance.tier(u) in tiers]
                if not urls:
                    continue
                item = dict(ch)
                item["urls"] = urls
                item["url"] = urls[0]
                keep.append(item)
                n_ch += 1
                n_url += len(urls)
            if keep:
                fresh_cat[cat] = keep
        path = output_dir / "tv_fresh.m3u"
        if fresh_cat:
            self._generate_m3u(fresh_cat, path,
                               note="本表只含本轮实测拉到流的地址，每轮随实测结果变化")
            logger.info(f"🧪 本轮实测清单: {n_ch} 台 / {n_url} 条 → tv_fresh.m3u")
        else:
            try:
                if path.exists():
                    path.unlink()
            except Exception:
                pass
            logger.info("🧪 本轮实测清单: 0 台（本轮没有任何新证据，只有沿用/种子）")
        REPORT.set("fresh_channels", n_ch)
        REPORT.set("fresh_entries", n_url)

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

        # 卫视：按「真实存在的上星台」核对，不再拿省名硬拼「XX卫视」
        sat_missing = []
        for item in SAT_COVERAGE:
            prov, label = item[0], item[1]
            aliases = item[2] if len(item) > 2 else ()
            pats = [label, f"{prov}卫视", f"{prov} TV"] + list(aliases)
            hit = any(re.search(re.escape(p), blob, re.IGNORECASE) for p in pats)
            if not hit:
                sat_missing.append(label)
        sat_have = len(SAT_COVERAGE) - len(sat_missing)

        logger.info(
            f"📋 覆盖检查: 央视 {cctv_have}/{len(cctv_targets)}"
            + (f"（缺 {', '.join(cctv_missing)}）" if cctv_missing else "")
        )
        logger.info(
            f"📋 覆盖检查: 卫视 {sat_have}/{len(SAT_COVERAGE)}"
            + (f"（缺 {', '.join(sat_missing)}）" if sat_missing else "")
        )
        self.coverage = {
            "total": len(names),
            "cctv_have": cctv_have,
            "cctv_total": len(cctv_targets),
            "cctv_missing": cctv_missing,
            "sat_have": sat_have,
            "sat_total": len(SAT_COVERAGE),
            "sat_missing": sat_missing,
        }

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

    def _categorize_by_demo(self, channels, demo_order, verbose: bool = True):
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
        if not verbose:
            return result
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
        # 于是当实测结果里一条 v6 都没有时，改从本轮采集到的原始候选里挑 v6 地址兜底。
        # 这批地址「一条都没实测过」，所以单独用 *_unverified 文件名发布，
        # 不伪装成和 IPv4 等价的成品，客户端看到文件名就知道要自己试播。
        if not v6 and raw_channels:
            verified = False
            v6 = self._ipv6_from_raw(raw_channels)

        if verified:
            for stale in ("tv_ipv6_unverified.m3u", "tv_ipv6_unverified.txt"):
                p = output_dir / stale
                try:
                    if p.exists():
                        p.unlink()
                except Exception:
                    pass
        else:
            # 未实测就不能继续挂着旧的 tv_ipv6.*（那是上一轮也没验过的来源），
            # 否则用户点开站点上的旧链接，以为是自己网络的问题
            for stale in ("tv_ipv6.m3u", "tv_ipv6.txt"):
                p = output_dir / stale
                try:
                    if p.exists():
                        p.unlink()
                except Exception:
                    pass

        for tag, group in (("ipv4", v4), ("ipv6", v6)):
            if not group:
                continue
            suffix = "" if (tag == "ipv4" or verified) else "_unverified"
            note = "" if suffix == "" else self._ipv6_note(group)
            self._generate_m3u(group, output_dir / f"tv_{tag}{suffix}.m3u", note=note)
            self._generate_txt(group, output_dir / f"tv_{tag}{suffix}.txt")
            stats[f"{tag}_channels"] = sum(len(v) for v in group.values())
            stats[f"{tag}_entries"] = sum(len(self._url_list(ch)) for v in group.values() for ch in v)
        stats["ipv6_verified"] = verified
        if v6:
            isps: Dict[str, int] = {}
            for v in v6.values():
                for ch in v:
                    urls = self._url_list(ch)
                    if urls:
                        k = self._v6_isp(urls[0])
                        isps[k] = isps.get(k, 0) + 1
            stats["ipv6_isp"] = max(isps, key=isps.get) if isps else ""
        try:
            self._atomic_write_text(output_dir / "ip_stats.json",
                                    json.dumps(stats, ensure_ascii=False))
        except Exception:
            pass
        logger.info(f"🧮 IPv4/IPv6 拆分完成: IPv4 {stats.get('ipv4_channels', 0)} 台 / "
                    f"IPv6 {stats.get('ipv6_channels', 0)} 台"
                    f"{'' if verified else '（v6 全为未实测候选，另存为 tv_ipv6_unverified.*）'}")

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

    # IPv6 前缀 → 运营商。国内 IPTV 的 v6 源几乎都是「某家运营商的专网地址」，
    # 跨运营商请求会被对端直接 400/403，跟你家网络有没有 v6 没关系。
    _V6_ISP = (("2409", "中国移动"), ("240e", "中国电信"), ("2408", "中国联通"),
               ("2401", "中国电信"), ("2001:da8", "教育网"))

    @classmethod
    def _v6_isp(cls, url: str) -> str:
        m = re.search(r'\[([0-9a-fA-F:]+)\]', url)
        addr = (m.group(1) if m else "").lower()
        for pref, name in cls._V6_ISP:
            if addr.startswith(pref):
                return name
        return "未知"

    def _ipv6_note(self, group) -> str:
        """给未实测的 v6 清单写清楚：来源是哪家运营商、谁能播、谁播不了"""
        urls = [u for v in group.values() for ch in v for u in self._url_list(ch)[:1]]
        counter: Dict[str, int] = {}
        for u in urls:
            isp = self._v6_isp(u)
            counter[isp] = counter.get(isp, 0) + 1
        top = max(counter, key=counter.get) if counter else "未知"
        share = counter.get(top, 0)
        if len(counter) == 1 and top != "未知":
            return (f"IPv6 地址全部来自{top}专网（共 {share} 条），只有{top}宽带（多数还限本省）能播；"
                    f"其他运营商实测会被对端直接拒绝，不是你的网络问题。")
        parts = "、".join(f"{k} {v} 条" for k, v in sorted(counter.items(), key=lambda x: -x[1]))
        return (f"IPv6 地址来源：{parts}；国内 IPTV 的 v6 源多为运营商专网地址，"
                f"只有同一家运营商的宽带能播，跨网会被对端直接拒绝。")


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

    @staticmethod
    def _atomic_write_text(path, text: str) -> None:
        """先写 .tmp 再 os.replace：中途失败时正式文件保持上一轮的完整版本"""
        tmp = path.with_name(path.name + ".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)

    @staticmethod
    def _probe_attrs(ch: Dict) -> str:
        """把探测到的分辨率/帧率写进 EXTINF 属性。播放器不认识的属性会自动忽略，
        但这类信息对排查「为什么这条画质糊」很有用，也方便以后按清晰度筛选。"""
        parts = []
        try:
            w = int(ch.get("width") or 0)
            h = int(ch.get("height") or 0)
        except Exception:
            w = h = 0
        if w > 0 and h > 0:
            parts.append(f'res="{w}x{h}"')
        try:
            fps = float(ch.get("fps") or 0)
        except Exception:
            fps = 0.0
        if fps > 0:
            fps_txt = str(int(round(fps))) if abs(fps - round(fps)) < 0.05 else ("%.3f" % fps).rstrip('0').rstrip('.')
            parts.append(f'fps="{fps_txt}"')
        return (" " + " ".join(parts)) if parts else ""

    def _generate_m3u(self, categorized, path, note: str = ""):
        total = sum(len(v) for v in categorized.values())
        entries = 0
        tvg_url = getattr(self, "tvg_url", "")
        buf = [f'#EXTM3U x-tvg-url="{tvg_url}"\n' if tvg_url else "#EXTM3U\n",
               f"# Generated: {datetime.now().isoformat()}\n",
               f"# Total channels: {total}\n"]
        if note:
            buf.append(f"# NOTE: {note}\n")
        for cat, chs in categorized.items():
            if not chs:
                continue
            buf.append(f"\n# ----- {cat} ({len(chs)}个频道) -----\n")
            for ch in chs:
                name = ch.get("name", "未知频道")
                attrs = self._probe_attrs(ch)
                tvg_id = str(ch.get("tvg_id") or "").strip()
                id_attr = f' tvg-id="{tvg_id}"' if tvg_id else ""
                # 同一个台名把每条可用地址都写一遍（iptv-api 的做法）：
                # 播放器会把它们当成同一频道的多个源，主源卡了自动切下一条，而不是换台
                for u in self._url_list(ch):
                    buf.append(f'#EXTINF:-1{id_attr} group-title="{cat}"{attrs},{name}\n{u}\n')
                    entries += 1
        self._atomic_write_text(path, "".join(buf))
        self.entries = max(self.entries, entries)
        logger.info(f"✅ M3U 已生成: {path}（{total} 个频道 / {entries} 条可用源）")

    def _generate_quality_splits(self, categorized, output_dir):
        """按清晰度另出两份清单：1080P 及以上 / 4K。

        主清单里一个台往往挂着标清和 1080 两条源，有人只想看高清。
        清晰度来自 HLS 主清单的 RESOLUTION 与 ffprobe，没解析到的不进这两份，
        宁可缺也不冒充。
        """
        def pick(min_h):
            sub = {}
            for cat, chs in categorized.items():
                keep = [c for c in chs if int(c.get("height") or 0) >= min_h]
                if keep:
                    sub[cat] = keep
            return sub

        for fname, min_h, note in (
            ("tv_1080p.m3u", 1080, "只列实测到 1080P 及以上的频道，按清晰度排序"),
            ("tv_4k.m3u", 2160, "只列实测到 4K 的频道"),
        ):
            path = output_dir / fname
            sub = pick(min_h)
            if not sub:
                try:
                    if path.exists():
                        path.unlink()
                except Exception:
                    pass
                continue
            self._generate_m3u(sub, path, note=note)

    def _generate_txt(self, categorized, path):
        total = sum(len(v) for v in categorized.values())
        entries = 0
        buf = [f"# Generated: {datetime.now().isoformat()}\n"]
        for cat, chs in categorized.items():
            if not chs:
                continue
            buf.append(f"\n{cat},#genre#\n")
            for ch in chs:
                name = ch.get("name", "未知频道")
                for u in self._url_list(ch):
                    buf.append(f"{name},{u}\n")
                    entries += 1
        self._atomic_write_text(path, "".join(buf))
        logger.info(f"✅ TXT 已生成: {path}（{total} 个频道 / {entries} 条可用源）")


def generate_outputs_from_demo(ordered_channels, demo_order, raw_channels=None, maybe_channels=None):
    g = Generator()
    g.generate_all(ordered_channels, demo_order, raw_channels, maybe_channels=maybe_channels)
    return g


def quick_generate_from_stable(stable_sources: Dict[str, Dict], demo_order=None,
                               dryrun: bool = True) -> int:
    """缓存初版：默认只写 output/_dryrun/，绝不覆盖正式 tv.m3u。"""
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
    Generator().generate_all(channels, demo_order, dryrun=dryrun, quiet=True)
    return len(channels)


