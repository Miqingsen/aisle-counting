# -*- coding: utf-8 -*-
"""Helpers for externally visible service URLs."""

from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

from service.core.config import settings as default_settings


def _cfg(config: Any | None) -> Any:
    return config if config is not None else default_settings


def _trim_url(value: str) -> str:
    return str(value or "").strip().rstrip("/")


def get_public_base_url(config: Any | None = None) -> str:
    """Return the base URL clients should use, not the bind address."""
    cfg = _cfg(config)
    explicit = _trim_url(getattr(cfg, "PUBLIC_BASE_URL", ""))
    if explicit:
        return explicit

    host = str(getattr(cfg, "PUBLIC_HOST", "") or getattr(cfg, "HOST", "") or "127.0.0.1").strip()
    if host in {"0.0.0.0", "::", "[::]"}:
        host = "127.0.0.1"
    port = int(getattr(cfg, "PORT", 8000) or 8000)
    return f"http://{host}:{port}"


def get_video_base_url(config: Any | None = None) -> str:
    cfg = _cfg(config)
    explicit = _trim_url(getattr(cfg, "VIDEO_BASE_URL", ""))
    if explicit:
        return explicit
    return f"{get_public_base_url(cfg)}/videos"


def build_video_url(filename: str, config: Any | None = None) -> str:
    return f"{get_video_base_url(config)}/{filename}"


def build_abnormal_frame_url(filename: str, config: Any | None = None) -> str:
    return f"{get_video_base_url(config)}/abnormal_frames/{filename}"


def infer_stream_play_url(
    stream_output: str,
    explicit_play_url: str = "",
    config: Any | None = None,
) -> str:
    """Infer an HTTP-FLV play URL for common RTMP servers."""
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

    cfg = _cfg(config)
    play_base_url = _trim_url(getattr(cfg, "REALTIME_RECORD_STREAM_PLAY_BASE_URL", ""))
    if play_base_url:
        return f"{play_base_url}/{path}"

    port = int(getattr(cfg, "REALTIME_RECORD_STREAM_HTTP_PORT", 8080) or 8080)
    return f"http://{parsed.hostname}:{port}/{path}"


def build_rtsp_stream_url(
    stream_ip: str,
    stream_port: str | int,
    username: str,
    password: str,
    stream_path: str = "/Streaming/Channels/101",
) -> str:
    """Build a camera RTSP URL from split fields."""
    stream_ip = str(stream_ip or "").strip()
    stream_port = str(stream_port or "").strip()
    username = str(username or "").strip()
    password = str(password or "").strip()
    stream_path = str(stream_path or "").strip() or "/Streaming/Channels/101"
    if not stream_path.startswith("/"):
        stream_path = f"/{stream_path}"
    return f"rtsp://{username}:{password}@{stream_ip}:{stream_port}{stream_path}"
