@echo off
setlocal
set "RTC_RESTART_WEB_ROOT="
if /i "%~1"=="/restart-source" set "RTC_RESTART_WEB_ROOT=%~dp0"
title Stop Real-time Caption Web
echo Stopping the web backend on port 8765...
echo.
powershell.exe -NoLogo -NoProfile -Command ^
    "$ErrorActionPreference = 'Stop'; try {" ^
    "$listeners = @(Get-NetTCPConnection -State Listen | Where-Object { $_.LocalPort -eq 8765 } | Select-Object -ExpandProperty OwningProcess -Unique);" ^
    "if ($listeners.Count -eq 0) { Write-Host 'The web backend is already stopped.'; exit 0 };" ^
    "if ($env:RTC_RESTART_WEB_ROOT -and $listeners.Count -ne 1) { throw 'More than one process is listening on port 8765.' };" ^
    "foreach ($backendId in $listeners) {" ^
    "  $process = Get-CimInstance Win32_Process -Filter ('ProcessId = ' + $backendId); if (-not $process) { continue };" ^
    "  if ($env:RTC_RESTART_WEB_ROOT) {" ^
    "    $script = Join-Path $env:RTC_RESTART_WEB_ROOT 'web_main.py';" ^
    "    if ($process.CommandLine -notmatch ([regex]::Escape($script) + '\b') -or $process.CommandLine -notmatch '(?:^|\s)--serve(?:\s|$)') { throw 'Port 8765 is not running the backend from this folder.' };" ^
    "    $python = Join-Path $env:RTC_RESTART_WEB_ROOT '.venv\Scripts\python.exe';" ^
    "    & $python -c 'import json, sys, urllib.request; from pathlib import Path; from caption.paths import DATA_DIR; health = json.load(urllib.request.urlopen(sys.argv[1], timeout=3)); sys.exit(0 if health.get(''app'') == ''real-time-caption-web'' and Path(health[''data_dir'']).resolve() == DATA_DIR else 1)' 'http://127.0.0.1:8765/api/health';" ^
    "    if ($LASTEXITCODE -ne 0) { throw 'Port 8765 is not serving the data folder used by this launcher.' };" ^
    "  } elseif ($process.CommandLine -notmatch '(?i)web_main\.py\b' -and $process.Name -notmatch '(?i)^RealTimeCaptionWeb.*\.exe$') {" ^
    "    throw ('Port 8765 belongs to another or unrecognized app (PID ' + $backendId + ').');" ^
    "  };" ^
    "  $backend = Get-Process -Id $backendId -ErrorAction SilentlyContinue; if (-not $backend) { continue };" ^
    "  Stop-Process -InputObject $backend -ErrorAction Stop;" ^
    "  if (-not $backend.WaitForExit(10000)) { throw 'Timed out waiting for the backend to stop.' };" ^
    "  Write-Host ('Stopped web backend (PID ' + $backendId + ').');" ^
    "}; exit 0 } catch { Write-Host ('Could not stop backend: ' + $_.Exception.Message) -ForegroundColor Red; exit 1 }"
set "STOP_RESULT=%ERRORLEVEL%"
echo.
if not defined RTC_RESTART_WEB_ROOT pause
exit /b %STOP_RESULT%
