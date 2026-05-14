"""
业务逻辑服务层
提供业务逻辑处理，连接API层和引擎层
"""

from .video_service import VideoProcessingService

__all__ = ["VideoProcessingService"]
