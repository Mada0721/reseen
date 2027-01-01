"""
Reseen — Network Meter
Observes the connections Reseen's own processes open to other machines.

Two sources, because Windows gives no per-process traffic counter without administrator
rights:
  1. a Python audit hook sees every socket connection and name lookup made by Python
     code in this process, even short or refused ones, and which feature asked for it;
  2. a periodic look at the system connection table covers the interface, the MCP bridge,
     child processes and native libraries, but misses connections shorter than the interval.
Bytes are not counted, so nothing here may be presented as "0 bytes sent".
"""
import ipaddress
import logging
import sys
import threading
import time
from pathlib import Path

import psutil

from i18n import tr

log = logging.getLogger("reseen.network")

SAMPLE_SECONDS = 5
DISCOVER_SECONDS = 60
MAX_ENTRIES = 200

SERVICE, INTERFACE, BRIDGE = "service", "interface", "MCP bridge"
UNKNOWN_FEATURE = "unidentified origin"
# First match wins, so a model download is not blamed on the feature that needed it.
_FEATURES = (
    ("/huggingface_hub/", "Model download"),
    ("/download_embedding_model.py", "Model download"),
    ("/model_store.py", "Model download"),
    ("/moondream/", "Picture descriptions"),
    ("/vision.py", "Picture descriptions"),
    ("/embeddings.py", "Local model (Ollama)"),
    ("/llm.py", "Local model (Ollama)"),
)
LIMITS = (
    "The amount of data is not measured.",
    "Interface, MCP bridge and native libraries: sampled every {seconds} s, a shorter connection may be missed.",
    "Windows services, the browser and its extension are not covered.",
)
_ROOT = Path(__file__).resolve().parents[1]


def is_local(host: str) -> bool:
    host = (host or "").strip().strip("[]").split("%")[0].lower().rstrip(".")
    if host in ("", "localhost") or host.endswith(".localhost"):
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    address = getattr(address, "ipv4_mapped", None) or address
    return address.is_loopback or address.is_unspecified


def _is_address(host: str) -> bool:
    try:
        ipaddress.ip_address(host.split("%")[0])
        return True
    except ValueError:
        return False


def _text(host) -> str:
    return host.decode("ascii", "replace") if isinstance(host, (bytes, bytearray)) else str(host or "")


def _calling_feature() -> str:
    paths = []
    frame = sys._getframe(2)
    while frame is not None:
        # Relative paths in a packaged build, absolute ones in a checkout.
        paths.append("/" + frame.f_code.co_filename.replace("\\", "/").lower())
        frame = frame.f_back
    for part, feature in _FEATURES:
        if any(part in path for path in paths):
            return feature
    return UNKNOWN_FEATURE


