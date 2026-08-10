# WebSocket二进制兼容接口

## 1. 定位

WebSocket 二进制帧接口用于兼容旧平台推帧接入方式。当前推荐新接入使用 HTTP RTSP 实时任务，因为 RTSP 链路由服务端统一控制解码、时间段、推流、任务结束和资源释放。

## 2. 地址

```text
WS /api/v1/video/ws/video/{stream_id}
```

WebSocket 需要 API Token，可通过握手请求头或查询参数传递：

```text
WS /api/v1/video/ws/video/{stream_id}?apiKey=<API_TOKEN>
```

连接成功：

```json
{
  "type": "connected",
  "data": {
    "stream_id": "101",
    "message": "连接成功，准备接收视频流",
    "compatMode": "websocket-binary"
  }
}
```

## 3. 控制消息

启动：

```json
{
  "type": "start",
  "taskId": "101",
  "needVideo": true,
  "config": {
    "need_realtime_video": true
  }
}
```

查询统计：

```json
{"type": "get_stats"}
```

心跳：

```json
{"type": "heartbeat"}
```

停止：

```json
{"type": "stop"}
```

控制消息推荐用文本帧发送。如果旧客户端把 JSON 控制消息误发成二进制，服务会尝试解码并按控制消息处理。

## 4. 二进制帧

当前兼容层支持 JPEG/PNG/BMP/WebP 等图片字节，也支持 H264/H265 Annex-B 裸码流。每帧处理顺序：

1. 解码 payload 为 BGR frame。
2. resize/letterbox 到 `1280x720` 工作画面。
3. 懒加载 `CountingEngine`。
4. 执行检测、追踪、计数。
5. 如果 `need_realtime_video=true`，回传 JPEG 可视化帧。
6. 每 30 帧返回一次 stats。

stats 示例：

```json
{
  "type": "stats",
  "data": {
    "taskId": "101",
    "forward_count": 3,
    "backward_count": 1,
    "net_count": 2,
    "total_tracked": 8,
    "frame_count": 300,
    "compatMode": "websocket-binary"
  }
}
```

## 5. 不作为主链路的原因

- 客户端推帧时，服务端较难统一保证帧率、时间段和断线恢复。
- H264/H265 packet 虽已兼容，但依赖连续码流和 ffmpeg 解码状态，出错时排障成本仍高。
- HTTP RTSP 链路更适合平台任务调度、进度、回调、推流和资源控制。

因此 WebSocket 二进制帧只作为兼容项保留，后续新功能优先补到 RTSP 主链路。
