import asyncio
import importlib.util
import os
from pathlib import Path
import unittest
from unittest.mock import AsyncMock, Mock, patch

import httpx

PROXY_PATH = Path(__file__).resolve().parents[1] / 'proxy.py'


class WatchTaskTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        spec = importlib.util.spec_from_file_location('proxy_under_test', PROXY_PATH)
        self.m = importlib.util.module_from_spec(spec)
        with patch.dict(os.environ, {'VIDEO_MAP_PATH': '/tmp/aisle-proxy-test-no-video-map.json'}):
            spec.loader.exec_module(self.m)
        await self.m.client.aclose()
        self.m.client = Mock(get=AsyncMock())
        self.m._stop_realtime_relay = Mock()
        self.m._send_finish_to_platform = AsyncMock()
        self.m._callback_targets_for_task = Mock(return_value=('test', 'http://callback.invalid', ''))
        self.m._extract_result = Mock(return_value={'countActual': 0, 'videoUrl': '', 'imgUrls': [], 'error': 'stream ended'})
        self.m.POLL_INTERVAL_SECONDS = 5
        self.m.POLL_TIMEOUT_SECONDS = 60
        self.m.task_types['71'] = 'realtime'
        self.m.task_callback_targets['71'] = ('test', 'http://callback.invalid', '')
        self.m.task_history_mv_names['71'] = 'original.ps'
        self.sleep = AsyncMock()
        self.patch_sleep = patch.object(self.m.asyncio, 'sleep', self.sleep)
        self.patch_sleep.start()
        self.addCleanup(self.patch_sleep.stop)

    def response(self, payload, code=200):
        return httpx.Response(code, json=payload, request=httpx.Request('GET', 'https://example.invalid/progress/71'))

    def terminal(self, status='completed'):
        return self.response({'code': 200, 'data': {'status': status}})

    async def test_transient_errors_retry_then_complete(self):
        self.m.client.get.side_effect = [
            httpx.ConnectError('connection failed'),
            httpx.ReadTimeout('read timeout'),
            self.response({}, 503),
            httpx.Response(200, text='not json', request=httpx.Request('GET', 'https://example.invalid')),
            self.response({'code': 404, 'data': None}),
            self.response({'code': 200, 'data': []}),
            self.terminal(),
        ]
        def check_not_stopped(*args):
            self.m._stop_realtime_relay.assert_not_called()
            self.assertIn('71', self.m.task_callback_targets)
        self.sleep.side_effect = check_not_stopped
        await self.m._watch_task('71')
        self.assertEqual(self.m.client.get.await_count, 7)
        self.assertEqual([c.args[0] for c in self.sleep.await_args_list], [5, 10, 20, 30, 30, 30])
        self.m._stop_realtime_relay.assert_called_once_with('71', reason='task_completed')
        self.m._send_finish_to_platform.assert_awaited_once()
        self.assertNotIn('71', self.m.watched_tasks)
        self.assertNotIn('71', self.m.task_callback_targets)

    async def test_recovery_resets_retry_delay(self):
        self.m.client.get.side_effect = [httpx.ConnectError('first'), self.terminal('processing'), httpx.ConnectError('second'), self.terminal()]
        await self.m._watch_task('71')
        self.assertEqual([c.args[0] for c in self.sleep.await_args_list], [5, 5, 5])

    async def test_confirmed_failure_stops_relay(self):
        self.m.client.get.return_value = self.terminal('failed')
        await self.m._watch_task('71')
        self.m._stop_realtime_relay.assert_called_once_with('71', reason='task_failed')
        payload = self.m._send_finish_to_platform.await_args.args[0]
        self.assertEqual(payload['status'], 0)
        self.assertEqual(payload['error'], 'stream ended')

    async def test_timeout_keeps_existing_cleanup_policy(self):
        self.m.POLL_TIMEOUT_SECONDS = -1
        await self.m._watch_task('71')
        self.m.client.get.assert_not_called()
        self.m._stop_realtime_relay.assert_called_once_with('71', reason='poll_deadline_exceeded')
        self.assertEqual(self.m._send_finish_to_platform.await_args.args[0]['error'], 'poll timeout')

    async def test_unexpected_exception_preserves_relay_and_metadata(self):
        self.m.client.get.side_effect = RuntimeError('unexpected failure')
        await self.m._watch_task('71')
        self.m._stop_realtime_relay.assert_not_called()
        self.m._send_finish_to_platform.assert_not_called()
        self.assertIn('71', self.m.task_callback_targets)
        self.assertIn('71', self.m.task_types)
        self.assertNotIn('71', self.m.watched_tasks)

    async def test_cancellation_preserves_relay(self):
        self.m.client.get.side_effect = asyncio.CancelledError()
        with self.assertRaises(asyncio.CancelledError):
            await self.m._watch_task('71')
        self.m._stop_realtime_relay.assert_not_called()
        self.assertIn('71', self.m.task_callback_targets)

    async def test_callback_failure_after_completion_still_stops_relay(self):
        self.m.client.get.return_value = self.terminal()
        self.m._send_finish_to_platform.side_effect = httpx.ConnectError('callback failed')
        await self.m._watch_task('71')
        self.m._stop_realtime_relay.assert_called_once_with('71', reason='task_completed')

    async def test_poll_failure_log_has_last_success_and_relay_action(self):
        process = Mock(pid=1234)
        process.poll.return_value = None
        self.m.realtime_relay_processes['71'] = process
        self.m.client.get.side_effect = [
            self.response({'code': 200, 'data': {'status': 'processing', 'processed_frames': 250, 'overall_progress': 3.2}}),
            httpx.ConnectTimeout('connect timed out'),
            self.terminal(),
        ]
        with self.assertLogs('aisle-proxy', level='INFO') as logs:
            await self.m._watch_task('71')
        failure = next(line for line in logs.output if 'progress poll failed;' in line)
        for field in ('watch_id=', 'error_type=ConnectTimeout', 'http_status=none', 'last_success_at=',
                      'last_frames=250', 'last_progress=3.2', 'pid:1234,state:running', 'action=preserve_relay'):
            self.assertIn(field, failure)
        self.assertNotIn('last_success_at=never', failure)
        self.assertTrue(any('progress poll recovered:' in line for line in logs.output))

    async def test_url_log_redaction(self):
        masked = self.m._mask_url('rtsp://camera:secret@[::1]:554/live?token=private#key')
        self.assertEqual(masked, 'rtsp://***:***@[::1]:554/live?REDACTED')
        self.assertEqual(self.m._mask_url('http://host/live?token=private'), 'http://host/live?REDACTED')
        self.assertEqual(self.m._mask_url('http://host:bad/live'), '<invalid-url>')

    async def test_relay_exit_distinguishes_requested_stop_from_external_exit(self):
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'relay.log'
            for code, reason in ((0, None), (-15, 'task_failed')):
                process = Mock(pid=1234, returncode=code)
                process.poll.return_value = code
                if reason:
                    self.m.relay_stop_reasons[process.pid] = reason
                with self.assertLogs('aisle-proxy', level='INFO') as logs:
                    await self.m._observe_relay_exit('71', process, path)
                line = '\n'.join(logs.output)
                self.assertIn(f'returncode={code}', line)
                self.assertIn(f'reason={reason or "process_exit_without_proxy_stop"}', line)
                self.assertIn('task_id=71', path.read_text())

    async def test_stop_logs_reason_and_signal_without_changing_signal_policy(self):
        # Other watcher tests mock this function; exercise its real implementation here.
        spec = importlib.util.spec_from_file_location('proxy_stop_under_test', PROXY_PATH)
        module = importlib.util.module_from_spec(spec)
        with patch.dict(os.environ, {'VIDEO_MAP_PATH': '/tmp/aisle-proxy-test-no-video-map.json'}):
            spec.loader.exec_module(module)
        await module.client.aclose()
        process = Mock(pid=4321)
        process.poll.return_value = None
        module.realtime_relay_processes['71'] = process
        with patch.object(module.os, 'killpg') as kill, self.assertLogs('aisle-proxy', level='INFO') as logs:
            module._stop_realtime_relay('71', reason='poll_deadline_exceeded')
        kill.assert_called_once_with(4321, module.signal.SIGTERM)
        self.assertIn('reason=poll_deadline_exceeded signal=SIGTERM', '\n'.join(logs.output))
        self.assertEqual(module.relay_stop_reasons[4321], 'poll_deadline_exceeded')


if __name__ == '__main__':
    unittest.main()
