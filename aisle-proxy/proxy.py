from __future__ import annotations

import asyncio
import json
import logging
import hashlib
from datetime import datetime, timezone
import uuid
from contextlib import asynccontextmanager
import signal
import shutil
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import quote, urlparse, urlunparse

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, RedirectResponse, Response
import httpx
import os
import psutil


TARGET = "https://u484166-h9by-7d274332.bjb2.seetacloud.com:8443"
TEST_FINISH_TARGET = os.getenv("TEST_FINISH_TARGET", "http://192.168.2.199/api/iot/iotVisionTask/taskFinishCallback")
TEST_VIEW_TARGET = os.getenv("TEST_VIEW_TARGET", "http://192.168.2.199/api/iot/iotVisionTask/taskViewUrlCallback")
PROD_FINISH_TARGET = os.getenv("PROD_FINISH_TARGET", "https://digital.farmmanager.cn/api/iot/iotVisionTask/taskFinishCallback")
PROD_VIEW_TARGET = os.getenv("PROD_VIEW_TARGET", "https://digital.farmmanager.cn/api/iot/iotVisionTask/taskViewUrlCallback")
TEST_SOURCE_IP_PREFIXES = tuple(
    item.strip()
    for item in os.getenv("TEST_SOURCE_IP_PREFIXES", "192.168.2.199").split(",")
    if item.strip()
)
POLL_INTERVAL_SECONDS = float(os.getenv("POLL_INTERVAL_SECONDS", "5"))
POLL_TIMEOUT_SECONDS = float(os.getenv("POLL_TIMEOUT_SECONDS", "28800"))
MAX_UPLOAD_BYTES = int(os.getenv("MAX_UPLOAD_BYTES", str(2 * 1024 * 1024 * 1024)))
VIDEO_CACHE_DIR = Path(os.getenv("VIDEO_CACHE_DIR", "/mnt/sdc/deepseek_vllm/fengshuisheng/others/aisle-proxy/video-cache"))
KEEP_SOURCE_VIDEOS = os.getenv("KEEP_SOURCE_VIDEOS", "true").lower() not in {"0", "false", "no"}
RESULT_VIDEO_DIR = Path(os.getenv("RESULT_VIDEO_DIR", "/mnt/sdc/deepseek_vllm/fengshuisheng/others/aisle-proxy/result-videos"))
VIDEO_MAP_PATH = Path(os.getenv("VIDEO_MAP_PATH", "/mnt/sdc/deepseek_vllm/fengshuisheng/others/aisle-proxy/video-url-map.json"))
PUBLIC_VIDEO_BASE_URL = os.getenv("PUBLIC_VIDEO_BASE_URL", "http://192.168.3.159:8000/videos")
TEST_PUBLIC_VIDEO_BASE_URL = os.getenv("TEST_PUBLIC_VIDEO_BASE_URL", "http://192.168.3.159:8000/videos")
PROD_PUBLIC_VIDEO_BASE_URL = os.getenv("PROD_PUBLIC_VIDEO_BASE_URL", PUBLIC_VIDEO_BASE_URL)
REALTIME_RELAY_ENABLED = os.getenv("REALTIME_RELAY_ENABLED", "true").lower() not in {"0", "false", "no"}
REALTIME_RELAY_STREAM_PATH_DEFAULT = os.getenv("REALTIME_RELAY_STREAM_PATH_DEFAULT", "/Streaming/Channels/102")
REALTIME_RELAY_AUTODL_BASE_URL = os.getenv("REALTIME_RELAY_AUTODL_BASE_URL", "http://127.0.0.1:8018/live")
REALTIME_RELAY_LOCAL_RTMP_BASE_URL = os.getenv("REALTIME_RELAY_LOCAL_RTMP_BASE_URL", "rtmp://127.0.0.1:1935/live")
REALTIME_RELAY_LOCAL_HTTP_BASE_URL = os.getenv("REALTIME_RELAY_LOCAL_HTTP_BASE_URL", "http://127.0.0.1:8080/live")
REALTIME_RELAY_READY_TIMEOUT_SECONDS = float(os.getenv("REALTIME_RELAY_READY_TIMEOUT_SECONDS", "20"))
REALTIME_RELAY_WARMUP_SECONDS = float(os.getenv("REALTIME_RELAY_WARMUP_SECONDS", "2"))
REALTIME_RELAY_CODEC = os.getenv("REALTIME_RELAY_CODEC", "copy").strip().lower()
FFMPEG_BIN = os.getenv("FFMPEG_BIN", "ffmpeg")
FFMPEG_LOG_DIR = Path(os.getenv("FFMPEG_LOG_DIR", "/mnt/sdc/deepseek_vllm/fengshuisheng/others/aisle-proxy/logs/ffmpeg-relay"))
AUTODL_API_KEY = os.getenv("AUTODL_API_KEY", "").strip()
AUTODL_CLEANUP_BASE_URL = os.getenv("AUTODL_CLEANUP_BASE_URL", TARGET).rstrip("/")
HISTORY_VIDEO_HOST_REWRITE = {
    item.split("=", 1)[0].strip(): item.split("=", 1)[1].strip()
    for item in os.getenv("HISTORY_VIDEO_HOST_REWRITE", "").split(",")
    if "=" in item and item.split("=", 1)[0].strip() and item.split("=", 1)[1].strip()
}
ALLOWED_VIDEO_HOST_PREFIXES = tuple(
    item.strip()
    for item in os.getenv("ALLOWED_VIDEO_HOST_PREFIXES", "192.168.2.199,192.168.").split(",")
    if item.strip()
)
VIDEO_EXTS = {".mp4", ".avi", ".mov", ".mkv", ".flv", ".m4v", ".ts", ".ps"}

@asynccontextmanager
async def lifespan(_app):
    await log_startup()
    try:
        yield
    finally:
        await log_shutdown()


app = FastAPI(title="aisle-proxy", lifespan=lifespan)
client = httpx.AsyncClient(timeout=3600.0)
logger = logging.getLogger("aisle-proxy")


class EventFormatter(logging.Formatter):
    def formatTime(self, record, datefmt=None):
        return datetime.fromtimestamp(record.created, timezone.utc).isoformat(timespec="milliseconds")


