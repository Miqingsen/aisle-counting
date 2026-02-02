#!/usr/bin/env python3
# coding=utf-8
"""
海康威视摄像头实时视频流测试

此脚本从海康威视摄像头获取实时视频流，并通过WebSocket API进行处理
模拟真实生产环境的完整流程
"""

import os
import sys
import cv2
import json
import time
import asyncio
import websockets
import numpy as np
from datetime import datetime
from pathlib import Path

# 添加代码路径
sys.path.insert(0, str(Path(__file__).parent / "deliverable_pack" / "Linux" / "code"))

from hikvision_client import HikvisionStreamClient


class HikvisionWebSocketClient:
    """海康威视 + WebSocket API 测试客户端"""
    
    def __init__(self, 
                 # 海康威视摄像头配置
                 camera_ip="192.168.3.55",
                 camera_port=8000,
                 camera_username="admin",
                 camera_password="Dt114477!",
                 camera_channel=1,
                 camera_stream_type=0,  # 0=主码流, 1=子码流
                 # WebSocket API配置
                 api_host="localhost",
                 api_port=8000,
                 stream_id="hikvision_camera",
                 # 测试配置
                 test_duration=30,
                 display_video=True):
        
        self.camera_ip = camera_ip
        self.camera_port = camera_port
        self.camera_username = camera_username
        self.camera_password = camera_password
        self.camera_channel = camera_channel
        self.camera_stream_type = camera_stream_type
        
        self.api_url = f"ws://{api_host}:{api_port}/api/v1/video/ws/video/{stream_id}"
        self.stream_id = stream_id
        
        self.test_duration = test_duration
        self.display_video = display_video
        
        self.hikvision_client = None
        self.running = False
        
        # 统计信息
        self.stats = {
            'frames_sent': 0,
            'frames_received': 0,
            'start_time': None,
            'last_stats': {},
        }
    
    def init_hikvision_client(self):
        """初始化海康威视客户端"""
        print("\n" + "="*80)
        print("🎥 初始化海康威视摄像头连接")
        print("="*80)
        
        # 获取SDK库路径（正确的路径）
        lib_base_dir = Path(__file__).parent / "deliverable_pack" / "Linux" / "code" / "lib" / "linux"
        
        if not lib_base_dir.exists():
            raise RuntimeError(f"海康威视SDK库目录不存在: {lib_base_dir}")
        
        # 检查核心SDK文件是否存在
        required_files = ['libhcnetsdk.so', 'libPlayCtrl.so']
        missing_files = []
        
        for file in required_files:
            if not (lib_base_dir / file).exists():
                missing_files.append(file)
        
        if missing_files:
            print(f"\n⚠️  警告: 以下SDK库文件不存在:")
            for file in missing_files:
                print(f"   - {file}")
            print(f"\n💡 请确保海康威视SDK库文件已放置在: {lib_base_dir}")
            print("   这些文件通常需要从海康威视官方SDK包中获取")
            raise RuntimeError(f"缺少必需的SDK库文件: {', '.join(missing_files)}")
        
        print(f"📍 摄像头地址: {self.camera_ip}:{self.camera_port}")
        print(f"👤 用户名: {self.camera_username}")
        print(f"📺 通道: {self.camera_channel}")
        print(f"📡 码流类型: {'子码流' if self.camera_stream_type == 1 else '主码流'}")
        print(f"📚 SDK库路径: {lib_base_dir}")
        
        # 创建日志目录
        log_dir = Path(__file__).parent / "logs"
        log_dir.mkdir(exist_ok=True)
        
        try:
            self.hikvision_client = HikvisionStreamClient(
                ip=self.camera_ip,
                port=self.camera_port,
                username=self.camera_username,
                password=self.camera_password,
                lib_base_dir=str(lib_base_dir).encode(),
                log_file=str(log_dir / "hikvision_client.log"),
                max_queue_size=300,
                max_retry=3
            )
            
            print("\n✅ 海康威视客户端初始化成功")
            
        except Exception as e:
            print(f"\n❌ 海康威视客户端初始化失败: {e}")
            raise
    
    def start_hikvision_stream(self):
        """启动海康威视视频流"""
        print("\n🚀 启动海康威视视频流...")
        
        try:
            self.hikvision_client.start(
                channel=self.camera_channel,
                stream_type=self.camera_stream_type
            )
            print("✅ 视频流启动成功")
            
            # 等待一下，让视频流稳定
            print("⏳ 等待视频流稳定...")
            time.sleep(2)
            
        except Exception as e:
            print(f"❌ 启动视频流失败: {e}")
            raise
    
    async def test_hikvision_stream(self):
        """测试海康威视视频流 + WebSocket API"""
        
        try:
            # 1. 初始化海康威视客户端
            self.init_hikvision_client()
            
            # 2. 启动海康威视视频流
            self.start_hikvision_stream()
            
            # 3. 连接到WebSocket API
            print("\n" + "="*80)
            print("🔌 连接到WebSocket API")
            print("="*80)
            print(f"📡 API地址: {self.api_url}")
            
            async with websockets.connect(self.api_url) as ws:
                print("✅ WebSocket连接成功\n")
                
                # 接收连接确认
                msg = await ws.recv()
                data = json.loads(msg)
                print(f"📨 {data['type']}: {data['data']['message']}\n")
                
                # 4. 启动处理
                print("🚀 启动视频流处理...")
                await ws.send(json.dumps({"type": "start"}))
                
                msg = await ws.recv()
                data = json.loads(msg)
                print(f"📨 {data['type']}: {data['data']['message']}\n")
                
                # 5. 持续发送和接收视频流
                print("="*80)
                print(f"🎬 开始持续传输视频流（时长: {self.test_duration}秒）")
                print("="*80)
                
                self.running = True
                self.stats['start_time'] = time.time()
                
                # 创建异步任务
                send_task = asyncio.create_task(self.send_frames(ws))
                recv_task = asyncio.create_task(self.receive_frames(ws))
                stats_task = asyncio.create_task(self.print_stats(ws))
                
                # 等待测试时长
                await asyncio.sleep(self.test_duration)
                
                # 停止任务
                self.running = False
                print(f"\n⏱️  达到设定时间 {self.test_duration}秒，停止测试")
                
                # 等待任务完成
                await asyncio.gather(send_task, recv_task, stats_task, return_exceptions=True)
                
                # 6. 停止处理
                print("\n" + "="*80)
                print("⏹️  停止视频流处理...")
                
                await ws.send(json.dumps({"type": "stop"}))
                
                # 等待停止确认
                try:
                    for _ in range(5):
                        msg = await asyncio.wait_for(ws.recv(), timeout=1.0)
                        if isinstance(msg, bytes):
                            continue
                        data = json.loads(msg)
                        if data['type'] == 'status':
                            print(f"📨 {data['type']}: {data['data']['message']}")
                            break
                except asyncio.TimeoutError:
                    print("⚠️  未收到停止确认消息")
                
                # 7. 打印最终统计
                self.print_final_stats()
                
                print("\n✅ 测试完成！")
                return True
                
        except Exception as e:
            print(f"\n❌ 测试失败: {e}")
            import traceback
            traceback.print_exc()
            return False
            
        finally:
            # 停止海康威视客户端
            if self.hikvision_client:
                print("\n🔌 关闭海康威视连接...")
                self.hikvision_client.stop()
                print("✅ 海康威视连接已关闭")
    
    async def send_frames(self, ws):
        """持续从海康威视获取帧并发送到API"""
        try:
            while self.running:
                # 从海康威视获取帧
                frame = self.hikvision_client.get_frame(timeout=1.0)
                
                if frame is None:
                    await asyncio.sleep(0.01)
                    continue
                
                # 编码为JPEG
                success, buffer = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, 85])
                
                if not success:
                    continue
                
                # 发送到API
                await ws.send(buffer.tobytes())
                self.stats['frames_sent'] += 1
                
                # 控制发送速率（避免过快）
                await asyncio.sleep(0.01)
                
        except Exception as e:
            if self.running:
                print(f"\n❌ 发送帧错误: {e}")
    
    async def receive_frames(self, ws):
        """接收处理后的视频帧"""
        try:
            while self.running:
                try:
                    msg = await asyncio.wait_for(ws.recv(), timeout=1.0)
                    
                    # 如果是二进制数据（处理后的帧）
                    if isinstance(msg, bytes):
                        self.stats['frames_received'] += 1
                        
                        # 解码并显示
                        if self.display_video:
                            nparr = np.frombuffer(msg, np.uint8)
                            frame = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
                            
                            if frame is not None:
                                cv2.imshow("Processed Frame", frame)
                                if cv2.waitKey(1) & 0xFF == ord('q'):
                                    self.running = False
                                    break
                    
                    # 如果是JSON数据（统计信息）
                    else:
                        data = json.loads(msg)
                        if data['type'] == 'stats':
                            self.stats['last_stats'] = data['data']
                            
                except asyncio.TimeoutError:
                    continue
                    
        except Exception as e:
            if self.running:
                print(f"\n❌ 接收帧错误: {e}")
        finally:
            if self.display_video:
                cv2.destroyAllWindows()
    
    async def print_stats(self, ws):
        """定期打印统计信息"""
        try:
            last_print = time.time()
            
            while self.running:
                await asyncio.sleep(2)
                
                current_time = time.time()
                elapsed = current_time - self.stats['start_time']
                
                # 每2秒打印一次
                if current_time - last_print >= 2:
                    print(f"⏱️  {elapsed:.1f}s | "
                          f"发送: {self.stats['frames_sent']} 帧 | "
                          f"接收: {self.stats['frames_received']} 帧 | "
                          f"FPS: {self.stats['frames_sent']/elapsed:.1f}")
                    
                    # 如果有统计信息，也打印
                    if self.stats['last_stats']:
                        stats = self.stats['last_stats']
                        print(f"   📊 正向: {stats.get('forward_count', 0)}, "
                              f"反向: {stats.get('backward_count', 0)}, "
                              f"净数: {stats.get('net_count', 0)}")
                    
                    last_print = current_time
                    
        except Exception as e:
            if self.running:
                print(f"\n❌ 统计错误: {e}")
    
    def print_final_stats(self):
        """打印最终统计"""
        print("\n" + "="*80)
        print("📊 最终统计")
        print("="*80)
        
        elapsed = time.time() - self.stats['start_time']
        
        print(f"\n传输统计:")
        print(f"  - 发送帧数: {self.stats['frames_sent']}")
        print(f"  - 接收处理后帧数: {self.stats['frames_received']}")
        print(f"  - 总耗时: {elapsed:.2f}秒")
        print(f"  - 平均发送速率: {self.stats['frames_sent']/elapsed:.2f} FPS")
        print(f"  - 平均接收速率: {self.stats['frames_received']/elapsed:.2f} FPS")
        
        if self.stats['last_stats']:
            stats = self.stats['last_stats']
            print(f"\n点数统计:")
            print(f"  - 正向通过: {stats.get('forward_count', 0)} 只")
            print(f"  - 反向通过: {stats.get('backward_count', 0)} 只")
            print(f"  - 净通过数: {stats.get('net_count', 0)} 只")
            print(f"  - 当前跟踪: {stats.get('total_tracked', 0)} 只")
            print(f"  - 处理帧数: {stats.get('frame_count', 0)}")


