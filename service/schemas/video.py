# -*- coding: utf-8 -*-
"""
视频处理相关数据模型
定义视频流处理的请求和响应模型
"""

from typing import Optional, List, Dict, Any
from datetime import datetime
from pydantic import BaseModel, Field


class VideoStreamRequest(BaseModel):
    """视频流处理请求模型"""
    
    stream_id: str = Field(description="视频流ID")
    config: Optional[Dict[str, Any]] = Field(
        default=None,
        description="自定义配置（可覆盖默认配置）"
    )
    
    class Config:
        json_schema_extra = {
            "example": {
                "stream_id": "camera_001",
                "config": {
                    "ref_line": {
                        "point_a": [640, 0],
                        "point_b": [640, 1280]
                    }
                }
            }
        }


class VideoStreamResponse(BaseModel):
    """视频流处理响应模型"""
    
    stream_id: str = Field(description="视频流ID")
    status: str = Field(description="处理状态")
    message: str = Field(description="响应消息")
    timestamp: datetime = Field(default_factory=datetime.now, description="时间戳")
    
    class Config:
        json_schema_extra = {
            "example": {
                "stream_id": "camera_001",
                "status": "processing",
                "message": "视频流处理中",
                "timestamp": "2026-01-31T12:00:00"
            }
        }


class RealtimeVideoRequest(BaseModel):
    """实时视频HTTP提交请求模型"""

    task_id: str = Field(description="任务ID")
    stream_ip: str = Field(description="摄像头或公网映射IP")
    stream_port: str = Field(description="RTSP端口")
    username: str = Field(description="RTSP账号")
    password: str = Field(description="RTSP密码")
    start_time: str = Field(description="开始时间")
    end_time: str = Field(description="结束时间")
    need_video: Optional[bool] = Field(default=None, description="是否生成结果视频; 不传则使用REALTIME_NEED_RECORD")
    config: Optional[Dict[str, Any]] = Field(default=None, description="检测配置（可选）")

    class Config:
        json_schema_extra = {
            "example": {
                "task_id": "310",
                "stream_ip": "183.6.100.95",
                "stream_port": "1554",
                "username": "admin",
                "password": "Dn114477!",
                "start_time": "2026-05-20 15:28:00",
                "end_time": "2026-05-20 15:29:00",
                "need_video": True,
                "config": {},
            }
        }


class CountingStats(BaseModel):
    """点数统计数据模型"""
    
    task_id: str = Field(default="", description="任务ID", alias="taskId")
    forward_count: int = Field(default=0, description="正向通过数量")
    backward_count: int = Field(default=0, description="反向通过数量")
    net_count: int = Field(default=0, description="净通过数量（正向-反向）")
    total_tracked: int = Field(default=0, description="总跟踪目标数")
    is_crowded: bool = Field(default=False, description="是否拥挤")
    frame_count: int = Field(default=0, description="已处理帧数")
    timestamp: datetime = Field(default_factory=datetime.now, description="统计时间")
    
    class Config:
        populate_by_name = True  # 允许使用字段名或别名
        json_encoders = {
            datetime: lambda v: v.isoformat()
        }
        json_schema_extra = {
            "example": {
                "taskId": "12345",
                "forward_count": 120,
                "backward_count": 5,
                "net_count": 115,
                "total_tracked": 15,
                "is_crowded": False,
                "frame_count": 5000,
                "timestamp": "2026-01-31T12:00:00"
            }
        }


class DetectionObject(BaseModel):
    """检测对象模型"""
    
    track_id: int = Field(description="跟踪ID")
    class_name: str = Field(description="类别名称")
    confidence: float = Field(description="置信度")
    bbox: List[float] = Field(description="边界框坐标 [x1, y1, x2, y2]")
    center: List[float] = Field(description="中心点坐标 [cx, cy]")
    
    class Config:
        json_schema_extra = {
            "example": {
                "track_id": 1,
                "class_name": "pig",
                "confidence": 0.95,
                "bbox": [100.5, 200.3, 150.2, 250.8],
                "center": [125.35, 225.55]
            }
        }


class FrameData(BaseModel):
    """帧数据模型"""
    
    frame_id: int = Field(description="帧ID")
    timestamp: datetime = Field(default_factory=datetime.now, description="时间戳")
    detections: List[DetectionObject] = Field(default=[], description="检测对象列表")
    stats: CountingStats = Field(description="统计数据")
    
    class Config:
        json_schema_extra = {
            "example": {
                "frame_id": 1000,
                "timestamp": "2026-01-31T12:00:00",
                "detections": [],
                "stats": {
                    "forward_count": 120,
                    "backward_count": 5,
                    "net_count": 115
                }
            }
        }


class WebSocketMessage(BaseModel):
    """WebSocket消息模型"""
    
    type: str = Field(description="消息类型: frame_data, stats, error, heartbeat")
    data: Optional[Dict[str, Any]] = Field(default=None, description="消息数据")
    timestamp: datetime = Field(default_factory=datetime.now, description="时间戳")
    
    class Config:
        json_encoders = {
            datetime: lambda v: v.isoformat()
        }
        json_schema_extra = {
            "example": {
                "type": "stats",
                "data": {
                    "forward_count": 120,
                    "backward_count": 5,
                    "net_count": 115
                },
                "timestamp": "2026-01-31T12:00:00"
            }
        }


class ActiveStreamsData(BaseModel):
    """活动实时流数据"""

    active_streams: List[str] = Field(default_factory=list, description="活动流ID列表")
    total_count: int = Field(description="活动流数量")
    system_status: Dict[str, Any] = Field(default_factory=dict, description="系统状态")


class ActiveStreamsResponse(BaseModel):
    """活动实时流响应"""

    success: bool = Field(default=True, description="请求是否成功")
    message: str = Field(default="success", description="响应消息")
    data: ActiveStreamsData = Field(description="活动流数据")


class CapacityStatusData(BaseModel):
    """服务器容量状态数据"""

    can_accept_new_stream: bool = Field(description="是否可接受新流")
    reason: str = Field(description="容量判断原因")
    active_streams: int = Field(description="当前活动流数量")
    max_concurrent_streams: int = Field(description="最大并发流数量")
    system_memory_percent: float = Field(description="系统内存占用百分比")
    process_memory_mb: float = Field(description="当前进程内存占用MB")
    available_slots: int = Field(description="剩余并发槽位")


class CapacityStatusResponse(BaseModel):
    """服务器容量状态响应"""

    success: bool = Field(default=True, description="请求是否成功")
    message: str = Field(default="success", description="响应消息")
    data: CapacityStatusData = Field(description="容量状态数据")