if not logger.handlers:
    handler = logging.StreamHandler()
    handler.setFormatter(EventFormatter("%(asctime)s %(levelname)s pid=%(process)d %(message)s"))
    logger.addHandler(handler)
logger.setLevel(logging.INFO)
logger.propagate = False
BUILD_SHA256 = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
watched_tasks: set[str] = set()
task_callback_targets: dict[str, tuple[str, str, str]] = {}
task_types: dict[str, str] = {}
task_history_mv_names: dict[str, str] = {}
video_url_map: dict[str, str] = {}
downloading_videos: set[str] = set()
realtime_relay_processes: dict[str, subprocess.Popen] = {}
relay_observers: set[asyncio.Task] = set()
relay_stop_reasons: dict[int, str] = {}


async def log_startup():
    logger.info(
        "proxy startup: source=%s sha256=%s cwd=%s target=%s poll_interval_s=%s poll_timeout_s=%s policy=retry_preserve_relay",
        Path(__file__).resolve(), BUILD_SHA256, Path.cwd(), _mask_url(TARGET),
        POLL_INTERVAL_SECONDS, POLL_TIMEOUT_SECONDS,
    )


async def log_shutdown():
    logger.warning("proxy shutdown: watched_tasks=%s relay_states=%s", sorted(watched_tasks),
                   {task_id: _relay_state(task_id) for task_id in realtime_relay_processes})


def _relay_state(task_id: str) -> str:
    process = realtime_relay_processes.get(task_id)
    if process is None:
        return "none"
    code = process.poll()
    return f"pid:{process.pid},state:{'running' if code is None else 'exited'},returncode:{code}"


def _autodl_headers(extra: dict[str, str] | None = None) -> dict[str, str]:
    headers = dict(extra or {})
    if AUTODL_API_KEY:
        headers.setdefault("X-API-Key", AUTODL_API_KEY)
    return headers


def _bytes_to_mb(value: int | float) -> float:
    return round(float(value) / 1024 / 1024, 2)


def _bytes_to_gb(value: int | float) -> float:
    return round(float(value) / 1024 / 1024 / 1024, 2)


def _dir_usage_payload(path: Path) -> dict:
    total = 0
    file_count = 0
    if not path.exists():
        return {
            "path": str(path),
            "size_mb": 0.0,
            "size_gb": 0.0,
            "file_count": 0,
            "exists": False,
        }
    for item in path.rglob("*"):
        try:
            if item.is_file():
                total += item.stat().st_size
                file_count += 1
        except OSError:
            continue
    return {
        "path": str(path),
        "size_mb": _bytes_to_mb(total),
        "size_gb": _bytes_to_gb(total),
        "file_count": file_count,
        "exists": True,
    }


def _disk_usage_payload(path: Path) -> dict:
    probe_path = path if path.exists() else path.parent
    usage = shutil.disk_usage(probe_path)
    return {
        "path": str(path),
        "total_gb": _bytes_to_gb(usage.total),
        "used_gb": _bytes_to_gb(usage.used),
        "free_gb": _bytes_to_gb(usage.free),
        "percent": round(usage.used / usage.total * 100, 2) if usage.total else 0.0,
    }


def _system_metrics_payload() -> dict:
    memory = psutil.virtual_memory()
    process = psutil.Process(os.getpid())
    return {
        "system_memory": {
            "total_mb": _bytes_to_mb(memory.total),
            "available_mb": _bytes_to_mb(memory.available),
            "used_mb": _bytes_to_mb(memory.used),
            "percent": round(float(memory.percent), 2),
        },
        "process_memory": {
            "rss_mb": _bytes_to_mb(process.memory_info().rss),
        },
        "disk": {
            "video_cache": _disk_usage_payload(VIDEO_CACHE_DIR),
            "result_videos": _disk_usage_payload(RESULT_VIDEO_DIR),
        },
        "directories": {
            "video_cache": _dir_usage_payload(VIDEO_CACHE_DIR),
            "result_videos": _dir_usage_payload(RESULT_VIDEO_DIR),
        },
    }


@app.get("/health")
async def health():
    return {
        "status": "ok",
        "build_sha256": BUILD_SHA256,
        "poll_failure_policy": "retry_preserve_relay",
        "metrics": _system_metrics_payload(),
        "target": TARGET,
        "test_finish_target": TEST_FINISH_TARGET,
        "test_view_target": TEST_VIEW_TARGET,
        "prod_finish_target": PROD_FINISH_TARGET,
        "prod_view_target": PROD_VIEW_TARGET,
        "test_source_ip_prefixes": TEST_SOURCE_IP_PREFIXES,
        "task_callback_targets": task_callback_targets,
        "task_types": task_types,
        "task_history_mv_names": task_history_mv_names,
        "public_video_base_url": PUBLIC_VIDEO_BASE_URL,
        "test_public_video_base_url": TEST_PUBLIC_VIDEO_BASE_URL,
        "prod_public_video_base_url": PROD_PUBLIC_VIDEO_BASE_URL,
        "history_video_host_rewrite": HISTORY_VIDEO_HOST_REWRITE,
        "keep_source_videos": KEEP_SOURCE_VIDEOS,
        "video_cache_dir": str(VIDEO_CACHE_DIR),
        "result_video_dir": str(RESULT_VIDEO_DIR),
        "realtime_relay_enabled": REALTIME_RELAY_ENABLED,
        "realtime_relay_stream_path_default": REALTIME_RELAY_STREAM_PATH_DEFAULT,
        "realtime_relay_autodl_base_url": REALTIME_RELAY_AUTODL_BASE_URL,
        "realtime_relay_local_rtmp_base_url": REALTIME_RELAY_LOCAL_RTMP_BASE_URL,
        "realtime_relay_local_http_base_url": REALTIME_RELAY_LOCAL_HTTP_BASE_URL,
        "realtime_relay_ready_timeout_seconds": REALTIME_RELAY_READY_TIMEOUT_SECONDS,
        "realtime_relay_warmup_seconds": REALTIME_RELAY_WARMUP_SECONDS,
        "realtime_relay_codec": REALTIME_RELAY_CODEC,
        "active_realtime_relays": {
            task_id: process.pid
            for task_id, process in realtime_relay_processes.items()
            if process.poll() is None
        },
        "mapped_videos": len(video_url_map),
        "downloading_videos": sorted(downloading_videos),
        "watched_tasks": sorted(watched_tasks),
    }


