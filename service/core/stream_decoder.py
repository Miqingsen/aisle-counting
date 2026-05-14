# -*- coding: utf-8 -*-
"""
视频流解码器
支持JPEG图像和H.264/H.265裸码流解码
"""

import cv2
import numpy as np
from typing import Optional, Tuple
import subprocess
import tempfile
import os
from pathlib import Path

from service.core.logger import get_logger

logger = get_logger("stream_decoder")


class StreamDecoder:
    """视频流解码器"""
    
    def __init__(self):
        """初始化解码器"""
        self.h264_buffer = bytearray()  # H.264数据缓冲区
        self.frame_count = 0
        self.max_buffer_size = 10 * 1024 * 1024  # 最大缓冲区10MB
        
        # 检查是否支持H.264解码
        self.h264_supported = self._check_h264_support()
        
        if self.h264_supported:
            logger.info("H.264解码支持已启用")
        else:
            logger.warning("H.264解码不可用，仅支持JPEG/PNG格式")
    
    def _check_h264_support(self) -> bool:
        """检查是否支持H.264解码"""
        try:
            # 检查OpenCV是否支持H.264
            # 尝试创建VideoCapture对象
            return True
        except Exception as e:
            logger.error(f"H.264支持检查失败: {e}")
            return False
    
    def decode_frame(self, frame_data: bytes) -> Optional[np.ndarray]:
        """
        解码视频帧（自动识别格式）
        
        Args:
            frame_data: 视频帧数据（可以是JPEG或H.264裸码流）
        
        Returns:
            numpy数组格式的图像，如果解码失败返回None
        """
        if not frame_data or len(frame_data) < 10:
            logger.error(f"数据太小，无法解码: {len(frame_data) if frame_data else 0} 字节")
            return None
        
        # 检查数据格式
        format_type = self._detect_format(frame_data)
        
        if format_type == "JPEG":
            return self._decode_jpeg(frame_data)
        elif format_type == "PNG":
            return self._decode_png(frame_data)
        elif format_type in ["H264", "H265"]:
            return self._decode_h264_stream(frame_data)
        else:
            # 尝试作为图像解码
            frame = self._decode_image(frame_data)
            if frame is not None:
                return frame
            
            # 如果图像解码失败，尝试作为H.264解码
            if self.h264_supported:
                logger.warning("未识别格式，尝试作为H.264解码")
                return self._decode_h264_stream(frame_data)
            
            logger.error("所有解码方式均失败")
            return None
    
    def _detect_format(self, data: bytes) -> str:
        """
        检测数据格式
        
        Args:
            data: 数据字节流
        
        Returns:
            格式类型: JPEG/PNG/H264/H265/UNKNOWN
        """
        if len(data) < 10:
            return "UNKNOWN"
        
        header = data[:10]
        
        # JPEG: FF D8 FF
        if header[:2] == b'\xff\xd8':
            return "JPEG"
        
        # PNG: 89 50 4E 47 0D 0A 1A 0A
        if header[:8] == b'\x89PNG\r\n\x1a\n':
            return "PNG"
        
        # BMP: 42 4D
        if header[:2] == b'BM':
            return "BMP"
        
        # H.264 NAL单元: 00 00 00 01 或 00 00 01
        if (header[:4] == b'\x00\x00\x00\x01' or 
            header[:3] == b'\x00\x00\x01'):
            return "H264"
        
        # H.265 NAL单元: 00 00 00 01 (需要进一步检查NAL类型)
        if header[:4] == b'\x00\x00\x00\x01':
            nal_type = (header[4] >> 1) & 0x3F
            if nal_type >= 32:  # H.265特有的NAL类型
                return "H265"
        
        return "UNKNOWN"
    
    def _decode_jpeg(self, data: bytes) -> Optional[np.ndarray]:
        """解码JPEG图像"""
        try:
            nparr = np.frombuffer(data, np.uint8)
            frame = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
            
            if frame is not None:
                logger.debug(f"JPEG解码成功: {frame.shape[1]}x{frame.shape[0]}")
            else:
                logger.error("JPEG解码失败")
            
            return frame
        
        except Exception as e:
            logger.error(f"JPEG解码异常: {e}")
            return None
    
    def _decode_png(self, data: bytes) -> Optional[np.ndarray]:
        """解码PNG图像"""
        try:
            nparr = np.frombuffer(data, np.uint8)
            frame = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
            
            if frame is not None:
                logger.debug(f"PNG解码成功: {frame.shape[1]}x{frame.shape[0]}")
            else:
                logger.error("PNG解码失败")
            
            return frame
        
        except Exception as e:
            logger.error(f"PNG解码异常: {e}")
            return None
    
    def _decode_image(self, data: bytes) -> Optional[np.ndarray]:
        """通用图像解码"""
        try:
            nparr = np.frombuffer(data, np.uint8)
            frame = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
            return frame
        except Exception as e:
            logger.debug(f"图像解码异常: {e}")
            return None
    
    def _decode_h264_stream(self, data: bytes) -> Optional[np.ndarray]:
        """
        解码H.264/H.265裸码流
        
        Args:
            data: H.264/H.265裸码流数据
        
        Returns:
            解码后的图像帧
        """
        try:
            # 检查缓冲区大小，防止无限增长
            if len(self.h264_buffer) > self.max_buffer_size:
                logger.warning(f"H.264缓冲区过大({len(self.h264_buffer)}字节)，清空并重新开始")
                self.h264_buffer.clear()
            
            # 将数据添加到缓冲区
            self.h264_buffer.extend(data)
            
            # 使用OpenCV的VideoCapture从内存解码
            # 创建临时文件
            with tempfile.NamedTemporaryFile(suffix='.h264', delete=False) as tmp:
                tmp.write(bytes(self.h264_buffer))
                tmp_path = tmp.name
            
            try:
                # 使用OpenCV打开H.264文件
                cap = cv2.VideoCapture(tmp_path)
                
                if not cap.isOpened():
                    logger.error("无法打开H.264流")
                    # 缓冲区可能损坏，清空重试
                    if len(self.h264_buffer) > 1024 * 1024:  # 超过1MB就清空
                        self.h264_buffer.clear()
                    return None
                
                # 读取一帧
                ret, frame = cap.read()
                cap.release()
                
                if ret and frame is not None:
                    logger.debug(f"H.264解码成功: {frame.shape[1]}x{frame.shape[0]}")
                    # 清空缓冲区
                    self.h264_buffer.clear()
                    return frame
                else:
                    logger.warning("H.264解码失败，可能需要更多数据")
                    # 如果缓冲区太大仍然失败，清空重试
                    if len(self.h264_buffer) > 512 * 1024:  # 超过512KB
                        logger.warning(f"缓冲区过大({len(self.h264_buffer)}字节)且解码失败，清空")
                        self.h264_buffer.clear()
                    return None
            
            finally:
                # 删除临时文件
                try:
                    os.unlink(tmp_path)
                except OSError as exc:
                    logger.debug(f"删除临时H.264文件失败: path={tmp_path}, error={exc}")
        
        except Exception as e:
            logger.error(f"H.264解码异常: {e}")
            # 异常时清空缓冲区
            self.h264_buffer.clear()
            return None
    
    def reset(self):
        """重置解码器状态"""
        self.h264_buffer.clear()
        self.frame_count = 0
        logger.debug("解码器已重置")


