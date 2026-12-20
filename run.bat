@echo off
setlocal
rem Always run from the project folder, even when started from elsewhere
cd /d "%~dp0"
if not exist "venv\Scripts\python.exe" (
    echo Creating virtual environment in venv\ ...
    python -m venv venv
    if errorlevel 1 goto fail
)
rem Install only on first run or when requirements.txt has changed
fc /b requirements.txt venv\requirements.installed >nul 2>&1
if errorlevel 1 (
    echo Installing dependencies ^(first run or requirements changed^) ...
    "venv\Scripts\python.exe" -m pip install -r requirements.txt
    if errorlevel 1 goto fail
    copy /y requirements.txt venv\requirements.installed >nul
)
rem --reload restarts the server by itself when a file in backend\ changes
"venv\Scripts\python.exe" -m uvicorn backend.main:app --host 127.0.0.1 --port 8000 --reload --reload-dir backend
pause
exit /b 0

:fail
echo.
echo Setup failed - see the messages above.
pause
exit /b 1
