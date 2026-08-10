#!/usr/bin/env bash
set -euo pipefail
BASE_DIR="/mnt/sdc/deepseek_vllm/fengshuisheng/others/aisle-proxy"
PID_FILE="$BASE_DIR/proxy.pid"

if [[ -f "$PID_FILE" ]]; then
  kill "$(cat "$PID_FILE")" || true
  rm -f "$PID_FILE"
  echo "stopped"
else
  echo "pid file not found"
fi
