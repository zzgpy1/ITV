# IPTV 直播源自动整理

公开的 IPTV 源一大堆，能播的没几个。这个仓库只做一件事：每 6 小时把拉到的地址全测一遍，留下真的能播的，按我给的顺序排好，顺带生成一份分省的内网源包。

跑在 GitHub Actions 上，不用服务器，不用自己维护。

订阅地址（把 `你的用户名` 换成自己的）：

```text
M3U  https://你的用户名.github.io/ITV/output/tv.m3u
TXT  https://你的用户名.github.io/ITV/output/tv.txt
```

最近一轮的实际数字：**472 个台 / 783 条源**，央视 13/18、卫视 17/32，整轮 7 分 16 秒。

## 一轮跑什么

```text
13 个订阅源 → 解析去重 → 预过滤 → 测速 → ffmpeg 深检 → 流畅度闸门
           → 同名取最优 → 黑名单 → 沿用上一轮 → 分省拆包 → 输出 tv.m3u / tv.txt
```

测速这一步是真正的成本所在。全量测一遍 1.3 万条要 20 分钟以上，所以现在只测"值得测的"：没用过的新地址、上一轮上线的地址、冷却到期的地址。其余在冷却期的不碰，一轮下来大概 1400~2000 条。

## 怎么用

1. Fork 本仓库。
2. 进 Actions 标签，点 `I understand my workflows, go ahead and enable them`。
3. 想立刻看结果，就手动跑一次：**Actions → IPTV 源智能更新与整理 → Run workflow**。
4. 等 workflow 绿了，用上面的地址订阅。

默认每 6 小时一轮（`0 */6 * * *`），结果直接 commit 回仓库，Pages 打开就能订阅。工作流带了 `concurrency`，同一时间只允许一个 run，免得两次采集同时 push 打起来。

本地想跑一轮看日志也行，但不建议拿它当第二个采集服务：

```bash
git clone https://github.com/你的用户名/ITV.git
cd ITV
pip install -r requirements.txt
python -m src.run      # 产物写到 output/
```

家宽的出口和 runner 的出口不是一个东西，两边同时判，容易互相把对方能播的源判死。本地只用来改代码时验证。

## 产出在哪

| 文件 | 内容 |
|---|---|
| `output/tv.m3u` | 主清单，按 `demo.txt` 的顺序分组，只放有实测证据的源 |
| `output/tv.txt` | 主清单的 txt 版，每行 `频道名,URL` |
| `output/tv_maybe.m3u` / `.txt` | 待验证清单，本轮没测到证据的台，单独成表 |
| `output/tv_ipv4.*` | 只要 IPv4 地址的版本，老盒子和部分客户端要用 |
| `output/tv_ipv6_unverified.*` | 只有 IPv6 地址，实测全是移动专网，电信/联通线路基本放不了 |
| `output/by-region/*.m3u` | 分省包，按"省份-运营商"拆开的内网源 |
| `output/index.html` | 站点首页，复制、预览、下载都在这里 |
| `output/report.json` / `report.html` | 每轮的体检数据，各阶段的真实数字，查问题时先看这个 |

`data/iptv_cache.db` 是运行期状态库（测速缓存、候选池、稳定源、冻结表），不入库，靠 `actions/cache` 在轮与轮之间带着走。

只改了样式想刷新首页、不想重跑采集：

```bash
python -m src.site
```

## 主清单和待验证是两回事

以前一份 `tv.m3u` 里混着三种东西：刚拉过流的、几小时前测过只回了个 200 的、上一轮沿用下来的。外人看不出区别，点开才发现打不开。现在按证据分开：

| 证据 | 含义 | 去哪 |
|---|---|---|
| `live` | 本轮真拉到数据流 | 主清单 |
| `fresh` | 8 小时内的缓存结论，本轮轻验通过 | 主清单 |
| `recent` | 上一轮上过线，累计失败没到 2 次 | 主清单（首页标"上轮验证"） |
| `carried` | 上一轮/种子沿用，本轮没测 | 待验证 |
| `probe_only` | 探测过了但闸门真播没过 | 待验证 |

`recent` 这一档是被迫加的。runner 在海外，国内省级源经常这一轮探不到、下一轮又通，我那台电信宽带上明明能播。只认本轮证据的话，一次抖动就把整台踢出主清单，一轮掉一批，台数一路从 500 滑到 405。现在的规则是：上一轮发出去过的地址，只要没连续失败到进冷却，就保留，页面标"上轮验证"，下一次调度再测一次。

