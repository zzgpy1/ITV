# -*- coding: utf-8 -*-
"""检查 config/seed.m3u 有多老。只告警，绝不改文件。

以前工作流会把 # Generated 改成当天给种子「续命」，于是一份几个月前的
老地址顶着新鲜的名义一直霸占主清单。现在过期就只亮警告，
过期的种子在 carryover 里补进来的地址会自动降级成「待验证」。
"""
import datetime
import pathlib
import re
import sys

SEED = pathlib.Path("config/seed.m3u")
STALE_DAYS = 8


def main() -> int:
    if not SEED.exists():
        print("没有 config/seed.m3u，跳过")
        return 0
    text = SEED.read_text(encoding="utf-8", errors="ignore")
    m = re.search(r"^# Generated: (\d{4})-(\d{2})-(\d{2})T", text, re.M)
    if not m:
        print("seed.m3u 缺少 # Generated 时间戳，跳过")
        return 0
    made = datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    age = (datetime.date.today() - made).days
    print(f"seed.m3u 生成于 {made}，距今 {age} 天（阈值 {STALE_DAYS} 天）")
    if age <= STALE_DAYS:
        print("仍在有效期内")
        return 0
    print(
        f"::warning::种子已 {age} 天未重建，本轮种子补台只进待验证清单。"
        "请在国内网络跑 tools/rebuild_seed.py 重建 config/seed.m3u。"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
