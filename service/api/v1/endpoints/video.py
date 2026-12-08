from __future__ import annotations

import asyncio
import json
import re
import threading
import time
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import cv2
from fastapi import APIRouter, BackgroundTasks, WebSocket, WebSocketDisconnect, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, AliasChoices, ConfigDict

from aisle_count.core.config import settings
from aisle_count.core.logger import get_logger
from aisle_count.core.url_builder import build_rtsp_stream_url, build_video_url, infer_stream_play_url, publish_video_url
from aisle_count.engine import CountingEngine
from aisle_count.pipeline.common import restore_display_frame, resize_full_frame_to_size
from aisle_count.pipeline.realtime_stream_pipeline import parse_schedule_time
from service.callbacks import send_finish_callback, send_view_url_callback
from service.realtime_counting_service import RealtimeCountingJob, RealtimeCountingService
from service.schemas import WebSocketEnvelope, counting_stats_payload
from service.tasks import get_concurrency_manager, get_memory_monitor, get_queue_manager, task_store
from service.ws_binary_decoder import WebSocketBinaryFrameDecoder

router = APIRouter()
logger = get_logger("video_endpoint")
active_connections: dict[str, WebSocket] = {}
active_ws_engines: dict[str, CountingEngine] = {}


def _safe_stream_name(value: str) -> str:
    safe = re.sub(r"[^0-9A-Za-z_.-]+", "_", str(value or "").strip())
    return safe.strip("._-") or "replay"


def _redact_stream_url(value: str) -> str:
    try:
        parsed = urlsplit(value)
        host = parsed.hostname or ""
        if ":" in host:
            host = f"[{host}]"
        if parsed.port is not None:
            host = f"{host}:{parsed.port}"
        netloc = f"***:***@{host}" if parsed.username is not None else host
        return urlunsplit((parsed.scheme, netloc, parsed.path, "REDACTED" if parsed.query else "", ""))
    except (TypeError, ValueError):
        return "<invalid-stream-url>"


class RealtimeVideoRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    task_id: str = Field(validation_alias=AliasChoices("task_id", "taskId"), serialization_alias="taskId", description="任务ID")
    stream_url: str | None = Field(default=None, validation_alias=AliasChoices("stream_url", "streamUrl"), serialization_alias="streamUrl", description="完整输入流地址，优先于RTSP连接字段")
    stream_ip: str = Field(default="", validation_alias=AliasChoices("stream_ip", "streamIp"), serialization_alias="streamIp", description="摄像头或公网映射IP")
    stream_port: str = Field(default="", validation_alias=AliasChoices("stream_port", "streamPort"), serialization_alias="streamPort", description="RTSP端口")
    username: str = Field(default="", description="RTSP账号")
    password: str = Field(default="", description="RTSP密码")
    start_time: str = Field(validation_alias=AliasChoices("start_time", "startTime"), serialization_alias="startTime", description="开始时间")
    end_time: str = Field(validation_alias=AliasChoices("end_time", "endTime"), serialization_alias="endTime", description="结束时间")
    need_video: bool | None = Field(default=None, validation_alias=AliasChoices("need_video", "needVideo"), serialization_alias="needVideo", description="是否生成结果视频")
    config: dict[str, Any] | None = Field(default=None, description="检测配置")


def _validate_realtime_request(request: RealtimeVideoRequest) -> list[str]:
    if str(request.stream_url or "").strip():
        return []
    return [
        name
        for name, value in {
            "stream_ip": request.stream_ip,
            "stream_port": request.stream_port,
            "username": request.username,
            "password": request.password,
        }.items()
        if not str(value or "").strip()
    ]


def _task_stream_output(task_id: str, configured_output: str) -> str:
    if not configured_output:
        return ""
    if configured_output != settings.realtime_record_stream_output:
        return configured_output
    base = configured_output.rsplit("/", 1)[0]
    return f"{base}/{_safe_stream_name(task_id)}"


def _try_parse_binary_control(frame_data: bytes) -> dict[str, Any] | None:
    try:
        text = frame_data.decode("utf-8")
        data = json.loads(text)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if isinstance(data, dict) and ("type" in data or "status" in data):
        return data
    return None


