from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query, status

from aisle_count.core.config import settings
from aisle_count.core.logger import get_logger
from service.tasks import task_store


router = APIRouter()
logger = get_logger("maintenance")
FINISHED_STATUSES = {"completed", "failed"}
SUPPORTED_TASK_TYPES = {"history", "realtime"}


def _is_relative_to(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _file_size(path: Path) -> int:
    if path.is_file():
        return path.stat().st_size
    if path.is_dir():
        return sum(item.stat().st_size for item in path.rglob("*") if item.is_file())
    return 0


@router.post("/cleanup/{task_id}")
def cleanup_task(
    task_id: str,
    dry_run: bool = Query(default=False, alias="dryRun"),
) -> dict[str, Any]:
    item = task_store.get(task_id)
    uploads_root = settings.path("outputs/uploads").resolve()
    history_root = settings.path(settings.history_output_dir).resolve()
    realtime_root = settings.path(settings.realtime_output_dir).resolve()
    videos_root = settings.path(settings.video_output_dir).resolve()
    history_dir = (history_root / str(task_id)).resolve()
    realtime_dir = (realtime_root / str(task_id)).resolve()

    if item is not None:
        task_type = item.task_type
        result = item.result or {}
        if task_type not in SUPPORTED_TASK_TYPES:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"不支持清理任务类型: {task_type}")
        if item.status not in FINISHED_STATUSES:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"任务尚未结束: {item.status}")
    else:
        existing = [kind for kind, path in (("history", history_dir), ("realtime", realtime_dir)) if path.is_dir()]
        if len(existing) != 1:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"找不到唯一任务产物: {task_id}")
        task_type = existing[0]
        result = {}
        if task_type == "history":
            summary_path = history_dir / "history_service_summary.json"
            if summary_path.is_file():
                try:
                    result = json.loads(summary_path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    logger.warning("读取历史任务summary失败: task_id=%s path=%s", task_id, summary_path)

    task_root = history_root if task_type == "history" else realtime_root
    task_dir = (task_root / str(task_id)).resolve()
    if not _is_relative_to(task_dir, task_root) or task_dir == task_root:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="非法taskId")

    candidates: list[Path] = []
    if task_type == "history":
        for video in result.get("videos") or []:
            source_text = str(video.get("video_path") or "").strip()
            if source_text:
                source = Path(source_text).resolve()
                if source.is_file() and _is_relative_to(source, uploads_root):
                    candidates.append(source)
    if task_dir.exists():
        candidates.append(task_dir)
    if videos_root.exists():
        candidates.extend(path for path in videos_root.glob(f"{task_id}_*") if path.is_file())

    unique: list[Path] = []
    seen: set[Path] = set()
    for path in candidates:
        resolved = path.resolve()
        if resolved not in seen:
            unique.append(resolved)
            seen.add(resolved)

    deleted: list[str] = []
    released_bytes = 0
    for path in unique:
        size = _file_size(path)
        if not dry_run:
            if path.is_dir():
                shutil.rmtree(path)
            elif path.is_file():
                path.unlink()
        deleted.append(str(path))
        released_bytes += size

    if not dry_run and item is not None:
        updated_result = dict(result)
        updated_result["cleanup"] = {
            "completed": True,
            "taskType": task_type,
            "deleted": deleted,
            "releasedBytes": released_bytes,
        }
        task_store.update(task_id, result=updated_result)
    logger.info(
        "任务清理: task_id=%s task_type=%s dry_run=%s targets=%s released_bytes=%s",
        task_id,
        task_type,
        dry_run,
        deleted,
        released_bytes,
    )
    return {
        "code": 200,
        "message": "preview" if dry_run else "cleanup success",
        "data": {
            "taskId": task_id,
            "taskType": task_type,
            "dryRun": dry_run,
            "deleted": deleted,
            "releasedBytes": released_bytes,
        },
    }
