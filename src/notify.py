# -*- coding: utf-8 -*-
"""
结果通知：一轮跑完把「台数、覆盖缺口、源数」推到手机或群里。

不配地址就完全静默，不产生任何网络请求。
按 webhook 域名自动识别平台，不用额外选类型：
  飞书 open.feishu.cn / 企业微信 qyapi.weixin.qq.com / 钉钉 oapi.dingtalk.com
  Bark api.day.app / 其它一律按通用 JSON {"text": "..."}
"""
import json
import urllib.parse
import urllib.request
from typing import Dict, List

from src.config_loader import config
from src.logger import logger

UA = "Mozilla/5.0 (compatible; ITV-Notify/1.0)"


def _post_json(url: str, payload: dict, timeout: int = 15) -> bool:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST")
    req.add_header("Content-Type", "application/json; charset=utf-8")
    req.add_header("User-Agent", UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return 200 <= r.status < 300


def _platform(url: str) -> str:
    u = url.lower()
    if "feishu" in u or "larksuite" in u:
        return "feishu"
    if "qyapi.weixin.qq.com" in u:
        return "wecom"
    if "dingtalk" in u:
        return "dingtalk"
    if "api.day.app" in u:
        return "bark"
    return "generic"


def send(title: str, body: str) -> bool:
    """发一条文本通知；没配地址直接返回 False（不报错）"""
    url = str(config.get("notify_url", "") or "").strip()
    if not url or not config.get("notify_enable", False):
        return False
    text = f"{title}\n{body}"
    kind = _platform(url)
    try:
        if kind == "feishu":
            ok = _post_json(url, {"msg_type": "text", "content": {"text": text}})
        elif kind in ("wecom", "dingtalk"):
            ok = _post_json(url, {"msgtype": "text", "text": {"content": text}})
        elif kind == "bark":
            base = url.rstrip("/")
            full = "%s/%s/%s" % (base, urllib.parse.quote(title), urllib.parse.quote(body))
            req = urllib.request.Request(full, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=15) as r:
                ok = 200 <= r.status < 300
        else:
            ok = _post_json(url, {"title": title, "text": text})
        logger.info(f"📮 通知已发送（{kind}）" if ok else f"⚠️ 通知返回异常（{kind}）")
        return ok
    except Exception as e:
        logger.warning(f"⚠️ 通知发送失败（{kind}）: {type(e).__name__} {e}")
        return False


def notify_run_summary(stats: Dict) -> bool:
    """
    stats 建议字段：
      total / entries / cctv_have / cctv_total / sat_have / sat_total
      missing（列表）/ failed_sources / prev_total / elapsed
    """
    if not config.get("notify_enable", False):
        return False

    total = stats.get("total", 0)
    prev = stats.get("prev_total") or 0
    lines: List[str] = [f"频道 {total} 个 / 可用源 {stats.get('entries', 0)} 条"]

    if stats.get("cctv_total"):
        lines.append(f"央视覆盖 {stats.get('cctv_have', 0)}/{stats['cctv_total']}")
    if stats.get("sat_total"):
        lines.append(f"卫视覆盖 {stats.get('sat_have', 0)}/{stats['sat_total']}")

    missing = stats.get("missing") or []
    if missing:
        lines.append("本轮缺口: " + "、".join(missing[:12]) + ("…" if len(missing) > 12 else ""))

    if prev:
        delta = total - prev
        if delta:
            lines.append(f"较上轮 {'+' if delta > 0 else ''}{delta} 台")
    if stats.get("failed_sources"):
        lines.append(f"失败源 {stats['failed_sources']} 个")
    if stats.get("elapsed"):
        lines.append(f"耗时 {int(stats['elapsed'] // 60)} 分 {int(stats['elapsed'] % 60)} 秒")

    return send("📺 IPTV 更新完成", "\n".join(lines))
