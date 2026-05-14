# 过道点数服务 API

该服务基于 FastAPI + WebSocket，提供实时流与历史视频的点数统计能力，内置并发控制、排队、内存保护、回调与进度上报。算法能力来自交付包 `deliverable_pack/Linux/code`，服务层负责编排与稳定性保障。

## 功能概览

- 实时流处理（WebSocket，JPEG/H.264/H.265）
- 历史视频离线处理（HTTP 任务）
- YOLO + ByteTrack 检测与跟踪
- 正向/反向过道点数统计
- 异常遮挡检测与异常帧保存
- 任务进度查询（HTTP）与统计回传（WebSocket）
- 并发限制与历史任务排队
- 内存监控与紧急内存保护
- 视频分段生成与自动合并
- 回调通知结果到后端

## 目录结构

```
service/
├── app.py                  # 应用入口
├── requirements.txt        # Python 依赖
├── .env.example            # 环境变量示例
├── README.md               # 项目说明
│
├── core/                   # 配置/日志/解码/异常
├── api/v1/                 # API 路由与端点
├── schemas/                # Pydantic 数据模型
├── services/               # 业务编排（实时/历史）
├── engine/                 # 算法引擎适配层
├── utils/                  # 并发/排队/进度/内存工具
├── docs/                   # 设计/接口文档
└── output/videos/          # 输出视频
```

## 安装与启动

### 1. 系统依赖

```bash
# Ubuntu/Debian
sudo apt update
sudo apt install ffmpeg python3-pip

# CentOS/RHEL
sudo yum install ffmpeg python3-pip
```

### 2. 安装 Python 依赖

```bash
cd service
pip install -r requirements.txt
```

### 3. 配置环境变量

```bash
cd service
cp .env.example .env
```

常用配置（示例）：

```env
# 并发与排队（历史视频）
MAX_CONCURRENT_STREAMS=4
MAX_HISTORY_QUEUE_SIZE=20
HISTORY_QUEUE_TIMEOUT=60
HISTORY_AVG_PROCESS_TIME=180

# WebSocket 超时
WEBSOCKET_IDLE_TIMEOUT=43200
WEBSOCKET_MAX_CONNECTION_TIME=43200
WEBSOCKET_PING_INTERVAL=120
WEBSOCKET_PING_TIMEOUT=600
REALTIME_RECEIVE_LOG_EVERY_N=0
REALTIME_SEND_LOG_EVERY_N=0
REALTIME_PERF_LOG_EVERY_N=300

# 回调
CALLBACK_ENV=beta
CALLBACK_URL_BETA=http://...
CALLBACK_URL_ONLINE=http://...
PUBLIC_BASE_URL=http://192.168.3.159:8000
VIDEO_BASE_URL=
REALTIME_RECORD_STREAM_OUTPUT=rtmp://192.168.3.159/live/replay
REALTIME_RECORD_STREAM_HTTP_PORT=8080
REALTIME_RECORD_STREAM_PLAY_BASE_URL=http://192.168.3.159:8080
REALTIME_RECORD_STREAM_PLAY_URL=
```

### 4. 配置算法参数

编辑 `deliverable_pack/Linux/code/properties.yaml`，重点包括：

- 模型路径与阈值（`detector`）
- 跟踪器与过滤器参数（`tracker` / `filter`）
- 参考线坐标与方向（`ref_line`）
- OCR 区域（`OCR_detector`）
- 输出与日志（`output` / `logging`）

### 5. 启动服务

如需实时预览，先启动 SRS：

```bash
cd /mnt/sdc/deepseek_vllm/fengshuisheng/srs/trunk
./objs/srs -c conf/http.flv.live.conf
```

看到以下监听日志表示 SRS 正常：

```text
RTMP listen at tcp://0.0.0.0:1935
HTTP-Server listen at tcp://0.0.0.0:8080
```

点数服务从项目根目录启动时会读取根目录 `.env`。其中：

- `REALTIME_RECORD_STREAM_OUTPUT` 是 ffmpeg 推给 SRS 的 RTMP 地址。
- `REALTIME_RECORD_STREAM_PLAY_BASE_URL` 是平台播放 HTTP-FLV 的基础地址。
- 任务 `taskId=287` 会自动推流到 `rtmp://192.168.3.159/live/287`，并回传 `http://192.168.3.159:8080/live/287.flv`。

```bash
# 从项目根目录
export PYTHONPATH="${PYTHONPATH}:$(pwd)"
env DEBUG=false PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK=True \
uvicorn service.app:app --host 0.0.0.0 --port 8000
```

或：

```bash
cd service
export PYTHONPATH="${PYTHONPATH}:$(pwd)/.."
env DEBUG=false PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK=True python app.py
```

## 核心组件与职责

- `service/app.py`：应用入口与全局异常处理，启动紧急内存保护。
- `service/engine/detection_engine.py`：算法接入层，封装交付包检测与跟踪。
- `service/pipelines/video_count_pipeline.py`：历史视频与实时流共用的视频点数流水线编排层，负责解码、预处理、并行推理、有序计数、输出和录制。
- `service/services/video_service.py`：实时流编排、分段视频生成、回调。
- `service/services/history_video_service.py`：历史视频下载、处理、输出与回调。
- `service/utils/concurrency_manager.py`：全局并发限制与内存阈值检查。
- `service/utils/queue_manager.py`：历史任务排队队列（FIFO）。
- `service/utils/progress_manager.py`：任务进度内存态管理。
- `service/utils/emergency_memory_guard.py`：紧急内存保护与批量停止。
- `service/core/stream_decoder.py`：JPEG/H.264/H.265 解码适配。

