# -*- coding: utf-8 -*-
"""
紧急内存保护管理器
当系统内存超过危险阈值时自动停止所有处理任务
"""

import asyncio
import psutil
from typing import Dict, Set, Callable, Awaitable
from datetime import datetime

from aisle_count.core.logger import get_logger
from aisle_count.core.config import Settings

logger = get_logger("emergency_memory_guard")
settings = Settings()


class EmergencyMemoryGuard:
    """紧急内存保护器"""
    
    _instance = None
    _lock = asyncio.Lock()
    
    def __new__(cls):
        """单例模式"""
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance
    
    def __init__(self):
        """初始化紧急内存保护器"""
        if hasattr(self, '_initialized'):
            return
        
        self._initialized = True
        self.threshold = settings.emergency_memory_threshold
        self.check_interval = settings.emergency_check_interval
        
        # 注册的清理回调函数
        self.cleanup_callbacks: Dict[str, Callable[[], Awaitable[None]]] = {}
        
        # 保护状态
        self.is_emergency = False
        self.last_check_time = None
        self.monitor_task = None
        
        logger.info(f"紧急内存保护器初始化: 阈值={self.threshold}%, 检查间隔={self.check_interval}秒")
    
    async def start_monitoring(self):
        """启动内存监控"""
        if self.monitor_task and not self.monitor_task.done():
            logger.warning("内存监控已经在运行")
            return
        
        logger.info("启动紧急内存监控")
        self.monitor_task = asyncio.create_task(self._monitor_loop())
    
    async def stop_monitoring(self):
        """停止内存监控"""
        if self.monitor_task:
            self.monitor_task.cancel()
            try:
                await self.monitor_task
            except asyncio.CancelledError:
                pass
            logger.info("紧急内存监控已停止")
    
    def register_cleanup_callback(self, name: str, callback: Callable[[], Awaitable[None]]):
        """
        注册清理回调函数
        
        Args:
            name: 回调函数名称（用于日志）
            callback: 异步清理函数
        """
        self.cleanup_callbacks[name] = callback
        logger.info(f"注册紧急清理回调: {name}")
    
    def unregister_cleanup_callback(self, name: str):
        """取消注册清理回调函数"""
        if name in self.cleanup_callbacks:
            del self.cleanup_callbacks[name]
            logger.info(f"取消注册紧急清理回调: {name}")
    
    async def _monitor_loop(self):
        """监控循环"""
        try:
            while True:
                await asyncio.sleep(self.check_interval)
                await self._check_memory()
        except asyncio.CancelledError:
            logger.info("监控循环被取消")
            raise
        except Exception as e:
            logger.error(f"监控循环异常: {e}", exc_info=True)
    
    async def _check_memory(self):
        """检查内存使用情况"""
        try:
            memory = psutil.virtual_memory()
            memory_percent = memory.percent
            self.last_check_time = datetime.now()
            
            # 如果超过阈值,触发紧急清理
            if memory_percent >= self.threshold and not self.is_emergency:
                logger.critical(
                    f"🚨 紧急内存保护触发! 当前内存使用: {memory_percent:.1f}% "
                    f"(阈值: {self.threshold}%) | "
                    f"已用: {memory.used / (1024**3):.2f}GB / 总计: {memory.total / (1024**3):.2f}GB"
                )
                await self._trigger_emergency_cleanup()
            
            # 如果内存降下来了,解除紧急状态
            elif memory_percent < self.threshold - 5 and self.is_emergency:
                logger.info(
                    f"✅ 内存已降至安全水平: {memory_percent:.1f}% "
                    f"(低于阈值{self.threshold - 5}%),解除紧急状态"
                )
                self.is_emergency = False
        
        except Exception as e:
            logger.error(f"检查内存失败: {e}", exc_info=True)
    
    async def _trigger_emergency_cleanup(self):
        """触发紧急清理"""
        async with self._lock:
            if self.is_emergency:
                return  # 已经在清理中
            
            self.is_emergency = True
            
            logger.critical(
                f"⚠️ 开始执行紧急清理! 已注册清理回调数: {len(self.cleanup_callbacks)}"
            )
            
            # 执行所有注册的清理回调
            cleanup_results = []
            callbacks_snapshot = list(self.cleanup_callbacks.items())
            for name, callback in callbacks_snapshot:
                try:
                    logger.info(f"执行紧急清理: {name}")
                    await callback()
                    cleanup_results.append(f"✅ {name}")
                except Exception as e:
                    logger.error(f"清理回调失败: {name}, error={e}", exc_info=True)
                    cleanup_results.append(f"❌ {name}: {e}")
            
            # 记录清理结果
            logger.critical(
                f"紧急清理完成! 结果:\n" + "\n".join(f"  {r}" for r in cleanup_results)
            )
            
            # 再次检查内存
            memory = psutil.virtual_memory()
            logger.critical(
                f"清理后内存: {memory.percent:.1f}% | "
                f"已用: {memory.used / (1024**3):.2f}GB / 总计: {memory.total / (1024**3):.2f}GB"
            )
    
    def get_status(self) -> dict:
        """获取保护器状态"""
        memory = psutil.virtual_memory()
        return {
            "is_emergency": self.is_emergency,
            "threshold": self.threshold,
            "current_memory_percent": memory.percent,
            "memory_used_gb": memory.used / (1024**3),
            "memory_total_gb": memory.total / (1024**3),
            "last_check_time": self.last_check_time.isoformat() if self.last_check_time else None,
            "registered_callbacks": list(self.cleanup_callbacks.keys())
        }


# 全局单例
_guard_instance = None


def get_emergency_guard() -> EmergencyMemoryGuard:
    """获取紧急内存保护器单例"""
    global _guard_instance
    if _guard_instance is None:
        _guard_instance = EmergencyMemoryGuard()
    return _guard_instance
