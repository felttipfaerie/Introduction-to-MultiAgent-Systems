@echo off
setlocal
title Research assistant - three-source comparison
cd /d "%~dp0"
set HF_HUB_OFFLINE=1
set HF_HUB_DISABLE_TELEMETRY=1
if not exist ".venv\Scripts\python.exe" (
    echo The Python environment is missing. See README.md for setup.
    pause
    exit /b 1
)
echo Repeating five practice questions with up to 10 papers per source.
echo Using saved or environment keys. Paste any missing keys privately or press Enter for anonymous access.
echo The comparison uses local MiniLM scoring.
".venv\Scripts\python.exe" -X utf8 -u "%~dp0compare_sources.py" --prompt-missing
set "comparison_status=%errorlevel%"
if not "%comparison_status%"=="0" echo The comparison did not finish. Check the message above.
pause
exit /b %comparison_status%
