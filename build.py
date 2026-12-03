"""Build the Windows app: dist/V4CMovieMaster/ (exe + bundled ffmpeg) and a ready-to-share zip.

    python build.py              # full build, downloads ffmpeg
    python build.py --no-ffmpeg  # skip bundling ffmpeg (the app offers to download it on first run)
    python build.py --installer  # also build the Windows installer (needs Inno Setup 6: iscc.exe)

Used by build.bat and by the GitHub Actions workflow.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
NAME = "V4CMovieMaster"
DIST = ROOT / "dist" / NAME


def main(argv: list[str]) -> int:
    import PyInstaller.__main__

    from moviemaster import __version__
    from moviemaster.ffmpeg_setup import SetupError, install

    from moviemaster.icon import write_ico

    print(f"== Building {NAME} {__version__}")
    write_build_info()
    ico = write_ico(ROOT / "build" / "icon.ico")
    icon_args = ["--icon", str(ico)] if ico else []
    print(f"== Icon: {ico}" if ico else "== No moviemaster/assets/icon.* found: default exe icon")
    PyInstaller.__main__.run([
        "--noconfirm", "--clean", "--windowed", "--name", NAME,
        "--collect-all", "av", *icon_args,
        "--add-data", f"{ROOT / 'moviemaster' / 'assets'}{';' if sys.platform == 'win32' else ':'}moviemaster/assets",
        "--distpath", str(ROOT / "dist"), "--workpath", str(ROOT / "build"),
        "--specpath", str(ROOT / "build"),
        str(ROOT / "app.py"),
    ])

    bin_dir = DIST / "ffmpeg" / "bin"
    local = [ROOT / "ffmpeg.exe", ROOT / "ffprobe.exe"]
    if all(p.is_file() for p in local):
        print("== Bundling ffmpeg.exe / ffprobe.exe from the project folder")
        bin_dir.mkdir(parents=True, exist_ok=True)
        for p in local:
            shutil.copy2(p, bin_dir / p.name)
    elif "--no-ffmpeg" in argv:
        print("== Skipping ffmpeg (--no-ffmpeg); the app will offer to download it")
    else:
        print("== Downloading ffmpeg + ffprobe")
        last = {"pct": -10}

        def prog(p):
            pct = int(p * 100)
            if pct >= last["pct"] + 10:
                last["pct"] = pct
                print(f"   {pct}%", flush=True)

        try:
            install(bin_dir, prog)
        except SetupError as e:
            print(f"ERROR: {e}\nPut ffmpeg.exe and ffprobe.exe in {ROOT} and build again, "
                  f"or use --no-ffmpeg.", file=sys.stderr)
            return 1

    tess = ROOT / "tesseract"
    if (tess / "tesseract.exe").is_file():
        print("== Bundling portable Tesseract-OCR")
        shutil.copytree(tess, DIST / "tesseract", dirs_exist_ok=True)

    print("== Zipping")
    archive = shutil.make_archive(str(ROOT / "dist" / f"{NAME}-{__version__}-win64"), "zip",
                                  root_dir=DIST.parent, base_dir=NAME)
    built = [Path(archive)]

    if "--installer" in argv:
        iscc = find_iscc()
        if iscc is None:
            print("ERROR: Inno Setup 6 (iscc.exe) not found. Install it from https://jrsoftware.org/isdl.php "
                  "or set ISCC to its path.", file=sys.stderr)
            return 1
        print(f"== Building the installer with {iscc}")
        defines = [f"/DAppVersion={__version__}", f"/DSourceDir={DIST}", f"/DOutputDir={ROOT / 'dist'}"]
        if ico:
            defines.append(f"/DIconFile={ico}")
        from moviemaster.desktop import app_id
        defines.append(f"/DAppUserModelID={app_id()}")      # the shortcuts' taskbar identity
        r = subprocess.run([str(iscc), "/Q", *defines, str(ROOT / "packaging" / "windows" / "installer.iss")])
        if r.returncode != 0:
            print("ERROR: the installer build failed.", file=sys.stderr)
            return 1
        built.append(ROOT / "dist" / f"{NAME}-{__version__}-setup.exe")

    for f in built:                       # checksums: the app's updater verifies the installer with it
        digest = hashlib.sha256(f.read_bytes()).hexdigest()
        Path(str(f) + ".sha256").write_text(f"{digest}  {f.name}\n", encoding="ascii")
    print("\nBuild complete:\n  " + str(DIST / (NAME + ".exe")) + "".join(
        f"\n  {f}  ({f.stat().st_size / 2**20:.0f} MiB)" for f in built))
    return 0


def write_build_info() -> None:
    """moviemaster/assets/build.json: the branch (or tag) and commit this build comes from, so a
    build from a dev branch shows "1.1.4-dev · <commit>" (see updater.build_info)."""
    import json
    branch = os.environ.get("GITHUB_HEAD_REF") or os.environ.get("GITHUB_REF_NAME") or ""
    commit = (os.environ.get("GITHUB_SHA") or "")[:7]
    if not branch or not commit:
        def git(*a):
            try:
                return subprocess.run(["git", *a], cwd=ROOT, capture_output=True, text=True).stdout.strip()
            except OSError:
                return ""
        branch = branch or git("rev-parse", "--abbrev-ref", "HEAD")
        commit = commit or git("rev-parse", "--short=7", "HEAD")
    info = {"branch": branch, "commit": commit}
    (ROOT / "moviemaster" / "assets" / "build.json").write_text(json.dumps(info), encoding="utf-8")
    print(f"== Build of {branch or '?'} @ {commit or '?'}")


def find_iscc() -> Path | None:
    """Inno Setup's compiler: $ISCC, on PATH, or in its usual install folders."""
    cands = [os.environ.get("ISCC", ""), shutil.which("iscc") or "", shutil.which("ISCC") or ""]
    for base in (os.environ.get("ProgramFiles(x86)", ""), os.environ.get("ProgramFiles", ""),
                 os.environ.get("LOCALAPPDATA", "") + "\\Programs"):
        if base:
            cands.append(str(Path(base) / "Inno Setup 6" / "ISCC.exe"))
    return next((Path(c) for c in cands if c and Path(c).is_file()), None)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
