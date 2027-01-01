# Contributing to Reseen

The most useful report is one thing you expected to find and did not. Say what was on screen, what was allowed to be recorded, what you searched for and what you expected. Use invented content in reports, pictures and tests. Report a security problem [privately](SECURITY.md#reporting-a-vulnerability).

See the [roadmap](docs/roadmap.md) for what comes next and what will stay out, and the [architecture](docs/architecture.md) for how the parts fit.

Every change must keep Reseen independent: no account, usage tracking, hosted service or paid part. If a feature uses the network, say where it connects, when and why, and check that the rest works when the person declines.

## Set up Windows

Use Python 3.11 or 3.12 and Node.js 22.12 or newer on Windows 11. Run `.\install.bat` in the repository root. It creates a virtual environment and installs the pinned Python dependencies, the text model and the Electron application. To check an installation, run `.\.venv\Scripts\python.exe daemon\check_deps.py`.

## Try it on an invented day

Close running instances of the app first. In a new PowerShell window, use a fresh directory for each run. These commands create synthetic screens locally and open the desktop app with screen capture off.

```powershell
$demo = Join-Path $env:TEMP ("reseen-" + [guid]::NewGuid())
.\.venv\Scripts\python.exe tests\demo_data.py $demo
if ($LASTEXITCODE -ne 0) { throw "Demo preparation failed" }
$env:RESEEN_DATA = $demo
.\start.bat
```

Try searching for `Lumen` and inspect the adjacent moments. Exit the app from the tray and close that PowerShell window before returning to your usual profile. The demo files remain in the temporary directory.

The pictures of the guides come from that day. Take them again after a change of the interface, from the root of the repository:

```powershell
.\ui\node_modules\electron\dist\electron.exe tests\screenshots.cjs $demo docs\images en
```

## Verify a change

Run these commands from the repository root in a fresh shell with no personal profile overrides. Some tests start a loopback service. Close the desktop app to free its port.

```powershell
node --test ui/tests/*.test.js browser-extension/tests/*.test.js
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe tests\smoke_runtime.py
```

The runtime smoke test uses temporary data and disables capture and visual search. Point `RESEEN_DAEMON_EXE` at a built daemon to check the packaged API. Only set `RESEEN_TEST_DOWNLOAD=1` when you intend to start and cancel a real visual model download for the optional connection check.

Check the skip reasons. Windows OCR, the optional visual model and other local integrations depend on the machine. Browser tests use simulated pages. For extension changes, also reload the unpacked extension and test an allowed and a denied site in a temporary browser profile.

## Where to make changes

| Area | Source | Useful tests |
| --- | --- | --- |
| Screen changes and video sampling | `daemon/capture.py`, `daemon/main.py` | `tests/test_scenes.py` |
| Retrieval and file passages | `daemon/find.py`, `daemon/document_passages.py`, `daemon/connectors/` | `tests/test_document_passages.py` |
| Screen image search | `daemon/visual_search.py` | `tests/test_visual_search.py` |
| Desktop UI | `ui/main.js`, `ui/src/` | `ui/tests/` |
| Browser | `browser-extension/` | `browser-extension/tests/` |
| Agent permissions | `api/`, `mcp/` | `tests/test_access.py`, `tests/test_any_agent.py` |

Use English for source strings, public documentation and new tests. Add French translations in `ui/src/js/locales/fr.js`, `daemon/i18n.py` or `browser-extension/i18n.js` as appropriate. Preserve placeholders. Include a regression test with a reproducible input, the expected source and a case that must stay private. Keep personal profiles, model downloads, tokens, logs and installer binaries out of commits.

## Build and release

Run `.\build.bat` after setup. It requires the text model, builds the background service and agent tools with PyInstaller and generates a Windows installer in `ui/dist/`. To check a new machine with Windows Sandbox enabled, run `.\tests\clean_install\run.ps1`. Record the Windows version, installed OCR languages, test skips and signing status with release notes. The same build produces a separate extension ZIP and SHA256SUMS.txt. Extract the ZIP before loading the extension as explained in the [README](README.md#browser-extension).

Edit `ui/assets/mark.svg` and regenerate the shared logo assets with `node ui/assets/make_icon.js` after installing the UI development dependencies. Keep the existing application ID, data directory and CLI names stable across upgrades.
