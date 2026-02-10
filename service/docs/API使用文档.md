# 🚀 过道点数服务 API 使用文档


## 📋 目录

- [概述](#概述)
- [快速开始](#快速开始)
- [API端点](#api端点)
- [WebSocket通信协议](#websocket通信协议)
- [数据格式](#数据格式)
- [错误处理](#错误处理)
- [客户端示例](#客户端示例)
- [FAQ](#faq)

---

## 概述

过道点数服务提供基于WebSocket的实时视频流处理API，支持：

- ✅ 实时视频流接收和处理
- ✅ YOLO目标检测
- ✅ ByteTrack多目标跟踪
- ✅ 过道计数统计
- ✅ 处理后视频流返回
- ✅ 实时统计数据推送

### 系统架构

```
客户端 (Java/Python/...)
    ↓ WebSocket
API服务 (FastAPI)
    ↓
检测引擎 (YOLO + ByteTrack)
    ↓
返回处理结果
```

---


## API端点

### HTTP端点

#### 1. 健康检查

**端点**: `GET /api/v1/health`

**描述**: 检查服务是否正常运行

**响应**:
```json
{
  "status": "healthy",
  "data": {
    "service": "过道点数服务API",
    "version": "1.0.0",
    "status": "running"
  },
  "timestamp": "2026-01-31T12:00:00.000000"
}
```

**示例**:
```bash
curl http://localhost:8000/api/v1/health
```

---

### WebSocket端点

#### 1. 视频流处理

**端点**: `WS /api/v1/video/ws/video/{stream_id}`

**参数**:
- `stream_id` (路径参数): 视频流唯一标识符，用于区分不同的视频源

**描述**: 实时视频流处理的WebSocket连接

**连接URL示例**:
```
ws://localhost:8000/api/v1/video/ws/video/camera_001
ws://localhost:8000/api/v1/video/ws/video/entrance_main
```

---

## WebSocket通信协议

### 连接流程

```
1. 客户端发起WebSocket连接
   ↓
2. 服务器返回 connected 消息
   ↓
3. 客户端发送 start 命令
   ↓
4. 服务器返回 status 消息（已启动）
   ↓
5. 开始视频流传输循环:
   a. 客户端发送视频帧（二进制）
   b. 服务器返回处理后帧（二进制）
   c. 服务器推送统计信息（JSON，每30帧）
   ↓
6. 客户端发送 stop 命令
   ↓
7. 服务器返回 status 消息（已停止）
   ↓
8. 断开连接
```

### 消息类型

WebSocket支持两种消息类型：

1. **JSON文本消息** - 用于控制和状态通信
2. **二进制消息** - 用于视频帧传输

---

## 数据格式

### 1. 客户端发送格式

#### 1.1 控制消息（JSON）

##### 启动处理

```json
{
  "type": "start",
  "config": {
    "ref_line": {
      "point_a": [618, 766],
      "point_b": [1720, 720]
    },
    "positive_cross_direction": 1
  }
}
```

**字段说明**:
- `type`: 固定为 `"start"`
- `config` (可选): 配置参数
  - `ref_line`: 参考线配置
    - `point_a`: 起点坐标 [x, y]
    - `point_b`: 终点坐标 [x, y]
  - `positive_cross_direction`: 正向方向（1或-1，可选）

##### 停止处理

```json
{
  "type": "stop"
}
```

##### 获取统计

```json
{
  "type": "get_stats"
}
```

##### 心跳

```json
{
  "type": "heartbeat"
}
```

**建议**: 每30秒发送一次心跳以保持连接

#### 1.2 视频帧（二进制）

**支持格式**:
1. **JPEG/PNG编码图像** (推荐)
2. **H.264/H.265裸码流** (新增支持)

##### 方式1: JPEG/PNG编码图像

**要求**:
- 编码格式: JPEG或PNG
- 质量参数: 70-90（推荐85）
- 颜色空间: BGR或RGB
- 数据类型: bytes

**Python示例**:
```python
import cv2

# 获取视频帧
frame = get_frame_from_camera()

# 编码为JPEG
success, buffer = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, 85])

if success:
    # 发送二进制数据
    await websocket.send(buffer.tobytes())
```

**Java示例**:
```java
import javax.imageio.ImageIO;
import java.awt.image.BufferedImage;
import java.io.ByteArrayOutputStream;

// 获取视频帧
BufferedImage frame = getFrameFromCamera();

// 编码为JPEG
ByteArrayOutputStream baos = new ByteArrayOutputStream();
ImageIO.write(frame, "jpg", baos);
byte[] imageBytes = baos.toByteArray();

// 发送二进制数据
websocket.sendBinary(ByteBuffer.wrap(imageBytes));
```

##### 方式2: H.264/H.265裸码流（直接发送）

**要求**:
- 编码格式: H.264或H.265
- 数据格式: NAL单元（带起始码 00 00 00 01 或 00 00 01）
- 数据类型: bytes
- **注意**: 服务器会自动识别并解码H.264/H.265数据

**Java示例（海康SDK）**:
```java
// 设置裸码流回调
NET_DVR_SetESRealPlayCallBack(lRealHandle, new fPlayESCallBack() {
    @Override
    public void invoke(int lPreviewHandle, NET_DVR_PACKET_INFO_EX pstruPackInfo, Pointer pUser) {
        // 直接发送裸码流数据
        byte[] frameData = pstruPackInfo.pPacketBuffer.getByteArray(0, pstruPackInfo.dwPacketSize);
        
        // 通过WebSocket发送（无需编码转换）
        websocket.sendBinary(ByteBuffer.wrap(frameData));
    }
}, null);
```

**优势**:
- 无需客户端解码再编码，减少CPU占用
- 保留原始视频质量
- 降低网络带宽（相比JPEG）
- 支持时间戳信息（通过NAL单元）

---

### 2. 服务器返回格式

#### 2.1 连接成功消息

```json
{
  "type": "connected",
  "data": {
    "stream_id": "camera_001",
    "message": "连接成功，准备接收视频流"
  },
  "timestamp": "2026-01-31T12:00:00.000000"
}
```

#### 2.2 状态消息

```json
{
  "type": "status",
  "data": {
    "status": "started",
    "message": "视频流处理已开始"
  },
  "timestamp": "2026-01-31T12:00:01.000000"
}
```

**status可能的值**:
- `"started"`: 处理已开始
- `"stopped"`: 处理已停止

#### 2.3 统计信息消息

```json
{
  "type": "stats",
  "data": {
    "forward_count": 120,
    "backward_count": 5,
    "net_count": 115,
    "total_tracked": 15,
    "is_crowded": false,
    "frame_count": 5000,
    "timestamp": "2026-01-31T12:00:30.000000"
  },
  "timestamp": "2026-01-31T12:00:30.000000"
}
```

**字段说明**:
- `forward_count`: 正向通过数量
- `backward_count`: 反向通过数量
- `net_count`: 净通过数量（正向 - 反向）
- `total_tracked`: 当前跟踪的目标数量
- `is_crowded`: 是否处于拥挤状态
- `frame_count`: 已处理的帧数
- `timestamp`: 统计时间戳

**推送频率**: 每处理30帧推送一次（约1-2秒）

#### 2.4 心跳响应

```json
{
  "type": "heartbeat",
  "data": {},
  "timestamp": "2026-01-31T12:00:05.000000"
}
```

#### 2.5 错误消息

```json
{
  "type": "error",
  "data": {
    "message": "处理消息失败",
    "details": "具体错误信息"
  },
  "timestamp": "2026-01-31T12:00:10.000000"
}
```

#### 2.6 处理后的视频帧（二进制）

**格式**: JPEG编码的图像字节流

**内容**: 包含检测框、跟踪ID、统计信息等的渲染后图像

**频率**: 每发送一帧，返回一帧

**Python接收示例**:
```python
response = await websocket.recv()

if isinstance(response, bytes):
    # 这是处理后的视频帧
    nparr = np.frombuffer(response, np.uint8)
    processed_frame = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
    
    # 显示或保存
    cv2.imshow("Processed", processed_frame)
```

**Java接收示例**:
```java
ByteBuffer message = websocket.receiveBinary();

if (message != null) {
    // 解码JPEG
    byte[] imageBytes = new byte[message.remaining()];
    message.get(imageBytes);
    
    ByteArrayInputStream bais = new ByteArrayInputStream(imageBytes);
    BufferedImage processedFrame = ImageIO.read(bais);
    
    // 显示或保存
    displayFrame(processedFrame);
}
```

---

## 错误处理

### HTTP错误码

| 错误码 | 说明 | 处理建议 |
|-------|------|---------|
| 400 | 请求参数错误 | 检查请求格式 |
| 404 | 端点不存在 | 检查URL路径 |
| 500 | 服务器内部错误 | 查看服务器日志 |
| 503 | 服务不可用 | 稍后重试 |

### WebSocket错误

#### 连接错误

**错误**: 无法建立连接

**可能原因**:
- 服务未启动
- URL错误
- 网络问题

**处理建议**:
```python
try:
    async with websockets.connect(uri) as ws:
        # 处理逻辑
        pass
except websockets.exceptions.ConnectionClosed:
    print("连接已关闭")
    # 实现重连逻辑
except Exception as e:
    print(f"连接错误: {e}")
```

#### 消息处理错误

**错误**: 收到error类型消息

**处理建议**:
```python
data = json.loads(msg)
if data['type'] == 'error':
    print(f"错误: {data['data']['message']}")
    print(f"详情: {data['data'].get('details', 'N/A')}")
    # 根据错误类型决定是否重试
```


---


## FAQ

### Q1: 为什么连接后没有响应？

**A**: 检查是否发送了 `start` 命令。服务器在收到 `start` 命令后才开始处理视频流。

### Q2: 视频帧处理速度慢怎么办？

**A**: 
- 使用子码流（stream_type=1）
- 降低视频分辨率
- 降低JPEG质量
- 检查GPU是否启用

### Q3: 如何判断消息是视频帧还是JSON？

**A**: 
```python
msg = await ws.recv()
if isinstance(msg, bytes):
    # 视频帧
    pass
else:
    # JSON消息
    data = json.loads(msg)
```

### Q4: 统计数据多久推送一次？

**A**: 每处理30帧推送一次，通常是1-2秒。也可以主动发送 `get_stats` 命令查询。

### Q5: 连接断开后如何重连？

**A**: 
```python
import backoff

@backoff.on_exception(backoff.expo, Exception, max_tries=5)
async def connect_with_retry():
    async with websockets.connect(uri) as ws:
        # 处理逻辑
        pass
```

### Q6: 支持多个客户端同时连接吗？

**A**: 是的，每个客户端使用不同的 `stream_id` 即可。

### Q7: 如何修改参考线位置？

**A**: 在 `start` 命令中发送配置：
```json
{
  "type": "start",
  "config": {
    "ref_line": {
      "point_a": [100, 200],
      "point_b": [500, 200]
    }
  }
}
```

### Q8: 日志文件在哪里？

**A**: 
- 服务日志: `service/logs/service.log`
- 视频处理日志: `service/logs/video_service.log`
- 检测引擎日志: `service/logs/detection_engine.log`
- WebSocket日志: `service/logs/video_endpoint.log`
- 海康客户端日志: `logs/hikvision_client.log`（测试时）

### Q9: 为什么帧率只有5 FPS左右？

**A**: 可能的原因和解决方案：
1. **海康SDK限制**: 部分摄像头默认限制子码流帧率，使用主码流可能更快
2. **网络延迟**: 检查网络连接质量
3. **处理瓶颈**: 
   - 使用GPU加速（CUDA）
   - 降低检测模型尺寸（640而非1280）
   - 降低输出分辨率
4. **摄像头配置**: 在摄像头端设置更高的帧率

### Q10: 为什么有帧丢失（发送168帧但只接收147帧）？

**A**: 这是正常现象，原因包括：
1. **处理延迟**: 服务端处理速度略慢于发送速度
2. **网络波动**: WebSocket传输时的正常波动
3. **队列溢出**: 当处理队列满时会丢弃旧帧
4. **缓冲机制**: 为保证实时性，系统会主动丢弃过时的帧

**优化建议**:
- 控制发送速度与处理速度匹配
- 使用更快的模型（640）
- 监控 `stats` 消息中的队列状态

---
