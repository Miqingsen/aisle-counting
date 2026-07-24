"""历史视频异步点数流水线。

该模块负责把离线视频拆成解码、预处理、推理、计数和写视频几个阶段。
服务层只提交任务并消费结果，不直接参与算法状态更新。
"""

from __future__ import annotations

import asyncio
import json
import queue
import subprocess
import contextlib
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable

import cv2
import numpy as np

from aisle_count.core.config import settings
from aisle_count.core.exceptions import PipelineError
from aisle_count.core.logger import get_logger
from aisle_count.pipeline.common import (
    StageTimer,
    iter_videos,
    letterbox_frame,
    restore_display_frame,
)

logger = get_logger("history_video_pipeline")

@dataclass
class HistoryVideoPipelineConfig:
    decode_width: int = 1280
    decode_height: int = 736
    output_width: int = 1280
    output_height: int = 720
    decode_workers: int = 4
    decode_batch_size: int = 1
    pre_workers: int = 4
    pre_batch_size: int = 1
    infer_batch_size: int = 8
    decode_queue_size: int = 8
    pre_queue_size: int = 8
    result_queue_size: int = 16
    writer_queue_size: int = 32
    infer_executor_workers: int = 4
    record_render_workers: int = 2
    record_draw_in_writer: bool = True
    parallel_infer_engines: int = 4
    parallel_dispatch_batch_size: int = 8
    fps: float = 25.0
    save_video: bool = True
    max_frames: int = 0
    log_every: int = 100
    progress_interval: int = 100


@dataclass
class HistoryVideoPipelineResult:
    video_path: str
    output_video: str
    summary_path: str
    fps: float
    frames: int
    elapsed_s: float
    stats: CountingStats
    stage_timing: dict[str, dict[str, float]]
    pipeline_profile: dict[str, Any]
    abnormal_events: list[dict[str, Any]] | None = None


def _expand_record_items(item: Any) -> list[Any]:
    if isinstance(item, dict) and item.get("type") == "record_batch":
        return list(item.get("items") or [])
    return [item]


def _render_record_item(engine: CountingEngine, item: Any, timers: StageTimer) -> np.ndarray:
    t0 = time.perf_counter()
    if isinstance(item, dict) and "draw_payload" in item:
        payload = item["draw_payload"]
        frame = engine.render_frame(
            payload["frame"],
            payload["filtered_result"],
            payload["forward_count"],
            payload["backward_count"],
            visualization_snapshot=payload.get("visualization_snapshot"),
        )
    else:
        frame = item
    timers.add("record_render", (time.perf_counter() - t0) * 1000.0)
    return frame


