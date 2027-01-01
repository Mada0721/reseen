@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo.
echo  =========================================
echo    Reseen -- Build
echo  =========================================
echo.

rem Verify tools

if not exist ".venv\Scripts\python.exe" ( echo [ERROR] Run install.bat first. & exit /b 1 )
if not exist "ui\assets\models\all-MiniLM-L6-v2\onnx\model.onnx" (
    echo [ERROR] Offline search model missing. Run install.bat first.
    exit /b 1
)

node --version >nul 2>&1
if errorlevel 1 ( echo [ERROR] Node.js not found. & exit /b 1 )

.venv\Scripts\python.exe -c "import PyInstaller" >nul 2>&1
if errorlevel 1 (
    echo [INFO] Installing PyInstaller...
    .venv\Scripts\python.exe -m pip install -r daemon\build-requirements.lock.txt
    if errorlevel 1 exit /b 1
)

rem Step 1: Build Python daemon with PyInstaller

echo.
echo [1/4] Building Python daemon (PyInstaller)...

if not exist dist mkdir dist

.venv\Scripts\python.exe -m PyInstaller ^
    --onefile ^
    --additional-hooks-dir=packaging ^
    --name reseen-daemon ^
    --distpath dist ^
    --workpath build\pyinstaller-work ^
    --specpath build ^
    --paths mcp ^
    --hidden-import=reseen_tools ^
    --hidden-import=uvicorn ^
    --hidden-import=uvicorn.logging ^
    --hidden-import=uvicorn.loops ^
    --hidden-import=uvicorn.loops.auto ^
    --hidden-import=uvicorn.protocols ^
    --hidden-import=uvicorn.protocols.http ^
    --hidden-import=uvicorn.protocols.http.auto ^
    --hidden-import=uvicorn.protocols.websockets ^
    --hidden-import=uvicorn.protocols.websockets.auto ^
    --hidden-import=uvicorn.lifespan ^
    --hidden-import=uvicorn.lifespan.on ^
    --hidden-import=fastapi ^
    --hidden-import=sqlite3 ^
    --hidden-import=win32api ^
    --hidden-import=win32con ^
    --hidden-import=win32gui ^
    --hidden-import=win32process ^
    --hidden-import=PIL ^
    --hidden-import=pytesseract ^
    --hidden-import=winrt.windows.media.ocr ^
    --hidden-import=winrt.windows.graphics.imaging ^
    --hidden-import=winrt.windows.storage.streams ^
    --hidden-import=winrt.windows.globalization ^
    --hidden-import=winrt.windows.foundation ^
    --hidden-import=winrt.windows.foundation.collections ^
    --hidden-import=pyperclip ^
    --hidden-import=psutil ^
    --hidden-import=schedule ^
    --hidden-import=pydantic ^
    --exclude-module=torch ^
    --exclude-module=transformers ^
    --exclude-module=sentence_transformers ^
    --exclude-module=sklearn ^
    --exclude-module=sympy ^
    --exclude-module=networkx ^
    --exclude-module=huggingface_hub ^
    daemon\main.py

if errorlevel 1 (
    echo [ERROR] PyInstaller failed.
    exit /b 1
)
echo [OK] dist\reseen-daemon.exe created

rem Step 2: Build scoped MCP bridge
echo.
echo [2/4] Building MCP bridge...
.venv\Scripts\python.exe -m PyInstaller ^
    --onefile ^
    --additional-hooks-dir=packaging ^
    --name reseen-mcp ^
    --distpath dist ^
    --workpath build\pyinstaller-mcp-work ^
    --specpath build ^
    mcp\server.py
if errorlevel 1 ( echo [ERROR] MCP bridge build failed. & exit /b 1 )
.venv\Scripts\python.exe -m PyInstaller ^
    --onefile ^
    --exclude-module ssl ^
    --exclude-module _ssl ^
    --exclude-module _hashlib ^
    --exclude-module _lzma ^
    --exclude-module _bz2 ^
    --name reseen-cli ^
    --distpath dist ^
    --workpath build\pyinstaller-cli-work ^
    --specpath build ^
    mcp\cli.py
if errorlevel 1 ( echo [ERROR] Command build failed. & exit /b 1 )
.venv\Scripts\python.exe packaging\collect_licenses.py
if errorlevel 1 ( echo [ERROR] A library has no licence text. & exit /b 1 )

rem Step 3: Install Node dependencies

echo.
echo [3/4] Installing Node.js dependencies...
cd ui
set "restoreElectron="
if exist "node_modules\electron\dist\electron.exe" set "restoreElectron=1"
call npm ci
if errorlevel 1 ( echo [ERROR] npm ci failed. & exit /b 1 )

if defined restoreElectron (
    call npx --no-install install-electron
    if errorlevel 1 exit /b 1
)

rem Step 4: Build Electron installer

echo.
echo [4/4] Building Electron installer (electron-builder)...
call npm run build
if errorlevel 1 ( echo [ERROR] electron-builder failed. & exit /b 1 )
cd ..
.venv\Scripts\python.exe packaging\release_files.py
if errorlevel 1 exit /b 1

echo.
echo  =========================================
echo    Build complete!
echo    Installer: ui\dist\Reseen-Setup-*.exe
echo  =========================================
echo.
