@echo off
setlocal
title Research assistant
cd /d "%~dp0"
set HF_HUB_OFFLINE=1
set HF_HUB_DISABLE_TELEMETRY=1
if not exist ".venv\Scripts\python.exe" (
    echo The Python environment is missing. See README.md for setup.
    pause
    exit /b 1
)
".venv\Scripts\python.exe" -u "%~dp0app.py"
if errorlevel 1 pause