class WebSocketBinaryCountingSession:
    """WebSocket 二进制帧兼容会话。

    当前主实时链路是 HTTP RTSP。该会话仅用于兼容旧平台通过 WebSocket 推帧的接入方式，
    负责控制消息、二进制解码、CountingEngine 懒加载、stats 回传和资源释放。
    """

    def __init__(self, stream_id: str) -> None:
        self.stream_id = stream_id
        self.task_id = stream_id
        self.config: dict[str, Any] = {}
        self.need_video = True
        self.started = False
        self.engine: CountingEngine | None = None
        self.stats_payload: dict[str, Any] = {}
        self.frame_count = 0
        self.stream_output = ""
        self.stream_format = ""
        self.play_url = ""
        self.decoder: WebSocketBinaryFrameDecoder | None = None
        self.decode_failed = 0

    def start(self, data: dict[str, Any]) -> dict[str, Any]:
        # start 只建立会话配置，不立即加载模型；模型在收到第一帧并需要推理时懒加载。
        config = dict(data.get("config") or {})
        self.config = config
        self.task_id = str(data.get("taskId") or data.get("task_id") or config.get("taskId") or config.get("task_id") or self.stream_id)
        self.need_video = bool(config.get("need_realtime_video", config.get("need_video", data.get("needVideo", True))))
        self.stream_output = _task_stream_output(
            self.task_id,
            str(config.get("ffmpeg_record_stream_output", settings.realtime_record_stream_output) or ""),
        )
        self.stream_format = str(config.get("ffmpeg_record_stream_format", settings.realtime_record_stream_format) or "")
        explicit_play_url = str(config.get("ffmpeg_record_stream_play_url", settings.realtime_record_stream_play_url) or "")
        self.play_url = infer_stream_play_url(self.stream_output, explicit_play_url)
        task_store.create(self.task_id, "realtime", "WebSocket二进制兼容任务已启动")
        self.started = True
        return {
            "status": "started",
            "message": "视频流处理已开始(WebSocket二进制兼容模式)",
            "streamOutput": self.stream_output,
            "streamFormat": self.stream_format,
            "playUrl": self.play_url,
            "flvUrl": self.play_url if self.stream_format == "flv" or self.play_url else "",
            "rtmpUrl": self.stream_output if self.stream_output.startswith("rtmp://") else "",
            "videoTransport": "http-flv" if self.play_url else ("rtmp" if self.stream_output else "websocket"),
            "decoder": self.config.get("decoder", "auto-image-annexb"),
            "decoderCapabilities": ["jpeg", "png", "bmp", "webp", "h264-annexb", "h265-annexb"],
            "compatMode": "websocket-binary",
            "rawPacketSampleDir": "",
            "rawPacketSampleEnabled": False,
        }

    def _ensure_decoder(self) -> WebSocketBinaryFrameDecoder:
        # decoder 按会话维度持有，H264/H265 Annex-B 需要连续码流上下文。
        if self.decoder is None:
            self.decoder = WebSocketBinaryFrameDecoder(
                settings.realtime_decode_width,
                settings.realtime_decode_height,
                timeout_s=float(self.config.get("decode_timeout", settings.realtime_decode_timeout) or settings.realtime_decode_timeout),
                vf=str(self.config.get("decode_vf", settings.realtime_ffmpeg_vf) or ""),
            )
        return self.decoder

    def _ensure_engine(self) -> CountingEngine:
        # CountingEngine 初始化会加载 ONNX 和 tracker 状态，只在真正处理帧时创建。
        if self.engine is None:
            engine_config = dict(self.config)
            engine_config.setdefault("fps", settings.video_record_fps)
            self.engine = CountingEngine(config=engine_config, task_id=self.task_id)
            self.engine.initialize()
            active_ws_engines[self.stream_id] = self.engine
        return self.engine

    def process_frame(self, frame_data: bytes) -> tuple[bytes | None, dict[str, Any]]:
        # 二进制 payload 先解码为 BGR 帧，再复用项目统一的计数引擎。
        decoded = self._ensure_decoder().decode(frame_data)
        if decoded is None:
            self.decode_failed += 1
            raise ValueError("WebSocket二进制帧无法解码，支持JPEG/PNG/BMP/WebP图片帧或H264/H265 Annex-B码流")
        if not self.started:
            self.start({"type": "start", "taskId": self.stream_id, "config": {}})

        frame = resize_full_frame_to_size(decoded.frame, settings.realtime_decode_width, settings.realtime_decode_height)
        engine = self._ensure_engine()
        canvas, stats, _ = engine.process_frame(frame, skip_draw=not self.need_video)
        self.frame_count = stats.frame_count
        self.stats_payload = counting_stats_payload(stats, task_id=self.task_id)
        self.stats_payload["decoder"] = decoded.codec
        self.stats_payload["decode_failed"] = self.decode_failed
        task_store.update(
            self.task_id,
            status="processing",
            message="WebSocket二进制兼容点数处理中",
            processed_frames=stats.frame_count,
            result=self.stats_payload,
        )

        encoded: bytes | None = None
        if self.need_video:
            canvas = restore_display_frame(canvas, settings.realtime_decode_width, settings.realtime_decode_height)
            ok, buf = cv2.imencode(".jpg", canvas, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
            if ok:
                encoded = buf.tobytes()
        return encoded, self.stats_payload

    def stop(self) -> dict[str, Any]:
        stats = self.engine.get_stats() if self.engine else None
        if stats is not None:
            self.stats_payload = counting_stats_payload(stats, task_id=self.task_id)
            task_store.update(
                self.task_id,
                status="completed",
                message="WebSocket二进制兼容任务已停止",
                processed_frames=stats.frame_count,
                result=self.stats_payload,
            )
        else:
            task_store.update(self.task_id, status="completed", message="WebSocket二进制兼容任务已停止")
        return {"status": "stopped", "message": "已停止,正在清理资源", "compatMode": "websocket-binary"}

    def close(self) -> None:
        if self.engine is not None:
            self.engine.close()
        if self.decoder is not None:
            self.decoder.close()
        active_ws_engines.pop(self.stream_id, None)


@router.post("/realtime/process")
async def process_realtime_video(request: RealtimeVideoRequest, background_tasks: BackgroundTasks):
    missing = _validate_realtime_request(request)
    if missing:
        return JSONResponse(
            status_code=status.HTTP_400_BAD_REQUEST,
            content={"success": False, "message": f"缺少摄像头连接字段: {', '.join(missing)}", "task_id": request.task_id},
        )
    task_id = str(request.task_id).strip()
    stream_id = _safe_stream_name(task_id)
    config = dict(request.config or {})
    need_video = settings.realtime_need_record if request.need_video is None else bool(request.need_video)
    stream_url = str(request.stream_url or "").strip() or build_rtsp_stream_url(
        request.stream_ip,
        request.stream_port,
        request.username,
        request.password,
    )
    logger.info(
        "收到实时视频处理请求: task_id=%s, source_type=%s, stream_url=%s",
        task_id,
        "explicit" if request.stream_url else "rtsp_fields",
        _redact_stream_url(stream_url),
    )
    stream_output = str(config.get("ffmpeg_record_stream_output", settings.realtime_record_stream_output) or "")
    if stream_output == settings.realtime_record_stream_output and stream_output:
        base = stream_output.rsplit("/", 1)[0]
        stream_output = f"{base}/{stream_id}"
    stream_format = str(config.get("ffmpeg_record_stream_format", settings.realtime_record_stream_format) or "")
    explicit_play_url = str(config.get("ffmpeg_record_stream_play_url", settings.realtime_record_stream_play_url) or "")
    play_url = infer_stream_play_url(stream_output, explicit_play_url)
    output_dir = settings.path(settings.realtime_output_dir) / task_id
    concurrency_mgr = get_concurrency_manager()
    can_accept, reason = await concurrency_mgr.can_accept_new_stream()
    if not can_accept:
        return JSONResponse(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            content={"success": False, "message": f"服务器过载,无法接受新任务: {reason}", "task_id": task_id},
        )
    registered_now = await concurrency_mgr.register_stream(stream_id)
    if not registered_now:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"success": False, "message": "实时任务注册失败", "task_id": task_id},
        )

    start_ts = parse_schedule_time(request.start_time)
    end_ts = parse_schedule_time(request.end_time)
    estimated_total_frames = None
    if start_ts is not None and end_ts is not None and end_ts > start_ts:
        estimated_total_frames = int(round((end_ts - start_ts) * float(settings.video_record_fps or 25.0)))

    task_store.create(task_id, "realtime", "实时点数任务已提交")
    if estimated_total_frames:
        task_store.update(task_id, total_frames=estimated_total_frames)
    active_connections[stream_id] = None

    def run_task() -> None:
        import asyncio

        async def run_async() -> None:
            memory_monitor = get_memory_monitor()
            run_started = time.monotonic()
            last_frame_at = None
            last_frame_clock = None
            processed_frames = 0
            try:
                logger.info("realtime task started: task_id=%s stream_id=%s source=%s output_dir=%s save_video=%s estimated_total_frames=%s",
                            task_id, stream_id, _redact_stream_url(stream_url), output_dir, need_video, estimated_total_frames)
                task_store.update(task_id, status="processing", message="开始处理实时流")
                await send_view_url_callback(task_id, play_url)

                def on_frame(frame_result, _frame):
                    nonlocal processed_frames, last_frame_at, last_frame_clock
                    processed_frames = frame_result.frame_idx
                    last_frame_at = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
                    last_frame_clock = time.monotonic()
                    if frame_result.frame_idx == 1 or frame_result.frame_idx % 25 == 0:
                        task_store.update(
                            task_id,
                            status="processing",
                            message="实时点数处理中",
                            processed_frames=frame_result.frame_idx,
                        )

                summary = RealtimeCountingService().run(
                    RealtimeCountingJob(
                        source=stream_url,
                        output_dir=str(output_dir),
                        save_video=need_video,
                        rtsp_transport=str(config.get("rtsp_transport", "tcp")),
                        record_stream_output=stream_output,
                        record_stream_format=stream_format,
                        record_stream_play_url=explicit_play_url,
                        engine_config=config,
                        start_time=request.start_time,
                        end_time=request.end_time,
                        metadata={"start_time": request.start_time, "end_time": request.end_time},
                    ),
                    on_frame=on_frame,
                )
                stats = summary.result.stats
                output_video_url = publish_video_url(summary.result.output_video, prefix=task_id) if summary.result.output_video else ""
                task_store.update(
                    task_id,
                    status="completed",
                    message="处理完成",
                    processed_frames=summary.result.frames,
                    result={
                        "summary_path": summary.summary_path,
                        "output_video": summary.result.output_video,
                        "output_video_url": output_video_url,
                        "stream_output": summary.result.stream_output,
                        "stream_play_url": summary.result.stream_play_url,
                        "pipeline_profile": summary.result.pipeline_profile,
                        "forward_count": stats.forward_count,
                        "backward_count": stats.backward_count,
                        "net_count": stats.net_count,
                        "frame_count": stats.frame_count,
                    },
                )
                await concurrency_mgr.update_stream_stats(
                    stream_id,
                    frame_count=summary.result.frames,
                    memory_mb=memory_monitor.get_memory_mb(),
                )
                await send_finish_callback(
                    task_id,
                    count_actual=stats.net_count,
                    video_url=output_video_url,
                    img_urls=[],
                )
            except Exception as exc:
                # The writer has closed before run() raises; size is evidence of
                # an existing artifact, not proof that the MP4 decodes fully.
                artifacts = []
                try:
                    for path in sorted(output_dir.glob("*.mp4")):
                        artifacts.append({"path": str(path), "bytes": path.stat().st_size})
                except OSError:
                    logger.warning("realtime failure artifact inspection failed: task_id=%s output_dir=%s", task_id, output_dir, exc_info=True)
                logger.error("实时任务失败: task_id=%s stream_id=%s error_type=%s elapsed_s=%.3f processed_frames=%s estimated_total_frames=%s last_frame_at=%s last_frame_age_s=%s source=%s local_videos=%s error=%s",
                             task_id, stream_id, type(exc).__name__, time.monotonic() - run_started, processed_frames,
                             estimated_total_frames, last_frame_at,
                             round(time.monotonic() - last_frame_clock, 3) if last_frame_clock is not None else None,
                             _redact_stream_url(stream_url), artifacts, exc, exc_info=True)
                task_store.update(task_id, status="failed", message=f"实时任务失败: {exc}", error=str(exc))
                await send_finish_callback(task_id, count_actual=0, video_url="", img_urls=[], status=0, error=str(exc))
            finally:
                active_connections.pop(stream_id, None)
                await concurrency_mgr.unregister_stream(stream_id)

        asyncio.run(run_async())

    threading.Thread(target=run_task, name=f"realtime-{stream_id}", daemon=True).start()
    return RealtimeCountingService.submit_response(
        task_id=task_id,
        stream_id=stream_id,
        start_time=request.start_time,
        end_time=request.end_time,
        need_video=need_video,
        play_url=play_url,
        stream_output=stream_output,
        stream_format=stream_format,
    ).to_dict()


