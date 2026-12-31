# -*- coding: utf-8 -*-
"""频道顺序：按云端 config/demo.txt 的排列给每个台算次序，让列表像电视节目单一样排"""
from __future__ import annotations

import os
import re

import requests

from .catalog import GROUP_EMOJI, UA, normalize_name
from .config import Settings, data_dir

DEMO_PATH = os.path.join(data_dir(), "demo.txt")
BIG = 1 << 30


def refresh_demo(settings: Settings) -> str | None:
    """从源库站点拉最新的 demo.txt 并存到本地"""
    url = settings.catalog_base.rstrip("/") + "/config/demo.txt"
    try:
        r = requests.get(url, timeout=20, headers={"User-Agent": UA})
        if r.status_code == 200 and len(r.text) > 200:
            tmp = DEMO_PATH + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(r.text)
            os.replace(tmp, DEMO_PATH)
            return r.text
    except Exception:
        pass
    return None


def load_demo() -> str:
    try:
        with open(DEMO_PATH, "r", encoding="utf-8") as f:
            return f.read()
    except Exception:
        return ""


def _fallback_rank(g: str) -> int:
    if "央视" in g:
        return 0
    if "卫视" in g:
        return 1
    if "港澳" in g:
        return 2
    if "综艺" in g or "解说" in g:
        return 4
    return 3


_SEP = re.compile(r"[\s\-_·・.、()（）\[\]【】/\\|＋+]+")


def _loose(s: str) -> str:
    """去掉符号和大小写差异，只留字，用来做宽松匹配"""
    return _SEP.sub("", s or "").lower()


class ChannelOrder:
    """把 demo.txt 解析成「台名 → 序号」和「分组 → 序号」的查表"""

    def __init__(self, text: str = ""):
        self.groups: list[str] = []
        self._entries: list[tuple[str, int]] = []
        self._exact: dict[str, int] = {}
        self._loose_exact: dict[str, int] = {}
        self._bucket: dict[str, list[tuple[str, int]]] = {}
        self._cache: dict[str, int] = {}
        self._group_start: dict[str, int] = {}
        self._group_end: dict[str, int] = {}
        self._parse(text)

    @property
    def empty(self) -> bool:
        return not self._entries

    def _parse(self, text: str) -> None:
        rank = 0
        g = ""
        for line in text.splitlines():
            s = line.strip()
            if not s or s.startswith("#"):
                continue
            if "#genre#" in s:
                g = GROUP_EMOJI.sub("", s.split(",", 1)[0]).strip()
                if g and g not in self.groups:
                    self.groups.append(g)
                    self._group_start.setdefault(g, rank + 1)
                continue
            n = normalize_name(s)
            if not n:
                continue
            rank += 1
            self._entries.append((n, rank))
            self._exact.setdefault(n, rank)
            if g:
                self._group_end[g] = rank
            ln = _loose(n)
            if not ln:
                continue
            self._loose_exact.setdefault(ln, rank)
            # 每个字都建索引，查的时候只按台名首字取候选，避免全表遍历
            for ch in set(ln):
                self._bucket.setdefault(ch, []).append((ln, rank))

    def rank(self, name: str) -> int:
        n = normalize_name(name)
        if not n or not self._entries:
            return BIG
        r = self._exact.get(n)
        if r is None:
            r = self._cache.get(n)
        if r is not None:
            return r
        ln = _loose(n)
        r = self._loose_exact.get(ln)
        if r is not None:
            self._cache[n] = r
            return r
        # 两个字的台名（如「天津」）不做包含匹配，否则会被并进「天津卫视」
        if len(ln) < 3:
            self._cache[n] = BIG
            return BIG
        # 找最具体的（最短的）能互相包含的 demo 台名，例如 风云剧场 ↔ CCTV-风云剧场
        best_len = 0
        best = BIG
        for dn, dr in (self._bucket.get(ln[0], ()) if ln else ()):
            # CCTV-4 和 CCTV-4K 这种只差一个字母的，别用包含匹配串台
            if ln.startswith("cctv") and dn.startswith("cctv"):
                continue
            if ln in dn or dn in ln:
                if not best_len or len(dn) < best_len or (len(dn) == best_len and dr < best):
                    best_len = len(dn)
                    best = dr
        self._cache[n] = best
        return best

    def group_rank(self, g: str) -> int:
        g2 = GROUP_EMOJI.sub("", g or "").strip()
        try:
            return self.groups.index(g2)
        except ValueError:
            return len(self.groups) + _fallback_rank(g2)

    def group_start(self, g: str) -> int:
        """该分组在 demo 里的第一条序号；分组不在 demo 里就排到最后"""
        g2 = GROUP_EMOJI.sub("", g or "").strip()
        return self._group_start.get(g2, BIG)

    def group_end(self, g: str) -> int:
        """该分组在 demo 里的最后一条序号；分组不在 demo 里就排到最后"""
        g2 = GROUP_EMOJI.sub("", g or "").strip()
        return self._group_end.get(g2, BIG)

    def sort_key(self, name: str, group: str):
        """列表排序用：对上 demo 的按节目单序号；对不上的落在所属分组这一段的末尾，组内按名字排"""
        r = self.rank(name)
        if r != BIG:
            return (r, 0, "")
        return (self.group_end(group) + 0.5, 1, name)
