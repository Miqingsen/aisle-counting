# 实时RTSP点数接口

## 1. 接口说明

`POST /api/v1/video/realtime/process`

该接口用于平台提交实时点数任务。可以传完整 `streamUrl`，也可以由服务端根据摄像头参数拼接 RTSP 地址。

业务接口需携带 `X-API-Key: <API_TOKEN>`。

## 2. 请求字段

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `taskId` / `task_id` | string | 是 | 平台任务 ID |
| `streamUrl` / `stream_url` | string | 否 | 完整输入流地址；传入后优先使用，支持公司中继的 HTTP-FLV |
| `streamIp` / `stream_ip` | string | 是 | 摄像头 IP 或公网映射地址 |
| `streamPort` / `stream_port` | string | 是 | RTSP 端口 |
| `username` | string | 是 | RTSP 用户名 |
| `password` | string | 是 | RTSP 密码 |
| `startTime` / `start_time` | string | 是 | 开始时间 |
| `endTime` / `end_time` | string | 是 | 结束时间 |
| `needVideo` / `need_video` | bool | 否 | 是否保存结果视频 |
| `config` | object | 否 | 临时覆盖配置 |

示例：

```json
{
  "taskId": "336",
  "streamUrl": "http://127.0.0.1:8018/live/task_336.flv",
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

使用 `streamUrl` 时，`streamIp`、`streamPort`、`username`、`password` 可不传。

## 3. 返回示例

```json
{
  "success": true,
  "message": "实时点数任务已提交",
  "task_id": "336",
  "taskId": "336",
  "stream_id": "336",
  "streamId": "336",
  "playUrl": "http://192.168.3.159:8080/live/336.flv",
  "streamOutput": "rtmp://192.168.3.159/live/336",
  "streamFormat": "flv",
  "videoTransport": "http-flv"
}
```

## 4. RTSP 和推流

默认 RTSP URL 由 `build_rtsp_stream_url` 拼接。默认结果推流配置：

推荐生产链路是公司服务器就近拉 RTSP、转为 HTTP-FLV，再通过 SSH 反向隧道提供给 AutoDL：

```text
公司 SRS -> http://127.0.0.1:8018/live/task_{taskId}.flv -> AutoDL
```

若 `startTime` 在未来，AutoDL 会提前约 20 秒连接并消费中继帧进行预热；预热帧不计数、不录像，正式时间才开始推理。

```text
REALTIME_RECORD_STREAM_OUTPUT=rtmp://192.168.3.159/live/replay
REALTIME_RECORD_STREAM_PLAY_BASE_URL=http://192.168.3.159:8080
```

当任务 ID 为 `336` 时，会转换为：

```text
streamOutput = rtmp://192.168.3.159/live/336
playUrl      = http://192.168.3.159:8080/live/336.flv
```

如果不需要平台实时预览，可关闭推流或只保留本地 mp4。

## 5. 准入控制

提交实时任务前会检查：

- 当前活跃流数量是否超过 `MAX_CONCURRENT_STREAMS`。
- 系统内存是否超过 `MAX_SYSTEM_MEMORY_PERCENT`。
- 并发管理器是否能成功注册 stream。

拒绝时返回 `429 Too Many Requests` 或 `503 Service Unavailable`。

## 6. 结束条件

实时任务会在以下情况结束：

- 到达 `endTime`。
- RTSP 流读取结束或异常中断。
- 流水线发生不可恢复错误。
- 服务进程停止。

结束后会注销并发流，更新 progress，并发送完成回调。

## 7. 排障

| 问题 | 检查项 |
| --- | --- |
| 提交返回 429 | `/streams/capacity`，系统内存阈值和活跃流数量 |
| 等很久才开始 | `startTime` 是否在未来，日志里会显示 wait 时间 |
| 保存视频正常但 fps 日志低 | 可能按时间同步拉流，实时链路看最终帧率和结束时间是否正确 |
| 预览地址 404 | `outputs/videos`、RTMP 服务、`REALTIME_RECORD_STREAM_PLAY_BASE_URL` |
| 没有完成回调 | taskId 是否为数字，callback env 和回调地址是否正确 |
