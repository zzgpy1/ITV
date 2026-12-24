# -*- coding: utf-8 -*-
"""
节目单（EPG）聚合。

做三件事：
1. 从 config.epg_sources 拉 XMLTV（.xml 或 .xml.gz），按顺序尝试，取第一个能用的大源；
2. 用 <channel> 的 id / display-name 反查我们自己的标准台名（CCTV-1、湖南卫视…），
   建立「标准台名 → tvg-id」映射，供 m3u 写 tvg-id 用；
3. 只保留我们列表里有的频道、未来 N 小时的节目，写成精简 XMLTV → output/tv.xml.gz。

全程同步、失败只降级不抛错：EPG 挂了不能影响出包。
"""
import gzip
import io
import re
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from src.config_loader import config
from src.logger import logger

# 进程内缓存：启动时「缓存初版」和本轮正式出包都会调 build_epg，
# 同一个进程里没必要把几十 MB 节目单拉两遍
_LAST_RUN = {"at": 0.0, "mapping": {}}

# 国内常用 XMLTV 源，按可用性排序；单源超过大小上限就跳过，避免把 CI 拖死
DEFAULT_EPG_SOURCES = [
    "https://epg.51zmt.top:8000/e.xml",
    "https://live.fanmingming.com/e.xml",
    "https://epg.pw/xmltv/epg_CN.xml",
]
MAX_SOURCE_BYTES = 90 * 1024 * 1024
MAX_PROGRAMMES = 60000
UA = "Mozilla/5.0 (compatible; ITV-EPG/1.0)"


def _norm(s: str) -> str:
    """台名归一：小写，去空格、连字符、括号、标点，全角转半角"""
    s = str(s or "").strip().lower()
    s = s.replace("－", "-").replace("＿", "_").replace("＋", "+")
    s = re.sub(r"[\s\-_·•、,，。.（）()\[\]【】<>《》:：;；\"'“”‘’]", "", s)
    return s


def _keys(name: str) -> set:
    """一个台名可能对应的多个匹配键，尽量覆盖各源的不同写法"""
    n = _norm(name)
    if not n:
        return set()
    out = {n}
    # 去画质/后缀
    stripped = re.sub(r"(高清|标清|超清|蓝光|hd|fhd|uhd|4k|8k|频道|台)$", "", n)
    if stripped:
        out.add(stripped)
    # CCTV1综合 / CCTV-1综合 → cctv1
    m = re.match(r"^(cctv\d+|cgtn\d*|cgtn)(plus|\+)?", n)
    if m:
        out.add(m.group(1) + (m.group(2) or "").replace("plus", "+"))
    # 中央电视台综合频道 这类长名，取不到就不管
    return out


def _parse_time(raw: str) -> Optional[datetime]:
    """XMLTV 时间形如 20261224180000 +0800"""
    if not raw:
        return None
    m = re.match(r"^\s*(\d{14})", str(raw))
    if not m:
        return None
    try:
        return datetime.strptime(m.group(1), "%Y%m%d%H%M%S")
    except Exception:
        return None


