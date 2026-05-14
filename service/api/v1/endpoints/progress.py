# -*- coding: utf-8 -*-
"""
任务进度查询API
"""

from fastapi import APIRouter, HTTPException
from service.schemas.progress import (
    AllTasksProgressData,
    AllTasksProgressResponse,
    ProgressResponse,
)
from service.utils.progress_manager import get_progress_manager
from service.core.logger import get_logger

logger = get_logger("progress_api")
router = APIRouter()

progress_mgr = get_progress_manager()


@router.get(
    "/tasks/{task_id}/progress",
    response_model=ProgressResponse,
    summary="查询任务进度",
    description="查询指定任务的处理进度"
)
async def get_task_progress(task_id: str) -> ProgressResponse:
    """
    查询任务进度
    
    Args:
        task_id: 任务ID
    
    Returns:
        任务进度信息
    """
    try:
        progress = progress_mgr.get_progress(task_id)
        
        if progress is None:
            return ProgressResponse(
                code=404,
                message=f"任务不存在: {task_id}",
                data=None
            )
        
        return ProgressResponse(
            code=200,
            message="success",
            data=progress
        )
    
    except Exception as e:
        logger.error(f"查询任务进度失败: task_id={task_id}, error={e}", exc_info=True)
        return ProgressResponse(
            code=500,
            message=f"查询失败: {str(e)}",
            data=None
        )


@router.get(
    "/tasks/progress/all",
    response_model=AllTasksProgressResponse,
    summary="查询所有任务进度",
    description="查询所有任务的进度(用于调试)"
)
async def get_all_tasks_progress() -> AllTasksProgressResponse:
    """
    查询所有任务进度
    
    Returns:
        所有任务进度列表
    """
    try:
        all_tasks = progress_mgr.get_all_tasks()
        
        tasks_list = []
        for task in all_tasks.values():
            task_dict = task.model_dump(mode='json')
            
            if task.task_type.value == "realtime":
                task_dict["overall_progress"] = None
                task_dict["stage_progress"] = None
            
            tasks_list.append(task_dict)
        
        return AllTasksProgressResponse(
            code=200,
            message="success",
            data=AllTasksProgressData(total=len(all_tasks), tasks=tasks_list),
        )
    
    except Exception as e:
        logger.error(f"查询所有任务进度失败: error={e}", exc_info=True)
        return AllTasksProgressResponse(
            code=500,
            message=f"查询失败: {str(e)}",
            data=None,
        )
