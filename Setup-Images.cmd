@echo off
cd /d "%~dp0"
call "%~dp0Start-Bot.cmd" --setup-images
if errorlevel 1 (
  echo Image setup failed. Text alerts and core analytics remain available.
  pause
  exit /b 1
)
echo Local signal images are ready. No paid API is required.
pause
