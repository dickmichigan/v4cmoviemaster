"""Updates: find out whether a newer version is on GitHub, and install it on request.

The app is updated the same way ``Update and Run.bat`` does it: the app folder is a git checkout
of its branch (``tools/Setup V4C Movie Master.bat`` makes it), so

* **checking** is ``git fetch`` plus a look at what the branch on GitHub has that this copy doesn't
  (its version number and changelog are read straight from the fetched branch, nothing runs);
* **updating** is ``git pull --ff-only``, ``pip install -r requirements.txt`` when that file
  changed, and starting the app again.

Nothing here ever asks the user anything or opens a window: git runs without a console and with
credential prompts switched off, and every call has a timeout. The GUI decides what to show (the
Updates tab in Settings, and a badge). A copy that isn't a git checkout (the zipped .exe build)
reports ``supported = False`` with a pointer to the download page.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

from . import __version__

ROOT = Path(__file__).resolve().parent.parent           # the app folder (a git checkout)
CHANGELOG = Path(__file__).resolve().parent / "assets" / "CHANGELOG.md"
CHANGELOG_IN_REPO = "moviemaster/assets/CHANGELOG.md"
RELEASES_URL = "https://github.com/dickmichigan/v4cmoviemaster/releases"
_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


class UpdateError(Exception):
    pass


@dataclass
class UpdateInfo:
    supported: bool = True
    available: bool = False
    behind: int = 0                     # commits on GitHub that this copy doesn't have
    remote_sha: str = ""
    remote_version: str = ""
    remote_changelog: str = ""          # the changelog as it is on GitHub ("" if unchanged / unknown)
    error: str = ""
    note: str = ""                      # why updates aren't supported here


# ---------------------------------------------------------------- versions and the changelog
def version_tuple(v: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", v or "")[:3]) or (0,)


@dataclass
class Release:
    version: str
    date: str = ""
    items: list[str] = field(default_factory=list)


def parse_changelog(text: str) -> list[Release]:
    """``## 1.1.0 (2026-12-02)`` headings, each followed by ``- item`` lines (newest first)."""
    out: list[Release] = []
    for line in (text or "").splitlines():
        m = re.match(r"^##\s+v?(\d+(?:\.\d+){0,2})\s*(?:[(\-–—]\s*([^)]*?)\s*\)?)?\s*$", line)
        if m:
            out.append(Release(m.group(1), (m.group(2) or "").strip()))
        elif out and re.match(r"^\s*[-*]\s+", line):
            out[-1].items.append(re.sub(r"^\s*[-*]\s+", "", line).rstrip())
        elif out and out[-1].items and line.startswith("  ") and line.strip():
            out[-1].items[-1] += " " + line.strip()          # a wrapped item
    return out


def local_changelog() -> str:
    try:
        return CHANGELOG.read_text(encoding="utf-8")
    except OSError:
        return ""


def version_in(init_py: str) -> str:
    m = re.search(r'__version__\s*=\s*["\']([^"\']+)["\']', init_py or "")
    return m.group(1) if m else ""


# ---------------------------------------------------------------- git
def _env() -> dict:
    env = dict(os.environ)
    env.update(GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never", GIT_ASKPASS="", SSH_ASKPASS="",
               GIT_SSH_COMMAND="ssh -oBatchMode=yes", LC_ALL="C")
    return env


def git(*args: str, timeout: float = 30, check: bool = True) -> str:
    try:
        r = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout, env=_env(), creationflags=_NO_WINDOW,
                           stdin=subprocess.DEVNULL)
    except FileNotFoundError as e:
        raise UpdateError("Git isn't installed.") from e
    except subprocess.TimeoutExpired as e:
        raise UpdateError("Git took too long (no internet?).") from e
    if check and r.returncode != 0:
        msg = (r.stderr or r.stdout).strip().splitlines()
        raise UpdateError(msg[-1] if msg else f"git {args[0]} failed")
    return r.stdout.strip()


def supported() -> tuple[bool, str]:
    """Can this copy update itself? (A git checkout, run from source, with git available.)"""
    if getattr(sys, "frozen", False):
        return False, ("This copy is the packaged app. Download the newest zip from the releases page: "
                       + RELEASES_URL)
    if not (ROOT / ".git").exists():
        return False, ("This copy isn't the auto-updating folder. Use \"Setup V4C Movie Master.bat\" "
                       "to get one that updates itself.")
    try:
        git("--version", timeout=10)
    except UpdateError as e:
        return False, f"{e} It's needed to update the app."
    return True, ""


