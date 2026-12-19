FROM python:3.10-slim

# 设置工作目录
WORKDIR /app

# 中文环境 + 日志即时输出（不做这两个，docker logs 要等跑完才出，时区还偏 8 小时）
ENV PYTHONUNBUFFERED=1 \
    PYTHONIOENCODING=utf-8 \
    TZ=Asia/Shanghai \
    LANG=C.UTF-8 \
    DEBIAN_FRONTEND=noninteractive

# 安装系统依赖（ffmpeg/ffprobe 用于深度验证与流畅度闸门）
RUN apt-get update && \
    apt-get install -y --no-install-recommends ffmpeg tzdata && \
    ln -snf /usr/share/zoneinfo/$TZ /etc/localtime && echo $TZ > /etc/timezone && \
    apt-get clean && \
    rm -rf /var/lib/apt/lists/*

# 复制依赖文件并安装 Python 包
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# 复制项目源码（data/output 由挂载提供，运行时生成）
COPY src/ ./src/
COPY config/ ./config/

# 内置配置留一份底稿：外部挂载的 config 目录若为空，入口脚本会从这里补齐，
# 避免 config.yaml / demo.txt / alias.txt 丢失后静默退化成默认配置
RUN mkdir -p data output && cp -a config /app/.config_default

# 复制入口脚本并设置执行权限
COPY docker/docker-entrypoint.sh /usr/local/bin/
RUN chmod +x /usr/local/bin/docker-entrypoint.sh

# 只是默认值，实际以挂载的 config/config.yaml 为准，可用 -e 覆盖
ENV AUTONOMOUS_MODE=true \
    FFMPEG_ENABLE=true \
    MAX_WORKERS=8

# 本镜像只做一次性采集跑批，不提供服务端口；结果写到 /app/output
# 如需常驻服务请另加 nginx/静态文件服务，不要在此声明 EXPOSE 造成误解

# 入口点
ENTRYPOINT ["docker-entrypoint.sh"]
