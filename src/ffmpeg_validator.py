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

async def validate_with_ffprobe(url: str, timeout: int) -> dict:
    cmd = ["ffprobe", "-v", "quiet", "-print_format", "json", "-show_streams",
           "-analyzeduration", "5000000", "-probesize", "5000000", url]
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
            return {"valid": False, "has_video": False, "video_codec": ""}
        if proc.returncode != 0:
            return {"valid": False, "has_video": False, "video_codec": ""}
        data = json.loads(stdout.decode())
        streams = data.get("streams", [])
        has_video = False
        video_codec = ""
        for s in streams:
            if s.get("codec_type") == "video":
                has_video = True
                video_codec = s.get("codec_name", "").lower()
                break
        return {"valid": has_video, "has_video": has_video, "video_codec": video_codec}
    except Exception:
        return {"valid": False, "has_video": False, "video_codec": ""}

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
                ch["video_codec"] = cached.get("video_codec", "")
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
        if kind in ("cached", "http"):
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
            result = await validate_with_ffprobe(ch["url"], int(config.get("probe_timeout", config.timeout)))
            if result.get("valid"):
                ch["video_codec"] = result.get("video_codec", "")
                await db.save_probe_result(ch["url"], result)
                return ch
            # 只缓存"通过"，不缓存"失败"：失败可能是这台机器此刻的负载/网络抖动，
            # 不该在 7 天里把这个地址永久判死。代价是每轮多探几条，远比丢台划算。
            return None

    tasks = [validate_one(ch) for ch in need_validate]
    results = await asyncio.gather(*tasks)
    valid_need = [r for r in results if r is not None]
    valid = cached_valid + valid_need
    logger.info(f"✅ ffmpeg 验证完成: 通过 {len(valid)}/{len(channels)} 个频道")
    return valid