def _write_video_worker(
    output_path: Path,
    fps: float,
    frame_size: tuple[int, int],
    record_q: queue.Queue,
    timers: StageTimer,
    counters: dict[str, Any],
    engine: CountingEngine,
    render_workers: int = 1,
) -> None:
    # 写视频独立在线程中执行，避免 ffmpeg 编码和可视化绘制阻塞推理阶段。
    proc = None
    render_pool: ThreadPoolExecutor | None = None
    try:
        width, height = frame_size
        output_path.parent.mkdir(parents=True, exist_ok=True)
        render_workers = max(1, int(render_workers or 1))
        if render_workers > 1:
            render_pool = ThreadPoolExecutor(max_workers=render_workers, thread_name_prefix="HistoryRecordRender")
        counters["record_render_workers"] = render_workers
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
            f"{fps:g}",
            "-i",
            "pipe:0",
            "-an",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "23",
            "-profile:v",
            "main",
            "-g",
            str(max(1, int(fps * 2))),
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            "-y",
            str(output_path),
        ]
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            bufsize=0,
        )
        if proc.stdin is None:
            raise PipelineError(f"failed to open ffmpeg writer: {output_path}")
        counters["record_codec"] = "libx264"

        class ImmediateFuture:
            def __init__(self, value: np.ndarray) -> None:
                self.value = value

            def result(self) -> np.ndarray:
                return self.value

        def submit_render(item: Any):
            # 可视化绘制可以并发执行；写入 ffmpeg stdin 仍按帧顺序进行。
            if render_pool is not None:
                return render_pool.submit(_render_record_item, engine, item, timers)
            return ImmediateFuture(_render_record_item(engine, item, timers))

        pending = []
        end_seen = False
        prefetch_limit = max(1, render_workers * 4)

        def write_frame(frame: np.ndarray) -> None:
            if frame.shape[1] != width or frame.shape[0] != height:
                frame = restore_display_frame(frame, width, height)
            t0 = time.perf_counter()
            assert proc is not None and proc.stdin is not None
            proc.stdin.write(np.ascontiguousarray(frame).tobytes())
            timers.add("record_ffmpeg_write", (time.perf_counter() - t0) * 1000.0)
            counters["record_frames"] = counters.get("record_frames", 0) + 1

        while True:
            while not end_seen and len(pending) < prefetch_limit:
                try:
                    t_get = time.perf_counter()
                    item = record_q.get(block=not pending, timeout=0.05 if pending else None)
                    timers.add("record_get_wait", (time.perf_counter() - t_get) * 1000.0)
                except queue.Empty:
                    break
                if item is None:
                    end_seen = True
                    break
                for one in _expand_record_items(item):
                    pending.append(submit_render(one))
            if pending:
                counters["record_render_pending"] = len(pending)
                t_frame = time.perf_counter()
                write_frame(pending.pop(0).result())
                timers.add("record_frame_total", (time.perf_counter() - t_frame) * 1000.0)
                continue
            if end_seen:
                break

        proc.stdin.close()
        stderr = proc.stderr.read() if proc.stderr is not None else b""
        proc.wait()
        if proc.returncode != 0:
            raise PipelineError(
                f"ffmpeg writer failed with code {proc.returncode}: "
                f"{stderr.decode(errors='replace') if stderr else ''}"
            )
    except Exception as exc:
        counters["writer_error"] = repr(exc)
        raise
    finally:
        if render_pool is not None:
            render_pool.shutdown(wait=True, cancel_futures=True)
        if proc is not None and proc.poll() is None:
            with contextlib.suppress(Exception):
                proc.kill()
                proc.wait()


async def _pyav_history_producer(
    cfg: HistoryVideoPipelineConfig,
    video_path: Path,
    decode_q: asyncio.Queue,
    timers: StageTimer,
    counters: dict[str, Any],
    decode_executor: ThreadPoolExecutor,
) -> None:
    try:
        import av
    except ImportError as exc:
        raise PipelineError("optimized history pipeline requires PyAV") from exc

    loop = asyncio.get_running_loop()
    frame_buffer = []

    def open_container():
        container = av.open(str(video_path))
        if not container.streams.video:
            container.close()
            raise PipelineError(f"no video stream found: {video_path}")
        stream = container.streams.video[0]
        with contextlib.suppress(Exception):
            stream.thread_type = "FRAME"
        with contextlib.suppress(Exception):
            stream.codec_context.thread_count = max(1, int(cfg.decode_workers or 1))
        return container, stream

    import contextlib

    container, stream = await loop.run_in_executor(decode_executor, open_container)
    packet_iter = container.demux(stream)

    def read_batch(batch_size: int, remaining: int):
        limit = batch_size if remaining <= 0 else min(batch_size, remaining)
        frames = []
        read_ms = 0.0
        convert_ms = 0.0
        while len(frames) < limit:
            while not frame_buffer:
                t0 = time.perf_counter()
                packet = next(packet_iter, None)
                if packet is None:
                    read_ms += (time.perf_counter() - t0) * 1000.0
                    return frames, read_ms, convert_ms
                decoded = packet.decode()
                read_ms += (time.perf_counter() - t0) * 1000.0
                frame_buffer.extend(decoded)
            av_frame = frame_buffer.pop(0)
            t0 = time.perf_counter()
            frames.append(av_frame.to_ndarray(format="bgr24"))
            convert_ms += (time.perf_counter() - t0) * 1000.0
        return frames, read_ms, convert_ms

    seq = 0
    try:
        while True:
            if cfg.max_frames > 0 and seq >= cfg.max_frames:
                break
            remaining = cfg.max_frames - seq if cfg.max_frames > 0 else 0
            t0 = time.perf_counter()
            frames, read_ms, convert_ms = await loop.run_in_executor(
                decode_executor,
                read_batch,
                max(1, cfg.decode_batch_size),
                remaining,
            )
            elapsed = (time.perf_counter() - t0) * 1000.0
            if not frames:
                break
            per_decode = elapsed / max(1, len(frames))
            per_read = read_ms / max(1, len(frames))
            per_convert = convert_ms / max(1, len(frames))
            for frame in frames:
                seq += 1
                counters["decoded"] = seq
                timers.add("decode", per_decode)
                timers.add("decode_read", per_read)
                timers.add("decode_convert", per_convert)
                await decode_q.put(
                    {
                        "seq": seq,
                        "frame": frame,
                        "decode_ready_at": time.perf_counter(),
                    }
                )
    finally:
        with contextlib.suppress(Exception):
            container.close()
        for _ in range(max(1, cfg.pre_workers)):
            await decode_q.put(None)


