# 过道点数服务API

基于FastAPI和WebSocket的实时视频流处理和点数服务。

## 🚀 功能特性

- ✅ **WebSocket实时通信**: 接收原始视频流，返回处理后的视频流
- ✅ **目标检测与跟踪**: 基于YOLO和ByteTrack的猪只检测和跟踪
- ✅ **过道点数统计**: 实时统计正向、反向通过数量
- ✅ **RESTful API**: 提供健康检查和状态查询接口
- ✅ **配置灵活**: 支持动态配置参考线等参数
- ✅ **日志完善**: 详细的日志记录和错误追踪

## 📁 项目结构

```
service/
├── app.py                  # 应用入口
├── requirements.txt        # Python依赖
├── .env.example           # 环境变量示例
├── README.md              # 项目文档
│
├── core/                  # 核心模块
│   ├── config.py         # 配置管理
│   ├── logger.py         # 日志系统
│   └── exceptions.py     # 自定义异常
│
├── api/                   # API路由
│   └── v1/
│       ├── router.py     # 路由聚合器
│       └── endpoints/    # 端点处理器
│           ├── health.py    # 健康检查
│           └── video.py     # 视频处理
│
├── schemas/               # 数据模型
│   ├── common.py         # 通用模型
│   └── video.py          # 视频相关模型
│
├── services/              # 业务逻辑层
│   └── video_service.py  # 视频处理服务
│
└── engine/                # 算法引擎层
    └── detection_engine.py  # 检测引擎
```

## 🔧 安装与配置

### 1. 安装依赖

```bash
cd service
pip install -r requirements.txt
```

### 2. 配置环境变量

```bash
cp .env.example .env
# 编辑 .env 文件，修改相应配置
```

### 3. 配置检测参数

编辑 `../deliverable_pack/Linux/code/properties.yaml` 配置文件，设置：
- 检测模型路径
- 跟踪器参数
- 参考线坐标
- 其他检测参数

## 🎯 快速开始

### 启动服务

有两种方式启动服务：

**方式1：使用启动脚本（推荐）**
```bash
# 从项目根目录启动
cd /home/kangdong/number-of-aisle-points
python3 run.py

# 或使用bash脚本
./start.sh
```

**方式2：直接使用uvicorn**
```bash
# 从项目根目录
cd /home/kangdong/number-of-aisle-points
export PYTHONPATH="${PYTHONPATH}:$(pwd)"
uvicorn service.app:app --host 0.0.0.0 --port 8000 --reload
```

**方式3：从service目录启动（需要设置PYTHONPATH）**
```bash
cd service
export PYTHONPATH="${PYTHONPATH}:$(pwd)/.."
python app.py
```

### 访问API文档

启动服务后，访问以下地址查看API文档：

- Swagger UI: http://localhost:8000/docs
- ReDoc: http://localhost:8000/redoc

### 健康检查

```bash
curl http://localhost:8000/api/v1/health
```

## 📡 WebSocket使用示例

### 连接WebSocket

```javascript
const ws = new WebSocket('ws://localhost:8000/api/v1/video/ws/video/camera_001');

ws.onopen = () => {
    console.log('WebSocket连接成功');
    
    // 发送启动消息
    ws.send(JSON.stringify({
        type: 'start',
        config: {
            ref_line: {
                point_a: [618, 766],
                point_b: [1720, 720]
            }
        }
    }));
};

ws.onmessage = (event) => {
    if (event.data instanceof Blob) {
        // 接收处理后的视频帧（二进制）
        console.log('收到处理后的视频帧');
    } else {
        // 接收JSON消息（统计信息、状态等）
        const data = JSON.parse(event.data);
        console.log('收到消息:', data);
    }
};

ws.onerror = (error) => {
    console.error('WebSocket错误:', error);
};

ws.onclose = () => {
    console.log('WebSocket连接关闭');
};
```

### 发送视频帧

```javascript
// 从视频或摄像头获取帧
const canvas = document.createElement('canvas');
const ctx = canvas.getContext('2d');
ctx.drawImage(videoElement, 0, 0, canvas.width, canvas.height);

// 转换为JPEG并发送
canvas.toBlob((blob) => {
    ws.send(blob);
}, 'image/jpeg', 0.85);
```

