from __future__ import annotations

import contextlib
from datetime import datetime
import queue
import select
import subprocess
import tempfile
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator

import cv2
import numpy as np

from aisle_count.core.config import settings
from aisle_count.core.exceptions import PipelineError
from aisle_count.core.logger import get_logger
from aisle_count.core.url_builder import infer_stream_play_url
from aisle_count.pipeline.common import resize_full_frame_to_size

logger = get_logger("realtime_stream_pipeline")


def tee_escape(value: str) -> str:
    return str(value).replace("\\", "\\\\").replace("|", "\\|")


def realtime_writer_outputs(output_path: Path | None, stream_output: str, stream_format: str = "flv") -> list[str]:
    """Keep recording lossless while the bounded preview queue reconnects independently."""
    if not stream_output:
        return ["-movflags", "+faststart", "-y", str(output_path)]
    slaves = []
    if output_path is not None:
        # Recording errors must fail the writer rather than silently lose the result.
        slaves.append(f"[f=mp4:movflags=+faststart]{tee_escape(str(output_path))}")
    fifo_options = (
        "queue_size=60:drop_pkts_on_overflow=1:attempt_recovery=1:"
        "max_recovery_attempts=0:recovery_wait_time=1:recover_any_error=1:restart_with_keyframe=1"
    )
    slaves.append(
        f"[f=fifo:fifo_format={stream_format or 'flv'}:onfail=ignore:"
        f"{fifo_options}:format_opts=rw_timeout=5000000]{tee_escape(stream_output)}"
    )
    return ["-flags", "+global_header", "-map", "0:v", "-f", "tee", "-y", "|".join(slaves)]


@dataclass
class RealtimeStreamConfig:
    decode_width: int = 1280
    decode_height: int = 720
    ffmpeg_vf: str = settings.realtime_ffmpeg_vf
    rtsp_transport: str = "tcp"
    fps: float = 25.0
    read_timeout_s: float = 1.0
    max_frames: int = 0
    save_video: bool = False
    output_path: str = ""
    log_every: int = 100
    frame_queue_size: int = settings.realtime_frame_queue_size
    writer_queue_size: int = settings.realtime_writer_queue_size
    record_codec: str = settings.realtime_record_codec
    record_preset: str = settings.realtime_record_preset
    record_crf: int = settings.realtime_record_crf
    record_stream_output: str = ""
    record_stream_format: str = settings.realtime_record_stream_format
    record_stream_play_url: str = ""
    start_time: Any = None
    end_time: Any = None
    # 仅在检测到目标时写入录像；检测短暂丢失时继续保留一小段尾部。
    record_only_on_detection: bool = settings.realtime_record_only_on_detection
    record_detection_grace_frames: int = settings.realtime_record_detection_grace_frames


@dataclass
class RealtimeFrameResult:
    frame_idx: int
    stats: CountingStats
    elapsed_s: float
    profile: dict


@dataclass
class RealtimeStreamResult:
    source: str
    output_video: str
    frames: int
    elapsed_s: float
    stats: CountingStats
    stream_output: str = ""
    stream_play_url: str = ""
    pipeline_profile: dict[str, Any] = field(default_factory=dict)