async def _pre_worker(
    cfg: HistoryVideoPipelineConfig,
    engine: CountingEngine,
    decode_q: asyncio.Queue,
    pre_q: asyncio.Queue,
    timers: StageTimer,
    worker_id: int,
) -> None:
    batch: list[dict[str, Any]] = []

    async def flush() -> None:
        nonlocal batch
        if not batch:
            return
        t0 = time.perf_counter()
        frames = []
        resize_ms = 0.0
        for item in batch:
            frame = item["frame"]
            if frame.shape[1] != cfg.decode_width or frame.shape[0] != cfg.decode_height:
                rt0 = time.perf_counter()
                frame = letterbox_frame(frame, cfg.decode_width, cfg.decode_height)
                resize_ms += (time.perf_counter() - rt0) * 1000.0
            frames.append(frame)
        if engine.yolo_detector is not None:
            batch_tensor, metas, pre_profile_sum = engine.preprocess_batch(frames, use_1280=True)
        else:
            batch_tensor = None
            metas = None
            pre_profile_sum = {
                "prepare_frame_ms": 0.0,
                "crop_ms": 0.0,
                "resize_ms": 0.0,
                "cvt_ms": 0.0,
                "transpose_ms": 0.0,
                "norm_ms": 0.0,
                "blob_ms": 0.0,
                "pre_ms": 0.0,
            }
        if resize_ms > 0:
            pre_profile_sum = dict(pre_profile_sum or {})
            pre_profile_sum["resize_ms"] = resize_ms
        timers.add("pre_total", (time.perf_counter() - t0) * 1000.0 / max(1, len(batch)))
        if resize_ms > 0:
            timers.add("pre_resize", resize_ms / max(1, len(batch)))
        await pre_q.put(
            {
                "records": batch,
                "frames": frames,
                "batch_tensor": batch_tensor,
                "metas": metas,
                "pre_profile_sum": pre_profile_sum,
                "pre_ready_at": time.perf_counter(),
            }
        )
        batch = []

    try:
        while True:
            item = await decode_q.get()
            if item is None:
                break
            batch.append(item)
            if len(batch) >= max(1, cfg.pre_batch_size):
                await flush()
        await flush()
    finally:
        await pre_q.put({"type": "pre_worker_done", "worker_id": worker_id})