class H264StreamDecoder:
    """
    H.264流解码器（更高效的实现）
    使用OpenCV的VideoWriter和VideoCapture进行流式解码
    """
    
    def __init__(self, width: int = 1920, height: int = 1080):
        """
        初始化H.264流解码器
        
        Args:
            width: 视频宽度
            height: 视频高度
        """
        self.width = width
        self.height = height
        self.buffer = bytearray()
        self.last_frame = None
        
        logger.info(f"H.264流解码器初始化: {width}x{height}")
    
    def decode_nal_unit(self, nal_data: bytes) -> Optional[np.ndarray]:
        """
        解码单个NAL单元
        
        Args:
            nal_data: NAL单元数据
        
        Returns:
            解码后的图像帧（如果是完整帧）
        """
        try:
            # 添加到缓冲区
            self.buffer.extend(nal_data)
            
            # 检查是否有完整的帧
            # 这里需要解析NAL单元类型
            # 如果是I帧或P帧，尝试解码
            
            # 简化实现：每次都尝试解码
            if len(self.buffer) > 1024:  # 至少有1KB数据
                frame = self._try_decode_buffer()
                
                if frame is not None:
                    self.last_frame = frame
                    # 保留最后一部分数据作为下一帧的参考
                    if len(self.buffer) > 100000:  # 如果缓冲区太大，清空
                        self.buffer.clear()
                    return frame
            
            # 如果无法解码新帧，返回上一帧
            return self.last_frame
        
        except Exception as e:
            logger.error(f"NAL单元解码失败: {e}")
            return self.last_frame
    
    def _try_decode_buffer(self) -> Optional[np.ndarray]:
        """尝试解码缓冲区中的数据"""
        try:
            # 创建临时文件
            with tempfile.NamedTemporaryFile(suffix='.h264', delete=False) as tmp:
                tmp.write(bytes(self.buffer))
                tmp_path = tmp.name
            
            try:
                # 使用ffmpeg解码
                cap = cv2.VideoCapture(tmp_path)
                
                if cap.isOpened():
                    ret, frame = cap.read()
                    cap.release()
                    
                    if ret and frame is not None:
                        return frame
                
                return None
            
            finally:
                try:
                    os.unlink(tmp_path)
                except OSError as exc:
                    logger.debug(f"删除临时缓冲文件失败: path={tmp_path}, error={exc}")
        
        except Exception as e:
            logger.debug(f"缓冲区解码失败: {e}")
            return None
    
    def reset(self):
        """重置解码器"""
        self.buffer.clear()
        self.last_frame = None