class RtspFfmpegFrameReader:
    """长驻 ffmpeg RTSP 读帧器。

    服务端实时链路通过该类主动拉取 RTSP，并将解码结果输出为 BGR 帧。
    与 WebSocket 推帧不同，RTSP 链路由服务端统一控制开始时间、结束时间和资源释放。
    """

    def __init__(
        self,
        stream_url: str,
        width: int,
        height: int,
        vf: str = "",
        rtsp_transport: str = "tcp",
    ) -> None:
        self.stream_url = stream_url
        self.width = int(width)
        self.height = int(height)
        self.vf = vf or ""
        self.rtsp_transport = rtsp_transport or "tcp"
        self.frame_size = self.width * self.height * 3
        self.proc: subprocess.Popen | None = None
        self.stderr_log = None
        self.stdout_fd: int | None = None
        self.output_buffer = bytearray()

    def start(self) -> None:
        cmd = [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
        ]
        if self.stream_url.lower().startswith("rtsp://"):
            cmd.extend(["-rtsp_transport", self.rtsp_transport])
        cmd.extend(["-i", self.stream_url, "-an"])
        if self.vf:
            cmd.extend(["-vf", self.vf])
        cmd.extend(["-f", "rawvideo", "-pix_fmt", "bgr24", "pipe:1"])
        # An unread stderr pipe can fill with decoder errors and stop input
        # consumption entirely. Keep diagnostics outside the video pipes.
        self.stderr_log = tempfile.TemporaryFile()
        try:
            self.proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=self.stderr_log,
                stdin=subprocess.DEVNULL,
                bufsize=0,
            )
        except BaseException:
            self.stderr_log.close()
            self.stderr_log = None
            raise
        if self.proc.stdout is None:
            raise PipelineError("failed to open ffmpeg RTSP stdout")
        self.stdout_fd = self.proc.stdout.fileno()
        with contextlib.suppress(Exception):
            import os

            os.set_blocking(self.stdout_fd, False)

    def read(self, timeout_s: float = 1.0) -> np.ndarray | None:
        if self.proc is None:
            self.start()
        assert self.proc is not None
        assert self.stdout_fd is not None
        if self.proc.poll() is not None:
            stderr = b""
            if self.stderr_log is not None:
                with contextlib.suppress(Exception):
                    self.stderr_log.seek(0, 2)
                    self.stderr_log.seek(max(0, self.stderr_log.tell() - 8192))
                    stderr = self.stderr_log.read() or b""
            raise PipelineError(
                f"ffmpeg RTSP reader exited with code {self.proc.returncode}: "
                f"{stderr.decode(errors='replace') if stderr else ''}"
            )
        deadline = time.perf_counter() + max(0.001, float(timeout_s))
        while len(self.output_buffer) < self.frame_size:
            remaining = deadline - time.perf_counter()
            if remaining <= 0:
                return None
            readable, _, _ = select.select([self.stdout_fd], [], [], min(remaining, 0.05))
            if not readable:
                continue
            try:
                import os

                chunk = os.read(self.stdout_fd, max(self.frame_size - len(self.output_buffer), 65536))
            except BlockingIOError:
                continue
            if not chunk:
                return None
            self.output_buffer.extend(chunk)
        frame = bytes(self.output_buffer[: self.frame_size])
        del self.output_buffer[: self.frame_size]
        return np.frombuffer(frame, np.uint8).reshape((self.height, self.width, 3))

    def close(self) -> None:
        if self.proc is None:
            return
        try:
            self.proc.terminate()
            self.proc.wait(timeout=2.0)
        except (subprocess.SubprocessError, OSError):
            self.proc.kill()
            self.proc.wait()
        if self.proc.stdout is not None:
            self.proc.stdout.close()
        if self.stderr_log is not None:
            self.stderr_log.close()
            self.stderr_log = None
        self.proc = None
        self.stdout_fd = None
        self.output_buffer.clear()


def parse_schedule_time(value: Any) -> float | None:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if not text:
        return None
    with contextlib.suppress(ValueError):
        return float(text)
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S"):
        with contextlib.suppress(ValueError):
            return datetime.strptime(text, fmt).timestamp()
    with contextlib.suppress(ValueError):
        return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    raise ValueError(f"unsupported schedule time: {value}")


def iter_rtsp_frames(reader: RtspFfmpegFrameReader, timeout_s: float, start_time: Any = None, end_time: Any = None) -> Iterator[np.ndarray]:
    start_ts = parse_schedule_time(start_time)
    end_ts = parse_schedule_time(end_time)
    now = time.time()
    if start_ts is not None and start_ts > now:
        prewarm_s = 20.0
        wait_s = max(0.0, start_ts - now - prewarm_s)
        if wait_s > 0:
            logger.info("[RTSPRealtime] wait %.1fs until prewarm", wait_s)
            time.sleep(wait_s)
        logger.info("[RTSPRealtime] prewarm until start, discard buffered frames for %.1fs", max(0.0, start_ts - time.time()))
        # 提前建立输入连接并持续消费上游帧，预热期间不进入算法、录像和计数。
        # 这样正式开始时读取的是接近实时的最新帧，而不是追赶 SRS 缓存。
        while time.time() < start_ts:
            reader.read(timeout_s=min(max(0.05, timeout_s), max(0.05, start_ts - time.time())))
    if end_ts is not None and end_ts <= time.time():
        logger.warning("[RTSPRealtime] endTime already passed, skip stream")
        return
    logger.info("[RTSPRealtime] started url=%s", reader.stream_url)
    while True:
        if end_ts is not None and time.time() >= end_ts:
            logger.info("[RTSPRealtime] endTime reached, stopping")
            break
        frame = reader.read(timeout_s=timeout_s)
        if frame is None:
            continue
        yield frame


def iter_video_frames(video_path: Path) -> Iterator[np.ndarray]:
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        raise PipelineError(f"failed to open video source: {video_path}")
    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            yield frame
    finally:
        cap.release()


