@echo off
REM Builds dist\V4CMovieMaster\V4CMovieMaster.exe
REM Requires Python 3.10+ on PATH.
setlocal
cd /d "%~dp0"

if not exist .venv (
    python -m venv .venv || goto :error
)
call .venv\Scripts\activate.bat || goto :error
python -m pip install --upgrade pip
python -m pip install -r requirements.txt pyinstaller || goto :error

pyinstaller --noconfirm --clean --windowed --name V4CMovieMaster --collect-all av app.py || goto :error

REM Bundle ffmpeg if ffmpeg.exe / ffprobe.exe sit next to this script.
if exist ffmpeg.exe copy /y ffmpeg.exe dist\V4CMovieMaster\ >nul
if exist ffprobe.exe copy /y ffprobe.exe dist\V4CMovieMaster\ >nul
REM Optional: a portable Tesseract-OCR folder for picture subtitles.
if exist tesseract\tesseract.exe xcopy /e /i /y /q tesseract dist\V4CMovieMaster\tesseract >nul

echo.
echo Build complete: dist\V4CMovieMaster\V4CMovieMaster.exe
if not exist dist\V4CMovieMaster\ffmpeg.exe echo NOTE: put ffmpeg.exe and ffprobe.exe next to the .exe, or on PATH.
goto :eof

:error
echo Build failed.
exit /b 1
