import socket
import subprocess
import sys
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from student import SessionServer as server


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
