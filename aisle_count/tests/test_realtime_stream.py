from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from aisle_count.pipeline.realtime_stream_pipeline import (
    RealtimeFrameResult,
    RealtimeStreamConfig,
    result_to_dict,
    run_realtime_stream,
)


def build_config(args: argparse.Namespace) -> RealtimeStreamConfig:
    output_path = ""
    if not args.no_save_video:
        args.output_dir.mkdir(parents=True, exist_ok=True)
        source_name = Path(str(args.source).split("?")[0]).stem or "rtsp_stream"
        output_path = str(args.output_dir / f"{source_name}_realtime_count.mp4")
    return RealtimeStreamConfig(
        decode_width=max(1, int(args.decode_width)),
        decode_height=max(1, int(args.decode_height)),
        rtsp_transport=args.rtsp_transport,
        fps=float(args.fps),
        read_timeout_s=max(0.001, float(args.read_timeout_s)),
        max_frames=max(0, int(args.max_frames or 0)),
        save_video=not args.no_save_video,
        output_path=output_path,
        log_every=max(0, int(args.log_every)),
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="模拟实时流点数测试，支持本地视频或 RTSP/HTTP 流")
    parser.add_argument("--source", required=True, help="本地视频路径或 rtsp/http 流地址")
    parser.add_argument("--output-dir", type=Path, default=PROJECT_ROOT / "outputs" / "test_realtime_stream")
    parser.add_argument("--no-save-video", action="store_true", help="只计数，不输出可视化视频")
    parser.add_argument("--max-frames", type=int, default=0)
    parser.add_argument("--decode-width", type=int, default=1280)
    parser.add_argument("--decode-height", type=int, default=720)
    parser.add_argument("--fps", type=float, default=25.0)
    parser.add_argument("--rtsp-transport", default="tcp")
    parser.add_argument("--read-timeout-s", type=float, default=1.0)
    parser.add_argument("--log-every", type=int, default=100)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    cfg = build_config(args)
    last_frame: RealtimeFrameResult | None = None

    def on_frame(result: RealtimeFrameResult, _frame) -> None:
        nonlocal last_frame
        last_frame = result
        if cfg.log_every > 0 and result.frame_idx % cfg.log_every == 0:
            stats = result.stats
            print(
                "frame={} forward={} backward={} net={} elapsed={:.2f}s".format(
                    result.frame_idx,
                    stats.forward_count,
                    stats.backward_count,
                    stats.net_count,
                    result.elapsed_s,
                ),
                flush=True,
            )

    result = run_realtime_stream(args.source, cfg=cfg, on_frame=on_frame)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    summary_path = args.output_dir / "realtime_summary.json"
    row = result_to_dict(result)
    row["last_frame"] = asdict(last_frame) if last_frame is not None else None
    summary_path.write_text(json.dumps(row, ensure_ascii=False, indent=2), encoding="utf-8")
    stats = result.stats
    print(
        "realtime done: frames={} forward={} backward={} net={} elapsed={:.2f}s output_video={}".format(
            result.frames,
            stats.forward_count,
            stats.backward_count,
            stats.net_count,
            result.elapsed_s,
            result.output_video,
        ),
        flush=True,
    )
    print(f"summary={summary_path}", flush=True)


if __name__ == "__main__":
    main()