async def _pre_order_worker(cfg: HistoryVideoPipelineConfig, pre_q: asyncio.Queue, ordered_q: asyncio.Queue) -> None:
    done = 0
    expected = 1
    pending: dict[int, dict[str, Any]] = {}
    total = max(1, cfg.pre_workers)
    while done < total:
        item = await pre_q.get()
        if isinstance(item, dict) and item.get("type") == "pre_worker_done":
            done += 1
            continue
        records = item["records"]
        if len(records) == 1:
            pending[int(records[0]["seq"])] = item
        else:
            for i, record in enumerate(records):
                pending[int(record["seq"])] = {
                    "records": [record],
                    "frames": [item["frames"][i]],
                    "batch_tensor": item["batch_tensor"][i : i + 1],
                    "metas": [item["metas"][i]],
                    "pre_profile_sum": {
                        key: float(value) / len(records)
                        for key, value in (item.get("pre_profile_sum") or {}).items()
                        if isinstance(value, (int, float))
                    },
                    "pre_ready_at": item["pre_ready_at"],
                }
        while expected in pending:
            ready = pending.pop(expected)
            await ordered_q.put(ready)
            expected += len(ready["records"])
    while pending:
        seq = min(pending)
        ready = pending.pop(seq)
        await ordered_q.put(ready)
    await ordered_q.put(None)


def _merge_pre_items(items: list[dict[str, Any]]) -> dict[str, Any]:
    if len(items) == 1:
        return items[0]
    records, frames, metas, tensors = [], [], [], []
    pre_profile_sum: dict[str, float] = {}
    use_1280 = items[0].get("use_1280", True)
    has_preprocessed_tensor = items[0].get("batch_tensor") is not None
    for item in items:
        records.extend(item["records"])
        frames.extend(item["frames"])
        if has_preprocessed_tensor:
            metas.extend(item["metas"])
            tensors.append(item["batch_tensor"])
        for key, value in (item.get("pre_profile_sum") or {}).items():
            if isinstance(value, (int, float)):
                pre_profile_sum[key] = pre_profile_sum.get(key, 0.0) + float(value)
    return {
        "records": records,
        "frames": frames,
        "batch_tensor": np.concatenate(tensors, axis=0) if has_preprocessed_tensor else None,
        "metas": metas if has_preprocessed_tensor else None,
        "pre_profile_sum": pre_profile_sum,
        "pre_ready_at": min(float(item["pre_ready_at"]) for item in items),
        "use_1280": use_1280,
    }


def _split_preprocessed_item(item: dict[str, Any], max_batch_size: int) -> list[dict[str, Any]]:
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
                "batch_tensor": item["batch_tensor"][start:end] if item.get("batch_tensor") is not None else None,
                "metas": item["metas"][start:end] if item.get("metas") is not None else None,
                "pre_profile_sum": pre_profile_sum,
                "pre_ready_at": item["pre_ready_at"],
                "use_1280": item.get("use_1280", True),
            }
        )
    return out


async def _collect_infer_batch(cfg: HistoryVideoPipelineConfig, first: dict[str, Any], ordered_q: asyncio.Queue) -> dict[str, Any]:
    items = [first]
    while len(items) < max(1, cfg.infer_batch_size):
        try:
            item = ordered_q.get_nowait()
        except asyncio.QueueEmpty:
            break
        if item is None:
            await ordered_q.put(None)
            break
        items.append(item)
    return _merge_pre_items(items)


async def _parallel_infer_dispatch_worker(
    cfg: HistoryVideoPipelineConfig,
    ordered_q: asyncio.Queue,
    infer_input_qs: list[asyncio.Queue],
    counters: dict[str, Any],
) -> None:
    worker_idx = 0
    dispatch_batch_size = max(1, int(cfg.parallel_dispatch_batch_size or cfg.infer_batch_size))
    saw_end = False
    carried_items: list[dict[str, Any]] = []

    try:
        while True:
            items: list[dict[str, Any]] = []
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
                item = await ordered_q.get()
                if item is None:
                    break
                carried_items.extend(_split_preprocessed_item(item, dispatch_batch_size))
                continue

            while queued_frames < dispatch_batch_size:
                try:
                    next_item = ordered_q.get_nowait()
                except asyncio.QueueEmpty:
                    break
                if next_item is None:
                    saw_end = True
                    break
                next_splits = _split_preprocessed_item(next_item, dispatch_batch_size)
                for split_idx, next_split in enumerate(next_splits):
                    split_frames = len(next_split.get("records") or [])
                    if items and queued_frames + split_frames > dispatch_batch_size:
                        carried_items.append(next_split)
                        carried_items.extend(next_splits[split_idx + 1 :])
                        break
                    items.append(next_split)
                    queued_frames += split_frames
                if carried_items:
                    break

            if not items:
                break

            merged = _merge_pre_items(items)
            await infer_input_qs[worker_idx].put(merged)
            worker_idx = (worker_idx + 1) % len(infer_input_qs)
            counters["dispatch_batches"] = counters.get("dispatch_batches", 0) + 1
            counters["dispatch_frames"] = counters.get("dispatch_frames", 0) + len(merged["records"])
            counters["dispatch_batch_size"] = dispatch_batch_size
            if saw_end and not carried_items:
                break
    finally:
        for q in infer_input_qs:
            await q.put(None)