### 控制消息

```javascript
// 启动处理
ws.send(JSON.stringify({ type: 'start' }));

// 停止处理
ws.send(JSON.stringify({ type: 'stop' }));

// 获取统计信息
ws.send(JSON.stringify({ type: 'get_stats' }));

// 心跳
ws.send(JSON.stringify({ type: 'heartbeat' }));
```

## 🐍 Python客户端示例

```python
import asyncio
import websockets
import json
import cv2

async def video_stream_client():
    uri = "ws://localhost:8000/api/v1/video/ws/video/camera_001"
    
    async with websockets.connect(uri) as websocket:
        # 发送启动消息
        await websocket.send(json.dumps({
            "type": "start",
            "config": {}
        }))
        
        # 读取视频
        cap = cv2.VideoCapture("video.mp4")
        
        while True:
            ret, frame = cap.read()
            if not ret:
                break
            
            # 编码帧为JPEG
            success, buffer = cv2.imencode('.jpg', frame, 
                                          [cv2.IMWRITE_JPEG_QUALITY, 85])
            if success:
                # 发送视频帧
                await websocket.send(buffer.tobytes())
            
            # 接收处理后的帧
            response = await websocket.recv()
            
            if isinstance(response, bytes):
                # 处理后的视频帧
                nparr = np.frombuffer(response, np.uint8)
                processed_frame = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
                cv2.imshow('Processed', processed_frame)
            else:
                # JSON消息
                data = json.loads(response)
                print(f"统计信息: {data}")
            
            if cv2.waitKey(1) & 0xFF == ord('q'):
                break
        
        # 停止处理
        await websocket.send(json.dumps({"type": "stop"}))
        
        cap.release()
        cv2.destroyAllWindows()

asyncio.run(video_stream_client())
```

## 📊 API端点

### RESTful API

| 方法 | 路径 | 描述 |
|------|------|------|
| GET | `/` | 根路径，返回服务信息 |
| GET | `/api/v1/health` | 健康检查 |
| GET | `/api/v1/ping` | Ping测试 |
| GET | `/api/v1/video/streams/active` | 获取活动连接列表 |

### WebSocket API

| 路径 | 描述 |
|------|------|
| `/api/v1/video/ws/video/{stream_id}` | 视频流处理WebSocket端点 |

## 🔒 消息格式

### 控制消息（文本JSON）

```json
{
    "type": "start|stop|get_stats|heartbeat",
    "config": {
        // 可选的配置参数
    }
}
```

### 响应消息（文本JSON）

```json
{
    "type": "connected|status|stats|error|heartbeat",
    "data": {
        // 响应数据
    },
    "timestamp": "2026-01-31T12:00:00"
}
```

### 视频帧（二进制）

- 发送: JPEG编码的图像字节流
- 接收: JPEG编码的处理后图像字节流

## 🛠️ 配置说明

### 环境变量配置

主要配置项参见 `.env.example` 文件。

### 检测参数配置

在 `properties.yaml` 中配置：

```yaml
# 参考线设置
ref_line:
  point_a: [618, 766]     # 起点坐标
  point_b: [1720, 720]    # 终点坐标
  positive_cross_direction: null  # 正向方向

# 检测器配置
detector:
  conf_thr: 0.6           # 置信度阈值

# 跟踪器配置
tracker:
  max_missing_frames: 25  # 最大丢失帧数
```

## 📝 日志

日志文件存储在 `logs/` 目录：

- `service.log` - 服务主日志
- `video_service.log` - 视频处理日志
- `detection_engine.log` - 检测引擎日志
- `video_endpoint.log` - WebSocket端点日志

## 🐛 故障排查

### 1. 连接失败

检查：
- 服务是否正常启动
- 端口是否被占用
- 防火墙设置

### 2. 视频处理失败

检查：
- 模型文件是否存在
- 配置文件路径是否正确
- 日志文件中的错误信息

### 3. 性能问题

优化建议：
- 调整 `VIDEO_FRAME_QUEUE_SIZE`
- 降低视频分辨率
- 使用子码流代替主码流

## 📄 许可证

[添加许可证信息]

## 👥 贡献

[添加贡献指南]

## 📮 联系方式

[添加联系方式]
