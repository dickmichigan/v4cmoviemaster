# Linux packaging (for a future port)

The app runs on Linux as-is (`python app.py`); these files are what a package or install script
needs so the desktop integrates it properly.

* `v4cmoviemaster.desktop` -> `~/.local/share/applications/` (or `/usr/share/applications/`).
  Its name must stay `v4cmoviemaster.desktop` (`moviemaster/desktop.py: DESKTOP_ID`): docks and
  panels (KDE Plasma, Ubuntu Dock, Dash to Dock, Plank) match the running window to it, and only
  then show the taskbar progress bar and the "finished" highlight the app sends over D-Bus.
* The icon: `moviemaster/assets/icon.png` -> `~/.local/share/icons/hicolor/256x256/apps/v4cmoviemaster.png`.
* `Exec=` assumes the PyInstaller build (`python build.py`) is on the PATH as `V4CMovieMaster`;
  point it at `python3 /path/to/app.py` for a source install.

Everything OS-specific in the code lives in `moviemaster/desktop.py` and `moviemaster/taskbar.py`.
ffmpeg and Tesseract come from the system's package manager on Linux (the app's one-click
installers fetch Windows builds, so off Windows they show the right install command instead).
Saved passwords and keys use Windows DPAPI on Windows and the app's own encryption elsewhere.
