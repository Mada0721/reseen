"""Memory and processor of the service alone, started on a temporary memory and left with nothing to do.

    python tests/measure/idle_cost.py [seconds] [folder of an existing synthetic memory] [code to run]

It never captures: capturing and the clipboard are off, so this is the floor. day.py measures real use.
"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parents[2]


def main(seconds, folder, code):
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temporary:
        data = Path(folder or temporary)
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            port = free.getsockname()[1]
        (data / "config.json").write_text(json.dumps({
            "capture_enabled": False, "clipboard_enabled": False, "event_capture_enabled": False, "api_port": port,
            "auto_purge": False, "visual_search_enabled": False}), encoding="utf-8")
        service = subprocess.Popen([sys.executable, str(Path(code) / "daemon" / "main.py")], cwd=code,
                                   env={**os.environ, "RESEEN_DATA": str(data), "RESEEN_PARENT_PID": str(os.getpid())},
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            process, started = psutil.Process(service.pid), time.monotonic()
            family = lambda: [process, *process.children(recursive=True)]   # the launcher of a venv starts the real one
            cost = lambda: sum(sum(p.cpu_times()[:2]) for p in family())
            while time.monotonic() - started < 60:
                time.sleep(.2)
                with socket.socket() as test:
                    if not test.connect_ex(("127.0.0.1", port)):
                        break
            print(f"computer busy at {psutil.cpu_percent(1):.0f} %; answers after {time.monotonic() - started:.1f} s, {cost():.1f} s of processor")
            time.sleep(30)
            before, begun = cost(), time.monotonic()
            print(f"  prepared after 30 s more: {before:.1f} s of processor in all")
            time.sleep(seconds)
            spent, passed = cost() - before, time.monotonic() - begun
            print(f"  then {100 * spent / passed:.2f} % of one core, {100 * spent / passed / psutil.cpu_count():.3f} % of the computer")
            for name in ("rss", "private"):
                print(f"  {name}: {sum(getattr(p.memory_info(), name) for p in family()) / 2 ** 20:.0f} MiB")
        finally:
            for p in family():
                p.kill()
            service.wait()


if __name__ == "__main__":
    main(float(sys.argv[1]) if len(sys.argv) > 1 else 60, sys.argv[2] if len(sys.argv) > 2 else "", sys.argv[3] if len(sys.argv) > 3 else str(ROOT))