def run_realtime_stream(
    source: str | Path,
    *,
    cfg: RealtimeStreamConfig | None = None,
    on_frame: Callable[[RealtimeFrameResult, np.ndarray | None], None] | None = None,
    engine_config: dict | None = None,
) -> RealtimeStreamResult:
    """Run low-latency realtime counting on an RTSP URL or local video-like source.

    This function is service-independent. The service layer can wrap ``on_frame``
    to push WebSocket messages, progress updates, or platform callbacks.
    """

    cfg = cfg or RealtimeStreamConfig()
    source_text = str(source)
    is_rtsp = source_text.lower().startswith(("rtsp://", "rtmp://", "http://", "https://"))
    reader = None
    if is_rtsp:
        reader = RtspFfmpegFrameReader(
            source_text,
            cfg.decode_width,
            cfg.decode_height,
            vf=cfg.ffmpeg_vf,
            rtsp_transport=cfg.rtsp_transport,
        )
        frames = iter_rtsp_frames(reader, cfg.read_timeout_s, cfg.start_time, cfg.end_time)
    else:
        frames = iter_video_frames(Path(source))

    output_path = Path(cfg.output_path) if cfg.output_path else Path()
    writer_proc = None
    writer_log = None
    write_q: queue.Queue | None = None
    writer_thread: threading.Thread | None = None
    writer_error: list[BaseException] = []
    profile: dict[str, Any] = {
        "reader_frames": 0,
        "processed_frames": 0,
        "writer_frames": 0,
        "reader_put_wait_ms": 0.0,
        "frame_get_wait_ms": 0.0,
        "resize_ms": 0.0,
        "engine_ms": 0.0,
        "writer_put_wait_ms": 0.0,
        "writer_write_ms": 0.0,
        "frame_q_size": 0,
        "writer_q_size": 0,
    }
    profile_lock = threading.Lock()

    def add_profile(key: str, value: float) -> None:
        with profile_lock:
            profile[key] = float(profile.get(key, 0.0) or 0.0) + float(value)

    def set_profile(**kwargs: Any) -> None:
        with profile_lock:
            profile.update(kwargs)

    def snapshot_profile() -> dict[str, Any]:
        with profile_lock:
            return dict(profile)

    def writer_worker() -> None:
        nonlocal writer_proc, writer_log
        assert write_q is not None
        try:
            if cfg.save_video and not cfg.output_path:
                raise PipelineError("output_path is required when save_video=True")
            output_path.parent.mkdir(parents=True, exist_ok=True)
            codec = cfg.record_codec or "libx264"
            base_cmd = [
                "ffmpeg",
                "-hide_banner",
                "-loglevel",
                "error",
                "-f",
                "rawvideo",
                "-pix_fmt",
                "bgr24",
                "-s",
                f"{cfg.decode_width}x{cfg.decode_height}",
                "-r",
                f"{cfg.fps:g}",
                "-i",
                "pipe:0",
                "-an",
                "-c:v",
                codec,
            ]
            if cfg.record_stream_output:
                # Emit frames promptly; long encoder buffering can trip SRS's publish timeout.
                base_cmd.extend(["-bf", "0"])
                if codec == "libx264":
                    base_cmd.extend(["-tune", "zerolatency"])
            if codec == "h264_nvenc":
                base_cmd.extend(["-preset", cfg.record_preset, "-cq", str(cfg.record_crf), "-profile:v", "main", "-forced-idr", "1"])
            else:
                base_cmd.extend(["-preset", cfg.record_preset, "-crf", str(cfg.record_crf), "-profile:v", "main"])
            base_cmd.extend(["-g", str(max(1, int(cfg.fps * 2))), "-pix_fmt", "yuv420p"])
            segment_index = 0
            def close_writer() -> None:
                nonlocal writer_proc, writer_log
                if writer_proc is None:
                    return
                if writer_proc.stdin:
                    writer_proc.stdin.close()
                writer_proc.wait()
                returncode = writer_proc.returncode
                writer_log.seek(0, 2)
                writer_log.seek(max(0, writer_log.tell() - 8192))
                stderr = writer_log.read().decode(errors="replace")
                writer_log.close()
                writer_log = None
                writer_proc = None
                if returncode != 0:
                    raise PipelineError(f"ffmpeg writer failed with code {returncode}: {stderr}")
                if stderr:
                    logger.warning("realtime writer diagnostics: %s", stderr)
            def open_writer() -> None:
                nonlocal writer_proc, writer_log, segment_index
                segment_index += 1
                segment_path = output_path if segment_index == 1 else output_path.with_name(f"{output_path.stem}_segment_{segment_index:03d}{output_path.suffix}")
                cmd = list(base_cmd)
                cmd.extend(realtime_writer_outputs(segment_path if cfg.save_video else None, cfg.record_stream_output, cfg.record_stream_format))
                # Recovery diagnostics must not fill a stderr pipe and stall recording.
                writer_log = tempfile.TemporaryFile()
                writer_proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=writer_log, bufsize=0)
                if writer_proc.stdin is None:
                    raise PipelineError(f"failed to open ffmpeg writer: {segment_path}")
                set_profile(record_codec=codec, record_stream_output=cfg.record_stream_output, segment_count=segment_index)
            while True:
                item = write_q.get()
                if item is None:
                    close_writer()
                    break
                if isinstance(item, str) and item == "close":
                    close_writer()
                    continue
                frame = item
                if writer_proc is None:
                    open_writer()
                if frame.shape[1] != cfg.decode_width or frame.shape[0] != cfg.decode_height:
                    frame = resize_full_frame_to_size(frame, cfg.decode_width, cfg.decode_height)
                t_write = time.perf_counter()
                writer_proc.stdin.write(np.ascontiguousarray(frame).tobytes())
                add_profile("writer_write_ms", (time.perf_counter() - t_write) * 1000.0)
                set_profile(writer_frames=int(snapshot_profile().get("writer_frames", 0) or 0) + 1, writer_q_size=write_q.qsize())
        except BaseException as exc:
            writer_error.append(exc)
            set_profile(writer_error=repr(exc))

    if cfg.save_video or cfg.record_stream_output:
        write_q = queue.Queue(maxsize=max(1, int(cfg.writer_queue_size)))
        writer_thread = threading.Thread(target=writer_worker, name="RealtimeVideoWriter", daemon=True)
        writer_thread.start()

    def enqueue_video(item: Any) -> None:
        assert write_q is not None
        while True:
            if writer_error:
                raise PipelineError(f"realtime writer failed: {writer_error[0]}")
            try:
                write_q.put(item, timeout=0.2)
                return
            except queue.Full:
                continue

    from aisle_count.engine import CountingEngine

    engine = CountingEngine(config={"fps": cfg.fps, **(engine_config or {})})
    engine.initialize()

    frame_q: queue.Queue = queue.Queue(maxsize=max(1, int(cfg.frame_queue_size)))
    reader_error: list[BaseException] = []

    def reader_worker() -> None:
        try:
            last_read = time.perf_counter()
            for idx, frame in enumerate(frames, start=1):
                now = time.perf_counter()
                add_profile("reader_gap_ms", (now - last_read) * 1000.0)
                last_read = now
                t_put = time.perf_counter()
                frame_q.put((idx, frame))
                add_profile("reader_put_wait_ms", (time.perf_counter() - t_put) * 1000.0)
                set_profile(reader_frames=idx, frame_q_size=frame_q.qsize())
                if cfg.max_frames > 0 and idx >= cfg.max_frames:
                    break
        except BaseException as exc:
            reader_error.append(exc)
            set_profile(reader_error=repr(exc))
        finally:
            frame_q.put(None)

    reader_thread = threading.Thread(target=reader_worker, name="RealtimeFrameReader", daemon=True)
    reader_thread.start()

    frame_idx = 0
    started = time.perf_counter()
    first_processed_at: float | None = None
    detection_grace_left = 0
    try:
        while True:
            t_get = time.perf_counter()
            item = frame_q.get()
            add_profile("frame_get_wait_ms", (time.perf_counter() - t_get) * 1000.0)
            if item is None:
                break
            frame_idx, frame = item
            if first_processed_at is None:
                first_processed_at = time.perf_counter()
            if frame.shape[1] != cfg.decode_width or frame.shape[0] != cfg.decode_height:
                t_resize = time.perf_counter()
                frame = resize_full_frame_to_size(frame, cfg.decode_width, cfg.decode_height)
                add_profile("resize_ms", (time.perf_counter() - t_resize) * 1000.0)
            t_engine = time.perf_counter()
            canvas, stats, _ = engine.process_frame(frame, skip_draw=write_q is None)
            add_profile("engine_ms", (time.perf_counter() - t_engine) * 1000.0)
            engine_profile = engine.get_last_profile()
            current_profile = snapshot_profile()
            current_profile.update(engine_profile)
            current_profile.update({
                "frame_q_size": frame_q.qsize(),
                "frame_q_maxsize": frame_q.maxsize,
                "writer_q_size": write_q.qsize() if write_q is not None else 0,
                "writer_q_maxsize": write_q.maxsize if write_q is not None else 0,
            })
            result = RealtimeFrameResult(
                frame_idx=frame_idx,
                stats=stats,
                elapsed_s=time.perf_counter() - started,
                profile=current_profile,
            )
            if on_frame is not None:
                on_frame(result, canvas if write_q is not None else None)
            if write_q is not None:
                if cfg.record_only_on_detection:
                    detected = int(stats.total_tracked or 0) > 0
                    if detected:
                        detection_grace_left = max(0, int(cfg.record_detection_grace_frames))
                    elif detection_grace_left > 0:
                        detection_grace_left -= 1
                    if not detected and detection_grace_left <= 0:
                        if snapshot_profile().get("recording_active", False):
                            enqueue_video("close")
                        set_profile(recording_active=False)
                        continue
                    set_profile(recording_active=True)
                t_put = time.perf_counter()
                enqueue_video(canvas)
                add_profile("writer_put_wait_ms", (time.perf_counter() - t_put) * 1000.0)
                set_profile(writer_q_size=write_q.qsize())
            set_profile(processed_frames=frame_idx, frame_q_size=frame_q.qsize())
            if cfg.log_every > 0 and frame_idx % cfg.log_every == 0:
                elapsed = max(time.perf_counter() - started, 1e-6)
                active_elapsed = max(time.perf_counter() - (first_processed_at or started), 1e-6)
                snap = snapshot_profile()
                denom = max(1, frame_idx)
                logger.info(
                    "[RealtimePipeline] frames=%s active_fps=%.1f wall_fps=%.1f forward=%s backward=%s net=%s "
                    "frame_q=%s/%s writer_q=%s/%s reader_put_ms=%.1f get_wait_ms=%.1f "
                    "resize_ms=%.1f engine_ms=%.1f writer_put_ms=%.1f writer_write_ms=%.1f stream=%s",
                    frame_idx,
                    frame_idx / active_elapsed,
                    frame_idx / elapsed,
                    stats.forward_count,
                    stats.backward_count,
                    stats.net_count,
                    frame_q.qsize(),
                    frame_q.maxsize,
                    write_q.qsize() if write_q is not None else 0,
                    write_q.maxsize if write_q is not None else 0,
                    float(snap.get("reader_put_wait_ms", 0.0)) / denom,
                    float(snap.get("frame_get_wait_ms", 0.0)) / denom,
                    float(snap.get("resize_ms", 0.0)) / denom,
                    float(snap.get("engine_ms", 0.0)) / denom,
                    float(snap.get("writer_put_wait_ms", 0.0)) / denom,
                    float(snap.get("writer_write_ms", 0.0)) / max(1, int(snap.get("writer_frames", 0) or 0)),
                    bool(cfg.record_stream_output),
                )
    finally:
        if reader_thread.is_alive():
            reader_thread.join(timeout=2.0)
        if write_q is not None:
            while writer_thread is not None and writer_thread.is_alive():
                try:
                    write_q.put(None, timeout=0.2)
                    break
                except queue.Full:
                    continue
        if writer_thread is not None:
            writer_thread.join(timeout=30.0)
        if writer_proc is not None and writer_proc.poll() is None:
            with contextlib.suppress(Exception):
                writer_proc.kill()
                writer_proc.wait()
        if writer_log is not None:
            writer_log.close()
        if reader is not None:
            reader.close()
        stats = engine.get_stats()
        engine.close()

    if reader_error:
        raise PipelineError(f"realtime reader failed: {reader_error[0]}")
    if writer_error:
        raise PipelineError(f"realtime writer failed: {writer_error[0]}")

    elapsed_s = time.perf_counter() - started
    final_profile = snapshot_profile()
    final_profile["elapsed_s"] = elapsed_s
    final_profile["active_elapsed_s"] = time.perf_counter() - first_processed_at if first_processed_at is not None else 0.0
    final_profile["wall_fps"] = frame_idx / max(elapsed_s, 1e-6)
    final_profile["final_fps"] = frame_idx / max(float(final_profile.get("active_elapsed_s", 0.0) or 0.0), 1e-6)
    return RealtimeStreamResult(
        source=source_text,
        output_video=str(output_path) if cfg.save_video else "",
        frames=frame_idx,
        elapsed_s=elapsed_s,
        stats=stats,
        stream_output=cfg.record_stream_output,
        stream_play_url=infer_stream_play_url(cfg.record_stream_output, cfg.record_stream_play_url),
        pipeline_profile=final_profile,
    )


def result_to_dict(result: RealtimeStreamResult) -> dict:
    row = asdict(result)
    row["stats"] = asdict(result.stats)
    return row
