from __future__ import annotations

from fastapi import APIRouter

from service.tasks import task_store

router = APIRouter()


def _progress_payload(task_id: str) -> dict:
    item = task_store.get(task_id)
    if item is None:
        return {"code": 404, "message": f"任务不存在: {task_id}", "data": None}
    if item.total_frames:
        stage_progress = min(100.0, round(item.processed_frames * 100.0 / item.total_frames, 2))
    elif item.status == "completed":
        stage_progress = 100.0
    else:
        stage_progress = None
    data = {
        "task_id": item.task_id,
        "taskId": item.task_id,
        "task_type": item.task_type,
        "taskType": item.task_type,
        "stage": "completed" if item.status == "completed" else "algorithm_processing",
        "stage_progress": stage_progress,
        "overall_progress": stage_progress,
        "status": item.status,
        "message": item.message,
        "total_frames": item.total_frames,
        "totalFrames": item.total_frames,
        "processed_frames": item.processed_frames,
        "processedFrames": item.processed_frames,
        "queue_position": item.queue_position,
        "queuePosition": item.queue_position,
        "estimated_wait_time": item.estimated_wait_time,
        "estimatedWaitTime": item.estimated_wait_time,
        "result": item.result,
        "error": item.error,
        "start_time": item.created_at,
        "startTime": item.created_at,
        "update_time": item.updated_at,
        "updateTime": item.updated_at,
    }
    return {"code": 200, "message": "success", "data": data}


@router.get("/tasks/{task_id}/progress")
def get_task_progress(task_id: str) -> dict:
    return _progress_payload(task_id)


@router.get("/{task_id}")
def get_progress(task_id: str) -> dict:
    return _progress_payload(task_id)


@router.get("/tasks/progress/all")
def get_all_tasks_progress() -> dict:
    items = task_store.all()
    return {
        "code": 200,
        "message": "success",
        "data": {"total": len(items), "tasks": [_progress_payload(item.task_id)["data"] for item in items]},
    }


@router.get("")
def list_progress() -> dict:
    items = task_store.all()
    return {
        "code": 200,
        "message": "success",
        "data": {"total": len(items), "tasks": [_progress_payload(item.task_id)["data"] for item in items]},
    }
