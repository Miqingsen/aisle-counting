# -*- coding: utf-8 -*-
"""
视频流处理端点
提供WebSocket视频流处理接口
"""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent.parent.parent))

import asyncio
import json
from typing import Dict, Optional
from fastapi import APIRouter, WebSocket, WebSocketDisconnect, status
from fastapi.responses import JSONResponse

from service.core.logger import get_logger
from service.core.exceptions import WebSocketException
from service.schemas.video import WebSocketMessage, CountingStats
from service.services.video_service import VideoProcessingService

# 导入调试日志功能
try:
    from .debug import log_request
    DEBUG_LOGGING_ENABLED = True
except ImportError:
    DEBUG_LOGGING_ENABLED = False
    def log_request(*args, **kwargs):
        pass

router = APIRouter()
logger = get_logger("video_endpoint")

# 存储活动的WebSocket连接
active_connections: Dict[str, WebSocket] = {}


@router.websocket("/ws/video/{stream_id}")
async def video_stream_websocket(
    websocket: WebSocket, 
    stream_id: str
):
    """
    WebSocket视频流处理端点
    
    接收远程平台的视频流，进行点数处理后返回处理后的视频流
    
    Args:
        websocket: WebSocket连接
        stream_id: 视频流ID
    
    Note:
        taskId通过start命令传入，格式：{"type": "start", "taskId": 123, "config": {...}}
    """
    await websocket.accept()
    logger.info(f"WebSocket连接建立: stream_id={stream_id}")
    
    # 记录连接日志
    log_request("connect", stream_id, {"action": "websocket_connected"})
    
    # 存储连接
    active_connections[stream_id] = websocket
    
    # 创建视频处理服务实例（taskId稍后通过start命令设置）
    video_service = VideoProcessingService(stream_id)
    
    # 超时控制
    from service.core.config import settings
    connection_start_time = asyncio.get_event_loop().time()
    last_message_time = connection_start_time
    idle_timeout = settings.WEBSOCKET_IDLE_TIMEOUT
    max_connection_time = settings.WEBSOCKET_MAX_CONNECTION_TIME
    
    try:
        # 发送连接成功消息
        message = WebSocketMessage(
            type="connected",
            data={"stream_id": stream_id, "message": "连接成功，准备接收视频流"}
        )
        await websocket.send_json(
            message.model_dump(mode='json')
        )
        
        # 主消息循环
        logger.info(f"进入消息接收循环: stream_id={stream_id}")
        while True:
            try:
                current_time = asyncio.get_event_loop().time()
                
                # 检查连接总时长
                if current_time - connection_start_time > max_connection_time:
                    logger.warning(f"连接时长超过限制({max_connection_time}秒)，主动断开: stream_id={stream_id}")
                    await send_error_message(websocket, "连接超时", f"连接时长超过{max_connection_time}秒")
                    break
                
                # 检查空闲超时
                if current_time - last_message_time > idle_timeout:
                    logger.warning(f"空闲超时({idle_timeout}秒)，主动断开: stream_id={stream_id}")
                    await send_error_message(websocket, "空闲超时", f"超过{idle_timeout}秒未收到消息")
                    break
                
                # 接收消息（设置超时）
                try:
                    message = await asyncio.wait_for(
                        websocket.receive(),
                        timeout=min(30.0, idle_timeout)  # 每30秒或空闲超时检查一次
                    )
                    last_message_time = current_time  # 更新最后消息时间
                except asyncio.TimeoutError:
                    # 超时后继续循环，会在下次迭代检查空闲时间
                    continue
                
                # 检查连接状态
                if message.get("type") == "websocket.disconnect":
                    logger.info(f"收到断开连接消息: stream_id={stream_id}")
                    break
                
                # 处理不同类型的消息
                if "text" in message:
                    # 文本消息（控制命令）
                    data = json.loads(message["text"])
                    
                    # 记录控制消息日志
                    log_request("control", stream_id, data)
                    
                    await handle_control_message(websocket, stream_id, data, video_service)
                
                elif "bytes" in message:
                    # 二进制消息（视频帧数据）
                    frame_data = message["bytes"]
                    
                    # 记录帧数据日志（只记录大小，不记录实际数据）
                    log_request("frame", stream_id, {"action": "receive_frame"}, size=len(frame_data))
                    
                    await handle_video_frame(websocket, stream_id, frame_data, video_service)
                
                else:
                    logger.warning(f"收到未知类型消息: stream_id={stream_id}, message={message}")
                
            except json.JSONDecodeError as e:
                logger.error(f"JSON解析错误: {e}")
                try:
                    await send_error_message(websocket, "JSON格式错误", str(e))
                except:
                    logger.error("发送错误消息失败，连接可能已断开")
                    break
            
            except WebSocketDisconnect:
                logger.info(f"WebSocket连接在消息循环中断开: stream_id={stream_id}")
                break
            
            except Exception as e:
                # 优先检查是否为客户端断开连接的错误
                error_str = str(e)
                error_type = type(e).__name__
                
                if "ClientDisconnected" in error_str or "ConnectionClosedError" in error_str or \
                   "ClientDisconnected" in error_type or "keepalive ping timeout" in error_str:
                    logger.info(f"客户端断开连接: stream_id={stream_id}")
                    break
                
                # 其他错误才记录详细堆栈
                logger.error(f"处理消息时发生错误: {e}", exc_info=True)
                try:
                    await send_error_message(websocket, "处理消息失败", str(e))
                except:
                    logger.info("发送错误消息失败，连接已断开")
                    break
                # 继续处理下一条消息（如果连接仍然存活）
    
    except WebSocketDisconnect:
        logger.info(f"WebSocket连接断开: stream_id={stream_id}")
    
    except Exception as e:
        # 检查是否为客户端断开
        error_str = str(e)
        if "ClientDisconnected" in error_str or "ConnectionClosedError" in error_str:
            logger.info(f"WebSocket客户端断开: stream_id={stream_id}")
        else:
            logger.error(f"WebSocket处理异常: {e}", exc_info=True)
            try:
                await send_error_message(websocket, "服务器错误", str(e))
            except:
                pass
    
    finally:
        # 记录断开连接日志
        log_request("disconnect", stream_id, {"action": "websocket_disconnected"})
        
        # 清理资源
        if stream_id in active_connections:
            del active_connections[stream_id]
        
        await video_service.cleanup()
        logger.info(f"资源清理完成: stream_id={stream_id}")


