"""Fail closed on confirmed faults in an already enabled session."""
import http.client
import os
from pathlib import Path
import sys
import threading
import time


def listener_stalled(host, port, timeout=8):
    """Only a connected local socket that never gets HTTP headers is evidence."""
    client = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        client.connect()
        # No credential, redirect, MCP invocation or desktop interaction.
        client.request("HEAD", "/", headers={"Connection": "close"})
        try:
            with client.getresponse():
                return False  # An access denial also proves the loop is alive.
        except TimeoutError:
            return True
    except (OSError, http.client.HTTPException):
        return False  # Network changes and unavailable interfaces are inconclusive.
    finally:
        client.close()


def watch_responsiveness(host, port, *, probe=listener_stalled, sleep=time.sleep):
    failures = 0
    while failures < 4:
        sleep(45)
        failures = failures + 1 if probe(host, port) else 0
    print("Local HTTP listener stalled on four consecutive checks. Ending this session server.",
          file=sys.stderr, flush=True)
    os._exit(1)


def component_sample(controller, indicator, interactive, last_input, now):
    """Read the pinned Windows-MCP 0.8.8 lifecycle without claiming control."""
    if (indicator is None or indicator.stopping or controller._stop.is_set()
            or not controller._ready.is_set() or not interactive()):
        return None
    if not controller._lock.acquire(blocking=False):
        return None
    try:
        state = controller._state
        generation = controller._generation
        emergency = controller._emergency
        if controller._active_calls or controller._fast_takeover or controller._fast_pending:
            return None
    finally:
        controller._lock.release()
    if controller.input_ledger.pending():
        return None

    monitor = controller._thread
    watchdog = controller._watchdog
    if monitor is None or watchdog is None:
        return None
    if not monitor.is_alive() or now - controller._thread_beat > 30:
        fault = 'input-monitor'
    elif (not indicator.thread.is_alive() or indicator.error is not None
          or now - indicator.heartbeat > 30):
        fault = 'control-indicator'
    elif not watchdog.is_alive():
        fault = 'control-watchdog'
    elif (state == 'ready' and not emergency and 0 <= now - indicator.heartbeat <= 1
          and 0 <= now - controller._thread_beat <= 1):
        return 'healthy'
    else:
        return None
    if state != 'unavailable' or not emergency:
        return None
    # Compare timestamps only. Never record, synthesize or replay input.
    stamp = last_input()
    if isinstance(stamp, int):
        return fault, generation, stamp
    return None


def local_sample():
    import win32api
    from windows_mcp.desktop import control, control_overlay
    return component_sample(control.get_controller(), control_overlay._instance,
                            control._interactive_desktop, win32api.GetLastInputInfo,
                            time.monotonic())


def watch_components(marker, *, probe=local_sample, sleep=time.sleep):
    """Allow one failed-worker exit until a new instance proves stable health."""
    previous = None
    consecutive = 0
    signature = b'component-fault-v1'
    while True:
        sleep(45)
        try:
            current = probe()
            consecutive = consecutive + 1 if current == previous else 1
            previous = current
            if current is None or consecutive < 4:
                continue
            if current == 'healthy':
                if marker.is_file() and marker.read_bytes() == signature:
                    marker.unlink()
                continue
            if marker.exists():
                continue
            if probe() != current:
                previous = None
                continue
            # The protected session directory survives worker replacement.
            with marker.open('xb') as handle:
                handle.write(signature)
            confirmed = False
            try:
                confirmed = probe() == current
            finally:
                if not confirmed:
                    marker.unlink()
                    previous = None
            if confirmed:
                print(f'Confirmed component failure: {current[0]}. Ending this session server.',
                      file=sys.stderr, flush=True)
                os._exit(1)
                return
        except Exception:
            # Unknown runtime layout, desktop transition, or storage error.
            previous = None
            consecutive = 0


def watch_launcher(parent):
    try:
        parent.wait()
    finally:
        os._exit(0)


if __name__ == "__main__":
    import psutil
    parent = psutil.Process(int(sys.argv[1]))
    threading.Thread(target=watch_launcher, args=(parent,), daemon=True).start()
    from QuietConsole import configure_app_launch
    configure_app_launch()
    from windows_mcp.__main__ import main
    args = sys.argv[2:]
    if "--host" in args and "--port" in args:
        address = args[args.index("--host") + 1], int(args[args.index("--port") + 1])
        threading.Thread(target=watch_responsiveness, args=address, daemon=True).start()
        marker = Path(__file__).with_name('component-recovery.pending')
        threading.Thread(target=watch_components, args=(marker,), daemon=True).start()
    main(args=args, prog_name='windows-mcp')
