# -*- coding: utf-8 -*-
"""源库：拉取 / 解析 m3u、txt，做搜索与状态缓存"""
from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass, field, asdict
from typing import Iterable

import requests

from .config import data_dir, Settings

CATALOG_PATH = os.path.join(data_dir(), "catalog.json")
CACHE_PATH = os.path.join(data_dir(), "probe_cache.json")

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")

GROUP_EMOJI = re.compile(
    "[\U0001F300-\U0001FAFF\u2600-\u27BF\uFE0F\u2B00-\u2BFF]+")


def clean_group(g: str) -> str:
    g = GROUP_EMOJI.sub("", g or "").strip()
    return g or "其它"


def guess_group(name: str) -> str:
    low = name.lower()
    if "cctv" in low or "cgtn" in low or "中央" in name:
        return "央视频道"
    if "卫视" in name:
        return "卫视频道"
    if any(k in name for k in ("香港", "台湾", "澳门", "翡翠台", "明珠台", "凤凰")):
        return "港澳台"
    return "其它"


# ---------- 台名归一 ----------

_CCTV_RE = re.compile(r"(?i)\bcctv[\s\-_]*(\d{1,2})\s*(\+|plus|p)?")
_CETV_RE = re.compile(r"(?i)\bcetv[\s\-_]*(\d)")
# 央视台名后面常跟一串中文后缀（CCTV-3综艺、CCTV-16奥林匹克…），归一时一并去掉
_CCTV_SUFFIX = re.compile(r"^(CCTV-\d+[+]?)[\s\u4e00-\u9fa5]+$")
# 「中国教育1台」「中央5台」这类写法统一成标准 id
_CETV_CN = re.compile(r"^中国教育\s*(\d)\s*台?$")
_CCTV_CN = re.compile(r"^中央\s*(\d+)\s*台?$")

# 明显不是电视频道的东西：更新时间戳、纯数字、点播合集、试看测试项
JUNK_RE = re.compile(
    r"(^\d{4}[-/年]\d{1,2}[-/月]\d{1,2})"          # 2026-08-27 14:06:22
    r"|^(更新时间|更新日期|更新|生成时间|最后更新)"
    r"|^[\d\s:：\-\.]+$"                            # 纯数字 / 纯时间
    r"|(DJ|慢摇|串烧|神曲|情歌|舞曲|小品|相声|合集|精选集)"
    r"|(试看|测试源|测试频道|测速|空频道)")


def normalize_name(name: str) -> str:
    """台名归一：去空白与符号差异、统一 CCTV/CETV 写法，让同一台归到一个桶里"""
    n = GROUP_EMOJI.sub("", name or "").strip()
    if not n:
        return ""
    n = (n.replace("（", "(").replace("）", ")")
          .replace("＋", "+").replace("　", " ")
          .replace("｜", "|").replace("／", "/"))
    n = re.sub(r"\s+", " ", n).strip()

    def _cctv(m):
        num = int(m.group(1))
        plus = "+" if (m.group(2) or "").lower() in ("+", "plus", "p") else ""
        return f"CCTV-{num}{plus}"

    n = _CCTV_RE.sub(_cctv, n)
    n = _CETV_RE.sub(lambda m: f"CETV-{int(m.group(1))}", n)
    m = _CCTV_CN.match(n)
    if m:
        n = f"CCTV-{int(m.group(1))}"
    m = _CETV_CN.match(n)
    if m:
        n = f"CETV-{int(m.group(1))}"
    m = _CCTV_SUFFIX.match(n)
    if m:
        n = m.group(1)
    return n


def is_junk_name(name: str) -> bool:
    n = (name or "").strip()
    if len(n) < 2:
        return True
    return bool(JUNK_RE.search(n))


@dataclass
class Source:
    url: str
    tag: str = ""            # 运营商/来源标注，例如 河南联通11
    kind: str = ""           # main / ipv4 / unverified / local
    status: str = "unknown"  # ok / dead / unknown
    latency: float = -1.0    # 首字节毫秒
    kbps: float = -1.0       # 速度
    reason: str = ""
    checked_at: float = 0.0
    http: int = 0
    is_hls: bool = False

    @property
    def ok(self) -> bool:
        return self.status == "ok"

    @property
    def host(self) -> str:
        m = re.match(r"https?://([^/:]+)", self.url)
        return m.group(1) if m else ""


@dataclass
class Channel:
    name: str
    group: str = "其它"
    tvg_id: str = ""
    sources: list[Source] = field(default_factory=list)

    @property
    def ok_count(self) -> int:
        return sum(1 for s in self.sources if s.status == "ok")

    @property
    def checked_count(self) -> int:
        return sum(1 for s in self.sources if s.status != "unknown")