待验证里的台不是判死，是"我这轮没拿到证据"。尤其国内能播、海外探不到的省级源，这类大量躺在 `tv_maybe.m3u` 里，自己能放就算数。

## 分省包：把运营商内网源捡回来

公开源里地方台、卫视大量是这种地址：

```text
江苏卫视,http://42.237.223.183:8899/rtp/225.1.4.83:1112$河南联通11
```

`$河南联通11` 是"省份 + 运营商 + 城域网编号"，前面是河南联通的 HTTP→组播网关。只有河南联通网里的人能打开，runner 在海外一律拉不动。这种地址混进主清单，结果就是列表很全、点开全黑。

所以它们单独分桶：

| 文件 | 谁订 |
|---|---|
| `output/by-region/河南-联通.m3u` | 河南联通用户 |
| `output/by-region/四川-电信.m3u` | 四川电信用户 |
| `output/by-region/index.html` | 选择页，自动识别你的省份和宽带 |

逻辑就一句：你在哪个省、用哪家宽带，订哪一条。同省不同城域网也可能不通，所以每个台会留几条不同网关的备选。

```yaml
regional_enable: true
regional_min_channels: 3      # 一个包不足 3 个台就不生成，免得全是空壳
regional_max_per_channel: 3   # 同一个台留几条备选网关
```

主 `tv.m3u` 和 `by-region/*.m3u` 是两套东西，别混用：前者保证到处能播，后者保证本省能播全。

## 死链怎么处理

这决定了每轮要花多少时间，也直接决定台数，值得单独说。

- 一个地址失败 1 次不动它，下一轮照测——网络上偶尔抽一下太常见。
- 连续失败 2 次才进冷却，间隔按 3h → 12h → 24h → 72h → 168h 往上走。
- 连续失败 8 次，判定为死链，直接停用，**不再回流复测**（`dead_source_retest_days: 0`）。想恢复定期复测就把它改成大于 0 的天数。
- 每轮从冷却池里放回最多 3000 条到期地址（`revive_quota_per_round`），超出的推到下一轮，免得某一轮集体到期又把队列撑爆。
- 上一轮上过线的地址，每轮开始前先解冻，重新排队测一遍——它们手上有"上一轮通过"的证据，不该躺在死链池里。

这套东西走过两个弯路，都是真实踩过的：

第一版把冷却阶梯设成 1h/6h，比 6 小时的调度周期还短，刚冻上下一轮就全到期，等于没冻，每轮还是全量重测 1.3 万条。第二版把间隔拉到 12h 起，又太长，一次抖动冻两轮，台数掉到 405。

还有个更隐蔽的：失败次数原来存在 `frozen_sources.fail_streak` 里，到期解冻是 DELETE 整行，计数跟着归零，死链永远凑不到 8 次，也就永远进不了长冷却。现在计数独立存 `url_failures` 表，解冻只删冻结行，不碰计数。

## 云端测通 ≠ 你家能播

runner 在海外机房。它测通的，你家不一定能播；它测死的，你家可能好好的。央视这类受地域策略影响的台差别最大。

能改善的办法是给 runner 一个国内出口。仓库 `Settings → Secrets and variables → Actions` 新建 Secret `IPTV_PROXY`：

```text
http://用户名:密码@国内代理地址:端口
```

配上之后采集、测速、闸门都走这个出口，测出来的首字节和吞吐就接近你家的真实观感。

没配代理时，国内直连那批地址大概率过不了闸门，央视条数会明显少——这是诚实的结果，不是 bug。

还有一个反过来的开关 `PROBE_DIRECT=true`：代理只用来拉 GitHub 源，探活走 runner 直连。什么时候用？代理本身限速、把吞吐测得很低的时候。

IPv6 那批文件保留了，但首页不放。原因很简单：那 87 条全是 `2409:8087` 开头的移动专网地址，我拿电信线绕开代理实测 87 条全挂（403 / 400 / 超时），对端直接按接入网拒。只有移动宽带能用，放首页只会让人以为站点坏了。

## 为什么越跑越快

早期一轮 30 分钟，现在 7 分钟出头，靠这几件事：

