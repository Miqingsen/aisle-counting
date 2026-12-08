# 实时RTSP流水线

## 1. 目标

实时 RTSP 流水线用于平台创建一段时间范围内的实时点数任务。服务端负责等待开始时间、拉流、点数、保存视频、推流预览和结束回调。

## 2. 时间控制

任务包含 `startTime` 和 `endTime`。如果任务提交时距离开始时间还有一段时间，日志会显示等待时间，例如：

```text
[RTSPRealtime] wait 47.7s until start
```

到达结束时间后应主动停止，不能无限录制。

## 3. 解码

实时链路把 RTSP 解码成 `1280x720` 工作帧。底层可以使用 ffmpeg/pyav，重点是对外保持统一画面尺寸。

配置：

```text
REALTIME_DECODE_WIDTH=1280
REALTIME_DECODE_HEIGHT=720
REALTIME_FFMPEG_VF=scale=1280:720:force_original_aspect_ratio=decrease,pad=1280:720:(ow-iw)/2:(oh-ih)/2
```

## 4. 计数

实时链路复用 `CountingEngine`，因此检测、ByteTrack、stable tracker 与历史链路保持一致。若历史和实时同一段视频结果不一致，优先检查：

- 是否同一权重。
- 是否同一输入尺寸。
- 是否同一 tracker 参数。
- 是否同一方向配置。
- 实时解码是否丢帧或重复帧。

## 5. 输出

实时任务可能产生三类输出：

1. 本地任务目录：`outputs/realtime_tasks/{task_id}`。
2. 对外 mp4：`outputs/videos/{filename}.mp4`。
3. 预览流：RTMP/HTTP-FLV。

平台如果请求 `/videos/{filename}` 404，检查文件是否已经复制到 `outputs/videos`。

实时预览通过独立的 FFmpeg FIFO 输出推送。首次连接失败、连接超时或中途断开时持续重连，重试间隔 1 秒，恢复时从关键帧开始播放。预览队列最多保留 60 个编码包，满时丢弃预览包，避免网络阻塞拖住本地 MP4；本地录像不通过这个队列，不丢弃录像帧。编码使用低延迟设置，减少等待画面和触发 SRS 发布超时的机会。

`need_video=false` 只关闭 MP4 保存；配置了推流地址时仍生成实时预览。预览在任务结束后停止，已结束任务应播放结果 MP4。播放器在 HTTP-FLV 连接断开后也需要重新加载同一个播放地址，后端重推不能恢复浏览器已关闭的连接。

回归验证：`python -m unittest aisle_count.tests.test_realtime_preview -v`。测试使用本机独立 RTMP 端口，覆盖首次连接失败恢复、播放中接收端重启、预览不可达时录像帧数完整、不保存视频时仍可预览；不调用摄像头、模型或平台回调。

## 6. 性能日志

实时日志中常见字段：

| 字段 | 说明 |
| --- | --- |
| `frames` | 已处理帧数 |
| `fps` | 当前处理速度 |
| `forward/backward/net` | 计数 |
| `frame_q` | 解码到处理队列 |
| `writer_q` | 写视频队列 |
| `engine_ms` | 单帧算法耗时 |
| `writer_write_ms` | 写视频耗时 |

如果 fps 低但输出视频时间正常，可能是按实时等待计算的平均值，不一定代表算法吞吐不足。若队列持续满，才需要看瓶颈。

## 7. WebSocket 与 RTSP 的区别

RTSP 链路：服务端拉流，适合正式任务。

WebSocket 二进制链路：客户端推帧，只保留兼容，不建议新接入。
