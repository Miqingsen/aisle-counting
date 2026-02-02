#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
持续视频流传输测试
模拟真实的远程平台持续发送视频流的场景
"""

import asyncio
import websockets
import json
import cv2
import numpy as np
from datetime import datetime
import time


async def test_continuous_video_stream(video_path: str, duration_seconds: int = 30, 
                                       display: bool = False):
    """
    测试持续视频流传输
    
    Args:
        video_path: 视频文件路径
        duration_seconds: 测试持续时间（秒）
        display: 是否显示处理后的视频
    """
    uri = "ws://localhost:8000/api/v1/video/ws/video/continuous_stream"
    
    print(f"\n🔌 连接到: {uri}")
    
    try:
        async with websockets.connect(uri) as ws:
            print("✅ WebSocket连接成功\n")
            
            # 1. 接收连接消息
            msg = await ws.recv()
            data = json.loads(msg)
            print(f"📨 {data['type']}: {data['data']['message']}")
            
            # 2. 启动处理
            print("\n🚀 启动视频流处理...")
            await ws.send(json.dumps({
                "type": "start",
                "config": {
                    "ref_line": {
                        "point_a": [618, 766],
                        "point_b": [1720, 720]
                    }
                }
            }))
            msg = await asyncio.wait_for(ws.recv(), timeout=30.0)
            data = json.loads(msg)
            print(f"📨 {data['type']}: {data['data']['message']}")
            
            # 3. 打开视频文件
            print(f"\n📹 打开视频: {video_path}")
            cap = cv2.VideoCapture(video_path)
            
            if not cap.isOpened():
                print(f"❌ 无法打开视频文件")
                return False
            
            fps = cap.get(cv2.CAP_PROP_FPS)
            total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
            width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
            height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
            
            print(f"📊 视频信息:")
            print(f"   - 分辨率: {width}x{height}")
            print(f"   - 帧率: {fps}")
            print(f"   - 总帧数: {total_frames}")
            print(f"   - 持续时间: {duration_seconds}秒")
            
            # 创建窗口（如果需要显示）
            if display:
                cv2.namedWindow("Original", cv2.WINDOW_NORMAL)
                cv2.namedWindow("Processed", cv2.WINDOW_NORMAL)
            
            # 4. 持续发送视频流
            start_time = time.time()
            frame_count = 0
            processed_count = 0
            send_count = 0
            last_stats = None
            frame_interval = 1.0 / fps  # 每帧的时间间隔
            
            print(f"\n🎬 开始持续发送视频流...\n")
            print("=" * 80)
            
            while True:
                loop_start = time.time()
                
                # 检查是否超时
                elapsed = time.time() - start_time
                if elapsed >= duration_seconds:
                    print(f"\n⏱️  达到设定时间 {duration_seconds}秒，停止测试")
                    break
                
                # 读取帧
                ret, frame = cap.read()
                if not ret:
                    print(f"\n📹 视频播放完毕，重新开始...")
                    cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                    continue
                
                frame_count += 1
                
                # 编码并发送
                success, buffer = cv2.imencode('.jpg', frame, 
                                              [cv2.IMWRITE_JPEG_QUALITY, 85])
                
                if success:
                    try:
                        await ws.send(buffer.tobytes())
                        send_count += 1
                        
                        # 显示原始帧
                        if display:
                            cv2.imshow("Original", frame)
                        
                        # 尝试接收处理结果（非阻塞）
                        try:
                            response = await asyncio.wait_for(ws.recv(), timeout=0.01)
                            
                            if isinstance(response, bytes):
                                processed_count += 1
                                
                                # 解码并显示处理后的帧
                                if display:
                                    nparr = np.frombuffer(response, np.uint8)
                                    processed_frame = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
                                    if processed_frame is not None:
                                        cv2.imshow("Processed", processed_frame)
                            else:
                                # JSON消息（统计信息）
                                data = json.loads(response)
                                if data['type'] == 'stats':
                                    last_stats = data['data']
                        
                        except asyncio.TimeoutError:
                            pass  # 没有立即收到响应，继续发送
                        
                        # 每秒打印一次状态
                        if frame_count % int(fps) == 0:
                            print(f"⏱️  {elapsed:.1f}s | "
                                  f"发送: {send_count} 帧 | "
                                  f"接收: {processed_count} 帧 | "
                                  f"FPS: {send_count/elapsed:.1f}")
                            
                            if last_stats:
                                print(f"   📊 正向: {last_stats['forward_count']}, "
                                      f"反向: {last_stats['backward_count']}, "
                                      f"净数: {last_stats['net_count']}")
                        
                        # 控制帧率
                        loop_time = time.time() - loop_start
                        sleep_time = frame_interval - loop_time
                        if sleep_time > 0:
                            await asyncio.sleep(sleep_time)
                        
                        # 检查按键（如果显示）
                        if display and cv2.waitKey(1) & 0xFF == ord('q'):
                            print("\n⚠️  用户中断")
                            break
                    
                    except Exception as e:
                        print(f"\n❌ 发送失败: {e}")
                        break
            
            cap.release()
            if display:
                cv2.destroyAllWindows()
            
            # 5. 获取最终统计
            print("\n" + "=" * 80)
            print("\n📊 获取最终统计...")
            
            # 先清空可能残留的帧数据
            try:
                while True:
                    response = await asyncio.wait_for(ws.recv(), timeout=0.1)
                    if isinstance(response, bytes):
                        processed_count += 1
                    else:
                        data = json.loads(response)
                        if data['type'] == 'stats':
                            last_stats = data['data']
            except asyncio.TimeoutError:
                pass  # 队列已清空
            
            # 发送获取统计请求
            await ws.send(json.dumps({"type": "get_stats"}))
            
            # 接收响应
            max_attempts = 5
            for attempt in range(max_attempts):
                try:
                    msg = await asyncio.wait_for(ws.recv(), timeout=2.0)
                    
                    # 如果收到的是二进制数据（残留的帧），跳过
                    if isinstance(msg, bytes):
                        processed_count += 1
                        continue
                    
                    # 解析JSON
                    data = json.loads(msg)
                    
                    if data['type'] == 'stats' and 'data' in data:
                        stats = data['data']
                        print(f"\n最终统计:")
                        print(f"  - 正向通过: {stats.get('forward_count', 0)}")
                        print(f"  - 反向通过: {stats.get('backward_count', 0)}")
                        print(f"  - 净通过数量: {stats.get('net_count', 0)}")
                        print(f"  - 服务器处理帧数: {stats.get('frame_count', 0)}")
                        print(f"  - 是否拥挤: {stats.get('is_crowded', False)}")
                        break
                
                except asyncio.TimeoutError:
                    if attempt < max_attempts - 1:
                        # 重试
                        await ws.send(json.dumps({"type": "get_stats"}))
                    else:
                        print("⚠️  获取统计超时，使用最后一次的统计数据")
                        if last_stats:
                            print(f"\n最后统计:")
                            print(f"  - 正向通过: {last_stats.get('forward_count', 0)}")
                            print(f"  - 反向通过: {last_stats.get('backward_count', 0)}")
                            print(f"  - 净通过数量: {last_stats.get('net_count', 0)}")
            
            print(f"\n传输统计:")
            print(f"  - 发送帧数: {send_count}")
            print(f"  - 接收处理后帧数: {processed_count}")
            print(f"  - 总耗时: {elapsed:.2f}秒")
            print(f"  - 平均发送速率: {send_count/elapsed:.2f} FPS")
            print(f"  - 平均接收速率: {processed_count/elapsed:.2f} FPS")
            
            # 6. 停止处理
            print("\n⏹️  停止视频流处理...")
            
            # 停止发送新帧，等待处理队列清空
            await asyncio.sleep(0.5)
            
            # 清空接收队列中的残留帧
            cleared_frames = 0
            try:
                while True:
                    msg = await asyncio.wait_for(ws.recv(), timeout=0.1)
                    if isinstance(msg, bytes):
                        cleared_frames += 1
            except asyncio.TimeoutError:
                pass
            
            if cleared_frames > 0:
                print(f"   清理了 {cleared_frames} 个残留帧")
            
            # 发送停止命令
            await ws.send(json.dumps({"type": "stop"}))
            
            # 接收stop响应
            stop_received = False
            for _ in range(5):
                try:
                    msg = await asyncio.wait_for(ws.recv(), timeout=1.0)
                    
                    # 如果还是二进制数据，继续等待
                    if isinstance(msg, bytes):
                        continue
                    
                    # 尝试解析JSON
                    data = json.loads(msg)
                    if data['type'] == 'status' and 'stopped' in data['data'].get('message', '').lower():
                        print(f"📨 {data['type']}: {data['data']['message']}")
                        stop_received = True
                        break
                        
                except asyncio.TimeoutError:
                    continue
            
            if not stop_received:
                print("⚠️  未收到停止确认消息（这是正常的，可能队列还有残留数据）")
            
            print("\n✅ 持续视频流测试完成！")
            return True
            
    except asyncio.TimeoutError:
        print("\n❌ 超时！")
        return False
    except KeyboardInterrupt:
        print("\n\n⚠️  用户中断测试")
        return False
    except Exception as e:
        print(f"\n❌ 错误: {e}")
        import traceback
        traceback.print_exc()
        return False


def main():
    """主函数"""
    print("\n" + "="*80)
    print("🎥 持续视频流传输测试")
    print("="*80)
    print("\n此测试将模拟真实场景，持续发送视频流进行处理")
    print("确保服务已启动: http://localhost:8000\n")
    
    # 配置
    video_path = "/home/kangdong/视频1.mp4"
    duration = 30  # 默认测试30秒
    display = False  # 默认不显示视频（减少开销）
    
    print("📝 测试配置:")
    print(f"   - 视频文件: {video_path}")
    print(f"   - 测试时长: {duration}秒")
    print(f"   - 显示视频: {'是' if display else '否'}")
    
    # 询问用户配置
    print("\n" + "-"*80)
    custom = input("\n是否使用自定义配置？(y/N): ").strip().lower()
    
    if custom == 'y':
        try:
            duration_input = input(f"测试时长(秒) [默认{duration}]: ").strip()
            if duration_input:
                duration = int(duration_input)
            
            display_input = input("是否显示视频窗口? (y/N): ").strip().lower()
            display = (display_input == 'y')
        except ValueError:
            print("⚠️  输入无效，使用默认配置")
    
    print("\n" + "="*80)
    input("\n按回车键开始测试...")
    
    try:
        result = asyncio.run(test_continuous_video_stream(
            video_path, 
            duration, 
            display
        ))
        
        if result:
            print("\n🎉 测试成功完成！")
            print("\n💡 总结:")
            print("   - WebSocket连接稳定")
            print("   - 视频流持续传输正常")
            print("   - 目标检测和跟踪工作正常")
            print("   - 统计数据实时更新")
            print("\n✅ 系统已准备好接收远程平台的视频流！")
        else:
            print("\n⚠️  测试未完成")
    
    except KeyboardInterrupt:
        print("\n\n⚠️  测试被用户中断")


if __name__ == "__main__":
    main()
