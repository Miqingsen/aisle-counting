# -*- coding: utf-8 -*-
"""过道点数 stable id 管理层。

ByteTrack 输出的是 raw id，遮挡、拥挤和检测框分裂时 raw id 可能断开或切换。
本模块在 raw id 之上维护业务稳定的 stable id，负责稳定创建、缓存重连、快速目标补计数和过线计数。
传入坐标使用当前检测/业务工作画面坐标系。
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

import numpy as np

INPUT_W = 1280
INPUT_H = 736
LINE_X = 640


def side_of_line(x: float, line_x: int = LINE_X, dead_zone: float = 0.0) -> int:
    if x < line_x - dead_zone:
        return -1
    if x > line_x + dead_zone:
        return 1
    return 0


def bbox_iou(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
    ax1, ay1, ax2, ay2 = a
    bx1, by1, bx2, by2 = b
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    iw, ih = max(0.0, ix2 - ix1), max(0.0, iy2 - iy1)
    inter = iw * ih
    area_a = max(0.0, ax2 - ax1) * max(0.0, ay2 - ay1)
    area_b = max(0.0, bx2 - bx1) * max(0.0, by2 - by1)
    union = area_a + area_b - inter
    return inter / union if union > 0 else 0.0


def _get(cfg: dict[str, Any], name: str, default: Any) -> Any:
    return cfg.get(name, default)


def build_stable_args(cfg: dict[str, Any] | None = None) -> SimpleNamespace:
    # properties.yaml 中的 stable_tracker 配置会被整理成 SimpleNamespace，
    # 便于核心逻辑用 self.args.xxx 读取，同时保留默认值。
    cfg = cfg or {}
    return SimpleNamespace(
        center_left=int(_get(cfg, "center_left", 280)),
        center_right=int(_get(cfg, "center_right", 1000)),
        exit_left=int(_get(cfg, "exit_left", 250)),
        exit_right=int(_get(cfg, "exit_right", 1030)),
        line_x=int(_get(cfg, "line_x", 640)),
        raw_stable_frames=int(_get(cfg, "raw_stable_frames", 30)),
        promote_crossed_center_raw=bool(_get(cfg, "promote_crossed_center_raw", True)),
        reconnect_start_frames=int(_get(cfg, "reconnect_start_frames", 30)),
        reconnect_end_frames=int(_get(cfg, "reconnect_end_frames", 40)),
        center_create_frames=int(_get(cfg, "center_create_frames", 40)),
        center_create_frames_with_cache=int(_get(cfg, "center_create_frames_with_cache", 50)),
        stable_lost_frames=int(_get(cfg, "stable_lost_frames", 25)),
        cache_ttl_frames=int(_get(cfg, "cache_ttl_frames", 250)),
        reconnect_short_age=int(_get(cfg, "reconnect_short_age", 50)),
        reconnect_dist_short=float(_get(cfg, "reconnect_dist_short", 420.0)),
        reconnect_dist_long=float(_get(cfg, "reconnect_dist_long", 540.0)),
        reconnect_iou_weight=float(_get(cfg, "reconnect_iou_weight", 80.0)),
        stable_history_len=int(_get(cfg, "stable_history_len", 300)),
        enable_fast_track_reconnect=bool(_get(cfg, "enable_fast_track_reconnect", True)),
        enable_fast_track_promote=bool(_get(cfg, "enable_fast_track_promote", True)),
        fast_track_min_frames=int(_get(cfg, "fast_track_min_frames", 10)),
        fast_track_min_displacement=float(_get(cfg, "fast_track_min_displacement", 360.0)),
        fast_track_require_line_cross=bool(_get(cfg, "fast_track_require_line_cross", True)),
        fast_track_require_reliable_boxes=bool(_get(cfg, "fast_track_require_reliable_boxes", True)),
        fast_track_max_missing_frames=int(_get(cfg, "fast_track_max_missing_frames", 25)),
        fast_track_reappear_frames=int(_get(cfg, "fast_track_reappear_frames", 2)),
        enable_sparse_track_promote=bool(_get(cfg, "enable_sparse_track_promote", True)),
        sparse_track_max_missing_frames=int(_get(cfg, "sparse_track_max_missing_frames", 5)),
        sparse_track_min_coverage=float(_get(cfg, "sparse_track_min_coverage", 0.5)),
        enable_turn_reconnect=bool(_get(cfg, "enable_turn_reconnect", True)),
        turn_reconnect_max_missing_frames=int(_get(cfg, "turn_reconnect_max_missing_frames", 25)),
        turn_reconnect_min_observations=int(_get(cfg, "turn_reconnect_min_observations", 5)),
        turn_reconnect_max_start_distance=float(_get(cfg, "turn_reconnect_max_start_distance", 250.0)),
        enable_raw_fragment_reconnect=bool(_get(cfg, "enable_raw_fragment_reconnect", True)),
        raw_fragment_min_observations=int(_get(cfg, "raw_fragment_min_observations", 5)),
        raw_fragment_confirm_frames=int(_get(cfg, "raw_fragment_confirm_frames", 4)),
        raw_fragment_max_missing_frames=int(_get(cfg, "raw_fragment_max_missing_frames", 25)),
        raw_fragment_max_prediction_error=float(_get(cfg, "raw_fragment_max_prediction_error", 80.0)),
        enable_fast_exit_reconnect=bool(_get(cfg, "enable_fast_exit_reconnect", True)),
        fast_exit_min_frames=int(_get(cfg, "fast_exit_min_frames", 10)),
        fast_exit_min_displacement=float(_get(cfg, "fast_exit_min_displacement", 360.0)),
        dead_zone=float(_get(cfg, "dead_zone", 0.0)),
        count_once=bool(_get(cfg, "count_once", False)),
        flash_frames=int(_get(cfg, "flash_frames", 5)),
        enable_cache_motion_expire=bool(_get(cfg, "enable_cache_motion_expire", True)),
        cache_motion_history=int(_get(cfg, "cache_motion_history", 8)),
        cache_motion_velocity_mode=str(_get(cfg, "cache_motion_velocity_mode", "median_dx")),
        cache_motion_velocity_scale=float(_get(cfg, "cache_motion_velocity_scale", 0.5)),
        cache_motion_min_speed=float(_get(cfg, "cache_motion_min_speed", 1.0)),
        cache_motion_size_ratio_min=float(_get(cfg, "cache_motion_size_ratio_min", 0.65)),
        cache_motion_size_ratio_max=float(_get(cfg, "cache_motion_size_ratio_max", 1.5)),
        cache_motion_max_abs_dy=float(_get(cfg, "cache_motion_max_abs_dy", 40.0)),
        cache_motion_min_reliable_samples=int(_get(cfg, "cache_motion_min_reliable_samples", 3)),
        cache_motion_fallback_history=int(_get(cfg, "cache_motion_fallback_history", 20)),
        cache_motion_start_area_ratio=float(_get(cfg, "cache_motion_start_area_ratio", 0.6)),
        cache_motion_direction_head_frames=int(_get(cfg, "cache_motion_direction_head_frames", 10)),
        cache_motion_direction_tail_frames=int(_get(cfg, "cache_motion_direction_tail_frames", 10)),
        cache_motion_jump_gap_frames=int(_get(cfg, "cache_motion_jump_gap_frames", 5)),
        count_filter_box_jumps=bool(_get(cfg, "count_filter_box_jumps", True)),
        cache_motion_grace_frames=int(_get(cfg, "cache_motion_grace_frames", 30)),
        cache_motion_outside_frames=int(_get(cfg, "cache_motion_outside_frames", 3)),
        enable_born_left_ghost=bool(_get(cfg, "enable_born_left_ghost", False)),
        born_left_ghost_min_x=float(_get(cfg, "born_left_ghost_min_x", 280.0)),
        born_left_ghost_max_x=float(_get(cfg, "born_left_ghost_max_x", 640.0)),
        born_left_ghost_create_max_x=float(_get(cfg, "born_left_ghost_create_max_x", 640.0)),
        born_left_ghost_dead_zone=float(_get(cfg, "born_left_ghost_dead_zone", 0.0)),
        born_left_ghost_require_leftward=bool(_get(cfg, "born_left_ghost_require_leftward", True)),
    )


def tlwh_to_xyxy(tlwh) -> tuple[float, float, float, float]:
    x, y, w, h = [float(v) for v in tlwh[:4]]
    return (x, y, x + w, y + h)


def xyxy_to_tlwh(xyxy: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
    x1, y1, x2, y2 = xyxy
    return (x1, y1, max(0.0, x2 - x1), max(0.0, y2 - y1))

@dataclass
class Observation:
    """单帧 raw track 观测。

    Observation 记录某个 raw id 在一帧中的框、置信度和中心点，
    是 raw track 历史、stable track 历史和过线判断的基础数据。
    """
    frame_idx: int
    raw_id: int
    bbox: tuple[float, float, float, float]
    score: float

    @property
    def cx(self) -> float:
        x1, _, x2, _ = self.bbox
        return (x1 + x2) / 2.0

    @property
    def cy(self) -> float:
        _, y1, _, y2 = self.bbox
        return (y1 + y2) / 2.0

    @property
    def width(self) -> float:
        x1, _, x2, _ = self.bbox
        return max(0.0, x2 - x1)

    @property
    def height(self) -> float:
        _, y1, _, y2 = self.bbox
        return max(0.0, y2 - y1)

    @property
    def area(self) -> float:
        return self.width * self.height


@dataclass
class RawTrack:
    """ByteTrack raw id 的短期轨迹状态。

    raw track 只表示跟踪器当前能持续关联的目标片段，
    需要满足稳定帧数、中心区规则或快速穿越规则后才会绑定 stable id。
    """
    raw_id: int
    first_seen: int
    last_seen: int
    consecutive_seen: int = 1
    born_in_center: bool = False
    outside_consecutive_seen: int = 0
    outside_stable_ready: bool = False
    stable_id: int | None = None
    history: deque[Observation] = field(default_factory=lambda: deque(maxlen=120))

    def update(self, obs: Observation, in_center: bool, raw_stable_frames: int) -> None:
        continuous = obs.frame_idx == self.last_seen + 1
        self.consecutive_seen = self.consecutive_seen + 1 if continuous else 1
        if in_center:
            self.outside_consecutive_seen = 0
        else:
            self.outside_consecutive_seen = self.outside_consecutive_seen + 1 if continuous else 1
            if self.outside_consecutive_seen >= raw_stable_frames:
                self.outside_stable_ready = True
        self.last_seen = obs.frame_idx
        self.history.append(obs)
        if self.first_seen == obs.frame_idx:
            self.born_in_center = in_center


@dataclass
class StableTrack:
    """业务稳定 ID 的生命周期状态。

    state 主要取值：
    - active：当前有 raw id 绑定，正常参与计数。
    - cache：中心区丢失后等待后续 raw id 重连。
    - lost_hold：已判定离开中心区或不再参与重连，但保留生命周期记录。
    - dead：缓存超时后结束生命周期。
    """
    stable_id: int
    raw_id: int | None
    state: str
    created_frame: int
    last_seen: int
    history: list[Observation] = field(default_factory=list)
    last_side: int | None = None
    counted: bool = False
    ghost_counted: bool = False
    counted_directions: set[str] = field(default_factory=set)
    cache_since: int | None = None
    cache_pred_x: float | None = None
    cache_pred_y: float | None = None
    cache_vx: float = 0.0
    cache_vy: float = 0.0
    cache_pred_outside_frames: int = 0
    destroy_reason: str | None = None

    @property
    def last_obs(self) -> Observation | None:
        return self.history[-1] if self.history else None


class StableTrackManager:
    def __init__(self, args, fps: float) -> None:
        self.args = args
        self.fps = fps
        self.raw_tracks: dict[int, RawTrack] = {}
        self.stable_tracks: dict[int, StableTrack] = {}
        self.next_stable_id = 1
        self.events: list[dict] = []
        self.right_to_left = 0
        self.left_to_right = 0
        self.net_count = 0
        self.ghost_right_to_left = 0
        self.ghost_left_to_right = 0
        self.ghost_net_count = 0
        self.event_flash = 0

    def in_center(self, cx: float) -> bool:
        return self.args.center_left <= cx <= self.args.center_right

    def outside_exit_zone(self, cx: float) -> bool:
        return cx < self.args.exit_left or cx > self.args.exit_right

    def update(self, frame_idx: int, detections: list[Observation]) -> None:
        # 单帧更新分为五步：更新 raw 状态、标记 stable 丢失、尝试重连、创建新 stable、处理缓存过期。
        seen_raw_ids = set()
        center_candidates: list[RawTrack] = []

        for obs in detections:
            seen_raw_ids.add(obs.raw_id)
            in_center = self.in_center(obs.cx)
            raw = self.raw_tracks.get(obs.raw_id)
            if raw is None:
                raw = RawTrack(
                    raw_id=obs.raw_id,
                    first_seen=obs.frame_idx,
                    last_seen=obs.frame_idx,
                    born_in_center=in_center,
                )
                raw.history.append(obs)
                if not in_center:
                    raw.outside_consecutive_seen = 1
                    if raw.outside_consecutive_seen >= self.args.raw_stable_frames:
                        raw.outside_stable_ready = True
                self.raw_tracks[obs.raw_id] = raw
            else:
                raw.update(obs, in_center, self.args.raw_stable_frames)

            # 已经绑定 stable id 的 raw track 直接刷新对应 stable track，
            # 这类目标不再参与新建或重连候选。
            if raw.stable_id is not None and raw.stable_id in self.stable_tracks:
                stable = self.stable_tracks[raw.stable_id]
                if stable.state != "dead":
                    self._activate_stable(stable, raw.raw_id, obs)
                    self._process_count_history(stable, [obs])
                continue

            # 非中心区生成且稳定存在的 raw id，进入中心区后可直接升级为 stable id。
            if not raw.born_in_center and raw.consecutive_seen >= self.args.raw_stable_frames and in_center:
                stable = self._create_stable(raw, frame_idx, "promote_from_non_center")
                self._process_count_history(stable, list(raw.history))
            # raw id 如果已稳定穿过中心区，即使升级时已经离开中心区，也需要继承历史轨迹参与计数。
            elif self._should_promote_crossed_center_raw(raw):
                stable = self._create_stable(raw, frame_idx, "promote_crossed_center")
                self._process_count_history(stable, list(raw.history))
            # 中心区出生的 raw id 先进入候选集合，后续统一和 cache 中的 stable id 做 cost 匹配。
            elif (
                raw.born_in_center
                and raw.consecutive_seen >= self.args.reconnect_start_frames
            ) or self._is_fast_reconnect_candidate(raw):
                center_candidates.append(raw)

        self._mark_lost_stables(frame_idx, seen_raw_ids)
        self._reconnect_candidates(frame_idx, center_candidates, seen_raw_ids)
        self._reconnect_turns(frame_idx, seen_raw_ids)
        self._reconnect_raw_fragments(frame_idx, seen_raw_ids)
        self._create_unmatched_fast_track_stables(frame_idx, center_candidates)
        self._create_unmatched_center_stables(frame_idx, center_candidates)
        self._update_cache_motion_expire(frame_idx)
        self._expire_cache(frame_idx)
        self.event_flash = max(0, self.event_flash - 1)

    def _fragment_velocity(self, history: list[Observation]) -> float | None:
        """Require consistent motion and box dimensions within a short fragment."""
        if len(history) < 2:
            return None
        velocities = []
        for prev, cur in zip(history, history[1:]):
            elapsed = cur.frame_idx - prev.frame_idx
            if not 1 <= elapsed <= self.args.sparse_track_max_missing_frames + 1:
                return None
            if not self._fragment_boxes_compatible(prev, cur):
                return None
            if abs(cur.cy - prev.cy) > self.args.cache_motion_max_abs_dy:
                return None
            speed = (cur.cx - prev.cx) / elapsed
            if abs(speed) < self.args.cache_motion_min_speed:
                return None
            if velocities and (speed * velocities[-1] <= 0
                               or not 0.4 <= abs(speed / velocities[-1]) <= 2.5):
                return None
            velocities.append(speed)
        span = history[-1].frame_idx - history[0].frame_idx + 1
        if len(history) / span < self.args.sparse_track_min_coverage:
            return None
        return float(np.median(velocities[-5:]))

    def _fragment_boxes_compatible(self, prev: Observation, cur: Observation) -> bool:
        # Across missing frames, gradual width AND height changes can produce
        # an area ratio outside the adjacent-frame counting filter's range.
        if min(prev.width, prev.height, cur.width, cur.height) <= 1.0:
            return False
        low, high = self.args.cache_motion_size_ratio_min, self.args.cache_motion_size_ratio_max
        return (low <= cur.width / prev.width <= high
                and low <= cur.height / prev.height <= high)

    def _reconnect_raw_fragments(self, frame_idx: int, seen_raw_ids: set[int]) -> None:
        """Join unpromoted fragments only for a uniquely supported line crossing.

        The normal reconnect path requires an existing stable ID. A fast pig
        can lose its raw ID before promotion and reappear across the line.
        Preserve both observed fragments; never infer a count from position
        alone, or share evidence between ambiguous/concurrent raw tracks.
        """
        if not self.args.enable_raw_fragment_reconnect or not self.args.enable_fast_track_promote:
            return
        confirm = max(2, self.args.raw_fragment_confirm_frames)
        max_missing = max(0, self.args.raw_fragment_max_missing_frames)
        sources = [raw for raw in self.raw_tracks.values()
                   if raw.stable_id is None and raw.raw_id not in seen_raw_ids
                   and 1 <= frame_idx - raw.last_seen <= max_missing + confirm
                   and len(raw.history) >= max(2, self.args.raw_fragment_min_observations)]
        pairs: list[tuple[RawTrack, RawTrack]] = []
        for raw_id in sorted(seen_raw_ids):
            raw = self.raw_tracks[raw_id]
            if (raw.stable_id is not None or not raw.born_in_center
                    or raw.consecutive_seen < confirm or len(raw.history) < confirm):
                continue
            # Confirm near birth, before a turn or a long trajectory can make
            # an unrelated old fragment look compatible retrospectively.
            if frame_idx - raw.first_seen > confirm + self.args.sparse_track_max_missing_frames:
                continue
            tail = list(raw.history)
            new_speed = self._fragment_velocity(tail)
            if new_speed is None:
                continue
            first = tail[0]
            new_side = side_of_line(first.cx, self.args.line_x, self.args.dead_zone)
            if new_side == 0 or any(side_of_line(o.cx, self.args.line_x, self.args.dead_zone) != new_side for o in tail):
                continue
            for previous in sources:
                head = list(previous.history)
                last = head[-1]
                elapsed = first.frame_idx - last.frame_idx
                if not 1 <= elapsed <= max_missing + 1:
                    continue
                if len(head) + len(tail) < self.args.fast_track_min_frames:
                    continue
                # All earlier observations must be on the origin side. This
                # path fills one missing crossing, not a previous turn.
                if any(side_of_line(o.cx, self.args.line_x, self.args.dead_zone) != -new_side for o in head):
                    continue
                old_speed = self._fragment_velocity(head)
                if old_speed is None or old_speed * new_speed <= 0 or new_speed * new_side <= 0:
                    continue
                gap_speed = (first.cx - last.cx) / elapsed
                if not (0.5 <= gap_speed / old_speed <= 2.0
                        and 0.5 <= new_speed / old_speed <= 2.0):
                    continue
                if abs(tail[-1].cx - head[0].cx) < self.args.fast_track_min_displacement:
                    continue
                if not self._fragment_boxes_compatible(last, first):
                    continue
                tolerance = min(self.args.raw_fragment_max_prediction_error,
                                max(last.width, first.width) / 2.0)
                if abs(first.cx - (last.cx + old_speed * elapsed)) > tolerance:
                    continue
                if abs(first.cy - last.cy) > min(self.args.cache_motion_max_abs_dy,
                                                (last.height + first.height) / 4.0):
                    continue
                pairs.append((previous, raw))
        for previous, raw in pairs:
            # Reject competition on either end rather than picking the
            # nearest of two plausible pigs in a crowded passage.
            if sum(p.raw_id == previous.raw_id for p, _ in pairs) != 1:
                continue
            if sum(r.raw_id == raw.raw_id for _, r in pairs) != 1:
                continue
            if previous.stable_id is not None or raw.stable_id is not None:
                continue
            head, tail = list(previous.history), list(raw.history)
            stable = self._create_stable(raw, frame_idx, "promote_raw_fragment")
            previous.stable_id = stable.stable_id
            self._append_history(stable, head)
            # Record provenance before replaying history can append crossings.
            self.events[-1].update({"source_raw_id": previous.raw_id,
                                    "gap_frames": tail[0].frame_idx - head[-1].frame_idx - 1})
            self._process_count_history(stable, head + tail)

    def _reconnect_turns(self, frame_idx: int, seen_raw_ids: set[int]) -> None:
        """Recover a short fragment after a turn at the line, once SID is cached.

        A stationary/turning pig cannot be extrapolated using its old speed.
        Check the new fragment's direction against the gap displacement and
        the last few old steps instead. Only accept a unique pair, with the
        original stable observation close to the line and a short gap.
        """
        if not self.args.enable_turn_reconnect or not self.args.enable_fast_track_reconnect:
            return
        confirm = max(2, self.args.raw_fragment_confirm_frames)
        min_observations = max(confirm, self.args.turn_reconnect_min_observations)
        max_missing = max(0, self.args.turn_reconnect_max_missing_frames)
        cached = self._cached_stables()
        pairs = []
        for raw_id in sorted(seen_raw_ids):
            raw = self.raw_tracks[raw_id]
            if (raw.stable_id is not None or not raw.born_in_center
                    or raw.consecutive_seen < confirm or len(raw.history) < min_observations):
                continue
            tail = list(raw.history)
            first = tail[0]
            if frame_idx - first.frame_idx > max_missing + min_observations:
                continue
            speed = self._fragment_velocity(tail)
            if speed is None:
                continue
            new_side = side_of_line(first.cx, self.args.line_x, self.args.dead_zone)
            if speed * new_side <= 0 or any(
                    side_of_line(obs.cx, self.args.line_x, self.args.dead_zone) != new_side for obs in tail):
                continue
            for stable in cached:
                last = stable.last_obs
                assert last is not None
                # An old ID must not also be observed anywhere during the
                # new fragment, including IDs held in its recent history.
                old_ids = {obs.raw_id for obs in stable.history}
                if old_ids & seen_raw_ids or first.frame_idx <= last.frame_idx:
                    continue
                elapsed = first.frame_idx - last.frame_idx
                if not 1 <= elapsed <= max_missing + 1:
                    continue
                old_side = side_of_line(last.cx, self.args.line_x, self.args.dead_zone)
                if old_side * new_side != -1 or stable.last_side != old_side:
                    continue
                if abs(last.cx - self.args.line_x) > last.width / 2.0:
                    continue
                if not self._fragment_boxes_compatible(last, first):
                    continue
                if abs(first.cy - last.cy) > min(
                        self.args.cache_motion_max_abs_dy, (last.height + first.height) / 4.0):
                    continue
                distance = float(np.hypot(first.cx - last.cx, first.cy - last.cy))
                if distance > self.args.turn_reconnect_max_start_distance:
                    continue
                gap_speed = (first.cx - last.cx) / elapsed
                # Permit acceleration from a standstill, but not an origin
                # requiring an implausible jump or near-zero displacement.
                if not 0.25 <= gap_speed / speed <= 1.5:
                    continue
                head = stable.history[-3:]
                if len(head) < 3:
                    continue
                if not all(b.frame_idx == a.frame_idx + 1 and self._box_pair_reliable(a, b)
                           for a, b in zip(head, head[1:])):
                    continue
                old_speed = (head[-1].cx - head[0].cx) / (head[-1].frame_idx - head[0].frame_idx)
                # The old fragment must end stationary or turning toward the
                # new direction, rather than moving away at speed.
                if old_speed * new_side < -self.args.cache_motion_min_speed:
                    continue
                pairs.append((raw, stable, distance, elapsed))
        for raw, stable, distance, elapsed in pairs:
            if sum(r.raw_id == raw.raw_id for r, _, _, _ in pairs) != 1:
                continue
            if sum(s.stable_id == stable.stable_id for _, s, _, _ in pairs) != 1:
                continue
            new_history = list(raw.history)
            source_raw_id = stable.last_obs.raw_id
            raw.stable_id = stable.stable_id
            self._activate_stable(stable, raw.raw_id, new_history[-1])
            self._append_history(stable, new_history)
            self._process_count_history(stable, new_history)
            self._add_lifecycle_event(frame_idx, stable, raw.raw_id, "reconnect_after_turn", extra={
                "source_raw_id": source_raw_id,
                "gap_frames": elapsed - 1,
                "start_distance": round(distance, 3),
            })

    def _should_promote_crossed_center_raw(self, raw: RawTrack) -> bool:
        """判断非中心区出生的 raw track 是否已经稳定穿越中心区。"""
        if raw.born_in_center or raw.stable_id is not None:
            return False
        if not getattr(self.args, "promote_crossed_center_raw", True):
            return False
        if raw.consecutive_seen < self.args.raw_stable_frames:
            return False
        history = list(raw.history)
        if len(history) < self.args.raw_stable_frames:
            return False
        xs = [obs.cx for obs in history]
        if not any(self.in_center(x) for x in xs):
            return False
        started_right = xs[0] > self.args.center_right
        ended_left = xs[-1] < self.args.center_left
        started_left = xs[0] < self.args.center_left
        ended_right = xs[-1] > self.args.center_right
        return (started_right and ended_left) or (started_left and ended_right)

    def _continuous_reliable_displacement_reached(
        self,
        history: list[Observation],
        min_frames: int,
        min_displacement: float,
        require_reliable_boxes: bool,
    ) -> bool:
        """判断连续可靠片段内横向位移是否达到阈值。"""
        if len(history) < min_frames:
            return False
        segment: list[Observation] = []
        for obs in sorted(history, key=lambda item: item.frame_idx):
            if not segment:
                segment = [obs]
                continue
            prev = segment[-1]
            continuous = obs.frame_idx - prev.frame_idx == 1
            reliable = (not require_reliable_boxes) or self._box_pair_reliable(prev, obs)
            if not continuous or not reliable:
                segment = [obs]
                continue
            segment.append(obs)
            if len(segment) < min_frames:
                continue
            xs = [item.cx for item in segment]
            if max(xs) - min(xs) >= min_displacement:
                return True
        return False

    def _is_gap_crossing_candidate(self, raw: RawTrack) -> bool:
        """Retain a proven fast track across a short gap covering the count line.

        Require a reliable moving segment before the gap and at least two
        reliable observations after it. Normal history counting remains the
        only source of crossing events; this method only permits promotion.
        """
        history = list(raw.history)
        min_frames = max(2, int(self.args.fast_track_min_frames))
        confirm_frames = max(2, int(self.args.fast_track_reappear_frames))
        if len(history) < min_frames + confirm_frames:
            return False
        # Only the most recent gap can justify the current candidate.
        split = next((i for i in range(len(history) - 1, 0, -1)
                      if history[i].frame_idx - history[i - 1].frame_idx > 1), None)
        if split is None:
            return False
        prev, cur = history[split - 1], history[split]
        elapsed = cur.frame_idx - prev.frame_idx
        if elapsed - 1 > max(0, self.args.fast_track_max_missing_frames):
            return False
        tail = history[split:]
        if len(tail) < confirm_frames:
            return False
        old_side = side_of_line(prev.cx, self.args.line_x, self.args.dead_zone)
        new_side = side_of_line(cur.cx, self.args.line_x, self.args.dead_zone)
        if old_side * new_side != -1:
            return False
        for left, right in zip(tail, tail[1:]):
            if right.frame_idx != left.frame_idx + 1 or not self._box_pair_reliable(left, right):
                return False
        if any(side_of_line(obs.cx, self.args.line_x, self.args.dead_zone) != new_side for obs in tail):
            return False

        segment = [prev]
        for obs in reversed(history[:split - 1]):
            if segment[0].frame_idx != obs.frame_idx + 1 or not self._box_pair_reliable(obs, segment[0]):
                break
            segment.insert(0, obs)
        if not self._continuous_reliable_displacement_reached(
            segment, min_frames, self.args.fast_track_min_displacement, True
        ):
            return False
        direction = new_side
        steps = [right.cx - left.cx for left, right in zip(segment, segment[1:])]
        if any(step * direction <= 0 for step in steps):
            return False
        speed = float(np.median(steps[-5:]))
        gap_speed = (cur.cx - prev.cx) / elapsed
        if not 0.5 <= gap_speed / speed <= 2.0:
            return False
        if any((right.cx - left.cx) * direction <= 0 for left, right in zip(tail, tail[1:])):
            return False
        # Size can change gradually during missing frames. Check dimensions
        # individually, rather than requiring adjacent-frame area ratios.
        min_ratio = self.args.cache_motion_size_ratio_min
        max_ratio = self.args.cache_motion_size_ratio_max
        if min(prev.width, prev.height, cur.width, cur.height) <= 1.0:
            return False
        if not (min_ratio <= cur.width / prev.width <= max_ratio
                and min_ratio <= cur.height / prev.height <= max_ratio):
            return False
        max_dy = self.args.cache_motion_max_abs_dy + (prev.height + cur.height) / 2.0
        return abs(cur.cy - prev.cy) <= max_dy

    def _sparse_crossing_history(self, raw: RawTrack) -> list[Observation]:
        """Return a reliable suffix containing a confirmed crossing.

        Compare neighboring elapsed-time velocities instead of rejecting
        smooth acceleration against one global median. Restart evidence at
        a gap, size/position discontinuity, reversal or abrupt speed change;
        never bridge a rejected transition to manufacture a crossing.
        """
        if not self.args.enable_sparse_track_promote:
            return []
        history = list(raw.history)
        min_observations = max(2, int(self.args.fast_track_min_frames))
        if len(history) < min_observations:
            return []
        segment = [history[0]]
        previous_speed = None
        max_missing = max(0, int(self.args.sparse_track_max_missing_frames))
        for prev, cur in zip(history, history[1:]):
            elapsed = cur.frame_idx - prev.frame_idx
            reliable = (
                1 <= elapsed <= max_missing + 1
                and self._box_pair_reliable(prev, cur)
                and abs(cur.cy - prev.cy) <= self.args.cache_motion_max_abs_dy
            )
            speed = (cur.cx - prev.cx) / elapsed if elapsed > 0 else 0.0
            if speed == 0:
                reliable = False
            if previous_speed is not None:
                same_direction = previous_speed * speed > 0
                # A per-transition ratio tolerates gradual acceleration and
                # deceleration, but still rejects an isolated spatial jump.
                ratio = abs(speed / previous_speed)
                reliable = reliable and same_direction and 0.4 <= ratio <= 2.5
            if reliable:
                segment.append(cur)
                previous_speed = speed
            else:
                segment = [cur]
                previous_speed = None
        if len(segment) < min_observations:
            return []
        pairs = list(zip(segment, segment[1:]))
        if not any(cur.frame_idx - prev.frame_idx > 1 for prev, cur in pairs):
            return []
        span = segment[-1].frame_idx - segment[0].frame_idx + 1
        if len(segment) / span < self.args.sparse_track_min_coverage:
            return []
        displacement = segment[-1].cx - segment[0].cx
        if abs(displacement) < self.args.fast_track_min_displacement:
            return []
        direction = 1 if displacement > 0 else -1
        sides = [side_of_line(obs.cx, self.args.line_x, self.args.dead_zone) for obs in segment]
        if sides[0] != -direction:
            return []
        confirm = max(2, int(self.args.fast_track_reappear_frames))
        if not all(side == direction for side in sides[-confirm:]):
            return []
        return segment

    def _multi_gap_crossing_history(self, raw: RawTrack) -> list[Observation]:
        """Confirm a same-ID crossing with fragmented reappearance evidence.

        A longer gap is allowed only across the line, after a continuous
        reliable run has already proved the minimum fast-track displacement.
        Other gaps keep the sparse limit. A rejected transition discards all
        earlier evidence, so counting never bridges an unverified prefix.
        """
        if not self.args.enable_sparse_track_promote:
            return []
        history = list(raw.history)
        if not history:
            return []
        short_limit = max(0, int(self.args.sparse_track_max_missing_frames))
        crossing_limit = max(0, int(self.args.fast_track_max_missing_frames))
        min_frames = max(2, int(self.args.fast_track_min_frames))
        segment = [history[0]]
        previous_speed = None
        crossing_index = None
        for prev, cur in zip(history, history[1:]):
            elapsed = cur.frame_idx - prev.frame_idx
            speed = (cur.cx - prev.cx) / elapsed if elapsed > 0 else 0.0
            old_side = side_of_line(prev.cx, self.args.line_x, self.args.dead_zone)
            new_side = side_of_line(cur.cx, self.args.line_x, self.args.dead_zone)
            long_crossing = (elapsed - 1 > short_limit and old_side * new_side == -1)
            limit = crossing_limit if long_crossing else short_limit
            reliable = (
                1 <= elapsed <= limit + 1
                and self._box_pair_reliable(prev, cur)
                and abs(cur.cy - prev.cy) <= self.args.cache_motion_max_abs_dy
                and speed != 0
            )
            if previous_speed is not None:
                ratio = speed / previous_speed
                low, high = (0.5, 2.0) if long_crossing else (0.4, 2.5)
                reliable = reliable and low <= ratio <= high
            if long_crossing:
                reliable = reliable and self._continuous_reliable_displacement_reached(
                    segment, min_frames, self.args.fast_track_min_displacement, True
                )
            if reliable:
                if long_crossing:
                    crossing_index = len(segment)
                segment.append(cur)
                previous_speed = speed
            else:
                segment = [cur]
                previous_speed = None
                crossing_index = None
        confirm = max(2, int(self.args.fast_track_reappear_frames))
        if crossing_index is None or len(segment) - crossing_index < confirm:
            return []
        span = segment[-1].frame_idx - segment[0].frame_idx + 1
        if len(segment) / span < self.args.sparse_track_min_coverage:
            return []
        direction = 1 if segment[-1].cx > segment[0].cx else -1
        if side_of_line(segment[0].cx, self.args.line_x, self.args.dead_zone) != -direction:
            return []
        if any(side_of_line(obs.cx, self.args.line_x, self.args.dead_zone) != direction
               for obs in segment[crossing_index:]):
            return []
        return segment

    def _is_sparse_crossing_candidate(self, raw: RawTrack) -> bool:
        return bool(self._sparse_crossing_history(raw))

    def _is_fast_long_track_candidate(self, raw: RawTrack) -> bool:
        """满足连续稳定、过线和可靠位移条件的 raw track 可快速重连或升级。"""
        if raw.stable_id is not None:
            return False
        if not getattr(self.args, "enable_fast_track_reconnect", True):
            return False
        min_frames = int(getattr(self.args, "fast_track_min_frames", 10))
        if (self._is_gap_crossing_candidate(raw) or self._is_sparse_crossing_candidate(raw)
                or self._multi_gap_crossing_history(raw)):
            return True
        if raw.consecutive_seen < min_frames:
            return False
        history = list(raw.history)
        if len(history) < min_frames:
            return False
        if bool(getattr(self.args, "fast_track_require_line_cross", True)) and not self._history_crossed_line(history):
            return False
        return self._continuous_reliable_displacement_reached(
            history,
            min_frames=min_frames,
            min_displacement=float(getattr(self.args, "fast_track_min_displacement", 360.0)),
            require_reliable_boxes=bool(getattr(self.args, "fast_track_require_reliable_boxes", True)),
        )

    def _is_fast_exit_center_candidate(self, raw: RawTrack) -> bool:
        """判断中心区出生并快速离开中心区的 raw track 是否可提前参与重连。"""
        if raw.stable_id is not None:
            return False
        if not raw.born_in_center:
            return False
        if not getattr(self.args, "enable_fast_exit_reconnect", True):
            return False
        min_frames = int(getattr(self.args, "fast_exit_min_frames", getattr(self.args, "fast_track_min_frames", 10)))
        if raw.consecutive_seen < min_frames:
            return False
        history = list(raw.history)
        if len(history) < min_frames:
            return False
        xs = [obs.cx for obs in history]
        min_displacement = float(getattr(self.args, "fast_exit_min_displacement", getattr(self.args, "fast_track_min_displacement", 360.0)))
        if not any(self.in_center(x) for x in xs):
            return False
        if self.args.center_left <= xs[-1] <= self.args.center_right:
            return False
        return self._continuous_reliable_displacement_reached(
            history,
            min_frames=min_frames,
            min_displacement=min_displacement,
            require_reliable_boxes=bool(getattr(self.args, "fast_track_require_reliable_boxes", True)),
        )

    def _is_fast_reconnect_candidate(self, raw: RawTrack) -> bool:
        return self._is_fast_long_track_candidate(raw) or self._is_fast_exit_center_candidate(raw)

    def _history_crossed_line(self, history: list[Observation]) -> bool:
        last_side = None
        for obs in sorted(history, key=lambda x: x.frame_idx):
            cur_side = side_of_line(obs.cx, self.args.line_x, self.args.dead_zone)
            if cur_side == 0:
                continue
            if last_side is not None and last_side * cur_side < 0:
                return True
            last_side = cur_side
        return False

    def _create_stable(self, raw: RawTrack, frame_idx: int, event_name: str) -> StableTrack:
        stable = StableTrack(
            stable_id=self.next_stable_id,
            raw_id=raw.raw_id,
            state="active",
            created_frame=frame_idx,
            last_seen=raw.last_seen,
            history=list(raw.history),
        )
        self.next_stable_id += 1
        raw.stable_id = stable.stable_id
        self.stable_tracks[stable.stable_id] = stable
        self._add_lifecycle_event(frame_idx, stable, raw.raw_id, event_name)
        return stable

    def _activate_stable(self, stable: StableTrack, raw_id: int, obs: Observation) -> None:
        stable.raw_id = raw_id
        stable.state = "active"
        stable.last_seen = obs.frame_idx
        stable.cache_since = None
        stable.cache_pred_x = None
        stable.cache_pred_y = None
        stable.cache_vx = 0.0
        stable.cache_vy = 0.0
        stable.cache_pred_outside_frames = 0
        if not stable.history or stable.history[-1].frame_idx != obs.frame_idx:
            stable.history.append(obs)
            if len(stable.history) > self.args.stable_history_len:
                stable.history = stable.history[-self.args.stable_history_len :]

    def _mark_lost_stables(self, frame_idx: int, seen_raw_ids: set[int]) -> None:
        """处理本帧未被 ByteTrack 继续关联的 stable track。

        目标在中心区丢失时进入 cache，等待后续 raw id 重连；
        如果最后位置或预测位置已经离开中心区，则进入 lost_hold，不再作为重连对象。
        """
        for stable in list(self.stable_tracks.values()):
            if stable.state not in {"active", "lost_hold"} or stable.raw_id is None:
                continue
            if stable.raw_id in seen_raw_ids:
                continue
            lost_frames = frame_idx - stable.last_seen
            if lost_frames < self.args.stable_lost_frames:
                continue
            if stable.state == "lost_hold":
                continue
            last_obs = stable.last_obs
            start_obs = self._reliable_cache_start_obs(stable)
            predicted_exit_x, predicted_exit_y = self._predicted_position_after_lost(stable, lost_frames)
            if last_obs is not None and self.outside_exit_zone(last_obs.cx):
                stable.state = "lost_hold"
                stable.cache_since = frame_idx
                stable.cache_pred_x = None
                stable.cache_pred_y = None
                stable.cache_vx = 0.0
                stable.cache_vy = 0.0
                stable.cache_pred_outside_frames = 0
                extra = {"pred_x": round(predicted_exit_x, 2)} if predicted_exit_x is not None else None
                self._add_lifecycle_event(frame_idx, stable, stable.raw_id, "lost_hold_no_cache", extra=extra)
            elif start_obs is not None and self._predicted_lost_outside_center(predicted_exit_x):
                stable.state = "lost_hold"
                stable.cache_since = frame_idx
                stable.cache_pred_x = None
                stable.cache_pred_y = None
                stable.cache_vx = 0.0
                stable.cache_vy = 0.0
                stable.cache_pred_outside_frames = 0
                extra = {"pred_x": round(predicted_exit_x, 2)} if predicted_exit_x is not None else None
                self._add_lifecycle_event(frame_idx, stable, stable.raw_id, "lost_hold_no_cache", extra=extra)
            else:
                stable.state = "cache"
                stable.cache_since = frame_idx
                self._init_cache_motion(stable)
                if predicted_exit_x is not None and predicted_exit_y is not None:
                    stable.cache_pred_x = predicted_exit_x
                    stable.cache_pred_y = predicted_exit_y
                old_raw_id = stable.raw_id
                stable.raw_id = None
                extra = {}
                if predicted_exit_x is not None and predicted_exit_y is not None:
                    extra = {"pred_x": round(predicted_exit_x, 2), "pred_y": round(predicted_exit_y, 2)}
                self._add_lifecycle_event(frame_idx, stable, old_raw_id, "cache_lost", extra=extra or None)

    def _estimate_cache_velocity(self, stable: StableTrack) -> tuple[float, float]:
        """估计 cache 预测速度。

        默认使用可靠相邻帧 dx 的中位数，并按比例缩放，
        以降低遮挡导致检测框骤变时对速度估计的影响。
        """
        history_len = max(2, int(getattr(self.args, "cache_motion_history", 8)))
        mode = str(getattr(self.args, "cache_motion_velocity_mode", "span"))
        if mode == "median_dx":
            vx = self._estimate_reliable_median_dx(stable, history_len)
            return vx, 0.0
        history = stable.history[-history_len:]
        if len(history) < 2:
            return 0.0, 0.0
        first = history[0]
        last = history[-1]
        dt = max(1, last.frame_idx - first.frame_idx)
        scale = float(getattr(self.args, "cache_motion_velocity_scale", 0.5))
        return (last.cx - first.cx) / dt * scale, (last.cy - first.cy) / dt * scale

    def _box_pair_reliable(self, prev: Observation, cur: Observation) -> bool:
        """判断相邻两帧检测框是否适合用于速度和计数判断。

        这里只过滤面积和宽高突变，不使用固定 dx/dy 阈值。
        dx 跳变由窗口级逻辑统一判断，避免误杀持续高速目标。
        """
        min_ratio = float(getattr(self.args, "cache_motion_size_ratio_min", 0.65))
        max_ratio = float(getattr(self.args, "cache_motion_size_ratio_max", 1.5))
        if prev.area <= 1.0 or cur.area <= 1.0 or prev.width <= 1.0 or prev.height <= 1.0:
            return False
        area_ratio = cur.area / prev.area
        width_ratio = cur.width / prev.width
        height_ratio = cur.height / prev.height
        if area_ratio < min_ratio or area_ratio > max_ratio:
            return False
        if width_ratio < min_ratio or width_ratio > max_ratio:
            return False
        if height_ratio < min_ratio or height_ratio > max_ratio:
            return False
        return True

    def _reliable_dx_values(self, history: list[Observation]) -> list[float]:
        dx_values: list[float] = []
        for prev, cur in zip(history, history[1:]):
            if not self._box_pair_reliable(prev, cur):
                continue
            dt = max(1, cur.frame_idx - prev.frame_idx)
            dx_values.append((cur.cx - prev.cx) / dt)
        return dx_values

    @staticmethod
    def _main_motion_direction(dx_values: list[float]) -> int:
        """用可靠历史 dx 的中位数判断主运动方向。"""
        if not dx_values:
            return 0
        median_dx = float(np.median(dx_values))
        if median_dx > 0:
            return 1
        if median_dx < 0:
            return -1
        return 0

    @staticmethod
    def _window_has_jump(dx_values: list[float]) -> bool:
        """保留兼容入口：中心点 dx 不作为跳变依据，避免误伤真实快速目标。"""
        return False

    @staticmethod
    def _pick_min_same_direction_speed(dx_values: list[float], direction: int) -> float:
        """从同方向 dx 中取绝对速度最低的一帧。"""
        if direction == 0:
            return 0.0
        same_dir = [dx for dx in dx_values if dx * direction > 0]
        if not same_dir:
            return 0.0
        return float(min(same_dir, key=lambda dx: abs(dx)))

    def _has_motion_jump(self, prev: Observation, cur: Observation) -> bool:
        """判断相邻观测是否出现足以污染整体方向/预测起点的跳变。"""
        gap = cur.frame_idx - prev.frame_idx
        if gap > int(getattr(self.args, "cache_motion_jump_gap_frames", 5)):
            return True
        if not self._box_pair_reliable(prev, cur):
            return True
        return False

    def _history_before_last_jump(self, history: list[Observation]) -> list[Observation]:
        """返回最后一次明显突变前的历史，避免错接后的尾段污染方向和预测起点。"""
        if len(history) < 2:
            return history
        min_pre_jump = (
            max(1, int(getattr(self.args, "cache_motion_direction_head_frames", 10)))
            + max(1, int(getattr(self.args, "cache_motion_direction_tail_frames", 10)))
        )
        last_jump_idx: int | None = None
        for idx in range(1, len(history)):
            if idx < min_pre_jump:
                continue
            if self._has_motion_jump(history[idx - 1], history[idx]):
                last_jump_idx = idx
        if last_jump_idx is None:
            return history
        reliable_history = history[:last_jump_idx]
        return reliable_history if reliable_history else history

    def _overall_motion_direction(self, history: list[Observation]) -> int:
        """用起始帧和突变前最后一帧的位移判断整体移动方向。"""
        reliable_history = self._history_before_last_jump(history)
        min_samples = int(getattr(self.args, "cache_motion_min_reliable_samples", 3))
        if len(reliable_history) < max(2, min_samples):
            return 0

        start_obs = reliable_history[0]
        end_obs = reliable_history[-1]
        diff = end_obs.cx - start_obs.cx
        if diff > 0:
            return 1
        if diff < 0:
            return -1
        dx_values = self._reliable_dx_values(reliable_history)
        return self._main_motion_direction(dx_values)

    def _estimate_reliable_median_dx(self, stable: StableTrack, history_len: int) -> float:
        """取突变前连续可靠窗口中与主方向一致的最低速度。

        检测框遮挡时可能出现中心点短时突跳。这里先用整体可靠历史判断主运动方向，
        再从丢失前向前搜索连续可靠窗口；如果窗口存在明显 dx 跳变，则继续往前找。
        最终速度乘 cache_motion_velocity_scale，降低预测过冲导致 cache 过早离开中心区的风险。
        """
        min_samples = int(getattr(self.args, "cache_motion_min_reliable_samples", 3))
        history = self._history_before_last_jump(list(stable.history))
        if len(history) < 2:
            return 0.0

        fallback_len = max(int(getattr(self.args, "cache_motion_fallback_history", 20)) + 1, history_len + 1)
        recent_history = history[-fallback_len:]
        direction = self._overall_motion_direction(history)
        if direction == 0:
            return 0.0

        window_pairs = max(1, int(history_len))
        candidate_dx_values: list[float] | None = None
        for end_idx in range(len(history) - 1, window_pairs - 1, -1):
            seq = history[end_idx - window_pairs : end_idx + 1]
            if not all(
                cur.frame_idx - prev.frame_idx == 1 and self._box_pair_reliable(prev, cur)
                for prev, cur in zip(seq, seq[1:])
            ):
                continue
            dx_values = [cur.cx - prev.cx for prev, cur in zip(seq, seq[1:])]
            if len(dx_values) < min_samples:
                continue
            if self._window_has_jump(dx_values):
                continue
            candidate_dx_values = dx_values
            break

        if candidate_dx_values is None:
            candidate_dx_values = self._reliable_dx_values(recent_history)
        if len(candidate_dx_values) < min_samples:
            return 0.0
        scale = float(getattr(self.args, "cache_motion_velocity_scale", 0.5))
        return self._pick_min_same_direction_speed(candidate_dx_values, direction) * scale

    def _reliable_cache_start_obs(self, stable: StableTrack) -> Observation | None:
        history = self._history_before_last_jump(list(stable.history))
        if not history:
            return None
        last_obs = history[-1]
        if last_obs.area <= 1.0 or last_obs.width <= 1.0 or last_obs.height <= 1.0:
            return stable.last_obs
        return last_obs

    def _predicted_position_after_lost(self, stable: StableTrack, lost_frames: int) -> tuple[float | None, float | None]:
        start_obs = self._reliable_cache_start_obs(stable)
        if start_obs is None:
            return None, None
        vx, vy = self._estimate_cache_velocity(stable)
        frames = max(1, lost_frames)
        return start_obs.cx + vx * frames, start_obs.cy + vy * frames

    def _predicted_lost_outside_center(self, pred_x: float | None) -> bool:
        if pred_x is None:
            return False
        return pred_x < self.args.center_left or pred_x > self.args.center_right

    def _cached_stables(self) -> list[StableTrack]:
        return [s for s in self.stable_tracks.values() if s.state == "cache" and s.last_obs is not None]

    def _init_cache_motion(self, stable: StableTrack) -> None:
        """初始化 stable 进入 cache 后的预测位置和速度。"""
        stable.cache_pred_outside_frames = 0
        last_obs = stable.last_obs
        if last_obs is None:
            stable.cache_pred_x = None
            stable.cache_pred_y = None
            stable.cache_vx = 0.0
            stable.cache_vy = 0.0
            return
        start_obs = self._reliable_cache_start_obs(stable)
        stable.cache_pred_x = start_obs.cx if start_obs is not None else last_obs.cx
        stable.cache_pred_y = start_obs.cy if start_obs is not None else last_obs.cy
        stable.cache_vx, stable.cache_vy = self._estimate_cache_velocity(stable)

    def _update_cache_motion_expire(self, frame_idx: int) -> None:
        """持续推进 cache 预测位置，预测离开中心区后转入 lost_hold。"""
        if not getattr(self.args, "enable_cache_motion_expire", False):
            return
        min_speed = float(getattr(self.args, "cache_motion_min_speed", 1.0))
        grace_frames = int(getattr(self.args, "cache_motion_grace_frames", 30))
        required_outside = int(getattr(self.args, "cache_motion_outside_frames", 3))
        for stable in list(self.stable_tracks.values()):
            if stable.state != "cache" or stable.cache_since is None:
                continue
            if stable.cache_pred_x is None or stable.cache_pred_y is None:
                self._init_cache_motion(stable)
            if stable.cache_pred_x is None or stable.cache_pred_y is None:
                continue
            stable.cache_pred_x += stable.cache_vx
            stable.cache_pred_y += stable.cache_vy
            speed = float(np.hypot(stable.cache_vx, stable.cache_vy))
            cache_age = frame_idx - stable.cache_since
            if speed < min_speed or cache_age < grace_frames:
                continue
            outside = stable.cache_pred_x < self.args.center_left or stable.cache_pred_x > self.args.center_right
            if outside:
                stable.cache_pred_outside_frames += 1
            else:
                stable.cache_pred_outside_frames = 0
            if stable.cache_pred_outside_frames >= required_outside:
                pred_x = stable.cache_pred_x
                pred_y = stable.cache_pred_y
                vx = stable.cache_vx
                vy = stable.cache_vy
                stable.state = "lost_hold"
                stable.raw_id = None
                stable.cache_pred_x = None
                stable.cache_pred_y = None
                stable.cache_vx = 0.0
                stable.cache_vy = 0.0
                stable.cache_pred_outside_frames = 0
                self._add_lifecycle_event(
                    frame_idx,
                    stable,
                    None,
                    "cache_motion_lost_hold_no_cache",
                    extra={
                        "pred_x": round(pred_x, 2) if pred_x is not None else "",
                        "pred_y": round(pred_y, 2) if pred_y is not None else "",
                        "vx": round(vx, 3),
                        "vy": round(vy, 3),
                        "cache_age": cache_age,
                    },
                )

    def _reconnectable_stables(self, frame_idx: int) -> list[tuple[StableTrack, int, float, float]]:
        out: list[tuple[StableTrack, int, float, float]] = []
        for stable in self.stable_tracks.values():
            if stable.state != "cache" or stable.cache_since is None or stable.last_obs is None:
                continue
            cache_age = frame_idx - stable.cache_since
            pred_x = stable.cache_pred_x if stable.cache_pred_x is not None else stable.last_obs.cx
            pred_y = stable.cache_pred_y if stable.cache_pred_y is not None else stable.last_obs.cy
            out.append((stable, cache_age, pred_x, pred_y))
        return out

    def _best_reconnect_observation(
        self,
        raw: RawTrack,
        stable: StableTrack,
        pred_x: float,
        pred_y: float,
    ) -> tuple[Observation, float, float, float, float]:
        obs = raw.history[-1]
        dist_pred = float(np.hypot(obs.cx - pred_x, obs.cy - pred_y))
        assert stable.last_obs is not None
        dist_last = float(np.hypot(obs.cx - stable.last_obs.cx, obs.cy - stable.last_obs.cy))
        iou = bbox_iou(obs.bbox, stable.last_obs.bbox)
        if not self._is_fast_reconnect_candidate(raw):
            return obs, dist_pred, dist_last, iou, dist_pred

        best = (obs, dist_pred, dist_last, iou, dist_pred)
        history = sorted(raw.history, key=lambda x: x.frame_idx)
        for idx, item in enumerate(history):
            if idx > 0 and not self._box_pair_reliable(history[idx - 1], item):
                continue
            item_dist_pred = float(np.hypot(item.cx - pred_x, item.cy - pred_y))
            item_dist_last = float(np.hypot(item.cx - stable.last_obs.cx, item.cy - stable.last_obs.cy))
            item_iou = bbox_iou(item.bbox, stable.last_obs.bbox)
            if item_dist_pred < best[1]:
                best = (item, item_dist_pred, item_dist_last, item_iou, dist_pred)
        return best

    def _reconnect_start_compatible(self, raw: RawTrack, stable: StableTrack, max_dist: float) -> bool:
        """Validate the start of a candidate, before it approaches an old ID.

        A new target entering far from the last stable observation must not
        acquire that ID merely by moving close to its cached position later.
        Simultaneously observed raw tracks also cannot be continuations.
        """
        if not raw.history or stable.last_obs is None:
            return False
        first = min(raw.history, key=lambda obs: obs.frame_idx)
        reliable_history = self._sparse_crossing_history(raw) or self._multi_gap_crossing_history(raw)
        if reliable_history and reliable_history[0].frame_idx != first.frame_idx:
            # A rejected transition separates this candidate from its origin.
            # Create a new stable ID; do not bridge it back to a cached ID.
            return False
        previous = stable.last_obs
        if first.frame_idx <= previous.frame_idx:
            return False
        start_distance = float(np.hypot(first.cx - previous.cx, first.cy - previous.cy))
        return start_distance <= max_dist

    def _reconnect_candidates(self, frame_idx: int, candidates: list[RawTrack], seen_raw_ids: set[int]) -> None:
        """在候选 raw track 和 cache stable track 之间做一次性最小 cost 匹配。"""
        candidates = [
            raw
            for raw in candidates
            if raw.stable_id is None
            and (
                raw.consecutive_seen > self.args.reconnect_end_frames
                or self._is_fast_reconnect_candidate(raw)
            )
        ]
        reconnectable = self._reconnectable_stables(frame_idx)
        if not candidates or not reconnectable:
            return

        pairs = []
        for raw in candidates:
            obs = raw.history[-1]
            for stable, cache_age, pred_x, pred_y in reconnectable:
                assert stable.last_obs is not None
                max_dist = self.args.reconnect_dist_short if cache_age <= self.args.reconnect_short_age else self.args.reconnect_dist_long
                if not self._reconnect_start_compatible(raw, stable, max_dist):
                    continue
                match_obs, dist_pred, dist_last, iou, current_dist_pred = self._best_reconnect_observation(raw, stable, pred_x, pred_y)
                if dist_pred > max_dist:
                    continue
                cost = dist_pred + self.args.reconnect_iou_weight * (1.0 - iou)
                pairs.append((cost, dist_pred, dist_last, iou, pred_x, pred_y, cache_age, raw, stable, match_obs, current_dist_pred))

        used_raw: set[int] = set()
        used_stable: set[int] = set()
        for cost, dist, dist_last, iou, pred_x, pred_y, cache_age, raw, stable, match_obs, current_dist_pred in sorted(pairs, key=lambda x: x[0]):
            if raw.raw_id in used_raw or stable.stable_id in used_stable:
                continue
            raw.stable_id = stable.stable_id
            stable.raw_id = raw.raw_id
            stable.state = "active"
            stable.cache_since = None
            stable.cache_pred_x = None
            stable.cache_pred_y = None
            stable.cache_vx = 0.0
            stable.cache_vy = 0.0
            stable.cache_pred_outside_frames = 0
            # last_side describes the old track's final observation. Never
            # replay earlier samples against it or count time backwards.
            previous_frame = stable.last_seen
            new_history = [obs for obs in raw.history if obs.frame_idx > previous_frame]
            stable.last_seen = raw.last_seen
            self._append_history(stable, new_history)
            self._process_count_history(stable, new_history)
            self._add_lifecycle_event(
                frame_idx,
                stable,
                raw.raw_id,
                "reconnect",
                extra={
                    "cost": round(cost, 3),
                    "center_dist": round(dist, 3),
                    "center_dist_pred": round(dist, 3),
                    "center_dist_last": round(dist_last, 3),
                    "x": round(match_obs.cx, 2),
                    "y": round(match_obs.cy, 2),
                    "score": round(match_obs.score, 4),
                    "current_dist_pred": round(current_dist_pred, 3),
                    "pred_x": round(pred_x, 2),
                    "pred_y": round(pred_y, 2),
                    "cache_age": cache_age,
                    "iou": round(iou, 4),
                },
            )
            used_raw.add(raw.raw_id)
            used_stable.add(stable.stable_id)

    def _create_unmatched_fast_track_stables(self, frame_idx: int, candidates: list[RawTrack]) -> None:
        """无 cache 可接回时，将横向位移达标的 raw track 升级为 stable id。"""
        if not getattr(self.args, "enable_fast_track_promote", True):
            return
        for raw in candidates:
            if raw.stable_id is not None:
                continue
            if not self._is_fast_long_track_candidate(raw):
                continue
            stable = self._create_stable(raw, frame_idx, "promote_fast_track")
            # Keep full observations for diagnostics, but a sparse upgrade
            # must only count the reliable suffix that justified promotion.
            history = (self._sparse_crossing_history(raw) or self._multi_gap_crossing_history(raw)
                       or list(raw.history))
            self._process_count_history(stable, history)

    def _create_unmatched_center_stables(self, frame_idx: int, candidates: list[RawTrack]) -> None:
        """中心区出生的 raw track 在匹配失败后，根据稳定帧数创建新的 stable id。"""
        cached_exists = bool(self._cached_stables())
        for raw in candidates:
            if raw.stable_id is not None:
                continue
            required = self.args.center_create_frames_with_cache if cached_exists else self.args.center_create_frames
            if raw.born_in_center:
                required = max(required, self.args.reconnect_end_frames + 1)
            if raw.consecutive_seen < required:
                continue
            stable = self._create_stable(raw, frame_idx, "promote_from_center")
            history = list(raw.history)
            self._process_count_history(stable, history)
            self._process_ghost_count(stable, raw, history, frame_idx)

    def _process_ghost_count(self, stable: StableTrack, raw: RawTrack, observations: list[Observation], frame_idx: int) -> None:
        """处理遮挡导致的幽灵计数。

        目标从计数线另一侧被遮挡，直到过线后才在中心区重新出现时，
        普通过线轨迹不存在；该规则将其记录为 ghost count，便于业务侧区分正常计数和遮挡补计数。
        """
        if not getattr(self.args, "enable_born_left_ghost", False):
            return
        if stable.counted or stable.ghost_counted:
            return
        if not raw.born_in_center or not observations:
            return
        ordered = sorted(observations, key=lambda x: x.frame_idx)
        xs = [obs.cx for obs in ordered]
        first_x = xs[0]
        create_x = ordered[-1].cx
        if max(xs) >= self.args.line_x - self.args.born_left_ghost_dead_zone:
            return
        if self.args.exit_left <= first_x < self.args.center_left:
            return
        if self.args.center_right < first_x <= self.args.exit_right:
            return
        if not (self.args.born_left_ghost_min_x <= first_x <= self.args.born_left_ghost_max_x):
            return
        if create_x > self.args.born_left_ghost_create_max_x:
            return
        if self.args.born_left_ghost_require_leftward and create_x > first_x:
            return
        stable.ghost_counted = True
        self.ghost_right_to_left += 1
        self.ghost_net_count += 1
        self.events.append(
            {
                "frame": frame_idx,
                "time_sec": round(frame_idx / self.fps, 3) if self.fps > 0 else "",
                "stable_id": stable.stable_id,
                "raw_id": raw.raw_id,
                "direction": "ghost_right_to_left",
                "delta": 1,
                "x": round(create_x, 2),
                "y": round(ordered[-1].cy, 2),
                "score": round(ordered[-1].score, 4),
                "event": "ghost_born_left_after_occlusion",
                "first_x": round(first_x, 2),
                "max_x": round(max(xs), 2),
                "create_x": round(create_x, 2),
            }
        )

    def _expire_cache(self, frame_idx: int) -> None:
        """cache 超过配置 TTL 后结束 stable 生命周期。"""
        for stable in list(self.stable_tracks.values()):
            if stable.state != "cache" or stable.cache_since is None:
                continue
            if frame_idx - stable.cache_since >= self.args.cache_ttl_frames:
                stable.state = "dead"
                stable.destroy_reason = "cache_ttl_expired"
                self._add_lifecycle_event(frame_idx, stable, None, "destroy_cache_ttl")

    def _append_history(self, stable: StableTrack, observations: list[Observation]) -> None:
        existing_frames = {obs.frame_idx for obs in stable.history}
        for obs in observations:
            if obs.frame_idx not in existing_frames:
                stable.history.append(obs)
        stable.history.sort(key=lambda x: x.frame_idx)
        if len(stable.history) > self.args.stable_history_len:
            stable.history = stable.history[-self.args.stable_history_len :]

    def _is_count_observation_reliable(self, stable: StableTrack, obs: Observation) -> bool:
        if not getattr(self.args, "count_filter_box_jumps", True):
            return True
        prev_obs = None
        for item in reversed(stable.history):
            if item.frame_idx < obs.frame_idx:
                prev_obs = item
                break
        if prev_obs is None:
            return True
        return self._box_pair_reliable(prev_obs, obs)

    def _process_count_history(self, stable: StableTrack, observations: list[Observation]) -> None:
        """按 stable 轨迹历史更新过线计数。

        这里会跳过不可靠观测，避免遮挡导致框中心突变时产生虚假过线。
        """
        for obs in sorted(observations, key=lambda x: x.frame_idx):
            if not self._is_count_observation_reliable(stable, obs):
                continue
            cur_side = side_of_line(obs.cx, self.args.line_x, self.args.dead_zone)
            if cur_side == 0:
                continue
            if stable.last_side is None:
                stable.last_side = cur_side
                continue
            if stable.last_side * cur_side < 0:
                delta = 1 if stable.last_side == 1 and cur_side == -1 else -1
                direction = "right_to_left" if delta == 1 else "left_to_right"
                if delta == 1:
                    self.right_to_left += 1
                else:
                    self.left_to_right += 1
                self.net_count += delta
                stable.counted = True
                stable.counted_directions.add(direction)
                self.event_flash = self.args.flash_frames
                self.events.append(
                    {
                        "frame": obs.frame_idx,
                        "time_sec": round(obs.frame_idx / self.fps, 3) if self.fps > 0 else "",
                        "stable_id": stable.stable_id,
                        "raw_id": obs.raw_id,
                        "direction": direction,
                        "delta": delta,
                        "x": round(obs.cx, 2),
                        "y": round(obs.cy, 2),
                        "score": round(obs.score, 4),
                        "event": "line_cross",
                    }
                )
            stable.last_side = cur_side

    def _add_lifecycle_event(self, frame_idx: int, stable: StableTrack, raw_id: int | None, event_name: str, extra: dict | None = None) -> None:
        obs = stable.last_obs
        event = {
            "frame": frame_idx,
            "time_sec": round(frame_idx / self.fps, 3) if self.fps > 0 else "",
            "stable_id": stable.stable_id,
            "raw_id": "" if raw_id is None else raw_id,
            "direction": "",
            "delta": "",
            "x": "" if obs is None else round(obs.cx, 2),
            "y": "" if obs is None else round(obs.cy, 2),
            "score": "" if obs is None else round(obs.score, 4),
            "event": event_name,
        }
        if extra:
            event.update(extra)
        self.events.append(event)

    def stable_for_raw(self, raw_id: int) -> StableTrack | None:
        raw = self.raw_tracks.get(raw_id)
        if raw is None or raw.stable_id is None:
            return None
        return self.stable_tracks.get(raw.stable_id)

    def counts(self) -> dict:
        active = sum(1 for s in self.stable_tracks.values() if s.state == "active")
        cached = sum(1 for s in self.stable_tracks.values() if s.state == "cache")
        held = sum(1 for s in self.stable_tracks.values() if s.state == "lost_hold")
        dead = sum(1 for s in self.stable_tracks.values() if s.state == "dead")
        return {
            "right_to_left": self.right_to_left,
            "left_to_right": self.left_to_right,
            "net_count": self.net_count,
            "ghost_right_to_left": self.ghost_right_to_left,
            "ghost_left_to_right": self.ghost_left_to_right,
            "ghost_net_count": self.ghost_net_count,
            "total_with_ghost": self.net_count + self.ghost_net_count,
            "formatted_count": f"{self.net_count}+{self.ghost_net_count}" if self.ghost_net_count else str(self.net_count),
            "stable_created": self.next_stable_id - 1,
            "stable_active": active,
            "stable_cached": cached,
            "stable_held": held,
            "stable_dead": dead,
            "raw_seen": len(self.raw_tracks),
        }



def observations_from_tracked(frame_idx: int, tracked_result: list) -> list[Observation]:
    observations: list[Observation] = []
    for raw_id, tlwh, score, cls_id in tracked_result:
        if int(cls_id) != 0:
            continue
        observations.append(
            Observation(
                frame_idx=frame_idx,
                raw_id=int(raw_id),
                bbox=tlwh_to_xyxy(tlwh),
                score=float(score),
            )
        )
    return observations


def stable_result_from_tracked(manager: StableTrackManager, tracked_result: list) -> list:
    output = []
    for raw_id, tlwh, score, cls_id in tracked_result:
        if int(cls_id) != 0:
            output.append((raw_id, tlwh, score, cls_id))
            continue
        stable = manager.stable_for_raw(int(raw_id))
        if stable is None or stable.state != "active":
            continue
        output.append((stable.stable_id, tlwh, score, cls_id))
    return output
