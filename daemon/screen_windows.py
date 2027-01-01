"""
Reseen — Windows on screen
One capture is one window: its own picture, title and address. A picture of the whole
screen would mix the text of every window in it under the name of the active one.
"""
import ctypes
import os
import re
import threading
import time
import zlib
from ctypes import wintypes
from dataclasses import dataclass
from typing import List, Optional, Tuple

import psutil
from PIL import Image

from app_context import BROWSER_PROCESS_NAMES

try:
    import win32con
    import win32gui
    import win32process
    WIN32_AVAILABLE = True
except ImportError:
    WIN32_AVAILABLE = False

def _gdi(name, result, *arguments):
    function = getattr(ctypes.WinDLL("gdi32"), name)
    function.restype, function.argtypes = result, arguments
    return function


# Straight from Windows: win32ui needs mfc140u.dll, which a new computer does not have.
if os.name == "nt":
    _compatible_dc = _gdi("CreateCompatibleDC", wintypes.HDC, wintypes.HDC)
    _compatible_bitmap = _gdi("CreateCompatibleBitmap", wintypes.HBITMAP, wintypes.HDC, ctypes.c_int, ctypes.c_int)
    _select = _gdi("SelectObject", wintypes.HGDIOBJ, wintypes.HDC, wintypes.HGDIOBJ)
    _blit = _gdi("BitBlt", wintypes.BOOL, wintypes.HDC, *[ctypes.c_int] * 4, wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.DWORD)
    _bits = _gdi("GetBitmapBits", wintypes.LONG, wintypes.HBITMAP, wintypes.LONG, wintypes.LPVOID)
    _delete_dc = _gdi("DeleteDC", wintypes.BOOL, wintypes.HDC)
    _delete_object = _gdi("DeleteObject", wintypes.BOOL, wintypes.HGDIOBJ)


class _Canvas:
    """A picture in memory, in the format of `source`, that Windows can draw on."""

    def __init__(self, source, width: int, height: int):
        self.width, self.height = width, height
        self.dc = _compatible_dc(source)
        self._bitmap = _compatible_bitmap(source, width, height)
        self._before = _select(self.dc, self._bitmap) if self.dc and self._bitmap else None

    def __enter__(self):
        if not self._before:
            self.__exit__()
            raise OSError("No memory for a picture")
        return self

    def __exit__(self, *_):
        if self._before:
            _select(self.dc, self._before)
        if self._bitmap:
            _delete_object(self._bitmap)
        if self.dc:
            _delete_dc(self.dc)

    def copy(self, source, left: int, top: int):
        if not _blit(self.dc, 0, 0, self.width, self.height, source, left, top, win32con.SRCCOPY):
            raise OSError("BitBlt failed")

    def shrink(self, source, left: int, top: int, width: int, height: int):
        """Points of a larger area, evenly spread, without mixing them."""
        win32gui.SetStretchBltMode(self.dc, win32con.COLORONCOLOR)
        win32gui.StretchBlt(self.dc, 0, 0, self.width, self.height, source, left, top, width, height, win32con.SRCCOPY)

    def pixels(self):
        size = self.width * self.height * 4
        buffer = (ctypes.c_char * size)()
        if _bits(self._bitmap, size, buffer) != size:
            raise OSError("Not a 32-bit picture")
        return buffer


SETTLE_SECS = 0.7            # a page being opened still shows the previous title or content
LOADING_SECS = 4.0           # its address stands for the title until the page gives one
MIN_SIZE = (300, 200)
BROWSERS = {name.removesuffix(".exe") for name in BROWSER_PROCESS_NAMES}
_SHELL = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd", "XamlExplorerHostIslandWindow"}
_OWN_NAMES = {"electron.exe", "reseen.exe"}
_ADDRESS_TITLE = re.compile(r"^(?:https?://)?[\w-]+(?:\.[\w-]+)+(?::\d+)?(?:/\S*)?(?: [-–—] .*)?$")
_PAGE = "Chrome_RenderWidgetHostHWND"
_UNREAD_COUNT = re.compile(r"^\(\d+\+?\)\s+")


@dataclass(frozen=True)
class Window:
    hwnd: int
    app: str        # process name without ".exe", lower case
    title: str
    rect: Tuple[int, int, int, int]
    monitor: int    # 0 is the primary monitor
    active: bool


def clean_title(title: str) -> str:
    """Without the number of unread messages, which changes while the page does not."""
    return _UNREAD_COUNT.sub("", (title or "").replace("\u200b", "").strip())


def _own_processes() -> set:
    """This service and the Reseen interface that started it."""
    own = {os.getpid()}
    try:
        own |= {p.pid for p in psutil.Process().parents() if p.name().lower() in _OWN_NAMES}
    except psutil.Error:
        pass
    return own