class NetworkMeter:
    def __init__(self):
        self._lock = threading.RLock()  # the hook may fire inside our own calls
        self._names = threading.local()
        self._installed = False
        self._sampler = None
        self._since = None
        self._sampled_at = None
        self._entries = {}
        self._outgoing = 0
        self._endpoints = set()  # already counted by the hook
        self._open = set()       # sampled connections still open
        self._processes = {}
        self._discovered_at = float("-inf")

    # ── Python audit hook ─────────────────────────────────

    def install(self):
        """Start observing this process. Audit hooks cannot be removed."""
        with self._lock:
            if self._installed:
                return
            self._installed = True
            self._since = int(time.time())
        sys.addaudithook(self._hook)

    def _hook(self, event, args):
        if not event.startswith("socket."):
            return
        try:
            self._observe(event, args)
        except Exception:
            pass  # an error raised here would break the connection itself

    def _observe(self, event, args):
        if event == "socket.getaddrinfo":
            host = _text(args[0])
            self._names.last = (host, args[1])
            if host and not _is_address(host) and not is_local(host):
                self._record("dns", SERVICE, host, None, _calling_feature())
        elif event == "socket.gethostbyname":
            host = _text(args[0])
            if host and not _is_address(host) and not is_local(host):
                self._record("dns", SERVICE, host, None, _calling_feature())
        elif event in ("socket.connect", "socket.sendto", "socket.sendmsg"):
            address = args[1] if len(args) > 1 else None
            if not isinstance(address, tuple) or len(address) < 2:
                return  # Unix socket, or data on an already connected one
            host, port = _text(address[0]), address[1]
            feature = _calling_feature()
            if is_local(host):
                if feature != UNKNOWN_FEATURE:
                    self._record("local", SERVICE, "127.0.0.1", port, feature)
                return
            name, looked_up = getattr(self._names, "last", (None, None))
            shown = name if name and str(looked_up) == str(port) else host
            with self._lock:
                self._endpoints.add((host, port))
            self._record("outgoing", SERVICE, shown, port, feature)

    def _record(self, group, process, host, port, feature):
        now = int(time.time())
        with self._lock:
            if group == "outgoing":
                self._outgoing += 1
            key = (group, process, host, port, feature)
            entry = self._entries.get(key)
            if entry is None:
                if len(self._entries) >= MAX_ENTRIES:
                    return  # totals stay exact, only the detail is bounded
                entry = self._entries[key] = {"count": 0, "first": now}
            entry["count"] += 1
            entry["last"] = now

    # ── System connection table ───────────────────────────

    def start_sampling(self):
        with self._lock:
            if self._sampler:
                return
            self._sampler = threading.Thread(target=self._sample_forever, daemon=True,
                                             name="NetworkMeter")
        self._sampler.start()

    def _sample_forever(self):
        while True:
            try:
                self.sample()
            except Exception as exc:
                log.debug("Connection sampling failed: %s", type(exc).__name__)
            time.sleep(SAMPLE_SECONDS)

    def sample(self):
        if time.monotonic() - self._discovered_at >= DISCOVER_SECONDS:
            self._processes = self._discover()
            self._discovered_at = time.monotonic()
        own = psutil.Process().pid
        current = set()
        for connection in psutil.net_connections(kind="inet"):
            process = self._processes.get(connection.pid)
            if not process or not connection.raddr or is_local(connection.raddr.ip):
                continue
            key = (connection.pid, tuple(connection.laddr), tuple(connection.raddr))
            current.add(key)
            seen_by_hook = connection.pid == own and tuple(connection.raddr)[:2] in self._endpoints
            if key not in self._open and not seen_by_hook:
                self._record("outgoing", process, connection.raddr.ip, connection.raddr.port,
                             UNKNOWN_FEATURE)
        self._open = current
        self._sampled_at = int(time.time())

    @staticmethod
    def _discover() -> dict:
        own = psutil.Process()
        found = {own.pid: SERVICE}
        for process in psutil.process_iter(["name"]):
            name = (process.info["name"] or "").lower()
            try:
                if name == "reseen.exe":
                    found[process.pid] = INTERFACE
                elif name == "electron.exe" and _ROOT in Path(process.exe()).parents:
                    found[process.pid] = INTERFACE
                elif name == "reseen-mcp.exe":
                    found[process.pid] = BRIDGE
                elif name.startswith("python") and process.pid != own.pid and any(
                        Path(part).name in ("server.py", "legacy_server.py")
                        and Path(part).parent == _ROOT / "mcp" for part in process.cmdline()[1:3]):
                    found[process.pid] = BRIDGE
            except (psutil.Error, OSError):
                continue
        for child in own.children(recursive=True):
            found.setdefault(child.pid, SERVICE)
        return found

    # ── Report ────────────────────────────────────────────

    def snapshot(self) -> dict:
        with self._lock:
            groups = {"outgoing": [], "dns": [], "local": []}
            for (group, process, host, port, feature), entry in self._entries.items():
                groups[group].append({"host": host, "port": port, "feature": tr(feature),
                                      "process": tr(process), **entry})
            for entries in groups.values():
                entries.sort(key=lambda entry: -entry["last"])
            return {
                "measured": self._installed and self._sampled_at is not None,
                "since": self._since,
                "outgoing_connections": self._outgoing if self._installed else None,
                "destinations": groups["outgoing"],
                "dns_lookups": groups["dns"],
                "local_connections": groups["local"],
                "bytes_sent": None,
                "coverage": {
                    "python_hook": self._installed,
                    "sampling_seconds": SAMPLE_SECONDS if self._sampler else None,
                    "last_sample": self._sampled_at,
                    "processes": sorted({tr(name) for name in self._processes.values()}),
                    "limits": [tr(limit, seconds=SAMPLE_SECONDS) for limit in LIMITS],
                },
            }


network_meter = NetworkMeter()