async def _parallel_infer_worker(
    worker_id: int,
    cfg: HistoryVideoPipelineConfig,
    engine_config: dict[str, Any],
    fps: float,
    infer_q: asyncio.Queue,
    infer_result_q: asyncio.Queue,
    infer_executor: ThreadPoolExecutor,
    timers: StageTimer,
    counters: dict[str, Any],
) -> None:
    from aisle_count.engine import CountingEngine

    engine = CountingEngine(config={"fps": fps, **engine_config})
    engine.initialize()
    try:
        while True:
            item = await infer_q.get()
            if item is None:
                break
            loop = asyncio.get_running_loop()
            t0 = time.perf_counter()
            if item.get("batch_tensor") is None:
                det_results, profile = await loop.run_in_executor(
                    infer_executor,
                    engine.run_detection_batch,
                    item["frames"],
                    True,
                )
            else:
                det_results, profile = await loop.run_in_executor(
                    infer_executor,
                    engine.run_detection_batch_preprocessed,
                    item["frames"],
                    item["batch_tensor"],
                    item["metas"],
                    item["pre_profile_sum"],
                    True,
                )
            infer_ms = (time.perf_counter() - t0) * 1000.0 / max(1, len(item["frames"]))
            timers.add("infer", infer_ms)
            counters["infer_completed"] = counters.get("infer_completed", 0) + len(item["frames"])
            for record, frame, det_result in zip(item["records"], item["frames"], det_results):
                await infer_result_q.put(
                    {
                        "seq": record["seq"],
                        "frame": frame,
                        "det_result": det_result,
                        "detector_profile": profile,
                    }
                )
    finally:
        engine.close()
        await infer_result_q.put({"type": "infer_worker_done", "worker_id": worker_id})


async def _ordered_track_worker(
    cfg: HistoryVideoPipelineConfig,
    engine: CountingEngine,
    infer_result_q: asyncio.Queue,
    result_q: asyncio.Queue,
    timers: StageTimer,
    counters: dict[str, Any],
    total_infer_workers: int,
) -> None:
    done = 0
    expected = 1
    pending: dict[int, dict[str, Any]] = {}
    while done < total_infer_workers:
        item = await infer_result_q.get()
        if isinstance(item, dict) and item.get("type") == "infer_worker_done":
            done += 1
            continue
        pending[int(item["seq"])] = item
        while expected in pending:
            ready = pending.pop(expected)
            t1 = time.perf_counter()
            canvas, stats, _, draw_payload = engine.process_frame_with_detections(
                ready["frame"],
                ready["det_result"],
                detector_profile=ready.get("detector_profile") or {},
                skip_draw=cfg.record_draw_in_writer or not cfg.save_video,
            )
            timers.add("track", (time.perf_counter() - t1) * 1000.0)
            profile = engine.get_last_profile()
            await result_q.put(
                {
                    "seq": ready["seq"],
                    "frame": canvas,
                    "source_frame": ready["frame"],
                    "draw_payload": draw_payload,
                    "stats": stats,
                    "profile": profile,
                    "occlusion_detected": bool(profile.get("occlusion_detected")),
                }
            )
            counters["processed"] = stats.frame_count
            expected += 1
    while pending:
        seq = min(pending)
        ready = pending.pop(seq)
        t1 = time.perf_counter()
        canvas, stats, _, draw_payload = engine.process_frame_with_detections(
            ready["frame"],
            ready["det_result"],
            detector_profile=ready.get("detector_profile") or {},
            skip_draw=cfg.record_draw_in_writer or not cfg.save_video,
        )
        timers.add("track", (time.perf_counter() - t1) * 1000.0)
        profile = engine.get_last_profile()
        await result_q.put({
            "seq": seq,
            "frame": canvas,
            "source_frame": ready["frame"],
            "draw_payload": draw_payload,
            "stats": stats,
            "profile": profile,
            "occlusion_detected": bool(profile.get("occlusion_detected")),
        })
        counters["processed"] = stats.frame_count
    await result_q.put(None)


