"""
并发控制管理器 - 防止过载和资源耗尽
"""
import asyncio
import psutil
from typing import Dict, Optional
from datetime import datetime
import logging

logger = logging.getLogger(__name__)


class ConcurrencyManager:
    """
    并发控制管理器
    
    功能:
    1. 限制最大并发流数量
    2. 监控系统内存使用
    3. 跟踪每个流的资源占用
    4. 提供流状态查询
    """
    
    def __init__(
        self, 
        max_concurrent_streams: int = 4,
        max_system_memory_percent: float = 70.0,
        stream_memory_limit_mb: int = 1024,
        memory_safety_buffer: float = 15.0
    ):
        """
        初始化并发管理器
        
        Args:
            max_concurrent_streams: 最大并发流数量
            max_system_memory_percent: 系统内存使用上限(%)
            stream_memory_limit_mb: 单个流内存上限(MB)
            memory_safety_buffer: 安全缓冲区(%)，为已有流增长预留
        """
        self.max_concurrent_streams = max_concurrent_streams
        self.max_system_memory_percent = max_system_memory_percent
        self.stream_memory_limit_mb = stream_memory_limit_mb
        self.memory_safety_buffer = memory_safety_buffer
        
        # 活跃流追踪 {stream_id: {"start_time": datetime, "memory_mb": float}}
        self.active_streams: Dict[str, dict] = {}
        
        # 并发锁
        self._lock = asyncio.Lock()
        
        # 系统进程
        self.process = psutil.Process()
        
        logger.info(
            f"并发管理器已初始化: "
            f"最大并发={max_concurrent_streams}, "
            f"内存上限={max_system_memory_percent}%, "
            f"安全缓冲={memory_safety_buffer}%, "
            f"单流内存限制={stream_memory_limit_mb}MB"
        )
    
    async def can_accept_new_stream(self) -> tuple[bool, str]:
        """
        检查是否可以接受新的流连接
        
        使用三层检查 + 动态缓冲区策略:
        1. 并发数量限制
        2. 系统内存实时检查 (带缓冲区)
        3. 进程内存预估检查 (考虑已有流的增长)
        
        Returns:
            (是否可以接受, 原因说明)
        """
        async with self._lock:
            # 1. 检查并发数量
            active_count = len(self.active_streams)
            if active_count >= self.max_concurrent_streams:
                return False, f"已达到最大并发数({self.max_concurrent_streams}), 当前活跃流: {active_count}"
            
            # 2. 检查系统内存 (使用更严格的阈值,预留缓冲区)
            memory_percent = psutil.virtual_memory().percent
            
            # 动态计算安全阈值: 基础阈值 - 缓冲区
            # 例如: 70% - 15% = 55% 时就开始限制
            safe_threshold = self.max_system_memory_percent
            
            # 如果已有活跃流,预留缓冲区给它们增长
            if active_count > 0:
                # 每个活跃流预留一部分缓冲
                buffer_per_stream = self.memory_safety_buffer / self.max_concurrent_streams
                active_buffer = buffer_per_stream * active_count
                safe_threshold = self.max_system_memory_percent - active_buffer
                
                logger.debug(
                    f"内存检查: 当前{memory_percent:.1f}%, "
                    f"安全阈值{safe_threshold:.1f}% "
                    f"(基础{self.max_system_memory_percent}% - 活跃流缓冲{active_buffer:.1f}%)"
                )
            
            if memory_percent >= safe_threshold:
                return False, (
                    f"系统内存使用率过高({memory_percent:.1f}% >= 安全阈值{safe_threshold:.1f}%), "
                    f"已为{active_count}个活跃流预留{self.memory_safety_buffer}%缓冲区"
                )
            
            # 3. 检查进程内存预估
            process_memory_mb = self.process.memory_info().rss / (1024 * 1024)
            total_memory_mb = psutil.virtual_memory().total / (1024 * 1024)
            
            # 预估新流 + 已有流可能的增长
            estimated_new_stream = self.stream_memory_limit_mb
            estimated_existing_growth = active_count * (self.stream_memory_limit_mb * 0.5)  # 假设已有流可能增长50%
            estimated_total = process_memory_mb + estimated_new_stream + estimated_existing_growth
            estimated_percent = (estimated_total / total_memory_mb) * 100
            
            if estimated_percent >= self.max_system_memory_percent:
                return False, (
                    f"预计内存不足: "
                    f"当前{process_memory_mb:.1f}MB + 新流{estimated_new_stream}MB + "
                    f"已有流增长{estimated_existing_growth:.1f}MB = {estimated_total:.1f}MB "
                    f"({estimated_percent:.1f}% > {self.max_system_memory_percent}%)"
                )
            
            return True, (
                f"可接受新流(活跃 {active_count}/{self.max_concurrent_streams}, "
                f"内存 {memory_percent:.1f}%, 安全阈值 {safe_threshold:.1f}%)"
            )
    
    async def register_stream(self, stream_id: str) -> bool:
        """
        注册新的流连接
        
        Args:
            stream_id: 流ID
            
        Returns:
            是否注册成功
        """
        can_accept, reason = await self.can_accept_new_stream()
        
        if not can_accept:
            logger.warning(f"拒绝新流 {stream_id}: {reason}")
            return False
        
        async with self._lock:
            if stream_id in self.active_streams:
                logger.warning(f"流 {stream_id} 已存在,将覆盖")
            
            self.active_streams[stream_id] = {
                "start_time": datetime.now(),
                "memory_mb": 0.0,
                "frame_count": 0
            }
            
            logger.info(f"✓ 注册新流: {stream_id}, {reason}")
            return True
    
    async def unregister_stream(self, stream_id: str):
        """
        注销流连接
        
        Args:
            stream_id: 流ID
        """
        async with self._lock:
            if stream_id in self.active_streams:
                stream_info = self.active_streams.pop(stream_id)
                duration = (datetime.now() - stream_info["start_time"]).total_seconds()
                logger.info(
                    f"✓ 注销流: {stream_id}, "
                    f"运行时长={duration:.1f}秒, "
                    f"处理帧数={stream_info['frame_count']}, "
                    f"当前活跃流={len(self.active_streams)}"
                )
            else:
                logger.warning(f"尝试注销不存在的流: {stream_id}")
    
    async def update_stream_stats(self, stream_id: str, frame_count: int = None, memory_mb: float = None):
        """
        更新流的统计信息
        
        Args:
            stream_id: 流ID
            frame_count: 当前帧数
            memory_mb: 当前内存占用(MB)
        """
        async with self._lock:
            if stream_id in self.active_streams:
                if frame_count is not None:
                    self.active_streams[stream_id]["frame_count"] = frame_count
                if memory_mb is not None:
                    self.active_streams[stream_id]["memory_mb"] = memory_mb
    
    async def check_stream_memory(self, stream_id: str) -> tuple[bool, str]:
        """
        检查单个流的内存是否超限
        
        Args:
            stream_id: 流ID
            
        Returns:
            (是否正常, 状态描述)
        """
        async with self._lock:
            if stream_id not in self.active_streams:
                return True, "流不存在"
            
            stream_memory = self.active_streams[stream_id].get("memory_mb", 0)
            if stream_memory > self.stream_memory_limit_mb:
                return False, f"流内存超限({stream_memory:.1f}MB > {self.stream_memory_limit_mb}MB)"
            
            return True, f"内存正常({stream_memory:.1f}MB)"
    
    def get_active_stream_count(self) -> int:
        """获取当前活跃流数量"""
        return len(self.active_streams)
    
    def get_system_status(self) -> dict:
        """
        获取系统状态
        
        Returns:
            系统状态字典
        """
        memory = psutil.virtual_memory()
        process_memory = self.process.memory_info().rss / (1024 * 1024)
        
        return {
            "active_streams": len(self.active_streams),
            "max_concurrent_streams": self.max_concurrent_streams,
            "system_memory_percent": memory.percent,
            "system_memory_available_mb": memory.available / (1024 * 1024),
            "process_memory_mb": process_memory,
            "can_accept_more": len(self.active_streams) < self.max_concurrent_streams,
            "streams": {
                stream_id: {
                    "duration_seconds": (datetime.now() - info["start_time"]).total_seconds(),
                    "frame_count": info.get("frame_count", 0),
                    "memory_mb": info.get("memory_mb", 0)
                }
                for stream_id, info in self.active_streams.items()
            }
        }
    
    async def log_status(self):
        """记录当前状态到日志"""
        status = self.get_system_status()
        logger.info(
            f"[并发状态] "
            f"活跃流: {status['active_streams']}/{status['max_concurrent_streams']}, "
            f"系统内存: {status['system_memory_percent']:.1f}%, "
            f"进程内存: {status['process_memory_mb']:.1f}MB"
        )


# 全局单例
_concurrency_manager: Optional[ConcurrencyManager] = None


def get_concurrency_manager() -> ConcurrencyManager:
    """获取全局并发管理器实例"""
    global _concurrency_manager
    if _concurrency_manager is None:
        from aisle_count.core.config import settings
        _concurrency_manager = ConcurrencyManager(
            max_concurrent_streams=settings.max_concurrent_streams,
            max_system_memory_percent=settings.max_system_memory_percent,
            stream_memory_limit_mb=settings.stream_memory_limit_mb,
            memory_safety_buffer=settings.memory_safety_buffer_percent
        )
    return _concurrency_manager
