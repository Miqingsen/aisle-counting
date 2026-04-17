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
import threading
import queue
from pathlib import Path
from typing import Optional, Dict, Any, List, Tuple
from datetime import datetime
import tempfile
import time

from service.core.logger import get_logger
from service.core.config import Settings
from service.core.exceptions import VideoStreamException
from service.engine.detection_engine import DetectionEngine
from service.schemas.video import CountingStats
from service.schemas.progress import TaskType, TaskStatus, TaskStage
from service.utils.memory_monitor import MemoryMonitor
from service.utils.emergency_memory_guard import get_emergency_guard
from service.utils.progress_manager import get_progress_manager

logger = get_logger("history_video_service")
settings = Settings()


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
        
        # 异常帧保存
        self.abnormal_frames: List[Tuple[np.ndarray, str]] = []  # (帧, OCR时间戳)
        self.max_abnormal_frames = 10  # 最多保存10张异常帧
        self.abnormal_frame_interval = 2.0  # 异常帧保存间隔(秒)
        self.last_abnormal_frame_time: Optional[float] = None  # 上次保存异常帧的时间
        self.video_start_time: Optional[float] = None  # 视频处理开始时间
        
        # 视频元数据 & 读帧结果
        self._video_meta: Optional[Dict[str, Any]] = None
        self._early_eof_info: Optional[Dict[str, Any]] = None
        self._reader_result: Optional[Dict[str, Any]] = None
        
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
            
            output_video_url = await self._generate_output_video() if self.need_video else ""
            
            if self.detection_engine:
                await self.detection_engine.cleanup()
            
            img_urls = await self._save_abnormal_frames()
            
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
            
            # 创建临时文件
            temp_dir = Path(tempfile.gettempdir()) / "history_videos"
            temp_dir.mkdir(parents=True, exist_ok=True)
            
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            self.temp_video_path = temp_dir / f"{self.task_id}_{timestamp}_input.mp4"
            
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
    
    def _reader_thread(
        self,
        video_path: str,
        read_queue: queue.Queue,
        total_frames: int,
        batch_size: int = 1,
    ):
        """线程A: 批量读帧+预处理, 队列满时阻塞, 不丢帧"""
        vm = getattr(self, "_video_meta", None) or {}
        fc_source = vm.get("frame_count_source", "unknown")
        opencv_count = vm.get("opencv_frame_count", 0)
        ffprobe_nb = vm.get("ffprobe_nb_frames", -1)

        cap = cv2.VideoCapture(video_path)
        frame_idx = 0
        consecutive_failures = 0
        max_retries = getattr(settings, "HISTORY_READ_RETRY_TIMES", 5)
        eof_ratio = getattr(settings, "HISTORY_EARLY_EOF_WARN_RATIO", 0.98)
        total_read_failures = 0
        is_early_eof = False
        try:
            while not self.is_emergency_stopped:
                batch_items = []
                for _ in range(batch_size):
                    ret, frame = cap.read()
                    if not ret:
                        consecutive_failures += 1
                        total_read_failures += 1
                        if consecutive_failures == 1:
                            pos_frames = int(cap.get(cv2.CAP_PROP_POS_FRAMES))
                            pos_msec = cap.get(cv2.CAP_PROP_POS_MSEC)
                            logger.warning(
                                f"读帧失败(首次): frame_idx={frame_idx}, pos_frames={pos_frames}, "
                                f"pos_msec={pos_msec:.0f}ms, max_retries={max_retries}"
                            )
                        if consecutive_failures >= max_retries:
                            break
                        time.sleep(0.01)
                        continue
                    consecutive_failures = 0
                    frame_idx += 1
                    batch_items.append((frame_idx, frame))

                if consecutive_failures >= max_retries:
                    if batch_items:
                        batch_frames = [frame for _, frame in batch_items]
                        batch_tensor, metas, pre_profile_sum = self.detection_engine.yolo_detector.preprocess_batch(
                            batch_frames, use_1280=True,
                        )
                        read_queue.put({
                            "items": batch_items,
                            "batch_tensor": batch_tensor,
                            "metas": metas,
                            "pre_profile_sum": pre_profile_sum,
                        })
                        logger.info(f"EOF前残余帧已入队: {len(batch_items)}帧")
                    ratio = frame_idx / total_frames if total_frames > 0 else 0
                    pos_frames = int(cap.get(cv2.CAP_PROP_POS_FRAMES))
                    pos_msec = cap.get(cv2.CAP_PROP_POS_MSEC)
                    if ratio >= eof_ratio:
                        logger.info(
                            f"读帧线程正常结束: {frame_idx}/{total_frames}帧 "
                            f"({ratio*100:.1f}%), read_failures={total_read_failures}"
                        )
                    else:
                        is_early_eof = True
                        logger.error(
                            f"[异常提前结束] task_id={self.task_id}, video={video_path}, "
                            f"expected={total_frames}(source={fc_source}), actual={frame_idx}, "
                            f"ratio={ratio:.4f}, opencv_count={opencv_count}, ffprobe_nb={ffprobe_nb}, "
                            f"pos_frames={pos_frames}, pos_msec={pos_msec:.0f}ms, "
                            f"read_failures={total_read_failures}, batch_size={batch_size}"
                        )
                    break

                if not batch_items:
                    ratio = frame_idx / total_frames if total_frames > 0 else 0
                    if ratio >= eof_ratio:
                        logger.info(
                            f"读帧线程正常结束: {frame_idx}/{total_frames}帧 ({ratio*100:.1f}%)"
                        )
                    else:
                        is_early_eof = True
                        logger.error(
                            f"[异常提前结束] task_id={self.task_id}, video={video_path}, "
                            f"expected={total_frames}(source={fc_source}), actual={frame_idx}, "
                            f"ratio={ratio:.4f}, opencv_count={opencv_count}, ffprobe_nb={ffprobe_nb}"
                        )
                    break

                batch_frames = [frame for _, frame in batch_items]
                batch_tensor, metas, pre_profile_sum = self.detection_engine.yolo_detector.preprocess_batch(
                    batch_frames, use_1280=True,
                )
                read_queue.put({
                    "items": batch_items,
                    "batch_tensor": batch_tensor,
                    "metas": metas,
                    "pre_profile_sum": pre_profile_sum,
                })
        finally:
            self._reader_result = {
                "actual_read_frames": frame_idx,
                "expected_total_frames": total_frames,
                "is_early_eof": is_early_eof,
                "total_read_failures": total_read_failures,
            }
            read_queue.put(None)
            cap.release()

    def _writer_thread(
        self,
        write_queue: queue.Queue,
        out: cv2.VideoWriter,
        target_size: tuple = None,
    ):
        """线程B: 渲染(可选)+resize(可选)+写盘, 队列满时阻塞, 不丢帧"""
        written = 0
        try:
            while True:
                item = write_queue.get()
                if item is None:
                    break

                if isinstance(item, dict) and "draw_payload" in item:
                    dp = item["draw_payload"]
                    frame_to_write = self.detection_engine.render_frame(
                        dp["frame"], dp["filtered_result"],
                        dp["forward_count"], dp["backward_count"],
                    )
                else:
                    frame_to_write = item

                if target_size is not None:
                    frame_to_write = cv2.resize(frame_to_write, target_size, interpolation=cv2.INTER_LINEAR)
                out.write(frame_to_write)
                written += 1
                del item
                del frame_to_write
        finally:
            out.release()
            logger.info(f"写盘线程结束: 已写入{written}帧")

    async def _process_video(self, video_path: Path) -> Optional[CountingStats]:
        """
        异步流水线处理视频:
          线程A(读帧) → 主线程(推理/跟踪/计数/可选渲染) → 线程B(写盘,可选)
        need_video=False 时进入 accurate_count_only 模式:
          跳过绘制、写盘、转码, 仅做全帧检测/跟踪/计数。
        """
        try:
            mode_label = "标准模式" if self.need_video else "accurate_count_only极速模式"
            logger.info(f"开始处理视频文件({mode_label}): path={video_path}")
            
            if not hasattr(self, "_video_meta") or self._video_meta is None:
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
            
            self.video_start_time = time.time()
            
            output_path = None
            temp_path = None
            out = None
            write_q = None
            writer = None
            
            if self.need_video:
                output_path = self.output_dir / f"{self.task_id}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.mp4"
                temp_path = output_path.with_suffix('.temp.mp4')
                fourcc = cv2.VideoWriter_fourcc(*'mp4v')
                
                out_w = settings.HISTORY_OUTPUT_WIDTH or width
                out_h = settings.HISTORY_OUTPUT_HEIGHT or height
                need_resize = (out_w != width or out_h != height)
                
                out = cv2.VideoWriter(str(temp_path), fourcc, fps, (out_w, out_h))
                if not out.isOpened():
                    logger.error("无法创建视频写入器")
                    return None
                
                if need_resize:
                    logger.info(f"视频输出路径: {output_path}, 输出分辨率: {width}x{height}→{out_w}x{out_h}")
                else:
                    logger.info(f"视频输出路径: {output_path}, 输出分辨率: {out_w}x{out_h}(原始)")
                
                write_q = queue.Queue(maxsize=settings.HISTORY_WRITER_QUEUE_MAXSIZE)
                writer = threading.Thread(
                    target=self._writer_thread,
                    args=(write_q, out, (out_w, out_h) if need_resize else None),
                    daemon=True,
                )
                writer.start()
            
            batch_size = max(1, int(getattr(settings, "HISTORY_INFERENCE_BATCH_SIZE", 4)))
            read_q = queue.Queue(maxsize=settings.HISTORY_FRAME_QUEUE_MAXSIZE)
            
            reader = threading.Thread(
                target=self._reader_thread,
                args=(str(video_path), read_q, total_frames, batch_size),
                daemon=True,
            )
            reader.start()
            
            processed_count = 0
            final_stats = None
            profile_interval = 100
            prof_infer_ms = 0.0
            prof_other_ms = 0.0
            prof_count = 0
            prof_detail = {}
            process_start_time = time.time()
            last_frame_idx = 0
            
            while True:
                if self.is_emergency_stopped:
                    logger.critical(f"历史视频处理被紧急停止: task_id={self.task_id}")
                    break
                
                batch_payload = await asyncio.get_event_loop().run_in_executor(
                    None, read_q.get
                )
                if batch_payload is None:
                    break
                
                batch_items = batch_payload["items"]
                batch_frames = [frame for _, frame in batch_items]
                
                t_batch_start = time.perf_counter()
                batch_results, detector_profile = await self.detection_engine.run_detection_batch_preprocessed(
                    batch_frames,
                    batch_payload["batch_tensor"],
                    batch_payload["metas"],
                    batch_payload["pre_profile_sum"],
                    use_1280=True,
                )
                t_batch_end = time.perf_counter()
                
                for (frame_idx, frame), detection_result in zip(batch_items, batch_results):
                    last_frame_idx = frame_idx
                    
                    t_infer_start = time.perf_counter()
                    processed_frame, stats, frame_is_crowded, draw_payload = await self.detection_engine.process_frame_with_detections(
                        frame, detection_result,
                        detector_profile=detector_profile,
                        skip_draw=True,
                        update_model_selection=False,
                    )
                    t_infer_end = time.perf_counter()
                    prof_infer_ms += (t_batch_end - t_batch_start) * 1000 / len(batch_items) + (t_infer_end - t_infer_start) * 1000
                    
                    frame_profile = self.detection_engine.get_last_profile()
                    for k, v in frame_profile.items():
                        if isinstance(v, (int, float)):
                            prof_detail[k] = prof_detail.get(k, 0.0) + float(v)
                    
                    t_other_start = time.perf_counter()
                    if self.detection_engine.get_occlusion_status():
                        should_save = False
                        if len(self.abnormal_frames) < self.max_abnormal_frames:
                            current_time = time.time()
                            elapsed = current_time - self.video_start_time
                            if self.last_abnormal_frame_time is None:
                                should_save = True
                            elif (elapsed - self.last_abnormal_frame_time) >= self.abnormal_frame_interval:
                                should_save = True
                        if should_save:
                            save_frame = frame.copy()
                            self.abnormal_frames.append((save_frame, f"frame_{frame_idx}"))
                            self.last_abnormal_frame_time = time.time() - self.video_start_time
                            logger.info(f"保存异常帧: 第{frame_idx}帧, 当前异常帧数={len(self.abnormal_frames)}")
                    
                    del frame
                    t_other_end = time.perf_counter()
                    prof_other_ms += (t_other_end - t_other_start) * 1000
                    
                    if self.need_video and write_q is not None and draw_payload is not None:
                        write_q.put({"draw_payload": draw_payload})
                    elif self.need_video:
                        del processed_frame
                    
                    processed_count += 1
                    prof_count += 1
                    final_stats = stats
                    
                    if processed_count % profile_interval == 0:
                        algo_progress = round(last_frame_idx * 100 / total_frames, 2) if total_frames > 0 else 0.0
                        overall_progress = round(50.0 + algo_progress * 0.5, 2)
                        
                        avg_infer = prof_infer_ms / prof_count if prof_count > 0 else 0
                        avg_other = prof_other_ms / prof_count if prof_count > 0 else 0
                        elapsed_total = time.time() - process_start_time
                        fps_actual = processed_count / elapsed_total if elapsed_total > 0 else 0
                        
                        q_info = ""
                        if self.need_video and write_q is not None:
                            q_info = f" read_q={read_q.qsize()} write_q={write_q.qsize()}"
                        else:
                            q_info = f" read_q={read_q.qsize()}"
                        
                        detail_str = ""
                        if prof_count > 0 and prof_detail:
                            avg_d = {k: v / prof_count for k, v in prof_detail.items() if isinstance(v, (int, float))}
                            parts = []
                            for k in ("onnx_ms", "pre_ms", "crop_ms", "det_post_ms", "filter_ms", "track_ms", "draw_ms"):
                                if k in avg_d and avg_d[k] > 0.01:
                                    parts.append(f"{k}={avg_d[k]:.1f}")
                            if parts:
                                detail_str = f" [{', '.join(parts)}]"
                        
                        logger.info(
                            f"[Profile] {last_frame_idx}/{total_frames} ({algo_progress:.1f}%) "
                            f"infer+draw={avg_infer:.1f}ms other={avg_other:.1f}ms"
                            f"{q_info} FPS={fps_actual:.1f} batch={batch_size}{detail_str}"
                        )
                        self.memory_monitor.log_memory_usage(f"处理{last_frame_idx}帧")
                        
                        self.progress_mgr.update_progress(
                            task_id=self.task_id,
                            stage=TaskStage.ALGORITHM_PROCESSING,
                            stage_progress=algo_progress,
                            overall_progress=overall_progress,
                            processed_frames=processed_count,
                            message=f"算法处理中: {last_frame_idx}/{total_frames}帧"
                        )
                        
                        prof_infer_ms = 0.0
                        prof_other_ms = 0.0
                        prof_detail = {}
                        prof_count = 0
                        
                        gc.collect()
            
            if write_q is not None:
                write_q.put(None)
            if writer is not None:
                writer.join(timeout=120)
            reader.join(timeout=10)
            
            reader_result = getattr(self, "_reader_result", None) or {}
            actual_read = reader_result.get("actual_read_frames", last_frame_idx)
            is_early_eof = reader_result.get("is_early_eof", False)
            read_failures = reader_result.get("total_read_failures", 0)

            total_elapsed = time.time() - process_start_time
            completion_ratio = actual_read / total_frames if total_frames > 0 else 0

            if is_early_eof:
                self._early_eof_info = {
                    "expected_total_frames": total_frames,
                    "actual_read_frames": actual_read,
                    "processed_frames": processed_count,
                    "completion_ratio": round(completion_ratio, 4),
                    "total_read_failures": read_failures,
                    "fps": fps,
                    "duration_sec": total_frames / fps if fps > 0 else 0,
                }
                vm = getattr(self, "_video_meta", None) or {}
                logger.warning(
                    f"[视频完整性告警] task_id={self.task_id}, "
                    f"expected={total_frames}(source={vm.get('frame_count_source','unknown')}), "
                    f"actual_read={actual_read}, processed={processed_count}, "
                    f"ratio={completion_ratio:.4f}, read_failures={read_failures}, "
                    f"opencv_count={vm.get('opencv_frame_count',0)}, "
                    f"ffprobe_nb={vm.get('ffprobe_nb_frames',-1)}"
                )
                self.progress_mgr.update_progress(
                    task_id=self.task_id,
                    stage=TaskStage.ALGORITHM_PROCESSING,
                    stage_progress=round(completion_ratio * 100, 2),
                    overall_progress=round(50.0 + completion_ratio * 50, 2),
                    processed_frames=processed_count,
                    message=f"处理完成(源视频提前结束: {actual_read}/{total_frames}帧)"
                )
            else:
                self._early_eof_info = None

            logger.info(
                f"视频处理完成({mode_label}): expected={total_frames}, actual_read={actual_read}, "
                f"processed={processed_count}, ratio={completion_ratio:.4f}, "
                f"最终计数={final_stats.forward_count if final_stats else 0}, "
                f"总耗时={total_elapsed:.1f}s, 平均FPS={processed_count/total_elapsed:.1f}, "
                f"read_failures={read_failures}"
            )
            
            if self.need_video and temp_path and output_path:
                t_transcode_start = time.time()
                logger.info("开始转换视频为H.264格式...")
                success = await self._convert_to_h264(temp_path, output_path)
                t_transcode_end = time.time()
                
                if success:
                    self.output_video_path = output_path
                    logger.info(f"视频生成成功: {output_path}, 转码耗时={t_transcode_end-t_transcode_start:.1f}s")
                else:
                    logger.error("视频转换失败")
                    
                if temp_path.exists():
                    temp_path.unlink()
            
            gc.collect()
            self.memory_monitor.log_memory_usage("视频处理完成")
            
            return final_stats
            
        except Exception as e:
            logger.error(f"处理视频失败: {e}", exc_info=True)
            return None
    
    async def _generate_segment_video(
        self,
        segment_number: int,
        fps: float,
        width: int,
        height: int
    ) -> Optional[str]:
        """
        生成分段视频(异步写入避免GIL阻塞)
        
        Args:
            segment_number: 分段编号
            fps: 帧率
            width: 视频宽度
            height: 视频高度
        
        Returns:
            分段视频路径
        """
        try:
            if not self.segment_frames:
                return None
            
            # 准备输出目录
            video_output_dir = Path(settings.VIDEO_OUTPUT_DIR)
            video_output_dir.mkdir(parents=True, exist_ok=True)
            
            # 生成分段文件路径
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            segment_filename = f"{self.task_id}_{timestamp}_seg{segment_number}.mp4"
            segment_path = video_output_dir / segment_filename
            temp_path = segment_path.with_suffix('.temp.mp4')
            
            logger.info(f"开始生成分段视频: 帧数={len(self.segment_frames)}, 路径={segment_path}")
            
            # 使用asyncio.to_thread避免阻塞事件循环
            def write_video_sync():
                """同步写入视频(在线程中执行)"""
                try:
                    fourcc = cv2.VideoWriter_fourcc(*'mp4v')
                    video_writer = cv2.VideoWriter(
                        str(temp_path),
                        fourcc,
                        fps,
                        (width, height)
                    )
                    
                    if not video_writer.isOpened():
                        logger.error("无法创建分段视频写入器")
                        return False
                    
                    # 写入所有帧
                    for frame in self.segment_frames:
                        video_writer.write(frame)
                    
                    video_writer.release()
                    
                    # 立即删除帧引用并触发GC
                    del frame
                    gc.collect()
                    
                    return True
                except Exception as e:
                    logger.error(f"同步写入视频失败: {e}")
                    return False
            
            # 异步执行写入
            success = await asyncio.to_thread(write_video_sync)
            
            if not success:
                return None
            
            logger.info(f"分段{segment_number}临时视频写入完成")
            
            # 使用ffmpeg转换为H.264格式
            success = await self._convert_to_h264(temp_path, segment_path)
            
            # 删除临时文件
            try:
                temp_path.unlink()
            except:
                pass
            
            if not success:
                logger.error(f"分段{segment_number}转换为H.264失败")
                return None
            
            logger.info(f"分段视频生成成功: {segment_path}")
            return str(segment_path)
        
        except Exception as e:
            logger.error(f"生成分段视频失败: {e}", exc_info=True)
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
            video_url = f"{settings.VIDEO_BASE_URL}/{self.output_video_path.name}"
            logger.info(f"视频输出成功: {self.output_video_path}, URL={video_url}")
            
            return video_url
            
        except Exception as e:
            logger.error(f"生成视频URL失败: {e}", exc_info=True)
            return None
            
            return video_url
        
        except Exception as e:
            logger.error(f"生成输出视频失败: {e}", exc_info=True)
            # 失败时尝试返回第一个分段
            if self.segment_videos:
                video_path = Path(self.segment_videos[0])
                video_url = f"{settings.VIDEO_BASE_URL}/{video_path.name}"
                return video_url
            return None
    
    async def _send_callback(
        self,
        count_actual: int,
        video_url: str,
        img_urls: Optional[List[str]] = None,
        error_message: Optional[str] = None,
    ):
        try:
            callback_url = (
                settings.CALLBACK_URL_ONLINE 
                if settings.CALLBACK_ENV == "online" 
                else settings.CALLBACK_URL_BETA
            )
            
            callback_data = {
                "taskId": self.task_id,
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
    
    async def _merge_videos(self, segment_paths: List[str], output_path: Path) -> bool:
        """
        使用ffmpeg合并多个视频文件(分批合并避免文件数过多)
        
        Args:
            segment_paths: 分段视频路径列表
            output_path: 输出视频路径
        
        Returns:
            是否成功
        """
        try:
            logger.info(f"开始合并{len(segment_paths)}个视频文件")
            
            # 如果分段数量较少,直接合并
            if len(segment_paths) <= 50:
                return await self._merge_videos_direct(segment_paths, output_path)
            
            # 分段数量过多,分批合并
            logger.info(f"分段数量过多({len(segment_paths)}个),采用分批合并策略")
            
            batch_size = 50  # 每批50个
            intermediate_files = []
            
            # 第一阶段: 分批合并
            for i in range(0, len(segment_paths), batch_size):
                batch = segment_paths[i:i + batch_size]
                batch_num = i // batch_size + 1
                
                # 生成中间文件路径
                intermediate_path = output_path.with_name(
                    f"{output_path.stem}_batch{batch_num}{output_path.suffix}"
                )
                
                logger.info(f"合并批次{batch_num}: {len(batch)}个分段 -> {intermediate_path.name}")
                
                success = await self._merge_videos_direct(batch, intermediate_path)
                if not success:
                    logger.error(f"批次{batch_num}合并失败")
                    return False
                
                intermediate_files.append(str(intermediate_path))
            
            # 第二阶段: 合并所有批次文件
            logger.info(f"合并{len(intermediate_files)}个批次文件为最终视频")
            success = await self._merge_videos_direct(intermediate_files, output_path)
            
            # 删除中间文件
            for intermediate_file in intermediate_files:
                try:
                    Path(intermediate_file).unlink()
                    logger.debug(f"已删除中间文件: {intermediate_file}")
                except Exception as e:
                    logger.warning(f"删除中间文件失败: {intermediate_file}, {e}")
            
            return success
        
        except Exception as e:
            logger.error(f"合并视频异常: {e}", exc_info=True)
            return False
    
    async def _merge_videos_direct(self, segment_paths: List[str], output_path: Path) -> bool:
        """
        直接合并视频文件(内部方法)
        
        Args:
            segment_paths: 分段视频路径列表
            output_path: 输出视频路径
        
        Returns:
            是否成功
        """
        try:
            # 创建ffmpeg输入文件列表
            list_file = output_path.with_suffix('.txt')
            with open(list_file, 'w') as f:
                for segment_path in segment_paths:
                    # 使用绝对路径避免路径问题
                    abs_path = Path(segment_path).resolve()
                    f.write(f"file '{abs_path}'\n")
            
            # 构造ffmpeg命令(使用concat demuxer)
            cmd = [
                'ffmpeg',
                '-f', 'concat',
                '-safe', '0',
                '-i', str(list_file),
                '-c', 'copy',  # 直接复制流,不重新编码(快速)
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
            
            # 删除临时列表文件
            try:
                list_file.unlink()
            except:
                pass
            
            if process.returncode == 0:
                logger.info(f"视频合并成功: {output_path}")
                return True
            else:
                logger.error(f"视频合并失败: {stderr.decode()}")
                return False
        
        except Exception as e:
            logger.error(f"合并视频异常: {e}", exc_info=True)
            return False
    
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
    
    def _cleanup_temp_files(self):
        """清理临时文件"""
        try:
            if self.temp_video_path and self.temp_video_path.exists():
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
        
        # 清空帧缓存(如果存在)
        if hasattr(self, 'segment_frames') and self.segment_frames:
            logger.warning(f"清空分段帧缓存: {len(self.segment_frames)}帧")
            self.segment_frames.clear()
            gc.collect()
        
        # 清理检测引擎
        if self.detection_engine:
            try:
                await self.detection_engine.cleanup()
            except:
                pass
        
        # 取消注册回调
        emergency_guard = get_emergency_guard()
        emergency_guard.unregister_cleanup_callback(f"history_video_{self.task_id}")
        
        logger.critical(f"✅ 历史视频处理已紧急停止: task_id={self.task_id}")
