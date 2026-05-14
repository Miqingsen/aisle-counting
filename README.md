# 过道点数项目 README

## 1. 项目简介

`number-of-aisle-points` 是一个面向猪舍过道场景的视觉点数项目。

项目由两部分组成：

1. `deliverable_pack/`
   提供算法交付包，包含 Linux、Windows、TensorRT 等版本的检测与跟踪代码。
2. `service/`
   提供基于 FastAPI + WebSocket 的服务层，负责实时流处理、历史视频处理、排队、进度上报、回调、内存保护和稳定性编排。

当前项目已经完成从“单纯算法交付包”到“可运维服务系统”的升级，支持：

- 实时点数
- 历史视频点数
- 全帧历史视频提速
- 批量推理
- 排队与并发控制
- 进度查询
- 内存保护
- 异常帧回调

## 2. 当前版本重点

当前这版项目最值得关注的几个点：

- 历史视频默认走中心裁剪 ONNX 检测链路
- 历史视频默认已切到 `8batch` 权重
- 历史视频处理坚持全帧，不依赖跳帧提速
- 历史视频和实时点数已经共用统一视频点数流水线
- 当前提速方法是先拆流水线，再把慢阶段拆成内部并行分支
- 实时点数已补充 emergency 内存保护和快速释放逻辑
- `service/docs` 已完成按用途和时间线整理

如果你只想快速上手当前 service 状态，优先看：

- `service/docs/00_只看这5份就能上手.md`
- `service/docs/00_历史视频提速与8batch主文档.md`
- `service/docs/00_实时点数内存保护主文档.md`

### 2.1 迭代成果看板

| 主题 | 过去状态 | 当前状态 | 价值 |
| --- | --- | --- | --- |
| 历史视频处理 | 单帧主链路，推理与写盘耦合 | 统一视频点数流水线，支持 batch 推理和内部并行分支 | 提升吞吐，降低主线程阻塞 |
| 模型接入 | 传统 ONNX 检测器 | 中心裁剪 `crop detector` + `8batch` 权重 | 提升历史视频处理速度 |
| 视频输出 | 算法、绘制、写盘耦合 | 长驻 ffmpeg writer，支持 `need_video=false` 极速模式 | 减少尾部转码和内存堆帧 |
| 实时/历史架构 | 两条链路分别维护 | `service/pipelines/video_count_pipeline.py` 统一编排 | 后续优化集中维护 |
| 历史任务提交 | 超限直接失败 | 支持排队、预计等待时间、进度查询 | 更适合后端系统集成 |
| 实时流稳定性 | emergency 更偏“断连接” | emergency 会主动释放后端重资源 | 降低测试机崩溃风险 |
| 文档体系 | 平铺文件，难检索 | 主文档 + 分类目录 + 时间线 | 便于持续维护 |

### 2.2 项目亮点图

```mermaid
mindmap
  root((过道点数项目))
    service 化
      实时流 WebSocket
      历史视频 HTTP
      回调与进度
    历史视频提速
      中心裁剪 ONNX
      8batch
      统一流水线
      内部分支并行
      极速模式
    稳定性
      并发控制
      排队机制
      内存监控
      紧急内存保护
    可维护性
      主文档
      时间线
      归档区
```

## 3. 性能对比

### 3.1 历史视频提速基线对比

以下数据来自同一测试视频的三轮速度基准测试：

- 视频：`2560x1440`
- `25fps`
- `10820` 帧
- 时长：`433s`
- 文件大小：约 `505MB`

| 指标 | 旧模型+视频 | 裁剪模型+视频 | 裁剪模型+无视频 |
| --- | ---: | ---: | ---: |
| 推理耗时（稳态） | 76-150ms | 50-96ms | 47-86ms |
| 末尾处理 FPS | 9.6 | 12.6 | 14.3 |
| 算法处理耗时 | ~6min | ~5min | ~4.3min |
| 旧 ffmpeg 转码耗时 | 63.6s | 60.4s | 无 |
| 任务总耗时 | ~7.5min | ~6min | ~4.4min |
| 峰值内存 RSS | ~3.4GB | ~4.5GB | ~3.1GB |
| 加速比 | 1.00x | 1.25x | 1.70x |

