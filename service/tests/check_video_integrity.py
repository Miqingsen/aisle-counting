#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
历史视频完整性检测脚本

用途:
1. 对后端封装/导出的视频做独立完整性检测
2. 分离"service链路问题"与"源视频本身损坏/不可解码"的问题
3. 输出一份 JSON 报告，便于联调和留档

推荐运行:
  source /root/anaconda3/bin/activate pigcount
  cd /mnt/sdc/deepseek_vllm/算法开发/过道点数/number-of-aisle-points/service
  python tests/check_video_integrity.py \
    --video /tmp/history_videos/196_20260417_093000_input.mp4
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

import cv2


ERROR_PATTERNS = (
    "error while decoding",
    "decode_slice_header error",
    "no frame!",
    "non-existing PPS",
    "truncated",
    "cabac decode",
    "left block unavailable",
)


def _run_ffprobe(video_path: Path) -> Dict[str, Any]:
    cmd = [
        "ffprobe",
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_streams",
        "-show_format",
        str(video_path),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    payload: Dict[str, Any] = {
        "returncode": result.returncode,
        "stderr": (result.stderr or "")[:500],
        "video_stream": {},
        "format": {},
    }
    if result.returncode == 0 and result.stdout.strip():
        info = json.loads(result.stdout)
        streams = info.get("streams") or []
        video_stream = next((s for s in streams if s.get("codec_type") == "video"), {})
        payload["video_stream"] = video_stream
        payload["format"] = info.get("format") or {}
    return payload


def _parse_fraction(value: str) -> float:
    try:
        num, den = value.split("/")
        den_f = float(den)
        return float(num) / den_f if den_f else 0.0
    except Exception:
        return 0.0


def _opencv_probe(video_path: Path) -> Dict[str, Any]:
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        return {
            "opened": False,
            "frame_count": 0,
            "fps": 0.0,
            "width": 0,
            "height": 0,
        }

    try:
        return {
            "opened": True,
            "frame_count": int(cap.get(cv2.CAP_PROP_FRAME_COUNT)),
            "fps": float(cap.get(cv2.CAP_PROP_FPS) or 0.0),
            "width": int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)),
            "height": int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)),
        }
    finally:
        cap.release()


def _scan_with_opencv(video_path: Path, retry_times: int) -> Dict[str, Any]:
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        return {
            "opened": False,
            "actual_read_frames": 0,
            "read_failures": 0,
            "failure_events": [],
            "elapsed_seconds": 0.0,
        }

    frame_idx = 0
    read_failures = 0
    consecutive = 0
    failure_events: List[Dict[str, Any]] = []
    started = time.time()

    try:
        while True:
            ret, _frame = cap.read()
            if not ret:
                read_failures += 1
                consecutive += 1
                event = {
                    "frame_idx": frame_idx,
                    "pos_frames": int(cap.get(cv2.CAP_PROP_POS_FRAMES)),
                    "pos_msec": round(float(cap.get(cv2.CAP_PROP_POS_MSEC) or 0.0), 3),
                    "consecutive_failure": consecutive,
                }
                if consecutive == 1 or consecutive >= retry_times:
                    failure_events.append(event)
                if consecutive >= retry_times:
                    break
                time.sleep(0.01)
                continue

            consecutive = 0
            frame_idx += 1
    finally:
        cap.release()

    return {
        "opened": True,
        "actual_read_frames": frame_idx,
        "read_failures": read_failures,
        "failure_events": failure_events,
        "elapsed_seconds": round(time.time() - started, 2),
    }