@app.get("/storage")
async def storage():
    metrics = _system_metrics_payload()
    return {
        "status": "ok",
        "disk": metrics["disk"],
        "directories": metrics["directories"],
    }


@app.get("/storage/summary")
async def storage_summary():
    directories = _system_metrics_payload()["directories"]
    lines = [
        f"video-cache: {directories['video_cache']['size_gb']} GB ({directories['video_cache']['size_mb']} MB), files={directories['video_cache']['file_count']}",
        f"result-videos: {directories['result_videos']['size_gb']} GB ({directories['result_videos']['size_mb']} MB), files={directories['result_videos']['file_count']}",
    ]
    return Response(content=("\n".join(lines) + "\n").encode("utf-8"), media_type="text/plain; charset=utf-8")


def _callback_targets_for_request(request: Request) -> tuple[str, str, str]:
    client_host = request.client.host if request.client else ""
    if any(client_host.startswith(prefix) for prefix in TEST_SOURCE_IP_PREFIXES):
        return "test", TEST_FINISH_TARGET, TEST_VIEW_TARGET
    return "prod", PROD_FINISH_TARGET, PROD_VIEW_TARGET


def _callback_targets_for_task(task_id: str) -> tuple[str, str, str]:
    return task_callback_targets.get(task_id, ("prod", PROD_FINISH_TARGET, PROD_VIEW_TARGET))


def _extract_task_id(payload: dict, response_payload: dict | None = None) -> str:
    for source in (response_payload or {}, payload or {}):
        for key in ("taskId", "task_id", "taskID", "id"):
            value = source.get(key)
            if value is not None and str(value).strip():
                return str(value).strip()
    return ""


def _safe_stream_key(task_id: str) -> str:
    safe = "".join(ch if ch.isalnum() or ch in {"-", "_"} else "_" for ch in str(task_id or "").strip())
    return f"task_{safe or 'unknown'}"


def _extract_stream_path(payload: dict) -> str:
    for key in ("streamPath", "stream_path", "rtspPath", "rtsp_path"):
        value = payload.get(key)
        if value is not None and str(value).strip():
            path = str(value).strip()
            return path if path.startswith("/") else f"/{path}"
    for key in ("channel", "channelNo", "channel_no", "streamChannel", "stream_channel"):
        value = payload.get(key)
        if value is not None and str(value).strip():
            channel = str(value).strip().strip("/")
            if channel.isdigit():
                return f"/Streaming/Channels/{channel}"
            if channel:
                return channel if channel.startswith("/") else f"/{channel}"
    default_path = REALTIME_RELAY_STREAM_PATH_DEFAULT.strip() or "/Streaming/Channels/102"
    return default_path if default_path.startswith("/") else f"/{default_path}"


def _build_rtsp_url(payload: dict) -> str:
    existing = str(payload.get("rtspUrl") or payload.get("rtsp_url") or "").strip()
    if existing:
        return existing
    stream_ip = str(payload.get("streamIp") or payload.get("stream_ip") or "").strip()
    stream_port = str(payload.get("streamPort") or payload.get("stream_port") or "").strip()
    username = str(payload.get("username") or "").strip()
    password = str(payload.get("password") or "").strip()
    if not all([stream_ip, stream_port, username, password]):
        missing = [
            name
            for name, value in {
                "streamIp": stream_ip,
                "streamPort": stream_port,
                "username": username,
                "password": password,
            }.items()
            if not value
        ]
        raise RuntimeError(f"missing realtime RTSP fields: {missing}")
    stream_path = _extract_stream_path(payload)
    return f"rtsp://{quote(username, safe='')}:{quote(password, safe='')}@{stream_ip}:{stream_port}{stream_path}"


def _mask_url(url: str) -> str:
    try:
        parsed = urlparse(str(url or ""))
        host = parsed.hostname or ""
        if ":" in host:
            host = f"[{host}]"
        if parsed.port:
            host = f"{host}:{parsed.port}"
        netloc = f"***:***@{host}" if parsed.username is not None else host
        return urlunparse((parsed.scheme, netloc, parsed.path, "", "REDACTED" if parsed.query else "", ""))
    except ValueError:
        return "<invalid-url>"


def _relay_log_marker(log_path: Path, message: str) -> None:
    try:
        with log_path.open("ab") as log_file:
            stamp = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
            log_file.write(f"\n{stamp} {message}\n".encode("utf-8"))
    except OSError:
        logger.exception("relay lifecycle log unavailable: log=%s", log_path)


async def _observe_relay_exit(task_id: str, process: subprocess.Popen, log_path: Path) -> None:
    started = asyncio.get_running_loop().time()
    try:
        while process.poll() is None:
            await asyncio.sleep(2)
        reason = relay_stop_reasons.pop(process.pid, "process_exit_without_proxy_stop")
        elapsed = asyncio.get_running_loop().time() - started
        log = logger.info if reason != "process_exit_without_proxy_stop" else logger.error
        log("realtime relay exited: task_id=%s pid=%s returncode=%s reason=%s lifetime_s=%.3f log=%s",
            task_id, process.pid, process.returncode, reason, elapsed, log_path)
        _relay_log_marker(log_path, f"relay_exit task_id={task_id} pid={process.pid} returncode={process.returncode} reason={reason}")
    except asyncio.CancelledError:
        logger.warning("relay exit observer cancelled: task_id=%s pid=%s returncode=%s action=no_signal_sent",
                       task_id, process.pid, process.poll())
        raise


