# aisle-proxy：公司侧过道点数代理

本目录是公司服务器侧代理，和根目录的 AutoDL 推理服务属于同一业务仓库，但两者需要分别启动、分别配置运行环境。

## 目录职责

```text
数字养殖平台
  -> aisle-proxy（公司服务器，端口 8000）
  -> AutoDL FastAPI（端口 6006）
  -> RTX 4090 推理
```

`aisle-proxy` 负责平台协议适配、历史视频缓存/上传、实时 FFmpeg 中继、进度轮询、结果视频镜像和平台回调；AutoDL 负责推理、结果视频生成和受保护的任务清理接口。

进度查询遇到连接、超时、HTTP 错误或无效响应时，会按轮询间隔指数退避重试（最长间隔 30 秒），恢复成功后重置重试间隔。查询失败期间保留实时转流；只有确认任务完成/失败，或达到 `POLL_TIMEOUT_SECONDS` 总监控时限（默认 28800 秒，即 8 小时），才清理转流。监控意外退出或被取消时也保留转流和任务元数据，需人工检查，避免误停仍在推理的任务。

公司端若已显式设置 `POLL_TIMEOUT_SECONDS=21600`，需改为 `POLL_TIMEOUT_SECONDS=28800`；环境变量优先于代码和启动脚本默认值。同步代码后重启公司端代理，在启动日志中确认 `poll_timeout_s=28800.0`。

回归验证：`python -m unittest discover -s aisle-proxy/tests -p "test_*.py"`（不请求真实服务或发送平台回调）。

故障日志字段、公司端采集要求、部署版本核对与验收方法见 [实时任务日志交接](LOGGING.md)。

本目录不应提交 `.env`、Token、摄像头凭据、视频缓存、日志或运行 PID。运行时目录已由 `.gitignore` 排除。

## 一、服务说明

过道点数服务用于处理猪舍过道的实时点数和历史视频点数。

整体链路：

```text
数字养殖平台
  -> 公司服务器 aisle-proxy
  -> AutoDL GPU 服务
  -> 返回预览地址、计数结果和结果视频
```

公司服务器负责接收平台请求、转发任务、回调平台和保存视频；AutoDL 服务器负责模型推理和点数计算。

实时流不再由 AutoDL 直接拉摄像头 RTSP。当前做法是公司服务器就近拉摄像头流，整理成 HTTP-FLV 后通过隧道提供给 AutoDL，AutoDL 只负责读取 `streamUrl` 并做算法处理。

## 二、平台接入地址

平台统一访问公司服务器：

```text
http://192.168.3.159:8000
```

常用接口：

```text
健康检查：
GET /health

视频目录容量：
GET /storage
GET /storage/summary

实时点数：
POST /api/v1/video/realtime/process

历史点数：
POST /api/v1/history/process

任务进度：
GET /api/v1/progress/tasks/progress/all
GET /api/v1/progress/{taskId}
```

结果视频地址按环境区分：

```text
测试环境：
http://192.168.3.159:8000/videos/{filename}.mp4

正式环境：
https://digital.farmmanager.cn/videos/{filename}.mp4
```

## 三、实时点数

实时点数流程：

```text
平台提交实时任务
  -> aisle-proxy 启动该任务对应的 FFmpeg
  -> 公司 FFmpeg 拉取摄像头 RTSP
  -> FFmpeg 推送到公司服务器 SRS
  -> 公司 SRS 输出 HTTP-FLV
  -> SSH 反向隧道把 HTTP-FLV 暴露给 AutoDL
  -> aisle-proxy 向 AutoDL 提交任务并注入 streamUrl
  -> AutoDL 读取 streamUrl，进行 GPU 推理和点数
  -> 返回实时预览地址
  -> 任务完成后返回计数结果和结果视频
```

公司服务器实时流中继：

```text
摄像头 RTSP
  -> 公司 FFmpeg
  -> rtmp://127.0.0.1:1935/live/task_{taskId}
  -> 公司 SRS
  -> http://127.0.0.1:8080/live/task_{taskId}.flv
```

SSH 反向隧道提供给 AutoDL 的地址：

```text
http://127.0.0.1:8018/live/task_{taskId}.flv
```

`aisle-proxy` 提交给 AutoDL 时会额外加入：

```json
{
  "streamUrl": "http://127.0.0.1:8018/live/task_{taskId}.flv"
}
```

AutoDL 侧处理规则：

```text
传入 streamUrl：直接读取该 HTTP-FLV 流
未传 streamUrl：兼容原逻辑，按 streamIp、streamPort、username、password 拼 RTSP
```

当前公司 FFmpeg 中继模式：

```text
REALTIME_RELAY_CODEC=copy
```

即公司服务器只做封装转换，不重编码，CPU 占用较低。若后续出现 AutoDL 解码失败或花屏，可切回 x264 重编码模式。

实时预览地址示例：

```text
https://uu484166-h9by-7d274332.bjb2.seetacloud.com:8443/live/{taskId}.flv
```

已验证实时任务：

