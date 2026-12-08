# -*- coding: utf-8 -*-
"""
日志系统模块
提供统一的日志记录功能
"""

import sys
import logging
from datetime import datetime
from pathlib import Path
from logging.handlers import RotatingFileHandler
from typing import Optional

from .config import settings


class TimestampFormatter(logging.Formatter):
    def formatTime(self, record, datefmt=None):
        return datetime.fromtimestamp(record.created).astimezone().isoformat(timespec="milliseconds")


class ColoredFormatter(TimestampFormatter):
    """彩色日志格式化器"""
    
    # ANSI颜色码
    COLORS = {
        'DEBUG': '\033[36m',    # 青色
        'INFO': '\033[32m',     # 绿色
        'WARNING': '\033[33m',  # 黄色
        'ERROR': '\033[31m',    # 红色
        'CRITICAL': '\033[35m', # 紫色
        'RESET': '\033[0m'      # 重置
    }
    
    def format(self, record):
        original_level = record.levelname
        log_color = self.COLORS.get(original_level, self.COLORS['RESET'])
        try:
            record.levelname = f"{log_color}{original_level}{self.COLORS['RESET']}"
            return super().format(record)
        finally:
            record.levelname = original_level


class EnsureDirRotatingFileHandler(RotatingFileHandler):
    """Rotating handler that recreates its directory if runtime cleanup removed it."""

    def emit(self, record: logging.LogRecord) -> None:
        try:
            Path(self.baseFilename).parent.mkdir(parents=True, exist_ok=True)
            if self.stream is None:
                self.stream = self._open()
            super().emit(record)
        except FileNotFoundError:
            # A concurrent cleanup/rotation may remove the directory between
            # mkdir and open; recreate it and retry once.
            Path(self.baseFilename).parent.mkdir(parents=True, exist_ok=True)
            self.stream = self._open()
            super().emit(record)


def setup_logger(
    name: str,
    log_file: Optional[str] = None,
    level: Optional[str] = None
) -> logging.Logger:
    """
    设置日志记录器
    
    Args:
        name: 日志记录器名称
        log_file: 日志文件路径（相对于LOG_DIR）
        level: 日志级别
    
    Returns:
        配置好的日志记录器
    """
    logger = logging.getLogger(name)
    logger.propagate = False
    
    # 如果已经配置过，直接返回
    if logger.handlers:
        return logger
    
    # 设置日志级别
    log_level = level or settings.log_level
    logger.setLevel(getattr(logging, log_level.upper()))
    
    # 日志格式
    log_format = '%(asctime)s - %(name)s - %(levelname)s - pid=%(process)d thread=%(threadName)s - %(message)s'
    date_format = '%Y-%m-%d %H:%M:%S'
    
    # 控制台处理器（带颜色）
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(logging.DEBUG)
    formatter_type = ColoredFormatter if sys.stdout.isatty() else TimestampFormatter
    console_formatter = formatter_type(log_format, date_format)
    console_handler.setFormatter(console_formatter)
    logger.addHandler(console_handler)
    
    # 文件处理器（如果指定了日志文件）
    if log_file:
        log_path = settings.get_absolute_path(settings.log_dir) / log_file
        log_path.parent.mkdir(parents=True, exist_ok=True)
        
        file_handler = EnsureDirRotatingFileHandler(
            log_path,
            maxBytes=settings.log_file_max_bytes,
            backupCount=settings.log_file_backup_count,
            encoding='utf-8'
        )
        file_handler.setLevel(logging.DEBUG)
        file_formatter = TimestampFormatter(log_format, date_format)
        file_handler.setFormatter(file_formatter)
        logger.addHandler(file_handler)
    
    return logger


def get_logger(name: str) -> logging.Logger:
    """
    获取日志记录器（便捷函数）
    
    Args:
        name: 日志记录器名称
    
    Returns:
        日志记录器
    """
    return setup_logger(name, log_file=f"{name}.log")


# 创建默认日志记录器
default_logger = setup_logger("service", log_file="service.log")
