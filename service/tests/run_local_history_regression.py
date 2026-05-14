#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
本地历史视频回归测试

目标:
1. 直接走当前 service 内部链路处理本地视频
2. 输出最新计数结果、耗时、产物路径
3. 统计批处理是否真正生效
4. 生成一份 JSON 报告, 方便后续对比

推荐运行方式:
  source /root/anaconda3/bin/activate pigcount
  cd /mnt/sdc/deepseek_vllm/算法开发/过道点数/number-of-aisle-points/service
  python tests/run_local_history_regression.py
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path
from statistics import mean
from typing import Any, Dict, List


def _normalize_debug_env() -> str | None:
    current = os.environ.get("DEBUG")
    if current is None:
        os.environ["DEBUG"] = "False"
        return None

    normalized = current.strip().lower()
    valid = {"1", "0", "true", "false", "yes", "no", "on", "off"}
    if normalized not in valid:
        os.environ["DEBUG"] = "False"
        return current
    return None


INVALID_DEBUG = _normalize_debug_env()

SERVICE_DIR = Path(__file__).resolve().parent.parent
PROJECT_ROOT = SERVICE_DIR.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import cv2  # noqa: E402

from service.core.config import settings  # noqa: E402
from service.engine.detection_engine import DetectionEngine  # noqa: E402
from service.services.history_video_service import HistoryVideoService  # noqa: E402
from service.utils.emergency_memory_guard import get_emergency_guard  # noqa: E402


def _video_meta(video_path: Path) -> Dict[str, Any]:
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        raise RuntimeError(f"无法打开视频: {video_path}")

    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    cap.release()

    duration = total_frames / fps if fps > 0 else 0.0
    return {
        "total_frames": total_frames,
        "fps": fps,
        "width": width,
        "height": height,
        "duration_seconds": duration,
        "file_size_mb": round(video_path.stat().st_size / 1024 / 1024, 2),
    }


def _provider_name(sess: Any) -> str:
    try:
        providers = sess.get_providers()
        return providers[0] if providers else "unknown"
    except Exception:
        return "unknown"


def _safe_mean(values: List[float]) -> float:
    return float(mean(values)) if values else 0.0


def _counter_to_top_list(values: List[int]) -> List[Dict[str, int]]:
    counter = Counter(values)
    return [{"batch_size": int(k), "count": int(v)} for k, v in counter.most_common()]


def _make_default_config() -> Dict[str, Any]:
    return {
        "ref_line": {
            "point_a": [0, 768],
            "point_b": [1280, 768],
            "positive_cross_direction": 1,
        }
    }


def _install_batch_probes(engine: DetectionEngine) -> Dict[str, Any]:
    probe: Dict[str, Any] = {
        "preprocess_batch_calls": 0,
        "preprocess_batch_sizes": [],
        "engine_batch_calls": 0,
        "engine_batch_sizes": [],
        "profile_batch_sizes": [],
        "frame_detection_calls": 0,
        "detector_names": [],
        "used_1280_values": [],
        "onnx_ms_values": [],
        "pre_ms_values": [],
        "det_post_ms_values": [],
        "filter_ms_values": [],
        "track_ms_values": [],
        "draw_ms_values": [],
    }

    detector = engine.yolo_detector

    if hasattr(detector, "preprocess_batch"):
        original_preprocess_batch = detector.preprocess_batch

        def wrapped_preprocess_batch(frames, use_1280=None):
            probe["preprocess_batch_calls"] += 1
            probe["preprocess_batch_sizes"].append(len(frames))
            return original_preprocess_batch(frames, use_1280=use_1280)

        detector.preprocess_batch = wrapped_preprocess_batch

    original_run_batch = engine.run_detection_batch_preprocessed

    async def wrapped_run_batch(frames, batch_tensor, metas, pre_profile_sum, use_1280=None):
        probe["engine_batch_calls"] += 1
        probe["engine_batch_sizes"].append(len(frames))
        results, profile = await original_run_batch(
            frames,
            batch_tensor,
            metas,
            pre_profile_sum,
            use_1280=use_1280,
        )
        probe["profile_batch_sizes"].append(int(profile.get("batch_size", 0) or 0))
        probe["detector_names"].append(str(profile.get("detector_name", "unknown")))
        probe["used_1280_values"].append(bool(profile.get("used_1280", False)))
        probe["onnx_ms_values"].append(float(profile.get("onnx_ms", 0.0)))
        probe["pre_ms_values"].append(float(profile.get("pre_ms", 0.0)))
        probe["det_post_ms_values"].append(float(profile.get("det_post_ms", 0.0)))
        return results, profile

    engine.run_detection_batch_preprocessed = wrapped_run_batch

    original_process_frame = engine.process_frame_with_detections

    async def wrapped_process_frame(*args, **kwargs):
        processed_frame, stats, frame_is_crowded, draw_payload = await original_process_frame(*args, **kwargs)
        probe["frame_detection_calls"] += 1
        last_profile = engine.get_last_profile()
        probe["filter_ms_values"].append(float(last_profile.get("filter_ms", 0.0)))
        probe["track_ms_values"].append(float(last_profile.get("track_ms", 0.0)))
        probe["draw_ms_values"].append(float(last_profile.get("draw_ms", 0.0)))
        return processed_frame, stats, frame_is_crowded, draw_payload

    engine.process_frame_with_detections = wrapped_process_frame

    return probe