```text
taskId：35、36
结果视频：
https://digital.farmmanager.cn/videos/35_task_35_realtime_count.mp4
https://digital.farmmanager.cn/videos/36_task_36_realtime_count.mp4
状态：完成
```

## 四、历史点数

历史点数流程：

```text
平台提交历史视频地址
  -> aisle-proxy 下载历史视频
  -> aisle-proxy 上传到 AutoDL
  -> AutoDL GPU 推理和点数
  -> 任务完成后返回计数结果和结果视频
```

历史视频地址要求：

```text
公司服务器必须能访问该 videoUrl
```

历史任务完成回调会额外带回原始历史视频文件名：

```json
{
  "historyMvName": "18_20260804110000_20260804110500.mp4"
}
```

字段来源：

```text
优先使用平台提交的 historyMvName。
如果平台未提交，则 aisle-proxy 从原始 videoUrl 路径中提取文件名。
```

已验证可访问的视频地址格式：

```text
测试环境：
http://192.168.2.199:18888/hkvideos/{taskId}_{startTime}_{endTime}.mp4

正式环境：
http://192.168.2.191:18888/hkvideos/{taskId}_{startTime}_{endTime}.mp4
```

示例：

```text
测试环境：
http://192.168.2.199:18888/hkvideos/366_20260804090000_20260804090500.mp4

正式环境：
http://192.168.2.191:18888/hkvideos/25_20260805020000_20260805020500.mp4
```

已验证历史任务：

```text
测试环境：
taskId：366
结果视频：http://192.168.3.159:8000/videos/366_5f32bd4de30641e2bbce84ec3a271f45_count.mp4
状态：完成

正式环境：
taskId：22
结果视频：https://digital.farmmanager.cn/videos/22_d775933c906c47a997d662da13b843fe_count.mp4
状态：完成，可播放
```

历史视频和结果视频会保存在公司服务器数据盘：

```text
历史源视频缓存：
/mnt/sdc/deepseek_vllm/fengshuisheng/others/aisle-proxy/video-cache

点数结果视频：
/mnt/sdc/deepseek_vllm/fengshuisheng/others/aisle-proxy/result-videos
```

历史/实时任务结果视频回传成功后，会自动调用 AutoDL 清理接口，删除对应任务的：

```text
- 原始上传视频
- 历史任务目录
- 结果视频
```

清理接口与业务接口统一使用 `X-API-Key`。

实际执行顺序是：

```text
先把结果视频镜像到公司服务器
  -> 镜像成功后再调用 AutoDL cleanup
  -> AutoDL 删除对应任务目录和结果视频
```

已验证：

```text
实时任务 43：
  - 结果视频先镜像成功
  - 随后 cleanup 成功
  - 删除 realtime_tasks/43 和 outputs/videos/43_task_43_realtime_count.mp4

历史任务 42：
  - 历史视频先下载并上传成功
  - 随后 cleanup 成功
  - 删除 uploads/e9b8a4e60b2745d1b43307107aa9dc5f.mp4
  - 删除 history_tasks/42
  - 删除 outputs/videos/42_e9b8a4e60b2745d1b43307107aa9dc5f_count.mp4
```

## 五、平台回调

测试环境：

```text
完成回调：
http://192.168.2.199/api/iot/iotVisionTask/taskFinishCallback

预览回调：
http://192.168.2.199/api/iot/iotVisionTask/taskViewUrlCallback
```

正式环境：

```text
完成回调：
https://digital.farmmanager.cn/api/iot/iotVisionTask/taskFinishCallback

预览回调：
https://digital.farmmanager.cn/api/iot/iotVisionTask/taskViewUrlCallback
```

当前环境判断规则：

```text
请求来源为 192.168.2.199：测试环境
其他来源：正式环境
```

结果视频回调地址也按环境分流：

```text
测试环境 videoUrl：
http://192.168.3.159:8000/videos/{filename}.mp4

正式环境 videoUrl：
https://digital.farmmanager.cn/videos/{filename}.mp4
```

## 六、启动和检查

### 运行位置说明

本目录虽然与 AutoDL 服务放在同一 Git 仓库中，但生产实例分别部署：

```text
公司服务器：运行 aisle-proxy、公司 SRS、FFmpeg 中继和 SSH 反向隧道
AutoDL：运行 service.app、推理模型和结果预览 SRS
```

仓库内这份 `aisle-proxy` 是公司侧源码，不应在 AutoDL 上直接作为生产代理启动。当前 `run.sh`、`stop.sh` 以及部分默认缓存路径仍指向公司服务器目录，部署到其他位置时必须相应调整。

### 必要环境变量

至少应在公司服务器的进程环境或本地 `.env` 管理系统中配置：

```env
AUTODL_API_KEY=<与AutoDL API_TOKEN一致>
```

常用可选项包括：

```text
TEST_FINISH_TARGET / PROD_FINISH_TARGET
TEST_VIEW_TARGET / PROD_VIEW_TARGET
VIDEO_CACHE_DIR / RESULT_VIDEO_DIR
REALTIME_RELAY_CODEC
REALTIME_RELAY_AUTODL_BASE_URL
REALTIME_RELAY_LOCAL_RTMP_BASE_URL
AUTODL_CLEANUP_BASE_URL
```

