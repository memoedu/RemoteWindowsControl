import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from student import SessionServer as server


class ComponentHealthTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.marker = Path(temp.name) / 'pending'
        self.controller = SimpleNamespace(
            _stop=threading.Event(), _ready=threading.Event(), _lock=threading.Lock(),
            _state='unavailable', _generation=17, _emergency=True, _active_calls=0,
            _fast_takeover=False, _fast_pending=False, input_ledger=Mock(pending=lambda: ()),
            _thread=Mock(is_alive=lambda: True), _thread_beat=100,
            _watchdog=Mock(is_alive=lambda: True))
        self.controller._ready.set()
        self.indicator = SimpleNamespace(stopping=False, error=None, heartbeat=100,
                                         thread=Mock(is_alive=lambda: True))

    def sample(self, active=True, stamp=1234):
        return server.component_sample(self.controller, self.indicator,
                                       lambda: active, lambda: stamp, 100)

    def observe(self, samples):
        # End at a bounded number of ticks even if the probe runs out of values.
        probe = Mock(side_effect=samples)
        sleep = Mock(side_effect=[None] * len(samples) + [StopIteration])
        with patch.object(server.os, '_exit') as stop:
            try:
                server.watch_components(self.marker, probe=probe, sleep=sleep)
            except StopIteration:
                pass
            return stop.call_count

    def test_requires_positive_component_evidence(self):
        self.assertIsNone(self.sample())
        self.controller._thread_beat = 69
        self.assertEqual(self.sample(), ('input-monitor', 17, 1234))
        self.controller._thread_beat = 100
        self.indicator.heartbeat = 69
        self.assertEqual(self.sample()[0], 'control-indicator')
        self.indicator.heartbeat = 100
        self.controller._watchdog = Mock(is_alive=lambda: False)
        self.assertEqual(self.sample()[0], 'control-watchdog')
        self.controller._thread = Mock(is_alive=lambda: False)
        self.assertEqual(self.sample()[0], 'input-monitor')

    def test_closed_busy_and_unsafe_states_are_inconclusive(self):
        self.indicator.error = RuntimeError('indicator exited')
        self.assertEqual(self.sample()[0], 'control-indicator')
        self.assertIsNone(self.sample(active=False))
        self.assertIsNone(self.sample(stamp=None))
        c = self.controller
        for state in ('user', 'takeover_pending', 'ai', 'ready'):
            with patch.object(c, '_state', state):
                self.assertIsNone(self.sample())
        for attr, value in [('_emergency', False), ('_fast_takeover', True),
                            ('_fast_pending', True), ('_active_calls', 1),
                            ('_ready', threading.Event()), ('_thread', None)]:
            with patch.object(c, attr, value):
                self.assertIsNone(self.sample())
        with patch.object(self.indicator, 'stopping', True), c._lock:
            self.assertIsNone(self.sample())
        with c._lock:
            self.assertIsNone(self.sample())
        with patch.object(c.input_ledger, 'pending', lambda: ('held',)):
            self.assertIsNone(self.sample())
        c._stop.set()
        self.assertIsNone(self.sample())

    def test_requires_same_generation_fault_and_idle_input_through_final_check(self):
        self.indicator.error = RuntimeError()
        fault = self.sample()
        for change in (self.sample(stamp=222), ('input-monitor', 17, 1234),
                       ('control-indicator', 19, 1234), None, 'healthy', OSError()):
            self.assertEqual(self.observe([fault]*3 + [change] + [fault]*3), 0)
            self.assertEqual(self.observe([fault]*4 + [change] + [fault]*2), 0)
            self.assertEqual(self.observe([fault]*5 + [change]), 0)
            self.assertFalse(self.marker.exists())

    def test_only_one_exit_until_stably_healthy(self):
        self.indicator.error = RuntimeError()
        failed = [self.sample()] * 6
        self.assertEqual(self.observe(failed), 1)
        self.assertTrue(self.marker.exists())
        self.assertEqual(self.observe(failed), 0)
        self.assertEqual(self.observe(['healthy']*3 + [None] + failed), 0)
        self.controller._state = 'ready'
        self.controller._emergency = False
        self.indicator.error = None
        self.assertEqual(self.sample(), 'healthy')
        self.assertEqual(self.observe([self.sample()]*4), 0)
        self.assertFalse(self.marker.exists())
        self.assertEqual(self.observe(failed), 1)

    def test_unknown_marker_is_preserved(self):
        self.marker.write_bytes(b'unrelated')
        self.indicator.heartbeat = 0
        self.assertEqual(self.observe(['healthy']*4 + [self.sample()]*6), 0)
        self.assertEqual(self.marker.read_bytes(), b'unrelated')


class SessionHealthTests(unittest.TestCase):
    def test_denied_request_is_healthy_and_carries_no_credentials(self):
        requests = []
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            listener.settimeout(5)

            def respond():
                with listener.accept()[0] as conn:
                    conn.settimeout(3)
                    requests.append(conn.recv(4096))
                    conn.sendall(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")

            responder = threading.Thread(target=respond)
            responder.start()
            self.assertFalse(server.listener_stalled(*listener.getsockname(), timeout=3))
            responder.join(5)
        self.assertTrue(requests[0].startswith(b"HEAD / HTTP/"))
        self.assertNotIn(b"authorization", requests[0].lower())
        self.assertNotIn(b"/mcp", requests[0])

    def test_disconnected_is_inconclusive(self):
        with patch("http.client.HTTPConnection.connect", side_effect=TimeoutError):
            self.assertFalse(server.listener_stalled("127.0.0.1", 1))

    def test_isolated_timeouts_do_not_accumulate(self):
        probe = Mock(side_effect=[True] * 3 + [False] + [True] * 4)
        with patch.object(server.os, "_exit") as stop:
            server.watch_responsiveness("127.0.0.1", 1, probe=probe, sleep=lambda _: None)
            self.assertEqual(probe.call_count, 8)
            stop.assert_called_once_with(1)

    def test_stalled_listener_exits_only_test_worker(self):
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen(8)
            script = """
import sys
from student.SessionServer import listener_stalled, watch_responsiveness
watch_responsiveness("127.0.0.1", int(sys.argv[1]),
                     probe=lambda h, p: listener_stalled(h, p, timeout=0.1),
                     sleep=lambda _: None)
"""
            result = subprocess.run([sys.executable, "-B", "-c", script, str(listener.getsockname()[1])],
                                    cwd=Path(__file__).resolve().parents[1],
                                    capture_output=True, text=True, timeout=20)
            self.assertEqual(result.returncode, 1)
            self.assertIn("four consecutive checks", result.stderr)