def _build_summary(
    probe: Dict[str, Any],
    final_stats: Any,
    elapsed_seconds: float,
    video_meta: Dict[str, Any],
    need_video: bool,
    output_video_url: str,
    output_video_path: Path | None,
    abnormal_urls: List[str],
    engine: DetectionEngine,
    task_id: str,
) -> Dict[str, Any]:
    detector = engine.yolo_detector
    provider_640 = _provider_name(getattr(detector, "sess_640", None))
    provider_1280 = _provider_name(getattr(detector, "sess_1280", None))

    processed_frames = int(getattr(final_stats, "frame_count", 0) or 0)
    effective_fps = processed_frames / elapsed_seconds if elapsed_seconds > 0 else 0.0

    avg_batch_size = _safe_mean([float(v) for v in probe["engine_batch_sizes"]])
    batch_pipeline_active = (
        probe["preprocess_batch_calls"] > 0
        and probe["engine_batch_calls"] > 0
        and avg_batch_size > 1.0
    )

    summary = {
        "task_id": task_id,
        "timestamp": datetime.now().isoformat(timespec="seconds"),
        "video": video_meta,
        "need_video": need_video,
        "settings": {
            "USE_CROP_ONNX_DETECTOR": settings.USE_CROP_ONNX_DETECTOR,
            "HISTORY_INFERENCE_BATCH_SIZE": settings.HISTORY_INFERENCE_BATCH_SIZE,
            "HISTORY_WRITER_QUEUE_MAXSIZE": settings.HISTORY_WRITER_QUEUE_MAXSIZE,
            "WARMUP_ENABLED": settings.WARMUP_ENABLED,
        },
        "environment": {
            "invalid_debug_env_overridden": INVALID_DEBUG,
            "cwd": os.getcwd(),
            "video_output_dir_resolved": str(Path(settings.VIDEO_OUTPUT_DIR).resolve()),
        },
        "providers": {
            "model_640": provider_640,
            "model_1280": provider_1280,
        },
        "result": {
            "elapsed_seconds": round(elapsed_seconds, 2),
            "effective_fps": round(effective_fps, 2),
            "forward_count": int(getattr(final_stats, "forward_count", 0) or 0),
            "backward_count": int(getattr(final_stats, "backward_count", 0) or 0),
            "net_count": int(getattr(final_stats, "net_count", 0) or 0),
            "processed_frames": processed_frames,
            "output_video_url": output_video_url,
            "output_video_path": str(output_video_path) if output_video_path else "",
            "abnormal_frame_count": len(abnormal_urls),
            "abnormal_frame_urls": abnormal_urls,
        },
        "batch_probe": {
            "batch_pipeline_active": batch_pipeline_active,
            "preprocess_batch_calls": int(probe["preprocess_batch_calls"]),
            "engine_batch_calls": int(probe["engine_batch_calls"]),
            "frame_detection_calls": int(probe["frame_detection_calls"]),
            "avg_engine_batch_size": round(avg_batch_size, 2),
            "preprocess_batch_size_dist": _counter_to_top_list(probe["preprocess_batch_sizes"]),
            "engine_batch_size_dist": _counter_to_top_list(probe["engine_batch_sizes"]),
            "profile_batch_size_dist": _counter_to_top_list(probe["profile_batch_sizes"]),
            "detector_names_seen": sorted(set(probe["detector_names"])),
            "used_1280_ratio": round(
                sum(1 for v in probe["used_1280_values"] if v) / len(probe["used_1280_values"]),
                4,
            ) if probe["used_1280_values"] else 0.0,
        },
        "timing_probe_ms": {
            "avg_onnx_ms": round(_safe_mean(probe["onnx_ms_values"]), 3),
            "avg_pre_ms": round(_safe_mean(probe["pre_ms_values"]), 3),
            "avg_det_post_ms": round(_safe_mean(probe["det_post_ms_values"]), 3),
            "avg_filter_ms": round(_safe_mean(probe["filter_ms_values"]), 3),
            "avg_track_ms": round(_safe_mean(probe["track_ms_values"]), 3),
            "avg_draw_ms": round(_safe_mean(probe["draw_ms_values"]), 3),
        },
    }
    return summary


