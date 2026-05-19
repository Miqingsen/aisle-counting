# -*- coding: utf-8 -*-
"""
过道点数服务API应用入口
基于FastAPI构建的WebSocket视频流处理服务
"""

from pathlib import Path

from fastapi import FastAPI, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from contextlib import asynccontextmanager

from service.core.config import settings
from service.core.logger import get_logger
from service.core.exceptions import ServiceException
from service.core.url_builder import get_public_base_url, get_video_base_url
from service.api.v1.router import api_router
from service.utils.emergency_memory_guard import get_emergency_guard
from service.api.v1.endpoints.video import stop_all_streams

logger = get_logger("app")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """应用生命周期管理"""
    # 启动时执行
    logger.info("="*60)
    logger.info(f"启动 {settings.APP_NAME} v{settings.APP_VERSION}")
    logger.info(f"服务监听: http://{settings.HOST}:{settings.PORT}")
    logger.info(f"对外访问: {get_public_base_url()}")
    logger.info(f"视频地址: {get_video_base_url()}")
    logger.info(f"API文档: {get_public_base_url()}/docs")
    logger.info(f"调试模式: {settings.DEBUG}")
    logger.info("="*60)
    
    # 启动紧急内存保护
    emergency_guard = get_emergency_guard()
    
    # 注册清理回调 - 停止所有实时流
    async def cleanup_realtime_streams():
        """清理所有实时处理流"""
        logger.critical("🚨 紧急清理: 停止所有实时视频流")
        await stop_all_streams()
    
    emergency_guard.register_cleanup_callback("realtime_streams", cleanup_realtime_streams)
    
    # 启动监控
    await emergency_guard.start_monitoring()
    logger.info(f"✅ 紧急内存保护已启动 (阈值: {settings.EMERGENCY_MEMORY_THRESHOLD}%)")
    
    yield
    
    # 关闭时执行
    logger.info("正在关闭服务...")
    
    # 停止紧急内存监控
    await emergency_guard.stop_monitoring()
    logger.info("紧急内存保护已停止")
    
    logger.info("服务已关闭")


# 创建FastAPI应用实例
app = FastAPI(
    title=settings.APP_NAME,
    version=settings.APP_VERSION,
    description="""
    ## 过道点数服务API
    
    提供基于WebSocket的实时视频流处理和点数服务
    
    ### 主要功能
    
    - 🎥 **WebSocket视频流处理**: 接收视频流，进行目标检测和跟踪
    - 📊 **实时统计**: 提供实时的过道点数统计信息
    - 🔄 **双向通信**: 接收原始视频流，返回处理后的视频流
    - 📡 **心跳保活**: 支持WebSocket心跳机制
    
    ### 使用流程
    
    1. 建立WebSocket连接: `ws://host:port/api/v1/video/ws/video/{stream_id}`
    2. 发送start控制消息启动处理
    3. 发送视频帧数据（二进制）
    4. 接收处理后的视频帧和统计信息
    5. 发送stop控制消息停止处理
    """,
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_url="/openapi.json",
    lifespan=lifespan
)

# 配置CORS中间件
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=settings.CORS_CREDENTIALS,
    allow_methods=settings.CORS_METHODS,
    allow_headers=settings.CORS_HEADERS,
)

# 挂载静态文件目录（用于访问生成的视频）
video_output_dir = Path(settings.VIDEO_OUTPUT_DIR)
video_output_dir.mkdir(parents=True, exist_ok=True)
app.mount("/videos", StaticFiles(directory=str(video_output_dir)), name="videos")


# 全局异常处理器
@app.exception_handler(ServiceException)
async def service_exception_handler(request, exc: ServiceException):
    """服务异常处理器"""
    logger.error(f"服务异常: {exc.message}", exc_info=True)
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "success": False,
            "message": exc.message,
            "code": exc.code,
            "details": exc.details
        }
    )


@app.exception_handler(Exception)
async def global_exception_handler(request, exc: Exception):
    """全局异常处理器"""
    logger.error(f"未处理的异常: {str(exc)}", exc_info=True)
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={
            "success": False,
            "message": "服务器内部错误",
            "code": "INTERNAL_SERVER_ERROR",
            "details": {"error": str(exc)} if settings.DEBUG else {}
        }
    )


# 根路径
@app.get("/", tags=["Root"])
async def root():
    """根路径"""
    return {
        "app_name": settings.APP_NAME,
        "version": settings.APP_VERSION,
        "status": "running",
        "docs_url": "/docs",
        "health_check": "/api/v1/health"
    }


# 包含API路由
app.include_router(
    api_router,
    prefix="/api/v1"
)


if __name__ == "__main__":
    import uvicorn
    
    # WebSocket配置 - 禁用服务端心跳检测
    # 原因: CPU密集型的YOLO推理即使使用线程池,在高负载下仍可能累积阻塞
    # 解决: 完全禁用服务端主动ping,只响应客户端ping
    # 客户端负责心跳维护,服务端被动响应,避免超时断开
    uvicorn.run(
        "service.app:app",
        host=settings.HOST,
        port=settings.PORT,
        workers=settings.WORKERS,
        reload=settings.DEBUG,
        log_level=settings.LOG_LEVEL.lower(),
        ws_ping_interval=None,  # 禁用服务端主动ping
        ws_ping_timeout=None,   # 禁用超时检测
        ws_max_size=16*1024*1024,  # 16MB消息大小限制
    )
