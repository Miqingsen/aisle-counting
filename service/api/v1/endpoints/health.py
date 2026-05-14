# -*- coding: utf-8 -*-
"""
健康检查端点
提供服务健康状态检查接口
"""

from fastapi import APIRouter, status
from datetime import datetime

from service.core.config import settings
from service.schemas.common import HealthResponse, PingResponse

router = APIRouter()


@router.get(
    "/health",
    response_model=HealthResponse,
    status_code=status.HTTP_200_OK,
    summary="健康检查",
    description="检查服务运行状态",
    tags=["Health"]
)
async def health_check() -> HealthResponse:
    """
    健康检查端点
    
    返回服务的健康状态信息
    """
    return HealthResponse(
        status="healthy",
        version=settings.APP_VERSION,
        timestamp=datetime.now(),
        details={
            "app_name": settings.APP_NAME,
            "debug_mode": settings.DEBUG
        }
    )


@router.get(
    "/ping",
    response_model=PingResponse,
    status_code=status.HTTP_200_OK,
    summary="Ping测试",
    description="简单的连接测试",
    tags=["Health"]
)
async def ping() -> PingResponse:
    """
    Ping端点
    
    用于简单的连接测试
    """
    return PingResponse()
