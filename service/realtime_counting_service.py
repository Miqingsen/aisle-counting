from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

import numpy as np

from aisle_count.core.config import settings
from aisle_count.core.url_builder import build_video_url, publish_video_url
from service.schemas import RealtimeSubmitResponse

FrameCallback = Callable[[Any, np.ndarray | None], None]


@dataclass
class RealtimeCountingJob:
    source: str
    output_dir: str
    save_video: bool = False
    max_frames: int = 0
    fps: float = settings.video_record_fps
    decode_width: int = settings.realtime_decode_width
    decode_height: int = settings.realtime_decode_height
    rtsp_transport: str = "tcp"
    read_timeout_s: float = settings.realtime_decode_timeout
    log_every: int = settings.realtime_perf_log_every_n
    record_stream_output: str = ""
    record_stream_format: str = settings.realtime_record_stream_format
    record_stream_play_url: str = ""
    engine_config: dict[str, Any] | None = None
    start_time: Any = None
    end_time: Any = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class RealtimeCountingSummary:
    job: RealtimeCountingJob
    result: Any
    summary_path: str


def _output_video_path(job: RealtimeCountingJob) -> str:
    if not job.save_video:
        return ""
    source_name = Path(str(job.source).split("?")[0]).stem or "rtsp_stream"
    return str(Path(job.output_dir) / f"{source_name}_realtime_count.mp4")


def _stream_cfg(job: RealtimeCountingJob) -> Any:
    from aisle_count.pipeline.realtime_stream_pipeline import RealtimeStreamConfig
    return RealtimeStreamConfig(
        decode_width=max(1, int(job.decode_width)),
        decode_height=max(1, int(job.decode_height)),
        rtsp_transport=job.rtsp_transport,
        fps=float(job.fps),
        ffmpeg_vf=settings.realtime_ffmpeg_vf,
        read_timeout_s=max(0.001, float(job.read_timeout_s)),
        frame_queue_size=max(1, int(settings.realtime_frame_queue_size)),
        writer_queue_size=max(1, int(settings.realtime_writer_queue_size)),
        record_stream_output=job.record_stream_output,
        record_stream_format=job.record_stream_format,
        record_stream_play_url=job.record_stream_play_url,
        max_frames=max(0, int(job.max_frames or 0)),
        save_video=job.save_video,
        output_path=_output_video_path(job),
        log_every=max(0, int(job.log_every)),
        start_time=job.start_time,
        end_time=job.end_time,
        record_only_on_detection=bool(settings.realtime_record_only_on_detection),
        record_detection_grace_frames=max(0, int(settings.realtime_record_detection_grace_frames)),
    )


def realtime_video_transport(play_url: str = "", stream_output: str = "") -> str:
    if play_url:
        return "http-flv"
    if stream_output:
        return "rtmp"
    return "none"


class RealtimeCountingService:
    """Thin service wrapper for realtime counting jobs.

    This wrapper is intentionally transport-agnostic. FastAPI/WebSocket can pass a
    callback to publish per-frame stats without importing detector or tracker code.
    """

    @staticmethod
    def submit_response(
        task_id: str,
        stream_id: str | None = None,
        start_time: str = "",
        end_time: str = "",
        need_video: bool = False,
        play_url: str = "",
        stream_output: str = "",
        stream_format: str = "",
        message: str = "实时点数任务已提交",
    ) -> RealtimeSubmitResponse:
        return RealtimeSubmitResponse(
            success=True,
            message=message,
            task_id=str(task_id),
            stream_id=str(stream_id or task_id),
            start_time=start_time,
            end_time=end_time,
            need_video=bool(need_video),
            play_url=play_url,
            stream_output=stream_output,
            stream_format=stream_format,
            video_transport=realtime_video_transport(play_url, stream_output),
        )

    def run(
        self,
        job: RealtimeCountingJob,
        on_frame: FrameCallback | None = None,
    ) -> RealtimeCountingSummary:
        output_dir = Path(job.output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        cfg = _stream_cfg(job)
        from aisle_count.pipeline.realtime_stream_pipeline import result_to_dict, run_realtime_stream

        result = run_realtime_stream(
            job.source,
            cfg=cfg,
            on_frame=on_frame,
            engine_config=job.engine_config or {},
        )
        summary_path = output_dir / "realtime_service_summary.json"
        output_video_url = publish_video_url(result.output_video, prefix=output_dir.name) if result.output_video else ""
        payload = {
            "job": asdict(job),
            "result": {
                **result_to_dict(result),
                "published_video_url": output_video_url,
                "output_video_url": output_video_url,
                "stream_output": result.stream_output,
                "stream_play_url": result.stream_play_url,
                "pipeline_profile": result.pipeline_profile,
            },
        }
        summary_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return RealtimeCountingSummary(job=job, result=result, summary_path=str(summary_path))
