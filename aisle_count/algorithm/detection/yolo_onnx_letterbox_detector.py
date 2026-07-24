import os
import time

import cv2
import numpy as np
import onnx
import onnxruntime as ort

def generate_big_boxes_mask(boxes_xyxy: np.ndarray, image_shape: tuple[int, int], area_ratio: float = 0.08) -> np.ndarray:
    """Return a pixel mask for large non-target boxes used by occlusion logic."""
    h, w = image_shape[:2]
    mask = np.zeros((int(h), int(w)), dtype=bool)
    boxes = np.asarray(boxes_xyxy, dtype=np.float32).reshape(-1, 4)
    if boxes.size == 0:
        return mask
    image_area = max(1.0, float(h * w))
    for x1, y1, x2, y2 in boxes:
        bw = max(0.0, float(x2 - x1))
        bh = max(0.0, float(y2 - y1))
        if bw * bh < image_area * float(area_ratio):
            continue
        ix1 = max(0, min(int(w), int(x1)))
        iy1 = max(0, min(int(h), int(y1)))
        ix2 = max(0, min(int(w), int(x2)))
        iy2 = max(0, min(int(h), int(y2)))
        if ix1 < ix2 and iy1 < iy2:
            mask[iy1:iy2, ix1:ix2] = True
    return mask


