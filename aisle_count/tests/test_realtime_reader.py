"""Reader diagnostics must never block video consumption."""
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

from aisle_count.core.exceptions import PipelineError
from aisle_count.pipeline.realtime_stream_pipeline import RtspFfmpegFrameReader


class RealtimeReaderTests(unittest.TestCase):
    def reader_with_producer(self, script):
        popen = subprocess.Popen
        reader = RtspFfmpegFrameReader("http://local-test", 2, 2)
        self.addCleanup(reader.close)
        with patch(
            "aisle_count.pipeline.realtime_stream_pipeline.subprocess.Popen",
            side_effect=lambda *a, **kw: popen([sys.executable, "-c", script], **kw),
        ):
            reader.start()
        return reader

    def test_large_decoder_diagnostics_do_not_stall_frames(self):
        reader = self.reader_with_producer(
            "import os,time; os.write(1,b'\\0'*12); "
            "os.write(2,b'DECODE ERROR\\n'*20000); "
            "os.write(1,b'\\1'*12); time.sleep(10)"
        )
        self.assertIsNotNone(reader.read(timeout_s=2))
        frame = reader.read(timeout_s=2)
        self.assertIsNotNone(frame)
        self.assertEqual(int(frame[0, 0, 0]), 1)
        log = reader.stderr_log
        reader.close()
        self.assertTrue(log.closed)
        self.assertIsNone(reader.proc)

    def test_exit_reports_bounded_diagnostic_tail(self):
        reader = self.reader_with_producer(
            "import os; os.write(2,b'x'*100000+b'decoder failed'); raise SystemExit(3)"
        )
        reader.proc.wait(timeout=3)
        with self.assertRaises(PipelineError) as caught:
            reader.read()
        self.assertIn("decoder failed", str(caught.exception))
        self.assertIn("code 3", str(caught.exception))
        self.assertLess(len(str(caught.exception)), 8500)


if __name__ == "__main__":
    unittest.main()
