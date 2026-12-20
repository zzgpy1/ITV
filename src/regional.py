# src/regional.py
"""按「省份 + 运营商」拆分运营商内网地址，生成独立订阅（方案 A）。

背景：公开源里大量地方台/卫视只有运营商内网的 HTTP→组播网关地址，
形如 `http://42.237.223.183:8899/rtp/225.1.4.83:1112$河南联通11`。
这类地址只在对应运营商网络里能播，云端测速必然失败，所以不能混进主 tv.m3u，
但它们对本省用户是真实可用的——单独分桶输出，用户按自己的省份+宽带选一条。
"""
import json
import re
import time
from pathlib import Path
from typing import Dict, Iterator, List, Tuple

from src.config_loader import config
from src.logger import logger
from src.constants import PROVINCES

ISP_WORDS = ("电信", "联通", "移动", "广电", "铁通", "歌华", "有线", "长城", "教育网", "华数", "天威")
# 归一到四大运营商口径
ISP_ALIAS = {
    "歌华": "广电", "有线": "广电", "华数": "广电", "天威": "广电",
    "铁通": "移动",          # 铁通已并入移动
    "长城": "长城宽带",
}
MARKER_RE = re.compile(
    r'^(?P<prov>.{2,6}?)(?P<isp>' + "|".join(ISP_WORDS) + r')(?P<net>.*)$'
)
CCTV_RE = re.compile(r'cctv[-\s]*(\d+)\s*(\+)?', re.IGNORECASE)

PROVINCE_ALIASES = {
    "内蒙": "内蒙古", "广西壮族": "广西", "宁夏回族": "宁夏",
    "新疆维吾尔": "新疆", "西藏自治区": "西藏", "香港特别": "香港", "澳门特别": "澳门",
}


def _split_marker(url: str) -> Tuple[str, str]:
    """把 `url$河南联通11` 拆成 (url, 河南联通11)"""
    if "$" in url:
        u, marker = url.split("$", 1)
        return u.strip(), marker.strip()
    return url.strip(), ""


def _parse_marker(marker: str) -> Tuple[str, str]:
    """`河南联通11` -> ("河南", "联通")；认不出返回 ("", "")"""
    marker = marker.strip().replace(" ", "")
    m = MARKER_RE.match(marker)
    if not m:
        return "", ""
    prov = PROVINCE_ALIASES.get(m.group("prov"), m.group("prov"))
    if prov not in PROVINCES:
        return "", ""
    isp = ISP_ALIAS.get(m.group("isp"), m.group("isp"))
    return prov, isp


def _iter_pairs(text: str) -> Iterator[Tuple[str, str]]:
    """同时兼容 m3u（#EXTINF 下单行 URL）与 txt（名称,URL）两种写法"""
    pending_name = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#EXTINF"):
            m = re.search(r',([^,]*)$', line)
            pending_name = (m.group(1).strip() if m else "")
            continue
        if line.startswith("#"):
            continue
        if pending_name is not None:
            yield pending_name, line
            pending_name = None
            continue
        if "," in line:
            name, url = line.split(",", 1)
            url = url.strip()
            if url.lower().startswith(("http", "rtp", "rtmp", "udp")):
                yield name.strip(), url


def _channel_order(name: str) -> Tuple[int, int, str]:
    m = CCTV_RE.search(name)
    if m:
        return (0, int(m.group(1)) * 2 + (1 if m.group(2) else 0), name)
    if "卫视" in name:
        return (1, 0, name)
    return (2, 0, name)


def _group_title(name: str) -> str:
    if CCTV_RE.search(name):
        return "央视频道"
    if "卫视" in name:
        return "卫视频道"
    return "地方频道"


def _write_if_changed(path: Path, text: str) -> bool:
    """内容没变就不落盘：28 个分省包 + 28 个完整包每轮全量重写，
    会让仓库每 6 小时多出 5MB 的纯 diff（git 历史与 Pages 部署都被拖慢）。"""
    try:
        if path.exists() and path.read_text(encoding="utf-8") == text:
            return False
    except OSError:
        pass
    path.write_text(text, encoding="utf-8")
    return True