- **同一个地址只测一次**。一个 URL 常被十几个台名重复收录，测一次，结果分给所有台名。
- **死主机整段跳过**。某台主机连续失败 30 次，本轮放弃它剩下的地址。HTTP 403 不算，那是 CDN 在挑人，跳过整个主机会误杀一片。
- **缓存分层**。8 小时内测过的直接给 `fresh`，8 小时到 72 小时的只当线索、必须真拉一次。ffprobe 的编码结论缓存 48 小时，失败的结论只缓存 1 小时。
- **冷却 + 死链停用**。这是最大的一块，冷却池不回流之后一轮从 1.3 万条降到一千多条。
- **SQLite WAL**。原来每次写都 fsync，一万多条就是几万次落盘。

## 流畅度闸门

测速只回答"能不能拉到"。点开转圈、播十秒卡一下，都属于"测速通过但没法看"。所以后面还有一道真播的闸门：

- 顺着 m3u8 往下钻最多 2 层，取直播沿连续的 2 个分片逐段拉；
- 量首字节（点开要不要等）和吞吐（播起来卡不卡）；
- 首字节超过 6 秒、或吞吐低于 110KB/s，不进主清单。

央视、卫视这类重点台会多播几个候选（先 8 个，全挂再往后补 12 个）。好的源经常排在后面，只试前 2 个等于白瞎。全候选都过不了就宁可缺台，不强留——`gate_priority_fallback` 保持 `false`，不然就是留着黑屏台。

日志里有覆盖检查，缺哪台一眼能看到：

```text
📋 覆盖检查: 央视 13/18（缺 CCTV-5, CCTV-7, CCTV-10, CCTV-11, CCTV-15）
📋 覆盖检查: 卫视 17/32（缺 江苏卫视, 山东卫视…）
```

CCTV-5/6/8 这类加密付费频道，公开源里基本没有能用的地址，缺是正常的。

## 频道顺序

编辑 `config/demo.txt`，格式跟常见直播源一样：

```text
央视频道,#genre#
CCTV-1 综合
CCTV-2 财经

卫视频道,#genre#
湖南卫视
浙江卫视
```

`demo.txt` 只管顺序，不管生死。没被收录的台不会被丢，而是按台名里的地名落进 `☘️XX频道`，认不出地名的进 `🧩其他频道`。只有明确的非电视内容（春晚录像、景区慢直播、测试台）才会被过滤。

## 配置

全部在 `config/config.yaml`，Actions 里可以用环境变量覆盖。会动的这些：

| 配置 | 当前值 | 说明 |
|---|---|---|
| `max_workers` | 40 | 并发探测数。x86 runner 给 24 就够，纯网络 IO，别硬堆 |
| `timeout` / `http_timeout` | 8 / 10 | 探活、下载测速的超时（秒） |
| `fetch_timeout` | 20 | 拉整份订阅源的超时，跟探活分开 |
| `host_dead_threshold` | 30 | 同一主机连续失败几次，本轮跳过其余地址 |
| `gate_segments` | 2 | 闸门连拉几个分片 |
| `gate_min_kbps` | 110 | 吞吐下限（KB/s） |
| `gate_max_ttfb_ms` | 6000 | 首字节上限（毫秒） |
| `gate_top_per_channel` | 4 | 每台最多真播几个候选 |
| `gate_priority_top` / `_extra` | 8 / 12 | 重点台的候选预算 |
| `gate_priority_fallback` | false | 重点台全挂时是否强留一条 |
| `fail_cooldown_ladder_hours` | `[3,12,24,72,168]` | 冷却阶梯（小时） |
| `frozen_skip_min_streak` | 2 | 连续失败几次才进冷却 |
| `revive_quota_per_round` | 3000 | 每轮最多放回多少条到期地址 |
| `dead_source_threshold` | 8 | 连续失败几次判死 |
| `dead_source_retest_days` | 0 | 0 = 判死后不再回流；改成天数可恢复定期复测 |
| `carry_max_age_hours` / `carry_max_rounds` | 24 / 4 | 沿用上一轮的时间与轮数上限 |
| `probe_fresh_cache_hours` | 8 | 缓存多久内可以当"本轮验证过" |
| `max_sources_per_channel` | 5 | 每个台最多写几条备源 |

完整项见 [`config/config.yaml`](config/config.yaml)。

## 环境变量

