@echo off
setlocal
title Research assistant - check search keys
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo The Python environment is missing. See README.md for setup.
    pause
    exit /b 1
)
echo Using configured keys. For any missing key, paste it privately or press Enter to skip.
echo This sends one small search per supplied key and does not run the comparison.
".venv\Scripts\python.exe" -X utf8 -u "%~dp0compare_sources.py" --check-keys
set "check_status=%errorlevel%"
pause
exit /b %check_status%
