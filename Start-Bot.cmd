@echo off
setlocal
cd /d "%~dp0"
set "SNIPER_PYTHON="
call :sniper_probe "%~dp0.venv\Scripts\python.exe"
call :sniper_probe "%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
for /f "delims=" %%P in ('where python 2^>nul') do call :sniper_probe "%%P"
if not defined SNIPER_PYTHON (
  echo A Python 3.11+ runtime and the bundled project timezone file are required.
  echo Check the extracted project files. Pillow enables signal images.
  if /i not "%~1"=="--check" pause
  exit /b 1
)
if /i "%~1"=="--check" (
  "%SNIPER_PYTHON%" -c "import sys; from localbot.signal_presentation import display_zone,pillow_image_status; print('SNIPER runtime ready: Python '+sys.version.split()[0]); print('Timezone: '+str(display_zone('Africa/Casablanca'))); print('Signal image status: '+pillow_image_status())"
  exit /b
)
if /i "%~1"=="--setup-images" (
  "%SNIPER_PYTHON%" -m pip install --only-binary=:all: -r requirements-images.txt
  exit /b
)
"%SNIPER_PYTHON%" -m localbot
if errorlevel 1 (
  echo The local bot could not start. Read the error above.
  pause
  exit /b 1
)
goto :eof

:sniper_probe
if defined SNIPER_PYTHON exit /b 0
set "SNIPER_CANDIDATE=%~1"
if not "%SNIPER_CANDIDATE:\Microsoft\WindowsApps\=%"=="%SNIPER_CANDIDATE%" exit /b 0
if not exist "%SNIPER_CANDIDATE%" exit /b 0
"%SNIPER_CANDIDATE%" -c "import sys; from localbot.signal_presentation import display_zone; assert sys.version_info >= (3,11); display_zone('Africa/Casablanca')" >nul 2>&1
if errorlevel 1 exit /b 0
set "SNIPER_PYTHON=%SNIPER_CANDIDATE%"
exit /b 0