真实值不要写入 README、脚本或 Git。所有发往 AutoDL 的业务请求（包括 cleanup）统一使用 `X-API-Key`。

公司服务器启动顺序：

```text
1. 启动公司 SRS
2. 启动公司到 AutoDL 的 SSH 反向隧道
3. 启动 aisle-proxy
```

这三项都正常后，实时点数才能通过公司服务器中继到 AutoDL。

公司服务器 `aisle-proxy`：

```bash
cd /mnt/sdc/deepseek_vllm/fengshuisheng/others/aisle-proxy
bash run.sh
```

停止：

```bash
cd /mnt/sdc/deepseek_vllm/fengshuisheng/others/aisle-proxy
bash stop.sh
```

检查：

```bash
curl -s http://192.168.3.159:8000/health | python -m json.tool
ss -lntp | grep ':8000'
tail -f logs/proxy.log
```

`/health` 会返回基础资源指标，包括系统内存、`aisle-proxy` 进程内存、数据盘占用，以及两个视频目录的实际大小：

```text
video-cache：历史源视频缓存目录
result-videos：点数结果视频目录
```

公司服务器 SRS：

```bash
/mnt/sdc/deepseek_vllm/fengshuisheng/others/srs/start-aisle-srs.sh
```

检查：

```bash
/mnt/sdc/deepseek_vllm/fengshuisheng/others/srs/check-aisle-srs.sh
```

公司服务器到 AutoDL 的 SSH 反向隧道：

```bash
/mnt/sdc/deepseek_vllm/fengshuisheng/others/srs/start-ssh-tunnel.sh
```

检查隧道进程：

```bash
/mnt/sdc/deepseek_vllm/fengshuisheng/others/srs/check-ssh-tunnel.sh
```

停止隧道：

```bash
/mnt/sdc/deepseek_vllm/fengshuisheng/others/srs/stop-ssh-tunnel.sh
```

隧道实际命令：

```bash
ssh \
  -i /home/dev01/.ssh/aisle_autodl_tunnel \
  -o BatchMode=yes \
  -o ServerAliveInterval=30 \
  -o ServerAliveCountMax=3 \
  -o ExitOnForwardFailure=yes \
  -CNg \
  -R 8018:127.0.0.1:8080 \
  root@connect.bjb2.seetacloud.com \
  -p 14025
```

说明：

```text
8018 是 AutoDL 侧本机端口。
8080 是公司服务器 SRS HTTP-FLV 端口。

AutoDL 访问：
http://127.0.0.1:8018/live/task_{taskId}.flv

会转到公司服务器：
http://127.0.0.1:8080/live/task_{taskId}.flv
```

注意：

```text
后台运行不等于永不断开。
当前脚本会在 SSH 断开后自动重连。
当前已配置专用 SSH key：
/home/dev01/.ssh/aisle_autodl_tunnel
start-ssh-tunnel.sh 使用 setsid 启动守护脚本，避免终端退出后进程被带掉。
```

AutoDL 服务：

```bash
conda activate YOLO
cd /root/autodl-tmp/number-of-aisle-points-stable
python -m service.app
```

AutoDL 健康检查：

```bash
curl http://127.0.0.1:6006/api/v1/health
curl -sk https://u484166-h9by-7d274332.bjb2.seetacloud.com:8443/api/v1/health
```

SRS 实时预览服务：

```bash
cd /root/autodl-tmp/srs/trunk
nohup ./objs/srs -c conf/http.flv.live.conf \
  > /root/autodl-tmp/srs/srs.log 2>&1 &
```

SRS 检查：

```bash
curl -I http://127.0.0.1:6008/
curl -I -k https://uu484166-h9by-7d274332.bjb2.seetacloud.com:8443/
```

常用排查命令：

```bash
# 公司 proxy 状态
curl -s http://192.168.3.159:8000/health | python -m json.tool

# 只看两个视频目录占用
curl -s http://192.168.3.159:8000/storage | python -m json.tool

# 直接打印两个视频目录体积
curl -s http://192.168.3.159:8000/storage/summary

# 公司 SRS 状态
/mnt/sdc/deepseek_vllm/fengshuisheng/others/srs/check-aisle-srs.sh

# SSH 隧道状态
/mnt/sdc/deepseek_vllm/fengshuisheng/others/srs/check-ssh-tunnel.sh

# 最近的 proxy 日志
tail -f /mnt/sdc/deepseek_vllm/fengshuisheng/others/aisle-proxy/logs/proxy.log

# 最近的实时中继 FFmpeg 日志
ls -lt /mnt/sdc/deepseek_vllm/fengshuisheng/others/aisle-proxy/logs/ffmpeg-relay | head
tail -n 200 /mnt/sdc/deepseek_vllm/fengshuisheng/others/aisle-proxy/logs/ffmpeg-relay/task_{taskId}.log

# 当前 FFmpeg 中继进程
ps -ef | grep ffmpeg | grep 'rtmp://127.0.0.1:1935/live/task_' | grep -v grep
```
