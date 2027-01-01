"""
Reseen — Configuration Manager
Handles all app settings with defaults and persistence.
"""
import json
import logging
import os
import secrets
import threading
from pathlib import Path

log = logging.getLogger("reseen.config")

# Before its release the program was called OmniMind: a memory of that time stays where it is, under its name.
_FOLDER, _BEFORE = Path.home() / ".reseen", Path.home() / ".omnimind"
DATA_DIR = Path(os.environ.get("RESEEN_DATA") or (_BEFORE if _BEFORE.exists() and not _FOLDER.exists() else _FOLDER))
DATA_DIR.mkdir(parents=True, exist_ok=True)

CAPTURES_DIR = DATA_DIR / "captures"
CAPTURES_DIR.mkdir(exist_ok=True)

DB_PATH = DATA_DIR / "omnimind.db"
if not DB_PATH.exists():
    DB_PATH = DATA_DIR / "reseen.db"
CONFIG_PATH = DATA_DIR / "config.json"
API_TOKEN_PATH = DATA_DIR / "api-token"          # earlier versions only: erased at the start
INGEST_TOKEN_PATH = DATA_DIR / "ingest-token"


_api_token = ""


def use_api_token(token: str):
    global _api_token
    if len(token) < 32:
        raise ValueError("The key of the application is too short")
    _api_token = token


def get_api_token() -> str:
    """The key of the window that started this service. It lives in memory only."""
    global _api_token
    if not _api_token:
        _api_token = secrets.token_urlsafe(48)
    return _api_token


def get_ingest_token() -> str:
    """Browser extension secret restricted to ingestion endpoints, sealed on the disk."""
    import vault
    if not INGEST_TOKEN_PATH.exists():
        vault.write_picture(INGEST_TOKEN_PATH, secrets.token_urlsafe(48).encode())
    content = INGEST_TOKEN_PATH.read_bytes()
    if not content.startswith(vault.SEALED):   # written by an earlier version
        vault.write_picture(INGEST_TOKEN_PATH, content)
    return vault.unseal(content).decode("ascii").strip()

DEFAULTS = {
    # Capture
    "capture_enabled": False,
    "clipboard_enabled": False,
    "feed_pictures_enabled": False,
    "capture_interval_ms": 2000,          # Min interval between captures
    "change_threshold": 0.15,             # 15% change triggers capture
    "image_quality": 45,                  # AVIF quality, 45 at least: see picture_files
    "capture_all_monitors": True,

    # Privacy
    "private_mode": False,
    "blacklisted_apps": [
        "KeePass", "Bitwarden", "1Password", "LastPass",
        "mstsc", "CredentialUIBroker"
    ],
    "blacklisted_urls": [
        "paypal.com", "bank", "banking", "credit",
        "accounts.google.com", "login", "signin"
    ],
    "blur_sensitive": True,               # Auto-blur detected passwords/cards
    "meeting_mode_apps": ["zoom", "teams", "meet", "webex"],

    # Describe an image to find it. Needs an optional 412 MB model.
    "visual_search_enabled": False,

    # Storage
    "retention_days": 30,
    "max_storage_gb": 10,
    "auto_purge": True,

    # Search
    "semantic_search": True,
    "embedding_model": "all-MiniLM-L6-v2",

    # UI
    "language": "auto",                   # auto | en | fr
    "appearance": "light",               # light | dark | system

    # Performance
    "pause_on_battery": True,
    "battery_threshold": 20,
    "api_port": 47891,

    # Vision (Moondream — downloads ~1.8 GB on first use)
    "vision_enabled": False,

    # Event-driven capture (triggers on window focus change)
    "event_capture_enabled": True,

    # Connectors
    "connector_file_watch_dirs":     [],          # list of absolute paths to watch
    "connector_file_enabled":        False,

    # Search
    "agentic_search_enabled":        True,        # use LLM to synthesize answers
}


# Mail, calendar and sound were removed: their settings leave the file at the next change.
REMOVED = ("connector_email_", "connector_caldav_", "connector_audio_")


class Config:
    def __init__(self, path: Path = CONFIG_PATH):
        self.path = path
        self._lock = threading.RLock()
        self._data = dict(DEFAULTS)
        self._load()

    def _load(self):
        found = self.path.exists() or self.previous.exists()   # only the second: stopped in the middle of a save
        saved = self._read(self.path) if found else {}
        if saved is None:
            # Damaged or missing. Losing the exclusions in silence would record what the person refused:
            # the previous settings come back, and nothing is recorded until they turn it on again.
            log.error("The settings could not be read: the previous ones are used, and capture is off")
            saved = {**(self._read(self.previous) or {}), "capture_enabled": False, "clipboard_enabled": False}
        self._data.update({key: value for key, value in saved.items() if not key.startswith(REMOVED)})

    @property
    def previous(self):
        return self.path.with_suffix(self.path.suffix + ".previous")

    @staticmethod
    def _read(path):
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return saved if isinstance(saved, dict) else None

    def save(self):
        with self._lock:
            temporary = self.path.with_suffix(self.path.suffix + ".tmp")
            try:
                with temporary.open("w", encoding="utf-8") as handle:
                    json.dump(self._data, handle, indent=2)
                    handle.flush()
                    os.fsync(handle.fileno())
                if self._read(self.path) is not None:
                    os.replace(self.path, self.previous)
                os.replace(temporary, self.path)
            finally:
                temporary.unlink(missing_ok=True)

    def get(self, key, default=None):
        return self._data.get(key, default)

    def set(self, key, value):
        with self._lock:
            self._data[key] = value
            self.save()

    def update(self, data: dict):
        with self._lock:
            self._data.update(data)
            self.save()

    def all(self) -> dict:
        with self._lock:
            return dict(self._data)

    def __getitem__(self, key):
        return self._data[key]

    def __setitem__(self, key, value):
        self.set(key, value)


config = Config()
