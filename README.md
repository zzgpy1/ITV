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
拉取订阅源  →  解析去重  →  Range GET 探活  →  ffmpeg 深检  →  流畅度闸门  →  同名频道取最优  →  分类排序  →  输出 tv.m3u / tv.txt
```

**当前实际规模**（每轮全量）：解析约 **1.39 万**条地址 → 实测约 **1.34 万**条 → 留下 600 个频道 / 1025 条可用源。
GitHub Actions（`ubuntu-latest` x86，`MAX_WORKERS=24`）**一轮约 25~30 分钟**（最近一次 run 26 分 50 秒）。经缓存复用的轮次会快一些，但不会有「3 分钟跑完」这种量级。

---

## 📊 最近一轮实测结果

> 数据取自 `output/result.txt`（2026-12-20 12:41，产物随仓库一起提交）

| 指标 | 数值 |
|---|---|
| 频道数 | **600** |
| 可用源 | **1025** 条 |
| 央视覆盖 | **18 / 18** 满编 |
| 卫视覆盖 | **28 / 34** |
| 分省包 | **28** 个（运营商内网专属频道合计 1985 台） |
| IPv4 列表 | 600 台 / 1011 条（云端实测） |
| IPv6 列表 | 87 台 / 87 条（⚠️ 云端无 v6 出路，**未实测**，客户端自试播） |

分类明细（前几名）：浙江 117、港澳台 72、卫视 51、吉林 51、江苏 39、央视 34、河北 24、其他 24。

缺的卫视说明这批源里没有能过闸门的地址，不是被分类环节吃掉的；`CCTV-3/5/6/8` 属加密付费频道，公开源基本没有可用地址。

---

## ✨ 功能特点

| 能力 | 说明 |
|---|---|
| 🧲 多源聚合 | 同时拉取 `config/subscribe.txt` 里的 13 个公开订阅源，自动解析 M3U / TXT，按「台名 + 地址」去重；单源失败会自动换另一条出口重试，不整源丢弃 |
| ⚡ 双层验证 | **Range GET 直测**拿状态、类型与数据（不再用 HEAD 当门槛，HEAD 会把成批能播的源误杀）；再交给 ffmpeg 深检编码 |
| 🧠 自治候选池 | 新源先进候选池，多次验证达标（成功 ≥2 次、成功率 ≥50%、平均延迟 ≤3000ms）才允许顶替现有源 |
| 🎬 流畅度闸门 | 真拉连续分片，量首字节与吞吐，转圈或卡的源直接不给进 |
| 🗂 智能分类 | 央视 / 卫视 / 地方（省份）/ 港澳台自动归类，最终顺序由 `config/demo.txt` 决定（33 组、3541 行） |
| 🚫 黑名单与冻结 | 连续失败的地址进入冻结表按 1h→6h 退避；长期失效的 8 次后转为「长期失效」，7 天后仍会复测，不永久拉黑 |
| 📉 越跑越快 | 同址去重 + 死主机跳过 + 测速缓存（72h）+ SQLite WAL |
| 🎯 多格式输出 | 主列表、IPv4/IPv6 分列、分省包、结果摘要、未匹配清单、首页站点 |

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
> 工作流带 `concurrency: iptv-update`（`cancel-in-progress: false`），同一时间只允许一个 run。

### 方式二：本地跑一轮（调试用，非部署方案）

采集只在 Actions 里跑。想在本地看日志、改代码验证时临时跑一轮即可，不构成第二个采集服务：

```bash
git clone https://github.com/你的用户名/ITV.git
cd ITV
pip install -r requirements.txt      # 运行依赖
pip install -r requirements-dev.txt  # 需要打包 exe / GUI 时再装

