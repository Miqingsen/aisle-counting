#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
taskId传递测试脚本
测试WebSocket连接中taskId是否正确传递和返回
"""

import asyncio
import websockets
import json
import base64
import cv2
import numpy as np
from datetime import datetime


class TaskIdTester:
    """taskId传递测试器"""
    
    def __init__(self, host="localhost", port=8000):
        self.host = host
        self.port = port
        self.ws_url = f"ws://{host}:{port}/api/v1/video/ws/video"
        
    def create_test_frame(self, width=1920, height=1080):
        """创建测试帧(纯黑图像)"""
        frame = np.zeros((height, width, 3), dtype=np.uint8)
        # 添加一些文本
        cv2.putText(frame, f"Test Frame {datetime.now()}", 
                   (50, 50), cv2.FONT_HERSHEY_SIMPLEX, 
                   1, (255, 255, 255), 2)
        return frame
    
    async def test_single_stream(self, stream_id: str):
        """测试单个流的taskId传递"""
        print(f"\n{'='*70}")
        print(f"🔍 测试流: {stream_id}")
        print(f"{'='*70}")
        
        ws_url = f"{self.ws_url}/{stream_id}"
        print(f"📡 连接URL: {ws_url}")
        
        try:
            async with websockets.connect(ws_url, ping_interval=60, ping_timeout=300) as ws:
                print(f"✅ WebSocket连接成功")
                
                # 1. 发送start命令
                print(f"\n[1] 发送start命令...")
                start_msg = {
                    "type": "start",
                    "data": {
                        "config": {}
                    }
                }
                await ws.send(json.dumps(start_msg))
                print(f"   ✓ start命令已发送")
                
                # 接收start响应
                response = await ws.recv()
                resp_data = json.loads(response)
                print(f"   ✓ 收到响应: type={resp_data.get('type')}, data={resp_data.get('data')}")
                
                # 2. 发送一些测试帧
                print(f"\n[2] 发送测试帧...")
                for i in range(35):  # 发送35帧,确保会触发stats消息(每30帧一次)
                    frame = self.create_test_frame()
                    _, buffer = cv2.imencode('.jpg', frame)
                    frame_bytes = buffer.tobytes()
                    
                    await ws.send(frame_bytes)
                    
                    if (i + 1) % 10 == 0:
                        print(f"   ✓ 已发送 {i+1} 帧")
                    
                    # 尝试接收消息
                    try:
                        response = await asyncio.wait_for(ws.recv(), timeout=0.1)
                        
                        # 检查是否是二进制数据(处理后的帧)
                        if isinstance(response, bytes):
                            continue
                        
                        # JSON消息
                        resp_data = json.loads(response)
                        msg_type = resp_data.get('type')
                        
                        if msg_type == 'stats':
                            data = resp_data.get('data', {})
                            print(f"\n   📊 收到stats消息:")
                            print(f"      - taskId: '{data.get('taskId', '')}'")
                            print(f"      - task_id: '{data.get('task_id', '')}'")
                            print(f"      - frame_count: {data.get('frame_count', 0)}")
                            print(f"      - forward_count: {data.get('forward_count', 0)}")
                            
                            # 检查taskId
                            task_id_camel = data.get('taskId', '')
                            task_id_snake = data.get('task_id', '')
                            
                            if task_id_camel:
                                if task_id_camel == stream_id:
                                    print(f"      ✅ taskId正确: '{task_id_camel}' == '{stream_id}'")
                                else:
                                    print(f"      ❌ taskId不匹配: '{task_id_camel}' != '{stream_id}'")
                            elif task_id_snake:
                                if task_id_snake == stream_id:
                                    print(f"      ⚠️  使用了task_id(应该是taskId): '{task_id_snake}'")
                                else:
                                    print(f"      ❌ task_id不匹配: '{task_id_snake}' != '{stream_id}'")
                            else:
                                print(f"      ❌ taskId和task_id都为空!")
                            
                            print(f"\n      完整stats数据:")
                            print(f"      {json.dumps(data, indent=6, ensure_ascii=False)}")
                            
                    except asyncio.TimeoutError:
                        pass
                    
                    await asyncio.sleep(0.05)  # 50ms间隔
                
                # 3. 主动请求stats
                print(f"\n[3] 主动请求stats...")
                get_stats_msg = {
                    "type": "get_stats",
                    "data": {}
                }
                await ws.send(json.dumps(get_stats_msg))
                
                # 等待stats响应
                response = await asyncio.wait_for(ws.recv(), timeout=5)
                resp_data = json.loads(response) if isinstance(response, str) else None
                
                if resp_data and resp_data.get('type') == 'stats':
                    data = resp_data.get('data', {})
                    print(f"   📊 收到stats响应:")
                    print(f"      - taskId: '{data.get('taskId', '')}'")
                    print(f"      - task_id: '{data.get('task_id', '')}'")
                    print(f"\n      完整数据:")
                    print(f"      {json.dumps(data, indent=6, ensure_ascii=False)}")
                
                # 4. 发送stop命令
                print(f"\n[4] 发送stop命令...")
                stop_msg = {
                    "type": "stop",
                    "data": {}
                }
                await ws.send(json.dumps(stop_msg))
                print(f"   ✓ stop命令已发送")
                
                # 等待一下
                await asyncio.sleep(1)
                
                print(f"\n✅ 测试完成: {stream_id}")
                
        except Exception as e:
            print(f"❌ 测试失败: {e}")
            import traceback
            traceback.print_exc()


async def main():
    """主测试函数"""
    print(f"""
{'='*70}
   taskId传递测试工具
{'='*70}

测试内容:
1. 建立WebSocket连接(stream_id会自动作为taskId)
2. 发送start命令启动处理
3. 发送35帧测试数据(触发stats消息)
4. 主动请求stats信息
5. 检查返回的taskId/task_id字段

预期结果:
- stats消息中应包含 "taskId" 字段(驼峰命名)
- taskId的值应该等于stream_id
- 不应该出现 "task_id" 字段(下划线命名)

{'='*70}
""")
    
    tester = TaskIdTester()
    
    # 测试几个不同的stream_id
    test_streams = ["test_001", "70", "camera_123"]
    
    for stream_id in test_streams:
        await tester.test_single_stream(stream_id)
        await asyncio.sleep(2)  # 测试间隔
    
    print(f"\n{'='*70}")
    print(f"🎉 所有测试完成!")
    print(f"{'='*70}\n")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n\n⚠️  测试被用户中断")
    except Exception as e:
        print(f"\n❌ 测试异常: {e}")
        import traceback
        traceback.print_exc()
