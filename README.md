# 📺 IPTV 智能整理平台

> 全自动 IPTV 直播源采集 · 测速 · 验证 · 分类 · 自治管理
> 跑在 GitHub Actions 上，不需要服务器，也不需要自己维护。

![Python](https://img.shields.io/badge/Python-3.10+-3776AB?logo=python&logoColor=white)
![Actions](https://img.shields.io/badge/GitHub%20Actions-每%206%20小时-2088FF?logo=githubactions&logoColor=white)
![Output](https://img.shields.io/badge/输出-tv.m3u%20%2F%20tv.txt-2ea44f)
![License](https://img.shields.io/badge/License-MIT-yellow)

---

## 📌 这是什么

一堆公开 IPTV 源，能播的没几个。这个项目干的事就一件：**把它们全试一遍，只留真正能播的，并按你的频道顺序排好**。

每轮流程：

```
拉取订阅源  →  解析去重  →  HTTP 测速  →  ffmpeg 深检  →  流畅度闸门  →  同名频道取最优  →  分类排序  →  输出 tv.m3u / tv.txt
```

一轮实测：**1.7 万多个地址全量验证**。GitHub Actions（x86，24 并发）约 3~4 分钟；家用 NAS（4 核 ARM，12 并发）约 1.5~2 小时。

---

## ✨ 功能特点

| 能力 | 说明 |
|---|---|
| 🧲 多源聚合 | 同时拉取 16~17 个公开订阅源，自动解析 M3U / TXT，按「台名 + 地址」去重；拉源失败会自动换另一条出口重试，不整源丢弃 |
| ⚡ 双层验证 | HEAD + Range 下载双重探测，再看文件头是不是真的流（`#EXTM3U` / `ftyp` / `ts` / `flv`）；再交给 ffmpeg 深检编码 |
| 🧠 自治候选池 | 新源先进候选池，多次验证达标（成功率 ≥50%、平均延迟 ≤3000ms）才允许顶替现有源 |
| 🎬 流畅度闸门 | 真拉连续分片，量首字节与吞吐，转圈或卡的源直接不给进 |
| 🗂 智能分类 | 央视 / 卫视 / 地方（省份）/ 港澳台自动归类，最终顺序由 `config/demo.txt` 决定 |
| 🚫 黑名单与冻结 | 连续失败的地址进入冻结表按 2h→6h 退避，不再每轮反复拖慢任务 |
| 📉 越跑越快 | 同址去重 + 死主机跳过 + 测速缓存 + SQLite WAL，比早期版本快约 8 倍 |
| 🎯 输出极简 | 只生成 `tv.m3u` 与 `tv.txt` 两个文件 |

---

## 🚀 快速开始

### 方式一：GitHub Actions（推荐）

1. **Fork** 本仓库到你的账号。
2. 进入 **Actions** 标签，点击 `I understand my workflows, go ahead and enable them`。
3. （可选）手动跑一次：**Actions → IPTV 源智能更新与整理 → Run workflow**。
4. 拿到播放列表（把 `你的用户名` 换成自己的）：

```text
M3U  https://你的用户名.github.io/ITV/output/tv.m3u
TXT  https://你的用户名.github.io/ITV/output/tv.txt
```

> 工作流每 **6 小时**（`0 */6 * * *`）自动跑一轮，结果直接 commit 回仓库；Pages 打开后即可用上面的地址订阅。
>
> 工作流带 `concurrency: iptv-update`，同一时间只允许一个 run，避免两次采集同时 `git push` 互相打断（会看到推送步骤红叉）。

### 方式二：本地 / Docker

```bash
git clone https://github.com/你的用户名/ITV.git
cd ITV
pip install -r requirements.txt      # 运行依赖（Actions、Docker 也只用这一份）
# 需要打包 exe / GUI 时再装：pip install -r requirements-dev.txt

sudo apt-get install -y ffmpeg       # 可选，用于 ffmpeg 深度验证
python -m src.run
```

产物会写到 `output/`。

---

## 📂 输出说明

| 文件 | 内容 |
|---|---|
| `output/tv.m3u` | 标准 M3U 播放列表，按 `demo.txt` 顺序分组，只含云端实测能流畅播的源 |
| `output/tv.txt` | TXT 格式，每行 `频道名,URL` |
| `output/by-region/*.m3u` | **分省订阅**：按「省份-运营商」拆开的运营商内网源，见下节 |
| `output/by-region/index.md` | 分省订阅清单（频道数、央视/卫视条数、下载链接） |
| `output/by-region/index.html` | **分省选择页**：自动识别所在省份并高亮推荐包 |
| `output/index.html` | **站点首页**：本轮统计、各文件复制/预览/下载入口（模板见 `src/site.py`） |
| `data/iptv_cache.db` | 运行期状态库（测速缓存 / 候选池 / 稳定源 / 冻结表），**不入库** |

> `data/*.db` 不提交进仓库，避免仓库膨胀；Actions 用 `actions/cache` 在每轮之间恢复它，学习状态不会丢。本地运行会自动重建。

首页只改了样式、想立刻刷新（不重跑采集）：

```bash
python -m src.site        # 读 output 里现有成品，重算统计并重画首页
```

---

## 🗺️ 分省订阅：把运营商内网源捡回来

公开源里大量地方台、卫视只有这种地址：

```text
江苏卫视,http://42.237.223.183:8899/rtp/225.1.4.83:1112$河南联通11
```

`$河南联通11` 是「省份 + 运营商 + 城域网编号」，前面的 `:8899/rtp/...` 是河南联通的 HTTP→组播网关——**只有河南联通网络里的用户能访问**。云端 runner 在海外，这类地址一律拉不动，如果混进主列表就是“列表很全、点开全黑”。

所以它们被单独分桶输出：

| 文件 | 说明 |
|---|---|
| `output/by-region/河南-联通.m3u` | 河南联通用户订这条 |
| `output/by-region/四川-电信.m3u` | 四川电信用户订这条 |
| `output/by-region/index.html` | **选择页**：自动识别你的省份/宽带并高亮推荐的包 |
| `output/by-region/index.md` | 纯文本清单表 |

选包逻辑很简单：**你在哪个省、用哪家宽带，就订哪一条**。同一省不同地市、不同城域网也可能不通，所以每个台会保留 `regional_max_per_channel`（默认 3）条不同城域网的备选。

识别规则：源里 `$标记` 的运营商会被归一成「电信 / 联通 / 移动 / 广电」四类——`歌华`、`有线`、`华数`、`天威` 归为广电，`铁通` 归为移动，`长城` 单列。

```yaml
regional_enable: true       # 关掉就不生成 by-region
regional_min_channels: 3    # 一个包不足这么多个频道就不生成
regional_max_per_channel: 3 # 同一个台保留几条备选网关
```

> 注意：主 `output/tv.m3u` 与 `output/by-region/*.m3u` 是两套东西。前者保证“随处能播”，后者保证“本省能播全”，别混用。

---

## ⚙️ 配置说明

全部配置在 `config/config.yaml`，Actions 里用环境变量覆盖。

### 性能相关

| 配置项 | 默认值 | 说明 |
|---|---|---|
| `max_workers` | `40` | 并发探测数；x86 CI 建议 24，4 核 ARM 建议 12（纯网络 IO，别再往上堆） |
| `timeout` | `6` | 单地址探活超时（秒）；只影响探活，不影响拉源 |
| `http_timeout` | `6` | 下载测速超时（秒） |
| `fetch_timeout` | `20` | 单个订阅源拉取超时（秒）；拉整份 txt/m3u 专用，与探活超时分开 |
| `host_dead_threshold` | `3` | 同一主机连续几次「网络层」失败后，本轮跳过该主机其余地址 |
| `candidate_test_limit` | `800` | 每轮最多测多少个候选源（按最久未检查轮转） |

### 验证与冻结

| 配置项 | 默认值 | 说明 |
|---|---|---|
| `ffmpeg_enable` | `true` | 是否启用 ffmpeg 深度验证 |
| `ffmpeg_mode` | `deep` | `deep` / `quick` / `off` |
| `ffprobe_cache_hours` | `168` | ffprobe 结果缓存时长 |
| `slow_speed_threshold` | `3000` | 慢速阈值（毫秒），超过不算优质源 |
| `max_retry_before_blacklist` | `3` | 连续失败几次进入冻结 |
| `freeze_retest_hours` | `2` | 首次冻结后的重测间隔 |
| `freeze_retest_max_hours` | `6` | 指数退避的重测上限 |
| `fail_count_interval_minutes` | `30` | 同一地址 30 分钟内重复失败不叠加计数（防止连跑几轮误冻结） |

> **冻结表被误伤了怎么救**：把探活超时压太短、或者所有请求都绕到代理出去，会让大批本来能播的源被判死、写进 `frozen_sources`，越跑越少。查数量和清空：
>
> ```bash
> sqlite3 data/iptv_cache.db "select count(*) from frozen_sources;"
> sqlite3 data/iptv_cache.db "delete from frozen_sources;"
> ```
>
> 清完下一轮全量重测，能播的会自己回来。

### 候选池与清理

| 配置项 | 默认值 | 说明 |
|---|---|---|
| `candidate_min_success` | `3` | 候选源最少成功次数 |
| `candidate_min_success_rate` | `0.5` | 候选源最低成功率 |
| `candidate_max_latency` | `3000` | 候选源最大平均延迟（毫秒） |
| `speed_history_days` | `7` | 测速历史保留天数 |
| `candidate_stale_days` | `30` | 长期未提升的候选源回收天数 |
| `max_sources_per_channel` | `3` | 每个频道保留的最大备用源数 |

完整项见 [`config/config.yaml`](config/config.yaml)。

---

## 🧠 它为什么能越跑越快

早期版本一轮要 30 分钟，现在 3~4 分钟，靠的是这几件事：

- **同址去重**：同一个 URL 常被不同台名重复收录，一个地址只探一次，结果分发给所有台名。
- **死主机跳过**：某台主机连续 3 次连接超时/拒绝，本轮直接放弃它剩下的地址（HTTP 403 之类不算，避免误杀 CDN）。
- **测速缓存**：24h 内已通过的频道直接复用结果；ffprobe 结果缓存 7 天。
- **SQLite WAL**：原来每次写都 fsync，1.7 万频道就是几万次落盘；改成 `journal_mode=WAL` + `synchronous=NORMAL`。
- **冻结表自愈**：冻结记录异常膨胀（>5000 条）时整表重置，避免历史误冻结把真实频道一起挡掉。
- **单行进度条**：日志里每 20 秒一行进度，不再把 Actions 日志刷成几千行。

---

## 🧩 自治模式工作流程

1. **采集** — 拉取全部订阅源，解析去重。
2. **测速验证** — HTTP 探测 + ffmpeg 深检，剔掉无效、广告、黑名单地址。
3. **候选池观察** — 新源进入候选池，满足「成功 ≥3 次、成功率 ≥50%、延迟 ≤3000ms」才标记为稳定。
4. **提升** — 只有比现有源快 10% 以上才替换，避免同级源来回抖动。

---

## 🎯 选源规则：只留实测最好的那个

不设固定源，也不做任何强制注入。同名频道只在本轮**测速 + ffmpeg + 流畅度闸门**全部通过的候选里挑一个：

1. 编码优先 h264（兼容性最好）；
2. 吞吐高的优先（吞吐低必然卡）；
3. 吞吐接近时，首字节/延迟低的优先；
4. 每个频道最多保留 `max_sources_per_channel` 个备源一起写进 m3u，播放器可回退。

`src/fixed_sources.py` 里只剩一张 `EXTRA_SOURCES`：一批已知可用的国内直连央视地址，它们跟订阅源完全同规则测、同规则过闸门，过不了就丢，不保证出现在输出里。

---

## 🎬 流畅度闸门：测速通过不等于能播

只判断「能拉到」是不够的：点开转圈、播十秒卡一下，都是「测速通过但没法看」。所以在测速、ffmpeg 之后还有一道闸门，**真的播一遍**：

- 顺着 m3u8 最多下钻 2 层，取直播沿的连续 `gate_segments`（默认 3）个分片，逐段拉流；
- 量两个指标：**首字节时间**（点开要不要等）和**吞吐**（播起来会不会卡）；
- 首字节超过 `gate_max_ttfb_ms` 或吞吐低于 `gate_min_kbps` 的，直接不进输出。

```yaml
gate_enable: true
gate_segments: 3          # 连着拉几个分片
gate_min_kbps: 200        # 吞吐下限（KB/s，约 1.6Mbps）
gate_max_ttfb_ms: 3000    # 首字节上限，超过就是点开转圈
gate_top_per_channel: 2   # 每个台先真播几个候选，省时间
gate_priority_extra: 10   # 央视/卫视前序候选全挂时，再往后补测几个
gate_read_bytes: 1572864  # 单段读这么多就够算吞吐
```

**重点频道兜底**：一个台往往有多条候选，前两条恰好是坏的很常见。央视/卫视这类重点台若前两个候选全播不动，会按顺序继续往后补测（`gate_priority_extra`），救回一个就不再往下试——既不为劣质源降标准，也不让整台因为排序靠前的坏源消失。

日志会给出通过率、吞吐中位数、最低值，以及一条**覆盖检查**：

```text
📋 覆盖检查: 央视 18/18（缺 CCTV-3, CCTV-6）
📋 覆盖检查: 卫视 27/34（缺 江苏卫视, 山东卫视…）
```

缺的台就说明这批源里没有能过闸门的地址（CCTV-5/6/8 属加密付费频道，公开源基本没有可用地址），不是被分类环节吃掉的。

---

## 🧭 让云端检测等价于你家网络

GitHub 的 runner 在海外机房，它测通 ≠ 你家能播，它测死 ≠ 你家不能播，央视这类受地域策略影响的频道差别最大。

**解法：给 runner 一个国内出口代理。** 在仓库 `Settings → Secrets and variables → Actions` 新建 Secret `IPTV_PROXY`：

```text
http://用户名:密码@国内代理地址:端口
```

设置后，采集、测速、流畅度闸门全部走这个出口，测出来的首字节与吞吐就接近你家的真实观感，输出可以直接信。

没设代理时，国内直连那批地址大概率过不了闸门（海外机房够不到或吞吐不够），央视条数会明显变少——这是诚实的结果，不是 bug。

### 反过来：在你家 NAS 上跑，别让探活走代理

家里本来就在国内，探活再绕一层代理只会把“能播”测成“卡”。这时用 `PROBE_DIRECT=true`：

- **探活 / 测速 / 流畅度闸门走本机直连**（测出来的就是你电视上真实的观感）
- **代理只用于拉 GitHub 源**（`raw.githubusercontent.com` 在你家可能被墙或只有 IPv6，必须借道）

```yaml
environment:
  - IPTV_PROXY=http://192.168.1.1:7890   # 只用来拉源
  - PROBE_DIRECT=true                    # 探活别走它
```

> 不开这个开关时，`IPTV_PROXY` 是会话级的，一万多个国内地址的探活会全部从 Clash 出去，大批被误判成卡顿/失败并写进冻结表——这是踩过的坑。

---

## 📋 自定义频道顺序

编辑 `config/demo.txt`，格式与常见 IPTV 直播源一致：

```text
央视频道,#genre#
CCTV-1 综合
CCTV-2 财经

卫视频道,#genre#
湖南卫视
浙江卫视
```

支持精确匹配、包含匹配、拼音匹配与省份自动归类（`demo_match_mode` 控制匹配方式）。

**`demo.txt` 只决定顺序，不再决定生死**：未被 demo 收录的频道不会被丢弃，而是按频道名里的所在地自动落进 `☘️XX频道`（demo 没这个省就现场新建一个）；`Zhejiang TV`、`hunan weishi` 这类纯拼音/英文台名同样能识别回省份；实在认不出地名的归到 `🧩其他频道`。只有明确的非电视内容（春晚录像、景区慢直播、测试台等）才会被过滤。

---

## 🐳 Docker 部署

镜像同时构建 **amd64 / arm64** 两个架构，x86 主机和 ARM NAS 都能直接 `pull`（推 Docker Hub：`zzgpy/itv`）。

```bash
docker pull zzgpy/itv:latest

docker run --rm --init \
  -v $(pwd)/data:/app/data \
  -v $(pwd)/output:/app/output \
  -e TZ=Asia/Shanghai \
  -e AUTONOMOUS_MODE=true \
  -e FFMPEG_ENABLE=true \
  -e MAX_WORKERS=12 \
  -e TIMEOUT=6 \
  zzgpy/itv:latest
```

| 挂载 / 变量 | 作用 |
|---|---|
| `-v $(pwd)/data:/app/data` | 持久化数据库与候选池，避免每次重新学习 |
| `-v $(pwd)/output:/app/output` | 取出生成的 `tv.m3u` / `tv.txt` / `index.html` |
| `-v $(pwd)/config:/app/config` | 挂自定义 `config.yaml`、`demo.txt`、`alias.txt`、`blacklist.txt`、`subscribe.txt` |
| `--init` | 回收 ffmpeg 等子进程，避免容器停了留下孤儿进程吃 CPU |
| `-e` | 覆盖任意配置项 |

> ⚠️ **不要把空目录挂到 `config/`**。镜像里自带一份完整默认配置，挂一个空目录会把它们盖掉，结果是频道顺序、别名、黑名单**全部静默失效**（程序只打一行警告就继续跑）。要么不挂，要么先把镜像里的配置拷出来再挂：
>
> ```bash
> docker cp iptv-collector:/app/config ./config
> ```

### docker-compose

```yaml
services:
  iptv-collector:
    image: zzgpy/itv:latest
    container_name: iptv-collector
    restart: "no"          # 一次性跑批：跑完自己退出，靠计划任务再拉起
    init: true
    cpus: "3.0"            # 4 核机器留 1 核给别的容器
    mem_limit: 1600m
    environment:
      - TZ=Asia/Shanghai
      - AUTONOMOUS_MODE=true
      - FFMPEG_ENABLE=true
      - MAX_WORKERS=12     # 纯网络 IO，12 并发够用；别直接抄 config 里的 40
      - TIMEOUT=6
      - ENABLE_GITHUB_PROXY=false   # 内置 ghproxy 镜像已大面积失效，别让它白等 15s
      - GITHUB_PROXY_TIMEOUT=4
      - IPTV_PROXY=${IPTV_PROXY:-}  # 只用于拉源，值写在同目录 .env
      - PROBE_DIRECT=true           # 探活走本机直连，不绕代理
    volumes:
      - ./data:/app/data
      - ./output:/app/output
      - ./config:/app/config
```

### 定时运行

容器是**一次性跑批**：跑完自动退出（`restart: "no"`），用系统 cron 定时 `docker start` 再触发。比每轮 `docker run` 省事，数据库和挂载都不用重复配。

```text
# /etc/cron.d/iptv-collector
SHELL=/bin/bash
PATH=/usr/local/sbin:/usr/local/bin:/sbin:/bin:/usr/sbin:/usr/bin
0 3,15 * * * root /usr/bin/docker start iptv-collector >/dev/null 2>&1
```

```bash
sudo systemctl reload cron
docker logs --tail 50 iptv-collector     # 看这一轮跑到哪
```

跑的时候容器状态是 `Up`，跑完变 `Exited (0)`——**退出是正常的**，不是崩了。想核对退出码：`docker inspect iptv-collector --format '{{.State.ExitCode}}'`。

---

## 🌱 环境变量

| 变量 | 默认值 | 说明 |
|---|---|---|
| `AUTONOMOUS_MODE` | `true` | 启用自治模式（推荐） |
| `FFMPEG_ENABLE` | `true` | 启用 ffmpeg 深度验证 |
| `FFMPEG_MODE` | `deep` | `deep` / `quick` / `off` |
| `MAX_WORKERS` | `40` | 并发探测数（x86 CI 24、4 核 ARM 12） |
| `TIMEOUT` | `6` | 单地址探活超时（秒），不影响拉源 |
| `IPTV_PROXY` | 空 | 出口代理；云端 runner 用它贴近家庭网络 |
| `PROBE_DIRECT` | `false` | `true` = 探活/闸门走本机直连，代理只用于拉源（家里部署开这个） |
| `ENABLE_GITHUB_PROXY` | `true` | 是否用 GitHub 加速镜像拉 `raw.githubusercontent.com`；镜像多已失效，建议 `false` |
| `GITHUB_PROXY_TIMEOUT` | `15` | 单个加速镜像尝试超时（秒） |
| `ENABLE_DEMO_FILTER` | `true` | 按 `demo.txt` 筛选频道 |
| `ENABLE_ALIAS` | `true` | 启用别名匹配 |
| `ENABLE_BLACKLIST` | `true` | 启用黑名单过滤 |
| `DATABASE_ENABLE` | `true` | 启用本地数据库缓存 |

---

## 🗂 项目结构

```text
ITV/
├─ config/
│  ├─ config.yaml          # 全部配置
│  ├─ demo.txt             # 频道分组与顺序（33 个分类）
│  ├─ alias.txt            # 频道别名
│  ├─ blacklist.txt        # 黑名单关键词
│  └─ subscribe.txt        # 订阅源列表
├─ src/
│  ├─ run.py               # 入口：采集 → 测速 → 验证 → 合并 → 生成
│  ├─ orchestrator.py      # 自治模式编排（发现 / 候选测速 / 观察 / 提升）
│  ├─ fetcher.py           # 订阅源拉取（单源独立超时、失败回退缓存）
│  ├─ proxy_utils.py       # 拉源代理与双跳回退（代理 ⇄ 直连）
│  ├─ http_client.py       # 全局 aiohttp 会话（PROBE_DIRECT 在这里生效）
│  ├─ speed_tester.py      # 测速与过滤（同址去重、死主机跳过、进度条）
│  ├─ ffmpeg_validator.py  # ffmpeg 深度验证
│  ├─ generator.py         # 输出 tv.m3u / tv.txt
│  ├─ site.py              # 生成站点首页（也可单独跑：python -m src.site）
│  ├─ merger.py            # 同名多源合并，按吞吐/延迟取最优
│  ├─ candidate/           # 候选池模型与观察器
│  ├─ stable/              # 稳定源管理
│  ├─ source_pool/         # 新源发现
│  └─ database.py          # SQLite 状态库
├─ output/                 # tv.m3u、tv.txt、index.html、by-region/
├─ index.html              # Pages 首页（由 src/site.py 生成）
└─ data/                   # 运行期状态（不入库）
```

---

## 🧾 近期改动

| 日期 | 改动 |
|---|---|
| 2026-12-20 | 首页改版：固定两列栅格、卡片等高、按钮等宽贴底、顶部数字四等分；新增 `python -m src.site` 可单独重画页面 |
| 2026-12-20 | 拉源超时与探活超时解耦：整份 txt/m3u 用 `fetch_timeout`（20s），单次尝试 8s，失败自动换另一条出口（代理 ⇄ 直连）重试，不再整源判死 |
| 2026-12-20 | 新增 `PROBE_DIRECT`：家里部署时探活走本机直连，代理只用于拉 GitHub 源 |
| 2026-12-20 | `update_iptv` 工作流加并发组，避免两个 run 同时 push `main` |
| 2026-12-19 | Docker 修复：镜像名小写（Docker Hub 拒绝大写）、`init` 回收子进程、`TZ`、入口脚本正确捕获退出码、不再挂空 `config` |
| 2026-12-19 | 新增多架构构建（amd64 / arm64）与 `docker/README.md`、`docker/.env.example` |

---

## ⚠️ 免责声明

- 本项目仅用于个人学习与测试，不得用于任何商业用途。
- 所有节目源均来自互联网公开链接，项目本身不存储、不篡改任何媒体内容。
- 严禁将本项目及生成的播放列表用于商业传播、二次分发。
- 因违规使用产生的任何法律责任，均由使用者自行承担。

## 📄 许可证

[MIT License](LICENSE)
