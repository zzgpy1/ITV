# 📺 IPTV 智能整理平台

> 自动抓源、测速、验证、分类，自己管自己
> 跑在 GitHub Actions 上，不用买服务器，也不用天天盯着

![Python](https://img.shields.io/badge/Python-3.10+-3776AB?logo=python&logoColor=white)
![Actions](https://img.shields.io/badge/GitHub%20Actions-每%206%20小时-2088FF?logo=githubactions&logoColor=white)
![Output](https://img.shields.io/badge/输出-tv.m3u%20%2F%20tv.txt-2ea44f)
![License](https://img.shields.io/badge/License-MIT-yellow)

---

## 📌 这是什么

网上的 IPTV 播放列表一抓一大把，真点开能播的没几个，过两天还挂一批。这项目就干一件事：把抓来的源挨个试一遍，能播的留下，按你排的顺序写成播放列表。

每轮大概这么走：

```
拉取订阅源  →  解析去重  →  Range 直测  →  ffmpeg 深检  →  流畅度闸门  →  同名频道取最优  →  分类排序  →  输出 tv.m3u / tv.txt
```

现在一轮的真实情况：约 1400 条地址进测速队列（正在冷却的不重复测），GitHub Actions 上 7 分钟左右跑完，稳定出 **472 个台 / 783 条源**，央视 13/18、卫视 17/32。

---

## ✨ 功能特点

| 能力 | 说明 |
|---|---|
| 🧲 多源聚合 | 一次拉 13 个公开源，M3U、TXT 都认，按「台名 + 地址」去重。哪个源拉不动就换条路再试，不会整份丢掉 |
| ⚡ 双层验证 | 直接 Range 拉一块数据，状态、类型、内容一次拿到；再看头里是不是真的流（`#EXTM3U` / `ftyp` / `ts` / `flv`），最后交给 ffmpeg 看编码 |
| 🧠 自治候选池 | 新源先搁在候选池里，成功 2 次以上、成功率过半、延迟 3 秒内，才允许顶掉现役源 |
| 🎬 流畅度闸门 | 真播两段，记首字节和速度。转圈的、卡的，进不来 |
| 🗂 智能分类 | 央视、卫视、地方、港澳台自动归堆，最后顺序听 `config/demo.txt` |
| 🔍 标明来路 | 每条源都标着：这轮真测过、用的是缓存、还是上轮留下的。说不清哪儿来的，进不了主清单 |
| 🚫 黑名单与冻结 | 失败 2 次先搁一边，按 3h→12h→24h→72h→168h 越搁越久；连着失败 8 次就划掉，以后不再试 |
| 📉 越跑越快 | 同址只测一次、整台主机连不上的直接跳过、结果进缓存，一轮 7 分钟 |
| 🎯 输出分层 | 主清单、待验证、纯 IPv4、IPv6（首页不摆）、分省包，各取所需 |

---

## 🖥 桌面客户端

不想每次开网页看榜、也不想把地址往播放器里一个个贴，仓库里带了份 Windows 桌面工具，源码在 [`desktop/`](desktop/README.md)。

- 搜台、当场测速、双击就播；播放走本地代理，自动带 UA / Referer，m3u8 里的分片地址也会转回本地
- 本地也能自己拉 19 个公开源测一轮，导出 `tv_local.m3u / .txt`
- 点「云端更新」触发的是本仓库上面那个采集工作流，跑完自动把新清单拉回本地
- 闸门和并发跟云端一套，同一个台实际能不能播，两边结论不会打架

下载：去 [Releases](https://github.com/zzgpy1/ITV/releases) 拿 `ITV-Desktop.exe`，单文件双击，不用装 Python。

> 测速类的活只在本地跑才准。Actions 的机器在海外机房，它测出来的首字节和速度跟你家宽到同一路源完全两码事，拿那个筛「可用源」对你是假的。所以桌面工具里的「检测此台」「本地全量检测」都留在本机，不往云端丢。

改完 `desktop/` 下的代码直接提，`打包桌面客户端` 那个工作流会自动重打包，覆盖同一个 Release。

---

## 🚀 快速开始

1. 先 **Fork** 到自己账号。
2. 进 **Actions** 页，点 `I understand my workflows, go ahead and enable them`。
3. 想马上看到东西，手动跑一次：**Actions → IPTV 源智能更新与整理 → Run workflow**。
4. 跑完拿地址（`你的用户名` 换成自己的）：

```text
M3U  https://你的用户名.github.io/ITV/output/tv.m3u
TXT  https://你的用户名.github.io/ITV/output/tv.txt
```

> 它每 6 小时自己跑一轮（`0 */6 * * *`），跑完把结果 commit 回仓库，Pages 那边跟着就更新了。
>
> 两个 run 不会打架：`concurrency: iptv-update` 配 `cancel-in-progress: true`，同一时间只留一个，不会两边一起 push。

---

## 📂 输出说明

| 文件 | 内容 |
|---|---|
| `output/tv.m3u` | 主清单。按 `demo.txt` 分组，只放这轮测过、缓存里还有效、或者上轮上过线的源 |
| `output/tv.txt` | 同上，txt 格式，一行一条「频道名,URL」 |
| `output/tv_maybe.m3u` / `.txt` | 待验证。这轮没测到、上轮也没记录的台，单放一份，不往主清单里掺 |
| `output/tv_ipv4.m3u` / `.txt` | 只留 IPv4 的版本，老盒子和一些播放器只吃这个 |
| `output/tv_ipv6_unverified.m3u` / `.txt` | 只留 IPv6。这些地址都是移动专网（`2409:8087`），不是移动宽带基本放不了，首页就不摆了 |
| `output/by-region/*.m3u` | 分省包，按「省份-运营商」拆，下面单独说 |
| `output/by-region/index.html` | 选包页，打开自己认省和宽带，推荐的那条高亮 |
| `output/index.html` | 站点首页。这轮统计、复制、预览、下载都在上面 |
| `output/report.json` / `report.html` | 体检报告。每个环节的真实数字、缺了哪些台、失败都死在哪 |
| `data/iptv_cache.db` | 运行状态库：测速缓存、候选池、稳定源、失败次数、冻结表，不进仓库 |

> db 不提交，仓库不会越滚越大。Actions 用 `actions/cache` 在轮次之间接上，学到的东西不会丢。

### 主清单和待验证的区别

一份 `tv.m3u` 里塞三种东西最容易坑人：刚拉过流的、几小时前只回了个 200 的、上轮留下来的。看着都一样，点开才知道打不开。现在按「这轮到底测没测过」分开放：

| 标记 | 什么意思 | 放哪 |
|---|---|---|
| `live` | 本轮真拉到数据流 | 主清单 |
| `fresh` | 8 小时内测过的结论，从缓存来 | 主清单 |
| `recent` | 上轮上过线，累计失败还没到 2 次 | 主清单，首页标「上轮验证」 |
| `carried` | 上轮或历史种子留下的，这轮没测 | 待验证 |
| `probe_only` | 能连上，但真播没过 | 待验证 |

`recent` 这档是给海外检测打的补丁。runner 在海外，国内省级源经常这轮连不上、下轮又好了，你在电信宽带上明明能播。要是只认这轮的结果，抖一下整台就没了。所以现在的规矩是：上轮发出去过的地址，只要还没连着失败到被搁一边，就先留着，首页标个「上轮验证」，下轮再测。

待验证不是把这台废了，就是这轮没测到。`tv_maybe.m3u` 里有不少国内能播、海外够不着的省台，你自己放得动就算数。

---

## 🗺️ 分省订阅：把运营商内网源捡回来

公开源里有不少是这种：

```text
江苏卫视,http://42.237.223.183:8899/rtp/225.1.4.83:1112$河南联通11
```

尾巴上的 `$河南联通11` 是省 + 运营商 + 城域网编号，前面那个 `:8899/rtp/...` 是河南联通的 HTTP 转组播网关，只有河南联通网里的人打得开。runner 在海外，这类地址一个都拉不动。硬塞进主列表，就是列表很全、点开全黑。

所以它们单独装桶：

| 文件 | 说明 |
|---|---|
| `output/by-region/河南-联通.m3u` | 河南联通的订这条 |
| `output/by-region/四川-电信.m3u` | 四川电信的订这条 |
| `output/by-region/index.html` | 选包页，自动认省和宽带，把该订的标出来 |

怎么选很简单：你在哪个省、用哪家宽带，就订哪一条。同省不同地市、不同城域网也可能不通，所以每个台留 3 条不同网关的备选。

运营商是这么归的：`$` 后面那串里出现 `歌华`、`有线`、`华数`、`天威` 算广电，`铁通` 算移动，`长城` 单列，剩下的分到电信 / 联通 / 移动。

```yaml
regional_enable: true       # 关掉就不生成 by-region
regional_min_channels: 3    # 一个包凑不够这么多个台就不生成，免得全是空壳
regional_max_per_channel: 3 # 同一个台留几条不同网关的备选
```

> 主 `tv.m3u` 和 `by-region/*.m3u` 是两码事。前者图到处都能播，后者图本省播得全，别混着订。

---

## ⚙️ 配置说明

都写在 `config/config.yaml`，Actions 里用环境变量也能盖。

### 性能相关

| 配置项 | 默认值 | 说明 |
|---|---|---|
| `max_workers` | `40` | 同时探多少个。x86 runner 给 24 就够，4 核 ARM 给 12，纯等网络，堆再高没用 |
| `timeout` | `8` | 单个地址探活等几秒。只影响探活，不影响拉源 |
| `http_timeout` | `10` | 下载测速等几秒 |
| `fetch_timeout` | `20` | 拉一整份 txt/m3u 等几秒，跟探活分开算 |
| `host_dead_threshold` | `30` | 同一台主机连着失败这么多次，这轮就不碰它剩下的地址了。403 不算，那是 CDN 在挑人，算进去会误杀一片 |
| `candidate_test_limit` | `1500` | 每轮最多试多少候选源，按最久没检查的轮着来 |

### 验证与冷却

| 配置项 | 默认值 | 说明 |
|---|---|---|
| `ffmpeg_enable` | `true` | 要不要用 ffmpeg 深检 |
| `ffmpeg_mode` | `deep` | `deep` / `quick` / `off` |
| `ffprobe_cache_hours` | `48` | 编码结论缓存两天。再旧的只当参考，不算这轮验证过 |
| `ffprobe_negative_cache_minutes` | `60` | 失败的结论只记一小时，一次抽风不该锁死一个台 |
| `slow_speed_threshold` | `3000` | 超过这个延迟（毫秒）就不算优质源 |
| `fail_cooldown_ladder_hours` | `[3,12,24,72,168]` | 从哪儿开始冻、冻多久，连着失败 2 次起按这个走 |
| `frozen_skip_min_streak` | `2` | 失败两次才进冷却。就一次当抖动，下轮照测 |
| `revive_quota_per_round` | `3000` | 每轮最多放回 3000 条到期的，多的推到下轮，别一次把队列撑爆 |
| `freeze_defer_hours` | `3` | 排队等复活的往后推多久 |
| `dead_source_threshold` | `8` | 连着失败 8 次就划掉 |
| `dead_source_retest_days` | `0` | 0 就是划掉以后永久不再试；填天数就隔几天回来看一眼 |
| `fail_count_interval_minutes` | `30` | 30 分钟内反复失败只算一次，别连跑几轮就冻了 |

> **冻多了怎么救**：探活超时调太短，或者请求全被代理兜走，会让一批能播的源被写进 `frozen_sources`，越跑越少。先看看有多少，再清：
>
> ```bash
> sqlite3 data/iptv_cache.db "select count(*) from frozen_sources;"
> sqlite3 data/iptv_cache.db "delete from frozen_sources;"
> sqlite3 data/iptv_cache.db "delete from url_failures;"   # 失败次数单独存这张，不清会按老账又冻回去
> ```
>
> 清完下轮重测，能播的自己回来。

### 候选池与清理

| 配置项 | 默认值 | 说明 |
|---|---|---|
| `candidate_min_success` | `2` | 候选源至少成功几次 |
| `candidate_min_success_rate` | `0.5` | 成功率下限 |
| `candidate_max_latency` | `3000` | 平均延迟上限（毫秒） |
| `speed_history_days` | `7` | 测速历史留几天 |
| `candidate_stale_days` | `30` | 一直不上位的候选源，多少天回收 |
| `max_sources_per_channel` | `5` | 一个台最多写几条备源 |

完整项见 [`config/config.yaml`](config/config.yaml)。

---

## 🧠 为什么一轮只要 7 分钟

- **同一个地址只测一次**。一个 URL 常被十几个台名重复收录，测一次，结果分给所有台名。
- **整台主机连不上的，直接跳过去**。某台主机连着 30 次连不上，这轮就不再碰它剩下的地址（403 不算，那是 CDN 在挑人，一并跳会误伤一片）。
- **缓存分三档**。8 小时内测过的直接当「这轮验证过」复用；8 到 72 小时的只能当线索，必须真拉一次；ffprobe 的编码结论缓存 48 小时。
- **搁一边的不回头**。连不上的地址搁进冷却名单就不再重测，一轮只剩一千多条，不再是 1.3 万。
- **SQLite 开了 WAL**。`journal_mode=WAL` + `synchronous=NORMAL`，不用每条都落盘。
- **日志每 20 秒一行**。不把 Actions 的日志刷成几千行。

---

## 🧩 自治模式怎么转

1. **采集**：把订阅源全拉下来，解析、去重。
2. **测速验证**：Range 直测加 ffmpeg 深检，无效的、广告、命中黑名单的剔掉。
3. **候选池观察**：新源先放池子里看，成功 2 次以上、成功率过半、延迟 3 秒内，才算稳定。
4. **提升**：只有比现役源快 10% 以上才换，免得同级源来回横跳。

---

## 🎯 同名频道留哪个

没有固定源，也不往里硬塞。同名频道只在这轮测速、ffmpeg、闸门全过的里面挑：

1. 先看编码，h264 优先，兼容性最好；
2. 再看速度，慢的播起来必卡；
3. 速度差不多，就比首字节和延迟；
4. 一个台最多写 5 条备源，这条不行播放器能自己换下一条。

`src/fixed_sources.py` 里还剩一张 `EXTRA_SOURCES`，是一批国内直连央视。它们没什么特权，一样测、一样过闸门，过不了照样丢。

---

## 🎬 流畅度闸门：能拉到不等于能看

点开转圈、播十秒卡一下，都算测速通过但没法看。所以测速和 ffmpeg 之后还有一道：真播一遍。

- 顺着 m3u8 往下最多钻两层，从直播沿连着拉 2 个分片；
- 记两个数：首字节（点开等多久）、吞吐（播起来卡不卡）；
- 首字节超 6 秒，或者速度不到 110 KB/s，不进输出。

```yaml
gate_enable: true
gate_segments: 2          # 连着拉几个分片（2 段够判断，低码率台也能过）
gate_min_kbps: 110        # 吞吐下限（KB/s，约 0.86Mbps，720p 低码率够用）
gate_max_ttfb_ms: 6000    # 首字节上限，超过就是点开要转圈
gate_top_per_channel: 4   # 每个台先真播几个候选，省时间
gate_priority_top: 8      # 央视/卫视先播 8 个再判生死
gate_priority_extra: 12   # 前几个全挂，再往后补测几个
gate_priority_fallback: false  # 重点台全挂时要不要强留一条（false = 宁可缺台，不留黑屏）
gate_read_bytes: 1048576  # 单段读 1MB 就够算吞吐
```

重点台多给机会：一个台常有好几条候选，排前面两条正好是坏的太常见。央视、卫视先播 8 个，全播不动再往后补 12 个，救回一个就停。标准不降，但也不让好源因为排在后面白白没了。

日志里会打通过率、吞吐中位数和最低值，还有一条覆盖检查：

```text
📋 覆盖检查: 央视 13/18（缺 CCTV-5, CCTV-7, CCTV-10, CCTV-11, CCTV-15）
📋 覆盖检查: 卫视 17/32（缺 江苏卫视, 山东卫视…）
```

这里缺的台，是这批源里真没有能过闸门的地址（CCTV-5/6/8 是加密付费频道，公开源里基本没有能用的），不是分类的时候被吃掉的。

---

## 🧭 怎么让它测得像你家网络

runner 在海外机房。它测着能连的，你家不一定放得出来；它说连不上的，你家可能好好的。央视这种看地域的台差得最多。

办法是给它一个国内出口。仓库 `Settings → Secrets and variables → Actions` 里建个 Secret，名字 `IPTV_PROXY`，值填：

```text
http://用户名:密码@国内代理地址:端口
```

配好之后，拉源、测速、闸门都走这个出口，测出来的首字节和速度就比较接近你家的实际观感。

还有个反向开关 `PROBE_DIRECT=true`：代理只拿来拉 GitHub 上的源，探活走 runner 自己。代理限速、把速度压得很低的时候用这个。

不配代理的话，国内直连那批地址基本过不了闸门（海外够不着，或者速度不够），央视会明显少几台，这是正常的。

IPv6 那批为什么不在首页：`tv_ipv6_unverified.*` 里全是 `2409:8087` 开头的移动专网，只有移动宽带能用。摆首页只会让人觉得站点坏了，所以文件留着，首页不放。

## 📋 频道顺序自己排

改 `config/demo.txt`，格式跟常见直播源一样：

```text
央视频道,#genre#
CCTV-1 综合
CCTV-2 财经

卫视频道,#genre#
湖南卫视
浙江卫视
```

精确匹配、包含匹配、拼音匹配都认，认不出省份的会按台名里的地名归堆（`demo_match_mode` 管匹配方式）。

`demo.txt` 只管顺序，不管生死。没写进去的台不会丢，按名字里的地名塞进 `☘️XX频道`（没这个省就现建一个）。`Zhejiang TV`、`hunan weishi` 这种拼音英文也能认回省份，实在认不出就进 `🧩其他频道`。只有明摆着不是电视的东西（春晚录像、景区慢直播、测试台）才会被筛掉。

---

## 🌱 环境变量

| 变量 | 默认值 | 说明 |
|---|---|---|
| `AUTONOMOUS_MODE` | `true` | 开自治模式，建议开着 |
| `FFMPEG_ENABLE` | `true` | 要不要 ffmpeg 深检 |
| `FFMPEG_MODE` | `deep` | `deep` / `quick` / `off` |
| `MAX_WORKERS` | `40` | 同时探多少个（x86 CI 给 24、4 核 ARM 给 12） |
| `TIMEOUT` | `8` | 单个地址探活等几秒，不影响拉源 |
| `IPTV_PROXY` | 空 | 出口代理，让云端贴近你家网络 |
| `PROBE_DIRECT` | `false` | `true` = 探活、测速、闸门都直连，代理只用来拉源 |
| `ENABLE_GITHUB_PROXY` | `true` | 拉 GitHub 源要不要走加速镜像。镜像大多失效了，建议关 |
| `GITHUB_PROXY_TIMEOUT` | `15` | 单个镜像试多久（秒） |
| `ENABLE_DEMO_FILTER` | `true` | 按 `demo.txt` 筛频道 |
| `ENABLE_ALIAS` | `true` | 开别名匹配 |
| `ENABLE_BLACKLIST` | `true` | 开黑名单过滤 |
| `DATABASE_ENABLE` | `true` | 开本地数据库缓存 |

---

## 🗂 项目结构

```text
ITV/
├─ config/
│  ├─ config.yaml          # 全部配置
│  ├─ demo.txt             # 频道分组与顺序
│  ├─ alias.txt            # 频道别名
│  ├─ blacklist.txt        # 黑名单关键词
│  └─ subscribe.txt        # 订阅源列表
├─ src/
│  ├─ run.py               # 入口：采集 → 测速 → 验证 → 合并 → 生成
│  ├─ orchestrator.py      # 自治模式编排（发现 / 候选测速 / 观察 / 提升）
│  ├─ fetcher.py           # 订阅源拉取（单源独立超时、失败换出口重试）
│  ├─ proxy_utils.py       # 拉源代理与双跳回退（代理 ⇄ 直连）
│  ├─ http_client.py       # 全局 aiohttp 会话，PROBE_DIRECT 在这里生效
│  ├─ speed_tester.py      # 测速、冷却跳过、流畅度闸门
│  ├─ ffmpeg_validator.py  # ffmpeg 深度验证
│  ├─ provenance.py        # 给每台标来路（live / fresh / recent / carried）
│  ├─ carryover.py         # 沿用上一轮与历史种子
│  ├─ generator.py         # 输出 tv.m3u / tv.txt / tv_maybe
│  ├─ regional.py          # 分省拆包
│  ├─ site.py              # 站点首页与体检页
│  ├─ merger.py            # 同名多源合并，按速度、延迟取最优
│  ├─ report.py            # 每轮计数器与 report.json
│  ├─ candidate/           # 候选池模型与观察器
│  ├─ stable/              # 稳定源管理
│  ├─ source_pool/         # 新源发现
│  └─ database.py          # SQLite 状态库、失败计数与冻结
├─ desktop/                # Windows 桌面客户端（PySide6 源码、打包配置、构建工作流）
├─ output/                 # tv.m3u、tv.txt、tv_maybe、index.html、by-region/
├─ index.html              # Pages 首页（由 src/site.py 生成）
└─ data/                   # 运行期状态（不入库）
```

---

## ⚠️ 免责声明

- 自己学习、测试用，别拿去商用。
- 节目源都是网上公开链接，项目不存、也不改任何内容。
- 别把这份播放列表拿去做商业传播或者二次分发。
- 用出问题自己担。

## 📄 许可证

[MIT License](LICENSE)
