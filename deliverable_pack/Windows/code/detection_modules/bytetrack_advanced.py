import numpy as np
from scipy.optimize import linear_sum_assignment
from detection_modules.math_utils import *

class ByteTrackAdvanced:
    """
    改进版 ByteTrack（在原实现基础上做最小修改的修正版）：
    - 修正状态机：不要在匹配前把 Tracked 标记为 Lost；在匹配后对未匹配轨迹更新时间并决定是否 mark_lost/mark_removed
    - 匹配增加 IOU gating：只有 IOU >= IOU_THRESH 的匹配才被接受（避免低 IOU 错配）
    - 匹配代价仍使用 IOU 与归一化中心距离的线性组合，但增加归一化并用 IOU 做门限
    - 新建轨迹增加最低置信度阈值（min_new_track_score）以减少噪声轨迹
    - 保持原有类接口与大部分参数名，尽量不大幅改动调用方代码
    """
    class TrackState:
        Tracked = 1
        Lost = 2
        Removed = 3

    class Track:
        _count = 0
        def __init__(self, tlwh, score, cls_id, frame_id, max_time_lost, smooth_alpha):
            self.tlwh = np.array(tlwh, dtype=np.float32)
            self.smooth_tlwh = self.tlwh.copy()
            self.score = float(score)
            self.cls_id = cls_id
            self.track_id = ByteTrackAdvanced.Track._count
            ByteTrackAdvanced.Track._count += 1

            self.state = ByteTrackAdvanced.TrackState.Tracked
            self.frame_id = frame_id
            self.time_since_update = 0
            self.accumulative_update_frames = 0

            self.max_time_lost = max_time_lost
            self.smooth_alpha = smooth_alpha

        def update(self, tlwh, score, frame_id, cls_id=None):
            self.tlwh = np.array(tlwh, dtype=np.float32)
            # EMA 平滑（保持原公式，但 alpha 可配置）
            self.smooth_tlwh = (
                self.smooth_alpha * self.tlwh + (1 - self.smooth_alpha) * self.smooth_tlwh
            )
            self.score = float(score)
            self.frame_id = frame_id
            self.time_since_update = 0
            self.accumulative_update_frames  = self.accumulative_update_frames + 1 if self.accumulative_update_frames < 1000 else 1000
            self.state = ByteTrackAdvanced.TrackState.Tracked
            if cls_id is not None:
                self.cls_id = cls_id

        def mark_lost(self):
            self.state = ByteTrackAdvanced.TrackState.Lost

        def mark_removed(self):
            self.state = ByteTrackAdvanced.TrackState.Removed

        def is_lost(self):
            return self.state == ByteTrackAdvanced.TrackState.Lost

        def is_removed(self):
            return self.state == ByteTrackAdvanced.TrackState.Removed

    # ---------------------------------------------------------
    def __init__(self, iou_weight=0.7, dist_weight=0.3, iou_thresh=0.4, max_missing_frames=15, smooth_alpha=0.8, min_new_track_score=0.6, overlap_objects_update_threshold=50):
        """
        参数:
            iou_weight: float   IOU在匹配代价中的权重
            dist_weight: float  中心距离在匹配代价中的权重
            iou_thresh: float   最小 IOU 阈值（用于接受匹配）
            max_missing_frames: int   最大允许丢失帧数
            smooth_alpha: float 平滑参数 (EMA)
            min_new_track_score: float 新建轨迹的最小置信度阈值
            new_track_border_ratio: float 新轨迹首帧中心必须在边界带内（相对图像尺寸，0.15 即 15%）
        """
        self.tracks = []
        self.IOU_WEIGHT = iou_weight
        self.DIST_WEIGHT = dist_weight
        self.IOU_THRESH = iou_thresh
        self.MAX_MISSING_FRAMES = max_missing_frames
        self.SMOOTH_ALPHA = smooth_alpha
        self.MIN_NEW_TRACK_SCORE = min_new_track_score
        self.OVERLAP_OBJECTS_UPDATE_THRESHOLD = overlap_objects_update_threshold

        self.image_size = None
        self.latest_raw_detections = []
        self.occlusion_det_result = False
    # ---------------------------------------------------------
    def _iou(self, tlwh1, tlwh2):
        x1, y1, w1, h1 = tlwh1
        x2, y2, w2, h2 = tlwh2
        xx1 = max(x1, x2)
        yy1 = max(y1, y2)
        xx2 = min(x1 + w1, x2 + w2)
        yy2 = min(y1 + h1, y2 + h2)
        w = max(0., xx2 - xx1)
        h = max(0., yy2 - yy1)
        inter = w * h
        union = w1 * h1 + w2 * h2 - inter + 1e-6
        return inter / union

    def _center_distance(self, tlwh1, tlwh2):
        cx1, cy1 = tlwh1[0] + tlwh1[2] / 2, tlwh1[1] + tlwh1[3] / 2
        cx2, cy2 = tlwh2[0] + tlwh2[2] / 2, tlwh2[1] + tlwh2[3] / 2
        return np.hypot(cx1 - cx2, cy1 - cy2)

    def _is_near_border(self, tlwh, fsize): 
        """ tlwh: [x, y, w, h] fsize: (width, height) 如果中心点落在边界带内（由 NEW_TRACK_BORDER_RATIO 决定），返回 True """ 
        x, y, w, h = tlwh 
        cx = x + w / 2.0 
        cy = y + h / 2.0 
        width, height = float(fsize[0]), float(fsize[1]) 
        # 限制比值在 [0,0.5] 之间 
        r = max(0.0, min(0.5, self.NEW_TRACK_BORDER_RATIO)) 
        if cx <= width * r or cx >= width * (1.0 - r): 
            return True 
        if cy <= height * r or cy >= height * (1.0 - r):
            return True 
        return False

    def update_raw_detections(self, detections):
        self.latest_raw_detections = detections

    def set_image_size(self, image_size):
        self.image_size = image_size

    # ---------------------------------------------------------
    def update(self, detections, other_boxes_mask, frame_id=0):
        """
        detections: [[x, y, w, h, score, cls_id], ...]
        返回:
            [(track_id, smooth_tlwh, score, cls_id), ...]
        说明：对原实现做最小修改以修复主要逻辑错误（状态机 & 匹配门限 & 新轨迹噪声），并加入“新轨迹边界约束”：
              先尝试匹配已有轨迹，再对未匹配检测在置信度足够时生成新的轨迹
        """
        # Step 1: 先只更新 time_since_update，只有超过阈值的标记为 removedb
        for trk in self.tracks:
            trk.time_since_update += 1
            x, y, w, h = trk.tlwh 
            # 接触边缘的框迅速删除, 避免在assign back阶段带来干扰
            if trk.time_since_update >= 3 and near_border((x, y, x+w, y+h), self.image_size[0], self.image_size[1], 5):
                trk.mark_removed()
                self.occlusion_det_result = boxes_mask_and_track_overlap(other_boxes_mask, trk.tlwh)
            elif trk.time_since_update > self.MAX_MISSING_FRAMES:
                trk.mark_removed()
                self.occlusion_det_result = boxes_mask_and_track_overlap(other_boxes_mask, trk.tlwh)
            # 不再在这里把 Tracked 标记为 Lost —— 那会在匹配后决定

        active_tracks = [t for t in self.tracks if not t.is_removed()]

        # Step 2: 构造代价矩阵（对于每对 track-det 计算 cost，但匹配前不改变状态）
        assigned_dets = set()
        matched_track_indices = set()
        if len(active_tracks) > 0 and len(detections) > 0:
            # 计算归一化距离基数（图像对角线）
            diag = float(np.hypot(float(self.image_size[0]), float(self.image_size[1])))
            cost_matrix = np.zeros((len(active_tracks), len(detections)), dtype=np.float32)
            for i, trk in enumerate(active_tracks):
                for j, det in enumerate(detections):
                    # 计算重叠面积占较小者的比例作为 IOU
                    iou = self._iou(trk.tlwh, det[:4])
                    # 如果 IOU 极小则设为大代价，避免被匹配
                    if iou <= 0.0:
                        cost_matrix[i, j] = 1e6
                        continue
                    dist = self._center_distance(trk.tlwh, det[:4])
                    norm_dist = dist / (diag + 1e-6)
                    cost = self.IOU_WEIGHT * (1 - iou) + self.DIST_WEIGHT * norm_dist
                    cost_matrix[i, j] = cost

            # Step 3: 匹配（Hungarian）
            row_ind, col_ind = linear_sum_assignment(cost_matrix)

            for r, c in zip(row_ind, col_ind):
                # 检查代价是否为大值（表示被 gate 掉）
                if cost_matrix[r, c] >= 1e5:
                    continue
                trk = active_tracks[r]
                det = detections[c]
                # iou = self._iou(trk.tlwh, det[:4])
                iou = overlap_on_smaller_box(trk.tlwh, det[:4])
                # 使用 IOU 门限来决定是否接受匹配（避免低 IOU 错配）
                if iou >= self.IOU_THRESH:
                    trk.update(det[:4], det[4], frame_id, det[5])
                    assigned_dets.add(c)
                    matched_track_indices.add(r)
                else:
                    # 不接受，视为未匹配
                    continue
            
            # 参数（作为方法局部变量）
            overlap_assign_back = getattr(self, "OVERLAP_ASSIGN_BACK", 0.5)   # 如果检测与已有轨迹 IoU >= 0.5，优先 assign back
            iou_assign_back = getattr(self, "IOU_ASSIGN_BACK", 0.5)          #  IoU 门限，低于此值才考虑 assign back
            center_dist_assign_px = getattr(self, "CENTER_ASSIGN_PX", 50.0)  # 像素单位的中心距离阈值（可调整）

            # 收集所有 active tracks（包括 Lost 但未 Removed），以便尝试 assign 回去
            candidate_tracks = [t for t in self.tracks if not t.is_removed()]
            
            # Step 4 replacement（优化版，全局最佳匹配，但保持原逻辑思想不变）

            # 先预构建 trk → best_det 映射，避免三层循环
            trk_best_det = {}   # trk.id -> (best_det_index, best_iou, best_cd)

            for trk_index, trk in enumerate(candidate_tracks):
                if trk.is_removed() or trk_index in matched_track_indices:
                    continue

                best_iou = -1.0
                best_cd = 1e9
                best_index = -1

                # 为该 track 寻找所有未分配 det 中的最佳匹配
                for k, d in enumerate(detections):
                    if k in assigned_dets:
                        continue

                    iou_k = iou_tlwh_arr(trk.tlwh, d[:4])
                    cd_k = center_dist(trk.tlwh, d[:4])

                    # 优先按 IOU 最大（原始逻辑）
                    if iou_k > best_iou:
                        best_iou = iou_k
                        best_cd = cd_k
                        best_index = k

                if best_index >= 0:
                    trk_best_det[trk.track_id] = (best_index, best_iou, best_cd)


            # 遍历未匹配检测（按照外层 det 结构保持一致）
            for j, det in enumerate(detections):
                if j in assigned_dets:
                    continue

                assigned_back = False

                for trk_index, trk in enumerate(candidate_tracks):
                    if trk.is_removed() or trk_index in matched_track_indices:
                        continue

                    # 如果该 track 根本没有候选匹配，跳过
                    if trk.track_id not in trk_best_det:
                        continue

                    best_index, best_iou, best_cd = trk_best_det[trk.track_id]
                    d_best = detections[best_index]

                    # --- 第一阶段: time_since_update < 10（严格） ---
                    if trk.time_since_update < 10:
                        if best_iou >= iou_assign_back or best_cd <= center_dist_assign_px:
                            trk.update(d_best[:4], d_best[4], frame_id, d_best[5])
                            assigned_dets.add(best_index)
                            assigned_back = True
                            break

                    # --- 第二阶段: 10 <= time_since_update < 25（宽松） ---
                    elif trk.time_since_update < 25:
                        # 按原逻辑使用 overlap_on_smaller_box
                        iou_relaxed = overlap_on_smaller_box(trk.tlwh, d_best[:4])

                        if iou_relaxed >= overlap_assign_back or best_cd <= center_dist_assign_px:
                            trk.update(d_best[:4], d_best[4], frame_id, d_best[5])
                            assigned_dets.add(best_index)
                            assigned_back = True
                            break

                if assigned_back:
                    continue


                # 2) 若没有 assign back，再按原策略决定是否新建
                if det[4] >= self.MIN_NEW_TRACK_SCORE:
                    self.tracks.append(
                        self.Track(det[:4], det[4], det[5], frame_id, self.MAX_MISSING_FRAMES, self.SMOOTH_ALPHA)
                    )
                else:
                    # 忽略非边界起始或置信度不够的新检测（视为噪声）
                    continue
        else:
            # 没有活动轨迹，则对高于阈值且靠近边界的检测新建
            for det in detections:
                if det[4] >= self.MIN_NEW_TRACK_SCORE:
                    self.tracks.append(
                        self.Track(det[:4], det[4], det[5], frame_id, self.MAX_MISSING_FRAMES, self.SMOOTH_ALPHA)
                    )
    
        # 尽力找回那些因为重叠因子被消除但是真实存在的目标
        missed_tracks_list = []
        matched_tracks_list = []
        for trk in self.tracks:
            if trk.accumulative_update_frames > self.OVERLAP_OBJECTS_UPDATE_THRESHOLD and trk.time_since_update > 0:
                missed_tracks_list.append(trk)
            elif trk.time_since_update == 0:
                matched_tracks_list.append(trk.tlwh)

        if missed_tracks_list:
            raw_detections = self.latest_raw_detections
            possible_missed_detections = set_difference_tlwh(matched_tracks_list, raw_detections)
            # 根据possible_missed_detections为missed_tracks_list重新分配检测框，根据overlap_on_smaller_box来计算，计算全局最优解
            for trk in missed_tracks_list:
                max_iou = -1
                best_detection = None
                for full_det in possible_missed_detections:
                    x, y, w, h, score, cls_id = full_det
                    det = [x,y,w,h]
                    iou = overlap_on_smaller_box(trk.tlwh, det)
                    if iou > max_iou:
                        max_iou = iou
                        best_detection = full_det
                if best_detection is not None and max_iou > 0.5:
                    trk.update(best_detection[:4], best_detection[4], frame_id, best_detection[5])
                    possible_missed_detections.remove(best_detection)

        # Step 5（匹配完成后 mark_lost/mark_removed） 保留，但注意匹配时我们已经把被分配回的 track time_since_update 设为 0（update 做到）
        for trk in self.tracks:
            if trk.time_since_update > 0 and not trk.is_removed():
                if trk.time_since_update > self.MAX_MISSING_FRAMES:
                    trk.mark_removed()
                    print(f"Track removed because missing {trk.time_since_update} frames: {trk.track_id}, {trk.accumulative_update_frames}")
                else:
                    trk.mark_lost()

        # Step 6: 清理 removed
        self.tracks = [t for t in self.tracks if not t.is_removed()]

        # Step 7: 输出
        outputs = []
        for trk in self.tracks:
            if trk.state != self.TrackState.Removed:
                outputs.append((trk.track_id, trk.smooth_tlwh.tolist(), trk.score, trk.cls_id))
        return outputs

    def get_occlusion_det(self):
        """
        获取当前帧是否发生遮挡
        """
        ret = self.occlusion_det_result
        self.occlusion_det_result = False
        return ret
