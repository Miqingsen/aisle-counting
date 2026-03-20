#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
WebSocket Stop消息测试脚本
用于验证服务器是否正确处理stop消息并停止发送数据
测试两种消息格式:
1. 标准格式: {"type": "control", "data": {"type": "stop"}}
2. 后端格式: {"status": "stop"}
"""

import asyncio
import json
import sys
from pathlib import Path
import websockets
import cv2
import numpy as np
from datetime import datetime

# 添加项目根目录到路径
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))


class StopMessageTester:
    """Stop消息测试器"""
    
    def __init__(self, host: str = "localhost", port: int = 8000):
        self.host = host
        self.port = port
        self.ws_url = f"ws://{host}:{port}/api/v1/video/ws/video/test_stop"
        self.websocket = None
        self.received_messages_after_stop = []
        self.stop_sent_at = None
        
    async def connect(self):
        """建立WebSocket连接"""
        print(f"🔗 正在连接: {self.ws_url}")
        self.websocket = await websockets.connect(self.ws_url)
        
        # 等待connected消息
        response = await self.websocket.recv()
        msg = json.loads(response)
        print(f"✅ 收到connected消息: {msg['type']}")
        
    async def send_start(self):
        """发送start控制消息"""
        start_msg = {
            "type": "start",
            "format": "jpeg",
            "callback_url": "http://192.168.2.199/api/iot/iotVisionTask/taskFinishCallback"
        }
        await self.websocket.send(json.dumps(start_msg))
        print(f"📤 已发送start消息")
        
        # 等待start响应
        response = await self.websocket.recv()
        msg = json.loads(response)
        print(f"✅ 收到start响应: status={msg.get('data', {}).get('status')}")
        
    async def send_frames(self, count: int = 50):
        """发送测试帧"""
        print(f"\n📹 开始发送 {count} 帧测试数据...")
        
        for i in range(count):
            # 生成较小的测试图像 (640x480) 并使用较低质量压缩
            test_frame = np.random.randint(0, 255, (480, 640, 3), dtype=np.uint8)
            # 使用较低的JPEG质量以减小文件大小
            _, encoded = cv2.imencode('.jpg', test_frame, [cv2.IMWRITE_JPEG_QUALITY, 50])
            frame_bytes = encoded.tobytes()
            
            # 检查帧大小
            if i == 0:
                print(f"  测试帧大小: {len(frame_bytes) / 1024:.1f} KB")
            
            # 发送帧
            await self.websocket.send(frame_bytes)
            
            if (i + 1) % 10 == 0:
                print(f"  已发送 {i + 1}/{count} 帧")
            
            # 短暂延迟模拟真实情况
            await asyncio.sleep(0.1)
            
        print(f"✅ 完成发送 {count} 帧")
        
    async def send_stop(self, backend_format: bool = False):
        """发送stop控制消息
        
        Args:
            backend_format: 是否使用后端格式 {"status":"stop"}
        """
        print(f"\n🛑 发送stop消息...")
        
        if backend_format:
            # 后端实际使用的格式
            stop_msg = {"status": "stop"}
            print(f"📤 使用后端格式: {stop_msg}")
        else:
            # 标准格式
            stop_msg = {
                "type": "stop"
            }
            print(f"📤 使用标准格式: {stop_msg}")
        
        await self.websocket.send(json.dumps(stop_msg))
        self.stop_sent_at = datetime.now()
        print(f"📤 stop消息已发送: {self.stop_sent_at.strftime('%H:%M:%S.%f')[:-3]}")
        
    async def monitor_after_stop(self, timeout: int = 5):
        """监控stop后是否还有消息"""
        print(f"\n👁️ 监控stop后 {timeout} 秒内的消息...")
        print(f"   (注: stop后立即收到的帧是正常的,因为它们已在处理管道中)")
        
        try:
            while True:
                try:
                    # 等待消息,超时后退出
                    response = await asyncio.wait_for(
                        self.websocket.recv(),
                        timeout=timeout
                    )
                    
                    received_at = datetime.now()
                    time_after_stop = (received_at - self.stop_sent_at).total_seconds()
                    
                    # 判断消息类型
                    if isinstance(response, bytes):
                        # 二进制消息(视频帧)
                        msg_type = "frame"
                        msg_data = {"size": len(response)}
                        
                        # 只有超过2秒的帧才显示警告
                        if time_after_stop > 2.0:
                            print(f"⚠️ [异常] stop后{time_after_stop:.3f}秒仍收到帧: {len(response)}字节")
                        elif time_after_stop > 1.0:
                            print(f"📦 stop后{time_after_stop:.3f}秒收到管道中的帧")
                    else:
                        # 文本消息(JSON)
                        msg = json.loads(response)
                        msg_type = msg.get("type")
                        msg_data = msg.get("data", {})
                        
                        if msg_type == "status":
                            print(f"✅ 收到stop确认: 延迟={time_after_stop:.3f}秒")
                        else:
                            print(f"📊 收到{msg_type}消息: 延迟={time_after_stop:.3f}秒")
                    
                    self.received_messages_after_stop.append({
                        "type": msg_type,
                        "time_after_stop": time_after_stop,
                        "data": msg_data
                    })
                    
                except asyncio.TimeoutError:
                    print(f"✅ {timeout}秒内未收到新消息,连接已安静")
                    break
                    
        except websockets.exceptions.ConnectionClosed as e:
            print(f"✅ WebSocket连接已关闭: code={e.code}, reason={e.reason}")
            
    async def close(self):
        """关闭连接"""
        if self.websocket and not self.websocket.closed:
            await self.websocket.close()
            
    def print_summary(self):
        """打印测试总结"""
        print("\n" + "=" * 60)
        print("测试总结")
        print("=" * 60)
        
        # 分析消息
        frame_messages = [m for m in self.received_messages_after_stop if m['type'] == 'frame']
        stats_messages = [m for m in self.received_messages_after_stop if m['type'] == 'stats']
        status_messages = [m for m in self.received_messages_after_stop if m['type'] == 'status']
        
        print(f"📊 收到消息统计:")
        print(f"   - 处理后的帧: {len(frame_messages)} 个")
        print(f"   - stats统计: {len(stats_messages)} 个")
        print(f"   - status确认: {len(status_messages)} 个")
        
        if frame_messages:
            last_frame = frame_messages[-1]
            print(f"\n⏱️ 管道清空时间: {last_frame['time_after_stop']:.3f}秒")
            print(f"   (stop后最后一帧在 {last_frame['time_after_stop']:.3f}秒到达)")
        
        # 判断标准:
        # 1. 必须收到status确认消息
        # 2. 所有帧必须在2秒内停止(给管道清空的时间)
        # 3. 2秒后不应该再有新的帧或stats
        
        if not status_messages:
            print(f"\n❌ 测试失败: 未收到stop的status确认消息")
            return False
        
        late_messages = [m for m in self.received_messages_after_stop 
                        if m['time_after_stop'] > 2.0 and m['type'] in ['frame', 'stats']]
        
        if late_messages:
            print(f"\n❌ 测试失败: stop 2秒后仍有 {len(late_messages)} 条消息")
            print("   这说明处理没有正确停止!")
            return False
        
        print(f"\n✅ 测试通过:")
        print(f"   ✓ 收到status确认消息")
        print(f"   ✓ 处理管道在 {last_frame['time_after_stop']:.3f}秒内清空" if frame_messages else "   ✓ 没有积压的帧")
        print(f"   ✓ 2秒后没有新的帧或stats消息")
        print(f"\n💡 说明: stop后立即收到的帧是正常的,这些是:")
        print(f"   - 已经在发送队列中的帧")
        print(f"   - 正在处理管道中的帧")
        print(f"   - 这是异步处理的预期行为")
        
        return True


async def run_test(backend_format: bool = False):
    """运行单个测试
    
    Args:
        backend_format: 是否使用后端格式
    """
    format_name = "后端格式" if backend_format else "标准格式"
    print("\n" + "=" * 60)
    print(f"测试 {format_name}: {'{'}'status':'stop'{'}'}" if backend_format else "{'type':'stop'}")
    print("=" * 60)
    
    tester = StopMessageTester()
    test_passed = False
    
    try:
        # 1. 建立连接
        await tester.connect()
        
        # 2. 发送start消息
        await tester.send_start()
        
        # 3. 发送一些测试帧
        await tester.send_frames(count=30)
        
        # 4. 发送stop消息
        await tester.send_stop(backend_format=backend_format)
        
        # 5. 监控stop后的消息
        await tester.monitor_after_stop(timeout=3)
        
        # 6. 打印测试总结
        test_passed = tester.print_summary()
        
    except Exception as e:
        print(f"\n❌ 测试过程中出现错误: {e}")
        import traceback
        traceback.print_exc()
        
    finally:
        await tester.close()
        
    return test_passed


async def main():
    """主测试流程"""
    print("=" * 60)
    print("WebSocket Stop消息处理测试")
    print("=" * 60)
    
    # 测试两种格式
    test1_passed = await run_test(backend_format=False)  # 标准格式
    await asyncio.sleep(1)  # 短暂延迟
    test2_passed = await run_test(backend_format=True)   # 后端格式
    
    # 最终总结
    print("\n" + "=" * 60)
    print("最终测试结果")
    print("=" * 60)
    print(f"标准格式 {'{'}'type':'stop'{'}'}: {'✅ 通过' if test1_passed else '❌ 失败'}")
    print(f"后端格式 {'{'}'status':'stop'{'}'}: {'✅ 通过' if test2_passed else '❌ 失败'}")
    print("=" * 60)
    
    all_passed = test1_passed and test2_passed
    sys.exit(0 if all_passed else 1)


if __name__ == "__main__":
    asyncio.run(main())
