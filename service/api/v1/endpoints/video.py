# -*- coding: utf-8 -*-
"""
视频流处理端点
提供WebSocket视频流处理接口
"""

import asyncio
import contextlib
import json
import time
import re
from pathlib import Path
from typing import Any, Dict, Optional
from fastapi import APIRouter, BackgroundTasks, WebSocket, WebSocketDisconnect, status
from fastapi.responses import JSONResponse

from service.core.config import settings
from service.core.logger import get_logger
from service.core.exceptions import WebSocketException
from service.core.url_builder import build_rtsp_stream_url, infer_stream_play_url
from service.schemas.video import (
    ActiveStreamsData,
    ActiveStreamsResponse,
    CapacityStatusData,
    CapacityStatusResponse,
    CountingStats,
    RealtimeVideoRequest,
    WebSocketMessage,
)
from service.services.video_service import VideoProcessingService
from service.utils import get_concurrency_manager
from service.utils.progress_manager import get_progress_manager

# 导入调试日志功能
try:
    from .debug import log_request
    DEBUG_LOGGING_ENABLED = True
except ImportError:
    DEBUG_LOGGING_ENABLED = False

    def log_request(*args: Any, **kwargs: Any) -> None:
        logger.debug("debug request logging unavailable")

router = APIRouter()
logger = get_logger("video_endpoint")


def _safe_stream_name(value: str) -> str:
    safe = re.sub(r"[^0-9A-Za-z_.-]+", "_", str(value or "").strip())
    return safe.strip("._-") or "replay"


def _task_stream_output(task_id: str, configured_output: str) -> str:
    if not configured_output:
        return ""
    if configured_output != settings.REALTIME_RECORD_STREAM_OUTPUT:
        return configured_output
    base = configured_output.rsplit("/", 1)[0]
    return f"{base}/{_safe_stream_name(task_id)}"


def _configure_raw_packet_sampling(
    stream_id: str,
    task_id: str,
    config: dict,
    video_service: VideoProcessingService,
) -> None:
    enabled = bool(config.get("save_raw_packets", settings.REALTIME_SAVE_RAW_PACKETS))
    video_service._raw_packet_sample_enabled = enabled
    video_service._raw_packet_sample_count = 0
    if not enabled:
        video_service._raw_packet_sample_dir = ""
        video_service._raw_packet_sample_limit = 0
        return

    limit = int(config.get("raw_packet_sample_limit", settings.REALTIME_RAW_PACKET_SAMPLE_LIMIT) or 0)
    sample_root = Path(config.get("raw_packet_sample_dir", settings.REALTIME_RAW_PACKET_SAMPLE_DIR))
    if not sample_root.is_absolute():
        sample_root = settings.BASE_DIR / sample_root
    sample_name = _safe_stream_name(str(task_id or stream_id))
    sample_dir = sample_root / sample_name
    sample_dir.mkdir(parents=True, exist_ok=True)

    video_service._raw_packet_sample_dir = str(sample_dir)
    video_service._raw_packet_sample_limit = limit
    logger.info(
        f"[RawPacketSample] enabled stream_id={stream_id}, task_id={task_id}, "
        f"dir={sample_dir}, limit={limit if limit > 0 else 'unlimited'}"
    )


# 存储活动的WebSocket连接
active_connections: Dict[str, WebSocket] = {}
active_services: Dict[str, VideoProcessingService] = {}


def _build_realtime_stream_url(request: RealtimeVideoRequest) -> str:
    missing = [
        name for name, value in {
            "stream_ip": request.stream_ip,
            "stream_port": request.stream_port,
            "username": request.username,
            "password": request.password,
        }.items()
        if not str(value or "").strip()
    ]
    if missing:
        raise ValueError(f"缺少摄像头连接字段: {', '.join(missing)}")
    return build_rtsp_stream_url(
        stream_ip=request.stream_ip or "",
        stream_port=request.stream_port or "",
        username=request.username or "",
        password=request.password or "",
    )


