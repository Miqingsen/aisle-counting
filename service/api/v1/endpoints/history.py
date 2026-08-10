from __future__ import annotations

from pathlib import Path
import copy
import threading
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, BackgroundTasks, File, UploadFile, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, AliasChoices, ConfigDict

from aisle_count.core.config import settings
from aisle_count.core.logger import get_logger
from aisle_count.core.url_builder import build_video_url, publish_video_url
from service.callbacks import send_finish_callback
from service.history_counting_service import HistoryCountingJob, HistoryCountingService, probe_video_frames, resolve_history_source
from service.tasks import get_concurrency_manager, get_queue_manager, task_store

router = APIRouter()
logger = get_logger("history_endpoint")

UPLOAD_EXTENSIONS = {".mp4", ".avi", ".mov", ".mkv", ".flv", ".m4v", ".ts"}
UPLOAD_CHUNK_SIZE = 1024 * 1024


class HistoryVideoRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    task_id: str = Field(validation_alias=AliasChoices("task_id", "taskId"), serialization_alias="taskId", description="任务ID")
    video_url: str = Field(validation_alias=AliasChoices("video_url", "videoUrl"), serialization_alias="videoUrl", description="视频文件URL或本地路径")
    need_video: bool | None = Field(default=None, validation_alias=AliasChoices("need_video", "needVideo"), serialization_alias="needVideo", description="是否生成结果视频")
    history_mv_name: str = Field(default="", validation_alias=AliasChoices("history_mv_name", "historyMvName"), serialization_alias="historyMvName", description="平台原始历史视频文件名")
    config: dict[str, Any] | None = Field(default=None, description="检测配置")


@router.post("/upload")
def upload_history_video(file: UploadFile = File(...)):
    original_name = Path(file.filename or "video.mp4").name
    suffix = Path(original_name).suffix.lower()
    if suffix not in UPLOAD_EXTENSIONS:
        return JSONResponse(
            status_code=status.HTTP_400_BAD_REQUEST,
            content={"code": 400, "message": f"不支持的视频格式: {suffix or '无扩展名'}", "data": {}},
        )

    upload_dir = settings.path("outputs/uploads")
    upload_dir.mkdir(parents=True, exist_ok=True)
    file_id = uuid4().hex
    target = upload_dir / f"{file_id}{suffix}"
    size = 0
    try:
        with target.open("xb") as output:
            while chunk := file.file.read(UPLOAD_CHUNK_SIZE):
                output.write(chunk)
                size += len(chunk)
        if size == 0:
            target.unlink(missing_ok=True)
            return JSONResponse(
                status_code=status.HTTP_400_BAD_REQUEST,
                content={"code": 400, "message": "上传文件为空", "data": {}},
            )
    except Exception:
        target.unlink(missing_ok=True)
        logger.exception("历史视频上传失败: filename=%s", original_name)
        raise
    finally:
        file.file.close()

    logger.info("历史视频上传完成: filename=%s, path=%s, size=%.2fMB", original_name, target, size / 1024 / 1024)
    return {
        "code": 200,
        "message": "success",
        "data": {
            "fileId": file_id,
            "filename": original_name,
            "historyMvName": original_name,
            "videoPath": str(target.resolve()),
            "videoUrl": str(target.resolve()),
            "size": size,
        },
    }


