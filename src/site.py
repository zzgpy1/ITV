# src/site.py
"""生成站点首页（仿 iptv-api 的「更新结果」页）与两份日志。

首页内容全部来自本轮实际产物：
- 主列表 tv.m3u / tv.txt（云端实测通过的频道）
- 分省订阅（by-region，含本省完整包）
- 日志：result.log（本轮摘要）、unmatch.log（未匹配/未归类频道）
同时写两份：仓库根 index.html（Pages 首页）与 output/index.html。
"""
import json
import time
from pathlib import Path
from typing import Dict, List

from src.config_loader import config
from src.logger import logger
from src.report import REPORT

PAGE_TITLE = "IPTV 智能整理"


def _fmt_size(p: Path) -> str:
    try:
        n = p.stat().st_size
    except OSError:
        return ""
    if n > 1024 * 1024:
        return f"{n / 1024 / 1024:.1f} MB"
    return f"{max(1, n // 1024)} KB"


def _card(label: str, title: str, tag: str, href: str, kind: str = "text", extra: str = "") -> str:
    """一张文件卡片：地址框 + 复制 / 预览(或打开) / 下载

    kind="text" → 弹窗预览文本内容（带 CDN 加速回退、字节截断）
    kind="page" → HTML 页面，直接新窗口打开，不做文本预览
    """
    if kind == "page":
        acts = (f'<button class="btn ghost" data-copy="{href}">复制链接</button>'
                f'<a class="btn" href="{href}" target="_blank" rel="noopener">打开页面</a>'
                f'<a class="btn primary" href="{href}" download>下载文件</a>')
    else:
        tail = href.split("output/", 1)[-1] if "output/" in href else ""
        alt = f"https://cdn.jsdelivr.net/gh/zzgpy1/ITV@main/output/{tail}" if tail else ""
        acts = (f'<button class="btn ghost" data-copy="{href}">复制链接</button>'
                f'<button class="btn" data-preview="{href}" data-alt="{alt}" data-title="{title}">预览内容</button>'
                f'<a class="btn primary" href="{href}" download>下载文件</a>')
    return f"""
      <article class="card">
        <header class="card-hd">
          <h3>{title}</h3>
          <span class="badge">{tag}</span>
        </header>
        <p class="hint">{label}</p>
        <div class="addr"><code>{href}</code></div>
        {extra}
        <div class="acts">{acts}</div>
      </article>"""


def _stat(num, label: str) -> str:
    return f'<div class="stat"><b>{num}</b><span>{label}</span></div>'


