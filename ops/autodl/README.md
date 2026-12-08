# AutoDL 后台与开机自启

当前运行目录为 `/root/autodl-tmp/number-of-aisle-points-stable`。独立 Supervisor 托管 API（6006）与预览 SRS（1935、6008），进程退出自动重启，SSH 断开不会停止。不要同时运行旧的 `run_service.sh`，也不要同时启动另一个项目副本占用这些端口。

AutoDL 容器没有运行 systemd。已核对本机 PID 1 的启动脚本，它会先执行 `/etc/profile`。`/etc/profile.d/aisle-autostart.sh` 仅在 PID 1 启动时异步调用 `boot-start.sh`，等待磁盘和环境就绪后拉起 Supervisor。另将 `/etc/autodl.sh` 注册到 AutoDL 的用户启动入口；两个入口由同一个文件锁防止重复启动。

```bash
# 状态
sudo /root/miniconda3/bin/supervisorctl -c /root/autodl-tmp/number-of-aisle-points-stable/ops/autodl/supervisord.conf status
# 仅重启 API
sudo /root/miniconda3/bin/supervisorctl -c /root/autodl-tmp/number-of-aisle-points-stable/ops/autodl/supervisord.conf restart aisle-api
# 仅重启预览服务（会断开当前观看连接）
sudo /root/miniconda3/bin/supervisorctl -c /root/autodl-tmp/number-of-aisle-points-stable/ops/autodl/supervisord.conf restart aisle-srs
# 手动启动守护器（幂等）
sudo bash /root/autodl-tmp/number-of-aisle-points-stable/ops/autodl/start-managed-services.sh
```

API 日志为 `logs/service.log`，SRS 日志为 `/root/autodl-tmp/srs/srs.log`，守护器与开机日志位于本目录的 `logs/`。日志自动轮转。

服务器或容器关闭期间不能计算。重新开机后自动恢复服务入口，内存中的未完成任务不会自动续跑，需要重新提交。只有服务器启动、磁盘与运行环境就绪后才能拉起服务。更换容器镜像或清理系统盘后，需要重新安装两个 `/etc/` 启动文件。
