from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from dataclasses import asdict
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from aisle_count.pipeline.history_video_pipeline import HistoryVideoPipelineConfig, iter_videos, run_history_video_sync
from aisle_count.engine.counting_engine import CountingEngine

EXPECTED_SUFFIX_RE = re.compile(r"_(?P<expected>-?\d+)$")
TRACE_OUTPUT_DIR: Path | None = None
TRACE_VIDEO_STEM: str | None = None
_ORIGINAL_ENGINE_CLOSE = CountingEngine.close


def _write_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    keys: list[str] = []
    for row in rows:
        for key in row.keys():
            if key not in keys:
                keys.append(key)
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=keys)
        writer.writeheader()
        writer.writerows(rows)


def _stable_tracks_rows(engine: CountingEngine) -> list[dict]:
    manager = engine.stable_manager
    if manager is None:
        return []
    rows: list[dict] = []
    for stable_id, stable in sorted(manager.stable_tracks.items()):
        history = sorted(list(stable.history), key=lambda obs: obs.frame_idx)
        first = history[0] if history else None
        last = history[-1] if history else stable.last_obs
        raw_ids = sorted({obs.raw_id for obs in history})
        rows.append({
            "stable_id": stable_id,
            "state": stable.state,
            "raw_id": "" if stable.raw_id is None else stable.raw_id,
            "raw_ids": "|".join(str(x) for x in raw_ids),
            "first_frame": "" if first is None else first.frame_idx,
            "last_frame": "" if last is None else last.frame_idx,
            "frames": len(history),
            "first_x": "" if first is None else round(first.cx, 2),
            "first_y": "" if first is None else round(first.cy, 2),
            "last_x": "" if last is None else round(last.cx, 2),
            "last_y": "" if last is None else round(last.cy, 2),
            "last_seen": stable.last_seen,
            "cache_since": "" if stable.cache_since is None else stable.cache_since,
            "counted": int(bool(stable.counted)),
            "ghost_counted": int(bool(stable.ghost_counted)),
            "directions": "|".join(sorted(stable.counted_directions)),
            "last_side": "" if stable.last_side is None else stable.last_side,
            "destroy_reason": stable.destroy_reason,
        })
    return rows


def _history_rows(engine: CountingEngine) -> list[dict]:
    manager = engine.stable_manager
    if manager is None:
        return []
    rows: list[dict] = []
    for stable_id, stable in sorted(manager.stable_tracks.items()):
        for obs in sorted(list(stable.history), key=lambda x: x.frame_idx):
            rows.append({
                "stable_id": stable_id,
                "raw_id": obs.raw_id,
                "frame": obs.frame_idx,
                "x": round(obs.cx, 2),
                "y": round(obs.cy, 2),
                "score": round(obs.score, 4),
                "w": round(obs.width, 2),
                "h": round(obs.height, 2),
                "area": round(obs.area, 2),
            })
    return rows


def _raw_history_rows(engine: CountingEngine) -> list[dict]:
    manager = engine.stable_manager
    if manager is None:
        return []
    rows: list[dict] = []
    for raw_id, raw in sorted(manager.raw_tracks.items()):
        for obs in sorted(list(raw.history), key=lambda x: x.frame_idx):
            rows.append({
                "raw_id": raw_id,
                "stable_id": "" if raw.stable_id is None else raw.stable_id,
                "frame": obs.frame_idx,
                "x": round(obs.cx, 2),
                "y": round(obs.cy, 2),
                "score": round(obs.score, 4),
                "w": round(obs.width, 2),
                "h": round(obs.height, 2),
                "area": round(obs.area, 2),
                "consecutive_seen": raw.consecutive_seen,
                "born_in_center": int(bool(raw.born_in_center)),
            })
    return rows


def _close_with_trace(self: CountingEngine) -> None:
    if TRACE_OUTPUT_DIR is not None and TRACE_VIDEO_STEM and self.stable_manager is not None:
        events = list(self.stable_manager.events)
        tracks = _stable_tracks_rows(self)
        history = _history_rows(self)
        raw_history = _raw_history_rows(self)
        (TRACE_OUTPUT_DIR / f"{TRACE_VIDEO_STEM}_events.json").write_text(json.dumps(events, ensure_ascii=False, indent=2), encoding="utf-8")
        (TRACE_OUTPUT_DIR / f"{TRACE_VIDEO_STEM}_tracks.json").write_text(json.dumps(tracks, ensure_ascii=False, indent=2), encoding="utf-8")
        (TRACE_OUTPUT_DIR / f"{TRACE_VIDEO_STEM}_history.json").write_text(json.dumps(history, ensure_ascii=False, indent=2), encoding="utf-8")
        (TRACE_OUTPUT_DIR / f"{TRACE_VIDEO_STEM}_raw_history.json").write_text(json.dumps(raw_history, ensure_ascii=False, indent=2), encoding="utf-8")
        _write_csv(TRACE_OUTPUT_DIR / f"{TRACE_VIDEO_STEM}_events.csv", events)
        _write_csv(TRACE_OUTPUT_DIR / f"{TRACE_VIDEO_STEM}_tracks.csv", tracks)
        _write_csv(TRACE_OUTPUT_DIR / f"{TRACE_VIDEO_STEM}_history.csv", history)
        _write_csv(TRACE_OUTPUT_DIR / f"{TRACE_VIDEO_STEM}_raw_history.csv", raw_history)
    _ORIGINAL_ENGINE_CLOSE(self)



