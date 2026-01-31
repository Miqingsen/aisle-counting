# 🚀 过道点数服务 API 使用文档

**版本**: v1.0.0  
**更新日期**: 2026-01-31

---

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

## 快速开始

### 1. 启动服务

```bash
cd /home/kangdong/number-of-aisle-points
python run.py
```

服务将在 `http://localhost:8000` 启动

### 2. 验证服务

```bash
# 健康检查
curl http://localhost:8000/api/v1/health

# 查看API文档
浏览器打开: http://localhost:8000/docs
```

### 3. 连接WebSocket

```python
import websockets
import asyncio

async def connect():
    uri = "ws://localhost:8000/api/v1/video/ws/video/my_stream"
    async with websockets.connect(uri) as ws:
        msg = await ws.recv()
        print(msg)  # 连接成功消息

asyncio.run(connect())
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

**格式**: JPEG编码的图像字节流

**要求**:
- 编码格式: JPEG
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

## 客户端示例

### Python完整示例

```python
import asyncio
import websockets
import cv2
import json
import numpy as np

async def video_stream_client():
    uri = "ws://localhost:8000/api/v1/video/ws/video/test_camera"
    
    async with websockets.connect(uri) as ws:
        # 1. 接收连接确认
        msg = await ws.recv()
        print(json.loads(msg))
        
        # 2. 启动处理
        await ws.send(json.dumps({"type": "start"}))
        msg = await ws.recv()
        print(json.loads(msg))
        
        # 3. 打开视频源
        cap = cv2.VideoCapture("video.mp4")
        
        # 4. 发送视频流
        while cap.isOpened():
            ret, frame = cap.read()
            if not ret:
                break
            
            # 编码并发送
            success, buffer = cv2.imencode('.jpg', frame, 
                                          [cv2.IMWRITE_JPEG_QUALITY, 85])
            if success:
                await ws.send(buffer.tobytes())
            
            # 接收处理后的帧
            try:
                response = await asyncio.wait_for(ws.recv(), timeout=1.0)
                
                if isinstance(response, bytes):
                    # 处理后的视频帧
                    nparr = np.frombuffer(response, np.uint8)
                    processed_frame = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
                    cv2.imshow("Processed", processed_frame)
                    
                    if cv2.waitKey(1) & 0xFF == ord('q'):
                        break
                else:
                    # JSON消息（统计等）
                    data = json.loads(response)
                    if data['type'] == 'stats':
                        print(f"统计: {data['data']}")
                        
            except asyncio.TimeoutError:
                continue
        
        # 5. 停止处理
        await ws.send(json.dumps({"type": "stop"}))
        msg = await ws.recv()
        print(json.loads(msg))
        
        cap.release()
        cv2.destroyAllWindows()

# 运行
asyncio.run(video_stream_client())
```

### Java完整示例

```java
import org.java_websocket.client.WebSocketClient;
import org.java_websocket.handshake.ServerHandshake;
import org.json.JSONObject;
import javax.imageio.ImageIO;
import java.awt.image.BufferedImage;
import java.io.*;
import java.net.URI;
import java.nio.ByteBuffer;

public class VideoStreamClient extends WebSocketClient {
    
    public VideoStreamClient(URI serverUri) {
        super(serverUri);
    }
    
    @Override
    public void onOpen(ServerHandshake handshakedata) {
        System.out.println("连接成功");
        
        // 启动处理
        JSONObject startMsg = new JSONObject();
        startMsg.put("type", "start");
        send(startMsg.toString());
    }
    
    @Override
    public void onMessage(String message) {
        // 处理JSON消息
        try {
            JSONObject data = new JSONObject(message);
            String type = data.getString("type");
            
            switch (type) {
                case "connected":
                    System.out.println("已连接: " + data.getJSONObject("data").getString("message"));
                    break;
                case "status":
                    System.out.println("状态: " + data.getJSONObject("data").getString("message"));
                    break;
                case "stats":
                    JSONObject stats = data.getJSONObject("data");
                    System.out.println("正向: " + stats.getInt("forward_count") + 
                                     ", 反向: " + stats.getInt("backward_count") +
                                     ", 净数: " + stats.getInt("net_count"));
                    break;
                case "error":
                    System.err.println("错误: " + data.getJSONObject("data").getString("message"));
                    break;
            }
        } catch (Exception e) {
            e.printStackTrace();
        }
    }
    
