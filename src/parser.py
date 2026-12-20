# src/parser.py
import re
from typing import List, Dict, Optional
from src.alias_matcher import get_alias_matcher

# 生成物/播放器指令类的注释行：不能当频道名用（以前会把 "# Generated: 2026-..." 变成台名）
_META_COMMENT_RE = re.compile(
    r'^#\s*(Generated|Total channels|-----|genre#|EXTM3U|EXTINF|EXT-X|EXTVLCOPT)',
    re.IGNORECASE)


def _is_meta_comment(line: str) -> bool:
    return bool(_META_COMMENT_RE.match(line))

def infer_category_from_name(name: str) -> str:
    name_lower = name.lower()
    if any(kw in name_lower for kw in ["tvb", "翡翠", "明珠", "无线", "rthk", "hoy", "viu", "香港"]):
        return "香港频道"
    if any(kw in name_lower for kw in ["澳视", "澳门", "macau", "tdm"]):
        return "澳门频道"
    if any(kw in name_lower for kw in ["东森", "民视", "台视", "华视", "中视", "三立", "纬来", "tvbs", "年代", "壹电视", "台湾"]):
        return "台湾频道"
    if any(kw in name_lower for kw in ["nhk", "japan", "tokyo", "fuji", "tbs", "tv asahi", "ntv", "japanese", "日本"]):
        return "日本频道"
    return "港澳台日"

def parse_m3u(content: str) -> List[Dict[str, str]]:
    channels: List[Dict[str, str]] = []
    lines = content.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        if line.startswith("#EXTINF"):
            group_title = tvg_id = tvg_logo = ""
            match = re.search(r'group-title="([^"]+)"', line)
            if match:
                group_title = match.group(1)
            match = re.search(r'tvg-id="([^"]+)"', line)
            if match:
                tvg_id = match.group(1)
            match = re.search(r'tvg-logo="([^"]+)"', line)
            if match:
                tvg_logo = match.group(1)
            # 从「最后一个逗号」后面取台名：tvg-name 等属性里本身可能带逗号
            parts = line.rsplit(",", 1)
            name = parts[1].strip() if len(parts) == 2 else line
            if not group_title:
                group_title = infer_category_from_name(name)
            if i + 1 < len(lines) and not lines[i + 1].startswith("#"):
                url = lines[i + 1].strip()
                if url.startswith(("http://", "https://", "rtmp://", "rtsp://")):
                    channels.append({
                        "name": name,
                        "url": url,
                        "group_title": group_title,
                        "tvg_id": tvg_id,
                        "tvg_logo": tvg_logo
                    })
            i += 2
        else:
            i += 1
    return channels

def parse_txt(content: str) -> List[Dict[str, str]]:
    channels: List[Dict[str, str]] = []
    lines = content.splitlines()
    current_name: Optional[str] = None
    for line in lines:
        line = line.strip()
        if not line:
            continue
        if line.startswith("#"):
            if line.startswith("#EXT") or _is_meta_comment(line):
                continue
            current_name = line.lstrip("#").strip()
            continue
        # 兼容「频道名,URL」的 CSV 写法（很多 txt 源用这种格式）
        if "," in line:
            left, _, right = line.partition(",")
            right = right.strip()
            if right.startswith(("http://", "https://", "rtmp://", "rtsp://")):
                channels.append({
                    "name": left.strip() or (current_name or "未知频道"),
                    "url": right,
                    "group_title": "",
                    "tvg_id": "",
                    "tvg_logo": ""
                })
                current_name = None
                continue
        if line.startswith(("http://", "https://", "rtmp://", "rtsp://")):
            name = current_name if current_name else "未知频道"
            channels.append({
                "name": name,
                "url": line,
                "group_title": "",
                "tvg_id": "",
                "tvg_logo": ""
            })
            current_name = None
    return channels

def apply_alias_to_channels(channels: List[Dict[str, str]]) -> List[Dict[str, str]]:
    matcher = get_alias_matcher()
    if not matcher:
        return channels
    for ch in channels:
        original = ch["name"]
        normalized = matcher.normalize(original)
        if normalized != original:
            ch["name"] = normalized
    return channels

def parse_and_dedupe(raw_contents: Dict[str, Optional[str]]) -> Dict[str, Dict[str, str]]:
    all_channels: Dict[str, Dict[str, str]] = {}
    for url, content in raw_contents.items():
        if not content:
            continue
        if content.strip().startswith("#EXTM3U"):
            channels = parse_m3u(content)
        else:
            channels = parse_txt(content)
        channels = apply_alias_to_channels(channels)
        for ch in channels:
            key = f"{ch['name']}|{ch['url']}"
            if key not in all_channels:
                all_channels[key] = ch
    print(f"✅ 解析完成，去重后共 {len(all_channels)} 个频道")
    return all_channels
