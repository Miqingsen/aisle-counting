#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
WebSocket进度上报测试脚本
测试实时视频流中的进度信息
"""

import asyncio
import websockets
import json
import numpy as np
import cv2
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


class ProgressWebSocketTester:
    """WebSocket进度测试器"""
    
    def __init__(self, ws_url: str):
        self.ws_url = ws_url
        self.websocket = None
        self.progress_history = []
    
    async def connect(self):
        """连接WebSocket"""
        print(f"🔗 正在连接: {self.ws_url}")
        self.websocket = await websockets.connect(
            self.ws_url,
            max_size=10 * 1024 * 1024  # 10MB
        )
        
        # 等待connected消息
        response = await self.websocket.recv()
        print(f"✅ 收到connected消息: {response}")
    
    async def send_start(self):
        """发送start消息"""
        start_msg = {
            "type": "start",
            "config": {
                "ref_line": {
                    "point_a": [618, 766],
                    "point_b": [1720, 720]
                },
                "positive_cross_direction": 1
            }
        }
        
        await self.websocket.send(json.dumps(start_msg))
        print("📤 已发送start消息")
        
        # 等待start响应
        response = await self.websocket.recv()
        response_data = json.loads(response)
        print(f"✅ 收到start响应: status={response_data.get('status')}")
    
    async def send_frames(self, count: int = 200):
        """
        发送测试帧
        
        Args:
            count: 发送帧数
        """
        print(f"📹 开始发送 {count} 帧测试数据...")
        
        # 创建小尺寸测试帧(避免payload过大)
        test_frame = np.random.randint(0, 255, (360, 640, 3), dtype=np.uint8)
        _, frame_bytes = cv2.imencode('.jpg', test_frame, [cv2.IMWRITE_JPEG_QUALITY, 50])
        frame_bytes = frame_bytes.tobytes()
        
        print(f"  测试帧大小: {len(frame_bytes)/1024:.1f} KB")
        
        for i in range(count):
            await self.websocket.send(frame_bytes)
            
            if (i + 1) % 10 == 0:
                print(f"  已发送 {i+1}/{count} 帧")
            
            # 模拟实时流速度(约10fps,避免超时)
            await asyncio.sleep(0.1)
        
        print(f"✅ 完成发送 {count} 帧")
    
    async def monitor_messages(self, wait_for_completion: bool = False):
        """
        监控接收到的消息
        
        Args:
            wait_for_completion: 是否等待任务完成
        """
        print(f"👁️ 监控消息...")
        print("-" * 60)
        
        try:
            while True:
                try:
                    response = await asyncio.wait_for(
                        self.websocket.recv(),
                        timeout=2.0
                    )
                    
                    # 跳过二进制数据
                    if isinstance(response, bytes):
                        continue
                    
                    # 解析JSON消息
                    try:
                        msg = json.loads(response)
                        msg_type = msg.get('type', 'unknown')
                        
                        if msg_type == 'stats':
                            data = msg.get('data', {})
                            progress = data.get('progress', None)
                            progress_status = data.get('progressStatus', None)
                            frame_count = data.get('frame_count', 0)
                            task_id = data.get('taskId', 'N/A')
                            
                            print(f"📊 stats消息: task_id={task_id}, frame_count={frame_count}")
                            
                            if progress is not None:
                                print(f"   ✅ 包含进度信息: 已处理{progress}帧 (状态: {progress_status})")
                                self.progress_history.append({
                                    'frame_count': frame_count,
                                    'progress': progress,
                                    'status': progress_status
                                })
                            else:
                                print(f"   ⚠️ 未包含进度信息")
                        
                        elif msg_type == 'status':
                            status_data = msg.get('data', {})
                            status = status_data.get('status', '')
                            print(f"📢 status消息: {status}")
                            
                            # 如果收到completed/stopped,停止监控
                            if wait_for_completion and status in ['completed', 'stopped']:
                                print(f"✅ 任务已完成,停止监控")
                                break
                        
                        elif msg_type == 'heartbeat':
                            pass
                        
                    except (json.JSONDecodeError, UnicodeDecodeError):
                        pass
                
                except asyncio.TimeoutError:
                    if not wait_for_completion:
                        break
                    continue
        
        except Exception as e:
            if "keepalive ping timeout" not in str(e):
                print(f"监控过程出错: {e}")
    
    async def send_stop(self):
        """发送stop消息"""
        stop_msg = {"type": "stop"}
        await self.websocket.send(json.dumps(stop_msg))
        print("🛑 已发送stop消息")
    
    async def close(self):
        """关闭连接"""
        if self.websocket:
            await self.websocket.close()
            print("🔌 连接已关闭")
    
    def print_summary(self):
        """打印测试摘要"""
        print("\n" + "=" * 60)
        print("测试摘要")
        print("=" * 60)
        
        if self.progress_history:
            print(f"✅ 收到 {len(self.progress_history)} 次进度更新")
            print("\n进度变化:")
            for i, record in enumerate(self.progress_history, 1):
                print(f"  {i}. 帧数={record['frame_count']}, "
                      f"进度={record['progress']:.0f}帧, "
                      f"状态={record['status']}")
        else:
            print("❌ 未收到任何进度信息")
        
        print("=" * 60)


async def run_test():
    """运行测试"""
    
    ws_url = "ws://localhost:8000/api/v1/video/ws/video/test_progress"
    tester = ProgressWebSocketTester(ws_url)
    
    try:
        # 1. 连接
        await tester.connect()
        
        # 2. 发送start
        await tester.send_start()
        
        # 3. 启动消息监控
        monitor_task = asyncio.create_task(tester.monitor_messages(wait_for_completion=True))
        
        # 4. 发送帧
        await tester.send_frames(count=150)
        
        # 5. 等待所有帧处理完成
        print("\n⏳ 等待所有帧处理完成...")
        await asyncio.sleep(5)
        
        # 6. 发送stop
        await tester.send_stop()
        
        # 7. 等待监控任务完成
        await asyncio.sleep(3)
        monitor_task.cancel()
        
        # 5. 等待最终消息
        await asyncio.sleep(3)
        
        # 6. 打印摘要
        tester.print_summary()
    
    except Exception as e:
        print(f"❌ 测试失败: {e}")
    
    finally:
        await tester.close()


if __name__ == "__main__":
    asyncio.run(run_test())