@dataclass
class Catalog:
    channels: dict[str, Channel] = field(default_factory=dict)
    refreshed_at: float = 0.0

    # ---------- 解析 ----------
    def merge_m3u(self, text: str, kind: str = "main") -> int:
        added = 0
        lines = text.splitlines()
        cur: dict[str, str] | None = None
        for line in lines:
            line = line.strip()
            if not line:
                continue
            if line.upper().startswith("#EXTINF"):
                attrs = dict(re.findall(r'([A-Za-z0-9_-]+)="([^"]*)"', line))
                name = line.rsplit(",", 1)[-1].strip() if "," in line else ""
                cur = {"name": name, "group": attrs.get("group-title", ""),
                       "tvg_id": attrs.get("tvg-id", "")}
                continue
            if line.startswith("#"):
                continue
            if cur is None:
                continue
            if self._add(cur["name"], cur["group"], cur["tvg_id"], line, kind):
                added += 1
            cur = None
        return added

    def merge_txt(self, text: str, kind: str = "txt") -> int:
        added = 0
        for line in text.splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "," not in line:
                continue
            name, url = line.split(",", 1)
            name = name.strip()
            url = url.strip()
            if not url.lower().startswith(("http://", "https://", "rtp://", "rtsp://")):
                continue
            if self._add(name, "", "", url, kind):
                added += 1
        return added

    def _add(self, name: str, group: str, tvg_id: str, raw_url: str, kind: str) -> bool:
        if not name or not raw_url:
            return False
        url, tag = raw_url, ""
        if "$" in raw_url:
            url, tag = raw_url.split("$", 1)
        url = url.strip()
        tag = tag.strip()
        if not url.lower().startswith(("http://", "https://", "rtp://", "rtsp://")):
            return False
        key = normalize_name(name)
        if not key or is_junk_name(key):
            return False
        ch = self.channels.get(key)
        if ch is None:
            ch = Channel(name=key,
                         group=clean_group(group) if group else guess_group(key),
                         tvg_id=tvg_id)
            self.channels[key] = ch
        if not ch.tvg_id and tvg_id:
            ch.tvg_id = tvg_id
        for s in ch.sources:
            if s.url == url:
                if tag and not s.tag:
                    s.tag = tag
                return False
        ch.sources.append(Source(url=url, tag=tag, kind=kind))
        return True

    # ---------- 搜索 ----------
    def search(self, kw: str) -> list[Channel]:
        kw = (kw or "").strip()
        items = list(self.channels.values())
        if not kw:
            return items
        low = kw.lower()
        hit = [c for c in items if low in c.name.lower()]
        if not hit:
            # 拆字匹配：湖南 卫视 -> 任一包含
            parts = [p for p in re.split(r"[\s、/,]+", low) if p]
            hit = [c for c in items if all(p in c.name.lower() for p in parts)]
        return hit

    # ---------- 持久化 ----------
    def save(self) -> None:
        data = {
            "refreshed_at": self.refreshed_at,
            "channels": [
                {"name": c.name, "group": c.group, "tvg_id": c.tvg_id,
                 "sources": [asdict(s) for s in c.sources]}
                for c in self.channels.values()
            ],
        }
        tmp = CATALOG_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, CATALOG_PATH)

    @classmethod
    def load(cls) -> "Catalog":
        c = cls()
        if not os.path.exists(CATALOG_PATH):
            return c
        try:
            with open(CATALOG_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            c.refreshed_at = data.get("refreshed_at", 0.0)
            for item in data.get("channels", []):
                ch = Channel(name=item["name"], group=item.get("group", "其它"),
                             tvg_id=item.get("tvg_id", ""))
                for s in item.get("sources", []):
                    ch.sources.append(Source(**s))
                c.channels[ch.name] = ch
        except Exception:
            pass
        # 老数据校正：台名归一合并（CCTV1 / CCTV-1 归成一个）+ 丢掉空壳台与垃圾台名
        c.compact()
        return c

    def compact(self) -> None:
        """就地整理：按归一后的台名合并同台多写法，丢掉没有任何源的台"""
        merged: dict[str, Channel] = {}
        for ch in self.channels.values():
            key = normalize_name(ch.name)
            if not key or is_junk_name(key):
                continue
            tgt = merged.get(key)
            if tgt is None:
                ch.name = key
                if not ch.group or ch.group == "其它":
                    ch.group = guess_group(key)
                merged[key] = ch
                continue
            if not tgt.tvg_id and ch.tvg_id:
                tgt.tvg_id = ch.tvg_id
            known = {s.url for s in tgt.sources}
            for s in ch.sources:
                if s.url in known:
                    continue
                known.add(s.url)
                tgt.sources.append(s)
        self.channels = {k: v for k, v in merged.items() if v.sources}

    # ---------- 拉取 ----------
    def refresh_from_site(self, settings: Settings, progress=None) -> str:
        base = settings.catalog_base.rstrip("/")
        files = [
            ("output/tv.m3u", "main", "m3u"),
            ("output/tv_ipv4.m3u", "ipv4", "m3u"),
            ("output/tv_ipv6_unverified.m3u", "unverified", "m3u"),
            ("output/tv_local.m3u", "local", "m3u"),
        ]
        log = []
        session = requests.Session()
        session.headers.update({"User-Agent": UA})
        for path, kind, ftype in files:
            url = f"{base}/{path}?_={int(time.time())}"
            if progress:
                progress(f"拉取 {path} …")
            try:
                r = session.get(url, timeout=30)
                if r.status_code != 200 or len(r.text) < 100:
                    log.append(f"{path} 跳过(HTTP {r.status_code})")
                    continue
                n = self.merge_m3u(r.text, kind) if ftype == "m3u" else self.merge_txt(r.text, kind)
                log.append(f"{path} +{n}")
            except Exception as e:
                log.append(f"{path} 失败 {e}")
        self.refreshed_at = time.time()
        self.save()
        # 顺带把频道的节目单顺序也拉下来，列表排序靠它
        try:
            from .order import refresh_demo
            if refresh_demo(settings):
                log.append("频道顺序 demo.txt 已更新")
        except Exception as e:
            log.append(f"demo.txt 失败 {e}")
        return "；".join(log)

    def fetch_all_source_urls(self, settings: Settings, progress=None) -> list[str]:
        """本地全量采集：从 ITV 的订阅源列表里抓所有地址"""
        return []
