@echo off
setlocal EnableExtensions
title HTML to MP4 Converter - Setup

cd /d "%~dp0"
echo ============================================
echo  HTML to MP4 Converter - Local Setup
echo ============================================
echo.

:: Check Python
where python >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python is not installed or not on PATH.
    echo Please install Python 3.10+ from https://www.python.org/
    pause
    exit /b 1
)

:: Create virtual environment
if not exist ".venv\Scripts\python.exe" (
    echo [1/4] Creating local Python virtual environment...
    python -m venv .venv
    if errorlevel 1 (
        echo [ERROR] Failed to create virtual environment.
        pause
        exit /b 1
    )
) else (
    echo [1/4] Virtual environment already exists.
)

:: Install Python dependencies
echo [2/4] Installing Python dependencies...
".venv\Scripts\python.exe" -m pip install --upgrade pip
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
    echo [ERROR] Failed to install Python dependencies.
    pause
    exit /b 1
)

:: Install Playwright Chromium locally inside project folder for offline use
echo [3/4] Installing local Playwright Chromium browser...
set "PLAYWRIGHT_BROWSERS_PATH=%~dp0browsers"
if not exist "browsers" mkdir "browsers"
".venv\Scripts\playwright.exe" install chromium
if errorlevel 1 (
    echo [ERROR] Failed to install Playwright Chromium.
    pause
    exit /b 1
)

:: Configure FFmpeg
echo [4/4] Configuring FFmpeg...
if not exist "ffmpeg" mkdir "ffmpeg"

if exist "ffmpeg\ffmpeg.exe" (
    echo FFmpeg already configured in %~dp0ffmpeg\ffmpeg.exe
    goto :done
)

:: Check if ffmpeg is already on PATH
for /f "delims=" %%i in ('where ffmpeg 2^>nul') do (
    echo Copying FFmpeg from %%i...
    copy /Y "%%i" "ffmpeg\ffmpeg.exe" >nul
    for /f "delims=" %%j in ('where ffprobe 2^>nul') do (
        copy /Y "%%j" "ffmpeg\ffprobe.exe" >nul
    )
    goto :done
)

:: Try installing FFmpeg via winget if available
where winget >nul 2>&1
if not errorlevel 1 (
    echo Installing FFmpeg via winget...
    winget install --id Gyan.FFmpeg -e --accept-source-agreements --accept-package-agreements
    for /f "delims=" %%i in ('powershell -NoProfile -Command "(Get-ChildItem -Path $env:LOCALAPPDATA\Microsoft\WinGet\Packages -Recurse -Filter ffmpeg.exe -ErrorAction SilentlyContinue | Select-Object -First 1).FullName"') do (
        if exist "%%i" (
            copy /Y "%%i" "ffmpeg\ffmpeg.exe" >nul
        )
    )
    for /f "delims=" %%j in ('powershell -NoProfile -Command "(Get-ChildItem -Path $env:LOCALAPPDATA\Microsoft\WinGet\Packages -Recurse -Filter ffprobe.exe -ErrorAction SilentlyContinue | Select-Object -First 1).FullName"') do (
        if exist "%%j" (
            copy /Y "%%j" "ffmpeg\ffprobe.exe" >nul
        )
    )
)

if exist "ffmpeg\ffmpeg.exe" (
    echo FFmpeg configured successfully.
) else (
    echo [WARNING] FFmpeg was not automatically found.
    echo Please place ffmpeg.exe and ffprobe.exe inside: %~dp0ffmpeg\
)

:done
echo.
echo ============================================
echo  Setup complete! Run run.bat to start the app.
echo ============================================
pause
