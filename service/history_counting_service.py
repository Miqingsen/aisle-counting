from __future__ import annotations

from datetime import datetime
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable
from urllib.parse import unquote, urlparse

import cv2
import httpx

from aisle_count.core.config import settings
from aisle_count.core.logger import get_logger
from aisle_count.core.url_builder import build_abnormal_frame_url, publish_video_url
from service.schemas import HistoryProcessResponse

logger = get_logger("history_counting_service")
VIDEO_EXTS = {".mp4", ".avi", ".mov", ".mkv", ".m4v", ".ts", ".ps"}


@dataclass
class HistoryCountingJob:
    source: str
    output_dir: str
    save_video: bool = True
    max_frames: int = 0
    log_every: int = 100
    engine_config: dict[str, Any] | None = None


@dataclass
class HistoryCountingSummary:
    source: str
    output_dir: str
    videos: list[Any]
    summary_path: str
    img_urls: list[str] | None = None

    @property
    def total_frames(self) -> int:
        return sum(item.frames for item in self.videos)

    @property
    def total_net(self) -> int:
        return sum(item.stats.net_count for item in self.videos)


class AbnormalFrameCollector:
    def __init__(self, task_id: str, fps: float | None = None) -> None:
        self.task_id = str(task_id or "history")
        self.fps = float(fps or 0.0)
        self.max_count = max(0, int(settings.abnormal_frame_max_count))
        self.interval_s = max(0.0, float(settings.abnormal_frame_interval_seconds))
        self.jpeg_quality = int(settings.abnormal_frame_jpeg_quality)
        self.frames: list[tuple[Any, int, str]] = []
        self._last_event_s: float | None = None

    def add_event(self, payload: dict[str, Any]) -> None:
        if self.max_count <= 0 or len(self.frames) >= self.max_count:
            return
        frame = payload.get("frame")
        if frame is None:
            return
        frame_index = int(payload.get("frame_index", payload.get("processed_frames", 0)) or 0)
        event_s = (frame_index / self.fps) if self.fps > 0 else float(frame_index)
        if self._last_event_s is not None and event_s - self._last_event_s < self.interval_s:
            return
        self.frames.append((frame.copy(), frame_index, str(payload.get("reason") or "occlusion_detected")))
        self._last_event_s = event_s

    def save(self) -> list[str]:
        if not self.frames:
            return []
        abnormal_dir = settings.path(settings.video_output_dir) / "abnormal_frames"
        abnormal_dir.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        urls: list[str] = []
        for idx, (frame, frame_index, reason) in enumerate(self.frames, 1):
            filename = f"{self.task_id}_{timestamp}_abnormal_{idx}_f{frame_index}.jpg"
            img_path = abnormal_dir / filename
            ok = cv2.imwrite(str(img_path), frame, [cv2.IMWRITE_JPEG_QUALITY, self.jpeg_quality])
            if ok:
                urls.append(build_abnormal_frame_url(filename))
                logger.info("保存异常帧: task_id=%s frame=%s reason=%s file=%s", self.task_id, frame_index, reason, img_path)
        return urls


def _history_cfg(job: HistoryCountingJob) -> Any:
    from aisle_count.pipeline.history_video_pipeline import HistoryVideoPipelineConfig

    return HistoryVideoPipelineConfig(
        decode_workers=max(1, int(settings.history_decode_workers)),
        pre_workers=max(1, int(settings.history_preprocess_workers)),
        infer_executor_workers=max(1, int(settings.history_parallel_infer_engines)),
        parallel_infer_engines=max(1, int(settings.history_parallel_infer_engines)),
        parallel_dispatch_batch_size=max(1, int(settings.history_infer_batch_size)),
        infer_batch_size=max(1, int(settings.history_infer_batch_size)),
        decode_queue_size=max(1, int(settings.history_decode_queue_size)),
        pre_queue_size=max(1, int(settings.history_preprocess_queue_size)),
        result_queue_size=max(1, int(settings.history_result_queue_size)),
        writer_queue_size=max(1, int(settings.history_writer_queue_size)),
        record_render_workers=max(1, int(settings.history_record_render_workers)),
        # 结果视频统一在 writer 入口根据 draw_payload 渲染，确保真正写入
        # ffmpeg 的帧包含检测可视化和计数线。
        record_draw_in_writer=True,
        save_video=job.save_video,
        max_frames=max(0, int(job.max_frames or 0)),
        log_every=max(0, int(job.log_every)),
    )


def _source_suffix(source: str) -> str:
    suffix = Path(urlparse(source).path).suffix.lower()
    return suffix if suffix else ".mp4"


