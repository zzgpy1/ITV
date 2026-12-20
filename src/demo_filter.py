# src/demo_filter.py
import re
from functools import lru_cache
from pathlib import Path
from typing import List, Tuple, Dict
from src.config_loader import config
from src.constants import PROVINCES
from src.logger import logger
from src.city_province import get_province_by_area, get_city_province_map

try:
    from pypinyin import lazy_pinyin
    HAS_PYPINYIN = True
except ImportError:
    HAS_PYPINYIN = False
    logger.warning("⚠️ pypinyin未安装，拼音匹配功能不可用")


# ========== 省份简称 -> 完整省份名 ==========
PROVINCE_ALIASES: Dict[str, str] = {
    "粤": "广东", "浙": "浙江", "苏": "江苏", "鲁": "山东", "闽": "福建",
    "川": "四川", "蜀": "四川", "鄂": "湖北", "湘": "湖南", "豫": "河南",
    "冀": "河北", "皖": "安徽", "赣": "江西", "晋": "山西", "辽": "辽宁",
    "吉": "吉林", "黑": "黑龙江", "陕": "陕西", "秦": "陕西", "甘": "甘肃",
    "陇": "甘肃", "云": "云南", "滇": "云南", "贵": "贵州", "黔": "贵州",
    "桂": "广西", "琼": "海南", "蒙": "内蒙古", "新": "新疆", "藏": "西藏",
    "青": "青海", "宁": "宁夏",
    "内蒙": "内蒙古",
}

# ========== 电视台缩写 / 城市拼音 -> 省份（只收含义唯一的） ==========
TV_ABBR_PROVINCE: Dict[str, str] = {
    "fztv": "福建", "xmtv": "福建", "fjstv": "福建",   # 福州 / 厦门 / 福建
    "brtv": "北京", "btv": "北京",
    "sztv": "广东", "gdtv": "广东",                   # 深圳 / 广东
    "hztv": "浙江", "nbtv": "浙江", "zjtv": "浙江",   # 杭州 / 宁波 / 浙江
    "jstv": "江苏", "njtv": "江苏",
    "sdtv": "山东", "qdtv": "山东",
    "cqtv": "重庆", "cdtv": "四川", "sctv": "四川",
    "hntv": "湖南",
    "lntv": "辽宁", "jltv": "吉林", "hljtv": "黑龙江",
    "sxtv": "山西", "sxstv": "陕西",
    "ahtv": "安徽", "jxtv": "江西", "gxtv": "广西",
    "hainantv": "海南", "nxtv": "宁夏", "xjtv": "新疆", "nmtv": "内蒙古",
    "tjstv": "天津", "dali": "云南", "ymg": "山东", "yantai": "山东",
}


@lru_cache(maxsize=20000)
def _clean_cached(s: str) -> str:
    return re.sub(r'[^a-zA-Z\u4e00-\u9fa5]', '', s).lower()