async def handle_control_message(
    websocket: WebSocket,
    stream_id: str,
    data: dict,
    video_service: VideoProcessingService
):
    """
    处理控制消息
    
    Args:
        websocket: WebSocket连接
        stream_id: 视频流ID
        data: 消息数据
        video_service: 视频处理服务
    """
    # 兼容两种格式：{"type": "stop"} 和 {"status": "stop"}
    msg_type = data.get("type") or data.get("status")
    logger.info(f"收到控制消息: stream_id={stream_id}, type={msg_type}")
    
    try:
        if msg_type == "start":
            # 开始处理视频流
            config = data.get("config", {})
            await video_service.start(config)
            message = WebSocketMessage(
                type="status",
                data={"status": "started", "message": "视频流处理已开始"}
            )
            await websocket.send_json(message.model_dump(mode='json'))
        
        elif msg_type == "stop":
            # 停止处理视频流
            await video_service.stop()
            message = WebSocketMessage(
                type="status",
                data={"status": "stopped", "message": "视频流处理已停止"}
            )
            await websocket.send_json(message.model_dump(mode='json'))
        
        elif msg_type == "get_stats":
            # 获取统计信息
            stats = await video_service.get_stats()
            message = WebSocketMessage(
                type="stats",
                data=stats.model_dump(mode='json') if stats else {}
            )
            await websocket.send_json(message.model_dump(mode='json'))
        
        elif msg_type == "heartbeat":
            # 心跳响应
            message = WebSocketMessage(type="heartbeat", data={})
            await websocket.send_json(message.model_dump(mode='json'))
        
        else:
            logger.warning(f"未知的消息类型: {msg_type}")
            await send_error_message(websocket, "未知的消息类型", f"type={msg_type}")
    
    except Exception as e:
        logger.error(f"处理控制消息失败: {e}", exc_info=True)
        raise  # 重新抛出异常，让上层处理


async def handle_video_frame(
    websocket: WebSocket,
    stream_id: str,
    frame_data: bytes,
    video_service: VideoProcessingService
):
    """
    处理视频帧数据
    
    Args:
        websocket: WebSocket连接
        stream_id: 视频流ID
        frame_data: 视频帧数据（字节流）
        video_service: 视频处理服务
    """
    try:
        # 处理视频帧并获取处理后的帧
        processed_frame, stats = await video_service.process_frame(frame_data)
        
        # 发送处理后的视频帧
        if processed_frame is not None:
            # 只记录发送帧的日志（用于时间对比）
            logger.info(f"[发送帧] stream_id={stream_id}, 大小={len(processed_frame)}字节, 帧号={stats.frame_count if stats else 'N/A'}")
            await websocket.send_bytes(processed_frame)
        else:
            logger.warning(f"处理后的帧为空，不发送: stream_id={stream_id}")
        
        # 定期发送统计信息（每30帧发送一次）
        if stats and stats.frame_count % 30 == 0:
            logger.info(f"[统计信息] stream_id={stream_id}, frame_count={stats.frame_count}")
            message = WebSocketMessage(
                type="stats",
                data=stats.model_dump(mode='json')
            )
            await websocket.send_json(message.model_dump(mode='json'))
    
    except Exception as e:
        # 优先判断是否为客户端断开
        error_str = str(e)
        error_type = type(e).__name__
        
        if "ClientDisconnected" in error_str or "ConnectionClosedError" in error_str or \
           "ClientDisconnected" in error_type or "CancelledError" in error_type or \
           "keepalive ping timeout" in error_str:
            logger.info(f"客户端断开连接(发送帧时): stream_id={stream_id}")
            raise  # 重新抛出，让上层的客户端断开处理捕获
        
        # 其他错误才记录详细堆栈
        logger.error(f"处理视频帧失败: {e}", exc_info=True)
        raise


async def send_error_message(websocket: WebSocket, message: str, details: str):
    """
    发送错误消息
    
    Args:
        websocket: WebSocket连接
        message: 错误消息
        details: 错误详情
    """
    try:
        msg = WebSocketMessage(
            type="error",
            data={"message": message, "details": details}
        )
        await websocket.send_json(msg.model_dump(mode='json'))
    except Exception as e:
        logger.error(f"发送错误消息失败: {e}")


@router.get(
    "/streams/active",
    summary="获取活动连接",
    description="获取当前所有活动的视频流连接",
    tags=["Video"]
)
async def get_active_streams():
    """
    获取活动的视频流连接列表
    """
    return {
        "success": True,
        "data": {
            "active_streams": list(active_connections.keys()),
            "total_count": len(active_connections)
        }
    }
