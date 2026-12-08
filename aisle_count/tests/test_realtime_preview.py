"""Exercise real FFmpeg reconnection without cameras, models or platform callbacks."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

from aisle_count.pipeline.realtime_stream_pipeline import (
    RealtimeStreamConfig,
    realtime_writer_outputs,
    run_realtime_stream,
)


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "requires FFmpeg")
class RealtimePreviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="realtime-preview-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.url = f"rtmp://127.0.0.1:{sock.getsockname()[1]}/live/test"

    def stop(self, proc):
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=5)

    def receiver(self, name):
        target = self.root / name
        proc = subprocess.Popen([
            "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error",
            "-listen", "1", "-analyzeduration", "0", "-probesize", "32",
            "-i", self.url, "-c", "copy", "-f", "flv", "-flush_packets", "1",
            "-y", str(target),
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(self.stop, proc)
        return proc, target

    def publisher(self, duration, record=True):
        output = self.root / "result.mp4" if record else None
        log = open(self.root / "publisher.log", "w+")
        self.addCleanup(log.close)
        proc = subprocess.Popen([
            "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-re",
            "-f", "lavfi", "-i", f"testsrc2=size=160x90:rate=10:duration={duration}",
            "-an", "-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency",
            "-g", "10", "-bf", "0", "-pix_fmt", "yuv420p",
            *realtime_writer_outputs(output, self.url),
        ], stdout=subprocess.DEVNULL, stderr=log)
        self.addCleanup(self.stop, proc)
        return proc

    def wait_for_video(self, path, timeout=8):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if path.exists() and path.stat().st_size > 2000:
                return
            time.sleep(0.1)
        self.fail(f"No preview received at {path}")

    def assert_complete_recording(self, frames):
        result = subprocess.run([
            "ffprobe", "-v", "error", "-show_entries", "stream=nb_frames",
            "-of", "json", str(self.root / "result.mp4"),
        ], capture_output=True, text=True, timeout=5, check=True)
        self.assertEqual(int(json.loads(result.stdout)["streams"][0]["nb_frames"]), frames)

    def test_unavailable_preview_does_not_lose_recorded_frames(self):
        proc = self.publisher(3)
        self.assertEqual(proc.wait(timeout=10), 0)
        self.assert_complete_recording(30)

    def test_initial_connection_failure_recovers(self):
        proc = self.publisher(8)
        time.sleep(1.5)
        _, preview = self.receiver("recovered.flv")
        self.wait_for_video(preview)
        self.assertEqual(proc.wait(timeout=12), 0)
        self.assert_complete_recording(80)

    def test_established_connection_recovers_after_receiver_restart(self):
        receiver, first = self.receiver("first.flv")
        time.sleep(0.3)
        proc = self.publisher(12)
        self.wait_for_video(first)
        self.stop(receiver)
        time.sleep(1.5)
        _, second = self.receiver("second.flv")
        self.wait_for_video(second)
        self.assertEqual(proc.wait(timeout=16), 0)
        self.assert_complete_recording(120)

    def test_pipeline_can_preview_without_saving_video(self):
        # Replace only the counting engine/input: the pipeline and encoder run normally.
        import aisle_count.engine

        class Engine:
            def __init__(self, **kwargs):
                self.stats = SimpleNamespace(total_tracked=1)

            def initialize(self):
                pass

            def process_frame(self, frame, skip_draw):
                self.skip_draw = skip_draw
                return frame, self.stats, None

            def get_last_profile(self):
                return {}

            def get_stats(self):
                return self.stats

            def close(self):
                pass

        _, preview = self.receiver("preview-only.flv")
        time.sleep(0.3)

        def frames(_):
            for _ in range(30):
                time.sleep(0.05)
                yield np.random.default_rng(42).integers(0, 256, (90, 160, 3), dtype=np.uint8)

        cfg = RealtimeStreamConfig(
            decode_width=160, decode_height=90, fps=10, save_video=False,
            record_stream_output=self.url, record_codec="libx264", record_preset="ultrafast",
            record_only_on_detection=False, log_every=0,
        )
        with patch.object(aisle_count.engine, "CountingEngine", Engine), patch(
            "aisle_count.pipeline.realtime_stream_pipeline.iter_video_frames", frames
        ):
            result = run_realtime_stream("unused.mp4", cfg=cfg)
        self.assertEqual(result.frames, 30)
        self.assertEqual(result.output_video, "")
        self.assertEqual(result.pipeline_profile["writer_frames"], 30)
        self.wait_for_video(preview)
        self.assertEqual(list(self.root.glob("*.mp4")), [])


if __name__ == "__main__":
    unittest.main()