def _run_ffmpeg_decode_check(video_path: Path) -> Dict[str, Any]:
    cmd = [
        "ffmpeg",
        "-v",
        "warning",
        "-i",
        str(video_path),
        "-map",
        "0:v:0",
        "-f",
        "null",
        "-",
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    stderr = result.stderr or ""
    matched_lines = []
    for line in stderr.splitlines():
        lower = line.lower()
        if any(pattern.lower() in lower for pattern in ERROR_PATTERNS):
            matched_lines.append(line.strip())

    return {
        "returncode": result.returncode,
        "error_line_count": len(matched_lines),
        "sample_error_lines": matched_lines[:50],
    }


def _build_summary(
    video_path: Path,
    ffprobe_info: Dict[str, Any],
    opencv_meta: Dict[str, Any],
    scan_info: Dict[str, Any],
    ffmpeg_check: Dict[str, Any],
) -> Dict[str, Any]:
    stream = ffprobe_info.get("video_stream") or {}
    fmt = ffprobe_info.get("format") or {}

    ffprobe_nb_frames = int(stream.get("nb_frames") or 0)
    ffprobe_duration = float(stream.get("duration") or fmt.get("duration") or 0.0)
    ffprobe_avg_fps = _parse_fraction(stream.get("avg_frame_rate", "0/1"))
    ffprobe_r_fps = _parse_fraction(stream.get("r_frame_rate", "0/1"))
    ffprobe_fps = ffprobe_avg_fps or ffprobe_r_fps

    estimated_total = 0
    estimate_source = "unknown"
    if ffprobe_nb_frames > 0:
        estimated_total = ffprobe_nb_frames
        estimate_source = "ffprobe_nb_frames"
    elif ffprobe_duration > 0 and ffprobe_fps > 0:
        estimated_total = int(ffprobe_duration * ffprobe_fps)
        estimate_source = "ffprobe_duration*fps"
    elif opencv_meta.get("frame_count", 0) > 0:
        estimated_total = int(opencv_meta["frame_count"])
        estimate_source = "opencv_frame_count"

    actual_read = int(scan_info.get("actual_read_frames", 0))
    completion_ratio = round(actual_read / estimated_total, 4) if estimated_total > 0 else 0.0

    if completion_ratio >= 0.98:
        integrity_status = "good"
    elif completion_ratio >= 0.8:
        integrity_status = "warning"
    else:
        integrity_status = "bad"

    return {
        "video_path": str(video_path),
        "checked_at": datetime.now().isoformat(timespec="seconds"),
        "file_size_mb": round(video_path.stat().st_size / 1024 / 1024, 2),
        "ffprobe": {
            "returncode": ffprobe_info["returncode"],
            "nb_frames": ffprobe_nb_frames,
            "duration_sec": round(ffprobe_duration, 3),
            "avg_fps": round(ffprobe_avg_fps, 3),
            "r_fps": round(ffprobe_r_fps, 3),
            "width": int(stream.get("width") or 0),
            "height": int(stream.get("height") or 0),
        },
        "opencv_meta": opencv_meta,
        "opencv_scan": scan_info,
        "ffmpeg_decode_check": ffmpeg_check,
        "summary": {
            "estimated_total_frames": estimated_total,
            "estimate_source": estimate_source,
            "actual_read_frames": actual_read,
            "completion_ratio": completion_ratio,
            "read_failures": int(scan_info.get("read_failures", 0)),
            "ffmpeg_error_line_count": int(ffmpeg_check.get("error_line_count", 0)),
            "integrity_status": integrity_status,
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="历史视频完整性检测工具")
    parser.add_argument("--video", required=True, help="待检测视频文件路径")
    parser.add_argument(
        "--retry-times",
        type=int,
        default=5,
        help="OpenCV连续失败重试次数，默认5",
    )
    parser.add_argument(
        "--report-json",
        default="",
        help="可选：JSON报告输出路径，不传则自动落到 tests/reports",
    )
    args = parser.parse_args()

    video_path = Path(args.video).expanduser().resolve()
    if not video_path.exists():
        print(f"[ERROR] 视频不存在: {video_path}", file=sys.stderr)
        return 2

    ffprobe_info = _run_ffprobe(video_path)
    opencv_meta = _opencv_probe(video_path)
    scan_info = _scan_with_opencv(video_path, retry_times=args.retry_times)
    ffmpeg_check = _run_ffmpeg_decode_check(video_path)
    report = _build_summary(video_path, ffprobe_info, opencv_meta, scan_info, ffmpeg_check)

    if args.report_json:
        report_path = Path(args.report_json).expanduser().resolve()
    else:
        reports_dir = Path(__file__).resolve().parent / "reports"
        reports_dir.mkdir(parents=True, exist_ok=True)
        report_path = reports_dir / f"{video_path.stem}_integrity_report.json"

    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    summary = report["summary"]
    print("==========================================")
    print("视频完整性检测结果")
    print("==========================================")
    print(f"视频路径: {video_path}")
    print(f"预估总帧: {summary['estimated_total_frames']} ({summary['estimate_source']})")
    print(f"实际可读: {summary['actual_read_frames']}")
    print(f"完成比例: {summary['completion_ratio']:.4f}")
    print(f"读帧失败: {summary['read_failures']}")
    print(f"FFmpeg错误行: {summary['ffmpeg_error_line_count']}")
    print(f"完整性结论: {summary['integrity_status']}")
    print(f"JSON报告: {report_path}")
    print("==========================================")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