结论：

- 中心裁剪模型本身就带来约 `25%` 级别提升。
- 关闭视频输出后，总体速度可进一步接近 `1.7x`。
- 这组是旧链路基线；当前录制已收敛为长驻 ffmpeg writer，后续主要观察 `record_render` 和 `record_ffmpeg_write`。

### 3.2 当前默认 `8batch` 回归结果

在当前默认配置：

- `crop detector`
- `HISTORY_INFERENCE_BATCH_SIZE=8`
- `need_video=true`

的本地完整回归中，结果如下：

| 指标 | batch=4 | batch=8 |
| --- | ---: | ---: |
| 总耗时 | 704.78s | 620.94s |
| 纯算法耗时 | 589.1s | 507.9s |
| 最终处理 FPS | 15.35 | 17.43 |
| 纯算法平均 FPS | 18.4 | 21.3 |
| 点数结果 | `289 / 312 / -23` | `289 / 312 / -23` |

补充说明：

- `batch=8` 已经验证为真实生效，不是伪批处理。
- 点数结果与 `batch=4` 一致，说明当前切换没有观察到计数漂移。
- 代价是内存、显存和 CPU 压力明显升高，因此更适合资源较宽松的机器。

## 4. 项目架构图

```mermaid
flowchart LR
    A[摄像头/视频流] --> B[service 实时流 WebSocket]
    C[历史视频 URL] --> D[service 历史任务 HTTP]

    B --> E[DetectionEngine]
    D --> E
    B --> P[video_count_pipeline]
    D --> P
    P --> E

    E --> F[deliverable_pack 算法模块]
    F --> G[YOLO / ONNX / ByteTrack / OCR]

    E --> H[计数统计]
    E --> I[异常帧检测]
    E --> J[输出视频渲染]

    H --> K[HTTP / WebSocket 进度与统计]
    I --> L[异常帧保存与回调]
    J --> M[视频输出与转码]
```

## 5. 两条主业务链路

### 5.1 实时点数链路

```mermaid
flowchart TD
    A[WebSocket 建连] --> B[start 控制消息]
    B --> C[run_realtime_websocket_pipeline]
    C --> D[接收/解码队列]
    D --> E[预处理 workers]
    E --> F[并行推理 engines]
    F --> G[有序跟踪与过线计数]
    G --> H[stats/JPEG 回传]
    G --> I[ffmpeg 录制]
    H --> J[收到 stop]
    I --> K[异常帧保存/回调]
    J --> K
```

### 5.2 历史视频链路

```mermaid
flowchart TD
    A[POST /api/v1/history/process] --> B[并发检查]
    B --> C{是否需要排队}
    C -- 是 --> D[进入历史任务队列]
    C -- 否 --> E[下载视频]
    D --> E
    E --> F[run_history_video_pipeline]
    F --> G[读帧/解码队列]
    G --> H[预处理 workers]
    H --> I[并行推理 engines]
    I --> J[有序跟踪/计数/异常帧判断]
    J --> K{need_video}
    K -- true --> L[录制渲染 workers + ffmpeg writer]
    J -- false --> M[极速模式仅计数]
    L --> N[回调后端]
    M --> N
```

