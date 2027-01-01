@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
echo Installing Reseen...

where node >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Install Node.js 22.12 or newer, then run this file again.
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    where python >nul 2>&1
    if errorlevel 1 (
        echo [ERROR] Install Python 3.11 or 3.12 from python.org, then run this file again.
        exit /b 1
    )
    python -c "import sys; assert (3,11) <= sys.version_info[:2] < (3,13), 'Python 3.11 or 3.12 required'"
    if errorlevel 1 exit /b 1
    python -m venv .venv
    if errorlevel 1 exit /b 1
)
.venv\Scripts\python.exe -c "import sys; assert (3,11) <= sys.version_info[:2] < (3,13), 'Python 3.11 or 3.12 required'"
if errorlevel 1 exit /b 1
echo Installing Python packages into .venv...
.venv\Scripts\python.exe -m pip install -r daemon\requirements.lock.txt
if errorlevel 1 exit /b 1

echo Downloading the pinned offline search model...
.venv\Scripts\python.exe daemon\download_embedding_model.py
if errorlevel 1 (
    echo [WARN] Semantic model download failed. Text search will still work. Retry with .venv\Scripts\python.exe daemon\download_embedding_model.py
)

echo Installing Electron packages from the lockfile...
pushd ui
call npm ci
if errorlevel 1 (
    popd
    exit /b 1
)
rem Electron no longer downloads its program when the package is installed.
call npx --no-install install-electron
if errorlevel 1 (
    popd
    exit /b 1
)
popd

echo Screenshot text uses the OCR built into Windows. Tesseract is an optional fallback:
echo        winget install --id UB-Mannheim.TesseractOCR -e

echo Checking installed dependencies...
.venv\Scripts\python.exe daemon\check_deps.py
echo Installation finished. Run start.bat to launch Reseen.
endlocal