def _escape(s: str) -> str:
    return (str(s or "").replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def _download_once(url: str, timeout: int) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read(MAX_SOURCE_BYTES + 1)
    if len(data) > MAX_SOURCE_BYTES:
        raise ValueError(f"源过大（>{MAX_SOURCE_BYTES // 1024 // 1024}MB）")
    if data[:2] == b"\x1f\x8b":
        data = gzip.decompress(data)
    return data


def _download(url: str, timeout: int) -> bytes:
    try:
        return _download_once(url, timeout)
    except Exception as e:
        # 有些源域名同时开了 http/https，走代理或网络中间层时 https 会报 SSL 版本错，退回明文再试
        msg = str(e).upper()
        if url.startswith("https://") and ("SSL" in msg or "CERTIFICATE" in msg or "WRONG_VERSION" in msg):
            return _download_once("http://" + url[len("https://"):], timeout)
        raise


def _iter_end(xml_bytes: bytes):
    """
    流式解析根节点下的元素。
    只清 programme / channel 这类大节点，绝不能清 display-name、title 这些子元素——
    清早了父节点里就只剩空壳（踩过一次坑）。
    """
    for _, el in ET.iterparse(io.BytesIO(xml_bytes), events=("end",)):
        yield el
        if el.tag in ("programme", "channel"):
            el.clear()


def _read_channels(xml_bytes: bytes) -> Tuple[List[Tuple[str, List[str]]], Dict[str, str]]:
    """读 <channel> 段，返回 (声明列表, key→tvg-id 索引)"""
    decls: List[Tuple[str, List[str]]] = []
    index: Dict[str, str] = {}
    for el in _iter_end(xml_bytes):
        if el.tag == "channel":
            cid = (el.get("id") or "").strip()
            if not cid:
                continue
            names = [(dn.text or "").strip() for dn in el.findall("display-name")]
            names = [n for n in names if n][:4]
            decls.append((cid, names))
            for cand in [cid] + names:
                for k in _keys(cand):
                    index.setdefault(k, cid)
        elif el.tag == "programme":
            break   # channel 段结束，不必再往下读
        if len(decls) > 20000:
            break
    return decls, index


def _read_programmes(xml_bytes: bytes, wanted_ids: set, t_from: datetime,
                     t_to: datetime) -> List[Tuple[str, str, str, str, str]]:
    out: List[Tuple[str, str, str, str, str]] = []
    for el in _iter_end(xml_bytes):
        if el.tag != "programme":
            continue
        cid = (el.get("channel") or "").strip()
        if cid not in wanted_ids:
            continue
        start = el.get("start") or ""
        dt = _parse_time(start)
        if dt is None or dt < t_from or dt > t_to:
            continue
        title = (el.findtext("title") or "").strip()
        desc = (el.findtext("desc") or "").strip()
        out.append((cid, start, el.get("stop") or "", title, desc))
        if len(out) >= MAX_PROGRAMMES:
            break
    return out


def _write_epg(path: Path, decls: List[Tuple[str, List[str]]],
               programmes: List[Tuple[str, str, str, str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt", encoding="utf-8", compresslevel=6) as f:
        f.write('<?xml version="1.0" encoding="UTF-8"?>\n')
        f.write('<!DOCTYPE tv SYSTEM "xmltv.dtd">\n')
        f.write('<tv generator-info-name="ITV-EPG">\n')
        for cid, names in decls:
            f.write(f'  <channel id="{_escape(cid)}">\n')
            for n in names:
                f.write(f"    <display-name>{_escape(n)}</display-name>\n")
            f.write("  </channel>\n")
        for cid, start, stop, title, desc in programmes:
            stop_attr = f' stop="{_escape(stop)}"' if stop else ""
            f.write(f'  <programme start="{_escape(start)}"{stop_attr} channel="{_escape(cid)}">\n')
            f.write(f"    <title lang=\"zh\">{_escape(title)}</title>\n")
            if desc:
                f.write(f"    <desc lang=\"zh\">{_escape(desc[:400])}</desc>\n")
            f.write("  </programme>\n")
        f.write("</tv>\n")


def site_base_url() -> str:
    """站点根地址：优先 config.epg_url_base，其次从仓库 CNAME 推，最后留空用相对路径"""
    base = str(config.get("epg_url_base", "") or "").strip().rstrip("/")
    if base:
        return base
    try:
        cname = Path("CNAME")
        if cname.exists():
            host = cname.read_text(encoding="utf-8").strip().splitlines()[0].strip()
            if host:
                return f"https://{host}/output"
    except Exception:
        pass
    return ""


def build_epg(channel_names: List[str], output_dir: Path) -> Dict[str, str]:
    """
    生成 output/tv.xml.gz，返回 {标准台名: tvg-id}。
    没开 EPG / 所有源都失败时返回空 dict，调用方按「无节目单」继续。
    """
    if not config.get("epg_enable", True):
        logger.info("⏭️ EPG 已关闭")
        return {}
    reuse = int(config.get("epg_reuse_minutes", 30)) * 60
    if _LAST_RUN["mapping"] and time.time() - _LAST_RUN["at"] < reuse:
        logger.info("♻️ 复用本次运行已生成的节目单")
        return dict(_LAST_RUN["mapping"])
    names = [n for n in dict.fromkeys(channel_names) if n]
    if not names:
        return {}

    wanted_keys: Dict[str, str] = {}   # 我们的 key → 标准台名
    for n in names:
        for k in _keys(n):
            wanted_keys.setdefault(k, n)

    hours = int(config.get("epg_hours", 48))
    timeout = int(config.get("epg_timeout", 90))
    sources = config.get("epg_sources") or DEFAULT_EPG_SOURCES

    xml_bytes = None
    used = ""
    for url in sources:
        try:
            logger.info(f"📺 拉取节目单: {url}")
            data = _download(url, timeout)
            if b"<tv" not in data[:4000]:
                raise ValueError("不是 XMLTV 内容")
            xml_bytes = data
            used = url
            break
        except Exception as e:
            logger.warning(f"⚠️ 节目单源失败（{url}）: {type(e).__name__} {e}")

    if xml_bytes is None:
        logger.warning("⚠️ 所有节目单源都不可用，本轮不输出 EPG")
        return {}

    try:
        decls, index = _read_channels(xml_bytes)
    except Exception as e:
        logger.warning(f"⚠️ 节目单解析失败: {e}")
        return {}

    mapping: Dict[str, str] = {}
    for k, std_name in wanted_keys.items():
        cid = index.get(k)
        if cid and std_name not in mapping:
            mapping[std_name] = cid

    if not mapping:
        logger.warning("⚠️ 节目单里没匹配到任何台（源与台名写法差异太大）")
        return {}

    hit_ids = set(mapping.values())
    t_from = datetime.now() - timedelta(hours=2)
    t_to = datetime.now() + timedelta(hours=hours)
    try:
        programmes = _read_programmes(xml_bytes, hit_ids, t_from, t_to)
    except Exception as e:
        logger.warning(f"⚠️ 节目读取失败: {e}")
        programmes = []

    decls = [(cid, dns) for cid, dns in decls if cid in hit_ids]
    out_path = Path(output_dir) / "tv.xml.gz"
    try:
        _write_epg(out_path, decls, programmes)
    except Exception as e:
        logger.warning(f"⚠️ 节目单写出失败: {e}")
        return {}

    size_kb = out_path.stat().st_size / 1024
    logger.info(f"✅ 节目单已生成: {out_path.name}（{len(mapping)} 台 / {len(programmes)} 条节目 / {size_kb:.0f}KB，源 {used}）")
    _LAST_RUN["at"] = time.time()
    _LAST_RUN["mapping"] = dict(mapping)
    return mapping
