# 过道点数服务API

基于FastAPI和WebSocket的实时视频流处理和点数服务，支持自动内存管理和视频分段合并。

## 🚀 功能特性

- ✅ **WebSocket实时通信**: 接收原始视频流（JPEG/H.264/H.265），返回处理后的视频流
- ✅ **目标检测与跟踪**: 基于YOLO和ByteTrack的猪只检测和跟踪
- ✅ **过道点数统计**: 实时统计正向、反向通过数量
- ✅ **自动内存管理**: 智能分段视频生成，防止内存泄漏
- ✅ **视频自动合并**: 多分段自动合并为完整视频，后端无需修改
- ✅ **超时保护**: WebSocket空闲超时和连接时长限制
- ✅ **历史视频处理**: 支持离线视频点数分析
- ✅ **回调通知**: 处理完成后自动回调后端接口
- ✅ **进度上报**: HTTP查询和WebSocket实时推送任务进度
- ✅ **遮挡检测**: 检测非猪物体遮挡并保存异常帧
- ✅ **RESTful API**: 提供健康检查和状态查询接口
- ✅ **配置灵活**: 支持动态配置参考线等参数
- ✅ **日志完善**: 详细的日志记录和内存监控

## ⚡ 新功能（v1.1.0）

### 内存优化
- **自动分段生成**: 每1000帧自动生成视频分段，释放内存
- **视频自动合并**: stop时自动合并所有分段为完整视频
- **内存监控**: 实时监控进程内存占用和变化
- **强制垃圾回收**: 关键节点自动触发GC
- **H.264缓冲区保护**: 防止解码缓冲区无限增长

### 超时保护
- **空闲超时**: 5分钟无消息自动断开（可配置）
- **连接时长限制**: 最长2小时自动断开（可配置）
- **定时检测**: 每30秒检查连接状态

### 性能提升
- **跟踪对象清理**: 定期清理过期跟踪状态
- **帧跳过支持**: 可选择性保存帧以降低内存
- **优化日志**: 减少冗余日志输出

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
│   ├── stream_decoder.py # 视频流解码器（支持H.264/H.265）
│   └── exceptions.py     # 自定义异常
│
├── api/                   # API路由
│   └── v1/
│       ├── router.py     # 路由聚合器
│       └── endpoints/    # 端点处理器
│           ├── health.py    # 健康检查
│           ├── video.py     # 视频处理WebSocket
│           ├── history.py   # 历史视频处理
│           └── debug.py     # 调试日志
│
├── schemas/               # 数据模型
│   ├── common.py         # 通用模型
│   ├── video.py          # 视频相关模型
│   └── config.py         # 配置模型
│
├── services/              # 业务逻辑层
│   ├── video_service.py  # 实时视频处理服务
│   └── history_video_service.py  # 历史视频处理服务
│
├── engine/                # 算法引擎层
│   └── detection_engine.py  # 检测引擎
│
├── utils/                 # 工具模块
│   └── memory_monitor.py # 内存监控工具
│
├── docs/                  # 文档
│   ├── API使用文档.md
│   ├── 内存优化说明.md
│   ├── 内存泄漏紧急修复.md
│   ├── 历史视频点数功能说明.md
│   ├── 进度上报接口文档.md
│   ├── 进度功能使用指南.md
│   ├── 遮挡检测功能说明.md
│   └── 视频传输质量问题报告.md
│
└── output/                # 输出目录
    └── videos/            # 生成的视频文件
```

## 🔧 安装与配置

### 1. 系统依赖

```bash
# Ubuntu/Debian
sudo apt update
sudo apt install ffmpeg python3-pip

# CentOS/RHEL
sudo yum install ffmpeg python3-pip
```

### 2. 安装Python依赖

```bash
cd service
pip install -r requirements.txt
```

**主要依赖：**
- fastapi==0.109.0
- uvicorn[standard]==0.27.0
- opencv-python==4.9.0.80
- httpx==0.26.0
- psutil==5.9.8 (内存监控)

### 3. 配置环境变量

```bash
cp .env.example .env
# 编辑 .env 文件，修改相应配置
```

**重要配置项：**
```env
# 内存优化
MAX_FRAMES_IN_MEMORY=1000        # 最大帧数（约1.5-2分钟@10fps）
FRAME_SKIP_INTERVAL=1            # 跳帧间隔（1=不跳帧）

# WebSocket超时
WEBSOCKET_IDLE_TIMEOUT=300       # 空闲超时（秒）
WEBSOCKET_MAX_CONNECTION_TIME=7200  # 最大连接时长（秒）

# 回调配置
CALLBACK_ENV=beta                # beta/online
CALLBACK_URL_BETA=http://...     # Beta环境回调URL
VIDEO_BASE_URL=http://...        # 视频访问URL
```

### 4. 配置检测参数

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

### 查询任务进度

```bash
# 查询单个任务
curl http://localhost:8000/api/v1/progress/tasks/123/progress

# 查询所有任务
curl http://localhost:8000/api/v1/progress/tasks/progress/all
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
| POST | `/api/v1/history/process` | 历史视频处理 |
| GET | `/videos/{filename}` | 访问生成的视频文件 |

### WebSocket API

| 路径 | 描述 |
|------|------|
| `/api/v1/video/ws/video/{stream_id}` | 视频流处理WebSocket端点 |

### 历史视频处理示例

```bash
curl -X POST "http://localhost:8000/api/v1/history/process" \
  -H "Content-Type: application/json" \
  -d '{
    "task_id": "task_001",
    "video_url": "http://example.com/video.mp4",
    "config": {}
  }'
```

