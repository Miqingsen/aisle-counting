# -*- coding: utf-8 -*-
"""
历史视频处理服务
负责下载和处理历史视频文件
"""

import cv2
import httpx
import numpy as np
import asyncio
import subprocess
import gc
import json
from pathlib import Path
from typing import Optional, Dict, Any, List, Tuple
from datetime import datetime
import tempfile
import time
from urllib.parse import unquote, urlparse

from service.core.logger import get_logger
from service.core.config import settings
from service.core.exceptions import VideoStreamException
from service.core.url_builder import build_abnormal_frame_url, build_video_url
from service.engine.detection_engine import DetectionEngine
from service.schemas.video import CountingStats
from service.schemas.progress import TaskType, TaskStatus, TaskStage
from service.utils.memory_monitor import MemoryMonitor
from service.utils.emergency_memory_guard import get_emergency_guard
from service.utils.progress_manager import get_progress_manager
from service.pipelines.video_count_pipeline import run_history_video_pipeline

logger = get_logger("history_video_service")
def _normalize_platform_task_id(task_id: str):
    """平台回调要求 taskId 为整数；非数字ID通常是本地测试任务ID。"""
    task_id_text = str(task_id).strip()
    return int(task_id_text) if task_id_text.isdigit() else None


def _default_ref_line_config() -> Dict[str, Any]:
    y = int(round(settings.DEFAULT_REF_LINE_HEIGHT * settings.DEFAULT_REF_LINE_Y_RATIO))
    return {
        "point_a": [0, y],
        "point_b": [settings.DEFAULT_REF_LINE_WIDTH, y],
        "positive_cross_direction": None,
    }


def _map_original_ref_line_to_infer(
    ref_line: Dict[str, Any],
    original_width: int,
    original_height: int,
    infer_width: int,
    infer_height: int,
) -> Dict[str, Any]:
    crop_side = float(min(original_width, original_height))
    x_off = float((original_width - crop_side) / 2.0)
    y_off = float((original_height - crop_side) / 2.0)
    sx = float(infer_width) / max(1.0, crop_side)
    sy = float(infer_height) / max(1.0, crop_side)

    def map_point(point):
        x, y = point
        return [int(round((float(x) - x_off) * sx)), int(round((float(y) - y_off) * sy))]

    mapped = dict(ref_line)
    mapped["point_a"] = map_point(ref_line["point_a"])
    mapped["point_b"] = map_point(ref_line["point_b"])
    mapped["point_a"], mapped["point_b"] = _clip_line_to_frame(
        mapped["point_a"],
        mapped["point_b"],
        infer_width,
        infer_height,
    )
    return mapped


def _clip_line_to_frame(point_a, point_b, width: int, height: int):
    x1, y1 = map(float, point_a)
    x2, y2 = map(float, point_b)
    dx = x2 - x1
    dy = y2 - y1
    candidates = []

    def add_if_inside(x, y):
        if -1e-6 <= x <= width + 1e-6 and -1e-6 <= y <= height + 1e-6:
            candidates.append((max(0.0, min(float(width), x)), max(0.0, min(float(height), y))))

    if abs(dx) > 1e-9:
        t = (0.0 - x1) / dx
        add_if_inside(0.0, y1 + t * dy)
        t = (float(width) - x1) / dx
        add_if_inside(float(width), y1 + t * dy)
    if abs(dy) > 1e-9:
        t = (0.0 - y1) / dy
        add_if_inside(x1 + t * dx, 0.0)
        t = (float(height) - y1) / dy
        add_if_inside(x1 + t * dx, float(height))

    for x, y in ((x1, y1), (x2, y2)):
        add_if_inside(x, y)

    unique = []
    for x, y in candidates:
        rounded = (int(round(x)), int(round(y)))
        if rounded not in unique:
            unique.append(rounded)
    if len(unique) >= 2:
        return list(unique[0]), list(unique[1])
    return [
        int(round(max(0.0, min(float(width), x1)))),
        int(round(max(0.0, min(float(height), y1)))),
    ], [
        int(round(max(0.0, min(float(width), x2)))),
        int(round(max(0.0, min(float(height), y2)))),
    ]


