"""Records what Reseen costs during real use, one line a minute: counters only, never any content.

    python tests/measure/day.py record [hours]     writes data/measures/<date>.csv
    python tests/measure/day.py report [file.csv]  sums it up
"""
import csv
import ctypes
import json
import sys
import time
from datetime import datetime
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "daemon"))
import vault

DATA = Path.home() / ".reseen"
FIELDS = ["time", "running", "idle_s", "service_cpu_s", "service_mb", "window_cpu_s", "window_mb",
          "captures", "pictures_mb", "database_mb", "battery", "plugged", "computer_cpu"]


def idle_seconds():
    class Info(ctypes.Structure):
        _fields_ = [("size", ctypes.c_uint), ("time", ctypes.c_uint)]
    info = Info(ctypes.sizeof(Info), 0)
    ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info))
    return ((ctypes.windll.kernel32.GetTickCount() - info.time) & 0xFFFFFFFF) // 1000


def programs():
    """The service that listens on the port, and the windows of the app that started it."""
    try:
        port = json.loads((DATA / "config.json").read_text(encoding="utf-8")).get("api_port", 47891)
    except (OSError, ValueError):
        port = 47891
    pid = next((c.pid for c in psutil.net_connections("tcp")
                if c.laddr and c.laddr.port == port and c.status == "LISTEN"), None)
    if not pid:
        return None, []
    service = psutil.Process(pid)
    family = [service, *service.parents()]
    app = [p for p in family if p.name().lower() in ("electron.exe", "reseen.exe")]
    windows = [app[-1], *(p for p in app[-1].children(recursive=True)
                          if p.name().lower() == app[-1].name().lower())] if app else []
    return service, windows


def used(processes):
    cpu = memory = 0
    for process in processes:
        try:
            cpu += sum(process.cpu_times()[:2])
            memory += process.memory_info().rss
        except psutil.Error:
            pass
    return round(cpu, 1), round(memory / 2 ** 20)


def sample():
    row = dict.fromkeys(FIELDS, "")
    row.update(time=datetime.now().isoformat(timespec="seconds"), idle_s=idle_seconds(),
               computer_cpu=psutil.cpu_percent())
    service, windows = programs()
    row["running"] = int(bool(service))
    if service:
        row["service_cpu_s"], row["service_mb"] = used([service])
        row["window_cpu_s"], row["window_mb"] = used(windows)
    battery = psutil.sensors_battery()
    if battery:
        row["battery"], row["plugged"] = round(battery.percent), int(bool(battery.power_plugged))
    try:
        connection = vault.connect(f"file:{(DATA / 'reseen.db').as_posix()}?mode=ro", uri=True)
        row["captures"] = connection.execute("SELECT count(*) FROM captures").fetchone()[0]
        connection.close()
    except (vault.sqlite3.Error, vault.Locked):
        pass
    row["pictures_mb"] = round(sum(f.stat().st_size for f in (DATA / "captures").rglob("*") if f.is_file()) / 1e6, 2)
    row["database_mb"] = round(sum(f.stat().st_size for f in DATA.glob("reseen.db*")) / 1e6, 2)
    return row


def record(hours):
    folder = ROOT / "data" / "measures"
    folder.mkdir(parents=True, exist_ok=True)
    end = time.time() + hours * 3600
    while time.time() < end:
        path = folder / f"{datetime.now():%Y-%m-%d}.csv"
        new = not path.exists()
        try:
            row = sample()
            with path.open("a", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, FIELDS)
                if new:
                    writer.writeheader()
                writer.writerow(row)
        except (OSError, psutil.Error):
            pass   # The next minute tries again.
        time.sleep(60)


def report(path):
    rows = list(csv.DictReader(path.open(encoding="utf-8")))
    number = lambda row, key: float(row[key]) if row[key] else 0.0
    spent = {"in use": [0, 0, 0], "at rest": [0, 0, 0]}
    charge = [0, 0]
    for a, b in zip(rows, rows[1:]):
        seconds = (datetime.fromisoformat(b["time"]) - datetime.fromisoformat(a["time"])).total_seconds()
        service, window = (number(b, k) - number(a, k) for k in ("service_cpu_s", "window_cpu_s"))
        if a["running"] != "1" or b["running"] != "1" or not 0 < seconds < 180 or service < 0:
            continue   # The computer slept or Reseen was restarted.
        total = spent["in use" if number(b, "idle_s") < 60 else "at rest"]
        for index, value in enumerate((seconds, service, max(window, 0))):
            total[index] += value
        if a["plugged"] == b["plugged"] == "0":
            charge[0] += seconds
            charge[1] += number(a, "battery") - number(b, "battery")
    print(f"{path.name}: {len(rows)} minutes recorded")
    for name, (seconds, service, window) in spent.items():
        if seconds:
            print(f"  {name}: {seconds / 3600:.1f} h, service {service / seconds:.2f} core, windows {window / seconds:.2f} core")
    alive = [r for r in rows if r["running"] == "1"]
    if alive:
        memory = sorted(number(r, "service_mb") + number(r, "window_mb") for r in alive)
        print(f"  memory: {memory[len(memory) // 2]:.0f} MB in the middle, {memory[-1]:.0f} MB at most")
        for key, name in (("captures", "captures"), ("pictures_mb", "MB of pictures"), ("database_mb", "MB of database")):
            print(f"  {number(alive[-1], key) - number(alive[0], key):+.1f} {name}")
    if charge[0]:
        print(f"  on battery: {charge[0] / 3600:.1f} h, {charge[1] / charge[0] * 3600:.1f} % an hour for the whole computer")


if __name__ == "__main__":
    action, value = (sys.argv[1:] + ["", ""])[:2]
    if action == "record":
        record(float(value or 24))
    elif action == "report":
        report(Path(value) if value else max((ROOT / "data" / "measures").glob("*.csv")))
    else:
        print(__doc__)
