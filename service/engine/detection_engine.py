# -*- coding: utf-8 -*-
"""
检测引擎
封装deliverable_pack中的检测算法
"""

from pathlib import Path

import os
import cv2
import yaml
import time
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
        self.last_profile: Dict[str, Any] = {}

    @staticmethod
    def _line_side_sign(side_value: float, line_length: float) -> int:
        """Return which side of the counting line a point is on, with a small dead zone."""
        eps = max(1e-6, line_length * 0.5)
        if side_value > eps:
            return 1
        if side_value < -eps:
            return -1
        return 0
    
    async def initialize(self):
        """初始化检测引擎"""
        try:
            logger.info("初始化检测引擎...")
            
            # 加载配置文件
            self._load_config()
            
            # 导入检测模块
            try:
                from yolo_onnx_detector import YOLOONNXDetector
                from bytetrack_advanced import ByteTrackAdvanced
                from detection_filter import DetectionFilter
                logger.info("检测模块导入成功")
            except ImportError as e:
                logger.error(f"导入检测模块失败: {e}")
                try:
                    from detection_modules.yolo_onnx_detector import YOLOONNXDetector
                    from detection_modules.bytetrack_advanced import ByteTrackAdvanced
                    from detection_modules.detection_filter import DetectionFilter
                    logger.info("从detection_modules导入模块成功")
                except ImportError as e2:
                    logger.error(f"从detection_modules导入也失败: {e2}")
                    raise DetectionException(
                        "无法导入检测模块，请通过启动脚本或PYTHONPATH包含 "
                        f"{settings.CODE_DIR} 和 {settings.CODE_DIR / 'detection_modules'}: {e2}"
                    )
            
            # 初始化检测器
            detector_cfg = self.cfg.get("detector", {})
            
            classes_path = str(settings.CODE_DIR / "classes.txt")
            conf_thr = detector_cfg.get("conf_thr", 0.6)
            logger.info(f"类别文件: {classes_path}")
            
            if settings.USE_CROP_ONNX_DETECTOR:
                try:
                    from yolo_onnx_crop_detector import YoloOnnxCropDetector
                except ImportError:
                    from detection_modules.yolo_onnx_crop_detector import YoloOnnxCropDetector

                crop_640 = settings.CROP_MODEL_PATH_640
                crop_1280 = settings.CROP_MODEL_PATH_1280
                force_model_size = int(self.config.get("force_model_size", 1280) or 1280)
                if force_model_size == 640:
                    logger.info(f"使用中心裁剪检测器: active_model=640, model_path={crop_640}")
                elif force_model_size == 1280:
                    logger.info(f"使用中心裁剪检测器: active_model=1280, model_path={crop_1280}")
                else:
                    logger.info(
                        f"使用中心裁剪检测器: active_model=dynamic, "
                        f"640={crop_640}, 1280={crop_1280}"
                    )
                
                self.yolo_detector = YoloOnnxCropDetector(
                    model_path_640=crop_640,
                    model_path_1280=crop_1280,
                    conf_thr=conf_thr,
                    class_path=classes_path,
                    force_model_size=force_model_size,
                )
                logger.info("CropDetector初始化成功")
            else:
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

                logger.info(f"模型路径640: {model_path_640}")
                logger.info(f"模型路径1280: {model_path_1280}")
                self.yolo_detector = YOLOONNXDetector(
                    model_path_640=model_path_640,
                    model_path_1280=model_path_1280,
                    conf_thr=conf_thr,
                    class_path=classes_path
                )
                logger.info("YOLO检测器初始化成功")
            
            try:
                import onnxruntime as ort
                available = ort.get_available_providers()
                logger.info(f"ONNXRuntime可用Providers: {available}")
                if "CUDAExecutionProvider" not in available:
                    logger.warning("CUDAExecutionProvider不可用,推理将使用CPU,性能会很慢!")
            except Exception as e:
                logger.warning(f"GPU provider检查失败: {e}")
            
            if settings.WARMUP_ENABLED:
                logger.info("执行检测器warmup...")
                dummy = np.zeros((1080, 1920, 3), dtype=np.uint8)
                self.yolo_detector.set_img_area((1080, 1920))
                warmup_use_1280 = None
                if int(self.config.get("force_model_size", 0) or 0) == 1280:
                    warmup_use_1280 = True
                elif int(self.config.get("force_model_size", 0) or 0) == 640:
                    warmup_use_1280 = False
                _ = self.yolo_detector.run_inference(dummy, use_1280=warmup_use_1280)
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
            
            # 初始化OCR识别器（可选，仅用于遮挡时识别画面时间戳）
            if settings.OCR_ENABLED:
                try:
                    try:
                        from OCR_detector import OCRTextRecognizer
                    except ImportError:
                        from detection_modules.OCR_detector import OCRTextRecognizer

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
            else:
                logger.info("OCR识别器默认跳过: OCR_ENABLED=false")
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
            
            t_infer_start = time.perf_counter()
            
            loop = asyncio.get_event_loop()
            boxes_xyxy, scores, cls_ids, other_boxes_mask = await loop.run_in_executor(
                _yolo_executor,
                self._run_yolo_inference,
                frame
            )
            detector_profile = getattr(self.yolo_detector, "last_profile", {}) or {}
            
            t_filter_start = time.perf_counter()
            detections, xywh_original_dets = self.detection_filter.filter_boxes_nms(
                boxes_xyxy, scores, cls_ids
            )
            t_filter_end = time.perf_counter()
            
            t_track_start = time.perf_counter()
            self.tracker.update_raw_detections(xywh_original_dets)
            tracked = self.tracker.update(detections, other_boxes_mask, self.frame_count + 1)
            self.yolo_detector.update_selected_sess(tracked)
            filtered_result = self.detection_filter.filter_tracked_and_cleanup(
                tracked, self.tracker, self.frame_count + 1
            )
            t_track_end = time.perf_counter()
            
            self.occlusion_detected = self.tracker.get_occlusion_det()
            ocr_ms = 0.0
            if self.occlusion_detected and self.ocr_recognizer:
                t_ocr_start = time.perf_counter()
                try:
                    ocr_text = self.ocr_recognizer.extract_text_from_region(frame, self.ocr_crop_region)
                    logger.warning(f"⚠️ 检测到遮挡! OCR时间戳: {ocr_text}")
                except Exception as e:
                    logger.warning(f"⚠️ 检测到遮挡! OCR识别失败: {e}")
                finally:
                    ocr_ms = (time.perf_counter() - t_ocr_start) * 1000
            
            self._update_counting_state(filtered_result)
            
            display_result = self._select_display_result(filtered_result)
            draw_ms = 0.0
            if skip_draw:
                canvas = frame
            else:
                t_draw_start = time.perf_counter()
                canvas = self.render_frame(frame, display_result, self.pos_count, self.back_count)
                draw_ms = (time.perf_counter() - t_draw_start) * 1000
            
            self.frame_count += 1
            is_crowded = self.yolo_detector.is_using_1280()
            
            if self.frame_count % self.track_state_cleanup_interval == 0:
                self._cleanup_tracking_states(filtered_result)
            
            stats = CountingStats(
                task_id=self.task_id,
                forward_count=self.pos_count,
                backward_count=self.back_count,
                net_count=self.pos_count - self.back_count,
                total_tracked=len(filtered_result),
                is_crowded=is_crowded,
                frame_count=self.frame_count
            )
            
            self.last_profile = {
                "detector_name": detector_profile.get("detector_name", "unknown"),
                "crop_ms": float(detector_profile.get("crop_ms", 0.0)),
                "pre_ms": float(detector_profile.get("pre_ms", 0.0)),
                "onnx_ms": float(detector_profile.get("onnx_ms", 0.0)),
                "det_post_ms": float(detector_profile.get("det_post_ms", 0.0)),
                "filter_ms": (t_filter_end - t_filter_start) * 1000,
                "track_ms": (t_track_end - t_track_start) * 1000,
                "draw_ms": draw_ms,
                "ocr_ms": ocr_ms,
                "infer_draw_ms": (time.perf_counter() - t_infer_start) * 1000,
                "used_1280": detector_profile.get("used_1280", False),
            }
            
            return canvas, stats
        
        except Exception as e:
            logger.error(f"处理帧失败: {e}", exc_info=True)
            raise DetectionException(f"处理帧失败: {str(e)}")
    
    def get_last_profile(self) -> Dict[str, Any]:
        return self.last_profile.copy()
    
    def _run_yolo_inference(self, frame: np.ndarray):
        """在线程池中运行YOLO推理(避免阻塞事件循环)"""
        return self.yolo_detector.run_inference(frame)
    
    def _update_counting_state(self, filtered_result: list):
        try:
            from math_utils import point_side
        except ImportError:
            from detection_modules.math_utils import point_side
        ref_x1, ref_y1 = self.ref_line_points["point_a"]
        ref_x2, ref_y2 = self.ref_line_points["point_b"]
        line_length = float(np.hypot(ref_x2 - ref_x1, ref_y2 - ref_y1))
        for tid, trk_box, trk_score, trk_cls_id in filtered_result:
            x1, y1, w, h = trk_box
            cx = x1 + w / 2
            cy = y1 + h / 2
            prev_side = self.pig_cross_state.get(tid, None)
            cur_side = self._line_side_sign(
                point_side(ref_x1, ref_y1, ref_x2, ref_y2, cx, cy),
                line_length,
            )
            if prev_side is None:
                if cur_side != 0:
                    self.pig_cross_state[tid] = cur_side
            else:
                if cur_side == 0:
                    continue
                if prev_side == 0:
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

    def _draw_detections(self, canvas: np.ndarray, filtered_result: list,
                         forward_count: int, backward_count: int):
        ref_x1, ref_y1 = self.ref_line_points["point_a"]
        ref_x2, ref_y2 = self.ref_line_points["point_b"]
        for tid, trk_box, trk_score, trk_cls_id in filtered_result:
            x1, y1, w, h = trk_box
            x2 = x1 + w
            y2 = y1 + h
            cv2.rectangle(canvas, (int(x1), int(y1)), (int(x2), int(y2)), (0, 255, 0), 2)
            text = f"ID {tid} {trk_score:.2f}"
            cv2.putText(canvas, text, (int(x1) + 2, int(y1) + 20),
                       cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 0, 255), 2)
        cv2.line(canvas, (ref_x1, ref_y1), (ref_x2, ref_y2), (0, 0, 255), 2)
        text_color = self.display_config.get("text_color", [0, 255, 0])
        count_texts = [
            f"Forward: {forward_count}",
            f"Backward: {backward_count}",
            f"Net: {forward_count - backward_count}",
        ]
        font = cv2.FONT_HERSHEY_SIMPLEX
        font_scale = 1.0
        thickness = 2
        margin = 20
        line_gap = 40
        for i, text in enumerate(count_texts):
            (text_w, _), _ = cv2.getTextSize(text, font, font_scale, thickness)
            x = max(margin, canvas.shape[1] - text_w - margin)
            y = margin + 20 + i * line_gap
            cv2.putText(canvas, text, (x, y), font, font_scale, text_color, thickness)

    def render_frame(self, frame: np.ndarray, filtered_result: list,
                     forward_count: int, backward_count: int) -> np.ndarray:
        canvas = frame.copy()
        self._draw_detections(canvas, filtered_result, forward_count, backward_count)
        return canvas

    def _select_display_result(self, filtered_result: list) -> list:
        """展示层只画当前帧命中的轨迹，计数逻辑仍使用完整跟踪结果。"""
        if not self.tracker:
            return filtered_result
        track_state = getattr(self.tracker, "TrackState", None)
        tracked_state = getattr(track_state, "Tracked", None)
        active_ids = set()
        for trk in getattr(self.tracker, "tracks", []):
            if getattr(trk, "time_since_update", 0) != 0:
                continue
            if tracked_state is not None and getattr(trk, "state", None) != tracked_state:
                continue
            active_ids.add(getattr(trk, "track_id", None))
        if not active_ids:
            return []
        return [item for item in filtered_result if item[0] in active_ids]
    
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
        return self.occlusion_detected

    async def run_detection_batch(
        self,
        frames: list,
        use_1280=None,
    ):
        if not self.initialized:
            raise DetectionException("Detection engine not initialized")
        if not frames:
            return [], {}
        if self.frame_count == 0:
            h, w = frames[0].shape[:2]
            self.tracker.set_image_size((w, h))
            self.yolo_detector.set_img_area((h, w))
        loop = asyncio.get_event_loop()
        results, profile = await loop.run_in_executor(
            _yolo_executor, self._run_yolo_batch_inference, frames, use_1280,
        )
        return results, profile

    async def run_detection_batch_preprocessed(
        self,
        frames: list,
        batch_tensor: np.ndarray,
        metas: list,
        pre_profile_sum: Dict[str, Any],
        use_1280=None,
    ):
        if not self.initialized:
            raise DetectionException("Detection engine not initialized")
        if not frames:
            return [], {}
        if self.frame_count == 0:
            h, w = frames[0].shape[:2]
            self.tracker.set_image_size((w, h))
            self.yolo_detector.set_img_area((h, w))
        loop = asyncio.get_event_loop()
        results, profile = await loop.run_in_executor(
            _yolo_executor,
            self._run_yolo_batch_inference_preprocessed,
            batch_tensor, metas, pre_profile_sum, use_1280,
        )
        return results, profile

    async def run_detection_batch_reader_prepared(
        self,
        frames: list,
        prepared_frames: list,
        metas: list,
        reader_profile_sum: Dict[str, Any],
        use_1280=None,
    ):
        if not self.initialized:
            raise DetectionException("Detection engine not initialized")
        if not frames:
            return [], {}
        if self.frame_count == 0:
            h, w = frames[0].shape[:2]
            self.tracker.set_image_size((w, h))
            self.yolo_detector.set_img_area((h, w))
        loop = asyncio.get_event_loop()
        results, profile = await loop.run_in_executor(
            _yolo_executor,
            self._run_yolo_batch_inference_reader_prepared,
            prepared_frames, metas, reader_profile_sum, use_1280,
        )
        return results, profile

    def _run_yolo_batch_inference(self, frames, use_1280=None):
        return self.yolo_detector.run_inference_batch(frames, use_1280=use_1280)

    def _run_yolo_batch_inference_preprocessed(self, batch_tensor, metas, pre_profile_sum, use_1280=None):
        return self.yolo_detector.run_inference_batch_preprocessed(
            batch_tensor, metas, pre_profile_sum, use_1280=use_1280,
        )

    def _run_yolo_batch_inference_reader_prepared(self, prepared_frames, metas, reader_profile_sum, use_1280=None):
        return self.yolo_detector.run_inference_batch_reader_prepared(
            prepared_frames, metas, reader_profile_sum, use_1280=use_1280,
        )

    async def process_frame_with_detections(
        self,
        frame: np.ndarray,
        detection_result,
        detector_profile: Optional[Dict[str, Any]] = None,
        skip_draw: bool = False,
        update_model_selection: bool = False,
    ):
        if not self.initialized:
            raise DetectionException("检测引擎未初始化")
        try:
            t_infer_start = time.perf_counter()
            boxes_xyxy, scores, cls_ids, other_boxes_mask = detection_result

            t_filter_start = time.perf_counter()
            detections, xywh_original_dets = self.detection_filter.filter_boxes_nms(
                boxes_xyxy, scores, cls_ids
            )
            t_filter_end = time.perf_counter()

            t_track_start = time.perf_counter()
            self.tracker.update_raw_detections(xywh_original_dets)
            tracked = self.tracker.update(detections, other_boxes_mask, self.frame_count + 1)
            if update_model_selection:
                self.yolo_detector.update_selected_sess(tracked)
            frame_is_crowded = self.yolo_detector.estimate_crowded(tracked)
            filtered_result = self.detection_filter.filter_tracked_and_cleanup(
                tracked, self.tracker, self.frame_count + 1
            )
            t_track_end = time.perf_counter()

            self.occlusion_detected = self.tracker.get_occlusion_det()
            ocr_ms = 0.0
            if self.occlusion_detected and self.ocr_recognizer:
                t_ocr_start = time.perf_counter()
                try:
                    ocr_text = self.ocr_recognizer.extract_text_from_region(frame, self.ocr_crop_region)
                    logger.warning(f"⚠️ 检测到遮挡! OCR时间戳: {ocr_text}")
                except Exception as e:
                    logger.warning(f"⚠️ 检测到遮挡! OCR识别失败: {e}")
                finally:
                    ocr_ms = (time.perf_counter() - t_ocr_start) * 1000

            self._update_counting_state(filtered_result)
            display_result = self._select_display_result(filtered_result)

            draw_payload = None
            draw_ms = 0.0
            if skip_draw:
                canvas = frame
                draw_payload = {
                    "frame": frame,
                    "filtered_result": display_result,
                    "forward_count": self.pos_count,
                    "backward_count": self.back_count,
                }
            else:
                t_draw_start = time.perf_counter()
                canvas = self.render_frame(frame, display_result, self.pos_count, self.back_count)
                draw_ms = (time.perf_counter() - t_draw_start) * 1000

            self.frame_count += 1
            if self.frame_count % self.track_state_cleanup_interval == 0:
                self._cleanup_tracking_states(filtered_result)

            stats = CountingStats(
                task_id=self.task_id,
                forward_count=self.pos_count,
                backward_count=self.back_count,
                net_count=self.pos_count - self.back_count,
                total_tracked=len(filtered_result),
                is_crowded=frame_is_crowded,
                frame_count=self.frame_count
            )

            detector_profile = detector_profile or {}
            detector_total_ms = (
                float(detector_profile.get("crop_ms", 0.0))
                + float(detector_profile.get("pre_ms", 0.0))
                + float(detector_profile.get("onnx_ms", 0.0))
                + float(detector_profile.get("det_post_ms", 0.0))
            )
            post_process_ms = (time.perf_counter() - t_infer_start) * 1000
            self.last_profile = {
                "detector_name": detector_profile.get("detector_name", "unknown"),
                "crop_ms": float(detector_profile.get("crop_ms", 0.0)),
                "pre_ms": float(detector_profile.get("pre_ms", 0.0)),
                "onnx_ms": float(detector_profile.get("onnx_ms", 0.0)),
                "det_post_ms": float(detector_profile.get("det_post_ms", 0.0)),
                "filter_ms": (t_filter_end - t_filter_start) * 1000,
                "track_ms": (t_track_end - t_track_start) * 1000,
                "draw_ms": draw_ms,
                "ocr_ms": ocr_ms,
                "infer_draw_ms": detector_total_ms + post_process_ms,
                "batch_size": detector_profile.get("batch_size", 1),
                "used_1280": detector_profile.get("used_1280", False),
            }

            return canvas, stats, frame_is_crowded, draw_payload

        except Exception as e:
            logger.error(f"处理帧失败: {e}", exc_info=True)
            raise DetectionException(f"处理帧失败: {str(e)}")

    async def cleanup(self):
        """清理资源"""
        logger.info("清理检测引擎资源...")
        self.initialized = False
