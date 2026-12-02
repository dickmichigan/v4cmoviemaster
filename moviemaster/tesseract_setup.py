"""Download and set up Tesseract OCR (for picture-based subtitles), and its language files.

* Windows: the UB-Mannheim build (https://github.com/UB-Mannheim/tesseract). The installer is never
  run: its files are unpacked with 7-Zip (like the Scoop package manager does) into
  %LOCALAPPDATA%\\V4CMovieMaster\\tesseract, so there's no setup wizard, uninstaller or admin prompt.
* Languages: single ``<lang>.traineddata`` files from the official tessdata_fast set
  (https://github.com/tesseract-ocr/tessdata_fast), downloaded into Tesseract's tessdata folder,
  on request or automatically when a subtitle track needs one.
"""

from __future__ import annotations

import os
import re
import shutil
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
                         f"(Settings → Subtitle OCR) or run as administrator.")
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


SEVENZIP_MSI = "https://github.com/ip7z/7zip/releases/download/24.09/7z2409-x64.msi"
# Unpacked Tesseract keeps only what OCR needs (the installer also ships training tools and docs).
_PRUNE_DIRS = ("$PLUGINSDIR", "doc")
_KEEP_EXES = {"tesseract.exe"}


def _download(url: str, dest: Path, cancel, progress: Callable[[float], None] | None):
    try:
        with requests.get(url, stream=True, timeout=(30, 120)) as r:
            r.raise_for_status()
            total = int(r.headers.get("Content-Length") or 0)
            done = 0
            with open(dest, "wb") as f:
                for chunk in r.iter_content(256 * 1024):
                    if cancel is not None and cancel.is_set():
                        raise Cancelled()
                    f.write(chunk)
                    done += len(chunk)
                    if progress and total:
                        progress(done / total)
    except requests.RequestException as e:
        raise SetupError(f"Download of {url.rsplit('/', 1)[-1]} failed: {e}") from e


def find_7z() -> Optional[str]:
    names = ["7z.exe"] if sys.platform == "win32" else ["7z", "7za"]
    cands = [local_data_dir() / "7zip" / "7z.exe"]
    for env in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)"):
        if os.environ.get(env):
            cands.append(Path(os.environ[env]) / "7-Zip" / "7z.exe")
    for c in cands:
        if c.is_file():
            return str(c)
    import shutil
    for n in names:
        if shutil.which(n):
            return shutil.which(n)
    return None


def get_7z(log, cancel) -> str:
    """An existing 7-Zip, or a private copy unpacked from the official MSI (msiexec /a doesn't install
    anything, it only extracts the files)."""
    found = find_7z()
    if found:
        return found
    if sys.platform != "win32":
        raise SetupError("7-Zip (7z) is needed to unpack Tesseract.")
    log("Getting 7-Zip to unpack Tesseract (one-time, about 2 MB)…")
    with tempfile.TemporaryDirectory(prefix="v4c_7z_") as tmp:
        msi = Path(tmp) / "7zip.msi"
        _download(SEVENZIP_MSI, msi, cancel, None)
        target = Path(tmp) / "x"
        r = subprocess.run(["msiexec", "/a", str(msi), "/qn", f"TARGETDIR={target}"],
                           creationflags=_NO_WINDOW, timeout=300)
        exe = next(iter(target.rglob("7z.exe")), None) if target.exists() else None
        dll = next(iter(target.rglob("7z.dll")), None) if target.exists() else None
        if not exe or not dll:
            raise SetupError(f"Couldn't unpack 7-Zip (msiexec exit code {r.returncode}).")
        out = local_data_dir() / "7zip"
        out.mkdir(parents=True, exist_ok=True)
        shutil.copy2(exe, out / "7z.exe")
        shutil.copy2(dll, out / "7z.dll")
    return str(local_data_dir() / "7zip" / "7z.exe")


def unpack_installer(seven: str, installer: Path, dest: Path, log=print) -> Path:
    """Extract the NSIS installer's files with 7-Zip (it is never run), keep the OCR essentials."""
    staging = dest.parent / (dest.name + ".new")
    shutil.rmtree(staging, ignore_errors=True)
    r = subprocess.run([seven, "x", str(installer), f"-o{staging}", "-y"], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", creationflags=_NO_WINDOW, timeout=900)
    if r.returncode != 0 or not (staging / "tesseract.exe").is_file():
        shutil.rmtree(staging, ignore_errors=True)
        raise SetupError("Couldn't unpack the Tesseract installer: " + (r.stderr or r.stdout).strip()[-300:])
    for d in _PRUNE_DIRS:
        shutil.rmtree(staging / d, ignore_errors=True)
    for f in staging.iterdir():
        if f.is_file() and (f.suffix.lower() == ".html" or
                            (f.suffix.lower() == ".exe" and f.name.lower() not in _KEEP_EXES)):
            f.unlink()
    for f in (staging / "tessdata").glob("*.jar"):
        f.unlink()
    if dest.exists():
        shutil.rmtree(dest)
    staging.rename(dest)
    return dest / "tesseract.exe"


def install(on_progress: Callable[[float], None] | None = None, cancel: threading.Event | None = None,
            log: Callable[[str], None] = print, url: Optional[str] = None) -> str:
    """Download Tesseract and unpack it into install_dir() (no installer is run, no admin rights needed).
    Returns tesseract.exe's path."""
    if sys.platform != "win32":
        raise SetupError("Automatic Tesseract setup is for Windows. On Linux install the 'tesseract-ocr' "
                         "package; on macOS run 'brew install tesseract'.")
    dest = install_dir()
    url = url or pick_installer_url(log)
    log(f"Downloading {url.rsplit('/', 1)[-1]} …")
    with tempfile.TemporaryDirectory(prefix="v4c_tesseract_") as tmp:
        exe = Path(tmp) / "tesseract-setup.exe"
        _download(url, exe, cancel, (lambda p: on_progress(0.8 * p)) if on_progress else None)
        if on_progress:
            on_progress(0.82)
        seven = get_7z(log, cancel)
        if cancel is not None and cancel.is_set():
            raise Cancelled()
        if on_progress:
            on_progress(0.88)
        log("Unpacking Tesseract…")
        dest.parent.mkdir(parents=True, exist_ok=True)
        tess = unpack_installer(seven, exe, dest, log)
    r = subprocess.run([str(tess), "--version"], capture_output=True, text=True, encoding="utf-8",
                       errors="replace", creationflags=_NO_WINDOW, timeout=60)
    first = (r.stdout or r.stderr).splitlines()[0] if (r.stdout or r.stderr) else ""
    if r.returncode != 0 or not first:
        raise SetupError(f"Tesseract was unpacked but doesn't run: {(r.stderr or r.stdout)[-300:]}")
    log(first)
    ensure_language(str(tess), "eng", log)
    if on_progress:
        on_progress(1.0)
    log(f"Tesseract set up in {dest}")
    return str(tess)
