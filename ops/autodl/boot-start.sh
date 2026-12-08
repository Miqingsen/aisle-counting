#!/bin/bash
# AutoDL calls this in a detached process at container startup.
set -u
BASE=/root/autodl-tmp/number-of-aisle-points-stable/ops/autodl

# Data disks and the Python environment may appear after /etc/profile runs.
until [ -x /root/miniconda3/bin/supervisord ] &&
      [ -x /root/miniconda3/envs/YOLO/bin/python ] &&
      [ -x /root/autodl-tmp/srs/trunk/objs/srs ] &&
      [ -f "$BASE/supervisord.conf" ]; do
    sleep 5
done

mkdir -p "$BASE/logs"
while ! /bin/bash "$BASE/start-managed-services.sh" >>"$BASE/logs/boot.log" 2>&1; do
    sleep 5
done
