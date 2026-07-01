from __future__ import annotations

import contextlib
import os
import select
import subprocess
import time
from dataclasses import dataclass

import cv2
import numpy as np

from aisle_count.core.logger import get_logger

logger = get_logger("ws_binary_decoder")


@dataclass
class DecodedFrame:
    frame: np.ndarray
    codec: str


class PersistentFfmpegAnnexBDecoder:
    """长驻 ffmpeg Annex-B 解码器。

    WebSocket 旧客户端可能推送 H264/H265 裸码流。
    为避免每帧创建临时文件，这里维护一个长驻 ffmpeg 进程，
    将二进制 payload 写入 stdin，并从 stdout 读取 BGR 原始帧。
    """

    def __init__(self, width: int, height: int, *, codec: str = "h264", timeout_s: float = 0.05, vf: str = "") -> None:
        self.width = int(width)
        self.height = int(height)
        self.codec = codec or "h264"
        self.timeout_s = float(timeout_s)
        self.vf = vf or ""
        self.frame_size = self.width * self.height * 3
        self.proc: subprocess.Popen | None = None
        self.stdout_fd: int | None = None
        self.output_buffer = bytearray()

    def start(self) -> None:
        cmd = [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-probesize",
            "32",
            "-analyzeduration",
            "0",
            "-fflags",
            "nobuffer",
            "-flags",
            "low_delay",
            "-f",
            self.codec,
            "-i",
            "pipe:0",
            "-an",
        ]
        if self.vf:
            cmd.extend(["-vf", self.vf])
        cmd.extend(["-f", "rawvideo", "-pix_fmt", "bgr24", "pipe:1"])
        self.proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            bufsize=0,
        )
        if self.proc.stdin is None or self.proc.stdout is None:
            raise RuntimeError("failed to open ffmpeg decoder pipes")
        self.stdout_fd = self.proc.stdout.fileno()
        os.set_blocking(self.stdout_fd, False)

    def decode(self, payload: bytes) -> np.ndarray | None:
        if self.proc is None:
            self.start()
        assert self.proc is not None
        assert self.proc.stdin is not None
        if self.proc.poll() is not None:
            raise RuntimeError(f"ffmpeg decoder exited with code {self.proc.returncode}")
        try:
            self.proc.stdin.write(payload)
            self.proc.stdin.flush()
        except BrokenPipeError as exc:
            self.close()
            raise RuntimeError("ffmpeg decoder pipe closed") from exc
        data = self._read_next_frame()
        if data is None:
            return None
        return np.frombuffer(data, np.uint8).reshape((self.height, self.width, 3))

    def _read_next_frame(self) -> bytes | None:
        assert self.stdout_fd is not None
        deadline = time.perf_counter() + max(0.001, self.timeout_s)
        while len(self.output_buffer) < self.frame_size:
            remaining = deadline - time.perf_counter()
            if remaining <= 0:
                return None
            readable, _, _ = select.select([self.stdout_fd], [], [], min(remaining, 0.01))
            if not readable:
                continue
            try:
                chunk = os.read(self.stdout_fd, max(self.frame_size - len(self.output_buffer), 65536))
            except BlockingIOError:
                continue
            if not chunk:
                return None
            self.output_buffer.extend(chunk)
        frame = bytes(self.output_buffer[: self.frame_size])
        del self.output_buffer[: self.frame_size]
        return frame

    def close(self) -> None:
        if self.proc is None:
            return
        if self.proc.stdin is not None:
            with contextlib.suppress(Exception):
                self.proc.stdin.close()
        try:
            self.proc.terminate()
            self.proc.wait(timeout=2.0)
        except (subprocess.SubprocessError, OSError) as exc:
            logger.debug("ffmpeg decoder graceful close failed, killing process: %s", exc)
            with contextlib.suppress(Exception):
                self.proc.kill()
                self.proc.wait()
        self.proc = None
        self.stdout_fd = None
        self.output_buffer.clear()


class WebSocketBinaryFrameDecoder:
    """WebSocket 二进制帧解码器。

    支持两类旧客户端 payload：
    - OpenCV 可直接解码的 JPEG/PNG/BMP/WebP 图片帧。
    - 带 00 00 01 或 00 00 00 01 起始码的 H264/H265 Annex-B 码流。

    该解码器只负责把 payload 转为 BGR 帧，不承担检测、计数或任务状态管理。
    """

    def __init__(self, width: int, height: int, *, timeout_s: float = 0.05, vf: str = "") -> None:
        self.width = int(width)
        self.height = int(height)
        self.timeout_s = float(timeout_s)
        self.vf = vf or ""
        self._ffmpeg_decoders: dict[str, PersistentFfmpegAnnexBDecoder] = {}
        self.decode_failed = 0
        self.last_codec = ""

    def decode(self, payload: bytes) -> DecodedFrame | None:
        if not payload:
            return None
        image = self._decode_image(payload)
        if image is not None:
            self.last_codec = "image"
            return DecodedFrame(image, "image")

        codec = self._detect_annexb_codec(payload)
        if codec:
            decoder = self._ffmpeg_decoders.get(codec)
            if decoder is None:
                decoder = PersistentFfmpegAnnexBDecoder(
                    self.width,
                    self.height,
                    codec=codec,
                    timeout_s=self.timeout_s,
                    vf=self.vf,
                )
                self._ffmpeg_decoders[codec] = decoder
            frame = decoder.decode(payload)
            if frame is not None:
                self.last_codec = codec
                return DecodedFrame(frame, codec)
            return None

        self.decode_failed += 1
        return None

    @staticmethod
    def _decode_image(payload: bytes) -> np.ndarray | None:
        try:
            data = np.frombuffer(payload, dtype=np.uint8)
            return cv2.imdecode(data, cv2.IMREAD_COLOR)
        except Exception:
            return None

    @staticmethod
    def _detect_annexb_codec(payload: bytes) -> str:
        start = WebSocketBinaryFrameDecoder._find_start_code(payload)
        if start < 0:
            return ""
        nal_index = start
        if payload[start : start + 4] == b"\x00\x00\x00\x01":
            nal_index += 4
        else:
            nal_index += 3
        if nal_index >= len(payload):
            return "h264"

        first = payload[nal_index]
        # H.265 的 VPS/SPS/PPS 类型为 32/33/34；H.264 常见 SPS/PPS/IDR 类型为 7/8/5。
        h265_type = (first >> 1) & 0x3F
        h264_type = first & 0x1F
        if h265_type in {32, 33, 34, 19, 20, 21}:
            return "hevc"
        if h264_type in {1, 5, 6, 7, 8, 9}:
            return "h264"
        # 无法明确区分时按 H.264 处理，兼容旧客户端的常见发送格式。
        return "h264"

    @staticmethod
    def _find_start_code(payload: bytes) -> int:
        idx4 = payload.find(b"\x00\x00\x00\x01")
        idx3 = payload.find(b"\x00\x00\x01")
        if idx4 < 0:
            return idx3
        if idx3 < 0:
            return idx4
        return min(idx3, idx4)

    def close(self) -> None:
        for decoder in list(self._ffmpeg_decoders.values()):
            decoder.close()
        self._ffmpeg_decoders.clear()
