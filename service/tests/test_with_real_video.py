#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
使用真实历史视频测试遮挡检测功能
需要提供一个包含人/桶/板等非猪目标的视频URL
"""

import sys
from pathlib import Path
project_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(project_root))

import asyncio
from datetime import datetime


async def test_with_real_video(video_url: str, task_id: str = "test_real_video"):
    """使用真实视频测试遮挡检测"""
    print("=" * 60)
    print("真实视频遮挡检测测试")
    print("=" * 60)
    print(f"\n测试时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"视频URL: {video_url}")
    print(f"任务ID: {task_id}")
    
    try:
        from services.history_video_service import HistoryVideoService
        
        print("\n" + "=" * 60)
        print("步骤1: 初始化历史视频服务")
        print("=" * 60)
        
        # 配置参考线(使用默认配置)
        test_config = {
            "ref_line": {
                "point_a": [480, 819],
                "point_b": [1740, 766],
                "positive_cross_direction": 1
            }
        }
        
        service = HistoryVideoService(
            task_id=task_id,
            video_url=video_url,
            config=test_config
        )
        
        print(f"✅ 服务初始化成功")
        print(f"   - 任务ID: {service.task_id}")
        print(f"   - 异常帧间隔: {service.abnormal_frame_interval}秒")
        print(f"   - 最大保存数: {service.max_abnormal_frames}张")
        
        print("\n" + "=" * 60)
        print("步骤2: 开始处理视频")
        print("=" * 60)
        print("⚠️ 注意: 这可能需要几分钟时间,请耐心等待...")
        print("提示: 观察日志中的 '⚠️ 检测到遮挡' 和 '保存异常帧' 消息")
        print("")
        
        # 处理视频
        await service.process()
        
        print("\n" + "=" * 60)
        print("步骤3: 测试结果")
        print("=" * 60)
        
        # 检查异常帧目录
        from pathlib import Path
        abnormal_dir = Path("service/output/videos/abnormal_frames")
        
        if abnormal_dir.exists():
            abnormal_files = list(abnormal_dir.glob(f"{task_id}_*.jpg"))
            print(f"\n✅ 异常帧保存成功: {len(abnormal_files)}张")
            
            if abnormal_files:
                print("\n异常帧列表:")
                for idx, file_path in enumerate(sorted(abnormal_files), 1):
                    file_size = file_path.stat().st_size / 1024
                    print(f"   {idx}. {file_path.name} ({file_size:.2f} KB)")
                
                print(f"\n访问URL示例:")
                print(f"   http://192.168.3.159:8000/videos/abnormal_frames/{abnormal_files[0].name}")
            else:
                print("\n⚠️ 未检测到遮挡")
                print("可能原因:")
                print("   1. 视频中确实没有人/桶/板等非猪目标")
                print("   2. YOLO模型未训练这些目标")
                print("   3. 遮挡时间太短(<2秒)")
        else:
            print("\n⚠️ 异常帧目录不存在,未检测到遮挡")
        
        # 检查输出视频
        output_video = Path(f"service/output/videos/{task_id}_*.mp4")
        from glob import glob
        output_videos = glob(str(output_video))
        
        if output_videos:
            print(f"\n✅ 输出视频生成成功:")
            for video in output_videos:
                video_path = Path(video)
                video_size = video_path.stat().st_size / 1024 / 1024
                print(f"   - {video_path.name} ({video_size:.2f} MB)")
        
        print("\n" + "=" * 60)
        print("测试完成!")
        print("=" * 60)
        print("\n📊 查看完整日志:")
        print("   grep '遮挡\\|abnormal' service/logs/*.log")
        print("\n🖼️ 查看异常帧:")
        print(f"   ls -lh service/output/videos/abnormal_frames/{task_id}_*.jpg")
        print("=" * 60)
        
        return True
    
    except Exception as e:
        print(f"\n❌ 测试失败: {e}")
        import traceback
        traceback.print_exc()
        return False


async def interactive_test():
    """交互式测试"""
    print("\n" + "🎬" * 30)
    print("真实视频遮挡检测测试工具")
    print("🎬" * 30)
    
    print("\n请提供测试视频信息:")
    print("-" * 60)
    
    # 提供默认视频URL示例
    default_url = "http://192.168.2.199/hkvideos/test_20260326_100000_20260326_110000.mp4"
    
    print(f"\n示例URL: {default_url}")
    print("\n选项:")
    print("1. 使用最近的历史视频(需要提供URL)")
    print("2. 使用测试视频URL")
    print("3. 退出")
    
    choice = input("\n请选择 (1-3): ").strip()
    
    if choice == "1":
        video_url = input("请输入视频URL: ").strip()
        if not video_url:
            print("❌ URL不能为空")
            return
        
        task_id = input("请输入任务ID (默认: test_real): ").strip() or "test_real"
        
        print(f"\n开始测试...")
        await test_with_real_video(video_url, task_id)
    
    elif choice == "2":
        print("\n使用示例URL进行测试...")
        await test_with_real_video(default_url, "test_example")
    
    elif choice == "3":
        print("退出测试")
        return
    
    else:
        print("❌ 无效选择")


async def quick_test():
    """快速测试(使用命令行参数)"""
    import sys
    
    if len(sys.argv) < 2:
        print("用法:")
        print("  python test_with_real_video.py <video_url> [task_id]")
        print("\n示例:")
        print("  python test_with_real_video.py http://192.168.2.199/hkvideos/test.mp4")
        print("  python test_with_real_video.py http://192.168.2.199/hkvideos/test.mp4 my_task")
        print("\n或直接运行进入交互模式:")
        print("  python test_with_real_video.py")
        print("")
        await interactive_test()
        return
    
    video_url = sys.argv[1]
    task_id = sys.argv[2] if len(sys.argv) > 2 else "test_real"
    
    await test_with_real_video(video_url, task_id)


if __name__ == "__main__":
    asyncio.run(quick_test())
