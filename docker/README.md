# 本地 Docker 跑批与自建订阅

本目录的镜像**不是常驻服务**，而是一次性采集跑批：启动 → 跑 `python -m src.run` → 写 `output/` → 退出。
产物是标准的 `tv.m3u` / `tv.txt` / `by-region/`，**本地直接能被播放器订阅**，不依赖 GitHub Pages。

> 和云端 Actions 的关系：两条腿完全独立。本地这轮**不和云端合并、不做补充**，就是拿你这台机器的出口网络重新判一遍——所以它回答的是"这些源在你家能不能播"，云端回答的是"在 Azure 机房能不能播"。两边结果不同是正常的。

---

## 一、本地怎么用（重点）

跑完之后 `output/` 里就是成品，起一个只读静态服务就能给电视/手机订阅。

### 1. 起静态服务（一次配置，长期有效）

```bash
cd /vol1/1000/docker/ITV

# nginx.conf：对 txt/m3u/json 关掉缓存，避免播放器吃到旧列表
cat > nginx.conf <<'EOF'
server {
    listen 80;
    root /usr/share/nginx/html;
    charset utf-8;
    location / {
        add_header Cache-Control "no-store";
        etag off;
        if_modified_since off;
        try_files $uri $uri/ =404;
    }
    types { text/plain txt m3u m3u8 json; }
}
EOF

docker run -d --name iptv-web --restart unless-stopped \
  -p 8088:80 \
  -v /vol1/1000/docker/ITV/output:/usr/share/nginx/html:ro \
  -v /vol1/1000/docker/ITV/nginx.conf:/etc/nginx/conf.d/default.conf:ro \
  nginx:alpine
```

自检：

```bash
curl -I http://127.0.0.1:8088/tv.m3u      # 期望 200
curl -I http://127.0.0.1:8088/tv.txt      # 期望 200
```

### 2. 播放器填什么地址

| 地址 | 给谁用 | 说明 |
|---|---|---|
| `http://192.168.1.175:8088/tv.m3u` | TiviMate、Kodi、VLC、PotPlayer、IPTV Pro | 带台标分组的标准 M3U，**首选** |
| `http://192.168.1.175:8088/tv.txt` | DIYP 影音、电视家类、部分电视盒子 | `频道名,地址` 的 txt 订阅格式 |
| `http://192.168.1.175:8088/index.html` | 浏览器 | 本轮的台单总览页，手机上也能直接点开看 |

- 手机/电视与 NAS 必须在同一局域网；跨网段要放行 8088。
- 播放器里选"远程订阅/URL 订阅"，粘上地址即可；下次开 APP 会自动重拉，列表每轮更新后自动生效。
- 电视端装 TiviMate 时注意：**不要**勾选"仅 WiFi"，否则有线连接的盒子拉不到列表。

### 3. 播不动怎么办

| 现象 | 原因 | 处理 |
|---|---|---|
| 只有个别台黑屏/转圈 | 该台的地址是境外共享服务器，判定时能连、现在挂了 | 在播放器里长按该台→换"备用线路"，或等下一轮跑批换源 |
| 央视整组都播不动 | 央视候选被少数几个"租用服务器"占满，那台一挂整组全挂 | 见下方"央视专项"；也可以在 `config/subscribe.txt` 里补一个稳定的央视源 |
| 全部台都播不动 | 多半是订阅地址写错或服务没起 | 浏览器直接开 `http://192.168.1.175:8088/tv.m3u`，能下到文件就说明服务正常，问题在播放器 |
| 列表是老版本 | 播放器缓存 | 订阅编辑里点"刷新列表"；本服务的 nginx 已关缓存 |

**央视专项**：本项目的央视台常年由少数几个用自己服务器转播的源提供（不是运营商源），这类源的特点是可连通性波动大、且多个台共用一台机器——机器一挂，CCTV 全组同时失效。要稳定，建议在 `config/subscribe.txt` 里加一条运营商/官方源分组，或在播放器里给央视单独建一个订阅，指向你本地实测可播的地址。

---

## 二、部署

```bash
cd docker
cp .env.example .env      # 填 IPTV_PROXY（没有可用代理就留空）
docker compose -f docker-compose up -d
docker logs -f iptv-collector
```

跑完容器自动退出（`restart: "no"`）。

### 和 GitHub Actions 对齐的三件事

线上质量取决于判据，判据取决于这三项，本地不对齐就会出现"线上能播、本地判死"：

| 项 | Actions 里的值 | 本地怎么对齐 |
|---|---|---|
| 出口 IP（`IPTV_PROXY`） | Secret `IPTV_PROXY` | `cp .env.example .env` 后填同一个地址；没有就留空 |
| 并发（`MAX_WORKERS`） | 24 | 家用 2 核给 8，4 核给 24（实测 4 核 CPU 占用仅 25%） |
| 配置（`config/`） | 仓库内 `config/*` | 首跑从镜像拷出、之后挂载宿主机目录，见下文 |

### 探活走哪条线

`PROBE_DIRECT=true` 是这个镜像的默认取向：**探活/测速/流畅度闸门走宿主机直连，代理只用于拉 GitHub 上的源列表**。

