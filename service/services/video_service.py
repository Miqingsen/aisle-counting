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
import numpy as np
import httpx
import subprocess
import tempfile
from typing import Optional, Tuple, Dict, Any, List
from datetime import datetime
from pathlib import Path

from service.core.logger import get_logger
from service.core.exceptions import VideoStreamException
from service.core.stream_decoder import StreamDecoder
from service.core.config import Settings
from service.schemas.video import CountingStats
from service.engine.detection_engine import DetectionEngine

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
        self.is_running = False
        self.frame_count = 0
        self.detection_engine: Optional[DetectionEngine] = None
        self.stream_decoder = StreamDecoder()  # 初始化流解码器
        
        # 视频保存相关
        self.frames: List[np.ndarray] = []  # 保存处理后的帧
        self.video_writer: Optional[cv2.VideoWriter] = None
        self.video_path: Optional[Path] = None
        self.fps: float = 10.0  # 默认帧率
        
        logger.info(f"初始化视频处理服务: stream_id={stream_id}")
    
    async def start(self, config: Optional[Dict[str, Any]] = None):
        """
        启动视频处理服务
        
        Args:
            config: 自定义配置
        """
        try:
            logger.info(f"启动视频处理服务: stream_id={self.stream_id}")
            
            # 初始化检测引擎
            self.detection_engine = DetectionEngine(config)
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
            
            self.is_running = True
            self.frame_count = 0
            
            logger.info(f"视频处理服务启动成功: stream_id={self.stream_id}, video_path={self.video_path}")
        
        except Exception as e:
            logger.error(f"启动视频处理服务失败: {e}", exc_info=True)
            raise VideoStreamException(f"启动服务失败: {str(e)}")
    
    async def stop(self):
        """停止视频处理服务"""
        try:
            logger.info(f"停止视频处理服务: stream_id={self.stream_id}")
            
            self.is_running = False
            
            # 获取最终统计数据
            final_stats = None
            if self.detection_engine:
                final_stats = await self.detection_engine.get_stats()
                await self.detection_engine.cleanup()
            
            # 生成视频文件
            video_url = await self._generate_video()
            
            # 调用回调接口（使用stream_id作为taskId）
            if video_url:
                await self._send_callback(
                    task_id=self.stream_id,  # 直接使用stream_id作为taskId
                    count_actual=final_stats.net_count if final_stats else 0,
                    video_url=video_url
                )
            
            logger.info(f"视频处理服务已停止: stream_id={self.stream_id}")
        
        except Exception as e:
            logger.error(f"停止视频处理服务失败: {e}", exc_info=True)
    
    async def process_frame(
        self,
        frame_data: bytes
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
            # 将字节流转换为numpy数组
            frame = self._decode_frame(frame_data)
            if frame is None:
                logger.warning("帧解码失败")
                return None, None
            
            # 使用检测引擎处理帧
            processed_frame, stats = await self.detection_engine.process_frame(frame)
            
            # 更新帧计数
            self.frame_count += 1
            stats.frame_count = self.frame_count
            
            # 保存处理后的帧（用于后续生成视频）
            self.frames.append(processed_frame.copy())
            
            # 将处理后的帧编码为字节流
            encoded_frame = self._encode_frame(processed_frame)
            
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
            success, buffer = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, 85])
            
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
        生成视频文件（使用ffmpeg生成H.264视频）
        
        Returns:
            视频访问URL
        """
        try:
            if not self.frames or not self.video_path:
                logger.warning("没有帧数据或视频路径未设置，跳过视频生成")
                return None
            
            logger.info(f"开始生成视频: 帧数={len(self.frames)}, 路径={self.video_path}")
            
            # 获取第一帧的尺寸
            height, width = self.frames[0].shape[:2]
            
            # 先使用OpenCV写入临时视频（使用mp4v避免错误日志）
            temp_path = self.video_path.with_suffix('.temp.mp4')
            
            fourcc = cv2.VideoWriter_fourcc(*'mp4v')
            video_writer = cv2.VideoWriter(
                str(temp_path),
                fourcc,
                self.fps,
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
            success = await self._convert_to_h264(temp_path, self.video_path)
            
            # 删除临时文件
            try:
                temp_path.unlink()
            except:
                pass
            
            if not success:
                logger.error("视频转换为H.264失败")
                return None
            
            # 生成访问URL
            video_url = f"{settings.VIDEO_BASE_URL}/{self.video_path.name}"
            
            logger.info(f"视频生成成功: {self.video_path}, URL={video_url}")
            
            # 清空帧列表释放内存
            self.frames.clear()
            
            return video_url
        
        except Exception as e:
            logger.error(f"生成视频失败: {e}", exc_info=True)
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
                    result = response.json()
                    if result.get("code") == 200:
                        logger.info(f"回调成功: {result.get('msg')}")
                    else:
                        logger.warning(f"回调失败: code={result.get('code')}, msg={result.get('msg')}")
                else:
                    logger.error(f"回调请求失败: status_code={response.status_code}")
        
        except Exception as e:
            logger.error(f"发送回调失败: {e}", exc_info=True)
