# -*- coding: utf-8 -*-
"""云端：触发 GitHub Actions 工作流、查状态、拉产物"""
from __future__ import annotations

import time

import requests

API = "https://api.github.com"


class CloudError(Exception):
    pass


class GitHubCloud:
    def __init__(self, token: str, owner: str, repo: str, workflow: str):
        self.token = token.strip()
        self.owner = owner.strip()
        self.repo = repo.strip()
        self.workflow = workflow.strip()
        self.session = requests.Session()
        self.session.trust_env = False
        self.session.headers.update({
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "ITVDesktop",
        })

    # ---------- 底层 ----------
    def _req(self, method: str, path: str, **kw):
        if not self.token:
            raise CloudError("还没填 GitHub Token")
        url = f"{API}/repos/{self.owner}/{self.repo}{path}"
        r = self.session.request(method, url, timeout=25, **kw)
        if r.status_code == 401:
            raise CloudError("Token 无效或已过期（401）")
        if r.status_code == 403:
            raise CloudError("Token 权限不够（403），需要 Actions: write")
        if r.status_code == 404:
            raise CloudError("仓库或工作流找不到（404）")
        if r.status_code >= 400:
            raise CloudError(f"GitHub 返回 {r.status_code}: {r.text[:160]}")
        return r

    # ---------- 触发 ----------
    def trigger(self, ref: str = "main", force_refresh: bool = False,
                skip_discover: bool = False) -> str:
        body = {"ref": ref, "inputs": {
            "force_refresh": "true" if force_refresh else "false",
            "skip_discover": "true" if skip_discover else "false",
        }}
        self._req("POST", f"/actions/workflows/{self.workflow}/dispatches", json=body)
        time.sleep(2)
        run = self.latest_run()
        return str(run.get("id", "")) if run else ""

    def latest_run(self) -> dict | None:
        r = self._req("GET", f"/actions/workflows/{self.workflow}/runs",
                      params={"per_page": 1})
        runs = r.json().get("workflow_runs", [])
        return runs[0] if runs else None

    def run_info(self, run_id: int | str) -> dict:
        r = self._req("GET", f"/actions/runs/{run_id}")
        return r.json()

    def wait_run(self, run_id: int | str, timeout: float = 3600,
                 on_tick=None) -> dict:
        t0 = time.time()
        while time.time() - t0 < timeout:
            info = self.run_info(run_id)
            status = info.get("status")
            concl = info.get("conclusion")
            if on_tick:
                on_tick(status, concl, int(time.time() - t0))
            if status == "completed":
                return info
            time.sleep(15)
        raise CloudError("等工作流超时了")

    @staticmethod
    def describe(info: dict) -> str:
        st = info.get("status") or ""
        cc = info.get("conclusion") or ""
        cn = {"queued": "排队中", "in_progress": "运行中",
              "completed": "已完成", "waiting": "等待中"}
        cc_cn = {"success": "成功", "failure": "失败", "cancelled": "已取消",
                 "skipped": "跳过", "timed_out": "超时"}
        return f"{cn.get(st, st)} / {cc_cn.get(cc, cc) or '—'}"