async def _wait_relay_ready(stream_key: str) -> None:
    local_url = f"{REALTIME_RELAY_LOCAL_HTTP_BASE_URL.rstrip('/')}/{stream_key}.flv"
    deadline = asyncio.get_running_loop().time() + REALTIME_RELAY_READY_TIMEOUT_SECONDS
    last_error = ""
    timeout = httpx.Timeout(connect=2.0, read=2.0, write=2.0, pool=2.0)
    while asyncio.get_running_loop().time() < deadline:
        try:
            async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as local_client:
                async with local_client.stream("GET", local_url) as response:
                    if response.status_code == 200:
                        logger.info("realtime relay ready: stream_key=%s url=%s", stream_key, local_url)
                        return
                    last_error = f"status={response.status_code}"
        except Exception as exc:
            last_error = str(exc)
        await asyncio.sleep(0.5)
    raise RuntimeError(f"realtime relay not ready: stream_key={stream_key} url={local_url} last_error={last_error}")


async def _start_realtime_relay(task_id: str, payload: dict) -> str:
    if not REALTIME_RELAY_ENABLED:
        return ""
    existing_stream_url = str(payload.get("streamUrl") or payload.get("stream_url") or "").strip()
    if existing_stream_url:
        logger.info("realtime relay skipped: task_id=%s existing streamUrl=%s", task_id, _mask_url(existing_stream_url))
        return existing_stream_url
    if not task_id:
        raise RuntimeError("missing taskId for realtime relay")

    old_process = realtime_relay_processes.get(task_id)
    if old_process and old_process.poll() is None:
        logger.info("realtime relay reused: task_id=%s pid=%s", task_id, old_process.pid)
        return f"{REALTIME_RELAY_AUTODL_BASE_URL.rstrip('/')}/{_safe_stream_key(task_id)}.flv"

    rtsp_url = _build_rtsp_url(payload)
    stream_key = _safe_stream_key(task_id)
    output_url = f"{REALTIME_RELAY_LOCAL_RTMP_BASE_URL.rstrip('/')}/{stream_key}"
    autodl_stream_url = f"{REALTIME_RELAY_AUTODL_BASE_URL.rstrip('/')}/{stream_key}.flv"

    FFMPEG_LOG_DIR.mkdir(parents=True, exist_ok=True)
    log_path = FFMPEG_LOG_DIR / f"{stream_key}.log"
    _relay_log_marker(log_path, f"relay_start task_id={task_id} proxy_pid={os.getpid()} build={BUILD_SHA256}")
    args = [
        FFMPEG_BIN,
        "-hide_banner",
        "-loglevel",
        "warning",
        "-stats",
        "-rtsp_transport",
        "tcp",
        "-fflags",
        "+genpts+discardcorrupt",
        "-err_detect",
        "ignore_err",
        "-i",
        rtsp_url,
        "-map",
        "0:v:0",
        "-an",
    ]
    if REALTIME_RELAY_CODEC == "copy":
        args.extend(["-c:v", "copy"])
    else:
        args.extend([
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-tune",
            "zerolatency",
            "-pix_fmt",
            "yuv420p",
            "-r",
            "25",
            "-g",
            "25",
            "-keyint_min",
            "25",
            "-sc_threshold",
            "0",
        ])
    args.extend(["-f", "flv", output_url])
    logger.info(
        "realtime relay start: task_id=%s stream_key=%s codec=%s input=%s output=%s autodl=%s log=%s",
        task_id,
        stream_key,
        REALTIME_RELAY_CODEC,
        _mask_url(rtsp_url),
        output_url,
        autodl_stream_url,
        log_path,
    )
    with log_path.open("ab", buffering=0) as log_file:
        process = subprocess.Popen(args, stdout=log_file, stderr=log_file, start_new_session=True)
    realtime_relay_processes[task_id] = process
    logger.info("realtime relay spawned: task_id=%s pid=%s log=%s", task_id, process.pid, log_path)
    observer = asyncio.create_task(_observe_relay_exit(task_id, process, log_path))
    relay_observers.add(observer)
    observer.add_done_callback(relay_observers.discard)
    await _wait_relay_ready(stream_key)
    if process.poll() is not None:
        raise RuntimeError(f"ffmpeg relay exited early: task_id={task_id} code={process.returncode} log={log_path}")
    if REALTIME_RELAY_WARMUP_SECONDS > 0:
        logger.info("realtime relay warmup: task_id=%s stream_key=%s seconds=%.2f", task_id, stream_key, REALTIME_RELAY_WARMUP_SECONDS)
        await asyncio.sleep(REALTIME_RELAY_WARMUP_SECONDS)
        if process.poll() is not None:
            raise RuntimeError(f"ffmpeg relay exited during warmup: task_id={task_id} code={process.returncode} log={log_path}")
    return autodl_stream_url


def _stop_realtime_relay(task_id: str, *, reason: str) -> None:
    process = realtime_relay_processes.pop(task_id, None)
    if not process:
        logger.info("realtime relay stop skipped: task_id=%s reason=%s state=none", task_id, reason)
        return
    if process.poll() is not None:
        logger.info("realtime relay already stopped: task_id=%s pid=%s code=%s reason=%s", task_id, process.pid, process.returncode, reason)
        return
    logger.info("realtime relay stop requested: task_id=%s pid=%s reason=%s signal=SIGTERM", task_id, process.pid, reason)
    relay_stop_reasons[process.pid] = reason
    try:
        os.killpg(process.pid, signal.SIGTERM)
        logger.info("realtime relay signal sent: task_id=%s pid=%s reason=%s signal=SIGTERM", task_id, process.pid, reason)
    except ProcessLookupError:
        logger.info("realtime relay signal skipped: task_id=%s pid=%s reason=%s state=process_missing", task_id, process.pid, reason)
        return
    except Exception as exc:
        relay_stop_reasons.pop(process.pid, None)
        logger.exception("failed to terminate realtime relay: task_id=%s pid=%s reason=%s error_type=%s", task_id, process.pid, reason, type(exc).__name__)
        return


def _load_video_map() -> None:
    global video_url_map
    if not VIDEO_MAP_PATH.exists():
        video_url_map = {}
        return
    try:
        loaded = json.loads(VIDEO_MAP_PATH.read_text(encoding="utf-8"))
        video_url_map = {str(k): str(v) for k, v in loaded.items() if str(k).strip() and str(v).strip()}
    except Exception as exc:
        logger.warning("failed to load video map: path=%s error=%s", VIDEO_MAP_PATH, exc)
        video_url_map = {}


