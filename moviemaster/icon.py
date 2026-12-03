"""The app icon: moviemaster/assets/icon.png (any size; non-square pictures are cropped to a square).

Dev builds (anything not from the release branch or a release tag, see updater.build_info) use
icon_dev.png instead (Robert in greyscale with green eyes), and icon_dev_small.png at 48 px and
below, where the eyes are drawn bigger. tools/make_dev_icon.py rebuilds both."""

from __future__ import annotations

import sys
from pathlib import Path

EXTS = (".png", ".jpg", ".jpeg", ".gif", ".webp")
SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)
SMALL = 48                      # at this size and below a dev build uses icon_dev_small.png


def assets_dir() -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base / "moviemaster" / "assets"


def is_dev() -> bool:
    try:
        from . import updater
        return bool(updater.build_info().get("dev"))
    except Exception:
        return False


def icon_file(variant: str = "") -> Path | None:
    """icon.png, or for a dev build ``variant`` "dev" / "dev_small" (falls back to icon.png)."""
    if variant:
        p = assets_dir() / f"icon_{variant}.png"
        if p.is_file():
            return p
    for ext in EXTS:
        p = assets_dir() / f"icon{ext}"
        if p.is_file():
            return p
    return None


def _files(dev: bool | None = None) -> tuple[Path | None, Path | None]:
    """(large, small) pictures for this build."""
    dev = is_dev() if dev is None else dev
    if dev:
        return icon_file("dev"), icon_file("dev_small")
    f = icon_file()
    return f, f


def square_box(w: int, h: int) -> tuple[int, int, int]:
    """(x, y, side): centred horizontally, from the top vertically (keeps a portrait's face)."""
    side = min(w, h)
    return (w - side) // 2, 0, side


def app_icon():
    """A QIcon with crisp sizes for the title bar, taskbar and Alt-Tab, or None without a picture."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QIcon, QPixmap
    large, small = _files()
    squares = {}
    for f in {large, small}:
        if f is None:
            continue
        pm = QPixmap(str(f))
        if not pm.isNull():
            x, y, side = square_box(pm.width(), pm.height())
            squares[f] = pm.copy(x, y, side, side)
    if large not in squares:
        return None
    icon = QIcon()
    for s in SIZES:
        sq = squares.get(small if s <= SMALL else large, squares[large])
        icon.addPixmap(sq.scaled(s, s, Qt.AspectRatioMode.IgnoreAspectRatio,
                                 Qt.TransformationMode.SmoothTransformation))
    return icon


def write_ico(dst: Path) -> Path | None:
    """For the build: save the cropped picture as a multi-size .ico (needs Pillow)."""
    large, small = _files()
    if large is None:
        return None
    from PIL import Image

    def square(f, s):
        im = Image.open(f).convert("RGBA")
        x, y, side = square_box(*im.size)
        return im.crop((x, y, x + side, y + side)).resize((s, s), Image.LANCZOS)
    imgs = [square(small if s <= SMALL and small else large, s) for s in SIZES]
    dst.parent.mkdir(parents=True, exist_ok=True)
    imgs[-1].save(dst, format="ICO", sizes=[(s, s) for s in SIZES], append_images=imgs[:-1])
    return dst