async def _infer_track_worker(
    cfg: HistoryVideoPipelineConfig,
    engine: CountingEngine,
    ordered_q: asyncio.Queue,
    result_q: asyncio.Queue,
    timers: StageTimer,
    counters: dict[str, Any],
) -> None:
    while True:
        first = await ordered_q.get()
        if first is None:
            break
        items = [first]
        while len(items) < max(1, cfg.infer_batch_size):
            try:
                item = ordered_q.get_nowait()
            except asyncio.QueueEmpty:
                break
            if item is None:
                await ordered_q.put(None)
                break
            items.append(item)
        merged = _merge_pre_items(items)
        t0 = time.perf_counter()
        det_results, profile = engine.run_detection_batch_preprocessed(
            merged["frames"],
            merged["batch_tensor"],
            merged["metas"],
            merged["pre_profile_sum"],
            use_1280=True,
        )
        infer_ms = (time.perf_counter() - t0) * 1000.0 / max(1, len(merged["frames"]))
        timers.add("infer", infer_ms)
        counters["infer_completed"] = counters.get("infer_completed", 0) + len(merged["frames"])
        for record, frame, det_result in zip(merged["records"], merged["frames"], det_results):
            t1 = time.perf_counter()
            canvas, stats, _, draw_payload = engine.process_frame_with_detections(
                frame,
                det_result,
                detector_profile=profile,
                skip_draw=cfg.record_draw_in_writer or not cfg.save_video,
            )
            timers.add("track", (time.perf_counter() - t1) * 1000.0)
            profile = engine.get_last_profile()
            await result_q.put(
                {
                    "seq": record["seq"],
                    "frame": canvas,
                    "source_frame": frame,
                    "draw_payload": draw_payload,
                    "stats": stats,
                    "profile": profile,
                    "occlusion_detected": bool(profile.get("occlusion_detected")),
                }
            )
            counters["processed"] = stats.frame_count
    await result_q.put(None)


async def _final_worker(
    cfg: HistoryVideoPipelineConfig,
    result_q: asyncio.Queue,
    record_q: queue.Queue | None,
    counters: dict[str, Any],
    progress_callback: Callable[[dict[str, Any]], None] | None = None,
) -> None:
    while True:
        item = await result_q.get()
        if item is None:
            break
        counters["finalized"] = counters.get("finalized", 0) + 1
        if item.get("occlusion_detected"):
            counters["abnormal_events"] = counters.get("abnormal_events", 0) + 1
            if progress_callback is not None:
                progress_callback({
                    "processed_frames": int(counters.get("finalized", 0) or 0),
                    "abnormal": True,
                    "frame_index": int(item.get("seq", counters.get("finalized", 0)) or 0),
                    "frame": item.get("source_frame") if item.get("source_frame") is not None else item.get("frame"),
                    "reason": "occlusion_detected",
                    "counters": dict(counters),
                })
        if record_q is not None:
            if cfg.record_draw_in_writer and item.get("draw_payload") is not None:
                record_q.put({"draw_payload": item["draw_payload"]})
            else:
                record_q.put(item["frame"])
        finalized = int(counters["finalized"])
        if progress_callback is not None and cfg.progress_interval > 0 and (finalized == 1 or finalized % cfg.progress_interval == 0):
            progress_callback({
                "processed_frames": finalized,
                "stats": item.get("stats"),
                "counters": dict(counters),
            })
        if cfg.log_every > 0 and finalized % cfg.log_every == 0:
            logger.info(
                "[HistoryPipeline] processed=%s finalized=%s infer=%s",
                counters.get("processed", 0),
                counters.get("finalized", 0),
                counters.get("infer_completed", 0),
            )
    if progress_callback is not None:
        progress_callback({
            "processed_frames": int(counters.get("finalized", 0) or 0),
            "done": True,
            "counters": dict(counters),
        })
    if record_q is not None:
        record_q.put(None)