def _render(base: str, s: dict, has_logs: bool) -> str:
    """base 为空表示页面在仓库根，'../' 等由调用方决定

    site_path_prefix 默认 "output/"（GitHub Pages 的目录结构）；
    自建静态服务把 output 挂在站点根时设为 ""，否则卡片里的地址会 404。
    """
    P = str(config.get("site_path_prefix", "output/") or "")
    m3u = f"{base}{P}tv.m3u"
    txt = f"{base}{P}tv.txt"
    region_page = f"{base}{P}by-region/index.html"
    result_log = f"{base}{P}result.txt"
    unmatch_log = f"{base}{P}unmatch.txt"
    updated = s.get("updated", "")
    # 上轮验证：云端 runner 在境外，国内省级源常被探失败，但用户本机是能播的。
    # 这类台按「上一轮实测记录」留在主清单，必须在页面上说清楚，不能让人以为是本轮测的。
    recent_n = int(s.get("recent_channels") or 0)
    recent_hint = ""
    if recent_n:
        recent_hint = (f" 其中 {recent_n} 台本轮云端未探通，凭上一轮实测记录保留"
                       f"（标注「上轮验证」），下一次调度会重新实测。")
    log_cards = ""
    if has_logs:
        log_cards = f"""
    <section class="sec">
      <p class="eyebrow">日志</p>
      <h2>结果记录</h2>
      <p class="lead">本轮摘要与未归类频道清单。</p>
      <div class="grid c2">
        {_card("本轮生成的频道数、覆盖缺口、源统计", "结果日志", "LOG", result_log)}
        {_card("未被 demo 收录 / 无法归类的频道名", "未匹配频道", "LOG", unmatch_log)}
        {_card("阶段流水、源证据等级、探测失败原因全量分布", "本轮体检", "REPORT",
               f"{base}{P}report.html", kind="page")}
        {_card("同上的机器可读版本，方便脚本核对", "体检数据", "JSON", f"{base}{P}report.json")}
      </div>
    </section>"""

    ip_sec = ""
    # 首页只挂 IPv4：v6 那批实测全是移动专网地址，电信/联通线路 87/87 失败，
    # 摆出来只会让人以为站坏了。文件仍然生成（output/tv_ipv6_unverified.*），
    # 有移动宽带的用户自己取用即可，不在首页当成品展示。
    if s.get("ipv4_channels"):
        ip_sec = f"""
  <section class="sec">
    <p class="eyebrow">分流</p>
    <h2>IPv4 专用订阅</h2>
    <p class="lead">只含 IPv4 地址，家用宽带、手机流量、老旧盒子和影视仓都通用，不用走 v6 转换。</p>
    <div class="grid c2">
      {_card("IPv4 地址专用，家用宽带 / 4G 通用", "IPv4 播放列表", "IPv4 M3U", f"{base}{P}tv_ipv4.m3u",
             extra=f'<p class="detail">{s.get("ipv4_channels", 0)} 台 / {s.get("ipv4_entries", 0)} 条源（云端整合）</p>')}
      {_card("IPv4 地址文本列表，影视仓 / DIYP 用", "IPv4 文本列表", "IPv4 TXT", f"{base}{P}tv_ipv4.txt",
             extra=f'<p class="detail">{s.get("ipv4_channels", 0)} 台 / {s.get("ipv4_entries", 0)} 条源</p>')}
    </div>
  </section>"""

    q_sec = ""
    if s.get("res_known"):
        q_sec = f"""
  <section class="sec">
    <p class="eyebrow">清晰度</p>
    <h2>按清晰度分档</h2>
    <p class="lead">主清单里同一个台常常挂着标清和 1080P 两条源。这两份只保留实测到对应清晰度的频道，
    适合只想要高清的大屏和盒子。清晰度取自流内的 RESOLUTION 与 ffprobe 探测，没探到的一律不进，宁缺不虚标。
    本轮主清单有 {s.get("res_known", 0)} 台拿到分辨率，其中 1080P 及以上 {s.get("q1080_channels", 0)} 台、4K {s.get("q4k_channels", 0)} 台。</p>
    <div class="grid c2">
      {_card("1080P 及以上的频道，标清源已剔除", "高清播放列表", "1080P M3U", f"{base}{P}tv_1080p.m3u")}
      {_card("只含实测到 4K 的频道", "4K 播放列表", "4K M3U", f"{base}{P}tv_4k.m3u")}
    </div>
  </section>"""

    maybe_sec = ""
    if s.get("maybe_channels"):
        maybe_sec = f"""
  <section class="sec">
    <p class="eyebrow">待验证</p>
    <h2>本轮没测到证据的频道</h2>
    <p class="lead">这些台本轮既没测到、也没有上一轮记录托底（地址刚出现、或上一轮就没上线）。也可能是境外节点探不到、但在国内能播的省级源。
    所以既不判死，也不冒充可用：单独成表，能播才算，播不了请回主列表。</p>
    <div class="grid c2">
      {_card("未实测，请自行试播；客户端不支持时忽略即可", "待验证播放列表", "待验证 M3U", f"{base}{P}tv_maybe.m3u",
             extra=f'<p class="detail">{s.get("maybe_channels", 0)} 台（不进主清单）</p>')}
      {_card("同上，一行一台的文本格式", "待验证文本列表", "待验证 TXT", f"{base}{P}tv_maybe.txt",
             extra=f'<p class="detail">{s.get("maybe_channels", 0)} 台</p>')}
    </div>
  </section>"""

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{PAGE_TITLE} · 更新结果</title>
<style>
:root{{--ink:#0f172a;--sub:#64748b;--line:#e6ebf4;--blue:#1f45d4;--blue2:#2f6bf0;--card:#fff;}}
*{{box-sizing:border-box}}
body{{margin:0;background:
 radial-gradient(900px 480px at 8% -10%,#dfe9ff 0,rgba(223,233,255,0) 70%),
 radial-gradient(760px 420px at 96% 4%,#e7e0ff 0,rgba(231,224,255,0) 70%),
 radial-gradient(700px 520px at 50% 108%,#dff5f1 0,rgba(223,245,241,0) 70%),
 #f6f8fd;
 color:var(--ink);
 font:15px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;
 -webkit-font-smoothing:antialiased;}}
.wrap{{max-width:1080px;margin:0 auto;padding:32px 24px 72px}}
.hero{{position:relative;overflow:hidden;border-radius:26px;padding:36px 38px 32px;
 background:
  radial-gradient(620px 300px at 88% 8%,rgba(45,212,191,.30),rgba(45,212,191,0) 62%),
  radial-gradient(520px 300px at 74% 96%,rgba(168,85,247,.28),rgba(168,85,247,0) 64%),
  radial-gradient(420px 260px at 4% 88%,rgba(56,189,248,.24),rgba(56,189,248,0) 66%),
  linear-gradient(135deg,#0a1024 0%,#141a46 34%,#241a56 62%,#0e2a4a 100%);color:#fff;
 box-shadow:0 24px 60px rgba(20,26,70,.32),inset 0 1px 0 rgba(255,255,255,.09)}}
.hero:before{{content:"";position:absolute;inset:0;pointer-events:none;opacity:.5;
 background-image:linear-gradient(rgba(255,255,255,.055) 1px,transparent 1px),
   linear-gradient(90deg,rgba(255,255,255,.055) 1px,transparent 1px);
 background-size:44px 44px;
 -webkit-mask-image:radial-gradient(circle at 30% 20%,#000 0,rgba(0,0,0,.15) 62%,transparent 82%);
 mask-image:radial-gradient(circle at 30% 20%,#000 0,rgba(0,0,0,.15) 62%,transparent 82%)}}
.hero:after{{content:"";position:absolute;right:-140px;top:-160px;width:520px;height:520px;border-radius:50%;
 background:radial-gradient(circle,rgba(255,255,255,.18),rgba(255,255,255,0) 66%);filter:blur(6px)}}
.hero>*{{position:relative;z-index:1}}
.brand{{display:flex;align-items:center;gap:10px;font-weight:700;letter-spacing:.4px;opacity:.95}}
.logo{{width:32px;height:32px;border-radius:10px;
 background:linear-gradient(135deg,rgba(56,189,248,.9),rgba(168,85,247,.85));
 display:grid;place-items:center;font-size:16px;box-shadow:0 6px 16px rgba(56,189,248,.35)}}
.hero h1{{margin:18px 0 8px;font-size:44px;line-height:1.12;letter-spacing:-.5px}}
.hero p{{margin:0;opacity:.85;font-size:15px}}
/* 四个数字改成等宽栅格，中间用细线分隔，不再靠左挤成一串 */
.stats{{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:1px;margin-top:30px;
 background:rgba(255,255,255,.16);border-radius:16px;overflow:hidden}}
.stat{{padding:14px 18px;background:rgba(10,16,40,.42)}}
.stat b{{display:block;font-size:22px;line-height:1.25;letter-spacing:-.4px;
 font-variant-numeric:tabular-nums;white-space:nowrap}}
.stat span{{font-size:12.5px;letter-spacing:.6px;opacity:.72}}
.sec{{margin-top:58px}}
.sec-hd{{display:flex;align-items:baseline;justify-content:space-between;gap:18px;flex-wrap:wrap}}
.eyebrow{{margin:0;color:var(--blue2);font-size:12.5px;font-weight:700;letter-spacing:1.2px;text-transform:uppercase}}
.sec h2{{margin:8px 0 0;font-size:30px;letter-spacing:-.6px}}
.lead{{margin:10px 0 22px;color:var(--sub);max-width:64ch}}
/* 列数写死，避免 auto-fit 在 2 张卡时只占左边两格、右边空一大片 */
.grid{{display:grid;gap:20px;align-items:stretch}}
.grid.c2{{grid-template-columns:repeat(2,minmax(0,1fr))}}
.card{{display:flex;flex-direction:column;background:var(--card);border:1px solid var(--line);
 border-radius:18px;padding:22px 22px 20px;box-shadow:0 8px 22px rgba(15,23,42,.05);
 transition:transform .18s ease,box-shadow .18s ease,border-color .18s ease}}
.card:hover{{transform:translateY(-3px);border-color:#d6e0f5;box-shadow:0 18px 36px rgba(20,26,70,.12)}}
.card-hd{{display:flex;align-items:center;justify-content:space-between;gap:14px;min-height:30px}}
.card-hd h3{{margin:0;font-size:18px;letter-spacing:-.2px}}
.badge{{flex:none;background:#eef2ff;color:#3b4fd8;font-size:12px;font-weight:700;
 padding:4px 10px;border-radius:999px;letter-spacing:.5px;white-space:nowrap}}
.hint{{margin:8px 0 14px;color:var(--sub);font-size:13px;line-height:1.6}}
.addr{{background:#f6f8fd;border:1px solid var(--line);border-radius:12px;padding:10px 12px;
 overflow:auto;white-space:nowrap}}
.addr code{{font-size:13px;color:#334155}}
.detail{{margin:12px 0 0;color:var(--sub);font-size:13px;line-height:1.55}}
.detail a{{color:var(--blue);text-decoration:none}}
/* 按钮等宽铺满整行，且永远贴卡片底部：同一行卡片高度不同也对得齐 */
.acts{{display:flex;gap:10px;margin-top:auto;padding-top:18px}}
.acts .btn{{flex:1 1 0;justify-content:center;min-width:0}}
.btn{{appearance:none;border:1px solid var(--line);background:#fff;color:var(--ink);
 border-radius:11px;padding:9px 12px;font-size:13.5px;cursor:pointer;text-decoration:none;
 display:inline-flex;align-items:center;gap:6px;white-space:nowrap;
 transition:background .16s ease,border-color .16s ease,color .16s ease}}
.btn:hover{{border-color:#c7d3ee}}
.btn.ghost{{background:#f6f8fd}}
.btn.primary{{background:var(--blue);border-color:var(--blue);color:#fff;font-weight:600}}
.btn.primary:hover{{background:#1a3cbb}}
footer{{margin-top:56px;padding-top:20px;border-top:1px solid var(--line);
 color:var(--sub);font-size:13px;display:flex;flex-wrap:wrap;gap:12px;justify-content:space-between}}
.modal{{position:fixed;inset:0;background:rgba(15,23,42,.55);display:none;align-items:center;
 justify-content:center;padding:24px;z-index:9}}
.modal.on{{display:flex}}
.modal-box{{background:#fff;border-radius:16px;width:min(920px,100%);max-height:82vh;
 display:flex;flex-direction:column;overflow:hidden}}
.modal-hd{{padding:14px 18px;border-bottom:1px solid var(--line);display:flex;
 justify-content:space-between;align-items:center;font-weight:600}}
.modal-body{{margin:0;padding:16px 18px;overflow:auto;font:12.5px/1.7 ui-monospace,Menlo,Consolas,monospace;
 white-space:pre-wrap;word-break:break-all;color:#334155;background:#fbfcfe}}
.toast{{position:fixed;left:50%;bottom:28px;transform:translate(-50%,20px);background:#0f172a;color:#fff;
 padding:10px 16px;border-radius:10px;font-size:13px;opacity:0;transition:.2s;pointer-events:none}}
.toast.on{{opacity:1;transform:translate(-50%,0)}}
@media (max-width:900px){{
 .grid.c2{{grid-template-columns:minmax(0,1fr)}}
 .stats{{grid-template-columns:repeat(2,minmax(0,1fr))}}
 .stat b{{font-size:21px}}
}}
@media (max-width:640px){{
 .hero h1{{font-size:32px}}
 .wrap{{padding:18px 16px 56px}}
 .hero{{padding:26px 22px 24px;border-radius:20px}}
 .act, .acts{{flex-wrap:wrap}}
 .acts .btn{{flex:1 1 46%}}
 .sec{{margin-top:42px}}
 .sec h2{{font-size:24px}}
}}
</style>
</head>
<body>
<div class="wrap">
  <section class="hero">
    <div class="brand"><span class="logo">⚡</span>{PAGE_TITLE}</div>
    <h1>更新结果</h1>
    <p>复制在线订阅地址，或预览并下载本次生成的文件。</p>
    <div class="stats">
      {_stat(s.get("total_channels", s.get("channels", 0)), "总频道")}
      {_stat(s.get("total_entries", s.get("entries", 0)), "可用源")}
      {_stat(s.get("regions", 0), "分省包")}
      {_stat(updated[:16], "生成时间")}
    </div>
    <p style="margin:12px 0 0;font-size:13px;opacity:.72">本轮实测通过 {s.get("fresh_channels", 0)} 台 / {s.get("fresh_entries", 0)} 条地址，其余为本轮没测到、沿用上一轮或历史种子的地址。</p>
  </section>

  <section class="sec">
    <p class="eyebrow">结果</p>
    <h2>完整结果</h2>
    <p class="lead">云端实测通过的完整列表，测通的地址排在最前，每台可带多条备用源；央视 {s.get("cctv", 0)}/18、卫视 {s.get("satellite", 0)}/{s.get("sat_total", 32)}，另含省市地方频道 {s.get("local_channels", 0)} 台（已在同一个订阅地址里）。{recent_hint}</p>
    <div class="grid c2">
      {_card("通用订阅格式，VLC / 电视端播放器通用", "完整播放列表", "M3U", m3u)}
      {_card("一行一台，兼容影视仓 / DIYP 等客户端", "完整文本列表", "TXT", txt)}
    </div>
  </section>
{ip_sec}
{q_sec}
{maybe_sec}

  <section class="sec">
    <p class="eyebrow">分省</p>
    <h2>分省订阅</h2>
    <p class="lead">运营商内网地址按「省份 + 宽带」分发：完整包 = 全部全网频道 + 本省专属频道，选自己那一省即可。</p>
    <div class="grid c2">
      {_card("自动识别所在省份并高亮推荐", "分省选择页", "HTML", region_page, kind="page",
             extra=f'<p class="detail">共 {s.get("regions", 0)} 个省-运营商包，本地专属频道 {s.get("region_channels", 0)} 台。</p>')}
      {_card("机器可读的包清单（省 / 运营商 / 台数）", "分省索引", "JSON", f"{base}{P}by-region/index.json")}
    </div>
  </section>
{log_cards}

  <footer>
    <span>由 {PAGE_TITLE} 自动生成，北京时间 {updated}。</span>
    <span>频道与源每轮全量复测，连续 8 次失败的地址永久拉黑。</span>
  </footer>
</div>

<div class="modal" id="modal">
  <div class="modal-box">
    <div class="modal-hd"><span id="modalTitle">预览</span>
      <button class="btn ghost" id="modalClose">关闭</button></div>
    <pre class="modal-body" id="modalBody">加载中…</pre>
  </div>
</div>
<div class="toast" id="toast">已复制</div>

<script>
const $ = (s) => document.querySelector(s);
const toast = (m) => {{ const t = $('#toast'); t.textContent = m; t.classList.add('on');
  setTimeout(() => t.classList.remove('on'), 1600); }};

const cache = new Map();

async function fetchPreview(url, ms) {{
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), ms);
  try {{
    // 只取前 128KB：预览够用，慢网也不至于卡住
    const r = await fetch(url, {{cache: 'no-store', signal: ctl.signal,
      headers: {{'Range': 'bytes=0-131071'}}}});
    if (!r.ok && r.status !== 206) throw new Error('HTTP ' + r.status);
    return await r.text();
  }} finally {{ clearTimeout(timer); }}
}}

async function loadPreview(primary, alt) {{
  if (cache.has(primary)) return cache.get(primary);
  // 两个地址并发抢，谁先回来用谁：Pages 慢也不必等它超时再切 jsDelivr
  const urls = [primary, alt].filter(Boolean);
  const tasks = urls.map((u) => fetchPreview(u, 8000));
  try {{
    const t = await Promise.any(tasks);
    cache.set(primary, t);
    return t;
  }} catch (e) {{
    throw new Error('加载失败');
  }}
}}

function showText(text) {{
  const lines = text.split('\\n');
  $('#modalBody').textContent = lines.slice(0, 300).join('\\n')
    + (lines.length > 300 ? '\\n\\n…… 共 ' + lines.length + ' 行，仅预览前 300 行' : '');
}}

document.addEventListener('click', async (e) => {{
  const c = e.target.closest('[data-copy]');
  if (c) {{
    const url = new URL(c.dataset.copy, location.href).href;
    try {{ await navigator.clipboard.writeText(url); toast('已复制链接'); }}
    catch {{ prompt('复制这个地址：', url); }}
    return;
  }}
  const p = e.target.closest('[data-preview]');
  if (p) {{
    const t0 = Date.now();
    $('#modalTitle').textContent = p.dataset.title || '预览';
    $('#modal').classList.add('on');
    const tick = setInterval(() => {{
      $('#modalBody').textContent = '加载中… ' + ((Date.now() - t0) / 1000).toFixed(1) + 's';
    }}, 100);
    $('#modalBody').textContent = '加载中…';
    try {{
      showText(await loadPreview(p.dataset.preview, p.dataset.alt));
    }} catch (err) {{
      $('#modalBody').textContent = '加载失败（' + err.message + '）\\n可以点「复制链接」后用浏览器直接打开。';
    }} finally {{ clearInterval(tick); }}
  }}
}});

// 空闲时先把几份小文件拽到内存里，点预览就基本是秒开
setTimeout(() => {{
  document.querySelectorAll('[data-preview]').forEach((el) => {{
    const u = el.dataset.alt || el.dataset.preview;
    if (!cache.has(el.dataset.preview)) {{
      fetchPreview(u, 8000).then((t) => cache.set(el.dataset.preview, t)).catch(() => {{}});
    }}
  }});
}}, 1200);

$('#modalClose').onclick = () => $('#modal').classList.remove('on');
$('#modal').addEventListener('click', (e) => {{ if (e.target.id === 'modal') $('#modal').classList.remove('on'); }});
</script>
</body>
</html>
"""


REGION_CSS = """
:root{--ink:#0f172a;--sub:#64748b;--line:#e6ebf4;--blue:#1f45d4;--blue2:#2f6bf0;--card:#fff;}
*{box-sizing:border-box}
body{margin:0;background:
 radial-gradient(900px 480px at 8% -10%,#dfe9ff 0,rgba(223,233,255,0) 70%),
 radial-gradient(760px 420px at 96% 4%,#e7e0ff 0,rgba(231,224,255,0) 70%),
 radial-gradient(700px 520px at 50% 108%,#dff5f1 0,rgba(223,245,241,0) 70%),
 #f6f8fd;color:var(--ink);
 font:15px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;
 -webkit-font-smoothing:antialiased;}
.wrap{max-width:1080px;margin:0 auto;padding:32px 24px 72px}
.hero{position:relative;overflow:hidden;border-radius:26px;padding:34px 38px 30px;
 background:
  radial-gradient(620px 300px at 88% 8%,rgba(45,212,191,.30),rgba(45,212,191,0) 62%),
  radial-gradient(520px 300px at 74% 96%,rgba(168,85,247,.28),rgba(168,85,247,0) 64%),
  radial-gradient(420px 260px at 4% 88%,rgba(56,189,248,.24),rgba(56,189,248,0) 66%),
  linear-gradient(135deg,#0a1024 0%,#141a46 34%,#241a56 62%,#0e2a4a 100%);color:#fff;
 box-shadow:0 24px 60px rgba(20,26,70,.32),inset 0 1px 0 rgba(255,255,255,.09)}
.hero>*{position:relative;z-index:1}
.brand{display:flex;align-items:center;gap:10px;font-weight:700;letter-spacing:.4px;opacity:.95}
.logo{width:32px;height:32px;border-radius:10px;
 background:linear-gradient(135deg,rgba(56,189,248,.9),rgba(168,85,247,.85));
 display:grid;place-items:center;font-size:16px}
.hero h1{margin:16px 0 8px;font-size:40px;line-height:1.14;letter-spacing:-.5px}
.hero p{margin:0;opacity:.85;font-size:15px}
.stats{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:1px;margin-top:26px;
 background:rgba(255,255,255,.16);border-radius:16px;overflow:hidden}
.stat{padding:14px 18px;background:rgba(10,16,40,.42)}
.stat b{display:block;font-size:22px;line-height:1.25;font-variant-numeric:tabular-nums}
.stat span{font-size:12.5px;letter-spacing:.6px;opacity:.72}
.topbar{margin:26px 0 0;display:flex;gap:10px;flex-wrap:wrap}
.sec{margin-top:44px}
.eyebrow{margin:0;color:var(--blue2);font-size:12.5px;font-weight:700;letter-spacing:1.2px}
.sec h2{margin:8px 0 6px;font-size:28px;letter-spacing:-.6px}
.lead{margin:6px 0 20px;color:var(--sub);max-width:66ch}
.grid{display:grid;gap:18px;grid-template-columns:repeat(2,minmax(0,1fr))}
.card{display:flex;flex-direction:column;background:var(--card);border:1px solid var(--line);
 border-radius:18px;padding:20px 20px 18px;box-shadow:0 8px 22px rgba(15,23,42,.05);
 transition:transform .18s,box-shadow .18s,border-color .18s}
.card:hover{transform:translateY(-3px);border-color:#d6e0f5;box-shadow:0 18px 36px rgba(20,26,70,.12)}
.card.hot{border-color:#bcd0ff;box-shadow:0 12px 30px rgba(47,107,240,.16)}
.card-hd{display:flex;align-items:center;justify-content:space-between;gap:12px;min-height:28px}
.card-hd h3{margin:0;font-size:17.5px;letter-spacing:-.2px}
.badge{flex:none;background:#eef2ff;color:#3b4fd8;font-size:12px;font-weight:700;
 padding:4px 10px;border-radius:999px;white-space:nowrap}
.badge.hot{background:#1f45d4;color:#fff}
.detail{margin:10px 0 0;color:var(--sub);font-size:13px;line-height:1.55}
.addr{margin-top:12px;background:#f6f8fd;border:1px solid var(--line);border-radius:12px;
 padding:9px 12px;overflow:auto;white-space:nowrap}
.addr code{font-size:12.5px;color:#334155}
.acts{display:flex;gap:10px;margin-top:auto;padding-top:16px}
.acts .btn{flex:1 1 0;justify-content:center;min-width:0}
.btn{appearance:none;border:1px solid var(--line);background:#fff;color:var(--ink);
 border-radius:11px;padding:9px 12px;font-size:13.5px;cursor:pointer;text-decoration:none;
 display:inline-flex;align-items:center;gap:6px;white-space:nowrap;transition:.16s}
.btn:hover{border-color:#c7d3ee}
.btn.ghost{background:#f6f8fd}
.btn.primary{background:var(--blue);border-color:var(--blue);color:#fff;font-weight:600}
.btn.primary:hover{background:#1a3cbb}
.toast{position:fixed;left:50%;bottom:28px;transform:translate(-50%,20px);background:#0f172a;color:#fff;
 padding:10px 16px;border-radius:10px;font-size:13px;opacity:0;transition:.2s;pointer-events:none}
.toast.on{opacity:1;transform:translate(-50%,0)}
footer{margin-top:52px;padding-top:18px;border-top:1px solid var(--line);color:var(--sub);
 font-size:13px;display:flex;flex-wrap:wrap;gap:12px;justify-content:space-between}
@media (max-width:900px){.grid{grid-template-columns:minmax(0,1fr)}}
@media (max-width:640px){.wrap{padding:18px 16px 56px}.hero{padding:26px 22px 24px}
 .hero h1{font-size:30px}.stats{grid-template-columns:repeat(3,minmax(0,1fr))}
 .acts{flex-wrap:wrap}.acts .btn{flex:1 1 46%}}
"""


def _region_page(regions: List[Dict], updated: str, home: str, hot_province: str = "") -> str:
    """分省订阅页：一个「省·运营商」一张卡，完整包 / 精简包直接下载。"""
    from urllib.parse import quote as _q

    provinces = []
    for r in regions:
        if r["province"] not in provinces:
            provinces.append(r["province"])
    if hot_province and hot_province in provinces:
        provinces.remove(hot_province)
        provinces.insert(0, hot_province)

    # 一个包一张卡，全部排在同一条两列栅格里：本省在最前，其余按省份聚在一起
    ordered = [r for p in provinces for r in regions if r["province"] == p]
    cards = []
    for r in ordered:
        p, isp = r["province"], r.get("isp", "")
        hot = bool(hot_province) and p == hot_province
        full_file = r.get("full_file") or r.get("file")
        full_n = r.get("full_channels", r.get("channels", 0))
        cards.append(f"""
    <article class="card{' hot' if hot else ''}">
      <header class="card-hd">
        <h3>{p} · {isp}</h3>
        <span class="badge{' hot' if hot else ''}">{'本省推荐' if hot else 'M3U'}</span>
      </header>
      <p class="detail">完整包 {full_n} 台（全网频道 + 本省专属），精简包 {r.get('channels', 0)} 台。</p>
      <div class="addr"><code>by-region/{full_file}</code></div>
      <div class="acts">
        <button class="btn ghost" data-copy="{_q(full_file)}">复制完整包</button>
        <a class="btn" href="{_q(r.get('file', full_file))}" download>精简包</a>
        <a class="btn primary" href="{_q(full_file)}" download>下载完整包</a>
      </div>
    </article>""")
    blocks = [f"""
  <section class="sec">
    <p class="eyebrow">全部</p>
    <h2>{len(regions)} 个省-运营商包</h2>
    <p class="lead">按省份排序，本省包置顶标注；完整包含全网频道，精简包只留本省常用台。</p>
    <div class="grid">{''.join(cards)}
    </div>
  </section>"""]

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{PAGE_TITLE} · 分省订阅</title>
<style>{REGION_CSS}</style>
</head>
<body>
<div class="wrap">
  <section class="hero">
    <div class="brand"><span class="logo">🗺️</span>{PAGE_TITLE}</div>
    <h1>分省订阅</h1>
    <p>运营商内网地址只对本省对应宽带有效，选自己「省份 + 宽带」那一张卡即可。</p>
    <div class="stats">
      <div class="stat"><b>{len(regions)}</b><span>个省-运营商包</span></div>
      <div class="stat"><b>{len(provinces)}</b><span>个省份</span></div>
      <div class="stat"><b>{updated[:16]}</b><span>生成时间</span></div>
    </div>
    <div class="topbar">
      <a class="btn" href="{home}" style="background:rgba(255,255,255,.14);border-color:rgba(255,255,255,.3);color:#fff">← 返回首页</a>
      <a class="btn" href="index.json" style="background:rgba(255,255,255,.14);border-color:rgba(255,255,255,.3);color:#fff">查看包清单 JSON</a>
    </div>
  </section>{''.join(blocks)}
  <footer>
    <span>由 {PAGE_TITLE} 自动生成，北京时间 {updated}。</span>
    <span>完整包 = 全网频道 + 本省专属频道；精简包只留本省可播的常用台。</span>
  </footer>
</div>
<div class="toast" id="toast">已复制</div>
<script>
const toast=(m)=>{{const t=document.getElementById('toast');t.textContent=m;t.classList.add('on');
 setTimeout(()=>t.classList.remove('on'),1500);}};
document.addEventListener('click',async(e)=>{{
 const c=e.target.closest('[data-copy]'); if(!c) return;
 const url=new URL(c.dataset.copy,location.href).href;
 try{{await navigator.clipboard.writeText(url);toast('已复制完整包地址');}}
 catch{{prompt('复制这个地址：',url);}}
}});
</script>
</body>
</html>
"""


def write_region_page(out: Path, prefix: str = "") -> int:
    """按 by-region/index.json 生成分省选择页，避免 /by-region/index.html 404。"""
    idx = out / "by-region" / "index.json"
    if not idx.exists():
        return 0
    try:
        data = json.loads(idx.read_text(encoding="utf-8"))
    except Exception as e:
        logger.warning(f"分省索引读取失败: {e}")
        return 0
    regions = data.get("regions", [])
    if not regions:
        return 0
    hot = str(config.get("local_province", "") or "")
    page = _region_page(regions, data.get("updated", ""), "../index.html", hot)
    (out / "by-region" / "index.html").write_text(page, encoding="utf-8")
    logger.info(f"🗺️ 分省页已生成：{len(regions)} 个包 / {len({r['province'] for r in regions})} 个省")
    return len(regions)


def _write_logs(categorized: Dict[str, List[Dict]], s: dict) -> None:
    out = Path(config.output_dir)
    out.mkdir(parents=True, exist_ok=True)

    other = [ch.get("name", "") for ch in categorized.get("🧩其他频道", [])]
    per_cat = [(cat, len(chs)) for cat, chs in categorized.items() if chs]
    per_cat.sort(key=lambda x: -x[1])

    lines = [
        f"# IPTV 整理结果 · {s.get('updated')}",
        "",
        f"频道数：{s.get('channels')}",
        f"可用源：{s.get('entries')}",
        f"央视覆盖：{s.get('cctv')}/18",
        f"卫视覆盖：{s.get('satellite')}/{s.get('sat_total', 32)}",
        f"分省包：{s.get('regions')} 个（本地专属频道 {s.get('region_channels')} 台）",
        "",
        "## 分类明细",
    ]
    lines += [f"- {cat}: {n}" for cat, n in per_cat]
    lines += ["", "## 说明", "- 主列表只放云端实测通过的地址；运营商内网地址见 output/by-region/。",
              "- 地址连续失败到阈值会先冻结，冷却后自动复测；长期失效的也会定期重试，不会永久丢弃。"]
    body = "\n".join(lines) + "\n"
    # 同时写 .log 和 .txt：Pages 对 .log 会 404，.txt 才能直接被预览/下载
    for suffix in (".log", ".txt"):
        (out / f"result{suffix}").write_text(body, encoding="utf-8")

    um = [f"# 未匹配 / 未归类频道 · {s.get('updated')}", ""]
    um.append(f"共 {len(other)} 个频道落在「其他频道」：")
    um += [f"- {n}" for n in sorted(other)]
    body2 = "\n".join(um) + "\n"
    for suffix in (".log", ".txt"):
        (out / f"unmatch{suffix}").write_text(body2, encoding="utf-8")


def rebuild_from_outputs() -> None:
    """只重画首页，不重跑采集：拿 output 里已有的成品文件重算统计。

    用途：改了模板样式后，不必再等一整轮采集就能把页面刷新成新版。
        python -m src.site
    """
    import re as _re
    from src.constants import PROVINCES

    out = Path(config.output_dir)
    tv = out / "tv.txt"
    if not tv.exists():
        logger.warning("没有 tv.txt，跳过首页重建")
        return

    # 台数/源数按 m3u 成品统计：tv.txt 是"一行一台"的精简版，不含地方频道细节，
    # 拿它统计会和实际订阅到的台数对不上。m3u 里 #EXTINF 末尾是台名、地址行才是源。
    names, entries = [], 0
    _from_m3u = False
    _m3u = out / "tv.m3u"
    if _m3u.exists():
        _from_m3u = True
        for line in _m3u.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if line.startswith("#EXTINF"):
                names.append(line.split(",")[-1].strip())
            elif line and not line.startswith("#"):
                entries += 1
    else:
        for line in tv.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "#genre#" in line:
                continue
            parts = line.rsplit(",", 1)
            if len(parts) != 2:
                continue
            names.append(parts[0])
            entries += 1

    blob = " | ".join(names)
    cctv_have = sum(1 for i in list(range(1, 18)) + ["5+"]
                    if _re.search(r'cctv[-\s]*5\s*\+' if i == "5+" else rf'cctv[-\s]*{i}(?!\d|\+|欧洲|美洲|欧|美)',
                                  blob, _re.IGNORECASE))
    sat_have = sum(1 for p in PROVINCES if _re.search(rf'{p}\s*卫视|{p}\s*TV', blob, _re.IGNORECASE))

    regions, region_channels = 0, 0
    idx = out / "by-region" / "index.json"
    if idx.exists():
        try:
            data = json.loads(idx.read_text(encoding="utf-8"))
            regions = len(data.get("regions", []))
            region_channels = sum(r.get("channels", 0) for r in data.get("regions", []))
        except Exception:
            pass

    # IPv4 / IPv6 分开订阅：台数、源数直接按成品文件算，
    # 不再依赖采集阶段写的 ip_stats.json（那个是本轮本地口径，整合后会对不上）

    try:
        updated = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(tv.stat().st_mtime))
    except OSError:
        updated = time.strftime("%Y-%m-%d %H:%M:%S")

    s = {
        "updated": updated,
        "channels": len(set(names)),   # 同台多条地址只算一台，否则与 build_site 的数字对不上
        "entries": entries,
        "cctv": cctv_have,
        "satellite": sat_have,
        "regions": regions,
        "region_channels": region_channels,
    }

    # 地方频道（省市台）单独维护在 config/local_channels.m3u，成片时追加到主清单末尾。
    # 首页原来只报主流程的央视/卫视台数，看上去像"只剩几十个台"，这里一并统计进去。
    local_channels, local_entries = 0, 0
    _lm = Path(__file__).resolve().parent.parent / "config" / "local_channels.m3u"
    if _lm.exists():
        try:
            _names = set()
            for _l in _lm.read_text(encoding="utf-8").splitlines():
                if _l.startswith("#EXTINF"):
                    _names.add(_l.split(",")[-1].strip())
                elif _l.startswith("http"):
                    local_entries += 1
            local_channels = len(_names)
        except Exception:
            pass
    s["local_channels"] = local_channels
    s["local_entries"] = local_entries
    if _from_m3u:
        # 从 m3u 统计时台数/源数已经包含地方频道，不能再加一遍
        s["total_channels"] = s["channels"]
        s["total_entries"] = s["entries"]
    else:
        s["total_channels"] = s["channels"] + local_channels
        s["total_entries"] = s["entries"] + local_entries

    ip_stats = out / "ip_stats.json"
    if ip_stats.exists():
        try:
            s.update(json.loads(ip_stats.read_text(encoding="utf-8")))
        except Exception:
            pass

    # 必须放在 ip_stats 合并之后：那份 json 是采集阶段的本地口径，
    # 会把我按整合后文件算出的台数覆盖回旧值
    for key in ("ipv4", "ipv6"):
        f = out / f"tv_{key}.m3u"
        if not f.exists():
            continue
        names_k, entries_k, pending = [], 0, None
        for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if line.startswith("#EXTINF"):
                pending = line.rsplit(",", 1)[-1].strip()
            elif line and not line.startswith("#") and pending:
                names_k.append(pending)
                entries_k += 1
                pending = None
        s[f"{key}_channels"] = len(set(names_k))
        s[f"{key}_entries"] = entries_k

    write_region_page(out)
    (out / "index.html").write_text(_render("../", s, has_logs=True), encoding="utf-8")
    try:
        (Path(__file__).resolve().parent.parent / "index.html").write_text(
            _render("", s, has_logs=True), encoding="utf-8")
    except Exception as e:
        logger.warning(f"根目录首页写入失败: {e}")
    logger.info(f"🖥️ 首页已重建：{s['channels']} 台 / {s['entries']} 源 / {regions} 个分省包")


if __name__ == "__main__":
    rebuild_from_outputs()


def build_site(categorized: Dict[str, List[Dict]], maybe_cat: Dict[str, List[Dict]] = None) -> None:
    out = Path(config.output_dir)
    out.mkdir(parents=True, exist_ok=True)

    channels = sum(len(v) for v in categorized.values())
    entries = 0
    for chs in categorized.values():
        for ch in chs:
            n = len(ch.get("urls") or [])
            entries += n if n else (1 if ch.get("url") else 0)

    names = [ch.get("name", "") for chs in categorized.values() for ch in chs]
    blob = " | ".join(names)
    import re
    cctv_have = sum(1 for i in list(range(1, 18)) + ["5+"]
                    if re.search(r'cctv[-\s]*5\s*\+' if i == "5+" else rf'cctv[-\s]*{i}(?!\d|\+|欧洲|美洲|欧|美)',
                                 blob, re.IGNORECASE))
    from src.generator import SAT_COVERAGE
    sat_total = len(SAT_COVERAGE)
    sat_have = 0
    for item in SAT_COVERAGE:
        label = item[1]
        aliases = item[2] if len(item) > 2 else ()
        pats = [label, f"{item[0]}卫视"] + list(aliases)
        if any(re.search(re.escape(p), blob, re.IGNORECASE) for p in pats):
            sat_have += 1

    regions, region_channels = 0, 0
    idx = out / "by-region" / "index.json"
    if idx.exists():
        try:
            data = json.loads(idx.read_text(encoding="utf-8"))
            regions = len(data.get("regions", []))
            region_channels = sum(r.get("channels", 0) for r in data.get("regions", []))
        except Exception:
            pass

    s = {
        "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
        "channels": channels,
        "entries": entries,
        "cctv": cctv_have,
        "satellite": sat_have,
        "sat_total": sat_total,
        "maybe_channels": sum(len(v) for v in (maybe_cat or {}).values()),
        "recent_channels": int(REPORT.data.get("counters", {}).get("recent_channels") or 0),
        "fresh_channels": int(REPORT.data.get("counters", {}).get("fresh_channels") or 0),
        "fresh_entries": int(REPORT.data.get("counters", {}).get("fresh_entries") or 0),
        "regions": regions,
        "region_channels": region_channels,
        "res_known": sum(1 for chs in categorized.values() for ch in chs
                         if int(ch.get("height") or 0) > 0),
        "q1080_channels": sum(1 for chs in categorized.values() for ch in chs
                              if int(ch.get("height") or 0) >= 1080),
        "q4k_channels": sum(1 for chs in categorized.values() for ch in chs
                            if int(ch.get("height") or 0) >= 2160),
    }

    local_channels, local_entries = 0, 0
    _lm = Path(__file__).resolve().parent.parent / "config" / "local_channels.m3u"
    if _lm.exists():
        try:
            _lnames = set()
            for _l in _lm.read_text(encoding="utf-8").splitlines():
                if _l.startswith("#EXTINF"):
                    _lnames.add(_l.split(",")[-1].strip())
                elif _l.startswith("http"):
                    local_entries += 1
            local_channels = len(_lnames)
        except Exception:
            pass
    s["local_channels"] = local_channels
    s["local_entries"] = local_entries
    s["total_channels"] = channels + local_channels
    s["total_entries"] = entries + local_entries

    ip_stats = out / "ip_stats.json"
    if ip_stats.exists():
        try:
            s.update(json.loads(ip_stats.read_text(encoding="utf-8")))
        except Exception:
            pass

    _write_logs(categorized, s)
    write_region_page(out)

    root_page = _render("", s, has_logs=True)
    out_page = _render("../", s, has_logs=True)
    try:
        (Path(__file__).resolve().parent.parent / "index.html").write_text(root_page, encoding="utf-8")
    except Exception as e:
        logger.warning(f"根目录首页写入失败: {e}")
    (out / "index.html").write_text(out_page, encoding="utf-8")
    logger.info(f"🖥️ 站点首页已生成：央视卫视 {channels} 台 + 地方 {s['local_channels']} 台 / 合计 {s['total_entries']} 源 / {regions} 个分省包")
    return s


def build_report_page(data: dict) -> None:
    """把 report.json 渲染成「本轮体检」页：不用翻 Actions 日志就能核对这轮发生了什么。"""
    out = Path(config.output_dir)
    out.mkdir(parents=True, exist_ok=True)

    counters = data.get("counters", {}) or {}
    stages = data.get("stages", []) or []
    reasons = data.get("probe_reasons", {}) or {}
    tiers = counters.get("provenance", {}) or {}

    def _kv_rows(pairs):
        return "".join(f"<tr><th>{k}</th><td>{v}</td></tr>" for k, v in pairs)

    def _val(v):
        return "—" if v is None or v == "" else v

    stage_rows = ""
    for st in stages:
        extra = " · ".join(f"{k}={_val(v)}" for k, v in st.items() if k not in ("stage", "t"))
        stage_rows += f"<tr><td class='mono'>{st.get('t','')}</td><td>{st.get('stage','')}</td><td>{extra}</td></tr>"

    reason_rows = "".join(
        f"<tr><td class='mono'>{k}</td><td>{v}</td></tr>"
        for k, v in sorted(reasons.items(), key=lambda kv: -kv[1])) or "<tr><td colspan=2>无失败记录</td></tr>"

    tier_rows = "".join(
        f"<tr><td class='mono'>{k}</td><td>{v}</td></tr>" for k, v in tiers.items()) or "<tr><td colspan=2>无</td></tr>"

    notes = "".join(f"<li><span class='mono'>{n.get('t','')}</span> {n.get('msg','')}</li>"
                    for n in data.get("notes", [])) or "<li>无</li>"

    counter_pairs = [
        ("订阅源", counters.get("subscribe_sources")),
        ("主清单频道", counters.get("main_channels")),
        ("其中上轮验证", counters.get("recent_channels")),
        ("待验证频道", counters.get("maybe_channels")),
        ("最终频道", counters.get("channels")),
        ("可用源条数", counters.get("entries")),
        ("央视覆盖", f"{counters.get('cctv', 0)}/18"),
        ("卫视覆盖", f"{counters.get('satellite', 0)}/{counters.get('sat_total', 32)}"),
        ("分省包", counters.get("regions")),
    ]

    html = f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>本轮体检 · {data.get('generated_at', '')}</title>
<style>
*{{box-sizing:border-box}}
body{{margin:0;background:#f5f7fb;color:#0f172a;font:15px/1.7 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif}}
.wrap{{max-width:1000px;margin:0 auto;padding:40px 20px 80px}}
h1{{font-size:30px;margin:0 0 6px}}
.sub{{color:#64748b;margin:0 0 28px}}
.mono{{font-family:ui-monospace,Consolas,monospace;font-size:13px;color:#475569}}
.grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:14px;margin:20px 0 32px}}
.kpi{{background:#fff;border:1px solid #e6ebf4;border-radius:14px;padding:16px 18px}}
.kpi b{{display:block;font-size:26px;letter-spacing:-.5px}}
.kpi span{{color:#64748b;font-size:13px}}
h2{{font-size:19px;margin:34px 0 12px}}
table{{width:100%;border-collapse:collapse;background:#fff;border:1px solid #e6ebf4;border-radius:12px;overflow:hidden}}
th,td{{padding:9px 12px;text-align:left;border-bottom:1px solid #eef2f8;vertical-align:top;font-size:14px}}
th{{background:#f8fafd;font-weight:600;width:190px}}
tr:last-child td,tr:last-child th{{border-bottom:0}}
ul{{background:#fff;border:1px solid #e6ebf4;border-radius:12px;padding:12px 12px 12px 30px;margin:0}}
a{{color:#1f45d4}}
</style></head><body><div class="wrap">
<h1>本轮体检</h1>
<p class="sub">生成时间 {data.get('generated_at','')} · <a href="index.html">回首页</a> · <a href="report.json">原始 JSON</a></p>
<div class="grid">
{''.join(f"<div class='kpi'><span>{k}</span><b>{_val(v)}</b></div>" for k, v in counter_pairs)}
</div>
<h2>阶段流水</h2>
<table><tr><th>时间</th><th>阶段</th><th>数字</th></tr>{stage_rows or "<tr><td colspan=3>无记录</td></tr>"}</table>
<h2>源证据等级</h2>
<table><tr><th>等级</th><th>地址数</th></tr>{tier_rows}</table>
<h2>探测失败原因（按唯一地址，全量）</h2>
<table><tr><th>原因</th><th>数量</th></tr>{reason_rows}</table>
<h2>本轮备注</h2>
<ul>{notes}</ul>
</div></body></html>"""
    (out / "report.html").write_text(html, encoding="utf-8")
    logger.info(f"🩺 本轮体检页已生成: {out / 'report.html'}")

