from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter

from aisle_count.core.config import settings

router = APIRouter()


@router.get("/health")
def health() -> dict:
    return {
        "status": "healthy",
        "version": "1.0.0",
        "timestamp": datetime.now().isoformat(),
        "details": {"app_name": settings.app_name},
    }
