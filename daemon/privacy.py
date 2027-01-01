"""
Reseen — Privacy Engine
Manages blacklists, modes, and sensitive data detection.
"""
import ctypes
import threading
import fnmatch
import re
import uuid
from typing import Optional

from config import DATA_DIR, config
from app_context import BROWSER_PROCESS_NAMES, address_reader, is_app_blacklisted, is_url_blacklisted
from db import db
from feed_identity import public_page
from redaction import ShieldStats, contains_credentials, contains_secret, without_markers

# Edge and Firefox always say so in the window title. Chrome and Brave do it only on the
# new tab page, but announce it in the name given to screen readers.
_PRIVATE_TITLE = re.compile(
    r"inprivate|inkognito|inc[oó]gnito|private browsing|private window|navigation priv[eé]e|fen[eê]tre priv[eé]e"
    r"|\((?:private|priv[eé]e?)\)", re.IGNORECASE)


def is_browser(app_name: str) -> bool:
    return (app_name or "").lower().removesuffix(".exe") + ".exe" in BROWSER_PROCESS_NAMES


def is_private_title(app_name: str, title: str) -> bool:
    return is_browser(app_name) and bool(_PRIVATE_TITLE.search((title or "").replace("\u200b", "")))


class _Variant(ctypes.Structure):
    _fields_ = [("type", ctypes.c_ushort), ("reserved", ctypes.c_ushort * 3),
                ("value", ctypes.c_longlong), ("record", ctypes.c_void_p)]


def accessible_name(hwnd: int) -> str:
    """Name a window gives to screen readers through MSAA, "" when unavailable."""
    try:
        if ctypes.windll.user32.IsHungAppWindow(ctypes.c_void_p(hwnd)):
            return ""
        ole32, oleaut32, oleacc = ctypes.windll.ole32, ctypes.windll.oleaut32, ctypes.windll.oleacc
        initialized = ole32.CoInitializeEx(None, 2) in (0, 1)
        window = ctypes.c_void_p()
        try:
            interface = uuid.UUID("618736e0-3c3d-11cf-810c-00aa00389b71").bytes_le  # IAccessible
            if oleacc.AccessibleObjectFromWindow(ctypes.c_void_p(hwnd), ctypes.c_ulong(0), interface,
                                                 ctypes.byref(window)) or not window:
                return ""
            methods = ctypes.cast(ctypes.cast(window, ctypes.POINTER(ctypes.c_void_p))[0],
                                  ctypes.POINTER(ctypes.c_void_p))
            get_name = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(_Variant),
                                          ctypes.POINTER(ctypes.c_void_p))(methods[10])
            release = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(methods[2])
            text = ctypes.c_void_p()
            try:
                get_name(window, ctypes.byref(_Variant(3)), ctypes.byref(text))  # VT_I4, the window
                return ctypes.wstring_at(text) if text else ""
            finally:
                oleaut32.SysFreeString(text)
                release(window)
        finally:
            if initialized:
                ole32.CoUninitialize()
    except Exception:
        return ""


class WindowGuard:
    """Tells which windows must never be captured: private browsing, excluded apps, and
    browsers on an excluded or unreadable address. Each window is photographed alone, so
    one of these is absent from the captures of the others."""

    def __init__(self):
        self._known = {}  # (hwnd, pid) -> private; a window never changes mode

    def check(self, hwnd: int, app_name: str, title: str) -> tuple[bool, Optional[str]]:
        """Returns (refused, address of the page shown)."""
        if privacy_engine.excludes_app(app_name):
            return True, None
        if not is_browser(app_name):
            return False, None
        if self._is_private(hwnd, app_name, title):
            return True, None
        address = address_reader.read(hwnd, title)
        return privacy_engine.excludes_address(address) or \
            privacy_engine.address_missing(app_name, address), address

    def _is_private(self, hwnd, app_name, title) -> bool:
        import win32process
        key = (hwnd, win32process.GetWindowThreadProcessId(hwnd)[1])
        if key not in self._known:
            name = accessible_name(hwnd)
            private = is_private_title(app_name, title) or is_private_title(app_name, name)
            if not name:
                return private  # ask again next time
            if len(self._known) > 200:
                self._known.clear()
            self._known[key] = private
        return self._known[key]


window_guard = WindowGuard()
shield_stats = ShieldStats(DATA_DIR / "shield-stats.json")