@router.post(
    "/realtime/process",
    summary="提交实时点数RTSP任务",
    description="通过HTTP提交实时点数任务，服务端主动拉取摄像头RTSP流",
    tags=["Realtime Video"],
)
async def process_realtime_video(
    request: RealtimeVideoRequest,
    background_tasks: BackgroundTasks,
) -> JSONResponse:
    try:
        task_id = str(request.task_id).strip()
        stream_id = _safe_stream_name(task_id)
        stream_url = _build_realtime_stream_url(request)
        config = dict(request.config or {})
        config.setdefault("decoder", settings.REALTIME_DECODER)
        config.setdefault("need_realtime_video", settings.REALTIME_NEED_VIDEO)
        need_video = settings.REALTIME_NEED_RECORD if request.need_video is None else bool(request.need_video)
        config["need_record_video"] = need_video
        config.setdefault("output_mode", settings.REALTIME_OUTPUT_MODE)

        concurrency_mgr = get_concurrency_manager()
        can_accept, reason = await concurrency_mgr.can_accept_new_stream()
        if not can_accept:
            return JSONResponse(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                content={
                    "success": False,
                    "message": f"服务器过载,无法接受新任务: {reason}",
                    "task_id": task_id,
                },
            )
        register_success = await concurrency_mgr.register_stream(stream_id)
        if not register_success:
            return JSONResponse(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                content={
                    "success": False,
                    "message": "实时任务注册失败",
                    "task_id": task_id,
                },
            )

        video_service = VideoProcessingService(stream_id)
        video_service.task_id = task_id
        active_services[stream_id] = video_service
        _configure_raw_packet_sampling(stream_id, task_id, config, video_service)

        output_mode = config.get("output_mode", settings.REALTIME_OUTPUT_MODE)
        need_realtime_video = config.get("need_realtime_video", settings.REALTIME_NEED_VIDEO)
        need_record = config.get("need_record_video", settings.REALTIME_NEED_RECORD)
        decoder = config.get("decoder", settings.REALTIME_DECODER)
        stream_output = _task_stream_output(
            task_id,
            config.get("ffmpeg_record_stream_output", settings.REALTIME_RECORD_STREAM_OUTPUT),
        )
        stream_format = config.get("ffmpeg_record_stream_format", settings.REALTIME_RECORD_STREAM_FORMAT)
        explicit_play_url = config.get("ffmpeg_record_stream_play_url", settings.REALTIME_RECORD_STREAM_PLAY_URL)
        play_url = infer_stream_play_url(stream_output, explicit_play_url)

        video_service.set_output_mode(output_mode)
        video_service.set_pipeline_flags(need_video=need_realtime_video, need_record=need_record)
        video_service.set_decoder_mode(decoder)
        video_service.set_record_stream_config(
            stream_output=stream_output,
            stream_format=stream_format,
            play_url=explicit_play_url,
        )
        video_service.set_rtsp_source(
            stream_url=stream_url,
            start_time=request.start_time,
            end_time=request.end_time,
            transport=config.get("rtsp_transport", "tcp"),
        )

        async def run_realtime_task() -> None:
            try:
                await video_service.start(config)
                await video_service._send_view_url_callback(task_id=task_id, view_url=play_url)
                await video_service.run_rtsp_pipeline()
            except Exception as exc:
                logger.error(f"HTTP实时点数任务失败: task_id={task_id}, error={exc}", exc_info=True)
                with contextlib.suppress(Exception):
                    video_service.progress_mgr.fail_task(task_id, f"实时任务失败: {exc}")
            finally:
                await concurrency_mgr.update_stream_stats(
                    stream_id=stream_id,
                    frame_count=video_service.frame_count,
                    memory_mb=video_service.memory_monitor.get_memory_mb(),
                )
                await concurrency_mgr.unregister_stream(stream_id)
                active_services.pop(stream_id, None)
                await video_service.cleanup()

        background_tasks.add_task(run_realtime_task)

        return JSONResponse(
            content={
                "success": True,
                "message": "实时点数任务已提交",
                "task_id": task_id,
                "stream_id": stream_id,
                "start_time": request.start_time,
                "end_time": request.end_time,
                "need_video": need_record,
                "play_url": play_url,
                "stream_output": stream_output,
                "stream_format": stream_format,
                "video_transport": "http-flv" if play_url else ("rtmp" if stream_output else "none"),
            }
        )
    except ValueError as exc:
        return JSONResponse(
            status_code=status.HTTP_400_BAD_REQUEST,
            content={"success": False, "message": str(exc), "task_id": request.task_id},
        )
    except Exception as exc:
        logger.error(f"提交HTTP实时点数任务失败: {exc}", exc_info=True)
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"success": False, "message": f"提交任务失败: {exc}", "task_id": request.task_id},
        )