sudo apt-get install -y ffmpeg       # 可选，用于 ffmpeg 深度验证
python -m src.run
```

产物会写到 `output/`。

> 以前的 Docker / docker-compose 自建方案已整体移除（镜像、`docker/` 目录、构建工作流都不再维护）。原因很直接：家宽出口与本机探活口径不一致，本地那一轮既慢又容易把云端能过的源判死，维护成本高于收益。

---

## 📂 输出说明

| 文件 | 内容 |
|---|---|
| `output/tv.m3u` | 标准 M3U 播放列表，按 `demo.txt` 顺序分组，只含云端实测能流畅播的源 |
| `output/tv.txt` | TXT 格式，每行 `频道名,URL` |
| `output/tv_ipv4.m3u` / `.txt` | 按地址协议拆出的 **IPv4 专版**（与主列表内容一致） |
| `output/tv_ipv6.m3u` / `.txt` | **IPv6 专版**。云端 runner 没有 v6 出路，`v6` 结果为空时会从本轮采集到的原始候选里兜底抽取，`ip_stats.json` 里 `ipv6_verified: false` 即表示**未经云端实测** |
| `output/ip_stats.json` | 本轮 IPv4/IPv6 台数与条目数、v6 是否实测 |
| `output/by-region/*.m3u` | **分省订阅**：按「省份-运营商」拆开的运营商内网源，见下节 |
| `output/by-region/index.md` | 分省订阅清单（频道数、央视/卫视条数、下载链接） |
| `output/by-region/index.html` | **分省选择页**：自动识别所在省份并高亮推荐包 |
| `output/index.html` | **站点首页**：本轮统计、各文件复制/预览/下载入口（模板见 `src/site.py`） |
| `output/result.txt` | 本轮文字摘要：频道数、可用源、央视/卫视覆盖、分类明细 |
| `output/unmatch.txt` | 落在「🧩其他频道」的未归类清单，便于反推漏匹配的台名 |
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

所以它们被单独分桶输出（当前 28 个包，合计 1985 台本地专属频道）：

| 文件 | 说明 |
|---|---|
| `output/by-region/山西-联通.m3u` | 山西联通用户订这条 |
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

全部配置在 `config/config.yaml`，Actions 里用环境变量覆盖（下表「默认值」栏已对齐当前 commit 的实际取值）。

### 性能相关

| 配置项 | 默认值 | 说明 |
|---|---|---|
| `max_workers` | `40`（Actions 覆盖为 `24`） | 并发探测数，纯网络 IO；4 核 ARM 建议 12 |
| `timeout` | `8`（Actions 覆盖为 `6`） | 单地址探活超时（秒），只影响探活 |
| `http_timeout` | `10` | 下载测速超时（秒） |
| `probe_timeout` | `14` | ffprobe 探测超时（秒），慢源/低码率台多给点时间 |
| `fetch_timeout` | `20` | 单个订阅源拉取超时（秒），拉整份 txt/m3u 专用 |
| `min_segment_kbps` | `90` | 单分片吞吐初筛下限（KB/s，约 0.7Mbps） |
| `host_dead_threshold` | `30` | 同一主机连续多少次「网络层」失败后本轮跳过该主机（原来 6 太激进，一台 CDN 抖动会带走该主机上所有央视/卫视） |
| `candidate_test_limit` | `1500` | 每轮最多测多少个候选源（按最久未检查轮转） |

### 验证与冻结

| 配置项 | 默认值 | 说明 |
|---|---|---|
| `ffmpeg_enable` / `ffmpeg_mode` | `true` / `deep` | ffmpeg 深度验证开关与模式 |
| `ffprobe_cache_hours` | `168` | ffprobe 成功结果缓存 7 天 |
| `ffprobe_negative_cache_minutes` | `60` | 失败结果只缓存 1 小时，一次抖动不该锁死一个台 7 天 |
| `slow_speed_threshold` | `3000` | 慢速阈值（毫秒），超过不算优质源 |
| `max_retry_before_blacklist` | `3` | 连续失败几次进入冻结 |
| `freeze_retest_hours` | `1` | 首次冻结后的重测间隔 |
| `freeze_retest_max_hours` | `6` | 退避重测上限 |
| `dead_source_threshold` | `8` | 连续失败几次转「长期失效」 |
| `dead_source_retest_days` | `7` | 长期失效地址多少天后重新排队复测 |
| `fail_count_interval_minutes` | `30` | 同一地址 30 分钟内重复失败不叠加计数 |

### 流畅度闸门

| 配置项 | 默认值 | 说明 |
|---|---|---|
| `gate_enable` | `true` | 是否启用真播闸门 |
| `gate_segments` | `2` | 连着拉几个分片 |
| `gate_min_kbps` | `110` | 吞吐下限（KB/s，约 0.86Mbps） |
| `gate_max_ttfb_ms` | `6000` | 首字节上限，超过就是点开转圈 |
| `gate_top_per_channel` | `4` | 每个台最多真播几个候选 |
| `gate_priority_top` | `8` | 央视/卫视先播几个候选再判生死 |
| `gate_priority_extra` | `12` | 重点台前几个候选全挂时再往后补测几个 |
| `gate_priority_fallback` | `false` | 重点台全挂是否强留一条；`false` = 宁可缺台也不放黑屏台 |
| `gate_read_bytes` | `1048576` | 单段读多少字节就够算吞吐 |

### 候选池与清理

| 配置项 | 默认值 | 说明 |
|---|---|---|
| `candidate_min_success` | `2` | 候选源最少成功次数 |
| `candidate_min_success_rate` | `0.5` | 候选源最低成功率 |
| `candidate_max_latency` | `3000` | 候选源最大平均延迟（毫秒） |
| `cache_speed_hours` | `72` | 速度缓存有效期（跨轮复用已实测通过的地址） |
| `speed_history_days` | `7` | 测速历史保留天数 |
| `candidate_stale_days` | `30` | 长期未提升的候选源回收天数 |
| `max_sources_per_channel` | `5` | 每个频道最多写进 m3u 的备源数 |

完整项见 [`config/config.yaml`](config/config.yaml)。

---

## 🧠 它为什么能跑得动

早期版本一轮 40 分钟以上，现在稳定在 25~30 分钟，靠的是这几件事：

- **同址去重**：同一个 URL 常被不同台名重复收录，一个地址只探一次，结果分发给所有台名。
- **死主机跳过**：某台主机连续 30 次网络层失败（连接超时/拒绝），本轮直接放弃它剩下的地址（HTTP 403 之类不算，避免误杀 CDN）。
- **测速缓存**：72h 内已通过的地址跨轮复用；ffprobe 成功结果缓存 7 天、失败只缓存 1 小时。
- **SQLite WAL**：`journal_mode=WAL` + `synchronous=NORMAL`，避免上万条状态逐条 fsync。
- **单行进度条**：日志里每 20 秒一行进度，不再把 Actions 日志刷成几千行。

---

## 🧩 自治模式工作流程

1. **采集** — 拉取全部订阅源，解析去重。
2. **测速验证** — Range GET 探活 + ffmpeg 深检，剔掉无效、广告、黑名单地址。
3. **候选池观察** — 新源进入候选池，满足「成功 ≥2 次、成功率 ≥50%、延迟 ≤3000ms」才标记为稳定。
4. **提升** — 只有比现有源快 10% 以上才替换，避免同级源来回抖动。

---

## 🎯 选源规则：只留实测最好的那个

不设固定源，也不做任何强制注入。同名频道只在本轮**探活 + ffmpeg + 流畅度闸门**全部通过的候选里挑：

1. 编码优先 h264（兼容性最好）；
2. 吞吐高的优先（吞吐低必然卡）；
3. 吞吐接近时，首字节/延迟低的优先；
4. 每个频道最多保留 `max_sources_per_channel`（5）个备源一起写进 m3u，播放器可回退。

`src/fixed_sources.py` 里只剩一张 `EXTRA_SOURCES`：一批已知可用的国内直连央视地址，它们跟订阅源完全同规则测、同规则过闸门，过不了就丢，不保证出现在输出里。

---

## 🎬 流畅度闸门：测速通过不等于能播

只判断「能拉到」是不够的：点开转圈、播十秒卡一下，都是「探活通过但没法看」。所以在探活、ffmpeg 之后还有一道闸门，**真的播一遍**：

- 顺着 m3u8 最多下钻 2 层，取直播沿的连续 `gate_segments`（默认 2）个分片，逐段拉流；
- 量两个指标：**首字节时间**（点开要不要等）和**吞吐**（播起来会不会卡）；
- 首字节超过 `gate_max_ttfb_ms`（6s）或吞吐低于 `gate_min_kbps`（110KB/s）的，直接不进输出。

**重点频道兜底**：央视/卫视这类重点台先播 `gate_priority_top`（8）个候选，全播不动再按顺序往后补测 `gate_priority_extra`（12）个，救回一个就停——既不为劣质源降标准，也不让整台因为排序靠前的坏源消失。注意 `gate_priority_fallback` 默认 `false`：宁可缺台，也不放一条黑屏台。

日志会给出通过率、吞吐中位数、最低值，以及一条**覆盖检查**：

```text
📋 覆盖检查: 央视 18/18
📋 覆盖检查: 卫视 28/34（缺 江苏卫视, 山东卫视…）
🧪 探测失败原因: http_404=1203  html_page=612  empty=388  segment_fail=277 …
```

---

## 🧭 让云端检测等价于你家网络

GitHub 的 runner 在海外机房，它测通 ≠ 你家能播，它测死 ≠ 你家不能播，央视这类受地域策略影响的频道差别最大。

**解法：给 runner 一个国内出口代理。** 在仓库 `Settings → Secrets and variables → Actions` 新建 Secret `IPTV_PROXY`：

```text
http://用户名:密码@国内代理地址:端口
```

设置后，采集默认走这个出口；若还想要「代理拉源、探活直连」的口径，把仓库 Variable `PROBE_DIRECT` 设为 `true`（或本地配置 `probe_direct: true`），探活/测速/闸门会改走 runner 直连。

没设代理时，国内直连那批地址大概率过不了闸门（海外机房够不到或吞吐不够），央视条数会明显变少——这是诚实的结果，不是 bug。当前 Actions 里 `AUTO_DISCOVER=0`，每轮不跑「新源发现」阶段（该阶段较慢），需要时手动改环境变量开启。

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

支持精确匹配、包含匹配、拼音匹配与省份自动归类（`demo_match_mode`，当前 `contains`）。

**`demo.txt` 只决定顺序，不再决定生死**：未被 demo 收录的频道不会被丢弃，而是按频道名里的所在地自动落进 `☘️XX频道`（demo 没这个省就现场新建一个）；`Zhejiang TV`、`hunan weishi` 这类纯拼音/英文台名同样能识别回省份；实在认不出地名的归到 `🧩其他频道`（每轮清单落在 `output/unmatch.txt`）。只有明确的非电视内容（春晚录像、景区慢直播、测试台等）才会被过滤。

---

## 🌱 环境变量

| 变量 | 当前取值 | 说明 |
|---|---|---|
| `AUTONOMOUS_MODE` | `true` | 启用自治模式（推荐） |
| `FFMPEG_ENABLE` / `FFMPEG_MODE` | `true` / `deep` | ffmpeg 深度验证 |
| `MAX_WORKERS` | `24` | 并发探测数（配置默认 40，Actions 压到 24） |
| `TIMEOUT` | `6` | 单地址探活超时（秒），Actions 覆盖配置里的 8 |
| `IPTV_PROXY` | 空（Secret） | 出口代理；云端 runner 用它贴近家庭网络 |
| `PROBE_DIRECT` | `false` | `true` = 探活/测速/闸门走直连，代理只用于拉源 |
| `AUTO_DISCOVER` | `0` | 设为 `1` 才在每轮跑「新源发现」 |
| `OPEN_RTMP` | `false` | 是否处理 rtmp 类地址 |
| `ENABLE_DEMO_FILTER` / `ENABLE_ALIAS` / `ENABLE_BLACKLIST` | `true` | 排序、别名、黑名单开关 |
| `DATABASE_ENABLE` | `true` | 启用 SQLite 状态缓存 |
| `enable_github_proxy`（config） | `true` | 用加速镜像拉 `raw.githubusercontent.com`，当前挂了 3 个镜像（`ghproxy.net` / `gh-proxy.19860519.xyz` / `raw.kkgithub.com`） |
| `github_proxy_timeout`（config） | `15` | 单个加速镜像尝试超时（秒） |

---

## 🗂 项目结构

```text
ITV/
├─ config/
│  ├─ config.yaml          # 全部配置（136 行）
│  ├─ demo.txt             # 频道分组与顺序（33 组 / 3541 行）
│  ├─ alias.txt            # 频道别名
│  ├─ blacklist.txt        # 黑名单关键词
│  └─ subscribe.txt        # 订阅源列表（13 个源）
├─ src/
│  ├─ run.py               # 入口：采集 → 测速 → 验证 → 合并 → 生成
│  ├─ orchestrator.py      # 自治模式编排（发现 / 候选测速 / 观察 / 提升）
│  ├─ fetcher.py           # 订阅源拉取（单源独立超时、失败回退）
│  ├─ proxy_utils.py       # 拉源代理与双跳回退（代理 ⇄ 直连）
│  ├─ http_client.py       # 全局 aiohttp 会话（PROBE_DIRECT 在这里生效）
│  ├─ speed_tester.py      # 探活与测速（同址去重、死主机跳过、进度条）
│  ├─ ffmpeg_validator.py  # ffmpeg 深度验证
│  ├─ generator.py         # 输出 tv.m3u / tv.txt / tv_ipv4 / tv_ipv6
│  ├─ site.py              # 生成站点首页（也可单独跑：python -m src.site）
│  ├─ merger.py            # 同名多源合并，按吞吐/延迟取最优
│  ├─ candidate/           # 候选池模型与观察器
│  ├─ stable/              # 稳定源管理
│  ├─ source_pool/         # 新源发现
│  └─ database.py          # SQLite 状态库
├─ tools/check_playable.py # 本地抽检：拿产物里的地址实际播一遍
├─ output/                 # tv.m3u / tv.txt / tv_ipv4 / tv_ipv6 / by-region/ / result.txt …
├─ index.html              # Pages 首页（由 src/site.py 生成）
└─ data/                   # 运行期状态（不入库）
```

---

## ⚠️ 已知限制

诚实列出来，省得你踩坑时以为是配置问题：

1. **IPv6 列表未实测**：Azure runner 没有 v6 出路，`output/tv_ipv6.*` 是「从原始候选里兜底抽取」，`ip_stats.json` 里 `ipv6_verified: false`。要用 v6 请自己试播。
2. **黑名单只校验主地址**：过滤时取的是频道的第一条 URL，同一频道后续备选地址里的违禁域名不会被拦（`src/blacklist_filter.py`）。
3. **冻结表按原始 URL 精确匹配**：源地址常带 `auth_key`/`?q=时间戳`，每轮都变，因此同一个真实地址可能绕过冻结、每轮仍被重测，日志里「冻结跳过」长期为 0。
4. **「🧩其他频道」仍可能混入点播/合集**：如某某电影合集、电视剧合集这类，靠台名关键词拦不全，看 `output/unmatch.txt` 可自查。
5. **单一 host 集中**：部分地方台的可用地址高度集中在同一个 CDN 域名上，该 CDN 抖动时相关省份包会整片变少。

---

## 🧾 近期改动

| 日期 | 改动 |
|---|---|
| 2026-12-20 | **修掉 CI 产物冲突红叉**：提交步骤不再 `git pull --rebase`（那是拿两轮产物做三方合并，必冲突），改为 `git fetch --depth=1` + `git reset --soft origin/main` 后重新提交，带 3 次推送重试；`checkout` 显式 `ref: main`，排队不会检出一整个旧 commit |
| 2026-12-20 | 本轮实测：600 频道 / 1025 源 / 央视 18-18 / 卫视 28-34 / 分省 28 包；同步更新 README 全部数字与输出清单 |
| 2026-12-20 | 首页改版：固定两列栅格、卡片等高、按钮等宽贴底、顶部数字四等分；新增 `python -m src.site` 可单独重画页面 |
| 2026-12-20 | 拉源超时与探活超时解耦：整份 txt/m3u 用 `fetch_timeout`（20s），失败自动换另一条出口（代理 ⇄ 直连）重试，不再整源判死 |
| 2026-12-20 | 新增 `PROBE_DIRECT`：探活/测速/闸门走直连，代理只用于拉源 |
| 2026-12-20 | `update_iptv` 工作流加并发组，避免两个 run 同时 push `main` |
| 2026-12-20 | 移除本地 Docker 自建方案：`docker/` 目录、镜像构建工作流、README 部署章节全部删除，采集只保留 Actions 一条链路 |
| 2026-12-20 | 新增 `by-region/index.html` 分省选择页自动生成（本省包置顶高亮），修掉 `/by-region/index.html` 404 |
| 2026-12-20 | 主列表过滤「运营商内网专供」地址（`tsfile` / `key=` / 私有网段），并只保留实测可拉通的条目 |
| 2026-12-20 | 代码审查整改：关掉三处「未实测地址」入口（沿用兜底收窄到央视/卫视、删除缺口强补、兜底台默认不留）；速度缓存命中要复验；`PROBE_DIRECT` 真正落地；修 ffprobe 超时不 kill 的进程泄漏；候选池不再写空 name/url 行；分省完整包内容不变不重写 |
| 2026-12-20 | 探活改为 **Range GET 直测**：不再用 HEAD 做门槛，一次 GET 同时拿状态、类型与数据 |
| 2026-12-20 | 探活只判「活没活」：只读 64KB，质量交给后面的流畅度闸门；`content-type` 降为参考（大量地方台把 m3u8 标成 `text/html`），改成按内容判 `#EXTM3U` / TS·FLV·MP4 签名 |
| 2026-12-20 | m3u8 分片判定改为**多试几段**：从直播沿往回最多试 3 段，任意一段拉得够快就给过（以前只试最后一段，末段带过期 token 就整台判死） |
| 2026-12-20 | 日志新增 `🧪 探测失败原因`：按 HTTP 状态 / content-type / 空包 / HTML 页 / 分片失败分类计数 |

---

## ⚠️ 免责声明

- 本项目仅用于个人学习与测试，不得用于任何商业用途。
- 所有节目源均来自互联网公开链接，项目本身不存储、不篡改任何媒体内容。
- 严禁将本项目及生成的播放列表用于商业传播、二次分发。
- 因违规使用产生的任何法律责任，均由使用者自行承担。

## 📄 许可证

[MIT License](LICENSE)
