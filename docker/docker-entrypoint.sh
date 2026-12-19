#!/bin/sh
set -e

# 一次采集跑完即退出，适合 NAS 计划任务 / cron 反复 docker start
# 若要常驻循环，把下面这行改成 while true; do python -m src.run; sleep 21600; done

# 外部挂了空 config 目录时，用镜像内置底稿补齐缺失文件（不覆盖已有文件）
if [ -d /app/config ] && [ -d /app/.config_default ]; then
  for f in /app/.config_default/*; do
    [ -e "$f" ] || continue
    b=$(basename "$f")
    if [ ! -e "/app/config/$b" ]; then
      echo "⚙️  补齐缺失配置: $b"
      cp -a "$f" "/app/config/$b"
    fi
  done
fi

echo "🚀 Starting IPTV collection..."
set +e
python -m src.run
code=$?
set -e

# 输出为空通常意味着这一轮全是兜底/异常，用非 0 退出让计划任务能感知
if [ ! -s /app/output/tv.m3u ]; then
  echo "⚠️ 本轮没有生成 tv.m3u，按失败退出"
  exit 2
fi

echo "✅ Collection completed. Exiting."
exit $code