def _attribute(hwnd: int, number: int, value):
    failed = ctypes.windll.dwmapi.DwmGetWindowAttribute(
        wintypes.HWND(hwnd), number, ctypes.byref(value), ctypes.sizeof(value))
    return None if failed else value


def _bounds(hwnd: int) -> Tuple[int, int, int, int]:
    """Visible frame, without the invisible border used for resizing."""
    frame = _attribute(hwnd, 9, wintypes.RECT())  # DWMWA_EXTENDED_FRAME_BOUNDS
    return (frame.left, frame.top, frame.right, frame.bottom) if frame else win32gui.GetWindowRect(hwnd)


class ScreenWindows:
    def __init__(self):
        self._own: Optional[set] = None
        self._since = {}  # hwnd -> (title, first seen)
        self._apps = {}   # (hwnd, process) -> its name: neither changes while the window lives
        self._lock = threading.Lock()
        try:  # coordinates and pictures in real pixels
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except (AttributeError, OSError):
            pass

    def targets(self, every_monitor: bool = True) -> List[Window]:
        """The active window, then the front window of each other monitor.

        Nothing for the monitor where Reseen itself, or no window, is active.
        """
        if not WIN32_AVAILABLE:
            return []
        if self._own is None:
            self._own = _own_processes()
        monitors = self._monitors()
        foreground = win32gui.GetForegroundWindow()
        if foreground:
            foreground = win32gui.GetAncestor(foreground, win32con.GA_ROOTOWNER) or foreground
        busy = self._monitor_of(foreground, monitors) if foreground else None
        handles, found = [], {}
        if every_monitor:
            win32gui.EnumWindows(lambda hwnd, _: handles.append(hwnd) or True, None)  # front to back
        elif foreground:
            handles.append(foreground)   # asked many times a second: no need to go through all of them
        for hwnd in handles:
            active = hwnd == foreground
            try:
                monitor = self._monitor_of(hwnd, monitors)
                if monitor is None or monitor in found or not active and (monitor == busy or not every_monitor):
                    continue
                window = self._describe(hwnd, monitor, active)
            except Exception:
                continue  # closed meanwhile
            if window:
                found[monitor] = window
        return sorted(found.values(), key=lambda window: not window.active)

    def settled(self, window: Window) -> bool:
        """Whether the same page has been there long enough to be drawn."""
        now, title = time.monotonic(), clean_title(window.title)
        with self._lock:
            known = self._since.get(window.hwnd)
            if not known or known[0] != title:
                if len(self._since) > 200:
                    self._since.clear()
                self._since[window.hwnd] = (title, now)
                return False
            loading = window.app in BROWSERS and _ADDRESS_TITLE.match(title)
            return now - known[1] >= (LOADING_SECS if loading else SETTLE_SECS)

    @staticmethod
    def unchanged(window: Window) -> bool:
        """Whether the title is still the one the picture is about to be filed under."""
        try:
            return clean_title(win32gui.GetWindowText(window.hwnd)) == clean_title(window.title)
        except Exception:
            return False

    def grab(self, window: Window) -> Optional[Image.Image]:
        """Picture of this window alone, even where another one covers it.

        Of a browser, only the page: the names of the other tabs and of the bookmarks
        would make every page match them.
        """
        try:
            if ctypes.windll.user32.IsHungAppWindow(wintypes.HWND(window.hwnd)):
                return None
            picture = self._print(window.hwnd, lambda: (window.app in BROWSERS and self._page(window.hwnd)) or window.rect)
        except Exception:
            return None  # closed meanwhile
        if picture is None:
            return None
        few = picture.resize((picture.width // 8, picture.height // 8), Image.Resampling.NEAREST)   # nearly always enough
        for part in (few, picture):
            darkest, lightest = part.convert("L").getextrema()
            if lightest - darkest >= 8:
                return picture
        return None  # not drawn, or protected

    @staticmethod
    def glance(window: Window) -> Optional[int]:
        """A number that changes when something moves in the active window: two thin bands read
        from the screen, sixty times lighter than a picture. None when it cannot be told."""
        left, top, right, bottom = window.rect
        width, height, thin = right - left, bottom - top, 16
        source = None
        try:
            source = win32gui.GetDC(0)
            with _Canvas(source, width, thin) as across, _Canvas(source, thin, height) as down:
                across.copy(source, left, top + height * 6 // 11)
                down.copy(source, left + width * 2 // 5, top)
                return zlib.crc32(across.pixels()) << 32 | zlib.crc32(down.pixels())
        except Exception:
            return None
        finally:
            if source:
                win32gui.ReleaseDC(0, source)

    @staticmethod
    def survey(window: Window) -> Optional[int]:
        """The same for the whole window: one point out of ten in each direction, so that anything
        as large as a line of text or a small picture counts. Ten times lighter than a picture."""
        left, top, right, bottom = window.rect
        width, height = right - left, bottom - top
        source = None
        try:
            source = win32gui.GetDC(0)
            with _Canvas(source, width // 10, height // 10) as points:
                points.shrink(source, left, top, width, height)
                return zlib.crc32(points.pixels())
        except Exception:
            return None
        finally:
            if source:
                win32gui.ReleaseDC(0, source)

    @staticmethod
    def _page(hwnd: int) -> Optional[Tuple[int, int, int, int]]:
        """Area of the page in Chromium browsers; None in the others."""
        pages = []

        def look(child, _):
            if win32gui.GetClassName(child) == _PAGE and win32gui.IsWindowVisible(child):
                pages.append(win32gui.GetWindowRect(child))
            return True
        win32gui.EnumChildWindows(hwnd, look, None)
        area = max(pages, key=lambda r: (r[2] - r[0]) * (r[3] - r[1]), default=None)
        large = area and area[2] - area[0] >= MIN_SIZE[0] and area[3] - area[1] >= MIN_SIZE[1]
        return area if large else None

    # ── Win32 ─────────────────────────────────────────────

    @staticmethod
    def _monitors() -> List[int]:
        import win32api
        handles = [int(entry[0]) for entry in win32api.EnumDisplayMonitors()]
        return sorted(handles, key=lambda h: not win32api.GetMonitorInfo(h)["Flags"] & 1)  # primary first

    @staticmethod
    def _monitor_of(hwnd: int, monitors: List[int]) -> Optional[int]:
        import win32api
        handle = int(win32api.MonitorFromWindow(hwnd, win32con.MONITOR_DEFAULTTONEAREST))
        return monitors.index(handle) if handle in monitors else None

    def _describe(self, hwnd: int, monitor: int, active: bool) -> Optional[Window]:
        if not win32gui.IsWindowVisible(hwnd) or win32gui.IsIconic(hwnd):
            return None
        title, kind = win32gui.GetWindowText(hwnd).strip(), win32gui.GetClassName(hwnd)
        if not title or kind in _SHELL:
            return None
        cloaked = _attribute(hwnd, 14, ctypes.c_int())  # DWMWA_CLOAKED: another virtual desktop
        if cloaked and cloaked.value:
            return None
        if not active and win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE) & win32con.WS_EX_TOOLWINDOW:
            return None
        rect = _bounds(hwnd)
        if rect[2] - rect[0] < MIN_SIZE[0] or rect[3] - rect[1] < MIN_SIZE[1]:
            return None
        pid = win32process.GetWindowThreadProcessId(hwnd)[1]
        if pid in self._own:
            return None
        if kind == "ApplicationFrameWindow":  # Store apps are drawn by a shared host
            inside = []
            win32gui.EnumChildWindows(hwnd, lambda child, _: inside.append(child) or True, None)
            pid = next((other for child in inside
                        if (other := win32process.GetWindowThreadProcessId(child)[1]) != pid), pid)
        app = self._apps.get((hwnd, pid))
        if app is None:
            if len(self._apps) > 200:
                self._apps.clear()
            app = self._apps[hwnd, pid] = psutil.Process(pid).name().lower().removesuffix(".exe")
        return Window(hwnd, app, title, rect, monitor, active)

    @staticmethod
    def _print(hwnd: int, area) -> Optional[Image.Image]:
        """The window as Windows draws it, only the part inside `area()`, on the screen. None when it is too small."""
        left, top, right, bottom = win32gui.GetWindowRect(hwnd)
        size = (right - left, bottom - top)
        source = win32gui.GetWindowDC(hwnd)
        try:
            with _Canvas(source, *size) as canvas:
                if not ctypes.windll.user32.PrintWindow(wintypes.HWND(hwnd), wintypes.HDC(canvas.dc), 2):
                    raise OSError("PrintWindow failed")  # 2: PW_RENDERFULLCONTENT
                wanted = area()
                box = (max(0, wanted[0] - left), max(0, wanted[1] - top),
                       min(size[0], wanted[2] - left), min(size[1], wanted[3] - top))
                width, height = box[2] - box[0], box[3] - box[1]
                if width < MIN_SIZE[0] or height < MIN_SIZE[1]:
                    return None
                # Only that part is turned into a picture.
                part = memoryview(canvas.pixels())[4 * (box[1] * size[0] + box[0]):]
                return Image.frombuffer("RGB", (width, height), part, "raw", "BGRX", 4 * size[0], 1)
        finally:
            win32gui.ReleaseDC(hwnd, source)


screen_windows = ScreenWindows()
