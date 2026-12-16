"""Exercise the packaged coordinator layout in disposable, offline workers."""
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path


def worker(marker, case):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from student.SessionServer import component_sample, local_sample, watch_components
    from windows_mcp.desktop import control, control_overlay

    assert local_sample() is None
    # Only detached fixtures. No desktop hooks or network listeners.
    coordinator = control.ControlCoordinator()
    indicator = control_overlay._Indicator()
    live = threading.current_thread()
    stopped = threading.Thread(target=lambda: None)
    stopped.start()
    stopped.join()
    indicator.thread = stopped if case == 'indicator' else live
    coordinator._thread = stopped if case == 'monitor' else live
    coordinator._watchdog = live
    coordinator._ready.set()
    coordinator._emergency = case != 'healthy'
    coordinator._state = 'ready' if case == 'healthy' else 'unavailable'

    def probe():
        now = time.monotonic()
        coordinator._thread_beat = indicator.heartbeat = now
        return component_sample(coordinator, indicator, lambda: True, lambda: 1, now)

    ticks = iter(range(4))
    try:
        watch_components(marker, probe=probe, sleep=lambda _: next(ticks))
    except StopIteration:
        pass


def verify():
    with tempfile.TemporaryDirectory(prefix='rwc-worker-') as root:
        marker = Path(root) / 'pending'
        for case, code, pending in [('unknown', 0, False), ('monitor', 1, True),
                                    ('monitor', 0, True), ('healthy', 0, False),
                                    ('indicator', 1, True)]:
            result = subprocess.run([sys.executable, '-B', __file__, str(marker), case],
                                    capture_output=True, text=True, timeout=60)
            assert result.returncode == code, result.stderr
            assert marker.exists() == pending, case
            if code:
                assert 'Confirmed component failure:' in result.stderr, result.stderr
            print(f'PASS: {case} exit={code} pending={pending}', flush=True)


if __name__ == '__main__':
    if len(sys.argv) == 1:
        verify()
    else:
        worker(Path(sys.argv[1]), sys.argv[2])