    @Override
    public void onMessage(ByteBuffer bytes) {
        // 处理二进制消息（处理后的视频帧）
        try {
            byte[] imageBytes = new byte[bytes.remaining()];
            bytes.get(imageBytes);
            
            ByteArrayInputStream bais = new ByteArrayInputStream(imageBytes);
            BufferedImage frame = ImageIO.read(bais);
            
            // 显示或保存帧
            displayFrame(frame);
            
        } catch (Exception e) {
            e.printStackTrace();
        }
    }
    
    @Override
    public void onClose(int code, String reason, boolean remote) {
        System.out.println("连接关闭: " + reason);
    }
    
    @Override
    public void onError(Exception ex) {
        System.err.println("错误: " + ex.getMessage());
    }
    
    // 发送视频帧
    public void sendFrame(BufferedImage frame) {
        try {
            ByteArrayOutputStream baos = new ByteArrayOutputStream();
            ImageIO.write(frame, "jpg", baos);
            byte[] imageBytes = baos.toByteArray();
            send(imageBytes);
        } catch (Exception e) {
            e.printStackTrace();
        }
    }
    
    // 停止处理
    public void stopProcessing() {
        JSONObject stopMsg = new JSONObject();
        stopMsg.put("type", "stop");
        send(stopMsg.toString());
    }
    
    private void displayFrame(BufferedImage frame) {
        // 实现显示逻辑
    }
    
    public static void main(String[] args) throws Exception {
        URI uri = new URI("ws://localhost:8000/api/v1/video/ws/video/camera_001");
        VideoStreamClient client = new VideoStreamClient(uri);
        client.connect();
        
        // 等待连接
        Thread.sleep(1000);
        
        // 发送视频帧...
        // （从摄像头或视频文件获取帧并发送）
        
        // 停止
        client.stopProcessing();
        Thread.sleep(1000);
        client.close();
    }
}
```

---

## 性能参考

### 测试环境

- CPU: 根据实际情况
- GPU: CUDA支持（推荐）
- 内存: 8GB+
- 网络: 局域网

### 性能指标

#### 高清模式 (2560x1440)

| 指标 | 数值 |
|------|------|
| 处理帧率 | 10-12 FPS |
| 单帧大小 | 600-650 KB |
| 网络带宽 | 6-8 MB/s |
| 处理延迟 | 80-100ms |

#### 标清模式 (1280x720，推荐)

| 指标 | 数值 |
|------|------|
| 处理帧率 | 20-25 FPS |
| 单帧大小 | 150-200 KB |
| 网络带宽 | 3-5 MB/s |
| 处理延迟 | 40-50ms |

### 优化建议

1. **使用子码流**
   ```yaml
   # deliverable_pack/Linux/code/properties.yaml
   rtsp_reader:
     stream_type: 1  # 子码流
   ```

2. **调整JPEG质量**
   ```python
   # 降低JPEG质量可提升速度
   cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, 70])
   ```

3. **控制发送帧率**
   ```python
   # 不要发送超过25 FPS
   await asyncio.sleep(0.04)  # ~25 FPS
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

---

## 相关文档

| 文档 | 说明 |
|------|------|
| `QUICKSTART.md` | 快速启动指南 |
| `视频流格式说明.md` | 详细的视频流格式说明 |
| `测试验证报告.md` | 测试结果和性能数据 |
| `项目完成总结.md` | 项目整体介绍 |
| `海康威视实时测试说明.md` | 海康摄像头集成指南 |

---

## 技术支持

### 在线文档

- API交互式文档: http://localhost:8000/docs
- ReDoc文档: http://localhost:8000/redoc


