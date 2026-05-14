# -*- coding: utf-8 -*-
"""
任务进度相关数据模型
"""

from typing import Optional
from datetime import datetime
from pydantic import BaseModel, Field
from enum import Enum


class TaskType(str, Enum):
    """任务类型"""
    REALTIME = "realtime"
    HISTORY = "history"


class TaskStatus(str, Enum):
    """任务状态"""
    QUEUED = "queued"           # 排队中
    PENDING = "pending"          # 待处理
    PROCESSING = "processing"    # 处理中
    COMPLETED = "completed"      # 已完成
    FAILED = "failed"           # 失败


class TaskStage(str, Enum):
    """任务阶段"""
    VIDEO_CREATION = "video_creation"
    ALGORITHM_PROCESSING = "algorithm_processing"
    COMPLETED = "completed"


class TaskProgress(BaseModel):
    """任务进度模型"""
    
    task_id: str = Field(description="任务ID")
    task_type: TaskType = Field(description="任务类型: realtime|history")
    stage: TaskStage = Field(default=TaskStage.ALGORITHM_PROCESSING, description="当前阶段")
    stage_progress: Optional[float] = Field(default=None, ge=0, le=100, description="当前阶段进度(0-100)")
    overall_progress: Optional[float] = Field(default=None, ge=0, le=100, description="总进度(0-100)")
    status: TaskStatus = Field(description="任务状态")
    message: Optional[str] = Field(default="", description="状态说明")
    
    total_frames: Optional[int] = Field(default=None, description="总帧数")
    processed_frames: Optional[int] = Field(default=None, description="已处理帧数")
    queue_position: Optional[int] = Field(default=None, description="队列位置")
    estimated_wait_time: Optional[int] = Field(default=None, description="预估等待时间(秒)")
    start_time: Optional[datetime] = Field(default=None, description="开始时间")
    update_time: datetime = Field(default_factory=datetime.now, description="更新时间")
    
    class Config:
        json_encoders = {
            datetime: lambda v: v.isoformat()
        }
        json_schema_extra = {
            "example": {
                "task_id": "123",
                "task_type": "history",
                "stage": "algorithm_processing",
                "stage_progress": 50.0,
                "overall_progress": 75.0,
                "status": "processing",
                "message": "算法处理中: 5000/10000帧",
                "total_frames": 10000,
                "processed_frames": 5000,
                "start_time": "2026-03-26T10:00:00",
                "update_time": "2026-03-26T10:05:00"
            }
        }


class ProgressResponse(BaseModel):
    """进度查询响应"""
    
    code: int = Field(default=200, description="响应码")
    message: str = Field(default="success", description="响应消息")
    data: Optional[TaskProgress] = Field(default=None, description="进度数据")
    
    class Config:
        json_schema_extra = {
            "example": {
                "code": 200,
                "message": "success",
                "data": {
                    "task_id": "123",
                    "task_type": "history",
                    "stage": "algorithm_processing",
                    "stage_progress": 50.0,
                    "overall_progress": 75.0,
                    "status": "processing",
                    "message": "算法处理中: 5000/10000帧"
                }
            }
        }


class AllTasksProgressData(BaseModel):
    """所有任务进度数据"""

    total: int = Field(description="任务总数")
    tasks: list[dict] = Field(default_factory=list, description="任务进度列表")


class AllTasksProgressResponse(BaseModel):
    """所有任务进度查询响应"""

    code: int = Field(default=200, description="响应码")
    message: str = Field(default="success", description="响应消息")
    data: Optional[AllTasksProgressData] = Field(default=None, description="所有任务进度数据")
