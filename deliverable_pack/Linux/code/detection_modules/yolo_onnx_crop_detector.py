import cv2
import numpy as np
import onnxruntime as ort

from yolo_onnx_detector import generate_big_boxes_mask


class YoloOnnxCropDetector:
    """
    中心裁剪适配检测器 — 保持 run_inference() 返回结构与 YOLOONNXDetector 完全一致。

    流程:
      1. 原始图 center-crop 为正方形 (L_crop = min(W, H))
      2. resize 到模型输入尺寸 (model_input_size)
      3. ONNX 推理 + NMS
      4. 输出框逆映射回原始图坐标
    """

    def __init__(
        self,
        model_path_640: str,
        model_path_1280: str,
        conf_thr: float = 0.25,
        providers=None,
        class_path: str = None,
    ):
        self.model_path_640 = model_path_640
        self.model_path_1280 = model_path_1280
        self.conf_thr_for_target = conf_thr
        self.conf_thr_for_others = 0.20
        self.providers = providers or ["CUDAExecutionProvider", "CPUExecutionProvider"]

        self.sess_640 = ort.InferenceSession(model_path_640, providers=self.providers)
        self.input_name_640 = self.sess_640.get_inputs()[0].name
        self.output_name_640 = self.sess_640.get_outputs()[0].name
        input_shape_640 = self.sess_640.get_inputs()[0].shape
        self.INPUT_SIZE_640 = input_shape_640[2] if isinstance(input_shape_640[2], int) else 640

        self.sess_1280 = ort.InferenceSession(model_path_1280, providers=self.providers)
        self.input_name_1280 = self.sess_1280.get_inputs()[0].name
        self.output_name_1280 = self.sess_1280.get_outputs()[0].name
        input_shape_1280 = self.sess_1280.get_inputs()[0].shape
        self.INPUT_SIZE_1280 = input_shape_1280[2] if isinstance(input_shape_1280[2], int) else 1280

        for tag, sess in [("640", self.sess_640), ("1280", self.sess_1280)]:
            prov = sess.get_providers()[0]
            print(f"[CropDetector {tag}] Provider: {prov}")
            if "CPU" in prov:
                print(f"  WARNING: {tag} model running on CPU — expect slow performance")

        self.class_names = self._load_classes(class_path) if class_path else None
        self.pig_id = self.class_names.index("pig")

        self.state_counter_1280 = 0
        self.selected_sess = self.sess_640
        self.img_area = None

    def set_img_area(self, img_size: tuple):
        self.img_area = img_size[0] * img_size[1]

    def is_using_1280(self) -> bool:
        return self.selected_sess is self.sess_1280

    def update_selected_sess(self, tracked_list):
        N1, A1 = 5, 0.0025
        N2, A2 = 5, 0.15
        N3 = 6
        MIN_1280_FRAMES = 25

        N = len(tracked_list)
        if self.img_area is None:
            raise ValueError("img_area not initialized")

        if N == 0:
            is_crowded = False
        else:
            total_area = sum(tlwh[2] * tlwh[3] for _, tlwh, _, _ in tracked_list)
            avg_area_ratio = (total_area / N) / self.img_area
            total_area_ratio = total_area / self.img_area
            is_crowded = (
                (N >= N1 and avg_area_ratio <= A1)
                or (N >= N2 and total_area_ratio >= A2)
                or (N >= N3)
            )

        using_1280 = self.is_using_1280()
        if using_1280:
            self.state_counter_1280 += 1
            if self.state_counter_1280 < MIN_1280_FRAMES:
                return
            if not is_crowded:
                self.selected_sess = self.sess_640
                self.state_counter_1280 = 0
        else:
            if is_crowded:
                self.selected_sess = self.sess_1280
                self.state_counter_1280 = 1

    # ---- preprocessing ----

    def _center_crop(self, frame: np.ndarray):
        """中心裁剪为正方形, 返回 (cropped, x_offset, y_offset, L_crop)"""
        H, W = frame.shape[:2]
        L = min(W, H)
        x_off = (W - L) // 2
        y_off = (H - L) // 2
        cropped = frame[y_off : y_off + L, x_off : x_off + L]
        return cropped, x_off, y_off, L

    def _preprocess(self, cropped: np.ndarray, model_input_size: int):
        """resize + normalize → NCHW float32"""
        img = cv2.resize(cropped, (model_input_size, model_input_size), interpolation=cv2.INTER_LINEAR)
        img = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
        img = img.transpose(2, 0, 1)
        img = np.expand_dims(img, axis=0).astype(np.float32) / 255.0
        return img

    # ---- inference ----

    def run_inference(self, frame: np.ndarray):
        """
        与 YOLOONNXDetector.run_inference 兼容:
        返回 (boxes_xyxy_cls0, scores_cls0, cls_ids_cls0, other_boxes_mask)
        所有坐标为原始图坐标系。
        """
        H_orig, W_orig = frame.shape[:2]

        cropped, x_off, y_off, L_crop = self._center_crop(frame)

        model_input_size = self.INPUT_SIZE_1280 if self.is_using_1280() else self.INPUT_SIZE_640
        img = self._preprocess(cropped, model_input_size)

        if self.is_using_1280():
            output_name, input_name = self.output_name_1280, self.input_name_1280
        else:
            output_name, input_name = self.output_name_640, self.input_name_640

        preds = self.selected_sess.run([output_name], {input_name: img})[0]
        preds = np.squeeze(preds)

        if preds.size == 0:
            preds = np.zeros((0, 6), dtype=np.float32)
        if preds.ndim == 1 and preds.shape[0] == 6:
            preds = preds.reshape(1, 6)

        scale = L_crop / model_input_size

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

            ox0 = x0 * scale + x_off
            oy0 = y0 * scale + y_off
            ox1 = x1 * scale + x_off
            oy1 = y1 * scale + y_off

            box = np.clip(
                [ox0, oy0, ox1, oy1],
                [0, 0, 0, 0],
                [W_orig - 1, H_orig - 1, W_orig - 1, H_orig - 1],
            )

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
            generate_big_boxes_mask(
                np.array(boxes_xyxy_other, dtype=np.float32), (H_orig, W_orig)
            ),
        )

    # ---- utils ----

    @staticmethod
    def _load_classes(path: str):
        with open(path, "r", encoding="utf-8") as f:
            return [line.strip() for line in f if line.strip()]
