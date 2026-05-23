# 过道点数项目 README

## 1. 项目简介

`number-of-aisle-points` 是面向猪舍过道场景的视觉点数项目，包含算法交付包和服务化接口两部分。

项目主要目录：

1. `deliverable_pack/`
   算法交付包，包含 Linux、Windows、TensorRT 等版本的检测、跟踪、OCR 和平台运行代码。
2. `service/`
   FastAPI 服务层，负责实时点数、历史视频点数、任务排队、进度上报、回调、并发控制、内存保护和统一视频点数流水线。
3. `weights/`
   当前服务使用的 ONNX 权重。

当前服务已经从“算法脚本交付”升级为“可对接、可观测、可回调、可运维”的服务系统。

## 2. 当前版本重点

当前代码最重要的变化是：历史视频和实时点数都已经接入统一视频点数流水线。

核心实现：

```text
service/pipelines/video_count_pipeline.py
```

当前默认形态：

```text
统一多阶段流水线
+ 中心裁剪 ONNX 检测器
+ 1280 输入尺寸
+ 批量推理
+ 多推理引擎并行
+ ffmpeg 长驻录制 writer
```

当前最值得关注的能力：

- 历史视频全帧点数，不靠跳帧换速度。
- 历史视频默认 PyAV/libavcodec 解码。
- 实时点数默认 ffmpeg 长驻解码，输出 1280x1280 BGR。
- 历史和实时共用预处理、批量推理、有序跟踪、计数、录制 worker。
- 实时 WebSocket 默认偏 `stats_only`，视频预览/留存走 ffmpeg writer、RTMP/HTTP-FLV 或最终 mp4。
- 历史任务支持排队、进度查询、异常帧和回调。
- 实时任务支持并发准入、emergency memory guard 和快速释放。

快速了解当前状态，优先看：

- `service/docs/00_只看这5份就能上手.md`
- `service/docs/00_视频点数流水线主文档.md`
- `service/docs/00_实时点数内存保护主文档.md`
- `service/docs/README.md`

## 3. 迭代成果看板

| 主题 | 过去状态 | 当前状态 | 价值 |
| --- | --- | --- | --- |
| 历史视频处理 | 服务层自管读帧、推理、写盘 | PyAV 解码 + 统一多阶段流水线 | 阶段职责清楚，便于定位瓶颈 |
| 实时点数处理 | WebSocket 链路和历史链路分开维护 | WebSocket/RTSP 输入统一进 `video_count_pipeline` | 历史和实时共用优化成果 |
| 推理 | 单链路批量能力有限 | batch 推理 + 多 `DetectionEngine` 并行 | 提升吞吐，保留有序跟踪计数 |
| 视频输出 | OpenCV 写盘、尾部转码、帧缓存压力大 | ffmpeg 长驻 writer，可本地录制/可选推流 | 减少主流程阻塞和尾部转码 |
| 实时输出 | 容易把图像回传压在 WebSocket 上 | 默认 `stats_only`，视频走播放地址/录制文件 | 降低网络和编码压力 |
| 稳定性 | emergency 偏“断连接” | 并发准入 + emergency guard + 服务实例快速释放 | 降低共享机器风险 |
| 文档体系 | 阶段文档分散 | 00 主文档 + 分类目录 + 迭代记录 | 更适合交接和维护 |

## 4. 架构概览

```mermaid
flowchart LR
    A[WebSocket 二进制帧] --> P[video_count_pipeline]
    B[HTTP 提交 RTSP 任务] --> P
    C[历史视频 URL/本地文件] --> H[HistoryVideoService]
    H --> P

    P --> D[decode]
    D --> E[preprocess]
    E --> F[parallel inference]
    F --> G[ordered tracking/counting]
    G --> R[record/final]

    R --> S[统计/进度]
    R --> V[ffmpeg writer]
    R --> X[异常帧]

    S --> CB[平台回调/查询]
    V --> O[mp4 / RTMP / HTTP-FLV]
    X --> CB
```

## 5. 两条主业务链路

### 5.1 实时点数

入口包括：