def _build_pipeline_profile(cfg: HistoryVideoPipelineConfig, counters: dict[str, Any], elapsed_s: float) -> dict[str, Any]:
    finalized = int(counters.get("finalized", 0) or 0)
    dispatch_batches = int(counters.get("dispatch_batches", 0) or 0)
    dispatch_frames = int(counters.get("dispatch_frames", 0) or 0)
    return {
        "elapsed_s": elapsed_s,
        "final_fps": finalized / elapsed_s if elapsed_s > 0 else 0.0,
        "processed": int(counters.get("processed", 0) or 0),
        "finalized": finalized,
        "decoded": int(counters.get("decoded", 0) or 0),
        "infer_completed": int(counters.get("infer_completed", 0) or 0),
        "infer_batch_size": int(cfg.infer_batch_size),
        "parallel_infer_engines": int(cfg.parallel_infer_engines),
        "parallel_dispatch_batch_size": int(cfg.parallel_dispatch_batch_size),
        "dispatch_batches": dispatch_batches,
        "dispatch_frames": dispatch_frames,
        "dispatch_batch_avg": dispatch_frames / dispatch_batches if dispatch_batches else 0.0,
        "decode_queue_size": int(cfg.decode_queue_size),
        "pre_queue_size": int(cfg.pre_queue_size),
        "result_queue_size": int(cfg.result_queue_size),
        "writer_queue_size": int(cfg.writer_queue_size),
        "infer_executor_workers": int(cfg.infer_executor_workers),
        "main_engine_skip_detector": bool(getattr(engine, "skip_detector_init", False)),
        "record_codec": counters.get("record_codec", ""),
        "record_frames": int(counters.get("record_frames", 0) or 0),
        "record_render_workers": int(counters.get("record_render_workers", 0) or 0),
        "record_render_pending": int(counters.get("record_render_pending", 0) or 0),
    }


