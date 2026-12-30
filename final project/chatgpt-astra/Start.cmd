@echo off
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
  if not defined HF_HOME set "HF_HOME=%~dp0.venv\huggingface"
  ".venv\Scripts\python.exe" app.py
) else (
  python app.py
)
if errorlevel 1 pause