## 接口一览

### 健康检查

- `GET /api/v1/health`
- `GET /api/v1/ping`

### 实时流 WebSocket

- `ws://{host}:{port}/api/v1/video/ws/video/{stream_id}`

控制消息示例：

```json
{ "type": "start", "config": { "ref_line": { "point_a": [0, 768], "point_b": [1280, 768] } } }
{ "type": "stop" }
{ "type": "get_stats" }
{ "type": "heartbeat" }
```

返回消息类型：

- `connected`：连接成功
- `status`：开始/停止状态
- `stats`：每 30 帧推送一次统计
- `error`：错误信息

### 历史视频处理

- `POST /api/v1/history/process`

请求体示例：

```json
{
  "task_id": "123",
  "video_url": "http://example.com/video.mp4",
  "config": {
    "ref_line": { "point_a": [0, 768], "point_b": [1280, 768] },
    "positive_cross_direction": 1
  }
}
```

### 进度查询

- `GET /api/v1/progress/tasks/{task_id}/progress`
- `GET /api/v1/progress/tasks/progress/all`

状态流转（历史视频）：

```
QUEUED -> PROCESSING -> COMPLETED / FAILED
```

实时流不会进入排队，超限直接拒绝连接。

### 调试与运维

- `GET /api/v1/video/streams/active`：当前活动流
- `GET /api/v1/video/streams/capacity`：并发容量与内存情况
- `GET /api/v1/debug/logs`：调试日志
- `GET /api/v1/debug/logs/stats`：调试日志统计
- `DELETE /api/v1/debug/logs`：清空调试日志
- `ws://{host}:{port}/api/v1/debug/ws/monitor`：实时调试流
- `ws://{host}:{port}/api/v1/video/test/stop/{test_id}`：stop 消息诊断

## 排队与并发机制

排队仅作用于历史视频任务。并发控制同时作用于历史任务与实时流：

- 并发上限：`MAX_CONCURRENT_STREAMS`
- 任务排队：`MAX_HISTORY_QUEUE_SIZE` + `HISTORY_QUEUE_TIMEOUT`
- 等待预估：`HISTORY_AVG_PROCESS_TIME`

详细说明见 `service/docs/README.md` 与 `service/docs/01_功能与接口/03_任务排队接口文档.md`。

## 回调与输出

回调地址在 `CALLBACK_ENV` 中选择：

```
CALLBACK_URL_BETA
CALLBACK_URL_ONLINE
```

回调内容包含：

- `taskId`
- `countActual`
- `videoUrl`
- `imgUrls`
- `status` 与可选 `error`

输出视频存放于 `service/output/videos`，访问路径由 `VIDEO_BASE_URL` 生成；`VIDEO_BASE_URL` 留空时由 `PUBLIC_BASE_URL + /videos` 推导。异常图 `imgUrls` 与视频地址使用同一套公开地址。实时预览只有在 `REALTIME_RECORD_STREAM_OUTPUT` 非空时才推流并回传 `playUrl/flvUrl/viewUrl`；当前本机配置使用 SRS：RTMP `1935`，HTTP-FLV `8080`。若部署了网关，应配置 `REALTIME_RECORD_STREAM_PLAY_BASE_URL` 或直接配置 `REALTIME_RECORD_STREAM_PLAY_URL`。

## 日志与排障

- 日志目录：`service/logs`
- 调试日志：`service/logs/client_requests.log`
- 常用排查：
  - 连接超限：查看 `capacity` 接口
  - 排队问题：查看 `progress` 与 `queue_manager` 日志
  - 内存问题：查看 `emergency_memory_guard` 触发日志

## 常见问题

1. 实时流连接被拒绝
可能是并发或内存阈值触发，检查 `MAX_CONCURRENT_STREAMS` 与 `MAX_SYSTEM_MEMORY_PERCENT`。

2. 历史视频长时间排队
检查 `HISTORY_QUEUE_TIMEOUT` 与当前并发占用，必要时扩容或缩短超时快速失败。

3. 无法生成视频
检查 `PUBLIC_BASE_URL`/`VIDEO_BASE_URL`、输出目录权限与 ffmpeg/opencv 环境。

## 相关文档

- `service/docs/00_只看这5份就能上手.md`
- `service/docs/00_历史视频提速与8batch主文档.md`
- `service/docs/02_方案设计/05_实时点数链路升级方案.md`
- `service/docs/00_实时点数内存保护主文档.md`
- `service/docs/README.md`
- `service/docs/01_功能与接口/03_任务排队接口文档.md`
- `service/docs/01_功能与接口/02_进度上报接口文档.md`
- `service/docs/01_功能与接口/05_异常帧保存和回调流程.md`
- `service/docs/01_功能与接口/01_历史视频点数功能说明.md`
