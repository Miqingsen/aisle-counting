# -*- coding: utf-8 -*-
"""Shared video-counting pipeline for realtime streams and history videos."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import queue
import select
import subprocess
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from statistics import mean
from typing import Any, Callable, Optional

import cv2
import numpy as np

from service.core.config import settings
from service.core.logger import get_logger
from service.core.url_builder import build_video_url, infer_stream_play_url
from service.engine.detection_engine import DetectionEngine

logger = get_logger("video_count_pipeline")
_RENDER_REF_LOCK = threading.Lock()


def tee_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("|", "\\|")


class PersistentFfmpegDecoder:
    """Long-lived ffmpeg H.264/H.265 Annex-B decoder that outputs BGR frames."""

    def __init__(
        self,
        width: int,
        height: int,
        timeout_s: float = 0.05,
        vf: str = "",
        input_format: str = "h264",
    ) -> None:
        self.width = int(width)
        self.height = int(height)
        self.timeout_s = float(timeout_s)
        self.vf = vf or ""
        self.input_format = input_format or "h264"
        self.frame_size = self.width * self.height * 3
        self.proc: subprocess.Popen | None = None
        self.stdout_fd: int | None = None
        self.output_buffer = bytearray()

    def start(self) -> None:
        cmd = [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-probesize",
            "32",
            "-analyzeduration",
            "0",
            "-fflags",
            "nobuffer",
            "-flags",
            "low_delay",
            "-f",
            self.input_format,
            "-i",
            "pipe:0",
            "-an",
        ]
        if self.vf:
            cmd.extend(["-vf", self.vf])
        cmd.extend(["-f", "rawvideo", "-pix_fmt", "bgr24", "pipe:1"])
        self.proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            bufsize=0,
        )
        if self.proc.stdout is None or self.proc.stdin is None:
            raise RuntimeError("failed to open ffmpeg decoder pipes")
        self.stdout_fd = self.proc.stdout.fileno()
        os.set_blocking(self.stdout_fd, False)

    def decode(self, payload: bytes) -> np.ndarray | None:
        if self.proc is None:
            self.start()
        assert self.proc is not None
        assert self.proc.stdin is not None
        if self.proc.poll() is not None:
            raise RuntimeError(f"ffmpeg decoder exited with code {self.proc.returncode}")
        self.proc.stdin.write(payload)
        self.proc.stdin.flush()
        data = self._read_next_frame()
        if data is None:
            return None
        return np.frombuffer(data, np.uint8).reshape((self.height, self.width, 3))

    def _read_next_frame(self) -> bytes | None:
        assert self.stdout_fd is not None
        deadline = time.perf_counter() + self.timeout_s
        while len(self.output_buffer) < self.frame_size:
            remaining = deadline - time.perf_counter()
            if remaining <= 0:
                return None
            readable, _, _ = select.select([self.stdout_fd], [], [], min(remaining, 0.01))
            if not readable:
                continue
            try:
                chunk = os.read(self.stdout_fd, max(self.frame_size - len(self.output_buffer), 65536))
            except BlockingIOError:
                continue
            if not chunk:
                return None
            self.output_buffer.extend(chunk)
        frame = bytes(self.output_buffer[: self.frame_size])
        del self.output_buffer[: self.frame_size]
        return frame

    def close(self) -> None:
        if self.proc is None:
            return
        if self.proc.stdin is not None:
            with contextlib.suppress(Exception):
                self.proc.stdin.close()
        try:
            self.proc.terminate()
            self.proc.wait(timeout=2.0)
        except (subprocess.SubprocessError, OSError) as exc:
            logger.debug(f"ffmpeg decoder graceful close failed, killing process: {exc}")
            self.proc.kill()
            self.proc.wait()
        self.proc = None
        self.stdout_fd = None
        self.output_buffer.clear()


class StageTimer:
    def __init__(self) -> None:
        self.values: dict[str, list[float]] = {}
        self.last_offsets: dict[str, int] = {}
        self.lock = threading.Lock()

    def add(self, name: str, ms: float) -> None:
        with self.lock:
            self.values.setdefault(name, []).append(float(ms))

    def recent_summary(self) -> dict[str, float]:
        rows: dict[str, float] = {}
        with self.lock:
            for name, values in self.values.items():
                offset = self.last_offsets.get(name, 0)
                recent = values[offset:]
                self.last_offsets[name] = len(values)
                if recent:
                    rows[name] = mean(recent)
        return rows

    def summary(self) -> dict[str, dict[str, float]]:
        out: dict[str, dict[str, float]] = {}
        with self.lock:
            items = [(name, list(values)) for name, values in self.values.items()]
        for name, values in items:
            if not values:
                continue
            ordered = sorted(values)
            p95 = ordered[min(len(ordered) - 1, int(len(ordered) * 0.95))]
            out[name] = {
                "avg": mean(values),
                "p95": p95,
                "min": min(values),
                "max": max(values),
            }
        return out


@dataclass
class OptimizedPipelineConfig:
    mode: str
    decoder: str = "ffmpeg"
    decode_width: int = 1280
    decode_height: int = 1280
    ffmpeg_vf: str = "crop=1440:1440:560:0,scale=1280:1280"
    decode_timeout: float = 0.05
    decode_batch_size: int = 1
    pre_workers: int = 1
    decode_workers: int = 1
    pre_executor_workers: int = 1
    pre_batch_size: int = 1
    infer_batch_size: int = 8
    parallel_dispatch_batch_size: int = 8
    parallel_infer_engines: int = 2
    record_render_workers: int = 1
    decode_queue_size: int = 16
    pre_queue_size: int = 32
    result_queue_size: int = 16
    record_queue_size: int = 32
    output_mode: str = "standard"
    need_video: bool = True
    need_record: bool = True
    jpeg_quality: int = 70
    low_freq_interval: int = 5
    fps: float = 25.0
    ffmpeg_record_writer: bool = True
    record_draw_in_writer: bool = True
    record_codec: str = "libx264"
    record_preset: str = "veryfast"
    record_crf: int = 23
    record_stream_output: str = ""
    record_stream_format: str = "flv"
    record_stream_play_url: str = ""
    log_every: int = 100
    max_frames: int = 0


def realtime_config(service) -> OptimizedPipelineConfig:
    return OptimizedPipelineConfig(
        mode="realtime",
        decoder=getattr(service, "_realtime_decoder", settings.REALTIME_DECODER),
        decode_width=settings.REALTIME_DECODE_WIDTH,
        decode_height=settings.REALTIME_DECODE_HEIGHT,
        ffmpeg_vf=settings.REALTIME_FFMPEG_VF,
        decode_timeout=settings.REALTIME_DECODE_TIMEOUT,
        decode_batch_size=settings.REALTIME_DECODE_BATCH_SIZE,
        pre_workers=settings.REALTIME_PREPROCESS_WORKERS,
        decode_workers=1,
        pre_executor_workers=settings.REALTIME_PREPROCESS_EXECUTOR_WORKERS,
        pre_batch_size=settings.REALTIME_PREPROCESS_BATCH_SIZE,
        infer_batch_size=settings.REALTIME_BATCH_SIZE,
        parallel_dispatch_batch_size=settings.REALTIME_BATCH_SIZE,
        parallel_infer_engines=settings.REALTIME_PARALLEL_INFER_ENGINES,
        record_render_workers=1,
        decode_queue_size=settings.REALTIME_RECV_QUEUE_SIZE,
        pre_queue_size=settings.REALTIME_PREPROCESS_QUEUE_SIZE,
        result_queue_size=settings.REALTIME_RESULT_QUEUE_SIZE,
        record_queue_size=settings.REALTIME_RECORD_QUEUE_SIZE,
        output_mode=getattr(service, "_output_mode", settings.REALTIME_OUTPUT_MODE),
        need_video=getattr(service, "_need_video", settings.REALTIME_NEED_VIDEO),
        need_record=getattr(service, "_need_record", settings.REALTIME_NEED_RECORD),
        jpeg_quality=settings.REALTIME_JPEG_QUALITY,
        low_freq_interval=settings.REALTIME_LOW_FREQ_INTERVAL,
        fps=settings.VIDEO_RECORD_FPS,
        ffmpeg_record_writer=settings.REALTIME_FFMPEG_RECORD_WRITER,
        record_draw_in_writer=settings.REALTIME_RECORD_DRAW_IN_WRITER,
        record_codec=settings.REALTIME_RECORD_CODEC,
        record_preset=settings.REALTIME_RECORD_PRESET,
        record_crf=settings.REALTIME_RECORD_CRF,
        record_stream_output=getattr(service, "_record_stream_output", settings.REALTIME_RECORD_STREAM_OUTPUT),
        record_stream_format=getattr(service, "_record_stream_format", settings.REALTIME_RECORD_STREAM_FORMAT),
        record_stream_play_url=getattr(service, "_record_stream_play_url", settings.REALTIME_RECORD_STREAM_PLAY_URL),
        log_every=settings.REALTIME_PERF_LOG_EVERY_N,
    )


def history_config(service, fps: float = 25.0, max_frames: int = 0) -> OptimizedPipelineConfig:
    history_reader_backend = getattr(settings, "HISTORY_READER_BACKEND", "pyav")
    return OptimizedPipelineConfig(
        mode="history",
        decoder=history_reader_backend,
        decode_width=settings.REALTIME_DECODE_WIDTH,
        decode_height=settings.REALTIME_DECODE_HEIGHT,
        decode_batch_size=getattr(settings, "HISTORY_DECODE_BATCH_SIZE", settings.HISTORY_INFERENCE_BATCH_SIZE),
        pre_workers=getattr(settings, "HISTORY_PREPROCESS_WORKERS", 2),
        decode_workers=getattr(settings, "HISTORY_DECODE_WORKERS", 2),
        pre_executor_workers=getattr(settings, "HISTORY_PREPROCESS_EXECUTOR_WORKERS", 2),
        pre_batch_size=getattr(settings, "HISTORY_PREPROCESS_BATCH_SIZE", 1),
        infer_batch_size=settings.HISTORY_INFERENCE_BATCH_SIZE,
        parallel_dispatch_batch_size=settings.HISTORY_INFERENCE_BATCH_SIZE,
        parallel_infer_engines=settings.HISTORY_PARALLEL_INFER_ENGINES,
        record_render_workers=getattr(settings, "HISTORY_RECORD_RENDER_WORKERS", 2),
        decode_queue_size=getattr(settings, "HISTORY_DECODE_QUEUE_MAXSIZE", 32),
        pre_queue_size=settings.HISTORY_PREPROCESS_QUEUE_MAXSIZE,
        result_queue_size=settings.HISTORY_RESULT_QUEUE_MAXSIZE,
        record_queue_size=settings.HISTORY_WRITER_QUEUE_MAXSIZE,
        output_mode="standard",
        need_video=False,
        need_record=bool(service.need_video),
        jpeg_quality=settings.REALTIME_JPEG_QUALITY,
        fps=settings.VIDEO_RECORD_FPS,
        ffmpeg_record_writer=settings.HISTORY_FFMPEG_RECORD_WRITER,
        record_draw_in_writer=settings.HISTORY_RECORD_DRAW_IN_WRITER,
        record_codec=settings.HISTORY_RECORD_CODEC,
        record_preset=settings.HISTORY_RECORD_PRESET,
        record_crf=settings.HISTORY_RECORD_CRF,
        log_every=settings.HISTORY_PROFILE_LOG_EVERY,
        max_frames=max_frames,
    )


def prepare_preprocessed_batch(service, frames: list[np.ndarray]):
    engine = service.detection_engine
    if engine is None or engine.yolo_detector is None:
        raise RuntimeError("detection engine is not initialized")
    prepared_frames = []
    crop_resize_ms = 0.0
    for frame in frames:
        if frame.shape[1] != settings.REALTIME_DECODE_WIDTH or frame.shape[0] != settings.REALTIME_DECODE_HEIGHT:
            t0 = time.perf_counter()
            frame, _ = center_crop_to_size(
                frame,
                settings.REALTIME_DECODE_WIDTH,
                settings.REALTIME_DECODE_HEIGHT,
            )
            crop_resize_ms += (time.perf_counter() - t0) * 1000.0
        prepared_frames.append(frame)
    batch_tensor, metas, pre_profile_sum = engine.yolo_detector.preprocess_batch(
        prepared_frames,
        use_1280=True,
    )
    if crop_resize_ms > 0:
        pre_profile_sum = dict(pre_profile_sum or {})
        pre_profile_sum["crop_resize_ms"] = crop_resize_ms
    return prepared_frames, batch_tensor, metas, pre_profile_sum, True


def timed_prepare_preprocessed_batch(service, frames: list[np.ndarray]):
    t0 = time.perf_counter()
    result = prepare_preprocessed_batch(service, frames)
    return result, (time.perf_counter() - t0) * 1000.0


def center_crop_to_size(frame: np.ndarray, width: int, height: int) -> tuple[np.ndarray, dict[str, Any]]:
    h, w = frame.shape[:2]
    side = min(w, h)
    x_off = (w - side) // 2
    y_off = (h - side) // 2
    cropped = frame[y_off:y_off + side, x_off:x_off + side]
    resized = cv2.resize(cropped, (width, height), interpolation=cv2.INTER_LINEAR)
    return resized, {"orig_shape": (h, w), "x_off": x_off, "y_off": y_off, "crop_side": side}


def render_draw_payload(service, draw_payload: dict[str, Any]) -> np.ndarray:
    ref_override = draw_payload.get("ref_line_points")
    old_ref = None
    if ref_override and service.detection_engine is not None:
        with _RENDER_REF_LOCK:
            old_ref = dict(service.detection_engine.ref_line_points)
            service.detection_engine.ref_line_points = ref_override
            try:
                return service.detection_engine.render_frame(
                    draw_payload["frame"],
                    draw_payload["filtered_result"],
                    draw_payload["forward_count"],
                    draw_payload["backward_count"],
                )
            finally:
                service.detection_engine.ref_line_points = old_ref
    return service.detection_engine.render_frame(
        draw_payload["frame"],
        draw_payload["filtered_result"],
        draw_payload["forward_count"],
        draw_payload["backward_count"],
    )


def expand_record_items(item) -> list:
    if isinstance(item, dict) and item.get("type") == "record_batch":
        return item.get("items") or []
    return [item]


def render_record_item(service, item) -> np.ndarray:
    if isinstance(item, dict) and "draw_payload" in item:
        return render_draw_payload(service, item["draw_payload"])
    return item


def ffmpeg_record_thread_worker(
    cfg: OptimizedPipelineConfig,
    service,
    record_q: queue.Queue,
    timers: StageTimer,
    counters: dict[str, Any],
) -> None:
    proc = None
    render_pool = None
    try:
        first_item = record_q.get()
        if first_item is None:
            return
        pending_items = expand_record_items(first_item)
        if not pending_items:
            return

        render_workers = max(1, int(cfg.record_render_workers or 1))
        if render_workers > 1:
            render_pool = ThreadPoolExecutor(max_workers=render_workers, thread_name_prefix="RecordRender")
        counters["record_render_workers"] = render_workers

        def timed_render(item):
            t0 = time.perf_counter()
            frame = render_record_item(service, item)
            timers.add("record_render", (time.perf_counter() - t0) * 1000.0)
            return frame

        first_frame = timed_render(pending_items[0])

        height, width = first_frame.shape[:2]
        counters["record_output_width"] = width
        counters["record_output_height"] = height
        output_dir = Path(settings.VIDEO_OUTPUT_DIR)
        output_dir.mkdir(parents=True, exist_ok=True)
        timestamp = time.strftime("%Y%m%d_%H%M%S")
        owner_id = getattr(service, "stream_id", getattr(service, "task_id", "optimized"))
        output_path = output_dir / f"{owner_id}_{timestamp}_ffmpeg_record.mp4"
        counters["ffmpeg_record_output"] = str(output_path)
        if cfg.record_stream_output:
            counters["ffmpeg_record_stream_output"] = cfg.record_stream_output
            play_url = infer_stream_play_url(cfg.record_stream_output, cfg.record_stream_play_url)
            if play_url:
                counters["ffmpeg_record_stream_play_url"] = play_url

        cmd = [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "bgr24",
            "-s",
            f"{width}x{height}",
            "-r",
            f"{cfg.fps:g}",
            "-i",
            "pipe:0",
            "-an",
            "-c:v",
            cfg.record_codec,
        ]
        if cfg.record_codec == "h264_nvenc":
            cmd.extend([
                "-preset",
                cfg.record_preset,
                "-cq",
                str(cfg.record_crf),
                "-profile:v",
                "main",
                "-forced-idr",
                "1",
                "-g",
                str(max(1, int(cfg.fps * 2))),
            ])
        else:
            cmd.extend([
                "-preset",
                cfg.record_preset,
                "-crf",
                str(cfg.record_crf),
                "-profile:v",
                "main",
                "-g",
                str(max(1, int(cfg.fps * 2))),
            ])
        cmd.extend(["-pix_fmt", "yuv420p"])
        if cfg.record_stream_output:
            cmd.extend(["-flags", "+global_header"])
            tee_outputs = [
                f"[f=mp4:movflags=+faststart:onfail=ignore]{tee_escape(str(output_path))}",
                f"[f={cfg.record_stream_format}:onfail=ignore]{tee_escape(cfg.record_stream_output)}",
            ]
            cmd.extend(["-map", "0:v", "-f", "tee", "|".join(tee_outputs)])
        else:
            cmd.extend(["-movflags", "+faststart", "-y", str(output_path)])

        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            bufsize=0,
        )
        if proc.stdin is None:
            raise RuntimeError("failed to open ffmpeg record stdin")

        class ImmediateFuture:
            def __init__(self, value):
                self.value = value

            def result(self):
                return self.value

        def submit_render(item):
            if render_pool is not None:
                return render_pool.submit(timed_render, item)
            return ImmediateFuture(timed_render(item))

        def submit_items(items, pending):
            for one_item in items:
                pending.append(submit_render(one_item))

        def write_frame(frame):
            t0 = time.perf_counter()
            if frame.shape[0] != height or frame.shape[1] != width:
                frame = cv2.resize(frame, (width, height))
            proc.stdin.write(np.ascontiguousarray(frame).tobytes())
            timers.add("record_ffmpeg_write", (time.perf_counter() - t0) * 1000.0)
            counters["record_queued_frames"] = counters.get("record_queued_frames", 0) + 1

        write_frame(first_frame)
        pending = deque()
        submit_items(pending_items[1:], pending)
        end_seen = False
        prefetch_limit = max(1, render_workers * 4)

        while True:
            while not end_seen and len(pending) < prefetch_limit:
                try:
                    item = record_q.get(block=not pending, timeout=0.05 if pending else None)
                except queue.Empty:
                    break
                if item is None:
                    end_seen = True
                    break
                submit_items(expand_record_items(item), pending)

            if pending:
                counters["record_render_pending"] = len(pending)
                frame = pending.popleft().result()
                write_frame(frame)
                continue

            if end_seen:
                break

        t0 = time.perf_counter()
        proc.stdin.close()
        stderr = proc.stderr.read() if proc.stderr is not None else b""
        proc.wait()
        timers.add("record_ffmpeg_close", (time.perf_counter() - t0) * 1000.0)
        if proc.returncode != 0:
            raise RuntimeError(
                f"ffmpeg record failed with code {proc.returncode}: "
                f"{stderr.decode(errors='replace') if stderr else ''}"
            )

        url = build_video_url(output_path.name)
        counters["ffmpeg_record_url"] = url
        if hasattr(service, "video_urls"):
            service.video_urls.append(url)
        if hasattr(service, "output_video_path"):
            service.output_video_path = output_path
    except Exception as e:
        counters["record_worker_error"] = repr(e)
        logger.error(f"optimized ffmpeg record worker failed: {e}", exc_info=True)
        raise
    finally:
        counters["record_worker_done"] = 1
        if render_pool is not None:
            render_pool.shutdown(wait=True, cancel_futures=True)
        if proc is not None and proc.poll() is None:
            with contextlib.suppress(Exception):
                proc.kill()
                proc.wait()


def pyav_record_thread_worker(
    cfg: OptimizedPipelineConfig,
    service,
    record_q: queue.Queue,
    timers: StageTimer,
    counters: dict[str, Any],
) -> None:
    container = None
    stream = None
    render_pool = None
    try:
        try:
            import av
        except ImportError as exc:
            raise RuntimeError("PyAV is required for history record writer") from exc

        first_item = record_q.get()
        if first_item is None:
            return
        pending_items = expand_record_items(first_item)
        if not pending_items:
            return

        render_workers = max(1, int(cfg.record_render_workers or 1))
        if render_workers > 1:
            render_pool = ThreadPoolExecutor(max_workers=render_workers, thread_name_prefix="RecordRender")
        counters["record_render_workers"] = render_workers

        def timed_render(item):
            t0 = time.perf_counter()
            frame = render_record_item(service, item)
            timers.add("record_render", (time.perf_counter() - t0) * 1000.0)
            return frame

        first_frame = timed_render(pending_items[0])

        height, width = first_frame.shape[:2]
        counters["record_output_width"] = width
        counters["record_output_height"] = height
        output_dir = Path(settings.VIDEO_OUTPUT_DIR)
        output_dir.mkdir(parents=True, exist_ok=True)
        timestamp = time.strftime("%Y%m%d_%H%M%S")
        owner_id = getattr(service, "stream_id", getattr(service, "task_id", "optimized"))
        output_path = output_dir / f"{owner_id}_{timestamp}_pyav_record.mp4"
        counters["pyav_record_output"] = str(output_path)

        record_fps = Fraction(str(cfg.fps)).limit_denominator(1000)
        container = av.open(str(output_path), mode="w")
        stream = container.add_stream(cfg.record_codec, rate=record_fps)
        stream.width = width
        stream.height = height
        stream.pix_fmt = "yuv420p"
        stream.options = {
            "preset": cfg.record_preset,
            "crf": str(cfg.record_crf),
            "profile": "main",
            "g": str(max(1, int(float(cfg.fps) * 2))),
        }

        class ImmediateFuture:
            def __init__(self, value):
                self.value = value

            def result(self):
                return self.value

        def submit_render(item):
            if render_pool is not None:
                return render_pool.submit(timed_render, item)
            return ImmediateFuture(timed_render(item))

        def submit_items(items, pending):
            for one_item in items:
                pending.append(submit_render(one_item))

        def write_frame(frame):
            t0 = time.perf_counter()
            if frame.shape[0] != height or frame.shape[1] != width:
                frame = cv2.resize(frame, (width, height))
            av_frame = av.VideoFrame.from_ndarray(np.ascontiguousarray(frame), format="bgr24")
            for packet in stream.encode(av_frame):
                container.mux(packet)
            timers.add("record_pyav_write", (time.perf_counter() - t0) * 1000.0)
            counters["record_queued_frames"] = counters.get("record_queued_frames", 0) + 1

        write_frame(first_frame)
        pending = deque()
        submit_items(pending_items[1:], pending)
        end_seen = False
        prefetch_limit = max(1, render_workers * 4)

        while True:
            while not end_seen and len(pending) < prefetch_limit:
                try:
                    item = record_q.get(block=not pending, timeout=0.05 if pending else None)
                except queue.Empty:
                    break
                if item is None:
                    end_seen = True
                    break
                submit_items(expand_record_items(item), pending)

            if pending:
                counters["record_render_pending"] = len(pending)
                frame = pending.popleft().result()
                write_frame(frame)
                continue

            if end_seen:
                break

        t0 = time.perf_counter()
        for packet in stream.encode(None):
            container.mux(packet)
        container.close()
        container = None
        stream = None
        timers.add("record_pyav_close", (time.perf_counter() - t0) * 1000.0)

        url = build_video_url(output_path.name)
        counters["pyav_record_url"] = url
        if hasattr(service, "video_urls"):
            service.video_urls.append(url)
        if hasattr(service, "output_video_path"):
            service.output_video_path = output_path
    except Exception as e:
        counters["record_worker_error"] = repr(e)
        logger.error(f"optimized pyav record worker failed: {e}", exc_info=True)
        raise
    finally:
        counters["record_worker_done"] = 1
        if render_pool is not None:
            render_pool.shutdown(wait=True, cancel_futures=True)
        if container is not None:
            with contextlib.suppress(Exception):
                if stream is not None:
                    for packet in stream.encode(None):
                        container.mux(packet)
                container.close()


async def pre_worker(
    cfg: OptimizedPipelineConfig,
    service,
    decode_q: asyncio.Queue,
    pre_q: asyncio.Queue,
    timers: StageTimer,
    counters: dict[str, Any],
    pre_executor: ThreadPoolExecutor | None,
    worker_id: int,
) -> None:
    batch_records: list[dict[str, Any]] = []

    async def flush() -> None:
        nonlocal batch_records
        if not batch_records:
            return
        frames = [record["frame"] for record in batch_records]
        t0 = time.perf_counter()
        loop = asyncio.get_running_loop()
        if cfg.mode == "history":
            prepared_frames, batch_tensor, metas, pre_profile_sum, use_1280 = prepare_preprocessed_batch(
                service,
                frames,
            )
        elif pre_executor is not None:
            pre_result, pre_inner_ms = await loop.run_in_executor(
                pre_executor,
                timed_prepare_preprocessed_batch,
                service,
                frames,
            )
            prepared_frames, batch_tensor, metas, pre_profile_sum, use_1280 = pre_result
        else:
            pre_result, pre_inner_ms = await asyncio.to_thread(
                timed_prepare_preprocessed_batch,
                service,
                frames,
            )
            prepared_frames, batch_tensor, metas, pre_profile_sum, use_1280 = pre_result
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        per_frame = elapsed_ms / max(1, len(batch_records))
        counters["pre_completed"] = counters.get("pre_completed", 0) + len(batch_records)
        timers.add("pre_total", per_frame)
        timers.add("pre_batch_frames", len(batch_records))
        crop_resize_ms = float((pre_profile_sum or {}).get("crop_resize_ms", 0.0) or 0.0)
        if crop_resize_ms > 0:
            timers.add("pre_crop_ms", crop_resize_ms / max(1, len(batch_records)))
        ready_at = time.perf_counter()
        for record in batch_records:
            timers.add("thread_pre", per_frame)
            timers.add("decode_pre_latency", (ready_at - record["thread_started"]) * 1000.0)
        put_t0 = time.perf_counter()
        await pre_q.put(
            {
                "records": batch_records,
                "frames": prepared_frames,
                "batch_tensor": batch_tensor,
                "metas": metas,
                "pre_profile_sum": pre_profile_sum,
                "use_1280": use_1280,
                "pre_ready_at": ready_at,
            }
        )
        timers.add("pre_put", (time.perf_counter() - put_t0) * 1000.0 / max(1, len(batch_records)))
        batch_records = []

    try:
        while True:
            item = await decode_q.get()
            if item is None:
                break
            timers.add("wait_pre_input_q", (time.perf_counter() - item["decode_ready_at"]) * 1000.0)
            batch_records.append(item)
            if len(batch_records) >= max(1, cfg.pre_batch_size):
                await flush()
        await flush()
    finally:
        await pre_q.put({"type": "pre_worker_done", "worker_id": worker_id})


async def pre_order_worker(
    cfg: OptimizedPipelineConfig,
    pre_q: asyncio.Queue,
    ordered_pre_q: asyncio.Queue,
    timers: StageTimer,
) -> None:
    done_workers = 0
    expected_seq = 1
    pending: dict[int, dict[str, Any]] = {}
    total_workers = max(1, cfg.pre_workers)

    def split_item(item: dict[str, Any]) -> list[dict[str, Any]]:
        records = item.get("records") or []
        frames = item.get("frames") or []
        metas = item.get("metas") or []
        if len(records) <= 1:
            return [item]
        batch_tensor = item["batch_tensor"]
        pre_profile_sum = item.get("pre_profile_sum") or {}
        out = []
        for i, record in enumerate(records):
            out.append(
                {
                    "records": [record],
                    "frames": [frames[i]],
                    "batch_tensor": batch_tensor[i:i + 1],
                    "metas": [metas[i]],
                    "pre_profile_sum": {
                        key: float(value) / len(records)
                        for key, value in pre_profile_sum.items()
                        if isinstance(value, (int, float))
                    },
                    "use_1280": item["use_1280"],
                    "pre_ready_at": item["pre_ready_at"],
                }
            )
        return out

    try:
        while True:
            item = await pre_q.get()
            if isinstance(item, dict) and item.get("type") == "pre_worker_done":
                done_workers += 1
                if done_workers >= total_workers:
                    break
                continue
            for single in split_item(item):
                seq = int(single["records"][0]["seq"])
                pending[seq] = single
                while expected_seq in pending:
                    ready = pending.pop(expected_seq)
                    timers.add("wait_pre_order_q", (time.perf_counter() - ready["pre_ready_at"]) * 1000.0)
                    await ordered_pre_q.put(ready)
                    expected_seq += len(ready["records"])
        while pending:
            seq = min(pending)
            ready = pending.pop(seq)
            await ordered_pre_q.put(ready)
            expected_seq = seq + len(ready["records"])
    finally:
        await ordered_pre_q.put(None)


def merge_pre_items(items: list[dict[str, Any]]) -> dict[str, Any]:
    if len(items) == 1:
        return items[0]
    records = []
    frames = []
    metas = []
    tensors = []
    pre_profile_sum: dict[str, float] = {}
    use_1280 = items[0]["use_1280"]
    pre_ready_at = min(float(item["pre_ready_at"]) for item in items)
    for item in items:
        records.extend(item["records"])
        frames.extend(item["frames"])
        metas.extend(item["metas"])
        tensors.append(item["batch_tensor"])
        for key, value in (item.get("pre_profile_sum") or {}).items():
            if isinstance(value, (int, float)):
                pre_profile_sum[key] = pre_profile_sum.get(key, 0.0) + float(value)
    return {
        "records": records,
        "frames": frames,
        "batch_tensor": np.concatenate(tensors, axis=0),
        "metas": metas,
        "pre_profile_sum": pre_profile_sum,
        "use_1280": use_1280,
        "pre_ready_at": pre_ready_at,
    }


def split_preprocessed_item(item: dict[str, Any], max_batch_size: int) -> list[dict[str, Any]]:
    records = item.get("records") or []
    frames = item.get("frames") or []
    batch_size = max(1, int(max_batch_size or 1))
    if len(records) <= batch_size:
        return [item]
    out = []
    for start in range(0, len(records), batch_size):
        end = start + batch_size
        batch_len = len(records[start:end])
        pre_profile_sum = {
            key: float(value) * batch_len / len(records)
            for key, value in (item.get("pre_profile_sum") or {}).items()
            if isinstance(value, (int, float))
        }
        out.append(
            {
                "records": records[start:end],
                "frames": frames[start:end],
                "batch_tensor": item["batch_tensor"][start:end],
                "metas": item["metas"][start:end],
                "pre_profile_sum": pre_profile_sum,
                "use_1280": item["use_1280"],
                "pre_ready_at": item["pre_ready_at"],
            }
        )
    return out


async def collect_infer_batch(cfg: OptimizedPipelineConfig, first_item: dict[str, Any], pre_q: asyncio.Queue):
    items = [first_item]
    saw_end = False
    while len(items) < max(1, cfg.infer_batch_size):
        try:
            item = pre_q.get_nowait()
        except asyncio.QueueEmpty:
            break
        if item is None:
            saw_end = True
            break
        items.append(item)
    return merge_pre_items(items), saw_end


async def process_tracking_item(
    cfg: OptimizedPipelineConfig,
    service,
    item: dict[str, Any],
    result_q: asyncio.Queue,
    timers: StageTimer,
    counters: dict[str, Any],
) -> None:
    records = item["records"]
    frames = item["frames"]
    det_results = item["det_results"]
    batch_profile = item["batch_profile"]
    infer_elapsed_per_frame = item["infer_elapsed_per_frame"]
    frame_count = max(1, len(frames))
    for timer_key, profile_key in {
        "infer_ms": "onnx_ms",
        "det_post_ms": "det_post_ms",
        "filter_ms": "filter_ms",
        "track_ms": "track_ms",
        "draw_ms": "draw_ms",
        "ocr_ms": "ocr_ms",
        "engine_total_ms": "infer_draw_ms",
        "resize_ms": "resize_ms",
        "cvt_ms": "cvt_ms",
        "transpose_ms": "transpose_ms",
        "norm_ms": "norm_ms",
        "blob_ms": "blob_ms",
        "yolo_crop_ms": "crop_ms",
    }.items():
        value = float(batch_profile.get(profile_key, 0.0) or 0.0)
        if value > 0:
            timers.add(timer_key, value / frame_count)

    use_record_draw_payload = cfg.record_draw_in_writer and cfg.need_record and cfg.ffmpeg_record_writer
    should_draw = (cfg.need_video or cfg.need_record) and not use_record_draw_payload
    result_items = []
    for record, frame, detection_result in zip(records, frames, det_results):
        t0 = time.perf_counter()
        processed_frame, stats, _, draw_payload = await service.detection_engine.process_frame_with_detections(
            frame,
            detection_result,
            detector_profile=batch_profile,
            skip_draw=not should_draw,
            update_model_selection=False,
        )
        timers.add("thread_infer_track", infer_elapsed_per_frame + (time.perf_counter() - t0) * 1000.0)
        service.frame_count += 1
        stats.frame_count = service.frame_count
        counters["processed"] = service.frame_count

        receive_ts = record.get("receive_ts") or time.time()
        if getattr(service, "first_frame_time", None) is None:
            service.first_frame_time = receive_ts
        if hasattr(service, "frame_receive_times"):
            service.frame_receive_times.append(receive_ts - service.first_frame_time)
        if hasattr(service, "input_frame_sizes") and len(service.input_frame_sizes) < 1000:
            service.input_frame_sizes.append(record.get("raw_size", 0))
        if hasattr(service, "input_frame_resolutions") and not service.input_frame_resolutions:
            h, w = frame.shape[:2]
            service.input_frame_resolutions.append((w, h))

        progress_task = service.progress_mgr.get_progress(service.task_id)
        progress_every = max(1, int(cfg.log_every or 100))
        if progress_task is not None and (
            service.frame_count == 1 or service.frame_count % progress_every == 0
        ):
            service.progress_mgr.update_progress(
                task_id=service.task_id,
                processed_frames=service.frame_count,
                message=f"已处理{service.frame_count}帧",
            )
        if service.detection_engine.get_occlusion_status():
            if hasattr(service, "_try_save_abnormal_frame"):
                base_frame = processed_frame if processed_frame is not None else frame
                service._try_save_abnormal_frame(base_frame, receive_ts)
            elif len(service.abnormal_frames) < getattr(service, "max_abnormal_frames", 10):
                service.abnormal_frames.append((frame.copy(), f"frame_{service.frame_count}"))

        result_items.append(
            {
                "index": record["index"],
                "processed_frame": processed_frame,
                "draw_payload": draw_payload,
                "stats": stats,
                "raw_size": record.get("raw_size", 0),
            }
        )
    ready_at = time.perf_counter()
    if len(result_items) == 1:
        result_items[0]["result_ready_at"] = ready_at
        await result_q.put(result_items[0])
    else:
        await result_q.put({"type": "result_batch", "items": result_items, "result_ready_at": ready_at})


async def infer_track_worker(
    cfg: OptimizedPipelineConfig,
    service,
    pre_q: asyncio.Queue,
    result_q: asyncio.Queue,
    timers: StageTimer,
    counters: dict[str, Any],
) -> None:
    try:
        while True:
            item = await pre_q.get()
            if item is None:
                break
            item, saw_end = await collect_infer_batch(cfg, item, pre_q)
            timers.add("wait_decode_q", (time.perf_counter() - item["pre_ready_at"]) * 1000.0)
            frames = item["frames"]
            t0 = time.perf_counter()
            det_results, batch_profile = await service.detection_engine.run_detection_batch_preprocessed(
                frames,
                item["batch_tensor"],
                item["metas"],
                item["pre_profile_sum"],
                use_1280=item["use_1280"],
            )
            elapsed_per = (time.perf_counter() - t0) * 1000.0 / max(1, len(frames))
            counters["infer_completed"] = counters.get("infer_completed", 0) + len(frames)
            await process_tracking_item(
                cfg,
                service,
                {
                    "records": item["records"],
                    "frames": frames,
                    "det_results": det_results,
                    "batch_profile": batch_profile,
                    "infer_elapsed_per_frame": elapsed_per,
                },
                result_q,
                timers,
                counters,
            )
            if saw_end:
                break
    finally:
        await result_q.put(None)


async def parallel_infer_dispatch_worker(
    cfg: OptimizedPipelineConfig,
    pre_q: asyncio.Queue,
    infer_input_qs: list[asyncio.Queue],
    counters: dict[str, Any],
) -> None:
    idx = 0
    saw_end = False
    dispatch_batch_size = max(1, int(cfg.parallel_dispatch_batch_size or cfg.infer_batch_size))
    carried_items: list[dict[str, Any]] = []

    try:
        while True:
            items = []
            queued_frames = 0

            while carried_items:
                next_split = carried_items.pop(0)
                split_frames = len(next_split.get("records") or [])
                if items and queued_frames + split_frames > dispatch_batch_size:
                    carried_items.insert(0, next_split)
                    break
                items.append(next_split)
                queued_frames += split_frames

            if not items:
                item = await pre_q.get()
                if item is None:
                    break
                carried_items.extend(split_preprocessed_item(item, dispatch_batch_size))
                continue

            while queued_frames < dispatch_batch_size:
                try:
                    next_item = pre_q.get_nowait()
                except asyncio.QueueEmpty:
                    break
                if next_item is None:
                    saw_end = True
                    break
                next_splits = split_preprocessed_item(next_item, dispatch_batch_size)
                for split_idx, next_split in enumerate(next_splits):
                    split_frames = len(next_split.get("records") or [])
                    if items and queued_frames + split_frames > dispatch_batch_size:
                        carried_items.append(next_split)
                        carried_items.extend(next_splits[split_idx + 1:])
                        break
                    items.append(next_split)
                    queued_frames += split_frames
                if carried_items:
                    break
            counters["dispatch_batches"] = counters.get("dispatch_batches", 0) + 1
            counters["dispatch_frames"] = counters.get("dispatch_frames", 0) + queued_frames
            counters["dispatch_batch_size"] = dispatch_batch_size
            await infer_input_qs[idx % len(infer_input_qs)].put(merge_pre_items(items))
            idx += 1
            if saw_end and not carried_items:
                break
    finally:
        for q in infer_input_qs:
            await q.put(None)


async def parallel_infer_worker(
    worker_id: int,
    engine: DetectionEngine,
    infer_input_q: asyncio.Queue,
    infer_result_q: asyncio.Queue,
    timers: StageTimer,
    counters: dict[str, Any],
) -> None:
    while True:
        item = await infer_input_q.get()
        if item is None:
            await infer_result_q.put({"type": "infer_worker_done", "worker_id": worker_id})
            break
        timers.add("wait_decode_q", (time.perf_counter() - item["pre_ready_at"]) * 1000.0)
        frames = item["frames"]
        t0 = time.perf_counter()
        det_results, batch_profile = await engine.run_detection_batch_preprocessed(
            frames,
            item["batch_tensor"],
            item["metas"],
            item["pre_profile_sum"],
            use_1280=item["use_1280"],
        )
        elapsed_per = (time.perf_counter() - t0) * 1000.0 / max(1, len(frames))
        counters["infer_completed"] = counters.get("infer_completed", 0) + len(frames)
        await infer_result_q.put(
            {
                "seq": int(item["records"][0]["seq"]),
                "records": item["records"],
                "frames": frames,
                "det_results": det_results,
                "batch_profile": batch_profile,
                "infer_elapsed_per_frame": elapsed_per,
                "infer_ready_at": time.perf_counter(),
            }
        )


async def ordered_track_worker(
    cfg: OptimizedPipelineConfig,
    service,
    infer_result_q: asyncio.Queue,
    result_q: asyncio.Queue,
    timers: StageTimer,
    counters: dict[str, Any],
    total_infer_workers: int,
) -> None:
    done_workers = 0
    expected_seq = 1
    pending: dict[int, dict[str, Any]] = {}
    try:
        while done_workers < total_infer_workers:
            item = await infer_result_q.get()
            if isinstance(item, dict) and item.get("type") == "infer_worker_done":
                done_workers += 1
                continue
            pending[int(item["seq"])] = item
            while expected_seq in pending:
                ready = pending.pop(expected_seq)
                await process_tracking_item(cfg, service, ready, result_q, timers, counters)
                expected_seq += len(ready["records"])
        while pending:
            seq = min(pending)
            ready = pending.pop(seq)
            await process_tracking_item(cfg, service, ready, result_q, timers, counters)
            expected_seq = seq + len(ready["records"])
    finally:
        await result_q.put(None)


async def final_worker(
    cfg: OptimizedPipelineConfig,
    service,
    result_q: asyncio.Queue,
    decode_q: asyncio.Queue,
    pre_q: asyncio.Queue,
    record_q,
    timers: StageTimer,
    counters: dict[str, Any],
    send_callback: Optional[Callable[[bytes | None, Any], Any]] = None,
) -> None:
    last_log = time.perf_counter()
    last_log_finalized = 0
    last_log_infer = 0
    last_log_pre = 0
    last_log_decode = 0

    async def put_record_items(record_items: list[Any]) -> None:
        if not record_items:
            return
        if record_q is None:
            for record_item in record_items:
                frame = render_record_item(service, record_item)
                if hasattr(service, "_save_frame_to_buffer"):
                    service._save_frame_to_buffer(frame)
                elif hasattr(service, "frames"):
                    service.frames.append(frame.copy())
            return
        payload = record_items[0] if len(record_items) == 1 else {"type": "record_batch", "items": record_items}
        await asyncio.to_thread(record_q.put, payload)

    try:
        while True:
            item = await result_q.get()
            if item is None:
                break
            result_items = item["items"] if isinstance(item, dict) and item.get("type") == "result_batch" else [item]
            timers.add("wait_result_q", (time.perf_counter() - item["result_ready_at"]) * 1000.0)
            record_items = []
            for result_item in result_items:
                processed_frame = result_item["processed_frame"]
                draw_payload = result_item.get("draw_payload")
                stats = result_item["stats"]
                enc_bytes = None
                want_send = cfg.need_video and (
                    cfg.output_mode == "standard"
                    or (
                        cfg.output_mode == "low_freq"
                        and stats.frame_count % max(1, cfg.low_freq_interval) == 0
                    )
                )
                if want_send:
                    t0 = time.perf_counter()
                    if processed_frame is None and draw_payload is not None:
                        processed_frame = render_draw_payload(service, draw_payload)
                    if processed_frame is not None:
                        ok, buffer = cv2.imencode(
                            ".jpg",
                            processed_frame,
                            [cv2.IMWRITE_JPEG_QUALITY, cfg.jpeg_quality],
                        )
                        if ok:
                            enc_bytes = buffer.tobytes()
                            counters["encoded_frames"] = counters.get("encoded_frames", 0) + 1
                            counters["encoded_bytes"] = counters.get("encoded_bytes", 0) + len(enc_bytes)
                    timers.add("jpeg_encode", (time.perf_counter() - t0) * 1000.0)

                if send_callback is not None:
                    result = send_callback(enc_bytes, stats)
                    if asyncio.iscoroutine(result):
                        await result

                if cfg.need_record:
                    if cfg.record_draw_in_writer and draw_payload is not None:
                        record_items.append({"index": result_item["index"], "draw_payload": draw_payload})
                    elif processed_frame is not None:
                        record_items.append(processed_frame.copy())
                counters["finalized"] = counters.get("finalized", 0) + 1

            if cfg.need_record:
                t0 = time.perf_counter()
                await put_record_items(record_items)
                elapsed = (time.perf_counter() - t0) * 1000.0 / max(1, len(record_items))
                for _ in record_items:
                    timers.add("record_buffer", elapsed)

            if cfg.log_every > 0 and counters.get("finalized", 0) - last_log_finalized >= cfg.log_every:
                now = time.perf_counter()
                window = max(now - last_log, 1e-6)
                delta = counters["finalized"] - last_log_finalized
                infer_completed = int(counters.get("infer_completed", counters.get("processed", 0)) or 0)
                infer_delta = infer_completed - last_log_infer
                pre_completed = int(counters.get("pre_completed", 0) or 0)
                pre_delta = pre_completed - last_log_pre
                decode_completed = int(counters.get("decoded", 0) or 0)
                decode_delta = decode_completed - last_log_decode
                dispatch_batches = int(counters.get("dispatch_batches", 0) or 0)
                dispatch_frames = int(counters.get("dispatch_frames", 0) or 0)
                dispatch_batch_avg = dispatch_frames / dispatch_batches if dispatch_batches > 0 else 0.0
                last_log = now
                last_log_finalized = counters["finalized"]
                last_log_infer = infer_completed
                last_log_pre = pre_completed
                last_log_decode = decode_completed
                recent = timers.recent_summary()
                if hasattr(service, "last_pipeline_profile"):
                    service.last_pipeline_profile.update(recent)
                    service.last_pipeline_profile.update(
                        {
                            "decode_q_size": decode_q.qsize(),
                            "pre_q_size": pre_q.qsize(),
                            "result_q_size": result_q.qsize(),
                            "record_q_size": record_q.qsize() if record_q is not None else 0,
                            "overall_fps": delta / window,
                            "decode_fps": decode_delta / window if decode_delta > 0 else 0.0,
                            "infer_fps": infer_delta / window if infer_delta > 0 else 0.0,
                            "pre_fps": pre_delta / window if pre_delta > 0 else 0.0,
                            "dispatch_batch_avg": dispatch_batch_avg,
                            "record_render_workers": counters.get("record_render_workers", 0),
                            "record_render_pending": counters.get("record_render_pending", 0),
                        }
                    )
                fps_parts = [
                    f"final_fps={delta / window:.1f}",
                    f"decode_fps={decode_delta / window if decode_delta > 0 else 0.0:.1f}",
                    f"pre_fps={pre_delta / window if pre_delta > 0 else 0.0:.1f}",
                    f"infer_fps={infer_delta / window if infer_delta > 0 else 0.0:.1f}",
                ]
                decode_crop_ms = recent.get("decode_crop_resize", 0.0)
                decode_total_ms = recent.get("decode", 0.0) + decode_crop_ms
                ms_parts = [
                    f"decode_ms={recent.get('decode', 0.0):.1f}",
                    f"decode_total_ms={decode_total_ms:.1f}",
                    f"read_ms={recent.get('decode_read', 0.0):.1f}",
                    f"convert_ms={recent.get('decode_convert', 0.0):.1f}",
                    f"decode_put_ms={recent.get('decode_put', 0.0):.1f}",
                    f"pre_ms={recent.get('pre_total', 0.0):.1f}",
                    f"pre_put_ms={recent.get('pre_put', 0.0):.1f}",
                    f"pre_batch={recent.get('pre_batch_frames', 0.0):.1f}",
                    f"wait_pre_input_ms={recent.get('wait_pre_input_q', 0.0):.1f}",
                    f"decode_pre_latency_ms={recent.get('decode_pre_latency', 0.0):.1f}",
                    f"record_render_ms={recent.get('record_render', 0.0):.1f}",
                    f"record_write_ms={recent.get('record_pyav_write', recent.get('record_ffmpeg_write', 0.0)):.1f}",
                ]
                if recent.get("pre_crop_ms", 0.0) > 0:
                    ms_parts.append(f"pre_crop_ms={recent.get('pre_crop_ms', 0.0):.1f}")
                if decode_crop_ms > 0:
                    ms_parts.append(f"decode_crop_ms={decode_crop_ms:.1f}")
                if recent.get("jpeg_encode", 0.0) > 0:
                    ms_parts.append(f"jpeg_ms={recent.get('jpeg_encode', 0.0):.1f}")
                queue_parts = [
                    f"decode_q={decode_q.qsize()}/{cfg.decode_queue_size}",
                    f"pre_q={pre_q.qsize()}/{cfg.pre_queue_size}",
                    f"result_q={result_q.qsize()}/{cfg.result_queue_size}",
                    f"record_q={record_q.qsize() if record_q is not None else 0}/{cfg.record_queue_size if record_q is not None else 0}",
                ]
                logger.info(
                    f"[OptimizedPipeline] mode={cfg.mode} processed={counters.get('processed', 0)} "
                    f"finalized={counters.get('finalized', 0)} "
                    f"{' '.join(fps_parts)} "
                    f"{' '.join(ms_parts)} "
                    f"dispatch_batch_avg={dispatch_batch_avg:.2f} "
                    f"{' '.join(queue_parts)} "
                    f"record_workers={counters.get('record_render_workers', 0)} "
                    f"record_pending={counters.get('record_render_pending', 0)}"
                )
    finally:
        if record_q is not None:
            await asyncio.to_thread(record_q.put, None)


def decode_frame_payload(service, cfg: OptimizedPipelineConfig, ffmpeg_decoder, payload: bytes):
    if cfg.decoder == "ffmpeg" and ffmpeg_decoder is not None:
        return ffmpeg_decoder.decode(payload)
    return service._decode_frame(payload)


async def realtime_receiver_producer(
    cfg: OptimizedPipelineConfig,
    service,
    websocket,
    decode_q: asyncio.Queue,
    control_q: asyncio.Queue,
    timers: StageTimer,
    counters: dict[str, Any],
    ffmpeg_decoder: PersistentFfmpegDecoder | None,
    decode_executor: ThreadPoolExecutor,
) -> None:
    seq = 0
    try:
        while service.is_running:
            try:
                message = await asyncio.wait_for(websocket.receive(), timeout=30.0)
            except asyncio.TimeoutError:
                continue
            service._pipeline_last_message_time = asyncio.get_event_loop().time()
            if message.get("type") == "websocket.disconnect":
                break
            payload = None
            if "text" in message:
                with contextlib.suppress(json.JSONDecodeError):
                    await control_q.put(json.loads(message["text"]))
                continue
            if "bytes" in message:
                raw = message["bytes"]
                if not raw:
                    continue
                try:
                    data = json.loads(raw.decode("utf-8"))
                    if "status" in data or "type" in data:
                        await control_q.put(data)
                        continue
                except (UnicodeDecodeError, json.JSONDecodeError):
                    payload = raw
            if payload is None:
                continue

            thread_started = time.perf_counter()
            receive_ts = time.time()
            loop = asyncio.get_running_loop()
            t0 = time.perf_counter()
            frame = await loop.run_in_executor(
                decode_executor,
                decode_frame_payload,
                service,
                cfg,
                ffmpeg_decoder,
                payload,
            )
            decode_ms = (time.perf_counter() - t0) * 1000.0
            timers.add("decode", decode_ms)
            counters["input"] = counters.get("input", 0) + 1
            if frame is None:
                counters["decode_failed"] = counters.get("decode_failed", 0) + 1
                continue
            seq += 1
            counters["decoded"] = seq
            ready_at = time.perf_counter()
            timers.add("thread_decode", (ready_at - thread_started) * 1000.0)
            await decode_q.put(
                {
                    "seq": seq,
                    "index": seq,
                    "frame": frame,
                    "raw_size": len(payload),
                    "receive_ts": receive_ts,
                    "thread_started": thread_started,
                    "decode_ready_at": ready_at,
                }
            )
    finally:
        for _ in range(max(1, cfg.pre_workers)):
            await decode_q.put(None)
        await control_q.put(None)


async def fused_history_video_producer(
    cfg: OptimizedPipelineConfig,
    service,
    video_path: Path,
    pre_q: asyncio.Queue,
    timers: StageTimer,
    counters: dict[str, Any],
    decode_executor: ThreadPoolExecutor,
) -> None:
    cap = cv2.VideoCapture(str(video_path))

    def read_and_preprocess_batch(seq_start: int):
        batch_records = []
        batch_frames = []
        read_ms_total = 0.0
        while len(batch_frames) < max(1, cfg.decode_batch_size):
            if cfg.max_frames > 0 and seq_start + len(batch_frames) > cfg.max_frames:
                break
            t0 = time.perf_counter()
            ret, frame = cap.read()
            read_ms_total += (time.perf_counter() - t0) * 1000.0
            if not ret or frame is None:
                break
            if frame.shape[1] != cfg.decode_width or frame.shape[0] != cfg.decode_height:
                t_crop = time.perf_counter()
                frame, _ = center_crop_to_size(frame, cfg.decode_width, cfg.decode_height)
                read_ms_total += (time.perf_counter() - t_crop) * 1000.0
            seq = seq_start + len(batch_frames)
            batch_records.append(
                {
                    "seq": seq,
                    "index": seq,
                    "raw_size": int(frame.nbytes),
                    "receive_ts": time.time(),
                    "thread_started": time.perf_counter(),
                    "decode_ready_at": time.perf_counter(),
                }
            )
            batch_frames.append(frame)
        if not batch_frames:
            return None, read_ms_total
        t0 = time.perf_counter()
        batch_tensor, metas, pre_profile_sum, use_1280 = prepare_preprocessed_batch(service, batch_frames)
        pre_ms_total = (time.perf_counter() - t0) * 1000.0
        return {
            "records": batch_records,
            "frames": batch_frames,
            "batch_tensor": batch_tensor,
            "metas": metas,
            "pre_profile_sum": pre_profile_sum,
            "use_1280": use_1280,
            "pre_ready_at": time.perf_counter(),
            "read_ms_total": read_ms_total,
            "pre_ms_total": pre_ms_total,
        }, read_ms_total

    seq = 1
    try:
        if not cap.isOpened():
            raise RuntimeError(f"failed to open local video: {video_path}")
        backend = "unknown"
        with contextlib.suppress(Exception):
            backend = cap.getBackendName()
        logger.info(
            "[OptimizedPipeline] history fused reader backend=%s decode_batch=%s infer_batch=%s",
            backend,
            cfg.decode_batch_size,
            cfg.infer_batch_size,
        )
        loop = asyncio.get_running_loop()
        while True:
            item, read_ms_total = await loop.run_in_executor(decode_executor, read_and_preprocess_batch, seq)
            if item is None:
                if read_ms_total > 0:
                    counters["decode_failed"] = counters.get("decode_failed", 0) + 1
                break
            frame_count = len(item["frames"])
            per_decode = item["read_ms_total"] / max(1, frame_count)
            per_pre = item["pre_ms_total"] / max(1, frame_count)
            counters["input"] = seq + frame_count - 1
            counters["decoded"] = seq + frame_count - 1
            counters["pre_completed"] = counters.get("pre_completed", 0) + frame_count
            timers.add("decode", per_decode)
            timers.add("pre_total", per_pre)
            crop_resize_ms = float((item.get("pre_profile_sum") or {}).get("crop_resize_ms", 0.0) or 0.0)
            if crop_resize_ms > 0:
                timers.add("pre_crop_ms", crop_resize_ms / max(1, frame_count))
            for split_item in split_preprocessed_item(item, cfg.infer_batch_size):
                await pre_q.put(split_item)
            seq += frame_count
            if cfg.max_frames > 0 and seq > cfg.max_frames:
                break
    finally:
        cap.release()
        await pre_q.put(None)


async def history_video_frame_producer(
    cfg: OptimizedPipelineConfig,
    service,
    video_path: Path,
    decode_q: asyncio.Queue,
    timers: StageTimer,
    counters: dict[str, Any],
    decode_executor: ThreadPoolExecutor,
) -> None:
    """Replay-style local MP4 reader: read frames only, then let preprocess workers handle crop/resize."""
    cap = cv2.VideoCapture(str(video_path))
    try:
        if not cap.isOpened():
            raise RuntimeError(f"failed to open local video: {video_path}")
        backend = "unknown"
        with contextlib.suppress(Exception):
            backend = cap.getBackendName()
        logger.info(
            "[OptimizedPipeline] history reader backend=%s pre_workers=%s pre_executor_workers=%s "
            "pre_batch=%s infer_batch=%s parallel_infer=%s",
            backend,
            cfg.pre_workers,
            cfg.pre_executor_workers,
            cfg.pre_batch_size,
            cfg.infer_batch_size,
            cfg.parallel_infer_engines,
        )
        loop = asyncio.get_running_loop()
        seq = 0
        while True:
            if cfg.max_frames > 0 and seq >= cfg.max_frames:
                break
            thread_started = time.perf_counter()
            t0 = time.perf_counter()
            ret, frame = await loop.run_in_executor(decode_executor, cap.read)
            read_ms = (time.perf_counter() - t0) * 1000.0
            timers.add("decode", read_ms)
            if not ret or frame is None:
                break
            if frame.shape[1] != cfg.decode_width or frame.shape[0] != cfg.decode_height:
                t0 = time.perf_counter()
                frame, _ = await loop.run_in_executor(
                    decode_executor,
                    center_crop_to_size,
                    frame,
                    cfg.decode_width,
                    cfg.decode_height,
                )
                timers.add("decode_crop_resize", (time.perf_counter() - t0) * 1000.0)

            seq += 1
            counters["input"] = seq
            counters["decoded"] = seq
            ready_at = time.perf_counter()
            timers.add("thread_decode", (ready_at - thread_started) * 1000.0)
            await decode_q.put(
                {
                    "seq": seq,
                    "index": seq,
                    "frame": frame,
                    "raw_size": int(frame.nbytes),
                    "receive_ts": time.time(),
                    "thread_started": thread_started,
                    "decode_ready_at": ready_at,
                }
            )
    finally:
        cap.release()
        for _ in range(max(1, cfg.pre_workers)):
            await decode_q.put(None)


async def pyav_history_video_producer(
    cfg: OptimizedPipelineConfig,
    service,
    video_path: Path,
    decode_q: asyncio.Queue,
    timers: StageTimer,
    counters: dict[str, Any],
    decode_executor: ThreadPoolExecutor,
) -> None:
    """Read local video with PyAV/libavcodec and emit BGR frames to the normal decode queue."""
    try:
        import av
    except ImportError as exc:
        raise RuntimeError(
            "HISTORY_READER_BACKEND=pyav requires PyAV. Install service/requirements.txt first."
        ) from exc

    loop = asyncio.get_running_loop()
    container = None
    packet_iter = None
    frame_buffer: deque[Any] = deque()

    def open_container():
        opened = av.open(str(video_path))
        if not opened.streams.video:
            opened.close()
            raise RuntimeError(f"no video stream found: {video_path}")
        stream = opened.streams.video[0]
        with contextlib.suppress(Exception):
            stream.thread_type = "FRAME"
        with contextlib.suppress(Exception):
            stream.codec_context.thread_count = max(1, int(cfg.decode_workers or 1))
        return opened, stream

    try:
        container, stream = await loop.run_in_executor(decode_executor, open_container)
        logger.info(
            "[OptimizedPipeline] history pyav reader codec=%s thread_type=%s threads=%s pre_workers=%s "
            "pre_executor_workers=%s decode_batch=%s pre_batch=%s infer_batch=%s parallel_infer=%s",
            getattr(stream.codec_context, "name", "unknown"),
            getattr(stream, "thread_type", ""),
            max(1, int(cfg.decode_workers or 1)),
            cfg.pre_workers,
            cfg.pre_executor_workers,
            cfg.decode_batch_size,
            cfg.pre_batch_size,
            cfg.infer_batch_size,
            cfg.parallel_infer_engines,
        )
        packet_iter = container.demux(stream)

        def read_convert_batch(batch_size: int, remaining: int):
            assert packet_iter is not None
            limit = batch_size if remaining <= 0 else min(batch_size, remaining)
            frames = []
            read_ms_total = 0.0
            convert_ms_total = 0.0
            while len(frames) < limit:
                while not frame_buffer:
                    t0 = time.perf_counter()
                    packet = next(packet_iter, None)
                    if packet is None:
                        read_ms_total += (time.perf_counter() - t0) * 1000.0
                        return frames, read_ms_total, convert_ms_total
                    decoded_frames = packet.decode()
                    read_ms_total += (time.perf_counter() - t0) * 1000.0
                    frame_buffer.extend(decoded_frames)
                av_frame = frame_buffer.popleft()
                t0 = time.perf_counter()
                frame = av_frame.to_ndarray(format="bgr24")
                convert_ms_total += (time.perf_counter() - t0) * 1000.0
                frames.append(frame)
            return frames, read_ms_total, convert_ms_total

        seq = 0
        batch_size = max(1, int(cfg.decode_batch_size or 1))
        while True:
            if cfg.max_frames > 0 and seq >= cfg.max_frames:
                break
            t0 = time.perf_counter()
            remaining = cfg.max_frames - seq if cfg.max_frames > 0 else 0
            frames, read_ms_total, convert_ms_total = await loop.run_in_executor(
                decode_executor,
                read_convert_batch,
                batch_size,
                remaining,
            )
            batch_decode_total_ms = (time.perf_counter() - t0) * 1000.0
            if not frames:
                break
            per_read_ms = read_ms_total / max(1, len(frames))
            per_convert_ms = convert_ms_total / max(1, len(frames))
            per_decode_ms = batch_decode_total_ms / max(1, len(frames))
            for frame in frames:
                thread_started = time.perf_counter()
                timers.add("decode_read", per_read_ms)
                timers.add("decode_convert", per_convert_ms)
                timers.add("decode", per_decode_ms)

                seq += 1
                counters["input"] = seq
                counters["decoded"] = seq
                ready_at = time.perf_counter()
                item = {
                    "seq": seq,
                    "index": seq,
                    "frame": frame,
                    "raw_size": int(frame.nbytes),
                    "receive_ts": time.time(),
                    "thread_started": thread_started,
                    "decode_ready_at": ready_at,
                }
                t0 = time.perf_counter()
                await decode_q.put(item)
                put_ms = (time.perf_counter() - t0) * 1000.0
                timers.add("decode_put", put_ms)
                timers.add("decode_total", per_decode_ms + put_ms)
                timers.add("thread_decode", (time.perf_counter() - thread_started) * 1000.0)
    finally:
        if container is not None:
            with contextlib.suppress(Exception):
                container.close()
        for _ in range(max(1, cfg.pre_workers)):
            await decode_q.put(None)


async def ffmpeg_history_video_producer(
    cfg: OptimizedPipelineConfig,
    service,
    video_path: Path,
    decode_q: asyncio.Queue,
    timers: StageTimer,
    counters: dict[str, Any],
    decode_executor: ThreadPoolExecutor,
) -> None:
    """Read local MP4 with ffmpeg and emit BGR frames to the normal decode queue."""
    frame_size = int(cfg.decode_width) * int(cfg.decode_height) * 3
    threads = max(1, int(getattr(cfg, "decode_workers", 1) or 1))
    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-threads",
        str(threads),
        "-i",
        str(video_path),
        "-an",
    ]
    if cfg.ffmpeg_vf:
        cmd.extend(["-vf", cfg.ffmpeg_vf])
    elif cfg.decode_width > 0 and cfg.decode_height > 0:
        cmd.extend(["-vf", f"scale={cfg.decode_width}:{cfg.decode_height}"])
    cmd.extend(["-f", "rawvideo", "-pix_fmt", "bgr24", "pipe:1"])
    logger.info(
        "[OptimizedPipeline] history ffmpeg reader threads=%s size=%sx%s vf=%s",
        threads,
        cfg.decode_width,
        cfg.decode_height,
        cfg.ffmpeg_vf or "",
    )
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        bufsize=frame_size * 2,
    )
    seq = 0

    def read_exact(size: int) -> bytes:
        assert proc.stdout is not None
        chunks = bytearray()
        while len(chunks) < size:
            chunk = proc.stdout.read(size - len(chunks))
            if not chunk:
                break
            chunks.extend(chunk)
        return bytes(chunks)

    try:
        while True:
            if cfg.max_frames > 0 and seq >= cfg.max_frames:
                break
            thread_started = time.perf_counter()
            t0 = time.perf_counter()
            raw = await asyncio.get_running_loop().run_in_executor(decode_executor, read_exact, frame_size)
            read_ms = (time.perf_counter() - t0) * 1000.0
            if not raw:
                break
            if len(raw) != frame_size:
                counters["decode_failed"] = counters.get("decode_failed", 0) + 1
                logger.warning(
                    "[OptimizedPipeline] ffmpeg reader got partial frame: bytes=%s expected=%s",
                    len(raw),
                    frame_size,
                )
                break
            timers.add("decode", read_ms)
            seq += 1
            counters["input"] = seq
            counters["decoded"] = seq
            ready_at = time.perf_counter()
            frame = np.frombuffer(raw, np.uint8).reshape((cfg.decode_height, cfg.decode_width, 3)).copy()
            timers.add("thread_decode", (ready_at - thread_started) * 1000.0)
            await decode_q.put(
                {
                    "seq": seq,
                    "index": seq,
                    "frame": frame,
                    "raw_size": len(raw),
                    "receive_ts": time.time(),
                    "thread_started": thread_started,
                    "decode_ready_at": ready_at,
                }
            )
        if proc.stdout is not None:
            with contextlib.suppress(Exception):
                proc.stdout.close()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.terminate()
            proc.wait(timeout=2)
        if proc.returncode not in (0, None):
            stderr = b""
            if proc.stderr is not None:
                with contextlib.suppress(Exception):
                    stderr = proc.stderr.read(4096)
            raise RuntimeError(f"ffmpeg history reader failed with code {proc.returncode}: {stderr.decode(errors='ignore')}")
    finally:
        if proc.poll() is None:
            proc.terminate()
            with contextlib.suppress(Exception):
                proc.wait(timeout=2)
        if proc.poll() is None:
            with contextlib.suppress(Exception):
                proc.kill()
        if proc.stderr is not None:
            with contextlib.suppress(Exception):
                proc.stderr.close()
        for _ in range(max(1, cfg.pre_workers)):
            await decode_q.put(None)


async def drain_control_worker(service, websocket, control_q: asyncio.Queue) -> None:
    from service.schemas.video import WebSocketMessage

    while service.is_running:
        item = await control_q.get()
        if item is None:
            break
        msg_type = item.get("type") or item.get("status")
        if msg_type == "stop":
            service.is_running = False
            message = WebSocketMessage(
                type="status",
                data={"status": "stopped", "message": "已停止,正在清理资源"},
            )
            with contextlib.suppress(Exception):
                await websocket.send_json(message.model_dump(mode="json"))
            break
        if msg_type == "heartbeat":
            with contextlib.suppress(Exception):
                await websocket.send_json(WebSocketMessage(type="heartbeat", data={}).model_dump(mode="json"))
        elif msg_type == "get_stats":
            stats = await service.get_stats()
            with contextlib.suppress(Exception):
                await websocket.send_json(
                    WebSocketMessage(
                        type="stats",
                        data=stats.model_dump(mode="json", by_alias=True) if stats else {},
                    ).model_dump(mode="json")
                )


async def run_optimized_pipeline(
    cfg: OptimizedPipelineConfig,
    service,
    producer_factory: Callable[[asyncio.Queue, StageTimer, dict[str, Any], ThreadPoolExecutor], asyncio.Task],
    send_callback: Optional[Callable[[bytes | None, Any], Any]] = None,
    websocket=None,
) -> dict[str, Any]:
    timers = StageTimer()
    counters: dict[str, Any] = {
        "input": 0,
        "decoded": 0,
        "decode_failed": 0,
        "processed": 0,
        "finalized": 0,
        "encoded_frames": 0,
        "encoded_bytes": 0,
        "infer_completed": 0,
        "pre_completed": 0,
        "record_queued_frames": 0,
        "dispatch_batches": 0,
        "dispatch_frames": 0,
    }
    decode_q: asyncio.Queue = asyncio.Queue(maxsize=max(1, cfg.decode_queue_size))
    pre_q: asyncio.Queue = asyncio.Queue(maxsize=max(1, cfg.pre_queue_size))
    ordered_pre_q: asyncio.Queue = asyncio.Queue(maxsize=max(1, cfg.pre_queue_size))
    result_q: asyncio.Queue = asyncio.Queue(maxsize=max(1, cfg.result_queue_size))
    record_q = queue.Queue(maxsize=max(1, cfg.record_queue_size)) if cfg.need_record and cfg.ffmpeg_record_writer else None

    decode_executor = ThreadPoolExecutor(
        max_workers=max(1, int(getattr(cfg, "decode_workers", 1) or 1)),
        thread_name_prefix=f"{cfg.mode}Decode",
    )
    pre_executor = None
    if cfg.pre_executor_workers > 0:
        pre_executor = ThreadPoolExecutor(
            max_workers=max(1, cfg.pre_executor_workers),
            thread_name_prefix=f"{cfg.mode}Pre",
        )

    extra_infer_engines: list[DetectionEngine] = []
    record_thread = None
    fused_preproducer = cfg.mode == "history" and cfg.decoder == "opencv_fused"
    if fused_preproducer:
        producer_task = producer_factory(ordered_pre_q, timers, counters, decode_executor)
        pre_tasks = []
        pre_order_task = None
    else:
        producer_task = producer_factory(decode_q, timers, counters, decode_executor)
        pre_tasks = [
            asyncio.create_task(pre_worker(cfg, service, decode_q, pre_q, timers, counters, pre_executor, i))
            for i in range(max(1, cfg.pre_workers))
        ]
        pre_order_task = asyncio.create_task(pre_order_worker(cfg, pre_q, ordered_pre_q, timers))

    dispatch_task = None
    infer_tasks: list[asyncio.Task] = []
    if cfg.parallel_infer_engines > 1:
        infer_input_qs = [asyncio.Queue(maxsize=max(1, cfg.pre_queue_size)) for _ in range(cfg.parallel_infer_engines)]
        infer_result_q: asyncio.Queue = asyncio.Queue(maxsize=max(1, cfg.result_queue_size))
        for i in range(cfg.parallel_infer_engines):
            if i == 0:
                engine = service.detection_engine
            else:
                engine = DetectionEngine(config=getattr(service, "config", None), task_id=f"{service.task_id}_infer_{i}")
                await engine.initialize()
                extra_infer_engines.append(engine)
            infer_tasks.append(
                asyncio.create_task(parallel_infer_worker(i, engine, infer_input_qs[i], infer_result_q, timers, counters))
            )
        dispatch_task = asyncio.create_task(parallel_infer_dispatch_worker(cfg, ordered_pre_q, infer_input_qs, counters))
        infer_task = asyncio.create_task(
            ordered_track_worker(
                cfg,
                service,
                infer_result_q,
                result_q,
                timers,
                counters,
                total_infer_workers=cfg.parallel_infer_engines,
            )
        )
    else:
        infer_task = asyncio.create_task(infer_track_worker(cfg, service, ordered_pre_q, result_q, timers, counters))

    final_task = asyncio.create_task(
        final_worker(cfg, service, result_q, decode_q, pre_q, record_q, timers, counters, send_callback)
    )
    if record_q is not None:
        record_thread = threading.Thread(
            target=ffmpeg_record_thread_worker,
            args=(cfg, service, record_q, timers, counters),
            daemon=True,
        )
        record_thread.start()

    tasks = [producer_task, *pre_tasks, *infer_tasks, infer_task, final_task]
    if pre_order_task is not None:
        tasks.append(pre_order_task)
    if dispatch_task is not None:
        tasks.append(dispatch_task)
    started = time.perf_counter()
    try:
        await asyncio.gather(*tasks)
        if record_thread is not None:
            await asyncio.to_thread(record_thread.join, 120)
            if record_thread.is_alive():
                raise RuntimeError("record thread did not finish within 120s")
            if counters.get("record_worker_error"):
                raise RuntimeError(f"record thread failed: {counters['record_worker_error']}")
    finally:
        service.is_running = False if cfg.mode == "realtime" else getattr(service, "is_running", False)
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if record_thread is not None and record_thread.is_alive():
            with contextlib.suppress(Exception):
                record_q.put_nowait(None)
            await asyncio.to_thread(record_thread.join, 10)
        decode_executor.shutdown(wait=True, cancel_futures=True)
        if pre_executor is not None:
            pre_executor.shutdown(wait=True, cancel_futures=True)
        for engine in extra_infer_engines:
            with contextlib.suppress(Exception):
                await engine.cleanup()

    counters["elapsed_s"] = time.perf_counter() - started
    counters["stage_timing"] = timers.summary()
    dispatch_batches = int(counters.get("dispatch_batches", 0) or 0)
    dispatch_frames = int(counters.get("dispatch_frames", 0) or 0)
    counters["dispatch_batch_avg"] = dispatch_frames / dispatch_batches if dispatch_batches > 0 else 0.0
    if hasattr(service, "last_pipeline_profile"):
        service.last_pipeline_profile.update(
            {
                "optimized_pipeline": True,
                "elapsed_s": counters["elapsed_s"],
                "processed": counters.get("processed", 0),
                "finalized": counters.get("finalized", 0),
                "stage_timing": counters["stage_timing"],
                "parallel_dispatch_batch_size": cfg.parallel_dispatch_batch_size,
                "dispatch_batch_avg": counters["dispatch_batch_avg"],
                "record_output_width": counters.get("record_output_width", 0),
                "record_output_height": counters.get("record_output_height", 0),
                "record_render_workers": counters.get("record_render_workers", 0),
                "record_render_pending": counters.get("record_render_pending", 0),
                "ffmpeg_record_output": counters.get("ffmpeg_record_output", ""),
                "pyav_record_output": counters.get("pyav_record_output", ""),
                "pyav_record_url": counters.get("pyav_record_url", ""),
                "ffmpeg_record_stream_output": counters.get("ffmpeg_record_stream_output", ""),
                "ffmpeg_record_stream_play_url": counters.get("ffmpeg_record_stream_play_url", ""),
            }
        )
    logger.info(
        f"[OptimizedPipeline] completed mode={cfg.mode} processed={counters.get('processed', 0)} "
        f"finalized={counters.get('finalized', 0)} elapsed={counters['elapsed_s']:.2f}s "
        f"dispatch_batch_avg={counters['dispatch_batch_avg']:.2f} "
        f"record_render_workers={counters.get('record_render_workers', 0)}"
    )
    return counters


async def run_realtime_websocket_pipeline(service, websocket) -> dict[str, Any]:
    cfg = realtime_config(service)
    control_q: asyncio.Queue = asyncio.Queue()
    ffmpeg_decoder = None
    if cfg.decoder == "ffmpeg":
        ffmpeg_decoder = PersistentFfmpegDecoder(
            width=cfg.decode_width,
            height=cfg.decode_height,
            timeout_s=cfg.decode_timeout,
            vf=cfg.ffmpeg_vf,
        )
        ffmpeg_decoder.start()

    async def send_result(enc_bytes, stats):
        from service.schemas.video import WebSocketMessage
        from service.utils import get_concurrency_manager

        if not service.is_running:
            return
        if cfg.need_video and enc_bytes is not None:
            await websocket.send_bytes(enc_bytes)
        if stats and stats.frame_count % 30 == 0:
            await get_concurrency_manager().update_stream_stats(
                stream_id=service.stream_id,
                frame_count=stats.frame_count,
                memory_mb=service.memory_monitor.get_memory_mb(),
            )
            task_progress = service.progress_mgr.get_progress(stats.task_id)
            stats_data = stats.model_dump(mode="json", by_alias=True)
            if task_progress:
                stats_data["progress"] = task_progress.processed_frames
                stats_data["progressStatus"] = task_progress.status.value
            await websocket.send_json(WebSocketMessage(type="stats", data=stats_data).model_dump(mode="json"))

    def make_producer(decode_q, timers, counters, decode_executor):
        return asyncio.create_task(
            realtime_receiver_producer(
                cfg,
                service,
                websocket,
                decode_q,
                control_q,
                timers,
                counters,
                ffmpeg_decoder,
                decode_executor,
            )
        )

    control_task = asyncio.create_task(drain_control_worker(service, websocket, control_q))
    try:
        return await run_optimized_pipeline(cfg, service, make_producer, send_callback=send_result, websocket=websocket)
    finally:
        control_task.cancel()
        await asyncio.gather(control_task, return_exceptions=True)
        if ffmpeg_decoder is not None:
            ffmpeg_decoder.close()


async def run_history_video_pipeline(service, video_path: Path, fps: float, total_frames: int) -> dict[str, Any]:
    cfg = history_config(service, fps=fps, max_frames=total_frames)

    def make_producer(output_q, timers, counters, decode_executor):
        if cfg.decoder == "ffmpeg":
            producer = ffmpeg_history_video_producer
        elif cfg.decoder == "pyav":
            producer = pyav_history_video_producer
        elif cfg.decoder == "opencv_fused":
            producer = fused_history_video_producer
        else:
            producer = history_video_frame_producer
        return asyncio.create_task(
            producer(cfg, service, video_path, output_q, timers, counters, decode_executor)
        )

    return await run_optimized_pipeline(cfg, service, make_producer)
