# src/report.py
"""每轮「体检报告」：把各阶段的真实数字落盘成 report.json（站点再渲染一页）。

为什么要它：以前一轮 40 分钟的日志里，测速 12954 个地址、通过 2716、闸门 965/2036、
沿用 176+8 ——这些数字只存在于 Actions 日志里，过一晚就翻不到了。
用户（以及我们自己）想在网页上核对「这轮到底发生了什么」，得有个结构化留档。

用法：
    from src.report import REPORT
    REPORT.reset()
    REPORT.set("sources", 13)
    REPORT.stage("测速", unique=12954, ok=2716)
    REPORT.save(output_dir)      # 写 output/report.json（原子写）
"""
import json
import os
import time
from pathlib import Path
from typing import Any, Dict


class RoundReport:
    def __init__(self):
        self.data: Dict[str, Any] = {}
        self.reset()

    def reset(self) -> None:
        self.data = {
            "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "stages": [],
            "counters": {},
            "notes": [],
        }

    # ---- 写入 ----
    def set(self, key: str, value: Any) -> None:
        self.data["counters"][key] = value

    def section(self, key: str, value: Any) -> None:
        """写到顶层（用于失败原因分布、证据等级这类表结构，不混进 counters 的扁平键值里）"""
        self.data[key] = value

    def update(self, **kwargs: Any) -> None:
        self.data["counters"].update(kwargs)

    def stage(self, name: str, **fields: Any) -> None:
        item = {"stage": name, "t": time.strftime("%H:%M:%S")}
        item.update(fields)
        self.data["stages"].append(item)

    def note(self, msg: str) -> None:
        self.data["notes"].append({"t": time.strftime("%H:%M:%S"), "msg": msg})

    # ---- 输出 ----
    def to_dict(self) -> Dict[str, Any]:
        return self.data

    def save(self, output_dir: Path) -> Path:
        path = Path(output_dir) / "report.json"
        tmp = path.with_suffix(".json.tmp")
        payload = json.dumps(self.data, ensure_ascii=False, indent=1)
        tmp.write_text(payload, encoding="utf-8")
        os.replace(tmp, path)
        return path


REPORT = RoundReport()
