"""把本地改动的文件批量推到 zzgpy1/ITV 的 main 分支（Windows 上没有 git CLI 时用）。

用法：
    python tools/push_files.py config/blacklist.txt src/live_check.py tools/rebuild_seed.py
    python tools/push_files.py --message "修复xxx" config/blacklist.txt

已存在文件会自动 GET 当前 sha 再 PUT；新文件直接 PUT。
"""
from __future__ import annotations

import argparse
import base64
import importlib.util
import json
import pathlib
import sys
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
REPO = "zzgpy1/ITV"


def api(url, token, data=None, method="GET"):
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", "Bearer " + token)
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("User-Agent", "itv-push")
    if data:
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read() or b"{}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="+")
    ap.add_argument("--message", default="chore: 同步本地改动")
    args = ap.parse_args()

    spec = importlib.util.spec_from_file_location("rs", ROOT / "tools" / "rebuild_seed.py")
    rs = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rs)
    token = rs.find_token()

    for rel in args.files:
        p = ROOT / rel
        if not p.exists():
            print(f"跳过（不存在）: {rel}")
            continue
        body = {
            "message": f"{args.message} ({rel})",
            "branch": "main",
            "content": base64.b64encode(p.read_bytes()).decode(),
        }
        try:
            cur = api(f"https://api.github.com/repos/{REPO}/contents/{rel}?ref=main", token)
            body["sha"] = cur["sha"]
        except Exception:
            pass
        try:
            r = api(f"https://api.github.com/repos/{REPO}/contents/{rel}", token,
                    data=json.dumps(body).encode(), method="PUT")
            print(f"✅ {rel} -> {r['content']['sha'][:8]}")
        except Exception as e:
            print(f"❌ {rel}: {e}")


if __name__ == "__main__":
    main()
