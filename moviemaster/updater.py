"""Updates: find out whether a newer version is on GitHub, and install it on request.

Two kinds of copy update themselves:

* **Installed** (the Windows installer, ``packaging/windows/installer.iss``): checking asks GitHub
  for the latest release (its version and changelog); updating downloads that release's
  ``…-setup.exe``, checks its size (and SHA-256 when the release lists one), and runs it silently.
  The installer replaces the app's files and starts the new version.
* **The auto-updating folder** (a git checkout, made by ``tools/Setup V4C Movie Master.bat``),
  the same way ``Update and Run.bat`` does it: checking is ``git fetch`` plus a look at what the
  branch on GitHub has that this copy doesn't; updating is ``git pull --ff-only``,
  ``pip install -r requirements.txt`` when that file changed, and starting the app again.

Nothing here ever asks the user anything or opens a window: git runs without a console and with
credential prompts switched off, and every call has a timeout. The GUI decides what to show (the
Updates tab in Settings, and a badge). The portable zip build reports ``supported = False`` with a
pointer to the download page.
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
REPO = "dickmichigan/v4cmoviemaster"
RELEASES_URL = f"https://github.com/{REPO}/releases"
API_LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
RAW = f"https://raw.githubusercontent.com/{REPO}"
SETUP_RE = re.compile(r"^V4CMovieMaster-(\d+(?:\.\d+)*)-setup\.exe$")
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
    mode: str = ""                      # "git" or "installer"
    asset_url: str = ""                 # installer: the new setup.exe
    asset_size: int = 0
    asset_sha256: str = ""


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


# ---------------------------------------------------------------- build identity (dev builds)
RELEASE_BRANCH = "claude/windows-movie-conversion-gui-nh8i4a"     # releases are made from this branch
BUILD_INFO = Path(__file__).resolve().parent / "assets" / "build.json"  # written by build.py
_build: dict | None = None


def build_info() -> dict:
    """Where this copy was built from: {"branch", "commit", "dev"}. ``dev`` is True for anything
    that isn't the release branch or a release tag (a dev branch checkout, or an installer built by
    CI from a dev branch). Cached; never raises."""
    global _build
    if _build is not None:
        return _build
    info = {"branch": "", "commit": "", "dev": False}
    try:
        if getattr(sys, "frozen", False) or not (ROOT / ".git").exists():
            import json
            from .icon import assets_dir
            f = assets_dir() / "build.json"
            if f.is_file():
                info.update(json.loads(f.read_text(encoding="utf-8")))
        else:
            info["branch"] = git("rev-parse", "--abbrev-ref", "HEAD", timeout=5)
            info["commit"] = git("rev-parse", "--short=7", "HEAD", timeout=5)
            if info["branch"] == "HEAD":          # detached (CI checks out a tag like this)
                import json
                f = BUILD_INFO
                info["branch"] = ""
                if f.is_file():                   # build.py's record of what it's building
                    info.update(json.loads(f.read_text(encoding="utf-8")))
    except Exception:
        pass
    b = str(info.get("branch") or "")
    info["dev"] = bool(b) and b != RELEASE_BRANCH and not re.fullmatch(r"v\d+(\.\d+)*", b)
    _build = info
    return info


def version_label() -> str:
    """The version as the GUI shows it: "1.2.0-Punished Robert" (with the release's name), or
    "1.2.0-dev · 5990181" for a dev build."""
    b = build_info()
    if b.get("dev"):
        return f"{__version__}-dev" + (f" · {b['commit']}" if b.get("commit") else "")
    from . import RELEASE_NAME
    return f"{__version__}-{RELEASE_NAME}" if RELEASE_NAME else __version__


def build_tooltip() -> str:
    b = build_info()
    if not b.get("dev"):
        return ""
    return f"Development build\nBranch: {b.get('branch')}\nCommit: {b.get('commit') or 'unknown'}"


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


def app_dir() -> Path:
    return Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else ROOT


def mode() -> str:
    """"installer" (installed with the Windows installer), "git" (the auto-updating folder),
    "portable" (the zip build) or "" (run from a plain copy of the source)."""
    if getattr(sys, "frozen", False):
        return "installer" if any(app_dir().glob("unins*.exe")) else "portable"
    return "git" if (ROOT / ".git").exists() else ""


def supported() -> tuple[bool, str]:
    """Can this copy update itself?"""
    m = mode()
    if m == "installer":
        return True, ""
    if m == "portable":
        return False, ("This is the portable (zip) copy. Install the app with the installer from the "
                       "releases page to get automatic updates: " + RELEASES_URL)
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


def _http_get(url: str, timeout: float = 20, stream: bool = False):
    import requests
    r = requests.get(url, timeout=timeout, stream=stream,
                     headers={"Accept": "application/vnd.github+json", "User-Agent": "V4CMovieMaster-updater"})
    if r.status_code == 404:
        raise UpdateError("No release has been published yet.")
    if r.status_code != 200:
        raise UpdateError(f"GitHub answered HTTP {r.status_code}.")
    return r


def check_release() -> UpdateInfo:
    """Installed copies: is GitHub's latest release newer than this one?"""
    info = UpdateInfo(mode="installer")
    try:
        try:
            rel = _http_get(API_LATEST).json()
        except UpdateError:
            raise
        except Exception as e:
            raise UpdateError("Couldn't reach GitHub (no internet?).") from e
        tag = str(rel.get("tag_name") or "")
        info.remote_version = tag.lstrip("vV")
        info.remote_sha = tag
        if version_tuple(info.remote_version) <= version_tuple(__version__):
            return info
        assets = rel.get("assets") or []
        setup = next((a for a in assets if SETUP_RE.match(str(a.get("name", "")))), None)
        if setup is None:
            raise UpdateError(f"Release {tag} has no installer attached.")
        info.asset_url = str(setup.get("browser_download_url") or "")
        info.asset_size = int(setup.get("size") or 0)
        sums = next((a for a in assets if str(a.get("name", "")) == setup["name"] + ".sha256"), None)
        if sums is not None:
            try:
                info.asset_sha256 = _http_get(sums["browser_download_url"]).text.split()[0].strip().lower()
            except Exception:
                info.asset_sha256 = ""
        try:
            info.remote_changelog = _http_get(f"{RAW}/{tag}/{CHANGELOG_IN_REPO}").text
        except Exception:
            info.remote_changelog = str(rel.get("body") or "")
        mine = version_tuple(__version__)
        info.behind = max(1, sum(1 for r in parse_changelog(info.remote_changelog)
                                 if version_tuple(r.version) > mine))
        info.available = True
    except UpdateError as e:
        info.error = str(e)
    return info


def check(fetch: bool = True) -> UpdateInfo:
    """Is there a newer version on GitHub? Never raises; see ``error``."""
    ok, note = supported()
    if not ok:
        return UpdateInfo(supported=False, note=note)
    if mode() == "installer":
        return check_release()
    info = UpdateInfo(mode="git")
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


_downloaded: Path | None = None        # installer mode: the verified setup.exe, run by restart()


def download_installer(info: UpdateInfo, log=lambda m: None) -> Path:
    """Download the release's setup.exe to a temp folder and verify it."""
    import hashlib
    import tempfile
    if not info.asset_url.startswith(f"https://github.com/{REPO}/releases/download/"):
        raise UpdateError("Unexpected download address for the update.")
    name = info.asset_url.rsplit("/", 1)[-1]
    if not SETUP_RE.match(name):
        raise UpdateError("Unexpected installer name.")
    folder = Path(tempfile.gettempdir()) / "V4CMovieMaster-update"
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.iterdir():          # installers from earlier updates: no need to keep them
        if old.name != name and SETUP_RE.match(old.name):
            try:
                old.unlink()
            except OSError:
                pass
    dest = folder / name
    log(f"Downloading {name}…")
    h = hashlib.sha256()
    size = 0
    try:
        r = _http_get(info.asset_url, timeout=60, stream=True)
        with open(dest, "wb") as f:
            for chunk in r.iter_content(1 << 20):
                f.write(chunk)
                h.update(chunk)
                size += len(chunk)
    except UpdateError:
        raise
    except Exception as e:
        raise UpdateError(f"The download failed: {e}") from e
    if info.asset_size and size != info.asset_size:
        raise UpdateError("The download was incomplete. Try again.")
    if info.asset_sha256 and h.hexdigest() != info.asset_sha256:
        dest.unlink(missing_ok=True)
        raise UpdateError("The downloaded installer didn't match its checksum, so it wasn't run.")
    return dest


def apply(log=lambda m: None, info: UpdateInfo | None = None) -> str:
    """Install the update. Git: pull, refresh dependencies when they changed. Installer: download and
    verify the new setup.exe (``restart()`` runs it). Returns the new version. Raises UpdateError
    (nothing is changed when the pull can't fast-forward or the download fails)."""
    global _downloaded
    ok, note = supported()
    if not ok:
        raise UpdateError(note)
    if mode() == "installer":
        info = info if info is not None and info.asset_url else check_release()
        if info.error or not info.available:
            raise UpdateError(info.error or "No newer version found.")
        _downloaded = download_installer(info, log)
        return info.remote_version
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
    """Start the new version (the caller then quits this one). Installed copies: run the downloaded
    installer silently; it waits for this app to close, replaces its files and starts it again."""
    env = dict(env or os.environ)
    env["V4C_JUST_UPDATED"] = "1"            # the new copy won't try to update itself again at once
    if mode() == "installer":
        if _downloaded is None:
            raise UpdateError("The update hasn't been downloaded.")
        cmd = [str(_downloaded), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS",
               f"/DIR={app_dir()}"]
        if not os.access(app_dir(), os.W_OK):
            cmd.append("/ALLUSERS")             # installed for all users: Windows asks for admin rights
        cwd = str(_downloaded.parent)
    else:
        cmd = [python_exe(), str(ROOT / "app.py")]
        cwd = str(ROOT)
    kw = {"cwd": cwd, "env": env, "stdin": subprocess.DEVNULL,
          "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "close_fds": True}
    if sys.platform == "win32":
        kw["creationflags"] = 0x00000008 | 0x00000200          # DETACHED_PROCESS | NEW_PROCESS_GROUP
    else:
        kw["start_new_session"] = True
    subprocess.Popen(cmd, **kw)


def relaunch(env: dict | None = None) -> None:
    """Start this app again (no update involved): the installed .exe, or app.py from source. The caller
    then quits this copy."""
    env = dict(env or os.environ)
    env["V4C_JUST_UPDATED"] = "1"            # don't self-update in the middle of a plain restart
    if getattr(sys, "frozen", False):
        cmd, cwd = [sys.executable], str(app_dir())
    else:
        cmd, cwd = [python_exe(), str(ROOT / "app.py")], str(ROOT)
    kw = {"cwd": cwd, "env": env, "stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL,
          "stderr": subprocess.DEVNULL, "close_fds": True}
    if sys.platform == "win32":
        kw["creationflags"] = 0x00000008 | 0x00000200
    else:
        kw["start_new_session"] = True
    subprocess.Popen(cmd, **kw)
