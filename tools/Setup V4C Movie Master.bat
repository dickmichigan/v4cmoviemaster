@echo off
REM One-time setup: puts a "V4C Movie Master" folder on your Desktop that tracks the
REM GitHub repo. Afterwards, double-click "Update and Run.bat" inside it to pull the
REM latest version and start the app.
setlocal
title V4C Movie Master - setup
set "REPO=https://github.com/dickmichigan/v4cmoviemaster.git"
set "BRANCH=claude/windows-movie-conversion-gui-nh8i4a"

REM The real Desktop path (also correct when OneDrive redirects the Desktop).
for /f "usebackq delims=" %%D in (`powershell -NoProfile -Command "[Environment]::GetFolderPath('Desktop')"`) do set "DESK=%%D"
if not defined DESK set "DESK=%USERPROFILE%\Desktop"
set "DEST=%DESK%\V4C Movie Master"

REM ---- Git
where git >nul 2>&1
if errorlevel 1 (
    echo Git isn't installed - installing it with winget...
    winget install --id Git.Git -e --source winget --accept-package-agreements --accept-source-agreements
)
set "PATH=%PATH%;%ProgramFiles%\Git\cmd"
where git >nul 2>&1
if errorlevel 1 (
    echo.
    echo Git still isn't available. Install it from https://git-scm.com/download/win
    echo then run this setup again.
    pause
    exit /b 1
)

REM ---- Python
py -3 -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1
if errorlevel 1 (
    python -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1
    if errorlevel 1 (
        echo Python 3.10+ isn't installed - installing Python 3.12 with winget...
        winget install --id Python.Python.3.12 -e --source winget --accept-package-agreements --accept-source-agreements
    )
)

REM ---- Clone (or reuse an existing checkout)
if exist "%DEST%\.git" (
    echo "%DEST%" is already set up.
) else (
    if exist "%DEST%" (
        echo "%DEST%" already exists but isn't a git checkout. Rename or delete it, then run this again.
        pause
        exit /b 1
    )
    echo Downloading V4C Movie Master to "%DEST%"...
    git clone --branch "%BRANCH%" "%REPO%" "%DEST%"
    if errorlevel 1 (
        echo Download failed - see the messages above.
        pause
        exit /b 1
    )
)

echo.
echo Done. From now on, double-click "Update and Run.bat" in:
echo   %DEST%
echo to get the newest version and start the app.
echo.
call "%DEST%\Update and Run.bat"
