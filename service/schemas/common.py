# -*- coding: utf-8 -*-
"""
通用数据模型
定义通用的请求和响应模型
"""

from typing import Any, Dict, Optional, Generic, TypeVar
from datetime import datetime
from pydantic import BaseModel, Field

T = TypeVar('T')


class ResponseModel(BaseModel, Generic[T]):
    """标准响应模型"""
    
    success: bool = Field(description="请求是否成功")
    message: str = Field(description="响应消息")
    data: Optional[T] = Field(default=None, description="响应数据")
    timestamp: datetime = Field(default_factory=datetime.now, description="响应时间戳")
    
    class Config:
        json_encoders = {
            datetime: lambda v: v.isoformat()
        }
        json_schema_extra = {
            "example": {
                "success": True,
                "message": "操作成功",
                "data": {"key": "value"},
                "timestamp": "2026-01-31T12:00:00"
            }
        }


class ErrorResponse(BaseModel):
    """错误响应模型"""
    
    success: bool = Field(default=False, description="请求是否成功")
    message: str = Field(description="错误消息")
    code: str = Field(description="错误代码")
    details: Optional[Dict[str, Any]] = Field(default=None, description="错误详情")
    timestamp: datetime = Field(default_factory=datetime.now, description="响应时间戳")
    
    class Config:
        json_encoders = {
            datetime: lambda v: v.isoformat()
        }
        json_schema_extra = {
            "example": {
                "success": False,
                "message": "视频流处理失败",
                "code": "VIDEO_STREAM_ERROR",
                "details": {"error": "连接超时"},
                "timestamp": "2026-01-31T12:00:00"
            }
        }


class HealthResponse(BaseModel):
    """健康检查响应模型"""
    
    status: str = Field(description="服务状态")
    version: str = Field(description="服务版本")
    timestamp: datetime = Field(default_factory=datetime.now, description="检查时间")
    details: Optional[Dict[str, Any]] = Field(default=None, description="详细信息")
    
    class Config:
        json_encoders = {
            datetime: lambda v: v.isoformat()
        }
        json_schema_extra = {
            "example": {
                "status": "healthy",
                "version": "1.0.0",
                "timestamp": "2026-01-31T12:00:00",
                "details": {
                    "uptime": 3600,
                    "active_connections": 5
                }
            }
        }


class PingResponse(BaseModel):
    """Ping接口响应模型"""

    message: str = Field(default="pong", description="响应消息")


class SimpleMessageResponse(BaseModel):
    """简单消息响应模型"""

    success: bool = Field(default=True, description="请求是否成功")
    message: str = Field(description="响应消息")
