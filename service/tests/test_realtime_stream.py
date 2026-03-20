#!/usr/bin/env python3
"""
实时点数服务测试脚本
测试WebSocket连接、帧发送、处理速度等
"""

import asyncio
import cv2
import numpy as np
import time
import argparse
from pathlib import Path
import json
import websockets
import base64


class RealtimeStreamTester:
    def __init__(self, server_url="ws://localhost:8000", stream_id="test_stream"):
        self.server_url = f"{server_url}/api/v1/video/ws/video/{stream_id}"
        self.stream_id = stream_id
        self.ws = None
        self.stats_received = []
        self.frames_sent = 0
        self.frames_received = 0
        self.start_time = None
        
    async def connect(self):
        """连接到WebSocket服务"""
        print(f"🔗 正在连接: {self.server_url}")
        try:
            self.ws = await websockets.connect(
                self.server_url,
                ping_interval=60,
                ping_timeout=300,
                max_size=10*1024*1024  # 10MB
            )
            print("✅ 连接成功!")
            
            # 等待并接收初始的connected消息
            try:
                initial_msg = await asyncio.wait_for(self.ws.recv(), timeout=5.0)
                msg_data = json.loads(initial_msg)
                if msg_data.get("type") == "connected":
                    print(f"📥 收到连接确认: {msg_data.get('data', {}).get('message', '')}")
            except asyncio.TimeoutError:
                print("⚠️ 未收到连接确认消息(可能正常)")
            
            return True
        except Exception as e:
            print(f"❌ 连接失败: {e}")
            return False
    
    async def send_start_message(self, config=None):
        """发送启动消息"""
        if config is None:
            config = {
                "video_format": "jpeg",
                "enable_tracking": True,
                "confidence_threshold": 0.5
            }
        
        message = {
            "type": "start",
            "data": config
        }
        
        print(f"📤 发送启动消息: {config}")
        await self.ws.send(json.dumps(message))
        
        # 等待响应
        response = await self.ws.recv()
        resp_data = json.loads(response)
        print(f"📥 收到响应: {resp_data}")
        
        if resp_data.get("type") == "status" and resp_data.get("data", {}).get("status") == "started":
            print("✅ 服务已启动")
            self.start_time = time.time()
            return True
        else:
            print(f"⚠️ 启动失败: {resp_data}")
            return False
    
    async def send_frame(self, frame):
        """发送一帧图像"""
        # 编码为JPEG
        _, buffer = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, 90])
        frame_bytes = buffer.tobytes()
        
        # 发送二进制帧
        await self.ws.send(frame_bytes)
        self.frames_sent += 1
    
    async def receive_frame(self, timeout=5.0):
        """接收处理后的帧"""
        try:
            # 设置超时
            response = await asyncio.wait_for(self.ws.recv(), timeout=timeout)
            
            # 判断是二进制帧还是JSON消息
            if isinstance(response, bytes):
                # 二进制帧
                self.frames_received += 1
                return response, None
            else:
                # JSON消息(stats/status/error)
                data = json.loads(response)
                msg_type = data.get("type")
                
                if msg_type == "stats":
                    stats = data.get("data", {})
                    self.stats_received.append(stats)
                    return None, stats
                elif msg_type == "error":
                    print(f"❌ 收到错误: {data.get('data', {}).get('message', 'Unknown')}")
                    return None, None
                else:
                    return None, data
        
        except asyncio.TimeoutError:
            print(f"⚠️ 接收超时({timeout}秒)")
            return None, None
        except websockets.exceptions.ConnectionClosed:
            print("⚠️ 连接已关闭")
            return None, None
    
    async def send_stop_message(self):
        """发送停止消息"""
        message = {"type": "stop", "data": {}}
        print("📤 发送停止消息")
        await self.ws.send(json.dumps(message))
        
        # 等待响应
        response = await self.ws.recv()
        resp_data = json.loads(response)
        print(f"📥 收到响应: {resp_data}")
    
    async def close(self):
        """关闭连接"""
        if self.ws:
            await self.ws.close()
            print("🔌 连接已关闭")
    
    async def test_with_video(self, video_path, max_frames=None, send_interval=0.04):
        """
        使用视频文件测试
        
        Args:
            video_path: 视频文件路径
            max_frames: 最大发送帧数(None表示全部)
            send_interval: 发送帧间隔(秒)
        """
        # 打开视频
        cap = cv2.VideoCapture(video_path)
        if not cap.isOpened():
            print(f"❌ 无法打开视频: {video_path}")
            return
        
        fps = cap.get(cv2.CAP_PROP_FPS)
        total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        
        print(f"\n📹 视频信息:")
        print(f"  路径: {video_path}")
        print(f"  FPS: {fps}")
        print(f"  总帧数: {total_frames}")
        print(f"  发送间隔: {send_interval}秒 (模拟{1/send_interval:.1f} FPS)")
        print(f"  最大发送帧数: {max_frames or '全部'}")
        print()
        
        # 连接
        if not await self.connect():
            return
        
        # 启动服务
        if not await self.send_start_message():
            await self.close()
            return
        
        # 创建接收任务
        async def receive_loop():
            while True:
                frame_data, stats = await self.receive_frame(timeout=10.0)
                if frame_data is None and stats is None:
                    break
                
                if stats:
                    print(f"📊 统计: 帧号={stats.get('frameCount', 0)}, "
                          f"前向={stats.get('forwardCount', 0)}, "
                          f"后向={stats.get('backwardCount', 0)}, "
                          f"task_id={stats.get('taskId', 'N/A')}")
        
        receive_task = asyncio.create_task(receive_loop())
        
        # 发送帧
        frame_count = 0
        try:
            while True:
                ret, frame = cap.read()
                if not ret:
                    break
                
                # 发送帧
                await self.send_frame(frame)
                frame_count += 1
                
                if frame_count % 50 == 0:
                    elapsed = time.time() - self.start_time
                    fps_actual = frame_count / elapsed if elapsed > 0 else 0
                    print(f"⏱️  已发送: {frame_count}帧, "
                          f"已接收: {self.frames_received}帧, "
                          f"实际FPS: {fps_actual:.1f}, "
                          f"耗时: {elapsed:.1f}秒")
                
                # 达到最大帧数
                if max_frames and frame_count >= max_frames:
                    print(f"✅ 达到最大帧数: {max_frames}")
                    break
                
                # 控制发送速率
                await asyncio.sleep(send_interval)
        
        except Exception as e:
            print(f"❌ 发送过程出错: {e}")
        
        finally:
            cap.release()
        
        # 等待接收完成(最多等5秒)
        print("\n⏳ 等待接收剩余帧...")
        try:
            await asyncio.wait_for(receive_task, timeout=5.0)
        except asyncio.TimeoutError:
            receive_task.cancel()
        
        # 发送停止消息
        try:
            await self.send_stop_message()
            await asyncio.sleep(1)  # 等待服务器处理
        except:
            pass
        
        # 关闭连接
        await self.close()
        
        # 打印总结
        self.print_summary()
    
    async def test_with_synthetic_frames(self, num_frames=300, width=1920, height=1080, send_interval=0.04):
        """
        使用合成帧测试
        
        Args:
            num_frames: 发送帧数
            width: 帧宽度
            height: 帧高度
            send_interval: 发送间隔(秒)
        """
        print(f"\n🎨 合成帧测试:")
        print(f"  分辨率: {width}x{height}")
        print(f"  帧数: {num_frames}")
        print(f"  发送间隔: {send_interval}秒 (模拟{1/send_interval:.1f} FPS)")
        print()
        
        # 连接
        if not await self.connect():
            return
        
        # 启动服务
        if not await self.send_start_message():
            await self.close()
            return
        
        # 创建接收任务
        async def receive_loop():
            while True:
                frame_data, stats = await self.receive_frame(timeout=10.0)
                if frame_data is None and stats is None:
                    break
                
                if stats:
                    print(f"📊 统计: 帧号={stats.get('frameCount', 0)}, "
                          f"前向={stats.get('forwardCount', 0)}, "
                          f"后向={stats.get('backwardCount', 0)}")
        
        receive_task = asyncio.create_task(receive_loop())
        
        # 发送合成帧
        try:
            for i in range(num_frames):
                # 创建随机彩色图像
                frame = np.random.randint(0, 255, (height, width, 3), dtype=np.uint8)
                
                # 添加文本标识
                cv2.putText(frame, f"Frame {i+1}", (50, 50), 
                           cv2.FONT_HERSHEY_SIMPLEX, 1, (255, 255, 255), 2)
                
                # 发送
                await self.send_frame(frame)
                
                if (i + 1) % 50 == 0:
                    elapsed = time.time() - self.start_time
                    fps_actual = (i + 1) / elapsed if elapsed > 0 else 0
                    print(f"⏱️  已发送: {i+1}帧, "
                          f"已接收: {self.frames_received}帧, "
                          f"实际FPS: {fps_actual:.1f}, "
                          f"耗时: {elapsed:.1f}秒")
                
                await asyncio.sleep(send_interval)
        
        except Exception as e:
            print(f"❌ 发送过程出错: {e}")
        
        # 等待接收完成
        print("\n⏳ 等待接收剩余帧...")
        try:
            await asyncio.wait_for(receive_task, timeout=5.0)
        except asyncio.TimeoutError:
            receive_task.cancel()
        
        # 发送停止消息
        try:
            await self.send_stop_message()
            await asyncio.sleep(1)
        except:
            pass
        
        # 关闭连接
        await self.close()
        
        # 打印总结
        self.print_summary()
    
    def print_summary(self):
        """打印测试总结"""
        elapsed = time.time() - self.start_time if self.start_time else 0
        
        print("\n" + "=" * 60)
        print("测试总结")
        print("=" * 60)
        print(f"总耗时: {elapsed:.2f}秒")
        print(f"发送帧数: {self.frames_sent}")
        print(f"接收帧数: {self.frames_received}")
        print(f"丢帧数: {self.frames_sent - self.frames_received}")
        print(f"平均发送FPS: {self.frames_sent / elapsed if elapsed > 0 else 0:.2f}")
        print(f"平均接收FPS: {self.frames_received / elapsed if elapsed > 0 else 0:.2f}")
        print(f"收到统计信息次数: {len(self.stats_received)}")
        
        if self.stats_received:
            last_stats = self.stats_received[-1]
            print(f"\n最终统计:")
            print(f"  帧数: {last_stats.get('frameCount', 0)}")
            print(f"  前向计数: {last_stats.get('forwardCount', 0)}")
            print(f"  后向计数: {last_stats.get('backwardCount', 0)}")
            print(f"  总追踪数: {last_stats.get('totalTracked', 0)}")
            print(f"  task_id: {last_stats.get('taskId', 'N/A')}")
        
        print("=" * 60)


