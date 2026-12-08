from __future__ import annotations

from fastapi import APIRouter

from service.api.v1.endpoints import health, history, maintenance, progress, video, rokid

api_router = APIRouter()
api_router.include_router(health.router, tags=["Health"])
api_router.include_router(video.router, prefix="/video", tags=["Video"])
api_router.include_router(history.router, prefix="/history", tags=["History Video"])
api_router.include_router(progress.router, prefix="/progress", tags=["Progress"])
api_router.include_router(maintenance.router, prefix="/maintenance", tags=["Maintenance"])
api_router.include_router(rokid.router, prefix="/rokid", tags=["Rokid Recognition"])
