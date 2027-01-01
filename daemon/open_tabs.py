"""
Reseen — Pages already open
Before pages are reopened: which ones a browser of this computer already shows. The address bar tells it for
the tab in front; for the others, Windows only gives the title of the tab, so it is "a tab with the same title".
Read once when the person asks, compared, then forgotten: nothing is kept, nor written in a log.
"""
from app_context import BROWSER_PROCESS_NAMES, WIN32_AVAILABLE, address_reader
from comparison import page_title
from privacy import is_private_title
from recall import clean_url
from screen_windows import clean_title

STRIP = ("Tab", "EdgeTab")     # class names in Chrome, Brave, Vivaldi, Opera, and in Edge
TIMEOUT = 2.0


def _bare(url: str) -> str:
    try:
        address = clean_url(url)[0]
    except ValueError:
        return ""
    return address.split("://", 1)[1].removeprefix("www.").rstrip("/").lower()


def _titles(hwnd: int) -> list:
    """Names of the tabs of one window, on the thread that reads the address bar."""
    uia = address_reader._automation
    classes = [uia.CreatePropertyCondition(30012, name) for name in STRIP]     # UIA_ClassNamePropertyId
    tabs = uia.ElementFromHandle(hwnd).FindAll(4, uia.CreateOrCondition(*classes))   # TreeScope_Descendants
    return [tabs.GetElement(i).CurrentName or "" for i in range(min(tabs.Length, 500))]


def _windows() -> list:
    import psutil
    import win32gui
    import win32process
    handles, found = [], []
    win32gui.EnumWindows(lambda hwnd, _: handles.append(hwnd) or True, None)
    for hwnd in handles:
        try:
            title = win32gui.GetWindowText(hwnd)
            if not title or not win32gui.IsWindowVisible(hwnd):
                continue
            name = psutil.Process(win32process.GetWindowThreadProcessId(hwnd)[1]).name().lower()
            if name in BROWSER_PROCESS_NAMES and not is_private_title(name, title):
                found.append((hwnd, title))
        except Exception:
            continue   # closed meanwhile
    return found


def read() -> dict:
    """{"addresses", "titles", "unread"}. unread: browser windows whose tabs could not be listed."""
    known = {"addresses": set(), "titles": [], "unread": 0}
    if not WIN32_AVAILABLE:
        return {**known, "unread": 1}
    for hwnd, title in _windows():
        known["titles"].append(page_title(title))
        if address := address_reader.read(hwnd, title):
            known["addresses"].add(_bare(address))
        try:
            tabs = address_reader._worker.submit(_titles, hwnd).result(TIMEOUT)
        except Exception:
            tabs = []
        known["titles"] += [clean_title(tab) for tab in tabs]
        known["unread"] += not tabs
    return known


def already(pages: list, known: dict | None = None) -> dict:
    """{"open": {capture id: "address" or "title"}, "unread"} for pages of the memory ({"capture_id", "url", "title"})."""
    known = read() if known is None else known
    found = {}
    for page in pages:
        title = clean_title(page["title"])
        if _bare(page["url"]) in known["addresses"]:
            found[page["capture_id"]] = "address"
        # Browsers add what the tab does after its title: "Song - Audio playing".
        elif len(title) > 3 and any(tab == title or tab.startswith((f"{title} - ", f"{title} – ")) for tab in known["titles"]):
            found[page["capture_id"]] = "title"
    return {"open": found, "unread": known["unread"]}
