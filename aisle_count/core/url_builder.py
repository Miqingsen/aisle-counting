from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from aisle_count.core.config import settings


def _trim_url(value: str) -> str:
    return str(value or "").strip().rstrip("/")


def get_public_base_url(config: Any | None = None) -> str:
    cfg = config or settings
    explicit = _trim_url(getattr(cfg, "public_base_url", ""))
    if explicit:
        return explicit
    host = str(getattr(cfg, "public_host", "") or getattr(cfg, "host", "") or "127.0.0.1").strip()
    if host in {"0.0.0.0", "::", "[::]"}:
        host = "127.0.0.1"
    port = int(getattr(cfg, "port", 8000) or 8000)
    return f"http://{host}:{port}"


def get_video_base_url(config: Any | None = None) -> str:
    cfg = config or settings
    explicit = _trim_url(getattr(cfg, "video_base_url", ""))
    if explicit:
        return explicit
    return f"{get_public_base_url(cfg)}/videos"


def build_video_url(filename: str, config: Any | None = None) -> str:
    return f"{get_video_base_url(config)}/{Path(str(filename)).name}"


def publish_video_file(path: str | Path, prefix: str = "", config: Any | None = None) -> str:
    source = Path(path)
    if not str(path or "") or not source.exists() or not source.is_file():
        return ""
    cfg = config or settings
    target_dir = Path(getattr(cfg, "video_output_dir", "outputs/videos"))
    if not target_dir.is_absolute():
        target_dir = settings.path(target_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    safe_prefix = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in str(prefix or "")).strip("._-")
    target_name = f"{safe_prefix}_{source.name}" if safe_prefix else source.name
    target = target_dir / target_name
    if source.resolve() != target.resolve():
        shutil.copy2(source, target)
    return str(target)


def publish_video_url(path: str | Path, prefix: str = "", config: Any | None = None) -> str:
    published = publish_video_file(path, prefix=prefix, config=config)
    return build_video_url(published, config=config) if published else ""


def build_abnormal_frame_url(filename: str, config: Any | None = None) -> str:
    return f"{get_video_base_url(config)}/abnormal_frames/{Path(str(filename)).name}"


def build_rtsp_stream_url(
    stream_ip: str,
    stream_port: str | int,
    username: str,
    password: str,
    stream_path: str = "/Streaming/Channels/101",
) -> str:
    stream_ip = str(stream_ip or "").strip()
    stream_port = str(stream_port or "").strip()
    username = str(username or "").strip()
    password = str(password or "").strip()
    stream_path = str(stream_path or "").strip() or "/Streaming/Channels/101"
    if not stream_path.startswith("/"):
        stream_path = f"/{stream_path}"
    return f"rtsp://{username}:{password}@{stream_ip}:{stream_port}{stream_path}"


def infer_stream_play_url(stream_output: str, explicit_play_url: str = "", config: Any | None = None) -> str:
    if explicit_play_url:
        return explicit_play_url
    parsed = urlparse(stream_output)
    if parsed.scheme != "rtmp" or not parsed.hostname:
        return ""
    path = parsed.path.strip("/")
    if not path:
        return ""
    if not path.endswith(".flv"):
        path = f"{path}.flv"
    cfg = config or settings
    play_base_url = _trim_url(getattr(cfg, "realtime_record_stream_play_base_url", ""))
    if play_base_url:
        return f"{play_base_url}/{path}"
    port = int(getattr(cfg, "realtime_record_stream_http_port", 8080) or 8080)
    return f"http://{parsed.hostname}:{port}/{path}"
