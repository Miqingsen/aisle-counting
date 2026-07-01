# 过道点数服务

`number-of-aisle-points` 是面向猪舍过道场景的视觉点数服务。当前项目保留算法层和服务层分离：算法层负责检测、跟踪和计数，服务层负责 HTTP/WebSocket 接入、任务状态、并发准入、内存保护、视频发布和平台回调。

当前主链路是：

- 历史视频点数：`POST /api/v1/history/process`
- 实时 RTSP 点数：`POST /api/v1/video/realtime/process`

WebSocket 二进制帧点数已作为旧平台兼容入口保留，但不作为新接入的推荐主链路。

## 当前项目结构

```text
number-of-aisle-points/
  README.md
  .env.example
  aisle_count/        算法包：检测、追踪、计数、历史/实时流水线
  service/            服务包：FastAPI、接口、任务、队列、回调、资源保护
  assets/             权重、类别文件、算法配置
  docs/               当前项目文档
  outputs/            运行输出，服务启动或任务运行时生成
```

核心边界：

| 模块 | 职责 |
| --- | --- |
| `aisle_count.algorithm.detection` | ONNX 推理、letterbox、YOLO 后处理、NMS、other 类遮挡 mask |
| `aisle_count.algorithm.tracking` | ByteTrack 适配、stable id 生命周期、遮挡重连、快速目标补计数 |
| `aisle_count.engine` | `CountingEngine`，统一串联 detector、tracker、stable manager |
| `aisle_count.pipeline` | 历史视频流水线、实时 RTSP 流水线、公共视频处理工具 |
| `service.api` | HTTP 和 WebSocket 路由 |
| `service.tasks` | 内存态任务、队列、并发管理、内存监控、紧急保护 |
| `service.callbacks` | 平台完成回调和实时预览地址回调 |

## 当前算法约定

```text
权重:        assets/weights/best_1280_720.onnx
业务画面:    1280x720
模型输入:    1280x736
预处理:      全屏 letterbox，不做中心裁剪
计数线:      中心竖线 x=640
计数类别:    pig
辅助类别:    human/board 等 other 类只用于遮挡和异常帧，不进入计数 tracker
```

检测后处理当前沿用 `tmp/bytetrack_stable_count_onnx.py` 的 ONNX 版 NMS 方式：

```text
YOLO raw output
  -> pig 类按 det_low_thresh 过滤
  -> xywh 转 xyxy / NMSBoxes 所需 xywh
  -> cv2.dnn.NMSBoxes(score_threshold=det_low_thresh, nms_threshold=nms_iou_thresh)
  -> 坐标从 letterbox 输入还原到 1280x720
```

主链路不再使用原项目 `DetectionFilter.filter_boxes_nms` 的中位数面积过滤、包含过滤或 class-aware 聚类 NMS。

默认 ByteTrack 参数：

```text
TRACK_LOW_THRESH=0.1
TRACK_HIGH_THRESH=0.45
NEW_TRACK_THRESH=0.6
```

stable tracker 位于 ByteTrack raw id 之上，用于处理遮挡、断轨、检测框分裂、快速穿越中心区和幽灵计数。

## 快速启动

```bash
cd /mnt/sdc/deepseek_vllm/fengshuisheng/Project-Refactoring/number-of-aisle-points
/mnt/sdc/deepseek_vllm/fengshuisheng/envs/YOLO/bin/python -m service.app
```

默认访问地址：

```text
API:   http://192.168.3.159:8000
Docs:  http://192.168.3.159:8000/docs
Video: http://192.168.3.159:8000/videos
```

服务启动时不会立即加载 ONNX 模型。历史任务、实时任务或 WebSocket 兼容任务真正开始处理帧时才会加载模型。

## 主要接口

### 历史视频点数

```text
POST /api/v1/history/process
```

请求示例：

```json
{
  "taskId": "337",
  "videoUrl": "http://example.com/input.mp4",
  "needVideo": true,
  "config": {}
}
```

字段同时兼容 `task_id/video_url/need_video`。

### 实时 RTSP 点数

```text
POST /api/v1/video/realtime/process
```

请求示例：

```json
{
  "taskId": "336",
  "streamIp": "192.168.1.10",
  "streamPort": "554",
  "username": "admin",
  "password": "password",
  "startTime": "2026-07-01 10:01:00",
  "endTime": "2026-07-01 10:02:00",
  "needVideo": true,
  "config": {
    "rtsp_transport": "tcp"
  }
}
```

实时任务会按开始/结束时间拉流，到结束时间后停止并回调。

