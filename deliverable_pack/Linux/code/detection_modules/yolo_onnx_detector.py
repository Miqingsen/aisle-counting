import time

import cv2
import numpy as np
import onnxruntime as ort


def generate_big_boxes_mask(boxes_xyxy_other: np.ndarray, img_size: tuple):
    big_boxes_mask = np.zeros(img_size, dtype=np.uint8)
    for box in boxes_xyxy_other:
        x1, y1, x2, y2 = map(int, box)
        big_boxes_mask[y1:y2, x1:x2] = 1
    return big_boxes_mask


class YOLOONNXDetector:
    def __init__(self, model_path_640, model_path_1280, conf_thr=0.25, providers=None, class_path=None):
        self.model_path_640 = model_path_640
        self.model_path_1280 = model_path_1280
        self.INPUT_SIZE_640 = 640
        self.INPUT_SIZE_1280 = 1280
        self.conf_thr_for_target = conf_thr
        self.conf_thr_for_others = 0.20
        self.providers = providers or ["CUDAExecutionProvider", "CPUExecutionProvider"]

        self.sess_640 = ort.InferenceSession(model_path_640, providers=self.providers)
        self.input_name_640 = self.sess_640.get_inputs()[0].name
        self.output_name_640 = self.sess_640.get_outputs()[0].name
        self.shape_640 = self.sess_640.get_inputs()[0].shape
        actual_provider_640 = self.sess_640.get_providers()[0]
        print(f"[YOLO 640] Provider: {actual_provider_640}")

        self.sess_1280 = ort.InferenceSession(model_path_1280, providers=self.providers)
        self.input_name_1280 = self.sess_1280.get_inputs()[0].name
        self.output_name_1280 = self.sess_1280.get_outputs()[0].name
        self.shape_1280 = self.sess_1280.get_inputs()[0].shape
        actual_provider_1280 = self.sess_1280.get_providers()[0]
        print(f"[YOLO 1280] Provider: {actual_provider_1280}")

        if "CPU" in actual_provider_640 or "CPU" in actual_provider_1280:
            print("Warning: YOLO is running on CPU, performance may be slow.")

        self.class_names = self.load_classes(class_path) if class_path else None
        self.pig_id = self.class_names.index("pig")
        self.state_counter_1280 = 0
        self.selected_sess = self.sess_640
        self.img_area = None
        self.last_profile: dict = {}

    def set_img_area(self, img_size: tuple):
        self.img_area = img_size[0] * img_size[1]

    def _is_over_overlap_threshold(self, tracked_list, k, overlap_ratio_threshold):
        if len(tracked_list) < 2:
            return False
        boxes = []
        for _, tlwh, _, _ in tracked_list:
            x, y, w, h = tlwh
            boxes.append([x, y, x + w, y + h])
        boxes = np.array(boxes)
        for i in range(len(boxes)):
            overlap_count = 0
            box_i = boxes[i]
            for j in range(len(boxes)):
                if i == j:
                    continue
                box_j = boxes[j]
                x1_inter = max(box_i[0], box_j[0])
                y1_inter = max(box_i[1], box_j[1])
                x2_inter = min(box_i[2], box_j[2])
                y2_inter = min(box_i[3], box_j[3])
                if x2_inter > x1_inter and y2_inter > y1_inter:
                    inter_area = (x2_inter - x1_inter) * (y2_inter - y1_inter)
                else:
                    inter_area = 0
                area_i = (box_i[2] - box_i[0]) * (box_i[3] - box_i[1])
                if area_i > 0:
                    overlap_ratio = inter_area / area_i
                    if overlap_ratio > overlap_ratio_threshold:
                        overlap_count += 1
                if overlap_count > k:
                    return True
        return False

    def estimate_crowded(self, tracked_list):
        n1, a1 = 5, 0.0025
        n2, a2 = 5, 0.15
        n3 = 6
        if self.img_area is None:
            raise ValueError("img_area is not initialized")
        n = len(tracked_list)
        if n == 0:
            return False
        total_area = sum(tlwh[2] * tlwh[3] for _, tlwh, _, _ in tracked_list)
        avg_area_ratio = (total_area / n) / self.img_area
        total_area_ratio = total_area / self.img_area
        is_crowded = (
            (n >= n1 and avg_area_ratio <= a1)
            or (n >= n2 and total_area_ratio >= a2)
            or (n >= n3)
        )
        return is_crowded or self._is_over_overlap_threshold(tracked_list, k=3, overlap_ratio_threshold=0.1)

    def update_selected_sess(self, tracked_list):
        min_1280_frames = 25
        is_crowded = self.estimate_crowded(tracked_list)
        using_1280 = self.selected_sess is self.sess_1280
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

    @staticmethod
    def letterbox(im, new_shape, color=(114, 114, 114), scaleup=True):
        if isinstance(new_shape, int):
            new_shape = (new_shape, new_shape)
        h0, w0 = im.shape[:2]
        r = min(new_shape[0] / h0, new_shape[1] / w0)
        if not scaleup:
            r = min(r, 1.0)
        new_unpad = (int(round(w0 * r)), int(round(h0 * r)))
        dw = new_shape[1] - new_unpad[0]
        dh = new_shape[0] - new_unpad[1]
        dw /= 2
        dh /= 2
        if (w0, h0) != new_unpad:
            im = cv2.resize(im, new_unpad, interpolation=cv2.INTER_LINEAR)
        top, bottom = int(round(dh - 0.1)), int(round(dh + 0.1))
        left, right = int(round(dw - 0.1)), int(round(dw + 0.1))
        im = cv2.copyMakeBorder(im, top, bottom, left, right, cv2.BORDER_CONSTANT, value=color)
        return im, r, (left, top)

    def _get_session_bundle(self, use_1280=None):
        if use_1280 is None:
            use_1280 = self.is_using_1280()
        if use_1280:
            return self.sess_1280, self.input_name_1280, self.output_name_1280, self.shape_1280, self.INPUT_SIZE_1280, True
        return self.sess_640, self.input_name_640, self.output_name_640, self.shape_640, self.INPUT_SIZE_640, False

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

    def preprocess(self, image, use_1280=None):
        _, _, _, _, input_size, _ = self._get_session_bundle(use_1280)
        t0 = time.perf_counter()
        img, ratio, pad = self.letterbox(image, input_size)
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
        return img, ratio, pad, profile

    def preprocess_no_blob(self, image, use_1280=None):
        _, _, _, _, input_size, _ = self._get_session_bundle(use_1280)
        t0 = time.perf_counter()
        img, ratio, pad = self.letterbox(image, input_size)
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
        return img, ratio, pad, profile

    def preprocess_batch(self, images, use_1280=None):
        preprocessed = []
        metas = []
        profile_sum = {
            "resize_ms": 0.0, "cvt_ms": 0.0, "transpose_ms": 0.0,
            "norm_ms": 0.0, "blob_ms": 0.0, "pre_ms": 0.0,
        }
        for image in images:
            img, ratio, pad, profile = self.preprocess_no_blob(image, use_1280=use_1280)
            preprocessed.append(img)
            metas.append((image.shape[:2], ratio, pad))
            for k in ("resize_ms", "cvt_ms", "transpose_ms", "norm_ms"):
                profile_sum[k] += profile[k]
        if not preprocessed:
            return np.empty((0, 3, 0, 0), dtype=np.float32), metas, profile_sum
        batch_tensor = np.stack(preprocessed, axis=0)
        profile_sum["blob_ms"] = 0.0
        profile_sum["pre_ms"] = sum(profile_sum[k] for k in ("resize_ms", "cvt_ms", "transpose_ms", "norm_ms", "blob_ms"))
        return batch_tensor, metas, profile_sum

    @staticmethod
    def load_classes(path):
        with open(path, "r", encoding="utf-8") as f:
            return [line.strip() for line in f if line.strip()]

    def is_using_1280(self):
        return self.selected_sess is self.sess_1280

    def _postprocess_prediction(self, preds, frame_shape, ratio, pad):
        h, w = frame_shape
        pad = np.array([pad[0], pad[1], pad[0], pad[1]])
        if preds.size == 0:
            preds = np.zeros((0, 6), dtype=np.float32)
        if preds.ndim == 1 and preds.shape[0] == 6:
            preds = preds.reshape(1, 6)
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
            box = np.array([x0, y0, x1, y1]) - pad
            box /= ratio
            box = np.clip(box, [0, 0, 0, 0], [w - 1, h - 1, w - 1, h - 1])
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
            generate_big_boxes_mask(np.array(boxes_xyxy_other, dtype=np.float32), (h, w)),
        )

    def run_inference(self, frame, use_1280=None):
        results, _ = self.run_inference_batch([frame], use_1280=use_1280)
        return results[0]

    def reader_prepare_batch(self, frames, use_1280=None):
        profile_sum = {
            "crop_ms": 0.0, "resize_ms": 0.0, "cvt_ms": 0.0,
            "transpose_ms": 0.0, "norm_ms": 0.0, "blob_ms": 0.0, "pre_ms": 0.0,
        }
        return list(frames), [frame.shape[:2] for frame in frames], profile_sum

    def run_inference_batch_preprocessed(self, batch_tensor, metas, pre_profile_sum, use_1280=None):
        sess, input_name, output_name, input_shape, _, use_1280 = self._get_session_bundle(use_1280)
        effective_batch_size = len(metas)
        fixed_batch_size = self._fixed_batch_size(input_shape)

        if effective_batch_size == 0:
            return [], {}

        _profile_keys = ("crop_ms", "pre_ms", "resize_ms", "cvt_ms", "transpose_ms", "norm_ms", "blob_ms", "onnx_ms", "det_post_ms")

        if fixed_batch_size and effective_batch_size > fixed_batch_size:
            merged_results = []
            profile_sum = {k: 0.0 for k in _profile_keys}
            profile_sum.update({"detector_name": "letterbox-batch", "batch_size": effective_batch_size, "used_1280": use_1280})
            processed = 0
            start = 0
            while start < effective_batch_size:
                end = min(start + fixed_batch_size, effective_batch_size)
                chunk_metas = metas[start:end]
                chunk_pre = {k: float(pre_profile_sum.get(k, 0.0)) * len(chunk_metas) / effective_batch_size for k in _profile_keys[:7]}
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
        results = [self._postprocess_prediction(preds, meta[0], meta[1], meta[2])
                    for preds, meta in zip(preds_list[:effective_batch_size], metas)]
        t_post_end = time.perf_counter()

        profile = {
            "detector_name": "letterbox-batch",
            "crop_ms": 0.0,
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
        return self.run_inference_batch(prepared_frames, use_1280=use_1280)

    def run_inference_batch(self, frames, use_1280=None):
        if not frames:
            return [], {}

        sess, input_name, output_name, input_shape, _, use_1280 = self._get_session_bundle(use_1280)
        batch_size = len(frames)
        fixed_batch_size = self._fixed_batch_size(input_shape)
        _profile_keys = ("crop_ms", "pre_ms", "resize_ms", "cvt_ms", "transpose_ms", "norm_ms", "blob_ms", "onnx_ms", "det_post_ms")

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
