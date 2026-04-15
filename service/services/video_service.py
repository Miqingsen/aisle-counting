# -*- coding: utf-8 -*-
"""
视频处理服务
提供视频流处理的业务逻辑
"""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

import asyncio
import cv2
import json
import numpy as np
import httpx
import subprocess
import tempfile
import gc
import time
from contextlib import suppress
from typing import Optional, Tuple, Dict, Any, List
from datetime import datetime
from pathlib import Path

from service.core.logger import get_logger
from service.core.exceptions import VideoStreamException
from service.core.stream_decoder import StreamDecoder
from service.core.config import Settings
from service.schemas.video import CountingStats
from service.schemas.progress import TaskType, TaskStatus
from service.engine.detection_engine import DetectionEngine
from service.utils.memory_monitor import get_memory_monitor
from service.utils.progress_manager import get_progress_manager

logger = get_logger("video_service")
settings = Settings()


class VideoProcessingService:
    """视频处理服务类"""
    
    def __init__(self, stream_id: str):
        """
        初始化视频处理服务
        
        Args:
            stream_id: 视频流ID
        
        Note:
            taskId直接使用stream_id的值
        """
        self.stream_id = stream_id
        self.task_id = stream_id  # taskId默认使用stream_id
        self.is_running = False
        self.frame_count = 0
        self.detection_engine: Optional[DetectionEngine] = None
        self.stream_decoder = StreamDecoder()  # 初始化流解码器
        
        # 视频保存相关
        self.frames: List[np.ndarray] = []  # 保存处理后的帧
        self.video_writer: Optional[cv2.VideoWriter] = None
        self.video_path: Optional[Path] = None
        self.fps: float = 25.0  # 默认帧率(调整为25fps以匹配海康威视设备)
        
        # 内存优化相关
        self.max_frames = settings.MAX_FRAMES_IN_MEMORY
        self.segment_duration = settings.VIDEO_SEGMENT_DURATION
        self.segment_count = 0
        self.video_urls: List[str] = []  # 保存所有生成的视频片段URL
        self.last_cleanup_time = datetime.now()
        
        # 帧率和质量监控(用于分析输入视频特征)
        self.frame_receive_times: List[float] = []  # 记录帧接收时间
        self.first_frame_time: Optional[float] = None
        self.input_frame_sizes: List[int] = []  # 记录输入帧大小
        self.input_frame_resolutions: List[Tuple[int, int]] = []  # 记录输入帧分辨率
        self.last_frame_profile: Dict[str, Any] = {}
        
        # 后台任务追踪
        self.background_tasks: List[asyncio.Task] = []
        
        # 内存监控
        self.memory_monitor = get_memory_monitor()
        
        # 异常帧保存
        self.abnormal_frames: List[Tuple[np.ndarray, str]] = []  # (帧, OCR时间戳)
        self.max_abnormal_frames = 10  # 最多保存10张异常帧
        self.abnormal_frame_interval = 2.0  # 异常帧保存间隔(秒)
        self.last_abnormal_frame_time: Optional[float] = None  # 上次保存异常帧的时间
        self._stop_called = False
        self._emergency_stop_called = False
        
        # 进度管理
        self.progress_mgr = get_progress_manager()
        
        logger.info(f"初始化视频处理服务: stream_id={stream_id}, max_frames={self.max_frames}")
        self.memory_monitor.log_memory_usage("初始化完成")
    
    async def start(self, config: Optional[Dict[str, Any]] = None):
        """
        启动视频处理服务
        
        Args:
            config: 自定义配置
        """
        try:
            logger.info(f"启动视频处理服务: stream_id={self.stream_id}, task_id={self.task_id}")
            
            # 创建进度记录
            self.progress_mgr.create_task(
                task_id=self.task_id,
                task_type=TaskType.REALTIME
            )
            
            # 初始化检测引擎(传入task_id)
            self.detection_engine = DetectionEngine(config, task_id=self.task_id)
            await self.detection_engine.initialize()
            
            # 准备视频输出目录
            video_output_dir = Path(settings.VIDEO_OUTPUT_DIR)
            video_output_dir.mkdir(parents=True, exist_ok=True)
            
            # 生成视频文件路径
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            video_filename = f"{self.stream_id}_{timestamp}.mp4"
            self.video_path = video_output_dir / video_filename
            
            # 清空帧列表
            self.frames = []
            self.video_urls = []
            self.segment_count = 0
            self.last_cleanup_time = datetime.now()
            self._stop_called = False
            self._emergency_stop_called = False
            self.last_frame_profile = {}
            
            self.is_running = True
            self.frame_count = 0
            
            # 更新进度为处理中
            self.progress_mgr.update_progress(
                task_id=self.task_id,
                processed_frames=0,
                status=TaskStatus.PROCESSING,
                message="实时视频处理中"
            )
            
            logger.info(f"视频处理服务启动成功: stream_id={self.stream_id}, video_path={self.video_path}")
        
        except Exception as e:
            logger.error(f"启动视频处理服务失败: {e}", exc_info=True)
            # 标记任务失败
            self.progress_mgr.fail_task(
                task_id=self.task_id,
                message=f"启动失败: {str(e)}"
            )
            raise VideoStreamException(f"启动服务失败: {str(e)}")
    
    async def stop(self):
        """停止视频处理服务"""
        # 防止重复调用
        if self._stop_called:
            logger.info(f"stop已经被调用过,跳过重复执行: stream_id={self.stream_id}")
            return
        
        self._stop_called = True
        
        try:
            logger.info(f"停止视频处理服务: stream_id={self.stream_id}")
            
            self.is_running = False
            
            # 等待所有后台任务完成
            if self.background_tasks:
                pending_tasks = [t for t in self.background_tasks if not t.done()]
                if pending_tasks:
                    logger.info(f"等待{len(pending_tasks)}个后台分段任务完成...")
                    await asyncio.gather(*pending_tasks, return_exceptions=True)
                    logger.info("所有后台任务已完成")
            
            # 📊 输出完整的输入视频统计
            if len(self.frame_receive_times) >= 2:
                self._log_final_input_stats()
            
            # 获取最终统计数据
            final_stats = None
            if self.detection_engine:
                final_stats = await self.detection_engine.get_stats()
                await self.detection_engine.cleanup()
            
            # 生成最终视频（包含剩余帧和合并）
            video_url = await self._generate_video()
            
            # 保存异常帧
            img_urls = await self._save_abnormal_frames()
            
            # 调用回调接口（使用stream_id作为taskId）
            if video_url:
                await self._send_callback(
                    task_id=self.stream_id,  # 直接使用stream_id作为taskId
                    count_actual=final_stats.net_count if final_stats else 0,
                    video_url=video_url,
                    img_urls=img_urls
                )
                
                # 标记任务完成
                self.progress_mgr.complete_task(
                    task_id=self.task_id,
                    message=f"处理完成,共{self.frame_count}帧"
                )
            else:
                # 视频生成失败
                self.progress_mgr.fail_task(
                    task_id=self.task_id,
                    message="视频生成失败"
                )
            
            logger.info(f"视频处理服务已停止: stream_id={self.stream_id}")
        
        except Exception as e:
            logger.error(f"停止视频处理服务失败: {e}", exc_info=True)
            # 标记任务失败
            self.progress_mgr.fail_task(
                task_id=self.task_id,
                message=f"停止失败: {str(e)}"
            )

    async def emergency_stop(self):
        """紧急停止: 快速释放内存,跳过视频生成与回调"""
        if self._emergency_stop_called:
            logger.info(f"emergency_stop已经被调用过,跳过重复执行: stream_id={self.stream_id}")
            return

        self._emergency_stop_called = True
        self._stop_called = True

        logger.critical(f"🚨 实时视频流紧急停止: stream_id={self.stream_id}")
        self.is_running = False

        pending_tasks = [task for task in self.background_tasks if not task.done()]
        if pending_tasks:
            logger.warning(f"取消后台分段任务: {len(pending_tasks)}个")
            for task in pending_tasks:
                task.cancel()
            with suppress(Exception):
                await asyncio.gather(*pending_tasks, return_exceptions=True)

        if self.frames:
            logger.warning(f"清空实时帧缓存: {len(self.frames)}帧")
            self.frames.clear()

        if self.abnormal_frames:
            logger.warning(f"清空异常帧缓存: {len(self.abnormal_frames)}帧")
            self.abnormal_frames.clear()

        self.video_urls.clear()
        self.background_tasks.clear()

        if self.detection_engine:
            with suppress(Exception):
                await self.detection_engine.cleanup()
            self.detection_engine = None

        self.progress_mgr.fail_task(
            task_id=self.task_id,
            message="系统内存超过安全阈值,任务被紧急停止"
        )

        self.memory_monitor.force_gc()
        self.memory_monitor.log_memory_usage("紧急停止后")
        logger.critical(f"✅ 实时视频流已紧急停止: stream_id={self.stream_id}")
    
    async def process_frame(
        self,
        frame_data: bytes,
        receive_timestamp: Optional[float] = None
    ) -> Tuple[Optional[bytes], Optional[CountingStats]]:
        """
        处理视频帧
        
        Args:
            frame_data: 视频帧数据（字节流）
        
        Returns:
            处理后的视频帧字节流和统计信息
        """
        if not self.is_running or not self.detection_engine:
            logger.warning("服务未启动或检测引擎未初始化")
            return None, None
        
        try:
            t_frame_start = time.perf_counter()

            # 紧急内存保护：如果帧列表异常大，强制清理
            if len(self.frames) > self.max_frames * 1.5:
                logger.error(f"帧列表异常大({len(self.frames)})，强制清空！")
                self.memory_monitor.log_memory_usage("强制清空前")
                self.frames.clear()
                gc.collect()
                self.memory_monitor.log_memory_usage("强制清空后")
            
            # 将字节流转换为numpy数组
            t_decode_start = time.perf_counter()
            frame = self._decode_frame(frame_data)
            decode_ms = (time.perf_counter() - t_decode_start) * 1000
            if frame is None:
                logger.warning("帧解码失败")
                return None, None
            
            # 📊 监控输入帧特征(所有帧)
            current_time = receive_timestamp if receive_timestamp else time.time()
            
            # 记录接收时间
            if self.first_frame_time is None:
                self.first_frame_time = current_time
            self.frame_receive_times.append(current_time - self.first_frame_time)
            
            # 记录帧大小(前1000帧)
            if len(self.input_frame_sizes) < 1000:
                self.input_frame_sizes.append(len(frame_data))
            
            # 记录分辨率(只记录第一帧)
            if not self.input_frame_resolutions:
                height, width = frame.shape[:2]
                self.input_frame_resolutions.append((width, height))
            
            # 每50帧输出一次统计
            if self.frame_count > 0 and (self.frame_count + 1) % 50 == 0:
                self._log_input_stats()
            
            # 使用检测引擎处理帧
            processed_frame, stats = await self.detection_engine.process_frame(frame)
            detector_profile = self.detection_engine.get_last_profile()
            
            # 检查遮挡并保存异常帧(带检测框的处理后帧,更便于分析)
            if self.detection_engine.get_occlusion_status():
                # 时间间隔过滤:避免连续遮挡时保存大量重复帧
                should_save = False
                if len(self.abnormal_frames) < self.max_abnormal_frames:
                    if self.last_abnormal_frame_time is None:
                        should_save = True
                    else:
                        time_since_last = current_time - self.last_abnormal_frame_time
                        if time_since_last >= self.abnormal_frame_interval:
                            should_save = True
                
                if should_save:
                    ocr_text = f"frame_{self.frame_count}"
                    self.abnormal_frames.append((processed_frame.copy(), ocr_text))
                    self.last_abnormal_frame_time = current_time
                    logger.info(f"保存异常帧(带检测框): 第{self.frame_count}帧, 当前异常帧数={len(self.abnormal_frames)}")
            
            # 更新帧计数
            self.frame_count += 1
            stats.frame_count = self.frame_count
            
            # 实时更新进度(每帧都更新,确保stats发送时进度是最新的)
            self.progress_mgr.update_progress(
                task_id=self.task_id,
                processed_frames=self.frame_count,
                message=f"已处理{self.frame_count}帧"
            )
            
            # 内存保护：检查帧数是否超过限制（提前检查，避免append后才检查）
            if len(self.frames) >= self.max_frames:
                logger.warning(f"帧数已达到上限({self.max_frames})，跳过此帧保存")
                self.memory_monitor.log_memory_usage(f"达到帧数上限_当前{len(self.frames)}帧")
                t_encode_start = time.perf_counter()
                encoded_frame = self._encode_frame(processed_frame)
                encode_ms = (time.perf_counter() - t_encode_start) * 1000
                self._update_last_frame_profile(
                    frame_data_size=len(frame_data),
                    encoded_frame_size=len(encoded_frame) if encoded_frame else 0,
                    decode_ms=decode_ms,
                    encode_ms=encode_ms,
                    detector_profile=detector_profile,
                    total_ms_without_send=(time.perf_counter() - t_frame_start) * 1000,
                )
                return encoded_frame, stats
            
            # 保存处理后的帧（用于后续生成视频）
            self.frames.append(processed_frame.copy())
            
            # 内存保护：检查帧数是否超过限制
            if len(self.frames) >= self.max_frames:
                logger.warning(f"帧数达到上限({self.max_frames})，触发后台分段生成")
                
                # 关键：直接交换引用，几乎零开销
                frames_to_save = self.frames  # 旧列表交给后台
                self.frames = []              # 主进程立即用新列表
                
                # 创建独立的后台任务，完全并行
                task = asyncio.create_task(
                    self._generate_segment_video_background(frames_to_save)
                )
                self.background_tasks.append(task)  # 追踪任务
                
                logger.info(f"✓ 分段生成已提交后台(帧数={len(frames_to_save)})，主进程继续")
                logger.info(f"✓ 后台任务数: {len([t for t in self.background_tasks if not t.done()])}")
            
            # 将处理后的帧编码为字节流
            t_encode_start = time.perf_counter()
            encoded_frame = self._encode_frame(processed_frame)
            encode_ms = (time.perf_counter() - t_encode_start) * 1000
            self._update_last_frame_profile(
                frame_data_size=len(frame_data),
                encoded_frame_size=len(encoded_frame) if encoded_frame else 0,
                decode_ms=decode_ms,
                encode_ms=encode_ms,
                detector_profile=detector_profile,
                total_ms_without_send=(time.perf_counter() - t_frame_start) * 1000,
            )
            
            return encoded_frame, stats
        
        except Exception as e:
            logger.error(f"处理视频帧失败: {e}", exc_info=True)
            raise VideoStreamException(f"处理视频帧失败: {str(e)}")
    
    async def get_stats(self) -> Optional[CountingStats]:
        """
        获取当前统计信息
        
        Returns:
            统计信息
        """
        if not self.detection_engine:
            return None
        
        return await self.detection_engine.get_stats()
    
    def _update_last_frame_profile(
        self,
        frame_data_size: int,
        encoded_frame_size: int,
        decode_ms: float,
        encode_ms: float,
        detector_profile: Dict[str, Any],
        total_ms_without_send: float,
    ) -> None:
        """记录最近一帧的性能剖析，供 WebSocket 层补充 send_ms 后统一输出。"""
        self.last_frame_profile = {
            "frame_input_bytes": frame_data_size,
            "frame_output_bytes": encoded_frame_size,
            "decode_ms": float(decode_ms),
            "crop_ms": float(detector_profile.get("crop_ms", 0.0)),
            "pre_ms": float(detector_profile.get("pre_ms", 0.0)),
            "infer_ms": float(detector_profile.get("onnx_ms", 0.0)),
            "det_post_ms": float(detector_profile.get("det_post_ms", 0.0)),
            "filter_ms": float(detector_profile.get("filter_ms", 0.0)),
            "track_ms": float(detector_profile.get("track_ms", 0.0)),
            "draw_ms": float(detector_profile.get("draw_ms", 0.0)),
            "ocr_ms": float(detector_profile.get("ocr_ms", 0.0)),
            "engine_total_ms": float(detector_profile.get("infer_draw_ms", 0.0)),
            "encode_ms": float(encode_ms),
            "total_ms_without_send": float(total_ms_without_send),
            "detector_name": detector_profile.get("detector_name", "unknown"),
            "used_1280": bool(detector_profile.get("used_1280", False)),
        }

    def get_last_frame_profile(self) -> Dict[str, Any]:
        """获取最近一帧的性能剖析。"""
        return self.last_frame_profile.copy()
    
    def _log_input_stats(self):
        """输出输入视频帧的统计信息"""
        try:
            if len(self.frame_receive_times) < 2:
                return
            
            # 计算实际接收帧率
            elapsed = self.frame_receive_times[-1] - self.frame_receive_times[0]
            frame_count = len(self.frame_receive_times)
            actual_fps = (frame_count - 1) / elapsed if elapsed > 0 else 0
            
            # 计算帧间隔统计
            intervals = [
                self.frame_receive_times[i+1] - self.frame_receive_times[i]
                for i in range(len(self.frame_receive_times)-1)
            ]
            avg_interval = np.mean(intervals) if intervals else 0
            std_interval = np.std(intervals) if intervals else 0
            
            # 帧大小统计
            avg_size = np.mean(self.input_frame_sizes) if self.input_frame_sizes else 0
            
            # 分辨率统计
            resolution = self.input_frame_resolutions[0] if self.input_frame_resolutions else (0, 0)
            
            logger.info("=" * 60)
            logger.info(f"📊 输入视频帧统计 (前{frame_count}帧)")
            logger.info(f"  实际接收帧率: {actual_fps:.2f} fps")
            logger.info(f"  平均帧间隔: {avg_interval*1000:.2f} ms")
            logger.info(f"  帧间隔标准差: {std_interval*1000:.2f} ms")
            logger.info(f"  间隔稳定性: {'✅ 稳定' if std_interval < 0.05 else '⚠️ 波动较大'}")
            logger.info(f"  分辨率: {resolution[0]}x{resolution[1]}")
            logger.info(f"  平均帧大小: {avg_size/1024:.2f} KB")
            logger.info(f"  估算码率: {(avg_size * actual_fps * 8 / 1024 / 1024):.2f} Mbps")
            logger.info("=" * 60)
        except Exception as e:
            logger.warning(f"输出输入帧统计失败: {e}")
    
    def _log_final_input_stats(self):
        """在stop时输出完整的输入视频统计"""
        try:
            if len(self.frame_receive_times) < 2:
                return
            
            # 计算实际接收帧率
            total_elapsed = self.frame_receive_times[-1] - self.frame_receive_times[0]
            total_frames = len(self.frame_receive_times)
            actual_fps = (total_frames - 1) / total_elapsed if total_elapsed > 0 else 0
            
            # 帧间隔统计
            intervals = [
                self.frame_receive_times[i+1] - self.frame_receive_times[i]
                for i in range(len(self.frame_receive_times)-1)
            ]
            avg_interval = np.mean(intervals) if intervals else 0
            min_interval = np.min(intervals) if intervals else 0
            max_interval = np.max(intervals) if intervals else 0
            std_interval = np.std(intervals) if intervals else 0
            
            # 帧大小统计
            avg_size = np.mean(self.input_frame_sizes) if self.input_frame_sizes else 0
            min_size = np.min(self.input_frame_sizes) if self.input_frame_sizes else 0
            max_size = np.max(self.input_frame_sizes) if self.input_frame_sizes else 0
            
            # 分辨率
            resolution = self.input_frame_resolutions[0] if self.input_frame_resolutions else (0, 0)
            
            logger.info("\n" + "=" * 80)
            logger.info("📊 【输入视频完整分析报告】")
            logger.info("=" * 80)
            logger.info(f"📹 基本信息:")
            logger.info(f"  Stream ID: {self.stream_id}")
            logger.info(f"  总接收帧数: {self.frame_count}")
            logger.info(f"  监控采样帧数: {total_frames}")
            logger.info(f"  分辨率: {resolution[0]}x{resolution[1]}")
            logger.info(f"  总时长: {total_elapsed:.2f} 秒")
            logger.info("")
            logger.info(f"⏱️  帧率分析:")
            logger.info(f"  实际接收帧率: {actual_fps:.2f} fps")
            logger.info(f"  输出视频帧率: {self.fps:.2f} fps")
            if abs(actual_fps - self.fps) > 1.0:
                logger.warning(f"  ⚠️ 输入输出帧率不匹配! 视频播放速度将是 {self.fps/actual_fps:.2f}x")
            else:
                logger.info(f"  ✅ 输入输出帧率匹配")
            logger.info("")
            logger.info(f"📊 帧间隔分析:")
            logger.info(f"  平均间隔: {avg_interval*1000:.2f} ms")
            logger.info(f"  最小间隔: {min_interval*1000:.2f} ms")
            logger.info(f"  最大间隔: {max_interval*1000:.2f} ms")
            logger.info(f"  标准差: {std_interval*1000:.2f} ms")
            logger.info(f"  稳定性评估: {'✅ 非常稳定' if std_interval < 0.02 else '✅ 稳定' if std_interval < 0.05 else '⚠️ 波动较大'}")
            logger.info("")
            logger.info(f"💾 数据大小:")
            logger.info(f"  平均每帧: {avg_size/1024:.2f} KB")
            logger.info(f"  最小帧: {min_size/1024:.2f} KB")
            logger.info(f"  最大帧: {max_size/1024:.2f} KB")
            logger.info(f"  估算码率: {(avg_size * actual_fps * 8 / 1024 / 1024):.2f} Mbps")
            logger.info("=" * 80 + "\n")
        except Exception as e:
            logger.warning(f"输出最终输入帧统计失败: {e}")
    
    async def cleanup(self):
        """清理资源"""
        await self.stop()
        # 重置解码器
        if self.stream_decoder:
            self.stream_decoder.reset()
    
    def _decode_frame(self, frame_data: bytes) -> Optional[np.ndarray]:
        """
        解码视频帧（支持JPEG/PNG和H.264/H.265裸码流）
        
        Args:
            frame_data: 视频帧字节流
        
        Returns:
            numpy数组格式的图像
        """
        try:
            # 使用StreamDecoder进行解码
            frame = self.stream_decoder.decode_frame(frame_data)
            
            if frame is None:
                logger.warning("帧解码失败")
            
            return frame
        
        except Exception as e:
            logger.error(f"解码视频帧异常: {e}")
            return None
    
    def _encode_frame(self, frame: np.ndarray) -> Optional[bytes]:
        """
        编码视频帧
        
        Args:
            frame: numpy数组格式的图像
        
        Returns:
            视频帧字节流
        """
        try:
            # 编码图像为JPEG格式
            success, buffer = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, settings.REALTIME_JPEG_QUALITY])
            
            if not success:
                logger.error("编码视频帧失败")
                return None
            
            # 转换为字节流
            return buffer.tobytes()
        
        except Exception as e:
            logger.error(f"编码视频帧失败: {e}")
            return None
    
    async def _generate_video(self) -> Optional[str]:
        """
        生成最终视频文件（使用ffmpeg生成H.264视频）
        
        Returns:
            视频访问URL（如果有多个分段，自动合并为一个完整视频）
        """
        try:
            # 如果还有未生成的帧，先生成最后一个分段
            if self.frames:
                await self._generate_segment_video()
            
            # 如果没有生成任何视频
            if not self.video_urls:
                logger.warning("没有生成任何视频文件")
                return None
            
            # 如果只有一个分段，直接返回
            if len(self.video_urls) == 1:
                logger.info(f"单个视频文件: {self.video_urls[0]}")
                return self.video_urls[0]
            
            # 如果有多个分段，合并为一个完整视频
            logger.info(f"检测到{len(self.video_urls)}个视频分段，开始合并...")
            merged_video_url = await self._merge_video_segments()
            
            if merged_video_url:
                logger.info(f"视频合并成功: {merged_video_url}")
                return merged_video_url
            else:
                # 合并失败，返回第一个分段
                logger.warning("视频合并失败，返回第一个分段")
                return self.video_urls[0]
        
        except Exception as e:
            logger.error(f"生成视频失败: {e}", exc_info=True)
            return None
    
    async def _generate_segment_video(self) -> Optional[str]:
        """
        生成视频分段文件
        
        Returns:
            视频访问URL
        """
        return await self._generate_segment_video_background(self.frames)
    
    def _write_video_sync(self, frames: List[np.ndarray], temp_path: Path, fps: float) -> bool:
        """
        同步写入视频（用于在线程中执行,避免GIL阻塞主线程）
        
        Args:
            frames: 帧列表
            temp_path: 临时视频路径
            fps: 帧率
            
        Returns:
            bool: 是否成功
        """
        try:
            height, width = frames[0].shape[:2]
            fourcc = cv2.VideoWriter_fourcc(*'mp4v')
            video_writer = cv2.VideoWriter(
                str(temp_path),
                fourcc,
                fps,
                (width, height)
            )
            
            if not video_writer.isOpened():
                logger.error("无法创建临时视频写入器")
                return False
            
            # 写入所有帧
            for frame in frames:
                video_writer.write(frame)
            
            video_writer.release()
            return True
        except Exception as e:
            logger.error(f"同步写入视频失败: {e}")
            return False
    
    async def _generate_segment_video_background(self, frames: List[np.ndarray]) -> Optional[str]:
        """
        后台生成视频分段文件
        
        Args:
            frames: 要保存的帧列表
        
        Returns:
            视频访问URL
        """
        try:
            if not frames:
                logger.warning("没有帧数据，跳过分段视频生成")
                return None
            
            # 生成分段文件名
            self.segment_count += 1
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            video_filename = f"{self.stream_id}_{timestamp}_seg{self.segment_count}.mp4"
            segment_video_path = Path(settings.VIDEO_OUTPUT_DIR) / video_filename
            
            logger.info(f"开始生成分段视频: 帧数={len(frames)}, 路径={segment_video_path}")
            
            temp_path = segment_video_path.with_suffix('.temp.mp4')
            
            # 【关键优化】使用 asyncio.to_thread 将同步的 CV2 写入放到线程池
            # 这样不会阻塞主事件循环(避免GIL长时间占用)
            success = await asyncio.to_thread(
                self._write_video_sync, frames, temp_path, self.fps
            )
            
            if not success:
                return None
            
            logger.info("临时分段视频写入完成")
            
            # 立即清理frames以释放内存（在ffmpeg之前）
            # GC也放到线程中执行,避免阻塞主线程
            frames_count = len(frames)
            del frames
            await asyncio.to_thread(gc.collect)
            logger.info(f"视频写入后立即清理：释放了{frames_count}帧，已触发GC")
            
            # 使用ffmpeg转换为H.264格式
            success = await self._convert_to_h264(temp_path, segment_video_path)
            
            # 删除临时文件
            try:
                temp_path.unlink()
            except:
                pass
            
            if not success:
                logger.error("分段视频转换为H.264失败")
                return None
            
            # 生成访问URL
            video_url = f"{settings.VIDEO_BASE_URL}/{segment_video_path.name}"
            self.video_urls.append(video_url)
            
            logger.info(f"分段视频生成成功: {segment_video_path}, URL={video_url}")
            
            return video_url
        
        except Exception as e:
            logger.error(f"生成分段视频失败: {e}", exc_info=True)
            # 异常时也要清理内存
            try:
                if 'frames' in locals():
                    del frames
                await asyncio.to_thread(gc.collect)
                logger.warning("异常处理：已清理内存")
            except:
                pass
            return None
    
    async def _convert_to_h264(self, input_path: Path, output_path: Path) -> bool:
        """
        使用ffmpeg将视频转换为H.264格式
        
        Args:
            input_path: 输入视频路径
            output_path: 输出视频路径
        
        Returns:
            是否成功
        """
        try:
            logger.info(f"使用ffmpeg转换为H.264: {input_path} -> {output_path}")
            
            # 构造ffmpeg命令(Web播放优化)
            cmd = [
                'ffmpeg',
                '-i', str(input_path),
                '-c:v', 'libx264',
                '-preset', 'medium',
                '-crf', '25',
                '-movflags', '+faststart',  # moov box前置,支持流式播放
                '-pix_fmt', 'yuv420p',
                '-y',
                str(output_path)
            ]
            
            # 执行ffmpeg命令
            process = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE
            )
            
            stdout, stderr = await process.communicate()
            
            if process.returncode == 0:
                logger.info("H.264转换成功")
                return True
            else:
                logger.error(f"ffmpeg转换失败: {stderr.decode()}")
                return False
        
        except FileNotFoundError:
            logger.error("ffmpeg未安装，无法转换为H.264")
            # 如果ffmpeg不可用，直接重命名临时文件
            try:
                input_path.rename(output_path)
                logger.warning("ffmpeg不可用，使用mp4v格式")
                return True
            except Exception as e:
                logger.error(f"重命名临时文件失败: {e}")
                return False
        
        except Exception as e:
            logger.error(f"H.264转换异常: {e}", exc_info=True)
            return False
    
    async def _merge_video_segments(self) -> Optional[str]:
        """
        合并多个视频分段为一个完整视频
        采用批量合并策略,支持大量分段(与历史点数一致)
        
        Returns:
            合并后的视频URL
        """
        try:
            if len(self.video_urls) <= 1:
                return self.video_urls[0] if self.video_urls else None
            
            # 生成合并后的视频文件名
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            merged_filename = f"{self.stream_id}_{timestamp}_merged.mp4"
            merged_path = (Path(settings.VIDEO_OUTPUT_DIR) / merged_filename).resolve().absolute()
            
            # 提取所有分段的本地路径
            segment_paths = []
            for video_url in self.video_urls:
                filename = video_url.split('/')[-1]
                video_path = Path(settings.VIDEO_OUTPUT_DIR) / filename
                segment_paths.append(str(video_path.resolve().absolute()))
            
            logger.info(f"开始合并{len(segment_paths)}个视频分段...")
            
            # 如果分段数量较少(≤50),直接合并
            if len(segment_paths) <= 50:
                success = await self._merge_videos_direct(segment_paths, merged_path)
            else:
                # 分段数量过多,分批合并(避免ffmpeg文件句柄限制)
                logger.info(f"分段数量过多({len(segment_paths)}个),采用分批合并策略")
                success = await self._merge_videos_batch(segment_paths, merged_path)
            
            if success and merged_path.exists():
                logger.info(f"视频合并成功: {merged_path}")
                
                # 构建访问URL
                video_url = f"{settings.VIDEO_BASE_URL}/{merged_filename}"
                return video_url
            else:
                logger.error("视频合并失败")
                return None
        
        except Exception as e:
            logger.error(f"合并视频分段失败: {e}", exc_info=True)
            return None
    
    async def _merge_videos_direct(self, segment_paths: List[str], output_path: Path) -> bool:
        """
        直接合并视频分段(适用于分段数量≤50)
        
        Args:
            segment_paths: 分段视频绝对路径列表  
            output_path: 输出视频路径
        
        Returns:
            是否成功
        """
        filelist_path = output_path.with_suffix('.txt')
        
        try:
            # 写入文件列表
            with open(filelist_path, 'w', encoding='utf-8') as f:
                for segment_path in segment_paths:
                    f.write(f"file '{segment_path}'\n")
            
            # 使用ffmpeg合并
            cmd = [
                'ffmpeg', '-f', 'concat', '-safe', '0',
                '-i', str(filelist_path),
                '-c', 'copy',  # 直接复制流,不重编码
                '-y', str(output_path)
            ]
            
            process = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE
            )
            
            stdout, stderr = await process.communicate()
            
            # 清理临时文件
            try:
                filelist_path.unlink()
            except:
                pass
            
            if process.returncode == 0:
                logger.info(f"视频直接合并成功: {output_path}")
                return True
            else:
                logger.error(f"ffmpeg合并失败: {stderr.decode()}")
                return False
        
        except Exception as e:
            logger.error(f"直接合并失败: {e}", exc_info=True)
            return False
    
    async def _merge_videos_batch(self, segment_paths: List[str], output_path: Path) -> bool:
        """
        分批合并视频分段(适用于分段数量>50)
        
        Args:
            segment_paths: 分段视频绝对路径列表
            output_path: 输出视频路径
        
        Returns:
            是否成功
        """
        try:
            batch_size = 50
            intermediate_files = []
            
            # 第一阶段: 分批合并为中间文件
            for i in range(0, len(segment_paths), batch_size):
                batch = segment_paths[i:i + batch_size]
                batch_num = i // batch_size + 1
                
                intermediate_path = output_path.with_name(
                    f"{output_path.stem}_batch{batch_num}{output_path.suffix}"
                )
                
                logger.info(f"合并批次 {batch_num}: {len(batch)}个文件 -> {intermediate_path.name}")
                
                success = await self._merge_videos_direct(batch, intermediate_path)
                if success:
                    # 确保使用绝对路径,避免路径重复
                    intermediate_files.append(str(intermediate_path.resolve().absolute()))
                else:
                    logger.error(f"批次{batch_num}合并失败")
                    # 清理已生成的中间文件
                    for f in intermediate_files:
                        try:
                            Path(f).unlink()
                        except:
                            pass
                    return False
            
            # 第二阶段: 合并所有中间文件为最终文件
            logger.info(f"合并{len(intermediate_files)}个中间文件为最终视频...")
            success = await self._merge_videos_direct(intermediate_files, output_path)
            
            # 清理中间文件
            for f in intermediate_files:
                try:
                    Path(f).unlink()
                    logger.debug(f"删除中间文件: {f}")
                except Exception as e:
                    logger.warning(f"删除中间文件失败: {e}")
            
            return success
        
        except Exception as e:
            logger.error(f"分批合并失败: {e}", exc_info=True)
            return False
    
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
                filename = f"{self.stream_id}_{timestamp}_abnormal_{idx+1}.jpg"
                img_path = abnormal_dir / filename
                
                # 保存图片(压缩质量85)
                cv2.imwrite(str(img_path), frame, [cv2.IMWRITE_JPEG_QUALITY, 85])
                
                # 生成URL(使用公网地址)
                base_url = f"http://{settings.PUBLIC_HOST}:{settings.PORT}"
                img_url = f"{base_url}/videos/abnormal_frames/{filename}"
                img_urls.append(img_url)
                
                logger.info(f"保存异常帧: {filename}, OCR={ocr_text}")
            
            logger.info(f"异常帧保存完成: 共{len(img_urls)}张")
            return img_urls
        
        except Exception as e:
            logger.error(f"保存异常帧失败: {e}", exc_info=True)
            return []
    
    async def _send_callback(
        self,
        task_id: str,
        count_actual: int,
        video_url: str,
        img_urls: Optional[List[str]] = None
    ):
        """
        发送任务完成回调
        
        Args:
            task_id: 任务ID（使用stream_id）
            count_actual: 实际点数
            video_url: 视频URL
            img_urls: 异常图片URL列表
        """
        try:
            # 选择回调URL
            callback_url = (
                settings.CALLBACK_URL_ONLINE 
                if settings.CALLBACK_ENV == "online" 
                else settings.CALLBACK_URL_BETA
            )
            
            # 构造回调数据
            callback_data = {
                "taskId": task_id,
                "countActual": count_actual,
                "videoUrl": video_url,
                "imgUrls": img_urls or []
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
                    try:
                        result = response.json()
                        logger.info(f"回调响应: {result}")
                        if result.get("code") == 200:
                            logger.info(f"✓ 回调成功: {result.get('msg') or result.get('message') or '后端确认收到'}")
                        else:
                            logger.warning(f"回调业务失败: code={result.get('code')}, msg={result.get('msg') or result.get('message')}")
                    except Exception as e:
                        logger.warning(f"回调响应解析失败: {e}, 原始内容: {response.text[:200]}")
                else:
                    logger.error(f"回调HTTP请求失败: status_code={response.status_code}, response={response.text[:200]}")
        
        except Exception as e:
            logger.error(f"发送回调失败: {e}", exc_info=True)

    # ======================== 三段式流水线 ========================

    async def run_pipeline(self, websocket) -> None:
        """三段式流水线入口: Receiver -> Processor -> Sender + Watchdog"""
        recv_q: asyncio.Queue = asyncio.Queue(maxsize=settings.REALTIME_RECV_QUEUE_SIZE)
        send_q: asyncio.Queue = asyncio.Queue(maxsize=settings.REALTIME_SEND_QUEUE_SIZE)
        control_q: asyncio.Queue = asyncio.Queue()

        output_mode = getattr(self, "_output_mode", settings.REALTIME_OUTPUT_MODE)
        batch_size = settings.REALTIME_BATCH_SIZE
        batch_timeout_s = settings.REALTIME_BATCH_TIMEOUT_MS / 1000.0
        jpeg_quality = settings.REALTIME_JPEG_QUALITY
        low_freq_interval = settings.REALTIME_LOW_FREQ_INTERVAL
        need_video = getattr(self, "_need_video", settings.REALTIME_NEED_VIDEO)
        need_record = getattr(self, "_need_record", settings.REALTIME_NEED_RECORD)

        self._pipeline_last_message_time = asyncio.get_event_loop().time()
        self._pipeline_start_time = asyncio.get_event_loop().time()

        logger.info(
            f"[Pipeline] 启动三段式流水线: stream_id={self.stream_id}, "
            f"recv_q={settings.REALTIME_RECV_QUEUE_SIZE}, send_q={settings.REALTIME_SEND_QUEUE_SIZE}, "
            f"batch={batch_size}, timeout={settings.REALTIME_BATCH_TIMEOUT_MS}ms, "
            f"output_mode={output_mode}, jpeg_quality={jpeg_quality}, "
            f"need_video={need_video}, need_record={need_record}, "
            f"idle_timeout={settings.WEBSOCKET_IDLE_TIMEOUT}s, max_conn={settings.WEBSOCKET_MAX_CONNECTION_TIME}s"
        )

        receiver_task = asyncio.create_task(
            self._receiver_loop(websocket, recv_q, control_q)
        )
        processor_task = asyncio.create_task(
            self._processor_loop(websocket, recv_q, send_q, control_q, batch_size, batch_timeout_s,
                                 output_mode, jpeg_quality, low_freq_interval, need_video, need_record)
        )
        sender_task = asyncio.create_task(
            self._sender_loop(websocket, send_q, output_mode, need_video, need_record)
        )
        watchdog_task = asyncio.create_task(
            self._watchdog_loop(websocket)
        )

        all_tasks = [receiver_task, processor_task, sender_task, watchdog_task]
        try:
            done, pending = await asyncio.wait(
                [receiver_task, watchdog_task],
                return_when=asyncio.FIRST_COMPLETED,
            )
            self.is_running = False
            for t in done:
                if not t.cancelled():
                    exc = t.exception()
                    if exc:
                        logger.error(f"[Pipeline] 协程异常退出: {exc}", exc_info=exc)

            try:
                await asyncio.wait_for(processor_task, timeout=5.0)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                processor_task.cancel()

            try:
                await asyncio.wait_for(sender_task, timeout=3.0)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                sender_task.cancel()
        finally:
            for t in all_tasks:
                if not t.done():
                    t.cancel()
            await asyncio.gather(*all_tasks, return_exceptions=True)
            logger.info(f"[Pipeline] 流水线已停止: stream_id={self.stream_id}")

    async def _receiver_loop(self, websocket, recv_q: asyncio.Queue, control_q: asyncio.Queue) -> None:
        """Receiver: 控制消息走control_q(无界), 视频帧走recv_q(有界,满时分段阻塞等待,不丢帧)"""
        _PUT_SLICE = 0.1
        try:
            while self.is_running:
                try:
                    message = await asyncio.wait_for(websocket.receive(), timeout=30.0)
                except asyncio.TimeoutError:
                    continue

                self._pipeline_last_message_time = asyncio.get_event_loop().time()

                if message.get("type") == "websocket.disconnect":
                    logger.info(f"[Receiver] 收到断开消息: stream_id={self.stream_id}")
                    break

                if "bytes" in message:
                    frame_bytes = message["bytes"]
                    if not frame_bytes:
                        continue

                    try:
                        text = frame_bytes.decode("utf-8")
                        data = json.loads(text)
                        if "status" in data or "type" in data:
                            await control_q.put(data)
                            continue
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        pass

                    frame_item = ("frame", frame_bytes, time.time())
                    while self.is_running:
                        try:
                            await asyncio.wait_for(recv_q.put(frame_item), timeout=_PUT_SLICE)
                            break
                        except asyncio.TimeoutError:
                            pass

                elif "text" in message:
                    try:
                        data = json.loads(message["text"])
                        await control_q.put(data)
                    except json.JSONDecodeError as e:
                        logger.error(f"[Receiver] JSON解析失败: {e}")
        except asyncio.CancelledError:
            pass
        except Exception as e:
            error_str = str(e)
            if "ClientDisconnected" in error_str or "ConnectionClosed" in type(e).__name__:
                logger.info(f"[Receiver] 客户端断开: stream_id={self.stream_id}")
            else:
                logger.error(f"[Receiver] 异常: {e}", exc_info=True)
        finally:
            self.is_running = False
            try:
                recv_q.put_nowait(None)
            except asyncio.QueueFull:
                try:
                    recv_q.get_nowait()
                except asyncio.QueueEmpty:
                    pass
                recv_q.put_nowait(None)
            await control_q.put(None)

    async def _processor_loop(
        self,
        websocket,
        recv_q: asyncio.Queue,
        send_q: asyncio.Queue,
        control_q: asyncio.Queue,
        batch_size: int,
        batch_timeout_s: float,
        output_mode: str,
        jpeg_quality: int,
        low_freq_interval: int,
        need_video: bool = True,
        need_record: bool = True,
    ) -> None:
        """Processor: 优先处理control_q(直接发送,不经send_q), 再微批凑帧处理"""
        try:
            while self.is_running:
                should_break = await self._drain_control_q(control_q, websocket)
                if should_break:
                    break

                batch_items = await self._collect_batch(recv_q, batch_size, batch_timeout_s)

                if not batch_items:
                    if not self.is_running:
                        break
                    continue

                frames_decoded = []
                receive_timestamps = []
                frame_data_sizes = []
                for _, raw_bytes, ts in batch_items:
                    t0 = time.perf_counter()
                    frame = self._decode_frame(raw_bytes)
                    if frame is None:
                        continue
                    decode_ms = (time.perf_counter() - t0) * 1000.0
                    frames_decoded.append((frame, decode_ms, len(raw_bytes)))
                    receive_timestamps.append(ts)
                    frame_data_sizes.append(len(raw_bytes))

                if not frames_decoded:
                    continue

                if len(frames_decoded) > 1 and self.detection_engine:
                    raw_frames = [f for f, _, _ in frames_decoded]
                    det_results, batch_profile = await self.detection_engine.run_detection_batch(raw_frames)

                    for idx, ((frame, decode_ms, raw_size), det_result) in enumerate(
                        zip(frames_decoded, det_results)
                    ):
                        recv_ts = receive_timestamps[idx]
                        processed_frame, stats, enc_bytes = await self._process_single_frame_pipeline(
                            frame, decode_ms, raw_size, recv_ts,
                            output_mode, jpeg_quality, low_freq_interval,
                            det_result=det_result,
                            update_model=(idx == len(frames_decoded) - 1),
                            batch_profile=batch_profile,
                            need_video=need_video, need_record=need_record,
                        )
                        await send_q.put(("frame", enc_bytes, stats, processed_frame))
                else:
                    for idx, (frame, decode_ms, raw_size) in enumerate(frames_decoded):
                        recv_ts = receive_timestamps[idx]
                        processed_frame, stats, enc_bytes = await self._process_single_frame_pipeline(
                            frame, decode_ms, raw_size, recv_ts,
                            output_mode, jpeg_quality, low_freq_interval,
                            need_video=need_video, need_record=need_record,
                        )
                        await send_q.put(("frame", enc_bytes, stats, processed_frame))

        except asyncio.CancelledError:
            pass
        except Exception as e:
            logger.error(f"[Processor] 异常: {e}", exc_info=True)
        finally:
            await send_q.put(None)

    async def _sender_loop(self, websocket, send_q: asyncio.Queue, output_mode: str,
                           need_video: bool = True, need_record: bool = True) -> None:
        """Sender: 从send_q取帧处理结果, send_bytes(可选) + 定期send_json(stats)"""
        from service.schemas.video import WebSocketMessage
        from service.utils import get_concurrency_manager
        from service.utils.progress_manager import get_progress_manager

        try:
            while True:
                item = await send_q.get()
                if item is None:
                    break

                _, enc_bytes, stats, processed_frame = item

                if not self.is_running:
                    break

                if need_video and enc_bytes is not None:
                    t_send_start = time.perf_counter()
                    await websocket.send_bytes(enc_bytes)
                    send_ms = (time.perf_counter() - t_send_start) * 1000

                    if (
                        stats
                        and settings.REALTIME_PERF_LOG_EVERY_N > 0
                        and stats.frame_count % settings.REALTIME_PERF_LOG_EVERY_N == 0
                    ):
                        profile = self.get_last_frame_profile()
                        total_no_send = float(profile.get("total_ms_without_send", 0.0))
                        logger.info(
                            f"[Pipeline] stream_id={self.stream_id}, "
                            f"frame={stats.frame_count}, "
                            f"output_mode={output_mode}, "
                            f"batch_size={settings.REALTIME_BATCH_SIZE}, "
                            f"decode={profile.get('decode_ms', 0):.1f}ms, "
                            f"infer={profile.get('infer_ms', 0):.1f}ms, "
                            f"track={profile.get('track_ms', 0):.1f}ms, "
                            f"draw={profile.get('draw_ms', 0):.1f}ms, "
                            f"encode={profile.get('encode_ms', 0):.1f}ms, "
                            f"send={send_ms:.1f}ms, "
                            f"total={total_no_send + send_ms:.1f}ms"
                        )

                if stats and stats.frame_count % 30 == 0:
                    concurrency_mgr = get_concurrency_manager()
                    await concurrency_mgr.update_stream_stats(
                        stream_id=self.stream_id,
                        frame_count=stats.frame_count,
                        memory_mb=self.memory_monitor.get_memory_mb(),
                    )

                    progress_mgr = get_progress_manager()
                    task_progress = progress_mgr.get_progress(stats.task_id)
                    stats_data = stats.model_dump(mode="json", by_alias=True)
                    if task_progress:
                        stats_data["progress"] = task_progress.processed_frames
                        stats_data["progressStatus"] = task_progress.status.value

                    message = WebSocketMessage(type="stats", data=stats_data)
                    await websocket.send_json(message.model_dump(mode="json"))

                if need_record and processed_frame is not None:
                    self._save_frame_to_buffer(processed_frame)

        except asyncio.CancelledError:
            pass
        except Exception as e:
            error_str = str(e)
            if "ClientDisconnected" in error_str or "ConnectionClosed" in type(e).__name__:
                logger.info(f"[Sender] 客户端断开: stream_id={self.stream_id}")
            else:
                logger.error(f"[Sender] 异常: {e}", exc_info=True)
        finally:
            self.is_running = False

    # ======================== 流水线辅助方法 ========================

    async def _collect_batch(
        self, recv_q: asyncio.Queue, batch_size: int, timeout_s: float
    ) -> list:
        """从recv_q凑帧(纯视频帧, 无控制消息)"""
        batch: list = []
        deadline = asyncio.get_event_loop().time() + timeout_s

        while len(batch) < batch_size:
            remaining = deadline - asyncio.get_event_loop().time()
            if remaining <= 0:
                break
            try:
                item = await asyncio.wait_for(recv_q.get(), timeout=max(remaining, 0.001))
                if item is None:
                    self.is_running = False
                    break
                batch.append(item)
            except asyncio.TimeoutError:
                break

        return batch

    async def _process_single_frame_pipeline(
        self,
        frame: np.ndarray,
        decode_ms: float,
        raw_size: int,
        receive_timestamp: float,
        output_mode: str,
        jpeg_quality: int,
        low_freq_interval: int,
        det_result=None,
        update_model: bool = False,
        batch_profile: Optional[Dict[str, Any]] = None,
        need_video: bool = True,
        need_record: bool = True,
    ) -> tuple:
        """处理单帧: detect/track/(draw)/(encode), 返回 (processed_frame_or_None, stats, enc_bytes_or_None)"""
        t_frame_start = time.perf_counter()

        current_time = receive_timestamp or time.time()
        if self.first_frame_time is None:
            self.first_frame_time = current_time
        self.frame_receive_times.append(current_time - self.first_frame_time)

        if len(self.input_frame_sizes) < 1000:
            self.input_frame_sizes.append(raw_size)
        if not self.input_frame_resolutions:
            h, w = frame.shape[:2]
            self.input_frame_resolutions.append((w, h))

        if self.frame_count > 0 and (self.frame_count + 1) % 50 == 0:
            self._log_input_stats()

        want_send_frame = need_video and (
            output_mode == "standard"
            or (output_mode == "low_freq" and (self.frame_count % low_freq_interval == 0))
        )
        need_draw = want_send_frame or need_record

        if det_result is not None and self.detection_engine:
            skip_draw = not need_draw
            processed_frame, stats, _, _ = await self.detection_engine.process_frame_with_detections(
                frame, det_result,
                detector_profile=batch_profile,
                skip_draw=skip_draw,
                update_model_selection=update_model,
            )
            detector_profile = self.detection_engine.get_last_profile()
        elif self.detection_engine:
            processed_frame, stats = await self.detection_engine.process_frame(frame, skip_draw=not need_draw)
            detector_profile = self.detection_engine.get_last_profile()
        else:
            return None, None, None

        if self.detection_engine and self.detection_engine.get_occlusion_status():
            self._try_save_abnormal_frame(processed_frame, current_time)

        self.frame_count += 1
        stats.frame_count = self.frame_count

        self.progress_mgr.update_progress(
            task_id=self.task_id,
            processed_frames=self.frame_count,
            message=f"已处理{self.frame_count}帧",
        )

        enc_bytes = None
        encode_ms = 0.0
        if want_send_frame:
            t_enc = time.perf_counter()
            success, buffer = cv2.imencode(
                ".jpg", processed_frame, [cv2.IMWRITE_JPEG_QUALITY, jpeg_quality]
            )
            encode_ms = (time.perf_counter() - t_enc) * 1000
            if success:
                enc_bytes = buffer.tobytes()

        total_ms = (time.perf_counter() - t_frame_start) * 1000
        self._update_last_frame_profile(
            frame_data_size=raw_size,
            encoded_frame_size=len(enc_bytes) if enc_bytes else 0,
            decode_ms=decode_ms,
            encode_ms=encode_ms,
            detector_profile=detector_profile,
            total_ms_without_send=total_ms,
        )

        out_frame = processed_frame if need_record else None
        return out_frame, stats, enc_bytes

    def _try_save_abnormal_frame(self, processed_frame: np.ndarray, current_time: float) -> None:
        should_save = False
        if len(self.abnormal_frames) < self.max_abnormal_frames:
            if self.last_abnormal_frame_time is None:
                should_save = True
            elif current_time - self.last_abnormal_frame_time >= self.abnormal_frame_interval:
                should_save = True
        if should_save:
            self.abnormal_frames.append((processed_frame.copy(), f"frame_{self.frame_count}"))
            self.last_abnormal_frame_time = current_time

    def _save_frame_to_buffer(self, processed_frame: np.ndarray) -> None:
        """将处理后帧保存到视频缓冲区(含分段生成保护)"""
        if len(self.frames) > self.max_frames * 1.5:
            self.frames.clear()
            gc.collect()
            return

        if len(self.frames) >= self.max_frames:
            return

        self.frames.append(processed_frame.copy())

        if len(self.frames) >= self.max_frames:
            frames_to_save = self.frames
            self.frames = []
            task = asyncio.create_task(
                self._generate_segment_video_background(frames_to_save)
            )
            self.background_tasks.append(task)

    async def _drain_control_q(self, control_q: asyncio.Queue, websocket) -> bool:
        """非阻塞drain control_q, 直接通过websocket响应(不经send_q)。返回True表示收到stop或毒丸。"""
        while True:
            try:
                item = control_q.get_nowait()
            except asyncio.QueueEmpty:
                return False
            if item is None:
                return True
            await self._handle_pipeline_control(websocket, item)
            msg_type = item.get("type") or item.get("status")
            if msg_type == "stop":
                return True
        return False

    async def _watchdog_loop(self, websocket) -> None:
        """超时保护: 检查idle_timeout和max_connection_time, 超时时联动停止整条流水线"""
        from service.core.exceptions import VideoStreamException
        idle_timeout = settings.WEBSOCKET_IDLE_TIMEOUT
        max_conn_time = settings.WEBSOCKET_MAX_CONNECTION_TIME

        try:
            while self.is_running:
                await asyncio.sleep(5.0)
                now = asyncio.get_event_loop().time()

                elapsed = now - self._pipeline_start_time
                if elapsed > max_conn_time:
                    logger.warning(
                        f"[Watchdog] 连接时长超限({elapsed:.0f}s > {max_conn_time}s), "
                        f"停止流水线: stream_id={self.stream_id}"
                    )
                    self.is_running = False
                    try:
                        from service.schemas.video import WebSocketMessage
                        msg = WebSocketMessage(
                            type="error",
                            data={"message": "连接超时", "details": f"连接时长超过{max_conn_time}秒"}
                        )
                        await websocket.send_json(msg.model_dump(mode="json"))
                    except Exception:
                        pass
                    return

                idle_secs = now - self._pipeline_last_message_time
                if idle_secs > idle_timeout:
                    logger.warning(
                        f"[Watchdog] 空闲超时({idle_secs:.0f}s > {idle_timeout}s), "
                        f"停止流水线: stream_id={self.stream_id}"
                    )
                    self.is_running = False
                    try:
                        from service.schemas.video import WebSocketMessage
                        msg = WebSocketMessage(
                            type="error",
                            data={"message": "空闲超时", "details": f"超过{idle_timeout}秒未收到消息"}
                        )
                        await websocket.send_json(msg.model_dump(mode="json"))
                    except Exception:
                        pass
                    return
        except asyncio.CancelledError:
            pass

    async def _handle_pipeline_control(self, websocket, data: dict) -> None:
        """在Sender协程中处理流水线内的控制消息"""
        from service.schemas.video import WebSocketMessage

        msg_type = data.get("type") or data.get("status")
        logger.info(f"[Pipeline] 控制消息: stream_id={self.stream_id}, type={msg_type}")

        if msg_type == "stop":
            self.is_running = False
            await self.stop()
            message = WebSocketMessage(
                type="status",
                data={"status": "stopped", "message": "已停止,正在清理资源"},
            )
            await websocket.send_json(message.model_dump(mode="json"))

        elif msg_type == "get_stats":
            stats = await self.get_stats()
            message = WebSocketMessage(
                type="stats",
                data=stats.model_dump(mode="json", by_alias=True) if stats else {},
            )
            await websocket.send_json(message.model_dump(mode="json"))

        elif msg_type == "heartbeat":
            message = WebSocketMessage(type="heartbeat", data={})
            await websocket.send_json(message.model_dump(mode="json"))

    def set_output_mode(self, mode: str) -> None:
        self._output_mode = mode

    def set_pipeline_flags(self, need_video: bool = True, need_record: bool = True) -> None:
        self._need_video = need_video
        self._need_record = need_record
