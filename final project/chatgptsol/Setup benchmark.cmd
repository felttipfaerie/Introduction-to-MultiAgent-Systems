@echo off
setlocal
title Research assistant - model comparison setup
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Set up the Python environment using README.md first.
    goto failed
)
echo This one-time setup installs Ollama if missing and downloads Llama 3.2 3B.
echo Allow around 6 GB of space. No Groq or search keys are needed.
choice /C YN /M "Continue"
if errorlevel 2 exit /b 0
".venv\Scripts\python.exe" -c "import reportlab, pypdf" 2>nul
if errorlevel 1 (
    ".venv\Scripts\python.exe" -m pip install reportlab==5.2.0 pypdf==7.4.2
    if errorlevel 1 goto failed
)
set "OLLAMA_EXE=%LOCALAPPDATA%\Programs\Ollama\ollama.exe"
if not exist "%OLLAMA_EXE%" (
    where ollama.exe >nul 2>nul
    if errorlevel 1 (
        winget install --id Ollama.Ollama --exact --source winget --scope user
        if errorlevel 1 goto failed
    ) else (
        set "OLLAMA_EXE=ollama.exe"
    )
)
powershell.exe -NoProfile -Command "$ErrorActionPreference='Stop'; $url='http://127.0.0.1:11434/api/tags'; try { Invoke-RestMethod $url -TimeoutSec 2 | Out-Null; exit 0 } catch { Start-Process -FilePath $env:OLLAMA_EXE -ArgumentList 'serve' -WindowStyle Hidden }; for ($i=0; $i -lt 30; $i++) { try { Invoke-RestMethod $url -TimeoutSec 2 | Out-Null; exit 0 } catch { Start-Sleep -Seconds 1 } }; exit 1"
if errorlevel 1 goto failed
"%OLLAMA_EXE%" pull llama3.2
if errorlevel 1 goto failed
".venv\Scripts\python.exe" -c "from benchmark import local_model; from providers import Providers, LOCAL_MODEL; local_model(); p=Providers(False, only_model=LOCAL_MODEL); print(p.complete('Summarize this sentence.', {'abstract':'The study measured sleep.'}, 'summary', 1, print)[0][0])"
if errorlevel 1 goto failed
echo Llama 3.2 3B is ready. The browser will open now.
call "%~dp0Start.cmd"
exit /b %errorlevel%
:failed
echo Setup could not finish. Check the message above. See README.md for manual setup.
pause
exit /b 1
