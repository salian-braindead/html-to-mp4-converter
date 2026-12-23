@echo off
setlocal EnableExtensions
title HTML to MP4 Converter - Build Standalone Executable

cd /d "%~dp0"
echo ============================================
echo  Building Standalone Windows Executable
echo ============================================
echo.

if not exist ".venv\Scripts\python.exe" (
    echo [ERROR] Virtual environment not found. Run setup.bat first.
    pause
    exit /b 1
)

if not exist "browsers" (
    echo [ERROR] Local Chromium browser folder not found. Run setup.bat first.
    pause
    exit /b 1
)

if not exist "ffmpeg\ffmpeg.exe" (
    echo [ERROR] ffmpeg\ffmpeg.exe not found. Run setup.bat first.
    pause
    exit /b 1
)

set "PLAYWRIGHT_BROWSERS_PATH=%~dp0browsers"

echo Running PyInstaller...
".venv\Scripts\pyinstaller.exe" ^
    --noconfirm ^
    --clean ^
    --windowed ^
    --onedir ^
    --name "HTML2MP4Converter" ^
    --collect-all playwright ^
    --add-data "ffmpeg;ffmpeg" ^
    --add-data "browsers;browsers" ^
    "main.py"

if errorlevel 1 (
    echo [ERROR] PyInstaller build failed.
    pause
    exit /b 1
)

echo.
echo ============================================
echo  Build complete!
echo  Executable: %~dp0dist\HTML2MP4Converter\HTML2MP4Converter.exe
echo ============================================
pause
