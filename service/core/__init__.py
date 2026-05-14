"""
核心配置模块
包含配置管理、日志系统、异常处理等核心功能
"""

from .config import settings
from .logger import get_logger

__all__ = ["settings", "get_logger"]