class YoloOnnxLetterboxDetector:

    def __init__(
        self,
        model_path_640: str,
        model_path_1280: str,
        conf_thr: float = 0.25,
        providers=None,
        class_path: str = None,
        force_model_size: int = 0,
        nms_iou_thresh: float = 0.5,
        load_sessions: bool = True,
    ):
        self.model_path_640 = model_path_640
        self.model_path_1280 = model_path_1280
        self.conf_thr_for_target = conf_thr
        self.conf_thr_for_others = 0.20
        # 与 tmp/bytetrack_stable_count_onnx.py 保持一致：
        # 先按 det_low_thresh 过滤目标类，再使用 OpenCV NMSBoxes 做后处理。
        self.nms_iou_thresh = float(nms_iou_thresh)
        self.providers = providers or ["CUDAExecutionProvider", "CPUExecutionProvider"]
        self.force_model_size = int(force_model_size or 0)
        self.load_sessions = bool(load_sessions)
        if self.force_model_size not in (0, 640, 1280):
            raise ValueError(f"Unsupported force_model_size: {self.force_model_size}")

        self.sess_640 = None
        self.input_name_640 = None
        self.output_name_640 = None
        self.shape_640 = None
        self.INPUT_SIZE_640 = 640
        self.INPUT_HW_640 = (640, 640)
        self.sess_1280 = None
        self.input_name_1280 = None
        self.output_name_1280 = None
        self.shape_1280 = None
        self.INPUT_SIZE_1280 = 1280
        self.INPUT_HW_1280 = (1280, 1280)

        if not self.load_sessions:
            model = onnx.load(model_path_1280)
            shape = []
            for dim in model.graph.input[0].type.tensor_type.shape.dim:
                shape.append(int(dim.dim_value) if dim.dim_value else dim.dim_param or None)
            self.shape_1280 = shape
            h = shape[2] if len(shape) > 2 and isinstance(shape[2], int) else 1280
            w = shape[3] if len(shape) > 3 and isinstance(shape[3], int) else h
            self.INPUT_HW_1280 = (h, w)
            self.INPUT_SIZE_1280 = w
        elif self.force_model_size in (0, 640):
            self.sess_640 = ort.InferenceSession(model_path_640, providers=self.providers)
            self.input_name_640 = self.sess_640.get_inputs()[0].name
            self.output_name_640 = self.sess_640.get_outputs()[0].name
            self.shape_640 = self.sess_640.get_inputs()[0].shape
            h = self.shape_640[2] if isinstance(self.shape_640[2], int) else 640
            w = self.shape_640[3] if len(self.shape_640) > 3 and isinstance(self.shape_640[3], int) else h
            self.INPUT_HW_640 = (h, w)
            self.INPUT_SIZE_640 = w

        if self.load_sessions and self.force_model_size in (0, 1280):
            self.sess_1280 = ort.InferenceSession(model_path_1280, providers=self.providers)
            self.input_name_1280 = self.sess_1280.get_inputs()[0].name
            self.output_name_1280 = self.sess_1280.get_outputs()[0].name
            self.shape_1280 = self.sess_1280.get_inputs()[0].shape
            h = self.shape_1280[2] if isinstance(self.shape_1280[2], int) else 1280
            w = self.shape_1280[3] if len(self.shape_1280) > 3 and isinstance(self.shape_1280[3], int) else h
            self.INPUT_HW_1280 = (h, w)
            self.INPUT_SIZE_1280 = w

        self.class_names = self._load_classes(class_path) if class_path else None
        self.pig_id = self.class_names.index("pig")

        self.state_counter_1280 = 0
        self.selected_sess = self.sess_1280 if self.sess_1280 is not None else self.sess_640
        self.img_area = None
        self.last_profile: dict = {}
        self.preprocess_mode = os.environ.get("ONNX_DETECTOR_PREPROCESS_MODE", "letterbox").strip().lower()

    def set_img_area(self, img_size: tuple):
        self.img_area = img_size[0] * img_size[1]

    def is_using_1280(self) -> bool:
        return self.selected_sess is self.sess_1280

    def estimate_crowded(self, tracked_list):
        n1, a1 = 5, 0.0025
        n2, a2 = 5, 0.15
        n3 = 6
        n = len(tracked_list)
        if self.img_area is None:
            raise ValueError("img_area not initialized")
        if n == 0:
            return False
        total_area = sum(tlwh[2] * tlwh[3] for _, tlwh, _, _ in tracked_list)
        avg_area_ratio = (total_area / n) / self.img_area
        total_area_ratio = total_area / self.img_area
        return (
            (n >= n1 and avg_area_ratio <= a1)
            or (n >= n2 and total_area_ratio >= a2)
            or (n >= n3)
        )

    def update_selected_sess(self, tracked_list):
        if self.force_model_size or self.sess_640 is None or self.sess_1280 is None:
            return
        min_1280_frames = 25
        is_crowded = self.estimate_crowded(tracked_list)
        using_1280 = self.is_using_1280()
        if using_1280:
            self.state_counter_1280 += 1
            if self.state_counter_1280 < min_1280_frames:
                return
            if not is_crowded:
                self.selected_sess = self.sess_640
                self.state_counter_1280 = 0
        elif is_crowded:
            self.selected_sess = self.sess_1280
            self.state_counter_1280 = 1

    def _get_session_bundle(self, use_1280=None):
        if use_1280 is None:
            use_1280 = self.is_using_1280()
        if self.force_model_size:
            use_1280 = self.force_model_size == 1280
        if use_1280:
            if self.sess_1280 is None:
                raise RuntimeError("1280 model was not loaded")
            return self.sess_1280, self.input_name_1280, self.output_name_1280, self.shape_1280, self.INPUT_SIZE_1280, True
        if self.sess_640 is None:
            raise RuntimeError("640 model was not loaded")
        return self.sess_640, self.input_name_640, self.output_name_640, self.shape_640, self.INPUT_SIZE_640, False

    def _input_hw(self, use_1280=None):
        if use_1280 is None:
            use_1280 = self.is_using_1280()
        if self.force_model_size:
            use_1280 = self.force_model_size == 1280
        return self.INPUT_HW_1280 if use_1280 else self.INPUT_HW_640

    @staticmethod
    def _supports_batch(input_shape):
        batch_dim = input_shape[0] if input_shape else None
        if isinstance(batch_dim, int):
            return batch_dim != 1
        return True

    @staticmethod
    def _fixed_batch_size(input_shape):
        batch_dim = input_shape[0] if input_shape else None
        if isinstance(batch_dim, int) and batch_dim > 0:
            return batch_dim
        return None

    # ---- preprocessing ----

    def _center_crop(self, frame: np.ndarray):
        h, w = frame.shape[:2]
        side = min(w, h)
        x_off = (w - side) // 2
        y_off = (h - side) // 2
        cropped = frame[y_off:y_off + side, x_off:x_off + side]
        return cropped, x_off, y_off, side

    def _letterbox_frame(self, frame: np.ndarray, input_h: int, input_w: int):
        h, w = frame.shape[:2]
        scale = min(input_w / w, input_h / h)
        new_w = int(round(w * scale))
        new_h = int(round(h * scale))
        resized = cv2.resize(frame, (new_w, new_h), interpolation=cv2.INTER_LINEAR)
        canvas = np.full((input_h, input_w, 3), 114, dtype=np.uint8)
        pad_x = (input_w - new_w) // 2
        pad_y = (input_h - new_h) // 2
        canvas[pad_y:pad_y + new_h, pad_x:pad_x + new_w] = resized
        return canvas, scale, pad_x, pad_y

    def _prepare_frame(self, frame: np.ndarray, input_h: int, input_w: int):
        if self.preprocess_mode == "letterbox":
            prepared, scale, pad_x, pad_y = self._letterbox_frame(frame, input_h, input_w)
            return prepared, 0, 0, frame.shape[1], scale, pad_x, pad_y
        h, w = frame.shape[:2]
        if h == input_h and w == input_w:
            return frame, 0, 0, min(input_h, input_w), 1.0, 0, 0
        cropped, x_off, y_off, crop_side = self._center_crop(frame)
        scale = input_w / crop_side
        return cropped, x_off, y_off, crop_side, scale, 0, 0

    def _preprocess(self, cropped: np.ndarray, model_input_size):
        input_h, input_w = model_input_size if isinstance(model_input_size, tuple) else (model_input_size, model_input_size)
        t0 = time.perf_counter()
        if cropped.shape[0] == input_h and cropped.shape[1] == input_w:
            img = cropped
        else:
            img = cv2.resize(cropped, (input_w, input_h), interpolation=cv2.INTER_LINEAR)
        t1 = time.perf_counter()
        img = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
        t2 = time.perf_counter()
        img = img.transpose(2, 0, 1)
        t3 = time.perf_counter()
        img = img.astype(np.float32) / 255.0
        t4 = time.perf_counter()
        img = np.expand_dims(img, axis=0)
        t5 = time.perf_counter()
        profile = {
            "resize_ms": (t1 - t0) * 1000,
            "cvt_ms": (t2 - t1) * 1000,
            "transpose_ms": (t3 - t2) * 1000,
            "norm_ms": (t4 - t3) * 1000,
            "blob_ms": (t5 - t4) * 1000,
        }
        profile["pre_ms"] = sum(profile.values())
        return img, profile

    def _preprocess_no_blob(self, cropped: np.ndarray, model_input_size):
        input_h, input_w = model_input_size if isinstance(model_input_size, tuple) else (model_input_size, model_input_size)
        t0 = time.perf_counter()
        if cropped.shape[0] == input_h and cropped.shape[1] == input_w:
            img = cropped
        else:
            img = cv2.resize(cropped, (input_w, input_h), interpolation=cv2.INTER_LINEAR)
        t1 = time.perf_counter()
        img = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
        t2 = time.perf_counter()
        img = img.transpose(2, 0, 1)
        t3 = time.perf_counter()
        img = img.astype(np.float32) / 255.0
        t4 = time.perf_counter()
        profile = {
            "resize_ms": (t1 - t0) * 1000,
            "cvt_ms": (t2 - t1) * 1000,
            "transpose_ms": (t3 - t2) * 1000,
            "norm_ms": (t4 - t3) * 1000,
            "blob_ms": 0.0,
        }
        profile["pre_ms"] = sum(profile.values())
        return img, profile

    def preprocess(self, frame: np.ndarray, use_1280=None):
        _use_1280 = self.force_model_size == 1280 if self.force_model_size else (self.is_using_1280() if use_1280 is None else bool(use_1280))
        model_input_size = self._input_hw(_use_1280)
        input_h, input_w = model_input_size
        t_crop_start = time.perf_counter()
        cropped, x_off, y_off, crop_side, scale, pad_x, pad_y = self._prepare_frame(frame, input_h, input_w)
        t_crop_end = time.perf_counter()
        img, preprocess_profile = self._preprocess(cropped, model_input_size)
        prepare_frame_ms = (t_crop_end - t_crop_start) * 1000
        preprocess_profile["prepare_frame_ms"] = prepare_frame_ms
        preprocess_profile["crop_ms"] = prepare_frame_ms
        return img, (frame.shape[:2], x_off, y_off, crop_side, model_input_size, scale, pad_x, pad_y), preprocess_profile

    def preprocess_batch(self, frames, use_1280=None):
        batch_size = len(frames)
        metas = []
        profile_sum = {
            "prepare_frame_ms": 0.0, "crop_ms": 0.0, "resize_ms": 0.0, "cvt_ms": 0.0,
            "transpose_ms": 0.0, "norm_ms": 0.0, "blob_ms": 0.0, "pre_ms": 0.0,
        }
        _use_1280 = self.force_model_size == 1280 if self.force_model_size else (self.is_using_1280() if use_1280 is None else bool(use_1280))
        model_input_size = self._input_hw(_use_1280)
        input_h, input_w = model_input_size
        if batch_size <= 0:
            return np.empty((0, 3, 0, 0), dtype=np.float32), metas, profile_sum

        batch_tensor = np.empty((batch_size, 3, input_h, input_w), dtype=np.float32)
        inv_255 = np.float32(1.0 / 255.0)

        for idx, frame in enumerate(frames):
            t_crop_start = time.perf_counter()
            cropped, x_off, y_off, crop_side, scale, pad_x, pad_y = self._prepare_frame(frame, input_h, input_w)
            t_crop_end = time.perf_counter()

            t0 = time.perf_counter()
            if cropped.shape[0] == input_h and cropped.shape[1] == input_w:
                img = cropped
            else:
                img = cv2.resize(cropped, (input_w, input_h), interpolation=cv2.INTER_LINEAR)
            t1 = time.perf_counter()

            t2 = time.perf_counter()
            out = batch_tensor[idx]
            np.multiply(img[:, :, 2], inv_255, out=out[0], casting="unsafe")
            np.multiply(img[:, :, 1], inv_255, out=out[1], casting="unsafe")
            np.multiply(img[:, :, 0], inv_255, out=out[2], casting="unsafe")
            t3 = time.perf_counter()

            metas.append((frame.shape[:2], x_off, y_off, crop_side, model_input_size, scale, pad_x, pad_y))
            prepare_frame_ms = (t_crop_end - t_crop_start) * 1000
            profile_sum["prepare_frame_ms"] += prepare_frame_ms
            profile_sum["crop_ms"] += prepare_frame_ms
            profile_sum["resize_ms"] += (t1 - t0) * 1000
            profile_sum["norm_ms"] += (t3 - t2) * 1000
        profile_sum["blob_ms"] = 0.0
        profile_sum["pre_ms"] = sum(profile_sum[k] for k in ("resize_ms", "cvt_ms", "transpose_ms", "norm_ms", "blob_ms"))
        return batch_tensor, metas, profile_sum

    # ---- postprocess ----

    def _decode_raw_yolo_predictions(self, preds, model_input_size):
        arr = np.asarray(preds)
        if arr.size == 0:
            return np.zeros((0, 6), dtype=np.float32)
        if arr.ndim == 1:
            return arr.reshape(1, -1).astype(np.float32) if arr.shape[0] >= 6 else np.zeros((0, 6), dtype=np.float32)
        # Already-postprocessed predictions are [x1, y1, x2, y2, score, cls].
        # Raw YOLO outputs may also be shaped as (N, 4 + classes), so only the
        # exact six-column form bypasses raw decoding.
        if arr.ndim == 2 and arr.shape[1] == 6:
            return arr.astype(np.float32)
        if arr.ndim == 3:
            arr = np.squeeze(arr, axis=0) if arr.shape[0] == 1 else arr[0]
        if arr.ndim != 2:
            return np.zeros((0, 6), dtype=np.float32)
        if arr.shape[0] < arr.shape[1]:
            arr = arr.T
        if arr.shape[1] < 5:
            return np.zeros((0, 6), dtype=np.float32)

        input_h, input_w = model_input_size if isinstance(model_input_size, tuple) else (model_input_size, model_input_size)
        boxes_xywh = arr[:, :4]
        scores_all = arr[:, 4:]
        class_count = scores_all.shape[1]
        if self.pig_id >= class_count:
            return np.zeros((0, 6), dtype=np.float32)

        rows = []
        for cls_id in range(class_count):
            thr = self.conf_thr_for_target if cls_id == self.pig_id else self.conf_thr_for_others
            scores = scores_all[:, cls_id]
            keep = scores >= thr
            if not np.any(keep):
                continue
            picked_boxes = boxes_xywh[keep]
            picked_scores = scores[keep]
            cx, cy, bw, bh = picked_boxes[:, 0], picked_boxes[:, 1], picked_boxes[:, 2], picked_boxes[:, 3]
            x1 = np.clip(cx - bw / 2, 0, input_w - 1)
            y1 = np.clip(cy - bh / 2, 0, input_h - 1)
            x2 = np.clip(cx + bw / 2, 0, input_w - 1)
            y2 = np.clip(cy + bh / 2, 0, input_h - 1)
            nms_boxes = np.stack([x1, y1, np.maximum(0.0, x2 - x1), np.maximum(0.0, y2 - y1)], axis=1).astype(np.float32)
            indices = cv2.dnn.NMSBoxes(
                bboxes=nms_boxes.tolist(),
                scores=picked_scores.astype(float).tolist(),
                score_threshold=float(thr),
                nms_threshold=float(self.nms_iou_thresh),
            )
            if len(indices) == 0:
                continue
            for idx in np.asarray(indices).reshape(-1):
                rows.append([x1[idx], y1[idx], x2[idx], y2[idx], picked_scores[idx], cls_id])
        if not rows:
            return np.zeros((0, 6), dtype=np.float32)
        return np.asarray(rows, dtype=np.float32)

    def _postprocess_prediction(self, preds, meta):
        if len(meta) >= 8:
            frame_shape, x_off, y_off, crop_side, model_input_size, prep_scale, pad_x, pad_y = meta
        else:
            frame_shape, x_off, y_off, crop_side, model_input_size = meta
            prep_scale, pad_x, pad_y = None, 0, 0
        h_orig, w_orig = frame_shape
        preds = self._decode_raw_yolo_predictions(preds, model_input_size)
        input_h, input_w = model_input_size if isinstance(model_input_size, tuple) else (model_input_size, model_input_size)
        if prep_scale:
            scale_x = scale_y = 1.0 / prep_scale
        else:
            scale_x = crop_side / input_w
            scale_y = crop_side / input_h
        boxes_xyxy_cls0, scores_cls0, cls_ids_cls0 = [], [], []
        boxes_xyxy_other = []
        for det in preds:
            if len(det) < 6:
                continue
            x0, y0, x1, y1, score, cls_id = det
            cls_id = int(cls_id)
            if cls_id == self.pig_id and score < self.conf_thr_for_target:
                continue
            if score < self.conf_thr_for_others:
                continue
            ox0 = (x0 - pad_x) * scale_x + x_off
            oy0 = (y0 - pad_y) * scale_y + y_off
            ox1 = (x1 - pad_x) * scale_x + x_off
            oy1 = (y1 - pad_y) * scale_y + y_off
            box = np.clip([ox0, oy0, ox1, oy1], [0, 0, 0, 0], [w_orig - 1, h_orig - 1, w_orig - 1, h_orig - 1])
            if cls_id == self.pig_id:
                boxes_xyxy_cls0.append(box)
                scores_cls0.append(score)
                cls_ids_cls0.append(cls_id)
            else:
                boxes_xyxy_other.append(box)
        return (
            np.array(boxes_xyxy_cls0, dtype=np.float32),
            np.array(scores_cls0, dtype=np.float32),
            np.array(cls_ids_cls0, dtype=np.int32),
            generate_big_boxes_mask(np.array(boxes_xyxy_other, dtype=np.float32), (h_orig, w_orig)),
        )

    # ---- inference ----

    def run_inference(self, frame: np.ndarray, use_1280=None):
        results, _ = self.run_inference_batch([frame], use_1280=use_1280)
        return results[0]

    def reader_prepare_batch(self, frames, use_1280=None):
        _use_1280 = self.force_model_size == 1280 if self.force_model_size else (self.is_using_1280() if use_1280 is None else bool(use_1280))
        model_input_size = self._input_hw(_use_1280)
        prepared_frames = []
        metas = []
        profile_sum = {
            "prepare_frame_ms": 0.0, "crop_ms": 0.0, "resize_ms": 0.0, "cvt_ms": 0.0,
            "transpose_ms": 0.0, "norm_ms": 0.0, "blob_ms": 0.0, "pre_ms": 0.0,
        }
        input_h, input_w = model_input_size
        for frame in frames:
            t_crop_start = time.perf_counter()
            cropped, x_off, y_off, crop_side, scale, pad_x, pad_y = self._prepare_frame(frame, input_h, input_w)
            t_crop_end = time.perf_counter()
            prepared_frames.append(cropped)
            metas.append((frame.shape[:2], x_off, y_off, crop_side, model_input_size, scale, pad_x, pad_y))
            prepare_frame_ms = (t_crop_end - t_crop_start) * 1000
            profile_sum["prepare_frame_ms"] += prepare_frame_ms
            profile_sum["crop_ms"] += prepare_frame_ms
        return prepared_frames, metas, profile_sum

    def run_inference_batch_preprocessed(self, batch_tensor, metas, pre_profile_sum, use_1280=None):
        sess, input_name, output_name, input_shape, _, use_1280 = self._get_session_bundle(use_1280)
        effective_batch_size = len(metas)
        fixed_batch_size = self._fixed_batch_size(input_shape)

        if effective_batch_size == 0:
            return [], {}

        _profile_keys = ("prepare_frame_ms", "crop_ms", "pre_ms", "resize_ms", "cvt_ms", "transpose_ms", "norm_ms", "blob_ms", "onnx_ms", "det_post_ms")

        if fixed_batch_size and effective_batch_size > fixed_batch_size:
            merged_results = []
            profile_sum = {k: 0.0 for k in _profile_keys}
            profile_sum.update({"detector_name": "letterbox-batch", "batch_size": effective_batch_size, "used_1280": use_1280})
            processed = 0
            start = 0
            while start < effective_batch_size:
                end = min(start + fixed_batch_size, effective_batch_size)
                chunk_metas = metas[start:end]
                chunk_pre = {k: float(pre_profile_sum.get(k, 0.0)) * len(chunk_metas) / effective_batch_size for k in _profile_keys[:8]}
                chunk_results, chunk_profile = self.run_inference_batch_preprocessed(
                    batch_tensor[start:end], chunk_metas, chunk_pre, use_1280=use_1280,
                )
                merged_results.extend(chunk_results)
                chunk_count = len(chunk_metas)
                processed += chunk_count
                for k in _profile_keys:
                    profile_sum[k] += float(chunk_profile.get(k, 0.0)) * chunk_count
                start = end
            for k in _profile_keys:
                profile_sum[k] /= processed
            self.last_profile = profile_sum
            return merged_results, profile_sum

        if fixed_batch_size and fixed_batch_size > effective_batch_size:
            pad_count = fixed_batch_size - effective_batch_size
            pad_tensor = np.repeat(batch_tensor[-1:], pad_count, axis=0)
            batch_tensor = np.concatenate([batch_tensor, pad_tensor], axis=0)

        t_onnx_start = time.perf_counter()
        raw_preds = sess.run([output_name], {input_name: batch_tensor})[0]
        t_onnx_end = time.perf_counter()

        runtime_batch_size = batch_tensor.shape[0]
        if runtime_batch_size == 1:
            preds_list = [np.squeeze(raw_preds)]
        elif getattr(raw_preds, "ndim", 0) >= 3 and raw_preds.shape[0] == runtime_batch_size:
            preds_list = [np.squeeze(raw_preds[i]) for i in range(runtime_batch_size)]
        else:
            raise RuntimeError(f"Unsupported ONNX batch output shape: {getattr(raw_preds, 'shape', None)}")

        t_post_start = time.perf_counter()
        results = [self._postprocess_prediction(preds, meta) for preds, meta in zip(preds_list[:effective_batch_size], metas)]
        t_post_end = time.perf_counter()

        profile = {
            "detector_name": "letterbox-batch",
            "prepare_frame_ms": pre_profile_sum.get("prepare_frame_ms", pre_profile_sum.get("crop_ms", 0.0)) / effective_batch_size,
            "crop_ms": pre_profile_sum.get("crop_ms", pre_profile_sum.get("prepare_frame_ms", 0.0)) / effective_batch_size,
            "pre_ms": pre_profile_sum.get("pre_ms", 0.0) / effective_batch_size,
            "resize_ms": pre_profile_sum.get("resize_ms", 0.0) / effective_batch_size,
            "cvt_ms": pre_profile_sum.get("cvt_ms", 0.0) / effective_batch_size,
            "transpose_ms": pre_profile_sum.get("transpose_ms", 0.0) / effective_batch_size,
            "norm_ms": pre_profile_sum.get("norm_ms", 0.0) / effective_batch_size,
            "blob_ms": pre_profile_sum.get("blob_ms", 0.0) / effective_batch_size,
            "onnx_ms": (t_onnx_end - t_onnx_start) * 1000 / effective_batch_size,
            "det_post_ms": (t_post_end - t_post_start) * 1000 / effective_batch_size,
            "batch_size": effective_batch_size,
            "used_1280": use_1280,
        }
        self.last_profile = profile
        return results, profile

    def run_inference_batch_reader_prepared(self, prepared_frames, metas, reader_profile_sum, use_1280=None):
        if not prepared_frames:
            return [], {}
        _, _, _, _, model_input_size, _ = self._get_session_bundle(use_1280)
        tensors = []
        pre_profile_sum = {
            "crop_ms": float(reader_profile_sum.get("crop_ms", 0.0)),
            "resize_ms": 0.0, "cvt_ms": 0.0, "transpose_ms": 0.0,
            "norm_ms": 0.0, "blob_ms": 0.0, "pre_ms": 0.0,
        }
        for cropped in prepared_frames:
            img, profile = self._preprocess(cropped, model_input_size)
            tensors.append(img)
            for k in ("resize_ms", "cvt_ms", "transpose_ms", "norm_ms", "blob_ms", "pre_ms"):
                pre_profile_sum[k] += profile[k]
        batch_tensor = np.concatenate(tensors, axis=0)
        return self.run_inference_batch_preprocessed(batch_tensor, metas, pre_profile_sum, use_1280=use_1280)

    def run_inference_batch(self, frames, use_1280=None):
        if not frames:
            return [], {}

        sess, input_name, output_name, input_shape, _, use_1280 = self._get_session_bundle(use_1280)
        batch_size = len(frames)
        fixed_batch_size = self._fixed_batch_size(input_shape)
        _profile_keys = ("prepare_frame_ms", "crop_ms", "pre_ms", "resize_ms", "cvt_ms", "transpose_ms", "norm_ms", "blob_ms", "onnx_ms", "det_post_ms")

        if fixed_batch_size and fixed_batch_size > 1 and batch_size > fixed_batch_size:
            merged_results = []
            profile_sum = {k: 0.0 for k in _profile_keys}
            profile_sum.update({"detector_name": "letterbox-batch", "batch_size": batch_size, "used_1280": use_1280})
            processed = 0
            for i in range(0, batch_size, fixed_batch_size):
                chunk = frames[i:i + fixed_batch_size]
                chunk_results, chunk_profile = self.run_inference_batch(chunk, use_1280=use_1280)
                chunk_count = len(chunk)
                merged_results.extend(chunk_results)
                processed += chunk_count
                for k in _profile_keys:
                    profile_sum[k] += float(chunk_profile.get(k, 0.0)) * chunk_count
            for k in _profile_keys:
                profile_sum[k] /= processed
            self.last_profile = profile_sum
            return merged_results, profile_sum

        if batch_size > 1 and not self._supports_batch(input_shape):
            results = []
            profile_sum = {k: 0.0 for k in _profile_keys}
            profile_sum.update({"detector_name": "letterbox-batch-fallback", "batch_size": batch_size, "used_1280": use_1280})
            for frame in frames:
                results.append(self.run_inference(frame, use_1280=use_1280))
                for k in _profile_keys:
                    profile_sum[k] += self.last_profile.get(k, 0.0)
            for k in _profile_keys:
                profile_sum[k] /= batch_size
            self.last_profile = profile_sum
            return results, profile_sum

        batch_tensor, metas, pre_profile_sum = self.preprocess_batch(frames, use_1280=use_1280)
        return self.run_inference_batch_preprocessed(batch_tensor, metas, pre_profile_sum, use_1280=use_1280)

    @staticmethod
    def _load_classes(path: str):
        with open(path, "r", encoding="utf-8") as f:
            return [line.strip() for line in f if line.strip()]


# Backward-compatible alias for code migrated before the rename.
YoloOnnxCropDetector = YoloOnnxLetterboxDetector
