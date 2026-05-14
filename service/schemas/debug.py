# -*- coding: utf-8 -*-
"""Debug endpoint response models."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class DebugLogEntry(BaseModel):
    """单条客户端请求调试日志。"""

    timestamp: str = Field(description="日志时间")
    type: str = Field(description="日志类型")
    stream_id: str = Field(description="视频流ID")
    data: dict[str, Any] = Field(default_factory=dict, description="日志数据")
    size: int | None = Field(default=None, description="数据大小")


class DebugLogsData(BaseModel):
    """调试日志列表数据。"""

    total: int = Field(description="返回日志条数")
    logs: list[DebugLogEntry] = Field(default_factory=list, description="日志列表")


class DebugLogsResponse(BaseModel):
    """调试日志列表响应。"""

    success: bool = Field(default=True, description="请求是否成功")
    data: DebugLogsData = Field(description="响应数据")


class DebugFrameStats(BaseModel):
    """帧日志统计。"""

    total_frames: int = Field(description="帧日志数量")
    avg_size_bytes: int = Field(description="平均帧大小，单位字节")
    avg_size_kb: float = Field(description="平均帧大小，单位KB")


class DebugLogStatsData(BaseModel):
    """调试日志统计数据。"""

    total_logs: int = Field(description="日志总数")
    type_counts: dict[str, int] = Field(default_factory=dict, description="按日志类型统计")
    stream_counts: dict[str, int] = Field(default_factory=dict, description="按流ID统计")
    frame_stats: DebugFrameStats = Field(description="帧日志统计")


class DebugLogStatsResponse(BaseModel):
    """调试日志统计响应。"""

    success: bool = Field(default=True, description="请求是否成功")
    data: DebugLogStatsData = Field(description="响应数据")
