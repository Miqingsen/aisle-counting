#!/usr/bin/env bash
set -euo pipefail

BASE_DIR="/mnt/sdc/deepseek_vllm/fengshuisheng/others/aisle-proxy"
LOG_DIR="$BASE_DIR/logs"
mkdir -p "$LOG_DIR"

cd "$BASE_DIR"

export AUTODL_API_KEY="${AUTODL_API_KEY:-}"
export POLL_TIMEOUT_SECONDS="${POLL_TIMEOUT_SECONDS:-28800}"
export TEST_PUBLIC_VIDEO_BASE_URL="http://192.168.3.159:8000/videos"
export PROD_PUBLIC_VIDEO_BASE_URL="https://digital.farmmanager.cn/videos"

setsid /root/anaconda3/bin/python3 -m uvicorn proxy:app --host 0.0.0.0 --port 8000 \
  >> "$LOG_DIR/proxy.log" 2>&1 < /dev/null &

echo $! > "$BASE_DIR/proxy.pid"
echo "started pid=$(cat "$BASE_DIR/proxy.pid")"
