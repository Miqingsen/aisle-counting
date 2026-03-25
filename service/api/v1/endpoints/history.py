# -*- coding: utf-8 -*-
"""
历史视频点数处理端点
提供历史视频文件的点数分析服务
"""

import asyncio
from typing import Optional, Dict, Any
from fastapi import APIRouter, BackgroundTasks, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, HttpUrl

from service.core.logger import get_logger
from service.services.history_video_service import HistoryVideoService

logger = get_logger("history_endpoint")

router = APIRouter()

# 历史视频并发限制(避免多任务同时下载4GB文件导致内存爆炸)
MAX_HISTORY_CONCURRENT = 2
history_semaphore = asyncio.Semaphore(MAX_HISTORY_CONCURRENT)


class HistoryVideoRequest(BaseModel):
    """历史视频处理请求模型"""
    
    task_id: str = Field(description="任务ID")
    video_url: HttpUrl = Field(description="视频文件URL")
    config: Optional[Dict[str, Any]] = Field(
        default=None,
        description="检测配置（可选）"
    )
    
    class Config:
        json_schema_extra = {
            "example": {
                "task_id": "123",
                "video_url": "http://192.168.2.199/videos/sample.mp4",
                "config": {
                    "ref_line": {
                        "point_a": [618, 766],
                        "point_b": [1720, 720]
                    },
                    "positive_cross_direction": 1
                }
            }
        }


class HistoryVideoResponse(BaseModel):
    """历史视频处理响应模型"""
    
    success: bool = Field(description="是否成功")
    message: str = Field(description="响应消息")
    task_id: str = Field(description="任务ID")
    
    class Config:
        json_schema_extra = {
            "example": {
                "success": True,
                "message": "任务已提交，正在处理中",
                "task_id": "123"
            }
        }


@router.post(
    "/process",
    response_model=HistoryVideoResponse,
    summary="处理历史视频",
    description="提交历史视频文件进行点数分析，处理完成后会自动回调",
    tags=["History Video"]
)
async def process_history_video(
    request: HistoryVideoRequest,
    background_tasks: BackgroundTasks
):
    """
    处理历史视频文件
    
    接收视频URL和配置参数，下载视频文件进行点数分析，
    处理完成后自动调用回调接口通知结果
    
    Args:
        request: 历史视频处理请求
        background_tasks: FastAPI后台任务
    
    Returns:
        处理响应
    """
    try:
        # 检查并发限制
        if history_semaphore.locked():
            logger.warning(f"历史视频处理已达并发上限,拒绝新任务: task_id={request.task_id}")
            return HistoryVideoResponse(
                success=False,
                message=f"服务繁忙,当前有{MAX_HISTORY_CONCURRENT}个任务处理中,请稍后重试",
                task_id=request.task_id
            )
        
        logger.info(f"收到历史视频处理请求: task_id={request.task_id}, video_url={request.video_url}")
        
        # 创建历史视频处理服务
        service = HistoryVideoService(
            task_id=request.task_id,
            video_url=str(request.video_url),
            config=request.config
        )
        
        # 包装处理函数,使用信号量控制并发
        async def process_with_semaphore():
            async with history_semaphore:
                await service.process()
        
        # 添加到后台任务
        background_tasks.add_task(process_with_semaphore)
        
        logger.info(f"历史视频处理任务已提交: task_id={request.task_id}")
        
        return HistoryVideoResponse(
            success=True,
            message="任务已提交，正在处理中",
            task_id=request.task_id
        )
    
    except Exception as e:
        logger.error(f"提交历史视频处理任务失败: {e}", exc_info=True)
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={
                "success": False,
                "message": f"提交任务失败: {str(e)}",
                "task_id": request.task_id
            }
        )


@router.get(
    "/status/{task_id}",
    summary="查询任务状态",
    description="查询历史视频处理任务的状态",
    tags=["History Video"]
)
async def get_task_status(task_id: str):
    """
    查询任务状态（预留接口）
    
    Args:
        task_id: 任务ID
    
    Returns:
        任务状态信息
    """
    # TODO: 实现任务状态查询功能
    return {
        "success": True,
        "task_id": task_id,
        "status": "processing",
        "message": "任务状态查询功能开发中"
    }
