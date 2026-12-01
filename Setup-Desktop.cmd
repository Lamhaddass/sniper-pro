@echo off
setlocal
cd /d "%~dp0desktop"
call npm ci --no-fund
if errorlevel 1 goto failed
node node_modules\electron\install.js
if errorlevel 1 goto failed
echo Desktop runtime is ready. Start the local bot, then use Open Quotex Workspace.
pause
exit /b 0
:failed
echo Desktop setup failed. The local CSV bot still works with Python.
echo Source setup needs Node.js 22.12 or later and an internet connection.
pause
exit /b 1
