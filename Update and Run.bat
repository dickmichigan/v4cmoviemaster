@echo off
REM Pulls the latest version from GitHub, refreshes dependencies, and starts the app.
REM Double-click this whenever you want to test the newest build.
setlocal
cd /d "%~dp0"
title V4C Movie Master - update

where git >nul 2>&1
if errorlevel 1 (
    echo Git isn't installed. Run "Setup V4C Movie Master.bat" again, or install Git from https://git-scm.com
    pause
    exit /b 1
)

echo Pulling the latest version...
git pull --ff-only
if errorlevel 1 (
    echo.
    echo Couldn't pull the update ^(no internet, or files in this folder were edited^).
    echo Starting the version you already have.
    echo.
    timeout /t 5 >nul
)

call :findpython
if errorlevel 1 (
    echo Python 3.10 or newer wasn't found. Install it from https://www.python.org/downloads/
    echo and tick "Add python.exe to PATH" during setup.
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo Creating the Python environment ^(first run only, takes a minute^)...
    %PY% -m venv .venv
    if errorlevel 1 goto :fail
)

echo Checking dependencies...
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q -r requirements.txt
if errorlevel 1 goto :fail

for /f "delims=" %%V in ('git log -1 --format^="%%h - %%s"') do echo Starting version %%V
start "" ".venv\Scripts\pythonw.exe" app.py %*
exit /b 0

:findpython
py -3 -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1
if not errorlevel 1 (
    set "PY=py -3"
    exit /b 0
)
python -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1
if not errorlevel 1 (
    set "PY=python"
    exit /b 0
)
exit /b 1

:fail
echo.
echo Something went wrong - see the messages above.
pause
exit /b 1