@router.websocket("/ws/video/{stream_id}")
async def video_stream_websocket(
    websocket: WebSocket, 
    stream_id: str
) -> None:
    """
    WebSocket视频流处理端点
    
    接收远程平台的视频流，进行点数处理后返回处理后的视频流
    
    Args:
        websocket: WebSocket连接
        stream_id: 视频流ID
    
    Note:
        taskId通过start命令传入，格式：{"type": "start", "taskId": 123, "config": {...}}
    """
    concurrency_mgr = get_concurrency_manager()
    can_accept, reason = await concurrency_mgr.can_accept_new_stream()
    
    if not can_accept:
        await websocket.accept()
        error_msg = f"服务器过载,无法接受新连接: {reason}"
        logger.error(f"拒绝连接 {stream_id}: {error_msg}")
        await websocket.send_json({
            "type": "error",
            "data": {
                "code": "SERVICE_OVERLOAD",
                "message": error_msg,
                "active_streams": concurrency_mgr.get_active_stream_count(),
                "max_streams": concurrency_mgr.max_concurrent_streams
            }
        })
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return
    
    register_success = await concurrency_mgr.register_stream(stream_id)
    if not register_success:
        await websocket.accept()
        await websocket.send_json({
            "type": "error",
            "data": {"code": "REGISTRATION_FAILED", "message": "流注册失败"}
        })
        await websocket.close(code=status.WS_1011_INTERNAL_ERROR)
        return
    
    await websocket.accept()
    logger.info(f"WebSocket连接建立: stream_id={stream_id}, {reason}")
    
    # 记录连接日志
    log_request("connect", stream_id, {"action": "websocket_connected"})
    
    # 存储连接
    active_connections[stream_id] = websocket
    
    # 创建视频处理服务实例（taskId稍后通过start命令设置）
    video_service = VideoProcessingService(stream_id)
    active_services[stream_id] = video_service
    
    # 超时控制
    connection_start_time = asyncio.get_event_loop().time()
    last_message_time = connection_start_time
    idle_timeout = settings.WEBSOCKET_IDLE_TIMEOUT
    max_connection_time = settings.WEBSOCKET_MAX_CONNECTION_TIME
    
    # 记录连接建立和配置信息
    logger.info(f"✅ WebSocket连接已建立: stream_id={stream_id}, "
               f"心跳: ping_interval={settings.WEBSOCKET_PING_INTERVAL}s / timeout={settings.WEBSOCKET_PING_TIMEOUT}s, "
               f"空闲超时={idle_timeout}s, 最大连接={'不限制' if max_connection_time <= 0 else str(max_connection_time) + 's'}")
    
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
                if max_connection_time > 0 and current_time - connection_start_time > max_connection_time:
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
                    
                    # 🔍 调试:记录所有原始消息(每10个视频帧记录一次,控制消息总是记录)
                    msg_type_str = message.get("type", "unknown")
                    has_text = "text" in message
                    has_bytes = "bytes" in message
                    
                    if has_text:
                        text_preview = message.get("text", "")[:100]
                        logger.info(f"🔍 收到文本消息: stream_id={stream_id}, text={text_preview}")
                    elif has_bytes:
                        bytes_size = len(message["bytes"])
                        if not hasattr(video_service, '_frame_count_debug'):
                            video_service._frame_count_debug = 0
                        video_service._frame_count_debug += 1
                        if (
                            settings.REALTIME_RECEIVE_LOG_EVERY_N > 0
                            and video_service._frame_count_debug % settings.REALTIME_RECEIVE_LOG_EVERY_N == 0
                        ):
                            logger.info(f"🔍 收到视频帧: stream_id={stream_id}, size={bytes_size}字节, 累计={video_service._frame_count_debug}帧")
                    
                except asyncio.TimeoutError:
                    # 超时后继续循环，会在下次迭代检查空闲时间
                    continue
                
                # 检查连接状态
                if message.get("type") == "websocket.disconnect":
                    logger.info(f"收到断开连接消息: stream_id={stream_id}")
                    break
                
                # 🔍 调试:记录所有收到的消息类型
                message_keys = list(message.keys())
                if "text" not in message and "bytes" not in message:
                    logger.warning(f"⚠️ 收到未知消息类型: stream_id={stream_id}, keys={message_keys}, message={message}")
                
                # 处理不同类型的消息
                if "text" in message:
                    # 文本消息（控制命令）
                    try:
                        data = json.loads(message["text"])
                        
                        # 🔍 详细记录所有收到的控制消息(用于调试)
                        logger.info(f"📥 收到文本消息: stream_id={stream_id}, 原始JSON={message['text']}")
                        logger.info(f"📋 解析后数据: type={data.get('type')}, status={data.get('status')}, 完整数据={data}")
                        
                        # 记录控制消息日志
                        log_request("control", stream_id, data)
                        
                        await handle_control_message(websocket, stream_id, data, video_service)
                    except json.JSONDecodeError as e:
                        logger.error(f"❌ JSON解析失败: text={message.get('text')}, error={e}")
                        await send_error_message(websocket, "JSON格式错误", str(e))
                
                elif "bytes" in message:
                    # 二进制消息（视频帧数据）
                    receive_timestamp = time.time()  # 立即记录接收时间
                    frame_data = message["bytes"]
                    
                    # 🔍 检查是否为JSON格式的控制消息(后端可能误发为二进制)
                    try:
                        # 尝试解码为文本
                        text = frame_data.decode('utf-8')
                        
                        # 尝试解析为JSON
                        data = json.loads(text)
                        
                        # 如果包含控制消息的特征字段,当作控制消息处理
                        if "status" in data or "type" in data:
                            logger.warning(f"⚠️ 收到二进制格式的控制消息(应为文本): stream_id={stream_id}, data={data}")
                            logger.info(f"🔄 自动转换为控制消息处理: {data}")
                            
                            # 记录控制消息日志
                            log_request("control", stream_id, data)
                            
                            # 当作控制消息处理
                            await handle_control_message(websocket, stream_id, data, video_service)
                            continue  # 跳过后续的视频帧处理
                            
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        # 不是文本或JSON,确实是视频帧数据
                        pass
                    
                    # 正常处理视频帧
                    # 记录帧数据日志（只记录大小，不记录实际数据）
                    log_request("frame", stream_id, {"action": "receive_frame"}, size=len(frame_data))
                    await handle_video_frame(websocket, stream_id, frame_data, video_service, receive_timestamp)
                
                else:
                    logger.warning(f"收到未知类型消息: stream_id={stream_id}, message={message}")
                
            except json.JSONDecodeError as e:
                logger.error(f"JSON解析错误: {e}")
                try:
                    await send_error_message(websocket, "JSON格式错误", str(e))
                except (WebSocketDisconnect, RuntimeError) as exc:
                    logger.error(f"发送错误消息失败，连接可能已断开: {exc}")
                    break
            
            except WebSocketDisconnect:
                logger.info(f"WebSocket连接在消息循环中断开: stream_id={stream_id}")
                break
            
            except Exception as e:
                # 优先检查是否为客户端断开连接的错误
                error_str = str(e)
                error_type = type(e).__name__
                
                # 记录断开连接的详细信息
                if "ClientDisconnected" in error_str or "ConnectionClosedError" in error_str or \
                   "ClientDisconnected" in error_type:
                    logger.info(f"🔌 客户端断开连接: stream_id={stream_id}, 原因={error_type}: {error_str}")
                    break
                
                # 心跳超时(服务端主动断开)
                if "keepalive ping timeout" in error_str or "ping timeout" in error_str.lower():
                    connection_duration = asyncio.get_event_loop().time() - connection_start_time
                    logger.warning(f"⚠️ [服务端主动断开] WebSocket心跳超时: stream_id={stream_id}, "
                                 f"连接时长={connection_duration:.1f}秒, "
                                 f"原因: keepalive ping timeout, "
                                 f"详情={error_str}")
                    break
                
                # 连接关闭错误
                if "ConnectionClosed" in error_type or "connection" in error_str.lower():
                    connection_duration = asyncio.get_event_loop().time() - connection_start_time
                    logger.info(f"🔌 连接关闭: stream_id={stream_id}, "
                              f"连接时长={connection_duration:.1f}秒, "
                              f"错误类型={error_type}, "
                              f"详情={error_str}")
                    break
                
                # 其他错误才记录详细堆栈
                logger.error(f"❌ 处理消息时发生未知错误: stream_id={stream_id}, "
                           f"错误类型={error_type}, "
                           f"详情={e}", exc_info=True)
                try:
                    await send_error_message(websocket, "处理消息失败", str(e))
                except (WebSocketDisconnect, RuntimeError) as exc:
                    logger.info(f"发送错误消息失败，连接已断开: {exc}")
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
            except (WebSocketDisconnect, RuntimeError) as exc:
                logger.debug(f"发送服务器错误消息失败: stream_id={stream_id}, error={exc}")
    
    finally:
        # 计算连接持续时间
        connection_duration = asyncio.get_event_loop().time() - connection_start_time
        
        # 记录断开连接总结日志
        logger.info(f"🔌 WebSocket连接关闭总结: stream_id={stream_id}, "
                   f"连接时长={connection_duration:.1f}秒 ({connection_duration/60:.1f}分钟), "
                   f"处理帧数={video_service.frame_count if video_service else 0}")
        
        log_request("disconnect", stream_id, {"action": "websocket_disconnected"})
        
        # 【并发控制】注销流
        concurrency_mgr = get_concurrency_manager()
        if video_service:
            await concurrency_mgr.update_stream_stats(
                stream_id=stream_id,
                frame_count=video_service.frame_count,
                memory_mb=video_service.memory_monitor.get_memory_mb(),
            )
        await concurrency_mgr.unregister_stream(stream_id)
        
        # 清理资源
        if stream_id in active_connections:
            del active_connections[stream_id]
        if stream_id in active_services:
            del active_services[stream_id]
        
        await video_service.cleanup()
        logger.info(f"✅ 资源清理完成: stream_id={stream_id}")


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
    logger.info(f"🎮 处理控制消息: stream_id={stream_id}, msg_type={msg_type}, 完整数据={data}")
    
    try:
        if msg_type == "start":
            config = data.get("config", {})
            task_id = str(data.get("taskId") or config.get("taskId") or stream_id)
            video_service.task_id = task_id
            _configure_raw_packet_sampling(stream_id, task_id, config, video_service)

            output_mode = config.get("output_mode", settings.REALTIME_OUTPUT_MODE)
            need_video = config.get("need_realtime_video", settings.REALTIME_NEED_VIDEO)
            need_record = config.get("need_record_video", settings.REALTIME_NEED_RECORD)
            decoder = config.get("decoder", settings.REALTIME_DECODER)
            stream_output = _task_stream_output(
                task_id,
                config.get("ffmpeg_record_stream_output", settings.REALTIME_RECORD_STREAM_OUTPUT),
            )
            stream_format = config.get("ffmpeg_record_stream_format", settings.REALTIME_RECORD_STREAM_FORMAT)
            explicit_play_url = config.get("ffmpeg_record_stream_play_url", settings.REALTIME_RECORD_STREAM_PLAY_URL)
            play_url = infer_stream_play_url(stream_output, explicit_play_url)
            video_service.set_output_mode(output_mode)
            video_service.set_pipeline_flags(need_video=need_video, need_record=need_record)
            video_service.set_decoder_mode(decoder)
            video_service.set_record_stream_config(
                stream_output=stream_output,
                stream_format=stream_format,
                play_url=explicit_play_url,
            )

            logger.info(
                f"启动视频处理: stream_id={stream_id}, task_id={video_service.task_id}, "
                f"output_mode={output_mode}, need_video={need_video}, need_record={need_record}, decoder={decoder}"
            )

            await video_service.start(config)
            await video_service._send_view_url_callback(task_id=video_service.task_id, view_url=play_url)
            message = WebSocketMessage(
                type="status",
                data={
                    "status": "started",
                    "message": "视频流处理已开始(流水线模式)",
                    "streamOutput": stream_output,
                    "streamFormat": stream_format,
                    "playUrl": play_url,
                    "flvUrl": play_url if stream_format == "flv" else "",
                    "rtmpUrl": stream_output if stream_output.startswith("rtmp://") else "",
                    "videoTransport": "http-flv" if play_url else ("rtmp" if stream_output else "websocket"),
                    "decoder": decoder,
                    "rawPacketSampleDir": getattr(video_service, "_raw_packet_sample_dir", ""),
                    "rawPacketSampleEnabled": bool(getattr(video_service, "_raw_packet_sample_enabled", False)),
                }
            )
            await websocket.send_json(message.model_dump(mode='json'))

            await video_service.run_pipeline(websocket)

            raise WebSocketDisconnect(code=1000, reason="Pipeline ended")
        
        elif msg_type == "stop":
            # 停止处理视频流
            logger.info(f"🛑 收到stop消息,立即停止: stream_id={stream_id}")
            
            # 立即设置停止标志(阻止后续帧处理)
            await video_service.stop()
            
            # 发送停止确认消息
            message = WebSocketMessage(
                type="status",
                data={"status": "stopped", "message": "已停止,正在清理资源"}
            )
            await websocket.send_json(message.model_dump(mode='json'))
            
            logger.info(f"✅ stop确认已发送,准备关闭连接: stream_id={stream_id}")
            
            # 立即退出消息循环,不再接收任何消息(包括排队的视频帧)
            raise WebSocketDisconnect(code=1000, reason="Client requested stop")
        
        elif msg_type == "get_stats":
            # 获取统计信息
            stats = await video_service.get_stats()
            message = WebSocketMessage(
                type="stats",
                data=stats.model_dump(mode='json', by_alias=True) if stats else {}  # 使用别名(taskId)
            )
            # 记录task_id
            if stats:
                logger.info(f"返回统计信息: task_id={stats.task_id}, forward={stats.forward_count}, backward={stats.backward_count}")
            await websocket.send_json(message.model_dump(mode='json'))
        
        elif msg_type == "heartbeat":
            # 心跳响应
            message = WebSocketMessage(type="heartbeat", data={})
            await websocket.send_json(message.model_dump(mode='json'))
        
        else:
            logger.warning(f"未知的消息类型: {msg_type}")
            await send_error_message(websocket, "未知的消息类型", f"type={msg_type}")
    
    except WebSocketDisconnect:
        # WebSocketDisconnect是预期的异常,用于退出消息循环
        # 不应记录为ERROR,而是重新抛出让上层处理
        raise
    except Exception as e:
        logger.error(f"处理控制消息失败: {e}", exc_info=True)
        raise  # 重新抛出异常，让上层处理


