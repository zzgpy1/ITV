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
拉取订阅源  →  解析去重  →  HTTP 测速  →  ffmpeg 深检  →  合并固定源  →  分类排序  →  输出 tv.m3u / tv.txt
```

一轮实测：**17,000+ 个地址全量验证，约 3~4 分钟**（GitHub Actions 免费额度完全够用）。

---

## ✨ 功能特点

| 能力 | 说明 |
|---|---|
| 🧲 多源聚合 | 同时拉取 12 个公开订阅源，自动解析 M3U / TXT，按「台名 + 地址」去重 |
| ⚡ 双层验证 | HEAD + Range 下载双重探测，再看文件头是不是真的流（`#EXTM3U` / `ftyp` / `ts` / `flv`）；再交给 ffmpeg 深检编码 |
| 🧠 自治候选池 | 新源先进候选池，多次验证达标（成功率 ≥50%、平均延迟 ≤3000ms）才允许顶替现有源 |
| 🔒 固定源保护 | 央视等优质源写死在 `src/fixed_sources.py`，可自动优化也可锁定禁止替换 |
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
| `output/tv.m3u` | 标准 M3U 播放列表，按 `demo.txt` 顺序分组 |
| `output/tv.txt` | TXT 格式，每行 `频道名,URL` |
| `data/iptv_cache.db` | 运行期状态库（测速缓存 / 候选池 / 稳定源 / 冻结表），**不入库** |

> `data/*.db` 不提交进仓库，避免仓库膨胀；Actions 用 `actions/cache` 在每轮之间恢复它，学习状态不会丢。本地运行会自动重建。

---

## ⚙️ 配置说明

全部配置在 `config/config.yaml`，Actions 里用环境变量覆盖。

### 性能相关

| 配置项 | 默认值 | 说明 |
|---|---|---|
| `max_workers` | `40` | 并发探测数；10,000+ 地址时建议 ≥40 |
| `timeout` | `6` | 单地址 HEAD 超时（秒） |
| `http_timeout` | `6` | 下载测速超时（秒） |
| `fetch_timeout` | `20` | 单个订阅源拉取超时（秒） |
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

## 🔒 固定源

在 `src/fixed_sources.py` 里预设，默认优先使用：

```python
CCTV_FIXED_SOURCES = {
    "CCTV-1": ["http://example.com/cctv1.m3u8"],
    "CCTV-5+": ["http://example.com/cctv5plus.m3u8"],
}
```

- `set_fixed_source(name, url, auto_optimize=True)` — 允许系统挑更快的备源替换。
- `auto_optimize=False` — 锁定该源，任何候选都不许顶替。

### 两类固定源，别混用

| 类型 | 变量 | 怎么进的输出 | 适用场景 |
| --- | --- | --- | --- |
| 候选固定源 | `CCTV_FIXED_SOURCES` | 每个地址都进测速队列，**本轮实测通过**才用 | 公网源，谁都能测 |
| 国内直连源 | `CCTV_TRUSTED_SOURCES` | 不测速、直接锁定写入 | 只有国内网络能连的地址 |

为什么要有第二类：GitHub Actions 的 runner 跑在海外机房，**它测通的源你家里不一定能播，它测不通的源你家里反而很顺**。央视这种受地域策略影响的频道尤其明显。`CCTV_TRUSTED_SOURCES` 里的地址是在国内家宽上逐条实拉分片验证过的，所以直接锁定、不交给云端判死活。

```python
# 序号即频道：0001~0015 对应 CCTV-1~15
_TSFILE = "http://{host}/tsfile/live/{idx:04d}_1.m3u8?key=txiptv&playlive=1&authid=0"
```

