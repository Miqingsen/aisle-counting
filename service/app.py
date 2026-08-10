from __future__ import annotations

from pathlib import Path
from contextlib import asynccontextmanager

from fastapi import FastAPI, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from service.api.v1.router import api_router
from service.auth import ApiTokenMiddleware
from aisle_count.core.config import settings
from aisle_count.core.exceptions import AisleCountError
from aisle_count.core.logger import get_logger
from aisle_count.core.url_builder import get_public_base_url, get_video_base_url
from service.tasks import get_concurrency_manager, get_emergency_guard, get_memory_monitor, task_store

logger = get_logger("app")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    logger.info("=" * 60)
    logger.info("启动 %s v%s", settings.app_name, settings.app_version)
    logger.info("服务监听: http://%s:%s", settings.host, settings.port)
    logger.info("对外访问: %s", get_public_base_url())
    logger.info("视频地址: %s", get_video_base_url())
    logger.info("API文档: %s/docs", get_public_base_url())
    logger.info("调试模式: %s", settings.debug)
    logger.info("=" * 60)

    emergency_guard = get_emergency_guard()

    async def cleanup_active_tasks() -> None:
        logger.critical("紧急清理: 标记活动任务失败并注销并发流")
        concurrency_mgr = get_concurrency_manager()
        for item in task_store.all():
            if item.status in {"pending", "queued", "processing"}:
                task_store.update(item.task_id, status="failed", message="系统内存超过安全阈值,任务被紧急停止", error="emergency memory guard")
        for stream_id in list(concurrency_mgr.active_streams.keys()):
            await concurrency_mgr.unregister_stream(stream_id)
        get_memory_monitor().force_gc()

    emergency_guard.register_cleanup_callback("active_tasks", cleanup_active_tasks)
    await emergency_guard.start_monitoring()
    logger.info("紧急内存保护已启动 (阈值: %s%%)", settings.emergency_memory_threshold)
    try:
        yield
    finally:
        logger.info("正在关闭服务...")
        await emergency_guard.stop_monitoring()
        emergency_guard.unregister_cleanup_callback("active_tasks")
        logger.info("紧急内存保护已停止")
        logger.info("服务已关闭")


app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    description="过道点数服务API",
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_url="/openapi.json",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=settings.cors_credentials,
    allow_methods=settings.cors_methods,
    allow_headers=settings.cors_headers,
)
app.add_middleware(ApiTokenMiddleware)

video_output_dir = settings.path(settings.video_output_dir)
video_output_dir.mkdir(parents=True, exist_ok=True)
app.mount("/videos", StaticFiles(directory=str(video_output_dir)), name="videos")


@app.exception_handler(AisleCountError)
async def aisle_count_exception_handler(_request, exc: AisleCountError):
    logger.error("服务异常: %s", str(exc), exc_info=True)
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={"success": False, "message": str(exc), "code": exc.__class__.__name__, "details": {}},
    )


@app.exception_handler(Exception)
async def global_exception_handler(_request, exc: Exception):
    logger.error("未处理的异常: %s", str(exc), exc_info=True)
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={"success": False, "message": "服务器内部错误", "code": "INTERNAL_SERVER_ERROR", "details": {"error": str(exc)} if str(settings.debug).lower() in {"1", "true", "yes", "on"} else {}},
    )


@app.get("/", tags=["Root"])
def root():
    return {
        "app_name": settings.app_name,
        "version": settings.app_version,
        "status": "running",
        "docs_url": "/docs",
        "health_check": "/api/v1/health",
    }


app.include_router(api_router, prefix="/api/v1")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "service.app:app",
        host=settings.host,
        port=settings.port,
        workers=settings.workers,
        reload=str(settings.debug).lower() in {"1", "true", "yes", "on"},
        log_level=settings.log_level.lower(),
        ws_ping_interval=None,
        ws_ping_timeout=None,
        ws_max_size=16 * 1024 * 1024,
    )
