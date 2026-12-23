@echo off
setlocal EnableExtensions
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo Virtual environment not found. Please run setup.bat first.
    pause
    exit /b 1
)

set "PLAYWRIGHT_BROWSERS_PATH=%~dp0browsers"
if exist "%~dp0ffmpeg" set "PATH=%~dp0ffmpeg;%PATH%"

start "" ".venv\Scripts\pythonw.exe" "%~dp0main.py"
