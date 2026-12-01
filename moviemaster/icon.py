"""The app icon: moviemaster/assets/icon.png (any size; non-square pictures are cropped to a square)."""

from __future__ import annotations

import sys
from pathlib import Path

EXTS = (".png", ".jpg", ".jpeg", ".gif", ".webp")
SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)


def assets_dir() -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base / "moviemaster" / "assets"


def icon_file() -> Path | None:
    for ext in EXTS:
        p = assets_dir() / f"icon{ext}"
        if p.is_file():
            return p
    return None


def square_box(w: int, h: int) -> tuple[int, int, int]:
    """(x, y, side): centred horizontally, from the top vertically (keeps a portrait's face)."""
    side = min(w, h)
    return (w - side) // 2, 0, side


def app_icon():
    """A QIcon with crisp sizes for the title bar, taskbar and Alt-Tab, or None without a picture."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QIcon, QPixmap
    f = icon_file()
    if f is None:
        return None
    pm = QPixmap(str(f))
    if pm.isNull():
        return None
    x, y, side = square_box(pm.width(), pm.height())
    sq = pm.copy(x, y, side, side)
    icon = QIcon()
    for s in SIZES:
        icon.addPixmap(sq.scaled(s, s, Qt.AspectRatioMode.IgnoreAspectRatio,
                                 Qt.TransformationMode.SmoothTransformation))
    return icon


def write_ico(dst: Path) -> Path | None:
    """For the build: save the cropped picture as a multi-size .ico (needs Pillow)."""
    f = icon_file()
    if f is None:
        return None
    from PIL import Image
    im = Image.open(f).convert("RGBA")
    x, y, side = square_box(*im.size)
    im = im.crop((x, y, x + side, y + side)).resize((256, 256), Image.LANCZOS)
    dst.parent.mkdir(parents=True, exist_ok=True)
    im.save(dst, format="ICO", sizes=[(s, s) for s in SIZES])
    return dst