@router.websocket("/ws/video/{stream_id}")
async def video_stream_websocket(websocket: WebSocket, stream_id: str) -> None:
    concurrency_mgr = get_concurrency_manager()
    can_accept, reason = await concurrency_mgr.can_accept_new_stream()
    if not can_accept:
        await websocket.accept()
        await websocket.send_json(WebSocketEnvelope(type="error", data={
            "code": "SERVICE_OVERLOAD",
            "message": f"服务器过载,无法接受新连接: {reason}",
            "compatMode": "websocket-binary",
        }).to_dict())
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return
    registered = await concurrency_mgr.register_stream(stream_id)
    if not registered:
        await websocket.accept()
        await websocket.send_json(WebSocketEnvelope(type="error", data={
            "code": "REGISTRATION_FAILED",
            "message": "流注册失败",
            "compatMode": "websocket-binary",
        }).to_dict())
        await websocket.close(code=status.WS_1011_INTERNAL_ERROR)
        return

    await websocket.accept()
    active_connections[stream_id] = websocket
    session = WebSocketBinaryCountingSession(stream_id)
    logger.info("WebSocket二进制兼容连接建立: stream_id=%s", stream_id)
    await websocket.send_json(WebSocketEnvelope(type="connected", data={
        "stream_id": stream_id,
        "message": "连接成功，准备接收视频流",
        "compatMode": "websocket-binary",
    }).to_dict())

    last_stats_sent = 0
    try:
        while True:
            message = await websocket.receive()
            if message.get("type") == "websocket.disconnect":
                break

            if "text" in message:
                try:
                    data = json.loads(message["text"])
                except json.JSONDecodeError as exc:
                    await websocket.send_json(WebSocketEnvelope(type="error", data={"message": "JSON格式错误", "details": str(exc)}).to_dict())
                    continue

                msg_type = data.get("type") or data.get("status")
                if msg_type == "start":
                    status_payload = session.start(data)
                    await send_view_url_callback(session.task_id, session.play_url)
                    await websocket.send_json(WebSocketEnvelope(type="status", data=status_payload).to_dict())
                elif msg_type == "get_stats":
                    await websocket.send_json(WebSocketEnvelope(type="stats", data=session.stats_payload).to_dict())
                elif msg_type == "heartbeat":
                    await websocket.send_json(WebSocketEnvelope(type="heartbeat", data={"compatMode": "websocket-binary"}).to_dict())
                elif msg_type == "stop":
                    await websocket.send_json(WebSocketEnvelope(type="status", data=session.stop()).to_dict())
                    break
                else:
                    await websocket.send_json(WebSocketEnvelope(type="error", data={"message": "未知的消息类型", "details": f"type={msg_type}"}).to_dict())
                continue

            if "bytes" in message:
                frame_data = message["bytes"]
                control = _try_parse_binary_control(frame_data)
                if control is not None:
                    msg_type = control.get("type") or control.get("status")
                    if msg_type == "start":
                        status_payload = session.start(control)
                        await send_view_url_callback(session.task_id, session.play_url)
                        await websocket.send_json(WebSocketEnvelope(type="status", data=status_payload).to_dict())
                    elif msg_type == "get_stats":
                        await websocket.send_json(WebSocketEnvelope(type="stats", data=session.stats_payload).to_dict())
                    elif msg_type == "heartbeat":
                        await websocket.send_json(WebSocketEnvelope(type="heartbeat", data={"compatMode": "websocket-binary"}).to_dict())
                    elif msg_type == "stop":
                        await websocket.send_json(WebSocketEnvelope(type="status", data=session.stop()).to_dict())
                        break
                    else:
                        await websocket.send_json(WebSocketEnvelope(type="error", data={"message": "未知的消息类型", "details": f"type={msg_type}"}).to_dict())
                    continue

                receive_t = time.perf_counter()
                try:
                    encoded_frame, stats_payload = session.process_frame(frame_data)
                except Exception as exc:
                    logger.error("WebSocket二进制帧处理失败: stream_id=%s, error=%s", stream_id, exc, exc_info=True)
                    await websocket.send_json(WebSocketEnvelope(type="error", data={"message": "二进制帧处理失败", "details": str(exc)}).to_dict())
                    continue

                if encoded_frame is not None:
                    await websocket.send_bytes(encoded_frame)
                if session.frame_count - last_stats_sent >= 30:
                    last_stats_sent = session.frame_count
                    payload = dict(stats_payload)
                    payload["receive_process_ms"] = round((time.perf_counter() - receive_t) * 1000.0, 2)
                    payload["compatMode"] = "websocket-binary"
                    await websocket.send_json(WebSocketEnvelope(type="stats", data=payload).to_dict())
                continue

            await websocket.send_json(WebSocketEnvelope(type="error", data={"message": "未知的WebSocket消息"}).to_dict())
    except WebSocketDisconnect:
        logger.info("WebSocket二进制兼容连接断开: stream_id=%s", stream_id)
    except Exception as exc:
        logger.error("WebSocket二进制兼容处理异常: stream_id=%s, error=%s", stream_id, exc, exc_info=True)
        try:
            await websocket.send_json(WebSocketEnvelope(type="error", data={"message": "服务器错误", "details": str(exc)}).to_dict())
        except Exception:
            pass
    finally:
        stats = session.engine.get_stats() if session.engine else None
        if stats is not None:
            await concurrency_mgr.update_stream_stats(
                stream_id=stream_id,
                frame_count=stats.frame_count,
                memory_mb=get_memory_monitor().get_memory_mb(),
            )
        if session.started:
            session.stop()
        await concurrency_mgr.unregister_stream(stream_id)
        session.close()
        active_connections.pop(stream_id, None)
        logger.info("WebSocket二进制兼容资源清理完成: stream_id=%s, frames=%s", stream_id, session.frame_count)


