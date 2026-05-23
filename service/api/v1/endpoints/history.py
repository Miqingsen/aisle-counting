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
import httpx

from service.core.logger import get_logger
from service.core.config import settings
from service.schemas.progress import TaskStatus, TaskType
from service.services.history_video_service import HistoryVideoService
from service.utils.queue_manager import get_queue_manager
from service.utils.progress_manager import get_progress_manager
from service.utils import get_concurrency_manager

logger = get_logger("history_endpoint")

router = APIRouter()


async def _send_failure_callback(task_id: str, error_message: str):
    """排队超时/被拒绝时发送失败回调,status=8标识失败"""
    try:
        callback_url = (
            settings.CALLBACK_URL_ONLINE
            if settings.CALLBACK_ENV == "online"
            else settings.CALLBACK_URL_BETA
        )
        callback_data = {
            "taskId": task_id,
            "countActual": 0,
            "status": 8,
            "videoUrl": "",
            "imgUrls": [],
            "error": error_message,
        }
        logger.info(f"发送失败回调: URL={callback_url}, data={callback_data}")
        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.post(
                callback_url,
                json=callback_data,
                headers={"Content-Type": "application/json"},
            )
            if response.status_code == 200:
                result = response.json()
                logger.info(f"失败回调响应: code={result.get('code')}, msg={result.get('msg')}")
            else:
                logger.error(f"失败回调请求失败: status_code={response.status_code}")
    except Exception as e:
        logger.error(f"发送失败回调异常: {e}", exc_info=True)

# 历史视频并发限制由ConcurrencyManager统一管理


class HistoryVideoRequest(BaseModel):
    """历史视频处理请求模型"""
    
    task_id: str = Field(description="任务ID")
    video_url: HttpUrl = Field(description="视频文件URL")
    need_video: Optional[bool] = Field(default=None, description="是否生成结果视频; 不传则使用HISTORY_NEED_VIDEO")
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
                        "point_a": [640, 0],
                        "point_b": [640, 1280]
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


class HistoryTaskStatusResponse(BaseModel):
    """历史视频任务状态响应模型"""

    success: bool = Field(description="是否成功")
    task_id: str = Field(description="任务ID")
    status: str = Field(description="任务状态")
    message: str = Field(description="响应消息")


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
) -> HistoryVideoResponse | JSONResponse:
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
        logger.info(f"收到历史视频处理请求: task_id={request.task_id}, video_url={request.video_url}")
        need_video = settings.HISTORY_NEED_VIDEO if request.need_video is None else request.need_video
        
        queue_mgr = get_queue_manager()
        progress_mgr = get_progress_manager()
        
        # 检查队列容量
        queue_stats = queue_mgr.get_queue_stats()
        if queue_stats["history_queue_size"] >= settings.MAX_HISTORY_QUEUE_SIZE:
            logger.error(f"历史视频队列已满,拒绝新任务: task_id={request.task_id}")
            error_msg = f"队列已满({settings.MAX_HISTORY_QUEUE_SIZE}),请稍后重试"
            background_tasks.add_task(_send_failure_callback, request.task_id, error_msg)
            return HistoryVideoResponse(
                success=False,
                message=error_msg,
                task_id=request.task_id
            )
        
        # 创建历史视频处理服务
        service = HistoryVideoService(
            task_id=request.task_id,
            video_url=str(request.video_url),
            config=request.config,
            need_video=need_video,
        )
        
        # 包装处理函数:排队+并发控制
        async def process_with_queue():
            concurrency_mgr = get_concurrency_manager()
            
            progress_mgr.create_task(
                task_id=request.task_id,
                task_type=TaskType.HISTORY
            )
            
            # 检查全局并发限制(历史视频+实时流共享)
            can_accept, reason = await concurrency_mgr.can_accept_new_stream()
            
            if not can_accept:
                position = await queue_mgr.add_to_history_queue(request.task_id)
                wait_time = queue_mgr.estimate_wait_time(
                    position, 
                    "history", 
                    concurrency_mgr.max_concurrent_streams,
                    settings.HISTORY_AVG_PROCESS_TIME
                )
                
                progress_mgr.update_progress(
                    task_id=request.task_id,
                    status=TaskStatus.QUEUED,
                    queue_position=position,
                    estimated_wait_time=wait_time,
                    message=f"排队中,位置{position},预计等待{wait_time//60}分钟"
                )
                
                logger.info(f"任务进入排队: task_id={request.task_id}, position={position}, reason={reason}")
                
                got_slot = await queue_mgr.wait_for_history_slot(
                    request.task_id,
                    timeout=settings.HISTORY_QUEUE_TIMEOUT
                )
                
                if not got_slot:
                    error_msg = "排队超时,任务已取消"
                    progress_mgr.fail_task(request.task_id, error_msg)
                    logger.error(f"任务排队超时: task_id={request.task_id}")
                    await _send_failure_callback(request.task_id, error_msg)
                    return
            
            # 注册到全局并发管理器
            register_success = await concurrency_mgr.register_stream(f"history_{request.task_id}")
            if not register_success:
                error_msg = "服务繁忙,无法注册任务"
                progress_mgr.fail_task(request.task_id, error_msg)
                await _send_failure_callback(request.task_id, error_msg)
                return
            
            try:
                progress_mgr.update_progress(
                    task_id=request.task_id,
                    status=TaskStatus.PROCESSING,
                    queue_position=None,
                    estimated_wait_time=None,
                    message="开始处理"
                )
                
                await service.process()
            finally:
                await concurrency_mgr.unregister_stream(f"history_{request.task_id}")
                await queue_mgr.notify_next_history_task()
        
        background_tasks.add_task(process_with_queue)
        
        logger.info(f"历史视频处理任务已提交: task_id={request.task_id}")
        
        return HistoryVideoResponse(
            success=True,
            message="任务已提交",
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
    response_model=HistoryTaskStatusResponse,
    summary="查询任务状态",
    description="查询历史视频处理任务的状态",
    tags=["History Video"]
)
async def get_task_status(task_id: str) -> HistoryTaskStatusResponse:
    """
    查询任务状态（预留接口）
    
    Args:
        task_id: 任务ID
    
    Returns:
        任务状态信息
    """
    # TODO: 实现任务状态查询功能
    return HistoryTaskStatusResponse(
        success=True,
        task_id=task_id,
        status="processing",
        message="任务状态查询功能开发中",
    )
