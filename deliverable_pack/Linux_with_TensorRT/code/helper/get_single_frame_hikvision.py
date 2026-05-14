#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
海康威视摄像头单帧获取脚本
从海康威视摄像头获取第一个非None的帧并保存，然后调用click_points.py进行交互式点选
"""

import os
import sys
import time
import cv2
from pathlib import Path

# 添加项目路径以便导入HikVision模块
sys.path.append(os.path.join(os.path.dirname(__file__), '..'))
from sdk.HikVision import HikVision


def exception_cb(dwType, lUserID, lHandle, pUser):
    """
    异常回调函数
    
    Args:
        dwType: 异常类型
        lUserID: 用户ID
        lHandle: 操作句柄
        pUser: 用户参数
    """
    print(f"⚠️ 异常类型: {dwType}, 用户ID: {lUserID}, 句柄: {lHandle}")


def get_device_info():
    """
    获取设备连接信息
    
    Returns:
        tuple: (ip, port, username, password, channel, stream_type)
    """
    print("📹 海康威视摄像头单帧获取工具")
    print("=" * 50)
    
    # 可以在这里硬编码设备信息，也可以交互式输入
    # 为了演示，我先使用demo_get_frame_rate.py中的参数
    ip = input("请输入摄像头IP地址 (默认: 192.168.1.64): ").strip()
    if not ip:
        ip = "192.168.1.64"
    
    port_input = input("请输入端口号 (默认: 8000): ").strip()
    port = int(port_input) if port_input else 8000
    
    username = input("请输入用户名 (默认: admin): ").strip()
    if not username:
        username = "admin"
    
    password = input("请输入密码 (默认: Aa123456): ").strip()
    if not password:
        password = "Aa123456"
    
    channel_input = input("请输入通道号 (默认: 1): ").strip()
    channel = int(channel_input) if channel_input else 1
    
    stream_type_input = input("请输入码流类型 (0-主码流, 1-子码流，默认: 0): ").strip()
    stream_type = int(stream_type_input) if stream_type_input else 0
    
    return ip, port, username, password, channel, stream_type


def get_first_valid_frame(cam, max_attempts=100, wait_time=0.1):
    """
    获取第一个有效的视频帧
    
    Args:
        cam: HikVision实例
        max_attempts: 最大尝试次数
        wait_time: 每次尝试间隔时间（秒）
        
    Returns:
        tuple: (frame, attempt_count) 或 (None, attempt_count)
    """
    print("🔍 正在等待第一个有效帧...")
    
    for attempt in range(max_attempts):
        frame = cam.get_frame()
        
        if frame is not None:
            print(f"✅ 在第 {attempt + 1} 次尝试时获取到有效帧")
            return frame, attempt + 1
        
        time.sleep(wait_time)
        
        # 每10次尝试显示一次进度
        if (attempt + 1) % 10 == 0:
            print(f"⏳ 已尝试 {attempt + 1} 次，继续等待...")
    
    print("❌ 未能获取到有效帧，请检查设备连接和配置")
    return None, max_attempts


def save_frame_and_click_points(frame, base_output_path):
    """
    保存帧并调用click_points.py进行交互
    
    Args:
        frame: OpenCV格式的图像帧
        base_output_path: 输出文件的基础路径
        
    Returns:
        str: 保存的图像文件路径
    """
    # 生成输出文件路径
    image_path = f"{base_output_path}_frame.jpg"
    print(f"💾 正在保存图像到: {image_path}")

    # 定义JSON文件路径
    image_path_obj = Path(image_path)
    # JSON文件命名规则：{图像文件名}_points.json
    json_file_name = f"{image_path_obj.stem}_points.json"
    json_source_path = image_path_obj.parent / json_file_name  # JSON文件与图像在同一目录
    script_dir = Path(__file__).parent  # 脚本所在目录
    json_target_path = script_dir / "points_json" / json_file_name  # 目标路径：./points_json/
    
    # 保存图像
    success = cv2.imwrite(image_path, frame)
    if not success:
        raise RuntimeError(f"保存图像失败: {image_path}")
    
    print(f"✅ 图像已保存到: {image_path}")
    
    # 调用click_points.py
    print("🖱️ 即将启动点选工具...")
    print("=" * 50)
    
    try:
        # 导入click_points模块并调用main函数
        sys.path.append(os.path.join(os.path.dirname(__file__), '.'))
        import click_points
        click_points.main(image_path)
        
        # 如果JSON文件生成，将其移动到points_json目录
        if json_source_path.exists():
            # 确保目标目录存在
            json_target_path.parent.mkdir(parents=True, exist_ok=True)
            # 移动JSON文件
            json_source_path.rename(json_target_path)
            print(f"📄 JSON文件已移动到: {json_target_path}")
    except ImportError as e:
        print(f"❌ 无法导入click_points模块: {e}")
        print("请确保click_points.py文件位于正确的路径")
        return image_path
    
    return image_path


def main():
    """
    主函数
    """
    try:
        # 获取设备信息
        ip, port, username, password, channel, stream_type = get_device_info()
        
        print(f"\n📡 设备信息:")
        print(f"   IP: {ip}:{port}")
        print(f"   用户: {username}")
        print(f"   通道: {channel}, 码流类型: {stream_type}")
        print("=" * 50)
        
        # 创建输出目录（相对于脚本所在目录）
        script_dir = Path(__file__).parent
        output_dir = script_dir / "frame_output"
        output_dir.mkdir(exist_ok=True)
        
        # 生成输出文件基础路径
        timestamp = int(time.time())
        base_output_path = output_dir / f"hikvision_frame_{timestamp}"
        
        # 创建HikVision实例
        cam = HikVision()
        
        try:
            # 设置异常回调
            cam.set_exception_callback(exception_cb)
            
            # 登录设备
            print("🔐 正在登录设备...")
            if not cam.login(ip, port, username, password):
                print("❌ 登录失败，请检查设备信息")
                return
            
            print("✅ 登录成功")
            
            # 开始预览
            print("📺 正在启动预览...")
            if not cam.start_preview(channel, stream_type):
                print("❌ 预览失败，请检查设备配置")
                return
            
            print("✅ 预览启动成功")
            
            # 等待一小段时间让流稳定
            print("⏳ 等待视频流稳定...")
            time.sleep(1.0)
            
            # 获取第一个有效帧
            frame, attempt_count = get_first_valid_frame(cam)
            
            if frame is None:
                print("❌ 未能获取视频帧，程序退出")
                return
            
            print(f"🎯 成功获取帧信息:")
            print(f"   尺寸: {frame.shape[1]}x{frame.shape[0]}")
            print(f"   尝试次数: {attempt_count}")
            
            # 保存帧并调用click_points
            saved_path = save_frame_and_click_points(frame, str(base_output_path))
            
            print("\n🎉 任务完成!")
            print(f"📁 图像文件: {saved_path}")
            # 计算移动后的JSON文件路径：{图像文件名}_points.json
            json_file_name = f"{Path(saved_path).stem}_points.json"
            json_file_path = Path(__file__).parent / "points_json" / json_file_name
            print(f"📄 点位文件: {json_file_path}")
            
        except Exception as e:
            print(f"❌ 运行时发生错误: {e}")
        finally:
            # 清理资源
            print("\n🧹 正在清理资源...")
            cam.cleanup()
            print("✅ 资源清理完成")
            
    except KeyboardInterrupt:
        print("\n\n⚠️ 用户中断操作")
    except Exception as e:
        print(f"\n❌ 程序发生异常: {e}")
    finally:
        print("👋 程序已退出")


if __name__ == "__main__":
    main()