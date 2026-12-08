#!/usr/bin/env bash

set -u
cd "$(dirname "$(readlink -f "$0")")"

PYTHON="/root/miniconda3/envs/YOLO/bin/python"
LOG_FILE="logs/service.log"
mkdir -p "$(dirname "$LOG_FILE")"

echo "[$(date '+%F %T')] supervisor started (pid $$)" >> "$LOG_FILE"

while true; do
    echo "[$(date '+%F %T')] starting service" >> "$LOG_FILE"
    "$PYTHON" -m service.app >> "$LOG_FILE" 2>&1
    status=$?
    echo "[$(date '+%F %T')] service exited with status $status; restarting in 3s" >> "$LOG_FILE"
    sleep 3
done