def _upstream() -> str:
    try:
        return git("rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}", timeout=10)
    except UpdateError:
        branch = git("rev-parse", "--abbrev-ref", "HEAD", timeout=10)
        if branch == "HEAD":
            raise UpdateError("This copy isn't on a branch, so it can't be updated.")
        return f"origin/{branch}"


def is_installed(sha: str) -> bool:
    """Does this copy already contain commit ``sha`` (i.e. that update is done)?"""
    if not sha:
        return True
    try:
        git("merge-base", "--is-ancestor", sha, "HEAD", timeout=10)
        return True
    except UpdateError:
        try:                                  # unknown commit (history rewritten): not pending
            git("cat-file", "-e", f"{sha}^{{commit}}", timeout=10)
        except UpdateError:
            return True
        return False


def check(fetch: bool = True) -> UpdateInfo:
    """Is GitHub's copy of this branch ahead of this one? Never raises; see ``error``."""
    ok, note = supported()
    if not ok:
        return UpdateInfo(supported=False, note=note)
    info = UpdateInfo()
    try:
        up = _upstream()
        if fetch:
            remote, _, branch = up.partition("/")
            git("fetch", "--quiet", "--no-tags", remote, branch, timeout=90)
        info.remote_sha = git("rev-parse", up, timeout=10)
        info.behind = int(git("rev-list", "--count", f"HEAD..{up}", timeout=10) or 0)
        info.available = info.behind > 0
        if info.available:
            info.remote_version = version_in(git("show", f"{up}:moviemaster/__init__.py", timeout=10,
                                                 check=False))
            info.remote_changelog = git("show", f"{up}:{CHANGELOG_IN_REPO}", timeout=10, check=False)
    except (UpdateError, ValueError) as e:
        info.error = str(e)
    return info


def apply(log=lambda m: None) -> str:
    """Install the update: pull, refresh dependencies when they changed. Returns the new version.
    Raises UpdateError (nothing is changed when the pull can't fast-forward)."""
    ok, note = supported()
    if not ok:
        raise UpdateError(note)
    dirty = git("status", "--porcelain", "--untracked-files=no", timeout=20)
    if dirty:
        raise UpdateError("Files in the app folder were edited, so git won't overwrite them. "
                          "Undo those edits (or run \"Update and Run.bat\" to see them) and try again.")
    before = git("rev-parse", "HEAD", timeout=10)
    log("Downloading the update…")
    git("pull", "--ff-only", "--quiet", timeout=180)
    changed = git("diff", "--name-only", before, "HEAD", timeout=20).splitlines()
    if "requirements.txt" in changed:
        log("Updating Python packages…")
        py = python_exe(console=True)
        r = subprocess.run([py, "-m", "pip", "install", "--disable-pip-version-check", "-q", "-r",
                            str(ROOT / "requirements.txt")], cwd=ROOT, capture_output=True, text=True,
                           timeout=900, creationflags=_NO_WINDOW, stdin=subprocess.DEVNULL)
        if r.returncode != 0:
            tail = (r.stderr or r.stdout).strip().splitlines()
            raise UpdateError("The update was downloaded, but updating Python packages failed"
                              + (f": {tail[-1]}" if tail else ".") + " Run \"Update and Run.bat\" to finish.")
    try:
        return version_in((ROOT / "moviemaster" / "__init__.py").read_text(encoding="utf-8")) or __version__
    except OSError:
        return __version__


def python_exe(console: bool = False) -> str:
    """The interpreter running the app; on Windows python.exe (console) or pythonw.exe (no window)."""
    exe = Path(sys.executable)
    if sys.platform == "win32":
        want = "python.exe" if console else "pythonw.exe"
        alt = exe.with_name(want)
        if alt.exists():
            return str(alt)
    return str(exe)


def restart(env: dict | None = None) -> None:
    """Start a fresh copy of the app (the caller then quits this one)."""
    cmd = [python_exe(), str(ROOT / "app.py")]
    kw = {"cwd": str(ROOT), "env": env or dict(os.environ), "stdin": subprocess.DEVNULL,
          "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "close_fds": True}
    if sys.platform == "win32":
        kw["creationflags"] = 0x00000008 | 0x00000200          # DETACHED_PROCESS | NEW_PROCESS_GROUP
    else:
        kw["start_new_session"] = True
    subprocess.Popen(cmd, **kw)