def resolve_history_source(source: str, output_dir: Path, task_id: str = "history") -> Path:
    text = str(source or "").strip()
    if not text:
        raise ValueError("video_url不能为空")
    parsed = urlparse(text)
    if parsed.scheme == "file":
        path = Path(unquote(parsed.path)).resolve()
        if not path.exists():
            raise FileNotFoundError(f"本地视频不存在: {path}")
        return path
    if parsed.scheme in {"http", "https"}:
        output_dir.mkdir(parents=True, exist_ok=True)
        target = output_dir / f"{task_id}_input{_source_suffix(text)}"
        logger.info("开始下载历史视频: url=%s -> %s", text, target)
        with httpx.stream("GET", text, timeout=600.0) as response:
            if response.status_code != 200:
                raise RuntimeError(f"视频下载失败: status_code={response.status_code}")
            with open(target, "wb") as f:
                for chunk in response.iter_bytes(chunk_size=1024 * 1024):
                    if chunk:
                        f.write(chunk)
        logger.info("历史视频下载完成: path=%s, size=%.2fMB", target, target.stat().st_size / 1024 / 1024)
        return target
    path = Path(text)
    if not path.exists():
        raise FileNotFoundError(f"视频路径不存在: {path}")
    return path


def probe_video_frames(source: Path) -> int | None:
    import cv2

    videos = [source] if source.is_file() else sorted(p for p in source.rglob("*") if p.suffix.lower() in VIDEO_EXTS)
    total = 0
    for video in videos:
        cap = cv2.VideoCapture(str(video))
        if not cap.isOpened():
            continue
        total += int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        cap.release()
    return total or None


class HistoryCountingService:
    """Thin service wrapper for offline/history counting jobs."""

    @staticmethod
    def submit_response(task_id: str, accepted: bool = True, message: str | None = None) -> HistoryProcessResponse:
        return HistoryProcessResponse(
            success=bool(accepted),
            message=message or ("任务已提交" if accepted else "任务提交失败"),
            task_id=str(task_id),
        )

    def run(
        self,
        job: HistoryCountingJob,
        progress_callback: Callable[[dict[str, Any]], None] | None = None,
    ) -> HistoryCountingSummary:
        output_dir = Path(job.output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        source = resolve_history_source(job.source, output_dir, output_dir.name or "history")
        from aisle_count.pipeline.history_video_pipeline import iter_videos

        videos = iter_videos(source)
        results: list[Any] = []
        abnormal_collector = AbnormalFrameCollector(output_dir.name, fps=settings.video_record_fps)
        completed_before = 0
        for video in videos:
            def on_video_progress(payload: dict[str, Any], *, video_path: Path = video, offset: int = completed_before) -> None:
                if payload.get("abnormal"):
                    abnormal_collector.add_event(payload)
                if progress_callback is None:
                    return
                processed = int(payload.get("processed_frames", 0) or 0)
                forwarded = dict(payload)
                forwarded["processed_frames"] = offset + processed
                forwarded["current_video"] = str(video_path)
                progress_callback(forwarded)

            from aisle_count.pipeline.history_video_pipeline import run_history_video_sync

            result = run_history_video_sync(
                video,
                output_dir,
                cfg=_history_cfg(job),
                engine_config=job.engine_config or {},
                progress_callback=on_video_progress,
            )
            completed_before += int(result.frames)
            results.append(result)
        img_urls = abnormal_collector.save()
        return self._write_summary(source, output_dir, results, img_urls)

    async def run_async(
        self,
        job: HistoryCountingJob,
        progress_callback: Callable[[dict[str, Any]], None] | None = None,
    ) -> HistoryCountingSummary:
        output_dir = Path(job.output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        source = resolve_history_source(job.source, output_dir, output_dir.name or "history")
        from aisle_count.pipeline.history_video_pipeline import iter_videos, run_history_video

        videos = iter_videos(source)
        results: list[Any] = []
        abnormal_collector = AbnormalFrameCollector(output_dir.name, fps=settings.video_record_fps)
        completed_before = 0
        for video in videos:
            def on_video_progress(payload: dict[str, Any], *, video_path: Path = video, offset: int = completed_before) -> None:
                if payload.get("abnormal"):
                    abnormal_collector.add_event(payload)
                if progress_callback is None:
                    return
                processed = int(payload.get("processed_frames", 0) or 0)
                forwarded = dict(payload)
                forwarded["processed_frames"] = offset + processed
                forwarded["current_video"] = str(video_path)
                progress_callback(forwarded)

            result = await run_history_video(
                video,
                output_dir,
                cfg=_history_cfg(job),
                engine_config=job.engine_config or {},
                progress_callback=on_video_progress,
            )
            completed_before += int(result.frames)
            results.append(result)
        img_urls = abnormal_collector.save()
        return self._write_summary(source, output_dir, results, img_urls)

    def _write_summary(self, source: Path, output_dir: Path, results: list[Any], img_urls: list[str] | None = None) -> HistoryCountingSummary:
        summary_path = output_dir / "history_service_summary.json"
        payload = {
            "source": str(source),
            "output_dir": str(output_dir),
            "total_videos": len(results),
            "total_frames": sum(item.frames for item in results),
            "total_net": sum(item.stats.net_count for item in results),
            "img_urls": img_urls or [],
            "imgUrls": img_urls or [],
            "videos": [
                {**asdict(item), "output_video_url": publish_video_url(item.output_video, prefix=output_dir.name) if item.output_video else "", "stats": asdict(item.stats)}
                for item in results
            ],
        }
        summary_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return HistoryCountingSummary(
            source=str(source),
            output_dir=str(output_dir),
            videos=results,
            summary_path=str(summary_path),
            img_urls=img_urls or [],
        )
