# -*- coding: utf-8 -*-
"""
任务排队管理器
"""

import asyncio
from collections import deque
from typing import Dict, Optional, Tuple
from datetime import datetime
from aisle_count.core.logger import get_logger

logger = get_logger("queue_manager")


class QueueManager:
    """任务排队管理器(单例)"""
    
    _instance = None
    
    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
        return cls._instance
    
    def __init__(self):
        if self._initialized:
            return
        
        self.history_queue: deque = deque()
        self.realtime_queue: deque = deque()
        
        self.history_events: Dict[str, asyncio.Event] = {}
        self.realtime_events: Dict[str, asyncio.Event] = {}
        
        self._lock = asyncio.Lock()
        self._initialized = True
        
        logger.info("排队管理器初始化完成")
    
    async def add_to_history_queue(self, task_id: str) -> int:
        """
        添加历史视频任务到队列
        
        Args:
            task_id: 任务ID
        
        Returns:
            队列位置(从1开始)
        """
        async with self._lock:
            self.history_queue.append({
                "task_id": task_id,
                "enqueue_time": datetime.now()
            })
            position = len(self.history_queue)
            
            event = asyncio.Event()
            self.history_events[task_id] = event
            
            logger.info(f"任务加入历史队列: task_id={task_id}, position={position}")
            return position
    
    async def add_to_realtime_queue(self, stream_id: str) -> int:
        """
        添加实时流到队列
        
        Args:
            stream_id: 流ID
        
        Returns:
            队列位置(从1开始)
        """
        async with self._lock:
            self.realtime_queue.append({
                "stream_id": stream_id,
                "enqueue_time": datetime.now()
            })
            position = len(self.realtime_queue)
            
            event = asyncio.Event()
            self.realtime_events[stream_id] = event
            
            logger.info(f"流加入实时队列: stream_id={stream_id}, position={position}")
            return position
    
    async def wait_for_history_slot(self, task_id: str, timeout: int = 600) -> bool:
        """
        等待历史视频处理槽位
        
        Args:
            task_id: 任务ID
            timeout: 超时时间(秒)
        
        Returns:
            是否成功获取槽位
        """
        if task_id not in self.history_events:
            return False
        
        try:
            await asyncio.wait_for(
                self.history_events[task_id].wait(),
                timeout=timeout
            )
            return True
        except asyncio.TimeoutError:
            logger.warning(f"历史任务排队超时: task_id={task_id}")
            await self.remove_from_history_queue(task_id)
            return False
    
    async def wait_for_realtime_slot(self, stream_id: str, timeout: int = 60) -> bool:
        """
        等待实时流处理槽位
        
        Args:
            stream_id: 流ID
            timeout: 超时时间(秒)
        
        Returns:
            是否成功获取槽位
        """
        if stream_id not in self.realtime_events:
            return False
        
        try:
            await asyncio.wait_for(
                self.realtime_events[stream_id].wait(),
                timeout=timeout
            )
            return True
        except asyncio.TimeoutError:
            logger.warning(f"实时流排队超时: stream_id={stream_id}")
            await self.remove_from_realtime_queue(stream_id)
            return False
    
    async def notify_next_history_task(self):
        """通知下一个历史视频任务"""
        async with self._lock:
            if not self.history_queue:
                return
            
            item = self.history_queue.popleft()
            task_id = item["task_id"]
            
            if task_id in self.history_events:
                self.history_events[task_id].set()
                logger.info(f"通知历史任务开始: task_id={task_id}")
    
    async def notify_next_realtime_stream(self):
        """通知下一个实时流"""
        async with self._lock:
            if not self.realtime_queue:
                return
            
            item = self.realtime_queue.popleft()
            stream_id = item["stream_id"]
            
            if stream_id in self.realtime_events:
                self.realtime_events[stream_id].set()
                logger.info(f"通知实时流开始: stream_id={stream_id}")
    
    async def remove_from_history_queue(self, task_id: str):
        """从历史队列移除任务"""
        async with self._lock:
            self.history_queue = deque([
                item for item in self.history_queue 
                if item["task_id"] != task_id
            ])
            self.history_events.pop(task_id, None)
            logger.info(f"任务已从历史队列移除: task_id={task_id}")
    
    async def remove_from_realtime_queue(self, stream_id: str):
        """从实时队列移除流"""
        async with self._lock:
            self.realtime_queue = deque([
                item for item in self.realtime_queue 
                if item["stream_id"] != stream_id
            ])
            self.realtime_events.pop(stream_id, None)
            logger.info(f"流已从实时队列移除: stream_id={stream_id}")
    
    async def get_history_position(self, task_id: str) -> int:
        """获取历史任务在队列中的位置"""
        async with self._lock:
            for i, item in enumerate(self.history_queue, 1):
                if item["task_id"] == task_id:
                    return i
            return 0
    
    async def get_realtime_position(self, stream_id: str) -> int:
        """获取实时流在队列中的位置"""
        async with self._lock:
            for i, item in enumerate(self.realtime_queue, 1):
                if item["stream_id"] == stream_id:
                    return i
            return 0
    
    def get_queue_stats(self) -> Dict:
        """获取队列统计信息"""
        return {
            "history_queue_size": len(self.history_queue),
            "realtime_queue_size": len(self.realtime_queue)
        }
    
    def estimate_wait_time(self, position: int, task_type: str, concurrent_tasks: int, avg_time: int) -> int:
        """
        预估等待时间
        
        Args:
            position: 队列位置
            task_type: 任务类型
            concurrent_tasks: 并发数
            avg_time: 平均处理时间
        
        Returns:
            预估等待时间(秒)
        """
        if position <= 0:
            return 0
        
        wait_time = ((position - 1) // concurrent_tasks + 1) * avg_time
        return wait_time


_queue_manager = None


def get_queue_manager() -> QueueManager:
    """获取排队管理器单例"""
    global _queue_manager
    if _queue_manager is None:
        _queue_manager = QueueManager()
    return _queue_manager
