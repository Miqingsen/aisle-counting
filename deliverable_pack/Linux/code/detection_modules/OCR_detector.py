import cv2
import numpy as np
from paddleocr import PaddleOCR

def standardize_time_format(text):
    """
    标准化时间字符串格式：
    - 提取所有数字
    - 若恰好 6 个数字：按 hh:mm:ss 返回
    - 若多于 6 个数字：取前 6 个并按 hh:mm:ss 返回
    - 若少于 6 个数字：去除原文本中的所有空白后返回原文本（不强行补零）
    """
    if not text:
        return ""

    # 提取所有数字
    digits = ''.join(filter(str.isdigit, text.strip()))

    if len(digits) >= 6:
        d = digits[:6]
        hour = d[:2]
        minute = d[2:4]
        second = d[4:6]
        return f"{hour}:{minute}:{second}"

    # 少于6个数字：去除原文本中的所有空白后返回
    return ''.join(text.split())

class OCRTextRecognizer:
    """
    OCR文本识别器类
    负责加载OCR模型并识别图像中特定区域的文本内容
    """
    
    def __init__(self, 
                 text_detection_model_dir="../paddle_digits_recognition_models/PP-OCRv5_server_det",
                 text_recognition_model_dir="../paddle_digits_recognition_models/en_PP-OCRv5_mobile_rec"):
        """
        初始化OCR识别器
        
        :param text_detection_model_dir: 文本检测模型目录路径
        :param text_recognition_model_dir: 文本识别模型目录路径
        """
        print("[INFO] 正在初始化OCR模型...")
        
        # 初始化OCR模型
        self.ocr = PaddleOCR(
            use_doc_orientation_classify=False,
            use_doc_unwarping=False,
            use_textline_orientation=False,
            text_detection_model_dir=text_detection_model_dir,
            text_recognition_model_dir=text_recognition_model_dir,
        )
        
        print("[INFO] OCR模型初始化完成")
    
    # 图像增强函数
    def img_enhance(self, img):
        """
        对输入图像进行极端二值化增强处理，包括去噪和最大化对比度
        
        :param img: 输入图像 (numpy array)
        :return: 增强后的图像 (numpy array)
        """
        # 去噪
        img = cv2.fastNlMeansDenoisingColored(img, None, 10, 10, 7, 21)
        
        # 转换为灰度图进行二值化处理
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        
        # 设置阈值 - 将非常接近纯白(>230)和纯黑(<10)的像素设为纯黑
        # 其他所有像素设为纯白，实现最大化对比度
        black_threshold_low = 10   # 纯黑阈值下限
        black_threshold_high = 230 # 纯白阈值上限
        
        # 创建二值化图像
        binary = np.where((gray < black_threshold_low) | (gray > black_threshold_high), 0, 255)
        
        # 确保数据类型正确
        binary = binary.astype(np.uint8)
        
        # 对黑色部分进行形态学膨胀操作，连接原本分离的连通部分
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
        binary = cv2.morphologyEx(binary, cv2.MORPH_DILATE, kernel, iterations=1)
        
        # 去除小连通组件（噪点）
        # 统计连通组件
        num_labels, labels, stats, centroids = cv2.connectedComponentsWithStats(binary, connectivity=8)
        
        # 设置最小连通区域大小阈值（像素数）
        min_component_size = 50
        
        # 创建过滤后的图像
        filtered_binary = np.zeros_like(binary)
        
        # 保留大于最小阈值的连通组件（跳过背景，标签从1开始）
        for i in range(1, num_labels):
            if stats[i, cv2.CC_STAT_AREA] >= min_component_size:
                filtered_binary[labels == i] = 255
        
        # 转换回BGR格式
        img = cv2.cvtColor(filtered_binary.astype(np.uint8), cv2.COLOR_GRAY2BGR)
        return img

    def extract_text_from_region(self, frame, region):
        """
        从图像帧中指定区域提取文本（内存方式，不写磁盘）
        
        :param frame: 输入图像帧 (numpy array)
        :param region: 文本区域坐标 (x, y, w, h)
        :return: 提取的文本字符串，识别失败返回空字符串
        """
        x, y, w, h = region
        crop = frame[y:y+h, x:x+w]
        
        # 检查裁剪区域是否有效
        if crop is None or crop.size == 0:
            return ""
        
        # 保证格式为 HWC uint8，3通道
        if crop.dtype != np.uint8:
            crop = crop.astype('uint8')
        if crop.ndim == 2:
            crop = cv2.cvtColor(crop, cv2.COLOR_GRAY2BGR)
        
        # 转换为RGB格式，PaddleOCR通常接受RGB输入
        try:
            crop_rgb = cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)
        except Exception:
            crop_rgb = crop
        
        crop_enhanced = self.img_enhance(crop_rgb)
        # 执行OCR识别
        try:
            result = self.ocr.predict(crop_enhanced)
            
            if len(result) > 0:
                texts = result[0]['rec_texts']
                text = " ".join(texts)
                # 应用时间格式标准化
                # print(f"[DEBUG] 原始识别文本: {text.strip()}")
                return standardize_time_format(text.strip())
            
        except Exception as e:
            print(f"[WARNING] OCR识别失败: {e}")
            
        return ""
    
    def extract_text_from_file(self, image_path, region):
        """
        从图像文件指定区域提取文本
        
        :param image_path: 图像文件路径
        :param region: 文本区域坐标 (x, y, w, h)
        :return: 提取的文本字符串，识别失败返回空字符串
        """
        # 读取图像
        frame = cv2.imread(image_path)
        if frame is None:
            print(f"[ERROR] 无法读取图像: {image_path}")
            return ""
        
        return self.extract_text_from_region(frame, region)
    
    def extract_multiple_regions(self, frame, regions):
        """
        从图像帧的多个指定区域提取文本
        
        :param frame: 输入图像帧 (numpy array)
        :param regions: 文本区域列表 [(x, y, w, h), ...]
        :return: 文本列表 [text1, text2, ...]
        """
        results = []
        for region in regions:
            text = self.extract_text_from_region(frame, region)
            results.append(text)
        return results
    
    def extract_text_with_confidence(self, frame, region):
        """
        从图像帧中指定区域提取文本，包含置信度信息
        
        :param frame: 输入图像帧 (numpy array)
        :param region: 文本区域坐标 (x, y, w, h)
        :return: tuple (text, confidence) 或 (text, None) 如果无法获取置信度
        """
        x, y, w, h = region
        crop = frame[y:y+h, x:x+w]
        
        if crop is None or crop.size == 0:
            return "", None
        
        # 保证格式为 HWC uint8，3通道
        if crop.dtype != np.uint8:
            crop = crop.astype('uint8')
        if crop.ndim == 2:
            crop = cv2.cvtColor(crop, cv2.COLOR_GRAY2BGR)
        
        try:
            crop_rgb = cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)
        except Exception:
            crop_rgb = crop
        
        try:
            result = self.ocr.predict(crop_rgb)
            
            if len(result) > 0:
                texts = result[0]['rec_texts']
                # 尝试获取置信度信息（如果可用）
                confidences = result[0].get('rec_text_scores', [])
                avg_confidence = np.mean(confidences) if confidences else None
                
                text = " ".join(texts)
                # 应用时间格式标准化
                return standardize_time_format(text.strip()), avg_confidence
            
        except Exception as e:
            print(f"[WARNING] OCR识别失败: {e}")
            
        return "", None
