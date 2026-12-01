@echo off
REM Builds dist\V4CMovieMaster\V4CMovieMaster.exe with ffmpeg + ffprobe bundled,
REM plus dist\V4CMovieMaster-<version>-win64.zip ready to share.
REM Requires Python 3.10+ on PATH and an internet connection (for ffmpeg).
REM   build.bat --no-ffmpeg   skips bundling ffmpeg (the app offers to download it instead)
setlocal
cd /d "%~dp0"

if not exist .venv (
    python -m venv .venv || goto :error
)
call .venv\Scripts\activate.bat || goto :error
python -m pip install --upgrade pip >nul
python -m pip install -r requirements.txt pyinstaller || goto :error

python build.py %* || goto :error
goto :eof

:error
echo Build failed.
exit /b 1
