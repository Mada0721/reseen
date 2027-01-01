"""Windows idle time and background indexing throttling."""
import ctypes
import threading
import time

import psutil

RESTING = 60   # seconds without mouse nor keyboard before the heavy work starts
QUIET = 6      # even then, seconds of rest for each second of work: no fan must start for this


def at_rest() -> bool:
    """Nobody at the computer for a while, and not on battery."""
    if get_idle_seconds() < RESTING:
        return False
    try:
        battery = psutil.sensors_battery()
    except Exception:
        battery = None
    return not battery or bool(battery.power_plugged)


def rest(stop: threading.Event, worked: float, busy: float):
    """QUIET times longer than it worked once the person is away, `busy` times while they are there."""
    away = at_rest()
    until = time.monotonic() + worked * (min(QUIET, busy) if away else busy)
    while not stop.is_set() and (left := until - time.monotonic()) > 0:
        stop.wait(min(left, 2.0))
        if not away and at_rest():
            return


class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.c_uint),
        ("dwTime", ctypes.c_uint),
    ]


def get_idle_seconds() -> float:
    """Seconds since last keyboard/mouse input (Windows only)."""
    try:
        lii = _LASTINPUTINFO()
        lii.cbSize = ctypes.sizeof(_LASTINPUTINFO)
        ctypes.windll.user32.GetLastInputInfo(ctypes.byref(lii))
        ticks_idle = (ctypes.windll.kernel32.GetTickCount() - lii.dwTime) & 0xFFFFFFFF   # restarts every 49 days
        return ticks_idle / 1000.0
    except Exception:
        return 0.0