async def main():
    parser = argparse.ArgumentParser(description="实时点数服务测试")
    parser.add_argument("--server", default="ws://localhost:8000", help="服务器地址")
    parser.add_argument("--stream-id", default="test_stream", help="流ID")
    parser.add_argument("--mode", choices=["video", "synthetic"], default="synthetic",
                       help="测试模式: video(使用视频文件) 或 synthetic(合成帧)")
    parser.add_argument("--video", help="视频文件路径(mode=video时必需)")
    parser.add_argument("--frames", type=int, default=300, help="最大帧数")
    parser.add_argument("--fps", type=float, default=25.0, help="模拟FPS")
    parser.add_argument("--width", type=int, default=1920, help="合成帧宽度")
    parser.add_argument("--height", type=int, default=1080, help="合成帧高度")
    
    args = parser.parse_args()
    
    tester = RealtimeStreamTester(server_url=args.server, stream_id=args.stream_id)
    
    send_interval = 1.0 / args.fps
    
    if args.mode == "video":
        if not args.video:
            print("❌ mode=video时必须指定--video参数")
            return
        
        if not Path(args.video).exists():
            print(f"❌ 视频文件不存在: {args.video}")
            return
        
        await tester.test_with_video(args.video, max_frames=args.frames, send_interval=send_interval)
    
    else:  # synthetic
        await tester.test_with_synthetic_frames(
            num_frames=args.frames,
            width=args.width,
            height=args.height,
            send_interval=send_interval
        )


if __name__ == "__main__":
    asyncio.run(main())