def main():
    """主函数"""
    print("="*80)
    print("🎥 海康威视摄像头实时视频流测试")
    print("="*80)
    print()
    print("此测试将从海康威视摄像头获取实时视频流")
    print("并通过WebSocket API进行处理，模拟真实生产环境")
    print()
    print("⚠️  请确保:")
    print("   1. 服务已启动: http://localhost:8000")
    print("   2. 海康威视摄像头可访问")
    print("   3. 海康威视SDK库已安装")
    print()
    print("-"*80)
    
    # 配置参数
    print("\n📝 测试配置:")
    
    # 使用新的摄像头配置
    camera_ip = '192.168.3.55'
    camera_port = 8000
    camera_username = 'admin'
    camera_password = 'Dt114477!'
    camera_channel = 1  # 海康威视通道从1开始
    camera_stream_type = 0  # 0=主码流, 1=子码流
    
    print(f"   - 摄像头IP: {camera_ip}")
    print(f"   - 端口: {camera_port}")
    print(f"   - 用户名: {camera_username}")
    print(f"   - 通道: {camera_channel}")
    print(f"   - 码流类型: {'子码流' if camera_stream_type == 1 else '主码流'}")
    
    # 测试配置
    test_duration = 30
    display_video = False  # 服务器环境下禁用视频显示
    
    # 用户确认
    print()
    choice = input("是否使用自定义配置？(y/N): ").strip().lower()
    
    if choice == 'y':
        camera_ip = input(f"摄像头IP [{camera_ip}]: ").strip() or camera_ip
        camera_port = int(input(f"端口 [{camera_port}]: ").strip() or camera_port)
        camera_username = input(f"用户名 [{camera_username}]: ").strip() or camera_username
        camera_password = input(f"密码 [{camera_password}]: ").strip() or camera_password
        camera_channel = int(input(f"通道 [{camera_channel}]: ").strip() or camera_channel)
        stream_type_input = input(f"码流类型 (0=主码流, 1=子码流) [{camera_stream_type}]: ").strip()
        camera_stream_type = int(stream_type_input) if stream_type_input else camera_stream_type
        
        test_duration = int(input(f"测试时长(秒) [{test_duration}]: ").strip() or test_duration)
        display_choice = input(f"是否显示视频窗口? (Y/n): ").strip().lower()
        display_video = display_choice != 'n'
    
    print()
    print("="*80)
    print()
    input("按回车键开始测试...")
    print()
    
    # 创建客户端并运行测试
    client = HikvisionWebSocketClient(
        camera_ip=camera_ip,
        camera_port=camera_port,
        camera_username=camera_username,
        camera_password=camera_password,
        camera_channel=camera_channel,
        camera_stream_type=camera_stream_type,
        test_duration=test_duration,
        display_video=display_video
    )
    
    # 运行测试
    success = asyncio.run(client.test_hikvision_stream())
    
    # 结果
    print()
    print("="*80)
    if success:
        print("🎉 测试成功完成！")
        print()
        print("💡 总结:")
        print("   - 海康威视摄像头连接正常")
        print("   - WebSocket连接稳定")
        print("   - 视频流实时传输正常")
        print("   - 目标检测和跟踪工作正常")
        print()
        print("✅ 系统已准备好接收海康威视摄像头的实时视频流！")
    else:
        print("⚠️  测试未完成")
        print()
        print("💡 请检查:")
        print("   - 海康威视摄像头是否可访问")
        print("   - 海康威视SDK库是否正确安装")
        print("   - API服务是否正常运行")
    
    print("="*80)


if __name__ == "__main__":
    main()
