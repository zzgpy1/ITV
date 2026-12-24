import re
from pathlib import Path
from typing import List, Union
from src.config_loader import config

class BlacklistFilter:
    def __init__(self, blacklist_file: Path = None):
        self.blacklist_file = blacklist_file or config.blacklist_file
        self.patterns: List[Union[str, re.Pattern]] = []
        self._load()

    def _load(self):
        if not self.blacklist_file.exists():
            print(f"⚠️ 黑名单文件不存在: {self.blacklist_file}")
            return
        with open(self.blacklist_file, 'r', encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith('#'):
                    continue
                if re.search(r'[\.\*\?\+\[\]\(\)\{\}\\]', line):
                    try:
                        self.patterns.append(re.compile(line, re.IGNORECASE))
                    except:
                        pass
                else:
                    self.patterns.append(line.lower())
        print(f"✅ 已加载 {len(self.patterns)} 条黑名单规则")

    def is_blacklisted(self, url) -> bool:
        if isinstance(url, list):
            url = url[0] if url else ""
        if not isinstance(url, str) or not url:
            return False
        url_lower = url.lower()
        for p in self.patterns:
            if isinstance(p, re.Pattern):
                if p.search(url):
                    return True
            else:
                if p in url_lower:
                    return True
        return False

    @staticmethod
    def _urls_of(ch: dict) -> List[str]:
        """取出频道所有源地址（urls 列表 + 兼容旧的 url 单值/列表写法）"""
        urls = ch.get("urls")
        if isinstance(urls, str):
            urls = [urls]
        if not isinstance(urls, list):
            urls = []
        urls = [u for u in urls if isinstance(u, str) and u]
        single = ch.get("url")
        if isinstance(single, str):
            if single and single not in urls:
                urls.insert(0, single)
        elif isinstance(single, list):
            for u in single:
                if isinstance(u, str) and u and u not in urls:
                    urls.append(u)
        return urls

    def filter_channels(self, channels: list) -> list:
        """按地址级别过滤：只剔除命中的地址，整条频道全部命中才丢弃。
        这样既不会因为备用地址里带广告域名就把正常主源连坐砍掉，
        也不会让广告/剧集循环地址从备用位溜进成品。"""
        original = len(channels)
        filtered = []
        dropped_urls = 0
        for ch in channels:
            if not isinstance(ch, dict):
                continue
            urls = self._urls_of(ch)
            if not urls:
                filtered.append(ch)
                continue
            kept = [u for u in urls if not self.is_blacklisted(u)]
            dropped_urls += len(urls) - len(kept)
            if not kept:
                continue
            ch["urls"] = kept
            ch["url"] = kept[0]
            filtered.append(ch)
        print(f"🛡️ 黑名单过滤：{original} -> {len(filtered)} 个频道"
              f"（剔除 {dropped_urls} 条命中地址，整条全命中才丢台）")
        return filtered

_filter = None
def get_blacklist_filter():
    global _filter
    if _filter is None:
        _filter = BlacklistFilter()
    return _filter
