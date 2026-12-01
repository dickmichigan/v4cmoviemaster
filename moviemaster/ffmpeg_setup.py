"""Download a Windows ffmpeg + ffprobe build and install it next to the app.

Used by:
* ``build.py``: bundles ffmpeg into ``dist/V4CMovieMaster/ffmpeg/bin`` at build time
* the app itself: a one-click download on first run when no ffmpeg is found
* CI: ``python -m moviemaster.ffmpeg_setup <app folder>``

Builds come from https://github.com/BtbN/FFmpeg-Builds (GPL, "shared" variant: ffmpeg.exe and
ffprobe.exe share their DLLs, so the pair is ~200 MB instead of ~350 MB). The newest stable
release branch (e.g. n7.1) is preferred; the nightly master build is the fallback.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import zipfile
from pathlib import Path
from typing import Callable, Optional

import requests

from .ffmpeg_tools import _NO_WINDOW, Cancelled, local_data_dir

RELEASE_API = "https://api.github.com/repos/BtbN/FFmpeg-Builds/releases/latest"
FALLBACK_URL = ("https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/"
                "ffmpeg-master-latest-win64-gpl-shared.zip")
STABLE_RE = re.compile(r"^ffmpeg-n(\d+)\.(\d+)-latest-win64-gpl-shared-\1\.\2\.zip$")
SKIP = {"ffplay.exe"}          # not needed, saves ~25 MB


class SetupError(RuntimeError):
    pass


def pick_download_url(log: Callable[[str], None] = lambda m: None) -> str:
    """Newest stable release-branch build if the GitHub API answers, else the nightly."""
    headers = {"Accept": "application/vnd.github+json"}
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        r = requests.get(RELEASE_API, headers=headers, timeout=20)
        r.raise_for_status()
        best = None
        for a in r.json().get("assets", []):
            m = STABLE_RE.match(a.get("name", ""))
            if m:
                ver = (int(m.group(1)), int(m.group(2)))
                if best is None or ver > best[0]:
                    best = (ver, a["browser_download_url"])
        if best:
            log(f"Using stable ffmpeg {best[0][0]}.{best[0][1]} build")
            return best[1]
    except (requests.RequestException, ValueError) as e:
        log(f"Couldn't list ffmpeg releases ({e}); using the latest nightly build")
    return FALLBACK_URL


def install(dest_bin: str | Path, on_progress: Callable[[float], None] | None = None,
            cancel: threading.Event | None = None, log: Callable[[str], None] = print,
            url: Optional[str] = None) -> Path:
    """Download and extract ffmpeg.exe, ffprobe.exe and their DLLs into ``dest_bin``.

    Returns the path of the installed ffmpeg.exe. Progress is 0..1 (download 90%, extract 10%).
    """
    dest_bin = Path(dest_bin)
    url = url or pick_download_url(log)
    log(f"Downloading {url.rsplit('/', 1)[-1]} ...")
    with tempfile.TemporaryDirectory(prefix="v4c_ffmpeg_") as tmp:
        zpath = Path(tmp) / "ffmpeg.zip"
        try:
            with requests.get(url, stream=True, timeout=(30, 120)) as r:
                r.raise_for_status()
                total = int(r.headers.get("Content-Length") or 0)
                done = 0
                with open(zpath, "wb") as f:
                    for chunk in r.iter_content(1024 * 256):
                        if cancel is not None and cancel.is_set():
                            raise Cancelled()
                        f.write(chunk)
                        done += len(chunk)
                        if on_progress and total:
                            on_progress(0.9 * done / total)
        except requests.RequestException as e:
            raise SetupError(f"ffmpeg download failed: {e}") from e

        try:
            zf = zipfile.ZipFile(zpath)
        except zipfile.BadZipFile as e:
            raise SetupError("The ffmpeg download is not a valid zip file.") from e
        members = [i for i in zf.infolist()
                   if "/bin/" in i.filename and not i.is_dir()
                   and Path(i.filename).name.lower() not in SKIP
                   and Path(i.filename).suffix.lower() in (".exe", ".dll")]
        names = {Path(i.filename).name.lower() for i in members}
        if not {"ffmpeg.exe", "ffprobe.exe"} <= names:
            raise SetupError("The ffmpeg download doesn't contain ffmpeg.exe and ffprobe.exe.")

        # Extract into a staging folder first, then swap, so a failed update never
        # leaves a half-written ffmpeg behind.
        staging = dest_bin.parent / (dest_bin.name + ".new")
        shutil.rmtree(staging, ignore_errors=True)
        staging.mkdir(parents=True)
        for n, info in enumerate(members):
            target = staging / Path(info.filename).name     # flatten: no path traversal possible
            with zf.open(info) as src, open(target, "wb") as out:
                shutil.copyfileobj(src, out, 1024 * 1024)
            if on_progress:
                on_progress(0.9 + 0.1 * (n + 1) / len(members))
        lic = next((i for i in zf.infolist() if i.filename.endswith("LICENSE.txt")), None)
        if lic:
            (staging / "FFMPEG-LICENSE.txt").write_bytes(zf.read(lic))
        (staging / "SOURCE.txt").write_text(f"Downloaded from {url}\n", encoding="utf-8")
        zf.close()

        if dest_bin.exists():
            shutil.rmtree(dest_bin)
        staging.rename(dest_bin)

    exe = dest_bin / "ffmpeg.exe"
    if sys.platform == "win32":
        r = subprocess.run([str(exe), "-hide_banner", "-version"], capture_output=True, text=True,
                           creationflags=_NO_WINDOW, timeout=60)
        if r.returncode != 0:
            raise SetupError(f"Installed ffmpeg doesn't run: {r.stderr.strip()[:300]}")
        log(r.stdout.splitlines()[0] if r.stdout else "ffmpeg installed")
    log(f"ffmpeg installed in {dest_bin}")
    return exe


def user_install_dir() -> Path:
    """Where the app installs ffmpeg when the user clicks "Download" (always writable)."""
    return local_data_dir() / "ffmpeg" / "bin"


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[1] in ("-h", "--help"):
        print("usage: python -m moviemaster.ffmpeg_setup <app folder>\n"
              "Installs ffmpeg.exe/ffprobe.exe (+DLLs) into <app folder>/ffmpeg/bin")
        return 2
    last = {"pct": -10}

    def prog(p):
        pct = int(p * 100)
        if pct >= last["pct"] + 10:
            last["pct"] = pct
            print(f"  {pct}%", flush=True)

    try:
        install(Path(argv[1]) / "ffmpeg" / "bin", prog)
    except (SetupError, OSError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
