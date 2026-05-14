# -*- coding: utf-8 -*-
"""
API v1路由聚合器
整合所有v1版本的API端点
"""

from fastapi import APIRouter

from .endpoints import health, video, debug, history, test_stop, progress

# 创建v1路由器
api_router = APIRouter()

# 包含各个模块的路由
api_router.include_router(
    health.router,
    tags=["Health"]
)

api_router.include_router(
    video.router,
    prefix="/video",
    tags=["Video"]
)

api_router.include_router(
    history.router,
    prefix="/history",
    tags=["History Video"]
)

api_router.include_router(
    progress.router,
    prefix="/progress",
    tags=["Progress"]
)

api_router.include_router(
    debug.router,
    prefix="/debug",
    tags=["Debug"]
)

api_router.include_router(
    test_stop.router,
    tags=["Test"]
)