| 变量 | 说明 |
|---|---|
| `IPTV_PROXY` | 出口代理，`http://user:pass@host:port` |
| `PROBE_DIRECT` | `true` = 探活直连，代理只用于拉源 |
| `MAX_WORKERS` / `TIMEOUT` | 覆盖同名配置 |
| `FFMPEG_ENABLE` / `FFMPEG_MODE` | ffmpeg 深检开关与模式（`deep` / `quick` / `off`） |
| `AUTONOMOUS_MODE` | 自治候选池，默认开 |
| `ENABLE_BLACKLIST` / `ENABLE_ALIAS` / `ENABLE_DEMO_FILTER` | 黑名单、别名、按 demo 分类 |
| `ENABLE_GITHUB_PROXY` | 拉 `raw.githubusercontent.com` 走加速镜像。镜像多已失效，建议关 |

## 目录

```text
ITV/
├─ config/            config.yaml、demo.txt、subscribe.txt、alias.txt、blacklist.txt、seed.m3u
├─ src/
│  ├─ run.py          入口：采集 → 测速 → 验证 → 合并 → 输出
│  ├─ fetcher.py      订阅源拉取，单源超时、失败换出口重试
│  ├─ speed_tester.py 测速、同址去重、冷却跳过、闸门
│  ├─ ffmpeg_validator.py
│  ├─ provenance.py   证据分级（live / fresh / recent / carried）
│  ├─ carryover.py    沿用上一轮与历史种子
│  ├─ merger.py       同名多源合并
│  ├─ generator.py    输出 m3u / txt / 分省包
│  ├─ site.py         站点首页与体检页
│  ├─ database.py     SQLite 状态库、冻结与冷却
│  └─ orchestrator.py 自治模式
├─ output/            产物（会被 workflow 提交）
└─ data/              运行期数据库（不入库）
```

## 出问题了先看这里

**台数掉了。** 先看 `output/report.json` 的 `counters`：`revived` 是不是 0、`frozen_skipped` 是不是突然涨了很多。前者说明复活队列没回流，后者说明大批源在冷却里。再看 `stages` 里测速那一段的 `ok / fail`。

**冻结表误伤，能播的台被判死。** 多半是探活超时压太短，或者所有请求都被代理绕出去了。看数量、清掉重来：

```bash
sqlite3 data/iptv_cache.db "select count(*) from frozen_sources;"
sqlite3 data/iptv_cache.db "delete from frozen_sources;"
sqlite3 data/iptv_cache.db "delete from url_failures;"   # 计数也要一起清，否则下一轮又按旧计数冻回去
```

清完下一轮会把能播的重新测出来。

**首页没更新。** 只改样式的话 `python -m src.site` 重画；改逻辑要等下一轮，或者手动 `Run workflow`。

**日志在哪。** Actions 里点开那轮 run，第 9 步「运行 IPTV 采集」就是完整日志，每轮的结构化摘要则在 `output/report.html`。

## 改动记录

最近几条（更早的看 git log）：

- **2026-12-21** 死链判死后不再回流复测，一轮待测从 1945 降到 1379，耗时从 8 分 52 秒降到 7 分 16 秒，台数没掉。
- **2026-12-21** 加 `recent` 证据档：上一轮上过线、本轮探失败的台留在主清单并标"上轮验证"，待验证从 99 台降到个位数。
- **2026-12-21** 失败计数独立存 `url_failures`；冷却阶梯改 `[3,12,24,72,168]`；修掉复活额度每轮白丢的问题（删完行再查必然为空，复活了却一条没测）。
- **2026-12-21** 工作流加 `cancel-in-progress: true`。之前并发组只挡不撤，一个跑着的 run 能把后面的全堵在排队里。
- **2026-12-20** IPv6 区块从首页撤下，文件保留。那批地址全是移动专网，非移动宽带放不了。
- **2026-12-20** 探活从 HEAD 改成 Range GET。HEAD 在公开源上通过率只有 0.3%，同一批源直接拉分片能过 74%，用 HEAD 等于成批误杀。

## 免责

- 仅用于个人学习与测试，不要商用。
- 所有节目源都来自互联网公开链接，项目本身不存储、不篡改任何媒体内容。
- 严禁把项目和生成的播放列表用于商业传播或二次分发。
- 因违规使用产生的责任由使用者自己承担。

[MIT License](LICENSE)
