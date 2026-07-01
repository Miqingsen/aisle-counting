from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from service import (
    HistoryCountingJob,
    HistoryCountingService,
    RealtimeCountingJob,
    RealtimeCountingService,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="测试 service 包装层")
    parser.add_argument("--mode", choices=("history", "realtime"), required=True)
    parser.add_argument("--source", required=True)
    parser.add_argument("--output-dir", type=Path, default=PROJECT_ROOT / "outputs" / "test_service_wrappers")
    parser.add_argument("--save-video", action="store_true")
    parser.add_argument("--max-frames", type=int, default=0)
    parser.add_argument("--log-every", type=int, default=100)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if args.mode == "history":
        summary = HistoryCountingService().run(
            HistoryCountingJob(
                source=args.source,
                output_dir=str(args.output_dir),
                save_video=args.save_video,
                max_frames=args.max_frames,
                log_every=args.log_every,
            )
        )
        print(
            "history service done: videos={} frames={} total_net={} summary={}".format(
                len(summary.videos),
                summary.total_frames,
                summary.total_net,
                summary.summary_path,
            ),
            flush=True,
        )
        for item in summary.videos:
            print(
                "  {} frames={} forward={} backward={} net={} output_video={}".format(
                    Path(item.video_path).name,
                    item.frames,
                    item.stats.forward_count,
                    item.stats.backward_count,
                    item.stats.net_count,
                    item.output_video,
                ),
                flush=True,
            )
    else:
        summary = RealtimeCountingService().run(
            RealtimeCountingJob(
                source=args.source,
                output_dir=str(args.output_dir),
                save_video=args.save_video,
                max_frames=args.max_frames,
                log_every=args.log_every,
            )
        )
        stats = summary.result.stats
        print(
            "realtime service done: frames={} forward={} backward={} net={} output_video={} summary={}".format(
                summary.result.frames,
                stats.forward_count,
                stats.backward_count,
                stats.net_count,
                summary.result.output_video,
                summary.summary_path,
            ),
            flush=True,
        )


if __name__ == "__main__":
    main()