```text
WebSocket: /api/v1/video/ws/video/{stream_id}
HTTP RTSP: /api/v1/video/realtime/process
```

当前链路：

```text
WebSocket bytes 或 RTSP 拉流
    -> ffmpeg 解码为 1280x1280 BGR
    -> decode_q
    -> pre_worker
    -> parallel_infer_worker
    -> ordered_track_worker
    -> final_worker
    -> stats WebSocket / ffmpeg writer / 回调
```

关键行为：

- `REALTIME_DECODER=ffmpeg`。
- `REALTIME_OUTPUT_MODE=stats_only`。
- `REALTIME_NEED_RECORD=true` 时由 ffmpeg writer 生成视频。
- 配置推流输出时，可返回 `playUrl/flvUrl` 作为实时预览地址。

### 5.2 历史视频点数

入口：

```text
POST /api/v1/history/process
```

当前链路：

```text
下载/读取历史视频
    -> ffprobe/OpenCV 探测元数据
    -> PyAV/libavcodec 解码
    -> 统一流水线
    -> 计数统计/异常帧/输出视频
    -> 平台回调
```

关键行为：

- 历史任务保持全帧处理。
- `HISTORY_INFERENCE_BATCH_SIZE=8`。
- `HISTORY_PARALLEL_INFER_ENGINES=4`。
- `HISTORY_FFMPEG_RECORD_WRITER=true`。
- `need_video=false` 时跳过录制路径，仅计数。

## 6. 当前核心能力清单

| 能力 | 当前状态 |
| --- | --- |
| 实时 WebSocket 点数 | 已支持 |
| HTTP 提交 RTSP 实时点数 | 已支持 |
| 历史视频点数 | 已支持 |
| 历史任务排队 | 已支持 |
| 任务进度查询 | 已支持 |
| 异常帧保存与回调 | 已支持 |
| 中心裁剪 ONNX 检测器 | 已支持 |
| 批量推理 | 已支持 |
| 多推理引擎并行 | 已支持 |
| ffmpeg 长驻录制 writer | 已支持 |
| 实时 emergency 内存保护 | 已支持 |

## 7. 当前目录结构

```text
number-of-aisle-points/
├── README.md
├── AGENTS.md
├── deliverable_pack/
│   ├── Linux/
│   ├── Linux_with_TensorRT/
│   └── Windows/
├── service/
│   ├── app.py
│   ├── README.md
│   ├── api/
│   ├── core/
│   ├── docs/
│   ├── engine/
│   ├── pipelines/
│   ├── schemas/
│   ├── services/
│   ├── tests/
│   └── utils/
├── weights/
└── logs/
```

| 目录 | 作用 |
| --- | --- |
| `deliverable_pack/` | 算法原始交付包与平台版本实现 |
| `service/api/` | HTTP / WebSocket 路由和请求入口 |
| `service/services/` | 历史任务、实时任务、回调、生命周期编排 |
| `service/pipelines/` | 统一视频点数流水线 |
| `service/engine/` | 检测引擎、模型推理适配、计数逻辑封装 |
| `service/utils/` | 排队、并发、进度、内存保护 |
| `service/docs/` | 当前主文档、接口文档、方案和迭代记录 |
| `weights/` | 当前服务使用的模型权重 |

## 8. 当前算法与模型状态

当前 service 默认使用中心裁剪 ONNX 检测器：

```text
YoloOnnxCropDetector
```

常用权重：

```text
weights/best_640.onnx
weights/best_1280.onnx
```

当前默认更偏 1280 输入尺寸：

```text
HISTORY_FORCE_MODEL_SIZE=1280
REALTIME_FORCE_MODEL_SIZE=1280
```

详细配置以 `service/core/config.py` 和实际 `.env` 为准。

## 9. 快速启动

### 9.1 安装依赖

```bash
cd number-of-aisle-points/service
pip install -r requirements.txt
```

确保系统可用：

```bash
ffmpeg -version
ffprobe -version
```

### 9.2 检查配置

重点文件：

```text
service/.env
deliverable_pack/Linux/code/properties.yaml
```

常看配置：

