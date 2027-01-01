"""Local daemon/API smoke test with capture and connectors disabled.

Run from the repository root with: .venv/Scripts/python.exe tests/smoke_runtime.py
"""
import json
import os
import secrets
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
# Parallel checkouts can each test on their own port.
PORT = int(os.environ.get("RESEEN_TEST_PORT", "47891"))
BASE = f"http://127.0.0.1:{PORT}"


def cache_policy(path, token):
    req = urllib.request.Request(BASE + path, headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=3) as response:
        return response.headers["Cache-Control"]


def request(path, token=None, method="GET", body=None):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    if body is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(BASE + path, headers=headers, method=method,
                                 data=None if body is None else json.dumps(body).encode())
    try:
        with urllib.request.urlopen(req, timeout=3) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as exc:
        return exc.code, json.load(exc)


def main():
    with tempfile.TemporaryDirectory(dir=ROOT / "tests", prefix="tmp-runtime-",
                                     ignore_cleanup_errors=True) as temp:
        data = Path(temp)
        (data / "config.json").write_text(json.dumps({
            "api_port": PORT,
            "capture_enabled": False,
            "visual_search_enabled": False,
            "event_capture_enabled": False,
            "clipboard_enabled": False,
            "connector_file_enabled": False,
        }), encoding="utf-8")
        token = secrets.token_urlsafe(48)
        env = {**os.environ, "RESEEN_DATA": str(data), "HF_HUB_OFFLINE": "1", "RESEEN_LAUNCH": "stdin"}
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        daemon_exe = os.environ.get("RESEEN_DAEMON_EXE")
        command = ([daemon_exe] if daemon_exe else
                   [sys.executable, str(ROOT / "daemon" / "main.py")])
        with (data / "smoke.log").open("w", encoding="utf-8") as log:
            process = subprocess.Popen(
                command,
                cwd=ROOT, env=env, stdin=subprocess.PIPE, stdout=log, stderr=subprocess.STDOUT,
                creationflags=flags,
            )
            process.stdin.write(json.dumps({"key": token}).encode() + b"\n")
            process.stdin.flush()
            try:
                deadline = time.monotonic() + (90 if daemon_exe else 30)
                while time.monotonic() < deadline:
                    if process.poll() is not None:
                        raise RuntimeError(f"Daemon exited with {process.returncode}")
                    try:
                        status, health = request("/health")
                        if status == 200:
                            break
                    except (OSError, TimeoutError):
                        pass
                    time.sleep(0.5)
                else:
                    raise RuntimeError("Daemon health endpoint did not become ready")

                assert health == {"status": "ok", "service": "reseen", "appearance": "light"}
                # A new installation must be able to pair the browser extension at once.
                assert (data / "ingest-token").is_file()
                assert request("/api/status")[0] == 401
                # No other program can read the key of the application.
                assert not (data / "api-token").exists()
                assert not any(token.encode() in file.read_bytes() for file in data.iterdir()
                               if file.is_file() and file.name != "smoke.log")
                status, state = request("/api/status", token)
                assert status == 200 and state["capture_enabled"] is False
                assert cache_policy("/api/status", token) == "no-store"
                assert state["connectors"] == []
                assert request("/api/settings", token)[0] == 200
                assert request("/api/memory", token)[0] == 200
                if os.environ.get("RESEEN_REQUIRE_EMBEDDING") == "1":
                    embedding_deadline = time.monotonic() + 90
                    while time.monotonic() < embedding_deadline:
                        if request("/api/status", token)[1]["embedding_available"]:
                            break
                        time.sleep(1)
                    else:
                        raise RuntimeError("Bundled embedding model did not become available")
                # Exercise the shipped app-only route without saving any pictures.
                query = {"jpeg": "AA==", "exclude_sites": ["youtube.com"], "end_ts": 199}
                assert request("/api/visual/similar", token, "POST", query)[0] == 200
                query["exclude_sites"] = ["https://youtube.com"]
                assert request("/api/visual/similar", token, "POST", query)[0] == 422
                if daemon_exe and os.environ.get("RESEEN_TEST_DOWNLOAD") == "1":
                    # A packaged build can miss a file that secure connections need. Being offline is fine.
                    request("/api/visual/model", token, "POST", {"action": "download"})
                    time.sleep(3)
                    error = request("/api/visual/status", token)[1]["model"]["download"]["error"] or ""
                    request("/api/visual/model", token, "POST", {"action": "cancel"})
                    if "Errno 2]" in error:
                        raise RuntimeError("Secure connections do not work in this build: " + error)
                print("Daemon, local API, auth, settings, memory and connector isolation: OK")
            except Exception:
                log.flush()
                print((data / "smoke.log").read_text(encoding="utf-8", errors="replace")[-3000:],
                      file=sys.stderr)
                raise
            finally:
                process.stdin.close()   # the window is gone: the service must stop by itself
                process.wait(timeout=15)
                if os.name == "nt" and process.poll() is None:
                    subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                                   capture_output=True, check=False)
                elif process.poll() is None:
                    process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)


if __name__ == "__main__":
    main()
