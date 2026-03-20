#!/usr/bin/env python3
"""
并发压力测试脚本

用于测试服务器在不同并发数下的表现，找到服务器的并发极限。

使用方法:
    python test_concurrent_streams.py --streams 4 --duration 60
    
参数:
    --streams: 并发流数量（默认4）
    --duration: 每个流运行时长（秒，默认60）
    --host: 服务器地址（默认localhost）
    --port: 服务器端口（默认8000）
    --monitor: 是否持续监控系统状态（默认True）
"""

import asyncio
import websockets
import json
import time
import argparse
import sys
from datetime import datetime
import psutil
import httpx


class ConcurrentStreamTester:
    """并发流测试器"""
    
    def __init__(self, host="localhost", port=8000, num_streams=4, duration=60, monitor=True):
        self.host = host
        self.port = port
        self.num_streams = num_streams
        self.duration = duration
        self.monitor = monitor
        self.ws_url = f"ws://{host}:{port}/api/v1/video/ws/video"  # 正确的路径
        self.api_url = f"http://{host}:{port}/api/v1/video/streams/capacity"  # 正确的路径
        
        # 测试结果
        self.results = {
            "successful_streams": 0,
            "failed_streams": 0,
            "rejected_streams": 0,
            "total_frames_sent": 0,
            "errors": []
        }
    
    async def check_capacity(self):
        """检查服务器容量"""
        try:
            async with httpx.AsyncClient() as client:
                response = await client.get(self.api_url, timeout=5.0)
                if response.status_code == 200:
                    data = response.json()
                    return data.get("data", {})
        except Exception as e:
            print(f"⚠️ 无法获取容量状态: {e}")
        return None
    
    async def monitor_system(self):
        """持续监控系统状态"""
        while True:
            await asyncio.sleep(5)
            
            # 系统内存
            memory = psutil.virtual_memory()
            
            # 服务器容量
            capacity = await self.check_capacity()
            
            timestamp = datetime.now().strftime("%H:%M:%S")
            
            if capacity:
                print(f"\n[{timestamp}] 📊 系统状态:")
                print(f"  活跃流: {capacity.get('active_streams', 0)}/{capacity.get('max_concurrent_streams', 0)}")
                print(f"  系统内存: {capacity.get('system_memory_percent', 0):.1f}%")
                print(f"  进程内存: {capacity.get('process_memory_mb', 0):.1f}MB")
                print(f"  可接受新连接: {'✓' if capacity.get('can_accept_new_stream') else '✗'}")
            else:
                print(f"\n[{timestamp}] 📊 本地系统内存: {memory.percent}%")
    
    async def simulate_stream(self, stream_id: str):
        """
        模拟单个视频流
        
        Args:
            stream_id: 流ID
        """
        start_time = time.time()
        frames_sent = 0
        
        try:
            uri = f"{self.ws_url}/{stream_id}"
            print(f"🔗 [{stream_id}] 正在连接: {uri}")
            
            async with websockets.connect(uri) as websocket:
                # 接收连接确认
                response = await websocket.recv()
                data = json.loads(response)
                
                if data.get("type") == "error":
                    error_msg = data.get("data", {}).get("message", "未知错误")
                    print(f"❌ [{stream_id}] 连接被拒绝: {error_msg}")
                    self.results["rejected_streams"] += 1
                    return
                
                print(f"✅ [{stream_id}] 连接成功")
                
                # 发送start命令
                await websocket.send(json.dumps({
                    "type": "control",
                    "data": {
                        "type": "start",
                        "taskId": stream_id,
                        "config": {}
                    }
                }))
                
                # 模拟发送帧
                while time.time() - start_time < self.duration:
                    # 发送模拟帧（实际应该是视频帧数据）
                    fake_frame = b"FAKE_FRAME_DATA" * 100  # 约1.5KB
                    await websocket.send(fake_frame)
                    frames_sent += 1
                    
                    # 接收响应（如果有）
                    try:
                        response = await asyncio.wait_for(websocket.recv(), timeout=0.1)
                    except asyncio.TimeoutError:
                        pass
                    
                    # 控制帧率（模拟10fps）
                    await asyncio.sleep(0.1)
                
                # 发送stop命令
                await websocket.send(json.dumps({
                    "type": "control",
                    "data": {"type": "stop"}
                }))
                
                print(f"✅ [{stream_id}] 完成，发送了 {frames_sent} 帧")
                self.results["successful_streams"] += 1
                self.results["total_frames_sent"] += frames_sent
        
        except Exception as e:
            error_msg = str(e)
            print(f"❌ [{stream_id}] 失败: {error_msg}")
            self.results["failed_streams"] += 1
            self.results["errors"].append({
                "stream_id": stream_id,
                "error": error_msg,
                "frames_sent": frames_sent
            })
    
    async def run_test(self):
        """运行并发测试"""
        print(f"\n{'='*60}")
        print(f"  并发压力测试")
        print(f"{'='*60}")
        print(f"服务器: {self.host}:{self.port}")
        print(f"并发流数: {self.num_streams}")
        print(f"运行时长: {self.duration}秒")
        print(f"{'='*60}\n")
        
        # 检查初始容量
        capacity = await self.check_capacity()
        if capacity:
            print(f"📊 服务器初始状态:")
            print(f"  最大并发: {capacity.get('max_concurrent_streams', 0)}")
            print(f"  当前活跃: {capacity.get('active_streams', 0)}")
            print(f"  可用槽位: {capacity.get('available_slots', 0)}")
            print()
        
        # 启动监控任务
        monitor_task = None
        if self.monitor:
            monitor_task = asyncio.create_task(self.monitor_system())
        
        # 启动所有流（并发）
        start_time = time.time()
        tasks = [
            self.simulate_stream(f"test_stream_{i+1}")
            for i in range(self.num_streams)
        ]
        
        await asyncio.gather(*tasks, return_exceptions=True)
        
        # 停止监控
        if monitor_task:
            monitor_task.cancel()
        
        # 计算总耗时
        total_time = time.time() - start_time
        
        # 输出结果
        print(f"\n{'='*60}")
        print(f"  测试结果")
        print(f"{'='*60}")
        print(f"✅ 成功流数: {self.results['successful_streams']}")
        print(f"❌ 失败流数: {self.results['failed_streams']}")
        print(f"🚫 被拒绝流数: {self.results['rejected_streams']}")
        print(f"📊 总帧数: {self.results['total_frames_sent']}")
        print(f"⏱️ 总耗时: {total_time:.1f}秒")
        
        if self.results['errors']:
            print(f"\n错误详情:")
            for error in self.results['errors'][:5]:  # 只显示前5个错误
                print(f"  - {error['stream_id']}: {error['error']}")
        
        # 最终容量检查
        capacity = await self.check_capacity()
        if capacity:
            print(f"\n📊 服务器最终状态:")
            print(f"  活跃流: {capacity.get('active_streams', 0)}")
            print(f"  系统内存: {capacity.get('system_memory_percent', 0):.1f}%")
            print(f"  进程内存: {capacity.get('process_memory_mb', 0):.1f}MB")
        
        print(f"{'='*60}\n")
        
        return self.results


def main():
    parser = argparse.ArgumentParser(description="并发流压力测试")
    parser.add_argument("--streams", type=int, default=4, help="并发流数量")
    parser.add_argument("--duration", type=int, default=60, help="每个流运行时长（秒）")
    parser.add_argument("--host", default="localhost", help="服务器地址")
    parser.add_argument("--port", type=int, default=8000, help="服务器端口")
    parser.add_argument("--no-monitor", action="store_true", help="禁用实时监控")
    
    args = parser.parse_args()
    
    tester = ConcurrentStreamTester(
        host=args.host,
        port=args.port,
        num_streams=args.streams,
        duration=args.duration,
        monitor=not args.no_monitor
    )
    
    try:
        asyncio.run(tester.run_test())
    except KeyboardInterrupt:
        print("\n\n⚠️ 测试被用户中断")
        sys.exit(1)


if __name__ == "__main__":
    main()
