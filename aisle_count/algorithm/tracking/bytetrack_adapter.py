# -*- coding: utf-8 -*-
"""Ultralytics BYTETracker 适配层。

该模块把项目内部的检测结果格式转换为 BYTETracker 需要的输入，
并把 BYTETracker 输出重新整理为 raw id、tlwh、score、cls_id。
上层 StableTrackManager 只依赖这里暴露的轻量接口，不直接依赖 Ultralytics 的内部数据结构。
"""

from __future__ import annotations

import inspect
from types import SimpleNamespace

import numpy as np
from ultralytics.trackers.byte_tracker import BYTETracker


class TrackerDetections:
    def __init__(self, detections: list) -> None:
        if detections:
            rows = np.asarray(detections, dtype=np.float32).reshape(-1, 6)
            tlwh = rows[:, :4]
            xyxy = tlwh.copy()
            xyxy[:, 2] = xyxy[:, 0] + xyxy[:, 2]
            xyxy[:, 3] = xyxy[:, 1] + xyxy[:, 3]
            xywh = tlwh.copy()
            xywh[:, 0] = tlwh[:, 0] + tlwh[:, 2] / 2.0
            xywh[:, 1] = tlwh[:, 1] + tlwh[:, 3] / 2.0
            self.xyxy = xyxy.astype(np.float32)
            self.xywh = xywh.astype(np.float32)
            self.conf = rows[:, 4].astype(np.float32)
            self.cls = rows[:, 5].astype(np.float32)
        else:
            self.xyxy = np.zeros((0, 4), dtype=np.float32)
            self.xywh = np.zeros((0, 4), dtype=np.float32)
            self.conf = np.zeros((0,), dtype=np.float32)
            self.cls = np.zeros((0,), dtype=np.float32)

    def __len__(self) -> int:
        return int(self.conf.shape[0])

    def __getitem__(self, idx) -> "TrackerDetections":
        out = object.__new__(TrackerDetections)
        out.xyxy = np.asarray(self.xyxy[idx], dtype=np.float32).reshape(-1, 4)
        out.xywh = np.asarray(self.xywh[idx], dtype=np.float32).reshape(-1, 4)
        out.conf = np.asarray(self.conf[idx], dtype=np.float32).reshape(-1)
        out.cls = np.asarray(self.cls[idx], dtype=np.float32).reshape(-1)
        return out


def _near_border_xyxy(bbox, img_w, img_h, border_thresh=30):
    x1, y1, x2, y2 = bbox
    return x1 < border_thresh or y1 < border_thresh or (img_w - x2) < border_thresh or (img_h - y2) < border_thresh


def _boxes_mask_and_track_overlap(mask, trk_tlwh) -> bool:
    arr = np.asarray(mask)
    if arr.ndim != 2 or not arr.any():
        return False
    img_h, img_w = arr.shape
    x, y, w, h = [float(v) for v in trk_tlwh]
    x1 = max(0, int(x))
    y1 = max(0, int(y))
    x2 = min(img_w, int(x + w))
    y2 = min(img_h, int(y + h))
    if x1 >= x2 or y1 >= y2:
        return False
    return bool(arr[y1:y2, x1:x2].any()) and not _near_border_xyxy((x1, y1, x2, y2), img_w, img_h)


