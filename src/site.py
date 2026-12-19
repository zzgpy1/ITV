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
        <div class="acts">{acts}</div>
        {extra}
      </article>"""


def _stat(num, label: str) -> str:
    return f'<div class="stat"><b>{num}</b><span>{label}</span></div>'


def _render(base: str, s: dict, has_logs: bool) -> str:
    """base 为空表示页面在仓库根，'../' 等由调用方决定"""
    m3u = f"{base}output/tv.m3u"
    txt = f"{base}output/tv.txt"
    region_page = f"{base}output/by-region/index.html"
    result_log = f"{base}output/result.txt"
    unmatch_log = f"{base}output/unmatch.txt"
    updated = s.get("updated", "")
    log_cards = ""
    if has_logs:
        log_cards = f"""
    <section class="sec">
      <p class="eyebrow">日志</p>
      <h2>结果记录</h2>
      <p class="lead">本轮摘要与未归类频道清单。</p>
      <div class="grid">
        {_card("本轮生成的频道数、覆盖缺口、源统计", "结果日志", "LOG", result_log)}
        {_card("未被 demo 收录 / 无法归类的频道名", "未匹配频道", "LOG", unmatch_log)}
      </div>
    </section>"""

    ip_sec = ""
    if s.get("ipv4_channels") or s.get("ipv6_channels"):
        v6note = "" if s.get("ipv6_verified", True) else " · 云端无 IPv6 网络，此表为未实测候选，客户端自行试播"
        ip_sec = f"""
  <section class="sec">
    <p class="eyebrow">分流</p>
    <h2>IPv4 / IPv6 分开订阅</h2>
    <p class="lead">按地址协议拆成两份，只有 v4 网络的设备用 IPv4 表，纯 IPv6 环境用 IPv6 表，少走一层转换、命中率更高。</p>
    <div class="grid">
      {_card("IPv4 地址专用，家用宽带 / 4G 通用", "IPv4 播放列表", "IPv4 M3U", f"{base}output/tv_ipv4.m3u",
             extra=f'<p class="detail">{s.get("ipv4_channels", 0)} 台 / {s.get("ipv4_entries", 0)} 条源，均已云端实测</p>')}
      {_card("IPv4 地址文本列表，影视仓 / DIYP 用", "IPv4 文本列表", "IPv4 TXT", f"{base}output/tv_ipv4.txt",
             extra=f'<p class="detail">{s.get("ipv4_channels", 0)} 台 / {s.get("ipv4_entries", 0)} 条源</p>')}
      {_card("IPv6 地址专用，教育网 / 家宽 IPv6 更省带宽", "IPv6 播放列表", "IPv6 M3U", f"{base}output/tv_ipv6.m3u",
             extra=f'<p class="detail">{s.get("ipv6_channels", 0)} 台 / {s.get("ipv6_entries", 0)} 条源{v6note}</p>')}
      {_card("IPv6 地址文本列表，影视仓 / DIYP 用", "IPv6 文本列表", "IPv6 TXT", f"{base}output/tv_ipv6.txt",
             extra=f'<p class="detail">{s.get("ipv6_channels", 0)} 台 / {s.get("ipv6_entries", 0)} 条源</p>')}
    </div>
  </section>"""

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{PAGE_TITLE} · 更新结果</title>
<style>
:root{{--ink:#0f172a;--sub:#64748b;--line:#e5e9f2;--blue:#1f45d4;--blue2:#2f6bf0;--bg:#f2f6fc;}}
*{{box-sizing:border-box}}
body{{margin:0;background:
 radial-gradient(900px 480px at 8% -10%,#dfe9ff 0,rgba(223,233,255,0) 70%),
 radial-gradient(760px 420px at 96% 4%,#e7e0ff 0,rgba(231,224,255,0) 70%),
 radial-gradient(700px 520px at 50% 108%,#dff5f1 0,rgba(223,245,241,0) 70%),
 #f6f8fd;
 color:var(--ink);
 font:15px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;
 -webkit-font-smoothing:antialiased;}}
.wrap{{max-width:1120px;margin:0 auto;padding:28px 20px 64px}}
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
.stats{{display:flex;flex-wrap:wrap;gap:38px;margin-top:26px;position:relative;z-index:1}}
.stat b{{display:block;font-size:26px;line-height:1.2}}
.stat span{{font-size:13px;opacity:.78}}
.sec{{margin-top:44px}}
.eyebrow{{margin:0;color:var(--blue2);font-size:13px;font-weight:700;letter-spacing:.6px;text-transform:uppercase}}
.sec h2{{margin:6px 0 6px;font-size:30px;letter-spacing:-.4px}}
.lead{{margin:0 0 18px;color:var(--sub)}}
.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(330px,1fr));gap:18px}}
.card{{background:#fff;border:1px solid var(--line);border-radius:18px;padding:20px 20px 18px;
 box-shadow:0 6px 18px rgba(15,23,42,.05);transition:transform .18s ease,box-shadow .18s ease,border-color .18s ease}}
.card:hover{{transform:translateY(-3px);border-color:#d6e0f5;box-shadow:0 16px 34px rgba(20,26,70,.11)}}
.card-hd{{display:flex;align-items:center;justify-content:space-between;gap:12px}}
.card-hd h3{{margin:0;font-size:18px}}
.badge{{background:#eef2ff;color:#3b4fd8;font-size:12px;font-weight:700;
 padding:4px 10px;border-radius:999px;letter-spacing:.5px}}
.hint{{margin:8px 0 12px;color:var(--sub);font-size:13px}}
.addr{{background:#f6f8fd;border:1px solid var(--line);border-radius:12px;padding:10px 12px;
 overflow:auto;white-space:nowrap}}
.addr code{{font-size:13px;color:#334155}}
.acts{{display:flex;flex-wrap:wrap;gap:10px;margin-top:14px}}
.btn{{appearance:none;border:1px solid var(--line);background:#fff;color:var(--ink);
 border-radius:11px;padding:9px 14px;font-size:13.5px;cursor:pointer;text-decoration:none;
 display:inline-flex;align-items:center;gap:6px}}
.btn:hover{{border-color:#c7d3ee}}
.btn.ghost{{background:#f6f8fd}}
.btn.primary{{background:var(--blue);border-color:var(--blue);color:#fff;font-weight:600}}
.btn.primary:hover{{background:#1a3cbb}}
.detail{{margin:14px 0 0;color:var(--sub);font-size:13px}}
.detail a{{color:var(--blue);text-decoration:none}}
footer{{margin-top:46px;padding-top:18px;border-top:1px solid var(--line);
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
@media (max-width:640px){{.hero h1{{font-size:32px}}.stats{{gap:24px}}.wrap{{padding:16px 14px 48px}}}}
</style>
</head>
<body>
<div class="wrap">
  <section class="hero">
    <div class="brand"><span class="logo">⚡</span>{PAGE_TITLE}</div>
    <h1>更新结果</h1>
    <p>复制在线订阅地址，或预览并下载本次生成的文件。</p>
    <div class="stats">
      {_stat(s.get("channels", 0), "频道")}
      {_stat(s.get("entries", 0), "可用源")}
      {_stat(s.get("regions", 0), "分省包")}
      {_stat(updated, "生成时间")}
    </div>
  </section>

  <section class="sec">
    <p class="eyebrow">结果</p>
    <h2>完整结果</h2>
    <p class="lead">只包含云端实测通过的频道，每台可带多条备用源；央视 {s.get("cctv", 0)}/18、卫视 {s.get("satellite", 0)}/34。</p>
    <div class="grid">
      {_card("通用订阅格式，VLC / 电视端播放器通用", "完整播放列表", "M3U", m3u)}
      {_card("一行一台，兼容影视仓 / DIYP 等客户端", "完整文本列表", "TXT", txt)}
    </div>
  </section>
{ip_sec}

  <section class="sec">
    <p class="eyebrow">分省</p>
    <h2>分省订阅</h2>
    <p class="lead">运营商内网地址按「省份 + 宽带」分发：完整包 = 全部全网频道 + 本省专属频道，选自己那一省即可。</p>
    <div class="grid">
      {_card("自动识别所在省份并高亮推荐", "分省选择页", "HTML", region_page, kind="page",
             extra=f'<p class="detail">共 {s.get("regions", 0)} 个省-运营商包，本地专属频道 {s.get("region_channels", 0)} 台。</p>')}
      {_card("机器可读的包清单（省 / 运营商 / 台数）", "分省索引", "JSON", f"{base}output/by-region/index.json")}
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
        f"卫视覆盖：{s.get('satellite')}/34",
        f"分省包：{s.get('regions')} 个（本地专属频道 {s.get('region_channels')} 台）",
        "",
        "## 分类明细",
    ]
    lines += [f"- {cat}: {n}" for cat, n in per_cat]
    lines += ["", "## 说明", "- 主列表只放云端实测通过的地址；运营商内网地址见 output/by-region/。",
              "- 连续 8 次失败的地址判定永久失效，不再参与测速。"]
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


def build_site(categorized: Dict[str, List[Dict]]) -> None:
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
    from src.constants import PROVINCES
    sat_have = sum(1 for p in PROVINCES if re.search(rf'{p}\s*卫视|{p}\s*TV', blob, re.IGNORECASE))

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
        "regions": regions,
        "region_channels": region_channels,
    }

    ip_stats = out / "ip_stats.json"
    if ip_stats.exists():
        try:
            s.update(json.loads(ip_stats.read_text(encoding="utf-8")))
        except Exception:
            pass

    _write_logs(categorized, s)

    root_page = _render("", s, has_logs=True)
    out_page = _render("../", s, has_logs=True)
    try:
        (Path(__file__).resolve().parent.parent / "index.html").write_text(root_page, encoding="utf-8")
    except Exception as e:
        logger.warning(f"根目录首页写入失败: {e}")
    (out / "index.html").write_text(out_page, encoding="utf-8")
    logger.info(f"🖥️ 站点首页已生成：{channels} 台 / {entries} 源 / {regions} 个分省包")