def _prepare_history_ref_line_config(config: Dict[str, Any], width: int, height: int) -> None:
    if config.get("_ref_line_mapped_to_infer"):
        return
    ref_line = config.get("ref_line")
    if not ref_line:
        config["ref_line"] = _default_ref_line_config()
        config["_ref_line_mapped_to_infer"] = True
        return
    if not settings.REF_LINE_MAP_TO_INFER:
        config["_ref_line_mapped_to_infer"] = True
        return
    mapped = _map_original_ref_line_to_infer(
        ref_line,
        original_width=int(config.get("ref_line_input_width", width or settings.REF_LINE_INPUT_WIDTH)),
        original_height=int(config.get("ref_line_input_height", height or settings.REF_LINE_INPUT_HEIGHT)),
        infer_width=settings.REALTIME_DECODE_WIDTH,
        infer_height=settings.REALTIME_DECODE_HEIGHT,
    )
    logger.info(
        f"历史任务参考线映射到{settings.REALTIME_DECODE_WIDTH}x{settings.REALTIME_DECODE_HEIGHT}: "
        f"input={ref_line}, mapped={mapped}"
    )
    config["ref_line"] = mapped
    config["_ref_line_mapped_to_infer"] = True


class HistoryVideoService:
    """历史视频处理服务类"""
    
    def __init__(
        self,
        task_id: str,
        video_url: str,
        config: Optional[Dict[str, Any]] = None,
        need_video: bool = True,
    ):
        self.task_id = task_id
        self.video_url = video_url
        self.config = config
        self.need_video = need_video
        self.detection_engine: Optional[DetectionEngine] = None
        self.frame_count = 0
        self.first_frame_time: Optional[float] = None
        self.frame_receive_times: List[float] = []
        self.input_frame_sizes: List[int] = []
        self.input_frame_resolutions: List[Tuple[int, int]] = []
        self.last_pipeline_profile: Dict[str, Any] = {}
        self.final_stats: Optional[CountingStats] = None
        self.output_video_url: str = ""
        self.abnormal_frame_urls: List[str] = []
        
        # 内存监控
        self.memory_monitor = MemoryMonitor()
        
        # 紧急停止标志
        self.is_emergency_stopped = False
        
        # 输出目录
        self.output_dir = Path(settings.VIDEO_OUTPUT_DIR)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        
        # 视频输出路径
        self.output_video_path: Optional[Path] = None
        self.temp_video_path: Optional[Path] = None
        self._temp_video_owned = True
        
        # 异常帧保存
        self.abnormal_frames: List[Tuple[np.ndarray, str]] = []  # (帧, OCR时间戳)
        self.max_abnormal_frames = 10  # 最多保存10张异常帧
        self.abnormal_frame_interval = 2.0  # 异常帧保存间隔(秒)
        self.last_abnormal_frame_time: Optional[float] = None  # 上次保存异常帧的时间
        self.video_start_time: Optional[float] = None  # 视频处理开始时间
        
        # 视频元数据 & 完整性告警
        self._video_meta: Optional[Dict[str, Any]] = None
        self._early_eof_info: Optional[Dict[str, Any]] = None
        
        # 进度管理
        self.progress_mgr = get_progress_manager()
        
        logger.info(f"初始化历史视频处理服务: task_id={task_id}, video_url={video_url}")
        self.memory_monitor.log_memory_usage("初始化完成")
        
        # 注册紧急停止回调
        emergency_guard = get_emergency_guard()
        emergency_guard.register_cleanup_callback(
            f"history_video_{task_id}",
            self.emergency_stop
        )
    
    async def process(self):
        """处理历史视频的主流程"""
        try:
            logger.info(f"开始处理历史视频: task_id={self.task_id}")
            
            # 创建进度记录
            self.progress_mgr.create_task(
                task_id=self.task_id,
                task_type=TaskType.HISTORY
            )
            
            # 1. 下载视频文件
            self.progress_mgr.update_progress(
                task_id=self.task_id,
                stage=TaskStage.VIDEO_CREATION,
                stage_progress=0.0,
                overall_progress=0.0,
                status=TaskStatus.PROCESSING,
                message="视频下载中"
            )
            
            video_path = await self._download_video()
            if not video_path:
                raise VideoStreamException("视频下载失败")
            
            self.progress_mgr.update_progress(
                task_id=self.task_id,
                stage=TaskStage.VIDEO_CREATION,
                stage_progress=100.0,
                overall_progress=50.0,
                status=TaskStatus.PROCESSING,
                message="视频下载完成"
            )
            
            self.config = dict(self.config or {})
            self.config.setdefault("use_crop_detector", settings.HISTORY_USE_CROP_ONNX_DETECTOR)
            if "ref_line" not in self.config:
                self.config["ref_line"] = _default_ref_line_config()
                self.config["_ref_line_mapped_to_infer"] = True
            else:
                meta = self._probe_video_metadata(str(video_path))
                _prepare_history_ref_line_config(
                    self.config,
                    int(meta.get("width") or settings.REF_LINE_INPUT_WIDTH),
                    int(meta.get("height") or settings.REF_LINE_INPUT_HEIGHT),
                )
            if settings.HISTORY_FORCE_MODEL_SIZE:
                self.config.setdefault("force_model_size", settings.HISTORY_FORCE_MODEL_SIZE)
            if settings.HISTORY_USE_CROP_ONNX_DETECTOR:
                settings.USE_CROP_ONNX_DETECTOR = True

            # 2. 初始化检测引擎(传入task_id)
            self.detection_engine = DetectionEngine(self.config, task_id=self.task_id)
            await self.detection_engine.initialize()
            
            self.progress_mgr.update_progress(
                task_id=self.task_id,
                stage=TaskStage.ALGORITHM_PROCESSING,
                stage_progress=0.0,
                overall_progress=50.0,
                status=TaskStatus.PROCESSING,
                message="算法处理开始"
            )
            
            # 3. 处理视频
            final_stats = await self._process_video(video_path)
            self.final_stats = final_stats
            
            output_video_url = await self._generate_output_video() if self.need_video else ""
            self.output_video_url = output_video_url or ""
            
            if self.detection_engine:
                await self.detection_engine.cleanup()
            
            img_urls = await self._save_abnormal_frames()
            self.abnormal_frame_urls = img_urls
            
            if self.need_video and not output_video_url:
                self.progress_mgr.fail_task(
                    task_id=self.task_id,
                    message="输出视频生成失败"
                )
            else:
                early_eof = getattr(self, "_early_eof_info", None)
                await self._send_callback(
                    count_actual=final_stats.net_count if final_stats else 0,
                    video_url=output_video_url or "",
                    img_urls=img_urls,
                )
                if early_eof:
                    self.progress_mgr.complete_task(
                        task_id=self.task_id,
                        message=f"处理完成,视频完整性待确认(实际{early_eof['actual_read_frames']}/{early_eof['expected_total_frames']}帧)"
                    )
                else:
                    self.progress_mgr.complete_task(
                        task_id=self.task_id,
                        message="历史视频处理完成"
                    )
            
            # 7. 清理临时文件
            self._cleanup_temp_files()
            
            logger.info(f"历史视频处理完成: task_id={self.task_id}")
        
        except Exception as e:
            logger.error(f"处理历史视频失败: task_id={self.task_id}, error={e}", exc_info=True)
            # 标记任务失败
            self.progress_mgr.fail_task(
                task_id=self.task_id,
                message=f"处理失败: {str(e)}"
            )
            # 发送失败回调
            await self._send_callback(
                count_actual=0,
                video_url="",
                error_message=str(e)
            )
        finally:
            emergency_guard = get_emergency_guard()
            emergency_guard.unregister_cleanup_callback(f"history_video_{self.task_id}")
    
    @staticmethod
    def _parse_fps_fraction(rate_str: str) -> float:
        try:
            num, den = rate_str.split("/")
            return float(num) / float(den) if float(den) > 0 else 0.0
        except (ValueError, ZeroDivisionError):
            return 0.0

    def _probe_video_metadata(self, video_path: str) -> Dict[str, Any]:
        timeout = getattr(settings, "HISTORY_VIDEO_PROBE_TIMEOUT", 30)
        meta: Dict[str, Any] = {
            "duration_sec": 0.0,
            "fps": 0.0,
            "width": 0,
            "height": 0,
            "frame_count_estimate": 0,
            "frame_count_source": "unknown",
            "ffprobe_nb_frames": -1,
            "ffprobe_duration": 0.0,
            "ffprobe_avg_fps": 0.0,
            "ffprobe_r_fps": 0.0,
            "ffprobe_fps": 0.0,
            "opencv_frame_count": 0,
            "opencv_fps": 0.0,
        }
        try:
            cmd = [
                "ffprobe", "-v", "quiet", "-print_format", "json",
                "-show_streams", "-select_streams", "v:0", str(video_path),
            ]
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
            if result.returncode == 0:
                info = json.loads(result.stdout)
                stream = info.get("streams", [{}])[0] if info.get("streams") else {}
                nb_frames = int(stream.get("nb_frames", 0) or 0)
                duration_str = stream.get("duration", "0")
                duration = float(duration_str) if duration_str else 0.0
                avg_fps = self._parse_fps_fraction(stream.get("avg_frame_rate", "0/1"))
                r_fps = self._parse_fps_fraction(stream.get("r_frame_rate", "0/1"))
                meta["ffprobe_nb_frames"] = nb_frames
                meta["ffprobe_duration"] = duration
                meta["ffprobe_avg_fps"] = avg_fps
                meta["ffprobe_r_fps"] = r_fps
                meta["ffprobe_fps"] = avg_fps if avg_fps > 0 else r_fps
                meta["width"] = int(stream.get("width", 0) or 0)
                meta["height"] = int(stream.get("height", 0) or 0)
            else:
                stderr_brief = (result.stderr or "")[:200]
                logger.warning(
                    f"ffprobe返回非零: returncode={result.returncode}, "
                    f"path={video_path}, stderr={stderr_brief}"
                )
        except Exception as e:
            logger.warning(f"ffprobe探测失败(降级到opencv): {e}")

        try:
            cap = cv2.VideoCapture(str(video_path))
            if cap.isOpened():
                meta["opencv_frame_count"] = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
                meta["opencv_fps"] = cap.get(cv2.CAP_PROP_FPS) or 0.0
                if meta["width"] == 0:
                    meta["width"] = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
                if meta["height"] == 0:
                    meta["height"] = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
                cap.release()
        except Exception as e:
            logger.warning(f"opencv探测失败: {e}")

        if meta["ffprobe_nb_frames"] > 0:
            meta["frame_count_estimate"] = meta["ffprobe_nb_frames"]
            meta["frame_count_source"] = "ffprobe_nb_frames"
        elif meta["ffprobe_duration"] > 0 and meta["ffprobe_fps"] > 0:
            meta["frame_count_estimate"] = int(meta["ffprobe_duration"] * meta["ffprobe_fps"])
            meta["frame_count_source"] = "ffprobe_duration*fps"
        elif meta["opencv_frame_count"] > 0:
            meta["frame_count_estimate"] = meta["opencv_frame_count"]
            meta["frame_count_source"] = "opencv_fallback"
        else:
            meta["frame_count_estimate"] = 0
            meta["frame_count_source"] = "unknown"

        if meta["ffprobe_fps"] > 0:
            meta["fps"] = meta["ffprobe_fps"]
        elif meta["opencv_fps"] > 0:
            meta["fps"] = meta["opencv_fps"]
        else:
            meta["fps"] = 10.0

        meta["duration_sec"] = meta["ffprobe_duration"] if meta["ffprobe_duration"] > 0 else (
            meta["frame_count_estimate"] / meta["fps"] if meta["fps"] > 0 else 0.0
        )

        if meta["opencv_frame_count"] > 0 and meta["frame_count_estimate"] > 0:
            ratio = meta["opencv_frame_count"] / meta["frame_count_estimate"]
            if ratio < 0.8 or ratio > 1.2:
                logger.warning(
                    f"帧数差异显著: opencv={meta['opencv_frame_count']}, "
                    f"estimate={meta['frame_count_estimate']}(source={meta['frame_count_source']}), "
                    f"ratio={ratio:.2f}"
                )

        logger.info(
            f"[视频元数据探测] path={video_path}, "
            f"frame_count={meta['frame_count_estimate']}(source={meta['frame_count_source']}), "
            f"opencv_count={meta['opencv_frame_count']}, ffprobe_nb={meta['ffprobe_nb_frames']}, "
            f"avg_fps={meta['ffprobe_avg_fps']:.2f}, r_fps={meta['ffprobe_r_fps']:.2f}, "
            f"opencv_fps={meta['opencv_fps']:.2f}, final_fps={meta['fps']:.2f}, "
            f"duration={meta['duration_sec']:.2f}s, resolution={meta['width']}x{meta['height']}"
        )
        return meta

    async def _download_video(self) -> Optional[Path]:
        """
        下载视频文件
        
        Returns:
            下载后的视频文件路径
        """
        try:
            logger.info(f"开始下载视频: url={self.video_url}")

            parsed_url = urlparse(self.video_url)
            if parsed_url.scheme == "file":
                local_path = Path(unquote(parsed_url.path)).resolve()
                if not local_path.exists():
                    logger.error(f"本地视频不存在: {local_path}")
                    return None
                self.temp_video_path = local_path
                self._temp_video_owned = False
                self._video_meta = self._probe_video_metadata(str(local_path))
                logger.info(f"使用本地视频文件: path={local_path}")
                return local_path
            
            # 创建临时文件
            temp_dir = Path(tempfile.gettempdir()) / "history_videos"
            temp_dir.mkdir(parents=True, exist_ok=True)
            
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            self.temp_video_path = temp_dir / f"{self.task_id}_{timestamp}_input.mp4"
            self._temp_video_owned = True
            
            # 流式下载视频(避免大文件内存溢出)
            async with httpx.AsyncClient(timeout=600.0) as client:
                async with client.stream('GET', self.video_url) as response:
                    if response.status_code != 200:
                        logger.error(f"视频下载失败: status_code={response.status_code}")
                        return None
                    
                    file_size = 0
                    with open(self.temp_video_path, 'wb') as f:
                        async for chunk in response.aiter_bytes(chunk_size=1024*1024):
                            f.write(chunk)
                            file_size += len(chunk)
                            if file_size % (100*1024*1024) == 0:
                                logger.info(f"下载进度: {file_size/1024/1024:.0f}MB")
                    
                    logger.info(f"视频下载成功: path={self.temp_video_path}, size={file_size/1024/1024:.2f}MB")
                    
                    self._video_meta = self._probe_video_metadata(str(self.temp_video_path))
                    if self._video_meta["frame_count_estimate"] == 0:
                        logger.error("下载的视频帧数为0,可能文件损坏!")
                    
                    return self.temp_video_path
        
        except Exception as e:
            logger.error(f"下载视频异常: {e}", exc_info=True)
            return None
    
    async def _process_video(self, video_path: Path) -> Optional[CountingStats]:
        """Run the project-wide optimized history pipeline."""
        try:
            logger.info(f"开始处理历史视频(统一优化流水线): path={video_path}")

            if self._video_meta is None:
                self._video_meta = self._probe_video_metadata(str(video_path))
            vm = self._video_meta

            cap_probe = cv2.VideoCapture(str(video_path))
            if not cap_probe.isOpened():
                logger.error("无法打开视频文件")
                return None
            cap_probe.release()

            total_frames = vm["frame_count_estimate"]
            fps = vm["fps"] if vm["fps"] > 0 else 10.0
            width = vm["width"]
            height = vm["height"]
            if total_frames <= 0:
                cap_fallback = cv2.VideoCapture(str(video_path))
                total_frames = int(cap_fallback.get(cv2.CAP_PROP_FRAME_COUNT))
                cap_fallback.release()
                logger.warning(f"探测帧数为0, 降级使用opencv: {total_frames}")

            logger.info(
                f"视频信息: expected_total={total_frames}(source={vm['frame_count_source']}), "
                f"FPS={fps}, 分辨率={width}x{height}"
            )

            task = self.progress_mgr.get_progress(self.task_id)
            if task:
                task.total_frames = total_frames

            logger.info(
                f"[HistoryOptimizedPipeline] 启动统一优化流水线: task_id={self.task_id}, "
                f"reader={getattr(settings, 'HISTORY_READER_BACKEND', 'opencv')}, "
                f"pre_workers={getattr(settings, 'HISTORY_PREPROCESS_WORKERS', 2)}, "
                f"pre_executor_workers={getattr(settings, 'HISTORY_PREPROCESS_EXECUTOR_WORKERS', 2)}, "
                f"pre_batch={getattr(settings, 'HISTORY_PREPROCESS_BATCH_SIZE', 1)}, "
                f"infer_batch={settings.HISTORY_INFERENCE_BATCH_SIZE}, "
                f"parallel_infer_engines={settings.HISTORY_PARALLEL_INFER_ENGINES}, "
                f"record_writer={settings.HISTORY_FFMPEG_RECORD_WRITER}, "
                f"record_draw_in_writer={settings.HISTORY_RECORD_DRAW_IN_WRITER}, "
                f"record_render_workers={getattr(settings, 'HISTORY_RECORD_RENDER_WORKERS', 1)}"
            )
            self.video_start_time = time.time()
            process_start_time = time.time()
            max_pipeline_frames = int(self.config.get("max_frames", total_frames) or total_frames)
            if max_pipeline_frames > 0:
                total_frames_for_pipeline = min(total_frames, max_pipeline_frames) if total_frames > 0 else max_pipeline_frames
            else:
                total_frames_for_pipeline = total_frames

            counters = await run_history_video_pipeline(
                self,
                video_path,
                fps=fps,
                total_frames=total_frames_for_pipeline,
            )
            processed_count = int(counters.get("processed", self.frame_count) or 0)
            actual_read = int(counters.get("decoded", processed_count) or 0)
            read_failures = int(counters.get("decode_failed", 0) or 0)
            completion_ratio = actual_read / total_frames if total_frames > 0 else 0.0

            if total_frames > 0 and completion_ratio < getattr(settings, "HISTORY_EARLY_EOF_WARN_RATIO", 0.98):
                self._early_eof_info = {
                    "expected_total_frames": total_frames,
                    "actual_read_frames": actual_read,
                    "processed_frames": processed_count,
                    "completion_ratio": round(completion_ratio, 4),
                    "total_read_failures": read_failures,
                    "fps": fps,
                    "duration_sec": total_frames / fps if fps > 0 else 0,
                }
                logger.warning(
                    f"[视频完整性告警] task_id={self.task_id}, "
                    f"expected={total_frames}(source={vm.get('frame_count_source','unknown')}), "
                    f"actual_read={actual_read}, processed={processed_count}, "
                    f"ratio={completion_ratio:.4f}, read_failures={read_failures}, "
                    f"opencv_count={vm.get('opencv_frame_count',0)}, "
                    f"ffprobe_nb={vm.get('ffprobe_nb_frames',-1)}"
                )
            else:
                self._early_eof_info = None

            final_stats = await self.detection_engine.get_stats() if self.detection_engine else None
            total_elapsed = time.time() - process_start_time
            self.progress_mgr.update_progress(
                task_id=self.task_id,
                stage=TaskStage.ALGORITHM_PROCESSING,
                stage_progress=round(min(100.0, completion_ratio * 100.0), 2) if total_frames > 0 else 100.0,
                overall_progress=100.0,
                processed_frames=processed_count,
                message=f"算法处理完成: {processed_count}/{total_frames}帧",
            )
            logger.info(
                f"[HistoryOptimizedPipeline] 完成: expected={total_frames}, actual_read={actual_read}, "
                f"processed={processed_count}, elapsed={total_elapsed:.1f}s, "
                f"FPS={processed_count / total_elapsed if total_elapsed > 0 else 0:.1f}, "
                f"read_failures={read_failures}, output={self.output_video_path or ''}"
            )
            gc.collect()
            self.memory_monitor.log_memory_usage("优化流水线处理完成")
            return final_stats
            
        except Exception as e:
            logger.error(f"处理视频失败: {e}", exc_info=True)
            return None
    
    async def _generate_output_video(self) -> Optional[str]:
        """
        生成最终输出视频URL(已在_process_video中生成)
        
        Returns:
            输出视频URL
        """
        try:
            if not self.output_video_path or not self.output_video_path.exists():
                logger.warning("输出视频不存在")
                return None
            
            # 生成访问URL
            video_url = build_video_url(self.output_video_path.name)
            logger.info(f"视频输出成功: {self.output_video_path}, URL={video_url}")
            
            return video_url
            
        except Exception as e:
            logger.error(f"生成视频URL失败: {e}", exc_info=True)
            return None
    
    async def _send_callback(
        self,
        count_actual: int,
        video_url: str,
        img_urls: Optional[List[str]] = None,
        error_message: Optional[str] = None,
    ):
        try:
            platform_task_id = _normalize_platform_task_id(self.task_id)
            if platform_task_id is None:
                logger.info(f"跳过历史任务完成回调: task_id={self.task_id} 不是数字平台任务ID")
                return

            callback_url = (
                settings.CALLBACK_URL_ONLINE 
                if settings.CALLBACK_ENV == "online" 
                else settings.CALLBACK_URL_BETA
            )
            
            callback_data = {
                "taskId": platform_task_id,
                "countActual": count_actual,
                "status": 8 if error_message else None,
                "videoUrl": video_url,
                "imgUrls": img_urls or [],
                "error": error_message,
            }
            
            logger.info(f"发送回调: URL={callback_url}, data={callback_data}")
            
            # 发送HTTP POST请求
            async with httpx.AsyncClient(timeout=30.0) as client:
                response = await client.post(
                    callback_url,
                    json=callback_data,
                    headers={"Content-Type": "application/json"}
                )
                
                if response.status_code == 200:
                    result = response.json()
                    if result.get("code") == 200:
                        logger.info(f"回调成功: {result.get('msg')}")
                    else:
                        logger.warning(f"回调失败: code={result.get('code')}, msg={result.get('msg')}")
                else:
                    logger.error(f"回调请求失败: status_code={response.status_code}")
        
        except Exception as e:
            logger.error(f"发送回调失败: {e}", exc_info=True)
    
    async def _save_abnormal_frames(self) -> List[str]:
        """
        保存异常帧到文件
        
        Returns:
            List[str]: 异常帧URL列表
        """
        if not self.abnormal_frames:
            return []
        
        try:
            # 创建异常图片输出目录
            abnormal_dir = Path(settings.VIDEO_OUTPUT_DIR) / "abnormal_frames"
            abnormal_dir.mkdir(parents=True, exist_ok=True)
            
            img_urls = []
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            
            for idx, (frame, ocr_text) in enumerate(self.abnormal_frames):
                # 生成文件名
                filename = f"{self.task_id}_{timestamp}_abnormal_{idx+1}.jpg"
                img_path = abnormal_dir / filename
                
                # 保存图片(压缩质量85)
                cv2.imwrite(str(img_path), frame, [cv2.IMWRITE_JPEG_QUALITY, 85])
                
                img_url = build_abnormal_frame_url(filename)
                img_urls.append(img_url)
                
                logger.info(f"保存异常帧: {filename}, OCR={ocr_text}")
            
            logger.info(f"异常帧保存完成: 共{len(img_urls)}张")
            return img_urls
        
        except Exception as e:
            logger.error(f"保存异常帧失败: {e}", exc_info=True)
            return []
    
    def _cleanup_temp_files(self):
        """清理临时文件"""
        try:
            if self.temp_video_path and self.temp_video_path.exists() and self._temp_video_owned:
                self.temp_video_path.unlink()
                logger.info(f"临时文件已删除: {self.temp_video_path}")
        except Exception as e:
            logger.error(f"清理临时文件失败: {e}")
    
    async def emergency_stop(self):
        """
        紧急停止处理
        
        当系统内存超过危险阈值时被调用
        """
        logger.critical(f"🚨 历史视频处理紧急停止: task_id={self.task_id}")
        
        self.is_emergency_stopped = True
        
        # 清理检测引擎
        if self.detection_engine:
            try:
                await self.detection_engine.cleanup()
            except Exception as exc:
                logger.debug(f"历史任务紧急停止清理检测引擎失败: task_id={self.task_id}, error={exc}")
        
        # 取消注册回调
        emergency_guard = get_emergency_guard()
        emergency_guard.unregister_cleanup_callback(f"history_video_{self.task_id}")
        
        logger.critical(f"✅ 历史视频处理已紧急停止: task_id={self.task_id}")