class UltralyticsByteTrackAdapter:
    class TrackState:
        Tracked = 1
        Lost = 2
        Removed = 3

    class TrackView:
        def __init__(self, row, state: int) -> None:
            x1, y1, x2, y2, raw_id, score, cls_id = row[:7]
            self.track_id = int(round(float(raw_id)))
            self.tlwh = np.asarray([x1, y1, x2 - x1, y2 - y1], dtype=np.float32)
            self.smooth_tlwh = self.tlwh
            self.score = float(score)
            self.cls_id = int(round(float(cls_id)))
            self.state = state
            self.time_since_update = 0 if state == UltralyticsByteTrackAdapter.TrackState.Tracked else 1
            self.accumulative_update_frames = 1000

    def __init__(self, cfg: dict, fps: float = 25.0) -> None:
        args = SimpleNamespace(
            track_high_thresh=float(cfg.get("track_high_thresh", cfg.get("conf", 0.45))),
            track_low_thresh=float(cfg.get("track_low_thresh", 0.1)),
            new_track_thresh=float(cfg.get("new_track_thresh", cfg.get("min_new_track_score", 0.6))),
            track_buffer=int(cfg.get("track_buffer", 30)),
            match_thresh=float(cfg.get("match_thresh", 0.8)),
            fuse_score=bool(cfg.get("fuse_score", True)),
        )
        tracker_params = inspect.signature(BYTETracker.__init__).parameters
        if "frame_rate" in tracker_params:
            self.tracker = BYTETracker(args, frame_rate=int(round(fps)) if fps > 0 else 25)
        else:
            self.tracker = BYTETracker(args)
        self.image_size = None
        self.latest_raw_detections = []
        self.occlusion_det_result = False
        self._tracks: list[UltralyticsByteTrackAdapter.TrackView] = []
        self._prev_active_tracks: dict[int, np.ndarray] = {}

    @property
    def tracks(self):
        return self._tracks

    @tracks.setter
    def tracks(self, value):
        # 检测过滤逻辑可能会回写裁剪后的轨迹列表。这里保留可写属性，
        # 但只同步适配层视图，不直接修改 Ultralytics BYTETracker 的内部列表。
        self._tracks = list(value)

    def set_image_size(self, image_size):
        self.image_size = image_size

    def update_raw_detections(self, detections):
        self.latest_raw_detections = detections

    def get_occlusion_det(self) -> bool:
        return bool(self.occlusion_det_result)

    def update(self, detections, other_boxes_mask=None, frame_id=0):
        # other_boxes_mask 表示 human/board 等非计数类别的遮挡区域。
        # 当上一帧活跃 raw track 在这些区域消失时，向上层报告一次遮挡迹象。
        mask = np.asarray(other_boxes_mask) if other_boxes_mask is not None else np.zeros((0, 0), dtype=bool)
        self.occlusion_det_result = False
        prev_active_tracks = dict(self._prev_active_tracks)
        tracks = self.tracker.update(TrackerDetections(detections), img=None)
        rows = np.asarray(tracks, dtype=np.float32).reshape(-1, tracks.shape[-1]) if tracks is not None and len(tracks) else np.zeros((0, 7), dtype=np.float32)
        result = []
        active_views = []
        for row in rows:
            if row.shape[0] < 7:
                continue
            x1, y1, x2, y2, raw_id, score, cls_id = row[:7]
            tlwh = [float(x1), float(y1), float(x2 - x1), float(y2 - y1)]
            raw_id_i = int(round(float(raw_id)))
            cls_i = int(round(float(cls_id)))
            score_f = float(score)
            result.append((raw_id_i, tlwh, score_f, cls_i))
            active_views.append(self.TrackView(row, self.TrackState.Tracked))
        lost_views = []
        for trk in getattr(self.tracker, "lost_stracks", []):
            try:
                x, y, w, h = [float(v) for v in trk.tlwh]
                row = np.asarray([x, y, x + w, y + h, trk.track_id, trk.score, getattr(trk, "cls", 0)], dtype=np.float32)
                lost_views.append(self.TrackView(row, self.TrackState.Lost))
            except Exception:
                continue
        current_active_ids = {view.track_id for view in active_views}
        for lost_id, lost_tlwh in prev_active_tracks.items():
            if lost_id not in current_active_ids and _boxes_mask_and_track_overlap(mask, lost_tlwh):
                self.occlusion_det_result = True
                break
        self._prev_active_tracks = {view.track_id: view.tlwh.copy() for view in active_views}
        self._tracks = active_views + lost_views
        return result
