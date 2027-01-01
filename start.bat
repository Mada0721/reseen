@echo off
cd /d "%~dp0"
set "APP=ui\node_modules\electron\dist\electron.exe"
if not exist "%APP%" call install.bat
if not exist "%APP%" ( echo [ERROR] The installation did not finish. & pause & exit /b 1 )
rem The program itself, and not npm: no console stays open. If Reseen already runs, its window comes forward.
start "" "%APP%" "%~dp0ui"