async def run_regression(video_path: Path, need_video: bool, task_id: str, report_json: Path) -> int:
    print("=" * 72)
    print("本地历史视频回归测试")
    print("=" * 72)
    print(f"视频路径: {video_path}")
    print(f"任务ID: {task_id}")
    print(f"need_video: {need_video}")
    print(f"USE_CROP_ONNX_DETECTOR: {settings.USE_CROP_ONNX_DETECTOR}")
    print(f"HISTORY_INFERENCE_BATCH_SIZE: {settings.HISTORY_INFERENCE_BATCH_SIZE}")
    if INVALID_DEBUG:
        print(f"检测到无效 DEBUG 环境变量 '{INVALID_DEBUG}', 已临时覆盖为 False")

    meta = _video_meta(video_path)
    print(
        f"视频信息: {meta['width']}x{meta['height']}, {meta['fps']}fps, "
        f"{meta['total_frames']}帧, {meta['duration_seconds']:.2f}s, {meta['file_size_mb']}MB"
    )

    service = HistoryVideoService(
        task_id=task_id,
        video_url=f"file://{video_path}",
        config=_make_default_config(),
        need_video=need_video,
    )

    output_video_url = ""
    abnormal_urls: List[str] = []
    final_stats = None
    start_time = time.time()

    try:
        service.temp_video_path = video_path
        service.detection_engine = DetectionEngine(service.config, task_id=service.task_id)
        await service.detection_engine.initialize()

        probe = _install_batch_probes(service.detection_engine)

        detector = service.detection_engine.yolo_detector
        print("模型 Provider:")
        print(f"  640: {_provider_name(getattr(detector, 'sess_640', None))}")
        print(f"  1280: {_provider_name(getattr(detector, 'sess_1280', None))}")
        print(f"  preprocess_batch: {hasattr(detector, 'preprocess_batch')}")
        print(f"  run_inference_batch_preprocessed: {hasattr(detector, 'run_inference_batch_preprocessed')}")

        final_stats = await service._process_video(video_path)
        elapsed_seconds = time.time() - start_time

        if need_video:
            output_video_url = await service._generate_output_video() or ""
        abnormal_urls = await service._save_abnormal_frames()

        summary = _build_summary(
            probe=probe,
            final_stats=final_stats,
            elapsed_seconds=elapsed_seconds,
            video_meta=meta,
            need_video=need_video,
            output_video_url=output_video_url,
            output_video_path=service.output_video_path,
            abnormal_urls=abnormal_urls,
            engine=service.detection_engine,
            task_id=task_id,
        )

        report_json.parent.mkdir(parents=True, exist_ok=True)
        report_json.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

        print("\n测试结果")
        print("-" * 72)
        print(f"耗时: {summary['result']['elapsed_seconds']}s")
        print(f"处理 FPS: {summary['result']['effective_fps']}")
        print(
            f"点数: forward={summary['result']['forward_count']}, "
            f"backward={summary['result']['backward_count']}, "
            f"net={summary['result']['net_count']}"
        )
        print(
            f"批处理是否生效: {summary['batch_probe']['batch_pipeline_active']} "
            f"(batch 调用={summary['batch_probe']['engine_batch_calls']}, "
            f"平均 batch={summary['batch_probe']['avg_engine_batch_size']})"
        )
        print(f"检测器: {', '.join(summary['batch_probe']['detector_names_seen']) or 'unknown'}")
        print(
            f"平均耗时(ms): onnx={summary['timing_probe_ms']['avg_onnx_ms']}, "
            f"pre={summary['timing_probe_ms']['avg_pre_ms']}, "
            f"filter={summary['timing_probe_ms']['avg_filter_ms']}, "
            f"track={summary['timing_probe_ms']['avg_track_ms']}, "
            f"draw={summary['timing_probe_ms']['avg_draw_ms']}"
        )
        print(f"输出视频: {summary['result']['output_video_path'] or '(未生成)'}")
        print(f"异常帧数量: {summary['result']['abnormal_frame_count']}")
        print(f"JSON 报告: {report_json}")

        return 0

    finally:
        try:
            if service.detection_engine:
                await service.detection_engine.cleanup()
        except Exception:
            pass

        try:
            get_emergency_guard().unregister_cleanup_callback(f"history_video_{service.task_id}")
        except Exception:
            pass


def main() -> int:
    parser = argparse.ArgumentParser(description="本地历史视频回归测试")
    parser.add_argument(
        "--video",
        default="/mnt/sdc/deepseek_vllm/算法开发/过道点数/测试视频.mp4",
        help="测试视频路径",
    )
    parser.add_argument(
        "--task-id",
        default=f"local_regression_{int(time.time())}",
        help="测试任务 ID",
    )
    parser.add_argument(
        "--need-video",
        action="store_true",
        default=True,
        help="生成结果视频",
    )
    parser.add_argument(
        "--no-video",
        action="store_true",
        help="仅计数, 不生成结果视频",
    )
    parser.add_argument(
        "--report-json",
        default="service/output/test_reports/latest_local_history_regression.json",
        help="测试报告 JSON 路径",
    )
    args = parser.parse_args()

    video_path = Path(args.video).resolve()
    if not video_path.exists():
        print(f"视频不存在: {video_path}")
        return 1

    need_video = False if args.no_video else bool(args.need_video)
    report_json = Path(args.report_json).resolve()

    return asyncio.run(
        run_regression(
            video_path=video_path,
            need_video=need_video,
            task_id=args.task_id,
            report_json=report_json,
        )
    )


if __name__ == "__main__":
    raise SystemExit(main())