def parse_expected_count(video: Path) -> int | None:
    match = EXPECTED_SUFFIX_RE.search(video.stem)
    return int(match.group("expected")) if match else None


def build_config(args: argparse.Namespace) -> HistoryVideoPipelineConfig:
    return HistoryVideoPipelineConfig(
        save_video=not args.no_save_video,
        max_frames=max(0, int(args.max_frames or 0)),
        decode_workers=max(1, int(args.decode_workers)),
        pre_workers=max(1, int(args.pre_workers)),
        infer_batch_size=max(1, int(args.infer_batch_size)),
        decode_queue_size=max(1, int(args.decode_queue_size)),
        pre_queue_size=max(1, int(args.pre_queue_size)),
        result_queue_size=max(1, int(args.result_queue_size)),
        writer_queue_size=max(1, int(args.writer_queue_size)),
        infer_executor_workers=max(1, int(args.infer_executor_workers)),
        record_render_workers=max(1, int(args.record_render_workers)),
        parallel_infer_engines=max(1, int(args.parallel_infer_engines)),
        parallel_dispatch_batch_size=max(1, int(args.parallel_dispatch_batch_size)),
        log_every=max(0, int(args.log_every)),
    )


def print_summary(rows: list[dict]) -> None:
    if not rows:
        return
    print("\n历史视频点数汇总:", flush=True)
    print("video,expected,net,diff,forward,backward,frames,elapsed_s,pipeline_fps,processed,finalized,dispatch_batch_avg,output_video", flush=True)
    comparable = 0
    matched = 0
    total_frames = 0
    total_elapsed_s = 0.0
    for row in rows:
        expected = row.get("expected")
        net = row.get("net")
        diff = ""
        if expected is not None and net is not None:
            comparable += 1
            diff_value = int(net) - int(expected)
            diff = str(diff_value)
            if diff_value == 0:
                matched += 1
        frames = int(row.get("frames", 0) or 0)
        elapsed_s = float(row.get("elapsed_s", 0.0) or 0.0)
        total_frames += frames
        total_elapsed_s += elapsed_s
        print("{},{},{},{},{},{},{},{:.2f},{:.2f},{},{},{:.2f},{}".format(
            row.get("video", ""),
            expected if expected is not None else "",
            net if net is not None else "",
            diff,
            row.get("forward", ""),
            row.get("backward", ""),
            frames,
            elapsed_s,
            float(row.get("pipeline_fps", 0.0) or 0.0),
            row.get("processed", ""),
            row.get("finalized", ""),
            float(row.get("dispatch_batch_avg", 0.0) or 0.0),
            row.get("output_video", ""),
        ), flush=True)
    if comparable:
        print("mismatch={}/{}".format(comparable - matched, comparable), flush=True)
    if total_elapsed_s > 0:
        print(
            "pipeline_speed: videos={} frames={} elapsed_s={:.2f} avg_fps={:.2f}".format(
                len(rows),
                total_frames,
                total_elapsed_s,
                total_frames / total_elapsed_s,
            ),
            flush=True,
        )


def build_engine_config(args: argparse.Namespace) -> dict:
    return {
        "visualization_mode": args.visualization_mode,
        "raw_visual_min_age": max(0, int(args.raw_visual_min_age)),
    }


