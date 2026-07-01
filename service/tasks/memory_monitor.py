# -*- coding: utf-8 -*-
"""
内存监控工具
用于诊断和监控内存使用情况
"""

import psutil
import os
import gc
from typing import Dict
from aisle_count.core.logger import get_logger

logger = get_logger("memory_monitor")


class MemoryMonitor:
    """内存监控类"""
    
    def __init__(self):
        """初始化内存监控"""
        self.process = psutil.Process(os.getpid())
        self.initial_memory = self.get_memory_mb()
        logger.info(f"内存监控初始化: 当前内存={self.initial_memory:.2f} MB")
    
    def get_memory_mb(self) -> float:
        """
        获取当前进程内存占用（MB）
        
        Returns:
            内存占用（MB）
        """
        return self.process.memory_info().rss / 1024 / 1024
    
    def get_memory_percent(self) -> float:
        """
        获取当前进程内存占用百分比
        
        Returns:
            内存占用百分比
        """
        return self.process.memory_percent()
    
    def get_memory_stats(self) -> Dict:
        """
        获取详细内存统计信息
        
        Returns:
            内存统计字典
        """
        mem_info = self.process.memory_info()
        return {
            "rss_mb": mem_info.rss / 1024 / 1024,  # 物理内存
            "vms_mb": mem_info.vms / 1024 / 1024,  # 虚拟内存
            "percent": self.process.memory_percent(),
            "available_mb": psutil.virtual_memory().available / 1024 / 1024,
            "total_mb": psutil.virtual_memory().total / 1024 / 1024,
        }
    
    def log_memory_usage(self, tag: str = ""):
        """
        记录内存使用情况
        
        Args:
            tag: 标签，用于标识调用位置
        """
        stats = self.get_memory_stats()
        logger.info(
            f"[内存监控] {tag}: "
            f"RSS={stats['rss_mb']:.2f}MB, "
            f"VMS={stats['vms_mb']:.2f}MB, "
            f"Percent={stats['percent']:.2f}%, "
            f"Available={stats['available_mb']:.2f}MB"
        )
    
    def check_memory_threshold(self, threshold_mb: float) -> bool:
        """
        检查内存是否超过阈值
        
        Args:
            threshold_mb: 阈值（MB）
        
        Returns:
            是否超过阈值
        """
        current_mb = self.get_memory_mb()
        if current_mb > threshold_mb:
            logger.warning(
                f"内存超过阈值: 当前={current_mb:.2f}MB, 阈值={threshold_mb:.2f}MB"
            )
            return True
        return False
    
    def force_gc(self):
        """强制垃圾回收"""
        before_mb = self.get_memory_mb()
        gc.collect()
        after_mb = self.get_memory_mb()
        freed_mb = before_mb - after_mb
        logger.info(f"强制垃圾回收: 释放了{freed_mb:.2f}MB内存")


# 全局内存监控实例
_memory_monitor = None


def get_memory_monitor() -> MemoryMonitor:
    """获取全局内存监控实例"""
    global _memory_monitor
    if _memory_monitor is None:
        _memory_monitor = MemoryMonitor()
    return _memory_monitor
