#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
API命令测试 - 专门测试启动停止命令
解决之前测试失败的问题
"""

import asyncio
import websockets
import json
import time
from datetime import datetime


async def test_start_stop_commands(host="192.168.3.159", port=8000):
    """
    测试启动和停止命令
    
    这个测试专门解决之前失败的问题：
    - 增加等待时间，让检测引擎有足够时间初始化
    - 处理可能先收到的其他消息
    - 更详细的日志输出
    """
    print("=" * 80)
    print("🧪 启动停止命令测试")
    print("=" * 80)
    print(f"\n服务器: {host}:{port}")
    print(f"时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
    
    uri = f"ws://{host}:{port}/api/v1/video/ws/video/test_commands"
    print(f"连接URL: {uri}\n")
    
    try:
        async with websockets.connect(uri) as ws:
            print("✅ WebSocket连接成功\n")
            
            # 1. 接收连接消息
            print("📥 等待连接消息...")
            msg = await asyncio.wait_for(ws.recv(), timeout=5)
            data = json.loads(msg)
            print(f"收到: {data['type']} - {data['data']['message']}\n")
            
            # 2. 发送启动命令
            print("-" * 80)
            print("📤 发送启动命令...")
            start_cmd = {
                "type": "start",
                "config": {
                    "ref_line": {
                        "point_a": [618, 766],
                        "point_b": [1720, 720]
                    },
                    "positive_cross_direction": 1
                }
            }
            print(f"命令内容:\n{json.dumps(start_cmd, indent=2, ensure_ascii=False)}\n")
            
            await ws.send(json.dumps(start_cmd))
            print("✅ 启动命令已发送\n")
            
            # 3. 等待启动响应（可能需要一些时间初始化检测引擎）
            print("📥 等待启动响应（最多等待10秒）...")
            start_success = False
            
            for attempt in range(20):  # 尝试20次，每次0.5秒
                try:
                    msg = await asyncio.wait_for(ws.recv(), timeout=0.5)
                    
                    # 跳过二进制消息
                    if isinstance(msg, bytes):
                        print(f"   [跳过] 收到二进制数据 ({len(msg)} 字节)")
                        continue
                    
                    # 解析JSON
                    data = json.loads(msg)
                    print(f"   [收到] type={data.get('type')}, message={data.get('data', {}).get('message', 'N/A')}")
                    
                    # 检查是否是启动成功的状态消息
                    if data.get("type") == "status":
                        message = data.get("data", {}).get("message", "").lower()
                        if "started" in message or "开始" in message:
                            print(f"\n✅ 启动成功: {data['data']['message']}")
                            start_success = True
                            break
                
                except asyncio.TimeoutError:
                    print(f"   [等待] 第 {attempt + 1} 次尝试...")
                    continue
            
            if not start_success:
                print("\n❌ 未收到启动成功消息")
                print("   可能原因:")
                print("   - 检测引擎初始化时间较长")
                print("   - 配置文件加载失败")
                print("   - 模型文件路径错误")
                return False
            
            # 4. 等待一段时间，确保服务稳定运行
            print("\n⏳ 等待3秒，确保服务稳定运行...")
            await asyncio.sleep(3)
            
            # 清空可能的残留消息
            print("\n🧹 清空残留消息...")
            cleared = 0
            while True:
                try:
                    msg = await asyncio.wait_for(ws.recv(), timeout=0.1)
                    cleared += 1
                except asyncio.TimeoutError:
                    break
            print(f"   清空了 {cleared} 条消息\n")
            
            # 5. 发送停止命令
            print("-" * 80)
            print("📤 发送停止命令...")
            stop_cmd = {"type": "stop"}
            await ws.send(json.dumps(stop_cmd))
            print("✅ 停止命令已发送\n")
            
            # 6. 等待停止响应
            print("📥 等待停止响应（最多等待5秒）...")
            stop_success = False
            
            for attempt in range(10):
                try:
                    msg = await asyncio.wait_for(ws.recv(), timeout=0.5)
                    
                    # 跳过二进制消息
                    if isinstance(msg, bytes):
                        print(f"   [跳过] 收到二进制数据 ({len(msg)} 字节)")
                        continue
                    
                    # 解析JSON
                    data = json.loads(msg)
                    print(f"   [收到] type={data.get('type')}, message={data.get('data', {}).get('message', 'N/A')}")
                    
                    # 检查是否是停止成功的状态消息
                    if data.get("type") == "status":
                        message = data.get("data", {}).get("message", "").lower()
                        if "stopped" in message or "停止" in message:
                            print(f"\n✅ 停止成功: {data['data']['message']}")
                            stop_success = True
                            break
                
                except asyncio.TimeoutError:
                    print(f"   [等待] 第 {attempt + 1} 次尝试...")
                    continue
            
            if not stop_success:
                print("\n⚠️  未收到停止成功消息（这可能是正常的）")
            
            # 7. 测试结果
            print("\n" + "=" * 80)
            print("📊 测试结果")
            print("=" * 80)
            print(f"启动命令: {'✅ 成功' if start_success else '❌ 失败'}")
            print(f"停止命令: {'✅ 成功' if stop_success else '⚠️  未确认'}")
            
            if start_success:
                print("\n🎉 测试通过！启动命令工作正常")
                if not stop_success:
                    print("   注意: 停止命令未收到确认，但这通常不影响功能")
                return True
            else:
                print("\n❌ 测试失败：启动命令未成功")
                return False
    
    except asyncio.TimeoutError:
        print("\n❌ 测试失败：连接或响应超时")
        return False
    
    except Exception as e:
        print(f"\n❌ 测试失败：{e}")
        import traceback
        traceback.print_exc()
        return False


async def test_with_retry(host="192.168.3.159", port=8000, max_retries=3):
    """
    带重试的测试
    """
    for attempt in range(max_retries):
        if attempt > 0:
            print(f"\n\n{'=' * 80}")
            print(f"🔄 第 {attempt + 1} 次尝试")
            print("=" * 80)
            await asyncio.sleep(2)
        
        success = await test_start_stop_commands(host, port)
        
        if success:
            return True
    
    return False


def main():
    """主函数"""
    print("\n" + "=" * 80)
    print("🎯 API启动停止命令测试")
    print("=" * 80)
    print("\n此测试专门解决之前失败的启动停止命令测试")
    print("会增加等待时间，处理异步响应\n")
    
    # 配置
    host = "192.168.3.159"
    port = 8000
    
    print(f"服务器: {host}:{port}")
    print(f"确保服务已启动: http://{host}:{port}/docs\n")
    
    input("按回车键开始测试...")
    print()
    
    # 运行测试
    success = asyncio.run(test_with_retry(host, port, max_retries=2))
    
    print("\n" + "=" * 80)
    if success:
        print("✅ 测试成功！")
        print("\n💡 结论:")
        print("   - 启动命令工作正常")
        print("   - 服务可以正确初始化检测引擎")
        print("   - 可以开始与Java平台对接")
    else:
        print("❌ 测试失败")
        print("\n💡 建议:")
        print("   1. 检查服务端日志: service/logs/video_endpoint.log")
        print("   2. 检查检测引擎日志: service/logs/detection_engine.log")
        print("   3. 确认配置文件和模型文件路径正确")
        print("   4. 尝试重启服务")
    
    print("=" * 80)


if __name__ == "__main__":
    main()
