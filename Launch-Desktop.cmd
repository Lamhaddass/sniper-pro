@echo off
setlocal
cd /d "%~dp0"

set "ELECTRON_EXE=%~dp0desktop\node_modules\electron\dist\electron.exe"
if not exist "%ELECTRON_EXE%" (
  echo Electron runtime missing.
  pause
  exit /b 1
)

:: Check if port 8765 is listening
netstat -ano | findstr /R /C:":8765 .*LISTENING" >nul 2>&1
if errorlevel 1 (
  echo Starting local backend on port 8765...
  start "QUOTEX AI SNIPER PRO Backend" /min cmd /c "Start-Bot.cmd"
  timeout /t 3 /nobreak >nul
)

start "" "%ELECTRON_EXE%" "%~dp0desktop" --bot-origin=http://127.0.0.1:8765 "--workspace-data=%~dp0runtime\localbot\workspace"
exit /b 0
