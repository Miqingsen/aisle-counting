import numpy as np
import cv2

def draw_detections(detections, number_to_draw, img_width, img_height, output_path):
    # 创建一个空白画布
    canvas = np.zeros((img_height, img_width, 3), dtype=np.uint8)
    # 遍历 detections，绘制框
    for i, index in enumerate(number_to_draw):
        det = detections[i]
        if len(det) == 4:
            x1, y1, w, h = det
        else:
            x1, y1, w, h, score, cls_id = det
        x2, y2 = x1 + w, y1 + h
        color = (0, 255, 0)
        text = str(index)
        cv2.rectangle(canvas, (int(x1), int(y1)), (int(x2), int(y2)), color, 2)
        cv2.putText(canvas, text, (int(x1), int(y1) - 5),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.6, color, 2)
    # 保存画布
    cv2.imwrite(output_path, canvas)

class DetectionFilter:
    """
    统一封装的检测框与跟踪结果过滤类。
    暴露两个主要方法：
        - filter_boxes(...)
        - filter_tracked_and_cleanup(...)
    """

    def __init__(
        self,
        min_center_dist,
        max_area_factor,
        max_allowed_area_overlap_factor,
        nms_iou_thresh,
        overlap_objects_filter_threshold
    ):
        """
        参数:
            min_center_dist: float
                中心点最小距离，用于中心唯一性去重。
            max_area_factor: float
                异常大框过滤因子，例如 5.0 表示保留面积不超过中位数的5倍。
            max_allowed_area_overlap_factor: float
                允许的最大重叠比例，用于 overlap 或 IoU 去重。
            nms_iou_thresh: float
                非极大值抑制（NMS）的IoU阈值，用于合并重叠检测框。
            overlap_objects_filter_threshold: int
                重叠目标过滤阈值，被其它框覆盖，而且被更新次数<=该阈值的目标将被过滤。
        """
        self.MIN_CENTER_DIST = min_center_dist
        self.MAX_AREA_FACTOR = max_area_factor
        self.MAX_ALLOWED_AREA_OVERLAP_FACTOR = max_allowed_area_overlap_factor
        self.NMS_IOU_THRESH = nms_iou_thresh
        self.OVERLAP_OBJECTS_FILTER_THRESHOLD = overlap_objects_filter_threshold
    # ------------------------------------------------------------
    def filter_tracked_and_cleanup(
        self,
        tracked_list,
        tracker_obj,
        frame_count
    ):
        """
        过滤完全被大框包含的小框，并同步清理 tracker 内部轨迹。
        """

        max_area_factor = self.MAX_AREA_FACTOR
        max_overlap = self.MAX_ALLOWED_AREA_OVERLAP_FACTOR
        min_center_dist = self.MIN_CENTER_DIST

        original_tracked_list = []
        for trk in tracker_obj.tracks:
            if trk.state != tracker_obj.TrackState.Removed:
                original_tracked_list.append(trk)

        if not original_tracked_list:
            return []

        # ----------------------------------------------------------
        # ① 根据面积过滤掉异常大框（基于中位数）
        # ----------------------------------------------------------
        if len(original_tracked_list) > 10:
            areas = [t.smooth_tlwh[2] * t.smooth_tlwh[3] for t in original_tracked_list]
            median_area = float(np.median(areas))
            keep_idx = [i for i, a in enumerate(areas)
                        if a <= max_area_factor * median_area]
            if not keep_idx:
                return []
            cand = [original_tracked_list[i] for i in keep_idx]
        else:
            cand = original_tracked_list[:]  # 不做大框过滤

        # ----------------------------------------------------------
        # ② 完整包含过滤：去掉被更大框大部分覆盖的小框
        # ----------------------------------------------------------
        cand_sorted = sorted(cand, key=lambda x: x.smooth_tlwh[2] * x.smooth_tlwh[3])

        final = []
        removed_ids = set()

        for i, trk in enumerate(cand_sorted):
            tid, tlwh, score, cls_id = trk.track_id, trk.smooth_tlwh, trk.score, trk.cls_id
            x1, y1, w1, h1 = tlwh
            box1 = [x1, y1, x1 + w1, y1 + h1]
            area1 = w1 * h1

            drop = False

            # 与所有更大的框比较
            for other in cand_sorted[i+1:]:
                o_tid = other.track_id
                o_tlwh = other.smooth_tlwh
                x2, y2, w2, h2 = o_tlwh
                box2 = [x2, y2, x2 + w2, y2 + h2]

                # 交集 x1最大值 y1最大值 x2最小值 y2最小值
                ix1, iy1 = max(box1[0], box2[0]), max(box1[1], box2[1])
                ix2, iy2 = min(box1[2], box2[2]), min(box1[3], box2[3])
                inter = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)

                # 小框是否被大框包含 而且 小框的更新帧数小于等于25 则被丢弃
                center_dist_squared = ((x1 + w1/2) - (x2 + w2/2))**2 + ((y1 + h1/2) - (y2 + h2/2))**2
                if area1 > 0 and (inter >= max_overlap * area1 or center_dist_squared <= min_center_dist**2):
                    # result_indicator = 0
                    # result_indicator += 2 if (inter >= max_overlap * area1) else 0
                    # result_indicator += 3 if (center_dist_squared <= min_center_dist**2) else 0
                    if trk.accumulative_update_frames <= self.OVERLAP_OBJECTS_FILTER_THRESHOLD:
                        drop = True
                        removed_ids.add(tid)
                    # overlap_ratio = inter / area1
                    # Track removed by filter: 6, target 9, 151, 186 because of 2, overlap_ratio: 0.9185488820075989
                    # 6匹配到9上 9匹配不了导致保持了原来的框
                    # print(f"Track removed by filter: {tid}, target {o_tid}, {trk.accumulative_update_frames}, {frame_count} because of {result_indicator}, overlap_ratio: {overlap_ratio}")
                    # if tid == 6:
                    #     det_list = []
                    #     det_list.append(trk.tlwh)
                    #     det_list.append(other.tlwh)
                    #     index_list = []
                    #     index_list.append(tid)
                    #     index_list.append(o_tid)
                    #     draw_detections(det_list, index_list, 1440, 2560, "./debug_1224_original.jpg")
                    break

            if not drop:
                final.append((trk.track_id, trk.tlwh.tolist(), trk.score, trk.cls_id))

        # ----------------------------------------------------------
        # ③ 彻底删除 tracker 内对应轨迹（非常关键！！！）
        # ----------------------------------------------------------
        if removed_ids:
            tracker_obj.tracks = [
                t for t in tracker_obj.tracks if t.track_id not in removed_ids
            ]

        return final

    def filter_boxes_nms(self, boxes, scores, cls_ids):
        """
        改进版 filter_boxes：在原有“中位数面积过滤 + 包含过滤”逻辑基础上加入 class-aware IoU 聚类（类似 NMS）。
        输入 boxes: [x1,y1,x2,y2]，返回 [[x,y,w,h,score,cls_id], ...]
        """
        if len(boxes) == 0:
            return [], []

        max_area_factor = self.MAX_AREA_FACTOR
        max_overlap = self.MAX_ALLOWED_AREA_OVERLAP_FACTOR
        min_center_dist = self.MIN_CENTER_DIST
        iou_nms_thresh = self.NMS_IOU_THRESH  # 可配置

        # 转为内部结构
        dets = []
        xywh_original_dets = []
        for i, (box, s, c) in enumerate(zip(boxes, scores, cls_ids)):
            x1, y1, x2, y2 = box
            w, h = x2 - x1, y2 - y1
            dets.append({'idx': i, 'tlwh': (x1, y1, w, h), 'score': float(s), 'cls': int(c)})
            xywh_original_dets.append([x1, y1, w, h, float(s), int(c)])

        if not dets:
            return [], []

        # ① 根据面积过滤异常大框（和你原逻辑一致）
        if len(dets) > 10:
            areas = [d['tlwh'][2] * d['tlwh'][3] for d in dets]
            median_area = float(np.median(areas))
            keep_idx = [i for i, a in enumerate(areas) if a <= max_area_factor * median_area]
            if not keep_idx:
                return [], []
            cand = [dets[i] for i in keep_idx]
        else:
            cand = dets[:]

        # ② class-aware IoU 聚类（简单 NMS 风格：簇内保留面积最大项）
        def iou_tlwh(a, b):
            ax, ay, aw, ah = a
            bx, by, bw, bh = b
            xx1 = max(ax, bx); yy1 = max(ay, by)
            xx2 = min(ax + aw, bx + bw); yy2 = min(ay + ah, by + bh)
            w = max(0., xx2 - xx1); h = max(0., yy2 - yy1)
            inter = w * h
            union = aw * ah + bw * bh - inter + 1e-6
            return inter / union

        by_class = {}
        for d in cand:
            by_class.setdefault(d['cls'], []).append(d)

        nms_kept = []
        for cls, items in by_class.items():
            # sort by area desc
            items_sorted = sorted(items, key=lambda x: x['tlwh'][2] * x['tlwh'][3], reverse=True)
            used = [False] * len(items_sorted)
            for i, di in enumerate(items_sorted):
                if used[i]:
                    continue
                # keep di, suppress overlapping smaller-area boxes
                nms_kept.append(di)
                for j in range(i+1, len(items_sorted)):
                    if used[j]:
                        continue
                    if iou_tlwh(di['tlwh'], items_sorted[j]['tlwh']) >= iou_nms_thresh:
                        used[j] = True

        # ③ 完整包含过滤（沿用你原逻辑，但在 nms_kept 上执行）
        cand_sorted = sorted(nms_kept, key=lambda x: x['tlwh'][2] * x['tlwh'][3])
        final = []
        removed_idxs = set()
        for i, det in enumerate(cand_sorted):
            idx, tlwh, score, cls_id = det['idx'], det['tlwh'], det['score'], det['cls']
            x1, y1, w1, h1 = tlwh
            box1 = [x1, y1, x1 + w1, y1 + h1]
            area1 = w1 * h1
            drop = False
            for other in cand_sorted[i+1:]:
                _, o_tlwh, _, _ = other['idx'], other['tlwh'], other['score'], other['cls']
                x2, y2, w2, h2 = o_tlwh
                box2 = [x2, y2, x2 + w2, y2 + h2]
                ix1, iy1 = max(box1[0], box2[0]), max(box1[1], box2[1])
                ix2, iy2 = min(box1[2], box2[2]), min(box1[3], box2[3])
                inter = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
                center_dist = ((x1 + w1/2) - (x2 + w2/2))**2 + ((y1 + h1/2) - (y2 + h2/2))**2
                if area1 > 0 and (inter >= max_overlap * area1 or center_dist <= min_center_dist**2):
                    drop = True
                    removed_idxs.add(idx)
                    break
            if not drop:
                final.append((idx, tlwh, score, cls_id))

        # 输出格式转换
        out = []
        for tid, tlwh, score, cls_id in final:
            x, y, w, h = tlwh
            # if (y + h/2.0) <= 1000:
            out.append([x, y, w, h, score, cls_id])
        return out, xywh_original_dets
