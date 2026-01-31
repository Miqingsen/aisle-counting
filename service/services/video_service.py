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
from typing import Optional, Tuple, Dict, Any
from datetime import datetime

from service.core.logger import get_logger
from service.core.exceptions import VideoStreamException
from service.schemas.video import CountingStats
from service.engine.detection_engine import DetectionEngine

logger = get_logger("video_service")


class VideoProcessingService:
    """视频处理服务类"""
    
    def __init__(self, stream_id: str):
        """
        初始化视频处理服务
        
        Args:
            stream_id: 视频流ID
        """
        self.stream_id = stream_id
        self.is_running = False
        self.frame_count = 0
        self.detection_engine: Optional[DetectionEngine] = None
        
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
            
            self.is_running = True
            self.frame_count = 0
            
            logger.info(f"视频处理服务启动成功: stream_id={self.stream_id}")
        
        except Exception as e:
            logger.error(f"启动视频处理服务失败: {e}", exc_info=True)
            raise VideoStreamException(f"启动服务失败: {str(e)}")
    
    async def stop(self):
        """停止视频处理服务"""
        try:
            logger.info(f"停止视频处理服务: stream_id={self.stream_id}")
            
            self.is_running = False
            
            if self.detection_engine:
                await self.detection_engine.cleanup()
            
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
    
    def _decode_frame(self, frame_data: bytes) -> Optional[np.ndarray]:
        """
        解码视频帧
        
        Args:
            frame_data: 视频帧字节流
        
        Returns:
            numpy数组格式的图像
        """
        try:
            # 将字节流转换为numpy数组
            nparr = np.frombuffer(frame_data, np.uint8)
            
            # 解码图像
            frame = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
            
            return frame
        
        except Exception as e:
            logger.error(f"解码视频帧失败: {e}")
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
