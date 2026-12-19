# 本地 Docker 跑批说明

本目录的镜像**不是常驻服务**，而是一次性采集跑批：启动 → 跑 `python -m src.run` → 写 `output/` → 退出。
想看台单请用 GitHub Pages（`itv.19860519.xyz`）或 `output/tv.m3u` / `output/tv.txt`。

## 一、和 GitHub Actions 保持一致的三件事

线上质量取决于判据，判据取决于这三项，本地必须对齐，否则会出现“线上能播、本地判死”：

| 项 | Actions 里的值 | 本地怎么对齐 |
|---|---|---|
| 出口 IP（`IPTV_PROXY`） | Secret `IPTV_PROXY` | `cp .env.example .env` 后填同一个地址 |
| 并发（`MAX_WORKERS`） | 24（云端 2 核起步） | 家用 NAS 2 核给 8，4 核给 12~16 |
| 配置（`config/`） | 仓库内 `config/*` | 走镜像内置，**不要**挂空目录，见下文 |

## 二、部署

```bash
cd docker
cp .env.example .env      # 填 IPTV_PROXY
docker compose -f docker-compose up -d
docker logs -f iptv-collector
```

跑完容器自动退出（`restart: "no"`）。要定时跑，用飞牛「计划任务」每天执行：

```bash
docker start iptv-collector
```

或在宿主机 crontab：

```cron
0 6,18 * * * docker start iptv-collector >/dev/null 2>&1
```

## 三、目录与数据

| 挂载 | 作用 | 删掉的后果 |
|---|---|---|
| `./data` | `iptv_cache.db`：候选池、冻结源、复测排期 | 每轮从头学，结果会一轮比一轮少 |
| `./output` | `tv.txt`、`tv.m3u`、`by-region/`、日志 | 只是少历史结果，不影响判据 |

**不要挂载 `./config`**：镜像里已经带了一份 `config/`，挂个空目录会把 `config.yaml`、`demo.txt`、`alias.txt`、`blacklist.txt` 全盖住。`config_loader` 读不到只打一行警告就走默认值——表现是频道排序乱、别名没合并、黑名单失效，但**不报错**。
要改配置就改仓库里的 `config/`，重新 `docker build`。

入口脚本已经做了兜底：如果确实挂了空 config，会从镜像内 `/app/.config_default` 把缺失文件补进去。

## 四、资源与架构

- `cpus: "2.0"`、`mem_limit: 3g` 是保守值。`ffmpeg_mode: deep` 会真解码，CPU 打满很正常，按机器调。
- 镜像多架构（amd64 / arm64）。**ARM NAS 上 deep 模式很慢**，容易在 `timeout: 8` / `probe_timeout: 14` 下误杀，建议在 compose 里加：

  ```yaml
  - FFMPEG_MODE=light
  ```

  或把这两个超时放大到 15 / 25。
- `init: true` 负责回收 ffmpeg 子进程。没有它，容器被 `docker stop` 后可能留下孤儿进程继续吃 CPU。

## 五、退出码约定

| 退出码 | 含义 | 计划任务该怎么做 |
|---|---|---|
| 0 | 正常，`output/tv.m3u` 已生成 | 继续 |
| 2 | 跑完了但没生成 `tv.m3u`（通常本轮全是兜底/异常） | 告警，查日志 |
| 非 0 其它 | Python 异常 | 查 `docker logs` |

`run.py` 内部“没抓到频道 → 保留缓存初版 → return 0”的分支仍会走 0，如果希望这种情况也报错，需要改 `src/run.py` 的返回值（本次未动业务代码）。

## 六、常见问题

- **`docker logs` 一直没输出**：旧镜像没设 `PYTHONUNBUFFERED`，请用本版重建。
- **`ip:8080` 打不开**：正常，镜像里没有 Web 服务，页面在 GitHub Pages。
- **推镜像报 `repository name must be lowercase`**：workflow 里镜像名必须全小写 `用户名/itv`。
- **arm64 上 `ffmpeg` 找不到**：确认基础镜像是 Debian（`python:3.10-slim`），`apt install ffmpeg` 在 arm64 有官方包。
