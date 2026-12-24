import asyncio
import subprocess
import json
from src.config_loader import config
from src.logger import logger
from src.database import get_db_cache
from src.http_client import HttpClient

_ffprobe_available = None

async def check_ffprobe():
    global _ffprobe_available
    if _ffprobe_available is not None:
        return _ffprobe_available
    try:
        proc = await asyncio.create_subprocess_exec("ffprobe", "-version", stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        await proc.wait()
        _ffprobe_available = (proc.returncode == 0)
        return _ffprobe_available
    except Exception:
        _ffprobe_available = False
        return False

def _parse_fps(raw) -> float:
    """ffprobe 的帧率是 '25/1' 这种分数形式，0/0 表示没探到"""
    try:
        s = str(raw or "").strip()
        if "/" in s:
            num, den = s.split("/", 1)
            num_f, den_f = float(num), float(den)
            if den_f <= 0 or num_f <= 0:
                return 0.0
            return round(num_f / den_f, 3)
        v = float(s)
        return round(v, 3) if v > 0 else 0.0
    except Exception:
        return 0.0


async def validate_with_ffprobe(url: str, timeout: int) -> dict:
    cmd = ["ffprobe", "-v", "quiet", "-print_format", "json", "-show_streams",
           "-analyzeduration", "5000000", "-probesize", "5000000", url]
    empty = {"valid": False, "has_video": False, "video_codec": "", "width": 0, "height": 0, "fps": 0.0}
    try:
        proc = await asyncio.create_subprocess_exec(*cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except asyncio.TimeoutError:
            # wait_for 只会取消等待，子进程还在跑：不 kill 就会在一轮里攒下几百个僵尸 ffprobe
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            await proc.wait()
            return empty
        if proc.returncode != 0:
            return empty
        data = json.loads(stdout.decode())
        streams = data.get("streams", [])
        has_video = False
        video_codec = ""
        width = height = 0
        fps = 0.0
        for s in streams:
            if s.get("codec_type") == "video":
                has_video = True
                video_codec = s.get("codec_name", "").lower()
                try:
                    width = int(s.get("width") or 0)
                    height = int(s.get("height") or 0)
                except Exception:
                    width = height = 0
                fps = _parse_fps(s.get("avg_frame_rate") or s.get("r_frame_rate"))
                break
        return {"valid": has_video, "has_video": has_video, "video_codec": video_codec,
                "width": width, "height": height, "fps": fps}
    except Exception:
        return empty

async def quick_http_check(url: str, timeout: int = 3) -> bool:
    try:
        async with HttpClient.probe_session() as session:
            # 用 Range GET 代替 HEAD：不少直播服务器直接拒绝 HEAD（403/405/400），
            # 用它做前置判断会把好源错送进 ffprobe 白跑一遍
            async with session.get(url, timeout=timeout, allow_redirects=True,
                                   headers={"Range": "bytes=0-1023"}) as resp:
                if resp.status not in (200, 206): return False
                ct = resp.headers.get("content-type", "").lower()
                # 很多直播源返回 octet-stream / mp2t / text/plain（HLS 播放列表常是 text/plain），
                # 只认 video/mpegurl 会把大量合法源误送进 ffprobe 深度验证，海外 runner 上必然失败。
                return any(x in ct for x in [
                    "video", "mpegurl", "x-mpegurl", "application/vnd.apple.mpegurl",
                    "octet-stream", "mp2t", "text/plain", "audio/mpeg",
                ])
    except Exception:
        return False

def _apply_probe(ch: dict, d: dict) -> None:
    """把探测结果（编码/分辨率/帧率）写回频道对象"""
    if not d:
        return
    ch["video_codec"] = d.get("video_codec", "") or ch.get("video_codec", "")
    w = int(d.get("width") or 0)
    h = int(d.get("height") or 0)
    if w > 0 and h > 0:
        ch["width"] = w
        ch["height"] = h
    fps = d.get("fps") or 0
    if fps:
        ch["fps"] = float(fps)


async def validate_batch(channels: list) -> list:
    if config.ffmpeg_mode == "off" or not config.ffmpeg_enable:
        logger.info("⚙️ ffmpeg 深度验证已禁用")
        return channels
    if not await check_ffprobe():
        logger.warning("⚠️ ffprobe 不可用，跳过深度验证")
        return channels

    db = await get_db_cache()
    cached_valid = []
    need_validate = []

    # 预检查必须并发：原来逐个 HEAD 最多 2 秒，1900 个频道会把整个任务拖到超时
    pre_sem = asyncio.Semaphore(config.max_workers)

    async def precheck(ch):
        cached = await db.get_cached_probe_result(ch["url"])
        if cached:
            if cached.get("valid"):
                _apply_probe(ch, cached)
                return "cached", ch
            return "invalid", None
        # 快速HTTP检查（只作为本轮通过的临时标记，不写入 ffprobe 缓存，
        # 否则一次 HEAD 就会让该源 7 天内跳过真正的深度验证）
        async with pre_sem:
            ok = await quick_http_check(ch["url"], timeout=2)
        if ok:
            ch["video_codec"] = "http_ok"
            return "http", ch
        return "need", ch

    pairs = await asyncio.gather(*[precheck(ch) for ch in channels])
    for kind, ch in pairs:
        if kind == "cached":
            cached_valid.append(ch)
        elif kind == "http":
            # 只回了 200 的地址（video_codec=http_ok）也送进去探一次：
            # 否则它们永远没有 width/height/fps，tv.m3u 里就永远没有清晰度。
            # 探到就补上；探不到也不丢台（见 validate_one 的兜底）。
            if config.get("probe_http_ok", True):
                need_validate.append(ch)
            else:
                cached_valid.append(ch)
        elif kind == "need":
            need_validate.append(ch)

    logger.info(f"🔍 ffmpeg 深度验证: {len(need_validate)} 个需验证，{len(cached_valid)} 个来自缓存/HTTP"
                f"（缓存只说明编码信息，不算本轮实测证据）")

    if config.ffmpeg_mode == "quick":
        return cached_valid + need_validate  # 不深度验证，直接返回

    # 深度模式：ffprobe 是 CPU 密集的，并发数不能跟着测速的 max_workers 走。
    # 4 核 ARM 上开 12~24 路 ffprobe 会互相抢 CPU，大批本来能播的流被判超时，
    # 而这些"失败"一旦写进 7 天缓存，下一轮连测都不测——整台就凭空消失了。
    ff_workers = min(int(config.max_workers), 8)
    semaphore = asyncio.Semaphore(ff_workers)

    async def validate_one(ch):
        async with semaphore:
            timeout = int(config.get("probe_timeout", config.timeout))
            if ch.get("video_codec") == "http_ok":
                # 这类地址 HTTP 已经通了，探测只为拿清晰度，不需要那么长的耐心
                timeout = min(timeout, int(config.get("probe_http_ok_timeout", 8)))
            result = await validate_with_ffprobe(ch["url"], timeout)
            if result.get("valid"):
                _apply_probe(ch, result)
                await db.save_probe_result(ch["url"], result)
                return ch
            # 同一条地址若本来就是 http_ok，探测失败只是"没拿到分辨率"，不判死
            if ch.get("video_codec") == "http_ok":
                return ch
            # 只缓存"通过"，不缓存"失败"：失败可能是这台机器此刻的负载/网络抖动，
            # 不该在 7 天里把这个地址永久判死。代价是每轮多探几条，远比丢台划算。
            return None

    tasks = [validate_one(ch) for ch in need_validate]
    results = await asyncio.gather(*tasks)
    valid_need = [r for r in results if r is not None]
    valid = cached_valid + valid_need
    resolved = sum(1 for ch in valid if int(ch.get("height") or 0) > 0)
    logger.info(f"✅ ffmpeg 验证完成: 通过 {len(valid)}/{len(channels)} 个频道"
                f"（其中 {resolved} 条拿到分辨率/帧率）")
    return valid