不开这个的后果很具体：1 万多个国内源全部从 Clash 出去，大量本来秒开的台被 Clash 判成卡顿/超时，有效率和成品台数会直接腰斩（实测 3.3% → 36%）。

反过来，如果你确实需要"模拟海外出口的判定"，就设 `PROBE_DIRECT=false`，此时全部流量走 `IPTV_PROXY`。

---

## 三、目录与数据

| 挂载 | 作用 | 删掉的后果 |
|---|---|---|
| `./data` | `iptv_cache.db`：候选池、冻结源、复测排期、ffprobe 缓存 | 每轮从头学，结果会一轮比一轮少 |
| `./output` | `tv.txt`、`tv.m3u`、`by-region/`、`run.log` | 只是少历史结果，不影响判据 |
| `./config` | 从镜像拷出的配置：订阅源、别名、黑名单、台单 | 空目录会被入口脚本用内置底稿补齐 |

首次部署时先把镜像内的配置完整拷出来再挂：

```bash
docker create --name iptv-tmp zzgpy/itv:latest
docker cp iptv-tmp:/app/config/. ./config/
docker rm iptv-tmp
```

**不要直接挂一个空目录当 config**：那会把 `config.yaml`、`demo.txt`、`alias.txt`、`blacklist.txt` 全盖住，`config_loader` 只打一行警告就走默认值——表现是排序乱、别名不合并、黑名单失效，但**不报错**。

---

## 四、定时跑

`restart: "no"` 意味着它不会自己再跑。要每天跑，用宿主机 cron：

```cron
# /etc/cron.d/iptv-collector
0 3,15 * * * root /usr/bin/docker start iptv-collector
```

```bash
systemctl reload cron
```

飞牛 OS 的部分版本**没有可视化"计划任务"入口**，用上面的 `/etc/cron.d` 方式即可。
青龙面板不能代替：青龙容器一般只挂自己的数据目录，没有 `/var/run/docker.sock`，也没有 docker CLI，`docker start` 会直接报命令不存在。

手动触发一次：

```bash
docker start iptv-collector && docker logs -f iptv-collector
```

---

## 五、资源与并发

- 实测（4 核 / 3G / aarch64）：测速阶段整机 CPU 25%、内存 190MB；ffmpeg 深检阶段峰值约 400MB。`cpus: "3.0"`、`mem_limit: 1600m` 足够。
- `ffmpeg_mode: deep` 要真解码，**ffprobe 并发不能跟着测速的 `MAX_WORKERS` 走**：4 核上开 24 路 ffprobe 会互相抢 CPU，把本来能播的流判成超时。镜像里的校验器已把 ffprobe 并发限制为 `min(MAX_WORKERS, 8)`，并且**只缓存"通过"、不缓存"失败"**。
- 上一代的坑：失败的探测结果会写进 7 天缓存，下一轮连测都不测，成片台数会从 300+ 直接掉到几十。如果你的 `data/iptv_cache.db` 是旧镜像生成的，先清一次误判：

  ```bash
  sqlite3 data/iptv_cache.db "delete from ffprobe_cache where valid=0;"
  ```

- 想要更快可以设 `FFMPEG_MODE=light`（跳过真解码，只做 HTTP 段校验），代价是会放进一些"能拿到切片但解不出画面"的源。

---

## 六、退出码约定

| 退出码 | 含义 | 计划任务该怎么做 |
|---|---|---|
| 0 | 正常，`output/tv.m3u` 已生成 | 继续 |
| 2 | 跑完了但没生成 `tv.m3u`（通常本轮全是兜底/异常） | 告警，查日志 |
| 非 0 其它 | Python 异常 | 查 `docker logs` |

---

## 七、常见问题

- **`docker logs` 一直没输出**：旧镜像没设 `PYTHONUNBUFFERED`，请用本版重建。
- **`ip:8080` 打不开**：镜像里没有 Web 服务（`EXPOSE 8080/1935` 只是历史遗留），要订阅请按本文第一节起 `iptv-web`。
- **容器停在那不动了**：`restart: "no"` + 一次性任务，`Exited (0)` 就是跑完了，不是崩了。
- **结果比 Pages 少很多**：正常。云端有几千条历史积累、跑 7 小时、出口在海外机房；本地一轮 40~70 分钟，且只认"你家能播"。想追平台数就把 `./data` 留着长期跑，库会越跑越准。
- **推镜像报 `repository name must be lowercase`**：workflow 里镜像名必须全小写 `用户名/itv`。
- **arm64 上 `ffmpeg` 找不到**：基础镜像是 Debian，`apt install ffmpeg` 在 arm64 有官方包。
- **改完配置不生效**：只有 `./patch/*.py` 是 `:ro` 即时生效；改 `config/` 里的 yaml 需要重启容器；改 `src/` 里的代码需要重新 `docker build` 或照 `patch/` 的方式挂载。
- **手上这轮的日志在哪**：`output/run.log`（每轮覆盖），`docker logs iptv-collector` 保留容器生命周期内的全部输出。
