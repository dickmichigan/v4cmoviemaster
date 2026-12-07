"""Write release_notes.md for the GitHub release of the current version (used by the build workflow).

    python tools/release_notes.py [output file]
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from moviemaster import __version__ as v, updater  # noqa: E402


def main(out: str = "release_notes.md") -> int:
    page = Path(__file__).resolve().parent.parent / "docs" / "releases" / f"{v}.md"
    if page.is_file():                 # an illustrated release page: use it as it is
        Path(out).write_text(page.read_text(encoding="utf-8"), encoding="utf-8")
        print(f"wrote {out} (from docs/releases/{v}.md)")
        return 0
    rel = [r for r in updater.parse_changelog(updater.local_changelog()) if r.version == v]
    items = rel[0].items if rel else ["See the changelog in Settings → Updates."]
    text = (f"## What's new in {v}\n\n" + "\n".join(f"- {i}" for i in items) + "\n\n"
            "### Install\n\n"
            f"Download **V4CMovieMaster-{v}-setup.exe** below and run it. It adds V4C Movie Master to the "
            "Start menu and the desktop, with an uninstaller in Settings → Apps. No admin rights needed.\n\n"
            "Already installed? The app offers the update, or press *Check for updates* in Settings → Updates.\n\n"
            f"Prefer not to install? Unzip **V4CMovieMaster-{v}-win64.zip** and run `V4CMovieMaster.exe`.\n")
    Path(out).write_text(text, encoding="utf-8")
    print(f"wrote {out} ({len(items)} items)")      # ASCII only: the Windows console can't print "→"
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