class PrivacyEngine:
    def __init__(self):
        self._lock = threading.Lock()
        self._private_mode = config.get("private_mode", False)

    @property
    def private_mode(self) -> bool:
        return self._private_mode

    @private_mode.setter
    def private_mode(self, value: bool):
        with self._lock:
            self._private_mode = value
            config.set("private_mode", value)

    def toggle_private_mode(self) -> bool:
        self.private_mode = not self._private_mode
        return self._private_mode

    def should_capture(
        self,
        app_name: str,
        window_title: str,
        url: Optional[str]
    ) -> tuple[bool, str]:
        """
        Returns (should_capture, reason).
        """
        if self._private_mode:
            return False, "private_mode"

        if is_private_title(app_name, window_title):
            return False, "private_window"

        blacklisted_apps = config.get("blacklisted_apps", [])
        if is_app_blacklisted(app_name, blacklisted_apps):
            return False, f"blacklisted_app:{app_name}"

        if self.excludes_address(url):
            return False, "excluded_address"

        window_title = without_markers(window_title)
        for zone in db.get_privacy_zones():
            pattern = (zone.get("pattern") or "").strip().lower()
            if not pattern:
                continue
            kind = zone.get("type")
            value = {"app": app_name, "keyword": window_title}.get(kind, "")
            if fnmatch.fnmatch((value or "").lower(), pattern) or pattern in (value or "").lower():
                return False, f"privacy_zone:{kind}"

        # Check window title for sensitive keywords. "Browser" is the name the extension gives
        # itself, never a window: the title of a video or a post at its own address is public.
        if app_name == "Browser" and public_page(url):
            return True, "ok"
        title_lower = window_title.lower()
        sensitive_keywords = ["password", "sign in", "login", "secure", "bank", "credit card"]
        if any(kw in title_lower for kw in sensitive_keywords):
            return False, "sensitive_window_title"

        return True, "ok"

    def excludes_app(self, app_name: str) -> bool:
        name = (app_name or "").lower()
        return is_app_blacklisted(app_name, config.get("blacklisted_apps", [])) or any(
            fnmatch.fnmatch(name, pattern) or pattern in name for zone in db.get_privacy_zones()
            if zone.get("type") == "app" and (pattern := (zone.get("pattern") or "").strip().lower()))

    def excludes_address(self, url: Optional[str]) -> bool:
        if not url:
            return False
        address = url.lower()
        return is_url_blacklisted(url, config.get("blacklisted_urls", [])) or any(
            fnmatch.fnmatch(address, pattern) or is_url_blacklisted(url, [pattern])
            for pattern in self._address_zones())

    def address_missing(self, app_name: str, url: Optional[str]) -> bool:
        """A browser page whose address cannot be read may be an excluded one."""
        return is_browser(app_name) and not url and bool(
            config.get("blacklisted_urls", []) or self._address_zones())

    @staticmethod
    def _address_zones() -> list:
        return [pattern for zone in db.get_privacy_zones() if zone.get("type") == "url"
                and (pattern := (zone.get("pattern") or "").strip().lower())]

    def should_store_text(self, text: str, app_name: str = "") -> bool:
        """Refuse a text source as a whole when it is excluded or may hold a secret."""
        return self.allows_text(text, app_name) and not contains_credentials(text)

    def allows_text(self, text: str, app_name: str = "") -> bool:
        """Private mode, excluded apps and privacy zones, without looking for secrets."""
        if self._private_mode or not text:
            return False
        if is_app_blacklisted(app_name, config.get("blacklisted_apps", [])):
            return False
        text = without_markers(text)
        for zone in db.get_privacy_zones():
            pattern = (zone.get("pattern") or "").strip().lower()
            value = app_name if zone.get("type") == "app" else text if zone.get("type") == "keyword" else ""
            if pattern and value and (fnmatch.fnmatch(value.lower(), pattern) or pattern in value.lower()):
                return False
        return True

    def should_store_screen(self, app_name: str, window_title: str,
                            url: Optional[str], ocr_text: str,
                            focused_text: str = "", vision_text: str = "",
                            textless: bool = False) -> bool:
        """Fail closed before a screenshot or any derived content reaches storage.

        Secrets must already be redacted; without redaction, any suspicion is refused.
        textless: the caller checked that the image has no text, rather than failed to read it.
        """
        allowed, _ = self.should_capture(app_name, window_title, url)
        if not allowed or not (textless or (ocr_text or "").strip()):
            return False
        for value in (ocr_text, focused_text, vision_text):
            if value and not self.allows_text(value, app_name):
                return False
        if not config.get("blur_sensitive", True):
            return not any(contains_credentials(value) for value in (
                ocr_text, focused_text, vision_text, window_title, url or ""))
        # The order of recognized lines says nothing about what is under a label.
        return not contains_secret(ocr_text, neighbours=False) and not any(
            contains_secret(value) for value in (focused_text, vision_text, window_title, url or ""))

    def text_hits_private_zone(self, text: str) -> bool:
        value = (text or "").lower()
        return any(
            zone.get("type") == "keyword"
            and (zone.get("pattern") or "").strip()
            and (zone["pattern"].strip().lower() in value or
                 fnmatch.fnmatch(value, zone["pattern"].strip().lower()))
            for zone in db.get_privacy_zones()
        )

    def is_meeting_mode(self, app_name: str) -> bool:
        meeting_apps = config.get("meeting_mode_apps", [])
        return any(m.lower() in app_name.lower() for m in meeting_apps)

    def get_status(self) -> dict:
        return {
            "private_mode": self._private_mode,
            "blacklisted_apps": config.get("blacklisted_apps", []),
            "blacklisted_urls": config.get("blacklisted_urls", []),
            "capture_enabled": config.get("capture_enabled", True),
        }


privacy_engine = PrivacyEngine()
