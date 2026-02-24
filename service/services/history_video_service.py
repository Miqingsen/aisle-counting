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
from pathlib import Path
from typing import Optional, Dict, Any, List
from datetime import datetime
import tempfile

from service.core.logger import get_logger
from service.core.config import Settings
from service.core.exceptions import VideoStreamException
from service.engine.detection_engine import DetectionEngine
from service.schemas.video import CountingStats

logger = get_logger("history_video_service")
settings = Settings()


class HistoryVideoService:
    """历史视频处理服务类"""
    
    def __init__(
        self,
        task_id: str,
        video_url: str,
        config: Optional[Dict[str, Any]] = None
    ):
        """
        初始化历史视频处理服务
        
        Args:
            task_id: 任务ID
            video_url: 视频文件URL
            config: 检测配置
        """
        self.task_id = task_id
        self.video_url = video_url
        self.config = config
        self.detection_engine: Optional[DetectionEngine] = None
        
        # 视频保存相关
        self.frames: List[np.ndarray] = []
        self.output_video_path: Optional[Path] = None
        self.temp_video_path: Optional[Path] = None
        
        logger.info(f"初始化历史视频处理服务: task_id={task_id}, video_url={video_url}")
    
    async def process(self):
        """处理历史视频的主流程"""
        try:
            logger.info(f"开始处理历史视频: task_id={self.task_id}")
            
            # 1. 下载视频文件
            video_path = await self._download_video()
            if not video_path:
                raise VideoStreamException("视频下载失败")
            
            # 2. 初始化检测引擎
            self.detection_engine = DetectionEngine(self.config)
            await self.detection_engine.initialize()
            
            # 3. 处理视频
            final_stats = await self._process_video(video_path)
            
            # 4. 生成输出视频
            output_video_url = await self._generate_output_video()
            
            # 5. 清理检测引擎
            if self.detection_engine:
                await self.detection_engine.cleanup()
            
            # 6. 发送回调
            if output_video_url:
                await self._send_callback(
                    count_actual=final_stats.net_count if final_stats else 0,
                    video_url=output_video_url
                )
            
            # 7. 清理临时文件
            self._cleanup_temp_files()
            
            logger.info(f"历史视频处理完成: task_id={self.task_id}")
        
        except Exception as e:
            logger.error(f"处理历史视频失败: task_id={self.task_id}, error={e}", exc_info=True)
            # 发送失败回调
            await self._send_callback(
                count_actual=0,
                video_url="",
                error_message=str(e)
            )
    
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
            
            # 下载视频
            async with httpx.AsyncClient(timeout=300.0) as client:
                response = await client.get(self.video_url)
                
                if response.status_code == 200:
                    with open(self.temp_video_path, 'wb') as f:
                        f.write(response.content)
                    
                    logger.info(f"视频下载成功: path={self.temp_video_path}, size={len(response.content)} bytes")
                    return self.temp_video_path
                else:
                    logger.error(f"视频下载失败: status_code={response.status_code}")
                    return None
        
        except Exception as e:
            logger.error(f"下载视频异常: {e}", exc_info=True)
            return None
    
    async def _process_video(self, video_path: Path) -> Optional[CountingStats]:
        """
        处理视频文件
        
        Args:
            video_path: 视频文件路径
        
        Returns:
            最终统计信息
        """
        try:
            logger.info(f"开始处理视频文件: path={video_path}")
            
            # 打开视频文件
            cap = cv2.VideoCapture(str(video_path))
            
            if not cap.isOpened():
                logger.error("无法打开视频文件")
                return None
            
            # 获取视频信息
            total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
            fps = cap.get(cv2.CAP_PROP_FPS)
            
            logger.info(f"视频信息: 总帧数={total_frames}, FPS={fps}")
            
            frame_count = 0
            final_stats = None
            
            # 逐帧处理
            while True:
                ret, frame = cap.read()
                
                if not ret:
                    break
                
                # 使用检测引擎处理帧
                processed_frame, stats = await self.detection_engine.process_frame(frame)
                
                # 保存处理后的帧
                self.frames.append(processed_frame.copy())
                
                frame_count += 1
                final_stats = stats
                
                # 每100帧记录一次进度
                if frame_count % 100 == 0:
                    logger.info(f"处理进度: {frame_count}/{total_frames} ({frame_count*100/total_frames:.1f}%)")
            
            cap.release()
            
            logger.info(f"视频处理完成: 共处理{frame_count}帧")
            
            return final_stats
        
        except Exception as e:
            logger.error(f"处理视频文件异常: {e}", exc_info=True)
            return None
    
    async def _generate_output_video(self) -> Optional[str]:
        """
        生成输出视频
        
        Returns:
            输出视频URL
        """
        try:
            if not self.frames:
                logger.warning("没有处理后的帧，跳过视频生成")
                return None
            
            # 准备输出目录
            video_output_dir = Path(settings.VIDEO_OUTPUT_DIR)
            video_output_dir.mkdir(parents=True, exist_ok=True)
            
            # 生成输出文件路径
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            video_filename = f"{self.task_id}_{timestamp}.mp4"
            self.output_video_path = video_output_dir / video_filename
            
            logger.info(f"开始生成输出视频: 帧数={len(self.frames)}, 路径={self.output_video_path}")
            
            # 获取帧尺寸
            height, width = self.frames[0].shape[:2]
            
            # 先使用OpenCV写入临时视频（使用mp4v避免错误日志）
            temp_path = self.output_video_path.with_suffix('.temp.mp4')
            
            fourcc = cv2.VideoWriter_fourcc(*'mp4v')
            fps = 10.0  # 默认10 FPS
            video_writer = cv2.VideoWriter(
                str(temp_path),
                fourcc,
                fps,
                (width, height)
            )
            
            if not video_writer.isOpened():
                logger.error("无法创建临时视频写入器")
                return None
            
            # 写入所有帧
            for frame in self.frames:
                video_writer.write(frame)
            
            video_writer.release()
            logger.info("临时视频写入完成")
            
            # 使用ffmpeg转换为H.264格式
            success = await self._convert_to_h264(temp_path, self.output_video_path)
            
            # 删除临时文件
            try:
                temp_path.unlink()
            except:
                pass
            
            if not success:
                logger.error("视频转换为H.264失败")
                return None
            
            # 生成访问URL
            video_filename = self.output_video_path.name
            video_url = f"{settings.VIDEO_BASE_URL}/{video_filename}"
            
            logger.info(f"输出视频生成成功: {self.output_video_path}, URL={video_url}")
            
            # 清空帧列表释放内存
            self.frames.clear()
            
            return video_url
        
        except Exception as e:
            logger.error(f"生成输出视频失败: {e}", exc_info=True)
            return None
    
    async def _send_callback(
        self,
        count_actual: int,
        video_url: str,
        img_urls: Optional[List[str]] = None,
        error_message: Optional[str] = None
    ):
        """
        发送任务完成回调
        
        Args:
            count_actual: 实际点数
            video_url: 视频URL
            img_urls: 异常图片URL列表
            error_message: 错误消息（如果有）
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
                "taskId": self.task_id,
                "countActual": count_actual,
                "videoUrl": video_url,
                "imgUrls": img_urls or []
            }
            
            if error_message:
                callback_data["error"] = error_message
            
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
            
            # 构造ffmpeg命令
            cmd = [
                'ffmpeg',
                '-i', str(input_path),
                '-c:v', 'libx264',  # 使用H.264编码器
                '-preset', 'fast',  # 编码速度（fast/medium/slow）
                '-crf', '23',  # 质量参数（18-28，越小质量越好）
                '-y',  # 覆盖输出文件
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