def run_history_tests(
    videos: list[Path],
    output_dir: Path,
    cfg: HistoryVideoPipelineConfig,
    engine_config: dict | None = None,
    save_trace: bool = False,
) -> list[dict]:
    global TRACE_OUTPUT_DIR, TRACE_VIDEO_STEM
    output_dir.mkdir(parents=True, exist_ok=True)
    rows: list[dict] = []
    summaries: list[dict] = []
    if save_trace:
        CountingEngine.close = _close_with_trace
    try:
        for idx, video in enumerate(videos, 1):
            print("\n===== [{}/{}] {} =====".format(idx, len(videos), video), flush=True)
            TRACE_OUTPUT_DIR = output_dir if save_trace else None
            TRACE_VIDEO_STEM = video.stem if save_trace else None
            result = run_history_video_sync(video, output_dir, cfg=cfg, engine_config=engine_config)
            stats = result.stats
            expected = parse_expected_count(video)
            diff = None if expected is None else stats.net_count - expected
            profile = result.pipeline_profile or {}
            row = {
            "video": video.name,
            "video_path": str(video),
            "expected": expected,
            "forward": stats.forward_count,
            "backward": stats.backward_count,
            "net": stats.net_count,
            "diff": diff,
            "frames": result.frames,
            "elapsed_s": result.elapsed_s,
            "pipeline_fps": float(profile.get("final_fps", 0.0) or 0.0),
            "processed": int(profile.get("processed", 0) or 0),
            "finalized": int(profile.get("finalized", 0) or 0),
            "decoded": int(profile.get("decoded", 0) or 0),
            "infer_completed": int(profile.get("infer_completed", 0) or 0),
            "dispatch_batch_avg": float(profile.get("dispatch_batch_avg", 0.0) or 0.0),
            "output_video": result.output_video,
            "summary_path": result.summary_path,
            }
            rows.append(row)
            summaries.append({**asdict(result), "stats": asdict(stats), "expected_net": expected, "net_diff": diff})
            print(
            "{}: forward={} backward={} net={} expected={} diff={} frames={} elapsed={:.2f}s pipeline_fps={:.2f} processed={} finalized={} dispatch_batch_avg={:.2f}".format(
                video.name,
                stats.forward_count,
                stats.backward_count,
                stats.net_count,
                expected if expected is not None else "-",
                diff if diff is not None else "-",
                result.frames,
                result.elapsed_s,
                row["pipeline_fps"],
                row["processed"],
                row["finalized"],
                row["dispatch_batch_avg"],
            ),
            flush=True,
            )
    finally:
        TRACE_OUTPUT_DIR = None
        TRACE_VIDEO_STEM = None
        CountingEngine.close = _ORIGINAL_ENGINE_CLOSE
    index_path = output_dir / "summary_all.json"
    index_path.write_text(json.dumps(summaries, ensure_ascii=False, indent=2), encoding="utf-8")
    print_summary(rows)
    print("summary={}".format(index_path), flush=True)
    return rows


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="模拟历史视频点数测试")
    parser.add_argument("--video-path", type=Path, default=None, help="单个视频路径")
    parser.add_argument("--video-dir", type=Path, default=None, help="视频目录，递归查找")
    parser.add_argument("--output-dir", type=Path, default=PROJECT_ROOT / "outputs" / "test_local_video")
    parser.add_argument("--no-save-video", action="store_true", help="只计数，不输出可视化视频")
    parser.add_argument("--max-frames", type=int, default=0)
    parser.add_argument("--decode-workers", type=int, default=4)
    parser.add_argument("--pre-workers", type=int, default=4)
    parser.add_argument("--infer-batch-size", type=int, default=8)
    parser.add_argument("--decode-queue-size", type=int, default=8)
    parser.add_argument("--pre-queue-size", type=int, default=8)
    parser.add_argument("--result-queue-size", type=int, default=16)
    parser.add_argument("--writer-queue-size", type=int, default=32)
    parser.add_argument("--infer-executor-workers", type=int, default=4)
    parser.add_argument("--record-render-workers", type=int, default=2)
    parser.add_argument("--parallel-infer-engines", type=int, default=4)
    parser.add_argument("--parallel-dispatch-batch-size", type=int, default=8)
    parser.add_argument("--log-every", type=int, default=100)
    parser.add_argument("--visualization-mode", default="original", choices=["original", "stable_points"], help="可视化模式，stable_points 接近旧 tmp 的点+ID 调试视图")
    parser.add_argument("--raw-visual-min-age", type=int, default=10, help="未绑定 stable 的 raw id 至少存在多少帧后才显示")
    parser.add_argument("--save-trace", action="store_true", help="保存 events/tracks/history 调试文件")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if bool(args.video_path) == bool(args.video_dir):
        raise SystemExit("please provide exactly one of --video-path or --video-dir")
    source = args.video_path or args.video_dir
    assert source is not None
    videos = iter_videos(source)
    if not videos:
        raise SystemExit("no videos found: {}".format(source))
    rows = run_history_tests(videos, args.output_dir, build_config(args), build_engine_config(args), save_trace=args.save_trace)
    failed = any(row.get("diff") not in (None, 0) for row in rows)
    raise SystemExit(1 if failed else 0)


if __name__ == "__main__":
    main()
