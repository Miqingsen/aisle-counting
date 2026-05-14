"""
Pydantic数据模型模块
定义API的请求和响应数据结构
"""

from .common import ErrorResponse, PingResponse, ResponseModel, SimpleMessageResponse
from .debug import DebugLogsResponse, DebugLogStatsResponse
from .progress import AllTasksProgressResponse, ProgressResponse, TaskProgress, TaskStatus, TaskType
from .video import (
    ActiveStreamsResponse,
    CapacityStatusResponse,
    CountingStats,
    VideoStreamRequest,
    VideoStreamResponse,
)

__all__ = [
    "ResponseModel",
    "ErrorResponse",
    "PingResponse",
    "SimpleMessageResponse",
    "DebugLogsResponse",
    "DebugLogStatsResponse",
    "VideoStreamRequest",
    "VideoStreamResponse",
    "CountingStats",
    "ActiveStreamsResponse",
    "CapacityStatusResponse",
    "TaskType",
    "TaskStatus",
    "TaskProgress",
    "ProgressResponse",
    "AllTasksProgressResponse",
]
