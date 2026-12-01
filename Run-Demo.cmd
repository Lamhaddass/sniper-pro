@echo off
setlocal
cd /d "%~dp0"
set "DEMO_RUN=%RANDOM%-%RANDOM%"
python --version >nul 2>&1
if errorlevel 1 (
  echo Python 3.11 or later is required. Install Python and enable Add to PATH.
  pause
  exit /b 1
)
python -m unittest discover -s tests -v
if errorlevel 1 goto failed
python -m sniper sample --out "data/demo-%DEMO_RUN%.csv" --seed 42
if errorlevel 1 goto failed
python -m sniper research --csv "data/demo-%DEMO_RUN%.csv" --kind synthetic --source "Synthetic generator v1, seed 42. NOT market data." --out "reports/demo-%DEMO_RUN%"
if errorlevel 1 goto failed
start "" "%~dp0reports\demo-%DEMO_RUN%\report.html"
echo Offline demo finished. No broker connection or orders.
pause
exit /b 0
:failed
echo Demo stopped. Read the error above; no broker connection was attempted.
pause
exit /b 1