async def run_history_video(
    video_path: Path,
    output_dir: Path,
    cfg: HistoryVideoPipelineConfig | None = None,
    engine_config: dict[str, Any] | None = None,
    progress_callback: Callable[[dict[str, Any]], None] | None = None,
) -> HistoryVideoPipelineResult:
    cfg = cfg or HistoryVideoPipelineConfig()
    output_dir.mkdir(parents=True, exist_ok=True)
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        raise PipelineError(f"failed to open video: {video_path}")
    fps = float(cap.get(cv2.CAP_PROP_FPS) or settings.video_record_fps or 25.0)
    cap.release()
    cfg.fps = fps

    output_video = output_dir / f"{video_path.stem}_count.mp4"
    summary_path = output_dir / f"{video_path.stem}_summary.json"

    from aisle_count.engine import CountingEngine

    parallel_engines = max(1, int(cfg.parallel_infer_engines or 1))
    main_engine_config = {"fps": fps, **(engine_config or {})}
    if parallel_engines > 1:
        main_engine_config["skip_detector_init"] = True
    engine = CountingEngine(config=main_engine_config)
    engine.initialize()
    timers = StageTimer()
    counters: dict[str, Any] = {"abnormal_events": 0}
    decode_q: asyncio.Queue = asyncio.Queue(maxsize=max(1, cfg.decode_queue_size))
    pre_q: asyncio.Queue = asyncio.Queue(maxsize=max(1, cfg.pre_queue_size))
    ordered_q: asyncio.Queue = asyncio.Queue(maxsize=max(1, cfg.pre_queue_size))
    result_q: asyncio.Queue = asyncio.Queue(maxsize=max(1, cfg.result_queue_size))
    record_q: queue.Queue | None = queue.Queue(maxsize=max(1, cfg.writer_queue_size)) if cfg.save_video else None

    writer_thread = None
    if record_q is not None:
        writer_thread = threading.Thread(
            target=_write_video_worker,
            args=(output_video, fps, (cfg.output_width, cfg.output_height), record_q, timers, counters, engine, cfg.record_render_workers),
            daemon=True,
        )
        writer_thread.start()

    decode_executor = ThreadPoolExecutor(max_workers=max(1, cfg.decode_workers), thread_name_prefix="HistoryDecode")
    infer_executor = ThreadPoolExecutor(max_workers=max(1, cfg.infer_executor_workers), thread_name_prefix="HistoryInfer")
    started = time.perf_counter()
    tasks = [
        asyncio.create_task(_pyav_history_producer(cfg, video_path, decode_q, timers, counters, decode_executor)),
        *[
            asyncio.create_task(_pre_worker(cfg, engine, decode_q, pre_q, timers, i))
            for i in range(max(1, cfg.pre_workers))
        ],
        asyncio.create_task(_pre_order_worker(cfg, pre_q, ordered_q)),
    ]
    if parallel_engines > 1:
        infer_input_qs = [asyncio.Queue(maxsize=max(1, cfg.pre_queue_size)) for _ in range(parallel_engines)]
        infer_result_q: asyncio.Queue = asyncio.Queue(maxsize=max(1, cfg.result_queue_size))
        tasks.append(asyncio.create_task(_parallel_infer_dispatch_worker(cfg, ordered_q, infer_input_qs, counters)))
        for i in range(parallel_engines):
            tasks.append(
                asyncio.create_task(
                    _parallel_infer_worker(
                        i,
                        cfg,
                        engine_config or {},
                        fps,
                        infer_input_qs[i],
                        infer_result_q,
                        infer_executor,
                        timers,
                        counters,
                    )
                )
            )
        tasks.append(
            asyncio.create_task(
                _ordered_track_worker(cfg, engine, infer_result_q, result_q, timers, counters, parallel_engines)
            )
        )
    else:
        tasks.append(asyncio.create_task(_infer_track_worker(cfg, engine, ordered_q, result_q, timers, counters)))
    tasks.append(asyncio.create_task(_final_worker(cfg, result_q, record_q, counters, progress_callback)))
    try:
        await asyncio.gather(*tasks)
        if writer_thread is not None:
            await asyncio.to_thread(writer_thread.join, 120)
            if writer_thread.is_alive():
                raise PipelineError("writer thread did not finish")
            if counters.get("writer_error"):
                raise PipelineError(f"writer failed: {counters['writer_error']}")
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        decode_executor.shutdown(wait=True, cancel_futures=True)
        infer_executor.shutdown(wait=True, cancel_futures=True)
        engine.close()

    elapsed_s = time.perf_counter() - started
    stats = engine.get_stats()
    pipeline_profile = _build_pipeline_profile(cfg, counters, elapsed_s)
    result = HistoryVideoPipelineResult(
        video_path=str(video_path),
        output_video=str(output_video) if cfg.save_video else "",
        summary_path=str(summary_path),
        fps=fps,
        frames=int(counters.get("finalized", 0)),
        elapsed_s=elapsed_s,
        stats=stats,
        stage_timing=timers.summary(),
        pipeline_profile=pipeline_profile,
        abnormal_events=[{"count": int(counters.get("abnormal_events", 0) or 0)}],
    )
    summary_path.write_text(
        json.dumps({**asdict(result), "stats": asdict(stats)}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return result


def run_history_video_sync(
    video_path: Path,
    output_dir: Path,
    cfg: HistoryVideoPipelineConfig | None = None,
    engine_config: dict[str, Any] | None = None,
    progress_callback: Callable[[dict[str, Any]], None] | None = None,
) -> HistoryVideoPipelineResult:
    return asyncio.run(
        run_history_video(
            video_path,
            output_dir,
            cfg=cfg,
            engine_config=engine_config,
            progress_callback=progress_callback,
        )
    )
