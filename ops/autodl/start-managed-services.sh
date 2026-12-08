#!/bin/bash
set -euo pipefail

BASE=/root/autodl-tmp/number-of-aisle-points-stable/ops/autodl
CONFIG="$BASE/supervisord.conf"

if [ "$(id -u)" -ne 0 ]; then
    echo "Run with sudo: sudo bash $BASE/start-managed-services.sh" >&2
    exit 1
fi

mkdir -p "$BASE/run" "$BASE/logs"
exec 9>"$BASE/run/start.lock"
flock -w 20 9

if /root/miniconda3/bin/supervisorctl -c "$CONFIG" pid >/dev/null 2>&1; then
    /root/miniconda3/bin/supervisorctl -c "$CONFIG" status 9>&-
    exit 0
fi

/root/miniconda3/bin/supervisord -c "$CONFIG" 9>&-
