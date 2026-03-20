import cv2
import numpy as np
import onnxruntime as ort

def generate_big_boxes_mask(boxes_xyxy_other: np.ndarray, img_size: tuple):
    """
    boxes_xyxy_other: 其他目标的框坐标 (N, 4)
    img_size: 图像尺寸 (h, w)
    生成其他目标的大框掩码
    将传入的所有检测框覆盖的范围合并为一个尺寸与img_size大小相同的np数组，
    数组中每个像素的值为0表示该像素未被任何检测框覆盖，
    为1表示该像素被至少一个检测框覆盖。
    """
    # 初始化一个全0数组，用于存储大框掩码
    big_boxes_mask = np.zeros(img_size, dtype=np.uint8)
    for box in boxes_xyxy_other:
        x1, y1, x2, y2 = map(int, box)
        # 将检测框内的像素值设为1
        big_boxes_mask[y1:y2, x1:x2] = 1
    return big_boxes_mask

class YOLOONNXDetector:
    def __init__(self, model_path_640, model_path_1280, conf_thr=0.25, providers=None, class_path=None):
        """
        初始化YOLO ONNX推理器
        :param model_path_640: 640模型文件路径
        :param model_path_1280: 1280模型文件路径
        :param input_size: 模型输入大小（int 或 (h,w)）
        :param conf_thr: 置信度阈值
        :param providers: 推理设备列表，如 ["CUDAExecutionProvider", "CPUExecutionProvider"]
        :param class_path: 类别文件路径（可选）
        """
        self.model_path_640 = model_path_640
        self.model_path_1280 = model_path_1280
        self.INPUT_SIZE_640 = 640
        self.INPUT_SIZE_1280 = 1280
        self.conf_thr_for_target = conf_thr
        self.conf_thr_for_others = 0.20
        self.providers = providers or ["CUDAExecutionProvider", "CPUExecutionProvider"]

        # 初始化 session
        self.sess_640 = ort.InferenceSession(model_path_640, providers=self.providers)
        self.input_name_640 = self.sess_640.get_inputs()[0].name
        self.output_name_640 = self.sess_640.get_outputs()[0].name
        
        # 记录实际使用的provider
        actual_provider_640 = self.sess_640.get_providers()[0]
        print(f"[YOLO 640] 使用Provider: {actual_provider_640}")

        self.sess_1280 = ort.InferenceSession(model_path_1280, providers=self.providers)
        self.input_name_1280 = self.sess_1280.get_inputs()[0].name
        self.output_name_1280 = self.sess_1280.get_outputs()[0].name
        
        # 记录实际使用的provider
        actual_provider_1280 = self.sess_1280.get_providers()[0]
        print(f"[YOLO 1280] 使用Provider: {actual_provider_1280}")
        
        # 如果使用CPU,发出警告
        if 'CPU' in actual_provider_640 or 'CPU' in actual_provider_1280:
            print("⚠️ 警告: YOLO正在使用CPU,性能会很慢!请检查GPU配置")

        # 类别名加载（可选）
        self.class_names = self.load_classes(class_path) if class_path else None
        self.pig_id = self.class_names.index('pig')
        # 记录1280模型使用的帧数 切换到此模型之后必须保持至少25帧不再切换
        self.state_counter_1280 = 0
        self.selected_sess = self.sess_640
        self.img_area = None

    def set_img_area(self, img_size: tuple):
        """
        设置图像尺寸，用于计算 crowded 指标
        :param img_size: 图像尺寸 (h, w)
        """
        self.img_area = img_size[0] * img_size[1]

    # A. 目标很多 且 平均面积很小
    # B. 目标很多 且 总覆盖率很高
    # C. 极端数量爆发
    # (
    #     (N >= N1 and avg_area_ratio <= A1) or
    #     (N >= N2 and total_area_ratio >= A2) or
    #     (N >= N3)
    # )
    # D. 存在某个检测框与>K个其它检测框有>a%的重叠面积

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
        
    def update_selected_sess(self, tracked_list):
        """
        基于多因素拥挤度判断，动态选择 YOLO session
        """

        # ========= 参数区 =========
        N1, A1 = 5, 0.0025
        N2, A2 = 5, 0.15
        N3 = 6
        MIN_1280_FRAMES = 25
        # ==========================

        N = len(tracked_list)

        # 为空直接抛出异常
        if self.img_area is None:
            raise ValueError("img_area 未初始化，请先设置图像尺寸")

        # 没有目标，直接认为不拥挤
        if N == 0:
            is_crowded = False
        else:
            img_area = self.img_area

            total_area = 0.0
            for _, tlwh, _, _ in tracked_list:
                w, h = tlwh[2], tlwh[3]
                total_area += w * h

            avg_area_ratio = (total_area / N) / img_area
            total_area_ratio = total_area / img_area

            is_crowded = (
                (N >= N1 and avg_area_ratio <= A1) or
                (N >= N2 and total_area_ratio >= A2) or
                (N >= N3)
            )

        # 检查是否存在某个检测框与>K个其它检测框有>a%的重叠面积
        is_crowded = is_crowded or self._is_over_overlap_threshold(tracked_list, K=3, a=0.1)

        using_1280 = (self.selected_sess is self.sess_1280)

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


    # ========== 工具函数 ==========
    @staticmethod
    def letterbox(im, new_shape, color=(114, 114, 114), scaleup=True):
        """调整图像尺寸并加灰边到指定形状"""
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

    def preprocess(self, image):
        """图像预处理"""
        input_size = self.INPUT_SIZE_1280 if self.is_using_1280() else self.INPUT_SIZE_640
        img, ratio, pad = self.letterbox(image, input_size)
        img = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
        img = img.transpose(2, 0, 1)  # HWC -> CHW
        img = np.expand_dims(img, axis=0).astype(np.float32) / 255.0
        return img, ratio, pad

    @staticmethod
    def load_classes(path):
        """加载类别文件"""
        with open(path, "r", encoding="utf-8") as f:
            return [line.strip() for line in f if line.strip()]

    def is_using_1280(self):
        """判断当前是否使用1280模型"""
        return self.selected_sess is self.sess_1280

    # ========== 主推理接口 ==========
    def run_inference(self, frame):
        """
        对单帧执行推理并返回结果
        返回: (boxes_xyxy, scores, cls_ids)
        仅返回 cls_id == 0 的检测项
        """
        H, W = frame.shape[:2]
        img, ratio, pad = self.preprocess(frame)
        pad = np.array([pad[0], pad[1], pad[0], pad[1]])
        
        output_name = self.output_name_1280 if self.is_using_1280() else self.output_name_640
        input_name = self.input_name_1280 if self.is_using_1280() else self.input_name_640
        preds = self.selected_sess.run([output_name], {input_name: img})[0]
        preds = np.squeeze(preds)

        # 保证输出形状为 (N,6)
        if preds.size == 0:
            preds = np.zeros((0, 6), dtype=np.float32)
        if preds.ndim == 1 and preds.shape[0] == 6:
            preds = preds.reshape(1, 6)

        # 收集 cls_id == 0 的检测框
        boxes_xyxy_cls0, scores_cls0, cls_ids_cls0 = [], [], []
        # 收集 cls_id != 0 的检测框
        boxes_xyxy_other, scores_other, cls_ids_other = [], [], []
        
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
            box = np.clip(box, [0, 0, 0, 0], [W-1, H-1, W-1, H-1]) 
            
            if cls_id == self.pig_id:
                boxes_xyxy_cls0.append(box)
                scores_cls0.append(score)
                cls_ids_cls0.append(cls_id)
            else:
                boxes_xyxy_other.append(box)
                scores_other.append(score)
                cls_ids_other.append(cls_id)

        # 返回 所有 的检测结果
        return ( 
            np.array(boxes_xyxy_cls0, dtype=np.float32), 
            np.array(scores_cls0, dtype=np.float32), 
            np.array(cls_ids_cls0, dtype=np.int32),

            generate_big_boxes_mask(np.array(boxes_xyxy_other, dtype=np.float32), (H, W))
        )
