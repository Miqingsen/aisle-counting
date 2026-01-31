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
        # if frame_id in [184, 185, 186]:
        #     print(f"Frame {frame_id}: {len(detections)} detections {len(active_tracks)} tracks")
        #     alive_track_ids = [trk.track_id for trk in active_tracks]
        #     print(f"alive_track_ids: {alive_track_ids}")

        # Frame 184: 5 detections 6 tracks
        # alive_track_ids: [1, 2, 3, 5, 6, 8]
        # row_ind: [0 1 2 4 5], col_ind: [0 1 2 3 4]
        # track_id_to_index: {1: 0, 2: 1, 3: 2, 5: 3, 6: 4, 8: 5}
        # cost_matrix: [[4.4579033e-02 1.0000000e+06 7.4806422e-01 1.0000000e+06 1.0000000e+06]
        #  [1.0000000e+06 2.1142041e-02 7.2144914e-01 7.7768493e-01 1.0000000e+06]
        #  [7.6077259e-01 7.0650721e-01 6.0881980e-02 7.3205882e-01 1.0000000e+06]
        #  [6.2436801e-01 7.6915568e-01 4.4720694e-01 8.0035311e-01 1.0000000e+06]
        #  [1.0000000e+06 7.7552503e-01 7.2826374e-01 2.3636047e-02 6.9379461e-01]
        #  [1.0000000e+06 1.0000000e+06 1.0000000e+06 7.0129633e-01 3.5869073e-02]]
        # frame_id: 184, track_id: 1, assinged with iou: 0.974
        # frame_id: 184, track_id: 2, assinged with iou: 0.991
        # frame_id: 184, track_id: 3, assinged with iou: 0.984
        # frame_id: 184, track_id: 6, assinged with iou: 0.998
        # frame_id: 184, track_id: 8, assinged with iou: 0.984
        # track_id: 5, not matched in frame_id: 184
        # Frame 185: 5 detections 6 tracks
        # alive_track_ids: [1, 2, 3, 5, 6, 8]
        # row_ind: [0 1 2 4 5], col_ind: [0 1 2 3 4]
        # track_id_to_index: {1: 0, 2: 1, 3: 2, 5: 3, 6: 4, 8: 5}
        # cost_matrix: [[7.3436280e-03 1.0000000e+06 7.4383903e-01 1.0000000e+06 1.0000000e+06]
        #  [1.0000000e+06 1.8287640e-02 7.1917391e-01 7.7790177e-01 1.0000000e+06]
        #  [7.5154054e-01 7.1153748e-01 6.9005050e-02 7.3290104e-01 1.0000000e+06]
        #  [6.2420666e-01 7.6598895e-01 4.1910419e-01 7.9960161e-01 1.0000000e+06]
        #  [1.0000000e+06 7.7729458e-01 7.4038523e-01 5.3038549e-02 6.7822796e-01]
        #  [1.0000000e+06 1.0000000e+06 1.0000000e+06 6.7695743e-01 3.1163486e-02]]
        # frame_id: 185, track_id: 1, assinged with iou: 0.999
        # frame_id: 185, track_id: 2, assinged with iou: 0.990
        # frame_id: 185, track_id: 3, assinged with iou: 0.963
        # frame_id: 185, track_id: 6, assinged with iou: 0.995
        # frame_id: 185, track_id: 8, assinged with iou: 0.987
        # Frame 186: 5 detections 6 tracks
        # alive_track_ids: [1, 2, 3, 5, 6, 8]
        # row_ind: [1 2 3 4 5], col_ind: [0 1 2 4 3]
        # track_id_to_index: {1: 0, 2: 1, 3: 2, 5: 3, 6: 4, 8: 5}
        # cost_matrix: [[1.0000000e+06 7.4458468e-01 1.0000000e+06 1.0000000e+06 1.0000000e+06]
        #  [1.5746852e-02 7.0928699e-01 7.7684182e-01 1.0000000e+06 1.0000000e+06]
        #  [7.1381617e-01 5.0539497e-02 7.4028194e-01 1.0000000e+06 1.0000000e+06]
        #  [7.6481181e-01 4.2305297e-01 7.9814929e-01 1.0000000e+06 1.0000000e+06]
        #  [7.7935100e-01 7.5000578e-01 1.7923016e-02 1.0000000e+06 6.5905797e-01]
        #  [1.0000000e+06 1.0000000e+06 6.7099458e-01 7.7737468e-01 6.7521639e-02]]
        # frame_id: 186, track_id: 2, assinged with iou: 0.996
        # frame_id: 186, track_id: 3, assinged with iou: 0.992
        # frame_id: 186, track_id: 6, assinged with iou: 0.529
        # track_id: 1, not matched in frame_id: 186
        # track_id: 8, not matched in frame_id: 186
        # New track: 9 186, 0, 0.876
        # New track: 10 186, 0, 0.718
        # 2025-12-23 23:52:07 已处理帧数: 193, 总帧数: 500, 当前进度: 38.60%Assign back by overlap: 1, 201, 16
        # 2025-12-23 23:52:11 已处理帧数: 263, 总帧数: 500, 当前进度: 52.60%New track: 11 275, 0, 0.601
        # 2025-12-23 23:52:14 已处理帧数: 317, 总帧数: 500, 当前进度: 63.40%New track: 12 329, 0, 0.624
        # 2025-12-23 23:52:15 已处理帧数: 335, 总帧数: 500, 当前进度: 67.00%Assign back by overlap: 9, 343, 5
        # New track: 13 344, 0, 0.781
        # 2025-12-23 23:52:19 已处理帧数: 404, 总帧数: 500, 当前进度: 80.80%New track: 14 417, 0, 0.670
        # 2025-12-23 23:52:24 已处理帧数: 493, 总帧数: 500, 当前进度: 98.60%
        # 视频文件读取完毕

        # Step 2: 构造代价矩阵（对于每对 track-det 计算 cost，但匹配前不改变状态）
        assigned_dets = set()
        matched_track_indices = set()
        if len(active_tracks) > 0 and len(detections) > 0:
            # 计算归一化距离基数（图像对角线）
            diag = float(np.hypot(float(self.image_size[0]), float(self.image_size[1])))
            cost_matrix = np.zeros((len(active_tracks), len(detections)), dtype=np.float32)
            for i, trk in enumerate(active_tracks):
                for j, det in enumerate(detections):
                    # 计算二者的iou
                    iou = self._iou(trk.tlwh, det[:4])
                    # 如果 IOU 极小则设为大代价，避免被匹配
                    if iou <= self.IOU_THRESH:
                        cost_matrix[i, j] = 1e6
                        continue
                    dist = self._center_distance(trk.tlwh, det[:4])
                    norm_dist = dist / (diag + 1e-6)
                    cost = self.IOU_WEIGHT * (1 - iou) + self.DIST_WEIGHT * norm_dist
                    cost_matrix[i, j] = cost

            # Step 3: 匹配（Hungarian）
            row_ind, col_ind = linear_sum_assignment(cost_matrix)
            # if frame_id in [184, 185, 186]:
            #     print(f"row_ind: {row_ind}, col_ind: {col_ind}")
            #     # 存储下标i与trk.track_id的对应关系
            #     track_id_to_index = {trk.track_id: i for i, trk in enumerate(active_tracks)}
            #     print(f"track_id_to_index: {track_id_to_index}")
            #     # 打印代价矩阵
            #     print(f"cost_matrix: {cost_matrix}")
            #     # 绘制检测框
            #     draw_detections(detections, col_ind, self.image_size[0], self.image_size[1], f"../debug_images/strong_filtered/frame_{frame_id}_detections_debug.jpg")
            #     # 绘制所有track的框
            #     active_tracks_tlwh = [(trk.tlwh[0], trk.tlwh[1], trk.tlwh[2], trk.tlwh[3]) for trk in active_tracks]
            #     draw_detections(active_tracks_tlwh, row_ind, self.image_size[0], self.image_size[1], f"../debug_images/strong_filtered/frame_{frame_id}_tracks_debug.jpg")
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
                    # if frame_id in [184, 185, 186]:
                    #     print(f"frame_id: {frame_id}, track_id: {trk.track_id}, assinged with iou: {iou:.3f}")
                    trk.update(det[:4], det[4], frame_id, det[5])
                    assigned_dets.add(c)
                    matched_track_indices.add(r)
                else:
                    # 不接受，视为未匹配
                    continue
            # if frame_id in [184, 185, 186]:
            #     for trk in self.tracks:
            #         if trk.time_since_update == 1:
            #             print(f"track_id: {trk.track_id}, not matched in frame_id: {frame_id}")

            # 参数（作为方法局部变量）
            stage1_overlap_thr = self.IOU_THRESH - 0.1   # 如果检测与已有轨迹 IoU >= 0.5，优先 assign back
            stage2_overlap_thr = self.IOU_THRESH - 0.2   # 如果检测与已有轨迹 IoU >= 0.3，优先 assign back
            center_dist_assign_px = 50  # 像素单位的中心距离阈值（可调整）

            # 收集所有 active tracks（包括 Lost 但未 Removed），以便尝试 assign 回去
            candidate_tracks = [t for t in self.tracks if not t.is_removed()]
            
            # Step 4 replacement（优化版，全局最佳匹配，但保持原逻辑思想不变） 
            # 在剩下的检测框中为本帧未匹配的track寻找可能的匹配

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
                    if trk.time_since_update < 10 and trk.accumulative_update_frames >= 5:
                        iou_relaxed = overlap_on_smaller_box(trk.tlwh, d_best[:4])
                        if iou_relaxed >= stage1_overlap_thr or best_cd <= center_dist_assign_px:
                            # print(f"Assign back stage 1: {trk.track_id}, {frame_id}")
                            trk.update(d_best[:4], d_best[4], frame_id, d_best[5])
                            assigned_dets.add(best_index)
                            assigned_back = True
                            break

                    # --- 第二阶段: 10 <= time_since_update < 25（宽松） ---
                    elif trk.time_since_update < 25 and trk.accumulative_update_frames >= 5:
                        # 按原逻辑使用 overlap_on_smaller_box
                        iou_relaxed = overlap_on_smaller_box(trk.tlwh, d_best[:4])
                        if iou_relaxed >= stage2_overlap_thr or best_cd <= center_dist_assign_px:
                            # print(f"Assign back stage 2: {trk.track_id}, {frame_id}")
                            trk.update(d_best[:4], d_best[4], frame_id, d_best[5])
                            assigned_dets.add(best_index)
                            assigned_back = True
                            break

                if assigned_back:
                    continue

                # 2) 若没有 assign back，再按原策略决定是否新建
                if det[4] >= self.MIN_NEW_TRACK_SCORE:
                    # print(f"New track: {self.Track._count} {frame_id}, {det[5]}, {det[4]:.3f}")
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
                    # print(f"New track: {self.Track._count} {frame_id}, {det[5]}, {det[4]:.3f}")
                    self.tracks.append(
                        self.Track(det[:4], det[4], det[5], frame_id, self.MAX_MISSING_FRAMES, self.SMOOTH_ALPHA)
                    )
    
        # 尽力找回那些因为重叠因子被消除但是真实存在的目标
        missed_tracks_list = []
        matched_tracks_list = []
        for trk in self.tracks:
            if trk.accumulative_update_frames > self.OVERLAP_OBJECTS_UPDATE_THRESHOLD and trk.time_since_update >= 5:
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
                    # print(f"Assign back by overlap: {trk.track_id}, {frame_id}, {trk.time_since_update}")
                    trk.update(best_detection[:4], best_detection[4], frame_id, best_detection[5])
                    possible_missed_detections.remove(best_detection)

        # Step 5（匹配完成后 mark_lost/mark_removed） 保留，但注意匹配时我们已经把被分配回的 track time_since_update 设为 0（update 做到）
        for trk in self.tracks:
            if trk.time_since_update > 0 and not trk.is_removed():
                if trk.time_since_update > self.MAX_MISSING_FRAMES:
                    trk.mark_removed()
                    # print(f"Track removed because missing {trk.time_since_update} frames: {trk.track_id}, {trk.accumulative_update_frames}")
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
