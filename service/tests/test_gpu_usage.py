#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
GPU使用测试脚本
快速验证YOLO检测是否使用GPU
"""

import sys
from pathlib import Path

# 添加项目路径
project_root = Path(__file__).resolve().parent.parent.parent
code_dir = project_root / "deliverable_pack" / "Linux" / "code"
sys.path.insert(0, str(code_dir))

import time
import numpy as np
import cv2
import onnxruntime as ort

print("="*70)
print("   GPU使用测试")
print("="*70)

# 1. 检查ONNX Runtime可用的providers
print("\n[1] 检查ONNX Runtime Providers")
available_providers = ort.get_available_providers()
print(f"可用Providers: {available_providers}")

if 'CUDAExecutionProvider' in available_providers:
    print("✅ CUDAExecutionProvider 可用")
else:
    print("❌ CUDAExecutionProvider 不可用")

if 'TensorrtExecutionProvider' in available_providers:
    print("✅ TensorrtExecutionProvider 可用")

# 2. 测试加载YOLO模型
print("\n[2] 加载YOLO检测器")
try:
    from detection_modules.yolo_onnx_detector import YOLOONNXDetector
    
    model_path_640 = code_dir.parent / "weights" / "best_640.onnx"
    model_path_1280 = code_dir.parent / "weights" / "best_1280.onnx"
    class_path = code_dir / "classes.txt"
    
    print(f"模型路径640: {model_path_640}")
    print(f"模型路径1280: {model_path_1280}")
    print(f"存在640模型: {model_path_640.exists()}")
    print(f"存在1280模型: {model_path_1280.exists()}")
    
    if not model_path_640.exists() or not model_path_1280.exists():
        print("\n❌ 模型文件不存在,无法测试")
        sys.exit(1)
    
    print("\n正在初始化YOLO检测器...")
    detector = YOLOONNXDetector(
        model_path_640=str(model_path_640),
        model_path_1280=str(model_path_1280),
        conf_thr=0.6,
        class_path=str(class_path)
    )
    print("✅ YOLO检测器初始化成功")
    
except Exception as e:
    print(f"\n❌ 初始化失败: {e}")
    import traceback
    traceback.print_exc()
    sys.exit(1)

# 3. 创建测试图像
print("\n[3] 创建测试图像")
test_image = np.random.randint(0, 255, (1080, 1920, 3), dtype=np.uint8)
print(f"测试图像尺寸: {test_image.shape}")

# 4. 性能测试
print("\n[4] 性能测试")
print("预热运行(3次)...")
for i in range(3):
    _ = detector.detect(test_image)
    print(f"  预热 {i+1}/3")

print("\n正式测试(10次)...")
times = []
for i in range(10):
    start = time.time()
    results = detector.detect(test_image)
    elapsed = time.time() - start
    times.append(elapsed)
    print(f"  测试 {i+1}/10: {elapsed*1000:.2f}ms")

avg_time = sum(times) / len(times)
fps = 1.0 / avg_time

print(f"\n性能结果:")
print(f"  平均推理时间: {avg_time*1000:.2f}ms")
print(f"  理论FPS: {fps:.1f}")

# 5. 性能判断
print("\n[5] 性能判断")
if avg_time < 0.05:  # 小于50ms
    print("✅ 性能优秀! 很可能在使用GPU (RTX 2080 Ti)")
    print(f"   {avg_time*1000:.1f}ms 对于1920x1080的图像是GPU级别的性能")
elif avg_time < 0.15:  # 50-150ms
    print("⚠️  性能中等,可能在使用GPU但有瓶颈")
    print(f"   {avg_time*1000:.1f}ms 可能GPU未充分利用")
else:  # 大于150ms
    print("❌ 性能很差! 很可能在使用CPU")
    print(f"   {avg_time*1000:.1f}ms 对于1920x1080的图像明显是CPU性能")
    print("\n   🔧 优化建议:")
    print("   1. 检查CUDA是否正确安装")
    print("   2. 检查onnxruntime-gpu版本是否匹配CUDA版本")
    print("   3. 尝试重装: pip uninstall onnxruntime onnxruntime-gpu && pip install onnxruntime-gpu")

# 6. 估算历史视频处理时间
print("\n[6] 历史视频处理时间估算")
total_frames = 112493  # 从日志中看到的帧数
frame_skip = 2  # 跳帧间隔
actual_frames = total_frames // frame_skip

processing_time = actual_frames * avg_time
video_write_time = (actual_frames / 300) * 15  # 每300帧写入一次,约15秒
total_time = processing_time + video_write_time

print(f"总帧数: {total_frames}")
print(f"跳帧间隔: {frame_skip} (实际处理: {actual_frames}帧)")
print(f"检测时间: {processing_time/60:.1f}分钟")
print(f"视频写入时间: {video_write_time/60:.1f}分钟")
print(f"预计总时间: {total_time/60:.1f}分钟")

if avg_time < 0.05:
    print(f"\n✅ 使用GPU情况下,处理该视频预计需要 {total_time/60:.1f} 分钟")
else:
    print(f"\n⚠️  使用CPU情况下,处理该视频预计需要 {total_time/60:.1f} 分钟")
    gpu_time = (actual_frames * 0.03 + video_write_time) / 60
    print(f"    如果使用GPU,预计只需要 {gpu_time:.1f} 分钟 (提升 {total_time/60/gpu_time:.1f}x)")

print("\n" + "="*70)
print("测试完成!")
print("="*70)