### WebSocket 二进制兼容入口

```text
WS /api/v1/video/ws/video/{stream_id}
```

支持：

- 文本 JSON 控制消息：`start/get_stats/heartbeat/stop`
- 二进制 JSON 控制消息容错
- JPEG/PNG/BMP/WebP 图片帧
- H264/H265 Annex-B 裸码流

该入口仅用于兼容旧平台推帧方式。新实时接入优先使用 HTTP RTSP 接口。

### 任务进度和资源状态

```text
GET /api/v1/progress/tasks/progress/all
GET /api/v1/video/streams/capacity
GET /api/v1/video/streams/active
GET /api/v1/health
```

## 输出目录

| 输出 | 路径 |
| --- | --- |
| 对外视频 | `outputs/videos` |
| 历史任务工作目录 | `outputs/history_tasks/{task_id}` |
| 实时任务工作目录 | `outputs/realtime_tasks/{task_id}` |
| 日志目录 | `outputs/logs` |
| 本地测试输出 | 测试命令指定的 `--output-dir` |

对外视频 URL 一般形如：

```text
http://192.168.3.159:8000/videos/{filename}.mp4
```

## 常用测试命令

### 编译检查

```bash
cd /mnt/sdc/deepseek_vllm/fengshuisheng/Project-Refactoring/number-of-aisle-points
/mnt/sdc/deepseek_vllm/fengshuisheng/envs/YOLO/bin/python -m compileall -q service aisle_count
```

### 服务路由 smoke

服务启动后执行：

```bash
/mnt/sdc/deepseek_vllm/fengshuisheng/envs/YOLO/bin/python service/tests/test_routes_smoke.py   --base-url http://127.0.0.1:8000
```

### 本地历史视频回归

```bash
/mnt/sdc/deepseek_vllm/fengshuisheng/envs/YOLO/bin/python aisle_count/tests/test_local_video.py   --video-dir /mnt/sdc/deepseek_vllm/fengshuisheng/number-of-aisle-points/tmp/V   --output-dir outputs/test_local_video
```

### WebSocket 二进制 smoke

服务重启到当前代码后执行：

```bash
/mnt/sdc/deepseek_vllm/fengshuisheng/envs/YOLO/bin/python service/tests/test_ws_binary_smoke.py   --base-url http://127.0.0.1:8000   --stream-id ws_smoke   --task-id ws_smoke
```

## 配置入口

主要配置文件：

```text
.env.example
assets/config/properties.yaml
```

常用配置：

| 配置 | 说明 |
| --- | --- |
| `ONNX_MODEL_PATH_1280` | ONNX 权重路径 |
| `DETECTOR_CONFIG_PATH` | 算法配置文件 |
| `VIDEO_OUTPUT_DIR` | 对外视频目录 |
| `REALTIME_RECORD_STREAM_OUTPUT` | 实时推流 RTMP 输出 |
| `REALTIME_RECORD_STREAM_PLAY_BASE_URL` | HTTP-FLV 播放 base URL |
| `MAX_CONCURRENT_STREAMS` | 最大并发实时流 |
| `MAX_SYSTEM_MEMORY_PERCENT` | 接收新流的系统内存阈值 |
| `EMERGENCY_MEMORY_THRESHOLD` | 紧急内存保护阈值 |
| `CALLBACK_ENV` | beta/online 回调环境 |

## 文档入口

更详细的说明放在 `docs/`：

```text
docs/
  README.md
  00_快速上手.md
  00_视频点数流水线主文档.md
  01_功能与接口/
  02_架构与实现/
  03_运维与测试/
```

推荐阅读：

1. `docs/00_快速上手.md`
2. `docs/00_视频点数流水线主文档.md`
3. `docs/01_功能与接口/01_历史视频点数接口.md`
4. `docs/01_功能与接口/02_实时RTSP点数接口.md`
5. `docs/02_架构与实现/02_算法链路.md`
6. `docs/03_运维与测试/04_常见问题排障.md`

## 当前不作为主链路的内容

以下能力当前不作为主链路维护：

- Hikvision SDK 直连。
- OCR 时间戳识别。
- TensorRT 推理。
- 客户端长期 WebSocket 推帧作为新实时主链路。
- 旧中心裁剪 `1280x1280` 链路。

如果后续恢复这些能力，需要先明确业务必要性，再补接口、配置和回归测试。

## README 维护原则

根 README 只保留项目总览、当前主链路、快速启动、测试命令和文档入口。接口细节、流水线实现、排障过程放入 `docs/`，避免根 README 重新变成历史记录堆积。
