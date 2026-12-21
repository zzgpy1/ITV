# IPTV 直播源自动整理

![周期](https://img.shields.io/badge/UPDATE-EVERY_6H-2ea44f?style=flat-square)
![频道](https://img.shields.io/badge/CHANNELS-472-0969da?style=flat-square)
![单轮](https://img.shields.io/badge/ROUND-7_MIN-8250df?style=flat-square)
![来源](https://img.shields.io/badge/SOURCES-PUBLIC_INTERNET-fa8c16?style=flat-square)
![许可](https://img.shields.io/badge/LICENSE-MIT-yellow?style=flat-square)

公开 IPTV 源遍地都是，能播的没几个。这个仓库每 6 小时在 GitHub Actions 上把拉到的地址全测一遍，只把当下真能播的写进播放列表，再按省份和运营商拆出一套内网源包。不用服务器，fork 完就能用。

**M3U 订阅**

```text
https://你的用户名.github.io/ITV/output/tv.m3u
```

**TXT 订阅**

```text
https://你的用户名.github.io/ITV/output/tv.txt
```

> 最近一轮：472 个台 / 783 条源，央视 13/18、卫视 17/32，整轮 7 分 16 秒。

---

[功能](#功能) · [实现](#实现) · [使用](#使用) · [清单口径](#主清单与待验证) · [分省包](#分省包) · [云端与家宽](#云端测通--你家能播) · [调参](#调参) · [排障](#排障) · [目录结构](#目录结构)

---

## 功能

### 只发能播的

不是探测返回 200 就算活。地址要真的拉出数据流、真的能播起来，才准进主清单。每一条都写明它是本轮实测、缓存复用，还是上一轮的记录。

### 央视、卫视优先排序

`config/demo.txt` 决定分组和先后。没被收录的台不会丢，按台名里的地名自动落进 `☘️XX频道`，认不出的进 `🧩其他频道`。

### 分省内网源

公开源里有一批只有"本省 + 本网"才能打开的组播网关地址。它们进不了主清单，但对你可能正好能用，单独拆成 `output/by-region/河南-联通.m3u` 这种包。

### 一份体检报告

每轮生成 `report.json` / `report.html`，写下每个阶段的真实数字：拉到多少、测了多少、谁过了闸门、哪几个台缺了、缺在哪一步。台数掉了先看它，不用猜。

### 越跑越快

第一轮全量测，之后靠缓存、冷却、死链停用收窄范围。现在一轮只测一千多条，早期是 1.3 万条。

---

## 实现

```mermaid
flowchart LR
    A["13 个订阅源"] --> B["解析 · 去重 · 预过滤"]
    B --> C["测速<br/>只测值得测的"]
    C --> D["ffmpeg 深检<br/>编码 / 分辨率"]
    D --> E["流畅度闸门<br/>真播 2 段"]
    E --> F["同名取最优<br/>黑名单过滤"]
    F --> G["补上一轮证据<br/>recent"]
    G --> H["分省拆包"]
    H --> I["tv.m3u · tv.txt<br/>by-region · 站点"]
```

整条链路只有一个标准：**用户在播放器里点开这一下，会不会转圈。** 下面三处是重点。

### 测速：先砍掉不值得测的

一个地址常被十几个台名重复收录，测一次，结果分给所有台名。测过的进缓存，8 小时内可以直接复用；某台主机连续失败 30 次，本轮放弃它剩下的地址（HTTP 403 不算，那是 CDN 在挑人，整段跳过会误杀一片）。

### 闸门：真播几段再放行

测速只回答"能不能拉到"。点开转圈、播十秒卡一下，属于测速通过但没法看，所以后面还有一道真播的闸门：

- 顺着 m3u8 往下钻最多 2 层，取直播沿连续的 2 个分片逐段拉；
- 首字节超过 6 秒（点开要等）或吞吐低于 110 KB/s（播起来要卡），不进主清单；
- 央视、卫视这类重点台多播几个候选：先 8 个，全挂再往后补 12 个。好源经常排在后面；
- 全候选都过不了就宁可缺台。`gate_priority_fallback` 保持 `false`，不然等于留一堆黑屏台。

### 冷却与死链：把时间省下来

| 连续失败 | 处理 |
|---|---|
| 1 次 | 不动，当网络抖动，下一轮照测 |
| 2 次 | 进冷却，按 3h → 12h → 24h → 72h → 168h 递增 |
| 8 次 | 判死链，永久停用，不再回流复测 |

每轮从冷却池放回最多 3000 条到期地址，超出的推到下一轮，免得某一轮集体到期把队列撑爆。上一轮上过线的地址在轮次开始时先解冻，它们手上有证据，不该躺在死链池里。

> 这套规则是被数据逼出来的。阶梯最初设成 1h/6h，比 6 小时的调度周期还短，刚冻上下一轮就全到期，等于没冻，每轮还是全量重测。拉长到 12h 起又太长，一次抖动冻两轮，台数掉到 405。还有一处更隐蔽：失败计数原来存在冻结行里，到期解冻是 DELETE 整行，计数跟着归零，死链永远凑不到 8 次。现在计数独立存在 `url_failures`。

---

## 使用

### 三步搭起来

1. **Fork** 本仓库到你自己的账号。
2. 进 **Actions**，点 `I understand my workflows, go ahead and enable them`。
3. 想马上见结果就手动跑一次：**Actions → IPTV 源智能更新与整理 → Run workflow**。

跑完用本页顶部的地址订阅。默认 `0 */6 * * *` 一轮，产物直接 commit 回仓库，Pages 自动更新。工作流带并发锁，同一时间只允许一个 run，不会两次采集同时 push。

### 订阅哪一条

| 你的情况 | 订这个 |
|---|---|
| 只想有台能看 | `output/tv.m3u` |
| 播放器只吃 txt | `output/tv.txt` |
| 老盒子 / 只支持 IPv4 | `output/tv_ipv4.m3u` |
| 想多收几个本省台 | `output/by-region/省份-运营商.m3u`，不确定就开 `by-region/index.html` |
| 想帮项目一起验证 | `output/tv_maybe.m3u`，里面是这轮没拿到证据的台，自己能放的可以反馈 |

### 想自己改

```bash
git clone https://github.com/你的用户名/ITV.git
cd ITV
pip install -r requirements.txt
python -m src.run          # 完整一轮，产物写到 output/
python -m src.site         # 只重画首页，不重跑采集
```

改 `config/demo.txt` 调频道顺序，改 `config/subscribe.txt` 加订阅源，改 `config/blacklist.txt` 屏蔽关键词。

> 本地只建议用来改代码时验证。家宽出口和 runner 出口不是一回事，两边同时跑会互相把对方能播的源判死。

---

## 主清单与待验证

以前一份 `tv.m3u` 里混着三种东西：刚拉过流的、几小时前只回了个 200 的、上一轮沿用下来的。外人看不出区别，点开才发现打不开。现在按证据分开：

| 证据 | 含义 | 去哪 |
|---|---|---|
| `live` | 本轮真拉到数据流 | 主清单 |
| `fresh` | 8 小时内测过的缓存结论 | 主清单 |
| `recent` | 上一轮上过线，累计失败没到 2 次 | 主清单，首页标"上轮验证" |
| `carried` | 上一轮或种子沿用，本轮没测 | 待验证 |
| `probe_only` | 探测过了，闸门真播没过 | 待验证 |

`recent` 这一档是被逼出来的。runner 在海外，国内省级源经常这轮探不到、下轮又通，在电信宽带上明明能播。只认本轮证据的话，一次抖动就把整台踢出主清单，台数一路从 500 滑到 405。现在的规矩：上一轮发出去过的地址，只要还没连续失败到进冷却，就保留，页面标一下，下次调度再测。

**待验证不等于判死**，只是这一轮没拿到证据。`tv_maybe.m3u` 里躺着不少国内能播、海外探不到的省台，自己放得动就算数。

---

## 分省包

公开源里大量是这种：

```text
江苏卫视,http://42.237.223.183:8899/rtp/225.1.4.83:1112$河南联通11
```

尾巴上的 `$河南联通11` 是"省份 + 运营商 + 城域网编号"，前面是河南联通的 HTTP→组播网关。只有河南联通网里的人打得开，海外 runner 一律拉不动。这类地址混进主清单，结果就是列表很全、点开全黑。

所以按"省份-运营商"分桶：

| 桶 | 谁用 |
|---|---|
| `by-region/河南-联通.m3u` | 河南联通 |
| `by-region/四川-电信.m3u` | 四川电信 |
| `by-region/index.html` | 不确定选哪个就打开它，自动认出你的省和宽带 |

一个桶不足 3 个台就不生成，免得全是空壳；同一个台留最多 3 条不同网关的备选。同省不同城域网也可能通不了，留备选就是为这个。

主 `tv.m3u` 和分省包是两套东西：前者保证到处都能播，后者保证本省能播全。别混着用。

---

## 云端测通 ≠ 你家能播

runner 在海外机房。它测通的，你家不一定能播；它测死的，你家可能好好的。央视这类受地域策略影响的台，差别最大。

想贴近真实观感，给它一个国内出口：`Settings → Secrets and variables → Actions` 新建 Secret `IPTV_PROXY`。

```text
http://用户名:密码@国内代理地址:端口
```

配上之后采集、测速、闸门都走这个出口。没配代理时，国内直连那批地址大多过不了闸门，央视条数会少，这是诚实的结果。

反过来的开关是 `PROBE_DIRECT=true`：代理只用来拉 GitHub 源，探活走 runner 直连。代理本身限速、把吞吐压得很低的时候用。

IPv6 那批文件保留了，但首页不放。那 87 条全是 `2409:8087` 开头的移动专网地址，我拿电信线实测全挂（403 / 400 / 超时），对端直接按接入网拒。只有移动宽带能用，摆到首页只会让人觉得站点坏了。

---

## 调参

全部在 [`config/config.yaml`](config/config.yaml)，Actions 里可以用环境变量覆盖。

<details>
<summary><b>常改的配置项</b></summary>

| 配置 | 当前值 | 说明 |
|---|---|---|
| `max_workers` | 40 | 并发探测数。x86 runner 给 24 就够，纯网络 IO，堆高没意义 |
| `timeout` / `http_timeout` | 8 / 10 | 探活、下载测速超时（秒） |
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
| `dead_source_retest_days` | 0 | 0 = 判死后不再回流；填天数可恢复定期复测 |
| `carry_max_age_hours` / `carry_max_rounds` | 24 / 4 | 沿用上一轮的时间与轮数上限 |
| `probe_fresh_cache_hours` | 8 | 缓存多久内能当"本轮验证过" |
| `max_sources_per_channel` | 5 | 每个台最多写几条备源 |
| `regional_min_channels` | 3 | 一个分省包不足几个台就不生成 |

</details>

<details>
<summary><b>环境变量</b></summary>

| 变量 | 说明 |
|---|---|
| `IPTV_PROXY` | 出口代理，`http://user:pass@host:port` |
| `PROBE_DIRECT` | `true` = 探活直连，代理只用于拉源 |
| `MAX_WORKERS` / `TIMEOUT` | 覆盖同名配置 |
| `FFMPEG_ENABLE` / `FFMPEG_MODE` | ffmpeg 深检开关与模式（`deep` / `quick` / `off`） |
| `AUTONOMOUS_MODE` | 自治候选池，默认开 |
| `ENABLE_BLACKLIST` / `ENABLE_ALIAS` / `ENABLE_DEMO_FILTER` | 黑名单、别名、按 demo 分类 |
| `ENABLE_GITHUB_PROXY` | 拉 `raw.githubusercontent.com` 走加速镜像，镜像多已失效，建议关 |

</details>

---

## 排障

<details>
<summary><b>台数突然掉了</b></summary>

先看 `output/report.json` 的 `counters`：

- `revived` 是 0 → 复活队列没回流，冷却池只进不出。
- `frozen_skipped` 突然涨很多 → 大批源在冷却里，看看是不是某轮网络整体抽了。
- `stages` 里测速段的 `fail` 占比超过一半 → 出口有问题，优先查代理。

</details>

<details>
<summary><b>能播的台被判死了</b></summary>

多半是探活超时压太短，或者请求全被代理绕出去了。清掉状态重来：

```bash
sqlite3 data/iptv_cache.db "select count(*) from frozen_sources;"
sqlite3 data/iptv_cache.db "delete from frozen_sources;"
sqlite3 data/iptv_cache.db "delete from url_failures;"   # 计数也要清，否则下轮按旧计数又冻回去
```

</details>

<details>
<summary><b>首页没更新</b></summary>

只改了样式，跑 `python -m src.site` 重画即可。改了采集逻辑要等下一轮，或者手动 `Run workflow`。

</details>

<details>
<summary><b>日志在哪</b></summary>

Actions 里点开那轮 run，「运行 IPTV 采集」那一步是完整日志；每轮的结构化摘要看 `output/report.html`，覆盖缺口和失败原因分布都在里面。

</details>

---

## 目录结构

<details>
<summary><b>展开</b></summary>

```text
ITV/
├─ config/                 config.yaml · demo.txt · subscribe.txt · alias.txt · blacklist.txt · seed.m3u
├─ src/
│  ├─ run.py               入口：采集 → 测速 → 验证 → 合并 → 输出
│  ├─ fetcher.py           订阅源拉取，单源超时、失败换出口重试
│  ├─ speed_tester.py      测速、同址去重、冷却跳过、流畅度闸门
│  ├─ ffmpeg_validator.py  ffmpeg 深检
│  ├─ provenance.py        证据分级（live / fresh / recent / carried）
│  ├─ carryover.py         沿用上一轮与历史种子
│  ├─ merger.py            同名多源合并
│  ├─ generator.py         输出 m3u / txt
│  ├─ regional.py          分省拆包
│  ├─ site.py              站点首页与体检页
│  ├─ database.py          SQLite 状态库、冻结与冷却
│  └─ orchestrator.py      自治模式
├─ output/                 产物（由 workflow 提交）
└─ data/                   运行期数据库（不入库）
```

</details>

---

## 改动记录

- **2026-12-21** 死链判死后不再回流，一轮待测 1945 → 1379，8 分 52 秒 → 7 分 16 秒，台数没掉。
- **2026-12-21** 新增 `recent` 证据档，上一轮上过线、本轮探失败的台留在主清单并标"上轮验证"，待验证从 99 台降到个位数。
- **2026-12-21** 失败计数独立成 `url_failures`；修掉复活额度每轮白丢的问题（删完到期行再查必然为空，复活了却一条没测）。
- **2026-12-21** 工作流加 `cancel-in-progress: true`。之前并发组只挡不撤，一个跑着的 run 能把后面的全堵在排队里。
- **2026-12-20** IPv6 区块从首页撤下，文件保留。那批地址全是移动专网，非移动宽带放不了。
- **2026-12-20** 探活从 HEAD 改成 Range GET。HEAD 在公开源上通过率只有 0.3%，同一批源直接拉分片能过 74%，用 HEAD 等于成批误杀。

---

## 免责

- 仅用于个人学习与测试，不要商用。
- 所有节目源都来自互联网公开链接，项目本身不存储、不篡改任何媒体内容。
- 严禁把项目和生成的播放列表用于商业传播或二次分发。
- 因违规使用产生的责任由使用者自己承担。

[MIT License](LICENSE)
