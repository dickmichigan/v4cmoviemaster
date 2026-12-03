"""Everything that depends on the operating system, in one place.

The app is built and shipped for Windows, but nothing in it should *break* elsewhere: each helper
here does the native thing on Windows and a sensible equivalent on Linux (and macOS where it's
free), so a future port only has to fill in or adjust this module and ``taskbar.py``.

* identity:     ``set_app_identity()``   Windows AppUserModelID / Linux desktop-file name, so the
                taskbar or dock groups the window with the app and can show its progress.
* files:        ``open_path()``           open a folder or file in the system's file manager.
* tools:        ``exe_name()``, ``exe_filter()``, ``can_auto_install()``, ``install_hint()``:
                the one-click ffmpeg / Tesseract downloads fetch Windows builds, so elsewhere the
                app points to the system package manager instead.
* fonts:        ``ui_font_families()``    Segoe UI on Windows, the usual sans fonts on Linux.

Taskbar progress and the "finished" flash live in ``taskbar.py`` (Windows ITaskbarList3 and
FlashWindowEx; the freedesktop / Unity launcher API on Linux docks).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys

IS_WINDOWS = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"
IS_LINUX = sys.platform.startswith("linux")

APP_ID = "V4C.MovieMaster"              # Windows AppUserModelID (a dev build adds ".Dev", see app_id)
DESKTOP_ID = "v4cmoviemaster"           # Linux: the .desktop file name (without .desktop)


# ---------------------------------------------------------------- identity
def app_id() -> str:
    """The Windows AppUserModelID: a dev build has its own, so Windows doesn't group it with (and give
    it the colour icon of) an installed release in the taskbar. The installer's shortcuts carry the
    same id (build.py passes it on)."""
    try:
        from .icon import is_dev
        if is_dev():
            return APP_ID + ".Dev"
    except Exception:
        pass
    return APP_ID


def set_app_identity(app=None) -> None:
    """Group the window under the app's own taskbar / dock entry. Call before the main window
    shows (Windows) / with the QApplication (Linux)."""
    if IS_WINDOWS:
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id())
        except Exception:
            pass
    elif app is not None:
        try:
            app.setDesktopFileName(DESKTOP_ID)     # Wayland app id / X11 WM_CLASS hint for docks
        except Exception:
            pass


def launcher_uri() -> str:
    """How Linux docks name the app in the launcher API (``application://<id>.desktop``)."""
    return f"application://{DESKTOP_ID}.desktop"


# ---------------------------------------------------------------- files
def open_path(path) -> None:
    """Open a folder (or file) in the system's file manager / default app."""
    path = str(path)
    if IS_WINDOWS:
        try:
            os.startfile(path)  # type: ignore[attr-defined]
            return
        except OSError:
            pass
    try:
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        if QDesktopServices.openUrl(QUrl.fromLocalFile(path)):
            return
    except Exception:
        pass
    opener = "open" if IS_MAC else "xdg-open"
    if shutil.which(opener):
        subprocess.Popen([opener, path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# ---------------------------------------------------------------- tools
def exe_name(name: str) -> str:
    """``ffmpeg`` -> ``ffmpeg.exe`` on Windows, unchanged elsewhere."""
    return name + ".exe" if IS_WINDOWS and not name.lower().endswith(".exe") else name


def exe_filter() -> str:
    """File-dialog filter for picking a program."""
    return "Executables (*.exe);;All files (*)" if IS_WINDOWS else "All files (*)"


def can_auto_install() -> bool:
    """The one-click ffmpeg / Tesseract installers download Windows builds."""
    return IS_WINDOWS


_PACKAGES = {           # tool -> (apt, dnf, pacman, brew) package names
    "ffmpeg": ("ffmpeg", "ffmpeg", "ffmpeg", "ffmpeg"),
    "tesseract": ("tesseract-ocr", "tesseract", "tesseract", "tesseract"),
}


def install_hint(tool: str) -> str:
    """How to install ``tool`` ("ffmpeg" / "tesseract") with this system's package manager."""
    apt, dnf, pacman, brew = _PACKAGES.get(tool, (tool,) * 4)
    if IS_MAC:
        return f"Install it with Homebrew:  brew install {brew}"
    for mgr, cmd in (("apt", f"sudo apt install {apt}"), ("dnf", f"sudo dnf install {dnf}"),
                     ("pacman", f"sudo pacman -S {pacman}"), ("zypper", f"sudo zypper install {apt}")):
        if shutil.which(mgr):
            return f"Install it with your package manager:  {cmd}"
    return f"Install {tool} with your system's package manager, then restart the app."


# ---------------------------------------------------------------- fonts
def ui_font_families() -> list[str]:
    """The UI font, then fallbacks (Qt picks the first one installed)."""
    if IS_WINDOWS:
        return ["Segoe UI"]
    if IS_MAC:
        return [".AppleSystemUIFont", "Helvetica Neue"]
    return ["Segoe UI", "Inter", "Noto Sans", "Cantarell", "Ubuntu", "DejaVu Sans"]

