# -*- coding: utf-8 -*-
"""
自定义异常模块
定义API服务的自定义异常类型
"""

from typing import Any, Dict, Optional


class ServiceException(Exception):
    """服务基础异常"""
    
    def __init__(
        self,
        message: str,
        code: str = "SERVICE_ERROR",
        status_code: int = 500,
        details: Optional[Dict[str, Any]] = None
    ):
        self.message = message
        self.code = code
        self.status_code = status_code
        self.details = details or {}
        super().__init__(self.message)


class VideoStreamException(ServiceException):
    """视频流处理异常"""
    
    def __init__(self, message: str, details: Optional[Dict[str, Any]] = None):
        super().__init__(
            message=message,
            code="VIDEO_STREAM_ERROR",
            status_code=500,
            details=details
        )


class DetectionException(ServiceException):
    """检测引擎异常"""
    
    def __init__(self, message: str, details: Optional[Dict[str, Any]] = None):
        super().__init__(
            message=message,
            code="DETECTION_ERROR",
            status_code=500,
            details=details
        )


class ConfigurationException(ServiceException):
    """配置异常"""
    
    def __init__(self, message: str, details: Optional[Dict[str, Any]] = None):
        super().__init__(
            message=message,
            code="CONFIG_ERROR",
            status_code=500,
            details=details
        )


class WebSocketException(ServiceException):
    """WebSocket异常"""
    
    def __init__(self, message: str, details: Optional[Dict[str, Any]] = None):
        super().__init__(
            message=message,
            code="WEBSOCKET_ERROR",
            status_code=500,
            details=details
        )


class ResourceNotFoundException(ServiceException):
    """资源未找到异常"""
    
    def __init__(self, message: str, details: Optional[Dict[str, Any]] = None):
        super().__init__(
            message=message,
            code="RESOURCE_NOT_FOUND",
            status_code=404,
            details=details
        )


class ValidationException(ServiceException):
    """验证异常"""
    
    def __init__(self, message: str, details: Optional[Dict[str, Any]] = None):
        super().__init__(
            message=message,
            code="VALIDATION_ERROR",
            status_code=400,
            details=details
        )
