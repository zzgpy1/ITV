# -*- coding: utf-8 -*-
"""本地代理：给播放器一个干净的地址，替它带 UA / Referer，并把 m3u8 里的 URI 全部接回代理"""
from __future__ import annotations

import base64
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urljoin, urlparse, parse_qs, quote

import requests

from .config import Settings

EXT_RE = re.compile(r'URI="([^"]+)"')
# 明显是纯音频的源：播出来只有声音没画面，列表里别挑它
AUDIO_URL_RE = re.compile(
    r"(/audio/|/audio_|/audio-|audioonly|audio_only|/mp3/|\\.mp3|\\.aac|\\.m4a|\\.flac)", re.I)


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    # Windows 上开着 reuse 会让第二个实例也绑上同一端口，请求串到旧进程上去
    allow_reuse_address = False


def b64e(s: str) -> str:
    return base64.urlsafe_b64encode(s.encode("utf-8")).decode("ascii").rstrip("=")


def b64d(s: str) -> str:
    pad = "=" * (-len(s) % 4)
    return base64.urlsafe_b64decode((s + pad).encode("ascii")).decode("utf-8", "ignore")


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "ITVDesktopProxy/1.0"

    def log_message(self, fmt, *args):  # 静音
        pass

    # ---------- 工具 ----------
    @property
    def cfg(self) -> Settings:
        return self.server.cfg  # type: ignore[attr-defined]

    @property
    def owner(self):
        return self.server.owner  # type: ignore[attr-defined]

    def _proxy_abs(self, target: str) -> str:
        port = self.server.server_address[1]  # type: ignore[attr-defined]
        return f"http://127.0.0.1:{port}/play?u={b64e(target)}"

    def _build_playlist(self, kind: str = "m3u") -> bytes | None:
        """把当前源库里每个有可用源的台挑最好的一条，拼成播放器能直接加载的播放列表"""
        prov = getattr(self.owner, "cat_provider", None)
        cat = prov() if prov else None
        if cat is None:
            return None
        chans = [c for c in cat.channels.values() if c.ok_count]
        ordp = getattr(self.owner, "order_provider", None)
        order = ordp() if ordp else None
        if order is not None:
            chans.sort(key=lambda c: (order.sort_key(c.name, c.group),
                                      order.group_rank(c.group)))
        else:
            chans.sort(key=lambda c: (c.group, c.name))
        lines = ["#EXTM3U"]
        for ch in chans:
            allok = [s for s in ch.sources if s.status == "ok"]
            ok = [s for s in allok if not AUDIO_URL_RE.search(s.url)] or allok
            if not ok:
                continue
            # 码率封顶：测速偶尔飙到几十 M 是假值，不能让这种源霸榜
            best = max(ok, key=lambda s: min(float(s.kbps or 0), 20000.0))
            # HLS 直接给原始地址，播放器自己按需取分片；
            # 走本地代理的话一片一片转，直播跟不动，就会出现有声音没画面
            addr = best.url if best.is_hls else self._proxy_abs(best.url)
            if kind == "txt":
                lines.append(f"{ch.name},{addr}")
            else:
                lines.append(f'#EXTINF:-1 tvg-id="{ch.tvg_id}" '
                             f'group-title="{ch.group}",{ch.name}')
                lines.append(addr)
        return ("\n".join(lines) + "\n").encode("utf-8")

    def _rewrite_m3u8(self, text: str, base: str) -> str:
        out = []
        for line in text.splitlines():
            s = line.strip()
            if not s:
                out.append(line)
                continue
            if s.startswith("#"):
                def _rep(m):
                    u = urljoin(base, m.group(1))
                    return f'URI="{self._proxy_abs(u)}"'
                out.append(EXT_RE.sub(_rep, line))
            else:
                out.append(self._proxy_abs(urljoin(base, s)))
        return "\n".join(out)

    # ---------- GET ----------
    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path in ("/", "/index.html"):
            port = self.server.server_address[1]  # type: ignore[attr-defined]
            body = ("<!doctype html><meta charset=utf-8>"
                    "<h3>ITV 桌面代理在跑</h3>"
                    f"<p>全部频道播放列表：<code>http://127.0.0.1:{port}/list.m3u</code></p>"
                    "<p>单条源代理：<code>/play?u=&lt;base64url&gt;</code></p>"
                    "<p>列表里 HLS 源是原始地址（播放器自己取分片，跟得上直播），"
                    "直连 TS 源走本机代理补 UA/Referer。</p>"
                    "<p>把播放列表地址贴到播放器的「打开网络串流」里，"
                    "就能一个地址切全部频道。</p>").encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if parsed.path in ("/list.m3u", "/list", "/list.txt"):
            kind = "txt" if parsed.path == "/list.txt" else "m3u"
            data = self._build_playlist(kind)
            if data is None:
                self.send_error(503, "源库还没加载")
                return
            self.send_response(200)
            self.send_header("Content-Type",
                             "text/plain; charset=utf-8" if kind == "txt"
                             else "application/vnd.apple.mpegurl")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(data)
            return
        if parsed.path == "/health":
            body = b"ok"
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(body)
            return
        if parsed.path != "/play":
            self.send_error(404)
            return

        qs = parse_qs(parsed.query)
        u = (qs.get("u") or [""])[0]
        if not u:
            self.send_error(400, "missing u")
            return
        try:
            target = b64d(u)
        except Exception:
            target = quote(u, safe=":/?&=%")

        req_headers = {"User-Agent": self.cfg.proxy_ua, "Accept": "*/*"}
        m = re.match(r"(https?://[^/]+)", target)
        if m:
            req_headers["Referer"] = m.group(1) + "/"
        rng = self.headers.get("Range")
        if rng:
            req_headers["Range"] = rng

        try:
            up = requests.get(target, headers=req_headers, stream=True,
                              timeout=(8, 20), allow_redirects=True)
        except Exception as e:
            self.send_error(502, f"upstream error: {type(e).__name__}")
            return

        ct = (up.headers.get("Content-Type") or "").lower()
        is_m3u8 = "mpegurl" in ct or target.lower().split("?")[0].endswith(".m3u8")

        peek = b""
        if is_m3u8:
            try:
                body = up.content
                text = body.decode("utf-8", "ignore")
                if text.lstrip().startswith("#EXTM3U"):
                    new = self._rewrite_m3u8(text, up.url or target)
                    data = new.encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/vnd.apple.mpegurl")
                    self.send_header("Content-Length", str(len(data)))
                    self.send_header("Access-Control-Allow-Origin", "*")
                    self.end_headers()
                    self.wfile.write(data)
                    up.close()
                    return
                peek = body
            except Exception as e:
                self.send_error(502, f"read error: {type(e).__name__}")
                up.close()
                return

        # 普通流：透传
        self.send_response(up.status_code)
        for k in ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges"):
            if k in up.headers:
                self.send_header(k, up.headers[k])
        self.send_header("Access-Control-Allow-Origin", "*")
        if "Content-Length" not in up.headers:
            self.send_header("Connection", "close")
        self.end_headers()
        try:
            if peek:
                self.wfile.write(peek)
            for chunk in up.iter_content(64 * 1024):
                if chunk:
                    self.wfile.write(chunk)
        except Exception:
            pass
        finally:
            up.close()

    def do_HEAD(self):
        self.do_GET()