换台或失效时把新地址填进这张表即可，测速与流畅度闸门会把关。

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
gate_top_per_channel: 2   # 每个台最多真播几个候选，省时间
gate_read_bytes: 1572864  # 单段读这么多就够算吞吐
```

日志会给出通过率、吞吐中位数与最低值，方便判断是否要调阈值。

---

## 🧭 让云端检测等价于你家网络

GitHub 的 runner 在海外机房，它测通 ≠ 你家能播，它测死 ≠ 你家不能播，央视这类受地域策略影响的频道差别最大。

**解法：给 runner 一个国内出口代理。** 在仓库 `Settings → Secrets and variables → Actions` 新建 Secret `IPTV_PROXY`：

```text
http://用户名:密码@国内代理地址:端口
```

设置后，采集、测速、流畅度闸门全部走这个出口，测出来的首字节与吞吐就接近你家的真实观感，输出可以直接信。本地 Docker 部署同理：

```bash
docker run --rm -e IPTV_PROXY=http://user:pass@host:port ...
```

没设代理时，`CCTV_TRUSTED_SOURCES` 里那批国内直连源会直接锁定进输出（日志标注「未经云端验证」），因为它们从海外机房测不到。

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

---

## 🐳 Docker 部署

```bash
docker pull zzgpy/itv:latest

docker run --rm \
  -v $(pwd)/data:/app/data \
  -v $(pwd)/output:/app/output \
  -e AUTONOMOUS_MODE=true \
  -e FFMPEG_ENABLE=true \
  -e MAX_WORKERS=40 \
  -e TIMEOUT=6 \
  zzgpy/itv:latest
```

| 挂载 / 变量 | 作用 |
|---|---|
| `-v $(pwd)/data:/app/data` | 持久化数据库与候选池，避免每次重新学习 |
| `-v $(pwd)/output:/app/output` | 取出生成的 `tv.m3u` / `tv.txt` |
| `-v $(pwd)/config:/app/config` | （可选）挂自定义 `config.yaml`、`demo.txt`、`alias.txt`、`blacklist.txt`、`subscribe.txt` |
| `-e` | 覆盖任意配置项 |

### 定时运行

宿主机 crontab：

```text
0 2 * * * docker run --rm -v /path/to/data:/app/data -v /path/to/output:/app/output zzgpy/itv:latest
```

### docker-compose

```yaml
version: '3'
services:
  iptv-collector:
    image: zzgpy/itv:latest
    container_name: iptv-collector
    restart: "no"
    volumes:
      - ./data:/app/data
      - ./output:/app/output
      - ./config:/app/config   # 可选
    environment:
      - AUTONOMOUS_MODE=true
      - FFMPEG_ENABLE=true
      - MAX_WORKERS=40
      - TIMEOUT=6
```

```bash
docker compose up
```

容器跑完即退出；要定时跑就用外部 cron 调 `docker compose run --rm iptv-collector`。

---

## 🌱 环境变量

| 变量 | 默认值 | 说明 |
|---|---|---|
| `AUTONOMOUS_MODE` | `true` | 启用自治模式（推荐） |
| `FFMPEG_ENABLE` | `true` | 启用 ffmpeg 深度验证 |
| `FFMPEG_MODE` | `deep` | `deep` / `quick` / `off` |
| `MAX_WORKERS` | `40` | 并发探测数 |
| `TIMEOUT` | `6` | HTTP 请求超时（秒） |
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
│  ├─ speed_tester.py      # 测速与过滤（同址去重、死主机跳过、进度条）
│  ├─ ffmpeg_validator.py  # ffmpeg 深度验证
│  ├─ generator.py         # 输出 tv.m3u / tv.txt
│  ├─ merger.py            # 合并固定源与同名多源
│  ├─ candidate/           # 候选池模型与观察器
│  ├─ stable/              # 稳定源管理
│  ├─ source_pool/         # 新源发现
│  └─ database.py          # SQLite 状态库
├─ output/                 # tv.m3u、tv.txt
└─ data/                   # 运行期状态（不入库）
```

---

## ⚠️ 免责声明

- 本项目仅用于个人学习与测试，不得用于任何商业用途。
- 所有节目源均来自互联网公开链接，项目本身不存储、不篡改任何媒体内容。
- 严禁将本项目及生成的播放列表用于商业传播、二次分发。
- 因违规使用产生的任何法律责任，均由使用者自行承担。

## 📄 许可证

[MIT License](LICENSE)
