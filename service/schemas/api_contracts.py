from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from aisle_count.engine import CountingStats


@dataclass
class HistoryProcessRequest:
    task_id: str
    video_url: str
    need_video: bool | None = None
    config: dict[str, Any] | None = None


@dataclass
class HistoryProcessResponse:
    success: bool
    message: str
    task_id: str

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["taskId"] = self.task_id
        return data


@dataclass
class RealtimeHttpRequest:
    task_id: str
    stream_ip: str
    stream_port: str
    username: str
    password: str
    start_time: str
    end_time: str
    need_video: bool | None = None
    config: dict[str, Any] | None = None


@dataclass
class RealtimeSubmitResponse:
    success: bool
    message: str
    task_id: str
    stream_id: str
    start_time: str
    end_time: str
    need_video: bool
    play_url: str = ""
    stream_output: str = ""
    stream_format: str = ""
    video_transport: str = "none"

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data.update({
            "taskId": self.task_id,
            "streamId": self.stream_id,
            "startTime": self.start_time,
            "endTime": self.end_time,
            "needVideo": self.need_video,
            "playUrl": self.play_url,
            "flvUrl": self.play_url if self.stream_format == "flv" or self.play_url else "",
            "rtmpUrl": self.stream_output if self.stream_output.startswith("rtmp://") else "",
            "streamOutput": self.stream_output,
            "streamFormat": self.stream_format,
            "videoTransport": self.video_transport,
        })
        return data


@dataclass
class WebSocketEnvelope:
    type: str
    data: dict[str, Any] = field(default_factory=dict)
    timestamp: str = field(default_factory=lambda: datetime.now().isoformat())

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def counting_stats_payload(stats: "CountingStats", task_id: str = "", progress: int | None = None, progress_status: str | None = None) -> dict[str, Any]:
    payload = {
        "taskId": task_id,
        "forward_count": int(stats.forward_count),
        "backward_count": int(stats.backward_count),
        "net_count": int(stats.net_count),
        "total_tracked": int(stats.total_tracked),
        "is_crowded": bool(stats.is_crowded),
        "frame_count": int(stats.frame_count),
        "timestamp": datetime.now().isoformat(),
    }
    if progress is not None:
        payload["progress"] = int(progress)
    if progress_status is not None:
        payload["progressStatus"] = progress_status
    return payload


def history_callback_payload(task_id: str, count_actual: int, video_url: str = "", img_urls: list[str] | None = None, status: int | None = None, error: str = "") -> dict[str, Any]:
    payload: dict[str, Any] = {
        "taskId": task_id,
        "countActual": abs(int(count_actual)),
        "videoUrl": video_url,
        "imgUrls": img_urls or [],
    }
    if status is not None:
        payload["status"] = int(status)
    if error:
        payload["error"] = error
    return payload
