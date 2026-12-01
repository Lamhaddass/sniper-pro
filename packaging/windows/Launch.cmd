@echo off
setlocal
cd /d "%~dp0"
"%~dp0python\python.exe" -B -m localbot --desktop --port 0 --data-dir "%LOCALAPPDATA%\SNIPER PRO Desktop\data" %*
exit /b %ERRORLEVEL%