def _save_video_map() -> None:
    VIDEO_MAP_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = VIDEO_MAP_PATH.with_suffix(VIDEO_MAP_PATH.suffix + ".tmp")
    tmp_path.write_text(json.dumps(video_url_map, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp_path.replace(VIDEO_MAP_PATH)


def _safe_result_filename(video_url: str) -> str:
    parsed = urlparse(str(video_url or ""))
    name = Path(parsed.path).name
    if not name or name in {".", ".."}:
        return ""
    safe = "".join(ch if ch.isalnum() or ch in {"-", "_", "."} else "_" for ch in name)
    if Path(safe).suffix.lower() not in VIDEO_EXTS:
        return ""
    return safe


def _public_video_url(filename: str, env_name: str) -> str:
    base_url = TEST_PUBLIC_VIDEO_BASE_URL if env_name == "test" else PROD_PUBLIC_VIDEO_BASE_URL
    return f"{base_url.rstrip('/')}/{filename}"


async def _mirror_result_video(filename: str, source_url: str) -> None:
    if not filename or not source_url:
        return
    target = RESULT_VIDEO_DIR / filename
    if target.exists():
        return
    if filename in downloading_videos:
        return
    downloading_videos.add(filename)
    tmp_path = target.with_suffix(target.suffix + ".downloading")
    try:
        RESULT_VIDEO_DIR.mkdir(parents=True, exist_ok=True)
        logger.info("result video mirror start: filename=%s source=%s temp=%s", filename, source_url, tmp_path)
        size = 0
        timeout = httpx.Timeout(connect=30.0, read=1800.0, write=1800.0, pool=30.0)
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True, verify=False) as local_client:
            async with local_client.stream("GET", source_url) as response:
                response.raise_for_status()
                with tmp_path.open("wb") as output:
                    async for chunk in response.aiter_bytes(1024 * 1024):
                        if chunk:
                            size += len(chunk)
                            output.write(chunk)
        tmp_path.replace(target)
        logger.info("result video mirror done: filename=%s size=%.2fMB path=%s", filename, size / 1024 / 1024, target)
    except Exception as exc:
        logger.exception("result video mirror failed: filename=%s source=%s error=%s", filename, source_url, exc)
        tmp_path.unlink(missing_ok=True)
    finally:
        downloading_videos.discard(filename)


async def _cleanup_autodl_task(task_id: str) -> None:
    if not AUTODL_API_KEY or not task_id:
        return
    cleanup_url = f"{AUTODL_CLEANUP_BASE_URL}/api/v1/maintenance/cleanup/{task_id}"
    try:
        logger.info("auto cleanup start: task_id=%s url=%s", task_id, cleanup_url)
        resp = await client.post(
            cleanup_url,
            headers=_autodl_headers(),
            timeout=60.0,
        )
        logger.info("auto cleanup response: task_id=%s status=%s body=%s", task_id, resp.status_code, resp.text[:500])
    except Exception as exc:
        logger.exception("auto cleanup failed: task_id=%s error=%s", task_id, exc)


def _register_result_video(source_url: str, env_name: str, task_id: str = "", task_type: str = "") -> str:
    filename = _safe_result_filename(source_url)
    if not filename:
        return source_url
    video_url_map[filename] = source_url
    try:
        _save_video_map()
    except Exception as exc:
        logger.warning("failed to save video map: filename=%s error=%s", filename, exc)
    async def mirror_then_cleanup() -> None:
        await _mirror_result_video(filename, source_url)
        if task_id and task_type in {"history", "realtime"}:
            await _cleanup_autodl_task(task_id)

    asyncio.create_task(mirror_then_cleanup())
    return _public_video_url(filename, env_name)


_load_video_map()


def _extract_result(progress_payload: dict) -> dict:
    data = progress_payload.get("data") or {}
    result = data.get("result") or {}
    videos = result.get("videos") or []
    first_video = videos[0] if videos else {}
    output_video_url = (
        result.get("output_video_url")
        or first_video.get("output_video_url")
        or result.get("videoUrl")
        or ""
    )
    count_actual = (
        result.get("net_count")
        if result.get("net_count") is not None
        else result.get("total_net")
        if result.get("total_net") is not None
        else first_video.get("net_count")
        if first_video.get("net_count") is not None
        else 0
    )
    img_urls = result.get("imgUrls") or result.get("img_urls") or []
    return {
        "status": data.get("status"),
        "taskId": data.get("taskId") or data.get("task_id"),
        "countActual": int(count_actual or 0),
        "videoUrl": output_video_url or "",
        "imgUrls": img_urls,
        "error": data.get("error") or "",
    }


async def _send_finish_to_platform(callback_payload: dict, finish_target: str, env_name: str) -> None:
    logger.info("relay finish callback: env=%s target=%s payload=%s", env_name, finish_target, callback_payload)
    resp = await client.post(finish_target, json=callback_payload, headers={"Content-Type": "application/json"}, timeout=30.0)
    logger.info("platform finish response: status=%s body=%s", resp.status_code, resp.text[:500])


async def _send_view_to_platform(callback_payload: dict, view_target: str, env_name: str) -> None:
    logger.info("relay view callback: env=%s target=%s payload=%s", env_name, view_target, callback_payload)
    resp = await client.post(view_target, json=callback_payload, headers={"Content-Type": "application/json"}, timeout=30.0)
    logger.info("platform view response: status=%s body=%s", resp.status_code, resp.text[:500])


def _extract_view_url(payload: dict, response_payload: dict | None = None) -> str:
    for source in (response_payload or {}, payload or {}):
        for key in ("playUrl", "play_url", "viewUrl", "view_url", "flvUrl", "flv_url", "stream_play_url"):
            value = source.get(key)
            if value is not None and str(value).strip():
                return str(value).strip()
    return ""


def _is_allowed_video_url(video_url: str) -> bool:
    parsed = urlparse(str(video_url or ""))
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return False
    return any(parsed.hostname.startswith(prefix) for prefix in ALLOWED_VIDEO_HOST_PREFIXES)


def _video_suffix(video_url: str) -> str:
    suffix = Path(urlparse(str(video_url)).path).suffix.lower()
    return suffix if suffix in VIDEO_EXTS else ".mp4"


def _extract_history_mv_name(payload: dict, raw_video_url: str) -> str:
    for key in ("historyMvName", "history_mv_name", "historyMVName"):
        value = payload.get(key)
        if value is not None and str(value).strip():
            name = Path(str(value).strip()).name
            return name if name not in {".", ".."} else ""
    name = Path(urlparse(str(raw_video_url or "")).path).name
    return name if name not in {".", ".."} else ""


def _rewrite_history_video_url(video_url: str) -> str:
    parsed = urlparse(str(video_url or ""))
    replacement_host = HISTORY_VIDEO_HOST_REWRITE.get(parsed.hostname or "")
    if not replacement_host:
        return video_url
    netloc = replacement_host
    if parsed.port:
        netloc = f"{replacement_host}:{parsed.port}"
    rewritten = urlunparse((parsed.scheme, netloc, parsed.path, parsed.params, parsed.query, parsed.fragment))
    logger.info("history video url rewritten: from=%s to=%s", video_url, rewritten)
    return rewritten


def _safe_source_cache_path(video_url: str, task_id: str) -> Path:
    parsed = urlparse(str(video_url or ""))
    source_name = Path(parsed.path).name or f"{task_id}{_video_suffix(video_url)}"
    safe_name = "".join(ch if ch.isalnum() or ch in {"-", "_", "."} else "_" for ch in source_name)
    if Path(safe_name).suffix.lower() not in VIDEO_EXTS:
        safe_name = f"{safe_name}{_video_suffix(video_url)}"
    task_prefix = "".join(ch if ch.isalnum() or ch in {"-", "_"} else "_" for ch in str(task_id or "history"))
    return VIDEO_CACHE_DIR / f"{task_prefix}_{safe_name}"


async def _cache_and_upload_video(video_url: str, task_id: str) -> str:
    original_video_url = video_url
    video_url = _rewrite_history_video_url(video_url)
    if not _is_allowed_video_url(video_url):
        raise RuntimeError(f"videoUrl not allowed: {video_url}")

    VIDEO_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    final_cache_path = _safe_source_cache_path(video_url, task_id)
    temp_path = final_cache_path.with_suffix(final_cache_path.suffix + ".downloading")
    size = 0
    download_ok = False

    try:
        logger.info("history cache download start: task_id=%s original_url=%s url=%s temp=%s", task_id, original_video_url, video_url, temp_path)
        timeout = httpx.Timeout(connect=30.0, read=1800.0, write=1800.0, pool=30.0)
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as local_client:
            async with local_client.stream("GET", video_url) as response:
                response.raise_for_status()
                content_type = (response.headers.get("content-type") or "").lower()
                content_length = int(response.headers.get("content-length") or 0)
                if "text/html" in content_type:
                    raise RuntimeError(f"history video url returned html, not video: url={video_url} content_type={content_type} content_length={content_length}")
                with temp_path.open("wb") as output:
                    async for chunk in response.aiter_bytes(1024 * 1024):
                        if not chunk:
                            continue
                        size += len(chunk)
                        if size > MAX_UPLOAD_BYTES:
                            raise RuntimeError(f"video too large: {size} > {MAX_UPLOAD_BYTES}")
                        output.write(chunk)

            temp_path.replace(final_cache_path)
            download_ok = True
            logger.info("history cache download done: task_id=%s size=%.2fMB path=%s", task_id, size / 1024 / 1024, final_cache_path)
            with final_cache_path.open("rb") as source:
                upload_resp = await local_client.post(
                    f"{TARGET}/api/v1/history/upload",
                    files={"file": (final_cache_path.name, source, "application/octet-stream")},
                    headers=_autodl_headers(),
                )
            upload_resp.raise_for_status()
            payload = upload_resp.json()
            if payload.get("code") != 200:
                raise RuntimeError(f"AutoDL upload failed: {payload}")
            video_path = str((payload.get("data") or {}).get("videoPath") or "")
            if not video_path:
                raise RuntimeError(f"AutoDL upload missing videoPath: {payload}")
            logger.info("history upload done: task_id=%s videoPath=%s", task_id, video_path)
            return video_path
    finally:
        temp_path.unlink(missing_ok=True)
        if download_ok and not KEEP_SOURCE_VIDEOS:
            final_cache_path.unlink(missing_ok=True)


async def _watch_task(task_id: str) -> None:
    loop = asyncio.get_running_loop()
    started = loop.time()
    watch_id = uuid.uuid4().hex[:12]
    progress_url = f"{TARGET}/api/v1/progress/{task_id}"
    last_success = None
    last_success_at = "never"
    last_status = "unknown"
    last_frames = None
    last_progress = None
    last_heartbeat = started - 60
    outage_started = None
    stop_reason = "watch_exit_unconfirmed"
    stop_relay = False
    consecutive_poll_errors = 0
    watched_tasks.add(task_id)
    env_name, finish_target, _view_target = _callback_targets_for_task(task_id)
    logger.info("start watching task: task_id=%s watch_id=%s env=%s finish_target=%s url=%s total_timeout_s=%s relay=%s",
                task_id, watch_id, env_name, _mask_url(finish_target), _mask_url(progress_url), POLL_TIMEOUT_SECONDS, _relay_state(task_id))
    try:
        while True:
            if asyncio.get_running_loop().time() - started > POLL_TIMEOUT_SECONDS:
                stop_relay = True
                stop_reason = "poll_deadline_exceeded"
                logger.error("progress watch deadline exceeded: task_id=%s watch_id=%s elapsed_s=%.3f limit_s=%s failures=%s last_success_at=%s last_status=%s last_frames=%s relay=%s action=stop_relay",
                             task_id, watch_id, loop.time() - started, POLL_TIMEOUT_SECONDS, consecutive_poll_errors, last_success_at, last_status, last_frames, _relay_state(task_id))
                callback_payload = {"taskId": int(task_id) if task_id.isdigit() else task_id, "countActual": 0, "videoUrl": "", "imgUrls": [], "status": 0, "error": "poll timeout"}
                history_mv_name = task_history_mv_names.get(task_id)
                if history_mv_name:
                    callback_payload["historyMvName"] = history_mv_name
                await _send_finish_to_platform(callback_payload, finish_target, env_name)
                return

            poll_started = loop.time()
            resp = None
            application_code = None
            try:
                resp = await client.get(progress_url, timeout=30.0, headers=_autodl_headers())
                resp.raise_for_status()
                progress = resp.json()
                application_code = progress.get("code") if isinstance(progress, dict) else None
                if not isinstance(progress, dict) or progress.get("code") != 200:
                    raise ValueError("progress response has no successful application code")
                data = progress.get("data")
                if not isinstance(data, dict) or not data.get("status"):
                    raise ValueError("progress response is missing task status")
                status = str(data["status"])
            except (httpx.HTTPError, ValueError) as exc:
                consecutive_poll_errors += 1
                if outage_started is None:
                    outage_started = poll_started
                retry_delay = min(30.0, max(1.0, POLL_INTERVAL_SECONDS) * (2 ** min(consecutive_poll_errors - 1, 5)))
                remaining = POLL_TIMEOUT_SECONDS - (asyncio.get_running_loop().time() - started)
                logger.warning(
                    "progress poll failed; keeping relay alive: task_id=%s watch_id=%s attempt=%s error_type=%s cause_type=%s http_status=%s application_code=%s url=%s duration_ms=%.1f retry_in=%.1fs last_success_at=%s last_success_age_s=%s last_status=%s last_frames=%s last_progress=%s relay=%s action=preserve_relay",
                    task_id, watch_id, consecutive_poll_errors, type(exc).__name__, type(exc.__cause__).__name__ if exc.__cause__ else "none",
                    resp.status_code if resp is not None else "none", application_code, _mask_url(progress_url), (loop.time() - poll_started) * 1000,
                    max(0.0, min(retry_delay, remaining)), last_success_at,
                    round(loop.time() - last_success, 3) if last_success is not None else "never",
                    last_status, last_frames, last_progress, _relay_state(task_id),
                    exc_info=True,
                )
                await asyncio.sleep(max(0.0, min(retry_delay, remaining)))
                continue
            if consecutive_poll_errors:
                logger.info("progress poll recovered: task_id=%s watch_id=%s failures=%s outage_s=%.3f status=%s relay=%s",
                            task_id, watch_id, consecutive_poll_errors, loop.time() - outage_started, status, _relay_state(task_id))
                consecutive_poll_errors = 0
                outage_started = None
            last_success = loop.time()
            last_success_at = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
            last_frames = data.get("processed_frames", data.get("processedFrames"))
            last_progress = data.get("overall_progress", data.get("stage_progress"))
            if status != last_status or last_success - last_heartbeat >= 60:
                logger.info("progress poll success: task_id=%s watch_id=%s status=%s processed_frames=%s total_frames=%s progress=%s duration_ms=%.1f relay=%s",
                            task_id, watch_id, status, last_frames, data.get("total_frames", data.get("totalFrames")), last_progress,
                            (loop.time() - poll_started) * 1000, _relay_state(task_id))
                last_heartbeat = last_success
            last_status = status
            if status in {"completed", "failed"}:
                stop_relay = True
                stop_reason = f"task_{status}"
                logger.info("task terminal confirmed: task_id=%s watch_id=%s status=%s processed_frames=%s progress=%s action=callback_then_stop_relay",
                            task_id, watch_id, status, last_frames, last_progress)
                result = _extract_result(progress)
                callback_payload = {
                    "taskId": int(task_id) if task_id.isdigit() else task_id,
                    "countActual": result["countActual"],
                    "videoUrl": _register_result_video(
                        result["videoUrl"],
                        env_name,
                        task_id=task_id,
                        task_type=task_types.get(task_id, ""),
                    ) if result["videoUrl"] else "",
                    "imgUrls": result["imgUrls"],
                }
                history_mv_name = task_history_mv_names.get(task_id)
                if history_mv_name:
                    callback_payload["historyMvName"] = history_mv_name
                if status == "failed":
                    callback_payload["status"] = 0
                    callback_payload["error"] = result["error"] or "task failed"
                await _send_finish_to_platform(callback_payload, finish_target, env_name)
                return
            await asyncio.sleep(POLL_INTERVAL_SECONDS)
    except asyncio.CancelledError:
        logger.warning("watch task cancelled: task_id=%s watch_id=%s stop_reason=%s", task_id, watch_id, stop_reason)
        raise
    except Exception as exc:
        logger.exception("watch task failed: task_id=%s watch_id=%s error_type=%s stop_reason=%s", task_id, watch_id, type(exc).__name__, stop_reason)
    finally:
        watched_tasks.discard(task_id)
        # A polling failure/cancellation does not mean the inference task ended.
        if stop_relay:
            task_callback_targets.pop(task_id, None)
            task_types.pop(task_id, None)
            task_history_mv_names.pop(task_id, None)
            _stop_realtime_relay(task_id, reason=stop_reason)
        else:
            logger.warning("task watch exited without confirmed completion; relay preserved: task_id=%s watch_id=%s last_success_at=%s last_status=%s relay=%s action=preserve_relay_manual_check_required",
                           task_id, watch_id, last_success_at, last_status, _relay_state(task_id))


@app.post("/callback/finish")
async def callback_finish(request: Request):
    payload = await request.json()
    env_name, finish_target, _view_target = _callback_targets_for_request(request)
    resp = await client.post(finish_target, json=payload)
    logger.info("manual finish callback relay: env=%s target=%s payload=%s", env_name, finish_target, payload)
    return Response(content=resp.content, status_code=resp.status_code, headers=dict(resp.headers))


@app.post("/callback/view-url")
async def callback_view_url(request: Request):
    payload = await request.json()
    env_name, _finish_target, view_target = _callback_targets_for_request(request)
    resp = await client.post(view_target, json=payload)
    logger.info("manual view callback relay: env=%s target=%s payload=%s", env_name, view_target, payload)
    return Response(content=resp.content, status_code=resp.status_code, headers=dict(resp.headers))


@app.get("/videos/{filename:path}")
async def get_result_video(filename: str):
    safe_filename = _safe_result_filename(filename)
    if not safe_filename or safe_filename != filename:
        return Response(status_code=404, content=b"Not Found")
    local_path = RESULT_VIDEO_DIR / safe_filename
    if local_path.exists():
        return FileResponse(local_path, media_type="video/mp4", filename=safe_filename)
    source_url = video_url_map.get(safe_filename)
    if source_url:
        return RedirectResponse(source_url, status_code=302)
    return Response(status_code=404, content=b"Not Found")


@app.api_route("/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS"])
async def proxy(path: str, request: Request):
    if path.startswith("callback/"):
        return Response(status_code=404, content=b"Not Found")
    url = f"{TARGET}/{path}"
    body = await request.body()
    headers = dict(request.headers)
    headers.pop("host", None)
    headers.pop("content-length", None)
    env_name, finish_target, view_target = _callback_targets_for_request(request)

    if request.method == "POST" and path == "api/v1/history/process":
        try:
            request_payload = json.loads(body.decode("utf-8")) if body else {}
            task_id = _extract_task_id(request_payload)
            raw_video_url = str(request_payload.get("videoUrl") or request_payload.get("video_url") or "").strip()
            history_mv_name = _extract_history_mv_name(request_payload, raw_video_url)
            if task_id and history_mv_name:
                task_history_mv_names[task_id] = history_mv_name
            logger.info("history submit received: task_id=%s videoUrl=%s historyMvName=%s", task_id, raw_video_url, history_mv_name)
            uploaded_video_path = await _cache_and_upload_video(raw_video_url, task_id or "history")
            if "videoUrl" in request_payload:
                request_payload["videoUrl"] = uploaded_video_path
            else:
                request_payload["video_url"] = uploaded_video_path
            body = json.dumps(request_payload, ensure_ascii=False).encode("utf-8")
            headers["content-type"] = "application/json"
        except Exception as exc:
            logger.exception("history cache/upload failed: error=%s", exc)
            return Response(
                content=json.dumps({"success": False, "message": f"历史视频缓存/上传失败: {exc}"}, ensure_ascii=False).encode("utf-8"),
                status_code=502,
                media_type="application/json",
            )

    if request.method == "POST" and path == "api/v1/video/realtime/process":
        try:
            request_payload = json.loads(body.decode("utf-8")) if body else {}
            task_id = _extract_task_id(request_payload)
            logger.info("realtime submit received: task_id=%s payload_keys=%s", task_id, sorted(request_payload.keys()))
            relay_stream_url = await _start_realtime_relay(task_id, request_payload)
            if relay_stream_url:
                request_payload["streamUrl"] = relay_stream_url
                body = json.dumps(request_payload, ensure_ascii=False).encode("utf-8")
                headers["content-type"] = "application/json"
                logger.info("realtime submit relay injected: task_id=%s streamUrl=%s", task_id, _mask_url(relay_stream_url))
        except Exception as exc:
            logger.exception("realtime relay failed: error=%s", exc)
            task_id = ""
            try:
                request_payload = json.loads(body.decode("utf-8")) if body else {}
                task_id = _extract_task_id(request_payload)
            except Exception:
                pass
            if task_id:
                _stop_realtime_relay(task_id, reason="relay_start_failed")
            return Response(
                content=json.dumps({"success": False, "message": f"实时视频转流失败: {exc}"}, ensure_ascii=False).encode("utf-8"),
                status_code=502,
                media_type="application/json",
            )

    is_submit = request.method == "POST" and path in {"api/v1/history/process", "api/v1/video/realtime/process"}
    submit_task_id = _extract_task_id(request_payload) if is_submit else ""
    forward_started = asyncio.get_running_loop().time()
    try:
        resp = await client.request(
            request.method, url, params=request.query_params, content=body,
            headers=_autodl_headers(headers),
        )
    except httpx.HTTPError as exc:
        logger.exception("upstream request failed: task_id=%s method=%s url=%s duration_ms=%.1f error_type=%s relay=%s action=no_cleanup submission_state=unknown",
                         submit_task_id, request.method, _mask_url(url),
                         (asyncio.get_running_loop().time() - forward_started) * 1000,
                         type(exc).__name__, _relay_state(submit_task_id))
        raise
    if is_submit:
        logger.info("task submit response: task_id=%s method=%s url=%s http_status=%s duration_ms=%.1f relay=%s",
                    submit_task_id, request.method, _mask_url(url), resp.status_code,
                    (asyncio.get_running_loop().time() - forward_started) * 1000, _relay_state(submit_task_id))
    if request.method == "POST" and path in {"api/v1/history/process", "api/v1/video/realtime/process"} and resp.status_code == 200:
        try:
            request_payload = json.loads(body.decode("utf-8")) if body else {}
            response_payload = resp.json()
            task_id = _extract_task_id(request_payload, response_payload)
            if task_id:
                task_callback_targets[task_id] = (env_name, finish_target, view_target)
                task_types[task_id] = "history" if path == "api/v1/history/process" else "realtime"
                logger.info("registered callback target: task_id=%s env=%s client=%s finish=%s view=%s", task_id, env_name, request.client.host if request.client else "", finish_target, view_target)
            if path == "api/v1/history/process":
                logger.info("history submit forwarded: task_id=%s videoUrl=%s", task_id, request_payload.get("videoUrl") or request_payload.get("video_url") or "")
            if task_id and task_id not in watched_tasks:
                asyncio.create_task(_watch_task(task_id))
            if path == "api/v1/video/realtime/process":
                view_url = _extract_view_url(request_payload, response_payload)
                if view_url:
                    callback_payload = {"taskId": int(task_id) if task_id.isdigit() else task_id, "viewUrl": view_url}
                    asyncio.create_task(_send_view_to_platform(callback_payload, view_target, env_name))
        except Exception as exc:
            logger.exception("failed to register watch task: path=%s error=%s", path, exc)
    return Response(content=resp.content, status_code=resp.status_code, headers=dict(resp.headers))
