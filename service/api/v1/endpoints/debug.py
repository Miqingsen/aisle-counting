# -*- coding: utf-8 -*-
"""
调试端点 - 用于记录和查看客户端请求日志
方便与Java平台对接时调试
"""

import json
from datetime import datetime
from typing import List, Dict, Optional
from fastapi import APIRouter, WebSocket, WebSocketDisconnect, Query
from fastapi.responses import JSONResponse
from collections import deque
from pathlib import Path

from service.core.logger import get_logger

router = APIRouter()
logger = get_logger("debug_endpoint")

# 存储最近的请求日志（内存中保存最近1000条）
request_logs = deque(maxlen=1000)

# 日志文件路径
log_dir = Path(__file__).parent.parent.parent.parent / "logs"
log_dir.mkdir(exist_ok=True)
debug_log_file = log_dir / "client_requests.log"


def log_request(log_type: str, stream_id: str, data: Dict, size: Optional[int] = None):
    """
    记录请求日志
    
    Args:
        log_type: 日志类型（control/frame/connect/disconnect）
        stream_id: 视频流ID
        data: 请求数据
        size: 数据大小（字节，用于二进制数据）
    """
    log_entry = {
        "timestamp": datetime.now().isoformat(),
        "type": log_type,
        "stream_id": stream_id,
        "data": data,
        "size": size
    }
    
    # 添加到内存队列
    request_logs.append(log_entry)
    
    # 写入文件
    try:
        with open(debug_log_file, 'a', encoding='utf-8') as f:
            f.write(json.dumps(log_entry, ensure_ascii=False) + '\n')
    except Exception as e:
        logger.error(f"写入调试日志失败: {e}")


@router.get(
    "/logs",
    summary="获取客户端请求日志",
    description="获取最近的客户端请求日志，用于调试",
    tags=["Debug"]
)
async def get_request_logs(
    limit: int = Query(default=100, ge=1, le=1000, description="返回的日志数量"),
    log_type: Optional[str] = Query(default=None, description="过滤日志类型"),
    stream_id: Optional[str] = Query(default=None, description="过滤视频流ID")
):
    """
    获取客户端请求日志
    
    可以通过参数过滤日志类型和视频流ID
    """
    logs = list(request_logs)
    
    # 过滤
    if log_type:
        logs = [log for log in logs if log.get("type") == log_type]
    
    if stream_id:
        logs = [log for log in logs if log.get("stream_id") == stream_id]
    
    # 限制数量（取最新的）
    logs = logs[-limit:]
    
    return {
        "success": True,
        "data": {
            "total": len(logs),
            "logs": logs
        }
    }


@router.get(
    "/logs/stats",
    summary="获取日志统计",
    description="获取客户端请求的统计信息",
    tags=["Debug"]
)
async def get_logs_stats():
    """
    获取日志统计信息
    """
    logs = list(request_logs)
    
    # 统计各类型数量
    type_counts = {}
    stream_counts = {}
    
    for log in logs:
        log_type = log.get("type", "unknown")
        stream_id = log.get("stream_id", "unknown")
        
        type_counts[log_type] = type_counts.get(log_type, 0) + 1
        stream_counts[stream_id] = stream_counts.get(stream_id, 0) + 1
    
    # 计算帧数据大小统计
    frame_sizes = [log.get("size", 0) for log in logs if log.get("type") == "frame" and log.get("size")]
    
    avg_frame_size = sum(frame_sizes) / len(frame_sizes) if frame_sizes else 0
    
    return {
        "success": True,
        "data": {
            "total_logs": len(logs),
            "type_counts": type_counts,
            "stream_counts": stream_counts,
            "frame_stats": {
                "total_frames": len(frame_sizes),
                "avg_size_bytes": int(avg_frame_size),
                "avg_size_kb": round(avg_frame_size / 1024, 2)
            }
        }
    }


@router.delete(
    "/logs",
    summary="清空日志",
    description="清空所有调试日志",
    tags=["Debug"]
)
async def clear_logs():
    """
    清空所有调试日志
    """
    request_logs.clear()
    
    # 清空日志文件
    try:
        with open(debug_log_file, 'w', encoding='utf-8') as f:
            f.write("")
    except Exception as e:
        logger.error(f"清空日志文件失败: {e}")
    
    return {
        "success": True,
        "message": "日志已清空"
    }


@router.websocket("/ws/monitor")
async def debug_monitor_websocket(websocket: WebSocket):
    """
    实时监控WebSocket端点
    
    连接后会实时推送所有客户端请求日志
    """
    await websocket.accept()
    logger.info("调试监控WebSocket连接建立")
    
    try:
        # 发送连接成功消息
        await websocket.send_json({
            "type": "connected",
            "message": "调试监控已连接，将实时推送客户端请求日志"
        })
        
        # 发送当前已有的日志
        logs = list(request_logs)
        if logs:
            await websocket.send_json({
                "type": "history",
                "data": logs[-50:]  # 发送最近50条
            })
        
        # 保持连接，等待断开
        while True:
            try:
                # 接收心跳或其他消息
                message = await websocket.receive_text()
                data = json.loads(message)
                
                if data.get("type") == "heartbeat":
                    await websocket.send_json({"type": "heartbeat"})
                
            except WebSocketDisconnect:
                break
    
    except Exception as e:
        logger.error(f"调试监控WebSocket异常: {e}", exc_info=True)
    
    finally:
        logger.info("调试监控WebSocket连接关闭")


# 导出日志函数供其他模块使用
__all__ = ['log_request', 'router']