@router.get("/streams/active")
def get_active_streams() -> dict:
    concurrency_mgr = get_concurrency_manager()
    system_status = concurrency_mgr.get_system_status()
    return {
        "success": True,
        "message": "success",
        "data": {
            "active_streams": list(active_connections.keys()),
            "total_count": len(active_connections),
            "system_status": system_status,
        },
    }


@router.get("/streams/capacity")
async def get_capacity_status() -> dict:
    concurrency_mgr = get_concurrency_manager()
    can_accept, reason = await concurrency_mgr.can_accept_new_stream()
    system_status = concurrency_mgr.get_system_status()
    active = int(system_status.get("active_streams", 0) or 0)
    max_streams = int(system_status.get("max_concurrent_streams", 0) or 0)
    return {
        "success": True,
        "message": "success",
        "data": {
            "can_accept_new_stream": can_accept,
            "reason": reason,
            "active_streams": active,
            "max_concurrent_streams": max_streams,
            "system_memory_percent": system_status.get("system_memory_percent", 0.0),
            "system_memory_available_mb": system_status.get("system_memory_available_mb", 0.0),
            "process_memory_mb": system_status.get("process_memory_mb", 0.0),
            "available_slots": max(0, max_streams - active),
            "streams": system_status.get("streams", {}),
        },
    }
