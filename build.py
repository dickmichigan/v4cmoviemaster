"""Build the Windows app: dist/V4CMovieMaster/ (exe + bundled ffmpeg) and a ready-to-share zip.

    python build.py              # full build, downloads ffmpeg
    python build.py --no-ffmpeg  # skip bundling ffmpeg (the app offers to download it on first run)

Used by build.bat and by the GitHub Actions workflow.
"""

from __future__ import annotations

import shutil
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
    size = Path(archive).stat().st_size / 2**20
    print(f"\nBuild complete:\n  {DIST / (NAME + '.exe')}\n  {archive}  ({size:.0f} MiB)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
