"""Download and set up Tesseract OCR (for picture-based subtitles), and its language files.

* Windows: the UB-Mannheim build (https://github.com/UB-Mannheim/tesseract), installed silently into
  %LOCALAPPDATA%\\V4CMovieMaster\\tesseract. If the installer needs administrator rights, Windows shows
  its usual permission prompt.
* Languages: single ``<lang>.traineddata`` files from the official tessdata_fast set
  (https://github.com/tesseract-ocr/tessdata_fast), downloaded into Tesseract's tessdata folder,
  on request or automatically when a subtitle track needs one.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Callable, Optional

import requests

from .ffmpeg_tools import _NO_WINDOW, Cancelled, local_data_dir

RELEASE_API = "https://api.github.com/repos/UB-Mannheim/tesseract/releases/latest"
FALLBACK_URL = ("https://github.com/UB-Mannheim/tesseract/releases/download/v5.4.0.20240606/"
                "tesseract-ocr-w64-setup-5.4.0.20240606.exe")
INSTALLER_RE = re.compile(r"^tesseract-ocr-w64-setup-[\d.]+\.exe$", re.I)
LANG_URL = "https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/main/{lang}.traineddata"

# Offered in Settings -> "Add OCR languages…" (Tesseract code, name)
COMMON_LANGUAGES = [
    ("eng", "English"), ("spa", "Spanish"), ("fra", "French"), ("deu", "German"), ("ita", "Italian"),
    ("por", "Portuguese"), ("nld", "Dutch"), ("swe", "Swedish"), ("nor", "Norwegian"), ("dan", "Danish"),
    ("fin", "Finnish"), ("pol", "Polish"), ("ces", "Czech"), ("hun", "Hungarian"), ("ron", "Romanian"),
    ("ell", "Greek"), ("tur", "Turkish"), ("rus", "Russian"), ("ukr", "Ukrainian"), ("heb", "Hebrew"),
    ("ara", "Arabic"), ("hin", "Hindi"), ("tha", "Thai"), ("vie", "Vietnamese"), ("ind", "Indonesian"),
    ("jpn", "Japanese"), ("kor", "Korean"), ("chi_sim", "Chinese (Simplified)"),
    ("chi_tra", "Chinese (Traditional)"),
]


class SetupError(RuntimeError):
    pass


def install_dir() -> Path:
    return local_data_dir() / "tesseract"


# ============================================================================ language files
def tessdata_dir(tesseract: str) -> Optional[Path]:
    """Where this Tesseract keeps its language files (asks Tesseract itself)."""
    try:
        r = subprocess.run([tesseract, "--list-langs"], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", creationflags=_NO_WINDOW, timeout=30)
        m = re.search(r'in "(.+?)"', r.stdout + r.stderr)
        if m:
            return Path(m.group(1))
    except (OSError, subprocess.SubprocessError):
        pass
    guess = Path(tesseract).parent / "tessdata"
    return guess if guess.is_dir() else None


def can_add_languages(tesseract: str) -> bool:
    d = tessdata_dir(tesseract)
    return bool(d and d.is_dir() and os.access(d, os.W_OK))


def download_language(tesseract: str, lang: str, log: Callable[[str], None] = print,
                      on_progress: Callable[[float], None] | None = None,
                      cancel: threading.Event | None = None) -> Path:
    d = tessdata_dir(tesseract)
    if not d or not d.is_dir():
        raise SetupError("Couldn't find Tesseract's tessdata folder.")
    if not os.access(d, os.W_OK):
        raise SetupError(f"Tesseract's language folder isn't writable ({d}). Install Tesseract from this app "
                         f"(Settings → General) or run as administrator.")
    target = d / f"{lang}.traineddata"
    tmp = d / f"{lang}.traineddata.part"
    try:
        with requests.get(LANG_URL.format(lang=lang), stream=True, timeout=(20, 120)) as r:
            if r.status_code == 404:
                raise SetupError(f"There's no OCR language file called '{lang}'.")
            r.raise_for_status()
            total = int(r.headers.get("Content-Length") or 0)
            done = 0
            with open(tmp, "wb") as f:
                for chunk in r.iter_content(256 * 1024):
                    if cancel is not None and cancel.is_set():
                        raise Cancelled()
                    f.write(chunk)
                    done += len(chunk)
                    if on_progress and total:
                        on_progress(done / total)
        tmp.replace(target)
    except requests.RequestException as e:
        raise SetupError(f"Downloading OCR language '{lang}' failed: {e}") from e
    finally:
        tmp.unlink(missing_ok=True)
    log(f"OCR language '{lang}' installed ({target.stat().st_size / 2**20:.1f} MiB)")
    return target


def ensure_language(tesseract: str, lang: str, log: Callable[[str], None] = print) -> bool:
    """Download ``lang`` if it's missing and the language folder is writable. True if available."""
    from .bitmap_subs import tesseract_languages
    if lang in tesseract_languages(tesseract):
        return True
    if not can_add_languages(tesseract):
        return False
    try:
        log(f"OCR language '{lang}' isn't installed, downloading it…")
        download_language(tesseract, lang, log)
        return True
    except (SetupError, OSError) as e:
        log(f"WARNING: {e}")
        return False


