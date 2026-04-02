# -*- coding: utf-8 -*-
"""
任务进度管理器
负责管理和查询任务进度
"""

from typing import Dict, Optional
from datetime import datetime
from service.schemas.progress import TaskProgress, TaskType, TaskStatus, TaskStage
from service.core.logger import get_logger

logger = get_logger("progress_manager")


class ProgressManager:
    """任务进度管理器(单例)"""
    
    _instance = None
    
    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
        return cls._instance
    
    def __init__(self):
        if self._initialized:
            return
        
        self.tasks: Dict[str, TaskProgress] = {}
        self._initialized = True
        logger.info("进度管理器初始化完成")
    
    def create_task(
        self,
        task_id: str,
        task_type: TaskType,
        total_frames: Optional[int] = None
    ) -> TaskProgress:
        """
        创建任务进度记录
        
        Args:
            task_id: 任务ID
            task_type: 任务类型
            total_frames: 总帧数(可选)
        """
        stage = TaskStage.VIDEO_CREATION if task_type == TaskType.HISTORY else TaskStage.ALGORITHM_PROCESSING
        
        progress = TaskProgress(
            task_id=task_id,
            task_type=task_type,
            stage=stage,
            stage_progress=0.0 if task_type == TaskType.HISTORY else None,
            overall_progress=0.0 if task_type == TaskType.HISTORY else None,
            status=TaskStatus.PENDING,
            message="任务已创建",
            total_frames=total_frames,
            processed_frames=0,
            start_time=datetime.now(),
            update_time=datetime.now()
        )
        
        if task_id in self.tasks:
            logger.info(f"任务进度已存在,跳过创建: task_id={task_id}")
            return self.tasks[task_id]
        
        self.tasks[task_id] = progress
        logger.info(f"创建任务进度: task_id={task_id}, type={task_type}")
        
        return progress
    
    def update_progress(
        self,
        task_id: str,
        processed_frames: Optional[int] = None,
        status: Optional[TaskStatus] = None,
        message: Optional[str] = None,
        stage: Optional[TaskStage] = None,
        stage_progress: Optional[float] = None,
        overall_progress: Optional[float] = None,
        queue_position: Optional[int] = None,
        estimated_wait_time: Optional[int] = None
    ) -> Optional[TaskProgress]:
        """
        更新任务进度
        
        Args:
            task_id: 任务ID
            processed_frames: 已处理帧数
            status: 任务状态(可选)
            message: 状态说明(可选)
            stage: 当前阶段(可选)
            stage_progress: 当前阶段进度(可选)
            overall_progress: 总进度(可选)
        """
        if task_id not in self.tasks:
            logger.warning(f"任务不存在: task_id={task_id}")
            return None
        
        task = self.tasks[task_id]
        task.update_time = datetime.now()
        
        if processed_frames is not None:
            task.processed_frames = processed_frames
        
        if status is not None:
            task.status = status
        
        if message is not None:
            task.message = message
        
        if stage is not None:
            task.stage = stage
        
        if stage_progress is not None:
            task.stage_progress = min(100.0, max(0.0, stage_progress))
        
        if overall_progress is not None:
            task.overall_progress = min(100.0, max(0.0, overall_progress))
        
        if queue_position is not None:
            task.queue_position = queue_position
        
        if estimated_wait_time is not None:
            task.estimated_wait_time = estimated_wait_time
        
        return task
    
    def get_progress(self, task_id: str) -> Optional[TaskProgress]:
        """
        获取任务进度
        
        Args:
            task_id: 任务ID
        
        Returns:
            任务进度,如果不存在返回None
        """
        return self.tasks.get(task_id)
    
    def complete_task(
        self,
        task_id: str,
        message: str = "任务完成"
    ) -> Optional[TaskProgress]:
        """
        标记任务完成
        
        Args:
            task_id: 任务ID
            message: 完成消息
        """
        if task_id not in self.tasks:
            return None
        
        task = self.tasks[task_id]
        
        return self.update_progress(
            task_id=task_id,
            status=TaskStatus.COMPLETED,
            stage=TaskStage.COMPLETED,
            stage_progress=100.0 if task.task_type == TaskType.HISTORY else None,
            overall_progress=100.0 if task.task_type == TaskType.HISTORY else None,
            message=message
        )
    
    def fail_task(
        self,
        task_id: str,
        message: str = "任务失败"
    ) -> Optional[TaskProgress]:
        """
        标记任务失败
        
        Args:
            task_id: 任务ID
            message: 失败原因
        """
        if task_id not in self.tasks:
            return None
        
        task = self.tasks[task_id]
        
        return self.update_progress(
            task_id=task_id,
            status=TaskStatus.FAILED,
            stage_progress=0.0 if task.task_type == TaskType.HISTORY else None,
            overall_progress=0.0 if task.task_type == TaskType.HISTORY else None,
            message=message
        )
    
    def remove_task(self, task_id: str):
        """
        移除任务记录
        
        Args:
            task_id: 任务ID
        """
        if task_id in self.tasks:
            del self.tasks[task_id]
            logger.info(f"移除任务进度: task_id={task_id}")
    
    def get_all_tasks(self) -> Dict[str, TaskProgress]:
        """获取所有任务进度"""
        return self.tasks.copy()
    
    def cleanup_old_tasks(self, hours: int = 24):
        """
        清理旧任务记录
        
        Args:
            hours: 保留最近N小时的任务
        """
        from datetime import timedelta
        
        now = datetime.now()
        cutoff_time = now - timedelta(hours=hours)
        
        tasks_to_remove = []
        for task_id, task in self.tasks.items():
            if task.status in [TaskStatus.COMPLETED, TaskStatus.FAILED]:
                if task.update_time < cutoff_time:
                    tasks_to_remove.append(task_id)
        
        for task_id in tasks_to_remove:
            self.remove_task(task_id)
        
        if tasks_to_remove:
            logger.info(f"清理了{len(tasks_to_remove)}个旧任务记录")


# 全局单例
_progress_manager = None


def get_progress_manager() -> ProgressManager:
    """获取进度管理器单例"""
    global _progress_manager
    if _progress_manager is None:
        _progress_manager = ProgressManager()
    return _progress_manager
