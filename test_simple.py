#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
简单的视频流测试脚本
测试WebSocket视频流传输和处理功能
"""

import asyncio
import websockets
import json
import cv2
import numpy as np
from pathlib import Path


async def test_basic_connection():
    """测试1: 基本连接和控制消息"""
    print("\n" + "="*60)
    print("🧪 测试1: 基本WebSocket连接")
    print("="*60)
    
    uri = "ws://localhost:8000/api/v1/video/ws/video/test_camera"
    
    try:
        async with websockets.connect(uri) as websocket:
            print("✅ WebSocket连接成功！")
            
            # 1. 接收连接消息
            message = await websocket.recv()
            data = json.loads(message)
            print(f"📨 收到: {data['type']} - {data['data']['message']}")
            
            # 2. 发送启动消息
            print("\n🚀 发送启动命令...")
            await websocket.send(json.dumps({
                "type": "start",
                "config": {}
            }))
            response = await websocket.recv()
            data = json.loads(response)
            print(f"📨 收到: {data['type']} - {data['data']['message']}")
            
            # 3. 心跳测试
            print("\n💓 测试心跳...")
            await websocket.send(json.dumps({"type": "heartbeat"}))
            response = await websocket.recv()
            print(f"📨 收到: heartbeat响应")
            
            # 4. 获取统计信息
            print("\n📊 获取统计信息...")
            await websocket.send(json.dumps({"type": "get_stats"}))
            response = await websocket.recv()
            data = json.loads(response)
            print(f"📨 统计数据: {data['data']}")
            
            # 5. 停止
            print("\n⏹️  发送停止命令...")
            await websocket.send(json.dumps({"type": "stop"}))
            response = await websocket.recv()
            data = json.loads(response)
            print(f"📨 收到: {data['type']} - {data['data']['message']}")
            
            print("\n✅ 测试1完成！\n")
            return True
            
    except Exception as e:
        print(f"\n❌ 错误: {e}\n")
        return False


async def test_image_processing():
    """测试2: 发送测试图像并接收处理结果"""
    print("\n" + "="*60)
    print("🧪 测试2: 图像处理测试")
    print("="*60)
    
    uri = "ws://localhost:8000/api/v1/video/ws/video/test_image"
    
    try:
        async with websockets.connect(uri) as websocket:
            print("✅ WebSocket连接成功！")
            
            # 接收连接消息
            await websocket.recv()
            
            # 启动处理
            await websocket.send(json.dumps({"type": "start"}))
            await websocket.recv()
            print("🚀 处理已启动")
            
            # 创建测试图像
            print("\n📸 生成测试图像...")
            img = np.zeros((720, 1280, 3), dtype=np.uint8)
            
            # 绘制一些测试内容
            cv2.rectangle(img, (100, 100), (300, 300), (0, 255, 0), 2)
            cv2.putText(img, "Test Frame", (400, 360), 
                       cv2.FONT_HERSHEY_SIMPLEX, 2, (255, 255, 255), 3)
            
            # 编码为JPEG
            success, buffer = cv2.imencode('.jpg', img, 
                                          [cv2.IMWRITE_JPEG_QUALITY, 85])
            
            if not success:
                print("❌ 图像编码失败")
                return False
            
            frame_bytes = buffer.tobytes()
            print(f"📤 发送图像帧 ({len(frame_bytes)} bytes)")
            
            # 发送图像帧
            await websocket.send(frame_bytes)
            
            # 接收处理后的帧
            print("⏳ 等待处理结果...")
            response = await asyncio.wait_for(websocket.recv(), timeout=10.0)
            
            if isinstance(response, bytes):
                print(f"✅ 收到处理后的图像 ({len(response)} bytes)")
                
                # 解码并保存
                nparr = np.frombuffer(response, np.uint8)
                processed_img = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
                
                if processed_img is not None:
                    output_path = "service/output/test_processed.jpg"
                    cv2.imwrite(output_path, processed_img)
                    print(f"💾 处理后的图像已保存到: {output_path}")
            else:
                data = json.loads(response)
                print(f"📨 收到消息: {data}")
            
            # 停止处理
            await websocket.send(json.dumps({"type": "stop"}))
            await websocket.recv()
            
            print("\n✅ 测试2完成！\n")
            return True
            
    except asyncio.TimeoutError:
        print("\n❌ 接收超时！\n")
        return False
    except Exception as e:
        print(f"\n❌ 错误: {e}\n")
        return False


async def test_video_file():
    """测试3: 从视频文件读取并处理"""
    print("\n" + "="*60)
    print("🧪 测试3: 视频文件处理测试")
    print("="*60)
    
    # 检查是否有视频文件
    video_paths = [
        "/home/kangdong/视频1.mp4",
        "deliverable_pack/test_video.mp4",
    ]
    
    video_path = None
    for path in video_paths:
        if Path(path).exists():
            video_path = path
            break
    
    if not video_path:
        print("⚠️  未找到测试视频文件，跳过此测试")
        print(f"   可用视频路径: {video_paths}")
        return True
    
    print(f"📹 使用视频文件: {video_path}")
    
    uri = "ws://localhost:8000/api/v1/video/ws/video/test_video"
    
    try:
        async with websockets.connect(uri) as websocket:
            print("✅ WebSocket连接成功！")
            
            # 接收连接消息
            await websocket.recv()
            
            # 启动处理
            await websocket.send(json.dumps({"type": "start"}))
            await websocket.recv()
            print("🚀 处理已启动\n")
            
            # 打开视频文件
            cap = cv2.VideoCapture(video_path)
            if not cap.isOpened():
                print(f"❌ 无法打开视频文件: {video_path}")
                return False
            
            total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
            fps = cap.get(cv2.CAP_PROP_FPS)
            print(f"📊 视频信息:")
            print(f"   - 总帧数: {total_frames}")
            print(f"   - 帧率: {fps}")
            
            # 处理前10帧进行测试
            frame_count = 0
            max_frames = min(10, total_frames)
            
            print(f"\n🎬 开始处理前 {max_frames} 帧...\n")
            
            while frame_count < max_frames:
                ret, frame = cap.read()
                if not ret:
                    break
                
                # 编码帧
                success, buffer = cv2.imencode('.jpg', frame, 
                                              [cv2.IMWRITE_JPEG_QUALITY, 85])
                if not success:
                    continue
                
                # 发送帧
                await websocket.send(buffer.tobytes())
                frame_count += 1
                
                # 接收处理结果
                try:
                    response = await asyncio.wait_for(websocket.recv(), timeout=5.0)
                    
                    if isinstance(response, bytes):
                        print(f"  ✓ 帧 {frame_count}/{max_frames} 处理完成 "
                              f"({len(response)} bytes)")
                    else:
                        data = json.loads(response)
                        if data['type'] == 'stats':
                            stats = data['data']
                            print(f"  📊 统计: Forward={stats.get('forward_count', 0)}, "
                                  f"Backward={stats.get('backward_count', 0)}, "
                                  f"Net={stats.get('net_count', 0)}")
                except asyncio.TimeoutError:
                    print(f"  ⚠️  帧 {frame_count} 处理超时")
                
                # 短暂延迟
                await asyncio.sleep(0.1)
            
            cap.release()
            
            # 获取最终统计
            print("\n📊 获取最终统计信息...")
            await websocket.send(json.dumps({"type": "get_stats"}))
            response = await websocket.recv()
            data = json.loads(response)
            
            if 'data' in data:
                stats = data['data']
                print(f"\n最终统计:")
                print(f"  - 正向通过: {stats.get('forward_count', 0)}")
                print(f"  - 反向通过: {stats.get('backward_count', 0)}")
                print(f"  - 净通过: {stats.get('net_count', 0)}")
                print(f"  - 已处理帧数: {stats.get('frame_count', 0)}")
            
            # 停止处理
            await websocket.send(json.dumps({"type": "stop"}))
            await websocket.recv()
            
            print("\n✅ 测试3完成！\n")
            return True
            
    except Exception as e:
        print(f"\n❌ 错误: {e}\n")
        import traceback
        traceback.print_exc()
        return False


async def main():
    """主测试函数"""
    print("\n" + "="*60)
    print("🎯 过道点数服务 - WebSocket视频流测试")
    print("="*60)
    print("\n确保服务已启动: http://localhost:8000")
    print("API文档: http://localhost:8000/docs\n")
    
    input("按回车键开始测试...")
    
    results = []
    
    # 测试1: 基本连接
    result1 = await test_basic_connection()
    results.append(("基本连接测试", result1))
    
    input("\n按回车键继续下一个测试...")
    
    # 测试2: 图像处理
    result2 = await test_image_processing()
    results.append(("图像处理测试", result2))
    
    input("\n按回车键继续下一个测试...")
    
    # 测试3: 视频文件处理
    result3 = await test_video_file()
    results.append(("视频文件处理测试", result3))
    
    # 打印测试结果
    print("\n" + "="*60)
    print("📋 测试结果汇总")
    print("="*60)
    for test_name, result in results:
        status = "✅ 通过" if result else "❌ 失败"
        print(f"{status} - {test_name}")
    
    print("\n" + "="*60)
    
    passed = sum(1 for _, r in results if r)
    total = len(results)
    print(f"\n总计: {passed}/{total} 个测试通过")
    
    if passed == total:
        print("🎉 所有测试通过！")
    else:
        print("⚠️  部分测试失败，请查看日志")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n\n⚠️  测试被用户中断")
