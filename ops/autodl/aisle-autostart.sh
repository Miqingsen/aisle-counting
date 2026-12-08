# AutoDL's PID 1 sources /etc/profile before launching its bundled supervisor.
# Restrict this hook to boot; opening a login shell must not start another service.
if [ "$$" = "1" ]; then
    /bin/bash -c 'until [ -r /root/autodl-tmp/number-of-aisle-points-stable/ops/autodl/boot-start.sh ]; do sleep 5; done; exec /bin/bash /root/autodl-tmp/number-of-aisle-points-stable/ops/autodl/boot-start.sh' </dev/null >/dev/null 2>&1 &
fi
