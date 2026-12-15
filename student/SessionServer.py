"""Exit with the session supervisor or on a confirmed HTTP event-loop stall."""
import http.client
import os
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
    main(args=args, prog_name='windows-mcp')
