# -*- coding: utf-8 -*-
"""
视频处理配置参数模型
定义所有可配置的检测、跟踪、计数参数
"""

from typing import Optional, List, Tuple
from pydantic import BaseModel, Field


class RefLineConfig(BaseModel):
    """参考线配置"""
    
    point_a: List[int] = Field(
        description="参考线起点坐标 [x, y]",
        example=[640, 0]
    )
    point_b: List[int] = Field(
        description="参考线终点坐标 [x, y]",
        example=[640, 1280]
    )
    
    class Config:
        json_schema_extra = {
            "example": {
                "point_a": [640, 0],
                "point_b": [640, 1280]
            }
        }


class DetectorConfig(BaseModel):
    """检测器配置"""
    
    conf_thr: Optional[float] = Field(
        default=None,
        ge=0.0,
        le=1.0,
        description="检测置信度阈值 (0.0-1.0)，只有置信度大于此值的检测结果才会被保留"
    )
    model_size: Optional[int] = Field(
        default=None,
        description="模型尺寸: 640 或 1280"
    )
    
    class Config:
        json_schema_extra = {
            "example": {
                "conf_thr": 0.6,
                "model_size": 640
            }
        }


class TrackerConfig(BaseModel):
    """跟踪器配置"""
    
    iou_weight: Optional[float] = Field(
        default=None,
        ge=0.0,
        le=1.0,
        description="IoU在跟踪匹配中的权重系数"
    )
    dist_weight: Optional[float] = Field(
        default=None,
        ge=0.0,
        le=1.0,
        description="中心点距离在跟踪匹配中的权重系数"
    )
    iou_assign_thresh: Optional[float] = Field(
        default=None,
        ge=0.0,
        le=1.0,
        description="IoU匹配阈值，用于判断是否为同一目标"
    )
    max_missing_frames: Optional[int] = Field(
        default=None,
        ge=1,
        description="目标最大丢失帧数，超过此值将认为目标消失"
    )
    smooth_alpha: Optional[float] = Field(
        default=None,
        ge=0.0,
        le=1.0,
        description="轨迹平滑系数，控制轨迹预测的平滑程度"
    )
    min_new_track_score: Optional[float] = Field(
        default=None,
        ge=0.0,
        le=1.0,
        description="新目标最小置信度分数"
    )
    
    class Config:
        json_schema_extra = {
            "example": {
                "iou_weight": 0.8,
                "dist_weight": 0.2,
                "iou_assign_thresh": 0.5,
                "max_missing_frames": 25,
                "smooth_alpha": 0.8,
                "min_new_track_score": 0.6
            }
        }


class FilterConfig(BaseModel):
    """目标过滤器配置"""
    
    min_center_dist: Optional[float] = Field(
        default=None,
        ge=0.0,
        description="目标中心点最小间距（像素），用于去重处理"
    )
    max_area_factor: Optional[float] = Field(
        default=None,
        ge=0.0,
        description="目标最大面积因子"
    )
    nms_iou_thresh: Optional[float] = Field(
        default=None,
        ge=0.0,
        le=1.0,
        description="非极大值抑制的IoU阈值"
    )
    
    class Config:
        json_schema_extra = {
            "example": {
                "min_center_dist": 15,
                "max_area_factor": 10.0,
                "nms_iou_thresh": 0.5
            }
        }


class DisplayConfig(BaseModel):
    """显示配置"""
    
    max_width: Optional[int] = Field(
        default=None,
        ge=320,
        description="输出视频最大宽度"
    )
    max_height: Optional[int] = Field(
        default=None,
        ge=240,
        description="输出视频最大高度"
    )
    show_boxes: Optional[bool] = Field(
        default=None,
        description="是否显示检测框"
    )
    show_ids: Optional[bool] = Field(
        default=None,
        description="是否显示跟踪ID"
    )
    show_ref_line: Optional[bool] = Field(
        default=None,
        description="是否显示参考线"
    )
    show_stats: Optional[bool] = Field(
        default=None,
        description="是否显示统计信息"
    )
    
    class Config:
        json_schema_extra = {
            "example": {
                "max_width": 1280,
                "max_height": 720,
                "show_boxes": True,
                "show_ids": True,
                "show_ref_line": True,
                "show_stats": True
            }
        }


class VideoProcessingConfig(BaseModel):
    """视频处理完整配置"""
    
    ref_line: Optional[RefLineConfig] = Field(
        default=None,
        description="参考线配置（用于计数）"
    )
    positive_cross_direction: Optional[int] = Field(
        default=None,
        description="正向通过方向: 1 或 -1，null表示第一次穿过方向为正方向"
    )
    detector: Optional[DetectorConfig] = Field(
        default=None,
        description="检测器配置"
    )
    tracker: Optional[TrackerConfig] = Field(
        default=None,
        description="跟踪器配置"
    )
    filter: Optional[FilterConfig] = Field(
        default=None,
        description="过滤器配置"
    )
    display: Optional[DisplayConfig] = Field(
        default=None,
        description="显示配置"
    )
    
    class Config:
        json_schema_extra = {
            "example": {
                "ref_line": {
                    "point_a": [0, 768],
                    "point_b": [1280, 768]
                },
                "positive_cross_direction": 1,
                "detector": {
                    "conf_thr": 0.6,
                    "model_size": 640
                },
                "tracker": {
                    "max_missing_frames": 25,
                    "min_new_track_score": 0.6
                },
                "display": {
                    "max_width": 1280,
                    "max_height": 720,
                    "show_boxes": True,
                    "show_ids": True
                }
            }
        }
