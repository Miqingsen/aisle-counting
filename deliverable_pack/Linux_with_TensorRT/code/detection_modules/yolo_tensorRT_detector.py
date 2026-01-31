import cv2
import numpy as np
import tensorrt as trt
import pycuda.driver as cuda

def generate_big_boxes_mask(boxes_xyxy_other: np.ndarray, img_size: tuple):
    big_boxes_mask = np.zeros(img_size, dtype=np.uint8)
    for box in boxes_xyxy_other:
        x1, y1, x2, y2 = map(int, box)
        big_boxes_mask[y1:y2, x1:x2] = 1
    return big_boxes_mask

class YOLOTensorRTDetector:
    def __init__(self, engine_path_640, engine_path_1280, conf_thr=0.25, class_path=None):
        self.INPUT_SIZE_640 = 640
        self.INPUT_SIZE_1280 = 1280

        self.conf_thr_for_target = conf_thr
        self.conf_thr_for_others = 0.20

        self.logger = trt.Logger(trt.Logger.WARNING)
        self.runtime = trt.Runtime(self.logger)

        # ========== Load engines ==========
        self.engine_640, self.context_640 = self._load_engine(engine_path_640)
        self.engine_1280, self.context_1280 = self._load_engine(engine_path_1280)

        # ========== Bindings ==========
        self.bindings_640 = self._alloc_buffers(
            self.engine_640, self.context_640, self.INPUT_SIZE_640
        )
        self.bindings_1280 = self._alloc_buffers(
            self.engine_1280, self.context_1280, self.INPUT_SIZE_1280
        )


        self.selected_engine = self.engine_640
        self.selected_context = self.context_640
        self.selected_bindings = self.bindings_640

        # ========== Class info ==========
        self.class_names = self.load_classes(class_path) if class_path else None
        self.pig_id = self.class_names.index("pig")

        self.state_counter_1280 = 0
        self.img_area = None

    # =====================================================
    # TensorRT 初始化帮助函数
    # =====================================================
    def _load_engine(self, path):
        with open(path, "rb") as f:
            engine = self.runtime.deserialize_cuda_engine(f.read())
        context = engine.create_execution_context()
        return engine, context

    def _alloc_buffers(self, engine, context, input_size):
        stream = cuda.Stream()

        input_name = None
        output_name = None

        for i in range(engine.num_io_tensors):
            name = engine.get_tensor_name(i)
            if engine.get_tensor_mode(name) == trt.TensorIOMode.INPUT:
                input_name = name
            else:
                output_name = name

        # ============================
        # 1. 显式激活 profile
        # ============================
        if engine.num_optimization_profiles > 0:
            context.set_optimization_profile_async(0, stream.handle)

        # ============================
        # 2. 再设置 input shape
        # ============================
        context.set_input_shape(input_name, (1, 3, input_size, input_size))

        # 3. 强制断言
        assert context.all_binding_shapes_specified, "TensorRT binding shapes NOT specified"

        # ===== Host buffers =====
        in_dtype = trt.nptype(engine.get_tensor_dtype(input_name))
        out_dtype = trt.nptype(engine.get_tensor_dtype(output_name))

        h_input = np.empty((1, 3, input_size, input_size), dtype=in_dtype)
        out_shape = context.get_tensor_shape(output_name)
        h_output = np.empty(out_shape, dtype=out_dtype)

        # ===== Device buffers =====
        d_input = cuda.mem_alloc(h_input.nbytes)
        d_output = cuda.mem_alloc(h_output.nbytes)
        print("profiles:", engine.num_optimization_profiles)
        print("all specified:", context.all_binding_shapes_specified)   

        assert h_output.dtype == trt.nptype(engine.get_tensor_dtype(output_name))
        print(
            "INPUT dtype:",
            engine.get_tensor_dtype(input_name),
            "OUTPUT dtype:",
            engine.get_tensor_dtype(output_name),
        )

        return {
            "stream": stream,
            "input_name": input_name,
            "output_name": output_name,
            "h_input": h_input,
            "h_output": h_output,
            "d_input": d_input,
            "d_output": d_output,
        }

    # =====================================================
    # 设置图像面积（用于 crowded 判断）
    # =====================================================
    def set_img_area(self, img_size):
        self.img_area = img_size[0] * img_size[1]

    def is_using_1280(self):
        return self.selected_engine is self.engine_1280

    @staticmethod
    def load_classes(path):
        """加载类别文件"""
        with open(path, "r", encoding="utf-8") as f:
            return [line.strip() for line in f if line.strip()]
    
    def _is_over_overlap_threshold(self, tracked_list, K, a):
        """
        判断是否存在某个检测框与>K个其它检测框有>a%的重叠面积
        :param tracked_list: 检测结果列表，每个元素为 (_, tlwh, _, _) 形式
        :param K: 重叠阈值数量
        :param a: 重叠面积百分比阈值 (0.0-1.0)
        :return: True/False
        """
        if len(tracked_list) < 2:
            return False

        # 提取所有边界框
        boxes = []
        for _, tlwh, _, _ in tracked_list:
            x, y, w, h = tlwh
            # 将tlwh格式转换为xyxy格式（top-left, bottom-right）
            x1, y1 = x, y
            x2, y2 = x + w, y + h
            boxes.append([x1, y1, x2, y2])

        boxes = np.array(boxes)

        # 计算所有框之间的IoU
        for i in range(len(boxes)):
            overlap_count = 0
            box_i = boxes[i]

            for j in range(len(boxes)):
                if i != j:
                    box_j = boxes[j]

                    # 计算交集面积
                    x1_inter = max(box_i[0], box_j[0])
                    y1_inter = max(box_i[1], box_j[1])
                    x2_inter = min(box_i[2], box_j[2])
                    y2_inter = min(box_i[3], box_j[3])

                    if x2_inter > x1_inter and y2_inter > y1_inter:
                        inter_area = (x2_inter - x1_inter) * (y2_inter - y1_inter)
                    else:
                        inter_area = 0

                    # 计算并集面积
                    area_i = (box_i[2] - box_i[0]) * (box_i[3] - box_i[1])
                    area_j = (box_j[2] - box_j[0]) * (box_j[3] - box_j[1])
                    union_area = area_i + area_j - inter_area

                    # 计算IoU
                    if union_area > 0:
                        iou = inter_area / union_area
                        # 检查重叠面积是否超过阈值（相对于框i的面积）
                        overlap_ratio = inter_area / area_i
                        if overlap_ratio > a:
                            overlap_count += 1

                    # 如果当前框已经与超过K个其他框重叠，可以提前返回
                    if overlap_count > K:
                        return True

        return False

    # 根据跟踪列表进行简单的拥挤判断并进一步选择模型
    def update_selected_engine(self, tracked_list):
        N1, A1 = 5, 0.0025
        N2, A2 = 6, 0.15
        N3 = 7
        MIN_1280_FRAMES = 25

        N = len(tracked_list)
        if self.img_area is None:
            raise ValueError("img_area 未初始化")

        if N == 0:
            is_crowded = False
        else:
            total_area = sum(tlwh[2] * tlwh[3] for _, tlwh, _, _ in tracked_list)
            avg_area_ratio = (total_area / N) / self.img_area
            total_area_ratio = total_area / self.img_area

            is_crowded = (
                (N >= N1 and avg_area_ratio <= A1) or
                (N >= N2 and total_area_ratio >= A2) or
                (N >= N3)
            )

        is_crowded = is_crowded or self._is_over_overlap_threshold(tracked_list, K=3, a=0.1)
        using_1280 = self.is_using_1280()

        if using_1280:
            self.state_counter_1280 += 1
            if self.state_counter_1280 < MIN_1280_FRAMES:
                return
            if not is_crowded:
                self._switch_to_640()
        else:
            if is_crowded:
                self._switch_to_1280()

    # =====================================================
    # 两个切换函数
    # =====================================================
    def _switch_to_640(self):
        self.selected_engine = self.engine_640
        self.selected_context = self.context_640
        self.selected_bindings = self.bindings_640
        self.state_counter_1280 = 0

    def _switch_to_1280(self):
        self.selected_engine = self.engine_1280
        self.selected_context = self.context_1280
        self.selected_bindings = self.bindings_1280
        self.state_counter_1280 = 1

    # =====================================================
    # 预处理流程
    # =====================================================
    @staticmethod
    def letterbox(im, new_shape, color=(114, 114, 114)):
        if isinstance(new_shape, int):
            new_shape = (new_shape, new_shape)
        h0, w0 = im.shape[:2]
        r = min(new_shape[0] / h0, new_shape[1] / w0)
        new_unpad = (int(w0 * r), int(h0 * r))
        dw, dh = new_shape[1] - new_unpad[0], new_shape[0] - new_unpad[1]
        dw, dh = dw // 2, dh // 2

        im = cv2.resize(im, new_unpad)
        im = cv2.copyMakeBorder(im, dh, dh, dw, dw, cv2.BORDER_CONSTANT, value=color)
        return im, r, (dw, dh)

    def preprocess(self, image):
        size = self.INPUT_SIZE_1280 if self.is_using_1280() else self.INPUT_SIZE_640
        img, ratio, pad = self.letterbox(image, size)
        img = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
        img = img.transpose(2, 0, 1)
        img = np.expand_dims(img, axis=0)

        # 关键：用 engine 的 input dtype
        input_dtype = trt.nptype(
            self.selected_engine.get_tensor_dtype(
                self.selected_bindings["input_name"]
            )
        )
        img = img.astype(input_dtype) / 255.0
        return img, ratio, pad


    # =====================================================
    # TensorRT 推理流程
    # =====================================================
    def _infer(self, img):
        ctx = self.selected_context
        b = self.selected_bindings
        stream = b["stream"]

        # 拷贝到 host buffer
        np.copyto(b["h_input"], img)

        # H2D
        cuda.memcpy_htod_async(b["d_input"], b["h_input"], stream)

        # 绑定地址
        ctx.set_tensor_address(b["input_name"], int(b["d_input"]))
        ctx.set_tensor_address(b["output_name"], int(b["d_output"]))

        # 执行
        ctx.execute_async_v3(stream.handle)

        # D2H
        cuda.memcpy_dtoh_async(b["h_output"], b["d_output"], stream)
        stream.synchronize()
        return np.squeeze(b["h_output"])

    # =====================================================
    # 外部调用此函数进行推理
    # =====================================================
    def run_inference(self, frame):
        H, W = frame.shape[:2]
        img, ratio, pad = self.preprocess(frame)
        pad = np.array([pad[0], pad[1], pad[0], pad[1]])
        preds = self._infer(img)

        if preds.size == 0:
            preds = np.zeros((0, 6), dtype=np.float32)
        if preds.ndim == 1:
            preds = preds.reshape(1, 6)

        boxes_cls0, scores_cls0, cls_ids_cls0 = [], [], []
        boxes_other = []

        for det in preds:
            x0, y0, x1, y1, score, cls_id = det
            cls_id = int(cls_id)
            if score <= 0:
                continue
            if cls_id == self.pig_id and score < self.conf_thr_for_target:
                continue
            if score < self.conf_thr_for_others:
                continue

            box = (np.array([x0, y0, x1, y1]) - pad) / ratio
            box = np.clip(box, [0, 0, 0, 0], [W-1, H-1, W-1, H-1])

            if cls_id == self.pig_id:
                boxes_cls0.append(box)
                scores_cls0.append(score)
                cls_ids_cls0.append(cls_id)
            else:
                boxes_other.append(box)

        return (
            np.array(boxes_cls0, np.float32),
            np.array(scores_cls0, np.float32),
            np.array(cls_ids_cls0, np.int32),
            generate_big_boxes_mask(np.array(boxes_other, np.float32), (H, W))
        )