async def handle_video_frame(
    websocket: WebSocket,
    stream_id: str,
    frame_data: bytes,
    video_service: VideoProcessingService,
    receive_timestamp: float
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
        # 检查服务是否已停止(防止stop消息被帧数据阻塞)
        if not video_service.is_running:
            logger.info(f"[跳过帧] 服务已停止,不再处理新帧: stream_id={stream_id}")
            return
        
        # 处理视频帧并获取处理后的帧(传递接收时间戳)
        processed_frame, stats = await video_service.process_frame(frame_data, receive_timestamp)
        
        # 再次检查(处理过程中可能收到stop)
        if not video_service.is_running:
            logger.info(f"[跳过发送] 服务已停止: stream_id={stream_id}")
            return
        
        # 发送处理后的视频帧
        if processed_frame is not None:
            if (
                stats
                and settings.REALTIME_SEND_LOG_EVERY_N > 0
                and stats.frame_count % settings.REALTIME_SEND_LOG_EVERY_N == 0
            ):
                logger.info(
                    f"[发送帧] stream_id={stream_id}, 大小={len(processed_frame)}字节, "
                    f"帧号={stats.frame_count}"
                )
            t_send_start = time.perf_counter()
            await websocket.send_bytes(processed_frame)
            send_ms = (time.perf_counter() - t_send_start) * 1000
            _maybe_log_realtime_perf(
                stream_id=stream_id,
                frame_data_size=len(frame_data),
                output_size=len(processed_frame),
                send_ms=send_ms,
                stats=stats,
                video_service=video_service,
            )
        else:
            logger.warning(f"处理后的帧为空，不发送: stream_id={stream_id}")
        
        # 定期发送统计信息（每30帧发送一次）
        if stats and stats.frame_count % 30 == 0:
            concurrency_mgr = get_concurrency_manager()
            await concurrency_mgr.update_stream_stats(
                stream_id=stream_id,
                frame_count=stats.frame_count,
                memory_mb=video_service.memory_monitor.get_memory_mb()
            )

            logger.info(f"[统计信息] stream_id={stream_id}, frame_count={stats.frame_count}, task_id={stats.task_id}")
            
            # 获取当前进度
            progress_mgr = get_progress_manager()
            task_progress = progress_mgr.get_progress(stats.task_id)
            
            # 构建stats数据并添加进度信息
            stats_data = stats.model_dump(mode='json', by_alias=True)
            if task_progress:
                stats_data['progress'] = task_progress.processed_frames
                stats_data['progressStatus'] = task_progress.status.value
            
            message = WebSocketMessage(
                type="stats",
                data=stats_data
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


def _maybe_log_realtime_perf(
    stream_id: str,
    frame_data_size: int,
    output_size: int,
    send_ms: float,
    stats: Optional[CountingStats],
    video_service: VideoProcessingService,
) -> None:
    """按配置频率输出实时链路分段耗时日志。"""
    if not stats or settings.REALTIME_PERF_LOG_EVERY_N <= 0:
        return
    if stats.frame_count % settings.REALTIME_PERF_LOG_EVERY_N != 0:
        return

    profile = video_service.get_realtime_perf_snapshot()
    total_no_send_ms = float(profile.get("total_ms_without_send", 0.0))
    total_with_send_ms = total_no_send_ms + send_ms

    logger.info("=" * 88)
    logger.info("📊 [实时点数性能剖析]")
    logger.info(
        f"stream_id={stream_id} frame={stats.frame_count} task_id={stats.task_id} "
        f"output_mode={profile.get('output_mode', 'unknown')} "
        f"need_video={profile.get('need_video')} need_record={profile.get('need_record')}"
    )
    logger.info(
        f"input={frame_data_size}B output={output_size}B "
        f"detector={profile.get('detector_name', 'unknown')} "
        f"used_1280={profile.get('used_1280', False)}"
    )
    logger.info(
        f"decode={profile.get('decode_ms', 0.0):.1f}ms "
        f"queue_wait={profile.get('queue_wait_ms', 0.0):.1f}ms "
        f"batch_wait={profile.get('batch_wait_ms', 0.0):.1f}ms "
        f"crop={profile.get('crop_ms', 0.0):.1f}ms "
        f"pre={profile.get('pre_ms', 0.0):.1f}ms "
        f"infer={profile.get('infer_ms', 0.0):.1f}ms "
        f"det_post={profile.get('det_post_ms', 0.0):.1f}ms "
        f"filter={profile.get('filter_ms', 0.0):.1f}ms "
        f"track={profile.get('track_ms', 0.0):.1f}ms "
        f"draw={profile.get('draw_ms', 0.0):.1f}ms "
        f"ocr={profile.get('ocr_ms', 0.0):.1f}ms "
        f"encode={profile.get('encode_ms', 0.0):.1f}ms "
        f"send={send_ms:.1f}ms"
    )
    if total_no_send_ms > 0 and total_with_send_ms > 0:
        logger.info(
            f"engine={profile.get('engine_total_ms', 0.0):.1f}ms "
            f"processor_loop_total={profile.get('processor_loop_total_ms', 0.0):.1f}ms "
            f"total_frame_wall={profile.get('total_frame_wall_ms', 0.0):.1f}ms "
            f"total_no_send={total_no_send_ms:.1f}ms "
            f"total_with_send={total_with_send_ms:.1f}ms "
            f"throughput_no_send={1000.0 / total_no_send_ms:.2f}fps "
            f"throughput_with_send={1000.0 / total_with_send_ms:.2f}fps"
        )
    logger.info(
        f"batch_cfg={profile.get('configured_batch_size')} "
        f"batch_items={profile.get('last_batch_items')} "
        f"batch_decoded={profile.get('last_batch_decoded')} "
        f"batch_timeout={profile.get('batch_timeout_ms')}ms "
        f"recv_q={profile.get('recv_q_size_after_collect', 'n/a')}/{profile.get('recv_q_maxsize', 'n/a')} "
        f"send_q={profile.get('last_send_q_size', 'n/a')}/{profile.get('send_q_maxsize', 'n/a')}"
    )
    if profile.get("input_actual_fps") is not None:
        logger.info(
            f"input_fps={profile.get('input_actual_fps', 0.0):.2f} "
            f"input_avg_interval={profile.get('input_avg_interval_ms', 0.0):.2f}ms "
            f"input_std_interval={profile.get('input_std_interval_ms', 0.0):.2f}ms "
            f"input_resolution={profile.get('input_resolution', 'n/a')} "
            f"input_avg_size={profile.get('input_avg_frame_kb', 0.0):.2f}KB "
            f"input_bitrate={profile.get('input_estimated_mbps', 0.0):.2f}Mbps"
        )
    logger.info("=" * 88)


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
    response_model=ActiveStreamsResponse,
    summary="获取活动连接",
    description="获取当前所有活动的视频流连接",
    tags=["Video"]
)
async def get_active_streams() -> ActiveStreamsResponse:
    """
    获取活动的视频流连接列表
    """
    concurrency_mgr = get_concurrency_manager()
    system_status = concurrency_mgr.get_system_status()
    
    return ActiveStreamsResponse(
        data=ActiveStreamsData(
            active_streams=list(active_connections.keys()),
            total_count=len(active_connections),
            system_status=system_status,
        )
    )


@router.get(
    "/streams/capacity",
    response_model=CapacityStatusResponse,
    summary="获取服务器容量状态",
    description="获取服务器当前负载和剩余容量",
    tags=["Video"]
)
async def get_capacity_status() -> CapacityStatusResponse:
    """
    获取服务器容量状态
    
    返回当前并发数、内存使用、是否可接受新连接等信息
    """
    concurrency_mgr = get_concurrency_manager()
    can_accept, reason = await concurrency_mgr.can_accept_new_stream()
    system_status = concurrency_mgr.get_system_status()
    
    return CapacityStatusResponse(
        data=CapacityStatusData(
            can_accept_new_stream=can_accept,
            reason=reason,
            active_streams=system_status["active_streams"],
            max_concurrent_streams=system_status["max_concurrent_streams"],
            system_memory_percent=system_status["system_memory_percent"],
            process_memory_mb=system_status["process_memory_mb"],
            available_slots=(
                system_status["max_concurrent_streams"] - system_status["active_streams"]
            ),
        )
    )


async def stop_all_streams() -> None:
    """
    紧急停止所有活动的视频流
    
    当内存超过危险阈值时由紧急保护器调用
    """
    if not active_connections:
        logger.info("没有活动的视频流需要停止")
        return
    
    logger.critical(f"🚨 紧急停止所有视频流! 当前活跃流数: {len(active_connections)}")
    
    # 复制连接列表(避免在迭代时修改)
    connections_to_close = list(active_connections.items())
    services_to_stop = list(active_services.items())

    for stream_id, video_service in services_to_stop:
        try:
            logger.warning(f"紧急释放流资源: {stream_id}")
            await video_service.emergency_stop()
        except Exception as e:
            logger.error(f"紧急释放流资源失败: {stream_id}, error={e}")
    
    for stream_id, websocket in connections_to_close:
        try:
            logger.warning(f"紧急关闭流: {stream_id}")
            
            # 发送紧急停止消息
            error_msg = WebSocketMessage(
                type="error",
                data={
                    "code": "EMERGENCY_SHUTDOWN",
                    "message": "系统内存超过安全阈值,服务已自动停止所有处理任务"
                }
            )
            
            try:
                await websocket.send_json(error_msg.model_dump(mode='json'))
            except Exception as exc:
                logger.debug(f"紧急停止消息发送失败: stream_id={stream_id}, error={exc}")
            
            # 关闭连接
            try:
                await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
            except Exception as exc:
                logger.debug(f"紧急关闭WebSocket失败: stream_id={stream_id}, error={exc}")
            
        except Exception as e:
            logger.error(f"关闭流失败: {stream_id}, error={e}")
    
    # 清空连接字典
    active_connections.clear()
    active_services.clear()
    
    logger.critical(f"✅ 所有视频流已停止,连接已清空")