def parse_demo_order_with_categories(demo_file: Path = None) -> List[Tuple[str, str]]:
    """解析 demo.txt，返回 [(分类, 频道名), ...] 的有序列表"""
    if demo_file is None:
        demo_file = config.demo_file
    if not demo_file.exists():
        logger.warning(f"⚠️ Demo 文件不存在: {demo_file}")
        return []
    order = []
    current_category = None
    with open(demo_file, 'r', encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            if line.endswith(",#genre#") or line.endswith(", #genre#"):
                current_category = line.replace(",#genre#", "").replace(", #genre#", "").strip()
                continue
            if line.startswith('#'):
                continue
            if current_category is not None:
                order.append((current_category, line))
            else:
                order.append(("其他", line))
    logger.info(f"📋 从 demo.txt 解析到 {len(order)} 个有序频道")
    return order


def to_pinyin(text: str) -> str:
    """转换为拼音（小写），用于模糊匹配。

    带缓存：Demo 匹配是「每个频道 × 每个 demo 名」的两层循环，
    意义完全相同的一次转拼音会被算上几十万次——370 个频道时这一步能烧掉 20 多分钟 CPU。
    """
    return _to_pinyin_cached(text)


@lru_cache(maxsize=20000)
def _to_pinyin_cached(text: str) -> str:
    if not HAS_PYPINYIN:
        return text.lower()
    try:
        return ''.join(lazy_pinyin(text)).lower()
    except Exception:
        return text.lower()


def match_channel_name(channel_name: str, demo_name: str) -> bool:
    """
    频道名与 demo 名匹配：
    1. 央视频道数字匹配（含 5+/4K/8K/欧洲/美洲 区分）
    2. 双向包含匹配
    3. 拼音匹配
    4. 去特殊字符匹配
    """
    if not channel_name or not demo_name:
        return False
    if config.demo_match_mode == "exact":
        return channel_name == demo_name

    cn_lower = channel_name.lower()
    dn_lower = demo_name.lower()

    # 央视频道数字匹配
    cctv_pattern = re.compile(r'cctv[-\s]*(\d+(?:k)?)', re.IGNORECASE)
    m1 = cctv_pattern.search(channel_name)
    m2 = cctv_pattern.search(demo_name)
    if m1 and m2:
        # 两边都是央视台：只看编号，编号不同就直接判不匹配。
        # 否则后面的“双向包含”会让 demo 的 CCTV-1 抢走 CCTV-10 / CCTV-12 这类频道。
        if m1.group(1).lower() != m2.group(1).lower():
            return False
        num = m1.group(1).lower()
        # CCTV-5 与 CCTV-5+ 区分
        if num == "5":
            if ('+' in dn_lower or '5plus' in dn_lower) != ('+' in cn_lower or '5plus' in cn_lower):
                return False
        if num in ["4k", "8k"]:
            return True
        if num.isdigit() and 1 <= int(num) <= 17:
            area_keywords = {
                "欧洲": ["欧洲", "europe"],
                "美洲": ["美洲", "america", "americas"],
                "中文国际": ["中文国际"],
            }
            for kw, variants in area_keywords.items():
                if kw in dn_lower:
                    if not any(v in cn_lower for v in variants):
                        return False
            return True

    # 双向包含匹配
    if dn_lower in cn_lower or cn_lower in dn_lower:
        return True

    # 拼音匹配
    if HAS_PYPINYIN:
        cn_py = to_pinyin(channel_name)
        dn_py = to_pinyin(demo_name)
        if dn_py and cn_py and (dn_py in cn_py or cn_py in dn_py):
            return True

    # 去特殊字符匹配
    def clean(s):
        return _clean_cached(s)

    c_cn = clean(channel_name)
    c_dn = clean(demo_name)
    if c_cn and c_dn and (c_dn in c_cn or c_cn in c_dn):
        return True

    return False


def detect_province(channel_name: str) -> str:
    """
    从频道名提取省份。优先级：
    1. 港澳台关键词
    2. 完整省份名
    3. 县市/区映射（来自 src.city_province 模块，含外部扩展）
    4. 省份简称（独立字符才匹配，避免误伤）

    返回值：
    - 省份名（如 "浙江"、"重庆"）
    - "港澳台"（特殊）
    - None（无法识别）
    """
    name = channel_name.strip()
    if not name:
        return None

    # 1. 港澳台关键词
    for kw in ["香港", "澳门", "台湾", "港台", "TVB", "翡翠", "明珠", "凤凰", "澳视"]:
        if kw in name:
            return "港澳台"

    # 2. 完整省份名
    for prov in PROVINCES:
        if prov in name:
            return prov

    # 2.5 纯英文/拼音台名：Zhejiang TV、hunan weishi、guangdong sports 之类
    if re.fullmatch(r'[\x00-\x7f]+', name):
        ascii_key = re.sub(r'[^a-z]', '', name.lower())
        if ascii_key:
            # 2.5.1 电视台缩写 / 城市拼音（FZTV1、BRTV、Dali TV…）
            for abbr, prov in TV_ABBR_PROVINCE.items():
                if ascii_key.startswith(abbr):
                    return prov
            # 2.5.2 省份全拼
            for prov in PROVINCES:
                py = to_pinyin(prov)
                if py and py in ascii_key:
                    return prov

    # 2.6 中英混排台名开头的台标缩写：YMG未来、BRTV卡酷…
    head = re.match(r'^([a-z]{2,8})', name.lower().strip())
    if head and head.group(1) in TV_ABBR_PROVINCE:
        return TV_ABBR_PROVINCE[head.group(1)]

    # 3. 县市/区映射（调用 city_province 模块）
    prov = get_province_by_area(name)
    if prov:
        return prov

    # 4. 省份简称（必须独立字符，防止 "吉" 误匹配 "吉木萨尔" 之类）
    for alias, prov in PROVINCE_ALIASES.items():
        if re.search(rf'(?<![a-zA-Z\u4e00-\u9fa5]){alias}(?![a-zA-Z\u4e00-\u9fa5])', name):
            return prov

    return None


def get_demo_category_for_province(province: str, demo_order: List[Tuple[str, str]]) -> str:
    """根据省份找到 demo.txt 中对应的分类名（如 "☘️浙江频道"）"""
    if province == "港澳台":
        return "🌊港·澳·台"

    candidates = [
        f"☘️{province}频道",
        f"{province}频道",
        f"☘️{province}",
        f"{province}",
    ]
    for cat, _ in demo_order:
        for cand in candidates:
            if cat.startswith(cand) or cat == cand:
                return cat

    # 未在 demo 中出现，回退到默认命名
    return f"☘️{province}频道"


# ========== 调试辅助：查看当前县市映射情况 ==========
def _debug_city_map():
    """
    供开发调试使用：在 Python REPL 中执行
        from src.demo_filter import _debug_city_map
        _debug_city_map()
    可快速查看当前加载的县市映射数量与来源。
    """
    city_map = get_city_province_map()
    print(f"📊 当前县市/区映射总数: {len(city_map)}")
    # 统计每个省份的映射数量
    stats: Dict[str, int] = {}
    for city, prov in city_map.items():
        stats[prov] = stats.get(prov, 0) + 1
    for prov, cnt in sorted(stats.items(), key=lambda x: -x[1]):
        print(f"   {prov}: {cnt} 个")