```text
HISTORY_*
REALTIME_*
MAX_CONCURRENT_STREAMS
EMERGENCY_MEMORY_THRESHOLD
VIDEO_OUTPUT_DIR
VIDEO_BASE_URL
```

### 9.3 启动服务

```bash
cd number-of-aisle-points
export PYTHONPATH="${PYTHONPATH}:$(pwd)"
uvicorn service.app:app --host 0.0.0.0 --port 8000 --reload
```

或：

```bash
cd number-of-aisle-points/service
export PYTHONPATH="${PYTHONPATH}:$(pwd)/.."
python app.py
```

启动后访问：

```text
http://127.0.0.1:8000/docs
http://127.0.0.1:8000/api/v1/health
```

## 10. 常用接口

### 10.1 实时 WebSocket

```text
ws://{host}:{port}/api/v1/video/ws/video/{stream_id}
```

常见控制消息：

```json
{ "type": "start", "config": { "ref_line": { "point_a": [0, 768], "point_b": [1280, 768] } } }
{ "type": "get_stats" }
{ "type": "heartbeat" }
{ "type": "stop" }
```

### 10.2 HTTP 提交实时 RTSP 任务

```text
POST /api/v1/video/realtime/process
```

用于服务端主动拉摄像头 RTSP 流，适合不走 WebSocket 推帧的接入方式。

### 10.3 历史视频处理

```text
POST /api/v1/history/process
```

示例：

```json
{
  "task_id": "task_001",
  "video_url": "http://example.com/demo.mp4",
  "need_video": true,
  "config": {
    "ref_line": {
      "point_a": [0, 768],
      "point_b": [1280, 768]
    },
    "positive_cross_direction": 1
  }
}
```

### 10.4 进度查询

```text
GET /api/v1/progress/tasks/{task_id}/progress
GET /api/v1/progress/tasks/progress/all
```

## 11. 运行与稳定性机制

当前 service 除了算法本身，还提供：

1. 并发准入控制。
2. 历史任务 FIFO 排队。
3. 任务进度上报。
4. 运行中统计和性能日志。
5. emergency memory guard。
6. 实时服务 `stop/emergency_stop/cleanup` 快速释放。
7. 异常帧保存和平台回调。

共享测试机建议保守运行：

- 降低 `MAX_CONCURRENT_STREAMS`。
- 避免历史大视频回归和实时长跑同时压测。
- 开启录制或推流时重点看 `record_q`、RSS 和 GPU 使用。

## 12. 文档体系

当前 `service/docs/` 主入口：

```text
service/docs/
├── 00_只看这5份就能上手.md
├── 00_视频点数流水线主文档.md
├── 00_实时点数内存保护主文档.md
├── 01_功能与接口/
├── 02_方案设计/
├── 03_迭代记录/
├── 04_历史归档/
└── README.md
```

推荐阅读顺序：

1. `service/docs/00_只看这5份就能上手.md`
2. `service/docs/00_视频点数流水线主文档.md`
3. `service/docs/00_实时点数内存保护主文档.md`
4. `service/docs/03_迭代记录/2026-05-18_视频点数流水线优化总结.md`
5. `service/docs/README.md`

## 13. 常见维护场景

### 验证视频点数流水线

优先看：

- `service/docs/00_视频点数流水线主文档.md`
- `service/docs/03_迭代记录/2026-05-18_视频点数流水线优化总结.md`
- `service/tests/run_local_history_regression.py`

### 排查实时任务内存上涨

优先看：

- `service/docs/00_实时点数内存保护主文档.md`
- `service/utils/emergency_memory_guard.py`
- `service/utils/concurrency_manager.py`
- `service/services/video_service.py`

### 对接历史任务

优先看：

- `service/docs/01_功能与接口/01_历史视频点数功能说明.md`
- `service/docs/01_功能与接口/02_进度上报接口文档.md`
- `service/docs/01_功能与接口/03_任务排队接口文档.md`

## 14. README 维护原则

根 README 只保留项目总览、当前主链路、快速启动和文档入口。

阶段性性能实验、事故复盘和详细方案放到 `service/docs/03_迭代记录/` 或 `service/docs/02_方案设计/`，不要继续堆回根 README。
