"""
Pydantic数据模型模块
定义API的请求和响应数据结构
"""

from .common import ResponseModel, ErrorResponse
from .video import VideoStreamRequest, VideoStreamResponse, CountingStats
from .progress import TaskType, TaskStatus, TaskProgress, ProgressResponse

__all__ = [
    "ResponseModel",
    "ErrorResponse",
    "VideoStreamRequest",
    "VideoStreamResponse",
    "CountingStats",
    "TaskType",
    "TaskStatus",
    "TaskProgress",
    "ProgressResponse",
]
