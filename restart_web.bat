@echo off
setlocal
cd /d "%~dp0"
title Restart Real-time Caption Web

if not exist ".venv\Scripts\python.exe" goto :setup_needed
if not exist "web\dist\index.html" goto :setup_needed
".venv\Scripts\python.exe" -c "import fastapi, uvicorn, multipart; from caption import defaults; defaults.check()"
if errorlevel 1 goto :failed

call "%~dp0stop_web.bat" /restart-source
if errorlevel 1 goto :failed
".venv\Scripts\python.exe" web_main.py --ensure
if errorlevel 1 goto :failed

echo Backend restarted. Refresh the existing app tab. Chrome stays open.
pause
exit /b 0

:setup_needed
echo Web setup is missing. Run setup_web.bat first.
pause
exit /b 1

:failed
echo Could not restart the web backend. See the error above.
pause
exit /b 1
