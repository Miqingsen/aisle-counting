# -*- coding: utf-8 -*-
"""
检测引擎
封装deliverable_pack中的检测算法
"""

import sys
from pathlib import Path

# 添加项目根目录到Python路径
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

import os
import cv2
import yaml
import asyncio
import numpy as np
from typing import Optional, Tuple, Dict, Any
from concurrent.futures import ThreadPoolExecutor

from service.core.logger import get_logger
from service.core.config import settings
from service.core.exceptions import DetectionException
from service.schemas.video import CountingStats

logger = get_logger("detection_engine")

# 创建专用的YOLO推理线程池,避免阻塞默认线程池
_yolo_executor = ThreadPoolExecutor(
    max_workers=4,  # 最多4个并发推理
    thread_name_prefix="YOLO-Worker"
)


class DetectionEngine:
    """检测引擎类"""
    
    def __init__(self, config: Optional[Dict[str, Any]] = None, task_id: str = ""):
        """
        初始化检测引擎
        
        Args:
            config: 自定义配置（可选）
            task_id: 任务ID
        """
        self.config = config or {}
        self.task_id = task_id
        self.initialized = False
        
        # 检测相关组件（后续初始化）
        self.yolo_detector = None
        self.tracker = None
        self.detection_filter = None
        self.ocr_recognizer = None
        
        # 统计数据
        self.pos_count = 0
        self.back_count = 0
        self.frame_count = 0
        self.pig_cross_state = {}
        self.positive_direction = 0
        
        # 跟踪对象清理配置
        self.max_tracked_objects = 500  # 最大跟踪对象数
        self.track_state_cleanup_interval = 100  # 每N帧清理一次过期跟踪状态
        
        # 遮挡检测相关
        self.occlusion_detected = False  # 当前帧是否检测到遮挡
        self.ocr_crop_region = None  # OCR裁剪区域
        
        # 配置参数（从yaml加载）
        self.cfg = None
        self.ref_line_points = None
        self.display_config = None
    
    async def initialize(self):
        """初始化检测引擎"""
        try:
            logger.info("初始化检测引擎...")
            
            # 加载配置文件
            self._load_config()
            
            # 添加代码路径到sys.path
            code_dir = str(settings.CODE_DIR)
            if code_dir not in sys.path:
                sys.path.insert(0, code_dir)
                logger.info(f"添加代码路径到sys.path: {code_dir}")
            
            # 添加detection_modules路径
            detection_modules_dir = str(settings.CODE_DIR / "detection_modules")
            if detection_modules_dir not in sys.path:
                sys.path.insert(0, detection_modules_dir)
                logger.info(f"添加detection_modules路径到sys.path: {detection_modules_dir}")
            
            # 导入检测模块
            try:
                from yolo_onnx_detector import YOLOONNXDetector
                from bytetrack_advanced import ByteTrackAdvanced
                from detection_filter import DetectionFilter
                from OCR_detector import OCRTextRecognizer
                logger.info("检测模块导入成功")
            except ImportError as e:
                logger.error(f"导入检测模块失败: {e}")
                # 尝试从detection_modules导入
                try:
                    from detection_modules.yolo_onnx_detector import YOLOONNXDetector
                    from detection_modules.bytetrack_advanced import ByteTrackAdvanced
                    from detection_modules.detection_filter import DetectionFilter
                    from detection_modules.OCR_detector import OCRTextRecognizer
                    logger.info("从detection_modules导入模块成功")
                except ImportError as e2:
                    logger.error(f"从detection_modules导入也失败: {e2}")
                    raise DetectionException(f"无法导入检测模块: {str(e2)}")
            
            # 初始化检测器
            detector_cfg = self.cfg.get("detector", {})
            
            # 处理模型路径 - 相对于CODE_DIR
            model_path_640_rel = detector_cfg["model_path_640"]
            model_path_1280_rel = detector_cfg["model_path_1280"]
            
            # 如果是相对路径，从CODE_DIR解析
            if not Path(model_path_640_rel).is_absolute():
                model_path_640 = str((settings.CODE_DIR / model_path_640_rel).resolve())
            else:
                model_path_640 = model_path_640_rel
            
            if not Path(model_path_1280_rel).is_absolute():
                model_path_1280 = str((settings.CODE_DIR / model_path_1280_rel).resolve())
            else:
                model_path_1280 = model_path_1280_rel
            
            classes_path = str(settings.CODE_DIR / "classes.txt")
            conf_thr = detector_cfg.get("conf_thr", 0.6)
            
            logger.info(f"模型路径640: {model_path_640}")
            logger.info(f"模型路径1280: {model_path_1280}")
            logger.info(f"类别文件: {classes_path}")
            
            if settings.USE_CROP_ONNX_DETECTOR:
                try:
                    from yolo_onnx_crop_detector import YoloOnnxCropDetector
                except ImportError:
                    from detection_modules.yolo_onnx_crop_detector import YoloOnnxCropDetector
                
                crop_640 = settings.CROP_MODEL_PATH_640
                crop_1280 = settings.CROP_MODEL_PATH_1280
                logger.info(f"使用中心裁剪检测器: 640={crop_640}, 1280={crop_1280}")
                
                self.yolo_detector = YoloOnnxCropDetector(
                    model_path_640=crop_640,
                    model_path_1280=crop_1280,
                    conf_thr=conf_thr,
                    class_path=classes_path,
                )
                logger.info("CropDetector初始化成功")
            else:
                self.yolo_detector = YOLOONNXDetector(
                    model_path_640=model_path_640,
                    model_path_1280=model_path_1280,
                    conf_thr=conf_thr,
                    class_path=classes_path
                )
                logger.info("YOLO检测器初始化成功")
            
            if settings.WARMUP_ENABLED:
                logger.info("执行检测器warmup...")
                import numpy as np
                dummy = np.zeros((1080, 1920, 3), dtype=np.uint8)
                self.yolo_detector.set_img_area((1080, 1920))
                _ = self.yolo_detector.run_inference(dummy)
                logger.info("检测器warmup完成")
            
            # 初始化跟踪器
            tracker_cfg = self.cfg.get("tracker", {})
            self.tracker = ByteTrackAdvanced(
                tracker_cfg.get("iou_weight", 0.8),
                tracker_cfg.get("dist_weight", 0.2),
                tracker_cfg.get("iou_assign_thresh", 0.5),
                tracker_cfg.get("max_missing_frames", 25),
                tracker_cfg.get("smooth_alpha", 0.8),
                tracker_cfg.get("min_new_track_score", 0.6),
                tracker_cfg.get("overlap_objects_update_threshold", 50)
            )
            logger.info("ByteTrack跟踪器初始化成功")
            
            # 初始化过滤器
            filter_cfg = self.cfg.get("filter", {})
            self.detection_filter = DetectionFilter(
                filter_cfg.get("min_center_dist", 15),
                filter_cfg.get("max_area_factor", 10.0),
                filter_cfg.get("max_allowed_area_overlap_center_factor", 0.90),
                filter_cfg.get("nms_iou_thresh", 0.5),
                filter_cfg.get("overlap_objects_filter_threshold", 25)
            )
            logger.info("检测过滤器初始化成功")
            
            # 初始化OCR识别器（可选）
            try:
                ocr_cfg = self.cfg.get("OCR_detector", {})
                self.ocr_recognizer = OCRTextRecognizer(
                    text_detection_model_dir=str(settings.get_absolute_path(
                        ocr_cfg.get("text_detection_model_dir", "")
                    )),
                    text_recognition_model_dir=str(settings.get_absolute_path(
                        ocr_cfg.get("text_recognition_model_dir", "")
                    ))
                )
                logger.info("OCR识别器初始化成功")
            except Exception as e:
                logger.warning(f"OCR识别器初始化失败（可选功能）: {e}")
                self.ocr_recognizer = None
            
            self.initialized = True
            logger.info("检测引擎初始化完成")
        
        except Exception as e:
            logger.error(f"初始化检测引擎失败: {e}", exc_info=True)
            raise DetectionException(f"初始化检测引擎失败: {str(e)}")
    
    def _load_config(self):
        """加载配置文件"""
        try:
            config_path = settings.CODE_DIR / "properties.yaml"
            logger.info(f"加载配置文件: {config_path}")
            
            with open(config_path, "r", encoding="utf-8") as f:
                self.cfg = yaml.safe_load(f)
            
            # 合并自定义配置
            if self.config:
                self._merge_config(self.cfg, self.config)
            
            # 提取关键配置
            ref_line_cfg = self.cfg.get("ref_line", {})
            self.ref_line_points = {
                "point_a": tuple(ref_line_cfg.get("point_a", [0, 0])),
                "point_b": tuple(ref_line_cfg.get("point_b", [0, 0]))
            }
            
            self.display_config = self.cfg.get("display", {})
            
            positive_cross_dir = ref_line_cfg.get("positive_cross_direction", None)
            if positive_cross_dir is None:
                self.positive_direction = 0
            elif positive_cross_dir in [1, -1]:
                self.positive_direction = positive_cross_dir
            else:
                raise ValueError("ref_line.positive_cross_direction 参数配置错误！")
            
            # 加载OCR裁剪区域配置
            ocr_cfg = self.cfg.get("OCR_detector", {})
            self.ocr_crop_region = tuple(ocr_cfg.get("crop_region", (760, 69, 271, 72)))
            
            logger.info("配置文件加载成功")
        
        except Exception as e:
            logger.error(f"加载配置文件失败: {e}")
            raise DetectionException(f"加载配置文件失败: {str(e)}")
    
    def _merge_config(self, base_config: dict, override_config: dict):
        """合并配置（深度合并）"""
        for key, value in override_config.items():
            if key in base_config and isinstance(base_config[key], dict) and isinstance(value, dict):
                self._merge_config(base_config[key], value)
            else:
                base_config[key] = value
    
    async def process_frame(
        self,
        frame: np.ndarray,
        skip_draw: bool = False,
    ) -> Tuple[np.ndarray, CountingStats]:
        """
        处理单帧图像
        
        Args:
            frame: 输入图像帧
            skip_draw: 跳过绘制(accurate_count_only模式)
        
        Returns:
            处理后的图像帧和统计信息
        """
        if not self.initialized:
            raise DetectionException("检测引擎未初始化")
        
        try:
            # 导入必要的工具函数
            try:
                from math_utils import point_side
            except ImportError:
                from detection_modules.math_utils import point_side
            
            # 设置图像尺寸（首次）
            if self.frame_count == 0:
                h, w = frame.shape[:2]
                self.tracker.set_image_size((w, h))
                self.yolo_detector.set_img_area((h, w))
            
            # 将CPU/GPU密集型的YOLO推理放到专用线程池执行,避免阻塞事件循环
            # 使用专用线程池而非默认线程池,确保WebSocket响应不被阻塞
            loop = asyncio.get_event_loop()
            boxes_xyxy, scores, cls_ids, other_boxes_mask = await loop.run_in_executor(
                _yolo_executor,  # 使用专用线程池
                self._run_yolo_inference,
                frame
            )
            
            # 过滤和跟踪(这些操作较快,可以同步执行)
            detections, xywh_original_dets = self.detection_filter.filter_boxes_nms(
                boxes_xyxy, scores, cls_ids
            )
            self.tracker.update_raw_detections(xywh_original_dets)
            tracked = self.tracker.update(detections, other_boxes_mask, self.frame_count + 1)
            self.yolo_detector.update_selected_sess(tracked)
            filtered_result = self.detection_filter.filter_tracked_and_cleanup(
                tracked, self.tracker, self.frame_count + 1
            )
            
            # 检测遮挡
            self.occlusion_detected = self.tracker.get_occlusion_det()
            if self.occlusion_detected and self.ocr_recognizer:
                try:
                    ocr_text = self.ocr_recognizer.extract_text_from_region(frame, self.ocr_crop_region)
                    logger.warning(f"⚠️ 检测到遮挡! OCR时间戳: {ocr_text}")
                except Exception as e:
                    logger.warning(f"⚠️ 检测到遮挡! OCR识别失败: {e}")
            
            if skip_draw:
                canvas = frame
            else:
                canvas = frame.copy()
                self._draw_detections(canvas, filtered_result)
            
            # 更新统计
            self.frame_count += 1
            is_crowded = self.yolo_detector.is_using_1280()
            
            # 定期清理过期的跟踪状态
            if self.frame_count % self.track_state_cleanup_interval == 0:
                self._cleanup_tracking_states(filtered_result)
            
            # 构建统计信息
            stats = CountingStats(
                task_id=self.task_id,  # 添加task_id
                forward_count=self.pos_count,
                backward_count=self.back_count,
                net_count=self.pos_count - self.back_count,
                total_tracked=len(filtered_result),
                is_crowded=is_crowded,
                frame_count=self.frame_count
            )
            
            return canvas, stats
        
        except Exception as e:
            logger.error(f"处理帧失败: {e}", exc_info=True)
            raise DetectionException(f"处理帧失败: {str(e)}")
    
    def _run_yolo_inference(self, frame: np.ndarray):
        """在线程池中运行YOLO推理(避免阻塞事件循环)"""
        return self.yolo_detector.run_inference(frame)
    
    def _draw_detections(self, canvas: np.ndarray, filtered_result: list):
        """绘制检测结果"""
        try:
            from math_utils import point_side
        except ImportError:
            from detection_modules.math_utils import point_side
        
        # 获取参考线坐标
        ref_x1, ref_y1 = self.ref_line_points["point_a"]
        ref_x2, ref_y2 = self.ref_line_points["point_b"]
        
        # 绘制检测框和跟踪
        for tid, trk_box, trk_score, trk_cls_id in filtered_result:
            x1, y1, w, h = trk_box
            x2 = x1 + w
            y2 = y1 + h
            cx = x1 + w / 2
            cy = y1 + h / 2
            
            # 绘制边界框
            cv2.rectangle(canvas, (int(x1), int(y1)), (int(x2), int(y2)), (0, 255, 0), 2)
            
            # 绘制ID和置信度
            text = f"ID {tid} {trk_score:.2f}"
            cv2.putText(canvas, text, (int(x1) + 2, int(y1) + 20),
                       cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 0, 255), 2)
            
            # 判断穿越
            prev_side = self.pig_cross_state.get(tid, None)
            cur_side = point_side(ref_x1, ref_y1, ref_x2, ref_y2, cx, cy)
            
            if prev_side is None:
                self.pig_cross_state[tid] = cur_side
            else:
                if prev_side == 0 or cur_side == 0:
                    self.pig_cross_state[tid] = cur_side
                elif prev_side * cur_side < 0:
                    direction = 1 if (prev_side > 0 and cur_side < 0) else -1
                    if self.positive_direction == 0:
                        self.positive_direction = direction
                    if direction == self.positive_direction:
                        self.pos_count += 1
                    else:
                        self.back_count += 1
                    self.pig_cross_state[tid] = cur_side
        
        # 绘制参考线
        cv2.line(canvas, (ref_x1, ref_y1), (ref_x2, ref_y2), (0, 0, 255), 2)
        
        # 绘制统计信息
        text_color = self.display_config.get("text_color", [0, 255, 0])
        cv2.putText(canvas, f"Forward: {self.pos_count}", (20, 40),
                   cv2.FONT_HERSHEY_SIMPLEX, 1.0, text_color, 2)
        cv2.putText(canvas, f"Backward: {self.back_count}", (20, 80),
                   cv2.FONT_HERSHEY_SIMPLEX, 1.0, text_color, 2)
        cv2.putText(canvas, f"Net: {self.pos_count - self.back_count}", (20, 120),
                   cv2.FONT_HERSHEY_SIMPLEX, 1.0, text_color, 2)
    
    def _cleanup_tracking_states(self, filtered_result: list):
        """
        清理过期的跟踪状态
        
        Args:
            filtered_result: 当前帧的跟踪结果
        """
        # 获取当前活跃的track_id集合
        active_track_ids = {tid for tid, _, _, _ in filtered_result}
        
        # 找出不再活跃的track_id
        inactive_track_ids = set(self.pig_cross_state.keys()) - active_track_ids
        
        # 如果跟踪状态数量超过限制，额外清理最旧的状态
        if len(self.pig_cross_state) > self.max_tracked_objects:
            # 计算需要清理的数量
            num_to_cleanup = len(self.pig_cross_state) - self.max_tracked_objects + len(inactive_track_ids)
            
            # 获取所有不活跃的ID（如果不够，就清理所有非当前帧的）
            all_ids_to_remove = list(inactive_track_ids)
            
            # 如果还需要清理更多，清理最小的ID（假设ID是递增的）
            if len(all_ids_to_remove) < num_to_cleanup:
                all_inactive = sorted(set(self.pig_cross_state.keys()) - active_track_ids)
                all_ids_to_remove = all_inactive[:num_to_cleanup]
            
            # 执行清理
            for tid in all_ids_to_remove:
                self.pig_cross_state.pop(tid, None)
            
            if all_ids_to_remove:
                logger.info(f"清理了{len(all_ids_to_remove)}个过期跟踪状态，当前状态数={len(self.pig_cross_state)}")
        
        # 只清理不活跃的状态
        elif inactive_track_ids:
            for tid in inactive_track_ids:
                self.pig_cross_state.pop(tid, None)
            
            logger.debug(f"清理了{len(inactive_track_ids)}个不活跃跟踪状态")
    
    async def get_stats(self) -> CountingStats:
        """获取当前统计信息"""
        return CountingStats(
            task_id=self.task_id,
            forward_count=self.pos_count,
            backward_count=self.back_count,
            net_count=self.pos_count - self.back_count,
            total_tracked=len(self.pig_cross_state),
            is_crowded=self.yolo_detector.is_using_1280() if self.yolo_detector else False,
            frame_count=self.frame_count
        )
    
    def get_occlusion_status(self) -> bool:
        """
        获取当前帧是否检测到遮挡
        
        Returns:
            bool: True表示检测到遮挡,False表示无遮挡
        """
        return self.occlusion_detected
    
    async def cleanup(self):
        """清理资源"""
        logger.info("清理检测引擎资源...")
        self.initialized = False
