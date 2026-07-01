# 服务Smoke测试

## 1. 路由 smoke

服务启动后执行：

```bash
cd /mnt/sdc/deepseek_vllm/fengshuisheng/Project-Refactoring/number-of-aisle-points
/mnt/sdc/deepseek_vllm/fengshuisheng/envs/YOLO/bin/python service/tests/test_routes_smoke.py   --base-url http://127.0.0.1:8000
```

预期：

```text
OK 200 root
OK 200 health
OK 200 capacity
OK 200 active streams
OK 200 all progress
summary: ok=5 failed=0
```

## 2. 队列 smoke

```bash
/mnt/sdc/deepseek_vllm/fengshuisheng/envs/YOLO/bin/python service/tests/test_queue_smoke.py
```

用于验证 QueueManager、任务排队和基础状态更新。

## 3. capacity 接口

```bash
curl http://127.0.0.1:8000/api/v1/video/streams/capacity
```

重点看：

- `can_accept_new_stream`
- `active_streams`
- `max_concurrent_streams`
- `system_memory_percent`
- `available_slots`

## 4. progress 接口

```bash
curl http://127.0.0.1:8000/api/v1/progress/tasks/progress/all
```

用于确认任务是否创建、是否卡在 queued/processing、是否完成或失败。

## 5. 视频静态访问

如果 result 里有：

```text
output_video_url=http://192.168.3.159:8000/videos/xxx.mp4
```

本机可先测：

```bash
curl -I http://127.0.0.1:8000/videos/xxx.mp4
```

返回 `200` 且 `content-type: video/mp4` 才说明静态文件发布正常。

## 6. 常见失败

| 失败 | 可能原因 |
| --- | --- |
| routes smoke 连接失败 | 服务未启动或端口不对 |
| capacity 返回不可接收 | 系统内存超过阈值或并发满 |
| progress 没任务 | 请求没打到当前服务，或服务重启清空了内存态任务 |
| 视频 404 | 文件没有发布到 `outputs/videos`，或 URL base 不对 |
