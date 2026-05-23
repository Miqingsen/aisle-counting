#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
本地视频遮挡检测测试
使用本地测试视频验证遮挡检测和异常帧保存功能
"""

import sys
from pathlib import Path
project_root = Path(__file__).resolve().parents[2]
code_dir = project_root / "deliverable_pack" / "Linux" / "code"
detection_modules_dir = code_dir / "detection_modules"
for path in (project_root, code_dir, detection_modules_dir):
    path_text = str(path)
    if path_text not in sys.path:
        sys.path.insert(0, path_text)

import cv2
import asyncio
import time
from datetime import datetime


async def test_local_video():
    """测试本地视频"""
    print("=" * 70)
    print("本地视频遮挡检测测试")
    print("=" * 70)
    
    # 视频路径
    video_path = "/mnt/sdc/deepseek_vllm/算法开发/过道点数/测试视频.mp4"
    task_id = "test_local_occlusion"
    
    print(f"\n测试时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"视频路径: {video_path}")
    print(f"任务ID: {task_id}")
    
    # 检查视频文件
    if not Path(video_path).exists():
        print(f"\n❌ 视频文件不存在: {video_path}")
        return False
    
    # 获取视频信息
    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        print(f"\n❌ 无法打开视频文件")
        return False
    
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    fps = cap.get(cv2.CAP_PROP_FPS)
    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    duration = total_frames / fps if fps > 0 else 0
    cap.release()
    
    print(f"\n视频信息:")
    print(f"  - 总帧数: {total_frames}")
    print(f"  - 帧率: {fps} fps")
    print(f"  - 分辨率: {width}x{height}")
    print(f"  - 时长: {duration:.2f}秒 ({duration/60:.2f}分钟)")
    print(f"  - 文件大小: {Path(video_path).stat().st_size/1024/1024:.2f} MB")
    
    try:
        from service.core.config import settings
        from service.services.history_video_service import HistoryVideoService
        
        print("\n" + "=" * 70)
        print("步骤1: 初始化历史视频服务")
        print("=" * 70)
        
        # 配置参考线
        test_config = {
            # 不传 ref_line 时正式服务会使用 1280 推理画面的默认横线。
            # 不限制 max_frames，默认测试完整视频。
        }
        
        service = HistoryVideoService(
            task_id=task_id,
            video_url=f"file://{video_path}",  # 使用file://协议
            config=test_config
        )
        
        print(f"✅ 服务初始化成功")
        print(f"   - 任务ID: {service.task_id}")
        print(f"   - HISTORY_NEED_VIDEO: {settings.HISTORY_NEED_VIDEO}")
        print(f"   - need_video: {service.need_video}")
        print(f"   - 异常帧间隔: {service.abnormal_frame_interval}秒")
        print(f"   - 最大保存数: {service.max_abnormal_frames}张")
        
        print("\n" + "=" * 70)
        print("步骤2: 处理本地视频")
        print("=" * 70)
        print("⚠️ 处理中,请耐心等待...")
        print("提示: 观察以下日志信息:")
        print("   - '⚠️ 检测到遮挡' - 检测到非猪目标")
        print("   - '保存异常帧' - 异常帧保存")
        print("   - '处理进度' - 处理进度")
        print("")
        
        start_time = time.time()
        
        # 走正式历史任务入口，避免绕过优化流水线初始化逻辑。
        await service.process()
        final_stats = service.final_stats
        output_video_url = service.output_video_url
        img_urls = service.abnormal_frame_urls
        pipeline_profile = service.last_pipeline_profile
        pipeline_elapsed = float(pipeline_profile.get("elapsed_s", 0.0) or 0.0)
        
        elapsed_time = time.time() - start_time
        
        print("\n" + "=" * 70)
        print("步骤3: 测试结果")
        print("=" * 70)
        
        print(f"\n⏱️ 总耗时: {elapsed_time:.2f}秒 ({elapsed_time/60:.2f}分钟)")
        if pipeline_elapsed > 0:
            print(
                f"⏱️ 流水线耗时(对齐replay elapsed_s): "
                f"{pipeline_elapsed:.2f}秒 ({pipeline_elapsed/60:.2f}分钟)"
            )
            print(
                f"⏱️ 并行分发: target_batch={pipeline_profile.get('parallel_dispatch_batch_size', '')}, "
                f"avg_batch={float(pipeline_profile.get('dispatch_batch_avg', 0.0) or 0.0):.2f}"
            )
            print(
                f"⏱️ 录制分辨率: "
                f"{pipeline_profile.get('record_output_width', '')}x{pipeline_profile.get('record_output_height', '')}"
            )
        
        if final_stats:
            print(f"\n📊 点数统计:")
            print(f"   - 正向通过: {final_stats.forward_count}")
            print(f"   - 反向通过: {final_stats.backward_count}")
            print(f"   - 净计数: {final_stats.net_count}")
            print(f"   - 处理帧数: {final_stats.frame_count}")
        
        print(f"\n🎬 输出视频:")
        if output_video_url:
            print(f"   ✅ {output_video_url}")
        else:
            print(f"   ❌ 视频生成失败")
        
        print(f"\n🖼️ 异常帧:")
        if img_urls:
            print(f"   ✅ 检测到遮挡,保存 {len(img_urls)} 张异常帧")
            for idx, url in enumerate(img_urls, 1):
                print(f"      {idx}. {url}")
        else:
            print(f"   ℹ️ 未检测到遮挡(或未保存异常帧)")
        
        # 检查异常帧文件
        abnormal_dir = Path("service/output/videos/abnormal_frames")
        if abnormal_dir.exists():
            abnormal_files = list(abnormal_dir.glob(f"{task_id}_*.jpg"))
            if abnormal_files:
                print(f"\n📁 异常帧文件:")
                for file_path in sorted(abnormal_files):
                    file_size = file_path.stat().st_size / 1024
                    print(f"   - {file_path.name} ({file_size:.2f} KB)")
        
        print("\n" + "=" * 70)
        print("测试完成!")
        print("=" * 70)
        
        if img_urls:
            print("\n✅ 遮挡检测功能正常工作!")
            print(f"   - 检测到 {len(img_urls)} 次遮挡事件")
            print(f"   - 异常帧已保存并可通过URL访问")
        else:
            print("\n⚠️ 未检测到遮挡")
            print("可能原因:")
            print("   1. 视频中没有人/桶/板等非猪目标")
            print("   2. YOLO模型未训练这些目标")
            print("   3. 遮挡时间太短(<2秒)")
            print("\n建议:")
            print("   - 检查视频内容是否包含人员或工具")
            print("   - 查看日志确认YOLO是否检测到非猪目标")
        
        print("=" * 70)
        
        return True
    
    except Exception as e:
        print(f"\n❌ 测试失败: {e}")
        import traceback
        traceback.print_exc()
        return False


if __name__ == "__main__":
    print("\n" + "🎬" * 35)
    print("本地测试视频遮挡检测")
    print("🎬" * 35)
    
    asyncio.run(test_local_video())