@router.post("/process")
async def process_history_video(request: HistoryVideoRequest, background_tasks: BackgroundTasks):
    task_id = str(request.task_id).strip()
    history_mv_name = Path(str(request.history_mv_name or "").strip()).name
    if not history_mv_name:
        candidate_name = Path(str(request.video_url).split("?", 1)[0]).name
        # UUID 保存名无法表达平台原文件名，避免把它误回传给平台删除。
        candidate_stem = Path(candidate_name).stem
        if candidate_name and not (len(candidate_stem) == 32 and all(ch in "0123456789abcdefABCDEF" for ch in candidate_stem)):
            history_mv_name = candidate_name
    request_config = copy.deepcopy(request.config or {})
    requested_ref_line = request_config.get("ref_line")
    # 历史点数暂时与实时点数保持一致：统一使用 1280x720 画布中央计数线，
    # 不允许平台请求中的 ref_line 把线移动到画面外或左侧。
    request_config["ref_line"] = {
        "point_a": [640, 0],
        "point_b": [640, 720],
        "positive_cross_direction": 1,
    }
    logger.info(
        "收到历史视频处理请求: task_id=%s, video_url=%s, need_video=%s, "
        "history_mv_name=%s, requested_ref_line=%s, effective_ref_line=%s, config=%s",
        task_id,
        request.video_url,
        request.need_video,
        history_mv_name,
        requested_ref_line,
        request_config["ref_line"],
        request.config or {},
    )
    need_video = settings.history_need_video if request.need_video is None else bool(request.need_video)
    output_dir = settings.path(settings.history_output_dir) / task_id
    queue_mgr = get_queue_manager()
    queue_stats = queue_mgr.get_queue_stats()
    if queue_stats["history_queue_size"] >= settings.max_history_queue_size:
        return HistoryCountingService.submit_response(task_id, accepted=False, message=f"队列已满({settings.max_history_queue_size}),请稍后重试").to_dict()

    task_store.create(task_id, "history", "任务已提交")

    def run_task() -> None:
        import asyncio

        async def run_async() -> None:
            concurrency_mgr = get_concurrency_manager()
            registered = False
            try:
                can_accept, _reason = await concurrency_mgr.can_accept_new_stream()
                if not can_accept:
                    position = await queue_mgr.add_to_history_queue(task_id)
                    wait_time = queue_mgr.estimate_wait_time(
                        position,
                        "history",
                        concurrency_mgr.max_concurrent_streams,
                        settings.history_avg_process_time,
                    )
                    task_store.update(
                        task_id,
                        status="queued",
                        message=f"排队中,位置{position},预计等待{wait_time//60}分钟",
                        queue_position=position,
                        estimated_wait_time=wait_time,
                    )
                    got_slot = await queue_mgr.wait_for_history_slot(task_id, timeout=settings.history_queue_timeout)
                    if not got_slot:
                        task_store.update(task_id, status="failed", message="排队超时,任务已取消", error="queue timeout")
                        await send_finish_callback(
                            task_id, count_actual=0, video_url="", img_urls=[], status=0,
                            error="queue timeout", history_mv_name=history_mv_name,
                        )
                        return

                registered = await concurrency_mgr.register_stream(f"history_{task_id}")
                if not registered:
                    task_store.update(task_id, status="failed", message="服务繁忙,无法注册任务", error="register failed")
                    await send_finish_callback(
                        task_id, count_actual=0, video_url="", img_urls=[], status=0,
                        error="register failed", history_mv_name=history_mv_name,
                    )
                    return

                task_store.update(task_id, status="processing", message="准备历史视频")
                local_source = resolve_history_source(str(request.video_url), output_dir, task_id)
                total_frames = probe_video_frames(local_source)
                if total_frames:
                    task_store.update(task_id, total_frames=total_frames)
                task_store.update(task_id, status="processing", message="开始处理", processed_frames=0)

                def on_progress(payload: dict[str, Any]) -> None:
                    processed_frames = int(payload.get("processed_frames", 0) or 0)
                    task_store.update(
                        task_id,
                        status="processing",
                        message="历史视频处理中",
                        processed_frames=processed_frames,
                        total_frames=total_frames,
                    )

                summary = await HistoryCountingService().run_async(
                    HistoryCountingJob(
                        source=str(local_source),
                        output_dir=str(output_dir),
                        save_video=need_video,
                        log_every=100,
                        engine_config=request_config,
                    ),
                    progress_callback=on_progress,
                )
                result = {
                    "historyMvName": history_mv_name,
                    "summary_path": summary.summary_path,
                    "total_frames": summary.total_frames,
                    "total_net": summary.total_net,
                    "img_urls": summary.img_urls or [],
                    "imgUrls": summary.img_urls or [],
                    "videos": [
                        {
                            "video_path": item.video_path,
                            "output_video": item.output_video,
                            "output_video_url": publish_video_url(item.output_video, prefix=task_id) if item.output_video else "",
                            "frames": item.frames,
                            "forward_count": item.stats.forward_count,
                            "backward_count": item.stats.backward_count,
                            "net_count": item.stats.net_count,
                        }
                        for item in summary.videos
                    ],
                }
                task_store.update(
                    task_id,
                    status="completed",
                    message="处理完成",
                    processed_frames=summary.total_frames,
                    total_frames=summary.total_frames,
                    result=result,
                )
                first_video_url = ""
                if result["videos"]:
                    first_video_url = result["videos"][0].get("output_video_url", "")
                await send_finish_callback(
                    task_id,
                    count_actual=summary.total_net,
                    video_url=first_video_url,
                    img_urls=summary.img_urls or [],
                    history_mv_name=history_mv_name,
                )
            except Exception as exc:
                logger.error("历史任务失败: task_id=%s, error=%s", task_id, exc, exc_info=True)
                task_store.update(task_id, status="failed", message=f"任务失败: {exc}", error=str(exc))
                await send_finish_callback(
                    task_id,
                    count_actual=0,
                    video_url="",
                    img_urls=[],
                    status=0,
                    error=str(exc),
                    history_mv_name=history_mv_name,
                )
            finally:
                if registered:
                    await concurrency_mgr.unregister_stream(f"history_{task_id}")
                    await queue_mgr.notify_next_history_task()

        asyncio.run(run_async())

    threading.Thread(target=run_task, name=f"history-{task_id}", daemon=True).start()
    return HistoryCountingService.submit_response(task_id).to_dict()


@router.get("/status/{task_id}")
def get_task_status(task_id: str):
    item = task_store.get(task_id)
    if item is None:
        return {"success": False, "task_id": task_id, "status": "not_found", "message": "任务不存在"}
    data = item.to_dict()
    data["taskId"] = item.task_id
    return {
        "success": True,
        "task_id": task_id,
        "taskId": task_id,
        "status": item.status,
        "message": item.message,
        "data": data,
    }
