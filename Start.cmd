@echo off
setlocal
cd /d "%~dp0" || goto failed
title Universal Video Downloader
if exist ".venv\Scripts\python.exe" goto check
echo Setting up Universal Video Downloader...
py -3 -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>&1
if errorlevel 1 goto usepython
py -3 -m venv .venv
if errorlevel 1 goto failed
goto install

:usepython
python -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>&1
if errorlevel 1 goto needpython
python -m venv .venv
if errorlevel 1 goto failed
goto install

:check
if not exist ".venv\Scripts\deno.exe" goto install
".venv\Scripts\python.exe" -c "import yt_dlp, imageio_ffmpeg, yt_dlp_ejs" >nul 2>&1
if not errorlevel 1 goto run

:install
echo Installing required tools. This needs internet access on the first run.
".venv\Scripts\python.exe" -m pip install --upgrade -r requirements.txt
if errorlevel 1 goto failed

:run
set "PATH=%CD%\.venv\Scripts;%PATH%"
set "HOST=127.0.0.1"
if not defined PORT set "PORT=0"
echo Keep this window open while downloading. Press Ctrl+C to stop.
".venv\Scripts\python.exe" server.py --open
if errorlevel 1 goto failed
exit /b 0

:needpython
echo Please install Python 3.11 or newer from https://www.python.org/downloads/
echo Include the Python launcher or add Python to PATH, then try again.
pause
exit /b 1

:failed
echo Setup or startup failed. Check the message above.
pause
exit /b 1