## 6. 当前目录结构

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
│   ├── .env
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
│   ├── best_640.onnx
│   └── best_1280.onnx
└── logs/
```

## 7. 目录说明

| 目录 | 作用 |
| --- | --- |
| `deliverable_pack/` | 算法原始交付包与平台版本实现 |
| `service/` | 服务层代码，负责 API、任务编排、稳定性与运维能力 |
| `weights/` | 当前服务接入的 ONNX 权重 |
| `service/docs/` | 方案设计、迭代记录、功能与接口文档 |
| `service/tests/` | 接口测试、回归测试、性能测试脚本 |
| `service/output/` | 视频输出、异常帧、测试报告等运行产物 |

### 7.1 代码目录责任划分图

```mermaid
flowchart TD
    A[number-of-aisle-points] --> B[deliverable_pack]
    A --> C[service]
    A --> D[weights]

    B --> B1[平台算法实现]
    B1 --> B2[Linux]
    B1 --> B3[Windows]
    B1 --> B4[TensorRT]

    C --> C1[api]
    C --> C2[services]
    C --> C3[engine]
    C --> C4[utils]
    C --> C5[core]
    C --> C6[schemas]
    C --> C7[tests]
    C --> C8[docs]

    C1 --> C11[HTTP / WebSocket 路由]
    C2 --> C21[实时任务 / 历史任务编排]
    C3 --> C31[算法适配层]
    C4 --> C41[并发 / 排队 / 进度 / 内存保护]
    C5 --> C51[配置 / 日志 / 解码 / 异常]
    C6 --> C61[请求响应模型]
    C7 --> C71[回归 / 性能 / 接口测试]
    C8 --> C81[方案 / 迭代 / 维护文档]

    D --> D1[当前服务默认权重]
```

### 7.2 代码责任表

| 位置 | 主要责任 | 维护时机 |
| --- | --- | --- |
| `deliverable_pack/Linux/code/` | 算法原始实现、检测器、跟踪器、OCR 等 | 算法工程师更新模型或基础推理逻辑时 |
| `service/engine/` | 把交付包算法封装成 service 可调用能力 | 切模型、改推理接口、接新 detector 时 |
| `service/services/` | 实时流和历史任务主编排 | 改处理主链路、回调、写盘、转码时 |
| `service/api/` | 接口定义、路由、请求入口 | 改 API、加参数、加状态流转时 |
| `service/utils/` | 排队、并发、进度、内存保护 | 改稳定性和系统策略时 |
| `service/docs/` | 方案、记录、维护入口 | 每轮重要迭代后同步更新 |
| `weights/` | 当前 service 使用的模型权重 | 切换默认模型版本时 |

## 8. 当前核心能力清单

| 能力 | 当前状态 |
| --- | --- |
| 实时视频点数 | 已支持 |
| 历史视频点数 | 已支持 |
| 历史任务排队 | 已支持 |
| 任务进度查询 | 已支持 |
| 异常帧保存与回调 | 已支持 |
| 中心裁剪 ONNX 检测器 | 已支持 |
| 历史视频 batch 推理 | 已支持 |
| `need_video=false` 极速模式 | 已支持 |
| 实时点数 emergency 内存保护 | 已支持 |

## 9. 当前算法与模型状态

当前 service 默认使用：

- 检测器：`YoloOnnxCropDetector`
- 历史视频批大小：`8`
- 权重路径：
  - `weights/best_640.onnx`
  - `weights/best_1280.onnx`

这组权重已经完成固定 `batch=8` 验证，当前历史视频默认运行口径为：

**`crop detector + 8batch + 全帧处理 + 异步流水线`**

更详细的验证结果见：

- `service/docs/00_历史视频提速与8batch主文档.md`
- `service/docs/03_迭代记录/2026-04-13_8batch权重切换与回归测试报告.md`

## 10. 快速启动

### 10.1 安装依赖

```bash
cd /mnt/sdc/deepseek_vllm/算法开发/过道点数/number-of-aisle-points/service
pip install -r requirements.txt
```

如需视频转码，确保系统已安装 `ffmpeg`。

### 10.2 检查配置

关键配置文件：

- `service/.env`
- `deliverable_pack/Linux/code/properties.yaml`

其中：

- `service/.env` 控制服务端口、并发、排队、回调、模型路径、batch 大小
- `properties.yaml` 控制参考线、检测阈值、跟踪参数、OCR 区域等

### 10.3 启动服务

```bash
cd /mnt/sdc/deepseek_vllm/算法开发/过道点数/number-of-aisle-points
export PYTHONPATH="${PYTHONPATH}:$(pwd)"
uvicorn service.app:app --host 0.0.0.0 --port 8000 --reload
```

或者：

```bash
cd service
export PYTHONPATH="${PYTHONPATH}:$(pwd)/.."
python app.py
```

启动后可访问：

- API 文档：`http://127.0.0.1:8000/docs`
- 健康检查：`http://127.0.0.1:8000/api/v1/health`

