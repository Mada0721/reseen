"""
Reseen — App Context Detector
Gets the active application name, window title, and URL (for browsers).
Windows-specific using Win32 API.
"""
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from typing import Optional, Tuple

try:
    import win32gui
    import win32process
    import psutil
    WIN32_AVAILABLE = True
except ImportError:
    WIN32_AVAILABLE = False


BROWSER_PROCESS_NAMES = {
    "chrome.exe", "firefox.exe", "msedge.exe",
    "brave.exe", "opera.exe", "vivaldi.exe",
}

# The address bar itself. A text field of the page must never pass for it.
_CHROMIUM_BAR = "OmniboxViewViews"   # class name
_FIREFOX_BAR = "urlbar-input"        # automation id
READ_TIMEOUT = 2.0                   # seconds; a frozen browser must not stop the daemon


class AddressReader:
    """Reads the address bar of browser windows through UI Automation, on one thread of its own."""

    def __init__(self):
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ReseenAddress")
        self._automation = None
        self._bars = {}   # hwnd -> address bar element, only used by the worker
        self._known = {}  # hwnd -> (title, address)

    def read(self, hwnd: int, title: str) -> Optional[str]:
        """Address of the page shown, or None when it cannot be told."""
        try:
            address = self._worker.submit(self._read, hwnd).result(READ_TIMEOUT)
        except Exception:
            address = None
        if address:
            if len(self._known) > 50:
                self._known.clear()
            self._known[hwnd] = (title, address)
            return address
        # Being typed in, or hidden by full screen: the same title is still the same page.
        known = self._known.get(hwnd)
        return known[1] if known and known[0] == title else None

    def _read(self, hwnd: int) -> Optional[str]:
        import ctypes
        if ctypes.windll.user32.IsHungAppWindow(ctypes.c_void_p(hwnd)):
            return None
        if self._automation is None:
            sys.coinit_flags = 0  # multithreaded: this thread has no message loop
            import comtypes.client
            comtypes.client.gen_dir = None  # keep the generated bindings in memory
            uia = comtypes.client.GetModule("UIAutomationCore.dll")
            self._automation = comtypes.client.CreateObject(uia.CUIAutomation, interface=uia.IUIAutomation)
        bar = self._bars.pop(hwnd, None)
        try:
            return self._value(hwnd, bar or self._find(hwnd))
        except Exception:
            if bar is None:
                raise
            return self._value(hwnd, self._find(hwnd))  # the kept element is gone

    def _find(self, hwnd: int):
        uia = self._automation
        either = uia.CreateOrCondition(
            uia.CreatePropertyCondition(30012, _CHROMIUM_BAR),  # UIA_ClassNamePropertyId
            uia.CreatePropertyCondition(30011, _FIREFOX_BAR))   # UIA_AutomationIdPropertyId
        return uia.ElementFromHandle(hwnd).FindFirst(4, either)  # TreeScope_Descendants

    def _value(self, hwnd: int, bar) -> Optional[str]:
        if not bar:
            return None
        if len(self._bars) > 50:
            self._bars.clear()
        value = bar.GetCurrentPropertyValue(30045)  # UIA_ValueValuePropertyId
        self._bars[hwnd] = bar
        return None if bar.CurrentHasKeyboardFocus else full_address(value)


def full_address(value: Optional[str]) -> Optional[str]:
    """Address bars hide "https://"; anything that is not an address gives None."""
    value = (value or "").strip()
    if not value or re.search(r"\s", value):
        return None
    if re.match(r"[a-z][a-z0-9+.\-]*:(?!\d)", value, re.IGNORECASE):
        return value
    scheme = "http" if re.match(r"(?:localhost|[\d.]+|\[[\da-f:]+\])(?:[:/?#]|$)", value, re.IGNORECASE) else "https"
    return f"{scheme}://{value}"


address_reader = AddressReader()


def get_active_window() -> Tuple[str, str, Optional[str]]:
    """
    Returns (app_name, window_title, url_or_None).
    Falls back gracefully if Win32 is unavailable.
    """
    if not WIN32_AVAILABLE:
        return _fallback_context()

    try:
        hwnd = win32gui.GetForegroundWindow()
        window_title = win32gui.GetWindowText(hwnd)

        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        process = psutil.Process(pid)
        app_name = process.name().lower().replace(".exe", "")
        exe_name = process.name().lower()

        url = None
        if exe_name in BROWSER_PROCESS_NAMES:
            url = address_reader.read(hwnd, window_title)

        return app_name, window_title, url

    except Exception:
        return "unknown", "", None


def fills_the_screen() -> bool:
    """Whether the window in front covers a whole screen: a film, a game, a presentation."""
    if not WIN32_AVAILABLE:
        return False
    try:
        import win32api
        import win32con
        hwnd = win32gui.GetForegroundWindow()
        if not hwnd or win32gui.GetClassName(hwnd) in ("Progman", "WorkerW", "Shell_TrayWnd"):   # the desktop
            return False
        # A maximized window with a title bar covers the screen too when the taskbar hides itself.
        caption = win32gui.GetWindowLong(hwnd, win32con.GWL_STYLE) & win32con.WS_CAPTION == win32con.WS_CAPTION
        screen = win32api.GetMonitorInfo(win32api.MonitorFromWindow(hwnd, win32con.MONITOR_DEFAULTTONEAREST))["Monitor"]
        left, top, right, bottom = win32gui.GetWindowRect(hwnd)
        return not caption and left <= screen[0] and top <= screen[1] and right >= screen[2] and bottom >= screen[3]
    except Exception:
        return False


def _fallback_context() -> Tuple[str, str, Optional[str]]:
    """Windows fallback when pywin32 is unavailable."""
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(512)
        hwnd = ctypes.windll.user32.GetForegroundWindow()
        ctypes.windll.user32.GetWindowTextW(hwnd, buf, 512)
        title = buf.value.strip()
        return "unknown", title, None
    except Exception:
        return "unknown", "", None


def is_app_blacklisted(app_name: str, blacklist: list) -> bool:
    app_lower = app_name.lower()
    return any(b.lower() in app_lower for b in blacklist)


def is_url_blacklisted(url: Optional[str], blacklist: list) -> bool:
    if not url:
        return False
    # Chrome shows neither "https://" nor "www.", so neither may decide.
    url_lower = _bare(url)
    return any(_bare(b) in url_lower for b in blacklist if _bare(b))


def _bare(address: str) -> str:
    return re.sub(r"^(?:https?://)?(?:www\.)?", "", address.strip().lower())