class ProxyServer:
    def __init__(self, settings: Settings):
        self.cfg = settings
        self.httpd: ThreadingHTTPServer | None = None
        self.thread: threading.Thread | None = None
        self.port = settings.proxy_port
        # 由界面注入：返回当前源库和频道顺序，用来生成 /list.m3u
        self.cat_provider = None     # callable -> Catalog
        self.order_provider = None   # callable -> ChannelOrder

    def start(self) -> tuple[bool, str]:
        if self.httpd:
            return True, f"已在运行 127.0.0.1:{self.port}"
        for port in range(self.cfg.proxy_port, self.cfg.proxy_port + 12):
            try:
                httpd = _Server(("127.0.0.1", port), _Handler)
                httpd.cfg = self.cfg          # type: ignore[attr-defined]
                httpd.owner = self            # type: ignore[attr-defined]
                self.httpd = httpd
                self.port = port
                self.thread = threading.Thread(target=httpd.serve_forever, daemon=True)
                self.thread.start()
                return True, f"代理已启动 127.0.0.1:{port}"
            except OSError:
                continue
        return False, "端口全被占用，代理启不来"

    def stop(self) -> None:
        if self.httpd:
            try:
                self.httpd.shutdown()
                self.httpd.server_close()
            except Exception:
                pass
            self.httpd = None

    @property
    def running(self) -> bool:
        return self.httpd is not None

    def play_url(self, url: str) -> str:
        return f"http://127.0.0.1:{self.port}/play?u={b64e(url)}"

    def playlist_url(self, kind: str = "m3u") -> str:
        name = "list.txt" if kind == "txt" else "list.m3u"
        return f"http://127.0.0.1:{self.port}/{name}"
