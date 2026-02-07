#!/usr/bin/env python3
# coding=utf-8
"""
海康威视摄像头连接测试

简单测试是否能连接到摄像头并获取视频流
"""

import os
import sys
import cv2
import time
from pathlib import Path

# 添加代码路径 - 正确的路径应该是从test目录向上两级到项目根目录
project_root = Path(__file__).parent.parent.parent
hikvision_code_path = project_root / "deliverable_pack" / "Linux" / "code"

if not hikvision_code_path.exists():
    print(f"❌ 错误: 海康代码路径不存在: {hikvision_code_path}")
    print(f"   当前文件位置: {Path(__file__).resolve()}")
    print(f"   项目根目录: {project_root.resolve()}")
    sys.exit(1)

sys.path.insert(0, str(hikvision_code_path))

try:
    from hikvision_client import HikvisionStreamClient
except ImportError as e:
    print(f"❌ 错误: 无法导入 hikvision_client: {e}")
    print(f"   代码路径: {hikvision_code_path}")
    print(f"   请确保 hikvision_client.py 文件存在")
    sys.exit(1)

def test_camera_connection():
    """测试摄像头连接"""
    
    print("="*80)
    print("🎥 海康威视摄像头连接测试")
    print("="*80)
    print()
    
    # 摄像头配置
    camera_config = {
        'ip': '192.168.3.55',
        'port': 8000,
        'username': 'admin',
        'password': 'Dt114477!',
        'channel': 1,
        'stream_type': 1  # 0=主码流, 1=子码流
    }
    
    print("📝 摄像头配置:")
    print(f"   - IP地址: {camera_config['ip']}")
    print(f"   - 端口: {camera_config['port']}")
    print(f"   - 用户名: {camera_config['username']}")
    print(f"   - 通道: {camera_config['channel']}")
    print(f"   - 码流类型: {'子码流' if camera_config['stream_type'] == 1 else '主码流'}")
    print()
    
    # SDK库路径 - 修正路径
    lib_base_dir = project_root / "deliverable_pack" / "Linux" / "code" / "lib" / "linux"
    print(f"📚 SDK库路径: {lib_base_dir}")
    
    if not lib_base_dir.exists():
        print(f"❌ SDK库目录不存在")
        return False
    
    # 创建日志目录
    log_dir = Path(__file__).parent / "logs"
    log_dir.mkdir(exist_ok=True)
    
    print()
    print("-"*80)
    input("按回车键开始测试...")
    print()
    
    client = None
    
    try:
        # 1. 初始化客户端
        print("🔧 初始化海康威视客户端...")
        client = HikvisionStreamClient(
            ip=camera_config['ip'],
            port=camera_config['port'],
            username=camera_config['username'],
            password=camera_config['password'],
            lib_base_dir=str(lib_base_dir).encode(),
            log_file=str(log_dir / "hikvision_test.log"),
            max_queue_size=300,
            max_retry=3
        )
        print("✅ 客户端初始化成功\n")
        
        # 2. 启动视频流
        print("🚀 启动视频流...")
        client.start(
            channel=camera_config['channel'],
            stream_type=camera_config['stream_type']
        )
        print("✅ 视频流启动成功\n")
        
        # 3. 等待视频流稳定
        print("⏳ 等待视频流稳定（3秒）...")
        time.sleep(3)
        print()
        
        # 4. 测试获取视频帧
        print("="*80)
        print("📹 测试获取视频帧")
        print("="*80)
        print()
        print("尝试获取 10 帧视频...")
        print("（如果成功，会保存到 test_frames/ 目录）")
        print()
        
        # 创建保存目录
        save_dir = Path(__file__).parent / "test_frames"
        save_dir.mkdir(exist_ok=True)
        
        success_count = 0
        
        for i in range(10):
            print(f"获取第 {i+1} 帧...", end=" ")
            
            frame = client.get_frame(timeout=2.0)
            
            if frame is not None:
                # 保存帧
                filename = save_dir / f"frame_{i+1:03d}.jpg"
                cv2.imwrite(str(filename), frame)
                
                height, width = frame.shape[:2]
                print(f"✅ 成功 (分辨率: {width}x{height})")
                success_count += 1
            else:
                print("❌ 失败（未获取到帧）")
            
            time.sleep(0.5)
        
        print()
        print("="*80)
        print("📊 测试结果")
        print("="*80)
        print(f"成功获取: {success_count}/10 帧")
        
        if success_count > 0:
            print(f"✅ 帧已保存到: {save_dir}")
            print()
            print("💡 帧率信息:")
            fps = client.get_frame_rate()
            print(f"   SDK报告的帧率: {fps:.2f} FPS")
        
        print()
        
        if success_count >= 5:
            print("🎉 测试成功！摄像头连接正常，可以获取视频流！")
            return True
        elif success_count > 0:
            print("⚠️  测试部分成功，但获取帧的成功率较低")
            print("   可能的原因:")
            print("   - 网络不稳定")
            print("   - 摄像头负载过高")
            print("   - 超时设置过短")
            return True
        else:
            print("❌测试失败，无法获取视频帧")
            print("   可能的原因:")
            print("   - 摄像头配置错误")
            print("   - 网络连接问题")
            print("   - SDK版本不兼容")
            return False
            
    except Exception as e:
        print(f"\n❌ 测试失败: {e}")
        import traceback
        traceback.print_exc()
        
        print()
        print("💡 故障排查建议:")
        print("   1. 检查摄像头IP和端口是否正确")
        print("   2. 检查用户名和密码是否正确")
        print("   3. 检查网络连接（ping 摄像头IP）")
        print("   4. 检查摄像头是否在线")
        print("   5. 查看日志文件: logs/hikvision_test.log")
        
        return False
        
    finally:
        # 停止客户端
        if client:
            print()
            print("🔌 关闭摄像头连接...")
            client.stop()
            print("✅ 连接已关闭")


if __name__ == "__main__":
    success = test_camera_connection()
    
    print()
    print("="*80)
    
    if success:
        print("✅ 摄像头连接测试通过！")
        print()
        print("📝 下一步:")
        print("   1. 查看保存的测试帧: test_frames/")
        print("   2. 运行完整测试: python test_hikvision.py")
        print("   3. 确保API服务已启动: python run.py")
    else:
        print("❌ 摄像头连接测试失败")
        print()
        print("📝 建议:")
        print("   1. 检查摄像头配置")
        print("   2. 查看日志: logs/hikvision_test.log")
        print("   3. 尝试使用海康威视客户端软件测试")
    
    print("="*80)
