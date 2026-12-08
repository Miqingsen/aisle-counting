from __future__ import annotations

import threading
from pathlib import Path
from statistics import mean

import cv2
import numpy as np

from aisle_count.core.exceptions import PipelineError

VIDEO_EXTS = {".mp4", ".avi", ".mov", ".mkv", ".m4v", ".ts", ".ps"}
WORK_WIDTH = 1280
WORK_HEIGHT = 736
OUTPUT_WIDTH = 1280
OUTPUT_HEIGHT = 720


def iter_videos(path: Path) -> list[Path]:
    if path.is_file():
        return [path]
    if not path.exists():
        raise PipelineError(f"source does not exist: {path}")
    return sorted(p for p in path.rglob("*") if p.suffix.lower() in VIDEO_EXTS)


def letterbox_frame(frame: np.ndarray, width: int = WORK_WIDTH, height: int = WORK_HEIGHT) -> np.ndarray:
    h, w = frame.shape[:2]
    scale = min(width / w, height / h)
    new_w = int(round(w * scale))
    new_h = int(round(h * scale))
    resized = cv2.resize(frame, (new_w, new_h), interpolation=cv2.INTER_LINEAR)
    canvas = np.full((height, width, 3), 114, dtype=np.uint8)
    pad_x = (width - new_w) // 2
    pad_y = (height - new_h) // 2
    canvas[pad_y : pad_y + new_h, pad_x : pad_x + new_w] = resized
    return canvas


def restore_display_frame(frame: np.ndarray, width: int = OUTPUT_WIDTH, height: int = OUTPUT_HEIGHT) -> np.ndarray:
    if frame.shape[1] == width and frame.shape[0] == height:
        return frame
    if frame.shape[1] == width and frame.shape[0] > height:
        top = (frame.shape[0] - height) // 2
        return frame[top : top + height].copy()
    return cv2.resize(frame, (width, height), interpolation=cv2.INTER_LINEAR)


def resize_full_frame_to_size(frame: np.ndarray, width: int, height: int) -> np.ndarray:
    return letterbox_frame(frame, width, height)


class StageTimer:
    def __init__(self) -> None:
        self.values: dict[str, list[float]] = {}
        self.lock = threading.Lock()

    def add(self, name: str, ms: float) -> None:
        with self.lock:
            self.values.setdefault(name, []).append(float(ms))

    def summary(self) -> dict[str, dict[str, float]]:
        out: dict[str, dict[str, float]] = {}
        with self.lock:
            items = [(name, list(values)) for name, values in self.values.items()]
        for name, values in items:
            if not values:
                continue
            ordered = sorted(values)
            out[name] = {
                "avg": mean(values),
                "p95": ordered[min(len(ordered) - 1, int(len(ordered) * 0.95))],
                "min": min(values),
                "max": max(values),
            }
        return out
