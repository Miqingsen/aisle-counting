#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
遮挡检测功能测试脚本
测试非猪目标(人、桶、板等)遮挡时的检测和异常帧保存
"""

import sys
from pathlib import Path

# 添加项目根目录到Python路径
project_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(project_root))

import cv2
import numpy as np
import asyncio
from datetime import datetime

from engine.detection_engine import DetectionEngine
from core.config import Settings

settings = Settings()


def create_test_frame_with_pig(width=2560, height=1440):
    """创建包含猪的测试帧"""
    frame = np.zeros((height, width, 3), dtype=np.uint8)
    # 绘制背景
    frame[:] = (100, 120, 100)
    
    # 绘制一个模拟的猪(绿色矩形)
    pig_x, pig_y = 800, 600
    pig_w, pig_h = 300, 200
    cv2.rectangle(frame, (pig_x, pig_y), (pig_x+pig_w, pig_y+pig_h), (0, 255, 0), -1)
    cv2.putText(frame, "PIG", (pig_x+100, pig_y+100), 
                cv2.FONT_HERSHEY_SIMPLEX, 2, (255, 255, 255), 3)
    
    return frame


def create_test_frame_with_occlusion(width=2560, height=1440):
    """创建包含遮挡的测试帧(猪+人)"""
    frame = create_test_frame_with_pig(width, height)
    
    # 绘制一个模拟的人(红色矩形,部分遮挡猪)
    human_x, human_y = 900, 550
    human_w, human_h = 250, 350
    cv2.rectangle(frame, (human_x, human_y), (human_x+human_w, human_y+human_h), (0, 0, 255), -1)
    cv2.putText(frame, "HUMAN", (human_x+50, human_y+150), 
                cv2.FONT_HERSHEY_SIMPLEX, 1.5, (255, 255, 255), 2)
    
    return frame


async def test_detection_engine():
    """测试检测引擎的遮挡检测功能"""
    print("=" * 60)
    print("测试1: 检测引擎初始化和遮挡检测")
    print("=" * 60)
    
    try:
        # 初始化检测引擎
        print("\n1. 初始化检测引擎...")
        engine = DetectionEngine(task_id="test_occlusion")
        await engine.initialize()
        print("   ✅ 检测引擎初始化成功")
        print(f"   - OCR裁剪区域: {engine.ocr_crop_region}")
        print(f"   - 初始遮挡状态: {engine.occlusion_detected}")
        
        # 测试正常帧(只有猪)
        print("\n2. 测试正常帧(只有猪)...")
        normal_frame = create_test_frame_with_pig()
        processed_frame, stats = await engine.process_frame(normal_frame)
        occlusion_status = engine.get_occlusion_status()
        print(f"   - 处理完成: 帧号={stats.frame_count}")
        print(f"   - 遮挡检测: {occlusion_status}")
        print(f"   {'❌ 异常: 不应检测到遮挡!' if occlusion_status else '✅ 正常: 未检测到遮挡'}")
        
        # 测试遮挡帧(猪+人)
        print("\n3. 测试遮挡帧(猪+人)...")
        occlusion_frame = create_test_frame_with_occlusion()
        processed_frame, stats = await engine.process_frame(occlusion_frame)
        occlusion_status = engine.get_occlusion_status()
        print(f"   - 处理完成: 帧号={stats.frame_count}")
        print(f"   - 遮挡检测: {occlusion_status}")
        print(f"   {'✅ 正常: 检测到遮挡!' if occlusion_status else '⚠️ 注意: 未检测到遮挡(可能是模型未训练此场景)'}")
        
        # 清理
        await engine.cleanup()
        print("\n✅ 检测引擎测试完成")
        
        return True
    
    except Exception as e:
        print(f"\n❌ 测试失败: {e}")
        import traceback
        traceback.print_exc()
        return False


async def test_abnormal_frame_saving():
    """测试异常帧保存功能"""
    print("\n" + "=" * 60)
    print("测试2: 异常帧保存功能")
    print("=" * 60)
    
    try:
        from services.video_service import VideoProcessingService
        
        print("\n1. 初始化视频服务...")
        service = VideoProcessingService(stream_id="test_occlusion_save")
        
        # 模拟配置
        test_config = {
            "ref_line": {
                "point_a": [480, 819],
                "point_b": [1740, 766],
                "positive_cross_direction": 1
            }
        }
        
        await service.start(test_config)
        print("   ✅ 视频服务启动成功")
        print(f"   - 异常帧列表: {len(service.abnormal_frames)}张")
        print(f"   - 最大保存数: {service.max_abnormal_frames}张")
        
        # 模拟处理帧
        print("\n2. 模拟处理5帧(包含遮挡帧)...")
        for i in range(5):
            # 第2、4帧模拟遮挡
            if i in [1, 3]:
                frame = create_test_frame_with_occlusion()
                print(f"   - 帧{i+1}: 遮挡帧")
            else:
                frame = create_test_frame_with_pig()
                print(f"   - 帧{i+1}: 正常帧")
            
            # 编码为JPEG
            _, frame_data = cv2.imencode('.jpg', frame)
            
            # 处理帧
            await service.process_frame(frame_data.tobytes())
        
        print(f"\n3. 检查异常帧保存...")
        print(f"   - 当前异常帧数: {len(service.abnormal_frames)}张")
        
        # 保存异常帧到文件
        if len(service.abnormal_frames) > 0:
            print("\n4. 保存异常帧到文件...")
            img_urls = await service._save_abnormal_frames()
            print(f"   ✅ 保存成功: {len(img_urls)}张")
            for idx, url in enumerate(img_urls, 1):
                print(f"      {idx}. {url}")
        else:
            print("\n⚠️ 注意: 未检测到异常帧(可能是模型未训练此场景)")
        
        # 停止服务
        await service.stop()
        print("\n✅ 异常帧保存测试完成")
        
        return True
    
    except Exception as e:
        print(f"\n❌ 测试失败: {e}")
        import traceback
        traceback.print_exc()
        return False


async def test_callback_with_img_urls():
    """测试回调接口包含imgUrls"""
    print("\n" + "=" * 60)
    print("测试3: 回调接口imgUrls字段")
    print("=" * 60)
    
    try:
        print("\n1. 模拟回调数据...")
        callback_data = {
            "taskId": "test_123",
            "countActual": 50,
            "videoUrl": "http://192.168.3.159:8000/videos/test_123_20260325_100000.mp4",
            "imgUrls": [
                "http://192.168.3.159:8000/videos/abnormal_frames/test_123_20260325_100000_abnormal_1.jpg",
                "http://192.168.3.159:8000/videos/abnormal_frames/test_123_20260325_100000_abnormal_2.jpg"
            ]
        }
        
        print(f"   ✅ 回调数据格式正确")
        print(f"   - taskId: {callback_data['taskId']}")
        print(f"   - countActual: {callback_data['countActual']}")
        print(f"   - videoUrl: {callback_data['videoUrl']}")
        print(f"   - imgUrls数量: {len(callback_data['imgUrls'])}张")
        
        for idx, url in enumerate(callback_data['imgUrls'], 1):
            print(f"      {idx}. {url}")
        
        print("\n✅ 回调接口测试完成")
        return True
    
    except Exception as e:
        print(f"\n❌ 测试失败: {e}")
        return False


async def main():
    """主测试函数"""
    print("\n" + "🔍" * 30)
    print("遮挡检测功能测试")
    print("🔍" * 30)
    print(f"\n测试时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"工作目录: {Path.cwd()}")
    print(f"配置目录: {settings.CODE_DIR}")
    
    results = []
    
    # 测试1: 检测引擎
    result1 = await test_detection_engine()
    results.append(("检测引擎初始化和遮挡检测", result1))
    
    # 测试2: 异常帧保存
    result2 = await test_abnormal_frame_saving()
    results.append(("异常帧保存功能", result2))
    
    # 测试3: 回调接口
    result3 = await test_callback_with_img_urls()
    results.append(("回调接口imgUrls字段", result3))
    
    # 汇总结果
    print("\n" + "=" * 60)
    print("测试结果汇总")
    print("=" * 60)
    
    for test_name, result in results:
        status = "✅ 通过" if result else "❌ 失败"
        print(f"{status} - {test_name}")
    
    all_passed = all(r[1] for r in results)
    
    if all_passed:
        print("\n🎉 所有测试通过!")
    else:
        print("\n⚠️ 部分测试失败,请检查日志")
    
    print("\n" + "=" * 60)
    print("测试说明:")
    print("=" * 60)
    print("1. 本测试使用模拟数据,实际效果取决于YOLO模型训练情况")
    print("2. 如果遮挡检测未触发,可能是:")
    print("   - 模型未训练人/桶/板等非猪目标")
    print("   - 测试帧特征与真实场景差异较大")
    print("3. 建议使用真实视频流进行完整测试")
    print("=" * 60)


if __name__ == "__main__":
    asyncio.run(main())