# ============================================================================ Windows install
def pick_installer_url(log: Callable[[str], None] = print) -> str:
    headers = {"Accept": "application/vnd.github+json"}
    if os.environ.get("GITHUB_TOKEN"):
        headers["Authorization"] = f"Bearer {os.environ['GITHUB_TOKEN']}"
    try:
        r = requests.get(RELEASE_API, headers=headers, timeout=20)
        r.raise_for_status()
        for a in r.json().get("assets", []):
            if INSTALLER_RE.match(a.get("name", "")):
                log(f"Using Tesseract {r.json().get('tag_name', '')}")
                return a["browser_download_url"]
    except (requests.RequestException, ValueError) as e:
        log(f"Couldn't list Tesseract releases ({e}); using a known-good version")
    return FALLBACK_URL


def _run_elevated(exe: str, params: str) -> int:
    """Run ``exe`` with the Windows UAC prompt ("runas") and wait for it. Returns its exit code."""
    import ctypes
    from ctypes import wintypes

    class SHELLEXECUTEINFOW(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("fMask", ctypes.c_ulong), ("hwnd", wintypes.HWND),
                    ("lpVerb", wintypes.LPCWSTR), ("lpFile", wintypes.LPCWSTR),
                    ("lpParameters", wintypes.LPCWSTR), ("lpDirectory", wintypes.LPCWSTR),
                    ("nShow", ctypes.c_int), ("hInstApp", wintypes.HINSTANCE), ("lpIDList", ctypes.c_void_p),
                    ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY), ("dwHotKey", wintypes.DWORD),
                    ("hIconOrMonitor", wintypes.HANDLE), ("hProcess", wintypes.HANDLE)]

    info = SHELLEXECUTEINFOW()
    info.cbSize = ctypes.sizeof(info)
    info.fMask = 0x00000040            # SEE_MASK_NOCLOSEPROCESS
    info.lpVerb = "runas"
    info.lpFile = exe
    info.lpParameters = params
    info.nShow = 0                     # SW_HIDE
    if not ctypes.windll.shell32.ShellExecuteExW(ctypes.byref(info)):
        err = ctypes.GetLastError()
        if err == 1223:                # ERROR_CANCELLED: the user said no to the prompt
            raise SetupError("Installation was cancelled at the Windows permission prompt.")
        raise SetupError(f"Couldn't start the Tesseract installer (Windows error {err}).")
    ctypes.windll.kernel32.WaitForSingleObject(info.hProcess, 0xFFFFFFFF)
    code = wintypes.DWORD()
    ctypes.windll.kernel32.GetExitCodeProcess(info.hProcess, ctypes.byref(code))
    ctypes.windll.kernel32.CloseHandle(info.hProcess)
    return code.value


def install(on_progress: Callable[[float], None] | None = None, cancel: threading.Event | None = None,
            log: Callable[[str], None] = print, url: Optional[str] = None) -> str:
    """Download and silently install Tesseract into install_dir(). Returns tesseract.exe's path."""
    if sys.platform != "win32":
        raise SetupError("Automatic Tesseract setup is for Windows. On Linux install the 'tesseract-ocr' "
                         "package; on macOS run 'brew install tesseract'.")
    dest = install_dir()
    url = url or pick_installer_url(log)
    log(f"Downloading {url.rsplit('/', 1)[-1]} …")
    with tempfile.TemporaryDirectory(prefix="v4c_tesseract_") as tmp:
        exe = Path(tmp) / "tesseract-setup.exe"
        try:
            with requests.get(url, stream=True, timeout=(30, 120)) as r:
                r.raise_for_status()
                total = int(r.headers.get("Content-Length") or 0)
                done = 0
                with open(exe, "wb") as f:
                    for chunk in r.iter_content(256 * 1024):
                        if cancel is not None and cancel.is_set():
                            raise Cancelled()
                        f.write(chunk)
                        done += len(chunk)
                        if on_progress and total:
                            on_progress(0.85 * done / total)
        except requests.RequestException as e:
            raise SetupError(f"Tesseract download failed: {e}") from e
        if on_progress:
            on_progress(0.9)
        log("Installing Tesseract (silent setup)…")
        dest.mkdir(parents=True, exist_ok=True)
        params = f"/S /D={dest}"          # NSIS: /D must come last and stays unquoted
        try:
            code = subprocess.run([str(exe), "/S", f"/D={dest}"], creationflags=_NO_WINDOW,
                                  timeout=900).returncode
        except OSError as e:
            if getattr(e, "winerror", None) == 740:          # needs administrator rights
                log("The installer needs administrator rights; Windows will ask for permission…")
                code = _run_elevated(str(exe), params)
            else:
                raise SetupError(f"Couldn't run the Tesseract installer: {e}") from e
        except subprocess.TimeoutExpired as e:
            raise SetupError("The Tesseract installer didn't finish within 15 minutes.") from e
    tess = dest / "tesseract.exe"
    if not tess.is_file():
        raise SetupError(f"The installer finished (code {code}) but tesseract.exe isn't in {dest}.")
    r = subprocess.run([str(tess), "--version"], capture_output=True, text=True, encoding="utf-8",
                       errors="replace", creationflags=_NO_WINDOW, timeout=60)
    log((r.stdout or r.stderr).splitlines()[0] if (r.stdout or r.stderr) else "Tesseract installed")
    ensure_language(str(tess), "eng", log)
    if on_progress:
        on_progress(1.0)
    log(f"Tesseract installed in {dest}")
    return str(tess)
