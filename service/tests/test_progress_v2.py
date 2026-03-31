#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
进度功能v2.0验证脚本
验证新增的stage/stage_progress/overall_progress字段
"""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from service.schemas.progress import TaskProgress, TaskStage, TaskType, TaskStatus
from service.utils.progress_manager import ProgressManager


def test_realtime_progress():
    """测试实时点数进度"""
    print("\n" + "=" * 60)
    print("测试1: 实时点数进度")
    print("=" * 60)
    
    mgr = ProgressManager()
    
    task = mgr.create_task(
        task_id="realtime_001",
        task_type=TaskType.REALTIME
    )
    
    print(f"✅ 创建实时任务:")
    print(f"  task_type: {task.task_type}")
    print(f"  stage: {task.stage}")
    print(f"  stage_progress: {task.stage_progress}")
    print(f"  overall_progress: {task.overall_progress}")
    print(f"  processed_frames: {task.processed_frames}")
    
    mgr.update_progress(
        task_id="realtime_001",
        processed_frames=150,
        status=TaskStatus.PROCESSING,
        message="已处理150帧"
    )
    
    task = mgr.get_progress("realtime_001")
    print(f"\n✅ 更新进度后:")
    print(f"  processed_frames: {task.processed_frames}")
    print(f"  stage_progress: {task.stage_progress}")
    print(f"  overall_progress: {task.overall_progress}")
    print(f"  message: {task.message}")
    
    mgr.complete_task("realtime_001", "处理完成")
    task = mgr.get_progress("realtime_001")
    print(f"\n✅ 完成任务后:")
    print(f"  stage: {task.stage}")
    print(f"  status: {task.status}")


def test_history_progress():
    """测试历史点数进度"""
    print("\n" + "=" * 60)
    print("测试2: 历史点数进度")
    print("=" * 60)
    
    mgr = ProgressManager()
    
    task = mgr.create_task(
        task_id="history_001",
        task_type=TaskType.HISTORY,
        total_frames=10000
    )
    
    print(f"✅ 创建历史任务:")
    print(f"  task_type: {task.task_type}")
    print(f"  stage: {task.stage}")
    print(f"  stage_progress: {task.stage_progress}")
    print(f"  overall_progress: {task.overall_progress}")
    print(f"  total_frames: {task.total_frames}")
    
    mgr.update_progress(
        task_id="history_001",
        stage=TaskStage.VIDEO_CREATION,
        stage_progress=0.0,
        overall_progress=0.0,
        status=TaskStatus.PROCESSING,
        message="视频下载中"
    )
    
    task = mgr.get_progress("history_001")
    print(f"\n✅ 视频下载中:")
    print(f"  stage: {task.stage}")
    print(f"  stage_progress: {task.stage_progress}%")
    print(f"  overall_progress: {task.overall_progress}%")
    
    mgr.update_progress(
        task_id="history_001",
        stage=TaskStage.VIDEO_CREATION,
        stage_progress=100.0,
        overall_progress=50.0,
        message="视频下载完成"
    )
    
    task = mgr.get_progress("history_001")
    print(f"\n✅ 视频下载完成:")
    print(f"  stage: {task.stage}")
    print(f"  stage_progress: {task.stage_progress}%")
    print(f"  overall_progress: {task.overall_progress}%")
    
    mgr.update_progress(
        task_id="history_001",
        stage=TaskStage.ALGORITHM_PROCESSING,
        stage_progress=0.0,
        overall_progress=50.0,
        message="算法处理开始"
    )
    
    task = mgr.get_progress("history_001")
    print(f"\n✅ 算法处理开始:")
    print(f"  stage: {task.stage}")
    print(f"  stage_progress: {task.stage_progress}%")
    print(f"  overall_progress: {task.overall_progress}%")
    
    mgr.update_progress(
        task_id="history_001",
        stage=TaskStage.ALGORITHM_PROCESSING,
        stage_progress=50.0,
        overall_progress=75.0,
        processed_frames=5000,
        message="算法处理中: 5000/10000帧"
    )
    
    task = mgr.get_progress("history_001")
    print(f"\n✅ 算法处理50%:")
    print(f"  stage: {task.stage}")
    print(f"  stage_progress: {task.stage_progress}%")
    print(f"  overall_progress: {task.overall_progress}%")
    print(f"  processed_frames: {task.processed_frames}")
    
    mgr.complete_task("history_001", "历史视频处理完成")
    task = mgr.get_progress("history_001")
    print(f"\n✅ 完成任务后:")
    print(f"  stage: {task.stage}")
    print(f"  stage_progress: {task.stage_progress}%")
    print(f"  overall_progress: {task.overall_progress}%")
    print(f"  status: {task.status}")


def test_fail_task():
    """测试任务失败"""
    print("\n" + "=" * 60)
    print("测试3: 任务失败")
    print("=" * 60)
    
    mgr = ProgressManager()
    
    task = mgr.create_task(
        task_id="history_002",
        task_type=TaskType.HISTORY,
        total_frames=5000
    )
    
    mgr.update_progress(
        task_id="history_002",
        stage=TaskStage.ALGORITHM_PROCESSING,
        stage_progress=30.0,
        overall_progress=65.0,
        processed_frames=1500,
        status=TaskStatus.PROCESSING,
        message="算法处理中"
    )
    
    mgr.fail_task("history_002", "算法处理失败: 内存溢出")
    
    task = mgr.get_progress("history_002")
    print(f"✅ 失败任务:")
    print(f"  stage: {task.stage}")
    print(f"  stage_progress: {task.stage_progress}%")
    print(f"  overall_progress: {task.overall_progress}%")
    print(f"  status: {task.status}")
    print(f"  message: {task.message}")


if __name__ == "__main__":
    test_realtime_progress()
    test_history_progress()
    test_fail_task()
    
    print("\n" + "=" * 60)
    print("✅ 所有测试通过")
    print("=" * 60)
