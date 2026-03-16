# GIL阻塞问题修复说明

## 问题描述

### 现象
在实时视频处理过程中,当触发分段视频生成(达到1000帧)后:
- 客户端停止接收新帧长达30+秒
- 服务端日志显示主进程发送帧中断
- 客户端因超时断开连接

### 时间线分析
```
09:26:21.436 - 触发后台分段生成(1000帧)
09:26:21.514 - 发送帧1000
09:26:53.594 - 发送帧1001  ← 中间间隔32秒!
```

## 根本原因

虽然使用了`asyncio.create_task()`将分段视频生成提交到后台任务,但任务中的两个操作仍然会阻塞主线程:

### 1. `cv2.VideoWriter.write()` - CPU密集型同步操作
- 写入1000帧(每帧约6MB)到磁盘
- 总耗时约30秒
- 占用GIL(全局解释器锁)

### 2. `gc.collect()` - 垃圾回收阻塞
- 回收6GB内存
- 耗时可达10秒
- 同样占用GIL

**关键问题**: Python的GIL机制导致即使是异步任务(`asyncio.create_task`)中的同步CPU密集型操作,也会阻塞主事件循环中的其他协程!

## 解决方案

### 使用`asyncio.to_thread()`将同步操作移到线程池

```python
def _write_video_sync(self, frames: List[np.ndarray], temp_path: Path, fps: float) -> bool:
    """同步写入视频（在独立线程中执行）"""
    height, width = frames[0].shape[:2]
    fourcc = cv2.VideoWriter_fourcc(*'mp4v')
    video_writer = cv2.VideoWriter(str(temp_path), fourcc, fps, (width, height))
    
    for frame in frames:
        video_writer.write(frame)
    
    video_writer.release()
    return True

async def _generate_segment_video_background(self, frames: List[np.ndarray]):
    # 【关键】使用线程池执行同步CV2操作
    success = await asyncio.to_thread(
        self._write_video_sync, frames, temp_path, self.fps
    )
    
    # 【关键】GC也放到线程池执行
    frames_count = len(frames)
    del frames
    await asyncio.to_thread(gc.collect)
```

### 原理

| 方案 | 执行方式 | GIL影响 | 主线程阻塞 |
|------|----------|---------|------------|
| `asyncio.create_task()` | 同一事件循环 | 同步操作占用GIL | ✗ 阻塞 |
| **`asyncio.to_thread()`** | ThreadPoolExecutor | 释放GIL给主线程 | ✓ 不阻塞 |

## 修复效果

### 预期改进
1. **主线程不中断**: 视频写入在独立线程执行,主线程继续发送帧给客户端
2. **GC不阻塞**: 垃圾回收在线程池中执行,不影响主事件循环
3. **客户端不超时**: 持续接收帧流,不会出现30秒空白期

### 时间线(修复后)
```
09:26:21.436 - 触发后台分段生成(1000帧)
09:26:21.450 - 发送帧1001  ← 立即继续,无中断!
09:26:21.470 - 发送帧1002
...
09:26:53.000 - [后台线程]视频写入完成
```

## 验证方法

### 1. 日志检查
```bash
# 查看发送帧的时间间隔是否连续
grep "\[发送帧\]" service.log | tail -n 50
```

正常情况下应该看到:
- 帧号连续(999, 1000, 1001, 1002...)
- 时间间隔稳定(约100-200ms)
- 无长时间中断

### 2. 客户端测试
- 客户端持续接收帧,无卡顿
- 分段生成时无断连
- 内存稳定

### 3. 性能监控
```bash
# 实时监控内存和CPU
watch -n 1 'ps aux | grep python | grep app.py'
```

## 相关代码

- `service/services/video_service.py:349-459` - `_write_video_sync()` 和 `_generate_segment_video_background()`
- `service/services/video_service.py:195-224` - 触发分段生成的逻辑

## 参考资料

- [Python asyncio - to_thread()](https://docs.python.org/3/library/asyncio-task.html#asyncio.to_thread)
- [Understanding Python GIL](https://wiki.python.org/moin/GlobalInterpreterLock)
- [CPU-bound vs I/O-bound tasks in asyncio](https://docs.python.org/3/library/asyncio-task.html#running-blocking-code)

## 更新记录

- **2026-03-12**: 识别GIL阻塞问题,实现`asyncio.to_thread()`修复