## 🎥 视频格式支持

### 实时流输入格式
- JPEG图像（推荐）
- PNG图像
- H.264裸码流
- H.265裸码流

### 输出视频格式
- MP4 (H.264编码)
- 自动分段 + 合并（透明）

### 分段视频处理

**工作原理：**
1. 每1000帧自动生成一个分段（防止内存溢出）
2. stop时自动合并所有分段为完整视频
3. 删除分段文件，只保留最终视频
4. 回调返回单个完整视频URL（后端无需修改）

**示例：**
```
视频流3分钟（1800帧）
→ seg1.mp4 (1000帧)
→ seg2.mp4 (800帧)
→ 自动合并为 merged.mp4
→ 删除seg1, seg2
→ 回调: videoUrl = merged.mp4
```

## 📈 内存监控

### 实时监控命令

```bash
# 方法1：使用top
top -p $(pgrep -f "uvicorn.*app:app")

# 方法2：监控日志
tail -f service/logs/app.log | grep "内存监控"

# 方法3：查看进程内存
ps aux | grep uvicorn | grep -v grep
```

### 监控指标

服务自动记录关键节点的内存使用：
- 初始化完成
- 达到帧数上限
- 生成分段前后
- 强制清空时

**正常内存占用：**
- 启动：< 500MB
- 运行30分钟：500MB - 1.5GB
- 长期运行：稳定在 1-2GB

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

**现象：** WebSocket无法连接

**检查：**
- 服务是否正常启动：`ps aux | grep uvicorn`
- 端口是否被占用：`lsof -i :8000`
- 防火墙设置：`sudo ufw status`
- 日志错误：`tail -f service/logs/app.log`

### 2. 视频处理失败

**现象：** 收不到处理后的视频帧

**检查：**
- 模型文件是否存在：`ls -la ../deliverable_pack/Linux/weights/`
- 配置文件路径是否正确
- 日志文件中的错误信息
- 输入视频格式是否支持

### 3. 内存持续增长

**现象：** 进程内存占用持续增长

**检查：**
```bash
# 实时监控内存
watch -n 2 "ps aux | grep uvicorn | grep -v grep"

# 查看内存日志
grep "内存监控" service/logs/app.log | tail -20

# 查看分段日志
grep "分段\|合并" service/logs/app.log | tail -20
```

**解决方案：**
1. 确认`MAX_FRAMES_IN_MEMORY`设置合理（默认1000）
2. 启用跳帧：`FRAME_SKIP_INTERVAL=2`
3. 降低连接时长限制
4. 重启服务

### 4. 视频合并失败

**现象：** 日志显示"视频合并失败"

**原因：** ffmpeg未安装或不可用

**解决：**
```bash
# 安装ffmpeg
sudo apt install ffmpeg  # Ubuntu/Debian
sudo yum install ffmpeg  # CentOS/RHEL

# 验证安装
ffmpeg -version
```

### 5. WebSocket超时断开

**现象：** 连接自动断开，日志显示"空闲超时"

**原因：** 长时间未发送数据

**解决：**
1. 增大超时时间：`WEBSOCKET_IDLE_TIMEOUT=600`（10分钟）
2. 客户端定期发送心跳：
   ```javascript
   setInterval(() => {
       ws.send(JSON.stringify({type: 'heartbeat'}));
   }, 60000);  // 每分钟发送一次
   ```

### 6. 回调失败

**现象：** 日志显示"回调失败: code=1401"

**检查：**
- 回调URL是否正确
- 后端服务是否可访问
- taskId是否有效
- 网络连接是否正常

### 7. 性能问题

**优化建议：**
- 调整帧数限制：`MAX_FRAMES_IN_MEMORY=500`（降低内存）
- 启用跳帧：`FRAME_SKIP_INTERVAL=2`（减半内存和处理量）
- 降低视频分辨率
- 使用子码流代替主码流
- 限制并发连接：`WS_MAX_CONNECTIONS=5`

## 📚 相关文档

- [API使用文档](docs/API使用文档.md) - 详细的API说明
- [进度上报接口文档](docs/进度上报接口文档.md) - 任务进度查询和上报
- [进度功能使用指南](docs/进度功能使用指南.md) - 进度功能快速入门
- [遮挡检测功能说明](docs/遮挡检测功能说明.md) - 异常帧检测和保存
- [内存优化说明](docs/内存优化说明.md) - 内存优化策略和配置
- [内存泄漏紧急修复](docs/内存泄漏紧急修复.md) - 内存泄漏问题诊断和修复
- [历史视频功能](docs/历史视频点数功能说明.md) - 离线视频处理说明
- [视频传输质量问题报告](docs/视频传输质量问题报告.md) - 视频质量分析

## 🔄 版本历史

### v1.1.0 (2026-02-26)
- ✨ 新增自动内存管理和视频分段合并
- ✨ 新增WebSocket超时保护机制
- ✨ 新增内存监控工具
- 🐛 修复H.264缓冲区内存泄漏
- 🐛 修复帧列表无限增长问题
- 🐛 修复跟踪对象未清理问题
- ⚡ 优化视频生成性能
- 📝 完善文档和故障排查指南

### v1.0.0
- 🎉 初始版本发布
- ✅ 基础WebSocket视频流处理
- ✅ YOLO目标检测
- ✅ ByteTrack跟踪
- ✅ 过道点数统计

## 📄 许可证

[添加许可证信息]

## 👥 贡献

[添加贡献指南]

## 📮 联系方式

[添加联系方式]