def _write_index_md(out_dir: Path, index: dict) -> None:
    """生成一页可直接在网页上看的清单"""
    rows = sorted(index["regions"], key=lambda r: (r["province"], r["isp"]))
    has_full = any(r.get("full_file") for r in rows)
    lines = [
        "# 分省订阅（运营商内网源）",
        "",
        f"更新时间：{index['updated']}　　共 {len(rows)} 个「省-运营商」包。",
        "",
        "> 这些地址是各运营商的 HTTP→组播网关，**只有对应省份 + 对应宽带的网络能播**。",
        "> 选自己所在省和宽带运营商那一条；同一省不同地市、不同城域网也可能不通，列出了多条备选。",
        "> 「完整包」= 主列表里云端实测过的全部频道 + 本省的运营商专属频道，日常用这一个就够了。",
        "",
    ]
    if has_full:
        lines += [
            "| 省份 | 运营商 | 完整包频道 | 本地专属频道 | 央视 | 卫视 | 完整包 | 纯本地包 |",
            "| --- | --- | ---: | ---: | ---: | ---: | --- | --- |",
        ]
        for r in rows:
            lines.append(
                f"| {r['province']} | {r['isp']} | {r.get('full_channels', 0)} | {r['channels']} | {r['cctv']} "
                f"| {r['satellite']} | [{r['full_file']}](./{r['full_file']}) | [{r['file']}](./{r['file']}) |"
            )
    else:
        lines += [
            "| 省份 | 运营商 | 频道数 | 央视 | 卫视 | 订阅 |",
            "| --- | --- | ---: | ---: | ---: | --- |",
        ]
        for r in rows:
            lines.append(
                f"| {r['province']} | {r['isp']} | {r['channels']} | {r['cctv']} | {r['satellite']} "
                f"| [{r['file']}](./{r['file']}) |"
            )
    (out_dir / "index.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def build_regional_playlists(raw_contents: Dict[str, str]) -> Dict[str, int]:
    """从原始源文本里抽出运营商专属地址，按 省-运营商 分桶写 m3u"""
    if not config.get("regional_enable", True):
        return {}

    out_dir = Path(config.output_dir) / "by-region"
    out_dir.mkdir(parents=True, exist_ok=True)

    buckets: Dict[Tuple[str, str], Dict[str, Dict]] = {}
    scanned = 0
    for _src, text in (raw_contents or {}).items():
        if not text:
            continue
        if isinstance(text, (tuple, list)):
            text = text[0] if text else ""
        if not text:
            continue
        for name, url in _iter_pairs(text):
            scanned += 1
            # 组播/内网地址（rtp:// udp:// igmp:// rtsp://）云端测不了，但它是按省分好的，
            # 直接进对应省份包就行——本省用户接运营商网络就能播，不该因为"测不到"被丢掉。
            if not url.lower().startswith(("http://", "https://",
                                           "rtp://", "udp://", "igmp://", "rtsp://")):
                continue
            url, marker = _split_marker(url)
            if not marker:
                continue
            prov, isp = _parse_marker(marker)
            if not prov:
                continue
            name = re.sub(r'\s+', ' ', name).strip()
            if not name or len(name) > 40:
                continue
            bucket = buckets.setdefault((prov, isp), {})
            urls = bucket.setdefault(name, [])
            if url not in urls:
                urls.append(url)

    min_channels = int(config.get("regional_min_channels", 3))
    max_per_channel = int(config.get("regional_max_per_channel", 3))
    generated: List[dict] = []
    keep_files = set()

    for (prov, isp), channel_map in sorted(buckets.items()):
        if len(channel_map) < min_channels:
            continue
        rows = []
        for name in sorted(channel_map, key=_channel_order):
            for url in channel_map[name][:max_per_channel]:
                rows.append({"name": name, "url": url})
        filename = f"{prov}-{isp}.m3u"
        keep_files.add(filename)
        lines = ["#EXTM3U"]
        for r in rows:
            lines.append(
                f'#EXTINF:-1 tvg-name="{r["name"]}" group-title="{_group_title(r["name"])}",{r["name"]}'
            )
            lines.append(r["url"])
        _write_if_changed(out_dir / filename, "\n".join(lines) + "\n")
        cctv = sum(1 for n in channel_map if CCTV_RE.search(n))
        sat = sum(1 for n in channel_map if "卫视" in n and not CCTV_RE.search(n))
        generated.append({
            "province": prov,
            "isp": isp,
            "file": filename,
            "channels": len(channel_map),
            "entries": len(rows),
            "cctv": cctv,
            "satellite": sat,
        })

    # 清掉上一轮遗留、这轮不再生成的分桶文件
    for old in out_dir.glob("*.m3u"):
        if old.name.endswith("-full.m3u"):
            continue   # 完整包由下一步重建；这里删掉会在重建失败时留下 404 死链
        if old.name not in keep_files:
            try:
                old.unlink()
            except OSError:
                pass

    index = {
        "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
        "source_lines": scanned,
        "regions": generated,
    }
    (out_dir / "index.json").write_text(
        json.dumps(index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    _write_index_md(out_dir, index)

    if generated:
        total = sum(g["channels"] for g in generated)
        top = ", ".join(f"{g['province']}{g['isp']}({g['channels']})" for g in generated[:5])
        logger.info(f"🗺️ 分省订阅: {len(generated)} 个 省-运营商，共 {total} 条地址（{top}…）")
    else:
        logger.info("🗺️ 分省订阅: 本轮源里没有可识别的运营商专属地址")
    return {"regions": len(generated)}


def _read_region_file(path: Path) -> Dict[str, Dict]:
    """把已生成的 省-运营商.m3u 读回成 {台名: {group, urls}}"""
    data: Dict[str, Dict] = {}
    pending_name, pending_group = None, ""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return data
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#EXTINF"):
            m = re.search(r'group-title="([^"]*)"', line)
            pending_group = m.group(1) if m else "地方频道"
            m2 = re.search(r',([^,]*)$', line)
            pending_name = m2.group(1).strip() if m2 else ""
            continue
        if line.startswith("#") or not pending_name:
            continue
        slot = data.setdefault(pending_name, {"group": pending_group, "urls": []})
        if line not in slot["urls"]:
            slot["urls"].append(line)
        pending_name = None
    return data


def _norm_key(name: str) -> str:
    """频道名归一化：CCTV-1 / CCTV1 / CCTV 1 / 央视一套 视为同一台，避免完整包里同一台出现两遍。"""
    k = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff]", "", name).upper()
    k = k.replace("中央广播电视总台", "CCTV")
    k = k.replace("中央电视台", "CCTV").replace("央视", "CCTV")
    _CN_NUM = {"一": "1", "二": "2", "三": "3", "四": "4", "五": "5", "六": "6",
               "七": "7", "八": "8", "九": "9", "十": "10", "十一": "11", "十二": "12",
               "十三": "13", "十四": "14", "十五": "15", "十六": "16", "十七": "17"}
    m = re.match(r"^CCTV(综合|财经|综艺|中文国际|体育|电影|国防军事|纪录|科教|戏曲|社会与法|新闻|少儿)$", k)
    if m:
        k = "CCTV" + _CN_NUM.get(m.group(1), m.group(1))
    return k


def _display_name(name: str) -> str:
    """统一央视台名写法：CCTV10 / 央视十套 → CCTV-10，避免同一台两种名字。"""
    m = re.match(r'^\s*(?:CCTV|央视|中央电视台)\s*[-－]?\s*(\d{1,2})\s*(\+)?\s*$', name, re.I)
    if m:
        return f"CCTV-{int(m.group(1))}" + ("+" if m.group(2) else "")
    m = re.match(r'^\s*CCTV\s*[-－]?\s*(\d{1,2})\s*(\+)?\s*(?:综合|财经|综艺|中文国际|体育|电影|军事|农业农村|纪录|科教|戏曲|社会与法|新闻|少儿|电视剧)\s*$', name, re.I)
    if m:
        return f"CCTV-{int(m.group(1))}" + ("+" if m.group(2) else "")
    return name.strip()


def build_full_regional_playlists(categorized: Dict[str, List[Dict]]) -> Dict[str, int]:
    """生成「本省完整包」：主列表（云端实测过、全网可播） + 本省运营商专属频道。

    主列表解决“任何地方都能播”，本省包解决“只有我这个宽带能播的台”，
    一个文件给到用户，别让人自己拼两份订阅。
    """
    out_dir = Path(config.output_dir) / "by-region"
    if not out_dir.exists():
        return {}

    main_entries: List[Tuple[str, str, List[str]]] = []
    for cat, chs in (categorized or {}).items():
        for ch in chs:
            name = ch.get("name", "")
            urls = list(ch.get("urls") or [])
            if not urls and ch.get("url"):
                urls = [ch["url"]]
            if not name or not urls:
                continue
            main_entries.append((cat, name, urls))

    min_main = int(config.get("full_pack_min_main_channels", 100))
    if len(main_entries) < min_main:
        return {}

    region_files = [f for f in sorted(out_dir.glob("*.m3u")) if not f.name.endswith("-full.m3u")]
    if not region_files:
        return {}

    index_path = out_dir / "index.json"
    index = {}
    if index_path.exists():
        try:
            index = json.loads(index_path.read_text(encoding="utf-8"))
        except Exception:
            index = {}
    by_file = {r["file"]: r for r in index.get("regions", [])}

    # 完整包是给人日常用的：每台 1~2 条足够，5 条只会让 28 个包从 1.5MB 肥到 5MB
    main_max = int(config.get("full_pack_max_main_sources", 2))
    local_max = int(config.get("regional_max_per_channel", 3))
    built = 0
    for f in region_files:
        local = _read_region_file(f)
        merged: Dict[str, Dict] = {}
        key_map: Dict[str, str] = {}
        order: List[str] = []
        for cat, name, urls in main_entries:
            key = _norm_key(name)
            canon = key_map.setdefault(key, _display_name(name))
            if canon not in merged:
                merged[canon] = {"group": cat, "urls": []}
                order.append(canon)
            for u in urls[:main_max]:
                if u not in merged[canon]["urls"]:
                    merged[canon]["urls"].append(u)
        # 本省专属：主列表没有的台补进来；已有的台追加本网地址
        for name, slot in local.items():
            key = _norm_key(name)
            if key not in key_map:
                canon = _display_name(name)
                key_map[key] = canon
                merged[canon] = {"group": slot["group"], "urls": list(slot["urls"][:local_max])}
                order.append(canon)
            else:
                canon = key_map[key]
                for u in slot["urls"][:local_max]:
                    if u not in merged[canon]["urls"]:
                        merged[canon]["urls"].append(u)

        full_name = f"{f.stem}-full.m3u"
        lines = ["#EXTM3U", f"# {f.stem} 完整包：全网频道 + 本网专属频道"]
        entries = 0
        for name in order:
            slot = merged[name]
            for u in slot["urls"]:
                lines.append(f'#EXTINF:-1 group-title="{slot["group"]}",{name}')
                lines.append(u)
                entries += 1
        _write_if_changed(out_dir / full_name, "\n".join(lines) + "\n")
        built += 1

        rec = by_file.get(f.name)
        if rec is not None:
            rec["full_file"] = full_name
            rec["full_channels"] = len(merged)
            rec["full_entries"] = entries
            rec["full_cctv"] = sum(1 for n in merged if CCTV_RE.search(n))
            rec["full_satellite"] = sum(1 for n in merged if "卫视" in n and not CCTV_RE.search(n))

    if built:
        index["regions"] = list(by_file.values()) or index.get("regions", [])
        index["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
        index_path.write_text(json.dumps(index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        _write_index_md(out_dir, index)
        logger.info(f"🗺️ 本省完整包: {built} 个（主列表 {len(main_entries)} 台 + 本网专属频道）")
    return {"full_packs": built}
