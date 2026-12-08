#!/bin/bash
# Compatibility with AutoDL's customer.cmd.sh startup hook.
nohup /bin/bash /root/autodl-tmp/number-of-aisle-points-stable/ops/autodl/boot-start.sh </dev/null >/dev/null 2>&1 &