## 11. 常用接口

### 10.1 实时流 WebSocket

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

### 10.2 历史视频处理

```text
POST /api/v1/history/process
```

请求体示例：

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

### 10.3 进度查询

```text
GET /api/v1/progress/tasks/{task_id}/progress
GET /api/v1/progress/tasks/progress/all
```

## 12. 运行与稳定性机制

当前 service 除了算法本身，还额外做了几层稳定性保护：

1. 并发控制
   控制实时流与历史任务总并发。
2. 历史任务排队
   超出并发能力后进入 FIFO 队列。
3. 任务进度上报
   可查询当前阶段、百分比、排队位置。
4. 内存监控
   持续记录 RSS 与整机内存压力。
5. 紧急内存保护
   内存超过阈值时触发 emergency stop。

## 13. 当前文档体系

`service/docs/` 已经整理成适合长期维护的结构：

```text
service/docs/
├── 00_只看这5份就能上手.md
├── 00_历史视频提速与8batch主文档.md
├── 00_实时点数内存保护主文档.md
├── 01_功能与接口/
├── 02_方案设计/
├── 03_迭代记录/
├── 99_历史归档/
└── README.md
```

推荐阅读顺序：

1. `service/docs/00_只看这5份就能上手.md`
2. `service/docs/00_历史视频提速与8batch主文档.md`
3. `service/docs/00_实时点数内存保护主文档.md`
4. `service/docs/README.md`

## 14. 维护建议

如果你后续要继续维护这个项目，建议把文档维护重点收敛到 3 份主文档：

1. `service/docs/00_历史视频提速与8batch主文档.md`
2. `service/docs/00_实时点数内存保护主文档.md`
3. `service/docs/README.md`

维护原则：

- 改历史视频主链路，优先更新历史视频主文档
- 改统一视频点数流水线，优先同步更新历史主文档和实时链路方案文档
- 改 emergency / 并发 / 内存阈值，优先更新实时内存主文档
- 改文档结构和阅读路径，再更新 docs 总览

### 14.1 文档维护最小原则

为了避免文档再次发散，建议后续每次迭代按这个顺序维护：

1. 先更新主文档：
   - `service/docs/00_历史视频提速与8batch主文档.md`
   - `service/docs/00_实时点数内存保护主文档.md`
2. 再决定是否补充阶段性记录：
   - `service/docs/03_迭代记录/`
3. 如果目录结构或推荐阅读顺序变化，再更新：
   - `service/docs/README.md`
   - 本根 README

### 14.2 建议保留的展示区块

以后更新根 README，建议长期保留这几块：

- 项目架构图
- 两条业务链路图
- 成果看板
- 性能对比表
- 代码责任图
- 文档入口

这样既适合对外展示，也适合内部交接。

## 15. 常见开发场景

### 场景 1：我要验证历史视频提速是否正常

优先看：

- `service/docs/00_历史视频提速与8batch主文档.md`
- `service/tests/run_local_history_regression.py`

### 场景 2：我要排查实时流为什么爆内存

优先看：

- `service/docs/00_实时点数内存保护主文档.md`
- `service/utils/emergency_memory_guard.py`
- `service/services/video_service.py`

### 场景 3：我要对接后端历史任务

优先看：

- `service/docs/01_功能与接口/01_历史视频点数功能说明.md`
- `service/docs/01_功能与接口/02_进度上报接口文档.md`
- `service/docs/01_功能与接口/03_任务排队接口文档.md`

## 16. 补充说明

本 README 侧重项目总览，不替代 `service/docs/` 中的细节文档。

如果你需要继续扩展这一份 README，建议只补：

- 当前默认能力
- 当前架构图
- 快速启动方式
- 关键文档入口

不要把所有阶段性迭代细节都继续堆回根 README，不然很快又会变乱。
