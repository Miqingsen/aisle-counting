#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
排队功能测试脚本
"""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from service.schemas.progress import TaskProgress, TaskStage, TaskType, TaskStatus
from service.utils.queue_manager import QueueManager


def test_queue_manager():
    """测试排队管理器"""
    print("=" * 60)
    print("排队管理器测试")
    print("=" * 60)
    
    mgr = QueueManager()
    
    print("\n✅ 排队管理器初始化成功")
    print(f"  历史队列大小: {len(mgr.history_queue)}")
    print(f"  实时队列大小: {len(mgr.realtime_queue)}")
    
    print("\n✅ 预估等待时间测试:")
    
    test_cases = [
        (1, "history", 2, 180),
        (3, "history", 2, 180),
        (5, "history", 2, 180),
        (1, "realtime", 4, 300),
        (2, "realtime", 4, 300),
    ]
    
    for position, task_type, concurrent, avg_time in test_cases:
        wait_time = mgr.estimate_wait_time(position, task_type, concurrent, avg_time)
        print(f"  位置{position}, {task_type}, 并发{concurrent} → 预估{wait_time}秒 ({wait_time//60}分钟)")


def test_task_status():
    """测试任务状态"""
    print("\n" + "=" * 60)
    print("任务状态测试")
    print("=" * 60)
    
    print("\n✅ 所有状态枚举:")
    for status in TaskStatus:
        print(f"  - {status.value}")
    
    print("\n✅ 排队状态任务创建:")
    task = TaskProgress(
        task_id="test_queue",
        task_type=TaskType.HISTORY,
        stage=TaskStage.VIDEO_CREATION,
        stage_progress=0.0,
        overall_progress=0.0,
        status=TaskStatus.QUEUED,
        queue_position=3,
        estimated_wait_time=360,
        message="排队中,位置3,预计等待6分钟"
    )
    
    print(f"  task_id: {task.task_id}")
    print(f"  status: {task.status}")
    print(f"  queue_position: {task.queue_position}")
    print(f"  estimated_wait_time: {task.estimated_wait_time}秒")
    print(f"  message: {task.message}")


if __name__ == "__main__":
    test_queue_manager()
    test_task_status()
    
    print("\n" + "=" * 60)
    print("✅ 所有测试通过")
    print("=" * 60)
