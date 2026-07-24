from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np
import yaml

from aisle_count.algorithm.detection.geometry import point_side
from aisle_count.algorithm.detection.yolo_onnx_letterbox_detector import YoloOnnxLetterboxDetector
from aisle_count.algorithm.tracking.bytetrack_adapter import UltralyticsByteTrackAdapter
from aisle_count.algorithm.tracking.stable_track_manager import (
    StableTrackManager,
    build_stable_args,
    observations_from_tracked,
    stable_result_from_tracked,
)
from aisle_count.core.config import settings
from aisle_count.core.exceptions import DetectionError
from aisle_count.core.logger import get_logger

logger = get_logger("counting_engine")


@dataclass
class CountingStats:
    forward_count: int = 0
    backward_count: int = 0
    net_count: int = 0
    total_tracked: int = 0
    is_crowded: bool = False
    frame_count: int = 0


class CountingEngine:
    """检测、跟踪和过线计数的统一入口。

    该模块只处理算法状态，不依赖 FastAPI、HTTP、RTSP 或文件写入。
    历史视频、实时流和 WebSocket 兼容链路都通过这里复用同一套检测、ByteTrack、stable id 和计数逻辑。
    """

    def __init__(self, config: dict[str, Any] | None = None, task_id: str = "") -> None:
        self.config = config or {}
        self.task_id = task_id
        self.initialized = False
        self.cfg: dict[str, Any] = {}
        self.skip_detector_init = bool(self.config.get("skip_detector_init", False))

        self.yolo_detector: YoloOnnxLetterboxDetector | None = None
        self.tracker: UltralyticsByteTrackAdapter | None = None
        self.stable_manager: StableTrackManager | None = None
        self.ref_line_points: dict[str, tuple[int, int]] = {}
        self.display_config: dict[str, Any] = {}
        self.positive_direction = 1
        self.pos_count = 0
        self.back_count = 0
        self.frame_count = 0
        self.pig_cross_state: dict[int, int] = {}
        self.max_tracked_objects = 500
        self.track_state_cleanup_interval = 100
        self.occlusion_detected = False
        self.last_profile: dict[str, Any] = {}

    @staticmethod
    def _merge_config(base: dict[str, Any], override: dict[str, Any]) -> None:
        for key, value in override.items():
            if key in base and isinstance(base[key], dict) and isinstance(value, dict):
                CountingEngine._merge_config(base[key], value)
            else:
                base[key] = value

    @staticmethod
    def _line_side_sign(side_value: float, line_length: float) -> int:
        eps = max(1e-6, line_length * 0.5)
        if side_value > eps:
            return 1
        if side_value < -eps:
            return -1
        return 0

    def initialize(self) -> None:
        try:
            # 初始化顺序保持为 detector -> ByteTrack -> stable manager。
            # tracker 参数和 stable 参数都来自 properties.yaml，可由任务 config 临时覆盖。
            self._load_config()
            detector_cfg = self.cfg.get("detector", {})
            tracker_cfg = self.cfg.get("tracker", {})
            classes_path = str(settings.path(detector_cfg.get("classes_path", settings.classes_path)))
            model_path_1280 = str(settings.path(detector_cfg.get("model_path_1280", settings.onnx_model_path_1280)))
            conf_thr = float(detector_cfg.get("det_low_thresh", detector_cfg.get("conf_thr", 0.1)))
            fps = float(self.config.get("fps", self.config.get("source_fps", settings.video_record_fps)) or 25.0)

            self.yolo_detector = YoloOnnxLetterboxDetector(
                model_path_640=model_path_1280,
                model_path_1280=model_path_1280,
                conf_thr=conf_thr,
                class_path=classes_path,
                force_model_size=1280,
                nms_iou_thresh=float(detector_cfg.get("nms_iou_thresh", 0.5)),
                load_sessions=not self.skip_detector_init,
            )
            self.tracker = UltralyticsByteTrackAdapter(tracker_cfg, fps=fps)
            self.stable_manager = StableTrackManager(
                build_stable_args(self.cfg.get("stable_tracker", {})),
                fps=fps,
            )
            self.initialized = True
        except Exception as exc:
            raise DetectionError(f"initialize counting engine failed: {exc}") from exc

    def _load_config(self) -> None:
        config_path = settings.path(self.config.get("config_path", settings.detector_config_path))
        with open(config_path, "r", encoding="utf-8") as f:
            self.cfg = yaml.safe_load(f) or {}
        if self.config:
            self._merge_config(self.cfg, self.config)
        ref_line_cfg = self.cfg.get("ref_line", {})
        self.ref_line_points = {
            "point_a": tuple(ref_line_cfg.get("point_a", [640, 0])),
            "point_b": tuple(ref_line_cfg.get("point_b", [640, settings.realtime_decode_height])),
        }
        positive_cross_dir = ref_line_cfg.get("positive_cross_direction", 1)
        if positive_cross_dir not in (1, -1):
            positive_cross_dir = 1
        self.positive_direction = int(positive_cross_dir)
        self.display_config = self.cfg.get("display", {})

    def _ensure_initialized(self) -> None:
        if not self.initialized:
            raise DetectionError("counting engine is not initialized")
        if self.tracker is None or self.stable_manager is None:
            raise DetectionError("counting engine components are missing")

    def _ensure_detector_object(self) -> None:
        self._ensure_initialized()
        if self.yolo_detector is None:
            raise DetectionError("counting engine detector is not initialized")

    def _ensure_detector_sessions(self) -> None:
        self._ensure_initialized()
        if self.yolo_detector is None or getattr(self.yolo_detector, "load_sessions", True) is False:
            raise DetectionError("counting engine detector is not initialized")

    def _ensure_frame_state(self, frame: np.ndarray) -> None:
        if self.frame_count != 0:
            return
        h, w = frame.shape[:2]
        self.tracker.set_image_size((w, h))
        if self.yolo_detector is not None:
            self.yolo_detector.set_img_area((h, w))

    def preprocess_batch(self, frames: list[np.ndarray], use_1280: bool = True):
        self._ensure_detector_object()
        return self.yolo_detector.preprocess_batch(frames, use_1280=use_1280)

    def run_detection_batch(self, frames: list[np.ndarray], use_1280: bool = True):
        self._ensure_detector_sessions()
        if not frames:
            return [], {}
        self._ensure_frame_state(frames[0])
        return self.yolo_detector.run_inference_batch(frames, use_1280=use_1280)

    def run_detection_batch_preprocessed(
        self,
        frames: list[np.ndarray],
        batch_tensor: np.ndarray,
        metas: list,
        pre_profile_sum: dict[str, Any],
        use_1280: bool = True,
    ):
        self._ensure_detector_sessions()
        if not frames:
            return [], {}
        self._ensure_frame_state(frames[0])
        return self.yolo_detector.run_inference_batch_preprocessed(
            batch_tensor,
            metas,
            pre_profile_sum,
            use_1280=use_1280,
        )

    def process_frame(self, frame: np.ndarray, skip_draw: bool = False):
        self._ensure_detector_sessions()
        self._ensure_frame_state(frame)
        t0 = time.perf_counter()
        detection_result = self.yolo_detector.run_inference(frame, use_1280=True)
        detector_profile = getattr(self.yolo_detector, "last_profile", {}) or {}
        canvas, stats, _, draw_payload = self.process_frame_with_detections(
            frame,
            detection_result,
            detector_profile=detector_profile,
            skip_draw=skip_draw,
            update_model_selection=True,
        )
        self.last_profile["engine_total_ms"] = (time.perf_counter() - t0) * 1000.0
        return canvas, stats, draw_payload

    def process_frame_with_detections(
        self,
        frame: np.ndarray,
        detection_result,
        detector_profile: dict[str, Any] | None = None,
        skip_draw: bool = False,
        update_model_selection: bool = False,
    ):
        self._ensure_initialized()
        self._ensure_frame_state(frame)
        t_start = time.perf_counter()
        boxes_xyxy, scores, cls_ids, other_boxes_mask = detection_result

        # ByteTrack 使用 tlwh 格式，检测器输出为 xyxy，这里统一做坐标格式转换。
        t_filter_start = time.perf_counter()
        detections, xywh_original_dets = self._detections_for_tracking(boxes_xyxy, scores, cls_ids)
        t_filter_end = time.perf_counter()

        # raw id 由 ByteTrack 产生；stable id 和过线计数由 StableTrackManager 维护。
        t_track_start = time.perf_counter()
        self.tracker.update_raw_detections(xywh_original_dets)
        tracked = self.tracker.update(detections, other_boxes_mask, self.frame_count + 1)
        self.occlusion_detected = bool(self.tracker.get_occlusion_det())
        if update_model_selection and self.yolo_detector is not None:
            self.yolo_detector.update_selected_sess(tracked)
        frame_is_crowded = self.yolo_detector.estimate_crowded(tracked) if self.yolo_detector is not None else self._estimate_crowded_from_tracked(tracked, frame)
        stable_result = self._update_stable_counting_state(tracked)
        display_result = self._select_display_result(stable_result)
        visualization_snapshot = self._build_visualization_snapshot(display_result, tracked)
        t_track_end = time.perf_counter()

        draw_payload = None
        draw_ms = 0.0
        if skip_draw:
            # 历史流水线可选择把绘制延后到写视频线程，避免推理线程承担渲染开销。
            canvas = frame
            draw_payload = {
                "frame": frame,
                "filtered_result": display_result,
                "forward_count": self.pos_count,
                "backward_count": self.back_count,
                "visualization_snapshot": visualization_snapshot,
            }
        else:
            t_draw_start = time.perf_counter()
            canvas = self.render_frame(
                frame,
                display_result,
                self.pos_count,
                self.back_count,
                visualization_snapshot=visualization_snapshot,
            )
            draw_ms = (time.perf_counter() - t_draw_start) * 1000

        self.frame_count += 1
        if self.frame_count % self.track_state_cleanup_interval == 0:
            self._cleanup_tracking_states(stable_result)

        stats = CountingStats(
            forward_count=self.pos_count,
            backward_count=self.back_count,
            net_count=self.pos_count - self.back_count,
            total_tracked=len(stable_result),
            is_crowded=frame_is_crowded,
            frame_count=self.frame_count,
        )

        detector_profile = detector_profile or {}
        self.last_profile = {
            "detector_name": detector_profile.get("detector_name", "unknown"),
            "prepare_frame_ms": float(detector_profile.get("prepare_frame_ms", detector_profile.get("crop_ms", 0.0))),
            "pre_ms": float(detector_profile.get("pre_ms", 0.0)),
            "onnx_ms": float(detector_profile.get("onnx_ms", 0.0)),
            "det_post_ms": float(detector_profile.get("det_post_ms", 0.0)),
            "filter_ms": (t_filter_end - t_filter_start) * 1000,
            "track_ms": (t_track_end - t_track_start) * 1000,
            "draw_ms": draw_ms,
            "engine_total_ms": (time.perf_counter() - t_start) * 1000,
            "batch_size": detector_profile.get("batch_size", 1),
            "used_1280": detector_profile.get("used_1280", True),
            "occlusion_detected": self.occlusion_detected,
        }
        if self.occlusion_detected:
            logger.debug("检测到异常遮挡帧: frame=%s", self.frame_count)
        return canvas, stats, frame_is_crowded, draw_payload

    def _detections_for_tracking(self, boxes_xyxy, scores, cls_ids):
        detections = []
        xywh_original_dets = []
        for box, score, cls_id in zip(boxes_xyxy, scores, cls_ids):
            x1, y1, x2, y2 = [float(v) for v in box]
            w = max(0.0, x2 - x1)
            h = max(0.0, y2 - y1)
            row = [x1, y1, w, h, float(score), int(cls_id)]
            detections.append(row)
            xywh_original_dets.append(row)
        return detections, xywh_original_dets

    @staticmethod
    def _estimate_crowded_from_tracked(tracked_list, frame: np.ndarray) -> bool:
        n1, a1 = 5, 0.0025
        n2, a2 = 5, 0.15
        n3 = 6
        n = len(tracked_list)
        if n == 0:
            return False
        img_area = max(1.0, float(frame.shape[0] * frame.shape[1]))
        total_area = sum(float(tlwh[2]) * float(tlwh[3]) for _, tlwh, _, _ in tracked_list)
        avg_area_ratio = (total_area / n) / img_area
        total_area_ratio = total_area / img_area
        return (
            (n >= n1 and avg_area_ratio <= a1)
            or (n >= n2 and total_area_ratio >= a2)
            or (n >= n3)
        )

    def _update_counting_state(self, filtered_result: list) -> None:
        ref_x1, ref_y1 = self.ref_line_points["point_a"]
        ref_x2, ref_y2 = self.ref_line_points["point_b"]
        line_length = float(np.hypot(ref_x2 - ref_x1, ref_y2 - ref_y1))
        for tid, trk_box, _, _ in filtered_result:
            x1, y1, w, h = trk_box
            cx = x1 + w / 2
            cy = y1 + h / 2
            prev_side = self.pig_cross_state.get(tid)
            cur_side = self._line_side_sign(point_side(ref_x1, ref_y1, ref_x2, ref_y2, cx, cy), line_length)
            if prev_side is None:
                if cur_side != 0:
                    self.pig_cross_state[tid] = cur_side
            elif cur_side != 0 and prev_side * cur_side < 0:
                direction = 1 if (prev_side > 0 and cur_side < 0) else -1
                if direction == self.positive_direction:
                    self.pos_count += 1
                else:
                    self.back_count += 1
                self.pig_cross_state[tid] = cur_side

    def _update_stable_counting_state(self, filtered_result: list) -> list:
        if self.stable_manager is None:
            self._update_counting_state(filtered_result)
            return filtered_result
        frame_idx = self.frame_count + 1
        observations = observations_from_tracked(frame_idx, filtered_result)
        self.stable_manager.update(frame_idx, observations)
        counts = self.stable_manager.counts()
        self.pos_count = int(counts.get("right_to_left", 0))
        self.back_count = int(counts.get("left_to_right", 0))
        return stable_result_from_tracked(self.stable_manager, filtered_result)

    def _select_display_result(self, filtered_result: list) -> list:
        return filtered_result

    def _draw_detections(self, canvas: np.ndarray, filtered_result: list, forward_count: int, backward_count: int) -> None:
        ref_x1, ref_y1 = self.ref_line_points["point_a"]
        ref_x2, ref_y2 = self.ref_line_points["point_b"]
        for tid, trk_box, trk_score, _ in filtered_result:
            x1, y1, w, h = trk_box
            x2 = x1 + w
            y2 = y1 + h
            cv2.rectangle(canvas, (int(x1), int(y1)), (int(x2), int(y2)), (0, 255, 0), 2)
            text = f"ID {tid} {trk_score:.2f}"
            cv2.putText(canvas, text, (int(x1) + 2, int(y1) + 20), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 0, 255), 2)
        cv2.line(canvas, (ref_x1, ref_y1), (ref_x2, ref_y2), (0, 0, 255), 2)
        text_color = self.display_config.get("text_color", [0, 255, 0])
        font = cv2.FONT_HERSHEY_SIMPLEX
        font_scale = 1.0
        thickness = 2
        margin = 20
        line_gap = 40
        for i, text in enumerate([f"Forward: {forward_count}", f"Backward: {backward_count}", f"Net: {forward_count - backward_count}"]):
            (text_w, _), _ = cv2.getTextSize(text, font, font_scale, thickness)
            x = max(margin, canvas.shape[1] - text_w - margin)
            y = margin + 20 + i * line_gap
            cv2.putText(canvas, text, (x, y), font, font_scale, text_color, thickness)

    @staticmethod
    def _draw_label(canvas: np.ndarray, text: str, x: int, y: int, color: tuple[int, int, int]) -> None:
        font = cv2.FONT_HERSHEY_SIMPLEX
        font_scale = 0.55
        thickness = 1
        (text_w, text_h), baseline = cv2.getTextSize(text, font, font_scale, thickness)
        pad_x = 4
        pad_y = 3
        x1 = max(0, x)
        y1 = max(text_h + pad_y * 2, y)
        x2 = min(canvas.shape[1] - 1, x1 + text_w + pad_x * 2)
        y2 = min(canvas.shape[0] - 1, y1 + text_h + baseline + pad_y * 2)
        cv2.rectangle(canvas, (x1, y1), (x2, y2), color, -1)
        cv2.putText(canvas, text, (x1 + pad_x, y1 + text_h + pad_y), font, font_scale, (255, 255, 255), thickness, cv2.LINE_AA)

    def _build_visualization_snapshot(self, filtered_result: list, raw_tracked: list | None = None) -> dict[str, Any]:
        """Freeze per-frame labels so deferred rendering cannot read newer tracker state."""
        raw_to_stable: dict[int, int] = {}
        raw_ages: dict[int, int] = {}
        stable_to_raw: dict[int, int] = {}
        stable_frames: dict[int, int] = {}
        if self.stable_manager is not None:
            for stable_id, stable in self.stable_manager.stable_tracks.items():
                if stable.raw_id is not None:
                    stable_id_int = int(stable_id)
                    raw_id_int = int(stable.raw_id)
                    raw_to_stable[raw_id_int] = stable_id_int
                    stable_to_raw[stable_id_int] = raw_id_int
                    stable_frames[stable_id_int] = len(stable.history)
            for raw_id, raw in self.stable_manager.raw_tracks.items():
                raw_ages[int(raw_id)] = int(raw.consecutive_seen)
        return {
            "frame_count": self.frame_count + 1,
            "raw_to_stable": raw_to_stable,
            "raw_ages": raw_ages,
            "stable_to_raw": stable_to_raw,
            "stable_frames": stable_frames,
            "raw_tracked": list(raw_tracked if raw_tracked is not None else filtered_result),
        }

    def _draw_stable_points(
        self,
        canvas: np.ndarray,
        filtered_result: list,
        forward_count: int,
        backward_count: int,
        visualization_snapshot: dict[str, Any] | None = None,
    ) -> None:
        """绘制 tmp 风格的点位调试视图，不画检测框。"""
        ref_x1, ref_y1 = self.ref_line_points["point_a"]
        ref_x2, ref_y2 = self.ref_line_points["point_b"]
        cv2.line(canvas, (ref_x1, ref_y1), (ref_x2, ref_y2), (0, 0, 255), 2)

        center_left = float(getattr(self.stable_manager.args, "center_left", 280.0)) if self.stable_manager else 280.0
        center_right = float(getattr(self.stable_manager.args, "center_right", 1000.0)) if self.stable_manager else 1000.0
        raw_min_age = int(self.config.get("raw_visual_min_age", 10))
        snapshot = visualization_snapshot or self._build_visualization_snapshot(filtered_result)
        stable_to_raw = snapshot.get("stable_to_raw", {})
        stable_frames = snapshot.get("stable_frames", {})
        raw_to_stable = snapshot.get("raw_to_stable", {})
        raw_ages = snapshot.get("raw_ages", {})
        point_tracks = snapshot.get("raw_tracked", filtered_result)

        for raw_id, trk_box, _, _ in point_tracks:
            x1, y1, w, h = trk_box
            cx = int(round(x1 + w / 2))
            cy = int(round(y1 + h / 2))
            in_center = center_left <= cx <= center_right
            raw_id_int = int(raw_id)
            stable_id = raw_to_stable.get(raw_id_int)
            if stable_id is not None:
                color = (0, 220, 255) if in_center else (0, 180, 220)
                label = f"S{int(stable_id)} R{raw_id_int}"
            else:
                age = int(raw_ages.get(raw_id_int, 0))
                if age < raw_min_age:
                    continue
                color = (255, 180, 0) if in_center else (150, 150, 150)
                label = f"R{raw_id_int} a{age}"
            cv2.circle(canvas, (cx, cy), 5, color, -1, cv2.LINE_AA)
            cv2.circle(canvas, (cx, cy), 8, color, 1, cv2.LINE_AA)
            self._draw_label(canvas, label, cx + 8, cy - 22, color)

        text_color = tuple(int(v) for v in self.display_config.get("text_color", [0, 255, 0]))
        font = cv2.FONT_HERSHEY_SIMPLEX
        font_scale = 0.85
        thickness = 2
        for i, text in enumerate([
            f"Frame: {int(snapshot.get('frame_count', self.frame_count))}",
            f"Forward: {forward_count}",
            f"Backward: {backward_count}",
            f"Net: {forward_count - backward_count}",
        ]):
            cv2.putText(canvas, text, (20, 32 + i * 34), font, font_scale, text_color, thickness, cv2.LINE_AA)

    def render_frame(
        self,
        frame: np.ndarray,
        filtered_result: list,
        forward_count: int,
        backward_count: int,
        visualization_snapshot: dict[str, Any] | None = None,
    ) -> np.ndarray:
        canvas = frame.copy()
        if self.config.get("visualization_mode") == "stable_points":
            self._draw_stable_points(
                canvas,
                filtered_result,
                forward_count,
                backward_count,
                visualization_snapshot=visualization_snapshot,
            )
        else:
            self._draw_detections(canvas, filtered_result, forward_count, backward_count)
        return canvas

    def _cleanup_tracking_states(self, filtered_result: list) -> None:
        active_track_ids = {tid for tid, _, _, _ in filtered_result}
        inactive_track_ids = set(self.pig_cross_state.keys()) - active_track_ids
        for tid in inactive_track_ids:
            self.pig_cross_state.pop(tid, None)
        if len(self.pig_cross_state) > self.max_tracked_objects:
            for tid in sorted(self.pig_cross_state)[: len(self.pig_cross_state) - self.max_tracked_objects]:
                self.pig_cross_state.pop(tid, None)

    def get_stats(self) -> CountingStats:
        return CountingStats(
            forward_count=self.pos_count,
            backward_count=self.back_count,
            net_count=self.pos_count - self.back_count,
            total_tracked=len(self.stable_manager.stable_tracks) if self.stable_manager else len(self.pig_cross_state),
            is_crowded=self.yolo_detector.is_using_1280() if self.yolo_detector else False,
            frame_count=self.frame_count,
        )

    def get_last_profile(self) -> dict[str, Any]:
        return dict(self.last_profile)

    def close(self) -> None:
        self.initialized = False
