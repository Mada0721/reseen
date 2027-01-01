"""
Reseen — Connector Manager
Loads and orchestrates all data source connectors.
"""
import logging
from typing import List
from connectors.base import BaseConnector
from connectors.file_watcher import FileWatcherConnector
from original_files import apply_rights, chosen_folders
from config import config

log = logging.getLogger("reseen.connectors")


class ConnectorManager:
    def __init__(self):
        self._connectors: List[BaseConnector] = []

    def build(self):
        """Instantiate connectors based on current config."""

        # File watcher runs only for directories selected by the user.
        if config.get("connector_file_enabled", False):
            watch_dirs = chosen_folders()
            if watch_dirs:
                fc = FileWatcherConnector(watch_dirs=watch_dirs, follow_settings=True)
                self._connectors.append(fc)

        log.info(f"Connectors built: {[c.name for c in self._connectors]}")

    def start_all(self):
        try:
            apply_rights()   # also when no folder is followed any more
        except Exception as e:
            log.error("Folder rights could not be applied: %s", type(e).__name__)
        for c in self._connectors:
            try:
                c.start()
            except Exception as e:
                log.error(f"Failed to start connector [{c.name}]: {e}")

    def stop_all(self):
        for c in self._connectors:
            try:
                c.stop()
            except Exception as e:
                log.debug(f"Stop connector [{c.name}]: {e}")

    def status(self) -> list:
        return [
            {
                "name":      c.name,
                "available": c.is_available(),
                "running":   c._running,
            }
            for c in self._connectors
        ]


connector_manager = ConnectorManager()
